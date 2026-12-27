"""Versioned, lossless agent handoffs bound to an exact dossier."""

import hashlib
import json
from dataclasses import dataclass, field
from uuid import UUID, uuid5

from pydantic import BaseModel, ValidationError

from judge_api.agents.schemas import (
    Authority,
    AuthorityLocator,
    Check,
    Dossier,
    Fact,
    Findings,
    IdentifiedFact,
    IdentifiedIssue,
    IdentifiedLegalClaim,
    Issue,
    LegalClaim,
    Role,
    Submission,
    Task,
)
from judge_api.rag.schemas import CoverageNotice

CONTRACT_VERSION = "2.0"
SEVERITY = {"valid": 0, "unresolved": 1, "invalid": 2}


def canonical(value) -> bytes:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")


def dossier_fingerprint(dossier: Dossier) -> str:
    """SHA-256 of the canonical dossier contents, not only its case ID."""
    return hashlib.sha256(canonical(dossier.model_dump(mode="json"))).hexdigest()


def claim_id(submission_id: UUID, origin: str) -> str:
    return "K-" + uuid5(submission_id, f"claim:{origin}").hex[:16]


def issue_id(submission_id: UUID, origin: str) -> str:
    return "I-" + uuid5(submission_id, f"issue:{origin}").hex[:16]


def submission_digest(submission: Submission) -> str:
    data = submission.model_dump(mode="json", exclude={"digest"})
    return hashlib.sha256(canonical(data)).hexdigest()


@dataclass
class Identified:
    facts: list[IdentifiedFact] = field(default_factory=list)
    legal: list[IdentifiedLegalClaim] = field(default_factory=list)
    issues: list[IdentifiedIssue] = field(default_factory=list)
    claim_fields: set[str] = field(default_factory=set)


def identify(output: BaseModel, submission_id: UUID) -> Identified:
    """Assign stable IDs to every fact, legal claim and issue in an output.

    Each record keeps its origin path, so the role-specific structure can be
    reconstructed and later agents can challenge one exact claim.
    """
    found = Identified()
    for name, value in output:
        if not isinstance(value, list):
            continue
        for index, item in enumerate(value):
            origin = f"{name}[{index}]"
            data = item.model_dump() if isinstance(item, BaseModel) else None
            if type(item) is Fact:
                found.facts.append(
                    IdentifiedFact(
                        **data, id=claim_id(submission_id, origin), origin=origin
                    )
                )
                found.claim_fields.add(name)
            elif type(item) is LegalClaim:
                found.legal.append(
                    IdentifiedLegalClaim(
                        **data, id=claim_id(submission_id, origin), origin=origin
                    )
                )
                found.claim_fields.add(name)
            elif type(item) is Issue:
                found.issues.append(
                    IdentifiedIssue(
                        **data, id=issue_id(submission_id, origin), origin=origin
                    )
                )
                found.claim_fields.add(name)
    return found


def with_statuses(found: Identified, checks: list[Check]) -> Identified:
    worst: dict[str, str] = {}
    for check in checks:
        if check.claim_id and SEVERITY[check.status] > SEVERITY.get(
            worst.get(check.claim_id, "valid"), 0
        ):
            worst[check.claim_id] = check.status
    found.facts = [
        fact.model_copy(update={"reference_status": worst.get(fact.id, "valid")})
        for fact in found.facts
    ]
    found.legal = [
        claim.model_copy(update={"reference_status": worst.get(claim.id, "valid")})
        for claim in found.legal
    ]
    return found


def locators(
    found: Identified, authorities: dict[str, Authority], checks: list[Check]
) -> list[AuthorityLocator]:
    used = sorted({key for claim in found.legal for key in claim.authority_ids})
    rows = []
    for key in used:
        source = authorities.get(key)
        if source is None:
            # Never raise during construction. An unavailable authority is
            # recorded explicitly rather than silently dropped.
            checks.append(
                Check(
                    target=key,
                    status="unresolved",
                    detail="The authority could not be located for this submission.",
                )
            )
            continue
        rows.append(
            AuthorityLocator(
                id=key,
                version_id=source.citation.version_id,
                provision_path=source.citation.provision_path,
                status=source.status,
                citation=source.citation,
            )
        )
    return rows


def build_submission(
    *,
    output: Findings,
    found: Identified,
    submission_id: UUID,
    run_id: UUID,
    dossier: Dossier,
    fingerprint: str,
    role: Role,
    task: Task,
    authorities: dict[str, Authority],
    coverage: list[CoverageNotice],
    warnings: list[str],
    checks: list[Check],
    provider: str,
    model: str | None,
    prompt_version: str,
    reviewed: list[UUID],
) -> Submission:
    built_checks = list(checks)
    rows = locators(found, authorities, built_checks)
    evidence = sorted(
        {
            item
            for claim in [*found.facts, *found.legal]
            for item in [*claim.evidence_ids, *claim.contradicted_by]
        }
    )
    draft = Submission(
        submission_id=submission_id,
        run_id=run_id,
        case_id=dossier.case_id,
        dossier_fingerprint=fingerprint,
        role=role,
        kind=task.kind,
        stage=task.stage,
        round=task.round,
        disposition=output.disposition,
        output_schema=type(output).__name__,
        output=output.model_dump(mode="json"),
        facts=found.facts,
        legal_claims=found.legal,
        issues=found.issues,
        evidence_ids=evidence,
        authority_locators=rows,
        coverage=coverage[:40],
        warnings=warnings[:60],
        checks=built_checks[:300],
        provider=provider,
        model=model,
        prompt_version=prompt_version,
        reviewed_submission_ids=reviewed,
        question_id=task.question.id if task.question else None,
        digest="0" * 64,
    )
    return draft.model_copy(update={"digest": submission_digest(draft)})


def check_handoff(submission: Submission, dossier: Dossier) -> list[Check]:
    """Verify that a submission is intact and bound to this exact dossier."""
    from judge_api.agents.registry import OUTPUT_SCHEMAS

    target = f"submission:{submission.submission_id}"

    def check(status, detail):
        return Check(
            target=target,
            status=status,
            detail=detail,
            aspect="integrity",
            submission_id=submission.submission_id,
        )

    problems = []
    try:
        # In-memory copies can bypass validation, so validate the contract again.
        submission = Submission.model_validate(submission.model_dump())
    except (ValidationError, AttributeError, TypeError):
        return [check("invalid", "The submission does not satisfy its contract.")]
    if submission.legacy_unbound:
        return [
            check(
                "unresolved",
                "Legacy submission without a dossier binding. Its claims are "
                "re-checked but its provenance cannot be confirmed.",
            )
        ]
    if submission.case_id != dossier.case_id:
        problems.append("The submission belongs to a different case ID.")
    if submission.dossier_fingerprint != dossier_fingerprint(dossier):
        problems.append("The dossier fingerprint does not match the supplied dossier.")
    if submission.digest != submission_digest(submission):
        problems.append("The submission digest does not match its contents.")
    schema = OUTPUT_SCHEMAS.get(submission.output_schema)
    if schema is None:
        problems.append("The submission names an unknown output schema.")
    else:
        try:
            output = schema.model_validate(submission.output)
        except ValidationError:
            problems.append("The preserved role output failed structured validation.")
        else:
            expected = identify(output, submission.submission_id)
            strip = {"reference_status", "support_status"}
            if [f.model_dump(exclude=strip) for f in expected.facts] != [
                f.model_dump(exclude=strip) for f in submission.facts
            ] or [c.model_dump(exclude=strip) for c in expected.legal] != [
                c.model_dump(exclude=strip) for c in submission.legal_claims
            ]:
                problems.append(
                    "Claim records or IDs do not match the preserved role output."
                )
            if [i.model_dump() for i in expected.issues] != [
                i.model_dump() for i in submission.issues
            ]:
                problems.append("Issue records do not match the preserved output.")
    ids = [c.id for c in [*submission.facts, *submission.legal_claims]]
    if len(ids) != len(set(ids)):
        problems.append("Claim IDs are not unique within the submission.")
    if problems:
        return [check("invalid", message) for message in problems]
    return [check("valid", "Handoff contract, dossier binding and digest verified.")]


def upgrade_legacy(data: dict, dossier: Dossier) -> Submission:
    """Read a Phase 5 submission (case_id, role, facts, legal_claims, locators).

    The result is flagged as unbound: the old contract did not record a dossier
    fingerprint, run identity or the complete role output.
    """
    from judge_api.agents.registry import PROMPT_VERSION

    if data.get("case_id") != dossier.case_id:
        raise ValueError("A legacy submission belongs to a different dossier.")
    submission_id = uuid5(UUID(int=0), json.dumps(data, sort_keys=True))
    facts = [Fact.model_validate(row) for row in data.get("facts", [])]
    legal = [LegalClaim.model_validate(row) for row in data.get("legal_claims", [])]
    found = Identified(
        facts=[
            IdentifiedFact(
                **fact.model_dump(),
                id=claim_id(submission_id, f"facts[{index}]"),
                origin=f"facts[{index}]",
            )
            for index, fact in enumerate(facts)
        ],
        legal=[
            IdentifiedLegalClaim(
                **claim.model_dump(),
                id=claim_id(submission_id, f"legal_claims[{index}]"),
                origin=f"legal_claims[{index}]",
            )
            for index, claim in enumerate(legal)
        ],
    )
    draft = Submission(
        submission_id=submission_id,
        run_id=submission_id,
        case_id=dossier.case_id,
        dossier_fingerprint=dossier_fingerprint(dossier),
        role=data["role"],
        legacy_unbound=True,
        disposition="review",
        output_schema="LegacySubmission",
        output={},
        facts=found.facts,
        legal_claims=found.legal,
        authority_locators=[
            AuthorityLocator.model_validate(row)
            for row in data.get("authority_locators", [])
        ],
        provider="legacy",
        prompt_version=f"<{PROMPT_VERSION}",
        digest="0" * 64,
    )
    return draft.model_copy(update={"digest": submission_digest(draft)})


def prompt_view(
    submission: Submission,
    statuses: dict[str, str] | None = None,
    seen: dict[tuple, str] | None = None,
) -> dict:
    """Compact model-facing view. Identifiers stay stable; duplicates collapse."""
    statuses = statuses or {}
    seen = seen if seen is not None else {}

    def claim(row, kind):
        key = (kind, row.statement, tuple(row.evidence_ids))
        if key in seen:
            return {"id": row.id, "duplicate_of": seen[key]}
        seen[key] = row.id
        data = row.model_dump(
            mode="json", exclude={"origin", "reference_status", "support_status"}
        )
        data["origin"] = row.origin
        data["reference_status"] = statuses.get(row.id, row.reference_status)
        if kind == "legal":
            data["support_status"] = row.support_status
        return data

    found_fields = {row.origin.split("[")[0] for row in submission.facts}
    found_fields |= {row.origin.split("[")[0] for row in submission.legal_claims}
    found_fields |= {row.origin.split("[")[0] for row in submission.issues}
    return {
        "submission_id": str(submission.submission_id),
        "role": submission.role,
        "kind": submission.kind,
        "stage": submission.stage,
        "round": submission.round,
        "disposition": submission.disposition,
        "question_id": submission.question_id,
        "reviewed_submission_ids": [str(i) for i in submission.reviewed_submission_ids],
        "legacy_unbound": submission.legacy_unbound,
        "facts": [claim(row, "fact") for row in submission.facts],
        "legal_claims": [claim(row, "legal") for row in submission.legal_claims],
        "issues": [
            {
                "id": row.id,
                "origin": row.origin,
                **row.model_dump(include={"topic", "question_for_review"}),
            }
            for row in submission.issues
        ],
        "role_specific": {
            key: value
            for key, value in submission.output.items()
            if key not in found_fields and key != "disposition"
        },
        "authority_locators": [
            {"id": row.id, "status": row.status, "provision_path": row.provision_path}
            for row in submission.authority_locators
        ],
        "coverage": [notice.model_dump() for notice in submission.coverage],
    }


def known_claims(submissions: list[Submission]) -> dict[str, Submission]:
    return {
        claim.id: submission
        for submission in submissions
        for claim in [*submission.facts, *submission.legal_claims]
        if getattr(claim, "id", None)
    }
