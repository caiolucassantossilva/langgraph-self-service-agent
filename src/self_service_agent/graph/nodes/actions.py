"""Da proposta à execução: política, aprovação, conferência e mutação. Nenhum nó usa LLM.

evaluate_policy -> execute_action                                        (R1)
evaluate_policy -> request_approval -> await_approval -> revalidate_action
                -> execute_action                                        (R2 e R3)
evaluate_policy -> handoff                                               (R4)
"""

import asyncio
import logging
from uuid import UUID, uuid4

from langgraph.runtime import Runtime
from langgraph.types import interrupt

from self_service_agent.contracts.actions import ActionProposal
from self_service_agent.contracts.approval import (
    ActionRefusal,
    ApprovalDecision,
    ApprovalRequest,
    PolicyDecision,
    RefusalCode,
    RiskLevel,
)
from self_service_agent.contracts.handoff import Escalation
from self_service_agent.contracts.turn import TurnReply
from self_service_agent.domain.errors import DomainError, RuleViolation
from self_service_agent.domain.models import UserStatus
from self_service_agent.graph.action_text import approval_reply
from self_service_agent.graph.routing import (
    APPROVAL_EXPIRED,
    TOOL_FAILURE,
    decide_after_approval,
    decide_after_policy,
)
from self_service_agent.graph.runtime import current_thread_id
from self_service_agent.graph.state import SupportContext, SupportState
from self_service_agent.policy.preview import preview_action
from self_service_agent.policy.risk import APPROVAL_TTL, assess_risk, may_request

logger = logging.getLogger(__name__)

EXECUTION_ATTEMPTS = 3
RETRY_DELAY_S = 0.2

_SEVERITY = list(RiskLevel)  # da menor para a maior

PERMISSION_DENIED = (
    "Só um administrador da sua empresa pode pedir isso. "
    "Peça a ele, ou me diga se prefere falar com uma pessoa."
)
CONDITIONS_CHANGED = (
    "Os dados mudaram desde o pedido, então não fiz a alteração. "
    "Se ainda precisar dela, é só pedir de novo."
)


async def evaluate_policy(state: SupportState, runtime: Runtime[SupportContext]) -> SupportState:
    context = runtime.context
    action = _proposal(state).action
    if not may_request(action, context.role):
        return _refuse("permission_denied", PERMISSION_DENIED)
    try:
        preview = await preview_action(
            action, context.services, tenant_id=context.tenant_id, today=context.today()
        )
    except RuleViolation as violation:
        return _refuse(violation.code, str(violation))
    except Exception:
        logger.exception("falha ao ler os dados da ação")
        return _escalate(TOOL_FAILURE)

    policy = assess_risk(action, preview, context.today())
    decision = decide_after_policy(policy)
    return {
        "policy": policy.model_dump(mode="json"),
        "action_preview": {"before": preview.before, "after": preview.after},
        "route": decision.route,
        "escalation": decision.escalation.model_dump(mode="json") if decision.escalation else None,
    }


async def request_approval(state: SupportState, runtime: Runtime[SupportContext]) -> SupportState:
    """Grava a solicitação antes da pausa. Repetir o nó devolve a mesma solicitação."""
    context = runtime.context
    policy = PolicyDecision.model_validate(state["policy"])
    preview = state["action_preview"] or {}
    try:
        request = await context.services.request_approval(
            ApprovalRequest(
                approval_id=uuid4(),
                proposal=_proposal(state),
                policy=policy,
                before=preview["before"],
                after=preview["after"],
                expires_at=context.now() + APPROVAL_TTL[policy.risk],
            ),
            tenant_id=context.tenant_id,
            conversation_id=UUID(current_thread_id()),
            requester_id=context.user_id,
        )
    except Exception:
        logger.exception("falha ao gravar a solicitação de aprovação")
        return _escalate(TOOL_FAILURE)
    # O turno para em seguida, sem passar por compose_response: o aviso sai daqui.
    message = approval_reply(request)
    reply = TurnReply(status="awaiting_approval", message=message, citations=[])
    return {
        "approval": request.model_dump(mode="json"),
        "route": "await_approval",
        "reply": reply.model_dump(mode="json"),
        "messages": [{"role": "assistant", "content": message}],
    }


async def await_approval(state: SupportState) -> SupportState:
    """Só pausa e roteia. Ao retomar, o nó roda de novo desde o início: sem efeitos aqui."""
    decision = interrupt(state["approval"], response_schema=ApprovalDecision)
    route = decide_after_approval(decision)
    return {
        "approval_decision": decision.model_dump(mode="json"),
        "route": route,
        "escalation": APPROVAL_EXPIRED.model_dump(mode="json") if route == "handoff" else None,
    }


async def revalidate_action(state: SupportState, runtime: Runtime[SupportContext]) -> SupportState:
    """A aprovação valeu para o que foi mostrado. Se algo mudou na pausa, ela não vale mais."""
    context = runtime.context
    request = ApprovalRequest.model_validate(state["approval"])
    action = request.proposal.action
    try:
        users = await context.services.list_users(tenant_id=context.tenant_id)
        requester = next((u for u in users if u.id == context.user_id), None)
        if (
            requester is None
            or requester.status is not UserStatus.ACTIVE
            or not may_request(action, requester.role)
        ):
            return _refuse("permission_denied", PERMISSION_DENIED)
        preview = await preview_action(
            action, context.services, tenant_id=context.tenant_id, today=context.today()
        )
    except RuleViolation as violation:
        return _refuse(violation.code, str(violation))
    except Exception:
        logger.exception("falha ao conferir a ação aprovada")
        return _escalate(TOOL_FAILURE)

    policy = assess_risk(action, preview, context.today())
    stricter = _SEVERITY.index(policy.risk) > _SEVERITY.index(request.policy.risk)
    if preview.before != request.before or stricter:
        return _refuse("conditions_changed", CONDITIONS_CHANGED)
    return {"route": "execute_action"}


async def execute_action(state: SupportState, runtime: Runtime[SupportContext]) -> SupportState:
    context = runtime.context
    proposal = _proposal(state)
    policy = PolicyDecision.model_validate(state["policy"])
    actor_id = context.user_id

    for attempt in range(1, EXECUTION_ATTEMPTS + 1):
        try:
            if policy.approver is not None:
                # Última barreira: vale a aprovação gravada no banco, e não a do estado.
                approver = await _approved_by(state, proposal, context)
                if approver is None:
                    logger.error("execução sem aprovação gravada: %s", proposal.proposal_id)
                    return _escalate(TOOL_FAILURE)
                actor_id = approver
            result = await context.services.execute_action(
                proposal, tenant_id=context.tenant_id, actor_id=actor_id
            )
        except DomainError:
            logger.exception("a proposta %s não pode ser executada", proposal.proposal_id)
            return _escalate(TOOL_FAILURE)
        except Exception:
            # Repetir é seguro: se a tentativa anterior gravou, esta só relê o resultado.
            logger.exception("tentativa %s de executar a ação falhou", attempt)
            if attempt < EXECUTION_ATTEMPTS:
                await asyncio.sleep(RETRY_DELAY_S * attempt)
            continue
        update: SupportState = {"execution": result.model_dump(mode="json")}
        if result.status == "failed":  # uma regra mudou entre a conferência e a execução
            return update | _escalate(TOOL_FAILURE)
        update["route"] = "compose_response"
        return update
    return _escalate(TOOL_FAILURE)


async def _approved_by(
    state: SupportState, proposal: ActionProposal, context: SupportContext
) -> UUID | None:
    raw = state.get("approval")
    if raw is None:
        return None
    record = await context.services.get_approval(
        tenant_id=context.tenant_id, approval_id=UUID(raw["approval_id"])
    )
    if (
        record is None
        or record.status != "approved"
        or record.request.proposal.proposal_id != proposal.proposal_id
        or record.request.proposal.payload_hash != proposal.payload_hash
    ):
        return None
    return record.decided_by


def _proposal(state: SupportState) -> ActionProposal:
    result = state["specialist_result"]
    if result is None or result["kind"] != "proposal":
        raise RuntimeError("nó de ação sem proposta")
    return ActionProposal.model_validate(result["proposal"])


def _refuse(code: RefusalCode, message: str) -> SupportState:
    refusal = ActionRefusal(code=code, message=message)
    return {"route": "compose_response", "action_refusal": refusal.model_dump(mode="json")}


def _escalate(escalation: Escalation) -> SupportState:
    return {"route": "handoff", "escalation": escalation.model_dump(mode="json")}
