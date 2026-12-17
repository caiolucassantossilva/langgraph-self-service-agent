"""Autenticação simplificada: JWT HS256 emitido por script local. Não serve para produção.

O token diz quem é a pessoa. A situação, o papel e o cliente são conferidos no banco a
cada requisição: um usuário desativado perde o acesso antes de o token vencer.
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import SecretStr, ValidationError

from self_service_agent.api.deps import Services
from self_service_agent.api.errors import Forbidden, Unauthenticated
from self_service_agent.contracts.identity import Principal
from self_service_agent.infra.directory import find_active_principal

ALGORITHM = "HS256"
ISSUER = "nexo-dev"
AUDIENCE = "self-service-agent"
TOKEN_TTL = timedelta(hours=8)

_bearer = HTTPBearer(auto_error=False, description="Gere com `make token`.")


def issue_token(principal: Principal, secret: SecretStr, *, ttl: timedelta = TOKEN_TTL) -> str:
    now = datetime.now(UTC)
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": str(principal.user_id),
        "tenant_id": str(principal.tenant_id) if principal.tenant_id else None,
        "role": principal.role.value,
        "iat": now,
        "exp": now + ttl,
    }
    return jwt.encode(claims, secret.get_secret_value(), algorithm=ALGORITHM)


def read_token(token: str, secret: SecretStr) -> Principal:
    """Raises: Unauthenticated."""
    try:
        claims = jwt.decode(
            token,
            secret.get_secret_value(),
            algorithms=[ALGORITHM],  # lista fixa: o cabeçalho do token não escolhe
            audience=AUDIENCE,
            issuer=ISSUER,
            options={"require": ["exp", "iat", "sub"]},
        )
        return Principal(
            user_id=UUID(claims["sub"]),
            tenant_id=UUID(claims["tenant_id"]) if claims.get("tenant_id") else None,
            role=claims.get("role"),
        )
    except (jwt.InvalidTokenError, ValidationError, ValueError, AttributeError) as error:
        raise Unauthenticated("token inválido ou vencido") from error


async def current_principal(
    request: Request,
    services: Services,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    if credentials is None:
        raise Unauthenticated("envie o cabeçalho Authorization: Bearer <token>")
    claimed = read_token(credentials.credentials, request.app.state.jwt_secret)
    current = await find_active_principal(services.sessions, claimed.user_id)
    if current != claimed:  # desativado, ou o papel mudou depois da emissão
        raise Unauthenticated("token inválido ou vencido")
    return claimed


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]


async def current_customer(principal: CurrentPrincipal) -> Principal:
    if principal.is_operator:
        raise Forbidden("rota exclusiva de clientes")
    return principal


async def current_operator(principal: CurrentPrincipal) -> Principal:
    if not principal.is_operator:
        raise Forbidden("rota exclusiva de operadores")
    return principal


Customer = Annotated[Principal, Depends(current_customer)]
Operator = Annotated[Principal, Depends(current_operator)]
