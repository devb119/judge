"""Immutable experiment manifests.

The manifest records everything needed to understand and re-run an
experiment's configuration: software, database, dataset and corpus
fingerprints, prompts, conditions, budgets, pricing, metric and rubric
versions and the known limitations. It holds no credentials, no evidence
text and no model reasoning. A seed fixes observation order only; remote
model outputs are not reproducible.
"""

import platform
import subprocess
import sys
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from judge_api.agents.registry import PROMPT_VERSION
from judge_api.evaluation import EVALUATION_VERSION
from judge_api.evaluation.conditions import CONDITIONS, NOT_IMPLEMENTED
from judge_api.evaluation.corpus import CorpusSnapshot
from judge_api.evaluation.datasets import (
    Dataset,
    dataset_fingerprint,
    input_fingerprint,
    label_fingerprint,
)
from judge_api.evaluation.plan import Plan, price_table
from judge_api.evaluation.spec import ExperimentSpec
from judge_api.runs.config import CONFIG_VERSION, prompt_hashes
from judge_api.settings import REPOSITORY_ROOT, Settings

MANIFEST_VERSION = "experiment-manifest-1"
METRICS_VERSION = "metrics-1.0"
RUBRIC_VERSION = "rubric-1.0"
PACKAGES = ("judge-api", "fastapi", "pydantic", "sqlalchemy", "asyncpg", "openai")

LIMITATIONS = [
    "The benchmark is a small fictional development set. It is not "
    "representative of Queensland criminal cases.",
    "Annotations are drafts by the development assistant unless their status "
    "says otherwise. Draft labels are not expert ground truth.",
    "The corpus holds a limited set of current Queensland Acts. Coverage gaps "
    "are reported, never filled with other versions.",
    "Citation identity checks confirm that a reference resolves. They do not "
    "establish that the provision supports the proposition.",
    "Automatic issue matching is lexical and unvalidated. It is not a "
    "substitute for human review.",
    "Remote model outputs vary between identical runs. The seed fixes only "
    "the order of observations.",
    "Mock-provider runs validate the pipeline. They are not evidence about "
    "legal reasoning quality.",
]


def git_state() -> dict:
    def run(*args: str) -> str | None:
        try:
            result = subprocess.run(
                ["git", *args],
                cwd=REPOSITORY_ROOT,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return result.stdout.strip() if result.returncode == 0 else None

    commit = run("rev-parse", "HEAD")
    status = run("status", "--porcelain")
    return {
        "commit": commit,
        "dirty": None if status is None else bool(status),
        "changed_paths": None if status is None else len(status.splitlines()),
    }


def package_versions() -> dict[str, str | None]:
    found = {}
    for name in PACKAGES:
        try:
            found[name] = version(name)
        except PackageNotFoundError:
            found[name] = None
    return found


async def database_state(session: AsyncSession) -> dict:
    server = await session.scalar(text("SHOW server_version"))
    vector = await session.scalar(
        text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
    )
    revision = await session.scalar(text("SELECT version_num FROM alembic_version"))
    return {"server_version": server, "pgvector": vector, "alembic_revision": revision}


def build_manifest(
    *,
    spec: ExperimentSpec,
    plan: Plan,
    dataset: Dataset,
    corpus: CorpusSnapshot,
    database: dict,
    settings: Settings,
    validation: list[dict],
) -> dict:
    table = price_table(spec)
    return {
        "manifest_version": MANIFEST_VERSION,
        "evaluation_version": EVALUATION_VERSION,
        "created_at": datetime.now(UTC).isoformat(),
        "experiment": {
            "experiment_id": spec.experiment_id,
            "name": spec.name,
            "stage": spec.stage,
            "research_question": spec.research_question,
            "hypotheses": spec.hypotheses,
            "spec_sha256": plan.spec_sha256,
            "seed": spec.seed,
            "order": spec.order,
            "repetitions": spec.repetitions,
            "concurrency": spec.concurrency,
            "budget_protocol": spec.budget_protocol,
            "total_budget": spec.total_budget.model_dump(mode="json"),
            "failure_policy": spec.failure_policy.model_dump(mode="json"),
            "seed_note": "The seed fixes observation order. It does not make "
            "model outputs reproducible.",
        },
        "software": {
            **git_state(),
            "python": sys.version.split()[0],
            "platform": platform.platform(terse=True),
            "packages": package_versions(),
            "workflow_config_version": CONFIG_VERSION,
        },
        "database": database,
        "dataset": {
            "dataset_id": dataset.info.dataset_id,
            "version": dataset.info.version,
            "split": spec.dataset.split,
            "cases": plan.cases,
            "input_fingerprint": input_fingerprint(dataset),
            "label_fingerprint": label_fingerprint(dataset),
            "dataset_fingerprint": dataset_fingerprint(dataset),
            "frozen": dataset.frozen is not None,
            "representativeness": dataset.info.representativeness,
        },
        "corpus": corpus.model_dump(mode="json"),
        "prompts": {"version": PROMPT_VERSION, "sha256": prompt_hashes()},
        "provider": {
            "name": spec.base.provider,
            "model": spec.base.model,
            "reasoning_effort": None
            if spec.base.provider == "mock"
            else settings.llm_reasoning_effort,
            "max_output_tokens": settings.llm_max_output_tokens,
            "remote_generation_consented": spec.base.consent_remote_generation,
            "remote_embedding_consented": spec.base.consent_remote_embedding,
        },
        "retrieval": {
            "base_mode": spec.base.retrieval_mode,
            "lexical_fallback": spec.base.lexical_fallback,
            "embedding_provider": settings.rag_provider,
        },
        "conditions": {
            cid: {
                "definition": CONDITIONS[cid].model_dump(mode="json"),
                "config": next(
                    o.config.model_dump(mode="json")
                    for o in plan.observations
                    if o.condition == cid
                )
                if plan.observations
                else None,
            }
            for cid in spec.conditions
        },
        "conditions_not_implemented": NOT_IMPLEMENTED,
        "pricing": table.model_dump(mode="json") if table else None,
        "usage_bound": plan.worst_case.model_dump(mode="json"),
        "metrics_version": METRICS_VERSION,
        "rubric_version": RUBRIC_VERSION,
        "validation": validation,
        "warnings": plan.warnings,
        "limitations": LIMITATIONS,
    }
