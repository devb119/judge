import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path

from alembic.script import ScriptDirectory
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import async_sessionmaker

from judge_api.agents.runner import run_agent
from judge_api.agents.tools import DatabaseCorpus
from judge_api.api import API_VERSION, PURPOSE, router
from judge_api.cases.api import router as cases_router
from judge_api.database import create_database_engine
from judge_api.evaluation.api import ExperimentDriver
from judge_api.evaluation.api import router as evaluation_router
from judge_api.evaluation.scheduler import ExperimentScheduler
from judge_api.evaluation.service import corpus_fingerprint
from judge_api.evaluation.store import EvaluationStore, PostgresEvaluationStore
from judge_api.http import TOKEN_HEADER, BodyLimitMiddleware, install_error_handlers
from judge_api.legislation.api import router as legislation_router
from judge_api.persistence.postgres import PostgresStore
from judge_api.persistence.store import Store
from judge_api.rag.api import router as retrieval_router
from judge_api.runs.api import router as runs_router
from judge_api.runs.capabilities import router as config_router
from judge_api.runs.manager import RunNotifier, WorkflowManager
from judge_api.settings import Settings
from judge_api.system import router as system_router

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    store: Store | None = None,
    evaluation_store: EvaluationStore | None = None,
    corpus_factory=None,
    provider_factory=None,
    runner=run_agent,
) -> FastAPI:
    """Build the API. ``store`` and the factories exist for tests; production
    uses the PostgreSQL store and the database legislation corpus."""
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
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        app.state.db_sessions = sessions
        app.state.store = store if store is not None else PostgresStore(sessions)
        corpora = corpus_factory
        if corpora is None:
            corpora = (
                (lambda: DatabaseCorpus(sessions, settings))
                if settings.workflow_use_corpus
                else (lambda: None)
            )
        app.state.manager = WorkflowManager(
            app.state.store,
            settings,
            corpus_factory=corpora,
            provider_factory=provider_factory,
            runner=runner,
            notifier=RunNotifier(),
        )
        app.state.evaluation = (
            evaluation_store
            if evaluation_store is not None
            else PostgresEvaluationStore(sessions)
        )
        app.state.experiment_driver = ExperimentDriver(
            ExperimentScheduler(
                app.state.store,
                app.state.evaluation,
                settings,
                corpus_fingerprint=lambda: corpus_fingerprint(sessions),
                wake=app.state.manager.wake,
            ),
            settings.evaluation_poll_seconds,
        )
        # The worker starts in the background: startup never waits for the
        # database, and recovery runs inside the worker loop.
        await app.state.manager.start()
        if settings.evaluation_scheduler_enabled:
            await app.state.experiment_driver.start()
        try:
            yield
        finally:
            # Stop scheduling, stop claiming, finish or interrupt active runs,
            # then close the pool.
            await app.state.experiment_driver.stop()
            await app.state.manager.stop()
            await engine.dispose()
            logger.info("Stopping %s", app.title)

    app = FastAPI(
        title="JUDGE",
        version=version("judge-api"),
        description=PURPOSE,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.add_middleware(BodyLimitMiddleware, max_bytes=settings.max_request_bytes)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
        allow_headers=[
            "Accept",
            "Content-Type",
            "Idempotency-Key",
            "Last-Event-ID",
            TOKEN_HEADER,
        ],
        expose_headers=[
            "Location",
            "Idempotent-Replayed",
            "X-Report-SHA256",
            "Retry-After",
            "Content-Disposition",
        ],
        allow_credentials=False,
        max_age=600,
    )
    install_error_handlers(app)
    app.include_router(router)
    prefix = f"/api/{API_VERSION}"
    app.include_router(legislation_router, prefix=prefix)
    app.include_router(retrieval_router, prefix=prefix)
    app.include_router(cases_router, prefix=prefix)
    app.include_router(runs_router, prefix=prefix)
    app.include_router(config_router, prefix=prefix)
    app.include_router(system_router, prefix=prefix)
    app.include_router(evaluation_router, prefix=prefix)
    return app
