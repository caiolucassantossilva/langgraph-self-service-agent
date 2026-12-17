"""Montagem da aplicação FastAPI."""

import os

os.environ.setdefault("LANGGRAPH_STRICT_MSGPACK", "true")  # antes de importar o LangGraph

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from importlib.metadata import version
from typing import Any

from fastapi import FastAPI

from self_service_agent.api import approvals, conversations, health, memories
from self_service_agent.api.errors import install_error_handlers, use_problem_media_type
from self_service_agent.application.bootstrap import App, open_app
from self_service_agent.settings import Settings, get_settings

OpenServices = Callable[[Settings], AbstractAsyncContextManager[App]]


def create_app(
    settings: Settings | None = None, *, open_services: OpenServices = open_app
) -> FastAPI:
    """Cria a aplicação. Os testes podem injetar a configuração e os serviços."""
    settings = settings or get_settings()
    logging.basicConfig(level=settings.log_level)
    for name in ("LiteLLM", "LiteLLM Router"):  # em INFO, repetem cada erro do provedor
        logging.getLogger(name).setLevel(logging.WARNING)
    if settings.jwt_secret is None:
        raise RuntimeError("Defina APP_JWT_SECRET no .env. Gere um com: openssl rand -hex 32")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with open_services(settings) as services:
            app.state.services = services
            reconciler = asyncio.create_task(
                services.flow.reconcile_forever(settings.reconcile_interval_seconds)
            )
            try:
                yield
            finally:
                reconciler.cancel()
                with suppress(asyncio.CancelledError):
                    await reconciler

    app = FastAPI(
        title="Self-Service Agent",
        version=version("self-service-agent"),
        description="Atendimento e autosserviço da Nexo ERP, empresa fictícia. Projeto de estudo.",
        lifespan=lifespan,
    )
    app.state.jwt_secret = settings.jwt_secret
    install_error_handlers(app)
    for module in (health, conversations, approvals, memories):
        app.include_router(module.router)

    build_schema = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            use_problem_media_type(build_schema())
        return build_schema()

    app.openapi = openapi  # type: ignore[method-assign]
    return app
