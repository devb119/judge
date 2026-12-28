"""REST endpoints for persistent cases, immutable revisions and evidence."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import ValidationError

from judge_api.cases.revisions import RevisionRejected, remove_evidence, upsert_evidence
from judge_api.cases.schemas import (
    CaseClassification,
    CaseCreate,
    CaseDeletion,
    CaseDetail,
    CaseFilters,
    CasePage,
    CaseStatus,
    CaseUpdate,
    EvidenceRecord,
    EvidenceRemoval,
    EvidenceUpsert,
    RevisionCreate,
    RevisionDetail,
    RevisionResult,
    RevisionSummary,
)
from judge_api.http import (
    AccessDenied,
    StoreDep,
    page_limit,
    require_access,
    settings_of,
)

router = APIRouter(
    prefix="/cases", tags=["Cases"], dependencies=[Depends(require_access)]
)
EvidencePath = Annotated[str, Path(pattern=r"^E-[A-Za-z0-9_-]{1,40}$")]


@router.post("", status_code=201)
async def create_case(data: CaseCreate, store: StoreDep) -> CaseDetail:
    """Create a case, optionally with its first revision from a JSON dossier."""
    return await store.create_case(data)


@router.get("")
async def list_cases(
    request: Request,
    store: StoreDep,
    status: CaseStatus | None = None,
    classification: CaseClassification | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> CasePage:
    """List case summaries, newest first. Transcripts are never loaded here."""
    filters = CaseFilters(
        status=status,
        classification=classification,
        created_from=created_from,
        created_to=created_to,
        query=q,
    )
    return await store.list_cases(filters, page_limit(request, limit), offset)


@router.get("/{case_id}")
async def get_case(case_id: UUID, store: StoreDep) -> CaseDetail:
    return await store.get_case(case_id)


@router.patch("/{case_id}")
async def update_case(case_id: UUID, data: CaseUpdate, store: StoreDep) -> CaseDetail:
    """Update metadata. ``version`` must match (optimistic concurrency)."""
    return await store.update_case(case_id, data)


@router.post("/{case_id}/archive")
async def archive_case(case_id: UUID, store: StoreDep) -> CaseDetail:
    return await store.set_archived(case_id, True)


@router.post("/{case_id}/restore")
async def restore_case(case_id: UUID, store: StoreDep) -> CaseDetail:
    return await store.set_archived(case_id, False)


@router.delete("/{case_id}")
async def delete_case(
    case_id: UUID,
    request: Request,
    store: StoreDep,
    delete_runs: bool = False,
) -> CaseDeletion:
    """Delete an archived fictional development case.

    Disabled unless the server enables deletion. A case with runs is deleted
    only with ``delete_runs=true``, which deletes their research results.
    """
    if not settings_of(request).cases_allow_deletion:
        raise AccessDenied(
            403, "deletion_disabled", "Case deletion is disabled. Archive the case."
        )
    return await store.delete_case(case_id, delete_runs)


# Revisions


def revision_response(result: RevisionResult, response: Response) -> RevisionResult:
    response.status_code = 201 if result.created else 200
    response.headers["Location"] = (
        f"/api/v1/cases/{result.revision.case_id}/revisions/{result.revision.id}"
    )
    return result


@router.post(
    "/{case_id}/revisions",
    responses={201: {"model": RevisionResult, "description": "Revision created"}},
)
async def create_revision(
    case_id: UUID, data: RevisionCreate, response: Response, store: StoreDep
) -> RevisionResult:
    """Import a complete validated dossier as a new immutable revision.

    Returns 201 for a new revision. Re-submitting content identical to the
    current revision returns it unchanged with 200 and ``created: false``.
    """
    return revision_response(
        await store.create_revision(case_id, data, "import"), response
    )


@router.get("/{case_id}/revisions")
async def list_revisions(case_id: UUID, store: StoreDep) -> list[RevisionSummary]:
    return await store.list_revisions(case_id)


@router.get("/{case_id}/revisions/{revision_id}")
async def get_revision(
    case_id: UUID, revision_id: UUID, store: StoreDep
) -> RevisionDetail:
    return await store.get_revision(case_id, revision_id)


@router.get("/{case_id}/revisions/{revision_id}/evidence")
async def list_evidence(
    case_id: UUID, revision_id: UUID, store: StoreDep
) -> list[EvidenceRecord]:
    return await store.list_evidence(case_id, revision_id)


@router.get("/{case_id}/revisions/{revision_id}/evidence/{evidence_id}")
async def get_evidence(
    case_id: UUID, revision_id: UUID, evidence_id: EvidencePath, store: StoreDep
) -> EvidenceRecord:
    return await store.get_evidence(case_id, revision_id, evidence_id)


# Evidence mutations: each one creates a new immutable revision.


async def evidence_revision(
    store, case_id: UUID, base_revision_id: UUID, change, metadata, summary: str
) -> RevisionResult:
    base = await store.get_revision(case_id, base_revision_id)
    try:
        dossier = change(base.dossier)
        request = RevisionCreate(
            dossier=dossier,
            base_revision_id=base_revision_id,
            evidence_metadata=metadata,
            summary=summary,
        )
    except ValidationError as exc:
        raise RevisionRejected(
            "The change would make the dossier invalid: "
            + "; ".join(error["msg"] for error in exc.errors())
        ) from exc
    return await store.create_revision(case_id, request, "evidence-edit")


@router.post(
    "/{case_id}/evidence",
    responses={201: {"model": RevisionResult, "description": "Revision created"}},
)
async def add_evidence(
    case_id: UUID, data: EvidenceUpsert, response: Response, store: StoreDep
) -> RevisionResult:
    """Add one evidence item through a new revision."""
    result = await evidence_revision(
        store,
        case_id,
        data.base_revision_id,
        lambda dossier: upsert_evidence(dossier, data.item, replace=False),
        {data.item.id: data.metadata} if data.metadata else {},
        data.summary,
    )
    return revision_response(result, response)


@router.put("/{case_id}/evidence/{evidence_id}")
async def replace_evidence(
    case_id: UUID,
    evidence_id: EvidencePath,
    data: EvidenceUpsert,
    response: Response,
    store: StoreDep,
) -> RevisionResult:
    """Replace one evidence item through a new revision. Its identity is kept
    and the content change is recorded."""
    if data.item.id != evidence_id:
        raise HTTPException(422, "The evidence ID in the path and body differ.")
    result = await evidence_revision(
        store,
        case_id,
        data.base_revision_id,
        lambda dossier: upsert_evidence(dossier, data.item, replace=True),
        {data.item.id: data.metadata} if data.metadata else {},
        data.summary,
    )
    return revision_response(result, response)


@router.post("/{case_id}/evidence/{evidence_id}/remove")
async def remove_evidence_item(
    case_id: UUID,
    evidence_id: EvidencePath,
    data: EvidenceRemoval,
    response: Response,
    store: StoreDep,
) -> RevisionResult:
    """Remove one evidence item from a new revision. Earlier revisions keep it."""
    result = await evidence_revision(
        store,
        case_id,
        data.base_revision_id,
        lambda dossier: remove_evidence(dossier, evidence_id),
        {},
        data.summary,
    )
    return revision_response(result, response)
