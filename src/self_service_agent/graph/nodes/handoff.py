"""Transferência para humano. Sem LLM: funciona mesmo com todos os provedores fora."""

from uuid import UUID

from langgraph.runtime import Runtime

from self_service_agent.contracts.actions import ActionProposal
from self_service_agent.contracts.handoff import Escalation, Handoff
from self_service_agent.contracts.triage import TriageResult
from self_service_agent.domain.models import TicketPriority
from self_service_agent.graph.history import last_user_message
from self_service_agent.graph.runtime import current_thread_id
from self_service_agent.graph.state import SupportContext, SupportState


async def handoff(state: SupportState, runtime: Runtime[SupportContext]) -> SupportState:
    context = runtime.context
    raw = state.get("escalation")
    if raw is None:
        raise RuntimeError("handoff sem motivo de escalonamento")
    escalation = Escalation.model_validate(raw)

    goal = customer_goal(state)
    steps = steps_taken(state)
    proposal = proposal_of(state)
    if proposal is not None:
        steps.append(f"Ação proposta: {proposal.action.type} ({proposal.justification})")
    ticket_id = await context.services.open_handoff_ticket(
        tenant_id=context.tenant_id,
        conversation_id=UUID(current_thread_id()),  # o thread_id é o ID da conversa
        priority=TicketPriority(escalation.priority),
        subject=f"[{escalation.code}] {goal}"[:120],
        summary="\n".join([f"Motivo: {escalation.reason}", f"Objetivo: {goal}", *steps]),
    )
    result = Handoff(
        ticket_id=ticket_id,
        code=escalation.code,
        priority=escalation.priority,
        customer_goal=goal,
        steps_taken=steps,
        proposal=proposal,
        trace_id=state["turn_id"],  # até a Fase 8, o turno identifica o rastro
    )
    return {"handoff": result.model_dump(mode="json")}


def customer_goal(state: SupportState) -> str:
    """O resumo da triagem ou, se ela falhou, a última mensagem (já mascarada)."""
    if (raw := state.get("triage")) is not None:
        return TriageResult.model_validate(raw).summary
    return last_user_message(state) or "(sem mensagem)"


def proposal_of(state: SupportState) -> ActionProposal | None:
    """A proposta do especialista, se foi ela que motivou o escalonamento (E3)."""
    result = state.get("specialist_result")
    if result is None or result["kind"] != "proposal":
        return None
    return ActionProposal.model_validate(result["proposal"])


def steps_taken(state: SupportState) -> list[str]:
    steps: list[str] = []
    if (raw := state.get("triage")) is not None:
        triage = TriageResult.model_validate(raw)
        steps.append(f"Triagem: {triage.intent.value} (confiança {triage.confidence:.2f})")
    if clarifications := state.get("clarification_count", 0):
        steps.append(f"Esclarecimentos pedidos: {clarifications}")
    if (result := state.get("specialist_result")) is not None:
        steps.append(f"Especialista: {result['kind']}")
    if (policy := state.get("policy")) is not None:
        steps.append(f"Política de risco: {policy['risk']} ({policy['rule_id']})")
    if (decision := state.get("approval_decision")) is not None:
        steps.append(f"Aprovação: {decision['decision']}")
    if (execution := state.get("execution")) is not None:
        steps.append(f"Execução: {execution['status']} ({execution['error_code']})")
    if state.get("turn_llm_calls"):
        steps.append(f"Chamadas ao modelo no turno: {state['turn_llm_calls']}")
    return steps
