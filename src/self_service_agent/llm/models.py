"""Catálogo: qual modelo atende cada alias e qual assume se ele falhar."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from self_service_agent.llm.gateway import Alias

Provider = Literal["anthropic", "gemini", "ollama"]


@dataclass(frozen=True)
class ModelSpec:
    provider: Provider
    model: str
    max_tokens: int
    timeout_s: float
    reasoning_effort: Literal["low", "medium", "high"] | None = "low"
    # Parâmetros próprios do provedor, repassados ao LiteLLM.
    options: Mapping[str, Any] = field(default_factory=dict)


Catalog = Mapping[Alias, tuple[ModelSpec, ...]]


# Em ordem de preferência. `strong` é a referência do benchmark e não tem fallback:
# trocar o modelo em silêncio invalidaria a medição.
# max_tokens inclui o raciocínio, por isso há folga mesmo em respostas curtas.
CATALOG: Catalog = {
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


def with_local_triage(model: str, api_base: str) -> Catalog:
    """Catálogo com um modelo do Ollama à frente da triagem (ADR 0006).

    Os modelos na nuvem seguem como fallback. Só a triagem usa o modelo local: nos
    especialistas, ele foi lento demais na placa de 4 GB.
    """
    local = ModelSpec(
        "ollama",
        f"ollama_chat/{model}",
        max_tokens=1024,
        # Cobre a carga do modelo na placa (cerca de 8 s). Se passar disso, vai para a nuvem.
        timeout_s=20,
        reasoning_effort=None,
        # Contexto menor deixa mais camadas na placa. Sem raciocínio: com ele, a triagem
        # levou de 18 a 45 s.
        options={"api_base": api_base, "num_ctx": 4096, "think": False},
    )
    return {**CATALOG, "triage": (local, *CATALOG["triage"])}
