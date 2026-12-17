"""Dependências comuns das rotas."""

from typing import Annotated, cast

from fastapi import Depends, Request

from self_service_agent.application.bootstrap import App


def get_services(request: Request) -> App:
    """O que o lifespan abriu: banco, grafo e serviços."""
    return cast(App, request.app.state.services)


Services = Annotated[App, Depends(get_services)]
