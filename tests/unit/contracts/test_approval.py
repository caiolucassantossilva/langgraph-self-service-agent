from uuid import uuid4

import pytest
from pydantic import ValidationError

from self_service_agent.contracts.approval import (
    ApprovalDecision,
    Approver,
    PolicyDecision,
    RiskLevel,
)


def policy(risk: RiskLevel, approver: Approver | None) -> PolicyDecision:
    return PolicyDecision(
        risk=risk, rule_id="TESTE", reason="teste", approver=approver, policy_version="1"
    )


@pytest.mark.parametrize(
    ("risk", "approver"),
    [
        (RiskLevel.R0, None),
        (RiskLevel.R1, None),
        (RiskLevel.R2, "requester"),
        (RiskLevel.R3, "operator"),
        (RiskLevel.R4, None),
    ],
)
def test_accepts_the_approver_required_by_the_risk(
    risk: RiskLevel, approver: Approver | None
) -> None:
    assert policy(risk, approver).approver == approver


@pytest.mark.parametrize(
    ("risk", "approver"),
    [(RiskLevel.R3, "requester"), (RiskLevel.R3, None), (RiskLevel.R4, "operator")],
)
def test_rejects_an_approver_that_does_not_match_the_risk(
    risk: RiskLevel, approver: Approver | None
) -> None:
    with pytest.raises(ValidationError):
        policy(risk, approver)


def test_decision_by_a_person_requires_the_author() -> None:
    assert ApprovalDecision(decision="approved", decided_by=uuid4())
    with pytest.raises(ValidationError):
        ApprovalDecision(decision="approved", decided_by=None)


def test_expiration_has_no_author() -> None:
    assert ApprovalDecision(decision="expired", decided_by=None)
    with pytest.raises(ValidationError):
        ApprovalDecision(decision="expired", decided_by=uuid4())
