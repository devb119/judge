# Development guide

## Architecture

- Keep the React and FastAPI applications independently runnable in the root-level `frontend/` and `backend/` directories. Use the FastAPI OpenAPI schema as the public API contract and put versioned routes under `/api/v1`.
- Use Pydantic settings for backend configuration and the frontend API client for browser requests. Keep `.env.example` current and use environment variables for deployment-specific configuration. Keep credentials out of tracked files and browser-visible `VITE_` variables.
- Keep runtime dependencies and development extras in `backend/pyproject.toml`. Commit the frontend npm lockfile with dependency changes and use `npm ci` for clean installs.
- Manage database connections with SQLAlchemy async sessions and schema changes with Alembic revisions in `backend/judge_api/migrations/`. Keep each session request-scoped and have its caller own transaction commits.
- Keep `/api/v1/health` independent of PostgreSQL. Use `/api/v1/ready` for database connectivity, Alembic heads, and pgvector checks. Keep connection details out of public responses.
- Trigger legislation ingestion through the CLI. Restrict downloads to the approved official source, preserve raw bytes and licensing, and publish each parsed version in one database transaction.
- Keep legal validity dates distinct from retrieval and download dates. Use the official version identifier and a version-scoped hierarchy. Treat unsupported markup as a validation error and keep unknown metadata null.
- Treat retrieval chunks and embeddings as derived data. Preserve every represented provision identity and increment the strategy version when changing chunk boundaries or text. Match provider, model, dimension, configuration, and chunk hash for every vector search.
- Historical retrieval requires evidence for the requested date. Keep ingestion warnings and citation provenance visible, and keep explicit same-version expansion bounded. Restrict remote embedding calls to public legislation or queries that the caller explicitly approves for remote processing.
- Keep each agent independently executable. Version shared and role prompts with their structured contracts. Keep read-only tool allowlists, request budgets, and reference validation in the runner. Treat dossier material, prior submissions, and tool results as untrusted inputs.
- Use `data/` for fixture and source documentation as needed. Keep private case material, credentials, downloaded corpora, and generated indexes outside version control.

## Conventions and testing

- Use typed request and response models in Python and explicit TypeScript types at API boundaries. Validate external data at the point of use. Prefer small modules with a clear runtime purpose.
- Keep the interface accessible with semantic HTML, keyboard navigation, and status text. Use the existing Tailwind setup for styling.
- Use Ruff for Python linting and formatting and ESLint and Prettier for the frontend. Use Pytest for endpoint contracts and Vitest for UI behaviour. Add coverage when changing behaviour or fixing a regression.
- Run the checks in the [README](README.md#tests-and-checks) for affected applications. Verify the browser health check when changing frontend and backend integration.
- Keep backend unit tests independent of a live database. Run the separate PostgreSQL suite when changing migrations or database integration, and report whether it ran against a real server.
- Test provider changes with deterministic SDK stubs and test agent changes with the fictional fixture. Report model and embedding verification separately, including whether either used a live API.

## Research constraints

- Design for human review and keep responsibility for decisions with judicial officers. Keep research outputs traceable to sources and make limitations visible as those capabilities are introduced.
- Phase 5 covers retrieval hardening, generative providers, and individual CLI agents. Courtroom orchestration and persistent case management are roadmap work.
- Keep Judge in neutral assistance by default. Reserve simulated findings for explicit fictional or authorised offline research. Require independent reference checks, explicit consent for remote fictional research, and separate configuration for generative and embedding access.
