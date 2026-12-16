"""Grafo com FakeLLMGateway, serviços em memória e InMemorySaver: sem rede nem banco."""

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from self_service_agent.contracts.triage import Intent, TriageResult
from self_service_agent.domain.models import (
    ContractStatus,
    ContractSummary,
    Invoice,
    InvoiceStatus,
    LicenseModule,
    UserAccess,
    UserRole,
    UserStatus,
)
from self_service_agent.domain.services import InMemoryDomainServices
from self_service_agent.graph.builder import build_graph
from self_service_agent.graph.conversation import Conversation
from self_service_agent.graph.state import SupportContext
from self_service_agent.llm.fake import FakeLLMGateway, Reply
from self_service_agent.policy.limits import TurnLimits
from self_service_agent.rag.articles import parse_article
from self_service_agent.rag.search import InMemoryKnowledgeBase

TENANT = UUID("00000000-0000-4000-8000-000000000001")
OTHER_TENANT = UUID("00000000-0000-4000-8000-000000000009")
USER = UUID("00000000-0000-4000-8000-000000000002")
LOCKED_USER = UUID("00000000-0000-4000-8000-000000000003")
CONTRACT = UUID("00000000-0000-4000-8000-000000000004")
TODAY = date(2026, 3, 10)

Start = Callable[..., Conversation]
MakeTriage = Callable[..., TriageResult]

FISCAL_ARTICLE = parse_article(
    """---
slug: fechamento-fiscal-mensal
title: Como fazer o fechamento fiscal mensal
module: FIS
---
## Passo a passo

Acesse Fiscal > Fechamento > Fechamento mensal, pré-valide e clique em Fechar período.
"""
)


def _invoice(number: str, amount: str, due: date, status: InvoiceStatus) -> Invoice:
    return Invoice(
        id=UUID(int=int(number)),
        number=number,
        amount=Decimal(amount),
        credited=Decimal(0),
        issued_on=due.replace(day=1),
        due_date=due,
        status=status,
    )


@pytest.fixture
def services() -> InMemoryDomainServices:
    return InMemoryDomainServices(
        invoices={
            TENANT: [
                _invoice("1042", "3480.00", date(2026, 3, 13), InvoiceStatus.OPEN),
                _invoice("1041", "2100.00", date(2026, 2, 10), InvoiceStatus.OPEN),
                _invoice("1040", "1990.00", date(2026, 1, 10), InvoiceStatus.PAID),
            ],
            # Mesmo número em outro cliente: não pode aparecer para TENANT.
            OTHER_TENANT: [_invoice("1042", "12950.00", date(2026, 1, 24), InvoiceStatus.PAID)],
        },
        users={
            TENANT: [
                UserAccess(
                    id=USER,
                    name="Ana Souza",
                    email="ana@example.com",
                    role=UserRole.CUSTOMER_ADMIN,
                    status=UserStatus.ACTIVE,
                ),
                UserAccess(
                    id=LOCKED_USER,
                    name="Carla Dias",
                    email="carla@example.com",
                    role=UserRole.CUSTOMER_USER,
                    status=UserStatus.LOCKED,
                ),
            ]
        },
        contracts={
            TENANT: ContractSummary(
                id=CONTRACT,
                number="CT-001",
                status=ContractStatus.ACTIVE,
                starts_on=date(2024, 9, 1),
                modules=(LicenseModule(code="FIN", name="Financeiro", seats=50),),
            )
        },
    )


@pytest.fixture
def kb() -> InMemoryKnowledgeBase:
    return InMemoryKnowledgeBase([FISCAL_ARTICLE])


@pytest.fixture
def start(services: InMemoryDomainServices, kb: InMemoryKnowledgeBase) -> Start:
    """Abre uma conversa com as respostas roteirizadas do modelo, na ordem dada.

    As conversas de um mesmo teste compartilham o grafo, e portanto a memória.
    `replies` são as da triagem; `specialist`, as dos especialistas. O gateway falso
    falha se o grafo chamar o modelo mais vezes do que o roteiro prevê.
    """
    graph = build_graph(InMemorySaver())

    def make(
        replies: list[Reply],
        *,
        specialist: list[Reply] | None = None,
        memory: list[Reply] | None = None,
        user_id: UUID = USER,
        tenant_id: UUID = TENANT,
        limits: TurnLimits | None = None,
    ) -> Conversation:
        context = SupportContext(
            tenant_id=tenant_id,
            user_id=user_id,
            role=UserRole.CUSTOMER_ADMIN,
            llm=FakeLLMGateway(
                {"triage": replies, "specialist": specialist or [], "memory": memory or []}
            ),
            services=services,
            kb=kb,
            limits=limits or TurnLimits(),
            today=lambda: TODAY,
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
