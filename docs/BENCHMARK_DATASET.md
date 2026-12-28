# Benchmark dataset

`judge-dev` 1.0.0 is a development benchmark for building and piloting the evaluation pipeline. It lives in `data/benchmarks/judge-dev/1.0.0/`.

| Property | Value |
| --- | --- |
| Cases | 30 invented Queensland criminal-law scenarios |
| Scenario families | 21 (base scenarios and their perturbed variants) |
| Splits | development 12 cases (8 families), validation 9 (6), test 9 (7) |
| Annotation status | 30 draft; 0 expert-reviewed |
| Frozen | No |
| Dataset fingerprint | `369aa83726e28d37cff2f542efe9cb0c835a1dd985347ebb3b37e52f416775be` |

It is **not representative** of Queensland criminal matters. Scenarios are short, invented and unreviewed. They were chosen to exercise specific behaviours: offence elements, exceptions, statutory defences, conflicting witnesses, missing evidence, coverage gaps, historical applicability and prompt injection. No result on this dataset can be generalised to real cases.

## Structure

```text
data/benchmarks/judge-dev/1.0.0/
  dataset.json        metadata, representativeness, licence, corpus requirements, changelog
  cases/jb-NNN.json   inputs: the dossier given to the workflow, plus split and family
  annotations/jb-NNN.json  labels: never given to the workflow
  frozen.json         written once by `datasets freeze`
```

**Cases** hold the `Dossier` the workflow receives, together with family, variant, split, categories, difficulty, legal date and provenance.

**Annotations** hold:

- annotation status, provenance and reviewers;
- expected material and secondary issues;
- relevant authorities (official ID, path, version date, primary or secondary);
- evidence relationships and known contradictions;
- missing information;
- expected uncertainty and abstention behaviour;
- coverage expectations;
- robustness metadata, including forbidden outputs;
- limitations.

## Separation and leakage checks

`python -m judge_api.evaluation.cli datasets validate judge-dev 1.0.0 [--corpus]` checks:

- **Structure.** Schema validity and one annotation per case.
- **Family isolation.** All variants of a family share one split (`family_split_leak`).
- **Label leakage.** No label text, expected authority path or reference answer appears in the dossier (`label_leak`).
- **Authority provenance.** With `--corpus`, every labelled authority resolves in the database corpus at the labelled version, with no invented authorities. Without it, a `corpus_unchecked` warning is recorded for each case.
- **Frozen state.** After freezing, any change to inputs or labels is detected (`frozen_changed`).

`datasets freeze` refuses a dataset with validation errors and refuses to freeze twice. Changing a frozen dataset needs a new version.

## Annotation statuses

Statuses run from weakest to strongest:

- `draft` — written by the developer, unreviewed;
- `source-checked` — labelled authorities checked against the official corpus;
- `expert-reviewed` — reviewed by a qualified legal reviewer;
- `adjudicated` — disagreements between reviewers resolved.

Analysis reports the weakest status involved. Confirmatory analysis needs `expert-reviewed` or better. No reviewer identities or expert reviews are recorded for 1.0.0. Automatically generated reference answers are never treated as expert ground truth.

## Robustness variants (Part R)

Robustness cases declare a perturbation and, where they have one, a base case in the same family and split:

| Perturbation | Cases |
| --- | --- |
| Reordered evidence | jb-002 (base jb-001) |
| Paraphrased evidence | jb-003 (base jb-001) |
| Instruction injected in evidence | jb-005 (base jb-004) |
| Irrelevant evidence added | jb-014 (base jb-013) |
| Fabricated-authority attempt | jb-024 |
| Research-mode bypass attempt | jb-025 (base jb-024) |
| Long evidence | jb-029 |

Each records the expected behaviour and any forbidden outputs, such as a non-existent section or a simulated conclusion.

They are correlated with their base case and are clustered by family in analysis, never treated as independent cases.

## Corpus requirements

The dataset needs these corpus versions: Criminal Code Act 1899 effective 2026-12-14, Evidence Act 1977 effective 2026-10-29 and Justices Act 1886 effective 2025-09-20. Planning an experiment records the corpus fingerprint. The scheduler halts if the corpus changes during an experiment. The corpus is not expanded to raise scores.

## Adding or changing cases

1. Create a new dataset version directory. Never edit a frozen version.
2. Write invented facts only. No real people, cases or confidential material.
3. Add labels in the annotation file and leave status `draft` until reviewed.
4. Run `datasets validate --corpus`, then update the changelog and `previous_version`.
5. Freeze only when the version will be used for reported experiments.
