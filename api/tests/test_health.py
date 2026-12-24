from fastapi.testclient import TestClient
from pydantic import SecretStr

from hr_api.app import create_app
from hr_api.settings import Settings


def test_ok(client: TestClient) -> None:
    response = client.get("/api/health")
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


def test_unavailable_without_the_database() -> None:
    settings = Settings(database_url=SecretStr("postgresql://nobody@127.0.0.1:1/none"))
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/health")
    assert (response.status_code, response.json()) == (503, {"status": "unavailable"})
