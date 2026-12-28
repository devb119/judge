"""Read-only component status for the research workspace.

``/health`` proves only that the process serves requests and ``/ready`` gives
a single database verdict. The frontend needs to tell the reader which part
is missing (database, migrations, pgvector, worker, corpus, retrieval index,
providers), so this endpoint reports each component separately. It exposes
counts, flags and revision identifiers only: no connection details,
credentials, host names or exception text.
"""

import logging
from asyncio import timeout
from datetime import UTC, datetime
from typing import Literal

from alembic.runtime.migration import MigrationContext
from fastapi import APIRouter, Request
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from judge_api.agents.schemas import Contract
from judge_api.legislation.models import LegalDocument, LegalVersion
from judge_api.rag.embeddings import configured_space
from judge_api.rag.indexing import index_status

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/system", tags=["System"])

ComponentName = Literal[
    "api",
    "database",
    "migrations",
    "pgvector",
    "worker",
    "corpus",
    "retrieval",
    "generation",
    "embedding",
]
ComponentState = Literal["ok", "degraded", "unavailable", "disabled", "unknown"]
Detail = str | int | float | bool | None | list[str]
PROBE_SECONDS = 5


class ComponentStatus(Contract):
    name: ComponentName
    status: ComponentState
    summary: str
    details: dict[str, Detail] = {}


class SystemStatus(Contract):
    status: Literal["operational", "degraded", "unavailable"]
    checked_at: datetime
    version: str
    environment: Literal["development", "test", "production"]
    components: list[ComponentStatus]


def component(name, status, summary, **details) -> ComponentStatus:
    return ComponentStatus(name=name, status=status, summary=summary, details=details)


async def probe_database(request: Request) -> list[ComponentStatus]:
    """Database, migrations, pgvector, corpus and retrieval in one session."""
    settings = request.app.state.settings
    expected = sorted(request.app.state.migration_heads)
    sessions = request.app.state.db_sessions
    try:
        async with timeout(PROBE_SECONDS), sessions() as session:
            connection = await session.connection()
            await connection.execute(text("SELECT 1"))
            heads = sorted(
                await connection.run_sync(
                    lambda sync: MigrationContext.configure(sync).get_current_heads()
                )
            )
            has_vector = bool(
                await connection.scalar(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_extension "
                        "WHERE extname = 'vector')"
                    )
                )
            )
            migrated = heads == expected
            results = [
                component("database", "ok", "PostgreSQL is reachable."),
                component(
                    "migrations",
                    "ok" if migrated else "unavailable",
                    "The schema is at the application's migration head."
                    if migrated
                    else "The schema does not match the application's migrations. "
                    "Run alembic upgrade head.",
                    current=heads,
                    expected=expected,
                ),
                component(
                    "pgvector",
                    "ok" if has_vector else "unavailable",
                    "The vector extension is installed."
                    if has_vector
                    else "The vector extension is missing.",
                ),
            ]
            if not migrated:
                results += [
                    component("corpus", "unknown", "Unknown until migrations apply."),
                    component(
                        "retrieval", "unknown", "Unknown until migrations apply."
                    ),
                ]
                return results
            results.append(await corpus_status(session))
            results.append(await retrieval_status(session, settings))
            return results
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        logger.warning("System status database probe failed (%s)", type(exc).__name__)
        unknown = "Unknown while the database is unavailable."
        return [
            component("database", "unavailable", "PostgreSQL is not reachable."),
            component("migrations", "unknown", unknown, expected=expected),
            component("pgvector", "unknown", unknown),
            component("corpus", "unknown", unknown),
            component("retrieval", "unknown", unknown),
        ]


async def corpus_status(session) -> ComponentStatus:
    documents = (
        await session.execute(select(LegalDocument.title).order_by(LegalDocument.title))
    ).scalars()
    titles = list(documents)
    versions = await session.scalar(select(func.count()).select_from(LegalVersion))
    if not titles:
        return component(
            "corpus",
            "unavailable",
            "No legislation has been ingested. Run the legislation ingestion CLI.",
            documents=0,
            versions=0,
            titles=[],
        )
    return component(
        "corpus",
        "ok",
        f"{len(titles)} Acts and {versions} versions are available. Coverage is "
        "limited to these Acts: no case law or comprehensive legislation.",
        documents=len(titles),
        versions=versions,
        titles=titles[:20],
    )


async def retrieval_status(session, settings) -> ComponentStatus:
    status = await index_status(
        session, configured_space(settings, settings.rag_provider)
    )
    chunks = status["chunks"]
    built, corpus = status["built_versions"], status["corpus_versions"]
    configured = status.get("configured")
    pending = configured["pending_chunks"] if configured else None
    if not chunks:
        state, summary = (
            "unavailable",
            "No retrieval chunks. Run the build-chunks CLI; search and agent "
            "legal tools have no index.",
        )
    elif built < corpus:
        state, summary = (
            "degraded",
            f"Chunks cover {built} of {corpus} corpus versions.",
        )
    else:
        state, summary = "ok", "Lexical retrieval is available."
    if settings.rag_provider == "none":
        embeddings = "not configured; semantic and hybrid fall back to lexical"
    elif pending:
        embeddings = f"{pending} chunks lack {settings.rag_provider} embeddings"
    else:
        embeddings = f"complete for {settings.rag_provider}"
    return component(
        "retrieval",
        state,
        summary,
        strategy=status["strategy"],
        chunks=chunks,
        built_versions=built,
        corpus_versions=corpus,
        embedding_provider=settings.rag_provider,
        embeddings=embeddings,
        pending_embeddings=pending,
    )


def worker_status(request: Request) -> ComponentStatus:
    settings = request.app.state.settings
    manager = getattr(request.app.state, "manager", None)
    if not settings.workflow_execution_enabled:
        return component(
            "worker", "disabled", "Workflow execution is disabled on this server."
        )
    if not settings.workflow_worker_enabled:
        return component(
            "worker",
            "disabled",
            "The background worker is disabled; runs stay queued until a worker "
            "process with JUDGE_WORKFLOW_WORKER_ENABLED=true starts.",
        )
    if manager is None or not manager.running:
        return component("worker", "unavailable", "The background worker is stopped.")
    last = manager.last_poll_at
    details = {
        "active_runs": len(manager.active),
        "max_concurrent_runs": settings.workflow_max_concurrent_runs,
        "consecutive_failures": manager.failures,
        "last_poll_at": last.isoformat() if last else None,
    }
    if manager.failures:
        return component(
            "worker",
            "degraded",
            "The worker is running but cannot currently reach the database.",
            **details,
        )
    if last is None:
        return component(
            "worker", "unknown", "The worker has not completed a poll yet.", **details
        )
    return component("worker", "ok", "The background worker is polling.", **details)


def provider_status(
    request: Request, retrieval: ComponentStatus | None = None
) -> list[ComponentStatus]:
    """Configuration facts only. No provider request is ever made here, so
    live verification is always reported as not verified by this endpoint."""
    settings = request.app.state.settings
    credentials = settings.llm_openai_api_key is not None
    permitted = settings.workflow_allow_remote_generation
    token = settings.execution_token is not None
    model = settings.llm_model
    remote_ready = credentials and permitted and token and bool(model)
    missing = [
        label
        for label, ok in (
            ("credentials", credentials),
            ("server permission (JUDGE_WORKFLOW_ALLOW_REMOTE_GENERATION)", permitted),
            ("execution token", token),
            ("model (JUDGE_LLM_MODEL)", bool(model)),
        )
        if not ok
    ]
    generation = component(
        "generation",
        "ok",
        "The deterministic mock provider is available offline. "
        + (
            "Remote OpenAI generation is configured for eligible public fictional "
            "cases with consent and the execution token; it has not been verified "
            "by this status check."
            if remote_ready
            else "Remote generation is not ready: missing " + ", ".join(missing) + "."
        ),
        mock=True,
        default_provider=settings.llm_provider,
        openai_configured=credentials,
        credentials_available=credentials,
        openai_enabled=permitted,
        remote_permitted=permitted,
        execution_token_configured=token,
        default_model=model,
        remote_ready=remote_ready,
        live_verified=False,
        live_verification="not verified: status checks never call providers",
    )
    provider = settings.rag_provider
    embedding_credentials = settings.rag_openai_api_key is not None
    remote_embedding = settings.workflow_allow_remote_embedding
    details = (retrieval.details if retrieval else {}) or {}
    chunks = details.get("chunks")
    pending = details.get("pending_embeddings")
    if provider == "none" or chunks in (None, 0):
        compatible: bool | None = None if provider != "none" else False
    else:
        compatible = pending == 0
    complete = bool(
        compatible and details.get("built_versions") == details.get("corpus_versions")
    )
    if provider == "none":
        state, summary = "disabled", "No embedding provider; retrieval is lexical."
    elif compatible is None:
        state, summary = (
            "unknown",
            f"{provider} embeddings are configured; index coverage is unknown "
            "until the database and chunks are available.",
        )
    elif not compatible:
        state, summary = (
            "degraded",
            f"{pending} chunks lack {provider} embeddings for the configured "
            "space; semantic and hybrid retrieval fall back or report gaps.",
        )
    else:
        state, summary = (
            "ok",
            {
                "mock": "Offline mock embeddings cover the index. They are for "
                "development and are not evidence of semantic relevance.",
                "openai": "OpenAI embeddings cover the index; remote query "
                "embedding needs separate consent.",
            }[provider],
        )
    embedding = component(
        "embedding",
        state,
        summary,
        provider=provider,
        credentials_available=embedding_credentials if provider == "openai" else None,
        openai_configured=embedding_credentials,
        remote_embedding_enabled=remote_embedding,
        remote_permitted=remote_embedding if provider == "openai" else None,
        compatible_index=compatible,
        index_coverage_complete=complete,
        live_verified=False,
    )
    return [generation, embedding]


def overall(components: list[ComponentStatus]) -> str:
    by_name = {c.name: c.status for c in components}
    if by_name["database"] != "ok" or by_name["migrations"] != "ok":
        return "unavailable"
    essential = ("pgvector", "worker", "corpus", "retrieval")
    if any(by_name[name] != "ok" for name in essential):
        return "degraded"
    return "operational"


@router.get("/status")
async def system_status(request: Request) -> SystemStatus:
    """Report each component separately; never secrets or connection details."""
    components = [component("api", "ok", "The API process is serving requests.")]
    components += await probe_database(request)
    components.append(worker_status(request))
    retrieval = next((c for c in components if c.name == "retrieval"), None)
    components += provider_status(request, retrieval)
    settings = request.app.state.settings
    return SystemStatus(
        status=overall(components),
        checked_at=datetime.now(UTC),
        version=request.app.version,
        environment=settings.environment,
        components=components,
    )
