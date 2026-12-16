"""Textos sobre ações, por template: o que se aprova e o que foi feito não passam por LLM."""

from datetime import date
from decimal import Decimal
from typing import Any, assert_never

from self_service_agent.contracts.actions import (
    Action,
    CancelContract,
    ChangeLicenseSeats,
    GrantCredit,
    OpenTicket,
    ReissueInvoice,
    ResetUserAccess,
)
from self_service_agent.contracts.approval import ApprovalDecision, ApprovalRequest

Values = dict[str, Any]


def describe_action(action: Action, before: Values, after: Values) -> str:
    """Uma linha com o alvo, o valor atual e o novo."""
    match action:
        case OpenTicket():
            return f"Abrir chamado: {action.subject}"
        case ReissueInvoice():
            return (
                f"Segunda via da fatura {action.invoice_number} ({_money(before['amount'])}): "
                f"vencimento de {_day(before['due_date'])} para {_day(after['due_date'])}"
            )
        case GrantCredit():
            return (
                f"Crédito de {_money(after['credit'])} na fatura {action.invoice_number}: "
                f"saldo de {_money(before['outstanding'])} para {_money(after['outstanding'])}"
            )
        case ResetUserAccess():
            return f"Desbloqueio do acesso de {before['user']}"
        case ChangeLicenseSeats():
            return (
                f"Licenças do módulo {before['module']}: de {before['seats']} para {after['seats']}"
            )
        case CancelContract():
            return "Cancelamento do contrato"
        case _:
            assert_never(action)


def approval_reply(request: ApprovalRequest) -> str:
    line = describe_action(request.proposal.action, request.before, request.after)
    if request.policy.approver == "requester":
        return (
            f"Preciso da sua confirmação:\n- {line}\n\n"
            "Nada muda sem ela. O prazo para confirmar é de 30 minutos."
        )
    return (
        f"Enviei seu pedido para aprovação da nossa equipe:\n- {line}\n\n"
        "Nada muda até lá. O prazo para a decisão é de 24 horas."
    )


def execution_reply(action: Action, before: Values, after: Values) -> str:
    return f"Pronto, está feito.\n- {describe_action(action, before, after)}"


def rejection_reply(request: ApprovalRequest, decision: ApprovalDecision) -> str:
    if request.policy.approver == "requester":
        return "Certo, não alterei nada."
    reason = f" Motivo: {decision.reason}" if decision.reason else ""
    return (
        f"Nossa equipe não aprovou o pedido, e nada foi alterado.{reason}\n\n"
        "Se quiser, posso transferir você para uma pessoa."
    )


def _money(value: Any) -> str:
    text = f"{Decimal(str(value)):,.2f}"
    return "R$ " + text.translate(str.maketrans(",.", ".,"))


def _day(value: Any) -> str:
    return f"{date.fromisoformat(str(value)):%d/%m/%Y}"
