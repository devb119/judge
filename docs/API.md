# JUDGE API reference (Phases 7–9)

All routes are versioned under `/api/v1`. The generated OpenAPI schema at `/openapi.json` (interactive docs at `/docs`) is the authoritative contract. This guide explains the behaviour behind it. For the data model and lifecycle, see [case management](CASE_MANAGEMENT.md).

## Conventions

- **Format.** JSON request and response bodies with typed Pydantic contracts. Unknown fields are rejected with `422`. Timestamps are ISO 8601 in UTC.
- **Access.** `/cases`, `/runs`, `/overview` and their sub-resources accept loopback clients by default (`JUDGE_EXECUTION_ALLOWED_NETWORKS`), or a request carrying `X-Judge-Execution-Token`. Every address in `X-Forwarded-For` and `Forwarded` must also be allowed, so forwarded headers cannot widen access. The `Host` header must be in `JUDGE_EXECUTION_ALLOWED_HOSTS` (`host_not_allowed`), and a state-changing request with an `Origin` outside `JUDGE_CORS_ORIGINS` is refused (`origin_not_allowed`). Otherwise these endpoints return `403 local_only`, or `401 token_required` when a token is configured. `/config`, `/system/status`, health, readiness, info, legislation and retrieval endpoints are not restricted.
- **CORS.** Only the origins in `JUDGE_CORS_ORIGINS` are allowed, without credentials. Allowed request headers include `Content-Type`, `Idempotency-Key`, `Last-Event-ID` and `X-Judge-Execution-Token`. Exposed response headers include `Location`, `Retry-After` and `X-Report-SHA256`.
- **Limits.** Bodies are limited to `JUDGE_MAX_REQUEST_BYTES` (1 MiB by default). Larger bodies return `413` with `{"code": "too_large"}`.
- **Pagination.** `limit` (1–500, further capped by `JUDGE_API_PAGE_LIMIT`) and `offset`. Lists are ordered newest first by `(created_at, id)`. Pages return `items`, `total`, `limit` and `offset`. List endpoints return summaries only.
- **Errors.** Error bodies are `{"detail": "...", "code": "..."}`. Conflicts add `context`, for example `context.current_revision_id` for `stale_revision`. Validation errors (`validation_error`) name the invalid fields but never echo submitted values. Unexpected failures return `500 internal_error` without details.

| Status | Codes | Meaning |
| --- | --- | --- |
| 401 / 403 | `token_required`, `local_only`, `host_not_allowed`, `origin_not_allowed`, `execution_denied`, `deletion_disabled` | Missing token, client, host or origin not allowed, execution not permitted, or case deletion disabled |
| 404 | `not_found` | Unknown ID, or an ID that belongs to a different case or run |
| 409 | `stale_revision`, `revision_sequence`, `version_conflict`, `idempotency_conflict`, `duplicate_active_run`, `active_runs`, `case_archived`, `classification_fixed`, `research_use_conflict`, `runs_exist`, `not_archived`, `not_eligible`, `case_changed`, `constraint_violation` | State conflicts |
| 413 | `too_large` | Request body too large |
| 422 | `revision_rejected`, `validation_error` | Invalid input, or a dossier that does not match the case |
| 429 | `capacity_exceeded` | Workflow queue full (`Retry-After` is set) |
| 503 | `unavailable`, `execution_denied` | Database unavailable, execution disabled or provider not configured |

## Cases

| Method and path | Purpose | Success |
| --- | --- | --- |
| `POST /cases` | Create a case. Body: `title`, `description`, `classification`, `research_use`, optional `initial_revision` (a `RevisionCreate`). | `201 CaseDetail` |
| `GET /cases` | List cases. Filters: `status`, `classification`, `created_from`, `created_to`, `q` (title contains). | `200 CasePage` |
| `GET /cases/{case_id}` | Case detail with a summary of the current revision. | `200 CaseDetail` |
| `PATCH /cases/{case_id}` | Update metadata. `version` must equal the current version. Classification is fixed once revisions exist. | `200 CaseDetail` |
| `POST /cases/{case_id}/archive` | Archive. Refused while runs are active. Idempotent. | `200 CaseDetail` |
| `POST /cases/{case_id}/restore` | Restore an archived case. Idempotent. | `200 CaseDetail` |
| `DELETE /cases/{case_id}?delete_runs=false` | Delete an archived fictional case. Disabled unless `JUDGE_CASES_ALLOW_DELETION=true`. Needs `delete_runs=true` if runs exist. | `200 CaseDeletion` |

## Revisions and evidence

| Method and path | Purpose | Success |
| --- | --- | --- |
| `POST /cases/{case_id}/revisions` | Import a complete validated dossier: `dossier`, `base_revision_id` (omit only for the first revision), optional `evidence_metadata` (`{E-id: {source_date, provenance}}`) and `summary`. | `201 RevisionResult` when created; `200` with `created: false` when identical to the current revision |
| `GET /cases/{case_id}/revisions` | Revision history (newest first) with comparison metadata. | `200 [RevisionSummary]` |
| `GET /cases/{case_id}/revisions/{revision_id}` | The complete dossier snapshot, fingerprint, charges, disputes, questions and evidence metadata. | `200 RevisionDetail` |
| `GET /cases/{case_id}/revisions/{revision_id}/evidence` | Evidence as it stood in that revision. | `200 [EvidenceRecord]` |
| `GET /cases/{case_id}/revisions/{revision_id}/evidence/{evidence_id}` | One evidence record with its original text, hash, provenance and identity history. | `200 EvidenceRecord` |
| `POST /cases/{case_id}/evidence` | Add one item (`base_revision_id`, `item`, optional `metadata`, `summary`) as a new revision. | `201 RevisionResult` |
| `PUT /cases/{case_id}/evidence/{evidence_id}` | Replace one item as a new revision. The ID is kept and the content change is recorded. | `201 RevisionResult` |
| `POST /cases/{case_id}/evidence/{evidence_id}/remove` | Remove one item from a new revision (`base_revision_id`, `summary`). | `201 RevisionResult` |

Every revision response includes `Location`. Fingerprints are computed by the server. A request that includes one is rejected with `422`.

## Workflow runs

| Method and path | Purpose | Success |
| --- | --- | --- |
| `POST /cases/{case_id}/runs` | Queue a run. Body: optional `revision_id` (default: current revision) and `config`, a Phase 6 `WorkflowConfig` without `run_id`. Optional `Idempotency-Key` header (1–128 characters from `[A-Za-z0-9._:-]`). | `202 RunDetail` with `Location` |
| `GET /cases/{case_id}/runs` | Runs of one case. Filters: `status`, `profile`, `mode`, `provider`, `created_from`, `created_to`. | `200 RunPage` |
| `GET /runs` | All runs, with the same filters plus `case_id`. | `200 RunPage` |
| `GET /runs/{run_id}` | Run detail: configuration, manifest, outcome, usage, lifecycle timestamps, error and `report_available`. | `200 RunDetail` |
| `POST /runs/{run_id}/cancel` | Cancel a queued run, or request cooperative cancellation of a running one. Idempotent. | `200` or `202 CancelResult` |
| `POST /runs/{run_id}/rerun` | Create a new run from a finished run: `use_current_revision` (default false) and optional `config`. Supports `Idempotency-Key`. | `202 RunDetail` |

**Start semantics**

- The request returns as soon as the run is queued.
- Omitted budgets use the server defaults. Requested budgets above the server maximums return `422`.
- **Idempotency keys** are scoped to the case. A repeat with the same key and an identical request returns the original run, with `Idempotent-Replayed: true`. The same key with a different request returns `409 idempotency_conflict`.
- Without a key, an identical request (same revision and resolved configuration) while a matching run is still queued or running returns `409 duplicate_active_run`.

**Permissions**

- `provider: "openai"` needs `JUDGE_WORKFLOW_ALLOW_REMOTE_GENERATION`, a configured key, the execution token, `consent_remote_generation` and a `public-research` fictional case.
- `consent_remote_embedding` needs `JUDGE_WORKFLOW_ALLOW_REMOTE_EMBEDDING`, the token and a `public-research` case.
- Research mode needs `research_authorised`, server enablement and an eligible case. Benchmark cases also need `JUDGE_WORKFLOW_ALLOW_BENCHMARK_RESEARCH`.
- Real cases accept only `single-agent` assistance with the mock provider.

**Run statuses:** `queued`, `running`, `cancellation_requested`, `completed`, `completed_with_limitations`, `partial`, `failed`, `cancelled`, `budget_exhausted`, `interrupted`.

**Cancel outcomes:** `cancelled` (the run was queued), `requested`, `already_requested` and `terminal`. A cancelled remote request may still incur charges.

## Execution records

| Method and path | Purpose |
| --- | --- |
| `GET /runs/{run_id}/agents` | Agent execution summaries in execution order (`ordinal`): role, stage, task, round, attempt, status, provider, model, prompt version, submission, question, error code, usage basis, tokens and duration. |
| `GET /runs/{run_id}/agents/{agent_run_id}` | The full observable `AgentExecution`: input context manifest (included submission and finding IDs, omissions), grounding checks, coverage codes, tool summaries, warnings, and reported, estimated and embedding usage. It never includes prompts or provider reasoning. |
| `GET /runs/{run_id}/submissions?role=&kind=&limit=&offset=` | Contract 2.0 submissions, each with its `execution_id`, claim IDs and the complete submission. |
| `GET /runs/{run_id}/events?after=0&limit=200` | Persisted events after a sequence number. Returns `next_after`, `has_more`, `run_status` and `terminal`. |
| `GET /runs/{run_id}/events.jsonl` | Download the event trace as JSON Lines. |
| `GET /runs/{run_id}/report` | The exact stored `FinalReport` with run, revision, fingerprint and SHA-256 hashes (`404` if the run produced none). |
| `GET /runs/{run_id}/report.md` | The stored deterministic Markdown (`text/markdown`, `X-Report-SHA256`). |
| `GET /runs/{run_id}/bundle` | The research execution bundle as a JSON attachment. |

## Configuration

| Path | Returns |
| --- | --- |
| `GET /config/workflow-profiles` | Profiles with stages, a description, whether they are adversarial, whether real cases may use them, and which is the default. |
| `GET /config/providers` | `mock` and `openai`: whether each is remote, configured and enabled, whether it needs the token, and its default model. Never keys. |
| `GET /system/status` | Overall `operational`, `degraded` or `unavailable`, with a status, summary and non-secret details for each component: api, database, migrations, pgvector, corpus, retrieval, worker, generation and embedding. It returns 200 whenever the API process can answer, with the overall status in the body. It never includes credentials or connection details. |
| `GET /overview` | Dashboard counts of cases by status and classification and runs by status, plus reports stored (access-restricted like `/cases`). |
| `GET /config/capabilities` | Disclaimer, corpus note, modes, classifications and research uses, permissions, worker state and limits, budget defaults and maximums, dossier limits, SSE settings and the access boundary. |

## Server-Sent Events

`GET /runs/{run_id}/stream` returns `text/event-stream` with `Cache-Control: no-cache`.

```text
retry: 3000

id: 1
data: {"event_id":"181d46af-…","run_id":"c05af4f5-…","sequence":1,"type":"workflow.queued","stage":"pending",…}

id: 2
data: {"event_id":"43630db4-…","sequence":2,"type":"workflow.started",…}

: heartbeat

id: 76
data: {"event_id":"1158aa37-…","sequence":76,"type":"workflow.completed","stage":"finished","data":{"status":"completed_with_limitations",…}}

event: end
data: {"run_id":"c05af4f5-…","status":"completed_with_limitations","last_sequence":76}
```

**Message format**

- **Events.** Unnamed SSE messages, so the browser delivers them through `EventSource.onmessage`. The SSE `id` is the event's sequence number in the run. `data` is the `WorkflowEvent` JSON, including its stable `event_id` UUID and its `type`.
- **Replay.** The stream starts after `?after=N`, or after the `Last-Event-ID` header, which takes precedence. `Last-Event-ID` may be a sequence number or an `event_id` UUID. The browser sends it automatically when it reconnects.
- **Heartbeats.** The comment `: heartbeat` is sent after `JUDGE_SSE_HEARTBEAT_SECONDS` without events (15 s by default).
- **End.** Once the run is terminal and every event has been delivered, the server sends a named `end` event and closes the stream. Listen with `addEventListener("end", …)` and close the `EventSource`, or it will reconnect.
- **Errors.** A named `error` event (`{"code":"unavailable","retry":true}`) is sent while the database is unreachable. The stream keeps retrying.

**Delivery guarantees**

- At-least-once delivery, in sequence order, from PostgreSQL. Duplicates can occur around reconnection, so deduplicate by `id` or `event_id`. Exactly-once network delivery is not provided.
- Events are persisted in transactional batches, usually within about 250 ms. Terminal events are committed together with the terminal status, so `end` is sent only after everything is durable.
- Each subscriber reads one page at a time from PostgreSQL. An in-process notifier wakes subscribers early, and polling every `JUDGE_SSE_POLL_SECONDS` covers other processes.
- A slow or disconnected subscriber never blocks the workflow. Disconnecting never cancels a run. Several subscribers can read the same run.

**Lifecycle event types:**

- Orchestrator events: `workflow.started`, `stage.*`, `agent.started`, `agent.completed`, `agent.failed`, `submission.created`, `clarification.*`, `rebuttal.completed`, `verification.completed`, `budget.updated`, `workflow.warning`, `workflow.completed`, `workflow.failed` and `workflow.cancelled`.
- Phase 7 adds `workflow.queued`, `workflow.cancellation_requested` and `workflow.interrupted`.

Events carry identifiers, counts, statuses and error codes. They never carry credentials, prompts, reasoning or evidence text. Fetch the detailed records through the IDs they name.

## Example: the complete flow

These commands use `curl` against a local backend with the mock provider. The IDs and values come from a run of this flow through the REST API on the in-memory store test double. PostgreSQL was unavailable in the development environment, so the store differed but the requests and responses are the same.

```sh
API=http://127.0.0.1:8000/api/v1

# 1. Create a fictional case
curl -s -X POST $API/cases -H 'Content-Type: application/json' \
  -d '{"title":"Fictional lantern exhibition matter","research_use":"public-research"}'
# → 201 {"id":"6293211f-…","classification":"fictional","status":"active","revision_count":0,"version":1,…}

# 2. Create the first revision from a JSON dossier
jq -n --slurpfile d data/case_samples/scenarios/contradictory-witnesses.json \
  '{dossier:$d[0], summary:"Initial import"}' |
curl -s -X POST $API/cases/$CASE/revisions -H 'Content-Type: application/json' -d @-
# → 201 {"created":true,"revision":{"id":"91e000de-…","number":1,
#        "dossier_fingerprint":"97275c98…49ed","evidence_count":3,
#        "changes":{"evidence_added":["E-201","E-202","E-203"],…},…}}

# 3. Start a mock-provider workflow
curl -s -i -X POST $API/cases/$CASE/runs -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: example-run-1' -d '{"config":{"profile":"judge-centric"}}'
# → 202, Location: /api/v1/runs/c05af4f5-…, {"status":"queued",…}

# 4. Monitor events (replays history, follows live events, ends at completion)
curl -N $API/runs/$RUN/stream
curl -s $API/runs/$RUN
# → {"status":"completed_with_limitations","termination_reason":"repeated_question",
#    "agent_executions":12,"tool_calls":13,"estimated_input_tokens":24384,
#    "estimated_output_tokens":4401,"cost_basis":"offline-no-charge","last_sequence":76,…}

# 5. Retrieve agent records and submissions
curl -s $API/runs/$RUN/agents
curl -s "$API/runs/$RUN/submissions?role=prosecution&kind=initial"
# → {"items":[{"role":"prosecution","claim_ids":["K-a270b1b05b195645","K-ce370d50496e5db3"],
#     "submission":{"contract_version":"2.0","digest":"a10c3989…",…}}],…}

# 6. Retrieve the final report
curl -s $API/runs/$RUN/report      # JSON with report_sha256 d6f9139e…
curl -s $API/runs/$RUN/report.md   # deterministic Markdown (18 sections)
curl -s $API/runs/$RUN/bundle -o bundle.json

# 7. Edit the case through a new revision
jq -n --slurpfile d edited.json --arg base 91e000de-… \
  '{dossier:$d[0], base_revision_id:$base, summary:"Added a legal question"}' |
curl -s -X POST $API/cases/$CASE/revisions -H 'Content-Type: application/json' -d @-
# → 201 revision 2, parent 91e000de-…, fingerprint 01c67615…,
#   changes.fields_changed = ["legal_questions"], all evidence unchanged

# 8. Start a new run without changing historical results
curl -s -X POST $API/runs/$RUN/rerun -H 'Content-Type: application/json' \
  -d '{"use_current_revision":true}'
# → 202 new run eb3f10b2-… with rerun_of = c05af4f5-…, revision_number 2.
#   GET /runs/$RUN still references revision 1, and its report hash is unchanged.
```

In this example run the 12 agent executions were evidence, legal research, prosecution and defence initial submissions; a preliminary Judge analysis; two clarification answers and a clarification review; two rebuttals; deterministic verification; and the final Judge synthesis. The 76 events comprised 12 `agent.started`/`agent.completed` pairs, 11 `submission.created`, 9 stage start/completion pairs, 8 `budget.updated` and the clarification, rebuttal and verification events.

## Scientific evaluation

Phase 9 routes live under `/api/v1/evaluation`, behind the same access boundary as cases and runs. Full details are in [EVALUATION.md](EVALUATION.md#api).

| Method and path | Purpose |
| --- | --- |
| `GET /evaluation/datasets` | Dataset versions with counts, annotation statuses and fingerprints |
| `GET /evaluation/datasets/{id}/{version}` | Dataset detail and case inputs; labels are never served |
| `GET /evaluation/conditions` | Conditions, unimplemented ablations and comparability dimensions |
| `POST /evaluation/plan` | Dry run of an `ExperimentSpec`; nothing is written |
| `POST /evaluation/experiments` | Create an experiment (`201`); a rejected plan returns `422` with its problems |
| `GET /evaluation/experiments`, `GET /evaluation/experiments/{id}` | List; detail with usage |
| `GET /evaluation/experiments/{id}/observations` | Every observation, including failed, excluded and not-run ones |
| `POST /evaluation/experiments/{id}/start` | Start or resume scheduling (`202`). A paid experiment needs the execution token (`403` otherwise) and `confirm_paid_spec_sha256` equal to the specification SHA-256 (`409` otherwise) |
| `POST /evaluation/experiments/{id}/cancel` | Stop scheduling and cancel queued or running runs |
| `POST /evaluation/experiments/{id}/observations/{oid}/exclusion` | Record a permanent exclusion with `reason` (10+ characters) and `decided_by` |
| `POST /evaluation/experiments/{id}/score` | Score finished observations into a new immutable score set (`409` while running) |
| `GET /evaluation/experiments/{id}/results` | Latest score set and its deterministic analysis |
| `GET /evaluation/experiments/{id}/export` | Reproducibility bundle (`application/zip`) |
| `GET /evaluation/experiments/{id}/annotations/agreement` | Agreement, human and synthetic separate |
| `POST /evaluation/comparability` | `{run_ids, intended}` → verdict, differences classified as intended or confounding, unrecorded dimensions and notes |

`GET /system/status` reports `generation` and `embedding` components with separate facts: configured, enabled, credentials available, remote permitted, execution token configured, compatible index, index coverage complete and `live_verified` (always false until an authorised live check exists). It never calls a provider.

## Browser use (Phase 8)

The workspace in `frontend/` reads the stream with `fetch` instead of `EventSource`, so it can send `Last-Event-ID` and, when needed, the execution token as a header. It honours `retry`, handles the `end` and `error` events and heartbeat comments, discards repeated sequences, and fills any gap from `GET /runs/{id}/events?after=`. A minimal equivalent:

```ts
const response = await fetch(`/api/v1/runs/${runId}/stream`, {
  headers: { Accept: "text/event-stream", "Last-Event-ID": String(lastSeen) },
  signal: controller.signal,
});
// Parse `id:`, `event:`, `data:` and `retry:` lines; dispatch on blank lines.
// Skip sequences already seen (delivery is at least once); stop on `event: end`.
```

Through the Vite proxy the backend sees a loopback client, so the local-only boundary admits the browser. Never put the execution token in a URL, browser storage, code or `VITE_` variables. See the [frontend guide](FRONTEND.md).
