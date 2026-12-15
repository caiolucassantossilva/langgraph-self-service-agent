"""Grafo com FakeLLMGateway, serviços em memória e InMemorySaver: sem rede nem banco."""

from collections.abc import Callable
from uuid import UUID

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from self_service_agent.contracts.triage import Intent, TriageResult
from self_service_agent.domain.models import UserRole
from self_service_agent.domain.services import InMemoryDomainServices
from self_service_agent.graph.builder import build_graph
from self_service_agent.graph.conversation import Conversation
from self_service_agent.graph.state import SupportContext
from self_service_agent.llm.fake import FakeLLMGateway, Reply
from self_service_agent.policy.limits import TurnLimits

TENANT = UUID("00000000-0000-4000-8000-000000000001")
USER = UUID("00000000-0000-4000-8000-000000000002")

Start = Callable[..., Conversation]
MakeTriage = Callable[..., TriageResult]


@pytest.fixture
def services() -> InMemoryDomainServices:
    return InMemoryDomainServices()


@pytest.fixture
def start(services: InMemoryDomainServices) -> Start:
    """Abre uma conversa com as respostas da triagem na ordem dada.

    O gateway falso falha se o grafo chamar o modelo mais vezes do que o roteiro prevê.
    """
    graph = build_graph(InMemorySaver())

    def make(replies: list[Reply], *, limits: TurnLimits | None = None) -> Conversation:
        context = SupportContext(
            tenant_id=TENANT,
            user_id=USER,
            role=UserRole.CUSTOMER_ADMIN,
            llm=FakeLLMGateway({"triage": replies}),
            services=services,
            limits=limits or TurnLimits(),
        )
        return Conversation(graph, context)

    return make


@pytest.fixture
def triage() -> MakeTriage:
    def make(
        intent: Intent,
        *,
        confidence: float = 0.9,
        secondary: tuple[Intent, ...] = (),
        question: str | None = None,
    ) -> TriageResult:
        return TriageResult(
            intent=intent,
            secondary_intents=list(secondary),
            confidence=confidence,
            summary=f"Pedido de {intent.value}",
            clarifying_question=question,
        )

    return make
