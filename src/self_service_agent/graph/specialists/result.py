"""Partes comuns aos especialistas: entrada do histórico e saída do resultado."""

from collections.abc import Sequence
from typing import TypedDict

from self_service_agent.contracts.specialist import SpecialistResult
from self_service_agent.graph.routing import decide_after_specialist
from self_service_agent.graph.state import ChatMessage, Json, Route
from self_service_agent.llm.gateway import Message


def recent_history(messages: Sequence[ChatMessage], limit: int) -> list[Message]:
    """Últimas mensagens da conversa, já mascaradas, no formato do gateway."""
    return [{"role": m["role"], "content": m["content"]} for m in messages[-limit:]]


class ResultState(TypedDict, total=False):
    specialist_result: Json | None
    route: Route | None
    escalation: Json | None


def set_result[S: ResultState](update: S, result: SpecialistResult) -> S:
    """Grava em `update` o resultado e a rota decidida pelo código (ADR 0004)."""
    decision = decide_after_specialist(result)
    update["specialist_result"] = result.model_dump(mode="json")
    update["route"] = decision.route
    update["escalation"] = (
        decision.escalation.model_dump(mode="json") if decision.escalation else None
    )
    return update
