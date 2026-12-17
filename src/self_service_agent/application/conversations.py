"""Turnos pedidos pela API: posse, trava, idempotência e eventos.

O turno roda em uma tarefa própria, e não na da requisição. Se o cliente desconectar, o
turno termina e a resposta fica gravada; repetir o envio com a mesma chave a devolve.
"""

import asyncio
import hashlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from self_service_agent.application.approval_flow import ApprovalFlow, ContextFactory
from self_service_agent.application.views import approval_view
from self_service_agent.contracts.approval import ApprovalRequest
from self_service_agent.contracts.identity import Principal
from self_service_agent.contracts.turn import TurnReply, TurnResponse, TurnStatus
from self_service_agent.domain.errors import (
    ConversationBusy,
    ConversationNotFound,
    IdempotencyKeyReused,
)
from self_service_agent.graph.builder import SupportGraph
from self_service_agent.graph.conversation import (
    ApprovalPending,
    CheckpointInfo,
    Conversation,
    Step,
)
from self_service_agent.graph.state import ChatMessage
from self_service_agent.infra.approvals import ApprovalService
from self_service_agent.infra.db import Sessions
from self_service_agent.infra.directory import ConversationOwner, find_owner
from self_service_agent.infra.locks import conversation_lock
from self_service_agent.infra.repositories import ConversationRepository, Turn, TurnRepository
from self_service_agent.policy.masking import mask_sensitive

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TurnStarted:
    turn_id: UUID
    trace_id: str


TurnEvent = TurnStarted | Step


@dataclass(frozen=True)
class ConversationDetail:
    id: UUID
    created_at: datetime
    status: TurnStatus | None  # None enquanto nenhum turno terminou
    messages: list[ChatMessage]
    pending: ApprovalRequest | None


class RunningTurn:
    """Um turno em andamento. Quem acompanha pode sair sem interrompê-lo."""

    def __init__(self, run: Callable[["RunningTurn"], Awaitable[TurnResponse]]) -> None:
        self._events: asyncio.Queue[TurnEvent | None] = asyncio.Queue()
        self._first: TurnEvent | None = None
        self.task = asyncio.create_task(self._execute(run))

    def emit(self, event: TurnEvent) -> None:
        self._events.put_nowait(event)

    async def wait_started(self) -> None:
        """Retorna quando o turno foi aceito. Uma recusa é levantada aqui."""
        self._first = await self._events.get()
        if self._first is None:
            await self.response()

    async def events(self) -> AsyncIterator[TurnEvent]:
        event = self._first
        while event is not None:
            yield event
            event = await self._events.get()

    async def response(self) -> TurnResponse:
        return await asyncio.shield(self.task)

    async def _execute(
        self, run: Callable[["RunningTurn"], Awaitable[TurnResponse]]
    ) -> TurnResponse:
        try:
            return await run(self)
        finally:
            self._events.put_nowait(None)


class ConversationService:
    def __init__(
        self,
        *,
        sessions: Sessions,
        lock_sessions: Sessions,
        graph: SupportGraph,
        approvals: ApprovalService,
        flow: ApprovalFlow,
        make_context: ContextFactory,
    ) -> None:
        self._sessions = sessions
        self._lock_sessions = lock_sessions
        self._graph = graph
        self._approvals = approvals
        self._flow = flow
        self._make_context = make_context
        self._running: set[asyncio.Task[TurnResponse]] = set()

    async def create(self, *, tenant_id: UUID, user_id: UUID) -> UUID:
        async with self._sessions.begin() as session:
            return await ConversationRepository(session).create(
                tenant_id=tenant_id, user_id=user_id
            )

    async def get(self, conversation_id: UUID, reader: Principal) -> ConversationDetail:
        owner = await self._owner(conversation_id, reader)
        conversation = await self._open(conversation_id, owner)
        state = (await self._graph.aget_state(conversation.config)).values
        reply = state.get("reply")
        return ConversationDetail(
            id=conversation_id,
            created_at=owner.created_at,
            status=TurnReply.model_validate(reply).status if reply else None,
            messages=state.get("messages", []),
            pending=await conversation.pending_approval(),
        )

    async def checkpoints(self, conversation_id: UUID, reader: Principal) -> list[CheckpointInfo]:
        owner = await self._owner(conversation_id, reader)
        return await (await self._open(conversation_id, owner)).checkpoints()

    async def start_turn(
        self, conversation_id: UUID, *, sender: Principal, content: str, idempotency_key: UUID
    ) -> RunningTurn:
        """Inicia o turno e retorna assim que ele é aceito.

        Raises: ConversationNotFound, ConversationBusy, ApprovalPending, IdempotencyKeyReused.
        """
        owner = await self._owner(conversation_id, sender)
        if owner.user_id != sender.user_id:  # um operador lê, mas não fala pelo cliente
            raise ConversationNotFound("conversa não encontrada")
        # O texto original não passa daqui: nem o checkpoint do turno o guarda.
        masked = mask_sensitive(content).text

        async def run(turn: RunningTurn) -> TurnResponse:
            return await self._run(turn, conversation_id, owner, masked, idempotency_key)

        running = RunningTurn(run)
        self._running.add(running.task)
        running.task.add_done_callback(self._finished)
        await running.wait_started()
        return running

    async def drain(self, timeout_seconds: float) -> None:
        """Espera os turnos em andamento, para o processo encerrar sem cortá-los."""
        if not self._running:
            return
        _, unfinished = await asyncio.wait(self._running, timeout=timeout_seconds)
        for task in unfinished:  # o reenvio com a mesma chave continua do checkpoint
            task.cancel()
        await asyncio.gather(*unfinished, return_exceptions=True)

    async def _run(
        self,
        running: RunningTurn,
        conversation_id: UUID,
        owner: ConversationOwner,
        content: str,
        idempotency_key: UUID,
    ) -> TurnResponse:
        async with conversation_lock(self._lock_sessions, conversation_id) as locked:
            if not locked:
                raise ConversationBusy("já há um turno em andamento nesta conversa")
            response = await self._run_locked(
                running, conversation_id, owner, content, idempotency_key
            )
        if response.pending_approval is not None:
            # Quem decidiu antes de a trava ser solta não conseguiu retomar. Sem decisão,
            # isto não faz nada.
            await self._flow.try_resume(response.pending_approval.approval_id)
        return response

    async def _run_locked(
        self,
        running: RunningTurn,
        conversation_id: UUID,
        owner: ConversationOwner,
        content: str,
        idempotency_key: UUID,
    ) -> TurnResponse:
        content_hash = hashlib.sha256(content.encode()).hexdigest()
        async with self._sessions() as session:
            turn = await TurnRepository(session).find(
                tenant_id=owner.tenant_id,
                conversation_id=conversation_id,
                idempotency_key=idempotency_key,
            )
        if turn is not None and turn.content_hash != content_hash:
            raise IdempotencyKeyReused("esta Idempotency-Key já foi usada com outra mensagem")
        if turn is not None and turn.response is not None:
            running.emit(TurnStarted(turn.id, turn.trace_id))
            return turn.response

        conversation = await self._open(conversation_id, owner)
        # Sem resposta gravada: o processo caiu ou o turno falhou. Continua de onde parou.
        interrupted = turn is not None and await conversation.is_at_turn(str(turn.id))
        if not interrupted:
            await self._refuse_if_waiting(conversation_id)
        if turn is None:
            turn = await self._create_turn(
                owner.tenant_id, conversation_id, idempotency_key, content_hash
            )
        running.emit(TurnStarted(turn.id, turn.trace_id))

        if interrupted:
            result = await conversation.finish_turn(on_step=running.emit)
        else:
            result = await conversation.send(content, turn_id=str(turn.id), on_step=running.emit)
        pending = await conversation.pending_approval()
        response = TurnResponse(
            **dict(result.reply),
            conversation_id=conversation_id,
            turn_id=turn.id,
            pending_approval=approval_view(pending, conversation_id) if pending else None,
            trace_id=turn.trace_id,
        )
        async with self._sessions.begin() as session:
            await TurnRepository(session).complete(tenant_id=owner.tenant_id, response=response)
        return response

    async def _refuse_if_waiting(self, conversation_id: UUID) -> None:
        """Uma mensagem nova descartaria a pausa do grafo, e a decisão se perderia."""
        record = await self._approvals.get_open(conversation_id)
        if record is None:
            return
        if record.status == "pending":
            raise ApprovalPending(record.request)
        raise ConversationBusy("uma decisão está sendo aplicada nesta conversa")

    async def _create_turn(
        self, tenant_id: UUID, conversation_id: UUID, idempotency_key: UUID, content_hash: str
    ) -> Turn:
        async with self._sessions.begin() as session:
            return await TurnRepository(session).create(
                tenant_id=tenant_id,
                conversation_id=conversation_id,
                idempotency_key=idempotency_key,
                content_hash=content_hash,
                trace_id=uuid4().hex,  # vira o ID do trace na Fase 8
            )

    async def _owner(self, conversation_id: UUID, reader: Principal) -> ConversationOwner:
        """O checkpointer abre qualquer thread_id: a posse é conferida aqui."""
        owner = await find_owner(self._sessions, conversation_id)
        if owner is None or not (
            reader.is_operator
            or (owner.user_id == reader.user_id and owner.tenant_id == reader.tenant_id)
        ):
            raise ConversationNotFound("conversa não encontrada")
        return owner

    async def _open(self, conversation_id: UUID, owner: ConversationOwner) -> Conversation:
        context = await self._make_context(owner.tenant_id, owner.user_id)
        return Conversation(self._graph, context, str(conversation_id))

    def _finished(self, task: asyncio.Task[TurnResponse]) -> None:
        self._running.discard(task)
        # Ler a exceção aqui evita o aviso do asyncio quando ninguém espera o resultado.
        if not task.cancelled() and (error := task.exception()) is not None:
            logger.info("turno encerrado com %s", type(error).__name__)
