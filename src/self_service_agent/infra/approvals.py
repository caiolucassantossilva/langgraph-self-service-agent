"""Solicitações de aprovação: gravação, decisão, expiração e controle da retomada.

A decisão é gravada antes de o grafo ser retomado. Se o processo cair entre as duas
coisas, `resumed_at` continua nulo e a reconciliação (application/approval_flow.py) retoma.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from self_service_agent.contracts.approval import ApprovalRecord, ApprovalRequest
from self_service_agent.domain.errors import (
    ApprovalAlreadyDecided,
    ApprovalExpired,
    ApprovalForbidden,
    ApprovalNotFound,
    PayloadMismatch,
    ProposalConflict,
)
from self_service_agent.domain.models import UserRole, UserStatus
from self_service_agent.infra.db import Sessions
from self_service_agent.infra.locks import try_lock_conversation
from self_service_agent.infra.repositories import AuditRepository
from self_service_agent.infra.tables import ApprovalRow, UserRow

MAX_REASON = 500


def utc_now() -> datetime:
    return datetime.now(UTC)


class ApprovalRepository:
    """O que o grafo usa. Como nos outros repositórios, tudo filtra por tenant."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        request: ApprovalRequest,
        *,
        tenant_id: UUID,
        conversation_id: UUID,
        requester_id: UUID,
    ) -> ApprovalRequest:
        proposal = request.proposal
        created = await self._session.scalar(
            insert(ApprovalRow)
            .values(
                id=request.approval_id,
                proposal_id=proposal.proposal_id,
                tenant_id=tenant_id,
                conversation_id=conversation_id,
                requester_id=requester_id,
                approver=request.policy.approver,
                payload=request.model_dump(mode="json"),
                payload_hash=proposal.payload_hash,
                expires_at=request.expires_at,
            )
            .on_conflict_do_nothing(index_elements=[ApprovalRow.proposal_id])
            .returning(ApprovalRow.id)
        )
        if created is None:  # o nó rodou de novo: vale a solicitação já gravada
            row = await self._session.scalar(
                select(ApprovalRow).where(
                    ApprovalRow.proposal_id == proposal.proposal_id,
                    ApprovalRow.tenant_id == tenant_id,
                )
            )
            if row is None:
                raise ProposalConflict(f"a proposta {proposal.proposal_id} já foi usada")
            return ApprovalRequest.model_validate(row.payload)
        await _audit(self._session, request, tenant_id, requester_id, "approval_requested")
        return request

    async def get(self, *, tenant_id: UUID, approval_id: UUID) -> ApprovalRecord | None:
        row = await self._session.scalar(
            select(ApprovalRow).where(
                ApprovalRow.id == approval_id, ApprovalRow.tenant_id == tenant_id
            )
        )
        return None if row is None else _record(row)


class ApprovalService:
    """Quem decide, quando e uma vez só."""

    def __init__(
        self,
        sessions: Sessions,
        *,
        lock_sessions: Sessions | None = None,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        """`lock_sessions` vem de um pool separado: ver infra/locks.py."""
        self._sessions = sessions
        self._lock_sessions = lock_sessions or sessions
        self._now = now

    async def decide(
        self,
        approval_id: UUID,
        *,
        actor_id: UUID,
        decision: Literal["approved", "rejected"],
        payload_hash: str,
        reason: str | None = None,
    ) -> ApprovalRecord:
        """Grava a decisão. `payload_hash` é o do conteúdo que a pessoa viu.

        Papel, situação e tenant de quem decide vêm do banco, e não de quem chama.

        Raises: ApprovalError, em uma das suas formas.
        """
        now = self._now()
        async with self._sessions.begin() as session:
            actor = await session.scalar(
                select(UserRow).where(
                    UserRow.id == actor_id, UserRow.status == UserStatus.ACTIVE.value
                )
            )
            row = await session.get(ApprovalRow, approval_id)
            is_operator = actor is not None and actor.role == UserRole.SUPPORT_OPERATOR.value
            if (
                actor is None
                or row is None
                or not (is_operator or actor.tenant_id == row.tenant_id)
            ):
                raise ApprovalNotFound("solicitação não encontrada")
            allowed = (
                actor_id == row.requester_id
                if row.approver == "requester"
                else is_operator and actor_id != row.requester_id
            )
            if not allowed:
                raise ApprovalForbidden("você não pode decidir esta solicitação")
            if row.payload_hash != payload_hash:
                raise PayloadMismatch("a solicitação mudou: confira o conteúdo e tente de novo")

            # A condição no UPDATE é o que resolve a disputa: só um encontra "pending".
            decided = await session.scalar(
                update(ApprovalRow)
                .where(
                    ApprovalRow.id == approval_id,
                    ApprovalRow.status == "pending",
                    ApprovalRow.expires_at > now,
                )
                .values(
                    status=decision,
                    decided_by=actor_id,
                    decided_at=now,
                    reason=reason[:MAX_REASON] if reason else None,
                )
                .returning(ApprovalRow)
                .execution_options(populate_existing=True)
            )
            if decided is not None:
                record = _record(decided)
                await _audit(
                    session, record.request, record.tenant_id, actor_id, f"approval_{decision}"
                )
                return record
            await session.refresh(row)
            if row.status not in ("pending", "expired"):
                raise ApprovalAlreadyDecided("esta solicitação já foi decidida")
        # Fora da transação, para a expiração ser gravada antes do erro.
        await self.expire_due()
        raise ApprovalExpired("o prazo para decidir terminou")

    async def expire_due(self) -> int:
        """Marca como expiradas as pendentes fora do prazo."""
        now = self._now()
        async with self._sessions.begin() as session:
            rows = await session.scalars(
                update(ApprovalRow)
                .where(ApprovalRow.status == "pending", ApprovalRow.expires_at <= now)
                .values(status="expired", decided_at=now)
                .returning(ApprovalRow)
            )
            expired = [_record(row) for row in rows]
            for record in expired:
                await _audit(session, record.request, record.tenant_id, None, "approval_expired")
        return len(expired)

    async def list_pending_for_operators(self) -> list[ApprovalRecord]:
        return await self._list(
            ApprovalRow.status == "pending",
            ApprovalRow.approver == "operator",
            ApprovalRow.expires_at > self._now(),
        )

    async def list_pending_for_requester(self, requester_id: UUID) -> list[ApprovalRecord]:
        return await self._list(
            ApprovalRow.status == "pending",
            ApprovalRow.approver == "requester",
            ApprovalRow.requester_id == requester_id,
            ApprovalRow.expires_at > self._now(),
        )

    async def get_open(self, conversation_id: UUID) -> ApprovalRecord | None:
        """A solicitação que ainda prende a conversa: sem decisão ou sem retomada."""
        found = await self._list(
            ApprovalRow.conversation_id == conversation_id, ApprovalRow.resumed_at.is_(None)
        )
        return found[0] if found else None

    async def list_not_resumed(self) -> list[ApprovalRecord]:
        return await self._list(ApprovalRow.status != "pending", ApprovalRow.resumed_at.is_(None))

    @asynccontextmanager
    async def resuming(self, approval_id: UUID) -> AsyncIterator[ApprovalRecord | None]:
        """Reserva a conversa para uma única retomada e a marca como feita ao final.

        Entrega None se não há o que retomar ou se outro processo está retomando agora.
        Uma exceção no bloco desfaz a marca, e a reconciliação tenta de novo.
        """
        async with self._lock_sessions.begin() as session:
            row = await session.get(ApprovalRow, approval_id)
            if row is None or row.status == "pending":
                yield None
                return
            locked = await try_lock_conversation(session, row.conversation_id)
            await session.refresh(row)  # outro processo pode ter terminado antes da trava
            if not locked or row.resumed_at is not None:
                yield None
                return
            yield _record(row)
            row.resumed_at = self._now()

    async def _list(self, *conditions: object) -> list[ApprovalRecord]:
        query = select(ApprovalRow).order_by(ApprovalRow.created_at)
        for condition in conditions:
            query = query.where(condition)  # type: ignore[arg-type]
        async with self._sessions() as session:
            return [_record(row) for row in await session.scalars(query)]


def _record(row: ApprovalRow) -> ApprovalRecord:
    return ApprovalRecord.model_validate(
        {
            "request": row.payload,
            "status": row.status,
            "tenant_id": row.tenant_id,
            "conversation_id": row.conversation_id,
            "requester_id": row.requester_id,
            "decided_by": row.decided_by,
            "reason": row.reason,
        }
    )


async def _audit(
    session: AsyncSession,
    request: ApprovalRequest,
    tenant_id: UUID,
    actor_id: UUID | None,
    event_type: str,
) -> None:
    await AuditRepository(session).record(
        tenant_id=tenant_id,
        actor_id=actor_id,
        event_type=event_type,
        data={
            "approval_id": str(request.approval_id),
            "proposal_id": str(request.proposal.proposal_id),
            "action_type": request.proposal.action.type,
            "payload_hash": request.proposal.payload_hash,
            "rule_id": request.policy.rule_id,
            "policy_version": request.policy.policy_version,
        },
    )
