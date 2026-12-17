"""Trava por conversa, no Postgres: vale entre processos e some se o processo cair.

A trava ocupa uma conexão enquanto o turno roda. Ela precisa vir de um pool separado do
que os nós usam: com um só, vários turnos simultâneos tomariam todas as conexões e
esperariam uns pelos outros.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from self_service_agent.infra.db import Sessions


async def try_lock_conversation(session: AsyncSession, conversation_id: UUID) -> bool:
    """Não espera. A trava dura até o fim da transação da sessão."""
    key = func.hashtextextended(str(conversation_id), 0)
    return bool(await session.scalar(select(func.pg_try_advisory_xact_lock(key))))


@asynccontextmanager
async def conversation_lock(lock_sessions: Sessions, conversation_id: UUID) -> AsyncIterator[bool]:
    """Entrega False se outro turno ou retomada já usa a conversa."""
    async with lock_sessions.begin() as session:
        yield await try_lock_conversation(session, conversation_id)
