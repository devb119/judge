"""Queue a workflow run: the one path every caller uses.

The REST API and the evaluation scheduler both call ``queue_run``, so server
defaults, caps, case classification and provider permission checks, the
execution manifest and idempotency are identical for both.
"""

from uuid import UUID, uuid4

from judge_api.agents.registry import PROMPT_VERSION
from judge_api.orchestration.schemas import WorkflowConfig
from judge_api.persistence.store import NewRun, Store
from judge_api.runs.config import (
    CONFIG_VERSION,
    CaseFacts,
    ExecutionDenied,
    build_manifest,
    check_permissions,
    request_digest,
    resolve_config,
)
from judge_api.runs.schemas import RunDetail
from judge_api.settings import Settings


async def queue_run(
    store: Store,
    settings: Settings,
    *,
    case_id: UUID,
    revision_id: UUID | None,
    config: WorkflowConfig,
    idempotency_key: str | None,
    token_verified: bool,
    rerun_of: UUID | None = None,
) -> tuple[RunDetail, bool]:
    case = await store.get_case(case_id)
    revision_id = revision_id or case.current_revision_id
    if revision_id is None:
        raise ExecutionDenied(409, "The case has no revision to run.")
    revision = await store.get_revision(case_id, revision_id)
    config = resolve_config(config, settings)
    facts = CaseFacts(case.classification, case.research_use, case.status)
    check_permissions(
        config,
        facts,
        revision.dossier,
        settings,
        token_verified=token_verified,
    )
    manifest = build_manifest(
        config=config,
        case_id=case_id,
        revision_id=revision.id,
        revision_number=revision.number,
        fingerprint=revision.dossier_fingerprint,
        schema_version=revision.schema_version,
        case=facts,
        settings=settings,
        corpus_versions=await store.corpus_versions(),
    )
    return await store.create_run(
        NewRun(
            id=uuid4(),
            case_id=case_id,
            revision_id=revision.id,
            rerun_of=rerun_of,
            config=config,
            config_version=CONFIG_VERSION,
            prompt_version=PROMPT_VERSION,
            manifest=manifest,
            request_digest=request_digest(revision.id, config),
            idempotency_key=idempotency_key,
            max_queued=settings.workflow_max_queued_runs,
            expected_classification=case.classification,
            expected_research_use=case.research_use,
        )
    )
