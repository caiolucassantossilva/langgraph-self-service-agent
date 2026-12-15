"""Serviços de domínio sobre o Postgres. Cada chamada é uma transação curta."""

from uuid import UUID

from self_service_agent.domain.models import TicketKind, TicketPriority
from self_service_agent.infra.db import Sessions
from self_service_agent.infra.repositories import TicketRepository


class PostgresDomainServices:
    def __init__(self, sessions: Sessions) -> None:
        self._sessions = sessions

    async def open_handoff_ticket(
        self, *, tenant_id: UUID, priority: TicketPriority, subject: str, summary: str
    ) -> UUID:
        async with self._sessions.begin() as session:
            return await TicketRepository(session).create(
                tenant_id=tenant_id,
                kind=TicketKind.HANDOFF,
                priority=priority,
                subject=subject[:120],
                summary=summary,
            )
