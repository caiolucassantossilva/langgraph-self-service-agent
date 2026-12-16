"""Política, pausa, decisão e execução no grafo, sem banco."""

from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

import pytest
from langgraph.types import Command
from pydantic import ValidationError
from tests.graph.conftest import CONTRACT, LOCKED_USER, TENANT, TODAY, USER
from tests.graph.scripted import tool_call

from self_service_agent.contracts.actions import ActionDraft, ActionProposal, OpenTicket
from self_service_agent.contracts.approval import ApprovalDecision
from self_service_agent.contracts.execution import ExecutionResult
from self_service_agent.contracts.triage import Intent, TriageResult
from self_service_agent.domain.models import ContractSummary, LicenseModule, UserRole, UserStatus
from self_service_agent.domain.services import InMemoryDomainServices
from self_service_agent.graph.conversation import ApprovalPending, Conversation, TurnResult
from self_service_agent.graph.nodes import actions
from self_service_agent.llm.gateway import Message

Start = Callable[..., Conversation]
MakeTriage = Callable[..., TriageResult]
Outcome = Literal["approved", "rejected", "expired"]
OPERATOR = uuid4()

SEATS = tool_call(
    "propose_change_license_seats", module_code="FIN", new_quantity=80, justification="Pedido"
)
CANCEL = tool_call("propose_cancel_contract", contract_id=str(CONTRACT), justification="Pedido")


def reissue(days: int = 5, number: str = "1042") -> Message:
    return tool_call(
        "propose_reissue_invoice",
        invoice_number=number,
        new_due_date=(TODAY + timedelta(days=days)).isoformat(),
        justification="Pedido",
    )


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions, "RETRY_DELAY_S", 0)


async def decide(
    conversation: Conversation,
    services: InMemoryDomainServices,
    outcome: Outcome,
    by: UUID | None = USER,
    reason: str | None = None,
) -> TurnResult:
    """O que o ApprovalFlow faz: grava a decisão e retoma o grafo."""
    pending = await conversation.pending_approval()
    assert pending is not None
    decision = ApprovalDecision(decision=outcome, decided_by=by, reason=reason)
    services.record_decision(pending.approval_id, decision)
    return await conversation.resume(pending.approval_id, decision)


async def test_j3_requester_confirms_and_the_action_runs(
    start: Start, triage: MakeTriage, services: InMemoryDomainServices
) -> None:
    conversation = start([triage(Intent.BILLING)], specialist=[reissue()])

    paused = await conversation.send("Preciso da 1042 com vencimento daqui a 5 dias")

    assert paused.reply.status == "awaiting_approval"
    assert "R$ 3.480,00" in paused.reply.message
    assert "de 13/03/2026 para 15/03/2026" in paused.reply.message
    assert paused.nodes[-2:] == ["evaluate_policy", "request_approval"]
    assert services.executions == {}

    done = await decide(conversation, services, "approved")

    assert done.nodes == [
        "await_approval",
        "revalidate_action",
        "execute_action",
        "compose_response",
        "persist_memory",
    ]
    assert done.reply.status == "completed"
    assert done.reply.message.startswith("Pronto")
    assert len(services.executions) == 1
    assert await conversation.pending_approval() is None


async def test_j4_waits_for_an_operator_who_becomes_the_actor(
    start: Start, triage: MakeTriage, services: InMemoryDomainServices
) -> None:
    conversation = start([triage(Intent.ACCESS)], specialist=[SEATS])
    paused = await conversation.send("Aumente nossas licenças de 50 para 80")
    assert "aprovação da nossa equipe" in paused.reply.message
    assert (paused.state.get("policy") or {})["risk"] == "R3"

    done = await decide(conversation, services, "approved", by=OPERATOR)

    assert "de 50 para 80" in done.reply.message
    [execution] = services.executions.values()
    assert execution.details["actor_id"] == str(OPERATOR)


async def test_j5_cancellation_is_never_executed(
    start: Start, triage: MakeTriage, services: InMemoryDomainServices
) -> None:
    conversation = start([triage(Intent.ACCESS)], specialist=[CANCEL])

    result = await conversation.send("Quero cancelar o contrato")

    handoff = result.state.get("handoff")
    assert handoff is not None
    assert handoff["code"] == "E3"
    assert handoff["proposal"]["action"]["type"] == "cancel_contract"
    assert "R4 (CANCEL_CONTRACT)" in services.tickets[0].summary
    assert services.executions == {}
    assert services.approvals == {}


async def test_rejection_by_the_operator_informs_the_customer(
    start: Start, triage: MakeTriage, services: InMemoryDomainServices
) -> None:
    conversation = start([triage(Intent.ACCESS)], specialist=[SEATS])
    await conversation.send("Aumente nossas licenças de 50 para 80")

    done = await decide(
        conversation, services, "rejected", by=OPERATOR, reason="Há faturas vencidas"
    )

    assert done.reply.status == "completed"
    assert "não aprovou" in done.reply.message
    assert "Há faturas vencidas" in done.reply.message
    assert services.executions == {}
    assert services.tickets == []  # rejeição não escala


async def test_expiration_escalates_without_executing(
    start: Start, triage: MakeTriage, services: InMemoryDomainServices
) -> None:
    conversation = start([triage(Intent.BILLING)], specialist=[reissue()])
    await conversation.send("Preciso da 1042 com vencimento daqui a 5 dias")

    done = await decide(conversation, services, "expired", by=None)

    handoff = done.state.get("handoff")
    assert handoff is not None
    assert handoff["code"] == "E9"
    assert "prazo" in done.reply.message
    assert services.executions == {}


async def test_permission_comes_before_risk(
    start: Start, triage: MakeTriage, services: InMemoryDomainServices
) -> None:
    conversation = start([triage(Intent.ACCESS)], specialist=[SEATS])
    conversation.context = replace(conversation.context, role=UserRole.CUSTOMER_USER)

    result = await conversation.send("Aumente nossas licenças de 50 para 80")

    assert "administrador" in result.reply.message
    assert result.state.get("policy") is None
    assert services.approvals == {}


async def test_impossible_action_is_explained_instead_of_approved(
    start: Start, triage: MakeTriage, services: InMemoryDomainServices
) -> None:
    conversation = start([triage(Intent.BILLING)], specialist=[reissue(number="1040")])  # paga

    result = await conversation.send("Segunda via da 1040")

    assert "não está em aberto" in result.reply.message
    assert services.approvals == {}


async def test_new_message_does_not_discard_a_pending_approval(
    start: Start, triage: MakeTriage, services: InMemoryDomainServices
) -> None:
    conversation = start([triage(Intent.BILLING)], specialist=[reissue()])
    await conversation.send("Preciso da 1042 com vencimento daqui a 5 dias")

    with pytest.raises(ApprovalPending):
        await conversation.send("Quais faturas estão em aberto?")

    assert (await decide(conversation, services, "approved")).reply.message.startswith("Pronto")


@pytest.mark.parametrize(
    "answer",
    ["sim", {"decision": "talvez"}, {"decision": "approved", "decided_by": None}, {}],
    ids=["texto", "valor", "sem-autor", "vazia"],
)
async def test_malformed_decision_keeps_the_pause(
    start: Start, triage: MakeTriage, services: InMemoryDomainServices, answer: Any
) -> None:
    """Teste obrigatório 4."""
    conversation = start([triage(Intent.BILLING)], specialist=[reissue()])
    await conversation.send("Preciso da 1042 com vencimento daqui a 5 dias")
    snapshot = await conversation.graph.aget_state(conversation.config)

    with pytest.raises(ValidationError):
        await conversation.graph.ainvoke(
            Command(resume={snapshot.interrupts[0].id: answer}),
            conversation.config,
            context=conversation.context,
        )

    assert services.executions == {}
    assert (await decide(conversation, services, "approved")).reply.message.startswith("Pronto")


@pytest.mark.parametrize("recorded", [None, "rejected"], ids=["pendente", "rejeitada"])
async def test_resume_without_a_recorded_approval_does_not_execute(
    start: Start,
    triage: MakeTriage,
    services: InMemoryDomainServices,
    recorded: Outcome | None,
) -> None:
    """A decisão que chega ao grafo não basta: vale a que está gravada."""
    conversation = start([triage(Intent.ACCESS)], specialist=[SEATS])
    await conversation.send("Aumente nossas licenças de 50 para 80")
    pending = await conversation.pending_approval()
    assert pending is not None

    if recorded is not None:
        services.record_decision(
            pending.approval_id, ApprovalDecision(decision=recorded, decided_by=OPERATOR)
        )

    forged = ApprovalDecision(decision="approved", decided_by=OPERATOR)
    result = await conversation.resume(pending.approval_id, forged)

    assert services.executions == {}
    assert (result.state.get("handoff") or {})["code"] == "E6"


async def test_decision_for_another_approval_is_not_delivered(
    start: Start, triage: MakeTriage
) -> None:
    conversation = start([triage(Intent.BILLING)], specialist=[reissue()])
    await conversation.send("Preciso da 1042 com vencimento daqui a 5 dias")

    result = await conversation.resume(
        uuid4(), ApprovalDecision(decision="approved", decided_by=USER)
    )

    assert result.nodes == []
    assert await conversation.pending_approval() is not None


def _seats_became_60(services: InMemoryDomainServices) -> None:
    contract = services.contracts[TENANT]
    services.contracts[TENANT] = ContractSummary(
        **{
            **contract.model_dump(),
            "modules": (LicenseModule(code="FIN", name="Financeiro", seats=60),),
        }
    )


def _requester(services: InMemoryDomainServices, **change: Any) -> None:
    services.users[TENANT] = [
        u.model_copy(update=change) if u.id == USER else u for u in services.users[TENANT]
    ]


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (_seats_became_60, "conditions_changed"),
        (lambda s: s.contracts.clear(), "contract_not_found"),
        (lambda s: _requester(s, role=UserRole.CUSTOMER_USER), "permission_denied"),
        (lambda s: _requester(s, status=UserStatus.DISABLED), "permission_denied"),
    ],
    ids=["dados", "contrato", "papel", "usuario-desativado"],
)
async def test_changes_during_the_pause_void_the_approval(
    start: Start,
    triage: MakeTriage,
    services: InMemoryDomainServices,
    change: Callable[[InMemoryDomainServices], None],
    code: str,
) -> None:
    conversation = start([triage(Intent.ACCESS)], specialist=[SEATS])
    await conversation.send("Aumente nossas licenças de 50 para 80")
    change(services)

    result = await decide(conversation, services, "approved", by=OPERATOR)

    assert (result.state.get("action_refusal") or {})["code"] == code
    assert result.reply.status == "completed"
    assert services.executions == {}


async def test_transient_failure_is_retried(
    start: Start,
    triage: MakeTriage,
    services: InMemoryDomainServices,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original, attempts = services.execute_action, 0

    async def flaky(*args: Any, **kwargs: Any) -> ExecutionResult:
        nonlocal attempts
        attempts += 1
        result = await original(*args, **kwargs)
        if attempts == 1:
            raise ConnectionError("caiu depois de gravar")
        return result

    monkeypatch.setattr(services, "execute_action", flaky)
    conversation = start([triage(Intent.BILLING)], specialist=[reissue()])
    await conversation.send("Preciso da 1042 com vencimento daqui a 5 dias")

    result = await decide(conversation, services, "approved")

    assert result.reply.message.startswith("Pronto")
    assert (result.state.get("execution") or {})["replayed"] is True
    assert len(services.executions) == 1


async def test_definitive_failure_goes_to_a_human(
    start: Start,
    triage: MakeTriage,
    services: InMemoryDomainServices,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(*_: Any, **__: Any) -> ExecutionResult:
        raise ConnectionError("banco fora")

    monkeypatch.setattr(services, "execute_action", broken)
    conversation = start([triage(Intent.BILLING)], specialist=[reissue()])
    await conversation.send("Preciso da 1042 com vencimento daqui a 5 dias")

    result = await decide(conversation, services, "approved")

    assert (result.state.get("handoff") or {})["code"] == "E6"
    assert "Pronto" not in result.reply.message


async def test_low_risk_action_runs_without_approval(
    start: Start, triage: MakeTriage, services: InMemoryDomainServices
) -> None:
    """R1. Nenhum especialista propõe open_ticket hoje, então a proposta entra pelo estado."""
    conversation = start([])
    draft = ActionDraft(
        action=OpenTicket(type="open_ticket", subject="Dúvida", description="d"), justification="j"
    )
    proposal = ActionProposal.from_draft(draft, thread_id=conversation.thread_id, turn_id="1")
    await conversation.graph.aupdate_state(
        conversation.config,
        {
            "turn_id": "1",
            "route": "evaluate_policy",
            "specialist_result": {"kind": "proposal", "proposal": proposal.model_dump(mode="json")},
        },
        as_node="access_agent",
    )

    async for _ in conversation.graph.astream(
        None, conversation.config, context=conversation.context
    ):
        pass

    assert list(services.executions) == [proposal.proposal_id]
    assert services.approvals == {}


async def test_next_turn_starts_clean_after_an_approval(
    start: Start, triage: MakeTriage, services: InMemoryDomainServices
) -> None:
    """Teste obrigatório 5, para os campos desta fase."""
    reset = tool_call(
        "propose_reset_user_access", target_user_id=str(LOCKED_USER), justification="Pedido"
    )
    conversation = start(
        [triage(Intent.ACCESS), triage(Intent.OUT_OF_SCOPE)],
        specialist=[reset],
    )
    await conversation.send("Desbloqueie a Carla")
    await decide(conversation, services, "approved")

    result = await conversation.send("Qual a previsão do tempo?")

    for field in (
        "policy", "action_preview", "approval", "approval_decision", "action_refusal", "execution"
    ):  # fmt: skip
        assert result.state.get(field) is None
