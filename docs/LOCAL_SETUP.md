# Local setup

This guide takes a fresh checkout to a running research workspace on one machine. Everything here runs offline with the mock provider. No paid credentials are needed, and no step deletes data. The [README](../README.md) is the full command reference.

## Prerequisites

| Tool | Version | Notes |
| --- | --- | --- |
| Python | 3.13 | Use a virtual environment in `.venv/`. |
| Node.js | 24 LTS (24.15 or newer) | CI uses 24. Node 26 also ran the checks locally during the Phase 10 audit, but 24 is the supported line. |
| PostgreSQL | 17 with pgvector 0.8 | Docker Compose provides `pgvector/pgvector:0.8.2-pg17-trixie`. The Phase 9–10 local checks ran on PostgreSQL 16.15 with pgvector 0.8.6 because Docker was unavailable. See [known limitations](KNOWN_LIMITATIONS.md). |
| Chrome or Edge | Current | Only for Playwright browser tests. |

## 1. Configure

```sh
cp .env.example .env            # PowerShell: Copy-Item .env.example .env
```

Set `JUDGE_DB_PASSWORD` to a disposable development password. Leave provider keys unset for offline work. Never put a credential in a `VITE_` variable: those are compiled into the browser bundle.

## 2. Install

```sh
python -m venv .venv
.venv/bin/python -m pip install -e "./backend[dev]"     # Windows: .venv\Scripts\python.exe
npm --prefix frontend ci
```

## 3. Database

```sh
docker compose -f infrastructure/compose.yaml up -d --wait db
scripts/dev.sh migrate                                    # Windows: .\scripts\dev.ps1 migrate
```

`migrate` only upgrades. It never downgrades or resets. If you already run PostgreSQL yourself, create a role that can create databases (the integration suite needs this) and install `vector`, then point `JUDGE_DB_*` at it.

## 4. Legal corpus (optional, needs network access to the official source)

```sh
python -m judge_api.legislation.cli ingest --all
python -m judge_api.rag.cli build-chunks
```

Without a corpus the workspace still runs. The system status reports *Degraded*, and runs can use `workflow_use_corpus=false`. Ingestion downloads only from the approved Queensland Legislation source and keeps the raw bytes. See [data/README.md](../data/README.md).

## 5. Check the environment

```sh
scripts/dev.sh doctor            # or: cd backend && python -m judge_api.doctor --json
```

The doctor is read-only. It reports Python and package versions, whether settings parse (a secret appears only as `set` or `unset`), git, the legislation archive, benchmark files, OpenAPI drift and Node, and, when the database answers, the PostgreSQL version, pgvector, migration head, corpus, retrieval and record counts. It exits 1 only when a check fails. Warnings, such as PostgreSQL older than 17, exit 0.

## 6. Run

```sh
scripts/dev.sh backend           # API on 127.0.0.1:8000 with reload
scripts/dev.sh frontend          # workspace on 127.0.0.1:5173
scripts/dev.sh demo              # Demo Mode instead: no backend, recorded fixtures
```

Open http://127.0.0.1:5173. The header must show **Connected** and **System: Operational** before you treat a run as a database-backed result. Demo Mode is labelled on every page and replays fixtures captured from the real backend.

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| Header shows *Degraded* | Open *Settings and status*. Usually there is no corpus, migrations are behind, or pgvector is missing. Run the doctor. |
| `/api/v1/ready` returns 503 | PostgreSQL is unreachable or the schema is not at head. Run `migrate`. |
| Vitest reports "failed to find the current suite" on Windows | The shell's working directory uses a lower-case drive letter (`c:\`), so Vitest loads twice. `scripts/dev.ps1` normalises the drive. Otherwise `Set-Location C:\...` first. |
| Settings error on startup | The doctor and the API name the invalid field without echoing its value. Fix `.env`. |
| Port 5432 in use | Change `JUDGE_DB_PORT` in `.env`. |
