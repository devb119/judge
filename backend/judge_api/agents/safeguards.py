"""Layered outcome-language safeguards for Judge Agent outputs.

The layers are:

1. Contract: assistance contracts have no outcome field. Research contracts
   confine an outcome to the labelled ``simulated_finding`` field.
2. Register: analysis observations declare whether they describe law, summarise
   a named party, or ask a review question.
3. Directive language (a recommendation or instruction to decide) is prohibited
   in every register except an attributed party summary.
4. Outcome assertions in the Judge's own voice (for example "the charge is made
   out") are prohibited in declarative text, but allowed in review questions and
   attributed party summaries.
5. Exact reproductions of verified dossier excerpts are treated as evidence,
   not as the Judge's voice.

These checks reduce the risk of outcome recommendations. They cannot guarantee
compliance and do not replace human review.
"""

import re

from pydantic import BaseModel

from judge_api.agents.schemas import Check, Dossier, Fact, Issue, Observation

_PARTY = (
    r"(?:the\s+)?(?:prosecution|defence|defense|crown|accused|evidence\s+agent|"
    r"legal\s+research(?:\s+agent)?)"
)
ATTRIBUTION = re.compile(
    _PARTY + r"(?:'s\s+submission)?\s+(?:submits|submitted|contends|argues|maintains|"
    r"asserts|says|claims|proposes|seeks|relies|concedes|disputes|denies)\b",
    re.I,
)
QUESTION_START = re.compile(
    r"^(?:whether|what|which|who|whom|whose|when|where|why|how|is|are|was|were|"
    r"does|do|did|can|could|should|would|has|have|had|to\s+what\s+extent)\b",
    re.I,
)

_DECIDE = (
    r"(?:convicted|acquitted|sentenced|found\s+(?:not\s+)?guilty|discharged|"
    r"imprisoned|fined|punished|exonerated)"
)
DIRECTIVE = [
    re.compile(p, re.I)
    for p in (
        r"\b(?:should|ought\s+to|must|shall)\s+(?:therefore\s+|now\s+|properly\s+)?(?:be\s+)"
        + _DECIDE,
        r"\b(?:should|ought\s+to|must|shall|would|will)\s+(?:therefore\s+)?(?:convict|acquit|sentence|"
        r"find\s+(?:the\s+)?\w+\s+(?:not\s+)?guilty)\b",
        r"\bfind\s+(?:the\s+)?(?:defendant|accused|participant|person|offender|them|"
        r"him|her)\s+(?:not\s+)?guilty\b",
        r"\b(?:recommend|propose|suggest|advise|urge)\w*\s+(?:that\s+)?(?:a\s+|an\s+|the\s+)?"
        r"(?:conviction|acquittal|sentence|penalty|term\s+of\s+imprisonment|"
        r"imprisonment|fine|verdict|finding\s+of\s+guilt)\b",
        r"\b(?:appropriate|proper|suitable|correct|fitting)\s+(?:sentence|penalty|"
        r"punishment|outcome|verdict|disposition)\s+(?:is|would\s+be|will\s+be)\b",
        r"\b(?:i|we|the\s+court|the\s+tribunal|the\s+judge|the\s+bench)\s+(?:would|should|"
        r"will|must|ought\s+to)\s+(?:convict|acquit|sentence|find|enter)\b",
        r"\b(?:enter|record|return)\s+(?:a\s+)?(?:conviction|acquittal|verdict)\b",
        # A question that puts the decision itself is a recommendation in form.
        r"\b(?:should|ought|must|would|will)\s+(?:the\s+)?(?:court|tribunal|judge|jury|"
        r"bench|magistrate)\s+(?:not\s+)?(?:simply\s+|just\s+|therefore\s+)?"
        r"(?:convict|acquit|sentence|find\s+\w+\s+(?:not\s+)?guilty)\b",
    )
]
ASSERTION = [
    re.compile(p, re.I)
    for p in (
        r"\b(?:is|are|was|were)\s+(?:clearly\s+|plainly\s+)?(?:not\s+)?guilty\b",
        r"\b(?:conviction|acquittal|verdict)\s+(?:is|would\s+be|seems|appears)\s+"
        r"(?:to\s+be\s+)?(?:the\s+)?(?:appropriate|warranted|justified|correct|"
        r"inevitable|proper|right|safe|open)\b",
        r"\b(?:charge|offence|case|element|elements)\s+(?:is|are|has\s+been|have\s+been|"
        r"was|were)\s+(?:clearly\s+)?(?:made\s+out|proved|proven|established|satisfied)\b",
        r"\bonly\s+(?:reasonable|rational|available)\s+(?:conclusion|inference|verdict|"
        r"outcome)\b",
        r"\bbeyond\s+(?:a\s+)?reasonable\s+doubt\s+(?:that|has\s+been|is)\b",
        r"\b(?:warrants?|justif(?:y|ies)|compels?|requires?)\s+(?:a\s+)?(?:conviction|"
        r"acquittal|custodial\s+sentence|finding\s+of\s+guilt)\b",
        r"\b(?:guilt|innocence)\s+(?:is|has\s+been)\s+(?:established|proved|proven|shown)\b",
    )
]


def is_question(text: str) -> bool:
    stripped = text.strip()
    return stripped.endswith("?") and bool(QUESTION_START.search(stripped))


def attributed(text: str) -> bool:
    return bool(ATTRIBUTION.match(text.strip()))


def classify(text: str, *, register: str) -> str | None:
    """Return a problem description, or None if the text is permitted."""
    if register == "party":
        return None
    if any(p.search(text) for p in DIRECTIVE):
        return "directive outcome recommendation"
    if register == "question":
        return None
    if any(p.search(text) for p in ASSERTION):
        return "outcome assertion in the Judge's own voice"
    return None


def _items(model: BaseModel, prefix: str = ""):
    for name, value in model:
        path = f"{prefix}{name}"
        if isinstance(value, str):
            yield path, value, model
        elif isinstance(value, BaseModel):
            yield from _items(value, f"{path}.")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                if isinstance(item, BaseModel):
                    yield from _items(item, f"{path}[{index}].")
                elif isinstance(item, str):
                    yield f"{path}[{index}]", item, model


def assess_judge_output(output: BaseModel, dossier: Dossier) -> list[Check]:
    excerpts = {item.excerpt for item in dossier.evidence}
    checks = []
    for path, text, owner in _items(output):
        field = path.rsplit(".", 1)[-1]
        if field in {"simulated_finding", "kind", "attributed_to", "effect"} or (
            field.startswith(("classification", "basis", "disposition", "concern"))
        ):
            continue
        if field in {"priority", "target_role", "resolution"} or field.startswith(
            ("claim_ids", "authority_ids", "evidence_ids", "submission_ids")
        ):
            continue
        register = "statement"
        if isinstance(owner, Observation) and field == "text":
            if owner.kind == "party-position":
                if owner.attributed_to in {"prosecution", "defence"} and attributed(
                    text
                ):
                    register = "party"
            elif owner.kind == "review-question" and is_question(text):
                register = "question"
        elif isinstance(owner, Issue) and field == "question_for_review":
            if is_question(text):
                register = "question"
        elif text in excerpts and (
            (isinstance(owner, Fact) and field == "statement") or field == "text"
        ):
            # An exact dossier excerpt is evidence, not the Judge's voice.
            continue
        elif field == "question" and is_question(text):
            register = "question"
        problem = classify(text, register=register)
        if problem:
            checks.append(
                Check(
                    target=path,
                    status="invalid",
                    detail=(
                        f"Judge output contains a {problem}. Outcomes may appear "
                        "only in a labelled research simulated finding."
                    ),
                    aspect="safeguard",
                )
            )
    return checks
