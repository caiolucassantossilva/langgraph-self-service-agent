"""Verificações de saúde, sem autenticação."""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import text

from self_service_agent.api.deps import Services
from self_service_agent.api.errors import Problem

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: Literal["ok"]


@router.get("/healthz")
async def healthz() -> HealthResponse:
    """Indica que o processo está vivo, sem consultar dependências externas."""
    return HealthResponse(status="ok")


@router.get(
    "/readyz",
    responses={503: {"model": Problem, "description": "`dependency_unavailable`"}},
)
async def readyz(services: Services) -> HealthResponse:
    """Indica que o banco responde. Os modelos ficam de fora: sem eles, o turno vai a humano."""
    async with services.sessions() as session:
        await session.execute(text("SELECT 1"))
    return HealthResponse(status="ok")
