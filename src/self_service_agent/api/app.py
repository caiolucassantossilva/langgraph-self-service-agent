"""Montagem da aplicação FastAPI."""

import logging
from importlib.metadata import version

from fastapi import FastAPI

from self_service_agent.api import health
from self_service_agent.settings import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Cria a aplicação. Os testes podem injetar a própria configuração."""
    settings = settings or get_settings()
    logging.basicConfig(level=settings.log_level)

    app = FastAPI(title="Self-Service Agent", version=version("self-service-agent"))
    app.include_router(health.router)
    return app
