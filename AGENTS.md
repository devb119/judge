# Development guide

## Architecture

- Keep the React and FastAPI applications independently runnable in the root-level `frontend/` and `backend/` directories. Use the FastAPI OpenAPI schema as the public API contract and put versioned routes under `/api/v1`.
- Use Pydantic settings for backend configuration and the frontend API client for browser requests. Keep `.env.example` current and use environment variables for deployment-specific configuration. Keep credentials out of tracked files and browser-visible `VITE_` variables.
- Keep runtime dependencies and development extras in `backend/pyproject.toml`. Commit the frontend npm lockfile with dependency changes and use `npm ci` for clean installs.
- Manage database connections with SQLAlchemy async sessions and schema changes with Alembic revisions in `backend/judge_api/migrations/`. Keep each session request-scoped and have its caller own transaction commits.
- Keep `/api/v1/health` independent of PostgreSQL. Use `/api/v1/ready` for database connectivity, Alembic heads, and pgvector checks. Keep connection details out of public responses.
- Trigger legislation ingestion through the CLI. Restrict downloads to the approved official source, preserve raw bytes and licensing, and publish each parsed version in one database transaction.
- Keep legal validity dates distinct from retrieval and download dates. Use the official version identifier and a version-scoped hierarchy. Treat unsupported markup as a validation error and keep unknown metadata null.
- Use `data/` for fixture and source documentation as needed. Keep private case material, credentials, downloaded corpora, and generated indexes outside version control.

## Conventions and testing

- Use typed request and response models in Python and explicit TypeScript types at API boundaries. Validate external data at the point of use. Prefer small modules with a clear runtime purpose.
- Keep the interface accessible with semantic HTML, keyboard navigation, and status text. Use the existing Tailwind setup for styling.
- Use Ruff for Python linting and formatting and ESLint and Prettier for the frontend. Use Pytest for endpoint contracts and Vitest for UI behaviour. Add coverage when changing behaviour or fixing a regression.
- Run the checks in the [README](README.md#tests-and-checks) for affected applications. Verify the browser health check when changing frontend and backend integration.
- Keep backend unit tests independent of a live database. Run the separate PostgreSQL suite when changing migrations or database integration, and report whether it ran against a real server.

## Research constraints

- Design for human review and keep responsibility for decisions with judicial officers. Keep research outputs traceable to sources and make limitations visible as those capabilities are introduced.
- Follow the agreed phase scope. Phase 3 covers Queensland legislation ingestion and inspection. Embeddings, retrieval, LLM providers, agents, simulation, and case management are roadmap work.
