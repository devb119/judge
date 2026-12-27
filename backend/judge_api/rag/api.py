from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from judge_api.database import get_db_session
from judge_api.rag.embeddings import configured_space
from judge_api.rag.hierarchy import hierarchy
from judge_api.rag.indexing import index_status
from judge_api.rag.retrieval import lookup, search
from judge_api.rag.schemas import (
    HierarchyPage,
    HierarchyRequest,
    LookupRequest,
    RetrievalStatus,
    SearchRequest,
    SearchResponse,
)

router = APIRouter(prefix="/retrieval", tags=["Legal retrieval"])
Session = Annotated[AsyncSession, Depends(get_db_session)]


@router.post("/search")
async def search_route(
    args: SearchRequest, request: Request, session: Session
) -> SearchResponse:
    try:
        return await search(session, args, request.app.state.settings)
    except (SQLAlchemyError, OSError) as exc:
        raise HTTPException(503, "Retrieval database unavailable") from exc


@router.post("/lookup")
async def lookup_route(args: LookupRequest, session: Session) -> SearchResponse:
    try:
        return await lookup(session, args)
    except (SQLAlchemyError, OSError) as exc:
        raise HTTPException(503, "Retrieval database unavailable") from exc


@router.get("/status")
async def status_route(request: Request, session: Session) -> RetrievalStatus:
    settings = request.app.state.settings
    try:
        return RetrievalStatus.model_validate(
            await index_status(
                session, configured_space(settings, settings.rag_provider)
            )
        )
    except (SQLAlchemyError, OSError) as exc:
        raise HTTPException(503, "Retrieval database unavailable") from exc


@router.post("/hierarchy")
async def hierarchy_route(args: HierarchyRequest, session: Session) -> HierarchyPage:
    try:
        page = await hierarchy(session, args)
    except (SQLAlchemyError, OSError) as exc:
        raise HTTPException(503, "Retrieval database unavailable") from exc
    if page is None:
        raise HTTPException(404, "Versioned provision unavailable")
    return page
