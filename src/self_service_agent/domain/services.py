"""O que o grafo pode pedir ao domínio. As ferramentas de leitura chegam na Fase 4."""

from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID, uuid4

from self_service_agent.domain.models import TicketPriority


class DomainServices(Protocol):
    async def open_handoff_ticket(
        self, *, tenant_id: UUID, priority: TicketPriority, subject: str, summary: str
    ) -> UUID:
        """Abre o ticket de transferência para a equipe humana e devolve o ID."""
        ...


@dataclass(frozen=True)
class OpenedTicket:
    id: UUID
    tenant_id: UUID
    priority: TicketPriority
    subject: str
    summary: str


@dataclass
class InMemoryDomainServices:
    """Implementação para testes do grafo, sem banco."""

    tickets: list[OpenedTicket] = field(default_factory=list)

    async def open_handoff_ticket(
        self, *, tenant_id: UUID, priority: TicketPriority, subject: str, summary: str
    ) -> UUID:
        ticket = OpenedTicket(uuid4(), tenant_id, priority, subject, summary)
        self.tickets.append(ticket)
        return ticket.id
