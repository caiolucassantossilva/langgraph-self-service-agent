from datetime import date, timedelta

from self_service_agent.infra.seed import build_seed, seed_id
from self_service_agent.infra.tables import ContractRow, InvoiceRow, TenantRow, UserRow

REFERENCE = date(2026, 3, 10)


def test_seed_is_deterministic() -> None:
    assert build_seed(REFERENCE).rows == build_seed(REFERENCE).rows


def test_seed_has_the_planned_volume() -> None:
    rows = build_seed(REFERENCE).rows
    assert len(rows[TenantRow]) == 3
    assert len(rows[UserRow]) == 15
    assert len(rows[InvoiceRow]) == 60
    assert len(rows[ContractRow]) == 3


def test_ids_do_not_depend_on_the_reference_date() -> None:
    def ids(reference: date) -> list[object]:
        return [row["id"] for row in build_seed(reference).rows[InvoiceRow]]

    assert ids(REFERENCE) == ids(REFERENCE + timedelta(days=40))


def test_two_tenants_share_invoice_number_1042() -> None:
    invoices = build_seed(REFERENCE).rows[InvoiceRow]
    same_number = [row for row in invoices if row["number"] == "1042"]
    assert len({row["tenant_id"] for row in same_number}) == 2


def test_journey_invoice_is_open_and_due_soon() -> None:
    invoices = {row["id"]: row for row in build_seed(REFERENCE).rows[InvoiceRow]}
    j3 = invoices[seed_id("invoice", "aurora:1042")]
    assert j3["status"] == "open"
    assert j3["due_date"] == REFERENCE + timedelta(days=3)


def test_invoice_dates_are_consistent() -> None:
    for row in build_seed(REFERENCE).rows[InvoiceRow]:
        assert row["issued_on"] <= row["due_date"]


def test_operators_have_no_tenant() -> None:
    for row in build_seed(REFERENCE).rows[UserRow]:
        assert (row["role"] == "support_operator") == (row["tenant_id"] is None)
