"""Converte registros internos no que a API mostra."""

from uuid import UUID

from self_service_agent.contracts.approval import ApprovalRequest, ApprovalView
from self_service_agent.graph.action_text import describe_action


def approval_view(request: ApprovalRequest, conversation_id: UUID) -> ApprovalView:
    approver = request.policy.approver
    if approver is None:
        raise ValueError("uma ação sem aprovador não gera solicitação")
    return ApprovalView(
        approval_id=request.approval_id,
        conversation_id=conversation_id,
        action=request.proposal.action.type,
        summary=describe_action(request.proposal.action, request.before, request.after),
        risk=request.policy.risk,
        risk_reason=request.policy.reason,
        approver=approver,
        justification=request.proposal.justification,
        before=request.before,
        after=request.after,
        payload_hash=request.proposal.payload_hash,
        expires_at=request.expires_at,
    )
