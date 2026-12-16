"""Saída da triagem."""

from enum import StrEnum

from pydantic import Field

from self_service_agent.contracts.base import Contract


class Intent(StrEnum):
    KNOWLEDGE = "knowledge"
    BILLING = "billing"
    ACCESS = "access"
    HUMAN_REQUEST = "human_request"
    SENSITIVE = "sensitive"  # jurídico, incidente de segurança, vazamento
    PREFERENCES = "preferences"  # como quer ser atendido, ou o que lembramos dele
    OUT_OF_SCOPE = "out_of_scope"
    UNCLEAR = "unclear"


class TriageResult(Contract):
    intent: Intent
    secondary_intents: list[Intent]
    # Autoavaliação do modelo, não uma probabilidade calibrada.
    confidence: float = Field(ge=0, le=1)
    summary: str = Field(max_length=300)
    clarifying_question: str | None
