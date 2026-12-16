"""Contabilidade de uso do LLM no turno, compartilhada pelos nós que chamam modelos.

Os tipos aceitam o estado do grafo principal e o dos subgrafos de especialista: os dois
têm estes campos.
"""

from typing import TypedDict

from self_service_agent.graph.state import Json
from self_service_agent.llm.gateway import LLMUsage
from self_service_agent.policy.limits import TurnLimits


class UsageState(TypedDict, total=False):
    llm_usage: list[Json]
    turn_cost_usd: float
    turn_llm_calls: int


def can_call_llm(state: UsageState, limits: TurnLimits) -> bool:
    return limits.allows_llm_call(
        cost_usd=state.get("turn_cost_usd", 0.0), calls=state.get("turn_llm_calls", 0)
    )


def add_usage[S: UsageState](update: S, state: UsageState, usage: LLMUsage) -> S:
    """Soma a chamada ao uso do turno, gravando os totais em `update`, e o devolve."""
    update["llm_usage"] = [*state.get("llm_usage", []), usage.model_dump(mode="json")]
    update["turn_cost_usd"] = state.get("turn_cost_usd", 0.0) + (usage.cost_usd or 0.0)
    update["turn_llm_calls"] = state.get("turn_llm_calls", 0) + usage.calls
    return update
