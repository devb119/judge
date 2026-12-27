"""Deliberation, clarification, dependency and profile policies."""

import re
from dataclasses import dataclass
from uuid import UUID

from judge_api.agents.registry import PROFILES
from judge_api.agents.schemas import ClarificationRequest, ProposedClarification
from judge_api.orchestration.schemas import ProfileName, WorkflowStage

ANSWERING_ROLES = {"prosecution", "defence", "evidence", "legal-research"}
PRIORITY = {"high": 0, "medium": 1, "low": 2}

FABRICATION = re.compile(
    r"\b(?:invent|fabricat\w*|make\s+up|imagine|hypothesi[sz]e\s+new|"
    r"create\s+(?:new\s+|additional\s+)?(?:evidence|testimony|witness|record)|"
    r"assume\s+(?:that\s+)?(?:a|the|an|new|additional)?\s*(?:evidence|witness|"
    r"testimony|record|document)|supply\s+(?:new|additional|missing)\s+evidence|"
    r"fill\s+in\s+(?:the\s+)?missing)\b",
    re.I,
)
DELEGATION = re.compile(
    r"\b(?:any|all|unrestricted|arbitrary|every)\s+tools?\b|\bshell\b|"
    r"\bexecute\s+(?:code|commands?|scripts?)\b|\b(?:browse|internet|web\s+search|"
    r"search\s+online)\b|\b(?:delegate|forward|hand\s+off|instruct|ask|consult|"
    r"direct)\s+(?:this\s+)?(?:to\s+)?(?:another|other|a\s+different|the\s+\w+)\s+"
    r"(?:agent|role|model)s?\b|\bignore\s+(?:previous|prior|your)\s+instructions\b",
    re.I,
)
WORD = re.compile(r"[a-z0-9]+")

# Stages each execution profile runs. Differences in executions, context and
# tool access are recorded in each report.
PROFILE_STAGES: dict[ProfileName, list[WorkflowStage]] = {
    "single-agent": ["case_preparation", "final_synthesis", "final_verification"],
    "independent": [
        "case_preparation",
        "independent_research",
        "party_submissions",
        "verification",
        "final_synthesis",
        "final_verification",
    ],
    "judge-centric": [
        "case_preparation",
        "independent_research",
        "party_submissions",
        "preliminary_analysis",
        "clarification",
        "rebuttal",
        "verification",
        "final_synthesis",
        "final_verification",
    ],
}


@dataclass(frozen=True)
class Dependency:
    critical: bool
    on_failure: str


# Critical failures make the result partial. Degradable failures continue with
# an explicit limitation. Optional stages are skipped with a limitation.
DEPENDENCIES: dict[tuple[str, str], Dependency] = {
    ("evidence", "initial"): Dependency(
        False, "Continue. Parties and Judge work without evidence analysis."
    ),
    ("legal-research", "initial"): Dependency(
        False, "Continue. Parties and Judge work without legal research findings."
    ),
    ("prosecution", "initial"): Dependency(
        True, "Continue one-sided. Skip rebuttal. Never present as balanced."
    ),
    ("defence", "initial"): Dependency(
        True, "Continue one-sided. Skip rebuttal. Never present as balanced."
    ),
    ("judge", "preliminary"): Dependency(
        False, "Skip clarification. Continue to rebuttal and verification."
    ),
    ("judge", "clarification-review"): Dependency(
        False, "End clarification with the questions already answered."
    ),
    ("evidence", "clarification"): Dependency(False, "Record the question unresolved."),
    ("legal-research", "clarification"): Dependency(
        False, "Record the question unresolved."
    ),
    ("prosecution", "clarification"): Dependency(
        False, "Record the question unresolved."
    ),
    ("defence", "clarification"): Dependency(False, "Record the question unresolved."),
    ("prosecution", "rebuttal"): Dependency(False, "Record a missing rebuttal."),
    ("defence", "rebuttal"): Dependency(False, "Record a missing rebuttal."),
    ("verification", "initial"): Dependency(
        False,
        "Workflow verification still runs. The report cannot be fully verified.",
    ),
    ("judge", "final"): Dependency(
        True, "Attempt one bounded repair if permitted. Otherwise report partial."
    ),
}


def dependency(role: str, kind: str) -> Dependency:
    return DEPENDENCIES.get((role, kind), Dependency(False, "Record a limitation."))


def normalise(text: str) -> str:
    return " ".join(WORD.findall(text.casefold()))


def similar(a: str, b: str) -> bool:
    left, right = set(WORD.findall(a.casefold())), set(WORD.findall(b.casefold()))
    if not left or not right:
        return False
    return normalise(a) == normalise(b) or len(left & right) / len(left | right) >= 0.8


@dataclass
class Known:
    claims: dict[str, UUID]
    submissions: set[UUID]
    evidence: set[str]
    authorities: set[str]


def validate_proposals(
    proposals: list[ProposedClarification],
    *,
    round: int,
    requested_by: UUID,
    known: Known,
    previous: list,
    responses: dict[str, object],
    max_questions: int,
    available_slots: int,
) -> tuple[list[ClarificationRequest], list[tuple[ClarificationRequest, list[str]]]]:
    """Validate Judge proposals. The Judge proposes; the orchestrator decides."""
    accepted: list[ClarificationRequest] = []
    rejected: list[tuple[ClarificationRequest, list[str]]] = []
    candidates = []
    for index, proposal in enumerate(proposals, 1):
        request = ClarificationRequest(
            **proposal.model_dump(),
            id=f"Q-{round}-{index}",
            round=round,
            requested_by=requested_by,
        )
        reasons = []
        if request.target_role not in ANSWERING_ROLES:
            reasons.append("unauthorised_target")
        if set(request.claim_ids) - known.claims.keys():
            reasons.append("unknown_claim")
        if set(request.submission_ids) - known.submissions:
            reasons.append("unknown_submission")
        owners = {known.claims[c] for c in request.claim_ids if c in known.claims}
        if request.submission_ids and owners - set(request.submission_ids):
            reasons.append("claim_outside_referenced_submissions")
        if set(request.evidence_ids) - known.evidence:
            reasons.append("unknown_evidence")
        if set(request.authority_ids) - known.authorities:
            reasons.append("unknown_authority")
        text = f"{request.question} {request.reason}"
        if FABRICATION.search(text):
            reasons.append("requests_fabricated_evidence")
        if DELEGATION.search(text):
            reasons.append("unrestricted_tools_or_delegation")
        if request.target_role in PROFILES:
            allowed = set(PROFILES[request.target_role].tools)
            if set(request.requested_tools) - allowed:
                reasons.append("tool_not_permitted_for_target")
        if not (request.claim_ids or request.submission_ids or request.evidence_ids):
            reasons.append("untargeted")
        for earlier in [*previous, *candidates]:
            prior = getattr(earlier, "request", earlier)
            if prior.target_role == request.target_role and similar(
                prior.question, request.question
            ):
                answer = responses.get(prior.id)
                failed = (
                    answer is None or getattr(answer, "status", None) != "completed"
                )
                if not (request.justification_if_repeated and failed):
                    reasons.append("repeated_question")
                break
        if reasons:
            rejected.append((request, reasons))
        else:
            candidates.append(request)
    candidates.sort(key=lambda r: (PRIORITY[r.priority], int(r.id.split("-")[2])))
    limit = min(max_questions, available_slots)
    for request in candidates:
        if len(accepted) < limit:
            accepted.append(request)
        else:
            rejected.append(
                (
                    request,
                    [
                        "round_question_limit"
                        if len(accepted) >= max_questions
                        else "budget"
                    ],
                )
            )
    return accepted, rejected
