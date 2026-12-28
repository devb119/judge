# Threats to validity

## Construct validity

- **Identity is not correctness.** Citation and evidence checks confirm that references resolve and quotations match. They do not show that a provision supports a proposition or that a fact is true. The verification challenge suite shows that a misreading of a correctly cited provision passes every deterministic check (`misread-provision`).
- **Automatic issue recall is a lexical proxy.** It can credit an issue mentioned in passing and miss one expressed differently. Issue precision needs a human mapping.
- **The stance classification is structural.** Abstention and uncertainty are inferred from report fields, not from reading the analysis.
- **Draft labels.** All 30 annotations are drafts by the developer. Label errors bias every label-based metric in unknown directions.
- **No human ratings yet.** The rubric is the only measure of substantive quality, and it has not been used.

## Internal validity

- **Mock provider.** Mock outputs are deterministic fixtures. In the offline smoke runs, quality metrics were identical across all ablations even though the workflow changed. Mock results cannot show any effect of deliberation on reasoning.
- **Ablations that do not bind.** A manipulation may not change behaviour, as the execution cap of 12 showed. Analyses report manipulation checks, and an uninformative ablation is labelled as such.
- **Compute confound.** Judge-centric runs use more executions and tokens. Differences under the natural protocol may reflect compute rather than structure. H7 uses the budget-controlled protocol to address this.
- **Shared prompts and corpus.** All conditions share the same prompts and retrieval, so prompt quality is a common factor, not a comparison.
- **Order and time.** Live providers can change behind a fixed model name. Randomised order spreads drift across conditions but cannot remove it.
- **Interrupted runs.** Interrupted paid calls are never repeated, so failures may differ by condition. All failures are reported, and none are silently dropped.

## Statistical conclusion validity

- **Small samples.** The test split has 9 cases in 7 families. Power to detect moderate differences is low. Non-significant results are not evidence of no difference.
- **Dependence.** Perturbed variants are correlated with their base cases. Families are the resampling and permutation unit. Claims, events and executions are never treated as independent observations.
- **Multiplicity.** Holm correction covers only the primary family within each pre-specified pair. Secondary and efficiency results are exploratory.
- **Ties and discreteness.** Many metrics are proportions with few denominators, so distributions are discrete and tied. Exact tests are used where feasible.

## External validity

- **Not representative.** Scenarios are short, invented and designed to exercise behaviours. They are not a sample of Queensland criminal matters.
- **Narrow corpus.** Three Acts at fixed versions. Real matters involve case law, practice directions and many more statutes.
- **Single jurisdiction and language.**
- **Retrieval benchmark.** 28 queries against three Acts. Mock-vector results exercise code paths and say nothing about commercial embedding quality.

## Reliability and reproducibility

- **Live outputs vary** between identical calls. See [REPRODUCIBILITY.md](REPRODUCIBILITY.md).
- **Environment.** The PostgreSQL 17 configuration used by Compose and CI has not been exercised in this environment. Local runs used PostgreSQL 16.15 with pgvector 0.8.6.

## Ethical and scope limits

JUDGE is a research prototype for human-centred decision support. It is not an autonomous judge or an approved decision-making system, and no result from this framework supports deploying it for real decisions.
