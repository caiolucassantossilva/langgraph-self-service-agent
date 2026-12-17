import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from self_service_agent.api.app import create_app
from self_service_agent.settings import Settings


def test_healthz_returns_ok(app: FastAPI) -> None:
    response = TestClient(app).get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_refuses_to_start_without_a_secret() -> None:
    settings = Settings(environment="test").model_copy(update={"jwt_secret": None})

    with pytest.raises(RuntimeError, match="APP_JWT_SECRET"):
        create_app(settings)
