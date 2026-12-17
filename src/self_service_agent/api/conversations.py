"""Rotas de conversa e de mensagens."""

from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field

from self_service_agent.api.auth import CurrentPrincipal, Customer, Operator
from self_service_agent.api.deps import Services
from self_service_agent.api.errors import problem_for, problems
from self_service_agent.application.conversations import RunningTurn, TurnStarted
from self_service_agent.application.views import approval_view
from self_service_agent.contracts.approval import ApprovalView
from self_service_agent.contracts.turn import TurnResponse, TurnStatus
from self_service_agent.graph.conversation import StepCompleted, StepStarted
from self_service_agent.policy.limits import TurnLimits

router = APIRouter(prefix="/v1/conversations", tags=["conversations"])


class ConversationCreated(BaseModel):
    conversation_id: UUID


class MessageView(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ConversationView(BaseModel):
    conversation_id: UUID
    created_at: datetime
    status: TurnStatus | None = Field(description="Nulo enquanto nenhum turno terminou.")
    messages: list[MessageView]
    pending_approval: ApprovalView | None


class CheckpointView(BaseModel):
    checkpoint_id: str
    created_at: datetime | None
    step: int
    next_nodes: list[str]


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=TurnLimits().max_input_chars)


@router.post("", status_code=201, responses=problems(403))
async def create_conversation(services: Services, customer: Customer) -> ConversationCreated:
    """Cria uma conversa vazia, que é a thread do LangGraph."""
    assert customer.tenant_id is not None  # noqa: S101  # só operadores não têm cliente
    conversation_id = await services.conversations.create(
        tenant_id=customer.tenant_id, user_id=customer.user_id
    )
    return ConversationCreated(conversation_id=conversation_id)


@router.get("/{conversation_id}", responses=problems(404))
async def get_conversation(
    conversation_id: UUID, services: Services, reader: CurrentPrincipal
) -> ConversationView:
    """Mensagens, situação e aprovação pendente. Para o dono ou um operador."""
    detail = await services.conversations.get(conversation_id, reader)
    return ConversationView(
        conversation_id=detail.id,
        created_at=detail.created_at,
        status=detail.status,
        messages=[MessageView(**message) for message in detail.messages],
        pending_approval=approval_view(detail.pending, detail.id) if detail.pending else None,
    )


@router.get("/{conversation_id}/checkpoints", responses=problems(403, 404))
async def list_checkpoints(
    conversation_id: UUID, services: Services, operator: Operator
) -> list[CheckpointView]:
    """Histórico do grafo, do mais recente ao mais antigo, para estudo e depuração."""
    points = await services.conversations.checkpoints(conversation_id, operator)
    return [
        CheckpointView.model_validate(point, from_attributes=True, strict=False) for point in points
    ]


async def start_turn(
    conversation_id: UUID,
    body: MessageIn,
    services: Services,
    customer: Customer,
    idempotency_key: Annotated[
        UUID, Header(description="Um UUID por mensagem. Repita-o ao reenviar a mesma.")
    ],
) -> RunningTurn:
    """Como dependência, as recusas viram erro HTTP antes de o SSE começar."""
    return await services.conversations.start_turn(
        conversation_id, sender=customer, content=body.content, idempotency_key=idempotency_key
    )


StartedTurn = Annotated[RunningTurn, Depends(start_turn)]


@router.post("/{conversation_id}/messages", responses=problems(403, 404, 409))
async def send_message(turn: StartedTurn) -> TurnResponse:
    """Executa um turno e responde ao final."""
    return await turn.response()


@router.post(
    "/{conversation_id}/messages/stream",
    response_class=EventSourceResponse,
    responses=problems(403, 404, 409),
)
async def stream_message(turn: StartedTurn) -> AsyncIterator[ServerSentEvent]:
    """O mesmo turno, por SSE.

    Eventos: `turn.started`, `step.started`, `step.completed`, `approval.required` na pausa
    e, por último, `message.completed` ou `error`.
    """
    try:
        async for event in turn.events():
            match event:
                case TurnStarted():
                    data = {"turn_id": str(event.turn_id), "trace_id": event.trace_id}
                    yield ServerSentEvent(event="turn.started", data=data)
                case StepStarted():
                    yield ServerSentEvent(event="step.started", data={"node": event.node})
                case StepCompleted():
                    data_done = {"node": event.node, "duration_ms": event.duration_ms}
                    yield ServerSentEvent(event="step.completed", data=data_done)
        response = await turn.response()
    except Exception as error:  # o status 200 já foi enviado: o erro vai como evento
        problem = problem_for(error).model_dump(exclude_none=True)
        yield ServerSentEvent(event="error", data=problem)
        return
    if response.pending_approval is not None:
        yield ServerSentEvent(
            event="approval.required", data=response.pending_approval.model_dump(mode="json")
        )
    yield ServerSentEvent(event="message.completed", data=response.model_dump(mode="json"))
