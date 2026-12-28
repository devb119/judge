"""Known-answer tests for retrieval metrics v2 (hand-computed values)."""

import math

import pytest

from judge_api.rag.evaluation import first_ranks
from judge_api.rag.metrics_v2 import (
    ambiguity_agreement,
    bootstrap_interval,
    compare_modes,
    coverage_behaviour,
    ndcg,
    per_query,
    precision,
    r_precision,
    summarise,
)


def test_ndcg_matches_hand_computation():
    # Two expected provisions, found at ranks 1 and 3.
    dcg = 1 / math.log2(2) + 1 / math.log2(4)  # 1 + 0.5
    ideal = 1 / math.log2(2) + 1 / math.log2(3)  # 1 + 0.6309
    assert ndcg([1, 3], 2) == pytest.approx(dcg / ideal)
    assert ndcg([1, 2], 2) == pytest.approx(1.0)
    assert ndcg([], 1) == 0.0
    # Hits beyond k do not count.
    assert ndcg([11], 1, k=10) == 0.0
    with pytest.raises(ValueError):
        ndcg([1], 0)


def test_precision_and_r_precision():
    assert precision([1, 3], 5) == pytest.approx(0.4)
    assert precision([1, 3], 10) == pytest.approx(0.2)
    assert r_precision([1, 3], 2) == pytest.approx(0.5)


def test_first_ranks_counts_each_expected_provision_once():
    a, b, c = ("act", "s1", "d"), ("act", "s2", "d"), ("act", "s3", "d")
    assert first_ranks([c, a, a, b], {a, b}) == [2, 4]
    assert first_ranks([c], {a}) == []


def test_per_query_scores_only_scored_queries():
    record = {"id": "q", "scored": True, "expected_count": 2, "relevant_ranks": [2]}
    row = per_query(record)
    assert row["recall_at_10"] == 0.5
    assert row["mrr_at_10"] == 0.5
    assert row["success_at_1"] == 0.0
    assert row["success_at_5"] == 1.0
    assert per_query({**record, "scored": False}) is None
    assert per_query({**record, "expected_count": 0}) is None


def test_coverage_behaviour_and_ambiguity_agreement():
    records = [
        {"id": "a", "expected_coverage": False, "hits": 0, "coverage_codes": []},
        {"id": "b", "expected_coverage": False, "hits": 3, "coverage_codes": ["gap"]},
        {"id": "c", "expected_coverage": False, "hits": 10, "coverage_codes": []},
        {"id": "d", "expected_coverage": True, "hits": 10, "coverage_codes": []},
    ]
    result = coverage_behaviour(records)
    assert result["queries"] == 3
    assert result["declined_or_flagged"] == 2
    assert result["unflagged_query_ids"] == ["c"]
    flags = [
        {"expected_ambiguity": True, "ambiguous": True},
        {"expected_ambiguity": True, "ambiguous": False},
        {"expected_ambiguity": False, "ambiguous": True},
        {"expected_ambiguity": False, "ambiguous": False},
    ]
    assert ambiguity_agreement(flags) == {
        "both": 1,
        "expected_only": 1,
        "response_only": 1,
        "neither": 1,
    }


def test_bootstrap_interval_brackets_the_mean_and_needs_two_values():
    values = [0.0, 0.5, 1.0, 1.0, 0.5, 0.0, 1.0]
    low, high = bootstrap_interval(values)
    mean = sum(values) / len(values)
    assert low <= mean <= high
    assert bootstrap_interval([1.0]) is None
    # Constant data gives a degenerate interval.
    assert bootstrap_interval([0.5] * 5) == (0.5, 0.5)


def test_summarise_and_compare_modes():
    def records(ranks):
        return [
            {"id": f"q{i}", "scored": True, "expected_count": 1, "relevant_ranks": r}
            for i, r in enumerate(ranks)
        ]

    lexical = summarise(records([[1], [1], [2], [1], [], [3], [1]]))
    semantic = summarise(records([[2], [1], [5], [], [], [3], [4]]))
    assert lexical["scored_queries"] == 7
    assert lexical["means"]["success_at_1"] == pytest.approx(4 / 7, abs=1e-4)
    result = compare_modes({"lexical": lexical, "semantic": semantic})
    assert result[0]["paired_queries"] == 7
    assert result[0]["mean_difference"] < 0
    assert 0 < result[0]["permutation_p"] <= 1
    assert result[0]["evidence"].startswith("exploratory")
