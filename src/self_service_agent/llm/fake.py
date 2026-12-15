"""Gateway roteirizado, para testar o grafo sem rede nem custo."""

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from self_service_agent.llm.gateway import Alias, LLMUsage, Message

Reply = BaseModel | Message | Exception


@dataclass(frozen=True)
class RecordedCall:
    alias: Alias
    messages: list[Message]
    tools: list[dict[str, Any]] | None = None


class FakeLLMGateway:
    """Devolve as respostas de cada alias na ordem informada e registra as chamadas."""

    def __init__(self, replies: dict[Alias, Iterable[Reply]]) -> None:
        self._replies = {alias: deque(items) for alias, items in replies.items()}
        self.calls: list[RecordedCall] = []

    async def parse[T: BaseModel](
        self, *, alias: Alias, messages: list[Message], schema: type[T]
    ) -> tuple[T, LLMUsage]:
        reply = self._next(RecordedCall(alias, list(messages)))
        if not isinstance(reply, schema):
            raise AssertionError(f"resposta de {alias!r} deveria ser {schema.__name__}")
        return reply, _usage(alias)

    async def chat(
        self,
        *,
        alias: Alias,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
    ) -> tuple[Message, LLMUsage]:
        reply = self._next(RecordedCall(alias, list(messages), tools))
        if not isinstance(reply, dict):
            raise AssertionError(f"resposta de {alias!r} deveria ser uma mensagem")
        return reply, _usage(alias)

    def _next(self, call: RecordedCall) -> BaseModel | Message:
        self.calls.append(call)
        queue = self._replies.get(call.alias)
        if not queue:
            raise AssertionError(f"chamada inesperada ao alias {call.alias!r}")
        reply = queue.popleft()
        if isinstance(reply, Exception):
            raise reply
        return reply


def _usage(alias: Alias) -> LLMUsage:
    return LLMUsage(
        requested_alias=alias,
        served_model="fake",
        calls=1,
        input_tokens=0,
        output_tokens=0,
        cached_tokens=0,
        cost_usd=0.0,
        latency_ms=0,
        fallback_used=False,
    )
