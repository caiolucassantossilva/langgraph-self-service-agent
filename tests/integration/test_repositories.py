"""Leituras por tenant e restrições do banco."""

from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError

from self_service_agent.domain.models import InvoiceStatus, UserRole
from self_service_agent.infra.db import Sessions
from self_service_agent.infra.repositories import (
    ContractRepository,
    CreditRepository,
    InvoiceRepository,
    UserRepository,
)
from self_service_agent.infra.seed import seed_id

pytestmark = pytest.mark.integration

AURORA = seed_id("tenant", "aurora")
ROTA_NORTE = seed_id("tenant", "rota-norte")


async def test_invoice_list_contains_only_the_tenant_invoices(sessions: Sessions) -> None:
    async with sessions() as session:
        aurora = await InvoiceRepository(session).list(tenant_id=AURORA)
        rota_norte = await InvoiceRepository(session).list(tenant_id=ROTA_NORTE)

    assert len(aurora) == len(rota_norte) == 20
    assert not {invoice.id for invoice in aurora} & {invoice.id for invoice in rota_norte}


async def test_same_invoice_number_resolves_inside_each_tenant(sessions: Sessions) -> None:
    async with sessions() as session:
        repository = InvoiceRepository(session)
        aurora = await repository.get_by_number(tenant_id=AURORA, number="1042")
        rota_norte = await repository.get_by_number(tenant_id=ROTA_NORTE, number="1042")
        missing = await repository.get_by_number(
            tenant_id=seed_id("tenant", "bem-viver"), number="1042"
        )

    assert aurora is not None
    assert rota_norte is not None
    assert (aurora.status, aurora.amount) == (InvoiceStatus.OPEN, Decimal("3480.00"))
    assert (rota_norte.status, rota_norte.amount) == (InvoiceStatus.PAID, Decimal("12950.00"))
    assert missing is None


async def test_invoice_status_filter_and_credited_total(sessions: Sessions) -> None:
    async with sessions() as session:
        repository = InvoiceRepository(session)
        open_invoices = await repository.list(tenant_id=AURORA, status=InvoiceStatus.OPEN)
        credited = await repository.get_by_number(tenant_id=AURORA, number="1049")

    assert open_invoices
    assert all(invoice.status is InvoiceStatus.OPEN for invoice in open_invoices)
    in_list = next(invoice for invoice in open_invoices if invoice.number == "1049")
    assert credited is not None
    assert credited.credited == in_list.credited == Decimal("150.00")
    assert credited.outstanding == credited.amount - Decimal("150.00")


async def test_user_from_another_tenant_is_not_found(sessions: Sessions) -> None:
    async with sessions() as session:
        repository = UserRepository(session)
        own = await repository.get(tenant_id=AURORA, user_id=seed_id("user", "ana.souza"))
        foreign = await repository.get(tenant_id=AURORA, user_id=seed_id("user", "fabio.nunes"))

    assert own is not None
    assert foreign is None


async def test_operators_never_appear_in_customer_lists(sessions: Sessions) -> None:
    async with sessions() as session:
        users = await UserRepository(session).list(tenant_id=AURORA)

    assert len(users) == 5
    assert UserRole.SUPPORT_OPERATOR not in {user.role for user in users}


async def test_active_contract_has_its_modules(sessions: Sessions) -> None:
    async with sessions() as session:
        contract = await ContractRepository(session).get_active(tenant_id=AURORA)

    assert contract is not None
    assert [(m.code, m.seats) for m in contract.modules] == [("EST", 10), ("FIN", 50), ("FIS", 20)]


async def test_database_rejects_credit_linked_to_another_tenant_invoice(
    sessions: Sessions,
) -> None:
    """A chave estrangeira composta barra o vínculo mesmo se o código errar."""
    async with sessions() as session:
        with pytest.raises(IntegrityError, match="fk_credits_invoice_id_tenant_id_invoices"):
            await CreditRepository(session).add(
                tenant_id=AURORA,
                invoice_id=seed_id("invoice", "rota-norte:1042"),
                amount=Decimal("10.00"),
                reason="teste",
            )
