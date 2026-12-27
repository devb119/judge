from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

from judge_api.agents.schemas import (
    AssistedReview,
    DefenceOutput,
    EvidenceOutput,
    JudgeAssistance,
    JudgeResearch,
    ProsecutionOutput,
    ResearchOutput,
    Role,
)
from judge_api.agents.tools import EVIDENCE_TOOLS, LEGAL_TOOLS

PROMPT_VERSION = "1.0"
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


def profile(role: Role, research: bool) -> Profile:
    selected = PROFILES[role]
    if role == "judge" and research:
        return Profile(JudgeResearch, selected.tools, selected.max_calls)
    return selected


def instructions(role: Role, research: bool) -> str:
    common = (PROMPTS / f"shared-v{PROMPT_VERSION}.md").read_text(encoding="utf-8")
    role_text = (PROMPTS / f"{role}-v{PROMPT_VERSION}.md").read_text(encoding="utf-8")
    mode = (
        "Explicit fictional/offline research simulation mode."
        if research
        else "Neutral assistance mode."
    )
    return f"{common}\n\n{role_text}\n\n{mode}"
