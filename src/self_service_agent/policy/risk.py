"""Política de risco (§9.1 do plano), como função pura.

A ordem importa: primeiro a permissão de quem pede, depois o risco. Aprovação não concede
uma permissão que o solicitante não tem. Ação sem regra é negada por padrão (R4).
"""

from datetime import date, timedelta
from decimal import Decimal

from self_service_agent.contracts.actions import (
    Action,
    CancelContract,
    ChangeLicenseSeats,
    GrantCredit,
    OpenTicket,
    ReissueInvoice,
    ResetUserAccess,
)
from self_service_agent.contracts.approval import Approver, PolicyDecision, RiskLevel
from self_service_agent.domain.models import UserRole
from self_service_agent.policy.preview import ActionPreview

# Mude a versão ao mudar qualquer regra ou valor: ela fica gravada em cada decisão.
POLICY_VERSION = "2026-12-1"

MAX_SELF_SERVICE_DAYS = 10
MAX_SELF_SERVICE_INVOICE = Decimal("5000.00")
MAX_CREDIT = Decimal("1000.00")
MAX_SEAT_CHANGE = Decimal(1)  # 100% da quantidade atual

APPROVAL_TTL: dict[RiskLevel, timedelta] = {
    RiskLevel.R2: timedelta(minutes=30),
    RiskLevel.R3: timedelta(hours=24),
}

# O que qualquer usuário do cliente pode pedir. O resto exige o administrador.
_ANY_CUSTOMER = (OpenTicket, ReissueInvoice)


def may_request(action: Action, role: UserRole) -> bool:
    if role is UserRole.CUSTOMER_ADMIN:
        return True
    return role is UserRole.CUSTOMER_USER and isinstance(action, _ANY_CUSTOMER)


def assess_risk(action: Action, preview: ActionPreview, today: date) -> PolicyDecision:
    match action:
        case OpenTicket():
            return _decide(RiskLevel.R1, "OPEN_TICKET", "Abrir chamado não altera dados")

        case ReissueInvoice() if preview.invoice is not None:
            if (action.new_due_date - today).days > MAX_SELF_SERVICE_DAYS:
                return _decide(
                    RiskLevel.R3,
                    "INVOICE_DUE_OVER_10_DAYS",
                    f"Novo vencimento a mais de {MAX_SELF_SERVICE_DAYS} dias",
                )
            if preview.invoice.amount > MAX_SELF_SERVICE_INVOICE:
                return _decide(
                    RiskLevel.R3, "INVOICE_OVER_5000", "Fatura acima do valor de autosserviço"
                )
            return _decide(RiskLevel.R2, "INVOICE_WITHIN_LIMITS", "Dentro dos limites")

        case GrantCredit():
            if action.amount > MAX_CREDIT:
                return _decide(RiskLevel.R4, "CREDIT_OVER_1000", "Crédito acima do limite")
            return _decide(RiskLevel.R3, "CREDIT_WITHIN_LIMIT", "Todo crédito passa por operador")

        case ResetUserAccess() if preview.user is not None:
            if preview.user.role is UserRole.CUSTOMER_USER:
                return _decide(RiskLevel.R2, "RESET_COMMON_USER", "Desbloqueio de usuário comum")
            return _decide(RiskLevel.R3, "RESET_ADMIN", "Desbloqueio de administrador")

        case ChangeLicenseSeats() if preview.module is not None:
            current = preview.module.seats
            change = Decimal(abs(action.new_quantity - current)) / current
            if change > MAX_SEAT_CHANGE:
                return _decide(RiskLevel.R4, "SEATS_OVER_100_PERCENT", "Variação acima de 100%")
            return _decide(RiskLevel.R3, "SEATS_WITHIN_100_PERCENT", "Altera o contrato")

        case CancelContract():
            return _decide(
                RiskLevel.R4, "CANCEL_CONTRACT", "Cancelamento é sempre tratado por uma pessoa"
            )
    return _decide(RiskLevel.R4, "NO_RULE", "Ação sem regra definida")


_APPROVER: dict[RiskLevel, Approver] = {RiskLevel.R2: "requester", RiskLevel.R3: "operator"}


def _decide(risk: RiskLevel, rule_id: str, reason: str) -> PolicyDecision:
    return PolicyDecision(
        risk=risk,
        rule_id=rule_id,
        reason=reason,
        approver=_APPROVER.get(risk),
        policy_version=POLICY_VERSION,
    )
