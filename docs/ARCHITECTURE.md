# Architecture

## Implemented in Phase 1

The monorepo contains independently runnable applications in the root-level `frontend/` and `backend/` directories. The React shell fetches `/api/v1/health` through a reusable TypeScript client, validates the response, and presents a connection status with a retry control. For local and Compose development, Vite forwards `/api` to FastAPI. The browser can also use a configured absolute API base URL with an explicit CORS allowlist on the backend.

FastAPI exposes a liveness endpoint and a service metadata endpoint under `/api/v1`, with Pydantic response models and generated OpenAPI documentation. The application factory registers routes and CORS and sets up startup and shutdown logging. Pydantic settings read the root `.env` in the source checkout and support overrides through process environment variables.

## Implemented in Phase 2

PostgreSQL 17 runs with pgvector 0.8.2 and a named Compose volume. The database's published port binds to localhost for host-side development. The Compose migration service applies Alembic revisions before the API starts. Developers can also run those revisions with the host virtual environment. The initial revision owns the `vector` extension. Application tables and embedding dimensions are deferred.

The FastAPI lifespan owns one lazy SQLAlchemy async engine per application instance and disposes it at shutdown. The `asyncpg` driver has bounded connection and command waits. FastAPI provides request-scoped sessions and callers control commits. Readiness checks database connectivity, verifies that the database's Alembic revisions match the packaged migration heads, and checks whether PostgreSQL has installed `vector`. The liveness endpoint and frontend status are independent of readiness.

## Implemented in Phase 3

The legislation CLI uses a packaged TOML registry with three approved Queensland Acts. It retrieves the official whole-Act XML or accepts a manually saved export, validates the QuILLS structure, and archives the original bytes by SHA-256. The parser retains the document hierarchy and order, version metadata, native anchors, definitions, and explicit same-document links. It separates examples and penalties into rows and excludes identified editorial material. Unsupported operative elements fail validation.

Alembic revision `0002_legislation_corpus` adds four tables. `legal_documents` holds stable document IDs and official identities. `legal_document_versions` holds validity dates, download and retrieval provenance, hashes, archive references, and warnings. `legal_provisions` stores each version's ordered hierarchy, with a foreign key to the parent within the same version. `legislation_ingestion_runs` records each Act attempt and links successful attempts to their published version. A database transaction publishes the document, version, and provisions together after validation.

Version identity uses the official descriptor ID when present, the source-stated validity start otherwise, and a digest of the structured provisions when both fields are missing. Re-imports leave the original version unchanged. Conflicting content for an existing verified identity is rejected for review. Retrieval time and the date selected in a point-in-time URL do not establish validity dates. Missing dates stay null.

The paginated read-only API returns the corpus, version history, and ordered provisions under `/api/v1/legislation`. Original files stay on the host filesystem. See the [source and archive guide](../data/README.md) for verification results and coverage limits.

## Implemented in Phase 4

Alembic revision `0003_legal_retrieval` adds the retrieval index alongside the Phase 3 corpus. Deterministic chunks group sections and meaningful descendants, retain the schedule hierarchy, and link to the versioned source rows. Definitions and examples, notes, and penalties receive separate chunk categories. Long sections split by child boundaries and can repeat a short lead-in. The passage uses the stored provision text and can differ from the XML's layout or its interleaving of parent and child text.

Exact lookup uses the original corpus and distinguishes sections from schedule clauses. Full-text search ranks a weighted PostgreSQL `tsvector` with a GIN index. Semantic search uses exact pgvector cosine distance after corpus and vector-space filtering. Hybrid search applies reciprocal rank fusion. Non-operative rows are available through explicit status filters for exact and lexical retrieval. They are excluded from normal searches and embedding workloads. Context expansion uses compatible same-version references and a bounded excerpt budget.

Index builds are identified by version and strategy. Embeddings also require matching provider, model, dimension, configuration, and chunk content hash. The indexer commits completed batches and resumes missing or stale rows. The status endpoint reports index coverage. Remote API calls require explicit opt-in and the OpenAI provider uses the official SDK. Lexical search and normal startup work without credentials.

Temporal selection keeps effective dates, source selection dates, download dates, and retrieval timestamps distinct. An unknown end date never supplies continuing coverage. The API returns an uncertainty warning for missing or ambiguous historical coverage, preserves ingestion warnings, and identifies the strategy used. The retrieval APIs return excerpts and source metadata for human review.

## Implemented in Phase 5

Retrieval stores source segments with their own version and provision paths. The index retains different passages under the same section and skips redundant chunks covered by earlier results. Bounded hierarchy pagination supports inspecting the full versioned provision after a clipped exact preview. Typed coverage notices describe absent legislation, unknown temporal coverage, ambiguity, index gaps, and unconfirmed topical relevance.

The standalone runner accepts an in-memory dossier and optionally supplied submissions. Each role uses its own schema and versioned instructions in `backend/judge_api/agents/prompts/`, with grounding rules shared across roles. The provider contract carries instructions, input messages, schemas, bounded tool calls, execution status, and usage. The OpenAI adapter uses native structured output and function calling with storage disabled for requests. The mock adapter runs a deterministic fixture program. [OpenAI function calling](https://developers.openai.com/api/docs/guides/function-calling)

| Role | Callable tools | Output emphasis |
| --- | --- | --- |
| Evidence | List and read dossier evidence | Sourced facts, allegations, inconsistencies, and review questions |
| Legal Research | Search statutes, resolve exact references, and page through related provisions | Versioned authorities, qualifications, temporal coverage, and gaps |
| Prosecution | Evidence and legislation tools | Research submission mapping evidence to alleged elements and their weaknesses |
| Defence | Evidence and legislation tools | Independent research submission, contrary evidence, and alternative readings |
| Judge | Evidence and legislation tools | Neutral comparison and unresolved issues, with separately enabled research findings |
| Verification | Deterministic local corpus resolution | Evidence ID, version, path, and quotation checks plus optional advisory observations |

Evidence facts reference stable dossier IDs. Corpus authorities bind IDs to a specific stored version and provision path. Source URLs come from the corpus. Generated claims, quotations, unresolved issues, and verification results have separate fields. The runner rejects invented references and mismatched quotes and retains unsupported claims with explicit labels. Each role has a read-only allowlist and limits on tool calls, context, time, and output. The application gives the model dossier items, prior submissions, and retrieved data as untrusted inputs. These controls protect the execution boundary. Human review is required to detect unsupported interpretations, misleading paraphrases, or omitted qualifications.

Verification independently resolves supplied locators where the local corpus permits it. Its optional model review has no callable tools and leaves deterministic findings intact. Judge uses neutral assistance by default. Simulated findings require explicit research mode and eligible dossiers. OpenAI CLI generation additionally requires public fictional data and explicit consent. Generative and embedding configuration and authorisation are separate.

## Implemented in Phase 6

Phase 6 first hardened the agent layer:

- **Handoffs.** Contract 2.0 submissions (`agents/handoff.py`) keep the complete role output, stable submission, run, claim and issue IDs, the task kind, stage and round, provider, model and prompt version, coverage notices, checks, authority provenance, and the IDs of reviewed submissions. A SHA-256 fingerprint binds each submission to the exact dossier contents, and a digest detects alteration. Prompts and output contracts moved to version 2.0 together.
- **Integrity.** Runs re-check earlier submissions and refuse invalid ones. Only Verification accepts them, to report them as findings. Unknown evidence, authority and claim IDs fail closed. Partial authority excerpts and contradicting dossier evidence that a claim does not acknowledge become unresolved support checks. A claim's `reference_status` records citation identity only. Its `support_status` stays `unassessed`. A failed run never returns a submission.
- **Retrieval limits.** Validated `AgentLimits` (`agents/limits.py`) configure retrieval mode with explicit lexical fallback, top-k, excerpt and segment sizes, hierarchy and legal context budgets, tool calls, and input and output budgets, with role overrides. Remote embedding needs its own consent, and queries that repeat case material stay local.
- **Outcome safeguards.** Judge contracts carry typed observations. `agents/safeguards.py` layers contract, register, directive and assertion checks, replacing the keyword-only test.

The courtroom orchestrator (`orchestration/`) is deterministic application code built on the standalone runner. Its explicit state machine runs case preparation, then parallel Evidence and Legal Research, independent parallel party submissions, preliminary judicial analysis, Judge-proposed clarification that the orchestrator validates, targeted rebuttal, independent verification, final synthesis, and final verification with one bounded repair. A budget ledger reserves executions, tokens and tool calls before parallel launches and holds back capacity for critical stages. A semaphore, per-agent timeouts and cooperative cancellation bound execution. Concurrent agents use separate database sessions through `DatabaseCorpus`. Context assembly selects records per role and stage, never drops critical records, and reports omissions. Typed events use bounded, drop-oldest subscriptions. Reports are structured JSON with deterministic Markdown. Workflow state stays in memory and serialises to JSON and JSONL. Three execution profiles (`single-agent`, `independent`, `judge-centric`) prepare future ablation studies. See the [courtroom workflow](COURTROOM_WORKFLOW.md).

## Implemented in Phase 7

Phase 7 first fixed Phase 6 defects that persistence would have exposed. An unexpected orchestrator error now ends the run as `failed` with a report and a `workflow.failed` event. A crashed agent settles its reservation as unknown usage instead of releasing it. A submission that fails the integrity check is recorded as a failed execution, never as a completed one. Grounding checks are retained on executions. The event bus can continue numbering after persisted events.

- **Persistence (`persistence/`).** Migration `0005_case_management` adds nine tables: cases, case revisions, revision evidence, workflow runs, agent executions, submissions, events, reports and run authorities. Run authorities reference `legal_document_versions` with `ON DELETE RESTRICT` instead of copying the corpus. Triggers make revisions, evidence, executions, submissions, events, reports and authorities immutable. Further triggers fix a case's classification once it has revisions, require each revision to match that classification, freeze a run's configuration, and enforce the run state machine. `PostgresStore` runs each operation in one transaction.
- **Cases (`cases/`).** Fictional, offline-benchmark and real classifications, with a separate research-use label. Revisions are complete validated dossiers with server-computed fingerprints. Optimistic concurrency uses `base_revision_id` for revisions and `version` for metadata. Evidence keeps its identity and records content changes across revisions.
- **Runs (`runs/`).** A run stores an immutable configuration snapshot without credentials, a reproducibility manifest and a request digest for idempotency. `WorkflowManager` claims queued runs with `FOR UPDATE SKIP LOCKED` under a renewable lease. It persists events, executions and submissions in batched transactions, and it applies cancellation cooperatively. On restart it marks stale runs `interrupted` and never repeats them. Shutdown waits a grace period, then interrupts.
- **API.** REST endpoints for cases, revisions, evidence, runs, records, events, reports, exports and configuration, plus an SSE stream with Last-Event-ID replay. Access is limited to loopback clients or an execution token. Remote providers always need the token and server-side enablement. See [case management](CASE_MANAGEMENT.md) and the [API reference](API.md).

## Implemented in Phase 8

Phase 8 hardened the backend for browser clients and added the research workspace.

- **Backend hardening.** CORS lists explicit origins, allows the `Content-Type`, `Idempotency-Key`, `Last-Event-ID` and `X-Judge-Execution-Token` headers, exposes `Location`, `Retry-After` and the report hash headers, and does not allow credentials. Case and run endpoints check every forwarded client against the allowed networks, the `Host` header against `JUDGE_EXECUTION_ALLOWED_HOSTS` (a DNS-rebinding defence), and the `Origin` of state-changing requests. Every error body carries a machine-readable `code`. Validation errors never echo submitted values. Unexpected errors return `internal_error` without details. `GET /system/status` reports the API, database, migrations, pgvector, corpus, retrieval, worker, generation and embedding separately, and `GET /overview` returns dashboard counts. Migration `0006_run_status_width` widens the run status column for `completed_with_limitations`. Deleting a case removes its runs first, and the OpenAPI schema is exported by `python -m judge_api.openapi`.
- **Frontend (`frontend/`).** React 19 with React Router, TanStack Query, React Hook Form with Zod, Tailwind CSS 4 and Lucide. API types are generated from the OpenAPI schema. A fetch-based SSE client sends headers, resumes with `Last-Event-ID`, follows the server's retry interval with bounded backoff, de-duplicates by sequence and fills gaps from the persisted event list. A shared per-run event store feeds the courtroom, which derives stage and agent state from events and refreshes records as they are persisted.
- **Data modes.** Connected Mode uses the real API and never falls back. Demo Mode is selected explicitly. It serves fixtures captured from `PostgresStore` with the mock provider through an in-browser adapter that matches the API's routes, revision semantics, errors and SSE framing, and it is labelled on every page.
- **Access.** The workspace is for one researcher on a local machine. A user-entered execution token stays in memory and travels only in its header. Shared deployment needs real authentication and review permissions.

See the [frontend guide](FRONTEND.md).

## Implemented in Phase 9

Phase 9 added a scientific evaluation framework without a second workflow engine.

- **Evaluation package (`judge_api/evaluation/`).** Versioned benchmark datasets, kept outside the workflow's reach, with fingerprints, freezing and leakage checks. Baseline and ablation conditions expressed as ordinary `WorkflowConfig` values. Experiment specifications with a dry-run planner and manifest. A scheduler that queues runs through the same `runs/queue.py` path as the API, within concurrency and budget, and halts on dataset or corpus changes. Per-observation metrics stored as immutable score sets. Paired, family-clustered statistics with Holm correction and manipulation checks. Reproducibility bundles. Blinded human-annotation packages with agreement statistics.
- **Persistence.** Migration `0007_evaluation` adds experiments, benchmark cases, observations, exclusions, score sets and annotations. Triggers refuse deletion of every evaluation record and updates to immutable fields. Foreign keys restrict deletion of referenced cases and runs.
- **Comparability.** `comparability.py` compares 22 recorded dimensions across runs and classifies each difference as intended or confounding. The run comparison page and the API use it.
- **Status.** `GET /system/status` reports generation and embedding providers as separate facts: configured, enabled, credentials available, remote permitted, compatible index, index coverage and live verification. It makes no paid calls.
- **Retrieval metrics v2.** Rank-aware and behavioural measures added beside the unchanged v1 metrics.
- **Workspace.** `/evaluation` routes; Demo Mode shows a read-only recording.

See [evaluation](EVALUATION.md) and [the protocol](EXPERIMENTAL_PROTOCOL.md).

## Planned architecture

| Area | Planned responsibility |
| --- | --- |
| Access | Add user authentication and review permissions before any shared or networked deployment. |
| Evaluation | Run authorised live experiments, expert label review and human evaluation under institutional ethics approval. |

Reports are intended to support review by people. Future designs should preserve the distinction between source material, agent claims, and verified findings, and record the provenance needed to trace each result.
