import asyncio
import json
import logging
import os
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import BigInteger, cast, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from judge_api.legislation.fetcher import MAX_XML, Original
from judge_api.legislation.models import (
    IngestionRun,
    LegalDocument,
    LegalProvision,
    LegalVersion,
)
from judge_api.legislation.parser import parse_act, validate_provisions
from judge_api.legislation.schemas import ParsedAct, ProvisionContent
from judge_api.legislation.sources import ActSource, IngestionError, source_date

logger = logging.getLogger(__name__)


def digest_provisions(provisions: list[ProvisionContent]) -> str:
    data = [row.model_dump(mode="json") for row in provisions]
    return sha256(
        json.dumps(
            data, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def storage_key(digest: str) -> str:
    return f"{digest[:2]}/{digest}.xml"


def archive_original(storage: Path, content: bytes, digest: str) -> str:
    reference = storage_key(digest)
    destination = storage / reference
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.exists():
        with NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.write(content)
                stream.close()
                os.replace(temporary, destination)
            finally:
                temporary.unlink(missing_ok=True)
    with destination.open("rb") as stream:
        if sha256(stream.read(MAX_XML + 1)).hexdigest() != digest:
            raise IngestionError(
                "Archived original failed SHA-256 validation. Check the archive."
            )
    return reference


def version_key(parsed: ParsedAct, parsed_hash: str) -> str:
    if parsed.official_version_id:
        return f"official:{parsed.official_version_id}"
    if parsed.effective_from:
        return f"from:{parsed.effective_from}"
    return f"content:{parsed_hash}"


async def publish(
    session: AsyncSession,
    storage: Path,
    source: ActSource,
    original: Original,
    parsed: ParsedAct,
) -> tuple[LegalVersion, str]:
    document_id = uuid5(NAMESPACE_URL, source.html_url())
    parsed_hash = digest_provisions(parsed.provisions)
    original_hash = sha256(original.content).hexdigest()
    key = version_key(parsed, parsed_hash)
    # Lock the Act identity before touching either of the document's unique indexes.
    lock_key = int.from_bytes(document_id.bytes[:8], byteorder="big", signed=True)
    await session.execute(
        select(func.pg_advisory_xact_lock(cast(lock_key, BigInteger)))
    )
    await session.execute(
        pg_insert(LegalDocument)
        .values(
            id=document_id,
            official_id=source.official_id,
            title=parsed.title,
            jurisdiction="Queensland",
            document_type="Act",
            official_source=source.html_url(),
        )
        .on_conflict_do_nothing(index_elements=[LegalDocument.id])
    )
    previous = await session.scalar(
        select(LegalVersion).where(
            LegalVersion.document_id == document_id,
            LegalVersion.version_key == key,
        )
    )
    if previous is not None:
        if previous.parsed_sha256 != parsed_hash or any(
            old is not None and new is not None and old != new
            for old, new in (
                (previous.effective_from, parsed.effective_from),
                (previous.effective_to, parsed.effective_to),
            )
        ):
            raise IngestionError(
                "Existing official version metadata conflicts with this rendition. "
                "Review the official source before publishing."
            )
        if original_hash == previous.original_sha256:
            await asyncio.to_thread(
                archive_original, storage, original.content, original_hash
            )
        return previous, "unchanged"

    reference = await asyncio.to_thread(
        archive_original, storage, original.content, original_hash
    )
    version = LegalVersion(
        id=uuid4(),
        document_id=document_id,
        version_key=key,
        official_version_id=parsed.official_version_id,
        effective_from=parsed.effective_from,
        effective_to=parsed.effective_to,
        retrieved_at=original.retrieved_at,
        downloaded_on=original.downloaded_on,
        source_url=original.source_url,
        citation_url=source.html_url(
            parsed.effective_from or source_date(original.source_url, source)
        ),
        original_sha256=original_hash,
        parsed_sha256=parsed_hash,
        storage_ref=reference,
        method=original.method,
        status="validated_with_warnings" if parsed.warnings else "validated",
        warnings=parsed.warnings,
    )
    session.add(version)
    await session.flush()
    rows = [
        {"version_id": version.id, **row.model_dump(mode="json")}
        for row in parsed.provisions
    ]
    for offset in range(0, len(rows), 500):
        await session.execute(insert(LegalProvision), rows[offset : offset + 500])
    return version, "published"


async def ingest(
    sessions: async_sessionmaker[AsyncSession],
    storage: Path,
    source: ActSource,
    retrieve: Callable[[], Awaitable[Original]],
    *,
    requested_url: str | None = None,
) -> dict:
    started = datetime.now(UTC)
    run_id = uuid4()
    async with sessions.begin() as session:
        session.add(
            IngestionRun(
                id=run_id,
                target=source.official_id,
                started_at=started,
                status="running",
                provision_count=0,
                warnings=[],
                errors=[],
            )
        )
    result = {
        "run_id": str(run_id),
        "official_id": source.official_id,
        "title": source.title,
        "source_url": requested_url or source.xml_url(),
        "provision_count": 0,
        "warnings": [],
        "errors": [],
    }
    try:
        original = await retrieve()
        result["source_url"] = original.source_url
        parsed = await asyncio.to_thread(
            parse_act, original.content, source, original.source_url
        )
        counts = dict(sorted(Counter(row.kind for row in parsed.provisions).items()))
        result.update(
            provision_count=len(parsed.provisions),
            counts=counts,
            warnings=parsed.warnings,
            official_version_id=parsed.official_version_id,
            effective_from=parsed.effective_from,
            effective_to=parsed.effective_to,
        )
        async with sessions.begin() as session:
            version, status = await publish(session, storage, source, original, parsed)
            await session.execute(
                update(IngestionRun)
                .where(IngestionRun.id == run_id)
                .values(
                    status=status,
                    completed_at=datetime.now(UTC),
                    version_id=version.id,
                    provision_count=len(parsed.provisions),
                    warnings=parsed.warnings,
                )
            )
        logger.info(
            "%s %s (%s provisions)", status, source.official_id, len(parsed.provisions)
        )
        return {**result, "status": status, "version_id": str(version.id)}
    except (IngestionError, OSError, SQLAlchemyError) as exc:
        detail = (
            "Database persistence failed. Check connectivity and Alembic migrations."
            if isinstance(exc, SQLAlchemyError)
            else str(exc)
        )
        if isinstance(exc, DBAPIError) and (
            code := getattr(exc.orig, "sqlstate", None)
        ):
            detail += f" PostgreSQL SQLSTATE: {code}."
        logger.error("Ingestion failed for %s: %s", source.official_id, detail)
        result.update(status="failed", errors=[detail])
        async with sessions.begin() as session:
            await session.execute(
                update(IngestionRun)
                .where(IngestionRun.id == run_id)
                .values(
                    status="failed",
                    completed_at=datetime.now(UTC),
                    provision_count=result["provision_count"],
                    warnings=result["warnings"],
                    errors=[detail],
                )
            )
        return result


async def get_runs(session: AsyncSession, limit: int = 50) -> list[dict]:
    rows = await session.scalars(
        select(IngestionRun)
        .order_by(IngestionRun.started_at.desc(), IngestionRun.id)
        .limit(limit)
    )
    return [
        {
            column.name: getattr(row, column.name)
            for column in IngestionRun.__table__.columns
        }
        for row in rows
    ]


async def validate_corpus(
    session: AsyncSession, storage: Path, sources: dict[str, ActSource]
) -> dict:
    registry = {source.official_id: source for source in sources.values()}
    versions = (
        await session.execute(
            select(LegalVersion, LegalDocument)
            .join(LegalDocument)
            .order_by(LegalVersion.retrieved_at)
        )
    ).all()
    results = []
    for version, document in versions:
        report = {
            "official_id": document.official_id,
            "version_id": str(version.id),
            "warnings": version.warnings,
        }
        try:
            source = registry.get(document.official_id)
            if (
                source is None
                or document.title != source.title
                or document.official_source != source.html_url()
            ):
                raise IngestionError(
                    "Document does not match the configured source registry"
                )
            if version.storage_ref != storage_key(version.original_sha256):
                raise IngestionError("Invalid original storage reference")
            with (storage / version.storage_ref).open("rb") as stream:
                content = stream.read(MAX_XML + 1)
            if (
                len(content) > MAX_XML
                or sha256(content).hexdigest() != version.original_sha256
            ):
                raise IngestionError("Original XML failed SHA-256 validation")
            parsed = parse_act(content, source, version.source_url)
            rows = await session.scalars(
                select(LegalProvision)
                .where(LegalProvision.version_id == version.id)
                .order_by(LegalProvision.position)
            )
            provisions = [ProvisionContent.model_validate(row) for row in rows]
            validate_provisions(provisions, source)
            actual_hash = digest_provisions(provisions)
            if (
                actual_hash != version.parsed_sha256
                or digest_provisions(parsed.provisions) != actual_hash
            ):
                raise IngestionError(
                    "Stored provisions differ from the validated original XML"
                )
            if (
                parsed.official_version_id,
                parsed.effective_from,
                parsed.effective_to,
            ) != (
                version.official_version_id,
                version.effective_from,
                version.effective_to,
            ):
                raise IngestionError(
                    "Stored version metadata differs from the original XML"
                )
            report.update(status="valid", provision_count=len(provisions), errors=[])
        except (IngestionError, OSError, ValueError) as exc:
            report.update(status="invalid", errors=[str(exc)])
        results.append(report)
    return {
        "versions": results,
        "errors": [] if versions else ["No published versions to validate"],
    }
