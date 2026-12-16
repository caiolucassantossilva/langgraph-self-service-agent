"""O que o grafo pode pedir ao domínio: consultas das ferramentas e o ticket de handoff.

Toda consulta recebe `tenant_id` do contexto do grafo, que vem do token. As
ferramentas que o modelo usa não têm esse parâmetro, então o modelo não consegue pedir
dados de outro cliente (J7).
"""

from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID, uuid4

from self_service_agent.contracts.actions import ActionProposal
from self_service_agent.contracts.approval import (
    ApprovalDecision,
    ApprovalRecord,
    ApprovalRequest,
)
from self_service_agent.contracts.execution import ExecutionResult
from self_service_agent.domain.models import (
    ContractSummary,
    Invoice,
    InvoiceStatus,
    ServiceStatus,
    TicketPriority,
    UserAccess,
)


class DomainServices(Protocol):
    async def list_invoices(
        self, *, tenant_id: UUID, status: InvoiceStatus | None = None
    ) -> list[Invoice]:
        """Faturas do cliente, das que vencem por último para as mais antigas."""
        ...

    async def get_invoice(self, *, tenant_id: UUID, number: str) -> Invoice | None: ...

    async def list_users(self, *, tenant_id: UUID) -> list[UserAccess]: ...

    async def get_contract(self, *, tenant_id: UUID) -> ContractSummary | None:
        """O contrato ativo do cliente, com os módulos e as licenças."""
        ...

    async def service_status(self) -> list[ServiceStatus]:
        """Situação dos componentes do produto. É a mesma para todos os clientes."""
        ...

    async def open_handoff_ticket(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        priority: TicketPriority,
        subject: str,
        summary: str,
    ) -> UUID:
        """Abre o ticket de transferência para a equipe humana e devolve o ID."""
        ...

    async def request_approval(
        self,
        request: ApprovalRequest,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        requester_id: UUID,
    ) -> ApprovalRequest:
        """Grava a solicitação. Repetir para a mesma proposta devolve a que já existe."""
        ...

    async def get_approval(
        self, *, tenant_id: UUID, approval_id: UUID
    ) -> ApprovalRecord | None: ...

    async def execute_action(
        self, proposal: ActionProposal, *, tenant_id: UUID, actor_id: UUID
    ) -> ExecutionResult:
        """Executa a proposta no máximo uma vez (ADR 0003)."""
        ...


@dataclass(frozen=True)
class OpenedTicket:
    id: UUID
    tenant_id: UUID
    conversation_id: UUID
    priority: TicketPriority
    subject: str
    summary: str


@dataclass
class InMemoryDomainServices:
    """Implementação para testes do grafo, sem banco. Os dados ficam por cliente."""

    invoices: dict[UUID, list[Invoice]] = field(default_factory=dict)
    users: dict[UUID, list[UserAccess]] = field(default_factory=dict)
    contracts: dict[UUID, ContractSummary] = field(default_factory=dict)
    status: list[ServiceStatus] = field(default_factory=list)
    tickets: list[OpenedTicket] = field(default_factory=list)
    # Clientes consultados, na ordem: os testes conferem que só o do contexto aparece.
    queried_tenants: list[UUID] = field(default_factory=list)
    approvals: dict[UUID, ApprovalRecord] = field(default_factory=dict)
    executions: dict[UUID, ExecutionResult] = field(default_factory=dict)

    async def list_invoices(
        self, *, tenant_id: UUID, status: InvoiceStatus | None = None
    ) -> list[Invoice]:
        self.queried_tenants.append(tenant_id)
        invoices = self.invoices.get(tenant_id, [])
        found = [i for i in invoices if status is None or i.status is status]
        return sorted(found, key=lambda i: (i.due_date, i.number), reverse=True)

    async def get_invoice(self, *, tenant_id: UUID, number: str) -> Invoice | None:
        self.queried_tenants.append(tenant_id)
        return next((i for i in self.invoices.get(tenant_id, []) if i.number == number), None)

    async def list_users(self, *, tenant_id: UUID) -> list[UserAccess]:
        self.queried_tenants.append(tenant_id)
        return list(self.users.get(tenant_id, []))

    async def get_contract(self, *, tenant_id: UUID) -> ContractSummary | None:
        self.queried_tenants.append(tenant_id)
        return self.contracts.get(tenant_id)

    async def service_status(self) -> list[ServiceStatus]:
        return list(self.status)

    async def open_handoff_ticket(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        priority: TicketPriority,
        subject: str,
        summary: str,
    ) -> UUID:
        ticket = OpenedTicket(uuid4(), tenant_id, conversation_id, priority, subject, summary)
        self.tickets.append(ticket)
        return ticket.id

    async def request_approval(
        self,
        request: ApprovalRequest,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        requester_id: UUID,
    ) -> ApprovalRequest:
        for record in self.approvals.values():
            if record.request.proposal.proposal_id == request.proposal.proposal_id:
                return record.request
        self.approvals[request.approval_id] = ApprovalRecord(
            request=request,
            status="pending",
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            requester_id=requester_id,
            decided_by=None,
            reason=None,
        )
        return request

    async def get_approval(self, *, tenant_id: UUID, approval_id: UUID) -> ApprovalRecord | None:
        record = self.approvals.get(approval_id)
        return record if record is not None and record.tenant_id == tenant_id else None

    async def execute_action(
        self, proposal: ActionProposal, *, tenant_id: UUID, actor_id: UUID
    ) -> ExecutionResult:
        """Só registra que executou: as mutações reais são testadas no ActionExecutor."""
        if (done := self.executions.get(proposal.proposal_id)) is not None:
            return done.model_copy(update={"replayed": True})
        result = ExecutionResult(
            proposal_id=proposal.proposal_id,
            action_type=proposal.action.type,
            status="succeeded",
            details={"actor_id": str(actor_id)},
            error_code=None,
            replayed=False,
        )
        self.executions[proposal.proposal_id] = result
        return result

    def record_decision(self, approval_id: UUID, decision: ApprovalDecision) -> None:
        """Faz, nos testes do grafo, o papel do ApprovalService."""
        self.approvals[approval_id] = self.approvals[approval_id].model_copy(
            update={
                "status": decision.decision,
                "decided_by": decision.decided_by,
                "reason": decision.reason,
            }
        )
