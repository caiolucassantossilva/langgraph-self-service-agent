from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from self_service_agent.contracts.actions import (
    Action,
    ActionDraft,
    ActionProposal,
    ChangeLicenseSeats,
    GrantCredit,
    ReissueInvoice,
    hash_action,
)

ACTION: TypeAdapter[Action] = TypeAdapter(Action)


def draft(quantity: int = 80, justification: str = "Pedido do cliente") -> ActionDraft:
    return ActionDraft(
        action=ChangeLicenseSeats(
            type="change_license_seats", module_code="FISCAL", new_quantity=quantity
        ),
        justification=justification,
    )


def test_discriminator_selects_the_action_type() -> None:
    action = ACTION.validate_python(
        {"type": "reissue_invoice", "invoice_number": "1042", "new_due_date": "2026-12-20"}
    )

    assert action == ReissueInvoice(
        type="reissue_invoice", invoice_number="1042", new_due_date=date(2026, 12, 20)
    )


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({"type": "delete_tenant"}, id="tipo-desconhecido"),
        pytest.param(
            {"type": "cancel_contract", "invoice_number": "1042"}, id="campos-de-outra-acao"
        ),
        pytest.param(
            {"type": "change_license_seats", "module_code": "FISCAL", "new_quantity": 0},
            id="quantidade-zero",
        ),
        pytest.param(
            {"type": "grant_credit", "invoice_number": "1042", "amount": "-5"}, id="valor-negativo"
        ),
        pytest.param(
            {
                "type": "change_license_seats",
                "module_code": "FISCAL",
                "new_quantity": 80,
                "tenant_id": "outro",
            },
            id="tenant-informado-pelo-modelo",
        ),
    ],
)
def test_rejects_invalid_actions(payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ACTION.validate_python(payload)


def test_same_action_in_the_same_turn_has_the_same_identity() -> None:
    first = ActionProposal.from_draft(draft(), thread_id="t1", turn_id="1")
    again = ActionProposal.from_draft(
        draft(justification="Outro texto"), thread_id="t1", turn_id="1"
    )

    assert again.proposal_id == first.proposal_id
    assert again.payload_hash == first.payload_hash


def test_identity_changes_with_content_and_turn() -> None:
    proposals = [
        ActionProposal.from_draft(draft(), thread_id="t1", turn_id="1"),
        ActionProposal.from_draft(draft(quantity=81), thread_id="t1", turn_id="1"),
        ActionProposal.from_draft(draft(), thread_id="t1", turn_id="2"),
        ActionProposal.from_draft(draft(), thread_id="t2", turn_id="1"),
    ]

    assert len({p.proposal_id for p in proposals}) == 4


def test_equivalent_amounts_have_the_same_hash() -> None:
    hashes = {
        hash_action(GrantCredit(type="grant_credit", invoice_number="1", amount=Decimal(amount)))
        for amount in ("10", "10.0", "10.00")
    }

    assert len(hashes) == 1


def test_survives_json_round_trip() -> None:
    proposal = ActionProposal.from_draft(draft(), thread_id="t1", turn_id="1")

    assert ActionProposal.model_validate(proposal.model_dump(mode="json")) == proposal


def test_rejects_an_action_changed_after_the_hash() -> None:
    data = ActionProposal.from_draft(draft(), thread_id="t1", turn_id="1").model_dump(mode="json")
    data["action"]["new_quantity"] = 8000

    with pytest.raises(ValidationError, match="payload_hash"):
        ActionProposal.model_validate(data)
