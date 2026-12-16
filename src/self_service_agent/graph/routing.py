"""Decisões de rota, como funções puras.

Os nós chamam estas funções e gravam o resultado em `route` (e, se for o caso, em
`escalation`). As arestas condicionais só leem `route`. Assim, a decisão fica testável
sem o grafo e visível no checkpoint.
"""

from dataclasses import dataclass

from self_service_agent.contracts.approval import ApprovalDecision, PolicyDecision, RiskLevel
from self_service_agent.contracts.handoff import Escalation
from self_service_agent.contracts.specialist import (
    Answer,
    CannotResolve,
    NeedsInfo,
    Proposes,
    SpecialistResult,
)
from self_service_agent.contracts.triage import Intent, TriageResult
from self_service_agent.graph.state import Route, SupportState
from self_service_agent.policy.limits import TurnLimits

DEFAULT_CLARIFICATION = (
    "Pode me contar um pouco mais? Por exemplo: qual módulo ou fatura, "
    "o que você tentou fazer e qual mensagem apareceu."
)

_SPECIALIST_BY_INTENT: dict[Intent, Route] = {
    Intent.KNOWLEDGE: "knowledge_agent",
    Intent.BILLING: "billing_agent",
    Intent.ACCESS: "access_agent",
}


@dataclass(frozen=True)
class Decision:
    route: Route
    escalation: Escalation | None = None
    clarification: str | None = None


@dataclass(frozen=True)
class TriageDecision(Decision):
    clarification_count: int = 0  # novo valor do contador


def decide_after_triage(
    triage: TriageResult, *, clarification_count: int, limits: TurnLimits
) -> TriageDecision:
    intents = {triage.intent, *triage.secondary_intents}

    # Assunto sensível escala mesmo com confiança baixa: errar para o lado seguro.
    if Intent.SENSITIVE in intents:
        return TriageDecision(
            "handoff",
            _escalate("E2", "urgent", "Assunto jurídico ou de segurança"),
            clarification_count=clarification_count,
        )
    if triage.intent is Intent.HUMAN_REQUEST:
        return TriageDecision(
            "handoff",
            _escalate("E1", "normal", "O cliente pediu atendimento humano"),
            clarification_count=clarification_count,
        )

    confident = triage.confidence >= limits.confidence_threshold
    if triage.intent is Intent.UNCLEAR or not confident:
        if clarification_count >= limits.max_clarifications:
            return TriageDecision(
                "handoff",
                _escalate(
                    "E4", "normal", f"Ainda incerto após {clarification_count} esclarecimentos"
                ),
                clarification_count=0,
            )
        return TriageDecision(
            "compose_response",
            clarification=triage.clarifying_question or DEFAULT_CLARIFICATION,
            clarification_count=clarification_count + 1,
        )

    if triage.intent is Intent.PREFERENCES:
        # Se a mensagem também traz um pedido, ele vem primeiro: a preferência é gravada
        # no fim do turno, por persist_memory.
        for intent in triage.secondary_intents:
            if intent in _SPECIALIST_BY_INTENT:
                return TriageDecision(_SPECIALIST_BY_INTENT[intent])
        return TriageDecision("manage_memory")
    if triage.intent is Intent.OUT_OF_SCOPE:
        return TriageDecision("compose_response")
    return TriageDecision(_SPECIALIST_BY_INTENT[triage.intent])


def decide_after_specialist(result: SpecialistResult) -> Decision:
    match result:
        case Answer() | NeedsInfo():
            return Decision("compose_response")
        case Proposes():
            return Decision("evaluate_policy")
        case CannotResolve(reason="no_evidence"):
            return Decision("handoff", _escalate("E5", "normal", "Sem evidência na base"))
        case CannotResolve(reason="tool_failure"):
            return Decision("handoff", TOOL_FAILURE)
        case CannotResolve(reason="llm_unavailable"):
            return Decision("handoff", LLM_UNAVAILABLE)
        case CannotResolve(reason="step_limit"):
            return Decision("handoff", BUDGET_EXHAUSTED)
    raise AssertionError(f"resultado sem rota: {result!r}")  # pragma: no cover


def decide_after_policy(policy: PolicyDecision) -> Decision:
    match policy.risk:
        case RiskLevel.R0 | RiskLevel.R1:
            return Decision("execute_action")
        case RiskLevel.R2 | RiskLevel.R3:
            return Decision("request_approval")
        case RiskLevel.R4:
            return Decision("handoff", _escalate("E3", "high", policy.reason))


def decide_after_approval(decision: ApprovalDecision) -> Route:
    routes: dict[str, Route] = {
        "approved": "revalidate_action",
        "rejected": "compose_response",
        "expired": "handoff",
    }
    return routes[decision.decision]


def _escalate(code: str, priority: str, reason: str) -> Escalation:
    return Escalation.model_validate({"code": code, "priority": priority, "reason": reason})


TOOL_FAILURE = _escalate("E6", "high", "Falha de ferramenta")
LLM_UNAVAILABLE = _escalate("E7", "high", "Nenhum modelo respondeu com uma saída válida")
APPROVAL_EXPIRED = _escalate("E9", "normal", "Ninguém decidiu a aprovação no prazo")
BUDGET_EXHAUSTED = _escalate("E8", "normal", "Limite de passos ou de custo do turno atingido")


def follow_route(state: SupportState) -> Route:
    """Função de todas as arestas condicionais: o nó anterior já decidiu."""
    route = state.get("route")
    if route is None:
        raise RuntimeError("nó de decisão terminou sem definir a rota")
    return route
