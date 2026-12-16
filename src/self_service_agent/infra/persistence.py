"""Checkpointer e Store do LangGraph no mesmo Postgres do domínio (D5).

As tabelas deles são criadas pelo `setup()` da própria biblioteca, e não pelo Alembic:
`python -m self_service_agent.infra.persistence`, que o `make migrate` já executa.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.store.postgres.aio import AsyncPostgresStore
from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy.engine import make_url

from self_service_agent.settings import get_settings

_MINUTES_PER_DAY = 24 * 60


@dataclass(frozen=True)
class Persistence:
    checkpointer: AsyncPostgresSaver
    store: AsyncPostgresStore

    async def setup(self) -> None:
        """Cria ou atualiza as tabelas. Pode ser repetido."""
        await self.checkpointer.setup()
        await self.store.setup()


@asynccontextmanager
async def open_persistence(
    database_url: str, *, memory_ttl_days: int, max_connections: int = 5
) -> AsyncIterator[Persistence]:
    # O psycopg não conhece o sufixo de driver do SQLAlchemy.
    url = make_url(database_url).set(drivername="postgresql")
    pool: AsyncConnectionPool[AsyncConnection[DictRow]] = AsyncConnectionPool(
        url.render_as_string(hide_password=False),
        min_size=1,
        max_size=max_connections,
        open=False,
        # Exigidos pelo LangGraph: ele controla as transações e lê linhas como dicionário.
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    async with (
        pool,
        AsyncPostgresStore(
            pool,
            ttl={
                "default_ttl": memory_ttl_days * _MINUTES_PER_DAY,  # o Store usa minutos
                "refresh_on_read": True,
                # Sem isto, um item vencido ainda é lido até a limpeza passar.
                "omit_expired": True,
            },
        ) as store,
    ):
        yield Persistence(AsyncPostgresSaver(pool), store)


async def _main() -> None:
    settings = get_settings()
    async with open_persistence(
        settings.database_url.get_secret_value(), memory_ttl_days=settings.memory_ttl_days
    ) as persistence:
        await persistence.setup()
        expired = await persistence.store.sweep_ttl()
    print(f"Tabelas do LangGraph prontas. Memórias vencidas apagadas: {expired}.")


if __name__ == "__main__":
    asyncio.run(_main())
