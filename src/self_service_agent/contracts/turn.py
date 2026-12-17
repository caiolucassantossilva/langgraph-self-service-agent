"""Resultado de um turno de conversa, como o cliente o recebe."""

from typing import Literal
from uuid import UUID

from self_service_agent.contracts.approval import ApprovalView
from self_service_agent.contracts.base import Contract
from self_service_agent.contracts.specialist import Citation

TurnStatus = Literal["completed", "awaiting_user", "awaiting_approval", "handed_off"]


class TurnReply(Contract):
    status: TurnStatus
    message: str
    citations: list[Citation]


class TurnResponse(TurnReply):
    """Corpo da resposta da API. Também é gravado, para repetir a resposta a um reenvio."""

    conversation_id: UUID
    turn_id: UUID
    pending_approval: ApprovalView | None
    trace_id: str
