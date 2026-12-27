import re
from urllib.parse import quote, unquote
from uuid import UUID

from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from judge_api.legislation.models import LegalProvision
from judge_api.legislation.sources import COPYRIGHT, LICENCE_URL, attribution
from judge_api.rag.chunks import SUPPLEMENTAL, excerpt, split_text, token_count
from judge_api.rag.schemas import (
    Citation,
    Context,
    ContextExcerpt,
    RankedPassage,
    SourceSegment,
)
from judge_api.rag.structure import provision_kind
from judge_api.rag.temporal import VersionSet, selection_date


def section_path(path: str) -> str | None:
    pieces = path.split("/")
    for index in range(len(pieces) - 1, -1, -1):
        if pieces[index].startswith(("section:", "clause:")):
            return "/".join(pieces[: index + 1])
    return None


async def provision_map(
    session: AsyncSession, keys: set[tuple[UUID, str]]
) -> dict[tuple[UUID, str], LegalProvision]:
    keys.update(
        (version, parent)
        for version, path in list(keys)
        if (parent := section_path(path))
    )
    if not keys:
        return {}
    rows = await session.scalars(
        select(LegalProvision).where(
            tuple_(LegalProvision.version_id, LegalProvision.path).in_(sorted(keys)),
        )
    )
    return {(row.version_id, row.path): row for row in rows}


def category(row: LegalProvision) -> str:
    if row.status != "present":
        return "non-operative"
    return row.kind if row.kind in SUPPLEMENTAL else "operative"


def citation(row: LegalProvision, versions: VersionSet, provisions: dict) -> Citation:
    doc, ver = versions[row.version_id]
    section = provisions.get((row.version_id, section_path(row.path)))
    anchor = f"#{quote(row.source_anchor, safe='')}" if row.source_anchor else ""
    warnings = list(ver.warnings)
    kind = provision_kind(row, doc.official_id)
    if kind != row.kind:
        warnings.append(
            "The official reprint groups this source row under punishment clauses."
        )
    if section is not None and provision_kind(section, doc.official_id) != "section":
        section = None
    if not anchor:
        warnings.append(
            "No source anchor for this provision. Citation points to the whole reprint."
        )
    return Citation(
        document_id=doc.id,
        act_title=doc.title,
        official_id=doc.official_id,
        jurisdiction=doc.jurisdiction,
        version_id=ver.id,
        official_version_id=ver.official_version_id,
        provision_path=row.path,
        provision_type=kind,
        provision_number=row.number,
        provision_status=row.status,
        section_number=section.number if section else None,
        section_heading=section.heading if section else None,
        heading=row.heading,
        source_anchor=row.source_anchor,
        citation_url=ver.citation_url + anchor,
        source_url=ver.source_url,
        effective_from=ver.effective_from,
        effective_to=ver.effective_to,
        source_selection_date=selection_date(ver.source_url),
        downloaded_on=ver.downloaded_on,
        retrieved_at=ver.retrieved_at,
        attribution=attribution(ver.downloaded_on),
        licence_url=LICENCE_URL,
        copyright=COPYRIGHT,
        warnings=warnings,
    )


def phrases(text: str) -> set[str]:
    words = re.findall(r"[\w'-]+", text.casefold())[:95]
    return {
        " ".join(words[i : i + length])
        for length in range(1, 5)
        for i in range(len(words) - length + 1)
    }


async def contexts(
    session: AsyncSession,
    hits: list[RankedPassage],
    versions: VersionSet,
    provisions: dict,
    budget: int,
    query: str = "",
) -> tuple[Context, list[str]]:
    context = Context(budget=budget)
    if not hits or not budget:
        return context, []

    supplied: dict[tuple[UUID, str], list[str]] = {}

    def add(
        segments: list[SourceSegment],
        source: Citation,
        relationship,
        kind: str,
        cap: int,
        already_partial: bool = False,
    ) -> list[SourceSegment]:
        remaining = min(context.budget - context.estimated_tokens, cap)
        included = []
        for segment in segments:
            if remaining <= 0:
                break
            key = (segment.citation.version_id, segment.citation.provision_path)
            previous = supplied.setdefault(key, [])
            if any(segment.text in known for known in previous):
                continue
            parts = split_text(segment.text, remaining)
            if not parts:
                continue
            part = parts[0]
            previous.append(part)
            included.append(
                segment.model_copy(
                    update={
                        "text": part,
                        "partial": part != segment.text or segment.partial,
                    }
                )
            )
            size = token_count(part)
            context.estimated_tokens += size
            remaining -= size
        if included:
            context.excerpts.append(
                ContextExcerpt(
                    passage="\n\n".join(part.text for part in included),
                    citation=source,
                    relationship=relationship,
                    category=kind,
                    assembled=len(included) > 1,
                    truncated=already_partial
                    or len(included) < len(segments)
                    or any(part.partial for part in included),
                    segments=included,
                )
            )
        return included

    share = max(1, (budget * 2 // 3) // min(len(hits), 5))
    visible = []
    for hit in hits[:5]:
        visible.append(
            add(hit.segments, hit.citation, "match", hit.category, share, hit.truncated)
        )
    seen = {
        (segment.citation.version_id, segment.citation.provision_path)
        for group in visible
        for segment in group
    }

    related: list[tuple[LegalProvision, str]] = []
    unresolved = 0
    for hit, visible_segments in zip(hits[:3], visible[:3], strict=True):
        ver = hit.citation.version_id
        source_rows = [
            provisions[(ver, segment.citation.provision_path)]
            for segment in visible_segments[:30]
            if (ver, segment.citation.provision_path) in provisions
        ]
        anchors = list(
            dict.fromkeys(
                ref["target_anchor"] for row in source_rows for ref in row.references
            )
        )[:12]
        if anchors:
            matches = (
                await session.scalars(
                    select(LegalProvision)
                    .where(
                        LegalProvision.version_id == ver,
                        LegalProvision.source_anchor.in_(anchors),
                        LegalProvision.status == "present",
                    )
                    .order_by(LegalProvision.position)
                )
            ).all()
            unresolved += len(set(anchors) - {row.source_anchor for row in matches})
            related.extend((row, "cross-reference") for row in matches[:4])

        terms = phrases(
            " ".join([query, *(segment.text for segment in visible_segments)])
        )
        if terms:
            definitions = (
                await session.scalars(
                    select(LegalProvision)
                    .where(
                        LegalProvision.version_id == ver,
                        LegalProvision.status == "present",
                        LegalProvision.kind == "definition",
                        func.lower(LegalProvision.heading).in_(sorted(terms)),
                    )
                    .order_by(
                        func.length(LegalProvision.heading).desc(),
                        LegalProvision.position,
                    )
                    .limit(5)
                )
            ).all()
            parent = section_path(hit.citation.provision_path)
            dictionary_paths = set(
                await session.scalars(
                    select(LegalProvision.path).where(
                        LegalProvision.version_id == ver,
                        LegalProvision.status == "present",
                        LegalProvision.kind == "schedule",
                        func.lower(LegalProvision.heading) == "dictionary",
                    )
                )
            )
            # Keep terms scoped to the same section or an explicit Act dictionary.
            related.extend(
                (row, "definition")
                for row in definitions
                if (parent is not None and section_path(row.path) == parent)
                or row.parent_path in dictionary_paths
            )

        for row in source_rows:
            if row.kind != "subsection" or not row.parent_path:
                continue
            neighbour = await session.scalar(
                select(LegalProvision)
                .where(
                    LegalProvision.version_id == ver,
                    LegalProvision.parent_path == row.parent_path,
                    LegalProvision.position > row.position,
                    LegalProvision.status == "present",
                    LegalProvision.kind == "subsection",
                )
                .order_by(LegalProvision.position)
                .limit(1)
            )
            if neighbour is not None:
                related.append((neighbour, "neighbour"))
            break

    provisions.update(
        await provision_map(session, {(row.version_id, row.path) for row, _ in related})
    )
    for row, relationship in related:
        key = (row.version_id, row.path)
        if key not in seen:
            seen.add(key)
            source = citation(row, versions, provisions)
            add(
                [SourceSegment(text=excerpt(row), citation=source)],
                source,
                relationship,
                category(row),
                130,
            )
    warnings = (
        [
            f"{unresolved} link targets could not be resolved to present provisions "
            "in the same version."
        ]
        if unresolved
        else []
    )
    return context, warnings


def inside_schedule(path: str, schedule: str | None, enclosing: bool) -> bool:
    schedules = [
        unquote(piece.split(":", 1)[1])
        for piece in path.split("/")
        if piece.startswith("schedule:")
    ]
    if enclosing:
        return not schedules
    return schedule is None or schedule.casefold() in {
        item.casefold() for item in schedules
    }
