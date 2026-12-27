"""Deterministic, bounded courtroom workflow built on the standalone runner.

The orchestrator is application code. The Judge Agent may propose
clarification requests; this module validates them and decides what runs.
"""

import asyncio
import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID, uuid4, uuid5

from judge_api.agents.handoff import known_claims
from judge_api.agents.limits import AgentLimits, resolve_limits
from judge_api.agents.registry import PROFILES, PROMPT_VERSION
from judge_api.agents.runner import run_agent
from judge_api.agents.schemas import (
    ClarificationRequest,
    ProposedClarification,
    RebuttalOutput,
    Role,
    RunInput,
    RunResult,
    Submission,
    Task,
    VerificationOutput,
)
from judge_api.llm.base import Provider, Usage
from judge_api.orchestration.budgets import BudgetDenied, BudgetLedger
from judge_api.orchestration.context import ContextOverflow, assemble
from judge_api.orchestration.events import EventBus
from judge_api.orchestration.policies import (
    PROFILE_STAGES,
    Known,
    dependency,
    validate_proposals,
)
from judge_api.orchestration.schemas import (
    AgentExecution,
    ClarificationRecord,
    ClarificationResponse,
    ContextManifest,
    RebuttalRecord,
    TerminationReason,
    ToolSummary,
    WorkflowInput,
    WorkflowResult,
    WorkflowStage,
)
from judge_api.orchestration.state import WorkflowState
from judge_api.orchestration.verification import (
    dedupe,
    final_checks,
    from_checks,
    from_review,
    workflow_checks,
)
from judge_api.settings import Settings

logger = logging.getLogger(__name__)
ProviderFactory = Callable[[Role, str, int], Provider | None]
GAP_CODES = {
    "legislation_unavailable",
    "historical_version_unavailable",
    "version_unavailable",
    "reference_unavailable",
    "index_unavailable",
    "ambiguous_version",
    "ambiguous_reference",
}
OVERHEAD_TOKENS = 1500


class WorkflowStop(Exception):
    def __init__(self, status: str, reason: TerminationReason, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.reason = reason


class WorkflowCancelled(Exception):
    pass


@dataclass
class Job:
    role: Role
    kind: str
    stage: WorkflowStage
    round: int
    run_input: RunInput
    limits: AgentLimits
    context: ContextManifest = field(default_factory=ContextManifest)
    question_id: str | None = None
    attempt: int = 1
    settled: bool = False

    @property
    def critical(self) -> bool:
        return dependency(self.role, self.kind).critical


@dataclass
class Outcome:
    job: Job
    result: RunResult | None
    execution: AgentExecution

    @property
    def submission(self) -> Submission | None:
        return self.result.submission if self.result else None


class CourtroomWorkflow:
    def __init__(
        self,
        request: WorkflowInput,
        settings: Settings,
        *,
        corpus=None,
        provider_factory: ProviderFactory | None = None,
        runner=run_agent,
        events: EventBus | None = None,
    ) -> None:
        self.config = request.config
        self.settings = settings
        self.run_id: UUID = self.config.run_id or uuid4()
        self.state = WorkflowState(self.run_id, request.dossier)
        self.events = events or EventBus(self.run_id)
        self.ledger = BudgetLedger(
            self.config.budgets, self.config.provider, self.config.pricing
        )
        self.corpus = corpus
        self.provider_factory = provider_factory
        self.runner = runner
        self.cancel_event = asyncio.Event()
        self.tasks: set[asyncio.Task] = set()
        self.stages = PROFILE_STAGES[self.config.profile]
        self.started_at = datetime.now(UTC)
        self.finished_at: datetime | None = None
        self.result: WorkflowResult | None = None
        self.semaphore: asyncio.Semaphore | None = None
        self.deliberation: TerminationReason = "not_applicable"

    # Public interface

    def cancel(self) -> None:
        """Request graceful cancellation. Running agent tasks are cancelled."""
        self.cancel_event.set()
        for task in list(self.tasks):
            task.cancel()

    async def run(self) -> WorkflowResult:
        state = self.state
        self.semaphore = asyncio.Semaphore(self.config.budgets.max_concurrency)
        state.status = "running"
        self.emit(
            "workflow.started",
            data={
                "profile": self.config.profile,
                "mode": self.config.mode,
                "provider": self.config.provider,
                "dossier_fingerprint": state.snapshot.fingerprint,
                "stages": self.stages,
                "budgets": self.config.budgets.model_dump(),
                "policy": self.config.policy.model_dump(),
            },
        )
        try:
            async with asyncio.timeout(self.config.budgets.max_wall_seconds):
                for stage in self.stages:
                    self.check_cancelled()
                    state.advance(stage)
                    self.emit("stage.started")
                    await getattr(self, f"stage_{stage}")()
                    self.check_cancelled()
                    self.emit("stage.completed")
        except WorkflowStop as stop:
            state.status = stop.status
            state.termination = stop.reason
            state.limit(stop.reason, "critical", str(stop), stage=state.stage)
        except WorkflowCancelled:
            self.mark_cancelled()
        except TimeoutError:
            self.cancel_tasks()
            state.status = "budget_exhausted"
            state.termination = "time_budget"
            state.limit(
                "time_budget",
                "critical",
                "The workflow wall-clock budget was exhausted.",
                stage=state.stage,
            )
        except asyncio.CancelledError:
            self.mark_cancelled()
            self.finish()
            raise
        except Exception as exc:  # noqa: BLE001 - a run must always terminate
            # An unexpected defect still produces a terminal status, a terminal
            # event and a partial report instead of escaping the workflow.
            logger.exception("Workflow %s failed unexpectedly", self.run_id)
            self.cancel_tasks()
            state.status = "failed"
            state.termination = "critical_failure"
            state.limit(
                "internal_error",
                "critical",
                f"The workflow stopped after an internal error ({type(exc).__name__}).",
                stage=state.stage,
            )
        return self.finish()

    # Helpers

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise WorkflowCancelled

    def cancel_tasks(self) -> None:
        for task in list(self.tasks):
            task.cancel()

    def mark_cancelled(self) -> None:
        self.cancel_tasks()
        self.state.status = "cancelled"
        self.state.termination = "cancelled"
        self.state.limit(
            "cancelled",
            "critical",
            "The workflow was cancelled.",
            stage=self.state.stage,
        )

    def emit(self, type: str, *, role=None, round=None, record_ids=(), data=None):
        return self.events.emit(
            type,
            self.state.stage,
            role=role,
            round=round,
            record_ids=record_ids,
            data=data,
        )

    def limits(self, role: Role) -> AgentLimits:
        overrides = dict(self.config.role_limits.get(role, {}))
        if self.config.retrieval_mode:
            overrides.setdefault("retrieval_mode", self.config.retrieval_mode)
        if not self.config.lexical_fallback:
            overrides["lexical_fallback"] = False
        return resolve_limits(self.settings, role, overrides)

    def mandatory_after(self, stage: WorkflowStage) -> int:
        """Execution slots that later critical stages still need."""
        order = self.stages
        later = order[order.index(stage) + 1 :] if stage in order else []
        need = 0
        if "party_submissions" in later:
            need += 2
        if "verification" in later:
            need += 1
        if "final_synthesis" in later:
            need += 1
        return need

    def job(
        self,
        role: Role,
        kind: str,
        *,
        round: int = 0,
        submissions: list[Submission] = (),
        context: ContextManifest | None = None,
        question: ClarificationRequest | None = None,
        rebut: list[UUID] = (),
        findings=(),
        notes: list[str] = (),
        repair: list[str] = (),
        attempt: int = 1,
        assisted: bool = False,
        permitted: bool = False,
    ) -> Job:
        stage = self.state.stage
        research = (
            role == "judge" and kind == "final" and self.config.mode == "research"
        )
        run_id = uuid5(
            self.run_id,
            f"{stage}:{role}:{kind}:{round}:{question and question.id}:{attempt}",
        )
        task = Task(
            kind=kind,
            stage=stage,
            round=round,
            question=question,
            rebut_submission_ids=list(rebut),
            findings=list(findings),
            simulated_finding_permitted=permitted,
            repair_notes=list(repair)[:20],
            context_notes=list(notes)[:40],
        )
        run_input = RunInput(
            dossier=self.state.snapshot.dossier(),
            submissions=list(submissions),
            mode="research" if research else "assistance",
            assisted_review=assisted,
            task=task,
            run_id=run_id,
        )
        return Job(
            role=role,
            kind=kind,
            stage=stage,
            round=round,
            run_input=run_input,
            limits=self.limits(role),
            context=context or ContextManifest(),
            question_id=question.id if question else None,
            attempt=attempt,
        )

    def skipped(self, job: Job, code: str, message: str, status="skipped") -> Outcome:
        execution = AgentExecution(
            execution_id=job.run_input.run_id,
            role=job.role,
            stage=job.stage,
            round=job.round,
            task=job.kind,
            attempt=job.attempt,
            status=status,
            critical=job.critical,
            question_id=job.question_id,
            error_code=code,
            error_message=message,
            context=job.context,
        )
        self.state.executions.append(execution)
        self.emit(
            "agent.failed",
            role=job.role,
            round=job.round,
            record_ids=[execution.execution_id],
            data={"status": status, "error_code": code, "task": job.kind},
        )
        return Outcome(job, None, execution)

    async def execute(
        self,
        jobs: list[Job],
        *,
        keep: int = 0,
        all_or_none: bool = False,
        mandatory=False,
    ) -> list[Outcome]:
        if not jobs:
            return []
        reservation = None
        launch = list(jobs)
        denied = None
        while launch:
            try:
                reservation = await self.ledger.reserve(
                    len(launch),
                    input_tokens=sum(
                        j.context.estimated_tokens + OVERHEAD_TOKENS for j in launch
                    ),
                    output_tokens=sum(j.limits.max_output_tokens for j in launch),
                    tool_calls=sum(self.tool_limit(j) for j in launch),
                    keep=keep,
                )
                break
            except BudgetDenied as exc:
                denied = exc.reason
                if all_or_none:
                    launch = []
                else:
                    launch = launch[:-1]
        outcomes = []
        for job in jobs[len(launch) :]:
            outcomes.append(
                self.skipped(job, "budget", f"Workflow budget denied: {denied}.")
            )
        if denied:
            self.emit(
                "budget.updated",
                data={"denied": denied, **self.budget_summary()},
            )
        if not launch:
            if mandatory:
                raise WorkflowStop(
                    "budget_exhausted",
                    denied,
                    f"A critical stage could not run within the budget ({denied}).",
                )
            return outcomes
        tasks = [asyncio.create_task(self.run_one(job, reservation)) for job in launch]
        self.tasks.update(tasks)
        try:
            results = await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            self.tasks.difference_update(tasks)
        for job, item in zip(launch, results, strict=True):
            if isinstance(item, BaseException):
                logger.error("Agent task failed outside the runner: %r", item)
                if not job.settled:
                    # The agent may have reached a provider: count the slot as
                    # consumed with unknown usage instead of releasing it.
                    await self.ledger.settle(reservation, None)
                    job.settled = True
                outcomes.append(
                    self.skipped(job, "internal", "Agent task failed.", "failed")
                )
            else:
                outcomes.append(item)
        order = {id(job): index for index, job in enumerate(jobs)}
        outcomes.sort(key=lambda o: order[id(o.job)])
        self.emit("budget.updated", data=self.budget_summary())
        return outcomes

    def tool_limit(self, job: Job) -> int:
        calls = PROFILES[job.role].max_calls
        if job.limits.max_tool_calls is not None:
            calls = min(calls, job.limits.max_tool_calls)
        return calls

    async def run_one(self, job: Job, reservation) -> Outcome:
        async with self.semaphore:
            if self.cancel_event.is_set():
                await self.ledger.release(reservation, 1)
                return self.skipped(
                    job, "cancelled", "Cancelled before launch.", "cancelled"
                )
            started = datetime.now(UTC)
            self.emit(
                "agent.started",
                role=job.role,
                round=job.round,
                record_ids=[job.run_input.run_id],
                data={
                    "task": job.kind,
                    "attempt": job.attempt,
                    "context_submissions": len(job.context.included_submission_ids),
                    "context_findings": len(job.context.included_finding_ids),
                    "omitted": len(job.context.omitted),
                },
            )
            result = None
            code = message = None
            status = "failed"
            timeout = self.config.budgets.agent_timeout_seconds
            settings = self.settings.model_copy(
                update={
                    "llm_timeout_seconds": min(
                        self.settings.llm_timeout_seconds, timeout
                    )
                }
            )
            provider = (
                self.provider_factory(job.role, job.kind, job.attempt)
                if self.provider_factory
                else None
            )
            try:
                async with asyncio.timeout(timeout):
                    result = await self.runner(
                        job.role,
                        job.run_input,
                        settings,
                        corpus=self.corpus,
                        provider_name=self.config.provider,
                        model=self.config.model,
                        consent=self.config.consent_remote_generation,
                        provider=provider,
                        limits=job.limits,
                        remote_embedding=self.config.consent_remote_embedding,
                    )
                status = result.status
                if result.error:
                    code, message = result.error.code, result.error.message
            except TimeoutError:
                code, message = "timeout", "The agent exceeded its time budget."
            except asyncio.CancelledError:
                code, message, status = (
                    "cancelled",
                    "The agent was cancelled.",
                    "cancelled",
                )
            except Exception as exc:  # noqa: BLE001 - recorded as a failed run
                logger.error("Agent runner raised %s", type(exc).__name__)
                code, message = "internal", "The agent runner raised an error."
            basis = await self.ledger.settle(reservation, result)
            job.settled = True
            submission = result.submission if result and status == "completed" else None
            if result and result.submission and submission is None:
                code = code or "integrity"
                message = message or "A failed run returned a submission."
            if submission is not None:
                try:
                    self.state.add_submission(submission)
                except ValueError as exc:
                    # Never record an execution as successful when its
                    # submission could not be recorded.
                    submission = None
                    status, code, message = "failed", "integrity", str(exc)
            execution = AgentExecution(
                execution_id=job.run_input.run_id,
                role=job.role,
                stage=job.stage,
                round=job.round,
                task=job.kind,
                attempt=job.attempt,
                status=status,
                critical=job.critical,
                provider=result.provider if result else self.config.provider,
                model=result.model if result else None,
                prompt_version=result.prompt_version if result else PROMPT_VERSION,
                submission_id=submission.submission_id if submission else None,
                question_id=job.question_id,
                error_code=code,
                error_message=message,
                usage=result.usage if result else Usage(),
                estimated_usage=result.estimated_usage if result else Usage(),
                embedding_usage=result.embedding_usage if result else Usage(),
                usage_basis=basis,
                duration_ms=result.duration_ms if result else 0,
                tools=self.tool_summary(result),
                coverage_codes=sorted({n.code for n in result.coverage})
                if result
                else [],
                warnings=result.warnings[:20] if result else [],
                checks=result.checks[:300] if result else [],
                context=job.context,
                started_at=started,
                finished_at=datetime.now(UTC),
            )
            self.state.executions.append(execution)
            self.emit(
                "agent.completed" if status == "completed" else "agent.failed",
                role=job.role,
                round=job.round,
                record_ids=[execution.execution_id],
                data={
                    "task": job.kind,
                    "status": status,
                    "error_code": code,
                    "usage_basis": basis,
                    "tools": [t.model_dump() for t in execution.tools],
                    "checks": dict(Counter(check.status for check in result.checks))
                    if result
                    else {},
                    "coverage": execution.coverage_codes,
                },
            )
            if submission is not None:
                sub = submission
                self.emit(
                    "submission.created",
                    role=job.role,
                    round=job.round,
                    record_ids=[sub.submission_id],
                    data={
                        "kind": sub.kind,
                        "disposition": sub.disposition,
                        "claim_ids": [c.id for c in [*sub.facts, *sub.legal_claims]][
                            :40
                        ],
                        "issues": len(sub.issues),
                        "authority_ids": [a.id for a in sub.authority_locators],
                        "reviewed_submission_ids": [
                            str(i) for i in sub.reviewed_submission_ids
                        ],
                    },
                )
            if submission is None and result is not None and result.submission:
                result = result.model_copy(update={"submission": None})
            return Outcome(job, result, execution)

    @staticmethod
    def tool_summary(result: RunResult | None) -> list[ToolSummary]:
        if result is None:
            return []
        rows: dict[str, ToolSummary] = {}
        for record in result.tools:
            row = rows.setdefault(record.name, ToolSummary(name=record.name))
            if record.status == "ok":
                row.ok += 1
            else:
                row.error += 1
        return list(rows.values())

    def budget_summary(self) -> dict:
        state = self.ledger.snapshot()
        return {
            "agent_executions": state.agent_executions,
            "reserved_executions": state.reserved_executions,
            "tool_calls": state.tool_calls,
            "estimated_input_tokens": state.estimated_input_tokens,
            "reported_input_tokens": state.reported_input_tokens,
            "exhausted": state.exhausted,
        }

    def record_failures(self, outcomes: list[Outcome]) -> None:
        for outcome in outcomes:
            execution = outcome.execution
            if execution.status == "completed":
                continue
            rule = dependency(execution.role, execution.task)
            self.state.limit(
                f"{execution.role}_{execution.task}_{execution.status}".replace(
                    "-", "_"
                ),
                "critical" if rule.critical else "material",
                f"{execution.role} {execution.task} {execution.status} "
                f"({execution.error_code}). {rule.on_failure}",
                stage=execution.stage,
                role=execution.role,
            )

    def contextual(self, role: Role, kind: str, **options):
        """Assemble context, or return a skipped outcome on overflow."""
        try:
            return assemble(
                self.state,
                role,
                kind,
                budget=self.config.context_budget_tokens,
                **options,
            ), None
        except ContextOverflow as overflow:
            return None, overflow.manifest

    # Stage 0

    async def stage_case_preparation(self) -> None:
        state = self.state
        dossier = state.snapshot.dossier()
        cfg = self.config
        errors = []
        if cfg.profile != "single-agent" and dossier.kind == "real":
            errors.append(
                "Adversarial simulation requires a fictional or authorised offline "
                "benchmark dossier."
            )
        if cfg.mode == "research" and (
            dossier.kind == "real"
            or (
                dossier.kind == "offline-benchmark" and not dossier.benchmark_authorised
            )
        ):
            errors.append("Research mode requires an authorised research dossier.")
        if cfg.provider == "openai" and (
            not cfg.consent_remote_generation
            or dossier.kind != "fictional"
            or not dossier.public_research
        ):
            errors.append(
                "Remote generation requires explicit consent and public "
                "fictional input."
            )
        if not state.snapshot.verify():
            errors.append("The dossier snapshot failed fingerprint verification.")
        if errors:
            raise WorkflowStop("failed", "critical_failure", " ".join(errors))
        if dossier.as_of_date is None:
            state.limit(
                "currency_unverified",
                "material",
                "No point-in-time date was supplied. Retrieval uses the latest "
                "ingested versions with currency warnings.",
                stage="case_preparation",
            )
        if not dossier.evidence:
            state.limit(
                "missing_evidence",
                "material",
                "The dossier contains no evidence items. Missing information "
                "remains missing.",
                stage="case_preparation",
            )
        if not dossier.charges:
            state.limit(
                "no_alleged_charges",
                "advisory",
                "The dossier names no alleged charge.",
                stage="case_preparation",
            )
        if self.corpus is None:
            state.limit(
                "corpus_unavailable",
                "material",
                "Legal tools ran without the local legislation corpus.",
                stage="case_preparation",
            )
        if cfg.consent_remote_embedding:
            state.limit(
                "remote_embedding_permitted",
                "advisory",
                "Remote embedding was permitted for public legal search queries "
                "only. Queries repeating case material stayed local.",
                stage="case_preparation",
            )
        self.emit(
            "workflow.warning" if state.limitations else "stage.prepared",
            data={
                "dossier_fingerprint": state.snapshot.fingerprint,
                "jurisdiction": "Queensland",
                "as_of_date": str(dossier.as_of_date) if dossier.as_of_date else None,
                "evidence": len(dossier.evidence),
                "charges": [c.id for c in dossier.charges],
                "disputes": len(dossier.disputed_claims),
                "limitations": [row.code for row in state.limitations],
            },
        )

    # Stage 1

    async def stage_independent_research(self) -> None:
        jobs = [
            self.job("evidence", "initial"),
            self.job("legal-research", "initial"),
        ]
        outcomes = await self.execute(
            jobs, keep=self.mandatory_after("independent_research")
        )
        self.record_failures(outcomes)

    # Stage 2

    async def stage_party_submissions(self) -> None:
        jobs = []
        for role in ("prosecution", "defence"):
            assembled, overflow = self.contextual(role, "initial")
            if assembled is None:
                raise WorkflowStop(
                    "partial",
                    "critical_failure",
                    "Initial party context exceeded the budget.",
                )
            jobs.append(
                self.job(
                    role,
                    "initial",
                    submissions=assembled.submissions,
                    context=assembled.manifest,
                )
            )
        outcomes = await self.execute(
            jobs,
            keep=self.mandatory_after("party_submissions"),
            all_or_none=True,
            mandatory=True,
        )
        self.record_failures(outcomes)
        completed = [o for o in outcomes if o.submission]
        if len(completed) == 1:
            missing = {"prosecution", "defence"} - {o.job.role for o in completed}
            self.state.limit(
                "one_sided",
                "critical",
                f"Only one party submission is available ({', '.join(missing)} "
                "missing). The analysis must not be presented as balanced.",
                stage="party_submissions",
            )
        self.emit(
            "stage.independence",
            data={
                "shared_inputs": [
                    str(i) for i in jobs[0].context.included_submission_ids
                ],
                "prosecution_inputs": [
                    str(i) for i in jobs[0].context.included_submission_ids
                ],
                "defence_inputs": [
                    str(i) for i in jobs[1].context.included_submission_ids
                ],
            },
        )

    # Stage 3

    async def stage_preliminary_analysis(self) -> None:
        assembled, overflow = self.contextual("judge", "preliminary")
        if assembled is None:
            self.state.limit(
                "preliminary_context",
                "material",
                "Preliminary analysis context exceeded the budget.",
                stage="preliminary_analysis",
            )
            return
        outcomes = await self.execute(
            [
                self.job(
                    "judge",
                    "preliminary",
                    submissions=assembled.submissions,
                    context=assembled.manifest,
                )
            ],
            keep=self.mandatory_after("preliminary_analysis"),
        )
        self.record_failures(outcomes)

    # Stage 4

    async def stage_clarification(self) -> None:
        state = self.state
        policy = self.config.policy
        source = state.latest("judge", "preliminary")
        if source is None:
            self.deliberation = "preliminary_unavailable"
            return
        if policy.max_clarification_rounds == 0:
            self.deliberation = "not_applicable"
            return
        dossier = state.snapshot.dossier()
        for round in range(1, policy.max_clarification_rounds + 1):
            proposals = [
                ProposedClarification.model_validate(row)
                for row in source.output.get("clarification_requests", [])
            ]
            if not proposals:
                self.deliberation = "no_further_clarification"
                break
            subs = list(state.submissions.values())
            known = Known(
                claims={k: v.submission_id for k, v in known_claims(subs).items()},
                submissions=set(state.submissions),
                evidence={item.id for item in dossier.evidence},
                authorities={a.id for s in subs for a in s.authority_locators},
            )
            keep = self.mandatory_after("clarification")
            accepted, rejected = validate_proposals(
                proposals,
                round=round,
                requested_by=source.submission_id,
                known=known,
                previous=[r for r in state.clarifications if r.status == "accepted"],
                responses={r.question_id: r for r in state.responses},
                max_questions=policy.max_questions_per_round,
                available_slots=self.ledger.available_slots(keep),
            )
            for request in accepted:
                state.clarifications.append(
                    ClarificationRecord(request=request, status="accepted")
                )
                self.emit(
                    "clarification.requested",
                    role=request.target_role,
                    round=round,
                    record_ids=[request.id, *request.claim_ids],
                    data={"priority": request.priority, "status": "accepted"},
                )
            for request, reasons in rejected:
                state.clarifications.append(
                    ClarificationRecord(
                        request=request, status="rejected", rejection_reasons=reasons
                    )
                )
                self.emit(
                    "clarification.rejected",
                    role=request.target_role,
                    round=round,
                    record_ids=[request.id],
                    data={"reasons": reasons},
                )
            if not accepted:
                reasons = [set(r) for _, r in rejected]
                if all("repeated_question" in r for r in reasons):
                    self.deliberation = "repeated_question"
                elif any("budget" in r for r in reasons):
                    self.deliberation = "max_agent_executions"
                else:
                    self.deliberation = "all_requests_rejected"
                break
            jobs = []
            for request in accepted:
                assembled, overflow = self.contextual(
                    request.target_role, "clarification", question=request
                )
                job = self.job(
                    request.target_role,
                    "clarification",
                    round=round,
                    submissions=assembled.submissions if assembled else [],
                    context=assembled.manifest if assembled else overflow,
                    question=request,
                )
                if assembled is None:
                    self.skipped(job, "context_budget", "Context exceeded the budget.")
                    state.responses.append(
                        ClarificationResponse(
                            question_id=request.id,
                            role=request.target_role,
                            round=round,
                            execution_id=job.run_input.run_id,
                            submission_id=None,
                            status="skipped",
                        )
                    )
                    continue
                jobs.append(job)
            outcomes = await self.execute(jobs, keep=keep)
            self.record_failures(outcomes)
            for outcome in outcomes:
                self.record_response(outcome, round)
            self.check_cancelled()
            if any(o.execution.error_code == "budget" for o in outcomes):
                self.deliberation = "max_agent_executions"
                break
            if round == policy.max_clarification_rounds:
                self.deliberation = "max_rounds"
                break
            assembled, overflow = self.contextual("judge", "clarification-review")
            if assembled is None:
                self.deliberation = "token_budget"
                break
            review = await self.execute(
                [
                    self.job(
                        "judge",
                        "clarification-review",
                        round=round,
                        submissions=assembled.submissions,
                        context=assembled.manifest,
                    )
                ],
                keep=keep,
            )
            self.record_failures(review)
            if not review[0].submission:
                self.deliberation = (
                    "max_agent_executions"
                    if review[0].execution.error_code == "budget"
                    else "preliminary_unavailable"
                )
                break
            source = review[0].submission
        self.emit("stage.deliberation", data={"termination": self.deliberation})

    def record_response(self, outcome: Outcome, round: int) -> None:
        job = outcome.job
        sub = outcome.submission
        output = sub.output if sub else {}
        response = ClarificationResponse(
            question_id=job.question_id,
            role=job.role,
            round=round,
            execution_id=outcome.execution.execution_id,
            submission_id=sub.submission_id if sub else None,
            status=outcome.execution.status,
            resolution=output.get("resolution"),
            answer=output.get("answer"),
            revised_interpretation=output.get("revised_interpretation"),
            remaining_uncertainty=output.get("remaining_uncertainty", []),
            evidence_ids=sub.evidence_ids if sub else [],
            authority_ids=[a.id for a in sub.authority_locators] if sub else [],
        )
        self.state.responses.append(response)
        self.emit(
            "clarification.completed",
            role=job.role,
            round=round,
            record_ids=[job.question_id, *([sub.submission_id] if sub else [])],
            data={"status": response.status, "resolution": response.resolution},
        )

    # Stage 5

    async def stage_rebuttal(self) -> None:
        state = self.state
        rounds = self.config.policy.rebuttal_rounds
        if rounds == 0:
            return
        prosecution = state.latest("prosecution")
        defence = state.latest("defence")
        if not (prosecution and defence):
            state.limit(
                "rebuttal_skipped",
                "material",
                "Rebuttal requires both independent party submissions.",
                stage="rebuttal",
            )
            return
        for round in range(1, rounds + 1):
            jobs, targets = [], {}
            for role, target in (("prosecution", defence), ("defence", prosecution)):
                assembled, overflow = self.contextual(role, "rebuttal")
                if assembled is None:
                    state.limit(
                        "rebuttal_context",
                        "material",
                        "Rebuttal context exceeded the budget.",
                        stage="rebuttal",
                    )
                    return
                job = self.job(
                    role,
                    "rebuttal",
                    round=round,
                    submissions=assembled.submissions,
                    context=assembled.manifest,
                    rebut=[target.submission_id],
                )
                targets[id(job)] = target.submission_id
                jobs.append(job)
            outcomes = await self.execute(
                jobs, keep=self.mandatory_after("rebuttal"), all_or_none=True
            )
            self.record_failures(outcomes)
            for outcome in outcomes:
                sub = outcome.submission
                output = RebuttalOutput.model_validate(sub.output) if sub else None
                record = RebuttalRecord(
                    role=outcome.job.role,
                    round=round,
                    execution_id=outcome.execution.execution_id,
                    submission_id=sub.submission_id if sub else None,
                    target_submission_id=targets[id(outcome.job)],
                    status=outcome.execution.status,
                    challenges=output.challenges if output else [],
                    disagreements=output.disagreements if output else [],
                )
                state.rebuttals.append(record)
                self.emit(
                    "rebuttal.completed",
                    role=outcome.job.role,
                    round=round,
                    record_ids=[
                        *([sub.submission_id] if sub else []),
                        *(c.target_claim_id for c in record.challenges),
                    ],
                    data={
                        "status": record.status,
                        "challenges": dict(Counter(c.kind for c in record.challenges)),
                        "disagreements": len(record.disagreements),
                    },
                )

    # Stage 6

    async def stage_verification(self) -> None:
        state = self.state
        subs = list(state.submissions.values())
        if len(subs) > 24:
            state.limit(
                "verification_truncated",
                "material",
                f"{len(subs) - 24} submissions exceeded the verification input limit.",
                stage="verification",
            )
        job = self.job(
            "verification",
            "initial",
            submissions=subs[:24],
            assisted=self.config.assisted_verification,
            context=ContextManifest(
                included_submission_ids=[s.submission_id for s in subs[:24]]
            ),
        )
        outcomes = await self.execute([job], keep=self.mandatory_after("verification"))
        self.record_failures(outcomes)
        result = outcomes[0].result
        findings = []
        output = result.output if result else None
        if isinstance(output, VerificationOutput):
            findings += from_checks(output.reference_checks)
            if output.substantive_review:
                owners = {k: v.submission_id for k, v in known_claims(subs).items()}
                findings += from_review(output.substantive_review, owners)
        else:
            state.limit(
                "verification_unavailable",
                "material",
                "The Verification Agent did not return reference checks.",
                stage="verification",
            )
        findings += workflow_checks(state)
        state.findings = dedupe(findings)
        self.emit(
            "verification.completed",
            record_ids=[f.id for f in state.findings][:60],
            data={
                "agent_status": outcomes[0].execution.status,
                "assisted": self.config.assisted_verification,
                "by_severity": dict(Counter(f.severity for f in state.findings)),
                "by_category": dict(Counter(f.category for f in state.findings)),
            },
        )

    # Stage 7

    def simulation_gates(self) -> list[str]:
        if self.config.mode != "research":
            return ["Assistance mode does not produce simulated findings."]
        state = self.state
        reasons = []
        if self.config.profile == "single-agent":
            reasons.append("The single-agent profile has no independent verification.")
        for role in ("evidence", "legal-research", "prosecution", "defence"):
            if self.config.profile != "single-agent" and state.latest(role) is None:
                reasons.append(f"The {role} submission is unavailable.")
        if self.config.profile != "single-agent":
            verification = state.execution("verification")
            if verification is None or verification.status != "completed":
                reasons.append("Independent verification did not complete.")
        if any(f.severity != "advisory" for f in state.findings):
            reasons.append("Material or critical verification findings remain.")
        if any(row.severity != "advisory" for row in state.limitations):
            reasons.append("Material workflow limitations remain.")
        if any(
            r.status != "completed" or r.resolution != "resolved"
            for r in state.responses
        ):
            reasons.append("At least one clarification question is unresolved.")
        codes = {n.code for s in state.submissions.values() for n in s.coverage}
        if codes & GAP_CODES:
            reasons.append("Retrieval coverage gaps remain.")
        if state.snapshot.dossier().disputed_claims:
            reasons.append("The dossier records disputed claims.")
        return reasons

    def final_notes(self) -> list[str]:
        notes = []
        if self.config.profile == "single-agent":
            notes.append(
                "Single-agent baseline: no adversarial submissions, clarification "
                "or independent verification were run."
            )
        for row in self.state.limitations:
            if row.severity != "advisory":
                notes.append(f"{row.code}: {row.detail}"[:500])
        if self.deliberation not in {"not_applicable", "not_started"}:
            notes.append(f"Clarification ended: {self.deliberation}.")
        return notes[:40]

    async def stage_final_synthesis(self) -> None:
        state = self.state
        gates = self.simulation_gates()
        state.simulation_gates = gates
        state.simulation_permitted = self.config.mode == "research" and not gates
        attempts = 1 + self.config.policy.max_repair_attempts
        repair: list[str] = []
        for attempt in range(1, attempts + 1):
            assembled, overflow = self.contextual(
                "judge", "final", findings=state.findings
            )
            if assembled is None:
                state.limit(
                    "final_context",
                    "critical",
                    "Critical final context exceeded the budget.",
                    stage="final_synthesis",
                )
                break
            job = self.job(
                "judge",
                "final",
                submissions=assembled.submissions,
                context=assembled.manifest,
                findings=assembled.findings,
                notes=self.final_notes(),
                repair=repair,
                attempt=attempt,
                permitted=state.simulation_permitted,
            )
            outcomes = await self.execute([job], mandatory=attempt == 1)
            outcome = outcomes[0]
            state.final_attempts = attempt
            if outcome.execution.error_code == "budget":
                break
            findings = final_checks(
                state,
                outcome.submission,
                assembled.findings,
                simulation_permitted=state.simulation_permitted,
                profile=self.config.profile,
            )
            if outcome.execution.status != "completed":
                findings = findings[:1]
                findings[0] = findings[0].model_copy(
                    update={
                        "detail": f"The final Judge run failed "
                        f"({outcome.execution.error_code}): "
                        f"{outcome.execution.error_message}"[:1600]
                    }
                )
            state.final_findings = findings
            if not findings:
                state.final_submission = outcome.submission
                state.final_status = "verified-structure"
                break
            self.emit(
                "workflow.warning",
                role="judge",
                record_ids=[f.id for f in findings],
                data={
                    "final_verification": "failed",
                    "attempt": attempt,
                    "repair_permitted": attempt < attempts,
                },
            )
            repair = [f.detail for f in findings]
            self.check_cancelled()
        if state.final_status != "verified-structure":
            state.final_status = "rejected" if state.final_attempts else "absent"
            state.limit(
                "final_rejected",
                "critical",
                "The final Judge output did not pass deterministic verification "
                "and is not published as a successful result.",
                stage="final_synthesis",
                role="judge",
            )

    async def stage_final_verification(self) -> None:
        state = self.state
        final = state.final_submission
        if final is not None:
            recheck = final_checks(
                state,
                final,
                [f for f in state.findings],
                simulation_permitted=state.simulation_permitted,
                profile=self.config.profile,
            )
            # Findings passed to the Judge may have been context-limited; only
            # integrity and outcome restrictions are re-asserted here.
            recheck = [
                f
                for f in recheck
                if f.category in {"handoff-integrity", "outcome-restriction"}
            ]
            if recheck or not state.snapshot.verify():
                state.final_status = "rejected"
                state.final_findings = recheck
        self.emit(
            "verification.completed",
            role="judge",
            record_ids=[f.id for f in state.final_findings],
            data={
                "final_status": state.final_status,
                "attempts": state.final_attempts,
                "simulation_permitted": state.simulation_permitted,
            },
        )

    # Completion

    def finish(self) -> WorkflowResult:
        from judge_api.orchestration.report import build_report

        state = self.state
        if self.result is not None:
            return self.result
        if state.termination == "not_started":
            state.termination = self.deliberation
        if state.status == "running":
            state.status = self.final_status()
        if state.stage not in {"report", "finished"}:
            state.advance("report")
        self.finished_at = datetime.now(UTC)
        report = build_report(self)
        state.advance("finished")
        terminal = {
            "cancelled": "workflow.cancelled",
            "failed": "workflow.failed",
            "budget_exhausted": "workflow.failed",
        }.get(state.status, "workflow.completed")
        self.emit(
            terminal,
            data={
                "status": state.status,
                "termination": state.termination,
                "final_status": state.final_status,
                "executions": len(state.executions),
            },
        )
        self.events.close()
        self.result = WorkflowResult(
            run_id=self.run_id,
            status=state.status,
            termination_reason=state.termination,
            stages=state.history,
            executions=state.executions,
            submissions=list(state.submissions.values()),
            clarifications=state.clarifications,
            responses=state.responses,
            rebuttals=state.rebuttals,
            findings=state.findings,
            limitations=state.limitations,
            budget=self.ledger.snapshot(),
            report=report,
            event_count=len(self.events.trace),
            dropped_events=self.events.dropped,
        )
        return self.result

    def final_status(self) -> str:
        state = self.state
        if state.final_status != "verified-structure":
            return "partial" if state.submissions else "failed"
        if any(row.severity == "critical" for row in state.limitations):
            return "partial"
        if (
            state.limitations
            or any(e.status != "completed" for e in state.executions)
            or any(f.severity != "advisory" for f in state.findings)
        ):
            return "completed_with_limitations"
        return "completed"
