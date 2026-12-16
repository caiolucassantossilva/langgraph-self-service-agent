"""Serviços de domínio sobre o Postgres. Cada chamada é uma transação curta."""

from collections.abc import Callable, Sequence
from datetime import date
from uuid import UUID

from self_service_agent.contracts.actions import ActionProposal
from self_service_agent.contracts.approval import ApprovalRecord, ApprovalRequest
from self_service_agent.contracts.execution import ExecutionResult
from self_service_agent.domain.models import (
    ComponentState,
    ContractSummary,
    Invoice,
    InvoiceStatus,
    ServiceStatus,
    TicketKind,
    TicketPriority,
    UserAccess,
)
from self_service_agent.infra.approvals import ApprovalRepository
from self_service_agent.infra.db import Sessions
from self_service_agent.infra.executor import ActionExecutor
from self_service_agent.infra.repositories import (
    ContractRepository,
    InvoiceRepository,
    TicketRepository,
    UserRepository,
)

# Página de status simulada: um incidente fixo no Fiscal, para a demonstração.
SIMULATED_STATUS = (
    ServiceStatus(
        component="Fiscal (FIS)",
        state=ComponentState.DEGRADED,
        message="Lentidão na autorização de NF-e junto à SEFAZ de alguns estados. "
        "Equipe atuando; use a contingência se necessário.",
    ),
    ServiceStatus(component="Financeiro (FIN)", state=ComponentState.OPERATIONAL),
    ServiceStatus(component="Estoque (EST)", state=ComponentState.OPERATIONAL),
    ServiceStatus(component="Gestão de Frota (FRT)", state=ComponentState.OPERATIONAL),
    ServiceStatus(component="Folha e RH (RH)", state=ComponentState.OPERATIONAL),
)


class PostgresDomainServices:
    def __init__(
        self,
        sessions: Sessions,
        *,
        status: Sequence[ServiceStatus] = SIMULATED_STATUS,
        today: Callable[[], date] = date.today,
    ) -> None:
        self._sessions = sessions
        self._executor = ActionExecutor(sessions, today=today)
        self._status = list(status)

    async def list_invoices(
        self, *, tenant_id: UUID, status: InvoiceStatus | None = None
    ) -> list[Invoice]:
        async with self._sessions() as session:
            return await InvoiceRepository(session).list(tenant_id=tenant_id, status=status)

    async def get_invoice(self, *, tenant_id: UUID, number: str) -> Invoice | None:
        async with self._sessions() as session:
            return await InvoiceRepository(session).get_by_number(
                tenant_id=tenant_id, number=number
            )

    async def list_users(self, *, tenant_id: UUID) -> list[UserAccess]:
        async with self._sessions() as session:
            return await UserRepository(session).list(tenant_id=tenant_id)

    async def get_contract(self, *, tenant_id: UUID) -> ContractSummary | None:
        async with self._sessions() as session:
            return await ContractRepository(session).get_active(tenant_id=tenant_id)

    async def service_status(self) -> list[ServiceStatus]:
        return list(self._status)

    async def open_handoff_ticket(
        self,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        priority: TicketPriority,
        subject: str,
        summary: str,
    ) -> UUID:
        async with self._sessions.begin() as session:
            return await TicketRepository(session).create(
                tenant_id=tenant_id,
                conversation_id=conversation_id,
                kind=TicketKind.HANDOFF,
                priority=priority,
                subject=subject[:120],
                summary=summary,
            )

    async def request_approval(
        self,
        request: ApprovalRequest,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        requester_id: UUID,
    ) -> ApprovalRequest:
        async with self._sessions.begin() as session:
            return await ApprovalRepository(session).create(
                request,
                tenant_id=tenant_id,
                conversation_id=conversation_id,
                requester_id=requester_id,
            )

    async def get_approval(self, *, tenant_id: UUID, approval_id: UUID) -> ApprovalRecord | None:
        async with self._sessions() as session:
            return await ApprovalRepository(session).get(
                tenant_id=tenant_id, approval_id=approval_id
            )

    async def execute_action(
        self, proposal: ActionProposal, *, tenant_id: UUID, actor_id: UUID
    ) -> ExecutionResult:
        return await self._executor.execute(proposal, tenant_id=tenant_id, actor_id=actor_id)
