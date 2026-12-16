"""O grafo com os serviços reais: o handoff vira um ticket no Postgres."""

from collections.abc import Awaitable, Callable

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from self_service_agent.contracts.triage import Intent, TriageResult
from self_service_agent.domain.models import TicketKind, TicketPriority, UserRole
from self_service_agent.graph.builder import build_graph
from self_service_agent.graph.conversation import Conversation
from self_service_agent.graph.state import SupportContext
from self_service_agent.infra.db import Sessions
from self_service_agent.infra.repositories import ConversationRepository, TicketRepository
from self_service_agent.infra.seed import seed_id
from self_service_agent.infra.services import PostgresDomainServices
from self_service_agent.llm.fake import FakeLLMGateway
from self_service_agent.rag.search import InMemoryKnowledgeBase

pytestmark = pytest.mark.integration

Count = Callable[..., Awaitable[int]]
AURORA = seed_id("tenant", "aurora")


async def test_handoff_creates_a_ticket_in_the_tenant(sessions: Sessions, count: Count) -> None:
    sensitive = TriageResult(
        intent=Intent.SENSITIVE,
        secondary_intents=[],
        confidence=0.95,
        summary="Cliente relata possível vazamento de dados",
        clarifying_question=None,
    )
    context = SupportContext(
        tenant_id=AURORA,
        user_id=seed_id("user", "ana.souza"),
        role=UserRole.CUSTOMER_ADMIN,
        llm=FakeLLMGateway({"triage": [sensitive]}),
        services=PostgresDomainServices(sessions),
        kb=InMemoryKnowledgeBase(),
    )
    async with sessions.begin() as session:
        conversation_id = await ConversationRepository(session).create(
            tenant_id=AURORA, user_id=context.user_id
        )
    conversation = Conversation(build_graph(InMemorySaver()), context, str(conversation_id))

    result = await conversation.send("Acho que nossos dados vazaram")

    assert result.reply.status == "handed_off"
    async with sessions() as session:
        [ticket] = await TicketRepository(session).list(tenant_id=AURORA)
    assert (ticket.kind, ticket.priority) == (TicketKind.HANDOFF, TicketPriority.URGENT)
    assert ticket.subject == "[E2] Cliente relata possível vazamento de dados"
    assert "Motivo: Assunto jurídico ou de segurança" in ticket.summary
    assert await count("tickets", f"tenant_id <> '{AURORA}'") == 0
