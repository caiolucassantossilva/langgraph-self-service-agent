"""Checkpointer e Store no Postgres: reinício, isolamento, expiração e time travel."""

from collections.abc import AsyncIterator, Iterable
from typing import Any
from uuid import UUID, uuid4

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.store.postgres.aio import AsyncPostgresStore

from self_service_agent.contracts.memory import MemoryDraft, Preferences
from self_service_agent.contracts.triage import Intent, TriageResult
from self_service_agent.domain.models import UserRole
from self_service_agent.domain.services import InMemoryDomainServices
from self_service_agent.graph.builder import build_graph
from self_service_agent.graph.conversation import Conversation
from self_service_agent.graph.state import SupportContext
from self_service_agent.infra.db import Sessions
from self_service_agent.infra.persistence import Persistence, open_persistence
from self_service_agent.infra.repositories import ConversationRepository
from self_service_agent.infra.seed import seed_id
from self_service_agent.llm.fake import FakeLLMGateway, Reply
from self_service_agent.llm.gateway import Alias
from self_service_agent.memory.store import CustomerMemory
from self_service_agent.rag.search import InMemoryKnowledgeBase

pytestmark = pytest.mark.integration

AURORA = seed_id("tenant", "aurora")
ROTA_NORTE = seed_id("tenant", "rota-norte")


def triage(intent: Intent) -> TriageResult:
    return TriageResult(
        intent=intent,
        secondary_intents=[],
        confidence=0.9,
        summary=f"Pedido de {intent.value}",
        clarifying_question="Qual fatura?" if intent is Intent.UNCLEAR else None,
    )


def draft(**values: Any) -> MemoryDraft:
    empty: dict[str, Any] = {
        "language": None,
        "response_style": None,
        "product_focus": None,
        "forget": [],
    }
    return MemoryDraft.model_validate(empty | values)


def context(
    llm: dict[Alias, Iterable[Reply]], services: InMemoryDomainServices, user_id: UUID
) -> SupportContext:
    return SupportContext(
        tenant_id=AURORA,
        user_id=user_id,
        role=UserRole.CUSTOMER_ADMIN,
        llm=FakeLLMGateway(llm),
        services=services,
        kb=InMemoryKnowledgeBase(),
    )


@pytest.fixture
async def persistence(database_url: str) -> AsyncIterator[Persistence]:
    async with open_persistence(database_url, memory_ttl_days=30) as opened:
        await opened.setup()
        yield opened


async def test_setup_can_run_again(persistence: Persistence) -> None:
    await persistence.setup()


async def test_conversation_and_memory_survive_a_restart(
    persistence: Persistence, database_url: str
) -> None:
    services, user, thread = InMemoryDomainServices(), uuid4(), str(uuid4())
    before = context(
        {"triage": [triage(Intent.PREFERENCES), triage(Intent.UNCLEAR)],
         "memory": [draft(response_style="concise")]},
        services,
        user,
    )  # fmt: skip
    first = Conversation(build_graph(persistence.checkpointer, persistence.store), before, thread)
    await first.send("Prefiro respostas curtas")
    await first.send("a fatura")

    # Outro pool e outro grafo: nada do processo anterior é reaproveitado.
    after = context(
        {
            "triage": [triage(Intent.BILLING)],
            "specialist": [{"role": "assistant", "content": "Ok"}],
        },
        services,
        user,
    )
    async with open_persistence(database_url, memory_ttl_days=30) as reopened:
        graph = build_graph(reopened.checkpointer, reopened.store)
        result = await Conversation(graph, after, thread).send("a 1042")

    history = result.state.get("messages", [])
    assert history[0]["content"] == "Prefiro respostas curtas"
    assert len(history) == 6
    assert result.reply.message == "Ok"
    assert isinstance(after.llm, FakeLLMGateway)
    assert "respostas curtas" in after.llm.calls[-1].messages[0]["content"]


async def test_memory_is_isolated_and_deleted_in_postgres(persistence: Persistence) -> None:
    ana, bruno = uuid4(), uuid4()
    memory = CustomerMemory(persistence.store, tenant_id=AURORA, user_id=ana)
    await memory.apply(draft(language="en", product_focus="FIS"))

    for tenant, user in ((AURORA, bruno), (ROTA_NORTE, ana)):
        other = CustomerMemory(persistence.store, tenant_id=tenant, user_id=user)
        assert (await other.load(max_issues=3)).preferences == Preferences()

    await memory.apply(draft(forget=["all"]))
    async with persistence.checkpointer._cursor() as cursor:
        await cursor.execute("SELECT count(*) AS n FROM store WHERE prefix LIKE %s", (f"%{ana}%",))
        row = await cursor.fetchone()
    assert row is not None
    assert row["n"] == 0


async def test_expired_memory_is_not_read_even_before_the_cleanup(
    persistence: Persistence,
) -> None:
    memory = CustomerMemory(persistence.store, tenant_id=AURORA, user_id=(user := uuid4()))
    await memory.apply(draft(language="en"))
    async with persistence.checkpointer._cursor() as cursor:
        await cursor.execute(
            "SELECT ttl_minutes, expires_at > now() + interval '29 days' AS ok FROM store "
            "WHERE prefix LIKE %s",
            (f"%{user}%",),
        )
        row = await cursor.fetchone()
        assert row == {"ttl_minutes": 30 * 24 * 60, "ok": True}
        await cursor.execute(
            "UPDATE store SET expires_at = now() - interval '1 minute' WHERE prefix LIKE %s",
            (f"%{user}%",),
        )

    assert (await memory.load(max_issues=3)).preferences == Preferences()
    assert isinstance(persistence.store, AsyncPostgresStore)
    assert await persistence.store.sweep_ttl() >= 1


async def test_time_travel_replays_from_an_earlier_checkpoint(persistence: Persistence) -> None:
    """Estudo: reexecutar cria outro ramo, e os efeitos dos nós seguintes se repetem."""
    services = InMemoryDomainServices()
    graph = build_graph(persistence.checkpointer, persistence.store)
    human = context({"triage": [triage(Intent.HUMAN_REQUEST)]}, services, uuid4())
    conversation = Conversation(graph, human, str(uuid4()))
    await conversation.send("Quero falar com uma pessoa")

    points = await conversation.checkpoints()
    assert points[0].next_nodes == ()  # o mais recente: turno terminado
    before_handoff = next(p for p in points if p.next_nodes == ("handoff",))

    config: RunnableConfig = {
        "configurable": {
            "thread_id": conversation.thread_id,
            "checkpoint_id": before_handoff.checkpoint_id,
        }
    }
    nodes = [
        node
        async for update in graph.astream(None, config, context=human, stream_mode="updates")
        for node in update
    ]

    assert nodes == ["handoff", "compose_response", "persist_memory"]  # a triagem não se repete
    assert len(services.tickets) == 2  # por isso a Fase 6 exige execução idempotente
    assert len(await conversation.checkpoints()) > len(points)


async def test_only_the_owner_finds_the_conversation(sessions: Sessions) -> None:
    ana, bruno = seed_id("user", "ana.souza"), seed_id("user", "bruno.lima")
    async with sessions.begin() as session:
        repository = ConversationRepository(session)
        conversation_id = await repository.create(tenant_id=AURORA, user_id=ana)

        async def visible(tenant_id: UUID, user_id: UUID) -> bool:
            return await repository.belongs_to(
                tenant_id=tenant_id, user_id=user_id, conversation_id=conversation_id
            )

        assert await visible(AURORA, ana)
        assert not await visible(AURORA, bruno)
        assert not await visible(ROTA_NORTE, ana)
