# Case management and durable workflow runs

Phase 7 persists cases, immutable case revisions, supplied evidence and workflow runs in the existing PostgreSQL database. It runs the unchanged Phase 6 orchestrator in a bounded background worker. This guide covers the data model, revision semantics, the run lifecycle, worker ownership and recovery, cancellation, reports, reproducibility and access limits. The [API reference](API.md) documents the REST and SSE contracts.

JUDGE is a research prototype. Persisting a `real` case does not approve JUDGE for real-world judicial decision-making. Real cases are limited to local, single-agent assistance that never recommends an outcome.

## Schema

Migration `0005_case_management` adds nine tables next to the legislation and retrieval tables. It does not copy the legislation corpus. Cited authorities are linked to the existing versioned `legal_document_versions` rows.

| Table | Purpose | Key integrity rules |
| --- | --- | --- |
| `cases` | Case metadata and lifecycle | Check constraints on classification, research use, status and `archived_at`. A composite foreign key keeps `current_revision_id` within the same case. `version` provides optimistic concurrency. |
| `case_revisions` | Immutable, complete dossier snapshots | `UNIQUE (case_id, number)`. Parent links stay within the case. The server computes `dossier_fingerprint`. The dossier kind must match the case classification (trigger). |
| `revision_evidence` | Supplied evidence per revision | Primary key `(revision_id, evidence_id)`. Stores the original text, a content SHA-256, provenance, source date, change status, and the revisions where the identity first appeared and its content last changed. `origin` is always `supplied`. |
| `workflow_runs` | Durable run records | References exactly one revision of its case. Stores an immutable configuration snapshot and manifest, plus lifecycle, ownership lease, usage, cost and outcome. The idempotency key is unique per case. Triggers enforce legal status transitions. |
| `agent_executions` | One row per agent execution, including failed, skipped and cancelled ones | `UNIQUE (run_id, ordinal)`. The full observable `AgentExecution` is stored in JSONB, with role, stage, round, status, provider, model and tokens as columns. |
| `submissions` | Versioned Contract 2.0 handoffs | Linked one-to-one to the execution that produced them. The complete submission is in JSONB; claim IDs, digest and fingerprint are columns. Amendments are new rows. |
| `workflow_events` | Typed workflow events | Primary key `(run_id, sequence)` and a unique `event_id`. Writes are idempotent (`ON CONFLICT DO NOTHING`). |
| `workflow_reports` | The exact final report per run | One per run. Stores the structured JSON, the deterministic Markdown, both SHA-256 hashes, and the revision and fingerprint. |
| `workflow_run_authorities` | Cited legal authorities | Foreign key to `legal_document_versions` with `ON DELETE RESTRICT`, so a corpus version cited by a run cannot be deleted. |

All identifiers are UUIDs and all timestamps are `timestamptz`. Deeply nested agent outputs stay in JSONB. Fields used for filtering, lifecycle, integrity and relationships are columns with indexes chosen for the list endpoints: status, classification, creation time, case, the queue and active leases.

**Immutability.** A `BEFORE UPDATE` trigger rejects any update to revisions, revision evidence, agent executions, submissions, events, reports and run authorities. Run configuration, manifest, revision, fingerprint and request digest cannot change after creation. Event sequences and revision counts never decrease. A case's classification is fixed once it has revisions.

**Deletion.** Archiving is the normal way to retire a case. Deletion is disabled unless `JUDGE_CASES_ALLOW_DELETION=true`. Even then, only archived fictional development cases without active runs are eligible. A case with runs is deleted only when the caller confirms with `delete_runs=true`, which deletes those research results with it. Results are never deleted silently.

## Cases

A case has a title, description, jurisdiction (Queensland), classification, research use, status and current revision.

| Classification | Allowed research use | Meaning |
| --- | --- | --- |
| `fictional` (default) | `local-research` (default), `public-research` | Development and research material. Only `public-research` cases can use remote generation or embeddings, and only with server enablement, consent and the execution token. |
| `offline-benchmark` | `restricted` (default), `authorised-benchmark` | Benchmark material. Research mode also requires `JUDGE_WORKFLOW_ALLOW_BENCHMARK_RESEARCH=true`. |
| `real` | `restricted` only | Local, single-agent assistance only: no research mode, no adversarial profiles, no remote providers. |

The database enforces these combinations, and each revision's dossier must be consistent with them. A `public_research` dossier needs `public-research` use. A `benchmark_authorised` dossier needs `authorised-benchmark` use.

## Immutable revisions

Each revision stores the complete validated `Dossier` (the Phase 5 contract), the server-computed fingerprint, the schema version (`dossier-1.0`), counts of charges, evidence, disputes and questions, the point-in-time date and research flags, per-evidence metadata, comparison metadata against its parent, a summary and its source (`import`, `api` or `evidence-edit`).

- **Server-side fingerprints.** The fingerprint is the SHA-256 of the canonical dossier JSON, the same function Phase 6 uses. Requests that include a fingerprint are rejected because the contracts forbid extra fields.
- **No mutation.** Every material change creates a new revision. Earlier revisions, their evidence rows and every run that references them stay unchanged.
- **Concurrency.** Creating a revision locks the case row (`SELECT … FOR UPDATE`). The request names the revision it was based on (`base_revision_id`). If that is no longer current, the request fails with `409 stale_revision` and the current ID. `UNIQUE (case_id, number)` is a second safeguard.
- **Deterministic duplicates.** If the dossier and evidence metadata are identical to the current revision, the request returns that revision with `200` and `created: false`. This holds even when the base is stale, so retrying a request whose response was lost is safe. Different content from a stale base is a conflict.
- **Comparison metadata.** `changes` lists evidence added, modified, removed and unchanged, plus changed fields (`charges`, `disputed_claims`, `legal_questions`, `as_of_date`, `case_id`, research flags, evidence order).

## Evidence

Evidence uses the existing dossier evidence types: `document`, `testimony`, `allegation` and `physical_record`. An item's stable identity is its dossier ID (`E-…`) within the case. For each revision, JUDGE stores the label, source description, original supplied text, a content hash over kind, label, source and text, an optional source date and caller provenance (up to 20 short key–value pairs).

- `first_revision_number` records where the identity first appeared. `content_revision_number` records where its content last changed. `change` is `added`, `modified` or `unchanged`.
- Provenance and source dates carry forward to later revisions unless the caller replaces them.
- Supplied evidence is distinct from generated interpretations, which exist only in agent submissions.
- The evidence endpoints add, replace or remove one item by creating a new revision. An item that a disputed claim references cannot be removed until a full revision updates the dispute.

File ingestion is limited to validated JSON dossiers. Phase 7 does not accept file uploads, so there is no upload storage, PDF, OCR or multimodal processing. Request bodies are capped at 1 MiB by default. The `Dossier` contract caps the content at 18 evidence items of up to 1,600 characters each, 6 charges, 12 disputes and 6 questions.

## Workflow run lifecycle

```text
queued ──► running ──► completed | completed_with_limitations | partial
  │           │                  | failed | cancelled | budget_exhausted
  │           │                  | interrupted
  │           └──► cancellation_requested ──► (any terminal status)
  └──► cancelled
```

Terminal runs never return to a running state. Application code enforces the transitions (`runs/lifecycle.py`), and so does the `judge_check_run_update` trigger. A rerun is always a new run with its own ID, configuration snapshot and manifest; `rerun_of` points to the original. Phase 6 statuses map directly. A run stopped by shutdown or by a lost worker is `interrupted`.

Each run records its case, revision and fingerprint; profile, mode, provider and model; retrieval mode; the resolved configuration and its version (`workflow-config-1`); the prompt version; and the manifest. While it executes and when it finishes, the run also records status, stage, timestamps, termination reason, error code and message, agent executions, tool calls, reported and estimated tokens, cost and cost basis, the full budget state, and an `outcome` that holds the observed providers, models and authorities. Configuration snapshots contain no credentials.

## Background execution

`POST /cases/{id}/runs` validates the revision and configuration, checks permissions, stores a `queued` run with its `workflow.queued` event, wakes the worker and returns `202` with the run ID. The worker (`runs/manager.py`) runs in the FastAPI lifespan with native asyncio. It needs no Redis, Celery or other services.

1. **Claim.** `SELECT … WHERE status = 'queued' ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1`, then set `running`, `worker_id`, `claims = 1` and a lease. A check constraint keeps `claims` at 0 or 1, so no run is claimed twice.
2. **Execute.** The worker builds the Phase 6 `CourtroomWorkflow` from the stored revision and configuration. The event bus continues from the persisted sequence, and the database legislation corpus is used.
3. **Persist.** About every 250 ms, and whenever events arrive, new events, agent executions, submissions, stage and usage are written in one transaction. The transaction also renews the lease and reads the run status. Writes are accepted only while the row still names this worker and is `running` or `cancellation_requested`.
4. **Finish.** The remaining records, the terminal status, the outcome, the report with its Markdown, and the cited authorities that exist in the corpus are written in one transaction, together with the terminal event.

At most `JUDGE_WORKFLOW_MAX_CONCURRENT_RUNS` runs execute per process (default 1). Each run is bounded by its own budgets, and `JUDGE_WORKFLOW_MAX_QUEUED_RUNS` (default 20) caps the queue. An advisory lock serialises admission.

**Ownership.** Ownership is a lease (`JUDGE_WORKFLOW_LEASE_SECONDS`, default 30). If a write finds that the worker no longer owns the run, or if the database stays unreachable for longer than the lease, the worker cancels its workflow and stops writing. Claiming, leases and recovery are designed so that several API processes can share one database. That multi-instance operation has not been tested; until it is, use one worker process.

## Recovery and shutdown

- **Restart.** Queued runs stay in PostgreSQL and are claimed after restart. Every `JUDGE_WORKFLOW_RECOVERY_SECONDS` (default 15), the worker marks runs whose lease has expired as `interrupted` (termination `worker_lost`) and appends a `workflow.interrupted` event with `"repeated": false`. Partial events, executions and submissions remain available. Interrupted runs are never executed again automatically, so recovery never repeats paid provider calls. A user can start a rerun. Completed runs are never re-executed.
- **Shutdown.** The worker stops claiming and gives active runs `JUDGE_WORKFLOW_SHUTDOWN_GRACE_SECONDS` (default 5) to finish. It then cancels the remaining runs cooperatively and persists them as `interrupted` (termination `application_shutdown`). The orchestrator's `workflow.cancelled` event is followed by `workflow.interrupted`, and the partial report is stored. Runs that do not stop in time are recovered after their lease expires. The database pool closes last.
- **No mid-agent checkpoints.** An interrupted agent is not resumed.

## Cancellation

- **Queued runs.** Cancelled immediately, with `workflow.cancelled` and `"before_start": true`.
- **Running runs.** Move to `cancellation_requested`. The worker emits `workflow.cancellation_requested` and calls the orchestrator's `cancel()`, which cancels active agent tasks and skips queued ones. `cancel_acknowledged_at` is recorded, and the run ends as `cancelled` with its partial records, usage and partial report. In the same process this is immediate. Another worker sees the request at its next lease renewal (lease/3, 10 seconds by default).
- **Repeated requests** are idempotent: `already_requested`, or `terminal` once the run has finished.
- **Completion races.** If a run finishes before it acknowledges cancellation, it keeps its completed status and records `outcome.cancellation = "completed_before_acknowledgement"`.
- **Usage already incurred.** Cancelling a remote request does not reverse usage or charges already incurred.

## Reports and exports

The report is the Phase 6 `FinalReport`, stored once per run, unchanged, with SHA-256 hashes of its JSON and of the deterministic Markdown. It references the run, revision, fingerprint, agent executions, evidence and authority IDs, verification findings, corpus limitations, mode and configuration. The API serves the JSON report, the Markdown (`report.md`), the event trace as JSON Lines (`events.jsonl`) and a research execution bundle (`bundle`).

The bundle contains the revision snapshot, run record, manifest, outcome, every agent execution record, every submission, verification findings, linked corpus versions and cited authorities, the report envelope and the event trace. It contains no secrets. It does not include PDF output.

## Reproducibility

Each run stores a manifest when it is queued:

- **Case:** case, revision, number, fingerprint, schema version, classification and research use.
- **Workflow:** profile, configuration version, stages, policy, budgets and context budget.
- **Agents:** prompt version, SHA-256 of every prompt file and resolved retrieval limits per role.
- **Provider:** name, model, reasoning effort, output limit and timeout.
- **Retrieval:** mode, fallback, chunking strategy (`quills-structure-v3`), and embedding provider, model and dimensions where applicable.
- **Corpus:** the legislation versions available at queue time.
- **Application:** version, and the Git commit when `JUDGE_APP_COMMIT` is set or `.git` is readable.

When the run finishes, `outcome` records the providers, models and prompt versions actually used, the retrieved authority versions, coverage codes and historical-source gaps, limitations, and usage. JUDGE never substitutes a newer version for a missing historical one. Gaps remain coverage warnings.

| Level | Supported? |
| --- | --- |
| Same input configuration | Yes: revision snapshot, configuration, prompt hashes and corpus versions are preserved. A rerun reuses them. |
| Same retrieved context | Partly: cited versioned references and the excerpts recorded in submissions are preserved. Full tool result payloads are summarised, not stored. |
| Same generated output | Only for the deterministic mock provider at the same code version. Remote model outputs are not reproducible. |

## Access and execution permissions

The deployment boundary is minimal. It suits a local or explicitly trusted research environment, not production or multi-user use.

- **Who can call the API.** Case and run endpoints accept clients from `JUDGE_EXECUTION_ALLOWED_NETWORKS` (loopback by default), or callers that send `X-Judge-Execution-Token` matching `JUDGE_EXECUTION_TOKEN` (at least 24 characters). Health, readiness, info, legislation and retrieval endpoints are unchanged.
- **Paid remote execution** requires all of the following: server enablement (`JUDGE_WORKFLOW_ALLOW_REMOTE_GENERATION` or `JUDGE_WORKFLOW_ALLOW_REMOTE_EMBEDDING`, each off by default), a configured key, the execution token on the request, explicit consent in the configuration, and a public fictional research case. Generation and embedding permissions are separate. Caller labels alone never authorise remote processing.
- **Research mode** requires `research_authorised`, server enablement and an eligible case. Real cases and `restricted` cases cannot use it.
- **Server caps.** Requested budgets cannot exceed the server maximums. Request bodies, page sizes and dossier sizes are bounded.
- **What the API never does.** It does not read files from paths, and agents keep their read-only tool allowlists. Credentials stay server-side and are never returned or persisted. Logs and events carry identifiers, not evidence text.

Production or multi-user deployment needs real authentication, per-user authorisation for each case, audit logging, TLS, encryption at rest for case material, rate limiting and data retention policies. None of these are implemented.

## Running PostgreSQL verification

```sh
docker compose -f infrastructure/compose.yaml up -d --wait db
python -m alembic -c backend/alembic.ini upgrade head
python -m pytest backend/tests/integration
```

`backend/tests/integration/test_case_store_postgres.py` covers the migration round trip, revision serialisation and immutability triggers, `SKIP LOCKED` claiming, lease ownership, lifecycle triggers, idempotency, stale-lease recovery, an end-to-end API run with the database corpus, the `RESTRICT` link to cited corpus versions, and case deletion.
