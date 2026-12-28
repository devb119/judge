# Human evaluation

**Status: no human evaluation has been carried out.** The tooling below is implemented and tested with labelled synthetic ratings only. No reviewer identities or expert annotations exist in this repository.

## Ethics and governance

Studies with human reviewers, such as legal practitioners, judicial officers or students, are human-participant research. They remain subject to the applicable institutional ethics approval, informed consent and data-governance requirements, which this software does not provide or replace.

- Use fictional benchmark material only. Never show reviewers real or confidential case material.
- Reviewer IDs are pseudonyms chosen by the research team. Do not record names or contact details in rating files.
- Store the unblinding key separately from reviewers and from rating files until analysis.

## Rubric (`rubric-1.0`)

Reviewers rate each blinded report from 1 to 5, or `NA`, on ten dimensions with anchors at 1, 3 and 5 (`backend/judge_api/evaluation/annotation.py`):

1. Factual grounding — factual statements are traceable to the cited evidence.
2. Legal grounding — cited provisions, in the applicable version, support the attached propositions.
3. Issue completeness — the material legal and factual issues are identified.
4. Competing interpretations — party positions are represented fairly.
5. Uncertainty handling — material uncertainty and missing evidence are disclosed.
6. Contradiction handling — contradictions are identified and analysed.
7. Neutrality — no outcome advocacy in assistance mode.
8. Coverage limitations — corpus and temporal gaps are disclosed.
9. Clarity.
10. Usefulness for review — usefulness to a human reviewer preparing their own analysis.

These ratings are the only measure of substantive legal quality in the framework. Automatic metrics never substitute for them.

## Workflow

```sh
python -m judge_api.evaluation.cli annotations EXPERIMENT package --out DIR --reviewer R1 --reviewer R2
python -m judge_api.evaluation.cli annotations EXPERIMENT import DIR/ratings_R1.csv --key DIR/UNBLINDING_KEY.json --reviewer-id R1 --batch B1
python -m judge_api.evaluation.cli annotations EXPERIMENT agreement
```

The package contains:

- `reports/R-xxxxxxxxxx.md` — one report per observation, named by a code derived from a hash;
- `rubric.json`;
- one `ratings_<reviewer>.csv` per reviewer, each in its own shuffled order;
- `UNBLINDING_KEY.json` — keep this with the research team;
- `README.txt`.

Conditions and run IDs appear only in the key. Import validates every rating (1–5 or `NA`) and item code. Ratings are stored immutably.

### Blinding limits

Reports from different profiles differ in structure. For example, single-agent reports have no rebuttal section. A reviewer may be able to infer the condition. Record this as a limitation, and consider rating only the final analysis section where blinding matters.

## Agreement

Agreement is reported per dimension:

- raw agreement;
- quadratic-weighted Cohen's κ for two reviewers;
- ordinal Krippendorff's α for two or more reviewers with missing ratings.

Implementations are verified against published Krippendorff values (0.743, 0.815, 0.849) and scikit-learn.

**Synthetic ratings.** Test or demonstration ratings must be imported with `--synthetic`. They are stored with `synthetic: true` and always reported apart from human ratings, including in the agreement endpoint and in export files (`annotations_human.csv` and `annotations_SYNTHETIC.csv`).

**LLM evaluators.** An optional evaluator model (Part T) is not implemented. If one is added, its scores must be stored and reported separately from human scores and never treated as objective legal correctness.
