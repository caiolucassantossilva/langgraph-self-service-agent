"""Interface que o restante do sistema usa para falar com modelos."""

from typing import Any, Literal, Protocol

from pydantic import BaseModel

from self_service_agent.contracts.base import Contract

Alias = Literal["triage", "memory", "specialist", "strong"]
Message = dict[str, Any]
"""Mensagem no formato da OpenAI, usado pelo LiteLLM para todos os provedores."""


class LLMUsage(Contract):
    requested_alias: Alias
    served_model: str
    calls: int
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    cost_usd: float | None  # None quando o preço é desconhecido, nunca zero
    latency_ms: int
    fallback_used: bool

    def __add__(self, other: "LLMUsage") -> "LLMUsage":
        """Soma duas chamadas do mesmo alias. O modelo informado é o da mais recente."""
        costs = (self.cost_usd, other.cost_usd)
        return LLMUsage(
            requested_alias=self.requested_alias,
            served_model=other.served_model,
            calls=self.calls + other.calls,
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cached_tokens=self.cached_tokens + other.cached_tokens,
            cost_usd=None if None in costs else sum(c for c in costs if c is not None),
            latency_ms=self.latency_ms + other.latency_ms,
            fallback_used=self.fallback_used or other.fallback_used,
        )


class LLMError(Exception):
    """Base das falhas do gateway."""


class LLMUnavailable(LLMError):
    """Nenhum modelo do alias respondeu."""


class LLMOutputInvalid(LLMError):
    """O modelo respondeu, mas a saída não pode ser usada. As chamadas foram cobradas."""

    def __init__(self, message: str, usage: LLMUsage) -> None:
        super().__init__(message)
        self.usage = usage


class LLMGateway(Protocol):
    async def parse[T: BaseModel](
        self, *, alias: Alias, messages: list[Message], schema: type[T]
    ) -> tuple[T, LLMUsage]:
        """Devolve uma resposta validada contra `schema`."""
        ...

    async def chat(
        self,
        *,
        alias: Alias,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
    ) -> tuple[Message, LLMUsage]:
        """Devolve a mensagem do assistente, que deve voltar intacta ao histórico."""
        ...
