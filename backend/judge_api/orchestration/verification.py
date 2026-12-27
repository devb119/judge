"""Deterministic workflow verification and final-output checks.

Reference validity (identity, versions, paths, quotations, integrity) is kept
separate from advisory substantive review. Nothing here repairs or removes a
claim: problems become findings with stable identifiers.
"""

import hashlib
from uuid import UUID

from judge_api.agents.grounding import LABEL_ONLY
from judge_api.agents.handoff import check_handoff
from judge_api.agents.schemas import (
    AssistedReview,
    Check,
    Submission,
    VerificationFinding,
)
from judge_api.orchestration.state import WorkflowState

UNRESOLVED_SEVERITY = "material"


def finding_id(*parts) -> str:
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()
    return "VF-" + digest[:16]


def make(
    *,
    basis,
    category,
    severity,
    status,
    target,
    detail,
    claim_ids=(),
    submission_ids=(),
) -> VerificationFinding:
    claim_ids = sorted(set(claim_ids))[:20]
    submission_ids = list(dict.fromkeys(submission_ids))[:10]
    return VerificationFinding(
        id=finding_id(basis, category, target, detail, *submission_ids, *claim_ids),
        basis=basis,
        category=category,
        severity=severity,
        status=status,
        target=target[:200],
        detail=detail[:1600],
        claim_ids=claim_ids,
        submission_ids=submission_ids,
    )


def categorise(check: Check) -> tuple[str, str]:
    detail = check.detail
    if check.aspect == "integrity":
        category = (
            "dossier-fingerprint" if "fingerprint" in detail else "handoff-integrity"
        )
        return category, "critical" if check.status == "invalid" else "material"
    if check.aspect == "structure":
        return "claim-identity", "critical"
    if check.aspect == "support":
        if "contradicting" in detail:
            return "contradictory-evidence", UNRESOLVED_SEVERITY
        return "missing-qualification", UNRESOLVED_SEVERITY
    if detail.startswith(LABEL_ONLY):
        return "claim-label", "advisory"
    if check.aspect == "quotation" or "quot" in detail:
        category = "quotation"
    elif "evidence ID" in detail or "evidence item" in detail or "cited item" in detail:
        category = "evidence-reference"
    elif "section number" in detail:
        category = "provision-path"
    elif "bind" in detail or "version" in detail or "temporal" in detail:
        category = "source-version"
    elif check.target == "submissions":
        return "handoff-integrity", "advisory"
    else:
        category = "authority-reference"
    return category, "critical" if check.status == "invalid" else UNRESOLVED_SEVERITY


def from_checks(checks: list[Check]) -> list[VerificationFinding]:
    findings = []
    for check in checks:
        if check.status == "valid":
            continue
        category, severity = categorise(check)
        findings.append(
            make(
                basis="deterministic",
                category=category,
                severity=severity,
                status=check.status,
                target=check.target,
                detail=check.detail,
                claim_ids=[check.claim_id] if check.claim_id else [],
                submission_ids=[check.submission_id] if check.submission_id else [],
            )
        )
    return findings


def from_review(review: AssistedReview, owners: dict) -> list[VerificationFinding]:
    category = {
        "claim_support": "claim-support",
        "missing_qualification": "missing-qualification",
        "reasoning": "reasoning",
        "balance": "balance",
    }
    return [
        make(
            basis="advisory",
            category=category[point.concern],
            severity="advisory",
            status="advisory",
            target=f"assisted-review[{index}]",
            detail=point.question_for_review,
            claim_ids=point.claim_ids,
            submission_ids=[owners[c] for c in point.claim_ids if c in owners],
        )
        for index, point in enumerate(review.observations)
    ]


def workflow_checks(state: WorkflowState) -> list[VerificationFinding]:
    """Verify fingerprints, handoff integrity and cross-record references."""
    findings = []
    dossier = state.snapshot.dossier()
    if not state.snapshot.verify():
        findings.append(
            make(
                basis="deterministic",
                category="dossier-fingerprint",
                severity="critical",
                status="invalid",
                target="dossier",
                detail="The frozen dossier snapshot no longer matches its fingerprint.",
            )
        )
    seen: dict[str, UUID] = {}
    for submission in state.submissions.values():
        for check in check_handoff(submission, dossier):
            if check.status != "valid":
                category, severity = categorise(check)
                findings.append(
                    make(
                        basis="deterministic",
                        category=category,
                        severity=severity,
                        status=check.status,
                        target=check.target,
                        detail=check.detail,
                        submission_ids=[submission.submission_id],
                    )
                )
        for claim in [*submission.facts, *submission.legal_claims]:
            if claim.id in seen and seen[claim.id] != submission.submission_id:
                findings.append(
                    make(
                        basis="deterministic",
                        category="claim-identity",
                        severity="critical",
                        status="invalid",
                        target=claim.id,
                        detail="A claim ID appears in more than one submission.",
                        claim_ids=[claim.id],
                        submission_ids=[seen[claim.id], submission.submission_id],
                    )
                )
            seen[claim.id] = submission.submission_id
        missing = set(submission.reviewed_submission_ids) - state.submissions.keys()
        if missing:
            findings.append(
                make(
                    basis="deterministic",
                    category="handoff-integrity",
                    severity="critical",
                    status="invalid",
                    target=f"submission:{submission.submission_id}",
                    detail="The submission reviewed a record outside this workflow.",
                    submission_ids=[submission.submission_id],
                )
            )
    asked = {r.request.id for r in state.clarifications if r.status == "accepted"}
    for response in state.responses:
        if response.question_id not in asked:
            findings.append(
                make(
                    basis="deterministic",
                    category="claim-identity",
                    severity="critical",
                    status="invalid",
                    target=response.question_id,
                    detail="A clarification response names an unasked question.",
                )
            )
    for rebuttal in state.rebuttals:
        target = state.submissions.get(rebuttal.target_submission_id)
        ids = {c.id for c in [*target.facts, *target.legal_claims]} if target else set()
        for challenge in rebuttal.challenges:
            if challenge.target_claim_id not in ids:
                findings.append(
                    make(
                        basis="deterministic",
                        category="claim-identity",
                        severity="critical",
                        status="invalid",
                        target=challenge.target_claim_id,
                        detail="A rebuttal targets a claim outside the opposing "
                        "submission.",
                        claim_ids=[challenge.target_claim_id],
                    )
                )
    return findings


def dedupe(findings: list[VerificationFinding]) -> list[VerificationFinding]:
    rows = {}
    for finding in findings:
        rows.setdefault(finding.id, finding)
    order = {"critical": 0, "material": 1, "advisory": 2}
    return sorted(rows.values(), key=lambda f: (order[f.severity], f.id))


def final_checks(
    state: WorkflowState,
    final: Submission | None,
    passed: list[VerificationFinding],
    *,
    simulation_permitted: bool,
    profile: str,
) -> list[VerificationFinding]:
    """Structural checks on the final Judge output before publication."""

    def problem(category, detail, claim_ids=()):
        return make(
            basis="deterministic",
            category=category,
            severity="critical",
            status="invalid",
            target="final",
            detail=detail,
            claim_ids=claim_ids,
            submission_ids=[final.submission_id] if final else [],
        )

    if final is None:
        return [problem("final-structure", "No valid final Judge output was produced.")]
    dossier = state.snapshot.dossier()
    findings = [
        problem("handoff-integrity", check.detail)
        for check in check_handoff(final, dossier)
        if check.status != "valid"
    ]
    output = final.output
    answered = {row["finding_id"] for row in output.get("verification_responses", [])}
    missing = [f.id for f in passed if f.severity in {"critical", "material"}]
    missing = [key for key in missing if key not in answered]
    if missing:
        findings.append(
            problem(
                "final-structure",
                "The final analysis does not address material verification "
                f"findings: {', '.join(missing[:10])}.",
            )
        )
    referenced = {
        claim
        for row in [
            *output.get("competing_interpretations", []),
            *output.get("analysis", []),
        ]
        for claim in row.get("claim_ids", [])
    }
    parties = [
        sub
        for sub in (state.latest("prosecution"), state.latest("defence"))
        if sub is not None
    ]
    if profile != "single-agent":
        if len(parties) == 2:
            for sub in parties:
                ids = {c.id for c in [*sub.facts, *sub.legal_claims]}
                if not ids & referenced:
                    findings.append(
                        problem(
                            "balance",
                            f"The final analysis does not refer to any {sub.role} "
                            "claim. Competing submissions must be preserved.",
                        )
                    )
        elif not output.get("limitations"):
            findings.append(
                problem(
                    "balance",
                    "A one-sided workflow must record the missing submission as a "
                    "limitation.",
                )
            )
    unresolved_inputs = (
        bool(dossier.disputed_claims)
        or any(f.severity != "advisory" for f in passed)
        or any(
            r.status != "completed" or r.resolution != "resolved"
            for r in state.responses
        )
    )
    unresolved_outputs = [
        *output.get("unresolved", []),
        *output.get("unresolved_factual", []),
        *output.get("unresolved_legal", []),
    ]
    if unresolved_inputs and not unresolved_outputs:
        findings.append(
            problem(
                "final-structure",
                "Unresolved questions exist but the final analysis records none.",
            )
        )
    simulated = output.get("simulated_finding")
    if simulated not in (None, "undetermined") and not simulation_permitted:
        findings.append(
            problem(
                "outcome-restriction",
                "A simulated finding was produced although the workflow did not "
                "permit one.",
            )
        )
    return findings
