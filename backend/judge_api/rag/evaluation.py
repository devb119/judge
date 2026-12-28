import json
from collections import Counter
from math import ceil
from pathlib import Path
from statistics import median
from time import perf_counter
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from judge_api.legislation.models import LegalDocument, LegalProvision, LegalVersion
from judge_api.rag.metrics_v2 import compare_modes, summarise
from judge_api.rag.retrieval import search
from judge_api.rag.schemas import SearchRequest
from judge_api.rag.temporal import covers
from judge_api.settings import Settings

BENCHMARK = Path(__file__).with_name("benchmark.json")


def first_ranks(returned: list[tuple], expected: set[tuple]) -> list[int]:
    """1-based rank of the first hit for each expected provision found, so a
    provision returned twice counts once (as v1 recall does)."""
    seen: dict[tuple, int] = {}
    for rank, key in enumerate(returned, 1):
        if key in expected and key not in seen:
            seen[key] = rank
    return sorted(seen.values())


async def evaluate(
    session: AsyncSession, settings: Settings, allow_remote: bool
) -> dict:
    cases = json.loads(BENCHMARK.read_text(encoding="utf-8"))
    modes = ("lexical", "semantic", "hybrid")
    rows = (
        await session.execute(
            select(LegalProvision, LegalDocument, LegalVersion)
            .join(
                LegalVersion,
                LegalProvision.version_id == LegalVersion.id,
            )
            .join(LegalDocument, LegalDocument.id == LegalVersion.document_id)
        )
    ).all()
    authentic = {(p.version_id, p.path): (p, d, v) for p, d, v in rows}
    targets = {
        (d.official_id, p.source_anchor, str(v.effective_from)) for p, d, v in rows
    }
    absent = sorted(
        {tuple(expected) for case in cases for expected in case["expected"]} - targets
    )
    if absent:
        raise ValueError(
            f"Benchmark source provisions or versions are missing: {absent}"
        )

    results = {}
    for mode in modes:
        recalls, reciprocal, latencies, details = [], [], [], []
        ranked_only = []
        actual_modes = Counter()
        execution_paths = Counter()
        correct = cited = wrong_version = usage = 0
        for case in cases:
            args = SearchRequest.model_validate(
                {
                    key: value
                    for key, value in case.items()
                    if key not in {"expected", "id", "ambiguous"}
                }
                | {
                    "mode": mode,
                    "context_budget": 0,
                    "allow_remote": allow_remote,
                }
            )
            start = perf_counter()
            response = await search(session, args, settings)
            actual_modes[response.actual_mode] += 1
            path = response.actual_mode
            if response.actual_mode == "exact":
                path = "exact_reference"
            elif response.embedding_provider:
                path = f"{response.embedding_provider}_{response.actual_mode}"
            elif mode != "lexical" and response.actual_mode == "lexical":
                path = "lexical_fallback"
            execution_paths[path] += 1
            latencies.append((perf_counter() - start) * 1000)
            expected = {tuple(item) for item in case["expected"]}
            expected_dates = {act: day for act, _, day in expected}
            returned = []
            for hit in response.hits:
                cite = hit.citation
                returned.append(
                    (cite.official_id, cite.source_anchor, str(cite.effective_from))
                )
                cited += 1
                record = authentic.get((cite.version_id, cite.provision_path))
                if not record:
                    continue
                provision, document, version = record
                requested_date = args.as_of_date
                wrong_version += int(
                    (requested_date is not None and not covers(version, requested_date))
                    or (
                        document.official_id in expected_dates
                        and expected_dates[document.official_id]
                        != str(version.effective_from)
                    )
                )
                fragment = (
                    f"#{quote(provision.source_anchor, safe='')}"
                    if provision.source_anchor
                    else ""
                )
                correct += int(
                    cite.official_id == document.official_id
                    and cite.source_anchor == provision.source_anchor
                    and cite.citation_url == version.citation_url + fragment
                    and cite.effective_from == version.effective_from
                    and cite.effective_to == version.effective_to
                    and all(
                        (version.id, path) in authentic for path in hit.source_paths
                    )
                )
            first = next(
                (rank for rank, key in enumerate(returned, 1) if key in expected), None
            )
            recall = (
                [
                    len(expected.intersection(returned[:k])) / len(expected)
                    for k in (5, 10)
                ]
                if expected
                else None
            )
            scored = recall is not None and response.actual_mode in (mode, "exact")
            if scored:
                recalls.append(recall)
                reciprocal.append(1 / first if first else 0)
                if response.actual_mode == mode:
                    ranked_only.append((*recall, 1 / first if first else 0))
            usage += response.api_input_tokens or 0
            details.append(
                {
                    "id": case["id"],
                    "actual_mode": response.actual_mode,
                    "execution_path": path,
                    "embedding_provider": response.embedding_provider,
                    "coverage_codes": [item.code for item in response.coverage],
                    "first_relevant_rank": first,
                    "recall_at_5": recall[0] if recall else None,
                    "recall_at_10": recall[1] if recall else None,
                    "hits": len(returned),
                    "expected_coverage": bool(expected),
                    "ambiguous": response.ambiguous,
                    "expected_ambiguity": bool(case.get("ambiguous")),
                    "warnings": response.warnings,
                    # Version 2 inputs; v1 fields above are unchanged.
                    "scored": scored,
                    "expected_count": len(expected),
                    "relevant_ranks": first_ranks(returned, expected),
                }
            )
        results[mode] = {
            "actual_modes": dict(actual_modes),
            "execution_paths": dict(execution_paths),
            "scored_cases": len(recalls),
            "recall_at_5": round(sum(row[0] for row in recalls) / len(recalls), 4)
            if recalls
            else None,
            "recall_at_10": round(sum(row[1] for row in recalls) / len(recalls), 4)
            if recalls
            else None,
            "mrr_at_10": round(sum(reciprocal) / len(reciprocal), 4)
            if reciprocal
            else None,
            "citation_correctness": {"correct": correct, "checked": cited},
            "wrong_version_hits": wrong_version,
            "ranked_only": {
                "cases": len(ranked_only),
                **{
                    key: round(
                        sum(row[index] for row in ranked_only) / len(ranked_only), 4
                    )
                    if ranked_only
                    else None
                    for index, key in enumerate(
                        ("recall_at_5", "recall_at_10", "mrr_at_10")
                    )
                },
            },
            "latency_ms_p50": round(median(latencies), 2),
            "latency_ms_p95": round(
                sorted(latencies)[ceil(len(latencies) * 0.95) - 1], 2
            ),
            "actual_api_input_tokens": usage,
            "cases": details,
            "metrics_v2": summarise(details),
        }
    return {
        "benchmark_cases": len(cases),
        "provider": settings.rag_provider,
        "modes": results,
        "metrics_v2_comparisons": compare_modes(
            {mode: results[mode]["metrics_v2"] for mode in modes}
        ),
    }
