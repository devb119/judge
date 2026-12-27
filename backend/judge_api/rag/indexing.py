from dataclasses import asdict
from datetime import UTC, datetime
from hashlib import blake2b
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, cast, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from judge_api.legislation.models import LegalDocument, LegalProvision, LegalVersion
from judge_api.rag.chunks import NON_OPERATIVE, STRATEGY, build_chunks, embedding_text
from judge_api.rag.embeddings import EmbeddingError, Provider, Space, checked_vectors
from judge_api.rag.models import (
    ChunkBuild,
    ChunkEmbedding,
    ChunkProvision,
    IndexRun,
    LegalChunk,
)


def lock_key(value: str) -> int:
    return int.from_bytes(blake2b(value.encode(), digest_size=8).digest(), signed=True)


def built_chunks():
    return LegalChunk.__table__.join(
        ChunkBuild,
        (ChunkBuild.version_id == LegalChunk.version_id)
        & (ChunkBuild.strategy == LegalChunk.strategy),
    ).join(LegalVersion, LegalVersion.id == ChunkBuild.version_id)


def current_build():
    return (ChunkBuild.strategy == STRATEGY) & (
        ChunkBuild.source_sha256 == LegalVersion.parsed_sha256
    )


def same_space(space: Space):
    return tuple(
        getattr(ChunkEmbedding, field) == value
        for field, value in space.fields().items()
    )


def missing_embedding(space: Space):
    return (
        ~select(ChunkEmbedding.chunk_id)
        .where(
            ChunkEmbedding.chunk_id == LegalChunk.id,
            ChunkEmbedding.content_sha256 == LegalChunk.content_sha256,
            *same_space(space),
        )
        .exists()
    )


async def build_index(
    sessions: async_sessionmaker, version_ids: list[UUID], dry_run: bool
) -> dict:
    async with sessions() as session:
        stmt = select(LegalVersion.id).order_by(LegalVersion.id)
        if version_ids:
            stmt = stmt.where(LegalVersion.id.in_(version_ids))
        selected = list(await session.scalars(stmt))
    if set(version_ids) - set(selected):
        raise ValueError("Some requested corpus version IDs do not exist")

    result = {
        "strategy": STRATEGY,
        "versions": len(selected),
        "rebuilt": 0,
        "unchanged": 0,
        "chunks": 0,
        "estimated_input_tokens": 0,
        "dry_run": dry_run,
    }
    for version_id in selected:
        async with sessions.begin() as session:
            if not dry_run:
                await session.execute(
                    select(
                        func.pg_advisory_xact_lock(
                            cast(lock_key(f"build:{version_id}:{STRATEGY}"), BigInteger)
                        )
                    )
                )
            version = await session.get(LegalVersion, version_id)
            document = await session.get(LegalDocument, version.document_id)
            existing = await session.get(ChunkBuild, (version_id, STRATEGY))
            counts = await session.execute(
                select(
                    func.count(), func.coalesce(func.sum(LegalChunk.token_count), 0)
                ).where(
                    LegalChunk.version_id == version_id,
                    LegalChunk.strategy == STRATEGY,
                )
            )
            count, tokens = counts.one()
            if (
                existing
                and existing.source_sha256 == version.parsed_sha256
                and existing.chunk_count == count
            ):
                result["unchanged"] += 1
                result["chunks"] += count
                result["estimated_input_tokens"] += tokens
                continue
            rows = (
                await session.scalars(
                    select(LegalProvision)
                    .where(
                        LegalProvision.version_id == version_id,
                    )
                    .order_by(LegalProvision.position)
                )
            ).all()
            chunks = build_chunks(version_id, document.title, list(rows))
            result["chunks"] += len(chunks)
            result["estimated_input_tokens"] += sum(
                chunk.token_count for chunk in chunks
            )
            if dry_run:
                continue
            result["rebuilt"] += 1
            build = insert(ChunkBuild).values(
                version_id=version_id,
                strategy=STRATEGY,
                source_sha256=version.parsed_sha256,
                chunk_count=len(chunks),
            )
            await session.execute(
                build.on_conflict_do_update(
                    index_elements=[ChunkBuild.version_id, ChunkBuild.strategy],
                    set_={
                        "source_sha256": build.excluded.source_sha256,
                        "chunk_count": build.excluded.chunk_count,
                    },
                )
            )
            await session.execute(
                delete(LegalChunk).where(
                    LegalChunk.version_id == version_id,
                    LegalChunk.strategy == STRATEGY,
                    LegalChunk.id.not_in([chunk.id for chunk in chunks]),
                )
            )
            values, references = [], []
            for chunk in chunks:
                row = asdict(chunk)
                paths = row.pop("paths")
                values.append(
                    {
                        **row,
                        "version_id": version_id,
                        "document_id": document.id,
                        "strategy": STRATEGY,
                        "act_title": document.title,
                    }
                )
                references.extend(
                    {
                        "chunk_id": chunk.id,
                        "version_id": version_id,
                        "path": path,
                        "ordinal": i,
                    }
                    for i, path in enumerate(paths)
                )
            for model, batch in ((LegalChunk, values), (ChunkProvision, references)):
                for offset in range(0, len(batch), 500):
                    await session.execute(
                        insert(model).on_conflict_do_nothing(),
                        batch[offset : offset + 500],
                    )
    return result


def pending_filter(space: Space, version_ids: list[UUID]):
    filters = [
        current_build(),
        LegalChunk.category != NON_OPERATIVE,
        missing_embedding(space),
    ]
    if version_ids:
        filters.append(LegalChunk.version_id.in_(version_ids))
    return filters


async def workload(
    session: AsyncSession, space: Space, version_ids: list[UUID]
) -> dict:
    total, tokens = (
        await session.execute(
            select(func.count(), func.coalesce(func.sum(LegalChunk.token_count), 0))
            .select_from(built_chunks())
            .where(*pending_filter(space, version_ids))
        )
    ).one()
    return {"pending_chunks": total, "estimated_input_tokens": tokens, **space.fields()}


async def embed_index(
    sessions: async_sessionmaker,
    provider: Provider,
    version_ids: list[UUID],
    batch_size: int,
    batch_limit: int | None,
) -> dict:
    space = provider.space
    run_id = uuid4()
    done, batches = 0, 0
    usage = 0 if space.provider == "openai" else None
    status = "failed"
    async with sessions.begin() as session:
        session.add(
            IndexRun(
                id=run_id,
                started_at=datetime.now(UTC),
                status="running",
                embedded_count=0,
                input_tokens=usage,
                strategy=STRATEGY,
                **space.fields(),
            )
        )
    try:
        while batch_limit is None or batches < batch_limit:
            async with sessions.begin() as session:
                key = cast(lock_key(f"embeddings:{space}"), BigInteger)
                if not await session.scalar(
                    select(func.pg_try_advisory_xact_lock(key))
                ):
                    raise EmbeddingError(
                        "Another indexer is using this vector space. Retry later."
                    )
                rows = (
                    await session.scalars(
                        select(LegalChunk)
                        .select_from(built_chunks())
                        .where(*pending_filter(space, version_ids))
                        .order_by(LegalChunk.id)
                        .limit(batch_size)
                        .with_for_update(of=LegalChunk, read=True, key_share=True)
                    )
                ).all()
                if not rows:
                    break
                texts = [
                    embedding_text(row.act_title, row.heading, row.passage)
                    for row in rows
                ]
                batch = await provider.embed(texts)
                vectors = checked_vectors(batch.vectors, len(rows), space)
                values = [
                    {
                        "chunk_id": row.id,
                        "content_sha256": row.content_sha256,
                        "vector": vector,
                        **space.fields(),
                    }
                    for row, vector in zip(rows, vectors, strict=True)
                ]
                statement = insert(ChunkEmbedding)
                await session.execute(
                    statement.on_conflict_do_update(
                        index_elements=list(
                            ChunkEmbedding.__table__.primary_key.columns
                        ),
                        set_={
                            "content_sha256": statement.excluded.content_sha256,
                            "vector": statement.excluded.vector,
                        },
                    ),
                    values,
                )
                done += len(rows)
                batches += 1
                if batch.input_tokens is not None:
                    usage = (usage or 0) + batch.input_tokens
                await session.execute(
                    update(IndexRun)
                    .where(IndexRun.id == run_id)
                    .values(
                        embedded_count=done,
                        input_tokens=usage,
                    )
                )
        async with sessions() as session:
            pending = await workload(session, space, version_ids)
        status = "partial" if pending["pending_chunks"] else "complete"
    finally:
        async with sessions.begin() as session:
            await session.execute(
                update(IndexRun)
                .where(IndexRun.id == run_id)
                .values(
                    status=status,
                    completed_at=datetime.now(UTC),
                )
            )
    return {
        "run_id": str(run_id),
        "status": status,
        "embedded": done,
        "actual_api_input_tokens": usage,
        **pending,
    }


async def index_status(session: AsyncSession, space: Space | None) -> dict:
    docs, versions, chunks, embeddable = (
        await session.execute(
            select(
                func.count(func.distinct(LegalChunk.document_id)),
                func.count(func.distinct(LegalChunk.version_id)),
                func.count(),
                func.count().filter(LegalChunk.category != NON_OPERATIVE),
            )
            .select_from(built_chunks())
            .where(current_build())
        )
    ).one()
    builds = (
        await session.execute(
            select(func.count())
            .select_from(ChunkBuild)
            .join(LegalVersion)
            .where(current_build())
        )
    ).scalar_one()
    space_columns = (
        ChunkEmbedding.provider,
        ChunkEmbedding.model,
        ChunkEmbedding.dimension,
        ChunkEmbedding.configuration,
    )
    counts = (
        (
            await session.execute(
                select(*space_columns, func.count().label("count"))
                .select_from(built_chunks())
                .join(
                    ChunkEmbedding,
                    (ChunkEmbedding.chunk_id == LegalChunk.id)
                    & (ChunkEmbedding.content_sha256 == LegalChunk.content_sha256),
                )
                .where(current_build())
                .group_by(*space_columns)
                .order_by(*space_columns)
            )
        )
        .mappings()
        .all()
    )
    return {
        "strategy": STRATEGY,
        "documents": docs,
        "indexed_versions": versions,
        "built_versions": builds,
        "chunks": chunks,
        "embeddable_chunks": embeddable,
        "corpus_versions": await session.scalar(
            select(func.count()).select_from(LegalVersion)
        ),
        "embedding_spaces": [dict(row) for row in counts],
        "configured": await workload(session, space, []) if space else None,
    }
