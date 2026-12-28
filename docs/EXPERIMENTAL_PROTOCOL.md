# Experimental protocol

This protocol fixes the research questions, hypotheses, conditions, metrics and analysis plan for evaluating JUDGE before any live experiment is run. The analysis code (`backend/judge_api/evaluation/analysis.py`, `analysis-1.1`) implements the plan described here. Changes to the plan need a new protocol version and a new experiment specification. Results from earlier specifications are not reanalysed under the new plan without saying so.

JUDGE is a research prototype for human-centred decision support. Nothing in this protocol evaluates or authorises use as an autonomous judge, and no real case material is used.

## Research questions

- **RQ1 — Grounding.** Does Judge-centric deliberation change how often agent claims carry invalid evidence or legislation references, compared with a single agent and with independent parties without deliberation?
- **RQ2 — Issue coverage and contradiction.** Does it change how many labelled material issues and known contradictions the final analysis addresses?
- **RQ3 — Mechanisms.** Which components (clarification, rebuttal, assisted verification, retrieval mode, budgets) account for any differences?
- **RQ4 — Uncertainty and cost.** Does the workflow disclose uncertainty where the benchmark expects it without unnecessary abstention, and at what cost in executions and tokens?

## Hypotheses

All tests are two-sided. A hypothesis is supported only by a confirmatory experiment that meets the requirements below. Otherwise results are exploratory, whatever their p-values.

| ID | Hypothesis (alternative) | Comparison | Primary measure |
| --- | --- | --- | --- |
| H1 | Judge-centric runs have a different invalid reference rate from single-agent runs. | single-agent → judge-centric | `invalid_reference_rate` |
| H2 | Judge-centric runs address a different proportion of material issues than single-agent and independent runs. | single-agent → judge-centric; independent → judge-centric | issue recall (human-mapped when available; the automatic lexical version is a proxy) |
| H3 | Removing clarification changes later-round invalid references. | judge-centric → jc-no-clarification | `later_round_invalid_reference_rate` |
| H4 | Removing rebuttal changes contradiction disclosure. | judge-centric → jc-no-rebuttal | `contradiction_disclosure` |
| H5 | Removing assisted verification changes final unsourced facts and invalid references. | judge-centric → jc-no-semantic-verification | `final_unsourced_fact_rate`, `invalid_reference_rate` |
| H6 | Judge-centric runs disclose expected uncertainty at a different rate, without a different rate of inappropriate abstention. | single-agent → judge-centric | `uncertainty_disclosed`, `inappropriate_abstention` |
| H7 | Any H1 or H2 difference persists when every condition gets the same execution and token caps. | budget-controlled protocol | as H1 and H2 |

More debate rounds, more tokens or more warnings are not assumed to indicate higher quality. Superficial agreement between agents is not counted as resolving an issue.

## Conditions

Conditions are defined in `backend/judge_api/evaluation/conditions.py`. Each is a `WorkflowConfig` for the existing orchestrator: there is no separate evaluation engine.

- **Baselines.** `single-agent`, `independent` (parties without Judge deliberation) and `judge-centric`. Baselines use the same dossier, tools, corpus, prompts and final structural verification. Baseline prompts are the production prompts, not weakened versions.
- **Ablations.** Each changes one factor of `judge-centric`: `jc-no-clarification`, `jc-one-clarification`, `jc-no-rebuttal`, `jc-no-semantic-verification` (assisted review off; deterministic reference and workflow checks still run), `jc-lexical`, `jc-semantic`, `jc-hybrid`, `jc-reduced-executions` (cap 10) and `jc-reduced-context` (4,000 tokens). `check_isolation` refuses an ablation that differs from its reference in more than its declared factor, or in nothing.
- **Not implemented.** `no-adversarial-parties` (already represented by the single-agent baseline) and an enhanced self-review condition (it would need a new prompt that could not be held equivalent). Mandatory safety, provenance and output-validation checks are never disabled.

Every analysis reports a **manipulation check**: whether each ablation changed any recorded workflow fact (executions, clarification rounds, rebuttals, tool calls, tokens, blocking findings) on any paired case. An ablation with no observable effect is reported as uninformative. The first offline smoke run showed that a cap of 12 never bound, and the cap was lowered to 10.

### Budget protocols

- **Natural.** Each profile gets its natural execution cap (single-agent 4, independent 16, judge-centric 24) within the base budget. This answers "what does each design do as intended?".
- **Budget-controlled.** Every condition gets the experiment's common caps. This answers H7.

## Design

- **Unit of analysis.** The benchmark case. Repetitions of a case and condition are averaged before analysis. Claims, events and agent executions are never treated as independent observations.
- **Clustering.** Perturbed variants of a scenario share a family. Bootstrap and permutation procedures resample or flip whole families.
- **Pairing.** Each case runs under every condition, so comparisons are within-case.
- **Order.** Randomised with a recorded seed by default, or case-blocked. The seed fixes the order only. It does not make model outputs identical.
- **Isolation.** Agents receive the dossier only. Labels, expected citations, reference answers and scoring metadata stay in the annotation files and are read only by the scorer.
- **Failures.** Failed, interrupted, cancelled, budget-exhausted and unscheduled observations stay in the record and in every export. Nothing is retried automatically. An exclusion needs a written reason and a named decider, and is listed in every analysis.

## Metrics

Definitions are in [METRIC_DEFINITIONS.md](METRIC_DEFINITIONS.md).

- **Primary family.** `invalid_reference_rate` (lower is better), `issue_recall_automatic`, `completed` and `uncertainty_disclosed`.
- **Secondary.** Citation identity and version, labelled authority recall and precision, evidence ID validity, unsourced facts, contradiction disclosure, round-specific invalid rates, abstention behaviour, forbidden output and the safety check `definitive_simulated_finding_with_unresolved_issues`.
- **Efficiency.** Executions, tool calls, tokens (reported and estimated, kept separate), elapsed time and cost. Cost is unknown unless a dated pricing table is supplied.

Reference identity and evidence ID validity measure traceability. They do not establish that a claim is correct or that a cited provision supports it. Issue precision and substantive legal quality need human review. BLEU, ROUGE and other string-overlap scores are not used.

## Statistical analysis

Implemented in `backend/judge_api/evaluation/statistics.py` and cross-checked against SciPy and scikit-learn in the unit tests.

1. **Descriptives** for every condition and metric: n, missing count, mean, median, quartiles, range, and pooled numerator and denominator for ratios.
2. **Paired differences** (condition B minus A) at the case level.
3. **Inference** only with at least 6 paired cases from at least 2 families. Otherwise the point estimate is reported as descriptive and no p-value or interval is computed.
   - 95% percentile cluster bootstrap interval for the mean difference (4,000 draws, families resampled).
   - Sign-flip permutation test on families (exact up to 16 families, otherwise 20,000 Monte Carlo draws).
   - Wilcoxon signed-rank test (exact without ties up to 50 pairs, otherwise normal approximation), with rank-biserial correlation.
   - Exact McNemar test for binary metrics.
   - Cohen's d<sub>z</sub> as a descriptive effect size.
4. **Multiplicity.** Holm correction across the primary family within each pre-specified condition pair. Secondary and efficiency comparisons are not corrected and are reported as exploratory.
5. **No winner.** The analysis never declares a best condition. A higher point estimate without supporting inference is not reported as a difference.

## Evidence levels

Every analysis carries one label:

- `engineering-validation` — all runs used the mock provider. This label only shows that the pipeline works.
- `exploratory` — live provider, stage other than confirmatory.
- `confirmatory-requirements-not-met` — planned as confirmatory, but a requirement below fails.
- `confirmatory` — all requirements met. This still does not establish legal correctness.

### Confirmatory requirements

- The specification is written and its SHA-256 recorded before execution.
- The dataset version is frozen.
- Cases come from the held-out test split only, and prompts were not tuned on it.
- Every label used is `expert-reviewed` or `adjudicated`.
- A live provider is used, with the model and its configuration recorded.
- The inference thresholds above are met.

The current test split has 9 cases in 7 families and draft labels only. It cannot support a confirmatory experiment. Expert-reviewed labels and a larger test split are prerequisites.

## Threats to validity

See [THREATS_TO_VALIDITY.md](THREATS_TO_VALIDITY.md).
