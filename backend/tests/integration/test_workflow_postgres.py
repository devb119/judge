"""Courtroom workflow against a migrated PostgreSQL corpus (mock generation)."""

import asyncio
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy.ext.asyncio import async_sessionmaker

from judge_api.agents.schemas import Dossier
from judge_api.agents.tools import DatabaseCorpus
from judge_api.database import create_database_engine
from judge_api.legislation.fetcher import Original
from judge_api.legislation.service import ingest
from judge_api.legislation.sources import ActSource
from judge_api.orchestration.schemas import WorkflowConfig, WorkflowInput
from judge_api.orchestration.workflow import CourtroomWorkflow
from judge_api.rag.indexing import build_index

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "quills-example.xml"
SOURCE = ActSource(
    key="test-act",
    official_id="act-2000-999",
    title="JUDGE Test Act 2000",
    minimum_sections=2,
    required_section_schedules=("1",),
)


def dossier(act: str) -> Dossier:
    return Dossier.model_validate(
        {
            "case_id": "fictional-postgres-workflow",
            "kind": "fictional",
            "public_research": True,
            "charges": [
                {
                    "id": "C-1",
                    "allegation": "An invented allegation for integration testing.",
                    "act": act,
                    "section": "1",
                    "schedule": "1",
                }
            ],
            "evidence": [
                {
                    "id": "E-1",
                    "kind": "document",
                    "label": "Invented record",
                    "source": "Synthetic fixture",
                    "excerpt": "The invented record lists one entry.",
                },
                {
                    "id": "E-2",
                    "kind": "testimony",
                    "label": "Invented account",
                    "source": "Synthetic fixture",
                    "excerpt": "I did not see any entry being made.",
                },
            ],
            "disputed_claims": [
                {
                    "issue": "Whether the entry was made.",
                    "supporting": ["E-1"],
                    "contradicting": ["E-2"],
                }
            ],
        }
    )


def test_workflow_uses_versioned_corpus(migrated_database, tmp_path):
    settings = migrated_database.model_copy(update={"llm_provider": "mock"})

    async def scenario():
        engine = create_database_engine(settings)
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        async def retrieve():
            return Original(
                FIXTURE.read_bytes(),
                SOURCE.xml_url(),
                datetime.now(UTC),
                date(2025, 1, 1),
                "manual",
            )

        try:
            imported = await ingest(sessions, tmp_path, SOURCE, retrieve)
            assert imported["status"] == "published"
            await build_index(sessions, [], False)
            corpus = DatabaseCorpus(sessions, settings)
            results = {}
            for act in ("JUDGE Test Act 2000", "Absent Act 1999"):
                workflow = CourtroomWorkflow(
                    WorkflowInput(dossier=dossier(act), config=WorkflowConfig()),
                    settings,
                    corpus=corpus,
                )
                results[act] = await workflow.run()
            return imported["version_id"], results
        finally:
            await engine.dispose()

    version, results = asyncio.run(scenario())
    covered = results["JUDGE Test Act 2000"]
    assert covered.report.final_analysis.status == "verified-structure"
    assert covered.report.authorities
    assert all(str(a.version_id) == str(version) for a in covered.report.authorities)
    assert {e.role for e in covered.executions} >= {
        "evidence",
        "legal-research",
        "prosecution",
        "defence",
        "judge",
        "verification",
    }
    absent = results["Absent Act 1999"]
    assert absent.report.final_analysis.status == "verified-structure"
    assert absent.report.authorities == []
    codes = {code for e in absent.executions for code in e.coverage_codes}
    assert codes & {"legislation_unavailable", "reference_unavailable"}
