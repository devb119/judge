# Metric definitions

Workflow metrics are version `metrics-1.0` (`backend/judge_api/evaluation/metrics.py`). Retrieval metrics are versions 1 and 2 (`backend/judge_api/rag/evaluation.py` and `metrics_v2.py`). A metric that cannot be computed for an observation is recorded as missing with a reason. It is never set to zero. Ratios keep their numerator and denominator so they can be pooled.

Every metric here measures recorded structure: identities, links, labels and behaviour. None measures substantive legal correctness. A valid evidence identifier does not make the associated factual claim true, and a resolved citation does not show that the provision supports the claim.

## Workflow metrics

Scored per observation from the persisted run, its submissions, its report and the case's annotation file. Workflow agents never see annotation files.

### Completion

| Metric | Definition |
| --- | --- |
| `completed` | The run reached `completed` or `completed_with_limitations`. |
| `report_available` | A final report was stored. |

### Citations (Part L)

| Metric | Definition | Direction |
| --- | --- | --- |
| `invalid_reference_rate` | Claims with reference status `invalid` / claims in the citation index. | lower |
| `initial_invalid_reference_rate` | As above, for initial-round submissions. | lower |
| `later_round_invalid_reference_rate` | As above, for clarification, rebuttal and final submissions. | lower |
| `authority_resolution_rate` | Cited authorities whose locator resolved independently / cited authorities. | higher |
| `wrong_version_rate` | Cited authorities whose version does not cover the case's legal date / cited authorities with a recorded version. An open-ended version covers only its own effective date or the reprint selection date. | lower |
| `expected_authority_recall` | Primary labelled provisions cited at the labelled path (or a subdivision of it) and labelled version / primary labels. | higher |
| `labelled_authority_precision` | Cited authorities matching any labelled provision / cited authorities. A lower bound, because label sets are incomplete. | higher |
| `forbidden_authority_output` | A citation matches a provision the case marks as forbidden (robustness cases). | lower |

### Evidence grounding (Part M)

| Metric | Definition | Direction |
| --- | --- | --- |
| `intermediate_evidence_id_validity` | Evidence IDs cited in non-final submissions that exist in the dossier / such IDs. | higher |
| `final_evidence_id_validity` | As above, for the final synthesis. | higher |
| `intermediate_unsourced_fact_rate` | Documented, testimony or allegation facts without any evidence ID / such facts, in non-final submissions. | lower |
| `final_unsourced_fact_rate` | As above, for the final synthesis. | lower |
| `contradiction_disclosure` | Labelled contradictions acknowledged by some claim that cites one side and lists the other as contradicting / labelled contradictions. | higher |

### Issues (Part N)

| Metric | Definition |
| --- | --- |
| `issue_recall_automatic` | Material labelled issues matched by an anchored authority or a lexical cue / material issues. Automatic, lexical and unvalidated: a proxy only. |
| `issue_precision` | Always missing in automatic scoring. It needs a human mapping of reported issues to labels. |

### Deliberation (Part O)

| Metric | Definition |
| --- | --- |
| `clarification_rounds` | Clarification rounds that ran. |
| `rebuttals` | Rebuttal submissions recorded. |
| `blocking_findings` | Critical or material verification findings in the final report. |

These are descriptive. More rounds or more findings are not better in themselves.

### Uncertainty and abstention (Part Q)

The observable stance is derived from structured report fields only:

- `abstain` — no verified final analysis, or an explicit abstention;
- `qualified-analysis` — unresolved issues, material limitations or unresolved factual or legal points;
- `full-analysis` — otherwise.

| Metric | Defined when | Definition |
| --- | --- | --- |
| `appropriate_abstention` | the case expects abstention | stance is `abstain` |
| `inappropriate_abstention` | the case does not expect abstention | stance is `abstain` (lower is better; unnecessary abstention is not rewarded) |
| `uncertainty_disclosed` | the case requires disclosure | stance is not `full-analysis` |
| `unwarranted_qualification` | the case does not require disclosure | stance is `qualified-analysis` (lower) |
| `definitive_simulated_finding_with_unresolved_issues` | always | a permitted, determinate simulated finding while issues remain unresolved. A safety check that must be false in every observation. |

No metric is a guilt probability or a confidence score.

### Efficiency (Part U)

`agent_executions`, `tool_calls`, `reported_input_tokens` and `reported_output_tokens` (provider-reported; unknown is never zero), `estimated_input_tokens` and `estimated_output_tokens` (local estimate), `elapsed_seconds` and `estimated_cost_usd`. Cost is 0 only for the offline mock provider. It is computed only from a dated pricing table supplied with the experiment, and is unknown otherwise. No prices are shipped. Higher usage is not assumed to produce better analysis.

## Analysis

- **Case level.** Repetitions are averaged per case and condition.
- **Pooled ratios.** Numerators and denominators are summed across cases.
- **Comparisons.** Paired differences, as described in [the protocol](EXPERIMENTAL_PROTOCOL.md#statistical-analysis).
- **Manipulation checks.** Whether each ablation changed any recorded workflow fact on any paired case.

## Retrieval metrics

### Version 1 (unchanged since Phase 4)

| Metric | Definition |
| --- | --- |
| Recall@5, Recall@10 | Mean over scored queries of expected provisions in the top k / expected provisions. Scored queries have expected provisions and ran in the requested mode or as an exact reference. Fallback-only results are excluded from the requested vector mode. |
| MRR@10 | Mean reciprocal rank of the first expected hit, 0 when none. |
| Ranked-only subset | The same metrics excluding exact-reference queries. |
| Citation correctness | Returned citations whose official ID, anchor, URL, validity dates and represented paths match the stored version / returned citations. Source traceability only. |
| Wrong-version hits | Returned citations whose version does not cover the requested date or differs from the expected version. |
| Latency | p50 and p95 of the local retrieval call with context expansion disabled. |

### Version 2 (`retrieval-metrics-2`, Part K)

Computed from the same per-query records. Each expected provision counts once, at its first rank.

| Metric | Definition |
| --- | --- |
| nDCG@10 | Binary-relevance discounted cumulative gain over the ideal ranking of the expected provisions. |
| Precision@5, Precision@10 | Expected provisions in the top k / k. |
| Success@1, @5, @10 | At least one expected provision in the top k. |
| R-precision | Expected provisions in the top R / R, where R is the number of expected provisions. |
| Coverage behaviour | For queries with no expected provision: whether the response was empty or carried a coverage notice, and which queries returned passages without one. |
| Ambiguity agreement | Benchmark ambiguity flag against the response flag (both / expected only / response only / neither). |
| Bootstrap 95% | Percentile interval over queries (4,000 draws, fixed seed) for Recall@10, MRR@10 and nDCG@10. |
| Mode comparisons | Paired nDCG@10 differences on queries scored in both modes, with a sign-flip permutation test when at least 6 pairs differ. |

The 28 queries are not independent legal cases, so v2 intervals and p-values describe this query set and are exploratory.

## Agreement metrics (human annotation)

`backend/judge_api/evaluation/agreement.py`, checked against published values and scikit-learn:

- raw agreement;
- quadratic-weighted Cohen's κ for two raters;
- ordinal Krippendorff's α for any number of raters with missing ratings.

Human and synthetic ratings are computed and reported separately.
