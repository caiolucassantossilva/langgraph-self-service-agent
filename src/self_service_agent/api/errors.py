"""Erros no formato `application/problem+json` (RFC 9457), com um `code` estável."""

import logging
from typing import Any, Literal

import psycopg
import psycopg_pool
import sqlalchemy.exc
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException

from self_service_agent.domain.errors import (
    ApprovalAlreadyDecided,
    ApprovalExpired,
    ApprovalForbidden,
    ApprovalNotFound,
    ConversationBusy,
    ConversationNotFound,
    IdempotencyKeyReused,
    PayloadMismatch,
)
from self_service_agent.graph.conversation import ApprovalPending

logger = logging.getLogger(__name__)

MEDIA_TYPE = "application/problem+json"

ErrorCode = Literal[
    "unauthenticated",
    "forbidden",
    "not_found",
    "method_not_allowed",
    "conversation_busy",
    "approval_pending",
    "approval_already_decided",
    "payload_mismatch",
    "approval_expired",
    "idempotency_key_reused",
    "validation_error",
    "dependency_unavailable",
    "internal_error",
    "http_error",
]


class InvalidField(BaseModel):
    field: str
    message: str


class Problem(BaseModel):
    title: str
    status: int
    code: ErrorCode
    detail: str
    errors: list[InvalidField] | None = None


class Unauthenticated(Exception):
    """Sem token, token inválido ou usuário sem acesso."""


class Forbidden(Exception):
    """O papel não permite a rota."""


_KNOWN: dict[type[Exception], tuple[int, ErrorCode, str]] = {
    Unauthenticated: (401, "unauthenticated", "Não autenticado"),
    Forbidden: (403, "forbidden", "Acesso negado"),
    ApprovalForbidden: (403, "forbidden", "Acesso negado"),
    ConversationNotFound: (404, "not_found", "Não encontrado"),
    ApprovalNotFound: (404, "not_found", "Não encontrado"),
    ConversationBusy: (409, "conversation_busy", "Conversa ocupada"),
    ApprovalPending: (409, "approval_pending", "Aprovação pendente"),
    ApprovalAlreadyDecided: (409, "approval_already_decided", "Aprovação já decidida"),
    PayloadMismatch: (409, "payload_mismatch", "Conteúdo diferente do exibido"),
    ApprovalExpired: (410, "approval_expired", "Aprovação expirada"),
    IdempotencyKeyReused: (422, "idempotency_key_reused", "Idempotency-Key reutilizada"),
}

_DATABASE_DOWN = (
    sqlalchemy.exc.OperationalError,
    sqlalchemy.exc.InterfaceError,
    sqlalchemy.exc.TimeoutError,  # nenhuma conexão livre no pool
    psycopg.OperationalError,  # inclui psycopg_pool.PoolTimeout
    psycopg_pool.PoolClosed,
)

_HTTP_CODES: dict[int, tuple[ErrorCode, str]] = {
    404: ("not_found", "Não encontrado"),
    405: ("method_not_allowed", "Método não permitido"),
}


def problem_for(error: Exception) -> Problem:
    """Vale para a resposta HTTP e para o evento `error` do SSE."""
    if (known := _KNOWN.get(type(error))) is not None:
        status, code, title = known
        return Problem(title=title, status=status, code=code, detail=str(error))
    if isinstance(error, _DATABASE_DOWN):
        logger.error("banco indisponível: %s", type(error).__name__)
        return Problem(
            title="Serviço indisponível",
            status=503,
            code="dependency_unavailable",
            detail="o banco de dados não respondeu; tente de novo em instantes",
        )
    logger.error("erro não tratado", exc_info=error)
    return Problem(  # o detalhe fica só no log
        title="Erro interno", status=500, code="internal_error", detail="erro inesperado"
    )


def _respond(problem: Problem, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(
        problem.model_dump(exclude_none=True),
        status_code=problem.status,
        media_type=MEDIA_TYPE,
        headers=headers,
    )


async def _on_error(request: Request, error: Exception) -> JSONResponse:
    problem = problem_for(error)
    headers = {401: {"WWW-Authenticate": "Bearer"}, 503: {"Retry-After": "5"}}
    return _respond(problem, headers.get(problem.status))


async def _on_invalid_request(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)  # noqa: S101  # garantido pelo registro
    # O valor recebido não é devolvido: pode conter uma senha ou um dado pessoal.
    fields = [
        InvalidField(field=".".join(str(part) for part in item["loc"]), message=item["msg"])
        for item in error.errors()
    ]
    return _respond(
        Problem(
            title="Requisição inválida",
            status=422,
            code="validation_error",
            detail="confira os campos em `errors`",
            errors=fields,
        )
    )


async def _on_http_exception(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, HTTPException)  # noqa: S101  # garantido pelo registro
    code, title = _HTTP_CODES.get(error.status_code, ("http_error", "Erro"))
    problem = Problem(title=title, status=error.status_code, code=code, detail=str(error.detail))
    return _respond(problem, dict(error.headers) if error.headers else None)


def install_error_handlers(app: FastAPI) -> None:
    for error_type in (*_KNOWN, *_DATABASE_DOWN, Exception):
        app.add_exception_handler(error_type, _on_error)
    app.add_exception_handler(RequestValidationError, _on_invalid_request)
    app.add_exception_handler(HTTPException, _on_http_exception)


def problems(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """Documenta os erros de uma rota no /docs. 401, 422 e 503 valem para todas."""
    titles = {
        401: "`unauthenticated`",
        403: "`forbidden`",
        404: "`not_found`: inexistente ou de outra pessoa, sem distinguir",
        409: "Conflito com o estado atual; ver `code`",
        410: "`approval_expired`",
        422: "`validation_error` ou `idempotency_key_reused`",
        503: "`dependency_unavailable`",
    }
    return {
        status: {"model": Problem, "description": titles[status]}
        for status in sorted({401, 422, 503, *statuses})
    }


def use_problem_media_type(schema: dict[str, Any]) -> None:
    """O FastAPI documenta os erros com o tipo da resposta de sucesso; aqui vai o real."""
    reference = {"$ref": "#/components/schemas/Problem"}
    for path in schema["paths"].values():
        for operation in path.values():
            for response in operation["responses"].values():
                documented = [media.get("schema") for media in response.get("content", {}).values()]
                if reference in documented:
                    response["content"] = {MEDIA_TYPE: {"schema": reference}}
