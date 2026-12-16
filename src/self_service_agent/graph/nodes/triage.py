"""Triagem: o modelo classifica, o código decide a rota."""

from langgraph.runtime import Runtime

from self_service_agent.contracts.triage import TriageResult
from self_service_agent.graph.routing import BUDGET_EXHAUSTED, LLM_UNAVAILABLE, decide_after_triage
from self_service_agent.graph.state import SupportContext, SupportState
from self_service_agent.graph.usage import add_usage, can_call_llm
from self_service_agent.llm.gateway import LLMOutputInvalid, LLMUnavailable, Message
from self_service_agent.llm.prompts import TRIAGE_SYSTEM


async def triage(state: SupportState, runtime: Runtime[SupportContext]) -> SupportState:
    context = runtime.context
    if not can_call_llm(state, context.limits):
        return {"route": "handoff", "escalation": BUDGET_EXHAUSTED.model_dump(mode="json")}

    history = state.get("messages", [])[-context.limits.history_messages :]
    messages: list[Message] = [
        {"role": "system", "content": TRIAGE_SYSTEM},
        *({"role": m["role"], "content": m["content"]} for m in history),
    ]
    try:
        result, usage = await context.llm.parse(
            alias="triage", messages=messages, schema=TriageResult
        )
    except LLMUnavailable:
        return {"route": "handoff", "escalation": LLM_UNAVAILABLE.model_dump(mode="json")}
    except LLMOutputInvalid as error:  # houve resposta, e ela foi cobrada
        failed: SupportState = {
            "route": "handoff",
            "escalation": LLM_UNAVAILABLE.model_dump(mode="json"),
        }
        return add_usage(failed, state, error.usage)

    decision = decide_after_triage(
        result,
        clarification_count=state.get("clarification_count", 0),
        limits=context.limits,
    )
    update: SupportState = {
        "triage": result.model_dump(mode="json"),
        "route": decision.route,
        "clarification": decision.clarification,
        "clarification_count": decision.clarification_count,
        "escalation": decision.escalation.model_dump(mode="json") if decision.escalation else None,
    }
    return add_usage(update, state, usage)
