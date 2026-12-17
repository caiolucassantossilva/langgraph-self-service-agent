"""Monta o sistema com as peças reais: Postgres, modelos e base de conhecimento."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from langgraph.store.base import BaseStore

from self_service_agent.application.approval_flow import ApprovalFlow
from self_service_agent.application.conversations import ConversationService
from self_service_agent.domain.models import UserRole
from self_service_agent.graph.builder import SupportGraph, build_graph
from self_service_agent.graph.state import SupportContext
from self_service_agent.infra.approvals import ApprovalService, utc_now
from self_service_agent.infra.db import (
    Sessions,
    create_engine,
    create_lock_engine,
    create_sessions,
)
from self_service_agent.infra.persistence import open_persistence
from self_service_agent.infra.repositories import UserRepository
from self_service_agent.infra.services import PostgresDomainServices
from self_service_agent.llm.gateway import LLMGateway
from self_service_agent.llm.litellm_gateway import LiteLLMGateway
from self_service_agent.rag.embeddings import LiteLLMEmbedder
from self_service_agent.rag.search import KnowledgeBase, PostgresKnowledgeBase
from self_service_agent.settings import Settings


class ContextBuilder:
    """Monta o contexto de um usuário, com o papel que ele tem agora no banco."""

    def __init__(
        self,
        sessions: Sessions,
        llm: LLMGateway,
        kb: KnowledgeBase,
        *,
        today: Callable[[], date] = date.today,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._sessions = sessions
        self._llm = llm
        self._kb = kb
        self._services = PostgresDomainServices(sessions, today=today)
        self._today = today
        self._now = now

    async def __call__(self, tenant_id: UUID, user_id: UUID) -> SupportContext:
        async with self._sessions() as session:
            user = await UserRepository(session).get(tenant_id=tenant_id, user_id=user_id)
        if user is None:
            raise LookupError(f"usuário {user_id} não encontrado")
        return SupportContext(
            tenant_id=tenant_id,
            user_id=user_id,
            role=UserRole(user.role),
            llm=self._llm,
            services=self._services,
            kb=self._kb,
            today=self._today,
            now=self._now,
        )


@dataclass(frozen=True)
class App:
    sessions: Sessions
    graph: SupportGraph
    make_context: ContextBuilder
    approvals: ApprovalService
    flow: ApprovalFlow
    conversations: ConversationService
    store: BaseStore


# Quanto esperar pelos turnos em andamento ao encerrar.
DRAIN_SECONDS = 20


@asynccontextmanager
async def open_app(
    settings: Settings,
    *,
    llm: LLMGateway | None = None,
    kb: KnowledgeBase | None = None,
    today: Callable[[], date] = date.today,
    now: Callable[[], datetime] = utc_now,
) -> AsyncIterator[App]:
    """Os argumentos opcionais trocam peças externas nos testes."""
    database_url = settings.database_url.get_secret_value()
    engine = create_engine(database_url)
    lock_engine = create_lock_engine(database_url)
    sessions = create_sessions(engine)
    lock_sessions = create_sessions(lock_engine)
    if kb is None:
        kb = PostgresKnowledgeBase(
            sessions,
            LiteLLMEmbedder(
                model=settings.embedding_model,
                api_base=settings.ollama_base_url,
                on_cpu=settings.local_triage_model is not None,
            ),
        )
    try:
        async with open_persistence(
            database_url, memory_ttl_days=settings.memory_ttl_days
        ) as persistence:
            graph = build_graph(persistence.checkpointer, persistence.store)
            make_context = ContextBuilder(
                sessions, llm or LiteLLMGateway.from_settings(settings), kb, today=today, now=now
            )
            approvals = ApprovalService(sessions, lock_sessions=lock_sessions, now=now)
            flow = ApprovalFlow(graph, approvals, make_context)
            conversations = ConversationService(
                sessions=sessions,
                lock_sessions=lock_sessions,
                graph=graph,
                approvals=approvals,
                flow=flow,
                make_context=make_context,
            )
            try:
                yield App(
                    sessions=sessions,
                    graph=graph,
                    make_context=make_context,
                    approvals=approvals,
                    flow=flow,
                    conversations=conversations,
                    store=persistence.store,
                )
            finally:
                await conversations.drain(DRAIN_SECONDS)
    finally:
        await lock_engine.dispose()
        await engine.dispose()
