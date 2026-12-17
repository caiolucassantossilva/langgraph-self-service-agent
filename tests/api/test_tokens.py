from datetime import timedelta
from typing import Any
from uuid import UUID

import jwt
import pytest
from pydantic import SecretStr

from self_service_agent.api.auth import AUDIENCE, ISSUER, issue_token, read_token
from self_service_agent.api.errors import Unauthenticated
from self_service_agent.contracts.identity import Principal
from self_service_agent.domain.models import UserRole

SECRET = SecretStr("segredo-de-teste-com-32-caracteres")
ANA = Principal(user_id=UUID(int=1), tenant_id=UUID(int=2), role=UserRole.CUSTOMER_ADMIN)
PAULA = Principal(user_id=UUID(int=3), tenant_id=None, role=UserRole.SUPPORT_OPERATOR)


@pytest.mark.parametrize("principal", [ANA, PAULA])
def test_round_trip(principal: Principal) -> None:
    assert read_token(issue_token(principal, SECRET), SECRET) == principal


def forge(key: str = SECRET.get_secret_value(), alg: str = "HS256", **changes: Any) -> str:
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": str(ANA.user_id),
        "tenant_id": str(ANA.tenant_id),
        "role": "customer_admin",
        "iat": 1_700_000_000,
        "exp": 4_000_000_000,
    } | changes
    claims = {name: value for name, value in claims.items() if value is not None}
    return jwt.encode(claims, key, algorithm=alg)


def test_the_forged_base_is_valid() -> None:
    """Sem isto, os casos abaixo poderiam falhar pelo motivo errado."""
    assert read_token(forge(), SECRET) == ANA


@pytest.mark.parametrize(
    "token",
    [
        pytest.param("não é um token", id="texto"),
        pytest.param(forge(key="outro-segredo-com-mais-de-32-caracteres"), id="outra-chave"),
        pytest.param(forge(key="", alg="none"), id="sem-assinatura"),
        pytest.param(issue_token(ANA, SECRET, ttl=timedelta(seconds=-1)), id="vencido"),
        pytest.param(forge(exp=None), id="sem-validade"),
        pytest.param(forge(sub=None), id="sem-pessoa"),
        pytest.param(forge(sub="ana"), id="pessoa-invalida"),
        pytest.param(forge(aud="outro-sistema"), id="outro-publico"),
        pytest.param(forge(iss="outro-emissor"), id="outro-emissor"),
        pytest.param(forge(role="root"), id="papel-inexistente"),
        pytest.param(forge(tenant_id=7), id="cliente-invalido"),
    ],
)
def test_refuses_invalid_tokens(token: str) -> None:
    with pytest.raises(Unauthenticated):
        read_token(token, SECRET)
