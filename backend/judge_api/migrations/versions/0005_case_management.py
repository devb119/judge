# ruff: noqa: E501
"""Persistent cases, immutable revisions and durable workflow runs

Revision ID: 0005_case_management
Revises: 0004_chunk_provenance

The DDL is a frozen snapshot of judge_api.persistence.models at this revision.
Triggers keep historical records immutable, keep workflow lifecycle
transitions legal and keep revisions consistent with their case.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005_case_management"
down_revision: str | Sequence[str] | None = "0004_chunk_provenance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    """
CREATE TABLE cases (
    id UUID NOT NULL,
    title VARCHAR(200) NOT NULL,
    description TEXT DEFAULT '' NOT NULL,
    jurisdiction VARCHAR(64) NOT NULL,
    classification VARCHAR(20) NOT NULL,
    research_use VARCHAR(24) NOT NULL,
    status VARCHAR(12) DEFAULT 'active' NOT NULL,
    current_revision_id UUID,
    revision_count INTEGER DEFAULT '0' NOT NULL,
    version INTEGER DEFAULT '1' NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    archived_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (id),
    CONSTRAINT ck_case_classification CHECK (classification IN ('fictional', 'offline-benchmark', 'real')),
    CONSTRAINT ck_case_research_use CHECK (research_use IN ('restricted', 'local-research', 'public-research', 'authorised-benchmark')),
    CONSTRAINT ck_case_research_use_classification CHECK ((classification = 'real' AND research_use = 'restricted') OR (classification = 'fictional' AND research_use IN ('local-research', 'public-research')) OR (classification = 'offline-benchmark' AND research_use IN ('restricted', 'authorised-benchmark'))),
    CONSTRAINT ck_case_status CHECK (status IN ('active', 'archived')),
    CONSTRAINT ck_case_archived_at CHECK ((status = 'archived') = (archived_at IS NOT NULL)),
    CONSTRAINT ck_case_revision_count CHECK (revision_count >= 0),
    CONSTRAINT ck_case_version CHECK (version > 0),
    CONSTRAINT ck_case_title CHECK (char_length(title) BETWEEN 1 AND 200)
)
    """,
    """
CREATE INDEX ix_cases_classification_created ON cases (classification, created_at, id)
    """,
    """
CREATE INDEX ix_cases_created ON cases (created_at, id)
    """,
    """
CREATE INDEX ix_cases_status_created ON cases (status, created_at, id)
    """,
    """
CREATE TABLE case_revisions (
    id UUID NOT NULL,
    case_id UUID NOT NULL,
    number INTEGER NOT NULL,
    parent_revision_id UUID,
    schema_version VARCHAR(16) NOT NULL,
    dossier JSONB NOT NULL,
    dossier_fingerprint VARCHAR(64) NOT NULL,
    revision_digest VARCHAR(64) NOT NULL,
    dossier_case_ref TEXT NOT NULL,
    kind VARCHAR(20) NOT NULL,
    public_research BOOLEAN NOT NULL,
    benchmark_authorised BOOLEAN NOT NULL,
    as_of_date DATE,
    evidence_count INTEGER NOT NULL,
    charge_count INTEGER NOT NULL,
    dispute_count INTEGER NOT NULL,
    question_count INTEGER NOT NULL,
    evidence_metadata JSONB DEFAULT '{}' NOT NULL,
    changes JSONB DEFAULT '{}' NOT NULL,
    summary TEXT DEFAULT '' NOT NULL,
    source VARCHAR(16) NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_case_revision_number UNIQUE (case_id, number),
    CONSTRAINT uq_case_revision_identity UNIQUE (case_id, id),
    CONSTRAINT fk_case_revision_parent FOREIGN KEY(case_id, parent_revision_id) REFERENCES case_revisions (case_id, id),
    CONSTRAINT ck_case_revision_number CHECK (number > 0),
    CONSTRAINT ck_case_revision_fingerprint CHECK (dossier_fingerprint ~ '^[a-f0-9]{64}$'),
    CONSTRAINT ck_case_revision_digest CHECK (revision_digest ~ '^[a-f0-9]{64}$'),
    CONSTRAINT ck_case_revision_kind CHECK (kind IN ('fictional', 'offline-benchmark', 'real')),
    CONSTRAINT ck_case_revision_source CHECK (source IN ('import', 'api', 'evidence-edit')),
    CONSTRAINT ck_case_revision_parent CHECK ((number = 1) = (parent_revision_id IS NULL)),
    CONSTRAINT ck_case_revision_counts CHECK (evidence_count >= 0 AND charge_count >= 0 AND dispute_count >= 0 AND question_count >= 0),
    FOREIGN KEY(case_id) REFERENCES cases (id) ON DELETE CASCADE
)
    """,
    """
CREATE INDEX ix_case_revisions_fingerprint ON case_revisions (dossier_fingerprint)
    """,
    """
CREATE TABLE revision_evidence (
    revision_id UUID NOT NULL,
    evidence_id VARCHAR(43) NOT NULL,
    case_id UUID NOT NULL,
    position INTEGER NOT NULL,
    kind VARCHAR(20) NOT NULL,
    label TEXT NOT NULL,
    source TEXT NOT NULL,
    excerpt TEXT NOT NULL,
    content_sha256 VARCHAR(64) NOT NULL,
    source_date DATE,
    provenance JSONB DEFAULT '{}' NOT NULL,
    origin VARCHAR(12) DEFAULT 'supplied' NOT NULL,
    first_revision_number INTEGER NOT NULL,
    content_revision_number INTEGER NOT NULL,
    change VARCHAR(10) NOT NULL,
    PRIMARY KEY (revision_id, evidence_id),
    CONSTRAINT fk_revision_evidence_revision FOREIGN KEY(case_id, revision_id) REFERENCES case_revisions (case_id, id) ON DELETE CASCADE,
    CONSTRAINT uq_revision_evidence_position UNIQUE (revision_id, position),
    CONSTRAINT ck_revision_evidence_kind CHECK (kind IN ('document', 'testimony', 'allegation', 'physical_record')),
    CONSTRAINT ck_revision_evidence_origin CHECK (origin = 'supplied'),
    CONSTRAINT ck_revision_evidence_change CHECK (change IN ('added', 'modified', 'unchanged')),
    CONSTRAINT ck_revision_evidence_hash CHECK (content_sha256 ~ '^[a-f0-9]{64}$'),
    CONSTRAINT ck_revision_evidence_numbers CHECK (position >= 0 AND first_revision_number > 0 AND content_revision_number >= first_revision_number)
)
    """,
    """
CREATE INDEX ix_revision_evidence_identity ON revision_evidence (case_id, evidence_id)
    """,
    """
CREATE TABLE workflow_runs (
    id UUID NOT NULL,
    case_id UUID NOT NULL,
    revision_id UUID NOT NULL,
    rerun_of UUID,
    dossier_fingerprint VARCHAR(64) NOT NULL,
    profile VARCHAR(16) NOT NULL,
    mode VARCHAR(12) NOT NULL,
    provider VARCHAR(16) NOT NULL,
    model VARCHAR(120),
    retrieval_mode VARCHAR(10) NOT NULL,
    config JSONB NOT NULL,
    config_version VARCHAR(24) NOT NULL,
    prompt_version VARCHAR(20) NOT NULL,
    manifest JSONB NOT NULL,
    outcome JSONB DEFAULT '{}' NOT NULL,
    status VARCHAR(24) NOT NULL,
    stage VARCHAR(32) NOT NULL,
    termination_reason VARCHAR(40),
    error_code VARCHAR(40),
    error_message TEXT,
    idempotency_key VARCHAR(128),
    request_digest VARCHAR(64) NOT NULL,
    worker_id VARCHAR(120),
    claims INTEGER DEFAULT '0' NOT NULL,
    lease_expires_at TIMESTAMP WITH TIME ZONE,
    heartbeat_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    started_at TIMESTAMP WITH TIME ZONE,
    finished_at TIMESTAMP WITH TIME ZONE,
    cancel_requested_at TIMESTAMP WITH TIME ZONE,
    cancel_acknowledged_at TIMESTAMP WITH TIME ZONE,
    last_sequence INTEGER DEFAULT '0' NOT NULL,
    agent_executions INTEGER DEFAULT '0' NOT NULL,
    tool_calls INTEGER DEFAULT '0' NOT NULL,
    input_tokens BIGINT,
    output_tokens BIGINT,
    estimated_input_tokens BIGINT DEFAULT '0' NOT NULL,
    estimated_output_tokens BIGINT DEFAULT '0' NOT NULL,
    estimated_cost_usd NUMERIC(12, 6),
    cost_basis VARCHAR(32),
    usage JSONB DEFAULT '{}' NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT fk_workflow_run_revision FOREIGN KEY(case_id, revision_id) REFERENCES case_revisions (case_id, id),
    CONSTRAINT ck_workflow_run_status CHECK (status IN ('queued', 'running', 'cancellation_requested', 'completed', 'completed_with_limitations', 'partial', 'failed', 'cancelled', 'budget_exhausted', 'interrupted')),
    CONSTRAINT ck_workflow_run_profile CHECK (profile IN ('single-agent', 'independent', 'judge-centric')),
    CONSTRAINT ck_workflow_run_mode CHECK (mode IN ('assistance', 'research')),
    CONSTRAINT ck_workflow_run_provider CHECK (provider IN ('mock', 'openai')),
    CONSTRAINT ck_workflow_run_fingerprint CHECK (dossier_fingerprint ~ '^[a-f0-9]{64}$'),
    CONSTRAINT ck_workflow_run_digest CHECK (request_digest ~ '^[a-f0-9]{64}$'),
    CONSTRAINT ck_workflow_run_claims CHECK (claims IN (0, 1)),
    CONSTRAINT ck_workflow_run_queued CHECK ((status = 'queued') = (started_at IS NULL AND claims = 0) OR status = 'cancelled'),
    CONSTRAINT ck_workflow_run_owner CHECK (status NOT IN ('running', 'cancellation_requested') OR (worker_id IS NOT NULL AND lease_expires_at IS NOT NULL)),
    CONSTRAINT ck_workflow_run_finished CHECK ((status IN ('completed', 'completed_with_limitations', 'partial', 'failed', 'cancelled', 'budget_exhausted', 'interrupted')) = (finished_at IS NOT NULL)),
    CONSTRAINT ck_workflow_run_sequence CHECK (last_sequence >= 0),
    CONSTRAINT ck_workflow_run_counts CHECK (agent_executions >= 0 AND tool_calls >= 0),
    FOREIGN KEY(case_id) REFERENCES cases (id) ON DELETE CASCADE,
    FOREIGN KEY(rerun_of) REFERENCES workflow_runs (id) ON DELETE SET NULL
)
    """,
    """
CREATE INDEX ix_workflow_runs_active_digest ON workflow_runs (case_id, request_digest)
    """,
    """
CREATE INDEX ix_workflow_runs_case_created ON workflow_runs (case_id, created_at, id)
    """,
    """
CREATE INDEX ix_workflow_runs_created ON workflow_runs (created_at, id)
    """,
    """
CREATE INDEX ix_workflow_runs_leases ON workflow_runs (lease_expires_at) WHERE status IN ('running', 'cancellation_requested')
    """,
    """
CREATE INDEX ix_workflow_runs_queue ON workflow_runs (created_at, id) WHERE status = 'queued'
    """,
    """
CREATE INDEX ix_workflow_runs_status_created ON workflow_runs (status, created_at, id)
    """,
    """
CREATE UNIQUE INDEX uq_workflow_run_idempotency ON workflow_runs (case_id, idempotency_key) WHERE idempotency_key IS NOT NULL
    """,
    """
CREATE TABLE agent_executions (
    id UUID NOT NULL,
    run_id UUID NOT NULL,
    ordinal INTEGER NOT NULL,
    role VARCHAR(20) NOT NULL,
    stage VARCHAR(32) NOT NULL,
    task VARCHAR(24) NOT NULL,
    round INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    status VARCHAR(12) NOT NULL,
    critical BOOLEAN NOT NULL,
    provider VARCHAR(40),
    model VARCHAR(120),
    prompt_version VARCHAR(20),
    submission_id UUID,
    question_id VARCHAR(8),
    error_code VARCHAR(40),
    usage_basis VARCHAR(12) NOT NULL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    duration_ms INTEGER NOT NULL,
    record JSONB NOT NULL,
    started_at TIMESTAMP WITH TIME ZONE,
    finished_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (id),
    CONSTRAINT uq_agent_execution_ordinal UNIQUE (run_id, ordinal),
    CONSTRAINT ck_agent_execution_status CHECK (status IN ('completed', 'failed', 'skipped', 'cancelled')),
    CONSTRAINT ck_agent_execution_numbers CHECK (ordinal >= 0 AND round >= 0 AND attempt > 0),
    FOREIGN KEY(run_id) REFERENCES workflow_runs (id) ON DELETE CASCADE
)
    """,
    """
CREATE INDEX ix_agent_executions_run_role ON agent_executions (run_id, role)
    """,
    """
CREATE TABLE submissions (
    id UUID NOT NULL,
    run_id UUID NOT NULL,
    execution_id UUID NOT NULL,
    ordinal INTEGER NOT NULL,
    role VARCHAR(20) NOT NULL,
    kind VARCHAR(24) NOT NULL,
    stage VARCHAR(40) NOT NULL,
    round INTEGER NOT NULL,
    disposition VARCHAR(12) NOT NULL,
    question_id VARCHAR(8),
    contract_version VARCHAR(8) NOT NULL,
    digest VARCHAR(64) NOT NULL,
    dossier_fingerprint VARCHAR(64) NOT NULL,
    claim_ids JSONB NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_submission_digest CHECK (digest ~ '^[a-f0-9]{64}$'),
    CONSTRAINT ck_submission_fingerprint CHECK (dossier_fingerprint ~ '^[a-f0-9]{64}$'),
    FOREIGN KEY(run_id) REFERENCES workflow_runs (id) ON DELETE CASCADE,
    UNIQUE (execution_id),
    FOREIGN KEY(execution_id) REFERENCES agent_executions (id) ON DELETE CASCADE
)
    """,
    """
CREATE INDEX ix_submissions_run_role_kind ON submissions (run_id, role, kind)
    """,
    """
CREATE TABLE workflow_events (
    run_id UUID NOT NULL,
    sequence INTEGER NOT NULL,
    event_id UUID NOT NULL,
    type VARCHAR(48) NOT NULL,
    stage VARCHAR(32) NOT NULL,
    role VARCHAR(20),
    round INTEGER,
    timestamp TIMESTAMP WITH TIME ZONE NOT NULL,
    record_ids JSONB NOT NULL,
    data JSONB NOT NULL,
    PRIMARY KEY (run_id, sequence),
    CONSTRAINT ck_workflow_event_sequence CHECK (sequence > 0),
    FOREIGN KEY(run_id) REFERENCES workflow_runs (id) ON DELETE CASCADE,
    UNIQUE (event_id)
)
    """,
    """
CREATE TABLE workflow_reports (
    run_id UUID NOT NULL,
    case_id UUID NOT NULL,
    revision_id UUID NOT NULL,
    dossier_fingerprint VARCHAR(64) NOT NULL,
    report_version VARCHAR(8) NOT NULL,
    report JSONB NOT NULL,
    markdown TEXT NOT NULL,
    report_sha256 VARCHAR(64) NOT NULL,
    markdown_sha256 VARCHAR(64) NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    PRIMARY KEY (run_id),
    CONSTRAINT fk_workflow_report_revision FOREIGN KEY(case_id, revision_id) REFERENCES case_revisions (case_id, id),
    CONSTRAINT ck_workflow_report_fingerprint CHECK (dossier_fingerprint ~ '^[a-f0-9]{64}$'),
    CONSTRAINT ck_workflow_report_hash CHECK (report_sha256 ~ '^[a-f0-9]{64}$'),
    CONSTRAINT ck_workflow_report_markdown_hash CHECK (markdown_sha256 ~ '^[a-f0-9]{64}$'),
    FOREIGN KEY(run_id) REFERENCES workflow_runs (id) ON DELETE CASCADE
)
    """,
    """
CREATE TABLE workflow_run_authorities (
    run_id UUID NOT NULL,
    authority_id VARCHAR(34) NOT NULL,
    version_id UUID NOT NULL,
    provision_path VARCHAR(750) NOT NULL,
    status VARCHAR(16) NOT NULL,
    cited_by JSONB NOT NULL,
    PRIMARY KEY (run_id, authority_id),
    FOREIGN KEY(run_id) REFERENCES workflow_runs (id) ON DELETE CASCADE,
    FOREIGN KEY(version_id) REFERENCES legal_document_versions (id) ON DELETE RESTRICT
)
    """,
    """
CREATE INDEX ix_workflow_run_authorities_version ON workflow_run_authorities (version_id)
    """,
    """
ALTER TABLE cases ADD CONSTRAINT fk_case_current_revision FOREIGN KEY(id, current_revision_id) REFERENCES case_revisions (case_id, id) DEFERRABLE INITIALLY DEFERRED
    """,
)

IMMUTABLE = (
    "case_revisions",
    "revision_evidence",
    "agent_executions",
    "submissions",
    "workflow_events",
    "workflow_reports",
    "workflow_run_authorities",
)

FUNCTIONS = (
    """
    CREATE FUNCTION judge_reject_update() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION '% rows are immutable', TG_TABLE_NAME
            USING ERRCODE = 'restrict_violation';
    END $$
    """,
    """
    CREATE FUNCTION judge_check_case_update() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        IF NEW.classification <> OLD.classification AND OLD.revision_count > 0 THEN
            RAISE EXCEPTION 'case classification is fixed once revisions exist'
                USING ERRCODE = 'restrict_violation';
        END IF;
        IF NEW.revision_count < OLD.revision_count THEN
            RAISE EXCEPTION 'revision numbers never decrease'
                USING ERRCODE = 'restrict_violation';
        END IF;
        RETURN NEW;
    END $$
    """,
    """
    CREATE FUNCTION judge_check_revision_insert() RETURNS trigger
    LANGUAGE plpgsql AS $$
    DECLARE
        case_kind text;
    BEGIN
        SELECT classification INTO case_kind FROM cases WHERE id = NEW.case_id;
        IF case_kind IS DISTINCT FROM NEW.kind THEN
            RAISE EXCEPTION 'revision dossier kind must match the case classification'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END $$
    """,
    """
    CREATE FUNCTION judge_check_run_update() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        IF NEW.case_id <> OLD.case_id OR NEW.revision_id <> OLD.revision_id
            OR NEW.dossier_fingerprint <> OLD.dossier_fingerprint
            OR NEW.config <> OLD.config OR NEW.manifest <> OLD.manifest
            OR NEW.request_digest <> OLD.request_digest
            OR NEW.created_at <> OLD.created_at THEN
            RAISE EXCEPTION 'workflow run configuration is immutable'
                USING ERRCODE = 'restrict_violation';
        END IF;
        IF NEW.last_sequence < OLD.last_sequence THEN
            RAISE EXCEPTION 'workflow event sequences never decrease'
                USING ERRCODE = 'restrict_violation';
        END IF;
        IF NEW.status = OLD.status THEN
            RETURN NEW;
        END IF;
        IF (OLD.status = 'queued' AND NEW.status IN ('running', 'cancelled'))
            OR (OLD.status = 'running' AND NEW.status IN (
                'cancellation_requested', 'completed', 'completed_with_limitations',
                'partial', 'failed', 'cancelled', 'budget_exhausted', 'interrupted'))
            OR (OLD.status = 'cancellation_requested' AND NEW.status IN (
                'completed', 'completed_with_limitations', 'partial', 'failed',
                'cancelled', 'budget_exhausted', 'interrupted')) THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'invalid workflow run transition from % to %',
            OLD.status, NEW.status USING ERRCODE = 'check_violation';
    END $$
    """,
)


def upgrade() -> None:
    for statement in TABLES:
        op.execute(statement)
    for statement in FUNCTIONS:
        op.execute(statement)
    for table in IMMUTABLE:
        op.execute(
            f"CREATE TRIGGER trg_{table}_immutable BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION judge_reject_update()"
        )
    op.execute(
        "CREATE TRIGGER trg_cases_update BEFORE UPDATE ON cases "
        "FOR EACH ROW EXECUTE FUNCTION judge_check_case_update()"
    )
    op.execute(
        "CREATE TRIGGER trg_case_revisions_insert BEFORE INSERT ON case_revisions "
        "FOR EACH ROW EXECUTE FUNCTION judge_check_revision_insert()"
    )
    op.execute(
        "CREATE TRIGGER trg_workflow_runs_update BEFORE UPDATE ON workflow_runs "
        "FOR EACH ROW EXECUTE FUNCTION judge_check_run_update()"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE cases DROP CONSTRAINT fk_case_current_revision")
    for table in (
        "workflow_run_authorities",
        "workflow_reports",
        "workflow_events",
        "submissions",
        "agent_executions",
        "workflow_runs",
        "revision_evidence",
        "case_revisions",
        "cases",
    ):
        op.execute(f"DROP TABLE {table}")
    for function in (
        "judge_check_run_update",
        "judge_check_revision_insert",
        "judge_check_case_update",
        "judge_reject_update",
    ):
        op.execute(f"DROP FUNCTION {function}()")
