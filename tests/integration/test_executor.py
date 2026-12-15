"""Execução de ações: idempotência, atomicidade, concorrência e isolamento."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from self_service_agent.contracts.actions import (
    ActionProposal,
    CancelContract,
    ChangeLicenseSeats,
    GrantCredit,
    OpenTicket,
    ReissueInvoice,
    ResetUserAccess,
    hash_action,
)
from self_service_agent.domain.errors import ActionNotExecutable, ProposalConflict
from self_service_agent.domain.models import UserStatus
from self_service_agent.infra.db import Sessions
from self_service_agent.infra.executor import ActionExecutor
from self_service_agent.infra.repositories import (
    AuditRepository,
    ContractRepository,
    InvoiceRepository,
    UserRepository,
)
from self_service_agent.infra.seed import seed_id

pytestmark = pytest.mark.integration

Propose = Callable[..., ActionProposal]
Count = Callable[..., Awaitable[int]]

AURORA = seed_id("tenant", "aurora")
ROTA_NORTE = seed_id("tenant", "rota-norte")
ANA = seed_id("user", "ana.souza")  # administradora da Aurora
FABIO = seed_id("user", "fabio.nunes")  # administrador da Rota Norte
REFERENCE_DATE = date(2026, 3, 10)  # a mesma do conftest

CREDIT = GrantCredit(type="grant_credit", invoice_number="1042", amount=Decimal("100.00"))


async def test_same_proposal_twice_changes_the_database_once(
    executor: ActionExecutor, propose: Propose, count: Count
) -> None:
    """Critério de pronto da Fase 2."""
    proposal = propose(CREDIT)

    first = await executor.execute(proposal, tenant_id=AURORA, actor_id=ANA)
    second = await executor.execute(proposal, tenant_id=AURORA, actor_id=ANA)

    assert first.status == "succeeded"
    assert not first.replayed
    assert second.replayed
    assert second.details == first.details
    assert await count("credits", f"proposal_id = '{proposal.proposal_id}'") == 1
    assert await count("action_executions") == 1
    assert await count("audit_events") == 1


async def test_concurrent_executions_of_the_same_proposal_apply_once(
    executor: ActionExecutor, propose: Propose, count: Count
) -> None:
    proposal = propose(CREDIT)

    results = await asyncio.gather(
        *(executor.execute(proposal, tenant_id=AURORA, actor_id=ANA) for _ in range(5))
    )

    assert sorted(result.replayed for result in results) == [False, True, True, True, True]
    assert await count("credits", f"proposal_id = '{proposal.proposal_id}'") == 1


async def test_concurrent_credits_never_exceed_the_balance(
    executor: ActionExecutor, sessions: Sessions, propose: Propose
) -> None:
    """Seis propostas diferentes, cada uma com 40% do saldo: só duas cabem."""
    invoices = InvoiceRepository
    async with sessions() as session:
        before = await invoices(session).get_by_number(tenant_id=AURORA, number="1042")
    assert before is not None
    amount = (before.outstanding * Decimal("0.4")).quantize(Decimal("0.01"))
    action = GrantCredit(type="grant_credit", invoice_number="1042", amount=amount)

    results = await asyncio.gather(
        *(
            executor.execute(propose(action, turn_id=str(n)), tenant_id=AURORA, actor_id=ANA)
            for n in range(6)
        )
    )

    assert [result.status for result in results].count("succeeded") == 2
    assert {result.error_code for result in results} == {None, "credit_exceeds_balance"}
    async with sessions() as session:
        after = await invoices(session).get_by_number(tenant_id=AURORA, number="1042")
    assert after is not None
    assert after.credited == 2 * amount


async def test_rule_violation_is_recorded_and_replayed_without_changes(
    executor: ActionExecutor, sessions: Sessions, propose: Propose, count: Count
) -> None:
    proposal = propose(
        ReissueInvoice(type="reissue_invoice", invoice_number="1042", new_due_date=REFERENCE_DATE)
    )

    first = await executor.execute(proposal, tenant_id=AURORA, actor_id=ANA)
    second = await executor.execute(proposal, tenant_id=AURORA, actor_id=ANA)

    assert (first.status, first.error_code) == ("failed", "due_date_not_in_future")
    assert (second.error_code, second.replayed) == ("due_date_not_in_future", True)
    async with sessions() as session:
        invoice = await InvoiceRepository(session).get_by_number(tenant_id=AURORA, number="1042")
    assert invoice is not None
    assert invoice.due_date == REFERENCE_DATE + timedelta(days=3)  # valor do seed
    assert await count("audit_events", "event_type = 'action_failed'") == 1


async def test_unexpected_failure_rolls_back_everything_and_allows_retry(
    executor: ActionExecutor, propose: Propose, count: Count, monkeypatch: pytest.MonkeyPatch
) -> None:
    proposal = propose(OpenTicket(type="open_ticket", subject="Erro", description="Detalhes"))

    async def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("banco caiu no meio")

    with monkeypatch.context() as patch:
        patch.setattr(AuditRepository, "record", broken)
        with pytest.raises(RuntimeError):
            await executor.execute(proposal, tenant_id=AURORA, actor_id=ANA)

    # A mutação, a reserva e a auditoria são uma transação só: nada ficou.
    assert await count("tickets") == 0
    assert await count("action_executions") == 0

    retry = await executor.execute(proposal, tenant_id=AURORA, actor_id=ANA)
    assert (retry.status, retry.replayed) == ("succeeded", False)
    assert await count("tickets") == 1


async def test_reused_proposal_id_with_another_action_is_rejected(
    executor: ActionExecutor, propose: Propose, count: Count
) -> None:
    original = propose(CREDIT)
    await executor.execute(original, tenant_id=AURORA, actor_id=ANA)
    other = CREDIT.model_copy(update={"amount": Decimal("999.00")})
    forged = ActionProposal(
        proposal_id=original.proposal_id,
        payload_hash=hash_action(other),
        action=other,
        justification="outra coisa",
    )

    with pytest.raises(ProposalConflict):
        await executor.execute(forged, tenant_id=AURORA, actor_id=ANA)
    assert await count("credits", f"proposal_id = '{original.proposal_id}'") == 1


async def test_proposal_executed_by_another_tenant_is_rejected(
    executor: ActionExecutor, propose: Propose
) -> None:
    proposal = propose(CREDIT)
    await executor.execute(proposal, tenant_id=AURORA, actor_id=ANA)

    with pytest.raises(ProposalConflict):
        await executor.execute(proposal, tenant_id=ROTA_NORTE, actor_id=FABIO)


async def test_contract_cancellation_is_never_executed(
    executor: ActionExecutor, propose: Propose, count: Count
) -> None:
    action = CancelContract(type="cancel_contract", contract_id=seed_id("contract", "aurora"))

    with pytest.raises(ActionNotExecutable):
        await executor.execute(propose(action), tenant_id=AURORA, actor_id=ANA)
    assert await count("action_executions") == 0
    assert await count("contracts", "status = 'active'") == 3


async def test_actions_resolve_resources_only_inside_the_token_tenant(
    executor: ActionExecutor, sessions: Sessions, propose: Propose
) -> None:
    """Usuário e fatura de outro tenant se comportam como inexistentes."""
    other_tenant_user = seed_id("user", "isabela.costa")  # bloqueada, da Rota Norte
    reset = propose(ResetUserAccess(type="reset_user_access", target_user_id=other_tenant_user))
    credit = propose(CREDIT, turn_id="2")  # a 1042 da Rota Norte está paga

    reset_result = await executor.execute(reset, tenant_id=AURORA, actor_id=ANA)
    credit_result = await executor.execute(credit, tenant_id=ROTA_NORTE, actor_id=FABIO)

    assert reset_result.error_code == "user_not_found"
    assert credit_result.error_code == "invoice_not_open"
    async with sessions() as session:
        user = await UserRepository(session).get(tenant_id=ROTA_NORTE, user_id=other_tenant_user)
        aurora_1042 = await InvoiceRepository(session).get_by_number(
            tenant_id=AURORA, number="1042"
        )
    assert user is not None
    assert user.status is UserStatus.LOCKED
    assert aurora_1042 is not None
    assert aurora_1042.credited == 0


async def test_each_action_applies_its_change(
    executor: ActionExecutor, sessions: Sessions, propose: Propose
) -> None:
    new_due_date = REFERENCE_DATE + timedelta(days=5)
    carla = seed_id("user", "carla.dias")  # bloqueada
    actions = [
        ReissueInvoice(type="reissue_invoice", invoice_number="1042", new_due_date=new_due_date),
        ResetUserAccess(type="reset_user_access", target_user_id=carla),
        ChangeLicenseSeats(type="change_license_seats", module_code="FIN", new_quantity=80),
        OpenTicket(type="open_ticket", subject="Dúvida", description="Fechamento fiscal"),
    ]

    results = [
        await executor.execute(propose(action), tenant_id=AURORA, actor_id=ANA)
        for action in actions
    ]

    assert [result.status for result in results] == ["succeeded"] * 4
    assert results[2].details == {"module_code": "FIN", "previous_seats": 50, "seats": 80}
    async with sessions() as session:
        invoice = await InvoiceRepository(session).get_by_number(tenant_id=AURORA, number="1042")
        user = await UserRepository(session).get(tenant_id=AURORA, user_id=carla)
        contract = await ContractRepository(session).get_active(tenant_id=AURORA)
    assert invoice is not None
    assert invoice.due_date == new_due_date
    assert user is not None
    assert user.status is UserStatus.ACTIVE
    assert contract is not None
    fin = contract.module("FIN")
    assert fin is not None
    assert fin.seats == 80


async def test_audit_events_are_append_only(
    executor: ActionExecutor, sessions: Sessions, propose: Propose
) -> None:
    await executor.execute(propose(CREDIT), tenant_id=AURORA, actor_id=ANA)

    for statement in ("UPDATE audit_events SET event_type = 'x'", "DELETE FROM audit_events"):
        async with sessions() as session:
            with pytest.raises(DBAPIError, match="somente inserção"):
                await session.execute(text(statement))
