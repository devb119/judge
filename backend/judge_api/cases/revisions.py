"""Pure revision preparation shared by every case store.

Fingerprints, evidence hashes, comparison metadata and identity rules are
computed here, server-side, from the validated dossier. Caller-supplied
fingerprints are never accepted.
"""

import hashlib
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from judge_api.agents.handoff import canonical, dossier_fingerprint
from judge_api.agents.schemas import Dossier, EvidenceItem
from judge_api.cases.schemas import (
    DOSSIER_SCHEMA_VERSION,
    EvidenceMetadata,
    RevisionChanges,
    RevisionCreate,
)

COMPARED_FIELDS = (
    "case_id",
    "public_research",
    "benchmark_authorised",
    "as_of_date",
    "charges",
    "disputed_claims",
    "legal_questions",
)


class RevisionRejected(ValueError):
    """The dossier is valid but not acceptable for this case."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def evidence_hash(item: EvidenceItem) -> str:
    """Hash of the supplied evidence content, independent of its position."""
    return sha256(canonical(item.model_dump(mode="json", exclude={"id"})))


def revision_digest(fingerprint: str, metadata: dict[str, EvidenceMetadata]) -> str:
    rows = {key: metadata[key].model_dump(mode="json") for key in sorted(metadata)}
    return sha256(canonical({"fingerprint": fingerprint, "evidence_metadata": rows}))


@dataclass(frozen=True)
class EvidenceState:
    content_sha256: str
    first_revision_number: int
    content_revision_number: int


@dataclass(frozen=True)
class ParentRevision:
    id: UUID
    number: int
    dossier: Dossier
    revision_digest: str
    evidence: dict[str, EvidenceState]
    evidence_metadata: dict[str, EvidenceMetadata]


@dataclass
class PreparedRevision:
    id: UUID
    number: int
    parent_revision_id: UUID | None
    dossier: Dossier
    fingerprint: str
    digest: str
    metadata: dict[str, EvidenceMetadata]
    changes: RevisionChanges
    summary: str
    source: str
    evidence_rows: list[dict] = field(default_factory=list)

    @property
    def schema_version(self) -> str:
        return DOSSIER_SCHEMA_VERSION

    def columns(self, case_id: UUID) -> dict:
        dossier = self.dossier
        return {
            "id": self.id,
            "case_id": case_id,
            "number": self.number,
            "parent_revision_id": self.parent_revision_id,
            "schema_version": self.schema_version,
            "dossier": dossier.model_dump(mode="json"),
            "dossier_fingerprint": self.fingerprint,
            "revision_digest": self.digest,
            "dossier_case_ref": dossier.case_id,
            "kind": dossier.kind,
            "public_research": dossier.public_research,
            "benchmark_authorised": dossier.benchmark_authorised,
            "as_of_date": dossier.as_of_date,
            "evidence_count": len(dossier.evidence),
            "charge_count": len(dossier.charges),
            "dispute_count": len(dossier.disputed_claims),
            "question_count": len(dossier.legal_questions),
            "evidence_metadata": {
                key: value.model_dump(mode="json")
                for key, value in sorted(self.metadata.items())
            },
            "changes": self.changes.model_dump(mode="json"),
            "summary": self.summary,
            "source": self.source,
        }


def check_case_compatibility(
    classification: str, research_use: str, dossier: Dossier
) -> None:
    if dossier.kind != classification:
        raise RevisionRejected(
            f"The dossier kind {dossier.kind!r} does not match the case "
            f"classification {classification!r}."
        )
    if dossier.public_research and research_use != "public-research":
        raise RevisionRejected(
            "A public-research dossier needs a case with research use "
            "'public-research'."
        )
    if dossier.benchmark_authorised and research_use != "authorised-benchmark":
        raise RevisionRejected(
            "An authorised benchmark dossier needs a case with research use "
            "'authorised-benchmark'."
        )


def compare(parent: Dossier | None, dossier: Dossier) -> list[str]:
    if parent is None:
        return []
    old = parent.model_dump(mode="json")
    new = dossier.model_dump(mode="json")
    changed = [name for name in COMPARED_FIELDS if old[name] != new[name]]
    if [e["id"] for e in old["evidence"]] != [e["id"] for e in new["evidence"]]:
        changed.append("evidence_order")
    return changed


def prepare_revision(
    *,
    classification: str,
    research_use: str,
    request: RevisionCreate,
    parent: ParentRevision | None,
    source: str,
) -> PreparedRevision | None:
    """Build an immutable revision, or return None if it equals ``parent``."""
    dossier = Dossier.model_validate(request.dossier.model_dump(mode="json"))
    check_case_compatibility(classification, research_use, dossier)
    ids = {item.id for item in dossier.evidence}
    metadata = dict(request.evidence_metadata)
    if parent is not None:
        # Provenance for unchanged identities carries forward unless replaced.
        for key, value in parent.evidence_metadata.items():
            if key in ids and key not in metadata:
                metadata[key] = value
    fingerprint = dossier_fingerprint(dossier)
    digest = revision_digest(fingerprint, metadata)
    if parent is not None and parent.revision_digest == digest:
        return None
    number = parent.number + 1 if parent else 1
    changes = RevisionChanges(
        parent_revision_number=parent.number if parent else None,
        fields_changed=compare(parent.dossier if parent else None, dossier),
    )
    previous = parent.evidence if parent else {}
    rows = []
    for position, item in enumerate(dossier.evidence):
        content = evidence_hash(item)
        prior = previous.get(item.id)
        if prior is None:
            change, first, content_number = "added", number, number
            changes.evidence_added.append(item.id)
        elif prior.content_sha256 != content:
            change, first, content_number = (
                "modified",
                prior.first_revision_number,
                number,
            )
            changes.evidence_modified.append(item.id)
        else:
            change, first, content_number = (
                "unchanged",
                prior.first_revision_number,
                prior.content_revision_number,
            )
            changes.evidence_unchanged.append(item.id)
        extra = metadata.get(item.id) or EvidenceMetadata()
        rows.append(
            {
                "evidence_id": item.id,
                "position": position,
                "kind": item.kind,
                "label": item.label,
                "source": item.source,
                "excerpt": item.excerpt,
                "content_sha256": content,
                "source_date": extra.source_date,
                "provenance": dict(extra.provenance),
                "origin": "supplied",
                "first_revision_number": first,
                "content_revision_number": content_number,
                "change": change,
            }
        )
    changes.evidence_removed = sorted(set(previous) - ids)
    return PreparedRevision(
        id=uuid4(),
        number=number,
        parent_revision_id=parent.id if parent else None,
        dossier=dossier,
        fingerprint=fingerprint,
        digest=digest,
        metadata=metadata,
        changes=changes,
        summary=request.summary,
        source=source,
        evidence_rows=rows,
    )


def upsert_evidence(
    dossier: Dossier, item: EvidenceItem, *, replace: bool | None = None
) -> Dossier:
    """Return a new dossier with ``item`` added or replaced.

    ``replace`` True requires the item to exist; False requires it to be new.
    """
    data = dossier.model_dump(mode="json")
    rows = data["evidence"]
    index = next((i for i, row in enumerate(rows) if row["id"] == item.id), None)
    if replace is True and index is None:
        raise RevisionRejected(f"Evidence {item.id} is not in the base revision.")
    if replace is False and index is not None:
        raise RevisionRejected(f"Evidence {item.id} already exists.")
    if index is None:
        rows.append(item.model_dump(mode="json"))
    else:
        rows[index] = item.model_dump(mode="json")
    return Dossier.model_validate(data)


def remove_evidence(dossier: Dossier, evidence_id: str) -> Dossier:
    data = dossier.model_dump(mode="json")
    rows = [row for row in data["evidence"] if row["id"] != evidence_id]
    if len(rows) == len(data["evidence"]):
        raise RevisionRejected(f"Evidence {evidence_id} is not in the base revision.")
    data["evidence"] = rows
    referenced = {
        item
        for dispute in data["disputed_claims"]
        for item in dispute["supporting"] + dispute["contradicting"]
    }
    if evidence_id in referenced:
        raise RevisionRejected(
            f"Evidence {evidence_id} is referenced by a disputed claim. Update the "
            "disputed claims in a full revision first."
        )
    return Dossier.model_validate(data)
