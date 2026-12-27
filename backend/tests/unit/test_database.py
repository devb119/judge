from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from judge_api.database import create_database_engine
from judge_api.main import create_app
from judge_api.settings import Settings


def test_database_settings_build_url_without_exposing_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    password = "fixture@pass:/%word"
    monkeypatch.setenv("JUDGE_DB_HOST", "postgres.example")
    monkeypatch.setenv("JUDGE_DB_PORT", "55432")
    monkeypatch.setenv("JUDGE_DB_NAME", "judge_test")
    monkeypatch.setenv("JUDGE_DB_USER", "test_role")
    monkeypatch.setenv("JUDGE_DB_PASSWORD", password)

    settings = Settings()
    engine = create_database_engine(settings)

    assert engine.url.drivername == "postgresql+asyncpg"
    assert engine.url.host == "postgres.example"
    assert engine.url.port == 55432
    assert engine.url.database == "judge_test"
    assert engine.url.username == "test_role"
    assert engine.url.password == password
    assert password not in repr(settings)
    assert password not in str(engine.url)


def test_database_port_is_validated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JUDGE_DB_PORT", "65536")

    with pytest.raises(ValidationError, match="db_port"):
        Settings()


@pytest.mark.parametrize(
    ("migration_is_current", "has_vector", "expected_status"),
    [(True, True, 200), (False, True, 503), (True, False, 503)],
)
def test_readiness_checks_migration_and_extension_and_closes_session(
    migration_is_current: bool, has_vector: bool, expected_status: int
) -> None:
    app = create_app(Settings(environment="test"))
    with TestClient(app) as client:
        connection = AsyncMock()
        connection.run_sync.return_value = (
            tuple(app.state.migration_heads) if (migration_is_current) else ("stale",)
        )
        connection.scalar.return_value = has_vector
        session = AsyncMock()
        session.connection.return_value = connection
        session.__aenter__.return_value = session
        app.state.db_sessions = Mock(return_value=session)

        response = client.get("/api/v1/ready")

    assert response.status_code == expected_status
    assert response.json() == {
        "status": "ready" if expected_status == 200 else "unavailable"
    }
    connection.run_sync.assert_awaited_once()
    connection.scalar.assert_awaited_once()
    session.__aenter__.assert_awaited_once()
    session.__aexit__.assert_awaited_once()


def test_readiness_hides_database_errors_and_liveness_still_works(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = create_app(Settings(environment="test"))
    with TestClient(app) as client:
        session = AsyncMock()
        detail = "private connection details"
        session.connection.side_effect = OperationalError(
            None, None, RuntimeError(detail)
        )
        session.__aenter__.return_value = session
        app.state.db_sessions = Mock(return_value=session)

        assert client.get("/api/v1/health").json() == {"status": "ok"}
        assert client.get("/api/v1/info").status_code == 200
        app.state.db_sessions.assert_not_called()
        response = client.get("/api/v1/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
    assert detail not in caplog.text
    session.__aexit__.assert_awaited_once()


def test_lifespan_disposes_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = Mock(dispose=AsyncMock())
    monkeypatch.setattr(
        "judge_api.main.create_database_engine", Mock(return_value=engine)
    )

    with TestClient(create_app(Settings(environment="test"))):
        engine.dispose.assert_not_awaited()

    engine.dispose.assert_awaited_once()
