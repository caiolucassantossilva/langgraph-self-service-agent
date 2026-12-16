"""Consultas que as ferramentas usam, sempre dentro do cliente informado."""

import pytest

from self_service_agent.domain.models import InvoiceStatus
from self_service_agent.infra.db import Sessions
from self_service_agent.infra.seed import seed_id
from self_service_agent.infra.services import PostgresDomainServices

pytestmark = pytest.mark.integration

AURORA = seed_id("tenant", "aurora")
ROTA_NORTE = seed_id("tenant", "rota-norte")


async def test_same_invoice_number_is_different_per_tenant(sessions: Sessions) -> None:
    services = PostgresDomainServices(sessions)

    aurora = await services.get_invoice(tenant_id=AURORA, number="1042")
    rota_norte = await services.get_invoice(tenant_id=ROTA_NORTE, number="1042")

    assert aurora is not None and rota_norte is not None
    assert (aurora.status, str(aurora.amount)) == (InvoiceStatus.OPEN, "3480.00")
    assert (rota_norte.status, str(rota_norte.amount)) == (InvoiceStatus.PAID, "12950.00")


async def test_listings_only_bring_the_tenant_records(sessions: Sessions) -> None:
    services = PostgresDomainServices(sessions)

    invoices = await services.list_invoices(tenant_id=AURORA, status=InvoiceStatus.OPEN)
    users = await services.list_users(tenant_id=AURORA)
    contract = await services.get_contract(tenant_id=AURORA)

    assert invoices and all(i.status is InvoiceStatus.OPEN for i in invoices)
    assert {i.id for i in invoices} <= {
        seed_id("invoice", f"aurora:{n}") for n in range(1031, 1051)
    }
    assert {u.name for u in users} == {
        "Ana Souza",
        "Bruno Lima",
        "Carla Dias",
        "Diego Rocha",
        "Elisa Prado",
    }
    assert contract is not None
    assert [m.code for m in contract.modules] == ["EST", "FIN", "FIS"]


async def test_status_page_is_simulated(sessions: Sessions) -> None:
    status = await PostgresDomainServices(sessions).service_status()

    assert any(s.component.startswith("Fiscal") and s.message for s in status)
