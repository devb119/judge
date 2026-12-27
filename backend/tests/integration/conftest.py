import asyncio
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config

from judge_api.database import create_database_engine
from judge_api.settings import Settings


def migration_config(settings: Settings) -> Config:
    ini = Path(__file__).resolve().parents[2] / "alembic.ini"
    return Config(str(ini), attributes={"settings": settings})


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


@pytest.fixture
def alembic_config(fresh_database: Settings) -> Config:
    return migration_config(fresh_database)


@pytest.fixture
def migrated_database(fresh_database: Settings, alembic_config: Config) -> Settings:
    command.upgrade(alembic_config, "head")
    return fresh_database
