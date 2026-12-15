"""Regra estrutural: todo método público de repositório exige `tenant_id` nomeado.

Assim, esquecer o filtro por tenant vira erro de teste, e não vazamento de dados.
"""

import inspect

import pytest

from self_service_agent.infra import repositories

REPOSITORIES = [
    cls
    for name, cls in inspect.getmembers(repositories, inspect.isclass)
    if name.endswith("Repository") and cls.__module__ == repositories.__name__
]
METHODS = [
    (cls, name, method)
    for cls in REPOSITORIES
    for name, method in inspect.getmembers(cls, inspect.iscoroutinefunction)
    if not name.startswith("_")
]


def test_repositories_were_found() -> None:
    assert len(REPOSITORIES) >= 5
    assert len(METHODS) >= 10


@pytest.mark.parametrize(
    ("cls", "name", "method"), METHODS, ids=[f"{c.__name__}.{n}" for c, n, _ in METHODS]
)
def test_public_method_requires_keyword_tenant_id(cls: type, name: str, method: object) -> None:
    assert callable(method)
    parameter = inspect.signature(method).parameters.get("tenant_id")
    assert parameter is not None, f"{cls.__name__}.{name} não recebe tenant_id"
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert parameter.default is inspect.Parameter.empty, "tenant_id não pode ter padrão"
