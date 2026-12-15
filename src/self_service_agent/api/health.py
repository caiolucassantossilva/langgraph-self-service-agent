"""Verificação de saúde do processo."""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: Literal["ok"]


@router.get("/healthz")
async def healthz() -> HealthResponse:
    """Indica que o processo está vivo, sem consultar dependências externas."""
    return HealthResponse(status="ok")
