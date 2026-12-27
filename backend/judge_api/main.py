import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path

from alembic.script import ScriptDirectory
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import async_sessionmaker

from judge_api.api import API_VERSION, PURPOSE, router
from judge_api.database import create_database_engine
from judge_api.legislation.api import router as legislation_router
from judge_api.rag.api import router as retrieval_router
from judge_api.settings import Settings

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logging.basicConfig(
            level=settings.log_level,
            format="%(asctime)s %(levelname)s %(name)s %(message)s",
        )
        logger.info(
            "Starting %s %s in %s", app.title, app.version, settings.environment
        )
        migrations = ScriptDirectory(str(Path(__file__).with_name("migrations")))
        app.state.migration_heads = frozenset(migrations.get_heads())
        engine = create_database_engine(settings)
        app.state.db_sessions = async_sessionmaker(engine, expire_on_commit=False)
        try:
            yield
        finally:
            await engine.dispose()
            logger.info("Stopping %s", app.title)

    app = FastAPI(
        title="JUDGE",
        version=version("judge-api"),
        description=PURPOSE,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )
    app.include_router(router)
    app.include_router(legislation_router, prefix=f"/api/{API_VERSION}")
    app.include_router(retrieval_router, prefix=f"/api/{API_VERSION}")
    return app
