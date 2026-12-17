"""Aplicação sem lifespan: nenhuma rota destes testes chega ao banco."""

import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from self_service_agent.api.app import create_app
from self_service_agent.settings import Settings

SECRET = SecretStr("segredo-de-teste-com-32-caracteres")


@pytest.fixture
def app() -> FastAPI:
    return create_app(Settings(environment="test", jwt_secret=SECRET))
