from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

from judge_api.agents.schemas import (
    AssistedReview,
    ClarificationAnswer,
    DefenceOutput,
    EvidenceOutput,
    JudgeAssistance,
    JudgeFinal,
    JudgeFinalResearch,
    JudgeResearch,
    PreliminaryJudgment,
    ProsecutionOutput,
    RebuttalOutput,
    ResearchOutput,
    Role,
    TaskKind,
)
from judge_api.agents.tools import EVIDENCE_TOOLS, LEGAL_TOOLS
from judge_api.llm.base import ProviderError

# The prompt version names the shared, role and task prompts together with the
# structured output contracts they describe. Change both together.
PROMPT_VERSION = "2.0"
PROMPTS = Path(__file__).with_name("prompts")


@dataclass(frozen=True)
class Profile:
    output: type[BaseModel]
    tools: tuple[str, ...]
    max_calls: int


PROFILES: dict[Role, Profile] = {
    "evidence": Profile(EvidenceOutput, EVIDENCE_TOOLS, 5),
    "legal-research": Profile(ResearchOutput, LEGAL_TOOLS, 7),
    "prosecution": Profile(ProsecutionOutput, LEGAL_TOOLS + EVIDENCE_TOOLS, 7),
    "defence": Profile(DefenceOutput, LEGAL_TOOLS + EVIDENCE_TOOLS, 7),
    "judge": Profile(JudgeAssistance, LEGAL_TOOLS + EVIDENCE_TOOLS, 7),
    "verification": Profile(AssistedReview, (), 0),
}

OUTPUT_SCHEMAS: dict[str, type[BaseModel]] = {
    schema.__name__: schema
    for schema in (
        EvidenceOutput,
        ResearchOutput,
        ProsecutionOutput,
        DefenceOutput,
        JudgeAssistance,
        JudgeResearch,
        PreliminaryJudgment,
        ClarificationAnswer,
        RebuttalOutput,
        JudgeFinal,
        JudgeFinalResearch,
    )
}

TASK_ROLES: dict[TaskKind, set[Role]] = {
    "initial": set(PROFILES),
    "clarification": {"evidence", "legal-research", "prosecution", "defence"},
    "rebuttal": {"prosecution", "defence"},
    "preliminary": {"judge"},
    "clarification-review": {"judge"},
    "final": {"judge"},
}


def profile(role: Role, research: bool, kind: TaskKind = "initial") -> Profile:
    if role not in TASK_ROLES[kind]:
        raise ProviderError(
            "invalid_input", f"The {role} role does not perform {kind} tasks."
        )
    selected = PROFILES[role]
    output = selected.output
    if kind == "clarification":
        output = ClarificationAnswer
    elif kind == "rebuttal":
        output = RebuttalOutput
    elif kind in {"preliminary", "clarification-review"}:
        output = PreliminaryJudgment
    elif kind == "final":
        output = JudgeFinalResearch if research else JudgeFinal
    elif role == "judge" and research:
        output = JudgeResearch
    return Profile(output, selected.tools, selected.max_calls)


TASK_PROMPTS: dict[TaskKind, str] = {
    "clarification": "task-clarification",
    "rebuttal": "task-rebuttal",
    "preliminary": "task-preliminary",
    "clarification-review": "task-preliminary",
    "final": "task-final",
}


def instructions(role: Role, research: bool, kind: TaskKind = "initial") -> str:
    def read(name: str) -> str:
        return (PROMPTS / f"{name}-v{PROMPT_VERSION}.md").read_text(encoding="utf-8")

    parts = [read("shared"), read(role)]
    if kind in TASK_PROMPTS:
        parts.append(read(TASK_PROMPTS[kind]))
    parts.append(
        "Explicit fictional/offline research simulation mode."
        if research
        else "Neutral assistance mode."
    )
    return "\n\n".join(parts)
