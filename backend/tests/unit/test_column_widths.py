"""Every enumerated value must fit its PostgreSQL column.

The in-memory store double cannot detect VARCHAR overflow, so this check keeps
the persistence models aligned with the contract vocabularies offline.
"""

import re
from typing import get_args

import pytest

from judge_api.agents.schemas import Mode, Role, TaskKind
from judge_api.agents.tools import AuthorityStatus
from judge_api.cases.schemas import (
    CaseClassification,
    CaseStatus,
    EvidenceChange,
    ResearchUse,
    RevisionSource,
)
from judge_api.llm.base import ErrorCode
from judge_api.orchestration.schemas import (
    ProfileName,
    TerminationReason,
    UsageBasis,
    WorkflowStage,
    WorkflowStatus,
)
from judge_api.persistence import models
from judge_api.runs.config import CONFIG_VERSION
from judge_api.runs.schemas import RunStatus

EVENT_SOURCE = "judge_api/orchestration/workflow.py"


def width(table, column: str) -> int:
    return table.__table__.c[column].type.length


CASES = [
    (models.Case, "classification", get_args(CaseClassification)),
    (models.Case, "research_use", get_args(ResearchUse)),
    (models.Case, "status", get_args(CaseStatus)),
    (models.CaseRevision, "source", get_args(RevisionSource)),
    (models.RevisionEvidence, "kind", models.EVIDENCE_KINDS),
    (models.RevisionEvidence, "change", get_args(EvidenceChange)),
    (models.WorkflowRun, "status", get_args(RunStatus)),
    (models.WorkflowRun, "status", models.RUN_STATUSES),
    (models.WorkflowRun, "status", get_args(WorkflowStatus)),
    (models.WorkflowRun, "stage", get_args(WorkflowStage)),
    (models.WorkflowRun, "profile", get_args(ProfileName)),
    (models.WorkflowRun, "mode", get_args(Mode)),
    (models.WorkflowRun, "termination_reason", get_args(TerminationReason)),
    (models.WorkflowRun, "config_version", (CONFIG_VERSION,)),
    (
        models.WorkflowRun,
        "cost_basis",
        ("offline-no-charge", "unknown", "estimated-from-pricing"),
    ),
    (models.AgentExecutionRecord, "role", get_args(Role)),
    (models.AgentExecutionRecord, "stage", get_args(WorkflowStage)),
    (models.AgentExecutionRecord, "task", get_args(TaskKind)),
    (models.AgentExecutionRecord, "status", models.EXECUTION_STATUSES),
    (models.AgentExecutionRecord, "usage_basis", get_args(UsageBasis)),
    (models.AgentExecutionRecord, "error_code", get_args(ErrorCode)),
    (models.SubmissionRecord, "role", get_args(Role)),
    (models.SubmissionRecord, "kind", get_args(TaskKind)),
    (models.SubmissionRecord, "stage", get_args(WorkflowStage)),
    (models.WorkflowEventRecord, "stage", get_args(WorkflowStage)),
    (models.WorkflowEventRecord, "role", get_args(Role)),
    (models.RunAuthority, "status", get_args(AuthorityStatus)),
]


@pytest.mark.parametrize(
    ("table", "column", "values"),
    CASES,
    ids=[f"{t.__tablename__}.{c}" for t, c, _ in CASES],
)
def test_enumerated_values_fit_columns(table, column, values):
    limit = width(table, column)
    too_long = [value for value in values if len(value) > limit]
    assert not too_long, f"{table.__tablename__}.{column}({limit}): {too_long}"


def test_event_types_fit_column():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    found = set()
    for path in [
        *root.glob("judge_api/orchestration/*.py"),
        *root.glob("judge_api/runs/*.py"),
    ]:
        found |= set(
            re.findall(
                r'"((?:workflow|stage|agent|submission|clarification|rebuttal|verification|budget)\.[a-z_]+)"',
                path.read_text("utf-8"),
            )
        )
    assert "workflow.completed" in found
    limit = width(models.WorkflowEventRecord, "type")
    assert not [t for t in found if len(t) > limit]
