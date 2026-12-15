"""Pré-condições de negócio das ações, como funções puras.

Estas regras dizem se uma ação **pode** ser aplicada ao estado atual. Se ela **deve**
ser aplicada, e com aprovação de quem, é papel da política de risco (Fase 6).
"""

from datetime import date
from decimal import Decimal

from self_service_agent.domain.errors import RuleViolation
from self_service_agent.domain.models import (
    ContractStatus,
    ContractSummary,
    Invoice,
    InvoiceStatus,
    LicenseModule,
    UserAccess,
    UserStatus,
)


def check_reissue(invoice: Invoice, new_due_date: date, today: date) -> None:
    if invoice.status is not InvoiceStatus.OPEN:
        raise RuleViolation("invoice_not_open", f"A fatura {invoice.number} não está em aberto.")
    if new_due_date <= today:
        raise RuleViolation("due_date_not_in_future", "O novo vencimento precisa ser futuro.")


def check_credit(invoice: Invoice, amount: Decimal) -> None:
    if invoice.status is not InvoiceStatus.OPEN:
        raise RuleViolation("invoice_not_open", f"A fatura {invoice.number} não está em aberto.")
    if amount > invoice.outstanding:
        raise RuleViolation(
            "credit_exceeds_balance",
            f"O crédito excede o saldo da fatura {invoice.number} ({invoice.outstanding}).",
        )


def check_access_reset(user: UserAccess) -> None:
    if user.status is UserStatus.DISABLED:
        raise RuleViolation(
            "user_disabled", "Usuário desativado só pode ser reativado pelo cliente."
        )


def check_seat_change(
    contract: ContractSummary, module_code: str, new_quantity: int
) -> LicenseModule:
    """Devolve o módulo atual, para registrar o valor anterior."""
    if contract.status is not ContractStatus.ACTIVE:
        raise RuleViolation("contract_not_found", "Não há contrato ativo.")
    module = contract.module(module_code)
    if module is None:
        raise RuleViolation("module_not_found", f"O módulo {module_code} não está no contrato.")
    if module.seats == new_quantity:
        raise RuleViolation("seats_unchanged", f"O módulo já tem {new_quantity} licenças.")
    return module
