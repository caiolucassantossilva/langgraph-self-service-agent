"""Consultas que partem de um ID antes de se saber o cliente.

São as únicas leituras sem filtro por tenant. Devolvem só de quem é o registro, e quem
chama decide o acesso.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from self_service_agent.contracts.identity import Principal
from self_service_agent.domain.models import UserRole, UserStatus
from self_service_agent.infra.db import Sessions
from self_service_agent.infra.tables import ConversationRow, UserRow


@dataclass(frozen=True)
class ConversationOwner:
    tenant_id: UUID
    user_id: UUID
    created_at: datetime


async def find_owner(sessions: Sessions, conversation_id: UUID) -> ConversationOwner | None:
    async with sessions() as session:
        row = await session.get(ConversationRow, conversation_id)
    return None if row is None else ConversationOwner(row.tenant_id, row.user_id, row.created_at)


async def find_active_principal(sessions: Sessions, user_id: UUID) -> Principal | None:
    """A pessoa como está agora no banco. None se não existe ou não está ativa."""
    async with sessions() as session:
        row = await session.get(UserRow, user_id)
    if row is None or row.status != UserStatus.ACTIVE.value:
        return None
    return Principal(user_id=row.id, tenant_id=row.tenant_id, role=UserRole(row.role))
