from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from self_service_agent.contracts.execution import ExecutionResult

BASE: dict[str, Any] = {
    "proposal_id": str(uuid4()),
    "action_type": "grant_credit",
    "details": {},
    "replayed": False,
}


def test_failure_carries_an_error_code() -> None:
    result = ExecutionResult.model_validate(
        BASE | {"status": "failed", "error_code": "credit_exceeds_balance"}
    )
    assert result.error_code == "credit_exceeds_balance"


@pytest.mark.parametrize(
    "change",
    [
        {"status": "failed", "error_code": None},
        {"status": "succeeded", "error_code": "invoice_not_found"},
        {"status": "failed", "error_code": "codigo_inventado"},
    ],
    ids=["falha-sem-codigo", "sucesso-com-codigo", "codigo-desconhecido"],
)
def test_rejects_inconsistent_results(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ExecutionResult.model_validate(BASE | change)
