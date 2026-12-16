"""Partes comuns aos especialistas: entrada do histórico e saída do resultado."""

from typing import TypedDict

from self_service_agent.contracts.memory import CustomerMemories
from self_service_agent.contracts.specialist import SpecialistResult
from self_service_agent.graph.routing import decide_after_specialist
from self_service_agent.graph.state import Json, Route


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


def memories_of(raw: Json | None) -> CustomerMemories:
    return CustomerMemories() if raw is None else CustomerMemories.model_validate(raw)
