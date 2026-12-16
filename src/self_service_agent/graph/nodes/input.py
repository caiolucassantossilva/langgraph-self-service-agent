"""Início do turno: zera os campos do turno anterior e protege a entrada."""

from langgraph.runtime import Runtime

from self_service_agent.graph.nodes.memory import load_memories
from self_service_agent.graph.state import TURN_DEFAULTS, SupportContext, SupportState
from self_service_agent.policy.masking import mask_sensitive


async def load_context(state: SupportState, runtime: Runtime[SupportContext]) -> SupportState:
    """Sem isto, um campo do turno anterior (ex.: escalation) influenciaria o atual."""
    update = TURN_DEFAULTS.copy()
    update["memories"] = await load_memories(runtime)
    return update


async def guard_input(state: SupportState, runtime: Runtime[SupportContext]) -> SupportState:
    limits = runtime.context.limits
    text = state["user_input"].strip()

    if not text:
        return {"input_rejection": "empty", "route": "compose_response"}
    if len(text) > limits.max_input_chars:
        return {
            "input_rejection": "too_long",
            "route": "compose_response",
            "messages": [{"role": "user", "content": "[mensagem recusada por ser longa demais]"}],
        }

    # Daqui em diante, só a versão mascarada circula: histórico, modelo e ticket.
    masked = mask_sensitive(text)
    return {"route": "triage", "messages": [{"role": "user", "content": masked.text}]}
