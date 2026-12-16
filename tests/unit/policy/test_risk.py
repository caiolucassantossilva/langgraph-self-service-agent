"""Uma linha de teste para cada linha da tabela 9.1 do plano, inclusive os limites exatos."""

from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

import pytest

from self_service_agent.contracts.actions import (
    Action,
    CancelContract,
    ChangeLicenseSeats,
    GrantCredit,
    OpenTicket,
    ReissueInvoice,
    ResetUserAccess,
)
from self_service_agent.contracts.approval import RiskLevel
from self_service_agent.domain.models import (
    Invoice,
    InvoiceStatus,
    LicenseModule,
    UserAccess,
    UserRole,
    UserStatus,
)
from self_service_agent.policy.preview import ActionPreview
from self_service_agent.policy.risk import APPROVAL_TTL, assess_risk, may_request

TODAY = date(2026, 3, 10)
ADMIN, USER = UserRole.CUSTOMER_ADMIN, UserRole.CUSTOMER_USER


def reissue(days: int) -> ReissueInvoice:
    return ReissueInvoice(
        type="reissue_invoice", invoice_number="1", new_due_date=TODAY + timedelta(days=days)
    )


def invoice(amount: str) -> ActionPreview:
    return ActionPreview(
        invoice=Invoice(
            id=UUID(int=1),
            number="1",
            amount=Decimal(amount),
            credited=Decimal(0),
            issued_on=TODAY,
            due_date=TODAY,
            status=InvoiceStatus.OPEN,
        )
    )


def credit(amount: str) -> GrantCredit:
    return GrantCredit(type="grant_credit", invoice_number="1", amount=Decimal(amount))


RESET = ResetUserAccess(type="reset_user_access", target_user_id=UUID(int=2))
TICKET = OpenTicket(type="open_ticket", subject="s", description="d")
CANCEL = CancelContract(type="cancel_contract", contract_id=UUID(int=3))


def user(role: UserRole) -> ActionPreview:
    return ActionPreview(
        user=UserAccess(
            id=UUID(int=2), name="Carla", email="c@x", role=role, status=UserStatus.LOCKED
        )
    )


def seats(quantity: int) -> ChangeLicenseSeats:
    return ChangeLicenseSeats(type="change_license_seats", module_code="FIN", new_quantity=quantity)


FIFTY_SEATS = ActionPreview(module=LicenseModule(code="FIN", name="Financeiro", seats=50))


@pytest.mark.parametrize(
    ("action", "preview", "risk", "rule_id"),
    [
        (TICKET, ActionPreview(), "R1", "OPEN_TICKET"),
        (reissue(10), invoice("5000.00"), "R2", "INVOICE_WITHIN_LIMITS"),
        (reissue(11), invoice("100.00"), "R3", "INVOICE_DUE_OVER_10_DAYS"),
        (reissue(5), invoice("5000.01"), "R3", "INVOICE_OVER_5000"),
        (credit("1000.00"), invoice("9000.00"), "R3", "CREDIT_WITHIN_LIMIT"),
        (credit("1000.01"), invoice("9000.00"), "R4", "CREDIT_OVER_1000"),
        (RESET, user(USER), "R2", "RESET_COMMON_USER"),
        (RESET, user(ADMIN), "R3", "RESET_ADMIN"),
        (seats(80), FIFTY_SEATS, "R3", "SEATS_WITHIN_100_PERCENT"),
        (seats(100), FIFTY_SEATS, "R3", "SEATS_WITHIN_100_PERCENT"),
        (seats(1), FIFTY_SEATS, "R3", "SEATS_WITHIN_100_PERCENT"),
        (seats(101), FIFTY_SEATS, "R4", "SEATS_OVER_100_PERCENT"),
        (CANCEL, ActionPreview(), "R4", "CANCEL_CONTRACT"),
        # Sem os dados que a regra exige, nada casa: negar por padrão.
        (reissue(5), ActionPreview(), "R4", "NO_RULE"),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_risk_table(action: Action, preview: ActionPreview, risk: str, rule_id: str) -> None:
    decision = assess_risk(action, preview, TODAY)

    assert (decision.risk, decision.rule_id) == (RiskLevel(risk), rule_id)
    assert decision.approver == {"R2": "requester", "R3": "operator"}.get(risk)


@pytest.mark.parametrize(
    ("action", "common_user"),
    [
        (TICKET, True),
        (reissue(5), True),
        (credit("10.00"), False),
        (RESET, False),
        (seats(80), False),
        (CANCEL, False),
    ],
    ids=["ticket", "reissue", "credit", "reset", "seats", "cancel"],
)
def test_permissions(action: Action, common_user: bool) -> None:
    assert may_request(action, ADMIN)
    assert may_request(action, USER) is common_user
    assert not may_request(action, UserRole.SUPPORT_OPERATOR)  # operador não faz pedidos


def test_deadlines() -> None:
    assert {
        RiskLevel.R2: timedelta(minutes=30),
        RiskLevel.R3: timedelta(hours=24),
    } == APPROVAL_TTL
