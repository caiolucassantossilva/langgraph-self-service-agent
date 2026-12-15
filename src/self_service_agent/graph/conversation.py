"""Conduz turnos de uma conversa no grafo. Usado pelo chat de terminal e pelos testes.

Na Fase 7, o ConversationService da API faz o mesmo papel, com locks e idempotência.
"""

from dataclasses import dataclass
from typing import cast
from uuid import uuid4

from langchain_core.runnables import RunnableConfig

from self_service_agent.contracts.turn import TurnReply
from self_service_agent.graph.builder import SupportGraph
from self_service_agent.graph.state import SupportContext, SupportState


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

    async def send(self, text: str, *, turn_id: str | None = None) -> TurnResult:
        nodes: list[str] = []
        async for update in self.graph.astream(
            {"turn_id": turn_id or str(uuid4()), "user_input": text},
            self.config,
            context=self.context,
            stream_mode="updates",
        ):
            nodes.extend(update)
        snapshot = await self.graph.aget_state(self.config)
        return TurnResult(cast(SupportState, snapshot.values), nodes)
