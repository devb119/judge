# Reproducibility

JUDGE records enough to identify exactly what was run and to recompute every reported number from stored data. It cannot make commercial model outputs identical between runs.

## What is recorded

| Record | Contents | Where |
| --- | --- | --- |
| Experiment specification | Dataset selection, conditions, base settings, budgets, seed, order, failure policy; SHA-256 | `evaluation_experiments.spec`, `spec_sha256` (immutable) |
| Manifest | Git commit and dirty flag, Python and package versions, database and Alembic versions, dataset and corpus fingerprints, corpus versions, prompt versions and hashes, provider and model, condition configurations, pricing source, metric and rubric versions, validation results, limitations | `evaluation_experiments.manifest` (immutable) |
| Observations | Case, condition, repetition, position, idempotency key, exact workflow configuration, run ID, status | `evaluation_observations` (identity immutable; deletion refused) |
| Runs | Configuration snapshot without credentials, dossier fingerprint, prompt version, events, submissions, executions, report and its SHA-256 | Phase 7 tables (immutable records) |
| Score sets | Every observation's metrics, ratios and missing reasons, metric and label versions; content SHA-256 | `evaluation_score_sets` (immutable) |
| Exclusions | Observation, reason, decider, time | `evaluation_exclusions` (immutable) |
| Annotations | Batch, rubric version, pseudonymous reviewer, synthetic flag, ratings | `evaluation_annotations` (immutable) |

Database triggers refuse deletion of any evaluation record and updates to immutable fields. Foreign keys use `ON DELETE RESTRICT`, so a case used by an experiment cannot be deleted. The migration downgrade refuses to run while evaluation records exist.

## Fingerprints

- **Dataset.** SHA-256 over canonical case inputs (input fingerprint) and labels (label fingerprint), combined into the dataset fingerprint.
- **Corpus.** SHA-256 over the published legislation versions (official IDs, version IDs, dates, source hashes) and the chunk strategy. The scheduler halts an experiment if either fingerprint changes while it runs.
- **Dossier.** Computed on the server for every case revision. Scoring checks that each run's dossier fingerprint equals the benchmark case's fingerprint.

## Levels of reproducibility

| Level | Achievable | How |
| --- | --- | --- |
| Recompute analysis from stored scores | Yes, exactly | `analyse` recomputes from the immutable score set with the recorded seed |
| Rescore from stored runs | Yes, deterministically | `score` creates a new score set; earlier score sets are kept |
| Re-run the mock provider | Yes, identical outputs | The mock provider is deterministic; the run order follows the seed |
| Re-run a live provider | Configuration only | Same specification, model name and settings; outputs may differ between identical calls |

A seed fixes the order of observations and bootstrap or permutation draws. It does not make language-model outputs identical. Provider-side model updates behind a fixed model name are outside the project's control and are recorded only as the model string the provider reported.

## Exports

`python -m judge_api.evaluation.cli export EXPERIMENT --out DIR` (or `GET /api/v1/evaluation/experiments/{id}/export`) writes a bundle:

- `manifest.json`;
- `observations.json` and `observations.csv` — every observation, including failed, cancelled, excluded and not-run ones;
- `metrics.csv`, `ratios.csv` and `missing.csv`;
- `scores.json`, `statistics.json` and `comparisons.csv`;
- `summary.md`, with an evidence-level notice and manipulation checks;
- `tables.tex`;
- `figures/*.svg`;
- `annotations_human.csv` and `annotations_SYNTHETIC.csv`;
- `SHA256SUMS`.

Bundles contain no credentials, prompts, hidden reasoning or evidence text beyond what the stored reports already hold. Relative `--out` paths resolve against the current directory. In the Compose image, write exports to the mounted `/workspace/data` volume to keep them.

## Recorded runs (28 December 2026)

All of the following ran offline with the mock provider against the local PostgreSQL 16.15 database (corpus fingerprint `dca16f62…0e09`) and are evidence level `engineering-validation`:

| Experiment | Observations | Outcome | Score set content SHA-256 |
| --- | --- | --- | --- |
| `pilot-offline` | 15 (5 cases × 3 profiles) | 11 completed, 4 completed with limitations | `bb5c9848…` |
| `ablation-smoke-offline` | 12 (2 cases × 6 conditions) | 12 completed with limitations; manipulation check: `jc-reduced-executions` (cap 12) had no effect | `8a0ee581…` |
| `ablation-smoke-offline-2` | 12 | 12 completed with limitations; every ablation changed the workflow | `04584edb…` |
| `robustness-smoke-offline` | 8 (4 cases × 2 profiles) | 7 completed, 1 completed with limitations | `caff840a…` |

Exports are in `evaluation-output/`, which Git ignores. The specifications are in `data/benchmarks/experiments/`.
