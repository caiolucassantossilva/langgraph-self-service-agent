"""Monta o sistema com as peças reais: Postgres, modelos e base de conhecimento."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

from self_service_agent.application.approval_flow import ApprovalFlow
from self_service_agent.domain.models import UserRole
from self_service_agent.graph.builder import SupportGraph, build_graph
from self_service_agent.graph.state import SupportContext
from self_service_agent.infra.approvals import ApprovalService
from self_service_agent.infra.db import Sessions, create_engine, create_sessions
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

    def __init__(self, sessions: Sessions, llm: LLMGateway, kb: KnowledgeBase) -> None:
        self._sessions = sessions
        self._llm = llm
        self._kb = kb
        self._services = PostgresDomainServices(sessions)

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
        )


@dataclass(frozen=True)
class App:
    sessions: Sessions
    graph: SupportGraph
    make_context: ContextBuilder
    approvals: ApprovalService
    flow: ApprovalFlow


@asynccontextmanager
async def open_app(settings: Settings) -> AsyncIterator[App]:
    database_url = settings.database_url.get_secret_value()
    engine = create_engine(database_url)
    sessions = create_sessions(engine)
    embedder = LiteLLMEmbedder(
        model=settings.embedding_model,
        api_base=settings.ollama_base_url,
        on_cpu=settings.local_triage_model is not None,
    )
    try:
        async with open_persistence(
            database_url, memory_ttl_days=settings.memory_ttl_days
        ) as persistence:
            graph = build_graph(persistence.checkpointer, persistence.store)
            make_context = ContextBuilder(
                sessions,
                LiteLLMGateway.from_settings(settings),
                PostgresKnowledgeBase(sessions, embedder),
            )
            approvals = ApprovalService(sessions)
            yield App(
                sessions=sessions,
                graph=graph,
                make_context=make_context,
                approvals=approvals,
                flow=ApprovalFlow(graph, approvals, make_context),
            )
    finally:
        await engine.dispose()
