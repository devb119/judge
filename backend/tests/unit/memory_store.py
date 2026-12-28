"""In-memory test double for the persistence interface.

It is test-only and mirrors the PostgreSQL store's semantics: one lock per
store stands in for row locks, records are deep-copied on write and read so
historical rows cannot be mutated, worker writes require lease ownership, and
the shared pure functions (revision preparation, lifecycle transitions) are
the same ones the production store uses. It is not a substitute database.
"""

import asyncio
import hashlib
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from judge_api.agents.schemas import Dossier, Submission
from judge_api.cases.revisions import (
    EvidenceState,
    ParentRevision,
    RevisionRejected,
    check_case_compatibility,
    prepare_revision,
)
from judge_api.cases.schemas import (
    DEFAULT_RESEARCH_USE,
    JURISDICTION,
    CaseDeletion,
    CaseDetail,
    CasePage,
    CaseSummary,
    EvidenceMetadata,
    EvidenceRecord,
    RevisionChanges,
    RevisionDetail,
    RevisionResult,
    RevisionSummary,
    check_research_use,
)
from judge_api.orchestration.schemas import (
    AgentExecution,
    BudgetState,
    FinalReport,
    WorkflowConfig,
)
from judge_api.persistence.store import (
    CapacityExceeded,
    ClaimedRun,
    Conflict,
    Control,
    NotFound,
    RunParts,
)
from judge_api.runs.lifecycle import (
    INTERRUPTED_MESSAGE,
    check_transition,
    control_event,
    queued_data,
)
from judge_api.runs.schemas import (
    ACTIVE_STATUSES,
    ExecutionDetail,
    ExecutionSummary,
    Overview,
    ReportEnvelope,
    RunDetail,
    RunPage,
    RunSummary,
    SubmissionEntry,
    SubmissionPage,
)

OWNED = ("running", "cancellation_requested")


def now() -> datetime:
    return datetime.now(UTC)


@dataclass
class Tables:
    cases: dict = field(default_factory=dict)
    revisions: dict = field(default_factory=dict)
    evidence: dict = field(default_factory=dict)  # revision_id -> list[dict]
    runs: dict = field(default_factory=dict)
    executions: dict = field(default_factory=dict)  # run_id -> {id: row}
    submissions: dict = field(default_factory=dict)  # run_id -> {id: row}
    events: dict = field(default_factory=dict)  # run_id -> {sequence: event}
    reports: dict = field(default_factory=dict)
    authorities: dict = field(default_factory=dict)


class MemoryStore:
    def __init__(self, corpus_versions: list[dict] | None = None) -> None:
        self.t = Tables()
        self.lock = asyncio.Lock()
        self.versions = corpus_versions or []
        self.fail = False  # simulate an unavailable database

    def check(self):
        if self.fail:
            from judge_api.persistence.store import Unavailable

            raise Unavailable("The database is unavailable.")

    # Conversion

    def summary(self, case: dict) -> CaseSummary:
        runs = sum(1 for r in self.t.runs.values() if r["case_id"] == case["id"])
        return CaseSummary(**{k: case[k] for k in CASE_FIELDS}, run_count=runs)

    def detail(self, case_id: UUID) -> CaseDetail:
        case = self.t.cases.get(case_id)
        if case is None:
            raise NotFound("Case not found.")
        current = case["current_revision_id"]
        return CaseDetail(
            **self.summary(case).model_dump(),
            description=case["description"],
            jurisdiction=case["jurisdiction"],
            current_revision=self.revision_summary(self.t.revisions[current])
            if current
            else None,
        )

    @staticmethod
    def revision_summary(row: dict) -> RevisionSummary:
        return RevisionSummary(
            **{k: row[k] for k in RevisionSummary.model_fields if k != "changes"},
            changes=RevisionChanges.model_validate(row["changes"]),
        )

    def revision_detail(self, row: dict) -> RevisionDetail:
        dossier = Dossier.model_validate(row["dossier"])
        return RevisionDetail(
            **self.revision_summary(row).model_dump(),
            dossier=dossier,
            charges=dossier.charges,
            disputed_claims=dossier.disputed_claims,
            legal_questions=dossier.legal_questions,
            evidence_metadata={
                k: EvidenceMetadata.model_validate(v)
                for k, v in row["evidence_metadata"].items()
            },
        )

    def run_detail(self, run_id: UUID) -> RunDetail:
        row = self.t.runs.get(run_id)
        if row is None:
            raise NotFound("Run not found.")
        number = self.t.revisions[row["revision_id"]]["number"]
        return RunDetail(
            **{k: row[k] for k in RUN_FIELDS},
            revision_number=number,
            config=WorkflowConfig.model_validate(row["config"]),
            usage=BudgetState.model_validate(row["usage"]) if row["usage"] else None,
            report_available=run_id in self.t.reports,
        )

    # Cases

    def lock_case(self, case_id: UUID) -> dict:
        case = self.t.cases.get(case_id)
        if case is None:
            raise NotFound("Case not found.")
        return case

    def parent(self, revision_id: UUID) -> ParentRevision:
        row = self.t.revisions[revision_id]
        return ParentRevision(
            id=row["id"],
            number=row["number"],
            dossier=Dossier.model_validate(row["dossier"]),
            revision_digest=row["revision_digest"],
            evidence={
                e["evidence_id"]: EvidenceState(
                    e["content_sha256"],
                    e["first_revision_number"],
                    e["content_revision_number"],
                )
                for e in self.t.evidence[revision_id]
            },
            evidence_metadata={
                k: EvidenceMetadata.model_validate(v)
                for k, v in row["evidence_metadata"].items()
            },
        )

    def add_revision(self, case: dict, data, source: str) -> tuple[UUID, bool]:
        if case["status"] != "active":
            raise Conflict("case_archived", "Archived cases cannot be revised.")
        current = case["current_revision_id"]
        parent = self.parent(current) if current else None
        prepared = prepare_revision(
            classification=case["classification"],
            research_use=case["research_use"],
            request=data,
            parent=parent,
            source=source,
        )
        if prepared is None:
            return parent.id, False
        if data.base_revision_id != current:
            raise Conflict(
                "stale_revision",
                "The base revision is not the case's current revision.",
                current_revision_id=str(current) if current else None,
            )
        if prepared.number != case["revision_count"] + 1:
            raise Conflict("revision_sequence", "Revision numbering is inconsistent.")
        row = prepared.columns(case["id"]) | {"created_at": now()}
        self.t.revisions[prepared.id] = deepcopy(row)
        self.t.evidence[prepared.id] = [
            {**e, "revision_id": prepared.id, "case_id": case["id"]}
            for e in deepcopy(prepared.evidence_rows)
        ]
        case["current_revision_id"] = prepared.id
        case["revision_count"] = prepared.number
        case["updated_at"] = now()
        return prepared.id, True

    async def create_case(self, data) -> CaseDetail:
        self.check()
        async with self.lock:
            case_id = uuid4()
            stamp = now()
            case = {
                "id": case_id,
                "title": data.title,
                "description": data.description,
                "jurisdiction": JURISDICTION,
                "classification": data.classification,
                "research_use": data.research_use,
                "status": "active",
                "current_revision_id": None,
                "revision_count": 0,
                "version": 1,
                "created_at": stamp,
                "updated_at": stamp,
                "archived_at": None,
            }
            snapshot = deepcopy(self.t)
            self.t.cases[case_id] = case
            try:
                if data.initial_revision is not None:
                    self.add_revision(case, data.initial_revision, "import")
            except Exception:
                self.t = snapshot  # roll back the unit of work
                raise
            return self.detail(case_id)

    async def list_cases(self, filters, limit: int, offset: int) -> CasePage:
        self.check()
        rows = [
            c
            for c in self.t.cases.values()
            if (not filters.status or c["status"] == filters.status)
            and (
                not filters.classification
                or c["classification"] == filters.classification
            )
            and (not filters.created_from or c["created_at"] >= filters.created_from)
            and (not filters.created_to or c["created_at"] < filters.created_to)
            and (not filters.query or filters.query.lower() in c["title"].lower())
        ]
        rows.sort(key=lambda c: (c["created_at"], str(c["id"])), reverse=True)
        return CasePage(
            items=[self.summary(c) for c in rows[offset : offset + limit]],
            total=len(rows),
            limit=limit,
            offset=offset,
        )

    async def get_case(self, case_id: UUID) -> CaseDetail:
        self.check()
        return self.detail(case_id)

    async def update_case(self, case_id: UUID, data) -> CaseDetail:
        self.check()
        async with self.lock:
            case = self.lock_case(case_id)
            if case["version"] != data.version:
                raise Conflict(
                    "version_conflict",
                    "The case changed since it was read.",
                    current_version=case["version"],
                )
            if case["status"] != "active":
                raise Conflict("case_archived", "Restore the case before editing it.")
            changes = data.model_dump(exclude_unset=True, exclude={"version"})
            classification = changes.get("classification", case["classification"])
            research_use = changes.get("research_use", case["research_use"])
            if classification != case["classification"] and case["revision_count"]:
                raise Conflict(
                    "classification_fixed",
                    "The classification is fixed once revisions exist.",
                )
            if "classification" in changes and "research_use" not in changes:
                research_use = DEFAULT_RESEARCH_USE[classification]
            check_research_use(classification, research_use)
            if case["current_revision_id"]:
                dossier = Dossier.model_validate(
                    self.t.revisions[case["current_revision_id"]]["dossier"]
                )
                try:
                    check_case_compatibility(classification, research_use, dossier)
                except RevisionRejected as exc:
                    raise Conflict("research_use_conflict", str(exc)) from exc
            for name in ("title", "description"):
                if name in changes:
                    case[name] = changes[name]
            case["classification"] = classification
            case["research_use"] = research_use
            case["version"] += 1
            case["updated_at"] = now()
            return self.detail(case_id)

    def active_runs(self, case_id: UUID) -> int:
        return sum(
            1
            for r in self.t.runs.values()
            if r["case_id"] == case_id and r["status"] in ACTIVE_STATUSES
        )

    async def set_archived(self, case_id: UUID, archived: bool) -> CaseDetail:
        self.check()
        async with self.lock:
            case = self.lock_case(case_id)
            if archived and case["status"] == "active":
                if active := self.active_runs(case_id):
                    raise Conflict(
                        "active_runs",
                        "Cancel or finish active runs before archiving the case.",
                        active_runs=active,
                    )
                case.update(status="archived", archived_at=now())
                case["version"] += 1
            elif not archived and case["status"] == "archived":
                case.update(status="active", archived_at=None)
                case["version"] += 1
            case["updated_at"] = now()
            return self.detail(case_id)

    async def delete_case(self, case_id: UUID, delete_runs: bool) -> CaseDeletion:
        self.check()
        async with self.lock:
            case = self.lock_case(case_id)
            if case["status"] != "archived":
                raise Conflict("not_archived", "Archive the case before deleting it.")
            if case["classification"] != "fictional":
                raise Conflict(
                    "not_eligible", "Only fictional development cases can be deleted."
                )
            runs = [r for r in self.t.runs.values() if r["case_id"] == case_id]
            if runs and not delete_runs:
                raise Conflict(
                    "runs_exist",
                    "The case has workflow runs. Deleting it would delete their "
                    "research results; confirm with delete_runs=true.",
                    runs=len(runs),
                )
            if self.active_runs(case_id):
                raise Conflict("active_runs", "The case has active runs.")
            # Mirrors PostgresStore: evaluation records are permanent.
            references = getattr(self, "evaluation_references", None)
            if references and references(case_id):
                raise Conflict(
                    "evaluation_record",
                    "The case or one of its runs belongs to a recorded experiment. "
                    "Evaluation records are permanent, so it cannot be deleted.",
                )
            for run in runs:
                for table in (
                    self.t.runs,
                    self.t.executions,
                    self.t.submissions,
                    self.t.events,
                    self.t.reports,
                    self.t.authorities,
                ):
                    table.pop(run["id"], None)
            for revision_id in [
                r["id"] for r in self.t.revisions.values() if r["case_id"] == case_id
            ]:
                self.t.revisions.pop(revision_id)
                self.t.evidence.pop(revision_id)
            self.t.cases.pop(case_id)
            return CaseDeletion(
                case_id=case_id,
                deleted_revisions=case["revision_count"],
                deleted_runs=len(runs),
            )

    # Revisions and evidence

    async def create_revision(self, case_id: UUID, data, source: str) -> RevisionResult:
        self.check()
        async with self.lock:
            case = self.lock_case(case_id)
            revision_id, created = self.add_revision(case, data, source)
            return RevisionResult(
                revision=self.revision_detail(self.t.revisions[revision_id]),
                created=created,
            )

    async def list_revisions(self, case_id: UUID) -> list[RevisionSummary]:
        self.check()
        self.lock_case(case_id)
        rows = [r for r in self.t.revisions.values() if r["case_id"] == case_id]
        return [
            self.revision_summary(r)
            for r in sorted(rows, key=lambda r: r["number"], reverse=True)
        ]

    def revision_row(self, case_id: UUID, revision_id: UUID) -> dict:
        row = self.t.revisions.get(revision_id)
        if row is None or row["case_id"] != case_id:
            raise NotFound("Revision not found for this case.")
        return row

    async def get_revision(self, case_id: UUID, revision_id: UUID) -> RevisionDetail:
        self.check()
        return self.revision_detail(deepcopy(self.revision_row(case_id, revision_id)))

    async def list_evidence(self, case_id: UUID, revision_id: UUID):
        self.check()
        self.revision_row(case_id, revision_id)
        return [EvidenceRecord(**deepcopy(e)) for e in self.t.evidence[revision_id]]

    async def get_evidence(self, case_id: UUID, revision_id: UUID, evidence_id: str):
        self.check()
        self.revision_row(case_id, revision_id)
        for row in self.t.evidence[revision_id]:
            if row["evidence_id"] == evidence_id:
                return EvidenceRecord(**deepcopy(row))
        raise NotFound("Evidence not found in this revision.")

    # Runs

    async def corpus_versions(self) -> list[dict]:
        self.check()
        return deepcopy(self.versions)

    async def create_run(self, new) -> tuple[RunDetail, bool]:
        self.check()
        async with self.lock:
            case = self.lock_case(new.case_id)
            revision = self.revision_row(new.case_id, new.revision_id)
            runs = self.t.runs.values()
            if new.idempotency_key:
                existing = next(
                    (
                        r
                        for r in runs
                        if r["case_id"] == new.case_id
                        and r["idempotency_key"] == new.idempotency_key
                    ),
                    None,
                )
                if existing is not None:
                    if existing["request_digest"] != new.request_digest:
                        raise Conflict(
                            "idempotency_conflict",
                            "The idempotency key was used for a different request.",
                            run_id=str(existing["id"]),
                        )
                    return self.run_detail(existing["id"]), False
            else:
                duplicate = next(
                    (
                        r
                        for r in runs
                        if r["case_id"] == new.case_id
                        and r["request_digest"] == new.request_digest
                        and r["status"] in ACTIVE_STATUSES
                    ),
                    None,
                )
                if duplicate is not None:
                    raise Conflict(
                        "duplicate_active_run",
                        "An identical run is already queued or running.",
                        run_id=str(duplicate["id"]),
                    )
            if case["status"] != "active":
                raise Conflict("case_archived", "Archived cases cannot start runs.")
            if (
                new.expected_classification
                and new.expected_classification != case["classification"]
            ) or (
                new.expected_research_use
                and new.expected_research_use != case["research_use"]
            ):
                raise Conflict(
                    "case_changed", "The case changed while the run was being started."
                )
            if sum(1 for r in runs if r["status"] == "queued") >= new.max_queued:
                raise CapacityExceeded("The workflow queue is full.")
            config = new.config.model_copy(update={"run_id": new.id})
            self.t.runs[new.id] = {
                "id": new.id,
                "case_id": new.case_id,
                "revision_id": new.revision_id,
                "rerun_of": new.rerun_of,
                "dossier_fingerprint": revision["dossier_fingerprint"],
                "profile": config.profile,
                "mode": config.mode,
                "provider": config.provider,
                "model": config.model,
                "retrieval_mode": new.manifest["retrieval"]["mode"],
                "config": config.model_dump(mode="json"),
                "config_version": new.config_version,
                "prompt_version": new.prompt_version,
                "manifest": deepcopy(new.manifest),
                "outcome": {},
                "status": "queued",
                "stage": "pending",
                "termination_reason": None,
                "error_code": None,
                "error_message": None,
                "idempotency_key": new.idempotency_key,
                "request_digest": new.request_digest,
                "worker_id": None,
                "claims": 0,
                "lease_expires_at": None,
                "heartbeat_at": None,
                "created_at": now(),
                "started_at": None,
                "finished_at": None,
                "cancel_requested_at": None,
                "cancel_acknowledged_at": None,
                "last_sequence": 1,
                "agent_executions": 0,
                "tool_calls": 0,
                "input_tokens": None,
                "output_tokens": None,
                "estimated_input_tokens": 0,
                "estimated_output_tokens": 0,
                "estimated_cost_usd": None,
                "cost_basis": None,
                "usage": {},
            }
            self.t.events[new.id] = {
                1: control_event(
                    new.id,
                    1,
                    "workflow.queued",
                    "pending",
                    queued_data(
                        config,
                        revision["number"],
                        revision["dossier_fingerprint"],
                        new.rerun_of,
                    ),
                )
            }
            self.t.executions[new.id] = {}
            self.t.submissions[new.id] = {}
            return self.run_detail(new.id), True

    async def overview(self) -> Overview:
        self.check()
        from collections import Counter

        from judge_api.persistence.models import (
            CASE_CLASSIFICATIONS,
            CASE_STATUSES,
            RUN_STATUSES,
        )

        cases = Counter(c["status"] for c in self.t.cases.values())
        classes = Counter(c["classification"] for c in self.t.cases.values())
        runs = Counter(r["status"] for r in self.t.runs.values())
        return Overview(
            cases_by_status={s: cases[s] for s in CASE_STATUSES},
            cases_by_classification={c: classes[c] for c in CASE_CLASSIFICATIONS},
            runs_by_status={s: runs[s] for s in RUN_STATUSES},
            reports=len(self.t.reports),
        )

    async def list_runs(self, filters, limit: int, offset: int) -> RunPage:
        self.check()
        rows = [
            r
            for r in self.t.runs.values()
            if all(
                getattr(filters, name) is None or r[name] == getattr(filters, name)
                for name in ("case_id", "status", "profile", "mode", "provider")
            )
            and (not filters.created_from or r["created_at"] >= filters.created_from)
            and (not filters.created_to or r["created_at"] < filters.created_to)
        ]
        rows.sort(key=lambda r: (r["created_at"], str(r["id"])), reverse=True)
        items = [
            RunSummary(
                **{k: r[k] for k in RunSummary.model_fields if k != "revision_number"},
                revision_number=self.t.revisions[r["revision_id"]]["number"],
            )
            for r in rows[offset : offset + limit]
        ]
        return RunPage(items=items, total=len(rows), limit=limit, offset=offset)

    async def get_run(self, run_id: UUID) -> RunDetail:
        self.check()
        return self.run_detail(run_id)

    async def request_cancel(self, run_id: UUID):
        self.check()
        async with self.lock:
            row = self.t.runs.get(run_id)
            if row is None:
                raise NotFound("Run not found.")
            if row["status"] == "queued":
                check_transition(row["status"], "cancelled")
                stamp = now()
                sequence = row["last_sequence"] + 1
                row.update(
                    status="cancelled",
                    termination_reason="cancelled",
                    cancel_requested_at=stamp,
                    cancel_acknowledged_at=stamp,
                    finished_at=stamp,
                    last_sequence=sequence,
                )
                self.t.events[run_id][sequence] = control_event(
                    run_id,
                    sequence,
                    "workflow.cancelled",
                    row["stage"],
                    {"status": "cancelled", "before_start": True},
                    stamp,
                )
                outcome = "cancelled"
            elif row["status"] == "running":
                check_transition(row["status"], "cancellation_requested")
                row.update(status="cancellation_requested", cancel_requested_at=now())
                outcome = "requested"
            elif row["status"] == "cancellation_requested":
                outcome = "already_requested"
            else:
                outcome = "terminal"
            return self.run_detail(run_id), outcome

    # Worker

    async def claim_next(self, worker_id: str, lease_seconds: float):
        self.check()
        async with self.lock:
            queued = sorted(
                (r for r in self.t.runs.values() if r["status"] == "queued"),
                key=lambda r: (r["created_at"], str(r["id"])),
            )
            if not queued:
                return None
            row = queued[0]
            check_transition(row["status"], "running")
            stamp = now()
            row.update(
                status="running",
                worker_id=worker_id,
                claims=1,
                started_at=stamp,
                heartbeat_at=stamp,
                lease_expires_at=stamp + timedelta(seconds=lease_seconds),
            )
            revision = self.t.revisions[row["revision_id"]]
            return ClaimedRun(
                id=row["id"],
                case_id=row["case_id"],
                revision_id=row["revision_id"],
                dossier=Dossier.model_validate(revision["dossier"]),
                config=WorkflowConfig.model_validate(row["config"]),
                last_sequence=row["last_sequence"],
                status="running",
            )

    def owned(self, run_id: UUID, worker_id: str) -> dict | None:
        row = self.t.runs.get(run_id)
        if row is None or row["worker_id"] != worker_id or row["status"] not in OWNED:
            return None
        return row

    def write(self, row: dict, progress) -> None:
        run_id = row["id"]
        for ordinal, e in progress.executions:
            self.t.executions[run_id].setdefault(
                e.execution_id, {"ordinal": ordinal, "record": e.model_copy(deep=True)}
            )
        for ordinal, s in progress.submissions:
            if s.run_id not in self.t.executions[run_id]:
                raise Conflict("constraint_violation", "Submission without execution.")
            self.t.submissions[run_id].setdefault(
                s.submission_id,
                {"ordinal": ordinal, "record": s.model_copy(deep=True), "at": now()},
            )
        for event in progress.events:
            if event.run_id != run_id:
                raise ValueError("An event belongs to a different run.")
            self.t.events[run_id].setdefault(
                event.sequence, event.model_copy(deep=True)
            )
        if progress.events:
            row["last_sequence"] = max(
                row["last_sequence"], *(e.sequence for e in progress.events)
            )
        if progress.stage:
            row["stage"] = progress.stage
        if progress.usage is not None:
            u = progress.usage
            reported = bool(u.reported_input_tokens or u.reported_output_tokens)
            row.update(
                agent_executions=u.agent_executions,
                tool_calls=u.tool_calls,
                input_tokens=u.reported_input_tokens if reported else None,
                output_tokens=u.reported_output_tokens if reported else None,
                estimated_input_tokens=u.estimated_input_tokens,
                estimated_output_tokens=u.estimated_output_tokens,
                estimated_cost_usd=u.estimated_cost_usd,
                cost_basis=u.cost_basis,
                usage=u.model_dump(mode="json"),
            )
        if progress.acknowledge_cancel and row["cancel_acknowledged_at"] is None:
            row["cancel_acknowledged_at"] = now()

    async def save_progress(self, run_id, worker_id, progress, lease_seconds):
        self.check()
        async with self.lock:
            row = self.owned(run_id, worker_id)
            if row is None:
                status = self.t.runs.get(run_id, {}).get("status")
                return Control(owned=False, status=status)
            self.write(row, progress)
            stamp = now()
            row.update(
                heartbeat_at=stamp,
                lease_expires_at=stamp + timedelta(seconds=lease_seconds),
            )
            return Control(owned=True, status=row["status"])

    async def finish_run(self, run_id, worker_id, progress, terminal) -> bool:
        self.check()
        async with self.lock:
            row = self.owned(run_id, worker_id)
            if row is None:
                return False
            check_transition(row["status"], terminal.status)
            self.write(row, progress)
            if terminal.report is not None:
                markdown = terminal.markdown or ""
                self.t.reports[run_id] = {
                    "run_id": run_id,
                    "case_id": row["case_id"],
                    "revision_id": row["revision_id"],
                    "dossier_fingerprint": row["dossier_fingerprint"],
                    "report_version": terminal.report.report_version,
                    "report": terminal.report.model_dump(mode="json"),
                    "markdown": markdown,
                    "report_sha256": sha(terminal.report.model_dump_json()),
                    "markdown_sha256": sha(markdown),
                    "created_at": now(),
                }
            present = {v["version_id"] for v in self.versions}
            self.t.authorities[run_id] = [
                deepcopy(a)
                for a in terminal.authorities
                if str(a["version_id"]) in present
            ]
            stamp = now()
            outcome = deepcopy(terminal.outcome)
            if (
                row["status"] == "cancellation_requested"
                and terminal.status != "cancelled"
            ):
                outcome["cancellation"] = "completed_before_acknowledgement"
            row.update(
                status=terminal.status,
                termination_reason=terminal.termination_reason,
                error_code=terminal.error_code,
                error_message=terminal.error_message,
                outcome=outcome,
                finished_at=stamp,
                heartbeat_at=stamp,
                lease_expires_at=None,
            )
            return True

    async def recover_stale(self) -> list[UUID]:
        self.check()
        async with self.lock:
            recovered = []
            for row in self.t.runs.values():
                if row["status"] in OWNED and row["lease_expires_at"] < now():
                    previous = row["status"]
                    check_transition(previous, "interrupted")
                    sequence = row["last_sequence"] + 1
                    stamp = now()
                    row.update(
                        status="interrupted",
                        termination_reason="worker_lost",
                        error_code="interrupted",
                        error_message=INTERRUPTED_MESSAGE,
                        finished_at=stamp,
                        lease_expires_at=None,
                        last_sequence=sequence,
                        outcome={**row["outcome"], "interruption": "lease_expired"},
                    )
                    self.t.events[row["id"]][sequence] = control_event(
                        row["id"],
                        sequence,
                        "workflow.interrupted",
                        row["stage"],
                        {
                            "status": "interrupted",
                            "previous_status": previous,
                            "reason": "lease_expired",
                            "repeated": False,
                        },
                        stamp,
                    )
                    recovered.append(row["id"])
            return recovered

    # Records

    def require(self, run_id: UUID) -> dict:
        row = self.t.runs.get(run_id)
        if row is None:
            raise NotFound("Run not found.")
        return row

    @staticmethod
    def execution(run_id, item) -> ExecutionDetail:
        e: AgentExecution = item["record"]
        return ExecutionDetail(
            id=e.execution_id,
            run_id=run_id,
            ordinal=item["ordinal"],
            role=e.role,
            stage=e.stage,
            task=e.task,
            round=e.round,
            attempt=e.attempt,
            status=e.status,
            critical=e.critical,
            provider=e.provider,
            model=e.model,
            prompt_version=e.prompt_version,
            submission_id=e.submission_id,
            question_id=e.question_id,
            error_code=e.error_code,
            usage_basis=e.usage_basis,
            input_tokens=e.usage.input_tokens,
            output_tokens=e.usage.output_tokens,
            duration_ms=e.duration_ms,
            started_at=e.started_at,
            finished_at=e.finished_at,
            record=e.model_copy(deep=True),
        )

    def ordered_executions(self, run_id):
        return sorted(
            self.t.executions[run_id].values(), key=lambda item: item["ordinal"]
        )

    async def list_executions(self, run_id) -> list[ExecutionSummary]:
        self.check()
        self.require(run_id)
        return [
            ExecutionSummary(
                **self.execution(run_id, item).model_dump(exclude={"record"})
            )
            for item in self.ordered_executions(run_id)
        ]

    async def get_execution(self, run_id, execution_id) -> ExecutionDetail:
        self.check()
        item = self.t.executions.get(run_id, {}).get(execution_id)
        if item is None:
            raise NotFound("Agent execution not found for this run.")
        return self.execution(run_id, item)

    async def list_submissions(self, run_id, role, kind, limit, offset):
        self.check()
        self.require(run_id)
        rows = sorted(
            self.t.submissions[run_id].values(), key=lambda item: item["ordinal"]
        )
        rows = [
            r
            for r in rows
            if (not role or r["record"].role == role)
            and (not kind or r["record"].kind == kind)
        ]
        items = []
        for item in rows[offset : offset + limit]:
            s: Submission = item["record"]
            items.append(
                SubmissionEntry(
                    id=s.submission_id,
                    run_id=run_id,
                    execution_id=s.run_id,
                    ordinal=item["ordinal"],
                    role=s.role,
                    kind=s.kind,
                    stage=s.stage,
                    round=s.round,
                    disposition=s.disposition,
                    question_id=s.question_id,
                    claim_ids=[c.id for c in [*s.facts, *s.legal_claims]],
                    created_at=item["at"],
                    submission=s.model_copy(deep=True),
                )
            )
        return SubmissionPage(items=items, total=len(rows), limit=limit, offset=offset)

    async def list_events(self, run_id, after: int, limit: int):
        self.check()
        row = self.require(run_id)
        events = self.t.events[run_id]
        sequences = sorted(s for s in events if s > after)[:limit]
        return [events[s].model_copy(deep=True) for s in sequences], row["status"]

    async def event_sequence(self, run_id, event_id) -> int | None:
        self.check()
        for event in self.t.events.get(run_id, {}).values():
            if event.event_id == event_id:
                return event.sequence
        return None

    def envelope(self, row: dict) -> ReportEnvelope:
        return ReportEnvelope(
            **{k: row[k] for k in ReportEnvelope.model_fields if k != "report"},
            report=FinalReport.model_validate(row["report"]),
        )

    async def get_report(self, run_id):
        self.check()
        self.require(run_id)
        row = self.t.reports.get(run_id)
        if row is None:
            raise NotFound("No report was produced for this run.")
        return self.envelope(row), row["markdown"]

    async def run_parts(self, run_id) -> RunParts:
        self.check()
        run = self.run_detail(run_id)
        revision = self.revision_detail(self.t.revisions[run.revision_id])
        report = self.t.reports.get(run_id)
        return RunParts(
            run=run,
            revision=revision,
            executions=[
                self.execution(run_id, item) for item in self.ordered_executions(run_id)
            ],
            submissions=[
                item["record"].model_copy(deep=True)
                for item in sorted(
                    self.t.submissions[run_id].values(), key=lambda i: i["ordinal"]
                )
            ],
            report=self.envelope(report) if report else None,
            authorities=[
                {
                    "authority_id": a["id"],
                    "version_id": str(a["version_id"]),
                    "provision_path": a["provision_path"],
                    "status": a["status"],
                    "cited_by": a["cited_by"],
                }
                for a in self.t.authorities.get(run_id, [])
            ],
            event_count=len(self.t.events[run_id]),
        )

    # Test helpers

    def expire_lease(self, run_id: UUID) -> None:
        self.t.runs[run_id]["lease_expires_at"] = now() - timedelta(seconds=1)


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


CASE_FIELDS = tuple(f for f in CaseSummary.model_fields if f != "run_count")
RUN_FIELDS = tuple(
    f
    for f in RunDetail.model_fields
    if f not in {"revision_number", "config", "usage", "report_available"}
)
