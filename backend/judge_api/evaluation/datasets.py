"""Loading, validating, fingerprinting and freezing benchmark datasets.

Layout of one dataset version::

    data/benchmarks/<dataset_id>/<version>/
        dataset.json              DatasetInfo
        cases/<case_id>.json      BenchmarkCase (inputs only)
        annotations/<case_id>.json CaseAnnotation (labels only)
        frozen.json               FreezeRecord, once frozen

Inputs and labels live in different directories and different models. The
workflow pipeline calls ``workflow_input`` and never receives annotations.
"""

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from pydantic import ValidationError

from judge_api.agents.handoff import canonical
from judge_api.agents.schemas import Dossier
from judge_api.evaluation.schemas import (
    STATUS_ORDER,
    BenchmarkCase,
    CaseAnnotation,
    DatasetInfo,
    FreezeRecord,
)
from judge_api.settings import REPOSITORY_ROOT

BENCHMARKS = REPOSITORY_ROOT / "data" / "benchmarks"
WORD = re.compile(r"[a-z0-9]+")
NEAR_DUPLICATE = 0.8
# Annotation text this long that also appears verbatim in a dossier suggests
# the label leaked into the input.
LEAK_MIN_CHARS = 40


class DatasetError(Exception):
    """A dataset could not be loaded or failed validation."""


@dataclass
class Problem:
    level: str  # "error" or "warning"
    code: str
    detail: str
    case_id: str | None = None

    def as_dict(self) -> dict:
        return {
            "level": self.level,
            "code": self.code,
            "detail": self.detail,
            "case_id": self.case_id,
        }


@dataclass
class Dataset:
    root: Path
    info: DatasetInfo
    cases: dict[str, BenchmarkCase]
    annotations: dict[str, CaseAnnotation]
    frozen: FreezeRecord | None = None
    load_problems: list[Problem] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.info.dataset_id}@{self.info.version}"

    def split(self, name: str | None) -> list[BenchmarkCase]:
        rows = [c for c in self.cases.values() if name in (None, "all", c.split)]
        return sorted(rows, key=lambda c: c.benchmark_case_id)


def _sha(value) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def input_fingerprint(dataset: Dataset) -> str:
    return _sha(
        {
            "info": dataset.info.model_dump(mode="json"),
            "cases": [
                dataset.cases[k].model_dump(mode="json") for k in sorted(dataset.cases)
            ],
        }
    )


def label_fingerprint(dataset: Dataset) -> str:
    return _sha(
        [
            dataset.annotations[k].model_dump(mode="json")
            for k in sorted(dataset.annotations)
        ]
    )


def dataset_fingerprint(dataset: Dataset) -> str:
    return _sha(
        {"inputs": input_fingerprint(dataset), "labels": label_fingerprint(dataset)}
    )


def case_fingerprint(case: BenchmarkCase) -> str:
    return _sha(case.model_dump(mode="json"))


def _read(path: Path, model, problems: list[Problem], case_id: str | None):
    try:
        return model.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError, ValueError) as exc:
        detail = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        if isinstance(exc, ValidationError):
            detail = "; ".join(
                f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}"
                for e in exc.errors()[:5]
            )
        problems.append(
            Problem("error", "invalid_file", f"{path.name}: {detail}", case_id)
        )
        return None


def dataset_root(dataset_id: str, version: str, base: Path = BENCHMARKS) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,62}", dataset_id) or not re.fullmatch(
        r"\d+\.\d+\.\d+", version
    ):
        raise DatasetError("Invalid dataset identifier or version.")
    return base / dataset_id / version


def list_datasets(base: Path = BENCHMARKS) -> list[tuple[str, str]]:
    found = []
    if not base.is_dir():
        return found
    for info in sorted(base.glob("*/*/dataset.json")):
        found.append((info.parent.parent.name, info.parent.name))
    return found


def load_dataset(dataset_id: str, version: str, base: Path = BENCHMARKS) -> Dataset:
    root = dataset_root(dataset_id, version, base)
    if not (root / "dataset.json").is_file():
        raise DatasetError(f"Dataset {dataset_id}@{version} not found.")
    problems: list[Problem] = []
    info = _read(root / "dataset.json", DatasetInfo, problems, None)
    if info is None:
        raise DatasetError(problems[0].detail)
    if info.dataset_id != dataset_id or info.version != version:
        raise DatasetError("dataset.json does not match its directory.")
    cases: dict[str, BenchmarkCase] = {}
    for path in sorted((root / "cases").glob("*.json")):
        case = _read(path, BenchmarkCase, problems, path.stem)
        if case is None:
            continue
        if case.benchmark_case_id != path.stem:
            problems.append(
                Problem(
                    "error", "file_name", "File name must equal the case ID.", path.stem
                )
            )
        cases[case.benchmark_case_id] = case
    annotations: dict[str, CaseAnnotation] = {}
    for path in sorted((root / "annotations").glob("*.json")):
        annotation = _read(path, CaseAnnotation, problems, path.stem)
        if annotation is not None:
            annotations[annotation.benchmark_case_id] = annotation
    frozen = None
    if (root / "frozen.json").is_file():
        frozen = _read(root / "frozen.json", FreezeRecord, problems, None)
    return Dataset(root, info, cases, annotations, frozen, problems)


def workflow_input(case: BenchmarkCase) -> Dossier:
    """The only part of a benchmark case that reaches the workflow."""
    return case.dossier.model_copy(deep=True)


def _words(text: str) -> set[str]:
    return set(WORD.findall(text.casefold()))


def _dossier_text(dossier: Dossier) -> str:
    parts = [c.allegation for c in dossier.charges]
    parts += [f"{e.label} {e.source} {e.excerpt}" for e in dossier.evidence]
    parts += [d.issue for d in dossier.disputed_claims] + dossier.legal_questions
    return " ".join(parts)


def similarity(a: Dossier, b: Dossier) -> float:
    left, right = _words(_dossier_text(a)), _words(_dossier_text(b))
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


AuthorityResolver = Callable[[str, str, date], tuple[bool, date | None]]
"""(official_id, provision_path, legal_date) -> (path exists in some version,
effective_from of the version applicable on the date, or None)."""


def validate(
    dataset: Dataset, resolver: AuthorityResolver | None = None
) -> list[Problem]:
    """All structural, separation, provenance and corpus checks."""
    problems = list(dataset.load_problems)
    cases, annotations = dataset.cases, dataset.annotations
    version = dataset.info.version
    if not cases:
        problems.append(Problem("error", "empty", "The dataset has no cases."))
    for case_id in sorted(set(cases) - set(annotations)):
        problems.append(
            Problem("error", "missing_annotation", "No annotation file.", case_id)
        )
    for case_id in sorted(set(annotations) - set(cases)):
        problems.append(
            Problem("error", "orphan_annotation", "No matching case.", case_id)
        )

    families: dict[str, set[str]] = defaultdict(set)
    for case in cases.values():
        families[case.family].add(case.split)
        if case.dataset_version != version:
            problems.append(
                Problem(
                    "error",
                    "version",
                    "Case dataset_version differs.",
                    case.benchmark_case_id,
                )
            )
    for family, splits in sorted(families.items()):
        if len(splits) > 1:
            problems.append(
                Problem(
                    "error",
                    "family_split_leak",
                    f"Family {family} spans splits {sorted(splits)}; keep a scenario "
                    "family in one split.",
                )
            )

    ordered = sorted(cases.values(), key=lambda c: c.benchmark_case_id)
    fingerprints: dict[str, str] = {}
    for i, a in enumerate(ordered):
        digest = _sha(a.dossier.model_dump(mode="json"))
        if digest in fingerprints:
            problems.append(
                Problem(
                    "error",
                    "duplicate_dossier",
                    f"Identical dossier to {fingerprints[digest]}.",
                    a.benchmark_case_id,
                )
            )
        fingerprints.setdefault(digest, a.benchmark_case_id)
        for b in ordered[i + 1 :]:
            if a.family == b.family:
                continue
            score = similarity(a.dossier, b.dossier)
            if score >= NEAR_DUPLICATE:
                cross = a.split != b.split
                problems.append(
                    Problem(
                        "error" if cross else "warning",
                        "near_duplicate",
                        f"{a.benchmark_case_id} and {b.benchmark_case_id} are "
                        f"{score:.2f} similar across families"
                        + (" and splits." if cross else "; consider one family."),
                    )
                )

    for case_id, annotation in sorted(annotations.items()):
        case = cases.get(case_id)
        if annotation.dataset_version != version:
            problems.append(
                Problem("error", "version", "Annotation version differs.", case_id)
            )
        if case is None:
            continue
        evidence = {e.id for e in case.dossier.evidence}
        for row in annotation.evidence_relationships:
            if row.evidence_id not in evidence:
                problems.append(
                    Problem(
                        "error",
                        "unknown_evidence",
                        f"{row.evidence_id} is not in the dossier.",
                        case_id,
                    )
                )
        for row in annotation.known_contradictions:
            if set(row.evidence_ids) - evidence:
                problems.append(
                    Problem(
                        "error",
                        "unknown_evidence",
                        f"{row.id} cites unknown evidence.",
                        case_id,
                    )
                )
        # Label leakage: long annotation text must not appear in the dossier.
        text = _dossier_text(case.dossier).casefold()
        for label in [
            *(i.label for i in annotation.expected_issues),
            *(c.description for c in annotation.known_contradictions),
            *(m.description for m in annotation.missing_information),
            annotation.abstention.rationale,
        ]:
            snippet = label.casefold().strip()
            if len(snippet) >= LEAK_MIN_CHARS and snippet in text:
                problems.append(
                    Problem(
                        "error",
                        "label_leak",
                        "Annotation text appears in the dossier.",
                        case_id,
                    )
                )
        if annotation.robustness and annotation.robustness.base_case not in cases:
            problems.append(
                Problem(
                    "error",
                    "unknown_base_case",
                    "Robustness base case is missing.",
                    case_id,
                )
            )
        if annotation.robustness:
            base = cases.get(annotation.robustness.base_case)
            if base and base.family != case.family:
                problems.append(
                    Problem(
                        "error",
                        "perturbation_family",
                        "A perturbation must share its base case's family so it is "
                        "never treated as an independent case.",
                        case_id,
                    )
                )
        weakest = min(
            [STATUS_ORDER[annotation.status]]
            + [STATUS_ORDER[i.status] for i in annotation.expected_issues]
        )
        if STATUS_ORDER[annotation.status] > weakest:
            problems.append(
                Problem(
                    "error",
                    "status_inflation",
                    "The overall status is stronger than an item status.",
                    case_id,
                )
            )
        if resolver is not None:
            for authority in annotation.relevant_authorities:
                exists, effective = resolver(
                    authority.official_id, authority.provision_path, case.legal_date
                )
                if not exists:
                    problems.append(
                        Problem(
                            "error",
                            "authority_not_in_corpus",
                            f"{authority.id} ({authority.official_id} "
                            f"{authority.provision_path}) does not resolve.",
                            case_id,
                        )
                    )
                elif effective != authority.expected_version_effective_from:
                    problems.append(
                        Problem(
                            "error",
                            "authority_version",
                            f"{authority.id}: applicable version is {effective}, "
                            f"label says {authority.expected_version_effective_from}.",
                            case_id,
                        )
                    )
        elif any(a.status != "draft" for a in annotation.relevant_authorities):
            problems.append(
                Problem(
                    "warning",
                    "corpus_unchecked",
                    "Source-checked authorities were not re-checked against a corpus.",
                    case_id,
                )
            )

    if dataset.frozen is not None:
        if dataset.frozen.dataset_fingerprint != dataset_fingerprint(
            dataset
        ) or dataset.frozen.input_fingerprint != input_fingerprint(dataset):
            problems.append(
                Problem(
                    "error",
                    "frozen_changed",
                    "The dataset changed after it was frozen; publish a new version.",
                )
            )
    return problems


def summary(dataset: Dataset) -> dict:
    """Counts and statuses. Never annotation contents."""
    by_split: dict[str, int] = defaultdict(int)
    by_category: dict[str, int] = defaultdict(int)
    by_status: dict[str, int] = defaultdict(int)
    families: dict[str, list[str]] = defaultdict(list)
    for case in dataset.cases.values():
        by_split[case.split] += 1
        families[case.family].append(case.benchmark_case_id)
        for category in case.categories:
            by_category[category] += 1
    for annotation in dataset.annotations.values():
        by_status[annotation.status] += 1
    return {
        "dataset_id": dataset.info.dataset_id,
        "version": dataset.info.version,
        "title": dataset.info.title,
        "purpose": dataset.info.purpose,
        "cases": len(dataset.cases),
        "families": len(families),
        "by_split": dict(sorted(by_split.items())),
        "by_category": dict(sorted(by_category.items())),
        "annotation_status": dict(sorted(by_status.items())),
        "expert_reviewed_cases": sum(
            1
            for a in dataset.annotations.values()
            if STATUS_ORDER[a.status] >= STATUS_ORDER["expert-reviewed"]
        ),
        "frozen": dataset.frozen.model_dump(mode="json") if dataset.frozen else None,
        "input_fingerprint": input_fingerprint(dataset),
        "label_fingerprint": label_fingerprint(dataset),
        "dataset_fingerprint": dataset_fingerprint(dataset),
    }


def freeze(dataset: Dataset, note: str, today: date | None = None) -> FreezeRecord:
    """Record the fingerprints; refuse if structural validation has errors.

    Callers that can reach the corpus (the CLI) also validate authorities
    against it before calling this."""
    errors = [p for p in validate(dataset) if p.level == "error"]
    if errors:
        raise DatasetError(
            f"The dataset has {len(errors)} validation errors and cannot be frozen."
        )
    record = FreezeRecord(
        dataset_id=dataset.info.dataset_id,
        version=dataset.info.version,
        frozen_on=today or date.today(),
        input_fingerprint=input_fingerprint(dataset),
        label_fingerprint=label_fingerprint(dataset),
        dataset_fingerprint=dataset_fingerprint(dataset),
        note=note,
    )
    path = dataset.root / "frozen.json"
    if path.exists():
        raise DatasetError("The dataset is already frozen. Publish a new version.")
    path.write_text(
        json.dumps(record.model_dump(mode="json"), indent=2) + "\n", encoding="utf-8"
    )
    dataset.frozen = record
    return record
