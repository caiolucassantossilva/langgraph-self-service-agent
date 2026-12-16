"""Situação atual e efeito esperado de uma ação, lidos do banco antes de decidir.

O mesmo retrato serve para calcular o risco, para mostrar a quem aprova e, depois da
pausa, para conferir se nada mudou.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import assert_never
from uuid import UUID

from self_service_agent.contracts.actions import (
    Action,
    CancelContract,
    ChangeLicenseSeats,
    GrantCredit,
    OpenTicket,
    ReissueInvoice,
    ResetUserAccess,
)
from self_service_agent.domain import rules
from self_service_agent.domain.errors import RuleViolation
from self_service_agent.domain.models import Invoice, LicenseModule, UserAccess, UserStatus
from self_service_agent.domain.services import DomainServices

Values = dict[str, str | int | None]


@dataclass(frozen=True)
class ActionPreview:
    before: Values = field(default_factory=dict)
    after: Values = field(default_factory=dict)
    invoice: Invoice | None = None
    user: UserAccess | None = None
    module: LicenseModule | None = None


async def preview_action(
    action: Action, services: DomainServices, *, tenant_id: UUID, today: date
) -> ActionPreview:
    """Raises: RuleViolation, se o estado atual não permite a ação."""
    match action:
        case OpenTicket():
            return ActionPreview(after={"subject": action.subject})

        case ReissueInvoice():
            invoice = await _invoice(services, tenant_id, action.invoice_number)
            rules.check_reissue(invoice, action.new_due_date, today)
            return ActionPreview(
                before={
                    "invoice_number": invoice.number,
                    "amount": f"{invoice.amount:.2f}",
                    "due_date": invoice.due_date.isoformat(),
                },
                after={"due_date": action.new_due_date.isoformat()},
                invoice=invoice,
            )

        case GrantCredit():
            invoice = await _invoice(services, tenant_id, action.invoice_number)
            rules.check_credit(invoice, action.amount)
            return ActionPreview(
                before={
                    "invoice_number": invoice.number,
                    "outstanding": f"{invoice.outstanding:.2f}",
                },
                after={
                    "credit": f"{action.amount:.2f}",
                    "outstanding": f"{invoice.outstanding - action.amount:.2f}",
                },
                invoice=invoice,
            )

        case ResetUserAccess():
            users = await services.list_users(tenant_id=tenant_id)
            user = next((u for u in users if u.id == action.target_user_id), None)
            if user is None:
                raise RuleViolation("user_not_found", "Usuário não encontrado.")
            rules.check_access_reset(user)
            return ActionPreview(
                before={"user": user.name, "role": user.role.value, "status": user.status.value},
                after={"status": UserStatus.ACTIVE.value},
                user=user,
            )

        case ChangeLicenseSeats():
            contract = await services.get_contract(tenant_id=tenant_id)
            if contract is None:
                raise RuleViolation("contract_not_found", "Não há contrato ativo.")
            module = rules.check_seat_change(contract, action.module_code, action.new_quantity)
            return ActionPreview(
                before={"module": module.name, "seats": module.seats},
                after={"seats": action.new_quantity},
                module=module,
            )

        case CancelContract():
            return ActionPreview()  # nunca é executada: só importa que vá a um humano

        case _:
            assert_never(action)


async def _invoice(services: DomainServices, tenant_id: UUID, number: str) -> Invoice:
    invoice = await services.get_invoice(tenant_id=tenant_id, number=number)
    if invoice is None:
        raise RuleViolation("invoice_not_found", f"Fatura {number} não encontrada.")
    return invoice
