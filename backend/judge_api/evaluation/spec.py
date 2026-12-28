"""Typed experiment specifications, loaded from JSON or TOML files.

A specification is immutable once an experiment is created from it: the
stored copy and its SHA-256 are part of the experiment manifest.
"""

import hashlib
import json
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from judge_api.agents.handoff import canonical
from judge_api.agents.schemas import Contract
from judge_api.evaluation.conditions import (
    CONDITIONS,
    BaseSettings,
    BudgetProtocol,
)
from judge_api.evaluation.schemas import SEMVER, SLUG, AnnotationStatus

SPEC_VERSION = "experiment-spec-1"


class DatasetSelection(Contract):
    dataset_id: str = Field(pattern=SLUG)
    version: str = Field(pattern=SEMVER)
    split: Literal["development", "validation", "test", "all"]
    cases: list[str] | None = Field(default=None, max_length=200)
    max_cases: int | None = Field(default=None, ge=1, le=200)


class TotalBudget(Contract):
    """Global caps across the whole experiment. Scheduling stops before any
    new run whose worst-case usage would exceed them."""

    max_runs: int = Field(ge=1, le=2000)
    max_input_tokens: int | None = Field(default=None, ge=1000)
    max_output_tokens: int | None = Field(default=None, ge=500)
    max_cost: float | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")


class FailurePolicy(Contract):
    """Failed, interrupted and budget-exhausted observations are always kept
    and reported. Nothing is retried automatically: an interrupted paid call
    is never repeated. Re-running a failed observation needs a new experiment
    (with its own specification) so the original attempt stays in the record.
    """

    stop_after_failures: int | None = Field(default=None, ge=1, le=1000)


class AnnotationRequirement(Contract):
    minimum_status: AnnotationStatus = "draft"
    human_review_required: bool = False


class ExperimentSpec(Contract):
    spec_version: Literal["experiment-spec-1"] = SPEC_VERSION
    experiment_id: str = Field(pattern=SLUG)
    name: str = Field(min_length=3, max_length=160)
    research_question: str = Field(min_length=3, max_length=1000)
    hypotheses: list[str] = Field(default_factory=list, max_length=10)
    stage: Literal["engineering-pilot", "pilot", "confirmatory", "exploratory"]
    dataset: DatasetSelection
    conditions: list[str] = Field(min_length=1, max_length=12)
    base: BaseSettings = Field(default_factory=BaseSettings)
    budget_protocol: BudgetProtocol = "natural"
    repetitions: int = Field(default=1, ge=1, le=10)
    seed: int = Field(default=20261228, ge=0, le=2**31 - 1)
    order: Literal["randomised", "case-blocked", "as-listed"] = "randomised"
    concurrency: int = Field(default=1, ge=1, le=4)
    total_budget: TotalBudget
    pricing_file: str | None = Field(default=None, max_length=300)
    failure_policy: FailurePolicy = Field(default_factory=FailurePolicy)
    annotation: AnnotationRequirement = Field(default_factory=AnnotationRequirement)
    output_directory: str = Field(
        default="evaluation-output", pattern=r"^[A-Za-z0-9._/-]{1,200}$"
    )
    notes: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def check(self):
        unknown = [c for c in self.conditions if c not in CONDITIONS]
        if unknown:
            raise ValueError("Unknown conditions: " + ", ".join(unknown))
        if len(set(self.conditions)) != len(self.conditions):
            raise ValueError("Conditions must be unique.")
        if ".." in self.output_directory.split("/") or self.output_directory.startswith(
            "/"
        ):
            raise ValueError("The output directory must be a relative path.")
        if self.base.provider == "openai" and not self.base.model:
            raise ValueError("A live experiment must name the model.")
        if self.base.provider == "openai" and not self.base.consent_remote_generation:
            raise ValueError(
                "A live experiment needs explicit remote generation consent."
            )
        if self.base.provider == "mock" and self.base.model:
            raise ValueError("The mock provider has no model setting.")
        if self.stage == "confirmatory" and self.dataset.split != "test":
            raise ValueError("Confirmatory experiments use the held-out test split.")
        return self


def spec_sha256(spec: ExperimentSpec) -> str:
    return hashlib.sha256(canonical(spec.model_dump(mode="json"))).hexdigest()


def load_spec(path: Path) -> ExperimentSpec:
    text = path.read_text(encoding="utf-8")
    data = tomllib.loads(text) if path.suffix == ".toml" else json.loads(text)
    return ExperimentSpec.model_validate(data)
