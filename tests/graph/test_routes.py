"""Cada intenção chega ao nó certo (critério de pronto da Fase 3)."""

from collections.abc import Callable

import pytest
from tests.graph.scripted import text

from self_service_agent.contracts.specialist import KnowledgeDraft
from self_service_agent.contracts.triage import Intent, TriageResult
from self_service_agent.domain.models import TicketPriority
from self_service_agent.domain.services import InMemoryDomainServices
from self_service_agent.graph.conversation import Conversation
from self_service_agent.graph.nodes.response import OUT_OF_SCOPE
from self_service_agent.graph.routing import DEFAULT_CLARIFICATION
from self_service_agent.llm.fake import Reply

Start = Callable[..., Conversation]
MakeTriage = Callable[..., TriageResult]


@pytest.mark.parametrize(
    ("intent", "node", "message", "reply"),
    [
        (
            Intent.KNOWLEDGE,
            "knowledge_agent",
            "Como faço o fechamento fiscal mensal?",
            KnowledgeDraft(grounded=True, answer="Acesse Fiscal > Fechamento.", sources=[1]),
        ),
        (Intent.BILLING, "billing_agent", "Quais faturas estão em aberto?", text("Duas.")),
        (Intent.ACCESS, "access_agent", "Quantas licenças temos?", text("50 no Financeiro.")),
    ],
)
async def test_domain_intents_reach_their_specialist(
    start: Start, triage: MakeTriage, intent: Intent, node: str, message: str, reply: Reply
) -> None:
    result = await start([triage(intent)], specialist=[reply]).send(message)

    assert result.nodes == [
        "load_context",
        "guard_input",
        "triage",
        node,
        "compose_response",
        "persist_memory",
    ]
    assert result.reply.status == "completed"


@pytest.mark.parametrize(
    ("intent", "secondary", "code", "priority"),
    [
        (Intent.HUMAN_REQUEST, (), "E1", TicketPriority.NORMAL),
        (Intent.SENSITIVE, (), "E2", TicketPriority.URGENT),
        # Sensível como intenção secundária também escala.
        (Intent.BILLING, (Intent.SENSITIVE,), "E2", TicketPriority.URGENT),
    ],
    ids=["pede-humano", "sensivel", "sensivel-secundario"],
)
async def test_escalation_intents_open_a_handoff_ticket(
    start: Start,
    triage: MakeTriage,
    services: InMemoryDomainServices,
    intent: Intent,
    secondary: tuple[Intent, ...],
    code: str,
    priority: TicketPriority,
) -> None:
    result = await start([triage(intent, secondary=secondary)]).send("Quero falar com alguém")

    assert result.nodes[-3:] == ["handoff", "compose_response", "persist_memory"]
    assert result.reply.status == "handed_off"
    handoff = result.state.get("handoff")
    assert handoff is not None
    assert handoff["code"] == code
    [ticket] = services.tickets
    assert ticket.priority is priority
    assert str(ticket.id) == handoff["ticket_id"]
    assert ticket.subject.startswith(f"[{code}]")


async def test_out_of_scope_is_answered_without_specialist(
    start: Start, triage: MakeTriage, services: InMemoryDomainServices
) -> None:
    result = await start([triage(Intent.OUT_OF_SCOPE)]).send("Qual a previsão do tempo?")

    assert result.nodes == [
        "load_context",
        "guard_input",
        "triage",
        "compose_response",
        "persist_memory",
    ]
    assert result.reply.message == OUT_OF_SCOPE
    assert not services.tickets


async def test_low_confidence_asks_for_clarification(start: Start, triage: MakeTriage) -> None:
    result = await start([triage(Intent.BILLING, confidence=0.3)]).send("a fatura")

    assert result.reply.status == "awaiting_user"
    assert result.reply.message == DEFAULT_CLARIFICATION
    assert result.state.get("clarification_count") == 1


async def test_j6_stops_after_two_clarifications(
    start: Start, triage: MakeTriage, services: InMemoryDomainServices
) -> None:
    """J6: "Não está funcionando" três vezes. Dois esclarecimentos e depois humano."""
    unclear = triage(Intent.UNCLEAR, confidence=0.2, question="O que não está funcionando?")
    conversation = start([unclear, unclear, unclear])

    first = await conversation.send("Não está funcionando")
    second = await conversation.send("Não funciona")
    third = await conversation.send("Já disse, não funciona")

    assert [first.reply.status, second.reply.status] == ["awaiting_user", "awaiting_user"]
    assert first.reply.message == "O que não está funcionando?"
    assert third.reply.status == "handed_off"
    handoff = third.state.get("handoff")
    assert handoff is not None
    assert handoff["code"] == "E4"
    assert len(services.tickets) == 1
    assert third.state.get("clarification_count") == 0  # recomeça depois do handoff


async def test_clear_answer_after_clarification_resets_the_counter(
    start: Start, triage: MakeTriage
) -> None:
    conversation = start(
        [triage(Intent.UNCLEAR, confidence=0.2), triage(Intent.BILLING)],
        specialist=[text("A segunda via está a caminho.")],
    )

    await conversation.send("Não está funcionando")
    result = await conversation.send("A segunda via da fatura 1042")

    assert "billing_agent" in result.nodes
    assert result.state.get("clarification_count") == 0
