"""O /docs corresponde ao contrato da §7.7 do plano."""

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

CONVERSATION = "/v1/conversations/{conversation_id}"
# Rota: (status de sucesso, erros próprios além de 401, 422 e 503)
CONTRACT: dict[tuple[str, str], tuple[str, set[str]]] = {
    ("post", "/v1/conversations"): ("201", {"403"}),
    ("get", CONVERSATION): ("200", {"404"}),
    ("post", f"{CONVERSATION}/messages"): ("200", {"403", "404", "409"}),
    ("post", f"{CONVERSATION}/messages/stream"): ("200", {"403", "404", "409"}),
    ("get", f"{CONVERSATION}/checkpoints"): ("200", {"403", "404"}),
    ("get", "/v1/approvals"): ("200", set()),
    ("post", "/v1/approvals/{approval_id}/decision"): ("200", {"403", "404", "409", "410"}),
    ("get", "/v1/me/memories"): ("200", {"403"}),
    ("delete", "/v1/me/memories"): ("204", {"403"}),
}


@pytest.fixture
def schema(app: FastAPI) -> dict[str, Any]:
    return app.openapi()


def test_documents_exactly_the_planned_routes(schema: dict[str, Any]) -> None:
    documented = {(method, path) for path, item in schema["paths"].items() for method in item}
    assert documented == {*CONTRACT, ("get", "/healthz"), ("get", "/readyz")}


@pytest.mark.parametrize("route", CONTRACT, ids=lambda route: f"{route[0]} {route[1]}")
def test_documents_responses_and_security(schema: dict[str, Any], route: tuple[str, str]) -> None:
    method, path = route
    success, errors = CONTRACT[route]
    operation = schema["paths"][path][method]

    assert operation["security"] == [{"HTTPBearer": []}]
    assert set(operation["responses"]) == {success, "401", "422", "503", *errors}
    for status, response in operation["responses"].items():
        if status != success:
            assert list(response["content"]) == ["application/problem+json"]


def test_stream_is_documented_as_sse(schema: dict[str, Any]) -> None:
    operation = schema["paths"][f"{CONVERSATION}/messages/stream"]["post"]
    assert list(operation["responses"]["200"]["content"]) == ["text/event-stream"]


@pytest.mark.parametrize(
    ("method", "path", "status", "code"),
    [
        ("GET", "/nada", 404, "not_found"),
        ("DELETE", "/healthz", 405, "method_not_allowed"),
    ],
)
def test_framework_errors_use_the_same_format(
    app: FastAPI, method: str, path: str, status: int, code: str
) -> None:
    response = TestClient(app).request(method, path)

    assert response.status_code == status
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["code"] == code
