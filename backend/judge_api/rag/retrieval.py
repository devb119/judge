import re
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from judge_api.legislation.models import LegalDocument, LegalProvision, LegalVersion
from judge_api.rag.chunks import NON_OPERATIVE, excerpt, split_text, token_count
from judge_api.rag.context import (
    category,
    citation,
    contexts,
    inside_schedule,
    provision_map,
)
from judge_api.rag.embeddings import EmbeddingError, configured_space, make_provider
from judge_api.rag.indexing import (
    built_chunks,
    current_build,
    missing_embedding,
    same_space,
)
from judge_api.rag.models import ChunkBuild, ChunkEmbedding, ChunkProvision, LegalChunk
from judge_api.rag.schemas import (
    Context,
    CoverageNotice,
    LookupRequest,
    RankedPassage,
    SearchRequest,
    SearchResponse,
    SourceSegment,
)
from judge_api.rag.structure import provision_kind_sql
from judge_api.rag.temporal import VersionSet, select_versions
from judge_api.settings import Settings

ENGLISH = literal_column("'english'::regconfig")
SECTION_REFERENCE = re.compile(r"\b(?:section|s)\.?\s*(\d+[a-z]*)\b", re.I)
CLAUSE_REFERENCE = re.compile(r"\bclause\s+(\d+[a-z]*)\b", re.I)
SCHEDULE_REFERENCE = re.compile(r"\b(?:schedule|sch)\.?\s*(\d+[a-z]*)\b", re.I)
QUERY_WORD = re.compile(r"[^\W_]+", re.UNICODE)
GENERIC = {
    "what",
    "when",
    "where",
    "who",
    "how",
    "is",
    "are",
    "the",
    "a",
    "an",
    "of",
    "and",
    "in",
    "to",
    "under",
    "which",
    "can",
    "does",
    "as",
    "for",
    "by",
    "with",
    "on",
    "about",
}


def rrf(
    lexical: dict[UUID, tuple[int, float]], semantic: dict[UUID, tuple[int, float]]
) -> dict[UUID, float]:
    return {
        key: sum(
            1 / (60 + ranks[key][0]) for ranks in (lexical, semantic) if key in ranks
        )
        for key in lexical.keys() | semantic.keys()
    }


async def exact_rows(
    session: AsyncSession, args: LookupRequest, versions: VersionSet
) -> list[LegalProvision]:
    stmt = select(LegalProvision).where(
        LegalProvision.version_id.in_(versions),
        LegalProvision.status.in_(args.statuses),
    )
    if args.anchor:
        stmt = stmt.where(LegalProvision.source_anchor == args.anchor.removeprefix("#"))
    if args.path:
        stmt = stmt.where(LegalProvision.path == args.path)
    if args.section:
        stmt = stmt.where(
            func.lower(LegalProvision.number) == args.section.lower(),
            provision_kind_sql() == "section",
        )
    if args.clause:
        stmt = stmt.where(
            func.lower(LegalProvision.number) == args.clause.lower(),
            provision_kind_sql() == "clause",
        )
    if args.provision_types:
        stmt = stmt.where(provision_kind_sql().in_(args.provision_types))
    rows = (
        await session.scalars(
            stmt.order_by(LegalProvision.version_id, LegalProvision.position)
        )
    ).all()
    return [
        row
        for row in rows
        if inside_schedule(row.path, args.schedule, args.enclosing_act)
    ]


async def exact_hits(
    session: AsyncSession, rows: list[LegalProvision], versions: VersionSet, limit: int
) -> tuple[list[RankedPassage], dict]:
    selected = rows[:limit]
    provisions = await provision_map(
        session, {(row.version_id, row.path) for row in selected}
    )
    hits = []
    for row in selected:
        descendants = []
        if row.status == "present":
            descendants = list(
                await session.scalars(
                    select(LegalProvision)
                    .where(
                        LegalProvision.version_id == row.version_id,
                        LegalProvision.path.startswith(row.path + "/", autoescape=True),
                        LegalProvision.status == "present",
                    )
                    .order_by(LegalProvision.position)
                    .limit(36)
                )
            )
        candidates = [
            row,
            *(
                member
                for member in descendants[:35]
                if member.text
                and not any(
                    part.startswith(("note:", "example:", "penalty:"))
                    for part in member.path[len(row.path) + 1 :].split("/")
                )
            ),
        ]
        provisions.update(
            await provision_map(
                session, {(member.version_id, member.path) for member in candidates}
            )
        )
        segments = []
        remaining = 280
        truncated = len(descendants) == 36
        for member in candidates:
            text = excerpt(member)
            if not text:
                continue
            if not remaining:
                truncated = True
                break
            part = split_text(text, remaining)[0]
            partial = part != text
            segments.append(
                SourceSegment(
                    text=part,
                    citation=citation(member, versions, provisions),
                    partial=partial,
                )
            )
            remaining -= token_count(part)
            if partial:
                truncated = True
                break
        hits.append(
            RankedPassage(
                passage="\n\n".join(segment.text for segment in segments),
                citation=citation(row, versions, provisions),
                category=category(row),
                source_paths=list(
                    dict.fromkeys(
                        [row.path, *(s.citation.provision_path for s in segments)]
                    )
                ),
                rank=len(hits) + 1,
                strategy="exact",
                segments=segments,
                assembled=len(segments) > 1,
                truncated=truncated,
            )
        )
    return hits, provisions


def exact_ambiguous(rows: list[LegalProvision], versions: VersionSet) -> bool:
    return len({(versions[row.version_id][0].id, row.path) for row in rows}) > 1


async def lookup(session: AsyncSession, args: LookupRequest) -> SearchResponse:
    if args.version_id:
        args = args.model_copy(update={"version_ids": [args.version_id]})
    versions, coverage = await select_versions(session, args, args.act)
    rows = await exact_rows(session, args, versions) if versions else []
    ambiguous = exact_ambiguous(rows, versions)
    if ambiguous:
        coverage.append(
            CoverageNotice(
                code="ambiguous_reference",
                message=(
                    "Ambiguous legal reference. Specify the Act, "
                    "schedule, anchor, or path."
                ),
            )
        )
    if not rows and versions:
        coverage.append(
            CoverageNotice(
                code="reference_unavailable",
                message="No matching provision in the selected version and scope.",
            )
        )
    hits, provisions = await exact_hits(session, rows, versions, args.top_k)
    ctx, more = await contexts(
        session, hits, versions, provisions, 0 if ambiguous else args.context_budget
    )
    return SearchResponse(
        requested_mode="exact",
        actual_mode="exact",
        hits=hits,
        context=ctx,
        ambiguous=ambiguous,
        coverage=coverage,
        warnings=[notice.message for notice in coverage] + more,
    )


def chunk_predicates(args: SearchRequest, versions: VersionSet):
    filters = [current_build(), LegalChunk.version_id.in_(versions)]
    if set(args.statuses) == {"present"}:
        filters.append(LegalChunk.category != NON_OPERATIVE)
    else:
        filters.append(
            select(LegalProvision.path)
            .where(
                LegalProvision.version_id == LegalChunk.version_id,
                LegalProvision.path == LegalChunk.path,
                LegalProvision.status.in_(args.statuses),
            )
            .exists()
        )
    if args.provision_types:
        represented = (
            select(ChunkProvision.chunk_id)
            .join(
                LegalProvision,
                (LegalProvision.version_id == ChunkProvision.version_id)
                & (LegalProvision.path == ChunkProvision.path),
            )
            .where(
                ChunkProvision.chunk_id == LegalChunk.id,
                provision_kind_sql().in_(args.provision_types),
            )
            .exists()
        )
        filters.append(represented)
    return filters


async def selected_builds(session: AsyncSession, versions: VersionSet) -> set[UUID]:
    return set(
        await session.scalars(
            select(ChunkBuild.version_id)
            .join(LegalVersion)
            .where(
                current_build(),
                ChunkBuild.version_id.in_(versions),
            )
        )
    )


async def lexical_candidates(
    session: AsyncSession, query: str, filters: Sequence, limit: int
):
    terms = list(
        dict.fromkeys(
            w for w in QUERY_WORD.findall(query.casefold()) if w not in GENERIC
        )
    )[:36]
    if not terms:
        return []
    words = func.websearch_to_tsquery(ENGLISH, " OR ".join(terms))
    phrase = func.phraseto_tsquery(ENGLISH, " ".join(terms))
    coverage = func.plainto_tsquery(ENGLISH, " ".join(terms))
    score = (
        func.ts_rank_cd(LegalChunk.search_vector, words, 32)
        + 1.2 * func.ts_rank_cd(LegalChunk.search_vector, phrase, 32)
        + 0.3 * func.ts_rank_cd(LegalChunk.search_vector, coverage, 32)
    ).label("score")
    stmt = (
        select(LegalChunk, score)
        .select_from(built_chunks())
        .where(
            *filters,
            LegalChunk.search_vector.bool_op("@@")(words),
        )
        .order_by(score.desc(), LegalChunk.id)
        .limit(limit)
    )
    return (await session.execute(stmt)).all()


async def semantic_candidates(
    session: AsyncSession, args: SearchRequest, settings: Settings, filters: Sequence
):
    space = configured_space(settings, settings.rag_provider)
    if not space:
        raise EmbeddingError("No embedding provider is configured")
    if set(args.statuses) != {"present"}:
        raise EmbeddingError("Non-operative records have a lexical index only")
    if space.provider == "openai" and not args.allow_remote:
        raise EmbeddingError("Remote embedding requires explicit query consent")
    total = await session.scalar(
        select(func.count()).select_from(built_chunks()).where(*filters)
    )
    pending = await session.scalar(
        select(func.count())
        .select_from(built_chunks())
        .where(*filters, missing_embedding(space))
    )
    if not total or pending:
        raise EmbeddingError(
            "The selected corpus has no complete, compatible embedding index"
        )
    provider = make_provider(settings, space)
    batch = await provider.embed([args.query])
    distance = ChunkEmbedding.vector.cosine_distance(batch.vectors[0])
    stmt = (
        select(LegalChunk, (1 - distance).label("score"))
        .select_from(built_chunks())
        .join(
            ChunkEmbedding,
            (ChunkEmbedding.chunk_id == LegalChunk.id)
            & (ChunkEmbedding.content_sha256 == LegalChunk.content_sha256),
        )
        .where(*filters, *same_space(space))
        .order_by(distance, LegalChunk.id)
        .limit(args.candidate_limit)
    )
    return (await session.execute(stmt)).all(), space, batch.input_tokens


async def ranked_hits(
    session: AsyncSession,
    lexical,
    semantic,
    versions: VersionSet,
    limit: int,
    mode: str,
    existing: list[RankedPassage],
):
    ranks_l = {row.id: (i, float(score)) for i, (row, score) in enumerate(lexical, 1)}
    ranks_s = {row.id: (i, float(score)) for i, (row, score) in enumerate(semantic, 1)}
    fusion = rrf(ranks_l, ranks_s) if mode == "hybrid" else {}
    candidates = {row.id: row for row, _ in [*lexical, *semantic]}
    ordered = (
        sorted(fusion, key=lambda key: (-fusion[key], str(key)))
        if fusion
        else list(candidates)
    )
    seen: dict[tuple[UUID, str], list[str]] = {}
    for hit in existing:
        for segment in hit.segments:
            identity = (segment.citation.version_id, segment.citation.provision_path)
            seen.setdefault(identity, []).append(segment.text)
    selected = []
    for key in ordered:
        if len(existing) + len(selected) >= limit:
            break
        row = candidates[key]
        if not row.segments or all(
            any(
                segment["text"] in known
                for known in seen.get((row.version_id, segment["path"]), [])
            )
            for segment in row.segments
        ):
            continue
        selected.append(row)
        for segment in row.segments:
            seen.setdefault((row.version_id, segment["path"]), []).append(
                segment["text"]
            )
    mapping = (
        (
            await session.scalars(
                select(ChunkProvision)
                .where(
                    ChunkProvision.chunk_id.in_([row.id for row in selected]),
                )
                .order_by(ChunkProvision.ordinal)
            )
        ).all()
        if selected
        else []
    )
    provisions = await provision_map(
        session, {(ref.version_id, ref.path) for ref in mapping}
    )
    paths: dict[UUID, list[str]] = {}
    for ref in mapping:
        paths.setdefault(ref.chunk_id, []).append(ref.path)
    hits = existing.copy()
    for chunk in selected:
        lr, ls = ranks_l.get(chunk.id, (None, None))
        sr, ss = ranks_s.get(chunk.id, (None, None))
        hits.append(
            RankedPassage(
                chunk_id=chunk.id,
                passage=chunk.passage,
                hierarchy=chunk.heading,
                citation=citation(
                    provisions[chunk.version_id, chunk.path], versions, provisions
                ),
                source_paths=paths[chunk.id],
                segments=[
                    SourceSegment(
                        text=segment["text"],
                        partial=segment["partial"],
                        citation=citation(
                            provisions[chunk.version_id, segment["path"]],
                            versions,
                            provisions,
                        ),
                    )
                    for segment in chunk.segments
                ],
                assembled=len(chunk.segments) > 1,
                truncated=any(segment["partial"] for segment in chunk.segments),
                category=chunk.category,
                strategy=mode,
                rank=len(hits) + 1,
                lexical_rank=lr,
                lexical_score=ls,
                semantic_rank=sr,
                cosine_similarity=ss,
                rrf_score=fusion.get(chunk.id),
            )
        )
    return hits, provisions


async def named_act(session: AsyncSession, query: str) -> str | None:
    text = query.casefold()
    official_ids = set(re.findall(r"\bact-\d{4}-\d{3,4}\b", text))
    if len(official_ids) == 1:
        return next(iter(official_ids))
    titles = (
        await session.execute(select(LegalDocument.official_id, LegalDocument.title))
    ).all()
    matches = [
        identity
        for identity, title in titles
        if identity in text
        or re.search(
            r"\b"
            + re.escape(
                re.sub(r"(?: Act)? \d{4}$", "", title)
                if "Criminal Code" in title
                else re.sub(r" \d{4}$", "", title)
            ).casefold()
            + r"\b",
            text,
        )
    ]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        explicit = re.search(
            r"\b([A-Z][a-z]+(?: (?:[A-Z][A-Za-z-]+|of|and|the)){0,8} Act \d{4})\b",
            query,
        )
        if explicit:
            return explicit[1]
    return None


def warn(response: SearchResponse, code, message: str) -> None:
    response.coverage.append(CoverageNotice(code=code, message=message))
    response.warnings.append(message)


async def search(
    session: AsyncSession, args: SearchRequest, settings: Settings
) -> SearchResponse:
    act = await named_act(session, args.query)
    versions, coverage = await select_versions(session, args, act)
    response = SearchResponse(
        requested_mode=args.mode,
        actual_mode="lexical",
        coverage=coverage,
        warnings=[notice.message for notice in coverage],
        context=Context(budget=args.context_budget),
    )
    if not versions:
        if args.mode != "lexical":
            response.warnings.append(
                "Semantic unavailable. Lexical fallback has no covered versions."
            )
        return response

    exact, provisions = [], {}
    sections = SECTION_REFERENCE.findall(args.query)
    clauses = CLAUSE_REFERENCE.findall(args.query)
    if len(sections) + len(clauses) == 1 and (
        act or args.act_ids or args.document_ids or args.version_ids
    ):
        schedule = SCHEDULE_REFERENCE.search(args.query)
        enclosing = (
            bool(re.search(r"\benclosing (?:[\w-]+ ){0,6}act\b", args.query, re.I))
            and not schedule
        )
        locator = LookupRequest.model_validate(
            {
                **args.model_dump(include=set(LookupRequest.model_fields)),
                "section": sections[0] if sections else None,
                "clause": clauses[0] if clauses else None,
                "schedule": schedule[1] if schedule else None,
                "enclosing_act": enclosing,
            }
        )
        rows = await exact_rows(session, locator, versions)
        exact, provisions = await exact_hits(session, rows, versions, args.top_k)
        response.ambiguous = exact_ambiguous(rows, versions)
        if response.ambiguous:
            warn(
                response,
                "ambiguous_reference",
                "The exact reference is ambiguous. Choose a schedule, path, or anchor.",
            )
        if exact:
            response.hits = exact
            response.actual_mode = "exact"
            if not response.ambiguous:
                response.context, more = await contexts(
                    session,
                    exact,
                    versions,
                    provisions,
                    args.context_budget,
                    args.query,
                )
                response.warnings.extend(more)
            return response
        # An explicit citation should not quietly return an approximate substitute.
        warn(
            response,
            "reference_unavailable",
            "The exact provision was not found in the selected version and scope.",
        )
        response.actual_mode = "exact"
        return response

    built = await selected_builds(session, versions)
    if len(built) < len(versions):
        warn(
            response,
            "index_unavailable",
            (
                "One or more covered versions do not have "
                "current chunks. Run build-chunks."
            ),
        )
    filters = chunk_predicates(args, versions)
    lexical, semantic = [], []
    if args.mode != "lexical":
        try:
            semantic, space, usage = await semantic_candidates(
                session, args, settings, filters
            )
            response.actual_mode = args.mode
            for key, value in space.fields().items():
                setattr(response, f"embedding_{key}", value)
            response.api_input_tokens = usage
        except EmbeddingError as exc:
            response.warnings.append(f"{exc}. Using lexical retrieval.")
    if response.actual_mode != "semantic":
        lexical = await lexical_candidates(
            session, args.query, filters, args.candidate_limit
        )
    hits, provisions = await ranked_hits(
        session, lexical, semantic, versions, args.top_k, response.actual_mode, exact
    )
    response.hits = hits
    warn(
        response,
        "relevance_unconfirmed",
        "Ranked candidates do not establish topical coverage or applicable authority.",
    )
    response.context, more = await contexts(
        session, hits, versions, provisions, args.context_budget, args.query
    )
    response.warnings.extend(more)
    if not hits:
        response.warnings.append("No matching passages in the available corpus.")
    return response
