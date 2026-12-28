#!/usr/bin/env bash
# Developer tasks for Linux and macOS. Every task is non-destructive: none
# resets a database, deletes data or calls a paid provider.
#
#   scripts/dev.sh doctor        check the environment (read-only)
#   scripts/dev.sh backend       run the API with reload on 127.0.0.1:8000
#   scripts/dev.sh frontend      run the Vite dev server on 127.0.0.1:5173
#   scripts/dev.sh demo          run the frontend in Demo Mode (no backend)
#   scripts/dev.sh migrate       apply Alembic migrations (upgrade only)
#   scripts/dev.sh check         lint, format check, unit tests, contract check
#   scripts/dev.sh test-e2e      Playwright journeys against the Demo build
#   scripts/dev.sh test-connected  Playwright journey against a running backend
#   scripts/dev.sh integration   PostgreSQL integration suite (creates and
#                                drops its own temporary databases)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ -x "$ROOT/.venv/bin/python" ]]; then
  PY="$ROOT/.venv/bin/python"
elif [[ -x "$ROOT/.venv/Scripts/python.exe" ]]; then
  PY="$ROOT/.venv/Scripts/python.exe"
else
  echo "No virtual environment in .venv. Create one: python3.13 -m venv .venv" >&2
  exit 2
fi

task="${1:-help}"
case "$task" in
  doctor)
    (cd backend && "$PY" -m judge_api.doctor "${@:2}")
    ;;
  backend)
    "$PY" -m uvicorn judge_api.main:create_app --factory --reload \
      --reload-dir backend --host 127.0.0.1 --port 8000
    ;;
  frontend)
    npm --prefix frontend run dev
    ;;
  demo)
    npm --prefix frontend run dev:demo
    ;;
  migrate)
    "$PY" -m alembic -c backend/alembic.ini upgrade head
    "$PY" -m alembic -c backend/alembic.ini current
    ;;
  check)
    (cd backend && "$PY" -m ruff check . && "$PY" -m ruff format --check .)
    (cd backend && "$PY" -m judge_api.openapi \
      --output ../frontend/src/api/generated/openapi.json --check)
    "$PY" -m pytest backend/tests/unit -q
    npm --prefix frontend run typecheck
    npm --prefix frontend run lint
    npm --prefix frontend run format:check
    npm --prefix frontend run test
    ;;
  test-e2e)
    npm --prefix frontend run test:e2e
    ;;
  test-connected)
    npm --prefix frontend run test:e2e:connected
    ;;
  integration)
    "$PY" -m pytest backend/tests/integration -q
    ;;
  help|*)
    sed -n '2,14p' "$0"
    ;;
esac
