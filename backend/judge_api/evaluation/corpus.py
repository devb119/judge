"""Deterministic corpus snapshots and fingerprints.

An experiment records the exact corpus it ran against: documents, versions
with raw and parsed hashes, chunk builds and embedding coverage. The
fingerprint covers everything that can change retrieval results. If it
changes during an experiment, later observations are not comparable.
"""

import hashlib
from datetime import date
from typing import Literal

from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from judge_api.agents.handoff import canonical
from judge_api.agents.schemas import Contract
from judge_api.legislation.models import LegalDocument, LegalProvision, LegalVersion
from judge_api.rag.chunks import STRATEGY
from judge_api.rag.models import ChunkBuild, ChunkEmbedding, LegalChunk
from judge_api.rag.temporal import covers

CORPUS_SNAPSHOT_VERSION = "corpus-snapshot-1"


class VersionRecord(Contract):
    version_id: str
    official_id: str
    title: str
    official_version_id: str | None
    effective_from: date | None
    effective_to: date | None
    source_url: str
    original_sha256: str
    parsed_sha256: str
    status: str
    chunk_strategy: str | None = None
    chunk_source_sha256: str | None = None
    chunk_count: int | None = None


class EmbeddingSpace(Contract):
    provider: str
    model: str
    dimension: int
    configuration: str
    embedded_chunks: int
    total_chunks: int
    coverage: float = Field(ge=0, le=1)
    complete: bool


class CorpusSnapshot(Contract):
    snapshot_version: Literal["corpus-snapshot-1"] = CORPUS_SNAPSHOT_VERSION
    chunk_strategy: str
    versions: list[VersionRecord]
    embedding_spaces: list[EmbeddingSpace]
    fingerprint: str
    note: str = (
        "Coverage is limited to the listed Acts and versions. No case law, "
        "precedent or comprehensive Queensland legislation is included."
    )


def fingerprint_of(chunk_strategy: str, versions: list[VersionRecord], spaces) -> str:
    """SHA-256 over the canonical, sorted snapshot contents."""
    payload = {
        "snapshot_version": CORPUS_SNAPSHOT_VERSION,
        "chunk_strategy": chunk_strategy,
        "versions": sorted(
            (v.model_dump(mode="json") for v in versions),
            key=lambda row: row["version_id"],
        ),
        "embedding_spaces": sorted(
            (s.model_dump(mode="json") for s in spaces),
            key=lambda row: (
                row["provider"],
                row["model"],
                row["dimension"],
                row["configuration"],
            ),
        ),
    }
    return hashlib.sha256(canonical(payload)).hexdigest()


async def corpus_snapshot(session: AsyncSession) -> CorpusSnapshot:
    rows = (
        await session.execute(
            select(LegalVersion, LegalDocument)
            .join(LegalDocument, LegalDocument.id == LegalVersion.document_id)
            .order_by(LegalDocument.official_id, LegalVersion.effective_from)
        )
    ).all()
    builds = {
        b.version_id: b
        for b in (
            await session.scalars(
                select(ChunkBuild).where(ChunkBuild.strategy == STRATEGY)
            )
        ).all()
    }
    versions = []
    for version, document in rows:
        build = builds.get(version.id)
        versions.append(
            VersionRecord(
                version_id=str(version.id),
                official_id=document.official_id,
                title=document.title,
                official_version_id=version.official_version_id,
                effective_from=version.effective_from,
                effective_to=version.effective_to,
                source_url=version.source_url,
                original_sha256=version.original_sha256,
                parsed_sha256=version.parsed_sha256,
                status=version.status,
                chunk_strategy=STRATEGY if build else None,
                chunk_source_sha256=build.source_sha256 if build else None,
                chunk_count=build.chunk_count if build else None,
            )
        )
    total = (
        await session.scalar(
            select(func.count())
            .select_from(LegalChunk)
            .where(LegalChunk.strategy == STRATEGY)
        )
        or 0
    )
    space_rows = (
        await session.execute(
            select(
                ChunkEmbedding.provider,
                ChunkEmbedding.model,
                ChunkEmbedding.dimension,
                ChunkEmbedding.configuration,
                func.count(),
            )
            .join(LegalChunk, LegalChunk.id == ChunkEmbedding.chunk_id)
            .where(LegalChunk.strategy == STRATEGY)
            .group_by(
                ChunkEmbedding.provider,
                ChunkEmbedding.model,
                ChunkEmbedding.dimension,
                ChunkEmbedding.configuration,
            )
        )
    ).all()
    spaces = [
        EmbeddingSpace(
            provider=provider,
            model=model,
            dimension=dimension,
            configuration=configuration,
            embedded_chunks=count,
            total_chunks=total,
            coverage=round(count / total, 6) if total else 0.0,
            complete=bool(total) and count >= total,
        )
        for provider, model, dimension, configuration, count in space_rows
    ]
    return CorpusSnapshot(
        chunk_strategy=STRATEGY,
        versions=versions,
        embedding_spaces=spaces,
        fingerprint=fingerprint_of(STRATEGY, versions, spaces),
    )


async def authority_resolver(session: AsyncSession):
    """Build a dataset resolver: does a path exist, and in which version
    applicable on a date? Loads only section-level identity, not text."""
    rows = (
        await session.execute(
            select(LegalDocument.official_id, LegalProvision.path, LegalVersion)
            .join(LegalVersion, LegalVersion.id == LegalProvision.version_id)
            .join(LegalDocument, LegalDocument.id == LegalVersion.document_id)
            .where(LegalProvision.kind == "section")
        )
    ).all()
    index: dict[tuple[str, str], list] = {}
    for official_id, path, version in rows:
        index.setdefault((official_id, path), []).append(version)

    def resolve(official_id: str, path: str, day: date):
        versions = index.get((official_id, path), [])
        if not versions:
            return False, None
        applicable = [v for v in versions if covers(v, day)]
        return True, applicable[0].effective_from if applicable else None

    return resolve
