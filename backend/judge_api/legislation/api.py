from datetime import date, datetime
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, computed_field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from judge_api.database import get_db_session
from judge_api.legislation.models import LegalDocument, LegalProvision, LegalVersion
from judge_api.legislation.schemas import ProvisionContent
from judge_api.legislation.sources import (
    COPYRIGHT,
    COPYRIGHT_URL,
    LICENCE_URL,
    attribution,
)

router = APIRouter(prefix="/legislation", tags=["Legislation"])
Session = Annotated[AsyncSession, Depends(get_db_session)]
Offset = Annotated[int, Query(ge=0, le=2_147_483_647)]
Limit = Annotated[int, Query(ge=1, le=200)]


class DocumentView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    official_id: str
    title: str
    jurisdiction: str
    document_type: str
    official_source: str


class Provenance(BaseModel):
    downloaded_on: date
    citation_url: str
    copyright: str = COPYRIGHT
    copyright_url: str = COPYRIGHT_URL
    licence_url: str = LICENCE_URL

    @computed_field
    @property
    def attribution(self) -> str:
        return attribution(self.downloaded_on)


class VersionView(Provenance):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    document_id: UUID
    official_version_id: str | None
    effective_from: date | None
    effective_to: date | None
    retrieved_at: datetime
    source_url: str
    original_sha256: str
    method: str
    status: str
    warnings: list[str]


class ProvisionView(ProvisionContent):
    citation_url: str


class Page[T](BaseModel):
    items: list[T]
    next_offset: int | None


class ProvisionPage(Page[ProvisionView]):
    provenance: Provenance


def next_offset(count: int, offset: int, limit: int) -> int | None:
    return offset + limit if count > limit else None


@router.get("")
async def documents(
    session: Session, offset: Offset = 0, limit: Limit = 50
) -> Page[DocumentView]:
    rows = (
        await session.scalars(
            select(LegalDocument)
            .order_by(LegalDocument.official_id)
            .offset(offset)
            .limit(limit + 1)
        )
    ).all()
    return Page(
        items=[DocumentView.model_validate(row) for row in rows[:limit]],
        next_offset=next_offset(len(rows), offset, limit),
    )


@router.get("/{document_id}/versions")
async def versions(
    document_id: UUID, session: Session, offset: Offset = 0, limit: Limit = 50
) -> Page[VersionView]:
    if await session.get(LegalDocument, document_id) is None:
        raise HTTPException(status_code=404, detail="Legislation document not found")
    rows = (
        await session.scalars(
            select(LegalVersion)
            .where(LegalVersion.document_id == document_id)
            .order_by(
                LegalVersion.effective_from.desc().nulls_last(),
                LegalVersion.retrieved_at.desc(),
                LegalVersion.id,
            )
            .offset(offset)
            .limit(limit + 1)
        )
    ).all()
    return Page(
        items=[VersionView.model_validate(row) for row in rows[:limit]],
        next_offset=next_offset(len(rows), offset, limit),
    )


@router.get("/{document_id}/versions/{version_id}/provisions")
async def provisions(
    document_id: UUID,
    version_id: UUID,
    session: Session,
    offset: Offset = 0,
    limit: Limit = 50,
) -> ProvisionPage:
    version = await session.get(LegalVersion, version_id)
    if version is None or version.document_id != document_id:
        raise HTTPException(status_code=404, detail="Legislation version not found")
    rows = (
        await session.scalars(
            select(LegalProvision)
            .where(LegalProvision.version_id == version_id)
            .order_by(LegalProvision.position)
            .offset(offset)
            .limit(limit + 1)
        )
    ).all()
    items = []
    for row in rows[:limit]:
        anchor = f"#{quote(row.source_anchor, safe='')}" if row.source_anchor else ""
        items.append(
            ProvisionView(
                **ProvisionContent.model_validate(row).model_dump(),
                citation_url=version.citation_url + anchor,
            )
        )
    return ProvisionPage(
        items=items,
        next_offset=next_offset(len(rows), offset, limit),
        provenance=Provenance(
            downloaded_on=version.downloaded_on, citation_url=version.citation_url
        ),
    )
