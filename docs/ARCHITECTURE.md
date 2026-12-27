# Architecture

## Implemented in Phase 1

The monorepo contains independently runnable applications in the root-level `frontend/` and `backend/` directories. The React shell fetches `/api/v1/health` through a reusable TypeScript client, validates the response, and presents a connection status with a retry control. For local and Compose development, Vite forwards `/api` to FastAPI. The browser can also use a configured absolute API base URL with an explicit CORS allowlist on the backend.

FastAPI exposes a liveness endpoint and a service metadata endpoint under `/api/v1`, with Pydantic response models and generated OpenAPI documentation. The application factory registers routes and CORS and sets up startup and shutdown logging. Pydantic settings read the root `.env` in the source checkout and support overrides through process environment variables.

## Implemented in Phase 2

PostgreSQL 17 runs with pgvector 0.8.2 and a named Compose volume. The database's published port binds to localhost for host-side development. The Compose migration service applies Alembic revisions before the API starts. Developers can also run those revisions with the host virtual environment. The initial revision owns the `vector` extension. Application tables and embedding dimensions are deferred.

The FastAPI lifespan owns one lazy SQLAlchemy async engine per application instance and disposes it at shutdown. The `asyncpg` driver has bounded connection and command waits. FastAPI provides request-scoped sessions and callers control commits. Readiness checks database connectivity, verifies that the database's Alembic revisions match the packaged migration heads, and checks whether PostgreSQL has installed `vector`. The liveness endpoint and frontend status are independent of readiness.

## Implemented in Phase 3

The legislation CLI uses a packaged TOML registry with three approved Queensland Acts. It retrieves the official whole-Act XML or accepts a manually saved export, validates the QuILLS structure, and archives the original bytes by SHA-256. The parser retains the document hierarchy and order, version metadata, native anchors, definitions, and explicit same-document links. It separates examples and penalties into rows and excludes identified editorial material. Unsupported operative elements fail validation.

Alembic revision `0002_legislation_corpus` adds four tables. `legal_documents` holds stable document IDs and official identities. `legal_document_versions` holds validity dates, download and retrieval provenance, hashes, archive references, and warnings. `legal_provisions` stores each version's ordered hierarchy, with a foreign key to the parent within the same version. `legislation_ingestion_runs` records each Act attempt and links successful attempts to their published version. A database transaction publishes the document, version, and provisions together after validation.

Version identity uses the official descriptor ID when present, the source-stated validity start otherwise, and a digest of the structured provisions when both fields are missing. Re-imports leave the original version unchanged. Conflicting content for an existing verified identity is rejected for review. Retrieval time and the date selected in a point-in-time URL do not establish validity dates. Missing dates stay null.

The paginated read-only API returns the corpus, version history, and ordered provisions under `/api/v1/legislation`. Original files stay on the host filesystem. See the [source and archive guide](../data/README.md) for verification results and coverage limits.

## Implemented in Phase 4

Alembic revision `0003_legal_retrieval` adds the retrieval index alongside the Phase 3 corpus. Deterministic chunks group sections and meaningful descendants, retain the schedule hierarchy, and link to the versioned source rows. Definitions and examples, notes, and penalties receive separate chunk categories. Long sections split by child boundaries and can repeat a short lead-in. The passage uses the stored provision text and can differ from the XML's layout or its interleaving of parent and child text.

Exact lookup uses the original corpus and distinguishes sections from schedule clauses. Full-text search ranks a weighted PostgreSQL `tsvector` with a GIN index. Semantic search uses exact pgvector cosine distance after corpus and vector-space filtering. Hybrid search applies reciprocal rank fusion. Non-operative rows are available through explicit status filters for exact and lexical retrieval. They are excluded from normal searches and embedding workloads. Context expansion uses compatible same-version references and a bounded excerpt budget.

Index builds are identified by version and strategy. Embeddings also require matching provider, model, dimension, configuration, and chunk content hash. The indexer commits completed batches and resumes missing or stale rows. The status endpoint reports index coverage. Remote API calls require explicit opt-in and the OpenAI provider uses the official SDK. Lexical search and normal startup work without credentials.

Temporal selection keeps effective dates, source selection dates, download dates, and retrieval timestamps distinct. An unknown end date never supplies continuing coverage. The API returns an uncertainty warning for missing or ambiguous historical coverage, preserves ingestion warnings, and identifies the strategy used. The retrieval APIs return excerpts and source metadata for human review.

## Implemented in Phase 5

Retrieval stores source segments with their own version and provision paths. The index retains different passages under the same section and skips redundant chunks covered by earlier results. Bounded hierarchy pagination supports inspecting the full versioned provision after a clipped exact preview. Typed coverage notices describe absent legislation, unknown temporal coverage, ambiguity, index gaps, and unconfirmed topical relevance.

The standalone runner accepts an in-memory dossier and optionally supplied submissions. Each role uses its own schema and versioned instructions in `backend/judge_api/agents/prompts/`, with grounding rules shared across roles. The provider contract carries instructions, input messages, schemas, bounded tool calls, execution status, and usage. The OpenAI adapter uses native structured output and function calling with storage disabled for requests. The mock adapter runs a deterministic fixture program. [OpenAI function calling](https://developers.openai.com/api/docs/guides/function-calling)

| Role | Callable tools | Output emphasis |
| --- | --- | --- |
| Evidence | List and read dossier evidence | Sourced facts, allegations, inconsistencies, and review questions |
| Legal Research | Search statutes, resolve exact references, and page through related provisions | Versioned authorities, qualifications, temporal coverage, and gaps |
| Prosecution | Evidence and legislation tools | Research submission mapping evidence to alleged elements and their weaknesses |
| Defence | Evidence and legislation tools | Independent research submission, contrary evidence, and alternative readings |
| Judge | Evidence and legislation tools | Neutral comparison and unresolved issues, with separately enabled research findings |
| Verification | Deterministic local corpus resolution | Evidence ID, version, path, and quotation checks plus optional advisory observations |

Evidence facts reference stable dossier IDs. Corpus authorities bind IDs to a specific stored version and provision path. Source URLs come from the corpus. Generated claims, quotations, unresolved issues, and verification results have separate fields. The runner rejects invented references and mismatched quotes and retains unsupported claims with explicit labels. Each role has a read-only allowlist and limits on tool calls, context, time, and output. The application gives the model dossier items, prior submissions, and retrieved data as untrusted inputs. These controls protect the execution boundary. Human review is required to detect unsupported interpretations, misleading paraphrases, or omitted qualifications.

Verification independently resolves supplied locators where the local corpus permits it. Its optional model review has no callable tools and leaves deterministic findings intact. Judge uses neutral assistance by default. Simulated findings require explicit research mode and eligible dossiers. OpenAI CLI generation additionally requires public fictional data and explicit consent. Generative and embedding configuration and authorisation are separate.

## Planned architecture

| Area | Planned responsibility |
| --- | --- |
| Courtroom orchestration | Coordinate staged exchanges with Python and `asyncio`, retain an auditable record, and surface disagreement and unresolved evidence questions. |
| Case management and interface | Handle case materials, review permissions, simulation history, and reports that let people inspect the supporting sources. |
| Evaluation | Measure retrieval quality, evidence and citation accuracy, and the usefulness of reports to human reviewers. |

Reports are intended to support review by people. Future designs should preserve the distinction between source material, agent claims, and verified findings, and record the provenance needed to trace each result.
