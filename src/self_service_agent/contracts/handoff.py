"""Transferência do caso para atendimento humano."""

from typing import Literal
from uuid import UUID

from self_service_agent.contracts.actions import ActionProposal
from self_service_agent.contracts.base import Contract

# Os gatilhos de cada código estão na seção 9.2 do PLANEJAMENTO.md.
EscalationCode = Literal["E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8", "E9"]
Priority = Literal["normal", "high", "urgent"]


class Escalation(Contract):
    """Decisão de transferir o caso, tomada antes de o ticket existir."""

    code: EscalationCode
    priority: Priority
    reason: str


class Handoff(Contract):
    ticket_id: UUID
    code: EscalationCode
    priority: Priority
    customer_goal: str
    steps_taken: list[str]
    proposal: ActionProposal | None
    trace_id: str
