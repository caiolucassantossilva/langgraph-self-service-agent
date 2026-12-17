"""Tabelas de domínio (§7.8 do plano). O Alembic gera as migrações a partir daqui.

As regras que o banco consegue garantir sozinho ficam aqui, como restrições, e não
só no código: valores positivos, status válidos, unicidade e isolamento por tenant.
"""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from self_service_agent.domain.models import (
    ContractStatus,
    InvoiceStatus,
    TicketKind,
    TicketPriority,
    TicketStatus,
    UserRole,
    UserStatus,
)

# Nomes previsíveis para as restrições, para as migrações não dependerem do banco.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_N_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

Money = Numeric(12, 2)


def _one_of(column: str, enum: type[StrEnum]) -> str:
    values = ", ".join(f"'{member.value}'" for member in enum)
    return f"{column} IN ({values})"


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def _uuid_pk() -> Mapped[UUID]:
    return mapped_column(primary_key=True, server_default=func.gen_random_uuid())


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class TenantRow(Base):
    __tablename__ = "tenants"

    id: Mapped[UUID] = _uuid_pk()
    slug: Mapped[str] = mapped_column(String(60), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = _created_at()


class UserRow(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(_one_of("role", UserRole), name="role"),
        CheckConstraint(_one_of("status", UserStatus), name="status"),
        # Operador é funcionário da Nexo e não pertence a nenhum cliente.
        CheckConstraint(
            "(role = 'support_operator') = (tenant_id IS NULL)", name="operator_has_no_tenant"
        ),
        UniqueConstraint("id", "tenant_id"),
    )

    id: Mapped[UUID] = _uuid_pk()
    tenant_id: Mapped[UUID | None] = mapped_column(ForeignKey("tenants.id"), index=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = _created_at()


class ContractRow(Base):
    __tablename__ = "contracts"
    __table_args__ = (
        CheckConstraint(_one_of("status", ContractStatus), name="status"),
        UniqueConstraint("tenant_id", "number"),
        # Alvo das chaves estrangeiras compostas: garante que o filho é do mesmo tenant.
        UniqueConstraint("id", "tenant_id"),
        # No máximo um contrato ativo por cliente.
        Index(
            "uq_contracts_one_active_per_tenant",
            "tenant_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )

    id: Mapped[UUID] = _uuid_pk()
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20))
    starts_on: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime] = _created_at()


class ContractModuleRow(Base):
    __tablename__ = "contract_modules"
    __table_args__ = (
        CheckConstraint("seats > 0", name="seats_positive"),
        UniqueConstraint("contract_id", "module_code"),
        ForeignKeyConstraint(["contract_id", "tenant_id"], ["contracts.id", "contracts.tenant_id"]),
    )

    id: Mapped[UUID] = _uuid_pk()
    tenant_id: Mapped[UUID] = mapped_column(index=True)
    contract_id: Mapped[UUID]
    module_code: Mapped[str] = mapped_column(String(20))
    module_name: Mapped[str] = mapped_column(String(100))
    seats: Mapped[int]


class InvoiceRow(Base):
    __tablename__ = "invoices"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint(_one_of("status", InvoiceStatus), name="status"),
        CheckConstraint("due_date >= issued_on", name="due_after_issue"),
        UniqueConstraint("tenant_id", "number"),
        UniqueConstraint("id", "tenant_id"),
    )

    id: Mapped[UUID] = _uuid_pk()
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"))
    number: Mapped[str] = mapped_column(String(30))
    amount: Mapped[Decimal] = mapped_column(Money)
    issued_on: Mapped[date] = mapped_column(Date)
    due_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = _created_at()


class CreditRow(Base):
    __tablename__ = "credits"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        ForeignKeyConstraint(["invoice_id", "tenant_id"], ["invoices.id", "invoices.tenant_id"]),
    )

    id: Mapped[UUID] = _uuid_pk()
    tenant_id: Mapped[UUID] = mapped_column(index=True)
    invoice_id: Mapped[UUID] = mapped_column(index=True)
    amount: Mapped[Decimal] = mapped_column(Money)
    reason: Mapped[str] = mapped_column(String(500))
    proposal_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = _created_at()


class ConversationRow(Base):
    """Dono de cada conversa. O `id` é o `thread_id` dos checkpoints, que não guardam dono."""

    __tablename__ = "conversations"
    __table_args__ = (
        UniqueConstraint("id", "tenant_id"),
        ForeignKeyConstraint(["user_id", "tenant_id"], ["users.id", "users.tenant_id"]),
        Index("ix_conversations_user_id_created_at", "user_id", "created_at"),
    )

    id: Mapped[UUID] = _uuid_pk()
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    user_id: Mapped[UUID]
    created_at: Mapped[datetime] = _created_at()


class TurnRow(Base):
    """Um turno pedido pela API. O `id` é o `turn_id` do grafo.

    `response` nulo indica um turno que não terminou: está em andamento ou o processo caiu.
    """

    __tablename__ = "turns"
    __table_args__ = (
        UniqueConstraint("conversation_id", "idempotency_key"),
        CheckConstraint("(response IS NULL) = (completed_at IS NULL)", name="completed_at"),
        ForeignKeyConstraint(
            ["conversation_id", "tenant_id"], ["conversations.id", "conversations.tenant_id"]
        ),
    )

    id: Mapped[UUID] = _uuid_pk()
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    conversation_id: Mapped[UUID]
    idempotency_key: Mapped[UUID]
    content_hash: Mapped[str] = mapped_column(String(80))  # da mensagem já mascarada
    trace_id: Mapped[str] = mapped_column(String(32))
    # none_as_null: sem isto, None viraria o valor JSON `null`, e não NULL.
    response: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = _created_at()
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TicketRow(Base):
    __tablename__ = "tickets"
    __table_args__ = (
        CheckConstraint(_one_of("kind", TicketKind), name="kind"),
        CheckConstraint(_one_of("priority", TicketPriority), name="priority"),
        CheckConstraint(_one_of("status", TicketStatus), name="status"),
        ForeignKeyConstraint(
            ["conversation_id", "tenant_id"], ["conversations.id", "conversations.tenant_id"]
        ),
    )

    id: Mapped[UUID] = _uuid_pk()
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    conversation_id: Mapped[UUID | None]
    proposal_id: Mapped[UUID | None]
    kind: Mapped[str] = mapped_column(String(20))
    priority: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    subject: Mapped[str] = mapped_column(String(120))
    summary: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class ApprovalRow(Base):
    """Solicitação de aprovação. `payload` é o ApprovalRequest exibido a quem decide."""

    __tablename__ = "approvals"
    __table_args__ = (
        CheckConstraint("approver IN ('requester', 'operator')", name="approver"),
        CheckConstraint("status IN ('pending', 'approved', 'rejected', 'expired')", name="status"),
        CheckConstraint(
            "(decided_by IS NOT NULL) = (status IN ('approved', 'rejected'))",
            name="decision_has_author",
        ),
        CheckConstraint("(decided_at IS NULL) = (status = 'pending')", name="decided_at"),
        # Segregação: em R3, quem pediu não aprova. A regra também está no serviço.
        CheckConstraint(
            "approver <> 'operator' OR decided_by IS NULL OR decided_by <> requester_id",
            name="operator_is_not_requester",
        ),
        CheckConstraint(
            "approver <> 'requester' OR decided_by IS NULL OR decided_by = requester_id",
            name="requester_decides",
        ),
        CheckConstraint("resumed_at IS NULL OR status <> 'pending'", name="resumed_after_decision"),
        ForeignKeyConstraint(
            ["conversation_id", "tenant_id"], ["conversations.id", "conversations.tenant_id"]
        ),
        ForeignKeyConstraint(["requester_id", "tenant_id"], ["users.id", "users.tenant_id"]),
        Index(
            "ix_approvals_not_resumed",
            "status",
            "expires_at",
            postgresql_where=text("resumed_at IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    proposal_id: Mapped[UUID] = mapped_column(unique=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    conversation_id: Mapped[UUID]
    requester_id: Mapped[UUID]
    approver: Mapped[str] = mapped_column(String(20))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    payload_hash: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(20), server_default=text("'pending'"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str | None] = mapped_column(String(500))
    # Nulo com a decisão tomada: o grafo ainda não foi retomado (ver reconciliação).
    resumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()


class ActionExecutionRow(Base):
    """Uma linha por proposta executada. A unicidade de proposal_id é a idempotência."""

    __tablename__ = "action_executions"
    __table_args__ = (
        # "running" só existe dentro da transação que executa; nunca é visto após o commit.
        CheckConstraint("status IN ('running', 'succeeded', 'failed')", name="status"),
        CheckConstraint("(status = 'failed') = (error_code IS NOT NULL)", name="error_on_failure"),
    )

    id: Mapped[UUID] = _uuid_pk()
    proposal_id: Mapped[UUID] = mapped_column(unique=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    actor_id: Mapped[UUID]
    action_type: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    payload_hash: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(20))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    error_code: Mapped[str | None] = mapped_column(String(40))
    executed_at: Mapped[datetime] = _created_at()


class AuditEventRow(Base):
    """Trilha de auditoria. Um gatilho na migração recusa UPDATE e DELETE."""

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    tenant_id: Mapped[UUID | None] = mapped_column(ForeignKey("tenants.id"), index=True)
    actor_id: Mapped[UUID | None]
    event_type: Mapped[str] = mapped_column(String(60))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _created_at()
