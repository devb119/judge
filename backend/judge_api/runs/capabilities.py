"""Read-only capability endpoints for the future frontend. No secrets."""

from typing import Literal

from fastapi import APIRouter, Request

from judge_api.agents.schemas import Contract
from judge_api.orchestration.policies import PROFILE_STAGES
from judge_api.orchestration.schemas import DeliberationPolicy, WorkflowBudgets

router = APIRouter(prefix="/config", tags=["Configuration"])

PROFILE_NOTES = {
    "single-agent": "Judge-only baseline without adversarial submissions, "
    "clarification or independent verification.",
    "independent": "Independent research and party submissions, then verification "
    "and final synthesis, without clarification or rebuttal.",
    "judge-centric": "Full bounded workflow with Judge-directed clarification, "
    "rebuttal and verification (default).",
}
DISCLAIMER = (
    "JUDGE is a research prototype for human-centred judicial decision support. "
    "It is not an approved judicial decision-making system. Real-case support "
    "means local assistance only, never outcome recommendations."
)


class WorkflowProfile(Contract):
    name: str
    description: str
    stages: list[str]
    adversarial: bool
    real_cases: bool
    default: bool


class ProviderInfo(Contract):
    name: Literal["mock", "openai"]
    remote: bool
    configured: bool
    enabled: bool
    requires_execution_token: bool
    default_model: str | None
    note: str


class Capabilities(Contract):
    disclaimer: str
    jurisdiction: str
    corpus_note: str
    modes: list[str]
    case_classifications: list[str]
    research_uses: dict[str, list[str]]
    permissions: dict[str, bool]
    worker: dict[str, int | bool | float]
    budgets: dict[str, dict]
    limits: dict[str, int | float]
    sse: dict[str, float | str]
    access: dict[str, object]


@router.get("/workflow-profiles")
async def workflow_profiles() -> list[WorkflowProfile]:
    return [
        WorkflowProfile(
            name=name,
            description=PROFILE_NOTES[name],
            stages=list(stages),
            adversarial=name != "single-agent",
            real_cases=name == "single-agent",
            default=name == "judge-centric",
        )
        for name, stages in PROFILE_STAGES.items()
    ]


@router.get("/providers")
async def providers(request: Request) -> list[ProviderInfo]:
    settings = request.app.state.settings
    return [
        ProviderInfo(
            name="mock",
            remote=False,
            configured=True,
            enabled=True,
            requires_execution_token=False,
            default_model="judge-mock",
            note="Deterministic offline provider for development and tests.",
        ),
        ProviderInfo(
            name="openai",
            remote=True,
            configured=settings.llm_openai_api_key is not None,
            enabled=settings.workflow_allow_remote_generation,
            requires_execution_token=True,
            default_model=settings.llm_model,
            note="Paid remote generation. Public fictional research cases only, "
            "with explicit consent, server enablement and the execution token.",
        ),
    ]


@router.get("/capabilities")
async def capabilities(request: Request) -> Capabilities:
    from judge_api.cases.schemas import ALLOWED_RESEARCH_USE

    settings = request.app.state.settings
    manager = getattr(request.app.state, "manager", None)
    return Capabilities(
        disclaimer=DISCLAIMER,
        jurisdiction="Queensland, Australia",
        corpus_note="The legislation corpus covers three Queensland Acts. It has no "
        "comprehensive legislation, case law or precedent coverage.",
        modes=["assistance", "research"],
        case_classifications=["fictional", "offline-benchmark", "real"],
        research_uses={k: list(v) for k, v in ALLOWED_RESEARCH_USE.items()},
        permissions={
            "execution_enabled": settings.workflow_execution_enabled,
            "remote_generation": settings.workflow_allow_remote_generation,
            "remote_embedding": settings.workflow_allow_remote_embedding,
            "research_mode": settings.workflow_allow_research_mode,
            "benchmark_research": settings.workflow_allow_benchmark_research,
            "case_deletion": settings.cases_allow_deletion,
        },
        worker={
            "enabled": settings.workflow_worker_enabled,
            "running": bool(manager and manager.running),
            "max_concurrent_runs": settings.workflow_max_concurrent_runs,
            "max_queued_runs": settings.workflow_max_queued_runs,
            "lease_seconds": settings.workflow_lease_seconds,
        },
        budgets={
            "server_maximum": {
                "max_agent_executions": settings.workflow_max_agent_executions,
                "max_concurrency": settings.workflow_max_concurrency,
                "max_wall_seconds": settings.workflow_max_seconds,
            },
            "defaults": WorkflowBudgets(
                max_agent_executions=settings.workflow_max_agent_executions,
                max_concurrency=settings.workflow_max_concurrency,
                max_wall_seconds=settings.workflow_max_seconds,
            ).model_dump(mode="json"),
            "policy_defaults": DeliberationPolicy().model_dump(mode="json"),
        },
        limits={
            "page_limit": settings.api_page_limit,
            "event_page_limit": settings.event_page_limit,
            "max_request_bytes": settings.max_request_bytes,
            "max_evidence_items": 18,
            "max_evidence_characters": 1600,
            "max_charges": 6,
            "max_disputed_claims": 12,
            "max_legal_questions": 6,
        },
        sse={
            "heartbeat_seconds": settings.sse_heartbeat_seconds,
            "poll_seconds": settings.sse_poll_seconds,
            "delivery": "at-least-once; deduplicate by SSE id (sequence)",
        },
        access={
            "boundary": "local networks or execution token",
            "allowed_networks": settings.execution_allowed_networks,
            "execution_token_configured": settings.execution_token is not None,
            "production_ready": False,
        },
    )
