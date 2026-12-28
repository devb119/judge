"""Retrieval metrics, version 2.

Version 1 (Recall@5, Recall@10, MRR@10, citation correctness, wrong-version
hits, latency) is computed in ``evaluation.py`` and left unchanged so earlier
results stay comparable. Version 2 adds rank-aware and behavioural measures
from the same per-query records:

- nDCG@10 with binary relevance, Precision@5/@10, Success@1/@5/@10 and
  R-precision over the scored queries (the same set v1 scores);
- coverage behaviour on queries with no expected provision: whether the
  service returned nothing or attached a coverage notice, and how many
  passages it returned without one;
- ambiguity agreement between the benchmark flag and the response flag;
- percentile bootstrap intervals over queries for Recall@10, MRR@10 and
  nDCG@10, and paired sign-flip permutation tests between modes.

Queries are not independent legal cases: several target the same Act or
provision family, and the benchmark has 28 queries. Intervals and p-values
describe this query set only and are labelled exploratory. Citation identity
checks say nothing about substantive applicability.
"""

from __future__ import annotations

import math
import random
from statistics import fmean
from typing import Any

from judge_api.evaluation.statistics import sign_flip_permutation

METRICS_VERSION = "retrieval-metrics-2"
BOOTSTRAP_DRAWS = 4000
BOOTSTRAP_SEED = 20261228


def dcg(relevant_ranks: list[int], k: int) -> float:
    return sum(1 / math.log2(rank + 1) for rank in relevant_ranks if rank <= k)


def ndcg(relevant_ranks: list[int], expected: int, k: int = 10) -> float:
    """Binary-relevance nDCG@k. The ideal ranking places every expected
    provision first, up to k."""
    if expected <= 0:
        raise ValueError("nDCG needs at least one expected provision.")
    ideal = sum(1 / math.log2(rank + 1) for rank in range(1, min(expected, k) + 1))
    return dcg(relevant_ranks, k) / ideal


def precision(relevant_ranks: list[int], k: int) -> float:
    return sum(rank <= k for rank in relevant_ranks) / k


def r_precision(relevant_ranks: list[int], expected: int) -> float:
    return sum(rank <= expected for rank in relevant_ranks) / expected


def per_query(record: dict[str, Any]) -> dict[str, float] | None:
    """Rank metrics for one scored query, or None when it is not scored."""
    expected = record.get("expected_count") or 0
    if not record.get("scored") or expected == 0:
        return None
    ranks = sorted(record.get("relevant_ranks") or [])
    first = ranks[0] if ranks else None
    return {
        "recall_at_10": sum(r <= 10 for r in ranks) / expected,
        "mrr_at_10": (1 / first) if first and first <= 10 else 0.0,
        "ndcg_at_10": ndcg(ranks, expected, 10),
        "precision_at_5": precision(ranks, 5),
        "precision_at_10": precision(ranks, 10),
        "success_at_1": float(bool(first) and first <= 1),
        "success_at_5": float(bool(first) and first <= 5),
        "success_at_10": float(bool(first) and first <= 10),
        "r_precision": r_precision(ranks, expected),
    }


def bootstrap_interval(
    values: list[float], *, seed: int = BOOTSTRAP_SEED, draws: int = BOOTSTRAP_DRAWS
) -> tuple[float, float] | None:
    """95% percentile interval for the mean, resampling queries."""
    if len(values) < 2:
        return None
    rng = random.Random(seed)
    n = len(values)
    means = sorted(
        fmean(values[rng.randrange(n)] for _ in range(n)) for _ in range(draws)
    )
    low = means[int(0.025 * draws)]
    high = means[min(draws - 1, int(math.ceil(0.975 * draws)) - 1)]
    return low, high


def coverage_behaviour(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Queries without expected provisions: did the service decline or warn?"""
    uncovered = [r for r in records if not r.get("expected_coverage")]
    declined = [
        r for r in uncovered if r.get("hits", 0) == 0 or r.get("coverage_codes")
    ]
    unflagged = [
        r for r in uncovered if r.get("hits", 0) > 0 and not r.get("coverage_codes")
    ]
    return {
        "queries": len(uncovered),
        "declined_or_flagged": len(declined),
        "returned_passages_without_notice": len(unflagged),
        "unflagged_query_ids": [r["id"] for r in unflagged],
        "note": "A coverage notice or an empty result counts as declining. "
        "Passages returned without a notice for an out-of-corpus query are "
        "candidates the agents must not treat as authority.",
    }


def ambiguity_agreement(records: list[dict[str, Any]]) -> dict[str, int]:
    counts = {"both": 0, "expected_only": 0, "response_only": 0, "neither": 0}
    for r in records:
        expected, flagged = bool(r.get("expected_ambiguity")), bool(r.get("ambiguous"))
        key = (
            "both"
            if expected and flagged
            else "expected_only"
            if expected
            else "response_only"
            if flagged
            else "neither"
        )
        counts[key] += 1
    return counts


def summarise(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Version 2 metrics for one retrieval mode."""
    rows = {r["id"]: m for r in records if (m := per_query(r)) is not None}
    names = (
        "recall_at_10",
        "mrr_at_10",
        "ndcg_at_10",
        "precision_at_5",
        "precision_at_10",
        "success_at_1",
        "success_at_5",
        "success_at_10",
        "r_precision",
    )
    means = {
        name: round(fmean(m[name] for m in rows.values()), 4) if rows else None
        for name in names
    }
    intervals = {}
    for name in ("recall_at_10", "mrr_at_10", "ndcg_at_10"):
        interval = bootstrap_interval([m[name] for m in rows.values()])
        intervals[name] = [round(v, 4) for v in interval] if interval else None
    return {
        "metrics_version": METRICS_VERSION,
        "scored_queries": len(rows),
        "means": means,
        "bootstrap_95": intervals,
        "per_query": rows,
        "coverage_behaviour": coverage_behaviour(records),
        "ambiguity_agreement": ambiguity_agreement(records),
    }


def compare_modes(
    summaries: dict[str, dict[str, Any]], metric: str = "ndcg_at_10"
) -> list[dict[str, Any]]:
    """Paired comparisons on queries scored in both modes (b - a)."""
    modes = list(summaries)
    out = []
    for i, a in enumerate(modes):
        for b in modes[i + 1 :]:
            qa, qb = summaries[a]["per_query"], summaries[b]["per_query"]
            shared = sorted(set(qa) & set(qb))
            diffs = [qb[q][metric] - qa[q][metric] for q in shared]
            entry = {
                "metric": metric,
                "mode_a": a,
                "mode_b": b,
                "paired_queries": len(shared),
                "mean_difference": round(fmean(diffs), 4) if diffs else None,
                "permutation_p": None,
                "method": None,
                "evidence": "exploratory (query-level, not case-level)",
            }
            if len(shared) >= 6 and any(diffs):
                p, method = sign_flip_permutation(
                    [[d] for d in diffs], seed=BOOTSTRAP_SEED
                )
                entry["permutation_p"] = round(p, 4)
                entry["method"] = method
            out.append(entry)
    return out
