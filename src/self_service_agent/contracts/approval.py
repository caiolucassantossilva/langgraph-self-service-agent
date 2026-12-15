"""Política de risco e aprovação humana."""

from enum import StrEnum
from typing import Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, model_validator

from self_service_agent.contracts.actions import ActionProposal
from self_service_agent.contracts.base import Contract

Approver = Literal["requester", "operator"]


class RiskLevel(StrEnum):
    R0 = "R0"  # somente leitura
    R1 = "R1"  # escrita reversível de baixo impacto
    R2 = "R2"  # exige confirmação do solicitante
    R3 = "R3"  # exige aprovação de operador
    R4 = "R4"  # o agente nunca executa


_REQUIRED_APPROVER: dict[RiskLevel, Approver] = {
    RiskLevel.R2: "requester",
    RiskLevel.R3: "operator",
}


class PolicyDecision(Contract):
    risk: RiskLevel
    rule_id: str
    reason: str
    approver: Approver | None
    policy_version: str

    @model_validator(mode="after")
    def _approver_matches_risk(self) -> Self:
        expected = _REQUIRED_APPROVER.get(self.risk)
        if self.approver != expected:
            raise ValueError(f"risco {self.risk} exige approver={expected!r}")
        return self


class ApprovalRequest(Contract):
    """Payload exibido a quem decide."""

    approval_id: UUID
    proposal: ActionProposal
    policy: PolicyDecision
    before: dict[str, str | int | None]
    after: dict[str, str | int | None]
    expires_at: AwareDatetime


class ApprovalDecision(Contract):
    decision: Literal["approved", "rejected", "expired"]
    decided_by: UUID | None
    reason: str | None = None

    @model_validator(mode="after")
    def _only_expiration_has_no_author(self) -> Self:
        if (self.decision == "expired") != (self.decided_by is None):
            raise ValueError("decided_by é obrigatório, exceto quando a aprovação expira")
        return self
