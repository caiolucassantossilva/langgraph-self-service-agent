from fastapi.testclient import TestClient

from self_service_agent.api.app import create_app
from self_service_agent.settings import Settings


def test_healthz_returns_ok() -> None:
    client = TestClient(create_app(Settings(environment="test")))

    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
