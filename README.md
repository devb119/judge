# JUDGE

JUDGE is a human-centred judicial decision support research project focused initially on Queensland, Australia. The project will explore how simulated adversarial proceedings and evidence-grounded reports can support human review. Judicial officers retain responsibility for decisions.

Phases 1–5 deliver a React application, a versioned FastAPI service, a searchable PostgreSQL corpus of Queensland legislation, and six standalone research agents. See the [architecture](docs/ARCHITECTURE.md) and [roadmap](docs/ROADMAP.md).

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

Open [the app](http://localhost:5173). System status should show **Backend connected**. The backend serves [health](http://127.0.0.1:8000/api/v1/health), [readiness](http://127.0.0.1:8000/api/v1/ready), [service info](http://127.0.0.1:8000/api/v1/info), and [OpenAPI documentation](http://127.0.0.1:8000/docs). Health reports `{"status":"ok"}` when the process can serve requests, including during database outages. Readiness reports HTTP 200 with `{"status":"ready"}` when PostgreSQL is reachable, the current migration heads match the application, and pgvector is installed. Otherwise it reports HTTP 503 with `{"status":"unavailable"}`. The frontend status uses the liveness endpoint.

The browser defaults to `/api/v1`, and Vite proxies `/api` to `JUDGE_DEV_API_TARGET` (default `http://127.0.0.1:8000`). For a separately hosted API, set `VITE_API_BASE_URL` to its absolute base URL ending in `/api/v1`, and set `JUDGE_CORS_ORIGINS` to a JSON array containing the frontend origins. Vite exposes `VITE_` variables to the browser at build time. If serving the production bundle with the relative base URL, route `/api` to the backend at the frontend's host. Restart the dev servers after editing `.env`.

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

On Windows PowerShell 5.1, use `| Set-Content -Encoding utf8 prosecution.json` and the equivalent Defence command when saving output for reuse. The CLI accepts a previous run's JSON or a standalone submission contract. Judge runs in neutral assistance mode by default. Use `--mode research` for isolated simulation with a fictional or authorised offline benchmark dossier. Add `--assisted-review --provider mock` to Verification for separate advisory observations.

The deterministic mock exercises the tools and output contracts offline. Legal tools use local exact and lexical retrieval. Remote generation uses the OpenAI Responses API. To opt in for a public fictional dossier, set `JUDGE_LLM_OPENAI_API_KEY` and `JUDGE_LLM_MODEL`, then select `--provider openai --confirm-remote`. The CLI supports `--model` and optional reasoning effort through `JUDGE_LLM_REASONING_EFFORT`. Its time and token budgets are in `.env.example`. The default provider is `mock`. Keep real case material local. Live OpenAI generation and embeddings await authorised verification. [OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs)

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

## Tests and checks

The following checks run without PostgreSQL.

```sh
npm --prefix frontend run test
npm --prefix frontend run lint
npm --prefix frontend run format:check
npm --prefix frontend run build
python -m pytest backend/tests/unit
python -m ruff check backend
python -m ruff format --check backend
```

For database integration tests, start the Compose database with the same `.env` settings and run the integration suite from the activated host virtual environment.

```sh
docker compose -f infrastructure/compose.yaml up -d --wait db
python -m pytest backend/tests/integration
```

The integration suite creates and drops isolated databases with generated names. The configured PostgreSQL role needs permission to create databases and install `vector` in them. The Compose development role has these permissions. Use a development or test instance for this suite.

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
