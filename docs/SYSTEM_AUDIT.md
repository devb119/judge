# System audit (Phase 10)

Audit date: 28 December 2026. Scope: the backend, the frontend, the database, the corpus and retrieval, providers, agents and prompts, orchestration, research safeguards, the Phase 9 evaluation framework, developer experience, containers, security and CI. The audit was done on one Windows 11 workstation with PostgreSQL 16.15, pgvector 0.8.6, Python 3.13, Node 26 and system Chrome. No paid API was called, and nothing was pushed or deployed.

## Severity scale

| Level | Meaning |
| --- | --- |
| P0 | Breaks a research safeguard, leaks a credential or confidential material, or corrupts records. Fix before any use. |
| P1 | Produces wrong research results or loses data under normal use. Fix before research use. |
| P2 | Wrong behaviour in a reachable path, a misleading output, or a test that does not test what it claims. |
| P3 | Hardening, usability, documentation, or a limitation to state. |

## Summary

| Severity | Found | Fixed | Open |
| --- | --- | --- | --- |
| P0 | 0 | — | 0 |
| P1 | 0 | — | 0 |
| P2 | 6 | 6 | 0 |
| P3 | 12 | 2 | 10 (documented; most need a decision or resources outside this audit) |

No P0 or P1 defect was found. That covers only the areas audited with the evidence below. It is not proof that none exists.

## Findings

Each finding records the component, the evidence, the root cause, the fix, how the fix was verified, and its status.

### A-01 (P2) A Phase 9 ablation had no effect on the workflow

- **Component:** `evaluation/conditions.py`, condition `jc-reduced-executions`.
- **Evidence:** In `ablation-smoke-offline` (12 runs, mock provider), the reduced-execution condition recorded the same 12 agent executions as the full Judge-centric condition. The cap was 12, and a full mock run uses 12.
- **Root cause:** The cap was set without checking it against the observed baseline usage. The analysis had no check that an ablation changed anything.
- **Fix:** Cap lowered to 10, with a comment explaining why. Analysis `analysis-1.1` adds manipulation checks: for each ablation it compares the recorded workflow facts (executions, stages, rounds, clarifications, retrieval mode) with the paired baseline and flags any ablation that changed nothing. The CLI prints a warning, and `summary.md` has an "Ablation manipulation checks" section.
- **Verification:** Unit tests for the manipulation check and the cap. `ablation-smoke-offline-2` (12 runs on PostgreSQL 16): all 5 ablations changed the workflow on 2 of 2 pairs. The rerun of the original smoke flags the old cap as ineffective.
- **Status:** Fixed. The original experiment record is kept unchanged and labelled by its analysis version.

### A-02 (P2) Experiment export could write outside the repository

- **Component:** `evaluation/cli.py`, `export --out`.
- **Evidence:** `--out evaluation-output/x` wrote to `C:\Dan\Workspace\personal\evaluation-output\x`, the parent of the repository.
- **Root cause:** A relative `--out` was resolved against `REPOSITORY_ROOT.parent` rather than the working directory.
- **Fix:** `--out` resolves against the current directory, and the unused import was removed. The two misplaced export directories were moved into `evaluation-output/`, which is git-ignored.
- **Verification:** Re-exported three experiments to the expected paths.
- **Status:** Fixed.

### A-03 (P2, security) Settings validation errors echoed secret values

- **Component:** `settings.py`, plus every entry point that builds `Settings`.
- **Evidence:** Setting a too-short `JUDGE_EXECUTION_TOKEN` raised a Pydantic `ValidationError` whose message contained the token.
- **Root cause:** Pydantic includes `input_value` in errors by default.
- **Fix:** `hide_input_in_errors=True` in the settings `model_config`. The doctor catches `ValidationError` and reports field names only.
- **Verification:** `test_doctor.py::test_settings_errors_never_echo_values` and `test_invalid_settings_fail_without_echo`.
- **Status:** Fixed.

### A-04 (P2) Deleting a case used by an experiment returned a raw database error, and the test double disagreed

- **Component:** `persistence/postgres.py::delete_case`, `tests/unit/memory_store.py`.
- **Evidence:** In PostgreSQL the foreign key from `evaluation_observations` refused the delete with an `IntegrityError` (HTTP 500). The in-memory store deleted the case, so unit tests could not see the difference.
- **Root cause:** Migration 0007 added the references, but the store method was not updated.
- **Fix:** `delete_case` checks for evaluation references first and raises `Conflict("evaluation_record")` (HTTP 409). The memory store applies the same rule through an `evaluation_references` hook, so the two stores now match.
- **Verification:** Unit test `test_case_used_by_an_experiment_cannot_be_deleted` (409 `evaluation_record`). PostgreSQL integration test (see A-06).
- **Status:** Fixed.

### A-05 (P2) Dataset freezing did not enforce validation

- **Component:** `evaluation/datasets.py::freeze`.
- **Evidence:** `freeze()` hashed and froze a dataset even when `validate()` reported errors, including a case that exposed a label field to agents.
- **Fix:** `freeze()` runs `validate()` and raises `DatasetError` on any error.
- **Verification:** Assertions added to the label-leak test in `test_evaluation_core.py`.
- **Status:** Fixed.

### A-06 (P2, test) An integration test passed for the wrong reason

- **Component:** `tests/integration/test_evaluation_postgres.py`.
- **Evidence:** The test asserted only that deleting a referenced case raised `Conflict`. Tightening it to check the code produced `not_archived`, not `evaluation_record`: the case was refused because it was not archived, and the evaluation guard was never reached.
- **Fix:** The test archives the case first and asserts `code == "evaluation_record"`.
- **Verification:** Integration suite: 18 passed on a real PostgreSQL 16.15 server.
- **Status:** Fixed.

### A-07 (P3) A missing price was treated as zero cost

- **Component:** `orchestration/budgets.py::price`.
- **Evidence:** `price(usage, None)` returned `0.0`, so an unknown price would appear free.
- **Fix:** It raises `ValueError`. Callers already treat missing pricing as unknown, and none relied on the old value.
- **Verification:** Full unit suite.
- **Status:** Fixed.

### A-08 (P3) The CI plan loop could fail on an empty glob

- **Component:** `.github/workflows/ci.yml`.
- **Evidence:** Without `nullglob`, bash passes an unmatched `*.toml` through as a literal path. The step passes today only because three TOML files exist.
- **Fix:** `shopt -s nullglob`.
- **Verification:** The loop was reproduced locally: all 7 specifications plan with exit 0.
- **Status:** Fixed. CI itself has not run, because nothing was pushed.

### A-09 (P3) Token caps can be exceeded by one call

- **Component:** Orchestration budgets.
- **Evidence:** Reservations use pre-call estimates. A call that returns more output than estimated can overshoot the token cap once before the run stops.
- **Root cause:** By design: provider usage is known only after the call.
- **Status:** Open, documented in [known limitations](KNOWN_LIMITATIONS.md). Paid experiments also carry a worst-case dry-run bound.

### A-10 (P3) The CLI exits 0 for a halted experiment

- **Component:** `evaluation/cli.py run`.
- **Evidence:** An experiment halted by a budget stop or a corpus change reports `halted` but exits 0. Only `incomplete` maps to exit 4.
- **Status:** Open. Changing exit codes is a contract change for scripts, so it is left for a deliberate decision. The status and note are printed.

### A-11 (P3) The results page is very long

- **Component:** `features/evaluation/ResultsPage.tsx`.
- **Evidence:** The pilot's results page renders a paired-comparison row for every metric and condition pair, about 8,700 px tall at 1280 px wide (`docs/screenshots/connected-results.png`).
- **Status:** Open. Proposal: show the primary family first and collapse secondary metrics. All rows must stay available, because silently hiding observations or metrics is not allowed.

### A-12 (P3) The mock single-agent profile produces no claims

- **Component:** Mock provider fixtures.
- **Evidence:** Single-agent pilot rows have empty claim-based metrics.
- **Status:** Open, documented. Mock results are labelled engineering validation and are not compared for quality.

### A-13 (P3) PostgreSQL 17 is not verified locally

- **Evidence:** Docker is unavailable on the audit machine. Everything ran on PostgreSQL 16.15. CI and Compose target `pgvector/pgvector:0.8.2-pg17-trixie`.
- **Status:** Open. The doctor warns below 17. Run the integration suite on 17 (CI, or a local install) before claiming it.

### A-14 (P3) Dependency vulnerability audit not run

- **Evidence:** `npm audit` and `pip-audit` send the dependency list to external services. That was not authorised.
- **Status:** Open, needs authorisation. A static review was done instead (see [security](SECURITY.md)).

### A-15 (P3) Historical retrieval benchmark not runnable on the main database

- **Evidence:** The Phase 5 benchmark needs the Evidence Act version valid from 1 July 2026. The main database holds only current versions, and the benchmark refuses rather than substituting the current version, which is correct.
- **Action:** Run in a temporary cloned database with the official reprint ingested. v1 metrics reproduced Phase 5 exactly. The clone was dropped afterwards, and the main corpus is unchanged.
- **Status:** Open. Ingesting the historical version into the main corpus is the owner's decision.

### A-16 (P3) Containers run as root

- **Component:** `backend/Dockerfile`, `frontend/Dockerfile`.
- **Evidence:** Neither file sets `USER`. Compose binds every port to 127.0.0.1, requires `JUDGE_DB_PASSWORD`, and the `.dockerignore` files exclude `.env*`.
- **Status:** Open, low risk for local development images. Add a non-root user before any shared deployment.

### A-17 (P3, information) The demo bundle chunk ships in the connected build

- **Evidence:** `dist/assets/demoBackend-*.js` is 2.8 MB (317 kB gzipped). It is loaded only through dynamic `import()` when the mode is `demo`. In Connected Mode it is emitted but never fetched.
- **Status:** Accepted. Its contents are fictional fixtures captured from the real backend.

### A-18 (P3, documentation) Node version

- **Evidence:** The README requires Node 24 LTS. The audit machine has Node 26, and every frontend check passed on it.
- **Status:** Documented in [local setup](LOCAL_SETUP.md). 24 remains the supported line, and CI uses it.

## Verification performed

| Area | What was done | Result |
| --- | --- | --- |
| Database | Migrations 0001→0007 on fresh databases; upgrade from 0006 with records; downgrade refused while evaluation data exists; trigger and immutability bypass attempts (UPDATE or DELETE on experiments, observations, score sets and referenced runs) | 18 integration tests passed on a real PostgreSQL 16.15 server. Temporary databases only; the main `judge` database was backed up before 0007. |
| Corpus and retrieval | Doctor corpus check (3 Acts, 4,532 chunks, fingerprint `dca16f62…0e09`). Retrieval benchmark in a temporary clone. | v1 reproduced Phase 5 exactly (lexical Recall@5 0.8478, Recall@10 0.9130, MRR 0.6961). Citations 161/161 correct, 0 wrong-version hits. Results kept in `data/benchmarks/retrieval-results/` next to earlier runs. |
| Providers | Unknown pricing raises (A-07); the scheduler never retries paid calls; paid start needs the token and the specification SHA-256 | Unit tests. No live provider calls. |
| Agents and prompts | No prompt text changed in Phase 10, so no prompt version bump was needed. Historical experiment manifests keep their prompt hashes. | — |
| Orchestration and safety | 9 injected Verification challenges plus 4 clean controls; bypass attempts on classification, remote consent and the token | 8 of 8 targeted defects detected, 0 false positives (`test_verification_challenges.py`). Permission tests pass. |
| Evaluation | Offline pilot (15/15), two ablation smokes (12/12 each) and a robustness smoke (8 runs), all on PostgreSQL 16 with the mock provider; scored and exported, failures included | Recorded in [reproducibility](REPRODUCIBILITY.md). Mock scores are engineering validation only. |
| Metrics | Known-answer and SciPy cross-check tests | Pass (see [testing](TESTING.md)). |
| API | OpenAPI regenerated and checked; every evaluation route behind `require_access` | No drift. |
| Frontend | Every route in both modes; status text; forbidden-claim checks (winner, verified, guilt or numerical likelihood badges) | Demo audit and connected audit pass; screenshots in `docs/screenshots/`, named `demo-*` and `connected-*`. |
| Demo Mode integrity | Evaluation routes read-only (writes return 403 `demo_read_only`); fixtures captured from the real backend with a path and key scan; replay provenance labelled | Vitest and Playwright pass. |
| Developer experience | `scripts/dev.ps1`, `scripts/dev.sh`, `python -m judge_api.doctor` | Run on Windows (PowerShell and Git Bash). Not run on Linux or macOS. |
| Containers | Static review (Docker unavailable) | See A-16 and A-17. Not built or run. |
| CI | Every CI step reproduced locally | GitHub Actions not run. |

## Performance (measured, not optimised)

Measured on the audit workstation against the local backend (uvicorn, one process, no reload) and PostgreSQL 16, with 6 sequential requests per endpoint after warm-up. These are single-user figures, not load tests, and no optimisation was made.

| Endpoint | Median latency |
| --- | --- |
| `GET /health` | 1.8 ms |
| `GET /ready` | 4.7 ms |
| `GET /system/status` | 15.5 ms |
| `GET /cases?limit=50`, `GET /runs?limit=50` | 6–7 ms |
| `GET /runs/{id}`, `/events?limit=500`, `/report` | 6–7 ms |
| `POST /retrieval/search` (lexical, top 10) | 65 ms |
| `POST /retrieval/search` (semantic or hybrid requested) | 52 ms, a **lexical fallback**: no embedding provider is configured, and the response says so |
| `GET /evaluation/datasets` | 16 ms |
| `GET /evaluation/experiments/{id}` and `/results` | 11–14 ms |

A Judge-centric mock run (12 executions, 12 tool calls) took 568 ms of workflow time. The connected Playwright audit, including two runs, took about 10 s. Frontend bundle: main chunk 392 kB (124 kB gzipped).

## Phase 9 completion check

Phase 9 parts are implemented except those listed here, with the reason for each:

- **AC (live experiments):** Configurations are prepared and dry-run only. Executing them needs explicit authorisation and credentials.
- **S (human annotation):** The tooling exists, but no human evaluation has taken place. No reviewer identities or annotations were invented, and the test annotations are labelled synthetic.
- **T (LLM evaluator):** Optional, and not implemented (see [human evaluation](HUMAN_EVALUATION.md)). Running one would need a paid provider and authorisation. The annotation store already keeps synthetic or model ratings apart from human ratings.
- **G (two ablations):** `no-adversarial-parties` and enhanced self-review are not provided, for the reasons in [the protocol](EXPERIMENTAL_PROTOCOL.md#conditions).
- **A4 (PostgreSQL 17):** See A-13.

See [research readiness](RESEARCH_READINESS.md) for the status of each item.
