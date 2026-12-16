"""Decisões de rota, sem grafo."""

from typing import Any

import pytest

from self_service_agent.contracts.actions import ActionDraft, ActionProposal, OpenTicket
from self_service_agent.contracts.specialist import (
    Answer,
    CannotResolve,
    NeedsInfo,
    Proposes,
    SpecialistResult,
)
from self_service_agent.contracts.triage import Intent, TriageResult
from self_service_agent.graph.routing import (
    DEFAULT_CLARIFICATION,
    decide_after_specialist,
    decide_after_triage,
    follow_route,
)
from self_service_agent.policy.limits import TurnLimits

LIMITS = TurnLimits(confidence_threshold=0.6, max_clarifications=2)


def make_triage(intent: Intent, confidence: float = 0.9, **extra: Any) -> TriageResult:
    return TriageResult(
        intent=intent,
        secondary_intents=extra.get("secondary", []),
        confidence=confidence,
        summary="resumo",
        clarifying_question=extra.get("question"),
    )


@pytest.mark.parametrize(
    ("intent", "route"),
    [
        (Intent.KNOWLEDGE, "knowledge_agent"),
        (Intent.BILLING, "billing_agent"),
        (Intent.ACCESS, "access_agent"),
        (Intent.OUT_OF_SCOPE, "compose_response"),
        (Intent.PREFERENCES, "manage_memory"),
        (Intent.HUMAN_REQUEST, "handoff"),
        (Intent.SENSITIVE, "handoff"),
    ],
)
def test_confident_triage_routes_by_intent(intent: Intent, route: str) -> None:
    assert (
        decide_after_triage(make_triage(intent), clarification_count=1, limits=LIMITS).route
        == route
    )


def test_routing_to_a_specialist_resets_clarifications() -> None:
    decision = decide_after_triage(
        make_triage(Intent.BILLING), clarification_count=1, limits=LIMITS
    )
    assert decision.clarification_count == 0


def test_sensitive_wins_even_with_low_confidence() -> None:
    decision = decide_after_triage(
        make_triage(Intent.UNCLEAR, 0.1, secondary=[Intent.SENSITIVE]),
        clarification_count=0,
        limits=LIMITS,
    )
    assert decision.escalation is not None
    assert (decision.escalation.code, decision.escalation.priority) == ("E2", "urgent")


@pytest.mark.parametrize("count", [0, 1])
def test_uncertain_triage_asks_while_below_the_limit(count: int) -> None:
    decision = decide_after_triage(
        make_triage(Intent.BILLING, confidence=0.59), clarification_count=count, limits=LIMITS
    )
    assert decision.route == "compose_response"
    assert decision.clarification == DEFAULT_CLARIFICATION
    assert decision.clarification_count == count + 1


def test_uncertain_triage_escalates_at_the_limit() -> None:
    decision = decide_after_triage(
        make_triage(Intent.UNCLEAR, question="Qual?"), clarification_count=2, limits=LIMITS
    )
    assert decision.route == "handoff"
    assert decision.escalation is not None
    assert decision.escalation.code == "E4"


def _proposal() -> ActionProposal:
    draft = ActionDraft(
        action=OpenTicket(type="open_ticket", subject="s", description="d"), justification="j"
    )
    return ActionProposal.from_draft(draft, thread_id="t", turn_id="1")


@pytest.mark.parametrize(
    ("result", "route", "code"),
    [
        (Answer(kind="answer", text="ok", citations=[]), "compose_response", None),
        (NeedsInfo(kind="needs_info", question="Qual?"), "compose_response", None),
        (Proposes(kind="proposal", proposal=_proposal()), "evaluate_policy", None),
        (CannotResolve(kind="cannot_resolve", reason="no_evidence"), "handoff", "E5"),
        (CannotResolve(kind="cannot_resolve", reason="tool_failure"), "handoff", "E6"),
        (CannotResolve(kind="cannot_resolve", reason="llm_unavailable"), "handoff", "E7"),
        (CannotResolve(kind="cannot_resolve", reason="step_limit"), "handoff", "E8"),
    ],
    ids=["answer", "needs-info", "proposal", "no-evidence", "tool", "llm", "steps"],
)
def test_specialist_result_routes(result: SpecialistResult, route: str, code: str | None) -> None:
    decision = decide_after_specialist(result)
    assert decision.route == route
    assert (decision.escalation.code if decision.escalation else None) == code


def test_follow_route_fails_loudly_without_a_decision() -> None:
    with pytest.raises(RuntimeError):
        follow_route({})
    assert follow_route({"route": "triage"}) == "triage"


def test_a_request_wins_over_a_preference_in_the_same_message() -> None:
    """Se o modelo inverter as duas, o pedido do cliente não pode se perder."""
    decision = decide_after_triage(
        make_triage(Intent.PREFERENCES, secondary=[Intent.BILLING]),
        clarification_count=0,
        limits=LIMITS,
    )
    assert decision.route == "billing_agent"
