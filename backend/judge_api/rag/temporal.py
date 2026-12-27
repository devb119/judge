import re
from collections import defaultdict
from datetime import date
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from judge_api.legislation.models import LegalDocument, LegalVersion
from judge_api.rag.schemas import Filters

VersionSet = dict[UUID, tuple[LegalDocument, LegalVersion]]


def selection_date(url: str) -> date | None:
    path = urlsplit(url).path
    match = re.fullmatch(
        r"/view/whole/xml/inforce/(\d{4}-\d{2}-\d{2})/act-[\d-]+", path
    )
    if match:
        try:
            return date.fromisoformat(match[1])
        except ValueError:
            return None
    return None


def covers(version: LegalVersion, day: date) -> bool:
    start, end = version.effective_from, version.effective_to
    if (start and day < start) or (end and day > end):
        return False
    return bool(
        (start and end) or start == day or selection_date(version.source_url) == day
    )


def choose_versions(
    rows: list[tuple[LegalDocument, LegalVersion]], filters: Filters
) -> tuple[VersionSet, list[str]]:
    grouped = defaultdict(list)
    for document, version in rows:
        grouped[document.id].append((document, version))
    selected: VersionSet = {}
    warnings = []
    for pairs in grouped.values():
        doc = pairs[0][0]
        eligible = [
            (doc, version)
            for _, version in pairs
            if not filters.as_of_date or covers(version, filters.as_of_date)
        ]
        if not eligible:
            warnings.append(
                f"{doc.official_id}: no verified coverage for {filters.as_of_date}."
            )
            continue
        if not filters.compare_versions and len(eligible) > 1:
            if not filters.as_of_date and not filters.version_ids:
                latest = max(
                    version.effective_from or date.min for _, version in eligible
                )
                eligible = [
                    (doc, v)
                    for _, v in eligible
                    if (v.effective_from or date.min) == latest
                ]
            if len(eligible) > 1:
                warnings.append(
                    f"{doc.official_id}: multiple applicable versions. "
                    "Select one or request comparison."
                )
                continue
        selected.update({version.id: (doc, version) for _, version in eligible})
    if (
        selected
        and not filters.as_of_date
        and not filters.version_ids
        and not filters.compare_versions
    ):
        warnings.append(
            "Results use the latest ingested version per Act. "
            "Legal currency is unverified without a date."
        )
    return selected, warnings


async def select_versions(
    session: AsyncSession, filters: Filters, act: str | None = None
) -> tuple[VersionSet, list[str]]:
    stmt = (
        select(LegalDocument, LegalVersion)
        .join(LegalVersion)
        .where(
            func.lower(LegalDocument.jurisdiction) == filters.jurisdiction.lower(),
        )
        .order_by(LegalDocument.official_id, LegalVersion.id)
    )
    if filters.act_ids:
        stmt = stmt.where(
            LegalDocument.official_id.in_([key.lower() for key in filters.act_ids])
        )
    if filters.document_ids:
        stmt = stmt.where(LegalDocument.id.in_(filters.document_ids))
    if filters.version_ids:
        stmt = stmt.where(LegalVersion.id.in_(filters.version_ids))
    if act:
        stmt = stmt.where(
            (func.lower(LegalDocument.title) == act.lower())
            | (LegalDocument.official_id == act.lower())
        )
    rows = [(doc, ver) for doc, ver in (await session.execute(stmt)).all()]
    selected, warnings = choose_versions(rows, filters)
    missing_acts = {key.lower() for key in filters.act_ids} - {
        doc.official_id for doc, _ in rows
    }
    missing_docs = set(filters.document_ids) - {doc.id for doc, _ in rows}
    missing_versions = set(filters.version_ids) - {ver.id for _, ver in rows}
    warnings.extend(
        f"{key}: unavailable in the selected corpus." for key in sorted(missing_acts)
    )
    if missing_docs or missing_versions or not rows and not missing_acts:
        warnings.append(
            "Requested documents, versions, or jurisdiction lack corpus coverage."
        )
    return selected, warnings
