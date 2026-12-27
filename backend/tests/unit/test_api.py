from collections.abc import Iterator
from importlib.metadata import version

import pytest
from fastapi.testclient import TestClient

from judge_api.main import create_app
from judge_api.settings import Settings


@pytest.fixture
def client() -> Iterator[TestClient]:
    settings = Settings(environment="test", cors_origins=["http://localhost:5173"])
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def test_health(client: TestClient) -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_info(client: TestClient) -> None:
    response = client.get("/api/v1/info")

    assert response.status_code == 200
    assert response.json() == {
        "name": "JUDGE",
        "version": version("judge-api"),
        "api_version": "v1",
        "jurisdiction": "Queensland, Australia",
        "purpose": "Human-centred judicial decision support research",
    }


@pytest.mark.parametrize(
    ("origin", "expected_origin"),
    [
        ("http://localhost:5173", "http://localhost:5173"),
        ("https://other.example", None),
    ],
)
def test_health_cors(
    client: TestClient, origin: str, expected_origin: str | None
) -> None:
    response = client.get("/api/v1/health", headers={"Origin": origin})

    assert response.headers.get("access-control-allow-origin") == expected_origin


def test_settings_read_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JUDGE_CORS_ORIGINS", '["https://frontend.example"]')
    monkeypatch.setenv("JUDGE_LOG_LEVEL", "WARNING")

    settings = Settings()

    assert settings.cors_origins == ["https://frontend.example"]
    assert settings.log_level == "WARNING"
