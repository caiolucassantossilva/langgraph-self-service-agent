"""Contabilidade de uso do LLM no turno, compartilhada pelos nós que chamam modelos."""

from self_service_agent.graph.state import SupportState
from self_service_agent.llm.gateway import LLMUsage
from self_service_agent.policy.limits import TurnLimits


def can_call_llm(state: SupportState, limits: TurnLimits) -> bool:
    return limits.allows_llm_call(
        cost_usd=state.get("turn_cost_usd", 0.0), calls=state.get("turn_llm_calls", 0)
    )


def record_usage(state: SupportState, usage: LLMUsage) -> SupportState:
    """Devolve a atualização do estado com a chamada somada ao turno."""
    return {
        "llm_usage": [*state.get("llm_usage", []), usage.model_dump(mode="json")],
        "turn_cost_usd": state.get("turn_cost_usd", 0.0) + (usage.cost_usd or 0.0),
        "turn_llm_calls": state.get("turn_llm_calls", 0) + usage.calls,
    }
