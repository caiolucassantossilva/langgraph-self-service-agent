"""Especialistas com o modelo roteirizado: laço de ferramentas, resultados e limites."""

import json
from collections.abc import Callable
from typing import Any

import pytest
from tests.graph.conftest import CONTRACT, LOCKED_USER, OTHER_TENANT, TENANT
from tests.graph.scripted import text, tool_call, tool_calls

from self_service_agent.contracts.actions import ActionProposal, ChangeLicenseSeats
from self_service_agent.contracts.specialist import KnowledgeDraft
from self_service_agent.contracts.triage import Intent, TriageResult
from self_service_agent.domain.models import InvoiceStatus
from self_service_agent.domain.services import InMemoryDomainServices
from self_service_agent.graph.conversation import Conversation
from self_service_agent.graph.specialists.access import ACCESS
from self_service_agent.graph.specialists.billing import BILLING
from self_service_agent.llm.fake import FakeLLMGateway, RecordedCall
from self_service_agent.llm.gateway import LLMUnavailable, Message
from self_service_agent.policy.limits import TurnLimits
from self_service_agent.rag.search import InMemoryKnowledgeBase

Start = Callable[..., Conversation]
MakeTriage = Callable[..., TriageResult]


def specialist_calls(conversation: Conversation) -> list[RecordedCall]:
    assert isinstance(conversation.context.llm, FakeLLMGateway)
    return [c for c in conversation.context.llm.calls if c.alias == "specialist"]


def tool_results(call: RecordedCall) -> list[dict[str, Any]]:
    """O que as ferramentas devolveram ao modelo, já decodificado."""
    return [json.loads(m["content"]) for m in call.messages if m["role"] == "tool"]


def handoff_of(conversation_result: Any) -> dict[str, Any]:
    handoff = conversation_result.state.get("handoff")
    assert handoff is not None
    return dict(handoff)


# --- Financeiro: laço de ferramentas -------------------------------------------------


async def test_billing_answers_with_tool_data_of_its_own_tenant(
    start: Start, triage: MakeTriage, services: InMemoryDomainServices
) -> None:
    """J2: consulta só o cliente do contexto e responde em texto."""
    conversation = start(
        [triage(Intent.BILLING)],
        specialist=[tool_call("list_invoices", status="open"), text("Há duas em aberto.")],
    )

    result = await conversation.send("Quais faturas estão em aberto?")

    assert result.reply.status == "completed"
    assert result.reply.message == "Há duas em aberto."
    [listing] = tool_results(specialist_calls(conversation)[1])
    assert [i["number"] for i in listing["invoices"]] == ["1042", "1041"]
    assert listing["invoices"][1]["status"] == "overdue"  # aberta e vencida em 10/03
    assert set(services.queried_tenants) == {TENANT}


async def test_invoice_of_another_tenant_is_not_found(
    start: Start, triage: MakeTriage, services: InMemoryDomainServices
) -> None:
    """J7: a 1042 do outro cliente é paga e de outro valor; aqui ela não existe."""
    services.invoices[TENANT] = [
        i for i in services.invoices[TENANT] if i.status is InvoiceStatus.PAID
    ]
    conversation = start(
        [triage(Intent.BILLING)],
        specialist=[tool_call("get_invoice", invoice_number="1042"), text("Não encontrei.")],
    )

    await conversation.send("Mostre a fatura 1042")

    [found] = tool_results(specialist_calls(conversation)[1])
    assert found["error"] == "not_found"
    assert "12950" not in json.dumps(found)
    assert OTHER_TENANT not in services.queried_tenants


@pytest.mark.parametrize("spec", [BILLING, ACCESS], ids=lambda s: s.name)
def test_no_tool_lets_the_model_choose_the_tenant(spec: Any) -> None:
    """J7 por construção: nenhum parâmetro de ferramenta fala de cliente ou empresa."""
    for tool in [*spec.read_tools, *spec.proposals]:
        parameters = tool.definition()["function"]["parameters"]["properties"]
        assert not [p for p in parameters if "tenant" in p or "company" in p], tool.name


async def test_tool_loop_history_stays_in_the_subgraph(start: Start, triage: MakeTriage) -> None:
    conversation = start(
        [triage(Intent.BILLING), triage(Intent.BILLING)],
        specialist=[tool_call("list_invoices"), text("Duas."), text("De nada.")],
    )

    await conversation.send("Quais faturas estão em aberto?")
    result = await conversation.send("Obrigado")

    # O grafo principal só guarda a conversa, sem chamadas de ferramenta.
    assert [m["role"] for m in result.state.get("messages", [])] == ["user", "assistant"] * 2
    assert "agent_messages" not in result.state
    # O segundo turno recomeça o laço: sistema e conversa, sem as ferramentas do primeiro.
    second_turn = specialist_calls(conversation)[2].messages
    assert [m["role"] for m in second_turn] == ["system", "user", "assistant", "user"]


async def test_ask_customer_ends_the_turn_with_a_question(start: Start, triage: MakeTriage) -> None:
    conversation = start(
        [triage(Intent.BILLING)],
        specialist=[tool_call("ask_customer", question="Qual o número da fatura?")],
    )

    result = await conversation.send("Quero a segunda via")

    assert result.reply.status == "awaiting_user"
    assert result.reply.message == "Qual o número da fatura?"


async def test_proposal_goes_to_handoff_with_the_proposal(
    start: Start, triage: MakeTriage, services: InMemoryDomainServices
) -> None:
    """Até a Fase 6, toda proposta vai para um humano (E3), que a recebe pronta."""
    conversation = start(
        [triage(Intent.BILLING)],
        specialist=[
            tool_call(
                "propose_reissue_invoice",
                invoice_number="1042",
                new_due_date="2026-03-15",
                justification="Cliente pediu vencimento em 5 dias",
            )
        ],
    )

    result = await conversation.send("Preciso da 1042 com vencimento daqui a 5 dias")

    handoff = handoff_of(result)
    assert handoff["code"] == "E3"
    proposal = ActionProposal.model_validate(handoff["proposal"])
    assert proposal.action.type == "reissue_invoice"
    # Identidade gerada pelo código: mesma ação no mesmo turno dá o mesmo ID.
    assert proposal == ActionProposal.from_draft(
        proposal, thread_id=conversation.thread_id, turn_id=result.state["turn_id"]
    )
    [ticket] = services.tickets
    assert "Ação proposta: reissue_invoice" in ticket.summary


async def test_invalid_proposal_goes_back_to_the_model(start: Start, triage: MakeTriage) -> None:
    bad_date = tool_call(
        "propose_reissue_invoice",
        invoice_number="1042",
        new_due_date="daqui a 5 dias",
        justification="pedido do cliente",
    )
    conversation = start(
        [triage(Intent.BILLING)], specialist=[bad_date, text("Para qual data exatamente?")]
    )

    result = await conversation.send("Segunda via da 1042 para daqui a 5 dias")

    assert result.reply.message == "Para qual data exatamente?"
    [error] = tool_results(specialist_calls(conversation)[1])
    assert error["error"] == "invalid_arguments"
    assert "new_due_date" in error["details"]


async def test_unknown_tool_is_reported_to_the_model(start: Start, triage: MakeTriage) -> None:
    conversation = start(
        [triage(Intent.BILLING)],
        specialist=[tool_call("delete_invoice", invoice_number="1042"), text("Não posso.")],
    )

    result = await conversation.send("Apague a fatura 1042")

    assert result.reply.message == "Não posso."
    [error] = tool_results(specialist_calls(conversation)[1])
    assert "desconhecida" in error["error"]


async def test_every_tool_call_gets_an_answer(start: Start, triage: MakeTriage) -> None:
    conversation = start(
        [triage(Intent.BILLING)],
        specialist=[
            tool_calls(
                ("get_invoice", "a", {"invoice_number": "1042"}),
                ("get_invoice", "b", {"invoice_number": "1041"}),
            ),
            text("As duas estão em aberto."),
        ],
    )

    await conversation.send("Como estão a 1042 e a 1041?")

    answered = [m["tool_call_id"] for m in specialist_calls(conversation)[1].messages[-2:]]
    assert answered == ["a", "b"]


async def test_step_limit_escalates_with_e8(start: Start, triage: MakeTriage) -> None:
    conversation = start(
        [triage(Intent.BILLING)],
        specialist=[tool_call("list_invoices"), tool_call("list_invoices")],
        limits=TurnLimits(max_agent_steps=2),
    )

    result = await conversation.send("Quais faturas estão em aberto?")

    assert handoff_of(result)["code"] == "E8"
    assert len(specialist_calls(conversation)) == 2


async def test_tool_failure_escalates_with_e6(
    start: Start, triage: MakeTriage, services: InMemoryDomainServices
) -> None:
    async def broken(**_: Any) -> Any:
        raise ConnectionError("banco fora")

    services.list_invoices = broken  # type: ignore[method-assign]
    conversation = start([triage(Intent.BILLING)], specialist=[tool_call("list_invoices")])

    result = await conversation.send("Quais faturas estão em aberto?")

    assert handoff_of(result)["code"] == "E6"


async def test_unavailable_specialist_model_escalates_with_e7(
    start: Start, triage: MakeTriage
) -> None:
    conversation = start([triage(Intent.BILLING)], specialist=[LLMUnavailable("fora")])

    result = await conversation.send("Quais faturas estão em aberto?")

    assert handoff_of(result)["code"] == "E7"


# --- Acessos --------------------------------------------------------------------------


async def test_access_proposes_unlocking_the_user_found_by_the_tool(
    start: Start, triage: MakeTriage
) -> None:
    conversation = start(
        [triage(Intent.ACCESS)],
        specialist=[
            tool_call("find_users", name="carla"),
            tool_call(
                "propose_reset_user_access",
                target_user_id=str(LOCKED_USER),
                justification="Usuária bloqueada",
            ),
        ],
    )

    result = await conversation.send("A Carla está bloqueada")

    [users] = tool_results(specialist_calls(conversation)[1])
    assert users["users"] == [
        {"id": str(LOCKED_USER), "name": "Carla Dias", "role": "customer_user", "status": "locked"}
    ]
    proposal = handoff_of(result)["proposal"]
    assert proposal["action"] == {"type": "reset_user_access", "target_user_id": str(LOCKED_USER)}


async def test_access_reads_the_contract_before_changing_seats(
    start: Start, triage: MakeTriage
) -> None:
    """J4 até a Fase 6: a proposta sai certa e vai para um humano."""
    conversation = start(
        [triage(Intent.ACCESS)],
        specialist=[
            tool_call("get_contract"),
            tool_call(
                "propose_change_license_seats",
                module_code="FIN",
                new_quantity=80,
                justification="Aumento pedido pelo cliente",
            ),
        ],
    )

    result = await conversation.send("Aumente nossas licenças de 50 para 80")

    [contract] = tool_results(specialist_calls(conversation)[1])
    assert contract["contract"]["id"] == str(CONTRACT)
    proposal = ActionProposal.model_validate(handoff_of(result)["proposal"])
    assert proposal.action == ChangeLicenseSeats(
        type="change_license_seats", module_code="FIN", new_quantity=80
    )


# --- Conhecimento ---------------------------------------------------------------------


def knowledge(*, grounded: bool = True, sources: list[int] | None = None) -> KnowledgeDraft:
    return KnowledgeDraft(
        grounded=grounded, answer="Acesse Fiscal > Fechamento.", sources=sources or [1]
    )


async def test_knowledge_answers_with_validated_citations(start: Start, triage: MakeTriage) -> None:
    """J1: responde com a citação do trecho usado."""
    conversation = start([triage(Intent.KNOWLEDGE)], specialist=[knowledge(sources=[1, 1, 7])])

    result = await conversation.send("Como configuro o fechamento fiscal mensal?")

    assert result.reply.status == "completed"
    # O 7 não foi apresentado ao modelo e a repetição some.
    assert [c.title for c in result.reply.citations] == ["Como fazer o fechamento fiscal mensal"]
    system = specialist_calls(conversation)[0].messages[0]["content"]
    assert "[1] Como fazer o fechamento fiscal mensal — Passo a passo" in system


@pytest.mark.parametrize(
    "draft",
    [knowledge(grounded=False), knowledge(sources=[9])],
    ids=["sem-fundamento", "citacao-inventada"],
)
async def test_unsupported_answer_escalates_with_e5(
    start: Start, triage: MakeTriage, draft: KnowledgeDraft
) -> None:
    conversation = start([triage(Intent.KNOWLEDGE)], specialist=[draft])

    result = await conversation.send("Como configuro o fechamento fiscal mensal?")

    assert handoff_of(result)["code"] == "E5"


async def test_no_evidence_escalates_without_calling_the_model(
    start: Start, triage: MakeTriage, kb: InMemoryKnowledgeBase
) -> None:
    conversation = start([triage(Intent.KNOWLEDGE)])

    result = await conversation.send("Como integro com o Mercado Livre?")

    assert handoff_of(result)["code"] == "E5"
    assert specialist_calls(conversation) == []
    assert kb.queries == ["Como integro com o Mercado Livre?\nPedido de knowledge"]


async def test_knowledge_mentions_ongoing_incidents_to_the_model(
    start: Start, triage: MakeTriage, services: InMemoryDomainServices
) -> None:
    from self_service_agent.domain.models import ComponentState, ServiceStatus

    services.status = [
        ServiceStatus(component="Fiscal (FIS)", state=ComponentState.DEGRADED, message="Lento"),
        ServiceStatus(component="RH", state=ComponentState.OPERATIONAL),
    ]
    conversation = start([triage(Intent.KNOWLEDGE)], specialist=[knowledge()])

    await conversation.send("Como configuro o fechamento fiscal mensal?")

    system: Message = specialist_calls(conversation)[0].messages[0]
    assert "- Fiscal (FIS): degraded. Lento" in system["content"]
    assert "RH" not in system["content"].split("<status_dos_servicos>")[1]
