"""Scientific comparability of workflow runs.

Two runs are never comparable merely because they share a case. The checker
extracts each controlled dimension from the run's frozen configuration and
manifest, lists every difference, and classifies it as *intended* (the
variable under study) or *confounding* (anything else). Only when every
difference is intended, and the runs share the same inputs and corpus, does
the verdict say the runs differ only in the intended dimensions.
"""

import hashlib
from typing import Any, Literal

from pydantic import Field

from judge_api.agents.handoff import canonical
from judge_api.agents.schemas import Contract

COMPARABILITY_VERSION = "comparability-1"

Verdict = Literal[
    "identical-configuration",
    "differs-only-in-intended",
    "confounded",
    "not-comparable",
]


def _get(data: dict, path: str):
    node: Any = data
    for part in path.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node


def corpus_digest(versions: list[dict] | None) -> str | None:
    """Digest of the corpus versions a run's manifest captured at queue time."""
    if not versions:
        return None
    rows = sorted(
        (
            {
                k: v.get(k)
                for k in (
                    "version_id",
                    "official_id",
                    "official_version_id",
                    "effective_from",
                    "effective_to",
                    "parsed_sha256",
                    "status",
                )
            }
            for v in versions
        ),
        key=lambda r: str(r["version_id"]),
    )
    return hashlib.sha256(canonical(rows)).hexdigest()


def _digest(value) -> str | None:
    if value in (None, {}, []):
        return None
    return hashlib.sha256(canonical(value)).hexdigest()


# (dimension, label, group, extractor over {"config", "manifest", "run"})
DIMENSIONS: list[tuple[str, str, str]] = [
    ("dossier_fingerprint", "Dossier fingerprint", "input"),
    ("revision_id", "Case revision", "input"),
    ("corpus", "Corpus snapshot", "corpus"),
    ("legal_versions", "Legal document versions", "corpus"),
    ("retrieval", "Retrieval configuration", "retrieval"),
    ("embedding_space", "Embedding space", "retrieval"),
    ("provider", "Provider", "model"),
    ("model", "Model", "model"),
    ("reasoning_effort", "Reasoning effort", "model"),
    ("prompt_version", "Prompt version", "prompts"),
    ("prompt_hashes", "Prompt hashes", "prompts"),
    ("profile", "Workflow profile", "workflow"),
    ("mode", "Workflow mode", "workflow"),
    ("stages", "Planned stages", "workflow"),
    ("deliberation_policy", "Deliberation policy", "workflow"),
    ("verification_policy", "Verification policy", "workflow"),
    ("ablation", "Ablation settings", "workflow"),
    ("context_budget", "Context budgets", "budgets"),
    ("token_budget", "Token budgets", "budgets"),
    ("tool_budget", "Tool budgets", "budgets"),
    ("execution_budget", "Execution and time budgets", "budgets"),
    ("application", "Application version and commit", "software"),
]
DIMENSION_NAMES = [d[0] for d in DIMENSIONS]
# Dimensions that make runs non-comparable when they differ, unless intended.
INPUT_DIMENSIONS = {"dossier_fingerprint", "corpus", "legal_versions"}


def facets(run: dict) -> dict[str, Any]:
    """Controlled dimensions of one run detail (as stored by the run API)."""
    config = run.get("config") or {}
    manifest = run.get("manifest") or {}
    budgets = config.get("budgets") or {}
    limits = _get(manifest, "agents.limits") or {}
    per_role = lambda keys: {  # noqa: E731
        role: {k: v for k, v in (values or {}).items() if k in keys}
        for role, values in sorted(limits.items())
    }
    return {
        "dossier_fingerprint": run.get("dossier_fingerprint")
        or _get(manifest, "case.dossier_fingerprint"),
        "revision_id": str(
            run.get("revision_id") or _get(manifest, "case.revision_id")
        ),
        "corpus": corpus_digest(_get(manifest, "corpus.versions")),
        "legal_versions": sorted(
            f"{v.get('official_id')}:"
            f"{v.get('official_version_id') or v.get('version_key')}"
            for v in (_get(manifest, "corpus.versions") or [])
        ),
        "retrieval": {
            "mode": _get(manifest, "retrieval.mode") or config.get("retrieval_mode"),
            "lexical_fallback": config.get("lexical_fallback", True),
            "chunk_strategy": _get(manifest, "retrieval.chunk_strategy"),
            "limits": per_role({"top_k", "excerpt_tokens", "max_segments"}),
        },
        "embedding_space": _get(manifest, "retrieval.embedding"),
        "provider": config.get("provider") or _get(manifest, "provider.name"),
        "model": _get(manifest, "provider.model") or config.get("model"),
        "reasoning_effort": _get(manifest, "provider.reasoning_effort"),
        "prompt_version": _get(manifest, "agents.prompt_version"),
        "prompt_hashes": _digest(_get(manifest, "agents.prompt_sha256")),
        "profile": config.get("profile"),
        "mode": config.get("mode"),
        "stages": _get(manifest, "workflow.stages"),
        "deliberation_policy": config.get("policy"),
        "verification_policy": {
            "assisted_verification": config.get("assisted_verification", False),
        },
        "ablation": config.get("ablation"),
        "context_budget": {
            "workflow": config.get("context_budget_tokens"),
            "roles": per_role(
                {
                    "search_context_tokens",
                    "legal_context_tokens",
                    "max_input_tokens",
                    "hierarchy_tokens",
                }
            ),
        },
        "token_budget": {
            k: budgets.get(k) for k in ("max_input_tokens", "max_output_tokens")
        }
        | {"role_limits": config.get("role_limits")},
        "tool_budget": {"max_tool_calls": budgets.get("max_tool_calls")}
        | {"roles": per_role({"max_tool_calls"})},
        "execution_budget": {
            k: budgets.get(k)
            for k in (
                "max_agent_executions",
                "max_concurrency",
                "max_wall_seconds",
                "agent_timeout_seconds",
            )
        },
        "application": {
            "version": _get(manifest, "application.version"),
            "commit": _get(manifest, "application.commit"),
        },
    }


class Difference(Contract):
    dimension: str
    label: str
    group: str
    classification: Literal["intended", "confounding"]
    values: list[Any]


class Comparability(Contract):
    comparability_version: Literal["comparability-1"] = COMPARABILITY_VERSION
    run_ids: list[str]
    intended: list[str]
    verdict: Verdict
    summary: str
    differences: list[Difference]
    matched: list[str]
    unknown: list[str] = Field(
        default_factory=list,
        description="Dimensions not recorded for at least one run.",
    )
    notes: list[str] = Field(default_factory=list)


def compare(runs: list[dict], intended: list[str] | None = None) -> Comparability:
    """Compare run details. ``intended`` names the dimensions under study."""
    intended = [d for d in (intended or []) if d in DIMENSION_NAMES]
    ids = [str(r.get("id")) for r in runs]
    if len(runs) < 2:
        return Comparability(
            run_ids=ids,
            intended=intended,
            verdict="not-comparable",
            summary="At least two runs are needed for a comparison.",
            differences=[],
            matched=[],
        )
    rows = [facets(r) for r in runs]
    differences, matched, unknown = [], [], []
    for name, label, group in DIMENSIONS:
        values = [row[name] for row in rows]
        if all(v is None for v in values):
            unknown.append(name)
            continue
        if any(v is None for v in values) and name not in intended:
            unknown.append(name)
        if len({hashlib.sha256(canonical(v)).hexdigest() for v in values}) == 1:
            matched.append(name)
            continue
        differences.append(
            Difference(
                dimension=name,
                label=label,
                group=group,
                classification="intended" if name in intended else "confounding",
                values=values,
            )
        )
    confounders = [d for d in differences if d.classification == "confounding"]
    notes = [
        "Matching configuration does not make outputs reproducible: remote model "
        "outputs can differ between identical runs.",
    ]
    if any(r.get("manifest", {}).get("demo_replay") for r in runs):
        notes.append("Demo replays are not independent observations.")
    if any(
        r.get("provider") == "mock" or (r.get("config") or {}).get("provider") == "mock"
        for r in runs
    ):
        notes.append(
            "Mock-provider outputs are deterministic fixtures, not legal analysis; "
            "they validate the pipeline, not reasoning quality."
        )
    if any(name in INPUT_DIMENSIONS for name in (d.dimension for d in confounders)):
        verdict: Verdict = "not-comparable"
        summary = (
            "The runs used different inputs or corpus versions, so differences in "
            "their outputs cannot be attributed to the workflow."
        )
    elif confounders:
        verdict = "confounded"
        summary = (
            f"{len(confounders)} uncontrolled difference(s): "
            + ", ".join(d.label for d in confounders)
            + ". Any difference in outcomes may be due to these."
        )
    elif differences:
        verdict = "differs-only-in-intended"
        summary = (
            "The runs differ only in the intended dimension(s): "
            + ", ".join(d.label for d in differences)
            + "."
        )
    else:
        verdict = "identical-configuration"
        summary = "The recorded configuration is identical; the runs are repetitions."
    if unknown:
        notes.append(
            "Not recorded for every run, so not verified: "
            + ", ".join(sorted(set(unknown)))
        )
    return Comparability(
        run_ids=ids,
        intended=intended,
        verdict=verdict,
        summary=summary,
        differences=differences,
        matched=matched,
        unknown=sorted(set(unknown)),
        notes=notes,
    )
