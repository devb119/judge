import asyncio

from alembic import context
from sqlalchemy import Connection

import judge_api.evaluation.models  # noqa: F401 - registers Phase 9 tables
import judge_api.persistence.models  # noqa: F401 - registers Phase 7 tables
from judge_api.database import create_database_engine
from judge_api.rag.models import LegalBase
from judge_api.settings import Settings


def run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=LegalBase.metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    settings = context.config.attributes.get("settings") or Settings()
    engine = create_database_engine(settings)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run_migrations)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    context.configure(dialect_name="postgresql", target_metadata=LegalBase.metadata)
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(run_online())
