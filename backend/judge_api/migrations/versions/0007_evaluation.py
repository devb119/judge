# ruff: noqa: E501
"""Evaluation experiments, observations, exclusions, score sets and annotations

Revision ID: 0007_evaluation
Revises: 0006_run_status_width

The DDL is a frozen snapshot of judge_api.evaluation.models at this revision.
Experiments reference genuine workflow runs and never copy their outputs.
Triggers keep specifications, manifests, score sets, annotations and
exclusions immutable and forbid deleting any evaluation record, so no
observation can silently disappear from an analysis.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007_evaluation"
down_revision: str | Sequence[str] | None = "0006_run_status_width"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    """
CREATE TABLE evaluation_experiments (
	id UUID NOT NULL, 
	experiment_key VARCHAR(64) NOT NULL, 
	name VARCHAR(160) NOT NULL, 
	stage VARCHAR(24) NOT NULL, 
	spec JSONB NOT NULL, 
	spec_sha256 VARCHAR(64) NOT NULL, 
	dataset_id VARCHAR(64) NOT NULL, 
	dataset_version VARCHAR(24) NOT NULL, 
	dataset_fingerprint VARCHAR(64) NOT NULL, 
	corpus_fingerprint VARCHAR(64) NOT NULL, 
	manifest JSONB NOT NULL, 
	provider VARCHAR(16) NOT NULL, 
	paid BOOLEAN NOT NULL, 
	paid_confirmed_at TIMESTAMP WITH TIME ZONE, 
	status VARCHAR(24) NOT NULL, 
	status_note TEXT, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	started_at TIMESTAMP WITH TIME ZONE, 
	finished_at TIMESTAMP WITH TIME ZONE, 
	cancel_requested_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_experiment_status CHECK (status IN ('planned', 'running', 'cancel_requested', 'cancelled', 'completed', 'budget_exhausted', 'halted')), 
	CONSTRAINT ck_experiment_provider CHECK (provider IN ('mock', 'openai')), 
	CONSTRAINT ck_experiment_spec_sha CHECK (spec_sha256 ~ '^[a-f0-9]{64}$'), 
	CONSTRAINT ck_experiment_dataset_fp CHECK (dataset_fingerprint ~ '^[a-f0-9]{64}$'), 
	CONSTRAINT ck_experiment_corpus_fp CHECK (corpus_fingerprint ~ '^[a-f0-9]{64}$'), 
	CONSTRAINT ck_experiment_paid_provider CHECK (NOT paid OR provider <> 'mock'), 
	CONSTRAINT ck_experiment_paid_confirmation CHECK (paid_confirmed_at IS NULL OR paid), 
	CONSTRAINT uq_experiment_key UNIQUE (experiment_key)
)
""",
    """CREATE INDEX ix_evaluation_experiments_created ON evaluation_experiments (created_at, id)
""",
    """
CREATE TABLE evaluation_benchmark_cases (
	id UUID NOT NULL, 
	dataset_id VARCHAR(64) NOT NULL, 
	dataset_version VARCHAR(24) NOT NULL, 
	benchmark_case_id VARCHAR(64) NOT NULL, 
	case_fingerprint VARCHAR(64) NOT NULL, 
	case_id UUID NOT NULL, 
	revision_id UUID NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_benchmark_case_fp CHECK (case_fingerprint ~ '^[a-f0-9]{64}$'), 
	CONSTRAINT uq_benchmark_case_input UNIQUE (dataset_id, dataset_version, benchmark_case_id, case_fingerprint), 
	FOREIGN KEY(case_id) REFERENCES cases (id) ON DELETE RESTRICT, 
	FOREIGN KEY(revision_id) REFERENCES case_revisions (id) ON DELETE RESTRICT
)
""",
    """
CREATE TABLE evaluation_observations (
	id UUID NOT NULL, 
	experiment_id UUID NOT NULL, 
	observation_key VARCHAR(160) NOT NULL, 
	attempt INTEGER NOT NULL, 
	position INTEGER NOT NULL, 
	benchmark_case_id VARCHAR(64) NOT NULL, 
	family VARCHAR(64) NOT NULL, 
	case_fingerprint VARCHAR(64) NOT NULL, 
	condition VARCHAR(50) NOT NULL, 
	repetition INTEGER NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	config JSONB NOT NULL, 
	run_id UUID, 
	status VARCHAR(32) NOT NULL, 
	status_note TEXT, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	queued_at TIMESTAMP WITH TIME ZONE, 
	finished_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_observation_status CHECK (status IN ('planned', 'queued', 'running', 'completed', 'completed_with_limitations', 'partial', 'failed', 'cancelled', 'budget_exhausted', 'interrupted', 'not_run')), 
	CONSTRAINT ck_observation_case_fp CHECK (case_fingerprint ~ '^[a-f0-9]{64}$'), 
	CONSTRAINT ck_observation_attempt CHECK (attempt IN (1, 2)), 
	CONSTRAINT ck_observation_counts CHECK (repetition >= 1 AND position >= 1), 
	CONSTRAINT ck_observation_run CHECK ((status IN ('planned', 'not_run')) = (run_id IS NULL)), 
	CONSTRAINT uq_observation_attempt UNIQUE (experiment_id, observation_key, attempt), 
	CONSTRAINT uq_observation_run UNIQUE (run_id), 
	FOREIGN KEY(experiment_id) REFERENCES evaluation_experiments (id) ON DELETE RESTRICT, 
	FOREIGN KEY(run_id) REFERENCES workflow_runs (id) ON DELETE RESTRICT
)
""",
    """CREATE INDEX ix_evaluation_observations_order ON evaluation_observations (experiment_id, position)
""",
    """CREATE INDEX ix_evaluation_observations_status ON evaluation_observations (experiment_id, status)
""",
    """
CREATE TABLE evaluation_exclusions (
	id UUID NOT NULL, 
	observation_id UUID NOT NULL, 
	reason TEXT NOT NULL, 
	decided_by VARCHAR(80) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_exclusion_reason CHECK (length(reason) >= 10), 
	CONSTRAINT uq_exclusion_observation UNIQUE (observation_id), 
	FOREIGN KEY(observation_id) REFERENCES evaluation_observations (id) ON DELETE RESTRICT
)
""",
    """
CREATE TABLE evaluation_score_sets (
	id UUID NOT NULL, 
	experiment_id UUID NOT NULL, 
	metrics_version VARCHAR(32) NOT NULL, 
	label_fingerprint VARCHAR(64) NOT NULL, 
	rows JSONB NOT NULL, 
	content_sha256 VARCHAR(64) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_score_set_labels CHECK (label_fingerprint ~ '^[a-f0-9]{64}$'), 
	CONSTRAINT ck_score_set_sha CHECK (content_sha256 ~ '^[a-f0-9]{64}$'), 
	FOREIGN KEY(experiment_id) REFERENCES evaluation_experiments (id) ON DELETE RESTRICT
)
""",
    """CREATE INDEX ix_evaluation_score_sets_experiment ON evaluation_score_sets (experiment_id, created_at)
""",
    """
CREATE TABLE evaluation_annotations (
	id UUID NOT NULL, 
	experiment_id UUID NOT NULL, 
	batch_id VARCHAR(64) NOT NULL, 
	rubric_version VARCHAR(32) NOT NULL, 
	reviewer_id VARCHAR(40) NOT NULL, 
	synthetic BOOLEAN NOT NULL, 
	unit VARCHAR(10) NOT NULL, 
	item_key VARCHAR(200) NOT NULL, 
	observation_key VARCHAR(160), 
	scores JSONB NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_annotation_unit CHECK (unit IN ('report', 'claim', 'citation', 'issue')), 
	CONSTRAINT uq_annotation_item UNIQUE (experiment_id, batch_id, reviewer_id, item_key), 
	FOREIGN KEY(experiment_id) REFERENCES evaluation_experiments (id) ON DELETE RESTRICT
)
""",
    """CREATE INDEX ix_evaluation_annotations_experiment ON evaluation_annotations (experiment_id, reviewer_id)
""",
)

IMMUTABLE = (
    "evaluation_benchmark_cases",
    "evaluation_exclusions",
    "evaluation_score_sets",
    "evaluation_annotations",
)
UNDELETABLE = (
    "evaluation_experiments",
    "evaluation_benchmark_cases",
    "evaluation_observations",
    "evaluation_exclusions",
    "evaluation_score_sets",
    "evaluation_annotations",
)

FUNCTIONS = (
    """
    CREATE FUNCTION judge_reject_delete() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION '% rows cannot be deleted', TG_TABLE_NAME
            USING ERRCODE = 'restrict_violation';
    END $$
    """,
    """
    CREATE FUNCTION judge_check_experiment_update() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        IF NEW.experiment_key <> OLD.experiment_key OR NEW.spec <> OLD.spec
            OR NEW.spec_sha256 <> OLD.spec_sha256
            OR NEW.dataset_id <> OLD.dataset_id
            OR NEW.dataset_version <> OLD.dataset_version
            OR NEW.dataset_fingerprint <> OLD.dataset_fingerprint
            OR NEW.corpus_fingerprint <> OLD.corpus_fingerprint
            OR NEW.manifest <> OLD.manifest OR NEW.provider <> OLD.provider
            OR NEW.paid <> OLD.paid OR NEW.created_at <> OLD.created_at THEN
            RAISE EXCEPTION 'experiment specifications and manifests are immutable'
                USING ERRCODE = 'restrict_violation';
        END IF;
        IF OLD.paid_confirmed_at IS NOT NULL
            AND NEW.paid_confirmed_at IS DISTINCT FROM OLD.paid_confirmed_at THEN
            RAISE EXCEPTION 'paid confirmation is immutable'
                USING ERRCODE = 'restrict_violation';
        END IF;
        RETURN NEW;
    END $$
    """,
    """
    CREATE FUNCTION judge_check_observation_update() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        IF NEW.experiment_id <> OLD.experiment_id
            OR NEW.observation_key <> OLD.observation_key
            OR NEW.attempt <> OLD.attempt OR NEW.position <> OLD.position
            OR NEW.benchmark_case_id <> OLD.benchmark_case_id
            OR NEW.family <> OLD.family
            OR NEW.case_fingerprint <> OLD.case_fingerprint
            OR NEW.condition <> OLD.condition OR NEW.repetition <> OLD.repetition
            OR NEW.idempotency_key <> OLD.idempotency_key
            OR NEW.config <> OLD.config OR NEW.created_at <> OLD.created_at THEN
            RAISE EXCEPTION 'observation identity is immutable'
                USING ERRCODE = 'restrict_violation';
        END IF;
        IF OLD.run_id IS NOT NULL AND NEW.run_id IS DISTINCT FROM OLD.run_id THEN
            RAISE EXCEPTION 'an observation keeps its workflow run'
                USING ERRCODE = 'restrict_violation';
        END IF;
        RETURN NEW;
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
    for table in UNDELETABLE:
        op.execute(
            f"CREATE TRIGGER trg_{table}_undeletable BEFORE DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION judge_reject_delete()"
        )
    op.execute(
        "CREATE TRIGGER trg_evaluation_experiments_update BEFORE UPDATE ON "
        "evaluation_experiments FOR EACH ROW EXECUTE FUNCTION "
        "judge_check_experiment_update()"
    )
    op.execute(
        "CREATE TRIGGER trg_evaluation_observations_update BEFORE UPDATE ON "
        "evaluation_observations FOR EACH ROW EXECUTE FUNCTION "
        "judge_check_observation_update()"
    )


def downgrade() -> None:
    # Downgrading discards evaluation records; it refuses while any exist.
    for table in reversed(UNDELETABLE):
        op.execute(
            f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM {table}) THEN RAISE EXCEPTION "
            f"'{table} holds research records; refusing to downgrade'; END IF; END $$"
        )
    for table in (
        "evaluation_annotations",
        "evaluation_score_sets",
        "evaluation_exclusions",
        "evaluation_observations",
        "evaluation_benchmark_cases",
        "evaluation_experiments",
    ):
        op.execute(f"DROP TABLE {table}")
    for function in (
        "judge_check_observation_update",
        "judge_check_experiment_update",
        "judge_reject_delete",
    ):
        op.execute(f"DROP FUNCTION {function}()")
