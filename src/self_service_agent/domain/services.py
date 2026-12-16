"""O que o grafo pode pedir ao domínio: consultas das ferramentas e o ticket de handoff.

Toda consulta recebe `tenant_id` do contexto do grafo, que vem do token. As
ferramentas que o modelo usa não têm esse parâmetro, então o modelo não consegue pedir
dados de outro cliente (J7).
"""

from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID, uuid4

from self_service_agent.domain.models import (
    ContractSummary,
    Invoice,
    InvoiceStatus,
    ServiceStatus,
    TicketPriority,
    UserAccess,
)


class DomainServices(Protocol):
    async def list_invoices(
        self, *, tenant_id: UUID, status: InvoiceStatus | None = None
    ) -> list[Invoice]:
        """Faturas do cliente, das que vencem por último para as mais antigas."""
        ...

    async def get_invoice(self, *, tenant_id: UUID, number: str) -> Invoice | None: ...

    async def list_users(self, *, tenant_id: UUID) -> list[UserAccess]: ...

    async def get_contract(self, *, tenant_id: UUID) -> ContractSummary | None:
        """O contrato ativo do cliente, com os módulos e as licenças."""
        ...

    async def service_status(self) -> list[ServiceStatus]:
        """Situação dos componentes do produto. É a mesma para todos os clientes."""
        ...

    async def open_handoff_ticket(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        priority: TicketPriority,
        subject: str,
        summary: str,
    ) -> UUID:
        """Abre o ticket de transferência para a equipe humana e devolve o ID."""
        ...


@dataclass(frozen=True)
class OpenedTicket:
    id: UUID
    tenant_id: UUID
    conversation_id: UUID
    priority: TicketPriority
    subject: str
    summary: str


@dataclass
class InMemoryDomainServices:
    """Implementação para testes do grafo, sem banco. Os dados ficam por cliente."""

    invoices: dict[UUID, list[Invoice]] = field(default_factory=dict)
    users: dict[UUID, list[UserAccess]] = field(default_factory=dict)
    contracts: dict[UUID, ContractSummary] = field(default_factory=dict)
    status: list[ServiceStatus] = field(default_factory=list)
    tickets: list[OpenedTicket] = field(default_factory=list)
    # Clientes consultados, na ordem: os testes conferem que só o do contexto aparece.
    queried_tenants: list[UUID] = field(default_factory=list)

    async def list_invoices(
        self, *, tenant_id: UUID, status: InvoiceStatus | None = None
    ) -> list[Invoice]:
        self.queried_tenants.append(tenant_id)
        invoices = self.invoices.get(tenant_id, [])
        found = [i for i in invoices if status is None or i.status is status]
        return sorted(found, key=lambda i: (i.due_date, i.number), reverse=True)

    async def get_invoice(self, *, tenant_id: UUID, number: str) -> Invoice | None:
        self.queried_tenants.append(tenant_id)
        return next((i for i in self.invoices.get(tenant_id, []) if i.number == number), None)

    async def list_users(self, *, tenant_id: UUID) -> list[UserAccess]:
        self.queried_tenants.append(tenant_id)
        return list(self.users.get(tenant_id, []))

    async def get_contract(self, *, tenant_id: UUID) -> ContractSummary | None:
        self.queried_tenants.append(tenant_id)
        return self.contracts.get(tenant_id)

    async def service_status(self) -> list[ServiceStatus]:
        return list(self.status)

    async def open_handoff_ticket(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        priority: TicketPriority,
        subject: str,
        summary: str,
    ) -> UUID:
        ticket = OpenedTicket(uuid4(), tenant_id, conversation_id, priority, subject, summary)
        self.tickets.append(ticket)
        return ticket.id
