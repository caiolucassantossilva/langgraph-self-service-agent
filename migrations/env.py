"""Ambiente do Alembic. Roda de forma síncrona: o psycopg 3 serve aos dois modos."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from self_service_agent.infra.tables import Base
from self_service_agent.rag.tables import KbBase
from self_service_agent.settings import get_settings

config = context.config

if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)

# Domínio e base de conhecimento ficam em metadatas separados (ver rag/tables.py).
target_metadata = [Base.metadata, KbBase.metadata]
_TABLES = {name for metadata in target_metadata for name in metadata.tables}


def _database_url() -> str:
    # Os testes passam a URL do banco de teste por aqui, sem tocar no .env.
    url = config.attributes.get("database_url")
    if isinstance(url, str):
        return url
    return get_settings().database_url.get_secret_value()


def _include_name(name: str | None, type_: str, parent_names: object) -> bool:
    """Ignora tabelas que não são deste metadata, como as do checkpointer do LangGraph.

    Sem isso, o autogenerate proporia apagá-las.
    """
    if type_ == "table":
        return name in _TABLES
    return True


def run_migrations_offline() -> None:
    """Gera o SQL sem conectar (alembic upgrade --sql)."""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_name=_include_name,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_database_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_name=_include_name,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
