# JUDGE

JUDGE is a human-centred judicial decision support research project focused initially on Queensland, Australia. The project will explore how simulated adversarial proceedings and evidence-grounded reports can support human review. Judicial officers retain responsibility for decisions.

Phases 1 and 2 deliver a React application with a live backend status check, a versioned FastAPI service, and a PostgreSQL and pgvector foundation. See the [architecture](docs/ARCHITECTURE.md) and [roadmap](docs/ROADMAP.md) for planned work.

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
