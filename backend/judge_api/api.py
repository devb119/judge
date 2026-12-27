import logging
from asyncio import timeout
from typing import Annotated, Literal

from alembic.runtime.migration import MigrationContext
from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from judge_api.database import get_db_session

API_VERSION = "v1"
JURISDICTION = "Queensland, Australia"
PURPOSE = "Human-centred judicial decision support research"

router = APIRouter(prefix=f"/api/{API_VERSION}", tags=["System"])
logger = logging.getLogger(__name__)


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ReadinessResponse(BaseModel):
    status: Literal["ready", "unavailable"]


class InfoResponse(BaseModel):
    name: str
    version: str
    api_version: str
    jurisdiction: str
    purpose: str


@router.get("/health")
async def health() -> HealthResponse:
    """Report that the API process is serving requests."""
    return HealthResponse()


@router.get(
    "/ready",
    responses={503: {"model": ReadinessResponse, "description": "Database not ready"}},
)
async def readiness(
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ReadinessResponse:
    """Check connectivity, migration heads, and the pgvector extension."""
    try:
        async with timeout(5):
            connection = await session.connection()
            heads = await connection.run_sync(
                lambda sync_connection: MigrationContext.configure(
                    sync_connection
                ).get_current_heads()
            )
            has_vector = await connection.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_extension "
                    "WHERE extname = 'vector')"
                )
            )
        if frozenset(heads) == request.app.state.migration_heads and has_vector:
            return ReadinessResponse(status="ready")
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        logger.warning("Database readiness check failed (%s)", type(exc).__name__)

    response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(status="unavailable")


@router.get("/info")
async def info(request: Request) -> InfoResponse:
    """Return the public service metadata."""
    return InfoResponse(
        name=request.app.title,
        version=request.app.version,
        api_version=API_VERSION,
        jurisdiction=JURISDICTION,
        purpose=PURPOSE,
    )
