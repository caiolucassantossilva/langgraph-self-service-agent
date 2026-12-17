"""Repositórios de domínio.

Regra de isolamento: todo método público recebe `tenant_id` como argumento nomeado e
filtra por ele. O valor vem sempre do token, nunca do modelo nem do corpo da requisição.
Um recurso de outro tenant é tratado como inexistente. Um teste verifica a regra.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

from sqlalchemy import CursorResult, Update, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from self_service_agent.contracts.turn import TurnResponse
from self_service_agent.domain.models import (
    ContractStatus,
    ContractSummary,
    Invoice,
    InvoiceStatus,
    LicenseModule,
    Ticket,
    TicketKind,
    TicketPriority,
    TicketStatus,
    UserAccess,
    UserRole,
    UserStatus,
)
from self_service_agent.infra.tables import (
    AuditEventRow,
    ContractModuleRow,
    ContractRow,
    ConversationRow,
    CreditRow,
    InvoiceRow,
    TicketRow,
    TurnRow,
    UserRow,
)


class InvoiceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list(self, *, tenant_id: UUID, status: InvoiceStatus | None = None) -> list[Invoice]:
        credited = (
            select(CreditRow.invoice_id, func.sum(CreditRow.amount).label("total"))
            .where(CreditRow.tenant_id == tenant_id)
            .group_by(CreditRow.invoice_id)
            .subquery()
        )
        query = (
            select(InvoiceRow, func.coalesce(credited.c.total, 0))
            .outerjoin(credited, credited.c.invoice_id == InvoiceRow.id)
            .where(InvoiceRow.tenant_id == tenant_id)
            .order_by(InvoiceRow.due_date.desc(), InvoiceRow.number)
        )
        if status is not None:
            query = query.where(InvoiceRow.status == status)
        rows = await self._session.execute(query)
        return [_invoice(row, total) for row, total in rows]

    async def get_by_number(
        self, *, tenant_id: UUID, number: str, for_update: bool = False
    ) -> Invoice | None:
        """Com `for_update`, trava a fatura até o fim da transação."""
        query = select(InvoiceRow).where(
            InvoiceRow.tenant_id == tenant_id, InvoiceRow.number == number
        )
        if for_update:
            query = query.with_for_update()
        row = await self._session.scalar(query)
        if row is None:
            return None
        credited = await self._session.scalar(
            select(func.coalesce(func.sum(CreditRow.amount), 0)).where(
                CreditRow.tenant_id == tenant_id, CreditRow.invoice_id == row.id
            )
        )
        return _invoice(row, credited or Decimal(0))

    async def set_due_date(self, *, tenant_id: UUID, invoice_id: UUID, due_date: date) -> None:
        await _update_one(
            self._session,
            update(InvoiceRow)
            .where(InvoiceRow.tenant_id == tenant_id, InvoiceRow.id == invoice_id)
            .values(due_date=due_date),
        )


class CreditRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(
        self,
        *,
        tenant_id: UUID,
        invoice_id: UUID,
        amount: Decimal,
        reason: str,
        proposal_id: UUID | None = None,
    ) -> UUID:
        row = CreditRow(
            tenant_id=tenant_id,
            invoice_id=invoice_id,
            amount=amount,
            reason=reason,
            proposal_id=proposal_id,
        )
        self._session.add(row)
        await self._session.flush()
        return row.id


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list(self, *, tenant_id: UUID) -> list[UserAccess]:
        rows = await self._session.scalars(
            select(UserRow).where(UserRow.tenant_id == tenant_id).order_by(UserRow.name)
        )
        return [_user(row) for row in rows]

    async def get(
        self, *, tenant_id: UUID, user_id: UUID, for_update: bool = False
    ) -> UserAccess | None:
        query = select(UserRow).where(UserRow.tenant_id == tenant_id, UserRow.id == user_id)
        if for_update:
            query = query.with_for_update()
        row = await self._session.scalar(query)
        return None if row is None else _user(row)

    async def set_status(self, *, tenant_id: UUID, user_id: UUID, status: UserStatus) -> None:
        await _update_one(
            self._session,
            update(UserRow)
            .where(UserRow.tenant_id == tenant_id, UserRow.id == user_id)
            .values(status=status),
        )


class ContractRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_active(
        self, *, tenant_id: UUID, for_update: bool = False
    ) -> ContractSummary | None:
        query = select(ContractRow).where(
            ContractRow.tenant_id == tenant_id, ContractRow.status == ContractStatus.ACTIVE
        )
        if for_update:
            query = query.with_for_update()
        contract = await self._session.scalar(query)
        if contract is None:
            return None
        modules = await self._session.scalars(
            select(ContractModuleRow)
            .where(
                ContractModuleRow.tenant_id == tenant_id,
                ContractModuleRow.contract_id == contract.id,
            )
            .order_by(ContractModuleRow.module_code)
        )
        return ContractSummary(
            id=contract.id,
            number=contract.number,
            status=ContractStatus(contract.status),
            starts_on=contract.starts_on,
            modules=tuple(
                LicenseModule(code=m.module_code, name=m.module_name, seats=m.seats)
                for m in modules
            ),
        )

    async def set_seats(
        self, *, tenant_id: UUID, contract_id: UUID, module_code: str, seats: int
    ) -> None:
        await _update_one(
            self._session,
            update(ContractModuleRow)
            .where(
                ContractModuleRow.tenant_id == tenant_id,
                ContractModuleRow.contract_id == contract_id,
                ContractModuleRow.module_code == module_code,
            )
            .values(seats=seats),
        )


class ConversationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, *, tenant_id: UUID, user_id: UUID) -> UUID:
        row = ConversationRow(tenant_id=tenant_id, user_id=user_id)
        self._session.add(row)
        await self._session.flush()
        return row.id

    async def belongs_to(self, *, tenant_id: UUID, user_id: UUID, conversation_id: UUID) -> bool:
        """Conferir antes de retomar: o checkpointer abre qualquer thread_id que receber."""
        found = await self._session.scalar(
            select(ConversationRow.id).where(
                ConversationRow.id == conversation_id,
                ConversationRow.tenant_id == tenant_id,
                ConversationRow.user_id == user_id,
            )
        )
        return found is not None


@dataclass(frozen=True)
class Turn:
    id: UUID
    content_hash: str
    trace_id: str
    response: TurnResponse | None


class TurnRepository:
    """Turnos pedidos pela API, por chave de idempotência."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def find(
        self, *, tenant_id: UUID, conversation_id: UUID, idempotency_key: UUID
    ) -> Turn | None:
        row = await self._session.scalar(
            select(TurnRow).where(
                TurnRow.tenant_id == tenant_id,
                TurnRow.conversation_id == conversation_id,
                TurnRow.idempotency_key == idempotency_key,
            )
        )
        if row is None:
            return None
        response = None if row.response is None else TurnResponse.model_validate(row.response)
        return Turn(row.id, row.content_hash, row.trace_id, response)

    async def create(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        idempotency_key: UUID,
        content_hash: str,
        trace_id: str,
    ) -> Turn:
        row = TurnRow(
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            idempotency_key=idempotency_key,
            content_hash=content_hash,
            trace_id=trace_id,
        )
        self._session.add(row)
        await self._session.flush()
        return Turn(row.id, content_hash, trace_id, None)

    async def complete(self, *, tenant_id: UUID, response: TurnResponse) -> None:
        await _update_one(
            self._session,
            update(TurnRow)
            .where(TurnRow.id == response.turn_id, TurnRow.tenant_id == tenant_id)
            .values(response=response.model_dump(mode="json"), completed_at=func.now()),
        )


class TicketRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        *,
        tenant_id: UUID,
        kind: TicketKind,
        priority: TicketPriority,
        subject: str,
        summary: str,
        conversation_id: UUID | None = None,
        proposal_id: UUID | None = None,
    ) -> UUID:
        row = TicketRow(
            tenant_id=tenant_id,
            kind=kind,
            priority=priority,
            status=TicketStatus.OPEN,
            subject=subject,
            summary=summary,
            conversation_id=conversation_id,
            proposal_id=proposal_id,
        )
        self._session.add(row)
        await self._session.flush()
        return row.id

    async def list(self, *, tenant_id: UUID) -> list[Ticket]:
        rows = await self._session.scalars(
            select(TicketRow)
            .where(TicketRow.tenant_id == tenant_id)
            .order_by(TicketRow.created_at.desc())
        )
        return [
            Ticket(
                id=row.id,
                kind=TicketKind(row.kind),
                priority=TicketPriority(row.priority),
                status=TicketStatus(row.status),
                subject=row.subject,
                summary=row.summary,
                created_at=row.created_at,
            )
            for row in rows
        ]


class AuditRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(
        self,
        *,
        tenant_id: UUID | None,
        actor_id: UUID | None,
        event_type: str,
        data: dict[str, Any],
    ) -> None:
        """`tenant_id` é None só em eventos do sistema, sem cliente envolvido."""
        self._session.add(
            AuditEventRow(tenant_id=tenant_id, actor_id=actor_id, event_type=event_type, data=data)
        )
        await self._session.flush()


async def _update_one(session: AsyncSession, statement: Update) -> None:
    """Atualiza exatamente uma linha. Zero linhas indica erro de programação."""
    result = cast(CursorResult[Any], await session.execute(statement))
    if result.rowcount != 1:
        raise LookupError(f"esperava atualizar 1 linha, atualizou {result.rowcount}")


def _invoice(row: InvoiceRow, credited: Decimal) -> Invoice:
    return Invoice(
        id=row.id,
        number=row.number,
        amount=row.amount,
        credited=credited,
        issued_on=row.issued_on,
        due_date=row.due_date,
        status=InvoiceStatus(row.status),
    )


def _user(row: UserRow) -> UserAccess:
    return UserAccess(
        id=row.id,
        name=row.name,
        email=row.email,
        role=UserRole(row.role),
        status=UserStatus(row.status),
    )
