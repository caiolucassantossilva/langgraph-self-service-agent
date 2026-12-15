"""Execução idempotente das propostas de ação.

Tudo acontece em **uma** transação:

1. Reserva a proposta: insere em `action_executions` com status "running". Se o
   `proposal_id` já existe, o `ON CONFLICT DO NOTHING` não insere e a execução vira
   uma releitura do resultado gravado. Uma execução concorrente da mesma proposta
   espera na restrição única até a primeira terminar.
2. Aplica a mutação dentro de um SAVEPOINT. Uma violação de regra desfaz só a mutação.
3. Grava o resultado final e o evento de auditoria.

Uma falha inesperada (banco caiu, erro de programação) desfaz tudo, inclusive a
reserva, e a mesma proposta pode ser tentada de novo. Uma violação de regra é
definitiva e fica gravada: repetir devolve a mesma falha.

O executor não decide **se** a ação deve rodar. Risco e aprovação são da política
(Fase 6), que roda antes. Aqui só se garante "no máximo uma vez" e as pré-condições.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import assert_never
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from self_service_agent.contracts.actions import (
    Action,
    ActionProposal,
    CancelContract,
    ChangeLicenseSeats,
    GrantCredit,
    OpenTicket,
    ReissueInvoice,
    ResetUserAccess,
)
from self_service_agent.contracts.execution import ExecutionResult
from self_service_agent.domain import rules
from self_service_agent.domain.errors import (
    ActionNotExecutable,
    ProposalConflict,
    RuleViolation,
    RuleViolationCode,
)
from self_service_agent.domain.models import TicketKind, TicketPriority, UserStatus
from self_service_agent.infra.db import Sessions
from self_service_agent.infra.repositories import (
    AuditRepository,
    ContractRepository,
    CreditRepository,
    InvoiceRepository,
    TicketRepository,
    UserRepository,
)
from self_service_agent.infra.tables import ActionExecutionRow

Details = dict[str, JsonValue]


@dataclass(frozen=True)
class _Context:
    session: AsyncSession
    tenant_id: UUID
    proposal: ActionProposal
    today: date


class ActionExecutor:
    def __init__(self, sessions: Sessions, *, today: Callable[[], date] = date.today) -> None:
        self._sessions = sessions
        self._today = today

    async def execute(
        self, proposal: ActionProposal, *, tenant_id: UUID, actor_id: UUID
    ) -> ExecutionResult:
        """Executa a proposta no máximo uma vez, no tenant do token.

        Raises:
            ActionNotExecutable: a ação nunca é executada pelo agente.
            ProposalConflict: o proposal_id já foi usado com outra ação ou outro tenant.
        """
        if isinstance(proposal.action, CancelContract):
            raise ActionNotExecutable("cancelamento de contrato sempre vai para um humano")

        async with self._sessions.begin() as session:
            if not await _claim(session, proposal, tenant_id=tenant_id, actor_id=actor_id):
                return await _replay(session, proposal, tenant_id=tenant_id)

            context = _Context(session, tenant_id, proposal, self._today())
            error_code: RuleViolationCode | None = None
            try:
                async with session.begin_nested():  # SAVEPOINT
                    details = await _apply(context, proposal.action)
            except RuleViolation as violation:
                details, error_code = {"message": str(violation)}, violation.code

            status = "succeeded" if error_code is None else "failed"
            await session.execute(
                update(ActionExecutionRow)
                .where(ActionExecutionRow.proposal_id == proposal.proposal_id)
                .values(status=status, details=details, error_code=error_code)
            )
            await AuditRepository(session).record(
                tenant_id=tenant_id,
                actor_id=actor_id,
                event_type=f"action_{status}",
                data={
                    "proposal_id": str(proposal.proposal_id),
                    "action_type": proposal.action.type,
                    "payload_hash": proposal.payload_hash,
                    "details": details,
                    "error_code": error_code,
                },
            )

        return ExecutionResult(
            proposal_id=proposal.proposal_id,
            action_type=proposal.action.type,
            status=status,
            details=details,
            error_code=error_code,
            replayed=False,
        )


async def _claim(
    session: AsyncSession, proposal: ActionProposal, *, tenant_id: UUID, actor_id: UUID
) -> bool:
    """Reserva a proposta. Devolve False se ela já tinha sido executada."""
    claimed = await session.scalar(
        insert(ActionExecutionRow)
        .values(
            proposal_id=proposal.proposal_id,
            tenant_id=tenant_id,
            actor_id=actor_id,
            action_type=proposal.action.type,
            payload=proposal.action.model_dump(mode="json"),
            payload_hash=proposal.payload_hash,
            status="running",
        )
        .on_conflict_do_nothing(index_elements=[ActionExecutionRow.proposal_id])
        .returning(ActionExecutionRow.id)
    )
    return claimed is not None


async def _replay(
    session: AsyncSession, proposal: ActionProposal, *, tenant_id: UUID
) -> ExecutionResult:
    row = await session.scalar(
        select(ActionExecutionRow).where(ActionExecutionRow.proposal_id == proposal.proposal_id)
    )
    if row is None or row.status == "running":
        raise RuntimeError("execução reservada sem resultado gravado")  # não deveria ocorrer
    # A mesma mensagem nos dois casos, para não revelar que a proposta é de outro tenant.
    if row.tenant_id != tenant_id or row.payload_hash != proposal.payload_hash:
        raise ProposalConflict(f"a proposta {proposal.proposal_id} já foi usada com outro conteúdo")
    return ExecutionResult(
        proposal_id=row.proposal_id,
        action_type=row.action_type,
        status="succeeded" if row.status == "succeeded" else "failed",
        details=row.details,
        error_code=row.error_code,  # o Pydantic valida o código gravado
        replayed=True,
    )


async def _apply(context: _Context, action: Action) -> Details:
    match action:
        case OpenTicket():
            return await _open_ticket(context, action)
        case ReissueInvoice():
            return await _reissue_invoice(context, action)
        case GrantCredit():
            return await _grant_credit(context, action)
        case ResetUserAccess():
            return await _reset_user_access(context, action)
        case ChangeLicenseSeats():
            return await _change_license_seats(context, action)
        case CancelContract():
            raise ActionNotExecutable("cancelamento de contrato sempre vai para um humano")
        case _:
            assert_never(action)


async def _open_ticket(context: _Context, action: OpenTicket) -> Details:
    ticket_id = await TicketRepository(context.session).create(
        tenant_id=context.tenant_id,
        kind=TicketKind.SUPPORT,
        priority=TicketPriority.NORMAL,
        subject=action.subject,
        summary=action.description,
        proposal_id=context.proposal.proposal_id,
    )
    return {"ticket_id": str(ticket_id)}


async def _reissue_invoice(context: _Context, action: ReissueInvoice) -> Details:
    invoices = InvoiceRepository(context.session)
    invoice = await invoices.get_by_number(
        tenant_id=context.tenant_id, number=action.invoice_number, for_update=True
    )
    if invoice is None:
        raise RuleViolation("invoice_not_found", f"Fatura {action.invoice_number} não encontrada.")
    rules.check_reissue(invoice, action.new_due_date, context.today)
    await invoices.set_due_date(
        tenant_id=context.tenant_id, invoice_id=invoice.id, due_date=action.new_due_date
    )
    return {
        "invoice_number": invoice.number,
        "previous_due_date": invoice.due_date.isoformat(),
        "new_due_date": action.new_due_date.isoformat(),
    }


async def _grant_credit(context: _Context, action: GrantCredit) -> Details:
    # A trava na fatura serializa créditos concorrentes de propostas diferentes,
    # para que a soma deles nunca ultrapasse o saldo.
    invoice = await InvoiceRepository(context.session).get_by_number(
        tenant_id=context.tenant_id, number=action.invoice_number, for_update=True
    )
    if invoice is None:
        raise RuleViolation("invoice_not_found", f"Fatura {action.invoice_number} não encontrada.")
    rules.check_credit(invoice, action.amount)
    credit_id = await CreditRepository(context.session).add(
        tenant_id=context.tenant_id,
        invoice_id=invoice.id,
        amount=action.amount,
        reason=context.proposal.justification,
        proposal_id=context.proposal.proposal_id,
    )
    return {
        "credit_id": str(credit_id),
        "invoice_number": invoice.number,
        "amount": f"{action.amount:.2f}",
        "outstanding_after": f"{invoice.outstanding - action.amount:.2f}",
    }


async def _reset_user_access(context: _Context, action: ResetUserAccess) -> Details:
    users = UserRepository(context.session)
    user = await users.get(
        tenant_id=context.tenant_id, user_id=action.target_user_id, for_update=True
    )
    if user is None:
        raise RuleViolation("user_not_found", "Usuário não encontrado.")
    rules.check_access_reset(user)
    await users.set_status(tenant_id=context.tenant_id, user_id=user.id, status=UserStatus.ACTIVE)
    return {
        "user_id": str(user.id),
        "previous_status": user.status.value,
        "status": UserStatus.ACTIVE.value,
    }


async def _change_license_seats(context: _Context, action: ChangeLicenseSeats) -> Details:
    contracts = ContractRepository(context.session)
    contract = await contracts.get_active(tenant_id=context.tenant_id, for_update=True)
    if contract is None:
        raise RuleViolation("contract_not_found", "Não há contrato ativo.")
    module = rules.check_seat_change(contract, action.module_code, action.new_quantity)
    await contracts.set_seats(
        tenant_id=context.tenant_id,
        contract_id=contract.id,
        module_code=module.code,
        seats=action.new_quantity,
    )
    return {
        "module_code": module.code,
        "previous_seats": module.seats,
        "seats": action.new_quantity,
    }
