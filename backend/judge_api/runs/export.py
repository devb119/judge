"""Research execution bundles: non-secret records for inspecting a run."""

from datetime import UTC, datetime

from judge_api.orchestration.schemas import WorkflowEvent
from judge_api.persistence.store import RunParts

BUNDLE_VERSION = "1.0"
NOTICE = (
    "Research execution bundle from the JUDGE research prototype. It preserves "
    "the input revision, configuration, prompt versions, cited legal sources, "
    "structured agent outputs and usage needed to inspect and re-run the "
    "execution. Re-running reproduces the inputs and configuration; outputs from "
    "commercial language models are not exactly reproducible. Not a judicial "
    "decision, and not approved for real-world judicial decision-making."
)


def bundle(parts: RunParts, events: list[WorkflowEvent]) -> dict:
    run = parts.run
    report = parts.report.report if parts.report else None
    return {
        "bundle_version": BUNDLE_VERSION,
        "generated_at": datetime.now(UTC).isoformat(),
        "notice": NOTICE,
        "run": run.model_dump(mode="json", exclude={"manifest", "outcome"}),
        "manifest": run.manifest,
        "outcome": run.outcome,
        "case_revision": parts.revision.model_dump(mode="json"),
        "agent_executions": [
            e.record.model_dump(mode="json") for e in parts.executions
        ],
        "submissions": [s.model_dump(mode="json") for s in parts.submissions],
        "verification_findings": [
            f.model_dump(mode="json") for f in report.verification_findings
        ]
        if report
        else [],
        "legal_authorities": {
            "linked_corpus_versions": parts.authorities,
            "cited": [a.model_dump(mode="json") for a in report.authorities]
            if report
            else [],
        },
        "final_report": parts.report.model_dump(mode="json") if parts.report else None,
        "events": [e.model_dump(mode="json") for e in events],
        "event_count": parts.event_count,
    }
