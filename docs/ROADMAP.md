# Roadmap

1. **Project foundation — implemented.** Establish the monorepo, React shell, FastAPI service, health and info endpoints, tests, and development setup.
2. **Backend infrastructure — implemented.** Add PostgreSQL and pgvector, async connections and sessions, an Alembic extension migration, a database readiness endpoint, and a separate PostgreSQL integration suite.
3. **Queensland legislation ingestion — implemented.** Ingest and validate official XML for the three registered Acts, retain version history and source provenance, and expose read-only inspection endpoints.
4. **Legal RAG — implemented.** Add versioned chunks, exact, lexical, semantic and hybrid retrieval, source citations, and a 28-query benchmark. Live OpenAI comparison awaits authorised credentials.
5. **LLM provider and agents — implemented.** Run six independent CLI roles with versioned prompts, validated outputs, read-only tools, and evidence and citation checks. Verify the mock paths locally and the OpenAI SDK paths with stubs. Authorised live verification remains pending.
6. **Multi-agent courtroom orchestration — planned.** Use the standalone runner and explicit submission contracts to coordinate bounded stages with `asyncio`. Preserve disagreement, unresolved claims, source provenance, and failure information across handoffs.
7. **Case management — planned.** Define case and evidence models, access controls, and the lifecycle of records and simulation runs.
8. **Frontend integration — planned.** Build workflows for case review, simulation progress, and reports linked to evidence and legal sources.
9. **Research evaluation — planned.** Evaluate grounding, citation accuracy, reproducibility, and usefulness to expert reviewers. Document the results and limitations.
