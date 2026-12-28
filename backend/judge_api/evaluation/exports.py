"""Research exports: manifest, CSV, JSON statistics, Markdown, LaTeX, SVG.

Every planned observation appears in ``observations.csv``, including failed,
not-run and excluded ones. Missing values are written as ``NA`` with the
reason in ``missing.csv``; they are never filled in. Human and synthetic
annotations are written to separate files and never averaged together.
Exports contain no credentials, evidence text or model reasoning: rows hold
identifiers, statuses and numbers only.
"""

import csv
import hashlib
import io
import json
import zipfile
from html import escape
from pathlib import Path

from judge_api.evaluation.analysis import PRIMARY, SECONDARY

OBSERVATION_COLUMNS = [
    "observation_key",
    "benchmark_case_id",
    "family",
    "split",
    "condition",
    "repetition",
    "attempt",
    "position",
    "run_id",
    "observation_status",
    "status_note",
    "excluded",
    "exclusion_reason",
    "provider",
    "model",
    "annotation_status",
]
EVIDENCE_NOTICE = {
    "engineering-validation": "ENGINEERING VALIDATION ONLY: deterministic mock "
    "provider. These numbers are not evidence about legal reasoning quality.",
    "exploratory": "EXPLORATORY: pilot-stage results. Not confirmatory evidence.",
    "confirmatory-requirements-not-met": "CONFIRMATORY DESIGN REQUIREMENTS NOT MET.",
    "confirmatory": "Confirmatory analysis under the pre-specified protocol.",
}


def _cell(value) -> str:
    if value is None:
        return "NA"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def _csv(header: list[str], rows: list[list]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([_cell(v) for v in row])
    return buffer.getvalue()


def observations_csv(rows: list[dict]) -> str:
    return _csv(
        OBSERVATION_COLUMNS, [[r.get(c) for c in OBSERVATION_COLUMNS] for r in rows]
    )


def metrics_csv(rows: list[dict]) -> str:
    names = sorted({k for r in rows for k in r["metrics"]})
    header = ["observation_key", "condition", "benchmark_case_id", *names]
    body = [
        [r["observation_key"], r["condition"], r["benchmark_case_id"]]
        + [r["metrics"].get(n) for n in names]
        for r in rows
    ]
    return _csv(header, body)


def ratios_csv(rows: list[dict]) -> str:
    body = [
        [r["observation_key"], r["condition"], name, num, den]
        for r in rows
        for name, (num, den) in sorted(r["ratios"].items())
    ]
    return _csv(
        ["observation_key", "condition", "metric", "numerator", "denominator"], body
    )


def missing_csv(rows: list[dict]) -> str:
    body = [
        [r["observation_key"], r["condition"], name, reason]
        for r in rows
        for name, reason in sorted(r["missing"].items())
    ]
    return _csv(["observation_key", "condition", "metric", "reason"], body)


def comparisons_csv(analysis: dict) -> str:
    columns = [
        "family",
        "metric",
        "condition_a",
        "condition_b",
        "n_pairs",
        "n_clusters",
        "mean_a",
        "mean_b",
        "mean_difference",
        "ci_low",
        "ci_high",
        "cohens_dz",
        "rank_biserial",
        "permutation_p",
        "holm_p",
        "wilcoxon_p",
        "mcnemar_p",
        "note",
    ]
    return _csv(columns, [[c.get(k) for k in columns] for c in analysis["comparisons"]])


def annotations_csv(rows: list[dict]) -> str:
    keys = sorted({k for r in rows for k in r["scores"]})
    header = [
        "batch_id",
        "rubric_version",
        "reviewer_id",
        "unit",
        "item_key",
        "observation_key",
        *keys,
    ]
    body = [
        [
            r["batch_id"],
            r["rubric_version"],
            r["reviewer_id"],
            r["unit"],
            r["item_key"],
            r["observation_key"],
        ]
        + [r["scores"].get(k) for k in keys]
        for r in rows
    ]
    return _csv(header, body)


def fmt(value, digits: int = 3) -> str:
    return "NA" if value is None else f"{value:.{digits}f}"


def markdown_summary(experiment: dict, analysis: dict) -> str:
    acc = analysis["accounting"]
    lines = [
        f"# Experiment {experiment['experiment_key']}",
        "",
        f"> {EVIDENCE_NOTICE[analysis['evidence_label']]}",
        "",
        *[f"- {reason}" for reason in analysis["evidence_label_reasons"]],
        "",
        f"- Name: {experiment['name']}",
        f"- Stage: {analysis['stage']}",
        f"- Status: {experiment['status']}",
        f"- Dataset: {experiment['dataset_id']}@{experiment['dataset_version']} "
        f"(fingerprint `{experiment['dataset_fingerprint'][:16]}`)",
        f"- Corpus fingerprint: `{experiment['corpus_fingerprint'][:16]}`",
        f"- Specification SHA-256: `{experiment['spec_sha256'][:16]}`",
        f"- Weakest annotation status: {analysis['weakest_annotation_status']}",
        f"- Unit of analysis: {analysis['unit_of_analysis']}",
        "",
        "## Observation accounting",
        "",
        f"- Planned observations: {acc['planned']}",
        "- By status: " + ", ".join(f"{k} {v}" for k, v in acc["by_status"].items()),
        f"- Excluded (with reasons): {len(acc['excluded'])}",
        f"- Not run: {len(acc['not_run'])}",
        f"- Without a final report: {len(acc['without_report'])}",
        "",
        "## Primary metrics by condition",
        "",
        "| Condition | n | " + " | ".join(PRIMARY) + " |",
        "|---|---|" + "---|" * len(PRIMARY),
    ]
    for condition, summary in analysis["conditions"].items():
        cells = []
        for metric in PRIMARY:
            stats = summary["metrics"][metric]
            cells.append(
                f"{fmt(stats['mean'])} (n={stats['n']}, missing={stats['missing']})"
            )
        lines.append(
            f"| {condition} | {summary['observations']} | " + " | ".join(cells) + " |"
        )
    lines += ["", "## Paired comparisons (primary family)", ""]
    for c in analysis["comparisons"]:
        if c["family"] != "primary":
            continue
        line = (
            f"- {c['metric']}: {c['condition_b']} minus {c['condition_a']} = "
            f"{fmt(c['mean_difference'])} over {c['n_pairs']} paired cases"
        )
        if c["ci_low"] is not None:
            line += (
                f"; 95% cluster-bootstrap CI [{fmt(c['ci_low'])}, {fmt(c['ci_high'])}]"
                f"; permutation p = {fmt(c['permutation_p'])}, Holm p = "
                f"{fmt(c['holm_p'])}"
            )
        else:
            line += f". {c['note']}"
        lines.append(line)
    checks = analysis.get("manipulation_checks") or []
    if checks:
        lines += ["", "## Ablation manipulation checks", ""]
        for c in checks:
            state = {True: "changed the workflow", False: "NO observable effect"}.get(
                c["effective"], "not assessable"
            )
            lines.append(
                f"- {c['condition']} vs {c['reference']} ({c['factor']}): {state} "
                f"on {c['cases_with_workflow_change']}/{c['paired_cases']} "
                "paired cases."
            )
    lines += ["", "## Notes", "", *[f"- {n}" for n in analysis["notes"]], ""]
    lines += ["## Limitations", ""]
    lines += [f"- {item}" for item in experiment["manifest"].get("limitations", [])]
    return "\n".join(lines) + "\n"


def latex_table(analysis: dict) -> str:
    metrics = list(PRIMARY)
    header = " & ".join(["Condition", "$n$", *[m.replace("_", r"\_") for m in metrics]])
    rows = []
    for condition, summary in analysis["conditions"].items():
        values = [fmt(summary["metrics"][m]["mean"]) for m in metrics]
        rows.append(
            " & ".join([condition, str(summary["observations"]), *values]) + r" \\"
        )
    notice = EVIDENCE_NOTICE[analysis["evidence_label"]].replace("%", r"\%")
    return "\n".join(
        [
            "% Generated by JUDGE evaluation exports.",
            "% Means per condition; NA = missing.",
            r"\begin{table}[ht]",
            r"\centering",
            r"\begin{tabular}{l r " + "r " * len(metrics) + "}",
            r"\hline",
            header + r" \\",
            r"\hline",
            *rows,
            r"\hline",
            r"\end{tabular}",
            r"\caption{Primary metrics by condition. " + notice + "}",
            r"\end{table}",
            "",
        ]
    )


def dot_plot_svg(analysis: dict, metric: str) -> str:
    """Per-condition median with interquartile range on a 0..1 scale."""
    conditions = list(analysis["conditions"])
    width, row_h, left = 560, 28, 200
    height = 60 + row_h * len(conditions)
    scale = lambda v: left + v * (width - left - 20)  # noqa: E731
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'role="img" aria-label="{escape(metric)} by condition">',
        f"<title>{escape(metric)}: median and interquartile range by condition</title>",
        f'<text x="8" y="18" font-family="sans-serif" font-size="13">'
        f"{escape(metric)} (median, IQR; {escape(analysis['evidence_label'])})</text>",
    ]
    for tick in (0, 0.25, 0.5, 0.75, 1):
        x = scale(tick)
        parts.append(
            f'<line x1="{x:.1f}" y1="30" x2="{x:.1f}" y2="{height - 20}" '
            'stroke="#ddd"/>'
            f'<text x="{x:.1f}" y="{height - 6}" font-family="sans-serif" '
            f'font-size="10" text-anchor="middle">{tick}</text>'
        )
    for index, condition in enumerate(conditions):
        y = 44 + index * row_h
        stats = analysis["conditions"][condition]["metrics"].get(metric, {})
        parts.append(
            f'<text x="8" y="{y + 4}" font-family="sans-serif" font-size="11">'
            f"{escape(condition)} (n={stats.get('n', 0)})</text>"
        )
        if stats.get("median") is None:
            parts.append(
                f'<text x="{left}" y="{y + 4}" font-family="sans-serif" '
                f'font-size="11" fill="#666">no data</text>'
            )
            continue
        q1, q3, med = stats["q1"], stats["q3"], stats["median"]
        parts.append(
            f'<line x1="{scale(q1):.1f}" y1="{y}" x2="{scale(q3):.1f}" y2="{y}" '
            f'stroke="#555" stroke-width="2"/>'
            f'<circle cx="{scale(med):.1f}" cy="{y}" r="4" fill="#1f4e79"/>'
        )
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def write_bundle(
    directory: Path,
    *,
    experiment: dict,
    observations: list[dict],
    score_set: dict | None,
    analysis: dict | None,
    annotations: list[dict],
) -> dict[str, str]:
    """Write all exports and a SHA256SUMS file; returns path -> sha256."""
    directory.mkdir(parents=True, exist_ok=True)
    files: dict[str, str | bytes] = {
        "manifest.json": json.dumps(
            {
                "experiment": {
                    k: v for k, v in experiment.items() if k not in {"manifest", "spec"}
                },
                "specification": experiment["spec"],
                "manifest": experiment["manifest"],
            },
            indent=2,
            default=str,
        ),
        "observations.json": json.dumps(observations, indent=2, default=str),
    }
    if score_set is not None:
        rows = score_set["rows"]
        files |= {
            "observations.csv": observations_csv(rows),
            "metrics.csv": metrics_csv(rows),
            "ratios.csv": ratios_csv(rows),
            "missing.csv": missing_csv(rows),
            "scores.json": json.dumps(score_set, indent=2, default=str),
        }
    if analysis is not None:
        files |= {
            "statistics.json": json.dumps(analysis, indent=2, default=str),
            "comparisons.csv": comparisons_csv(analysis),
            "summary.md": markdown_summary(experiment, analysis),
            "tables.tex": latex_table(analysis),
        }
        # Every primary and secondary metric is a proportion on a 0..1 scale.
        for metric in [*PRIMARY, *SECONDARY]:
            files[f"figures/{metric}.svg"] = dot_plot_svg(analysis, metric)
    human = [a for a in annotations if not a["synthetic"]]
    synthetic = [a for a in annotations if a["synthetic"]]
    if human:
        files["annotations_human.csv"] = annotations_csv(human)
    if synthetic:
        files["annotations_SYNTHETIC.csv"] = annotations_csv(synthetic)
    digests = {}
    for name, content in sorted(files.items()):
        data = content.encode("utf-8") if isinstance(content, str) else content
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        digests[name] = hashlib.sha256(data).hexdigest()
    (directory / "SHA256SUMS").write_text(
        "".join(f"{digest}  {name}\n" for name, digest in sorted(digests.items())),
        encoding="utf-8",
    )
    return digests


def zip_directory(directory: Path) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(directory.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(directory).as_posix())
    return buffer.getvalue()
