"""Engine e fábrica de sessões assíncronas."""

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

Sessions = async_sessionmaker[AsyncSession]


def create_engine(database_url: str) -> AsyncEngine:
    return create_async_engine(database_url, pool_pre_ping=True)


def create_sessions(engine: AsyncEngine) -> Sessions:
    # Sem expirar após o commit: os repositórios já devolvem modelos de leitura prontos.
    return async_sessionmaker(engine, expire_on_commit=False)
