"""Phase 9 evaluation persistence against a real migrated PostgreSQL database.

    python -m pytest tests/integration/test_evaluation_postgres.py

Every test creates and drops its own database. Runs use the mock provider.
"""

import asyncio
import time

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from judge_api.cases.schemas import CaseCreate, RevisionCreate
from judge_api.database import create_database_engine
from judge_api.evaluation.datasets import load_dataset, workflow_input
from judge_api.evaluation.plan import plan
from judge_api.evaluation.scheduler import ExperimentScheduler
from judge_api.evaluation.scoring import score_experiment
from judge_api.evaluation.service import (
    PlanRejected,
    Prepared,
    corpus_fingerprint,
    create,
    prepare,
)
from judge_api.evaluation.spec import ExperimentSpec
from judge_api.evaluation.store import PostgresEvaluationStore
from judge_api.persistence.postgres import PostgresStore
from judge_api.persistence.store import Conflict
from judge_api.runs.manager import RunNotifier, WorkflowManager

SPEC = {
    "experiment_id": "postgres-pilot",
    "name": "PostgreSQL integration pilot",
    "research_question": "Engineering only.",
    "stage": "engineering-pilot",
    "dataset": {
        "dataset_id": "judge-dev",
        "version": "1.0.0",
        "split": "development",
        "cases": ["jb-001", "jb-006"],
    },
    "conditions": ["single-agent", "judge-centric"],
    "concurrency": 2,
    "total_budget": {"max_runs": 4},
}


def fast(settings):
    return settings.model_copy(
        update={
            "llm_provider": "mock",
            "workflow_use_corpus": False,
            "workflow_poll_seconds": 0.05,
            "workflow_flush_seconds": 0.02,
            "workflow_shutdown_grace_seconds": 1,
        }
    )


async def run_pilot(settings):
    engine = create_database_engine(settings)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    store = PostgresStore(sessions)
    evaluation = PostgresEvaluationStore(sessions)
    try:
        spec = ExperimentSpec.model_validate(SPEC)
        # The fresh database has no legislation: corpus validation must fail
        # and creation must be refused.
        prepared = await prepare(spec, sessions, settings)
        assert any("validation error" in p for p in prepared.plan.problems)
        with pytest.raises(PlanRejected):
            await create(prepared, evaluation)
        # Engineering path for this test only: accept the empty corpus.
        dataset = load_dataset("judge-dev", "1.0.0")
        accepted = Prepared(
            spec,
            dataset,
            plan(spec, dataset),
            prepared.manifest,
            prepared.corpus_fingerprint,
            prepared.validation,
        )
        experiment, created = await create(accepted, evaluation)
        assert created
        again, created_again = await create(accepted, evaluation)
        assert again.id == experiment.id and not created_again
        manager = WorkflowManager(
            store, settings, corpus_factory=lambda: None, notifier=RunNotifier()
        )
        scheduler = ExperimentScheduler(
            store,
            evaluation,
            settings,
            corpus_fingerprint=lambda: corpus_fingerprint(sessions),
            wake=manager.wake,
        )
        await scheduler.start(experiment.id)
        await manager.start()
        deadline = time.monotonic() + 120
        try:
            while time.monotonic() < deadline:
                result = await scheduler.tick(experiment.id)
                if result.status == "completed":
                    break
                await asyncio.sleep(0.1)
        finally:
            await manager.stop()
        assert result.status == "completed"
        rows = await evaluation.list_observations(experiment.id)
        assert len(rows) == 4 and all(o.run_id for o in rows)
        await scheduler.tick(experiment.id)  # resume: nothing new
        async with sessions() as session:
            runs = await session.scalar(text("SELECT count(*) FROM workflow_runs"))
        assert runs == 4
        record = await score_experiment(store, evaluation, experiment.id, dataset)
        assert len(record.rows) == 4
        usage = await evaluation.usage(experiment.id)
        assert usage.runs == 4 and usage.in_flight_runs == 0
        return experiment, rows, sessions, store, evaluation
    except BaseException:
        await engine.dispose()
        raise


def test_evaluation_pipeline_and_integrity_rules(migrated_database):
    settings = fast(migrated_database)

    async def scenario():
        experiment, rows, sessions, store, evaluation = await run_pilot(settings)
        engine = sessions.kw["bind"]
        try:
            for statement in (
                "UPDATE evaluation_experiments SET spec = '{}'::jsonb",
                "UPDATE evaluation_experiments "
                "SET corpus_fingerprint = repeat('0', 64)",
                "DELETE FROM evaluation_observations",
                "DELETE FROM evaluation_experiments",
                "DELETE FROM evaluation_score_sets",
                "UPDATE evaluation_score_sets SET rows = '[]'::jsonb",
                "UPDATE evaluation_observations SET run_id = NULL, status = 'planned'",
                "UPDATE evaluation_observations SET condition = 'other'",
            ):
                async with sessions.begin() as session:
                    with pytest.raises(DBAPIError):
                        await session.execute(text(statement))
            # A referenced run cannot be deleted from under an observation.
            async with sessions.begin() as session:
                with pytest.raises(DBAPIError):
                    await session.execute(
                        text("DELETE FROM workflow_runs WHERE id = :id"),
                        {"id": rows[0].run_id},
                    )
            with pytest.raises(Conflict):
                await evaluation.exclude(rows[0].id, "short", "rt")
            await evaluation.exclude(rows[0].id, "A recorded, explicit reason.", "rt")
            with pytest.raises(Conflict):
                await evaluation.exclude(
                    rows[0].id, "A second exclusion attempt.", "rt"
                )
            # Deleting a case referenced by an experiment is refused.
            case_id = (await store.get_run(rows[0].run_id)).case_id
            await store.set_archived(case_id, True)
            with pytest.raises(Conflict) as refused:
                await store.delete_case(case_id, delete_runs=True)
            assert refused.value.code == "evaluation_record"
            detail = await evaluation.get_experiment(experiment.id)
            assert detail.excluded == 1 and detail.observations == 4
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_upgrade_from_0006_preserves_records_and_downgrade_refuses_data(
    fresh_database, alembic_config
):
    command.upgrade(alembic_config, "0006_run_status_width")
    settings = fast(fresh_database)

    async def add_case():
        engine = create_database_engine(settings)
        try:
            store = PostgresStore(async_sessionmaker(engine, expire_on_commit=False))
            dossier = workflow_input(load_dataset("judge-dev", "1.0.0").cases["jb-001"])
            return (
                await store.create_case(
                    CaseCreate(
                        title="Before 0007",
                        classification="fictional",
                        research_use="public-research",
                        initial_revision=RevisionCreate(dossier=dossier),
                    )
                )
            ).id
        finally:
            await engine.dispose()

    case_id = asyncio.run(add_case())
    command.upgrade(alembic_config, "head")

    async def check_and_seed():
        engine = create_database_engine(settings)
        try:
            async with engine.begin() as connection:
                count = await connection.scalar(
                    text("SELECT count(*) FROM cases WHERE id = :id"), {"id": case_id}
                )
                assert count == 1
                version = await connection.scalar(
                    text("SELECT version_num FROM alembic_version")
                )
                assert version == "0007_evaluation"
                await connection.execute(
                    text(
                        "INSERT INTO evaluation_experiments (id, experiment_key, name, "
                        "stage, spec, spec_sha256, dataset_id, dataset_version, "
                        "dataset_fingerprint, corpus_fingerprint, manifest, provider, "
                        "paid, status) VALUES (gen_random_uuid(), 'x', 'x', "
                        "'engineering-pilot', '{}', repeat('a', 64), 'd', '1.0.0', "
                        "repeat('b', 64), repeat('c', 64), '{}', 'mock', false, "
                        "'planned')"
                    )
                )
        finally:
            await engine.dispose()

    asyncio.run(check_and_seed())
    with pytest.raises(DBAPIError):
        command.downgrade(alembic_config, "0006_run_status_width")
