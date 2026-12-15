"""As migrações batem com as tabelas do código e podem ser desfeitas."""

import pytest
from alembic import command
from alembic.config import Config

pytestmark = pytest.mark.integration


def test_models_and_migrations_are_in_sync(alembic: Config) -> None:
    command.check(alembic)  # falha se uma mudança nas tabelas não tiver migração


def test_downgrade_and_upgrade_round_trip(alembic: Config) -> None:
    command.downgrade(alembic, "base")
    command.upgrade(alembic, "head")
