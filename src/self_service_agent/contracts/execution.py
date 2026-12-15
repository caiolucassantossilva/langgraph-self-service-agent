"""Resultado da execução de uma proposta de ação."""

from typing import Literal, Self
from uuid import UUID

from pydantic import JsonValue, model_validator

from self_service_agent.contracts.base import Contract
from self_service_agent.domain.errors import RuleViolationCode


class ExecutionResult(Contract):
    proposal_id: UUID
    action_type: str
    status: Literal["succeeded", "failed"]
    details: dict[str, JsonValue]  # ex.: valores antes e depois, ID do recurso criado
    error_code: RuleViolationCode | None
    replayed: bool  # True quando a proposta já tinha sido executada antes

    @model_validator(mode="after")
    def _error_only_on_failure(self) -> Self:
        if (self.status == "failed") != (self.error_code is not None):
            raise ValueError("error_code é obrigatório na falha e proibido no sucesso")
        return self
