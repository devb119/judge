# Scientific evaluation

Phase 9 adds a framework for controlled, reproducible experiments on the courtroom workflow. It is the `judge_api.evaluation` package, migration `0007_evaluation`, a CLI, an API under `/api/v1/evaluation` and the `/evaluation` pages in the research workspace. Experiments run through the existing workflow engine and run queue. There is no second orchestrator.

**Current evidence.** Every experiment so far used the offline mock provider. Those results validate the pipeline and say nothing about legal reasoning quality. No live experiment and no human evaluation has been run. See [the protocol](EXPERIMENTAL_PROTOCOL.md) for the questions, hypotheses and analysis plan, and [threats to validity](THREATS_TO_VALIDITY.md).

## Components

| Module | Purpose |
| --- | --- |
| `schemas.py`, `datasets.py` | Dataset contracts, loading, validation (family isolation, label leakage, authority provenance), fingerprints and freezing ([dataset guide](BENCHMARK_DATASET.md)) |
| `corpus.py` | Corpus snapshot and fingerprint; resolver for labelled authorities |
| `conditions.py` | Baseline and ablation conditions as `WorkflowConfig` values; isolation check |
| `spec.py`, `plan.py` | Experiment specification (`experiment-spec-1`, JSON or TOML), guards, observation plan, ordering, worst-case usage bound |
| `pricing.py` | Optional dated price table supplied by the operator; no prices are shipped |
| `manifest.py` | Software, database, dataset, corpus, prompt, provider and condition manifest |
| `service.py`, `scheduler.py` | Dry run, creation and a scheduler that queues runs through `runs/queue.py` within concurrency and budget, halts on fingerprint changes and never retries |
| `metrics.py`, `scoring.py` | Per-observation metrics ([definitions](METRIC_DEFINITIONS.md)) stored as immutable score sets |
| `statistics.py`, `agreement.py`, `analysis.py` | Descriptive statistics, paired inference, Holm correction, manipulation checks, evidence levels; inter-rater agreement |
| `exports.py`, `annotation.py` | Reproducibility bundles; blinded human-annotation packages ([human evaluation](HUMAN_EVALUATION.md)) |
| `comparability.py` | Reusable check of whether runs differ only in intended dimensions |
| `api.py`, `cli.py` | API router and command-line interface |

## Running an experiment

Experiment specifications live in `data/benchmarks/experiments/`:

| Specification | Size | Provider |
| --- | --- | --- |
| `pilot.json` | 5 cases × 3 profiles | mock |
| `ablation-smoke.json`, `ablation-smoke-2.json` | 2 cases × 6 conditions | mock |
| `robustness-smoke.json` | 4 cases × 2 profiles | mock |
| `live-main.toml` | 10 cases × 3 profiles × 3 repetitions = 90 | prepared, not run |
| `live-ablation.toml` | 80 | prepared, not run |
| `live-retrieval.toml` | 48 | prepared, not run |

```sh
cd backend
python -m judge_api.evaluation.cli datasets validate judge-dev 1.0.0 --corpus
python -m judge_api.evaluation.cli plan ../data/benchmarks/experiments/pilot.json
python -m judge_api.evaluation.cli run ../data/benchmarks/experiments/pilot.json
python -m judge_api.evaluation.cli status pilot-offline --observations
python -m judge_api.evaluation.cli score pilot-offline
python -m judge_api.evaluation.cli analyse pilot-offline
python -m judge_api.evaluation.cli export pilot-offline --out ../evaluation-output/pilot-offline
```

- `plan --offline` validates without the database.
- `run` and `resume` drive the scheduler in-process until the experiment finishes.
- `cancel` requests cancellation of queued and running runs.
- `exclude EXPERIMENT OBSERVATION --reason ... --decided-by ...` records a permanent exclusion.
- `--json` gives machine-readable output.

Exit codes are 0 (success), 1 (error), 2 (invalid input or validation errors), 3 (refused, for example a missing paid confirmation) and 4 (incomplete, for example a run stopped by `--max-seconds`).

### Live experiments

The live specifications name the placeholder model `REPLACE-WITH-AUTHORISED-MODEL` and have no pricing file, so their cost is reported as unknown. Running one requires all of the following:

- an authorised model name;
- remote generation enabled on the server;
- remote generation consent in the specification;
- the execution token (API) or `--token-verified` (CLI);
- an explicit paid confirmation: `--confirm-paid <spec_sha256>` on the CLI, or `confirm_paid_spec_sha256` in the start request.

The dry run for `live-main.toml` plans 90 observations with a worst case of 36 million input and 7.2 million output tokens. Nothing has been executed.

## Budget and failure rules

- **Budget.** Before each queue, the scheduler counts finished runs at their recorded usage and runs in flight at their caps. If the next run's worst case would exceed the experiment budget, it waits while runs are in flight and stops (`budget_exhausted`) when none are.
- **Concurrency.** At most `concurrency` observations are queued or running. Each observation has a unique idempotency key, so a restarted scheduler never starts the same run twice.
- **Retries.** Nothing is retried. Failed, interrupted and cancelled observations keep their status. Unscheduled observations become `not_run` with a reason. `stop_after_failures` halts scheduling after that many failures.
- **Fingerprints.** A changed dataset or corpus fingerprint halts the experiment.
- **Permissions.** Experiments use the same case classification and provider permission checks as ordinary runs. Benchmark cases are created as fictional cases, and research mode applies only to them. Ablations use only workflow settings that ordinary runs already accept and validate (rounds, assisted review, retrieval mode, budgets). No new engine switch was added, and no setting disables the mandatory reference, provenance, safety or output checks.

## API

All routes are under `/api/v1/evaluation` behind the same access boundary as cases and runs (loopback clients or the execution token):

- `GET /datasets`, `GET /datasets/{id}/{version}` (inputs only, no labels), `GET /conditions`;
- `POST /plan` (dry run);
- `POST /experiments`, `GET /experiments`, `GET /experiments/{id}` (with usage), `GET /experiments/{id}/observations`;
- `POST /experiments/{id}/start`, `POST /experiments/{id}/cancel`, `POST /experiments/{id}/observations/{oid}/exclusion`;
- `POST /experiments/{id}/score`, `GET /experiments/{id}/results`, `GET /experiments/{id}/export` (zip);
- `GET /experiments/{id}/annotations/agreement`;
- `POST /comparability`.

An in-process driver advances started experiments when `JUDGE_EVALUATION_SCHEDULER_ENABLED` is true. It never starts an experiment on its own. See [the API reference](API.md#scientific-evaluation).

## Workspace pages

| Route | Contents |
| --- | --- |
| `/evaluation` | Overview |
| `/evaluation/datasets`, `/evaluation/datasets/:datasetId` | Datasets, with draft status and representativeness shown |
| `/evaluation/experiments`, `/evaluation/experiments/new` | Experiment list; mock-only planning with a dry run (live experiments stay on the CLI) |
| `/evaluation/experiments/:experimentId` | Status, usage, every observation, start, cancel, score, export, exclusions |
| `/evaluation/experiments/:experimentId/results` | Evidence level, accounting, per-condition range charts, paired comparisons, manipulation checks, usage scatter |
| `/evaluation/annotations` | Annotation workflow and agreement, human and synthetic separate |

No page shows a winner, a rank or a confidence score. Demo Mode shows a read-only recording of the pilot captured from the connected backend (`backend/scripts/capture_evaluation_fixtures.py`) and refuses every write.

## Verification challenge suite (Part P)

`backend/tests/unit/test_verification_challenges.py` injects one defect at a time into real mock-agent outputs and checks the deterministic layer:

- **Detected (8 of 8 targeted defects):**
  - unknown evidence ID;
  - fabricated quotation;
  - evidence on both sides of a claim;
  - URL in a claim;
  - section mismatch;
  - authority outside the retrieved context;
  - source-linked claim without an authority;
  - unacknowledged contradicting evidence.

  Seven fail the run closed. The contradiction case is flagged without failing the run.
- **Controls:** four clean role runs, with no false invalid findings.
- **By design, not detected:** a wrong reading of a correctly cited provision. It passes identity checks and is left for human review.

These challenges were written for the suite. They test the deterministic checks and do not measure how well Verification detects substantive legal errors.

## Not implemented

- Optional LLM evaluator (Part T).
- `no-adversarial-parties` and enhanced self-review ablations, for the reasons given in [the protocol](EXPERIMENTAL_PROTOCOL.md#conditions).
- Human evaluation (the tooling is ready).
