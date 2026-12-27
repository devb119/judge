# Architecture

## Implemented in Phase 1

The monorepo contains independently runnable applications in the root-level `frontend/` and `backend/` directories. The React shell fetches `/api/v1/health` through a reusable TypeScript client, validates the response, and presents a connection status with a retry control. For local and Compose development, Vite forwards `/api` to FastAPI. The browser can also use a configured absolute API base URL with an explicit CORS allowlist on the backend.

FastAPI exposes a liveness endpoint and a service metadata endpoint under `/api/v1`, with Pydantic response models and generated OpenAPI documentation. The application factory registers routes and CORS and sets up startup and shutdown logging. Pydantic settings read the root `.env` in the source checkout and support overrides through process environment variables.

## Planned architecture

| Area | Planned responsibility |
| --- | --- |
| Backend infrastructure | PostgreSQL with pgvector, schema migrations, and database integration tests. |
| Queensland legal sources | Acquire and version legislation, preserve source provenance, and track effective dates and processing history. |
| Retrieval | Retrieve relevant legal passages and carry source identifiers and citations through to downstream consumers. |
| LLM integration | Use a provider-independent API with typed inputs and outputs. Define roles for prosecution, defence, evidence, legal research, judicial analysis, and verification. |
| Courtroom orchestration | Coordinate staged exchanges with Python and `asyncio`, retain an auditable record, and surface disagreement and unresolved evidence questions. |
| Case management and interface | Handle case materials, review permissions, simulation history, and reports that let people inspect the supporting sources. |
| Evaluation | Measure retrieval quality, evidence and citation accuracy, and the usefulness of reports to human reviewers. |

Reports are intended to support review by people. Future designs should preserve the distinction between source material, agent claims, and verified findings, and record the provenance needed to trace each result.
