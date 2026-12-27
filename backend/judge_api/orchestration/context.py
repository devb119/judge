"""Deterministic, bounded context assembly for multi-agent handoffs.

The layer chooses which earlier records an agent receives for a stage. It never
passes the whole transcript, keeps stable identifiers, and reports every
omission. Critical records (opposing submissions, the question being answered,
material verification findings) are never dropped: if they do not fit, the
caller receives an explicit ContextOverflow instead of a truncated context.
"""

import json
from dataclasses import dataclass

from judge_api.agents.handoff import prompt_view
from judge_api.agents.schemas import (
    ClarificationRequest,
    Submission,
    VerificationFinding,
)
from judge_api.orchestration.schemas import ContextManifest, Omission
from judge_api.orchestration.state import WorkflowState
from judge_api.rag.chunks import token_count

OPPOSING = {"prosecution": "defence", "defence": "prosecution"}


class ContextOverflow(Exception):
    def __init__(self, manifest: ContextManifest) -> None:
        super().__init__("Critical context exceeds the configured budget.")
        self.manifest = manifest


@dataclass
class Assembled:
    submissions: list[Submission]
    findings: list[VerificationFinding]
    manifest: ContextManifest


def estimate(submission: Submission) -> int:
    return token_count(json.dumps(prompt_view(submission), ensure_ascii=False))


def estimate_finding(finding: VerificationFinding) -> int:
    return token_count(finding.model_dump_json())


def select(
    state: WorkflowState,
    role: str,
    kind: str,
    *,
    question: ClarificationRequest | None = None,
) -> tuple[list[Submission], list[Submission]]:
    """Return (critical, optional) submissions for one agent task."""
    latest = state.latest
    research = [s for s in (latest("evidence"), latest("legal-research")) if s]
    parties = [s for s in (latest("prosecution"), latest("defence")) if s]
    responses = state.by_kind("clarification")
    critical: list[Submission] = []
    optional: list[Submission] = []
    if kind == "initial" and role in OPPOSING:
        # Independence: the opposing party's submission is never selected here.
        critical = research
    elif kind == "preliminary":
        critical = research + parties
    elif kind == "clarification-review":
        reviews = [
            *state.by_kind("preliminary"),
            *state.by_kind("clarification-review"),
        ]
        current = max((r.round for r in responses), default=0)
        critical = parties + reviews[-1:] + [r for r in responses if r.round == current]
        optional = (
            research + reviews[:-1] + [r for r in responses if r.round != current]
        )
    elif kind == "clarification" and question is not None:
        referenced = [
            state.submissions[i]
            for i in question.submission_ids
            if i in state.submissions
        ]
        own = latest(role)
        critical = referenced + ([own] if own and own not in referenced else [])
    elif kind == "rebuttal":
        own, other = latest(role), latest(OPPOSING[role])
        critical = [s for s in (own, other) if s]
        optional = research + [r for r in responses if r.role in OPPOSING]
    elif kind == "final":
        critical = research + parties + state.by_kind("rebuttal")
        reviews = [
            *state.by_kind("preliminary"),
            *state.by_kind("clarification-review"),
        ]
        optional = reviews[-1:] + list(reversed(responses)) + reviews[:-1]
    seen = set()
    unique_critical = []
    for sub in critical:
        if sub.submission_id not in seen:
            seen.add(sub.submission_id)
            unique_critical.append(sub)
    unique_optional = []
    for sub in optional:
        if sub.submission_id not in seen:
            seen.add(sub.submission_id)
            unique_optional.append(sub)
    return unique_critical, unique_optional


def assemble(
    state: WorkflowState,
    role: str,
    kind: str,
    *,
    budget: int,
    question: ClarificationRequest | None = None,
    findings: list[VerificationFinding] = (),
    max_submissions: int = 24,
) -> Assembled:
    critical, optional = select(state, role, kind, question=question)
    critical_findings = [f for f in findings if f.severity != "advisory"]
    optional_findings = [f for f in findings if f.severity == "advisory"]
    base = token_count(state.snapshot.dossier().model_dump_json())
    used = (
        base
        + sum(estimate(s) for s in critical)
        + sum(estimate_finding(f) for f in critical_findings)
    )
    manifest = ContextManifest(
        included_submission_ids=[s.submission_id for s in critical],
        included_finding_ids=[f.id for f in critical_findings],
        estimated_tokens=used,
        budget_tokens=budget,
    )
    if used > budget or len(critical) > max_submissions:
        manifest.notes.append(
            "Critical submissions and findings do not fit the context budget."
        )
        raise ContextOverflow(manifest)
    chosen = list(critical)
    for sub in optional:
        size = estimate(sub)
        if used + size > budget or len(chosen) >= max_submissions:
            manifest.omitted.append(
                Omission(
                    record_id=str(sub.submission_id),
                    reason="context budget" if used + size > budget else "record limit",
                )
            )
            continue
        used += size
        chosen.append(sub)
        manifest.included_submission_ids.append(sub.submission_id)
    chosen_findings = list(critical_findings)
    for finding in optional_findings:
        size = estimate_finding(finding)
        if used + size > budget or len(chosen_findings) >= 60:
            manifest.omitted.append(
                Omission(record_id=finding.id, reason="advisory finding over budget")
            )
            continue
        used += size
        chosen_findings.append(finding)
        manifest.included_finding_ids.append(finding.id)
    if len(chosen_findings) > 60:
        manifest.notes.append("More than 60 material findings require review.")
        raise ContextOverflow(manifest)
    manifest.estimated_tokens = used
    if manifest.omitted:
        manifest.notes.append(
            f"{len(manifest.omitted)} lower-priority records were omitted. Their "
            "identifiers are listed for review."
        )
    # Restore a stable chronological order for the agent.
    order = {key: index for index, key in enumerate(state.submissions)}
    chosen.sort(key=lambda s: order.get(s.submission_id, 0))
    return Assembled(chosen, chosen_findings, manifest)
