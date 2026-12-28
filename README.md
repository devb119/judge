# JUDGE

JUDGE is a human-centred judicial decision support research project focused initially on Queensland, Australia. The project will explore how simulated adversarial proceedings and evidence-grounded reports can support human review. Judicial officers retain responsibility for decisions.

Phases 1–8 deliver a versioned FastAPI service, a searchable PostgreSQL corpus of Queensland legislation, six standalone research agents, a bounded multi-agent courtroom workflow, persistent case management with a background workflow execution API, and a React research workspace over that API. Phase 9 adds a scientific evaluation framework, and Phase 10 a system audit. See the [architecture](docs/ARCHITECTURE.md), [frontend](docs/FRONTEND.md), [courtroom workflow](docs/COURTROOM_WORKFLOW.md), [case management](docs/CASE_MANAGEMENT.md), [API reference](docs/API.md), [evaluation](docs/EVALUATION.md), [local setup](docs/LOCAL_SETUP.md), [testing](docs/TESTING.md), [system audit](docs/SYSTEM_AUDIT.md), [research readiness](docs/RESEARCH_READINESS.md), [known limitations](docs/KNOWN_LIMITATIONS.md), [security](docs/SECURITY.md) and [roadmap](docs/ROADMAP.md).

No experiment has yet produced evidence about legal reasoning quality. All recorded experiments used the offline mock provider, the benchmark labels are drafts, and no human evaluation has taken place.

## Local development

Use Node.js 24 LTS (24.15 or newer within that release line), Python 3.13, and Docker with Compose 2.24 or later for the database. Run commands from the repository root. If `.env` does not exist, copy `.env.example` to `.env` with `Copy-Item .env.example .env` in PowerShell or `cp .env.example .env` on macOS or Linux. Set `JUDGE_DB_PASSWORD` to a disposable development password in `.env` before starting Compose.

Install dependencies:

```sh
npm --prefix frontend ci
python -m venv .venv
```

Activate the Python environment with `source .venv/bin/activate` on macOS or Linux, or `.\.venv\Scripts\Activate.ps1` in PowerShell. If PowerShell restricts script execution, use `.\.venv\Scripts\python.exe` in place of `python` below. Use `npm.cmd` in PowerShell if the `npm` script shim is restricted.

```sh
python -m pip install -e "./backend[dev]"
```

Start PostgreSQL and apply migrations from the activated virtual environment.

```sh
docker compose -f infrastructure/compose.yaml up -d --wait db
python -m alembic -c backend/alembic.ini upgrade head
python -m alembic -c backend/alembic.ini current
```

The local backend connects to `127.0.0.1:5432` by default. Change `JUDGE_DB_PORT` in `.env` if that host port is occupied. Containers use `db:5432` internally. PostgreSQL uses the configured database, user, and password when initialising an empty volume. Changes to those values after initialisation require changing the existing database and role or intentionally resetting the development volume.

Start the backend and frontend in separate terminals. Use the virtual environment in the backend terminal.

```sh
python -m uvicorn judge_api.main:create_app --factory --reload --reload-dir backend --port 8000
```

```sh
npm --prefix frontend run dev
```

Open [the app](http://127.0.0.1:5173). The header shows the system status from `GET /api/v1/system/status`: **Operational** only when the API, PostgreSQL, migrations, pgvector, corpus, retrieval, worker and provider checks all pass, **Degraded** or **Unavailable** otherwise. A responding liveness endpoint alone is not reported as operational. To explore without a backend, run `npm --prefix frontend run dev:demo` for Demo Mode, which replays recorded mock-provider runs in the browser. The backend serves [health](http://127.0.0.1:8000/api/v1/health), [readiness](http://127.0.0.1:8000/api/v1/ready), [service info](http://127.0.0.1:8000/api/v1/info), and [OpenAPI documentation](http://127.0.0.1:8000/docs). Health reports `{"status":"ok"}` when the process can serve requests, including during database outages. Readiness reports HTTP 200 with `{"status":"ready"}` when PostgreSQL is reachable, the current migration heads match the application, and pgvector is installed. Otherwise it reports HTTP 503 with `{"status":"unavailable"}`.

The browser defaults to `/api/v1`, and Vite proxies `/api` to `JUDGE_DEV_API_TARGET` (default `http://127.0.0.1:8000`). The development server binds to `127.0.0.1`; `JUDGE_DEV_HOST` changes that, but exposing it also exposes the local-only API. For a separately hosted API, set `VITE_API_BASE_URL` to its absolute base URL ending in `/api/v1`, and set `JUDGE_CORS_ORIGINS` to a JSON array containing the frontend origins. Vite exposes `VITE_` variables to the browser at build time. If serving the production bundle with the relative base URL, route `/api` to the backend at the frontend's host. Restart the dev servers after editing `.env`.

## Queensland legislation

After applying Alembic migrations, run ingestion explicitly from the activated virtual environment. Startup leaves the corpus as it is.

```sh
python -m judge_api.legislation.cli list-sources
python -m judge_api.legislation.cli ingest --act criminal-code
python -m judge_api.legislation.cli ingest --all
python -m judge_api.legislation.cli ingest --act evidence --date 2026-08-15
python -m judge_api.legislation.cli status
python -m judge_api.legislation.cli validate
```

If automated access is refused, use the official status page’s XML export. Save the original whole-Act XML file, its official XML URL, and the date you downloaded it. For example, for a file actually downloaded on 27 December 2026:

```sh
python -m judge_api.legislation.cli ingest --act criminal-code --file data/legislation/incoming/criminal-code.xml --source-url https://www.legislation.qld.gov.au/view/whole/xml/inforce/current/act-1899-009 --downloaded-on 2026-12-27
```

With the full Compose stack running, use `docker compose -f infrastructure/compose.yaml exec backend python -m judge_api.legislation.cli ingest --all`. Compose mounts `data/` as `/workspace/data`. Use `/workspace/data/legislation/incoming/...` for a manually saved file inside the container. The examples use the same syntax in PowerShell and POSIX shells.

Browse `/api/v1/legislation`, then `/api/v1/legislation/{document_id}/versions` and `/api/v1/legislation/{document_id}/versions/{version_id}/provisions`. All three return `items` and `next_offset`. Pass `offset` and `limit` to page through the corpus. Version and provision responses include provenance and State of Queensland attribution. See the [source and archive guide](data/README.md) for the licence, registry, and parser limitations.

## Legal retrieval

Migrate the database and ingest the Acts before building the retrieval index. Building chunks is sufficient for PostgreSQL full-text search. Embedding indexing is an explicit additional step.

```sh
python -m alembic -c backend/alembic.ini upgrade head
python -m judge_api.rag.cli build-chunks --dry-run
python -m judge_api.rag.cli build-chunks
python -m judge_api.rag.cli search --mode lexical --query "common assault"
python -m judge_api.rag.cli index --provider mock
python -m judge_api.rag.cli status --provider mock
python -m judge_api.rag.cli evaluate --provider mock
```

`build-chunks`, `index`, and `search` accept repeatable `--version` options. `index` accepts `--batch-size` and `--batch-limit` and resumes from committed batches. With the Compose stack running, prefix the same Python commands with `docker compose -f infrastructure/compose.yaml exec backend`.

Mock embeddings are for offline integration. To configure them for the API, set `JUDGE_RAG_PROVIDER=mock`. To use OpenAI, configure `JUDGE_RAG_OPENAI_API_KEY` and review the workload first. The default OpenAI embedding space is `text-embedding-3-small` at 1536 dimensions. Token estimates use JUDGE's local counting rule. The SDK records actual reported input tokens for completed requests. [OpenAI embeddings guide](https://developers.openai.com/api/docs/guides/embeddings)

```sh
python -m judge_api.rag.cli index --provider openai --dry-run
python -m judge_api.rag.cli index --provider openai --confirm-paid --batch-limit 2
```

For semantic API queries using OpenAI, also set `JUDGE_RAG_PROVIDER=openai` and pass `allow_remote: true` only for public query text. Keep confidential case material out of remote embedding requests. The CLI uses `--confirm-paid` for remote search and evaluation. Without a compatible embedding index or permitted provider, semantic and hybrid requests report lexical fallback.

`POST /api/v1/retrieval/search` accepts a query, mode, document and version filters, `as_of_date`, `top_k`, `candidate_limit`, and `context_budget`. `POST /api/v1/retrieval/lookup` accepts an Act title or ID and a section, clause, source anchor, or hierarchical path. For Criminal Code section 1, pass `schedule: "1"` or `enclosing_act: true` to select the scope. `GET /api/v1/retrieval/status` describes indexed versions, chunks, and embedding coverage. The API is documented under `/docs`.

When a date is supplied, JUDGE requires a source-stated closed interval, the exact reported validity start, or a matching official point-in-time selection date within the known bounds. An unknown end date remains unknown. Without a date, the default is the latest ingested version per Act, with a currency warning. Pass `compare_versions: true` to request results across multiple versions. See the [benchmark report](docs/RETRIEVAL_EVALUATION.md) for observed quality and coverage limitations.

Look for typed `coverage` notices on search and lookup. Ranked matches remain topical candidates. Read the individual `segments` for their versioned source paths, and inspect the `assembled` and `truncated` flags before quoting an excerpt. To read beyond an exact lookup preview, send its version ID and provision path to `POST /api/v1/retrieval/hierarchy`. Pass the returned `next_position` as `after_position` and `next_token_offset` as `token_offset` until `next_position` is null.

For an existing Phase 4 corpus, apply Alembic revision `0004_chunk_provenance` via `upgrade head` and run `build-chunks` again. This rebuilds the derived chunks and keeps the archived legislation and version data. Run `index --provider mock` again if you use the offline vector benchmark.

## Individual research agents

Run from the repository root with the backend virtual environment activated. The checked-in dossier is fictional. Omit `--no-corpus` to use the migrated PostgreSQL corpus and a current chunk index for topical searches.

```sh
python -m judge_api.agents.cli list
python -m judge_api.agents.cli run --agent evidence --provider mock --no-corpus --case-file data/case_samples/example.json
python -m judge_api.agents.cli run --agent legal-research --provider mock --case-file data/case_samples/example.json
python -m judge_api.agents.cli run --agent prosecution --provider mock --case-file data/case_samples/example.json > prosecution.json
python -m judge_api.agents.cli run --agent defence --provider mock --case-file data/case_samples/example.json > defence.json
python -m judge_api.agents.cli run --agent judge --provider mock --case-file data/case_samples/example.json --submission-file prosecution.json --submission-file defence.json
python -m judge_api.agents.cli run --agent verification --case-file data/case_samples/example.json --submission-file prosecution.json --submission-file defence.json
```

On Windows PowerShell 5.1, use `| Set-Content -Encoding utf8 prosecution.json` and the equivalent Defence command when saving output for reuse. The CLI accepts a previous run's JSON or a standalone submission contract. Submissions use handoff contract 2.0. Each one is bound to the exact dossier by a SHA-256 fingerprint, keeps the complete role output, and gives every fact, legal claim and issue a stable ID. A submission that fails its integrity check is refused, except by Verification, which reports it. Phase 5 submission files are still accepted, but they are flagged as unbound legacy inputs. Initial Prosecution and Defence runs accept Evidence and Legal Research submissions only, never the opposing party's. Judge runs in neutral assistance mode by default. Use `--mode research` for isolated simulation with a fictional or authorised offline benchmark dossier. Add `--assisted-review --provider mock` to Verification for separate advisory observations.

The deterministic mock exercises the tools and output contracts offline. Legal tools use local exact and lexical retrieval by default. `--retrieval-mode semantic|hybrid` uses a compatible embedding index, falls back to lexical results with a warning, and with `--no-lexical-fallback` reports the gap instead. Remote embeddings need the separate `--confirm-remote-embedding` flag. Search queries that repeat case material stay local. The `JUDGE_AGENT_*` settings in `.env.example` set top-k, excerpt and segment sizes, hierarchy and context budgets, and input limits, with role-specific overrides. Remote generation uses the OpenAI Responses API. To opt in for a public fictional dossier, set `JUDGE_LLM_OPENAI_API_KEY` and `JUDGE_LLM_MODEL`, then select `--provider openai --confirm-remote`. The CLI supports `--model` and optional reasoning effort through `JUDGE_LLM_REASONING_EFFORT`. Its time and token budgets are in `.env.example`. The default provider is `mock`. Keep real case material local. Live OpenAI generation and embeddings await authorised verification. [OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs)

A mock Evidence run returns the following excerpt from its structured result. The full run also includes execution status, prompt version, usage, tool audit, and checks.

```json
{
  "statement": "The register lists the model as signed out at 16:10 and returned at 16:45.",
  "classification": "documented",
  "evidence_ids": ["E-001"],
  "contradicted_by": [],
  "quote": {
    "source_id": "E-001",
    "text": "The register lists the model as signed out at 16:10 and returned at 16:45."
  }
}
```

Verification with valid sources reports `reference_checks` separately from `substantive_status`, which defaults to `unassessed`. A resolved reference establishes provenance. A human reviewer assesses the argument, relevance, completeness, and legal applicability. See [agent contracts and permissions](docs/ARCHITECTURE.md#implemented-in-phase-5).

## Courtroom workflow

The workflow CLI runs all six agents in a bounded, Judge-centric sequence. Evidence and Legal Research run first, then independent Prosecution and Defence submissions. A preliminary Judge analysis may propose clarification questions, which the orchestrator validates before running them. Targeted rebuttals and independent verification follow, then a verified final synthesis. Use `--dry-run` to see the plan and limits without running agents.

```sh
python -m judge_api.orchestration.cli run --case-file data/case_samples/example.json --dry-run
python -m judge_api.orchestration.cli run --case-file data/case_samples/example.json --provider mock --output-dir data/runs/example
python -m judge_api.orchestration.cli run --case-file data/case_samples/scenarios/contradictory-witnesses.json --provider mock --no-corpus --profile independent
python -m judge_api.orchestration.cli research --authorised-research --case-file data/case_samples/example.json --provider mock
```

Each run writes `result.json`, `events.jsonl` and an 18-section `report.md` to the output directory. The default is `data/runs/<run-id>/`, which Git ignores. Options set the profile (`single-agent`, `independent` or `judge-centric`), clarification and rebuttal rounds, agent, token, tool, time and cost budgets, concurrency, context budget, retrieval mode, assisted verification and a fixed `--run-id`. Remote generation (`--confirm-remote`) and remote embedding (`--confirm-remote-embedding`) need separate consent. Assistance mode never recommends an outcome. Research mode requires `--authorised-research` and an eligible dossier, and it withholds any simulated finding while material questions remain unresolved. See the [courtroom workflow guide](docs/COURTROOM_WORKFLOW.md) for stages, policies, failure handling, events and limitations.

## Case management and workflow API

Apply migrations (`upgrade head` adds `0005_case_management`) and start the backend. The API process runs an in-process background worker that executes queued workflow runs from PostgreSQL. Create a case, import a JSON dossier as its first revision, then start a run:

```sh
curl -s -X POST http://127.0.0.1:8000/api/v1/cases -H 'Content-Type: application/json' -d '{"title":"Fictional matter","research_use":"public-research"}'
curl -s -X POST http://127.0.0.1:8000/api/v1/cases/$CASE/revisions -H 'Content-Type: application/json' -d @revision.json
curl -s -X POST http://127.0.0.1:8000/api/v1/cases/$CASE/runs -H 'Content-Type: application/json' -H 'Idempotency-Key: first-run' -d '{"config":{"profile":"judge-centric"}}'
curl -N http://127.0.0.1:8000/api/v1/runs/$RUN/stream
curl -s http://127.0.0.1:8000/api/v1/runs/$RUN/report.md
```

Cases are `fictional` by default. Revisions are immutable, fingerprinted by the server, and created only from a complete validated dossier with `base_revision_id` set to the current revision. Runs keep the revision they started from, so editing a case never changes an earlier result. A start request returns `202` immediately. Monitor the run through `GET /runs/{id}`, the paginated event list or the SSE stream. Cancellation is cooperative, and a cancelled remote request may still incur charges. If the process stops, a later start marks abandoned runs `interrupted` and does not repeat them.

By default the case and run endpoints accept only loopback clients, and runs use the mock provider. Remote generation and remote embedding each need a server setting, `JUDGE_EXECUTION_TOKEN` sent as `X-Judge-Execution-Token`, per-run consent and a `public-research` fictional case. Real cases are limited to single-agent assistance with the mock provider. The `JUDGE_WORKFLOW_*`, `JUDGE_EXECUTION_*`, `JUDGE_CASES_ALLOW_DELETION`, `JUDGE_SSE_*` and limit settings are listed in `.env.example`. This is not an authenticated multi-user deployment. See [case management](docs/CASE_MANAGEMENT.md) for the data model, lifecycle, recovery and reproducibility levels, and the [API reference](docs/API.md) for endpoints, errors, idempotency and the SSE protocol.

## Research workspace

The frontend covers the Phase 7 API: cases with fictional samples and JSON import, an evidence workspace and dossier editor that save immutable revisions, run configuration with consent and policy checks, a live courtroom driven by the SSE stream, submission, evidence and authority inspectors, deliberation and verification views, run history with cancel and rerun, stored reports with exports, run comparison, a legal library and a settings page. Connected Mode uses the real API and shows explicit unavailable states. Demo Mode is selected explicitly and labelled on every page. See the [frontend guide](docs/FRONTEND.md) for modes, routes, the event stream, safeguards, the access boundary and tests.

## Scientific evaluation

Apply migrations (`upgrade head` adds `0007_evaluation`). Benchmark datasets live in `data/benchmarks/` and experiment specifications in `data/benchmarks/experiments/`. From `backend/`:

```sh
python -m judge_api.evaluation.cli datasets validate judge-dev 1.0.0 --corpus
python -m judge_api.evaluation.cli plan ../data/benchmarks/experiments/pilot.json
python -m judge_api.evaluation.cli run ../data/benchmarks/experiments/pilot.json
python -m judge_api.evaluation.cli score pilot-offline
python -m judge_api.evaluation.cli analyse pilot-offline
python -m judge_api.evaluation.cli export pilot-offline --out ../evaluation-output/pilot-offline
```

Experiments run through the existing workflow and run queue. Failed and unscheduled observations stay in every analysis and export, and nothing is retried automatically. Paid experiments need an explicit confirmation with the specification's SHA-256. The `/evaluation` pages show datasets, experiments, results and annotation agreement, and never rank conditions. See [evaluation](docs/EVALUATION.md), [the experimental protocol](docs/EXPERIMENTAL_PROTOCOL.md), [the benchmark dataset](docs/BENCHMARK_DATASET.md), [metric definitions](docs/METRIC_DEFINITIONS.md), [human evaluation](docs/HUMAN_EVALUATION.md), [reproducibility](docs/REPRODUCIBILITY.md) and [threats to validity](docs/THREATS_TO_VALIDITY.md).

## Tests and checks

The following checks run without PostgreSQL. Backend unit tests exercise the case and run API through an in-memory store double in `backend/tests/unit/memory_store.py`, which is test-only.

```sh
npm --prefix frontend run test
npm --prefix frontend run typecheck
npm --prefix frontend run lint
npm --prefix frontend run format:check
npm --prefix frontend run build
npm --prefix frontend run test:e2e
python -m pytest backend/tests/unit
python -m ruff check backend
python -m ruff format --check backend
```

`test:e2e` runs the Playwright smoke test, journeys 1–13 and the Demo Mode route audit against the Demo Mode build in the installed Chrome (`JUDGE_E2E_CHANNEL` selects another browser). It exercises the interface with recorded data and is not a database test. With PostgreSQL migrated and the backend running on `127.0.0.1:8000`, `npm --prefix frontend run test:e2e:connected` completes a mock-provider run and the 25-step connected route audit through the real API, and writes one fictional case and three mock runs to the configured database. Set `JUDGE_E2E_SCREENSHOTS=1` to write mode-labelled screenshots to `docs/screenshots/`.

`scripts/dev.ps1` (Windows) and `scripts/dev.sh` (Linux and macOS) wrap these commands: `doctor`, `backend`, `frontend`, `demo`, `migrate`, `check`, `test-e2e`, `test-connected` and `integration`. None of them resets data or calls a paid provider. `python -m judge_api.doctor` (from `backend/`, add `--json` for machine output) checks the environment read-only and reports secrets only as set or unset. See [local setup](docs/LOCAL_SETUP.md) and [testing](docs/TESTING.md).

For database integration tests, start the Compose database with the same `.env` settings and run the integration suite from the activated host virtual environment.

```sh
docker compose -f infrastructure/compose.yaml up -d --wait db
python -m pytest backend/tests/integration
```

The integration suite creates and drops isolated databases with generated names. It includes a courtroom workflow run against a synthetic ingested Act, and the Phase 7 tests for the case migration, database triggers, queue claiming and leases, stale-run recovery and an end-to-end API run persisted in PostgreSQL. The configured PostgreSQL role needs permission to create databases and install `vector` in them. The Compose development role has these permissions. Use a development or test instance for this suite.

## Containers

With the root `.env` configured, start the entire stack.

```sh
docker compose -f infrastructure/compose.yaml up --build -d
```

Compose waits for PostgreSQL and runs `alembic upgrade head` in a one-shot migration service before starting the API. The frontend and API use the same localhost URLs as local development. For startup troubleshooting, run `docker compose -f infrastructure/compose.yaml logs db migrate backend`. Rebuild after source edits.

Stop and remove the containers while preserving the development database volume.

```sh
docker compose -f infrastructure/compose.yaml down
```

To intentionally erase the development database and initialise it again, use the following commands. `down --volumes` permanently deletes the project's persisted PostgreSQL data.

```sh
docker compose -f infrastructure/compose.yaml down --volumes
docker compose -f infrastructure/compose.yaml up --build -d
```

The original legislation files live in the host archive. Back them up alongside the database if you need to reproduce this corpus.
