from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from self_service_agent.domain import rules
from self_service_agent.domain.errors import RuleViolation
from self_service_agent.domain.models import (
    ContractStatus,
    ContractSummary,
    Invoice,
    InvoiceStatus,
    LicenseModule,
    UserAccess,
    UserRole,
    UserStatus,
)

TODAY = date(2026, 3, 10)


def make_invoice(
    status: InvoiceStatus = InvoiceStatus.OPEN, amount: str = "1000.00", credited: str = "0"
) -> Invoice:
    return Invoice(
        id=uuid4(),
        number="1042",
        amount=Decimal(amount),
        credited=Decimal(credited),
        issued_on=TODAY - timedelta(days=20),
        due_date=TODAY - timedelta(days=5),
        status=status,
    )


def make_contract(status: ContractStatus = ContractStatus.ACTIVE) -> ContractSummary:
    return ContractSummary(
        id=uuid4(),
        number="CT-1",
        status=status,
        starts_on=TODAY,
        modules=(LicenseModule(code="FIN", name="Financeiro", seats=50),),
    )


def test_invoice_overdue_is_derived_from_due_date() -> None:
    assert make_invoice().is_overdue(TODAY)
    assert not make_invoice(InvoiceStatus.PAID).is_overdue(TODAY)


def test_reissue_accepts_open_invoice_with_future_date() -> None:
    rules.check_reissue(make_invoice(), TODAY + timedelta(days=1), TODAY)


@pytest.mark.parametrize(
    ("status", "new_due_date", "code"),
    [
        (InvoiceStatus.PAID, TODAY + timedelta(days=5), "invoice_not_open"),
        (InvoiceStatus.CANCELLED, TODAY + timedelta(days=5), "invoice_not_open"),
        (InvoiceStatus.OPEN, TODAY, "due_date_not_in_future"),
    ],
)
def test_reissue_rejects(status: InvoiceStatus, new_due_date: date, code: str) -> None:
    with pytest.raises(RuleViolation) as error:
        rules.check_reissue(make_invoice(status), new_due_date, TODAY)
    assert error.value.code == code


def test_credit_is_limited_to_the_outstanding_balance() -> None:
    invoice = make_invoice(amount="1000.00", credited="400.00")
    rules.check_credit(invoice, Decimal("600.00"))  # exatamente o saldo
    with pytest.raises(RuleViolation) as error:
        rules.check_credit(invoice, Decimal("600.01"))
    assert error.value.code == "credit_exceeds_balance"


def test_credit_requires_open_invoice() -> None:
    with pytest.raises(RuleViolation, match="não está em aberto"):
        rules.check_credit(make_invoice(InvoiceStatus.PAID), Decimal("1.00"))


@pytest.mark.parametrize("status", [UserStatus.ACTIVE, UserStatus.LOCKED])
def test_access_reset_allows_active_and_locked_users(status: UserStatus) -> None:
    rules.check_access_reset(make_user(status))


def test_access_reset_never_reactivates_disabled_user() -> None:
    with pytest.raises(RuleViolation) as error:
        rules.check_access_reset(make_user(UserStatus.DISABLED))
    assert error.value.code == "user_disabled"


def make_user(status: UserStatus) -> UserAccess:
    return UserAccess(
        id=uuid4(), name="Ana", email="ana@x.example", role=UserRole.CUSTOMER_USER, status=status
    )


def test_seat_change_returns_current_module() -> None:
    module = rules.check_seat_change(make_contract(), "FIN", 80)
    assert module.seats == 50


@pytest.mark.parametrize(
    ("contract", "module_code", "quantity", "code"),
    [
        (make_contract(ContractStatus.CANCELLED), "FIN", 80, "contract_not_found"),
        (make_contract(), "RH", 80, "module_not_found"),
        (make_contract(), "FIN", 50, "seats_unchanged"),
    ],
    ids=["contrato-cancelado", "modulo-inexistente", "mesma-quantidade"],
)
def test_seat_change_rejects(
    contract: ContractSummary, module_code: str, quantity: int, code: str
) -> None:
    with pytest.raises(RuleViolation) as error:
        rules.check_seat_change(contract, module_code, quantity)
    assert error.value.code == code
