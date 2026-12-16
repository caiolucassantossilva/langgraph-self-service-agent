"""Especialista financeiro: faturas da assinatura do cliente com a Nexo."""

from typing import Literal

from pydantic import Field

from self_service_agent.contracts.actions import GrantCredit, ReissueInvoice
from self_service_agent.domain.models import Invoice, InvoiceStatus
from self_service_agent.graph.specialists.agent import AgentSpec
from self_service_agent.graph.specialists.tools import (
    Json,
    ProposalTool,
    ReadTool,
    ToolArgs,
    ToolContext,
)
from self_service_agent.llm.prompts import billing_system

MAX_LISTED = 12  # o suficiente para um ano, sem inflar o contexto do modelo


class ListInvoicesArgs(ToolArgs):
    status: Literal["open", "overdue", "paid", "all"] = Field(
        default="open",
        description="open: em aberto, inclusive vencidas; overdue: só as vencidas; "
        "paid: pagas; all: todas.",
    )


class GetInvoiceArgs(ToolArgs):
    invoice_number: str = Field(description="Número da fatura, como 1042.")


async def list_invoices(args: ListInvoicesArgs, context: ToolContext) -> Json:
    status = InvoiceStatus(args.status) if args.status in ("open", "paid") else None
    if args.status == "overdue":
        status = InvoiceStatus.OPEN
    invoices = await context.services.list_invoices(tenant_id=context.tenant_id, status=status)
    if args.status == "overdue":
        invoices = [i for i in invoices if i.is_overdue(context.today)]
    return {
        "total": len(invoices),
        "invoices": [invoice_json(i, context) for i in invoices[:MAX_LISTED]],
    }


async def get_invoice(args: GetInvoiceArgs, context: ToolContext) -> Json:
    number = args.invoice_number.strip().lstrip("#")
    invoice = await context.services.get_invoice(tenant_id=context.tenant_id, number=number)
    if invoice is None:
        # Igual para "não existe" e "é de outro cliente": não revela o que há fora.
        return {"error": "not_found", "message": f"Nenhuma fatura {number} para este cliente."}
    return {"invoice": invoice_json(invoice, context)}


def invoice_json(invoice: Invoice, context: ToolContext) -> Json:
    status = "overdue" if invoice.is_overdue(context.today) else invoice.status.value
    return {
        "number": invoice.number,
        "status": status,
        "amount_brl": f"{invoice.amount:.2f}",
        "outstanding_brl": f"{invoice.outstanding:.2f}",
        "issued_on": invoice.issued_on.isoformat(),
        "due_date": invoice.due_date.isoformat(),
    }


BILLING = AgentSpec(
    name="billing_agent",
    system_prompt=billing_system,
    read_tools=(
        ReadTool(
            "list_invoices",
            "Lista as faturas da assinatura do cliente, das mais recentes para as antigas.",
            ListInvoicesArgs,
            list_invoices,
        ),
        ReadTool(
            "get_invoice",
            "Consulta uma fatura do cliente pelo número.",
            GetInvoiceArgs,
            get_invoice,
        ),
    ),
    proposals=(
        ProposalTool(
            ReissueInvoice,
            "Propõe emitir a segunda via de uma fatura com novo vencimento. "
            "new_due_date no formato AAAA-MM-DD.",
        ),
        ProposalTool(
            GrantCredit,
            "Propõe conceder um crédito em uma fatura. amount em reais, como 150.00.",
        ),
    ),
)
