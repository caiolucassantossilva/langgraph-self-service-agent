"""Rotas de aprovação."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from self_service_agent.api.auth import CurrentPrincipal
from self_service_agent.api.deps import Services
from self_service_agent.api.errors import problems
from self_service_agent.application.views import approval_view
from self_service_agent.contracts.approval import ApprovalView
from self_service_agent.contracts.turn import TurnReply
from self_service_agent.infra.approvals import MAX_REASON

router = APIRouter(prefix="/v1/approvals", tags=["approvals"])


class DecisionIn(BaseModel):
    # `expired` não é aceito: só o sistema expira.
    decision: Literal["approved", "rejected"]
    payload_hash: str = Field(max_length=80, description="O `payload_hash` da solicitação lida.")
    reason: str | None = Field(default=None, max_length=MAX_REASON)


class DecisionView(BaseModel):
    approval_id: UUID
    status: Literal["approved", "rejected"]
    reply: TurnReply | None = Field(
        description="Resposta da conversa já retomada. Nula se a retomada ficou para depois."
    )


@router.get("", responses=problems())
async def list_approvals(
    services: Services,
    principal: CurrentPrincipal,
    status: Annotated[Literal["pending"], Query()] = "pending",
) -> list[ApprovalView]:
    """O que a pessoa pode decidir: o operador, a fila; o cliente, as próprias confirmações."""
    if principal.is_operator:
        records = await services.approvals.list_pending_for_operators()
    else:
        records = await services.approvals.list_pending_for_requester(principal.user_id)
    return [approval_view(record.request, record.conversation_id) for record in records]


@router.post("/{approval_id}/decision", responses=problems(403, 404, 409, 410))
async def decide_approval(
    approval_id: UUID, body: DecisionIn, services: Services, principal: CurrentPrincipal
) -> DecisionView:
    """Grava a decisão e retoma a conversa."""
    result = await services.flow.decide(
        approval_id,
        actor_id=principal.user_id,
        decision=body.decision,
        payload_hash=body.payload_hash,
        reason=body.reason,
    )
    return DecisionView(
        approval_id=approval_id, status=body.decision, reply=result.reply if result else None
    )
