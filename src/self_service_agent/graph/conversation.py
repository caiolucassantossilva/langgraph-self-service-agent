"""Conduz turnos de uma conversa no grafo.

O chat de terminal usa esta classe direto. A API passa antes pelo ConversationService
(application/conversations.py), que acrescenta trava e idempotência.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast
from uuid import UUID, uuid4

from langchain_core.runnables import RunnableConfig
from langgraph.types import Command, Interrupt

from self_service_agent.contracts.approval import ApprovalDecision, ApprovalRequest
from self_service_agent.contracts.turn import TurnReply
from self_service_agent.graph.builder import SupportGraph
from self_service_agent.graph.state import SupportContext, SupportState


class ApprovalPending(Exception):
    """A conversa espera uma decisão e não aceita mensagem nova.

    O LangGraph aceitaria: recomeçaria do início e descartaria a pausa em silêncio.
    """

    def __init__(self, request: ApprovalRequest) -> None:
        super().__init__("há uma aprovação pendente nesta conversa")
        self.request = request


@dataclass(frozen=True)
class CheckpointInfo:
    """Um ponto salvo da conversa. `next_nodes` é o que rodaria a partir dele."""

    checkpoint_id: str
    created_at: str | None
    step: int
    next_nodes: tuple[str, ...]


@dataclass(frozen=True)
class StepStarted:
    node: str


@dataclass(frozen=True)
class StepCompleted:
    node: str
    duration_ms: int


Step = StepStarted | StepCompleted
OnStep = Callable[[Step], None]


@dataclass(frozen=True)
class TurnResult:
    state: SupportState
    nodes: list[str]  # nós executados, na ordem

    @property
    def reply(self) -> TurnReply:
        raw = self.state.get("reply")
        if raw is None:
            raise RuntimeError("o turno terminou sem resposta")
        return TurnReply.model_validate(raw)


class Conversation:
    """Uma thread do grafo. Cada `send` executa um turno completo."""

    def __init__(
        self, graph: SupportGraph, context: SupportContext, thread_id: str | None = None
    ) -> None:
        self.graph = graph
        self.context = context
        self.thread_id = thread_id or str(uuid4())
        self.config: RunnableConfig = {"configurable": {"thread_id": self.thread_id}}

    async def send(
        self, text: str, *, turn_id: str | None = None, on_step: OnStep | None = None
    ) -> TurnResult:
        """Executa um turno.

        Raises: ApprovalPending, se a conversa espera uma decisão.
        """
        if (pending := await self.pending_approval()) is not None:
            raise ApprovalPending(pending)
        graph_input = {"turn_id": turn_id or str(uuid4()), "user_input": text}
        return await self._result(await self._run(graph_input, on_step))

    async def is_at_turn(self, turn_id: str) -> bool:
        """Se o último turno que o checkpoint conhece é este."""
        snapshot = await self.graph.aget_state(self.config)
        return snapshot.values.get("turn_id") == turn_id

    async def finish_turn(self, *, on_step: OnStep | None = None) -> TurnResult:
        """Continua um turno que caiu no meio, sem repetir os nós já concluídos."""
        snapshot = await self.graph.aget_state(self.config)
        unfinished = snapshot.next and not snapshot.interrupts
        return await self._result(await self._run(None, on_step) if unfinished else [])

    async def pending_approval(self) -> ApprovalRequest | None:
        interrupts = await self._interrupts()
        return ApprovalRequest.model_validate(interrupts[0].value) if interrupts else None

    async def resume(self, approval_id: UUID, decision: ApprovalDecision) -> TurnResult:
        """Entrega a decisão ao nó em pausa e leva o turno até o fim.

        Pode ser repetido: se o turno caiu no meio, continua de onde parou; se já
        terminou, nada roda.
        """
        nodes: list[str] = []
        snapshot = await self.graph.aget_state(self.config)
        if not snapshot.interrupts and snapshot.next:
            nodes += await self._run(None)
        for pause in await self._interrupts():
            if pause.value["approval_id"] == str(approval_id):
                # Pelo ID: a decisão nunca é entregue a outra pausa.
                answer = {pause.id: decision.model_dump(mode="json")}
                nodes += await self._run(Command(resume=answer))
        return await self._result(nodes)

    async def _run(self, graph_input: Any, on_step: OnStep | None = None) -> list[str]:
        """Só os nós do grafo principal aparecem; os passos dos subgrafos, não."""
        nodes: list[str] = []
        started: dict[str, float] = {}
        async for part in self.graph.astream(
            graph_input, self.config, context=self.context, stream_mode=["tasks"], version="v2"
        ):
            if part["type"] != "tasks":
                continue
            task = part["data"]
            if "input" in task:
                started[task["id"]] = time.perf_counter()
                if on_step:
                    on_step(StepStarted(task["name"]))
            elif not task["interrupts"] and not task["error"]:  # pausado não é concluído
                nodes.append(task["name"])
                if on_step:
                    elapsed = time.perf_counter() - started[task["id"]]
                    on_step(StepCompleted(task["name"], round(elapsed * 1000)))
        return nodes

    async def _interrupts(self) -> tuple[Interrupt, ...]:
        return (await self.graph.aget_state(self.config)).interrupts

    async def _result(self, nodes: list[str]) -> TurnResult:
        snapshot = await self.graph.aget_state(self.config)
        return TurnResult(cast(SupportState, snapshot.values), nodes)

    async def checkpoints(self, limit: int = 50) -> list[CheckpointInfo]:
        """Histórico do grafo, do mais recente ao mais antigo. Só leitura.

        Reexecutar a partir de um ponto (`astream(None, config_com_checkpoint_id)`) repete
        os efeitos dos nós seguintes, como abrir um ticket: só em ambiente de teste.
        """
        found: list[CheckpointInfo] = []
        async for snapshot in self.graph.aget_state_history(self.config, limit=limit):
            found.append(
                CheckpointInfo(
                    checkpoint_id=snapshot.config["configurable"]["checkpoint_id"],
                    created_at=snapshot.created_at,
                    step=(snapshot.metadata or {}).get("step", 0),
                    next_nodes=snapshot.next,
                )
            )
        return found
