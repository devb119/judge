"""Experimental conditions: baselines and one-factor ablations.

Every condition is expressed through existing, validated ``WorkflowConfig``
settings. No condition adds a research-only switch to the workflow engine,
and none can disable mandatory structural, provenance or output checks: the
deterministic workflow checks and final verification run in every profile.

Baselines differ by workflow profile. Each ablation changes exactly one
factor relative to its reference condition; ``check_isolation`` enforces this
with the comparability checker before an experiment can be planned.
"""

from typing import Literal

from pydantic import Field

from judge_api.agents.schemas import Contract
from judge_api.orchestration.schemas import (
    DeliberationPolicy,
    ProfileName,
    WorkflowBudgets,
    WorkflowConfig,
)

BudgetProtocol = Literal["natural", "budget-controlled"]
RetrievalMode = Literal["lexical", "semantic", "hybrid"]


class Condition(Contract):
    id: str = Field(pattern=r"^[a-z][a-z0-9-]{1,48}$")
    label: str
    kind: Literal["baseline", "ablation"]
    profile: ProfileName
    description: str
    # The reference condition an ablation is compared with, and the single
    # comparability dimension it changes.
    reference: str | None = None
    factor: str | None = None
    policy: dict[str, int] = Field(default_factory=dict)
    assisted_verification: bool | None = None
    retrieval_mode: RetrievalMode | None = None
    context_budget_tokens: int | None = None
    budgets: dict[str, int | float] = Field(default_factory=dict)


CONDITIONS: dict[str, Condition] = {
    c.id: c
    for c in [
        Condition(
            id="single-agent",
            label="Single agent",
            kind="baseline",
            profile="single-agent",
            description="One synthesis agent over the same dossier, tools and corpus, "
            "followed by the same final structural verification.",
        ),
        Condition(
            id="independent",
            label="Independent multi-agent",
            kind="baseline",
            profile="independent",
            description="Independent research and party submissions with "
            "verification, without Judge-directed clarification or rebuttal.",
        ),
        Condition(
            id="judge-centric",
            label="Judge-centric deliberation",
            kind="baseline",
            profile="judge-centric",
            description="The full workflow: independent submissions, Judge-directed "
            "clarification, targeted rebuttal, verification and neutral synthesis.",
        ),
        Condition(
            id="jc-no-clarification",
            label="Judge-centric without clarification",
            kind="ablation",
            profile="judge-centric",
            reference="judge-centric",
            factor="deliberation_policy",
            policy={"max_clarification_rounds": 0},
            description="No Judge clarification rounds; everything else unchanged.",
        ),
        Condition(
            id="jc-one-clarification",
            label="Judge-centric with one clarification round",
            kind="ablation",
            profile="judge-centric",
            reference="judge-centric",
            factor="deliberation_policy",
            policy={"max_clarification_rounds": 1},
            description="Clarification capped at one round (reduced deliberation).",
        ),
        Condition(
            id="jc-no-rebuttal",
            label="Judge-centric without rebuttal",
            kind="ablation",
            profile="judge-centric",
            reference="judge-centric",
            factor="deliberation_policy",
            policy={"rebuttal_rounds": 0},
            description="No targeted rebuttal round; everything else unchanged.",
        ),
        Condition(
            id="jc-no-semantic-verification",
            label="Judge-centric without assisted semantic verification",
            kind="ablation",
            profile="judge-centric",
            reference="judge-centric",
            factor="verification_policy",
            assisted_verification=False,
            description="The Verification Agent still performs independent "
            "reference checks and the deterministic workflow checks still run; "
            "only the model-assisted substantive review is switched off.",
        ),
        Condition(
            id="jc-lexical",
            label="Judge-centric, lexical retrieval",
            kind="ablation",
            profile="judge-centric",
            reference="judge-centric",
            factor="retrieval",
            retrieval_mode="lexical",
            description="Agents retrieve with lexical search only.",
        ),
        Condition(
            id="jc-semantic",
            label="Judge-centric, semantic retrieval",
            kind="ablation",
            profile="judge-centric",
            reference="judge-centric",
            factor="retrieval",
            retrieval_mode="semantic",
            description="Agents retrieve with semantic search (requires a "
            "complete compatible embedding index).",
        ),
        Condition(
            id="jc-hybrid",
            label="Judge-centric, hybrid retrieval",
            kind="ablation",
            profile="judge-centric",
            reference="judge-centric",
            factor="retrieval",
            retrieval_mode="hybrid",
            description="Agents retrieve with hybrid lexical and semantic search.",
        ),
        Condition(
            id="jc-reduced-executions",
            label="Judge-centric, reduced execution budget",
            kind="ablation",
            profile="judge-centric",
            reference="judge-centric",
            factor="execution_budget",
            # Below the 12 executions the full mock workflow uses, so the cap
            # binds during deliberation (the base pipeline needs 9). The
            # analysis manipulation check reports whether it bound.
            budgets={"max_agent_executions": 10},
            description="At most 10 agent executions; the workflow must terminate "
            "within the reduced budget and report what it could not do.",
        ),
        Condition(
            id="jc-reduced-context",
            label="Judge-centric, reduced context",
            kind="ablation",
            profile="judge-centric",
            reference="judge-centric",
            factor="context_budget",
            context_budget_tokens=4000,
            description="Judge context budget reduced to 4,000 estimated tokens.",
        ),
    ]
}

# Conditions considered and deliberately not implemented, with the reason.
NOT_IMPLEMENTED = {
    "no-adversarial-parties": "Removing Prosecution and Defence from the "
    "Judge-centric profile leaves no submissions to clarify or rebut; the "
    "comparison is already represented by the single-agent baseline.",
    "enhanced-single-agent-self-review": "A self-review loop needs a new "
    "workflow stage. Adding it would change the engine under study; it is "
    "listed as future work rather than approximated.",
}


class BaseSettings(Contract):
    """Settings shared by every condition in an experiment."""

    provider: Literal["mock", "openai"] = "mock"
    model: str | None = None
    retrieval_mode: RetrievalMode = "lexical"
    lexical_fallback: bool = True
    assisted_verification: bool = True
    context_budget_tokens: int = Field(default=10_000, ge=500, le=90_000)
    policy: DeliberationPolicy = Field(default_factory=DeliberationPolicy)
    budgets: WorkflowBudgets = Field(default_factory=WorkflowBudgets)
    consent_remote_generation: bool = False
    consent_remote_embedding: bool = False


# Natural-budget caps per profile. Under the budget-controlled protocol every
# condition gets the experiment's common caps instead.
NATURAL_EXECUTIONS = {"single-agent": 4, "independent": 16, "judge-centric": 24}


def condition_config(
    condition: Condition, base: BaseSettings, protocol: BudgetProtocol
) -> WorkflowConfig:
    budgets = base.budgets.model_dump()
    if protocol == "natural":
        budgets["max_agent_executions"] = min(
            budgets["max_agent_executions"], NATURAL_EXECUTIONS[condition.profile]
        )
    budgets |= condition.budgets
    policy = base.policy.model_dump() | condition.policy
    return WorkflowConfig(
        profile=condition.profile,
        mode="research",
        research_authorised=True,
        policy=DeliberationPolicy(**policy),
        budgets=WorkflowBudgets(**budgets),
        provider=base.provider,
        model=base.model,
        consent_remote_generation=base.consent_remote_generation,
        consent_remote_embedding=base.consent_remote_embedding,
        assisted_verification=base.assisted_verification
        if condition.assisted_verification is None
        else condition.assisted_verification,
        retrieval_mode=condition.retrieval_mode or base.retrieval_mode,
        lexical_fallback=base.lexical_fallback,
        context_budget_tokens=condition.context_budget_tokens
        or base.context_budget_tokens,
    )


def check_isolation(
    ids: list[str], base: BaseSettings, protocol: BudgetProtocol
) -> list[str]:
    """Problems with the condition set; empty when every ablation is isolated."""
    from judge_api.evaluation.comparability import compare

    problems = []
    for cid in ids:
        condition = CONDITIONS.get(cid)
        if condition is None:
            problems.append(f"Unknown condition {cid!r}.")
            continue
        if condition.kind != "ablation":
            continue
        if condition.reference not in ids:
            problems.append(
                f"Ablation {cid} needs its reference condition {condition.reference}."
            )
            continue
        runs = []
        for name in (condition.reference, cid):
            config = condition_config(CONDITIONS[name], base, protocol)
            runs.append(
                {
                    "id": name,
                    "config": config.model_dump(mode="json"),
                    "manifest": {"retrieval": {"mode": config.retrieval_mode}},
                }
            )
        result = compare(runs, intended=[condition.factor])
        if result.verdict != "differs-only-in-intended":
            problems.append(
                f"Ablation {cid} does not isolate {condition.factor}: {result.summary}"
            )
    return problems
