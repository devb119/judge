from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from judge_api.settings import Settings


def create_database_engine(settings: Settings) -> AsyncEngine:
    url = URL.create(
        "postgresql+asyncpg",
        username=settings.db_user,
        password=settings.db_password.get_secret_value()
        if settings.db_password
        else None,
        host=settings.db_host,
        port=settings.db_port,
        database=settings.db_name,
    )
    return create_async_engine(
        url,
        pool_pre_ping=True,
        pool_timeout=3,
        connect_args={"timeout": 3, "command_timeout": 5},
    )


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Open a request-scoped session. Callers own transaction commits."""
    async with request.app.state.db_sessions() as session:
        yield session
