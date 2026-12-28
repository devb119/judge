# Research readiness

This checklist records what is ready before JUDGE can support a genuine evaluation of Judge-centric deliberation, and what is not. Completing the software is not scientific validation: none of the research questions has been answered.

Statuses: **Ready** (implemented and verified, with the evidence named) · **Ready, unverified** (implemented, but not verified in the environment that matters) · **Blocked** (needs a decision, authorisation or resources outside the software) · **Not started**.

## Checklist

| # | Item | Status | Evidence or blocker |
| --- | --- | --- | --- |
| 1 | Workflow runs end to end on PostgreSQL | Ready | Connected Playwright audit and integration suite on PostgreSQL 16.15 ([testing](TESTING.md)) |
| 2 | PostgreSQL 17 (the target version) | Ready, unverified | No local PostgreSQL 17. CI targets it but has not run ([audit A-13](SYSTEM_AUDIT.md)). |
| 3 | Experimental protocol with hypotheses H1–H7 and an analysis plan | Ready | [Experimental protocol](EXPERIMENTAL_PROTOCOL.md) |
| 4 | Pre-registration of the confirmatory study | Not started | The protocol must be frozen and registered before confirmatory data collection. |
| 5 | Benchmark dataset | Blocked | 30 invented cases, 30 draft labels, 0 expert-reviewed. Needs qualified legal reviewers to check the labels and then freeze the dataset ([benchmark dataset](BENCHMARK_DATASET.md)). |
| 6 | Held-out test split kept unseen | Ready | No recorded or prepared experiment uses a test-split case. The live specifications use development and validation cases only. Labels never reach agents (leak test in `test_evaluation_core.py`). |
| 7 | Baselines with non-weak prompts | Ready | Single-agent and independent profiles share prompts and tools with Judge-centric ([protocol](EXPERIMENTAL_PROTOCOL.md#conditions)) |
| 8 | Ablations change exactly one factor and are checked | Ready | Manipulation checks (`analysis-1.1`). `ablation-smoke-offline-2`: 5 of 5 effective ([audit A-01](SYSTEM_AUDIT.md)). |
| 9 | Metrics validated against known answers | Ready | Statistics and retrieval tests, including a SciPy cross-check ([testing](TESTING.md#known-answer-validation)) |
| 10 | Verification challenge suite | Ready | 8 of 8 targeted defects detected, 0 false positives on 4 controls. One defect type is out of scope. |
| 11 | Robustness perturbations clustered by family | Ready | Robustness smoke, family-level permutation and bootstrap |
| 12 | Cost controls and paid confirmation | Ready | Dry-run worst case, no automatic retries, token plus specification SHA-256 to start. Never exercised with a paid provider. |
| 13 | Provider prices for live runs | Blocked | JUDGE does not invent prices. The owner must enter current published prices in the live specifications before a paid dry run is calibrated. |
| 14 | Live configurations | Ready, unverified | `live-main`, `live-ablation` and `live-retrieval` plan offline without problems. Not executed. |
| 15 | Authorisation for live experiments | Blocked | Explicit owner authorisation, credentials and a budget are needed. |
| 16 | Live embedding comparison | Blocked | Needs authorised embedding credentials. Mock embeddings are not evidence. |
| 17 | Historical retrieval benchmark on the main corpus | Blocked | Needs the historical Evidence Act version ingested in the main database (owner decision, [audit A-15](SYSTEM_AUDIT.md)). Verified in a temporary clone. |
| 18 | Human evaluation | Blocked | Real reviewers, institutional ethics approval and data-governance arrangements are needed. The tooling is ready ([human evaluation](HUMAN_EVALUATION.md)). |
| 19 | Inter-rater agreement | Blocked | Depends on item 18. Only synthetic test ratings exist, and they are labelled as such. |
| 20 | Exports keep failures and exclusions | Ready | Export bundles include every observation. Exclusions are recorded with reasons. |
| 21 | Reproducibility package | Ready | Manifests (code commit, prompt hashes, corpus and dataset fingerprints, configuration) and [reproducibility](REPRODUCIBILITY.md). Commercial outputs are not reproducible. |
| 22 | Uncommitted work | Blocked | Phases 9–10 are uncommitted in the working tree. Manifests record a dirty tree until the owner commits. |
| 23 | Dependency vulnerability audit | Blocked | Needs authorisation to send the dependency list to an external service ([security](SECURITY.md)). |
| 24 | Developer onboarding | Ready | [Local setup](LOCAL_SETUP.md), doctor, `scripts/dev.ps1` and `scripts/dev.sh` (Linux and macOS unverified) |

**Overall:** the software is ready for an **engineering pilot** and for preparing a confirmatory study. It is **not** ready for confirmatory research until items 4, 5, 13, 15 and 18 are resolved. No current result supports a claim about legal reasoning quality.

## Final fictional demonstration scenario

Recorded on 28 December 2026 by the connected Playwright audit against the local backend and PostgreSQL 16, with the offline mock provider. These are not legal analysis.

1. **Case.** The fictional sample `Example` was created as case "E2E audit …" (revision 1).
2. **Single-agent run** `e19b60ad`: completed. 1 agent execution, 464 estimated input tokens, 19 ms, no charge.
3. **Judge-centric run** `305d6d9f`: completed with limitations. 12 executions, 12 tool calls, 3 clarification requests, 2 rebuttals, 4 recorded disagreements, 17 unresolved issues, 2 verification findings (1 material, 1 advisory), 1 authority cited, 568 ms. The run used neutral assistance mode, so **no simulated finding** was produced, and the report states that it makes no conviction, acquittal or sentencing recommendation.
4. **Report.** Exported as JSON (report SHA-256 begins `08924464`). It lists use limitations, charges, evidence, both parties' submissions, disagreements, clarifications, verification findings and unresolved issues.
5. **Comparison.** The comparability check marked the profile and planned stages as **confounding** differences: the runs differ in more than one dimension, so their outcomes cannot be attributed to the profile alone. No run was ranked.
6. **Evaluation workspace.** The offline pilot's results are labelled *engineering validation*. Inferential statistics were "not computed", because there are only 2 paired cases. No condition is declared better.
7. **Human annotation.** The page reports "No human evaluation has been completed".

Screenshots: `docs/screenshots/connected-*.png`.
