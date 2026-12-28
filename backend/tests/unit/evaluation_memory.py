"""In-memory test double for ``EvaluationStore``.

Test-only. It mirrors ``PostgresEvaluationStore``: experiment keys are
unique, specifications and manifests are immutable, observations keep their
first run, exclusions need a reason and cannot be repeated, and nothing can
be deleted. Run data comes from the companion ``MemoryStore``.
"""

import asyncio
from copy import deepcopy
from datetime import UTC, datetime
from uuid import UUID, uuid4

from judge_api.evaluation.store import (
    ACTIVE_OBSERVATION,
    RUN_TO_OBSERVATION,
    TERMINAL_EXPERIMENT,
    AnnotationRow,
    ExperimentDetail,
    ExperimentPage,
    ExperimentSummary,
    ObservationRecord,
    ScoreSetRecord,
    score_digest,
    usage_of,
)
from judge_api.persistence.store import Conflict, NotFound


def now() -> datetime:
    return datetime.now(UTC)


class MemoryEvaluationStore:
    def __init__(self, runs_store) -> None:
        self.runs_store = runs_store
        self.lock = asyncio.Lock()
        self.experiments: dict[UUID, dict] = {}
        self.observations: dict[UUID, dict] = {}
        self.benchmark: dict[tuple, tuple[UUID, UUID]] = {}
        self.exclusions: dict[UUID, dict] = {}
        self.score_sets: list[dict] = []
        self.annotations: list[dict] = []
        runs_store.evaluation_references = self.references

    def references(self, case_id: UUID) -> bool:
        """Whether an experiment refers to the case or one of its runs."""
        if any(case == case_id for case, _ in self.benchmark.values()):
            return True
        runs = self.runs_store.t.runs
        return any(
            o["run_id"] in runs and runs[o["run_id"]]["case_id"] == case_id
            for o in self.observations.values()
        )

    def _run(self, run_id: UUID) -> dict:
        return self.runs_store.t.runs[run_id]

    def _detail(self, experiment_id: UUID) -> ExperimentDetail:
        row = self.experiments.get(experiment_id)
        if row is None:
            raise NotFound("Experiment not found.")
        counts: dict[str, int] = {}
        excluded = 0
        for o in self.observations.values():
            if o["experiment_id"] == experiment_id:
                counts[o["status"]] = counts.get(o["status"], 0) + 1
                excluded += o["id"] in self.exclusions
        return ExperimentDetail(
            **deepcopy(row),
            observations=sum(counts.values()),
            by_status=dict(sorted(counts.items())),
            excluded=excluded,
        )

    async def create_experiment(self, new):
        async with self.lock:
            for row in self.experiments.values():
                if row["experiment_key"] == new.experiment_key:
                    if row["spec_sha256"] != new.spec_sha256:
                        raise Conflict(
                            "experiment_exists",
                            "An experiment with this ID exists with a different "
                            "specification. Use a new experiment ID.",
                            experiment_id=str(row["id"]),
                        )
                    return self._detail(row["id"]), False
            experiment_id = uuid4()
            self.experiments[experiment_id] = {
                "id": experiment_id,
                "experiment_key": new.experiment_key,
                "name": new.name,
                "stage": new.stage,
                "provider": new.provider,
                "paid": new.paid,
                "status": "planned",
                "status_note": None,
                "dataset_id": new.dataset_id,
                "dataset_version": new.dataset_version,
                "created_at": now(),
                "started_at": None,
                "finished_at": None,
                "spec": deepcopy(new.spec),
                "spec_sha256": new.spec_sha256,
                "dataset_fingerprint": new.dataset_fingerprint,
                "corpus_fingerprint": new.corpus_fingerprint,
                "manifest": deepcopy(new.manifest),
                "paid_confirmed_at": None,
                "cancel_requested_at": None,
            }
            keys = set()
            for o in new.observations:
                if o.observation_key in keys:
                    raise Conflict("constraint_violation", "Duplicate observation.")
                keys.add(o.observation_key)
                oid = uuid4()
                self.observations[oid] = {
                    "id": oid,
                    "experiment_id": experiment_id,
                    "attempt": 1,
                    "run_id": None,
                    "status": "planned",
                    "status_note": None,
                    "queued_at": None,
                    "finished_at": None,
                    **deepcopy(o.__dict__),
                }
            return self._detail(experiment_id), True

    async def list_experiments(self, limit, offset):
        rows = sorted(
            self.experiments.values(), key=lambda r: r["created_at"], reverse=True
        )
        items = [
            ExperimentSummary(
                **{
                    k: v
                    for k, v in self._detail(r["id"]).model_dump().items()
                    if k in ExperimentSummary.model_fields
                }
            )
            for r in rows[offset : offset + limit]
        ]
        return ExperimentPage(items=items, total=len(rows), limit=limit, offset=offset)

    async def get_experiment(self, experiment_id):
        return self._detail(experiment_id)

    async def find_experiment(self, key):
        for row in self.experiments.values():
            if row["experiment_key"] == key:
                return self._detail(row["id"])
        return None

    async def list_observations(self, experiment_id):
        self._detail(experiment_id)
        rows = sorted(
            (
                o
                for o in self.observations.values()
                if o["experiment_id"] == experiment_id
            ),
            key=lambda o: (o["position"], o["attempt"]),
        )
        return [
            ObservationRecord(
                **deepcopy(o),
                excluded=o["id"] in self.exclusions,
                exclusion_reason=self.exclusions.get(o["id"], {}).get("reason"),
            )
            for o in rows
        ]

    async def benchmark_case(self, dataset_id, version, case_id, fingerprint):
        return self.benchmark.get((dataset_id, version, case_id, fingerprint))

    async def record_benchmark_case(
        self, dataset_id, version, case_id, fingerprint, persistent_case_id, revision_id
    ):
        key = (dataset_id, version, case_id, fingerprint)
        return self.benchmark.setdefault(key, (persistent_case_id, revision_id))

    async def attach_run(self, observation_id, run_id):
        async with self.lock:
            row = self.observations.get(observation_id)
            if row is None:
                raise NotFound("Observation not found.")
            if row["run_id"] is not None:
                if row["run_id"] != run_id:
                    raise Conflict(
                        "observation_has_run",
                        "The observation is already linked to another run.",
                    )
                return
            if any(o["run_id"] == run_id for o in self.observations.values()):
                raise Conflict("constraint_violation", "The run has an observation.")
            row.update(run_id=run_id, status="queued", queued_at=now())

    async def mark_not_run(self, observation_id, note):
        row = self.observations.get(observation_id)
        if row is None:
            raise NotFound("Observation not found.")
        if row["status"] == "planned":
            row.update(status="not_run", status_note=note[:2000], finished_at=now())

    async def sync_observations(self, experiment_id):
        changed = 0
        for o in self.observations.values():
            if (
                o["experiment_id"] == experiment_id
                and o["status"] in ACTIVE_OBSERVATION
                and o["run_id"] is not None
            ):
                run = self._run(o["run_id"])
                status = RUN_TO_OBSERVATION[run["status"]]
                if status != o["status"]:
                    o.update(status=status, finished_at=run.get("finished_at"))
                    changed += 1
        return changed

    async def set_status(self, experiment_id, status, note=None):
        row = self.experiments.get(experiment_id)
        if row is None:
            raise NotFound("Experiment not found.")
        if row["status"] in TERMINAL_EXPERIMENT and status != row["status"]:
            raise Conflict("experiment_finished", "The experiment has finished.")
        if status == "running" and row["started_at"] is None:
            row["started_at"] = now()
        if status in TERMINAL_EXPERIMENT and row["finished_at"] is None:
            row["finished_at"] = now()
        row["status"] = status
        if note is not None:
            row["status_note"] = note[:2000]
        return self._detail(experiment_id)

    async def confirm_paid(self, experiment_id):
        row = self.experiments[experiment_id]
        if not row["paid"]:
            raise Conflict("not_paid", "The experiment makes no paid requests.")
        row["paid_confirmed_at"] = row["paid_confirmed_at"] or now()
        return self._detail(experiment_id)

    async def request_cancel(self, experiment_id):
        row = self.experiments.get(experiment_id)
        if row is None:
            raise NotFound("Experiment not found.")
        if row["status"] not in TERMINAL_EXPERIMENT:
            if row["status"] == "planned":
                row.update(status="cancelled", finished_at=now())
            else:
                row["status"] = "cancel_requested"
            row["cancel_requested_at"] = row["cancel_requested_at"] or now()
        return self._detail(experiment_id)

    async def exclude(self, observation_id, reason, decided_by):
        if len(reason.strip()) < 10:
            raise Conflict("reason_required", "An exclusion needs a stated reason.")
        if observation_id not in self.observations:
            raise NotFound("Observation not found.")
        if observation_id in self.exclusions:
            raise Conflict("already_excluded", "The observation is already excluded.")
        self.exclusions[observation_id] = {
            "reason": reason.strip(),
            "decided_by": decided_by[:80],
        }

    async def add_score_set(
        self, experiment_id, metrics_version, label_fingerprint, rows
    ):
        self._detail(experiment_id)
        record = {
            "id": uuid4(),
            "experiment_id": experiment_id,
            "metrics_version": metrics_version,
            "label_fingerprint": label_fingerprint,
            "rows": deepcopy(rows),
            "content_sha256": score_digest(rows),
            "created_at": now(),
        }
        self.score_sets.append(record)
        return ScoreSetRecord(**deepcopy(record))

    async def latest_score_set(self, experiment_id):
        rows = [r for r in self.score_sets if r["experiment_id"] == experiment_id]
        return ScoreSetRecord(**deepcopy(rows[-1])) if rows else None

    async def add_annotations(self, experiment_id, rows):
        self._detail(experiment_id)
        seen = {
            (a["batch_id"], a["reviewer_id"], a["item_key"])
            for a in self.annotations
            if a["experiment_id"] == experiment_id
        }
        for r in rows:
            key = (r.batch_id, r.reviewer_id, r.item_key)
            if key in seen:
                raise Conflict("constraint_violation", "Duplicate annotation.")
            seen.add(key)
        self.annotations += [
            {"experiment_id": experiment_id, **r.model_dump()} for r in rows
        ]
        return len(rows)

    async def list_annotations(self, experiment_id):
        return [
            AnnotationRow(**{k: v for k, v in a.items() if k != "experiment_id"})
            for a in sorted(
                (a for a in self.annotations if a["experiment_id"] == experiment_id),
                key=lambda a: (a["batch_id"], a["item_key"]),
            )
        ]

    async def active_experiments(self):
        return [
            r["id"]
            for r in sorted(self.experiments.values(), key=lambda r: r["created_at"])
            if r["status"] in {"running", "cancel_requested"}
        ]

    async def usage(self, experiment_id):
        runs = []
        for o in self.observations.values():
            if o["experiment_id"] != experiment_id or o["run_id"] is None:
                continue
            r = self._run(o["run_id"])
            runs.append(
                {
                    "status": r["status"],
                    "input_tokens": r.get("input_tokens"),
                    "output_tokens": r.get("output_tokens"),
                    "estimated_input_tokens": r.get("estimated_input_tokens", 0),
                    "estimated_output_tokens": r.get("estimated_output_tokens", 0),
                    "estimated_cost_usd": r.get("estimated_cost_usd"),
                    "cost_basis": r.get("cost_basis"),
                    "provider": r["provider"],
                    "unknown_usage_executions": (r.get("usage") or {}).get(
                        "unknown_usage_executions", 0
                    ),
                    "max_input_tokens": r["config"]["budgets"]["max_input_tokens"],
                    "max_output_tokens": r["config"]["budgets"]["max_output_tokens"],
                }
            )
        return usage_of(runs)
