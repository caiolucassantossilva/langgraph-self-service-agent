"""Aprovações no Postgres: reinício, disputa, isolamento, prazo e reconciliação."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from self_service_agent.application.approval_flow import ApprovalFlow
from self_service_agent.application.bootstrap import ContextBuilder
from self_service_agent.contracts.approval import ApprovalRequest
from self_service_agent.contracts.triage import Intent, TriageResult
from self_service_agent.domain.errors import (
    ApprovalAlreadyDecided,
    ApprovalError,
    ApprovalExpired,
    ApprovalForbidden,
    ApprovalNotFound,
    PayloadMismatch,
)
from self_service_agent.graph import builder
from self_service_agent.graph.builder import build_graph
from self_service_agent.graph.conversation import Conversation, TurnResult
from self_service_agent.graph.state import SupportContext
from self_service_agent.infra.approvals import ApprovalService
from self_service_agent.infra.db import Sessions, create_engine, create_sessions
from self_service_agent.infra.persistence import open_persistence
from self_service_agent.infra.repositories import ContractRepository, ConversationRepository
from self_service_agent.infra.seed import seed_id
from self_service_agent.infra.services import PostgresDomainServices
from self_service_agent.llm.fake import FakeLLMGateway
from self_service_agent.llm.gateway import Message
from self_service_agent.rag.search import InMemoryKnowledgeBase

pytestmark = pytest.mark.integration

Count = Callable[..., Awaitable[int]]
TODAY = date(2026, 3, 10)  # a data do seed de teste
AURORA = seed_id("tenant", "aurora")
ANA = seed_id("user", "ana.souza")  # administradora, solicitante
BRUNO = seed_id("user", "bruno.lima")  # mesmo cliente
FABIO = seed_id("user", "fabio.nunes")  # administrador de outro cliente
PAULA, RAFAEL = seed_id("user", "paula.viana"), seed_id("user", "rafael.torres")


def call(name: str, arguments: str) -> Message:
    function = {"name": name, "arguments": arguments}
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [{"id": "c1", "type": "function", "function": function}],
    }


SEATS = call(
    "propose_change_license_seats",
    '{"module_code": "FIN", "new_quantity": 80, "justification": "Pedido"}',
)
REISSUE = call(
    "propose_reissue_invoice",
    '{"invoice_number": "1042", "new_due_date": "2026-03-15", "justification": "Pedido"}',
)


def triage(intent: Intent) -> TriageResult:
    return TriageResult(
        intent=intent,
        secondary_intents=[],
        confidence=0.9,
        summary="Pedido",
        clarifying_question=None,
    )


class ProcessDied(BaseException):
    """Não é Exception: nenhum tratamento de erro do grafo a segura."""


class Clock:
    def __init__(self) -> None:
        self.offset = timedelta()

    def __call__(self) -> datetime:
        return datetime.now(UTC) + self.offset


class Process:
    """Um processo: engine, pool e grafo próprios. Sem modelo, pois a retomada não usa."""

    def __init__(self, sessions: Sessions, flow: ApprovalFlow, graph: Any, contexts: Any) -> None:
        self.sessions, self.flow, self.graph, self.contexts = sessions, flow, graph, contexts


@asynccontextmanager
async def process(
    database_url: str, clock: Clock, replies: dict[Any, Any] | None = None
) -> AsyncIterator[Process]:
    engine = create_engine(database_url)
    sessions = create_sessions(engine)
    build = ContextBuilder(sessions, FakeLLMGateway(replies or {}), InMemoryKnowledgeBase())

    async def contexts(tenant_id: UUID, user_id: UUID) -> SupportContext:
        return replace(
            await build(tenant_id, user_id),
            services=PostgresDomainServices(sessions, today=lambda: TODAY),
            today=lambda: TODAY,
            now=clock,
        )

    async with open_persistence(database_url, memory_ttl_days=1) as persistence:
        await persistence.setup()
        graph = build_graph(persistence.checkpointer, persistence.store)
        flow = ApprovalFlow(graph, ApprovalService(sessions, now=clock), contexts)
        yield Process(sessions, flow, graph, contexts)
    await engine.dispose()


@pytest.fixture
def clock() -> Clock:
    return Clock()


Pause = Callable[..., Awaitable[tuple[ApprovalRequest, UUID]]]


@pytest.fixture
def pause(sessions: Sessions, database_url: str, clock: Clock) -> Pause:
    """Leva uma conversa da Ana até a pausa e encerra o processo que a conduzia."""

    async def run(reply: Message = SEATS) -> tuple[ApprovalRequest, UUID]:
        intent = Intent.ACCESS if reply is SEATS else Intent.BILLING
        replies = {"triage": [triage(intent)], "specialist": [reply]}
        async with process(database_url, clock, replies) as first:
            async with first.sessions.begin() as session:
                conversation_id = await ConversationRepository(session).create(
                    tenant_id=AURORA, user_id=ANA
                )
            conversation = Conversation(
                first.graph, await first.contexts(AURORA, ANA), str(conversation_id)
            )
            result = await conversation.send("Pedido da Ana")
            assert result.reply.status == "awaiting_approval"
            pending = await conversation.pending_approval()
        assert pending is not None
        return pending, conversation_id

    return run


async def approve(running: Process, request: ApprovalRequest, actor: UUID) -> TurnResult | None:
    return await running.flow.decide(
        request.approval_id,
        actor_id=actor,
        decision="approved",
        payload_hash=request.proposal.payload_hash,
    )


async def seats_of(sessions: Sessions) -> int:
    async with sessions() as session:
        contract = await ContractRepository(session).get_active(tenant_id=AURORA)
    assert contract is not None
    module = contract.module("FIN")
    assert module is not None
    return module.seats


async def test_restart_during_the_pause_and_approve(
    pause: Pause, database_url: str, clock: Clock, sessions: Sessions, count: Count
) -> None:
    """Teste obrigatório 1, com a J4."""
    request, _ = await pause()
    assert await seats_of(sessions) == 50

    async with process(database_url, clock) as restarted:
        result = await approve(restarted, request, PAULA)

    assert result is not None
    assert "de 50 para 80" in result.reply.message
    assert await seats_of(sessions) == 80
    assert await count("action_executions", f"actor_id = '{PAULA}'") == 1
    assert await count("approvals", "status = 'approved' AND resumed_at IS NOT NULL") == 1
    for event in ("approval_requested", "approval_approved", "action_succeeded"):
        assert await count("audit_events", f"event_type = '{event}'") == 1


async def test_j3_confirmation_after_a_restart(
    pause: Pause, database_url: str, clock: Clock, count: Count
) -> None:
    request, _ = await pause(REISSUE)

    async with process(database_url, clock) as restarted:
        with pytest.raises(ApprovalForbidden):
            await approve(restarted, request, PAULA)  # operador não confirma pelo cliente
        result = await approve(restarted, request, ANA)

    assert result is not None
    assert result.reply.message.startswith("Pronto")
    assert await count("invoices", "number = '1042' AND due_date = '2026-03-15'") == 1


async def test_simultaneous_decisions_execute_once(
    pause: Pause, database_url: str, clock: Clock, count: Count
) -> None:
    """Teste obrigatório 2: dois operadores, em processos diferentes."""
    request, _ = await pause()

    async with process(database_url, clock) as one, process(database_url, clock) as two:
        outcomes = await asyncio.gather(
            approve(one, request, PAULA),
            approve(two, request, RAFAEL),
            approve(one, request, RAFAEL),
            approve(two, request, PAULA),
            return_exceptions=True,
        )

    assert sum(isinstance(o, TurnResult) for o in outcomes) == 1
    assert sum(isinstance(o, ApprovalAlreadyDecided) for o in outcomes) == 3
    assert await count("action_executions") == 1


async def test_simultaneous_resumes_run_the_graph_once(
    pause: Pause, database_url: str, clock: Clock, count: Count
) -> None:
    """Uma expiração abre ticket, que não é idempotente: só um processo pode retomar."""
    request, _ = await pause()
    clock.offset = timedelta(hours=25)

    async with process(database_url, clock) as one, process(database_url, clock) as two:
        await one.flow._approvals.expire_due()
        results = await asyncio.gather(
            *(p.flow.resume(request.approval_id) for p in (one, two, one, two))
        )

    assert sum(r is not None for r in results) == 1
    assert await count("tickets") == 1


@pytest.mark.parametrize(
    ("actor", "error"),
    [
        (ANA, ApprovalForbidden),  # segregação: quem pediu não aprova um R3
        (BRUNO, ApprovalForbidden),
        (FABIO, ApprovalNotFound),  # outro cliente nem sabe que existe
        (uuid4(), ApprovalNotFound),
    ],
    ids=["solicitante", "mesmo-cliente", "outro-cliente", "desconhecido"],
)
async def test_who_cannot_decide(
    pause: Pause, database_url: str, clock: Clock, count: Count, actor: UUID,
    error: type[ApprovalError],
) -> None:  # fmt: skip
    """Teste obrigatório 6, para as aprovações."""
    request, _ = await pause()

    async with process(database_url, clock) as running:
        with pytest.raises(error) as refused:
            await approve(running, request, actor)
        with pytest.raises(ApprovalNotFound) as missing:
            await running.flow.decide(
                uuid4(), actor_id=FABIO, decision="approved", payload_hash="x"
            )

    if error is ApprovalNotFound:  # a mensagem não revela a diferença
        assert str(refused.value) == str(missing.value)
    assert await count("approvals", "status = 'pending'") == 1
    assert await count("action_executions") == 0


async def test_deactivated_operator_cannot_decide(
    pause: Pause, database_url: str, clock: Clock, sessions: Sessions
) -> None:
    request, _ = await pause()
    async with sessions.begin() as session:
        await session.execute(
            text("UPDATE users SET status = 'disabled' WHERE id = :id"), {"id": PAULA}
        )

    async with process(database_url, clock) as running:
        with pytest.raises(ApprovalNotFound):
            await approve(running, request, PAULA)


async def test_decision_requires_the_hash_of_what_was_shown(
    pause: Pause, database_url: str, clock: Clock, count: Count
) -> None:
    request, _ = await pause()

    async with process(database_url, clock) as running:
        with pytest.raises(PayloadMismatch):
            await running.flow.decide(
                request.approval_id, actor_id=PAULA, decision="approved", payload_hash="sha256:x"
            )

    assert await count("approvals", "status = 'pending'") == 1


async def test_late_approval_expires_and_informs_the_customer(
    pause: Pause, database_url: str, clock: Clock, sessions: Sessions, count: Count
) -> None:
    request, conversation_id = await pause()
    clock.offset = timedelta(hours=24, minutes=1)

    async with process(database_url, clock) as running:
        with pytest.raises(ApprovalExpired):
            await approve(running, request, PAULA)
        conversation = Conversation(
            running.graph, await running.contexts(AURORA, ANA), str(conversation_id)
        )
        assert await conversation.pending_approval() is None

    assert await seats_of(sessions) == 50
    assert await count("approvals", "status = 'expired' AND resumed_at IS NOT NULL") == 1
    assert await count("tickets", f"conversation_id = '{conversation_id}'") == 1


async def test_reconcile_resumes_a_decision_left_behind(
    pause: Pause, database_url: str, clock: Clock, sessions: Sessions
) -> None:
    """Queda entre gravar a decisão e retomar o grafo."""
    request, _ = await pause()
    await ApprovalService(sessions, now=clock).decide(
        request.approval_id,
        actor_id=PAULA,
        decision="approved",
        payload_hash=request.proposal.payload_hash,
    )
    assert await seats_of(sessions) == 50

    async with process(database_url, clock) as restarted:
        assert await restarted.flow.reconcile() == 1
        assert await restarted.flow.reconcile() == 0

    assert await seats_of(sessions) == 80


@pytest.mark.parametrize("node", ["execute_action", "compose_response"])
async def test_reconcile_finishes_a_turn_that_crashed_while_resuming(
    pause: Pause, database_url: str, clock: Clock, sessions: Sessions, count: Count, node: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    """Queda antes e depois da mutação: em nenhum caso ela se repete ou se perde."""
    request, _ = await pause()

    async def crash(*_: Any, **__: Any) -> None:
        raise ProcessDied

    with monkeypatch.context() as patch:
        patch.setattr(builder, node, crash)
        async with process(database_url, clock) as crashing:
            with pytest.raises(ProcessDied):
                await approve(crashing, request, PAULA)
    assert await count("approvals", "status = 'approved' AND resumed_at IS NULL") == 1
    assert await seats_of(sessions) == (50 if node == "execute_action" else 80)

    async with process(database_url, clock) as restarted:
        assert await restarted.flow.reconcile() == 1

    assert await seats_of(sessions) == 80
    assert await count("action_executions") == 1


async def test_repeated_request_keeps_the_first_approval(
    pause: Pause, sessions: Sessions, count: Count
) -> None:
    """O nó request_approval pode rodar de novo: o prazo original não é renovado."""
    request, conversation_id = await pause()
    again = request.model_copy(
        update={"approval_id": uuid4(), "expires_at": request.expires_at + timedelta(days=9)}
    )

    stored = await PostgresDomainServices(sessions).request_approval(
        again, tenant_id=AURORA, conversation_id=conversation_id, requester_id=ANA
    )

    assert stored == request
    assert await count("approvals") == 1
