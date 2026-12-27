# Roadmap

1. **Project foundation — implemented.** Establish the monorepo, React shell, FastAPI service, health and info endpoints, tests, and development setup.
2. **Backend infrastructure — planned.** Introduce PostgreSQL and pgvector, connection settings, initial migrations, and database integration checks. Establish a repeatable local database workflow and a database readiness check.
3. **Queensland legislation ingestion — planned.** Select authoritative sources, capture document versions and effective dates, and make ingestion repeatable with provenance and validation.
4. **Legal RAG — planned.** Add indexing and retrieval with source references, then evaluate retrieval and citation quality against a curated query set.
5. **LLM provider and agents — planned.** Define a provider-independent API and structured contracts for the prosecution, defence, evidence, legal research, judge, and verification roles.
6. **Multi-agent courtroom orchestration — planned.** Coordinate staged exchanges with `asyncio`, record outcomes and failures, and make disputed claims and unresolved questions available for review.
7. **Case management — planned.** Define case and evidence models, access controls, and the lifecycle of records and simulation runs.
8. **Frontend integration — planned.** Build workflows for case review, simulation progress, and reports linked to evidence and legal sources.
9. **Research evaluation — planned.** Evaluate grounding, citation accuracy, reproducibility, and usefulness to expert reviewers. Document the results and limitations.
