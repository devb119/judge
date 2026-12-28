"""Evaluation CLI.

Examples::

    python -m judge_api.evaluation.cli datasets list
    python -m judge_api.evaluation.cli datasets validate judge-dev 1.0.0 --corpus
    python -m judge_api.evaluation.cli plan data/benchmarks/experiments/pilot.json
    python -m judge_api.evaluation.cli run data/benchmarks/experiments/pilot.json
    python -m judge_api.evaluation.cli status pilot-offline
    python -m judge_api.evaluation.cli cancel pilot-offline
    python -m judge_api.evaluation.cli resume pilot-offline
    python -m judge_api.evaluation.cli score pilot-offline
    python -m judge_api.evaluation.cli analyse pilot-offline
    python -m judge_api.evaluation.cli export pilot-offline --out evaluation-output/p

Exit codes: 0 success; 1 error; 2 invalid input or validation failure;
3 refused (for example, paid execution not confirmed); 4 incomplete (the
experiment is still running when ``--max-seconds`` elapsed).

The mock provider is the default. A paid experiment runs only with
``--confirm-paid <spec_sha256>``, naming the exact specification approved.
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path
from time import monotonic

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker

from judge_api.agents.runner import run_agent
from judge_api.agents.tools import DatabaseCorpus
from judge_api.database import create_database_engine
from judge_api.evaluation.analysis import analyse
from judge_api.evaluation.annotation import (
    AnnotationError,
    agreement,
    blinded_package,
    parse_ratings,
)
from judge_api.evaluation.corpus import authority_resolver
from judge_api.evaluation.datasets import (
    DatasetError,
    freeze,
    list_datasets,
    load_dataset,
    summary,
    validate,
)
from judge_api.evaluation.exports import write_bundle
from judge_api.evaluation.plan import plan, price_table
from judge_api.evaluation.scheduler import ExperimentRefused, ExperimentScheduler
from judge_api.evaluation.scoring import score_experiment
from judge_api.evaluation.service import (
    PlanRejected,
    corpus_fingerprint,
    create,
    prepare,
)
from judge_api.evaluation.spec import ExperimentSpec, load_spec
from judge_api.evaluation.store import PostgresEvaluationStore
from judge_api.orchestration.report import render_markdown
from judge_api.persistence.postgres import PostgresStore
from judge_api.persistence.store import Conflict, NotFound, StoreError
from judge_api.runs.manager import RunNotifier, WorkflowManager
from judge_api.settings import Settings

OK, ERROR, INVALID, REFUSED, INCOMPLETE = 0, 1, 2, 3, 4


def emit(data, as_json: bool, text: str | None = None) -> None:
    if as_json:
        print(json.dumps(data, indent=2, default=str))
    else:
        print(text if text is not None else json.dumps(data, indent=2, default=str))


class Context:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.engine = create_database_engine(settings)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.store = PostgresStore(self.sessions)
        self.evaluation = PostgresEvaluationStore(self.sessions)

    async def close(self) -> None:
        await self.engine.dispose()

    async def experiment(self, key: str):
        found = await self.evaluation.find_experiment(key)
        if found is None:
            raise NotFound(f"No experiment {key!r}.")
        return found


async def cmd_datasets(args, settings: Settings) -> int:
    if args.action == "list":
        rows = []
        for dataset_id, version in list_datasets():
            data = summary(load_dataset(dataset_id, version))
            rows.append(
                {
                    k: data[k]
                    for k in (
                        "dataset_id",
                        "version",
                        "cases",
                        "families",
                        "by_split",
                        "annotation_status",
                        "frozen",
                    )
                }
            )
        emit(rows, args.json)
        return OK
    dataset = load_dataset(args.dataset_id, args.version)
    resolver = None
    ctx = None
    if args.action == "validate" and args.corpus:
        ctx = Context(settings)
        async with ctx.sessions() as session:
            resolver = await authority_resolver(session)
    try:
        problems = validate(dataset, resolver)
    finally:
        if ctx:
            await ctx.close()
    errors = [p for p in problems if p.level == "error"]
    if args.action == "validate":
        emit(
            {
                "dataset": dataset.key,
                "errors": len(errors),
                "warnings": len(problems) - len(errors),
                "problems": [p.as_dict() for p in problems],
                "summary": summary(dataset),
            },
            args.json,
        )
        return INVALID if errors else OK
    # freeze
    if errors:
        emit(
            {"refused": "The dataset has validation errors.", "errors": len(errors)},
            args.json,
        )
        return INVALID
    record = freeze(dataset, args.note)
    emit(record.model_dump(mode="json"), args.json)
    return OK


async def cmd_plan(args, settings: Settings) -> int:
    spec = load_spec(args.spec)
    if args.offline:
        dataset = load_dataset(spec.dataset.dataset_id, spec.dataset.version)
        result = plan(spec, dataset)
        payload = result.model_dump(mode="json")
        payload["note"] = (
            "Offline plan: corpus validation and fingerprints were not checked."
        )
    else:
        ctx = Context(settings)
        try:
            prepared = await prepare(spec, ctx.sessions, settings)
        finally:
            await ctx.close()
        result = prepared.plan
        payload = result.model_dump(mode="json")
        payload["corpus_fingerprint"] = prepared.corpus_fingerprint
        payload["validation_problems"] = len(prepared.validation)
    if not args.verbose:
        payload["observations"] = [
            {k: o[k] for k in ("position", "observation_id", "condition", "repetition")}
            for o in payload["observations"]
        ]
    emit(payload, args.json)
    return INVALID if result.problems else OK


def make_manager(ctx: Context) -> WorkflowManager:
    settings = ctx.settings
    corpora = (
        (lambda: DatabaseCorpus(ctx.sessions, settings))
        if settings.workflow_use_corpus
        else (lambda: None)
    )
    return WorkflowManager(
        ctx.store,
        settings,
        corpus_factory=corpora,
        runner=run_agent,
        notifier=RunNotifier(),
        worker_id=f"evaluation-cli-{settings.workflow_worker_id or 'local'}",
    )


async def drive(ctx: Context, experiment, args) -> int:
    spec = ExperimentSpec.model_validate(experiment.spec)
    manager = make_manager(ctx)
    scheduler = ExperimentScheduler(
        ctx.store,
        ctx.evaluation,
        ctx.settings,
        corpus_fingerprint=lambda: corpus_fingerprint(ctx.sessions),
        wake=manager.wake,
        token_verified=bool(args.token_verified),
        price_table=price_table(spec),
    )
    if experiment.paid and experiment.paid_confirmed_at is None:
        if args.confirm_paid != experiment.spec_sha256:
            emit(
                {
                    "refused": "This experiment makes paid provider requests.",
                    "confirm_with": f"--confirm-paid {experiment.spec_sha256}",
                    "worst_case": experiment.manifest.get("usage_bound"),
                },
                args.json,
            )
            return REFUSED
        await ctx.evaluation.confirm_paid(experiment.id)
    try:
        await scheduler.start(experiment.id)
    except ExperimentRefused as error:
        emit({"refused": str(error)}, args.json)
        return REFUSED
    await manager.start()
    started = monotonic()
    try:
        while True:
            result = await scheduler.tick(experiment.id)
            if not args.json and (result.queued or result.not_run):
                print(
                    f"queued {len(result.queued)}, not run {len(result.not_run)}"
                    + (f": {result.note}" if result.note else ""),
                    file=sys.stderr,
                )
            if result.status in {
                "completed",
                "cancelled",
                "budget_exhausted",
                "halted",
            }:
                break
            if args.max_seconds and monotonic() - started > args.max_seconds:
                break
            await asyncio.sleep(args.poll)
    finally:
        await manager.stop()
    final = await ctx.evaluation.get_experiment(experiment.id)
    emit(_status(final), args.json)
    return (
        OK
        if final.status in {"completed", "cancelled", "budget_exhausted", "halted"}
        else INCOMPLETE
    )


def _status(experiment) -> dict:
    return {
        "experiment": experiment.experiment_key,
        "id": str(experiment.id),
        "status": experiment.status,
        "status_note": experiment.status_note,
        "provider": experiment.provider,
        "paid": experiment.paid,
        "observations": experiment.observations,
        "by_status": experiment.by_status,
        "excluded": experiment.excluded,
        "spec_sha256": experiment.spec_sha256,
        "dataset_fingerprint": experiment.dataset_fingerprint,
        "corpus_fingerprint": experiment.corpus_fingerprint,
    }


async def cmd_run(args, settings: Settings) -> int:
    ctx = Context(settings)
    try:
        if args.command == "run":
            spec = load_spec(args.spec)
            prepared = await prepare(spec, ctx.sessions, settings)
            try:
                experiment, created = await create(prepared, ctx.evaluation)
            except PlanRejected as error:
                emit(
                    {"refused": "The plan has problems.", "problems": error.problems},
                    args.json,
                )
                return INVALID
            if not created and not args.json:
                print(
                    "Resuming the existing experiment with this specification.",
                    file=sys.stderr,
                )
        else:
            experiment = await ctx.experiment(args.experiment)
        return await drive(ctx, experiment, args)
    finally:
        await ctx.close()


async def cmd_simple(args, settings: Settings) -> int:
    ctx = Context(settings)
    try:
        experiment = await ctx.experiment(args.experiment)
        if args.command == "status":
            data = _status(experiment)
            data["usage"] = (await ctx.evaluation.usage(experiment.id)).model_dump()
            if args.observations:
                data["observation_list"] = [
                    o.model_dump(mode="json", exclude={"config"})
                    for o in await ctx.evaluation.list_observations(experiment.id)
                ]
            emit(data, args.json)
            return OK
        if args.command == "cancel":
            experiment = await ctx.evaluation.request_cancel(experiment.id)
            emit(
                _status(experiment),
                args.json,
                f"Cancellation recorded: {experiment.status}. "
                "Run `resume` (or keep the API server running) to cancel queued runs.",
            )
            return OK
        if args.command == "exclude":
            observation = next(
                (
                    o
                    for o in await ctx.evaluation.list_observations(experiment.id)
                    if o.observation_key == args.observation
                ),
                None,
            )
            if observation is None:
                raise NotFound(f"No observation {args.observation!r}.")
            await ctx.evaluation.exclude(observation.id, args.reason, args.decided_by)
            emit({"excluded": args.observation, "reason": args.reason}, args.json)
            return OK
        spec = ExperimentSpec.model_validate(experiment.spec)
        dataset = load_dataset(spec.dataset.dataset_id, spec.dataset.version)
        if args.command == "score":
            record = await score_experiment(
                ctx.store, ctx.evaluation, experiment.id, dataset
            )
            emit(
                {
                    "score_set": str(record.id),
                    "rows": len(record.rows),
                    "metrics_version": record.metrics_version,
                    "content_sha256": record.content_sha256,
                },
                args.json,
            )
            return OK
        score_set = await ctx.evaluation.latest_score_set(experiment.id)
        result = analyse(spec, score_set.rows) if score_set else None
        if args.command == "analyse":
            if result is None:
                emit({"refused": "Score the experiment first."}, args.json)
                return REFUSED
            emit(result, args.json, _analysis_text(result))
            return OK
        if args.command == "export":
            # Relative paths follow the shell's working directory, as any
            # other command-line path does.
            out = args.out.resolve()
            annotations = [
                a.model_dump()
                for a in await ctx.evaluation.list_annotations(experiment.id)
            ]
            observations = [
                o.model_dump(mode="json")
                for o in await ctx.evaluation.list_observations(experiment.id)
            ]
            digests = write_bundle(
                out,
                experiment=experiment.model_dump(mode="json"),
                observations=observations,
                score_set=score_set.model_dump(mode="json") if score_set else None,
                analysis=result,
                annotations=annotations,
            )
            emit({"directory": str(out), "files": len(digests)}, args.json)
            return OK
        if args.command == "annotations":
            return await annotations_command(ctx, experiment, spec, args)
        return ERROR
    finally:
        await ctx.close()


async def annotations_command(ctx: Context, experiment, spec, args) -> int:
    if args.action == "package":
        items = []
        for o in await ctx.evaluation.list_observations(experiment.id):
            if o.run_id is None:
                continue
            try:
                envelope, markdown = await ctx.store.get_report(o.run_id)
            except NotFound:
                continue
            items.append(
                {
                    "observation_key": o.observation_key,
                    "condition": o.condition,
                    "run_id": str(o.run_id),
                    "markdown": markdown or render_markdown(envelope.report),
                }
            )
        key = blinded_package(
            experiment.experiment_key,
            items,
            reviewers=args.reviewer,
            seed=spec.seed,
            directory=args.out,
        )
        emit({"items": len(key), "directory": str(args.out)}, args.json)
        return OK
    if args.action == "import":
        key = json.loads((args.key).read_text(encoding="utf-8"))["items"]
        rows = parse_ratings(
            args.file.read_text(encoding="utf-8"),
            reviewer_id=args.reviewer_id,
            batch_id=args.batch,
            synthetic=args.synthetic,
            key=key,
        )
        count = await ctx.evaluation.add_annotations(experiment.id, rows)
        emit({"imported": count, "synthetic": args.synthetic}, args.json)
        return OK
    rows = await ctx.evaluation.list_annotations(experiment.id)
    emit(agreement(rows), args.json)
    return OK


def _round(value) -> str:
    return "NA" if value is None else str(round(value, 3))


def _analysis_text(result: dict) -> str:
    lines = [f"Evidence label: {result['evidence_label']}"]
    lines += [f"  - {r}" for r in result["evidence_label_reasons"]]
    for check in result.get("manipulation_checks") or []:
        if check["effective"] is False:
            lines.append(f"WARNING {check['condition']}: {check['note']}")
    acc = result["accounting"]
    lines.append(
        f"Planned {acc['planned']}; by status {acc['by_status']}; "
        f"excluded {len(acc['excluded'])}"
    )
    for condition, data in result["conditions"].items():
        cells = ", ".join(
            f"{m}={'NA' if v['mean'] is None else round(v['mean'], 3)}"
            for m, v in data["metrics"].items()
            if m
            in (
                "completed",
                "invalid_reference_rate",
                "issue_recall_automatic",
                "uncertainty_disclosed",
            )
        )
        lines.append(f"{condition} (n={data['observations']}): {cells}")
    for c in result["comparisons"]:
        if c["family"] == "primary":
            lines.append(
                f"{c['metric']}: {c['condition_b']} - {c['condition_a']} = "
                f"{_round(c['mean_difference'])}"
                f" (pairs {c['n_pairs']}) {c['note']}"
            )
    return "\n".join(lines)


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="JUDGE evaluation framework.")
    root.add_argument("--json", action="store_true", help="Machine-readable output.")
    sub = root.add_subparsers(dest="command", required=True)
    datasets = sub.add_parser("datasets", help="List, validate or freeze datasets.")
    dsub = datasets.add_subparsers(dest="action", required=True)
    dsub.add_parser("list")
    validate_p = dsub.add_parser("validate")
    validate_p.add_argument("dataset_id")
    validate_p.add_argument("version")
    validate_p.add_argument(
        "--corpus",
        action="store_true",
        help="Check authorities against the database corpus.",
    )
    freeze_p = dsub.add_parser("freeze")
    freeze_p.add_argument("dataset_id")
    freeze_p.add_argument("version")
    freeze_p.add_argument("--note", required=True)
    freeze_p.add_argument("--corpus", action="store_true", default=True)

    plan_p = sub.add_parser("plan", help="Dry run: validate and plan a specification.")
    plan_p.add_argument("spec", type=Path)
    plan_p.add_argument("--offline", action="store_true", help="Skip database checks.")
    plan_p.add_argument("--verbose", action="store_true")

    for name in ("run", "resume"):
        p = sub.add_parser(name)
        if name == "run":
            p.add_argument("spec", type=Path)
        else:
            p.add_argument("experiment")
        p.add_argument("--confirm-paid", metavar="SPEC_SHA256")
        p.add_argument("--max-seconds", type=float, default=0)
        p.add_argument("--poll", type=float, default=1.0)
        p.add_argument(
            "--token-verified",
            action="store_true",
            help="Assert operator authorisation equivalent to the execution token "
            "(required for remote providers, as in the API).",
        )

    for name in ("status", "cancel", "score", "analyse", "export"):
        p = sub.add_parser(name)
        p.add_argument("experiment")
        if name == "status":
            p.add_argument("--observations", action="store_true")
        if name == "export":
            p.add_argument("--out", type=Path, required=True)
    exclude = sub.add_parser("exclude", help="Exclude one observation, with a reason.")
    exclude.add_argument("experiment")
    exclude.add_argument("observation")
    exclude.add_argument("--reason", required=True)
    exclude.add_argument("--decided-by", required=True)

    ann = sub.add_parser("annotations", help="Human evaluation packages and imports.")
    ann.add_argument("experiment")
    asub = ann.add_subparsers(dest="action", required=True)
    pkg = asub.add_parser("package")
    pkg.add_argument("--out", type=Path, required=True)
    pkg.add_argument(
        "--reviewer",
        action="append",
        required=True,
        help="Pseudonymous reviewer ID; repeat.",
    )
    imp = asub.add_parser("import")
    imp.add_argument("file", type=Path)
    imp.add_argument("--key", type=Path, required=True)
    imp.add_argument("--reviewer-id", required=True)
    imp.add_argument("--batch", required=True)
    imp.add_argument(
        "--synthetic",
        action="store_true",
        help="Required for test or demonstration ratings.",
    )
    asub.add_parser("agreement")
    return root


async def execute(args) -> int:
    settings = Settings()
    if args.command == "datasets":
        return await cmd_datasets(args, settings)
    if args.command == "plan":
        return await cmd_plan(args, settings)
    if args.command in {"run", "resume"}:
        return await cmd_run(args, settings)
    return await cmd_simple(args, settings)


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return asyncio.run(execute(args))
    except (DatasetError, ValidationError, AnnotationError, ValueError) as error:
        emit({"error": str(error)[:2000]}, True)
        return INVALID
    except Conflict as error:
        emit({"error": error.message, "code": error.code}, True)
        return REFUSED
    except (NotFound, StoreError) as error:
        emit({"error": str(error)}, True)
        return ERROR


if __name__ == "__main__":
    sys.exit(main())
