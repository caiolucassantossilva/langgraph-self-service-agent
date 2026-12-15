"""Catálogo: qual modelo atende cada alias e qual assume se ele falhar."""

from dataclasses import dataclass
from typing import Literal

from self_service_agent.llm.gateway import Alias

Provider = Literal["anthropic", "gemini"]


@dataclass(frozen=True)
class ModelSpec:
    provider: Provider
    model: str
    max_tokens: int
    timeout_s: float
    reasoning_effort: Literal["low", "medium", "high"] = "low"


# Em ordem de preferência. `strong` é a referência do benchmark e não tem fallback:
# trocar o modelo em silêncio invalidaria a medição.
# max_tokens inclui o raciocínio, por isso há folga mesmo em respostas curtas.
CATALOG: dict[Alias, tuple[ModelSpec, ...]] = {
    "triage": (
        ModelSpec("anthropic", "anthropic/claude-haiku-5-5", max_tokens=4096, timeout_s=20),
        ModelSpec("gemini", "gemini/gemini-3.5-flash-lite", max_tokens=4096, timeout_s=20),
    ),
    "memory": (
        ModelSpec("anthropic", "anthropic/claude-haiku-5-5", max_tokens=4096, timeout_s=30),
        ModelSpec("gemini", "gemini/gemini-3.5-flash-lite", max_tokens=4096, timeout_s=30),
    ),
    "specialist": (
        ModelSpec("anthropic", "anthropic/claude-sonnet-5-5", max_tokens=8192, timeout_s=60),
        ModelSpec("gemini", "gemini/gemini-3.8-flash", max_tokens=8192, timeout_s=30),
        # Menos capaz, mas rápido e com mais disponibilidade na camada gratuita.
        ModelSpec("gemini", "gemini/gemini-3.5-flash-lite", max_tokens=8192, timeout_s=30),
    ),
    "strong": (
        ModelSpec("anthropic", "anthropic/claude-opus-5-5", max_tokens=8192, timeout_s=120),
    ),
}
