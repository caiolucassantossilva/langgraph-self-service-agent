"""Testes contra um Postgres real, em um banco separado (por padrão, `nexo_test`).

O banco é criado se não existir e migrado pelo Alembic, o que também testa as migrações.
Cada teste começa com o seed recarregado, porque o executor faz commits de verdade.
"""

import os
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import date
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import make_url

from self_service_agent.contracts.actions import Action, ActionDraft, ActionProposal
from self_service_agent.infra.db import Sessions, create_engine, create_sessions
from self_service_agent.infra.executor import ActionExecutor
from self_service_agent.infra.seed import build_seed, load_seed

TEST_DATABASE_URL = os.environ.get(
    "APP_TEST_DATABASE_URL", "postgresql+psycopg://nexo:nexo@localhost:5432/nexo_test"
)
# Data fixa: os testes não mudam de resultado conforme o dia em que rodam.
REFERENCE_DATE = date(2026, 3, 10)
ROOT = Path(__file__).resolve().parents[2]

Propose = Callable[..., ActionProposal]
Count = Callable[..., Awaitable[int]]


def alembic_config(database_url: str) -> Config:
    config = Config(ROOT / "alembic.ini")
    config.attributes["database_url"] = database_url
    config.attributes["configure_logger"] = False
    return config


def _create_database_if_missing(database_url: str) -> None:
    url = make_url(database_url)
    if not (url.database or "").endswith("_test"):
        pytest.fail(f"Por segurança, o banco de teste precisa terminar em _test: {url.database}")
    admin = url.set(drivername="postgresql", database="postgres")
    try:
        with psycopg.connect(admin.render_as_string(hide_password=False), autocommit=True) as conn:
            exists = conn.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", (url.database,)
            ).fetchone()
            if exists is None:
                conn.execute(f'CREATE DATABASE "{url.database}"')
    except psycopg.OperationalError as error:
        pytest.fail(
            f"Postgres indisponível em {admin.host}:{admin.port}. Rode `make db-up`.\n{error}"
        )


@pytest.fixture(scope="session")
def database_url() -> str:
    _create_database_if_missing(TEST_DATABASE_URL)
    command.upgrade(alembic_config(TEST_DATABASE_URL), "head")
    return TEST_DATABASE_URL


@pytest.fixture
def alembic(database_url: str) -> Config:
    return alembic_config(database_url)


@pytest.fixture
async def sessions(database_url: str) -> AsyncIterator[Sessions]:
    engine = create_engine(database_url)
    sessions = create_sessions(engine)
    async with sessions.begin() as session:
        await load_seed(session, build_seed(REFERENCE_DATE))
    yield sessions
    await engine.dispose()


@pytest.fixture
def executor(sessions: Sessions) -> ActionExecutor:
    return ActionExecutor(sessions, today=lambda: REFERENCE_DATE)


@pytest.fixture
def propose() -> Propose:
    """Cria propostas como o grafo fará: a partir de um rascunho, em um turno."""

    def make(action: Action, *, turn_id: str = "turn-1") -> ActionProposal:
        draft = ActionDraft(action=action, justification="Pedido do cliente no teste")
        return ActionProposal.from_draft(draft, thread_id="thread-1", turn_id=turn_id)

    return make


@pytest.fixture
def count(sessions: Sessions) -> Count:
    """Conta linhas de uma tabela, com um filtro SQL opcional."""

    async def run(table: str, where: str = "TRUE") -> int:
        async with sessions() as session:
            # Só recebe literais escritos nos próprios testes.
            value = await session.scalar(text(f"SELECT count(*) FROM {table} WHERE {where}"))  # noqa: S608
            return int(value or 0)

    return run
