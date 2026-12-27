import asyncio
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text

from judge_api.database import create_database_engine
from judge_api.main import create_app
from judge_api.settings import Settings


@pytest.fixture
def fresh_database() -> Iterator[Settings]:
    admin = Settings(environment="test")
    database = f"judge_test_{uuid4().hex}"

    async def execute_database_ddl(statement: str) -> None:
        engine = create_database_engine(admin)
        try:
            async with engine.connect() as connection:
                await connection.execution_options(isolation_level="AUTOCOMMIT")
                await connection.exec_driver_sql(statement)
        finally:
            await engine.dispose()

    asyncio.run(
        execute_database_ddl(f'CREATE DATABASE "{database}" TEMPLATE template0')
    )
    try:
        yield admin.model_copy(update={"db_name": database})
    finally:
        asyncio.run(execute_database_ddl(f'DROP DATABASE "{database}"'))


def test_fresh_database_migration_and_readiness(fresh_database: Settings) -> None:
    ini = Path(__file__).resolve().parents[2] / "alembic.ini"
    config = Config(str(ini), attributes={"settings": fresh_database})

    async def inspect_and_remove_extension() -> None:
        engine = create_database_engine(fresh_database)
        try:
            async with engine.begin() as connection:
                assert await connection.scalar(text("SELECT 1")) == 1
                versions = await connection.scalars(
                    text("SELECT version_num FROM alembic_version")
                )
                assert versions.all() == ["0001_enable_vector"]
                installed = await connection.scalar(
                    text(
                        "SELECT extversion FROM pg_catalog.pg_extension "
                        "WHERE extname = 'vector'"
                    )
                )
                assert installed
                assert (
                    await connection.scalar(text("SELECT '[1,2]'::vector::text"))
                    == "[1,2]"
                )
                await connection.exec_driver_sql("DROP EXTENSION vector")
        finally:
            await engine.dispose()

    with TestClient(create_app(fresh_database)) as client:
        assert client.get("/api/v1/ready").status_code == 503
        command.upgrade(config, "head")
        command.upgrade(config, "head")

        response = client.get("/api/v1/ready")
        assert response.status_code == 200
        assert response.json() == {"status": "ready"}

        asyncio.run(inspect_and_remove_extension())
        response = client.get("/api/v1/ready")
        assert response.status_code == 503
        assert response.json() == {"status": "unavailable"}
        assert client.get("/api/v1/health").status_code == 200


def test_readiness_on_connection_failure(fresh_database: Settings) -> None:
    missing = fresh_database.model_copy(update={"db_name": f"missing_{uuid4().hex}"})

    with TestClient(create_app(missing)) as client:
        response = client.get("/api/v1/ready")
        assert response.status_code == 503
        assert response.json() == {"status": "unavailable"}
        assert client.get("/api/v1/health").json() == {"status": "ok"}
