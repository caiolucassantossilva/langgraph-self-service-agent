"""Modelos de leitura do domínio. Os repositórios devolvem estes tipos, nunca linhas do ORM."""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class UserRole(StrEnum):
    CUSTOMER_USER = "customer_user"
    CUSTOMER_ADMIN = "customer_admin"
    SUPPORT_OPERATOR = "support_operator"  # funcionário da Nexo, sem tenant


class UserStatus(StrEnum):
    ACTIVE = "active"
    LOCKED = "locked"  # bloqueado, por exemplo após tentativas de login
    DISABLED = "disabled"  # desativado pelo cliente; o agente não reativa


class InvoiceStatus(StrEnum):
    OPEN = "open"  # vencida é uma fatura aberta com vencimento passado, não um status
    PAID = "paid"
    CANCELLED = "cancelled"


class ContractStatus(StrEnum):
    ACTIVE = "active"
    CANCELLED = "cancelled"


class TicketKind(StrEnum):
    SUPPORT = "support"
    HANDOFF = "handoff"


class TicketPriority(StrEnum):
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class TicketStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class ReadModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Invoice(ReadModel):
    id: UUID
    number: str
    amount: Decimal
    credited: Decimal  # soma dos créditos concedidos
    issued_on: date
    due_date: date
    status: InvoiceStatus

    @property
    def outstanding(self) -> Decimal:
        return self.amount - self.credited

    def is_overdue(self, today: date) -> bool:
        return self.status is InvoiceStatus.OPEN and self.due_date < today


class UserAccess(ReadModel):
    id: UUID
    name: str
    email: str
    role: UserRole
    status: UserStatus


class LicenseModule(ReadModel):
    code: str
    name: str
    seats: int


class ContractSummary(ReadModel):
    id: UUID
    number: str
    status: ContractStatus
    starts_on: date
    modules: tuple[LicenseModule, ...]

    def module(self, code: str) -> LicenseModule | None:
        return next((m for m in self.modules if m.code == code), None)


class Ticket(ReadModel):
    id: UUID
    kind: TicketKind
    priority: TicketPriority
    status: TicketStatus
    subject: str
    summary: str
    created_at: datetime


class ComponentState(StrEnum):
    OPERATIONAL = "operational"
    DEGRADED = "degraded"  # funciona, com lentidão ou falhas parciais
    OUTAGE = "outage"


class ServiceStatus(ReadModel):
    """Situação de um componente na página de status (simulada neste projeto)."""

    component: str
    state: ComponentState
    message: str | None = None
