"""Resultado de um turno de conversa, como o cliente o recebe."""

from typing import Literal

from self_service_agent.contracts.base import Contract
from self_service_agent.contracts.specialist import Citation

TurnStatus = Literal["completed", "awaiting_user", "awaiting_approval", "handed_off"]


class TurnReply(Contract):
    status: TurnStatus
    message: str
    citations: list[Citation]
