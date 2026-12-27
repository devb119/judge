"""Validated retrieval, context and execution limits for individual agents."""

from typing import Literal

from pydantic import Field, ValidationError

from judge_api.agents.schemas import Contract, Role
from judge_api.settings import Settings


class AgentLimits(Contract):
    retrieval_mode: Literal["lexical", "semantic", "hybrid"] = "lexical"
    # When semantic or hybrid retrieval is unavailable, lexical results are used
    # only if this is true. The fallback is always reported as a warning.
    lexical_fallback: bool = True
    top_k: int = Field(default=3, ge=1, le=10)
    excerpt_tokens: int = Field(default=100, ge=40, le=800)
    max_segments: int = Field(default=2, ge=1, le=8)
    search_context_tokens: int = Field(default=230, ge=0, le=2000)
    hierarchy_tokens: int = Field(default=70, ge=20, le=600)
    hierarchy_items: int = Field(default=4, ge=1, le=20)
    legal_context_tokens: int = Field(default=3000, ge=200, le=20000)
    max_tool_calls: int | None = Field(default=None, ge=0, le=20)
    max_input_tokens: int = Field(default=12000, ge=1000, le=100000)
    max_output_tokens: int = Field(default=1500, ge=128, le=8000)


ROLE_KEYS = {
    "evidence",
    "legal-research",
    "prosecution",
    "defence",
    "judge",
    "verification",
}


def resolve_limits(
    settings: Settings, role: Role, overrides: dict | None = None
) -> AgentLimits:
    """Combine global settings, a role-specific override and caller overrides."""
    base = {
        "retrieval_mode": settings.agent_retrieval_mode,
        "lexical_fallback": settings.agent_lexical_fallback,
        "top_k": settings.agent_retrieval_top_k,
        "excerpt_tokens": settings.agent_excerpt_tokens,
        "max_segments": settings.agent_max_segments,
        "search_context_tokens": settings.agent_search_context_tokens,
        "hierarchy_tokens": settings.agent_hierarchy_tokens,
        "hierarchy_items": settings.agent_hierarchy_items,
        "legal_context_tokens": settings.agent_legal_context_tokens,
        "max_input_tokens": settings.agent_max_input_tokens,
        "max_output_tokens": settings.llm_max_output_tokens,
    }
    unknown = set(settings.agent_role_limits) - ROLE_KEYS
    if unknown:
        raise ValueError(f"Unknown roles in agent role limits: {sorted(unknown)}")
    try:
        return AgentLimits.model_validate(
            base | settings.agent_role_limits.get(role, {}) | (overrides or {})
        )
    except ValidationError as exc:
        raise ValueError("Agent limits are outside their validated bounds.") from exc
