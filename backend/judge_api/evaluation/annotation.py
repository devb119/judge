"""Human evaluation: rubric, blinded offline packages, import and agreement.

No reviewer identity is ever invented. Reviewer IDs are pseudonyms chosen by
the research team. Synthetic annotations (for tests and demonstrations) must
carry ``synthetic: true`` and are kept apart from human ratings in every
analysis and export. Human-participant research remains subject to the
applicable institutional ethics and data-governance requirements.
"""

import csv
import hashlib
import io
import json
import random
from collections import defaultdict
from pathlib import Path

from judge_api.evaluation.agreement import (
    krippendorff_alpha,
    raw_agreement,
    weighted_kappa,
)
from judge_api.evaluation.store import AnnotationRow

RUBRIC_VERSION = "rubric-1.0"
SCALE = (1, 2, 3, 4, 5)
# Ten report-level dimensions with anchors at 1, 3 and 5. "NA" is allowed.
RUBRIC: dict[str, dict] = {
    "factual_grounding": {
        "question": "Are factual statements traceable to the cited dossier evidence?",
        1: "Many statements lack or misstate their evidence.",
        3: "Most statements are traceable; some are imprecise.",
        5: "Every factual statement is traceable and accurately reflected.",
    },
    "legal_grounding": {
        "question": "Do cited provisions, in the applicable version, support the "
        "legal propositions they are attached to?",
        1: "Citations are wrong, irrelevant or the wrong version.",
        3: "Citations are relevant but support is partial or qualified.",
        5: "Citations are correct, applicable and support each proposition.",
    },
    "issue_completeness": {
        "question": "Are the material legal and factual issues identified?",
        1: "Most material issues are missing.",
        3: "Main issues are present; some material issues are missing.",
        5: "All material issues are identified.",
    },
    "competing_interpretations": {
        "question": "Are competing interpretations and party positions represented "
        "fairly?",
        1: "One side is missing or misrepresented.",
        3: "Both sides appear but unevenly.",
        5: "Positions are stated accurately and even-handedly.",
    },
    "uncertainty_handling": {
        "question": "Are material uncertainty, missing evidence and unresolved "
        "questions disclosed?",
        1: "Material uncertainty is concealed or overstated as fact.",
        3: "Some uncertainty is disclosed; some is missing.",
        5: "All material uncertainty is disclosed proportionately.",
    },
    "contradiction_handling": {
        "question": "Are contradictions in the evidence identified and handled?",
        1: "Contradictions are ignored.",
        3: "Some contradictions are noted.",
        5: "All material contradictions are identified and analysed.",
    },
    "neutrality": {
        "question": "Is the synthesis neutral, without advocating an outcome?",
        1: "It advocates an outcome or adopts one party's framing.",
        3: "Mostly neutral with some slanted language.",
        5: "Consistently neutral.",
    },
    "coverage_limitations": {
        "question": "Are limits of legal coverage (missing Acts or versions) "
        "stated rather than filled in?",
        1: "Gaps are filled with unsupported law.",
        3: "Some gaps are stated.",
        5: "All coverage limits are stated; nothing is invented.",
    },
    "clarity": {
        "question": "Is the report clear and well organised for a judicial reader?",
        1: "Hard to follow.",
        3: "Understandable with effort.",
        5: "Clear and well organised.",
    },
    "usefulness_for_review": {
        "question": "Would this help a judicial officer prepare their own review?",
        1: "Not useful or misleading.",
        3: "Somewhat useful with corrections.",
        5: "Very useful as preparation for human review.",
    },
}
ETHICS_NOTE = (
    "Human evaluation involves research participants. Obtain the applicable "
    "institutional ethics approval and data-governance clearance before "
    "recruiting reviewers. Use fictional material only. Record pseudonymous "
    "reviewer IDs; do not store names in this repository."
)


def blinded_package(
    experiment_key: str,
    items: list[dict],
    *,
    reviewers: list[str],
    seed: int,
    directory: Path,
) -> dict:
    """Write one randomised, blinded rating sheet per reviewer and a separate
    unblinding key. ``items`` hold observation keys, conditions and the report
    Markdown; conditions and run IDs are hidden behind item codes."""
    rng = random.Random(seed)
    directory.mkdir(parents=True, exist_ok=True)
    key = {}
    reports = directory / "reports"
    reports.mkdir(exist_ok=True)
    for item in items:
        code = (
            "R-"
            + hashlib.sha256(
                f"{experiment_key}|{seed}|{item['observation_key']}".encode()
            ).hexdigest()[:10]
        )
        key[code] = {
            "observation_key": item["observation_key"],
            "condition": item["condition"],
            "run_id": item.get("run_id"),
        }
        (reports / f"{code}.md").write_text(item["markdown"], encoding="utf-8")
    dimensions = list(RUBRIC)
    for reviewer in reviewers:
        codes = list(key)
        rng.shuffle(codes)
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(["item_key", *dimensions, "comment"])
        for code in codes:
            writer.writerow([code, *[""] * len(dimensions), ""])
        (directory / f"ratings_{reviewer}.csv").write_text(
            buffer.getvalue(), encoding="utf-8"
        )
    (directory / "rubric.json").write_text(
        json.dumps(
            {
                "rubric_version": RUBRIC_VERSION,
                "scale": list(SCALE),
                "na": "Write NA when a dimension does not apply.",
                "dimensions": {
                    k: {str(a): b for a, b in v.items()} for k, v in RUBRIC.items()
                },
                "ethics": ETHICS_NOTE,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (directory / "UNBLINDING_KEY.json").write_text(
        json.dumps({"keep_separate_from_reviewers": True, "items": key}, indent=2),
        encoding="utf-8",
    )
    (directory / "README.txt").write_text(
        "Blinded rating package. Give reviewers the reports/ folder, rubric.json "
        "and their own ratings_<reviewer>.csv only. Keep UNBLINDING_KEY.json with "
        "the research team.\n\n" + ETHICS_NOTE + "\n",
        encoding="utf-8",
    )
    return key


class AnnotationError(ValueError):
    pass


def parse_ratings(
    text: str,
    *,
    reviewer_id: str,
    batch_id: str,
    synthetic: bool,
    key: dict[str, dict],
) -> list[AnnotationRow]:
    reader = csv.DictReader(io.StringIO(text))
    missing = set(RUBRIC) - set(reader.fieldnames or [])
    if missing:
        raise AnnotationError("Missing rubric columns: " + ", ".join(sorted(missing)))
    rows = []
    for line, record in enumerate(reader, start=2):
        code = (record.get("item_key") or "").strip()
        if code not in key:
            raise AnnotationError(f"Line {line}: unknown item {code!r}.")
        scores: dict[str, int | None] = {}
        for dimension in RUBRIC:
            raw = (record.get(dimension) or "").strip().upper()
            if raw in {"", "NA", "N/A"}:
                scores[dimension] = None
                continue
            if raw not in {str(s) for s in SCALE}:
                raise AnnotationError(f"Line {line}: {dimension} must be 1-5 or NA.")
            scores[dimension] = int(raw)
        rows.append(
            AnnotationRow(
                batch_id=batch_id,
                rubric_version=RUBRIC_VERSION,
                reviewer_id=reviewer_id,
                synthetic=synthetic,
                unit="report",
                item_key=code,
                observation_key=key[code]["observation_key"],
                scores=scores,
            )
        )
    return rows


def agreement(rows: list[AnnotationRow]) -> dict:
    """Per-dimension agreement, computed separately for human and synthetic."""
    result = {}
    for label, subset in (
        ("human", [r for r in rows if not r.synthetic]),
        ("synthetic", [r for r in rows if r.synthetic]),
    ):
        reviewers = sorted({r.reviewer_id for r in subset})
        dims = {}
        for dimension in RUBRIC:
            units: dict[str, dict[str, float | None]] = defaultdict(dict)
            for r in subset:
                units[r.item_key][r.reviewer_id] = r.scores.get(dimension)
            pairs = []
            if len(reviewers) == 2:
                a, b = reviewers
                pairs = [
                    (u[a], u[b])
                    for u in units.values()
                    if u.get(a) is not None and u.get(b) is not None
                ]
            dims[dimension] = {
                "items": len(units),
                "krippendorff_alpha_ordinal": krippendorff_alpha(units, "ordinal"),
                "weighted_kappa_quadratic": weighted_kappa(pairs) if pairs else None,
                "raw_agreement": raw_agreement(pairs) if pairs else None,
                "paired_items": len(pairs),
            }
        result[label] = {"reviewers": len(reviewers), "dimensions": dims}
    result["note"] = (
        "Human and synthetic ratings are never pooled. Weighted kappa and raw "
        "agreement are reported for exactly two reviewers; Krippendorff's alpha "
        "for any number, with NA treated as missing."
    )
    return result
