# JUDGE

JUDGE is a human-centred judicial decision support research project focused initially on Queensland, Australia. The project will explore how simulated adversarial proceedings and evidence-grounded reports can support human review. Judicial officers retain responsibility for decisions.

Phase 1 delivers a React application with a live backend status check, a versioned FastAPI service, development tooling, and optional container support. See the [architecture](docs/ARCHITECTURE.md) and [roadmap](docs/ROADMAP.md) for planned work.

## Local development

Use Node.js 24 LTS (24.15 or newer within that release line) with npm and Python 3.13 for the documented setup. Run commands from the repository root. The default configuration works without an `.env` file. To customise it, copy `.env.example` to `.env` (`Copy-Item .env.example .env` in PowerShell or `cp .env.example .env` in a POSIX shell).

Install dependencies:

```sh
npm --prefix frontend ci
python -m venv .venv
```

Activate the Python environment with `source .venv/bin/activate` on macOS or Linux, or `.\.venv\Scripts\Activate.ps1` in PowerShell. If PowerShell restricts script execution, use `.\.venv\Scripts\python.exe` in place of `python` below. Use `npm.cmd` in PowerShell if the `npm` script shim is restricted.

```sh
python -m pip install -e "./backend[dev]"
```

Start the backend and frontend in separate terminals. Use the virtual environment in the backend terminal.

```sh
python -m uvicorn judge_api.main:create_app --factory --reload --reload-dir backend --port 8000
```

```sh
npm --prefix frontend run dev
```

Open [the app](http://localhost:5173). System status should show **Backend connected**. The backend serves [health](http://127.0.0.1:8000/api/v1/health), [service info](http://127.0.0.1:8000/api/v1/info), and [OpenAPI documentation](http://127.0.0.1:8000/docs). Health reports `{"status":"ok"}` when the process can serve requests. Info returns the project name, package version, API version, jurisdiction, and research purpose.

The browser defaults to `/api/v1`, and Vite proxies `/api` to `JUDGE_DEV_API_TARGET` (default `http://127.0.0.1:8000`). For a separately hosted API, set `VITE_API_BASE_URL` to its absolute base URL ending in `/api/v1`, and set `JUDGE_CORS_ORIGINS` to a JSON array containing the frontend origins. Vite exposes `VITE_` variables to the browser at build time. If serving the production bundle with the relative base URL, route `/api` to the backend at the frontend's host. Restart the dev servers after editing `.env`.

## Checks

```sh
npm --prefix frontend run test
npm --prefix frontend run lint
npm --prefix frontend run format:check
npm --prefix frontend run build
python -m pytest backend
python -m ruff check backend
python -m ruff format --check backend
```

## Containers

With Docker and Compose 2.24 or later, start both services from the repository root:

```sh
docker compose -f infrastructure/compose.yaml up --build
```

The frontend and backend use the same localhost URLs as local development. The frontend container proxies API requests to the backend container. Rebuild after source edits. To stop and remove the development containers, run `docker compose -f infrastructure/compose.yaml down`.
