import asyncio
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import text

from judge_api.database import create_database_engine
from judge_api.main import create_app
from judge_api.settings import Settings


def test_fresh_database_migration_and_readiness(
    fresh_database: Settings, alembic_config: Config
) -> None:
    heads = set(ScriptDirectory.from_config(alembic_config).get_heads())

    async def inspect_and_remove_extension() -> None:
        engine = create_database_engine(fresh_database)
        try:
            async with engine.begin() as connection:
                assert await connection.scalar(text("SELECT 1")) == 1
                versions = await connection.scalars(
                    text("SELECT version_num FROM alembic_version")
                )
                assert set(versions.all()) == heads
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
                await connection.exec_driver_sql("DROP TABLE legal_chunk_embeddings")
                await connection.exec_driver_sql("DROP EXTENSION vector")
        finally:
            await engine.dispose()

    with TestClient(create_app(fresh_database)) as client:
        assert client.get("/api/v1/ready").status_code == 503
        command.upgrade(alembic_config, "head")
        command.upgrade(alembic_config, "head")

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
        unavailable = client.get("/api/v1/retrieval/status")
        assert unavailable.status_code == 503
        assert unavailable.json() == {
            "detail": "Retrieval database unavailable",
            "code": "unavailable",
        }
