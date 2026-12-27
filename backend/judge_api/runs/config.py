"""Server-side run configuration, execution permissions and manifests.

Caller-supplied labels (fictional, public research, authorised benchmark) are
never sufficient on their own: remote providers, research mode and benchmark
research also need server-side settings, and remote providers need the
execution token.
"""

import hashlib
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

from judge_api.agents.handoff import canonical
from judge_api.agents.limits import resolve_limits
from judge_api.agents.registry import PROMPT_VERSION
from judge_api.agents.schemas import Dossier
from judge_api.llm.mock_provider import MOCK_MODEL
from judge_api.orchestration.policies import PROFILE_STAGES
from judge_api.orchestration.schemas import WorkflowBudgets, WorkflowConfig
from judge_api.rag.chunks import STRATEGY
from judge_api.settings import REPOSITORY_ROOT, Settings

CONFIG_VERSION = "workflow-config-1"
MANIFEST_VERSION = "1.0"
PROMPTS = Path(__file__).resolve().parents[1] / "agents" / "prompts"
ROLES = (
    "evidence",
    "legal-research",
    "prosecution",
    "defence",
    "judge",
    "verification",
)


class ExecutionDenied(Exception):
    """A run request is not permitted. ``status`` is the HTTP status."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True)
class CaseFacts:
    classification: str
    research_use: str
    status: str


def resolve_config(config: WorkflowConfig, settings: Settings) -> WorkflowConfig:
    """Apply server defaults and caps. Omitted budgets use server settings."""
    budgets = config.budgets
    if "budgets" not in config.model_fields_set:
        budgets = WorkflowBudgets(
            max_agent_executions=settings.workflow_max_agent_executions,
            max_concurrency=settings.workflow_max_concurrency,
            max_wall_seconds=settings.workflow_max_seconds,
        )
    problems = []
    if budgets.max_agent_executions > settings.workflow_max_agent_executions:
        problems.append("max_agent_executions exceeds the server limit")
    if budgets.max_concurrency > settings.workflow_max_concurrency:
        problems.append("max_concurrency exceeds the server limit")
    if budgets.max_wall_seconds > settings.workflow_max_seconds:
        problems.append("max_wall_seconds exceeds the server limit")
    if problems:
        raise ExecutionDenied(422, "; ".join(problems) + ".")
    return config.model_copy(update={"budgets": budgets})


def check_permissions(
    config: WorkflowConfig,
    case: CaseFacts,
    dossier: Dossier,
    settings: Settings,
    *,
    token_verified: bool,
) -> None:
    """Raise ExecutionDenied unless the server permits this run."""
    if not settings.workflow_execution_enabled:
        raise ExecutionDenied(503, "Workflow execution is disabled on this server.")
    if case.status != "active":
        raise ExecutionDenied(409, "Archived cases cannot start workflow runs.")
    if dossier.kind != case.classification:
        raise ExecutionDenied(409, "The revision does not match the case.")
    if config.profile != "single-agent" and case.classification == "real":
        raise ExecutionDenied(
            403,
            "Adversarial simulation requires a fictional or authorised offline "
            "benchmark case. Real cases may only use the single-agent assistance "
            "profile.",
        )
    if config.mode == "research":
        if not settings.workflow_allow_research_mode:
            raise ExecutionDenied(403, "Research mode is disabled on this server.")
        if case.classification == "real" or case.research_use == "restricted":
            raise ExecutionDenied(
                403, "Research mode is restricted to fictional or authorised cases."
            )
        if case.classification == "offline-benchmark" and not (
            settings.workflow_allow_benchmark_research
            and case.research_use == "authorised-benchmark"
            and dossier.benchmark_authorised
        ):
            raise ExecutionDenied(
                403,
                "Benchmark research needs server authorisation and an authorised "
                "benchmark case.",
            )
    if config.provider == "openai":
        if not settings.workflow_allow_remote_generation:
            raise ExecutionDenied(403, "Remote generation is disabled on this server.")
        if settings.llm_openai_api_key is None:
            raise ExecutionDenied(503, "The remote provider is not configured.")
        if not (
            config.consent_remote_generation
            and case.classification == "fictional"
            and case.research_use == "public-research"
            and dossier.public_research
        ):
            raise ExecutionDenied(
                403,
                "Remote generation requires explicit consent and a public "
                "fictional research case.",
            )
    if config.consent_remote_embedding:
        if not settings.workflow_allow_remote_embedding:
            raise ExecutionDenied(403, "Remote embedding is disabled on this server.")
        if case.research_use != "public-research":
            raise ExecutionDenied(
                403, "Remote embedding is limited to public research cases."
            )
    if (config.provider == "openai" or config.consent_remote_embedding) and not (
        token_verified
    ):
        raise ExecutionDenied(
            401, "Paid remote execution requires the server execution token."
        )


def request_digest(revision_id, config: WorkflowConfig) -> str:
    """Identity of a start request, used for idempotency and duplicates."""
    payload = {
        "revision_id": str(revision_id),
        "config": config.model_dump(mode="json", exclude={"run_id"}),
    }
    return hashlib.sha256(canonical(payload)).hexdigest()


def prompt_hashes() -> dict[str, str]:
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(PROMPTS.glob(f"*-v{PROMPT_VERSION}.md"))
    }


def git_commit(settings: Settings) -> str | None:
    """The configured commit, or the checkout's HEAD when readable."""
    if settings.app_commit:
        return settings.app_commit
    head = REPOSITORY_ROOT / ".git" / "HEAD"
    try:
        value = head.read_text(encoding="utf-8").strip()
        if value.startswith("ref: "):
            ref = value[5:]
            if ".." in ref or not ref.startswith("refs/"):
                return None
            value = (REPOSITORY_ROOT / ".git" / ref).read_text(encoding="utf-8")
            value = value.strip()
    except OSError:
        return None
    return (
        value
        if len(value) == 40 and all(c in "0123456789abcdef" for c in value)
        else None
    )


def reproducibility(config: WorkflowConfig) -> dict[str, str]:
    return {
        "input_configuration": "preserved: revision snapshot, configuration, "
        "prompt versions and hashes, corpus versions at queue time",
        "retrieved_context": "preserved as cited versioned references and the "
        "excerpts recorded in submissions; complete tool result payloads are "
        "summarised, not stored",
        "generated_output": (
            "deterministic for the mock provider with the same code version"
            if config.provider == "mock"
            else "not reproducible: remote model outputs can differ between runs"
        ),
    }


def build_manifest(
    *,
    config: WorkflowConfig,
    case_id,
    revision_id,
    revision_number: int,
    fingerprint: str,
    schema_version: str,
    case: CaseFacts,
    settings: Settings,
    corpus_versions: list[dict],
) -> dict:
    """The non-secret execution manifest captured when a run is queued."""
    retrieval_mode = config.retrieval_mode or settings.agent_retrieval_mode
    overrides = {
        role: dict(config.role_limits.get(role, {}))
        | ({"retrieval_mode": retrieval_mode})
        | ({} if config.lexical_fallback else {"lexical_fallback": False})
        for role in ROLES
    }
    limits = {
        role: resolve_limits(settings, role, overrides[role]).model_dump(mode="json")
        for role in ROLES
    }
    embedding = None
    if retrieval_mode != "lexical":
        embedding = {
            "provider": settings.rag_provider,
            "model": settings.rag_openai_model
            if settings.rag_provider == "openai"
            else ("mock" if settings.rag_provider == "mock" else None),
            "dimensions": settings.rag_openai_dimensions
            if settings.rag_provider == "openai"
            else settings.rag_mock_dimensions,
            "remote_embedding_permitted": config.consent_remote_embedding,
        }
    return {
        "manifest_version": MANIFEST_VERSION,
        "case": {
            "case_id": str(case_id),
            "revision_id": str(revision_id),
            "revision_number": revision_number,
            "dossier_fingerprint": fingerprint,
            "schema_version": schema_version,
            "classification": case.classification,
            "research_use": case.research_use,
        },
        "workflow": {
            "config_version": CONFIG_VERSION,
            "profile": config.profile,
            "mode": config.mode,
            "stages": PROFILE_STAGES[config.profile],
            "policy": config.policy.model_dump(mode="json"),
            "budgets": config.budgets.model_dump(mode="json"),
            "context_budget_tokens": config.context_budget_tokens,
        },
        "agents": {
            "prompt_version": PROMPT_VERSION,
            "prompt_sha256": prompt_hashes(),
            "limits": limits,
        },
        "provider": {
            "name": config.provider,
            "model": MOCK_MODEL
            if config.provider == "mock"
            else config.model or settings.llm_model,
            "reasoning_effort": None
            if config.provider == "mock"
            else settings.llm_reasoning_effort,
            "max_output_tokens": settings.llm_max_output_tokens,
            "timeout_seconds": settings.llm_timeout_seconds,
            "remote_generation_consented": config.consent_remote_generation,
        },
        "retrieval": {
            "mode": retrieval_mode,
            "lexical_fallback": config.lexical_fallback,
            "chunk_strategy": STRATEGY,
            "embedding": embedding,
        },
        "corpus": {
            "captured_at": "queue",
            "versions": corpus_versions,
            "note": "Corpus versions available when the run was queued. The run "
            "never substitutes a newer version for a missing historical one; gaps "
            "are reported as coverage warnings.",
        },
        "application": {
            "name": "judge-api",
            "version": version("judge-api"),
            "commit": git_commit(settings),
        },
        "reproducibility": reproducibility(config),
    }
