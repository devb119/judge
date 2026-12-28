# Testing

This page lists every test layer, what it proves and what it does not, and the counts from the last full run in the Phase 10 audit (28 December 2026). Re-run the suites rather than relying on these numbers.

## Layers

| Layer | Command | Needs | Proves | Does not prove |
| --- | --- | --- | --- | --- |
| Backend lint and format | `ruff check .`, `ruff format --check .` (in `backend/`) | — | Style and import hygiene | Behaviour |
| Backend unit | `python -m pytest backend/tests/unit` | — | API contracts, agents, orchestration, safety rules, evaluation, statistics and metrics against known answers, verification challenges, doctor | PostgreSQL behaviour: these use the test-only in-memory store |
| OpenAPI contract | `python -m judge_api.openapi --output ../frontend/src/api/generated/openapi.json --check` | — | The committed schema matches the code | — |
| PostgreSQL integration | `python -m pytest backend/tests/integration` | A PostgreSQL role that can create databases and `vector` | Migrations up and down, triggers, immutability, leases, queue claiming, end-to-end runs, the evaluation pipeline and integrity rules | Behaviour of other PostgreSQL major versions than the one used |
| Frontend static | `npm run typecheck`, `lint`, `format:check` | — | Types and lint | Behaviour |
| Frontend unit | `npm run test` (Vitest) | — | Components, the API client, SSE handling, Demo backend rules | The real backend |
| Demo browser | `npm run test:e2e` | Chrome or Edge | The interface over recorded fixtures: every route renders, is labelled and makes no forbidden claims | **Not** a database or integration test |
| Connected browser | `npm run test:e2e:connected` | A running backend on 127.0.0.1:8000 with PostgreSQL | The real API, worker, SSE and report export, plus a 25-step route audit | Live model quality: runs use the mock provider |

Everything above runs offline with mock providers. No layer calls a paid API, and CI has no secrets.

## Phase 10 results (actual)

| Suite | Result | Environment |
| --- | --- | --- |
| Backend unit | 341 passed | Windows 11, Python 3.13 |
| Ruff check and format | Passed (159 files) | |
| OpenAPI drift check | No drift | |
| PostgreSQL integration | 18 passed | **Real server**: PostgreSQL 16.15 with pgvector 0.8.6, local. PostgreSQL 17 was not available (no Docker) and is unverified locally. CI targets PostgreSQL 17. |
| Frontend typecheck, lint, format | Passed | Node 26 |
| Vitest | 90 passed in 13 files | |
| Frontend builds (connected, demo) | Succeeded | |
| Playwright, demo project | 3 passed (smoke, journeys 1–13, route audit) | System Chrome |
| Playwright, connected project | 2 passed (mock run, 25-step audit) | System Chrome, local backend, PostgreSQL 16 |
| CI on GitHub | **Not run.** Nothing was pushed. The workflow steps were reproduced locally. | — |

Model verification: no live generation API was called. All agent and workflow tests use scripted providers or the mock provider. Embedding verification: no live embedding API was called. Retrieval measurements used lexical search and the deterministic mock embedding space. See [retrieval evaluation](RETRIEVAL_EVALUATION.md).

## Writing tests

- Add coverage when changing behaviour or fixing a regression. Never weaken an assertion to make a test pass.
- Keep unit tests independent of a live database. The in-memory store must match `PostgresStore` semantics. When you add a guard to one, add it to the other and test both. The Phase 10 delete-guard test is an example.
- Use fictional fixtures and scripted providers for agent and workflow tests.
- Label synthetic annotations as synthetic.
- Describe Demo Mode browser tests as interface tests.

## Known-answer validation

`test_evaluation_statistics.py` checks Krippendorff's alpha against a published example, weighted kappa against reference values, and Holm, exact McNemar and exact Wilcoxon against hand calculations. It also checks the tied-value Wilcoxon approximation and a cross-check against SciPy 1.18.1 (installed, so it ran rather than being skipped), the family-level permutation, the deterministic bootstrap, and the refusal of small samples. `test_retrieval_metrics_v2.py` checks nDCG, precision and R-precision on hand-computed rankings. `test_verification_challenges.py` injects 9 defects into otherwise valid submissions and 4 clean controls, and asserts which ones Verification detects (8 targeted, all detected, 0 false positives). One challenge, a misread provision, is documented as out of scope for automatic detection.
