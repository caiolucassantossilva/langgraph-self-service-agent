from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from self_service_agent.contracts.specialist import CannotResolve, NeedsInfo, SpecialistResult
from self_service_agent.contracts.triage import Intent, TriageResult

TRIAGE: dict[str, Any] = {
    "intent": "billing",
    "secondary_intents": [],
    "confidence": 0.9,
    "summary": "Cliente quer a segunda via da fatura 1042",
    "clarifying_question": None,
}
RESULT: TypeAdapter[SpecialistResult] = TypeAdapter(SpecialistResult)


def test_triage_accepts_a_valid_payload() -> None:
    assert TriageResult.model_validate(TRIAGE).intent is Intent.BILLING


@pytest.mark.parametrize(
    "change",
    [{"intent": "vendas"}, {"confidence": 1.2}, {"summary": "x" * 301}, {"extra": True}],
    ids=["intencao", "confianca", "resumo", "campo-extra"],
)
def test_triage_rejects_invalid_values(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TriageResult.model_validate(TRIAGE | change)


def test_specialist_result_is_selected_by_kind() -> None:
    needs_info = RESULT.validate_python({"kind": "needs_info", "question": "Qual fatura?"})
    cannot = RESULT.validate_python({"kind": "cannot_resolve", "reason": "no_evidence"})

    assert isinstance(needs_info, NeedsInfo)
    assert isinstance(cannot, CannotResolve)
    with pytest.raises(ValidationError):
        RESULT.validate_python({"kind": "needs_info", "reason": "no_evidence"})
