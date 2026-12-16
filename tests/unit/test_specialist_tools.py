"""Esquemas e validação das ferramentas dos especialistas."""

import pytest
from pydantic import ValidationError

from self_service_agent.contracts.actions import GrantCredit, ReissueInvoice
from self_service_agent.graph.specialists.tools import ProposalTool, portable_schema


def test_portable_schema_keeps_only_what_both_providers_accept() -> None:
    schema = {
        "title": "Args",
        "type": "object",
        "properties": {
            "amount": {
                "anyOf": [{"type": "number", "exclusiveMinimum": 0}, {"type": "string"}],
                "title": "Amount",
            },
            "kind": {"const": "credit", "type": "string"},
            "note": {"anyOf": [{"type": "string", "maxLength": 10}, {"type": "null"}]},
        },
        "required": ["amount"],
    }

    assert portable_schema(schema) == {
        "type": "object",
        "properties": {
            "amount": {"type": "number"},
            "kind": {"enum": ["credit"], "type": "string"},
            "note": {"type": "string"},
        },
        "required": ["amount"],
        "additionalProperties": False,
    }


def test_proposal_tool_is_derived_from_the_action_contract() -> None:
    tool = ProposalTool(ReissueInvoice, "Segunda via")

    function = tool.definition()["function"]

    assert function["name"] == "propose_reissue_invoice"
    assert set(function["parameters"]["properties"]) == {
        "invoice_number",
        "new_due_date",
        "justification",
    }
    assert "type" not in function["parameters"]["required"]


def test_proposal_arguments_become_a_validated_draft() -> None:
    tool = ProposalTool(GrantCredit, "Crédito")

    draft = tool.parse('{"invoice_number": "1042", "amount": 150.5, "justification": "acordo"}')

    assert draft.action == GrantCredit(type="grant_credit", invoice_number="1042", amount=150.5)
    assert draft.justification == "acordo"


@pytest.mark.parametrize(
    "arguments",
    [
        '{"invoice_number": "1042", "amount": -1, "justification": "x"}',
        '{"invoice_number": "1042", "amount": 10, "justification": "x", "tenant_id": "y"}',
        '{"invoice_number": "1042", "amount": 10}',
    ],
    ids=["valor-negativo", "campo-extra", "sem-justificativa"],
)
def test_invalid_proposal_arguments_are_rejected(arguments: str) -> None:
    with pytest.raises(ValidationError):
        ProposalTool(GrantCredit, "Crédito").parse(arguments)


def test_the_model_cannot_choose_the_action_type() -> None:
    draft = ProposalTool(GrantCredit, "Crédito").parse(
        '{"type": "cancel_contract", "invoice_number": "1", "amount": 1, "justification": "x"}'
    )

    assert draft.action.type == "grant_credit"
