"""Known-answer tests for statistics and inter-rater agreement.

Expected values come from published references or were computed once with
SciPy 1.18.1 and scikit-learn 1.10.0 (recorded below), not by re-running the
implementation under test. When SciPy is installed, the cross-check tests
also compare against it directly; they are skipped otherwise.
"""

import math

import pytest

from judge_api.evaluation.agreement import (
    krippendorff_alpha,
    raw_agreement,
    weighted_kappa,
)
from judge_api.evaluation.statistics import (
    MIN_PAIRS,
    cluster_bootstrap,
    describe,
    holm,
    mcnemar_exact,
    paired,
    quantile,
    sign_flip_permutation,
    wilcoxon,
)

# Krippendorff (2011), "Computing Krippendorff's Alpha-Reliability", worked
# example: 4 coders, 12 units, missing values. Published alpha: nominal
# 0.743, ordinal 0.815, interval 0.849.
N = None
KRIPPENDORFF = {
    "A": [1, 2, 3, 3, 2, 1, 4, 1, 2, N, N, N],
    "B": [1, 2, 3, 3, 2, 2, 4, 1, 2, 5, N, 3],
    "C": [N, 3, 3, 3, 2, 3, 4, 2, 2, 5, 1, N],
    "D": [1, 2, 3, 3, 2, 4, 4, 1, 2, 5, 1, N],
}


def units():
    return {str(i): {r: KRIPPENDORFF[r][i] for r in KRIPPENDORFF} for i in range(12)}


@pytest.mark.parametrize(
    ("level", "expected"), [("nominal", 0.743), ("ordinal", 0.815), ("interval", 0.849)]
)
def test_krippendorff_alpha_matches_published_example(level, expected):
    assert round(krippendorff_alpha(units(), level), 3) == expected


def test_alpha_ignores_unpairable_units_and_handles_perfect_agreement():
    perfect = {"a": {"x": 2, "y": 2}, "b": {"x": 4, "y": 4}, "c": {"x": 1, "y": None}}
    assert krippendorff_alpha(perfect, "ordinal") == pytest.approx(1.0)
    assert krippendorff_alpha({"a": {"x": 3, "y": None}}) is None


# Two raters, 12 items. scikit-learn 1.10.0 cohen_kappa_score(labels=[1..5]):
# quadratic 0.8577075098814229, linear 0.6666666666666667.
RATER_A = [1, 2, 3, 4, 5, 3, 2, 4, 5, 1, 2, 3]
RATER_B = [1, 3, 3, 4, 4, 3, 1, 5, 5, 2, 2, 4]


def test_weighted_kappa_matches_reference_values():
    pairs = list(zip(RATER_A, RATER_B, strict=True))
    assert weighted_kappa(pairs) == pytest.approx(0.8577075098814229, abs=1e-12)
    assert weighted_kappa(pairs, weights="linear") == pytest.approx(
        0.6666666666666667, abs=1e-12
    )
    assert raw_agreement(pairs) == pytest.approx(6 / 12)


def test_holm_adjustment_by_hand():
    # Sorted p: 0.005, 0.01, 0.03, 0.04 with m = 4:
    # 0.005*4 = 0.02; 0.01*3 = 0.03; 0.03*2 = 0.06; 0.04*1 = 0.04 -> 0.06 (monotone)
    adjusted = holm({"a": 0.01, "b": 0.04, "c": 0.03, "d": 0.005, "e": None})
    assert adjusted == {
        "a": pytest.approx(0.03),
        "b": pytest.approx(0.06),
        "c": pytest.approx(0.06),
        "d": pytest.approx(0.02),
        "e": None,
    }


def test_mcnemar_exact_by_hand():
    # b = 2, c = 9: two-sided binomial tail 2 * P(X <= 2 | n = 11, p = 0.5)
    # = 2 * (1 + 11 + 55) / 2048 = 0.0654296875
    assert mcnemar_exact(2, 9) == pytest.approx(0.0654296875)
    assert mcnemar_exact(0, 0) == 1.0
    assert mcnemar_exact(5, 5) == 1.0


def test_wilcoxon_exact_by_hand():
    # d = [1, 2, 3, 4, 5, 6, -7]: W+ = 21, W- = 7, n = 7 (2^7 = 128 subsets).
    # P(W <= 7) = 19 / 128, two-sided p = 38 / 128 = 0.296875.
    result = wilcoxon([1, 2, 3, 4, 5, 6, -7, 0])
    assert result.n == 7
    assert result.w_plus == 21
    assert result.method == "exact"
    assert result.p_value == pytest.approx(38 / 128)
    assert result.rank_biserial == pytest.approx((21 - 7) / 28)


def test_wilcoxon_tied_values_use_normal_approximation():
    # SciPy 1.18.1: wilcoxon([1,2,2,3,-1,4,5,-2,3,3], correction=True,
    # method="approx").pvalue = 0.02749596793801714
    result = wilcoxon([1, 2, 2, 3, -1, 4, 5, -2, 3, 3])
    assert result.method == "normal approximation"
    assert result.p_value == pytest.approx(0.02749596793801714, rel=1e-9)


def test_quantile_and_describe_use_linear_interpolation():
    assert quantile([1, 5, 2, 8, 3], 0.25) == 2.0
    assert quantile([1, 2, 3, 4], 0.5) == 2.5
    stats = describe([1, None, 3, 2])
    assert (stats.n, stats.median, stats.q1, stats.q3) == (3, 2, 1.5, 2.5)
    assert describe([None]).mean is None


def test_permutation_is_exact_on_families():
    # Six families, every difference +1: only the all-positive and all-negative
    # sign patterns are as extreme, so p = 2 / 64.
    p, method = sign_flip_permutation([[1.0]] * 6, seed=1)
    assert method == "exact"
    assert p == pytest.approx(2 / 64)


def test_bootstrap_interval_contains_mean_and_is_deterministic():
    clusters = [[0.1], [0.2], [0.3], [0.4], [0.5, 0.5]]
    first = cluster_bootstrap(clusters, seed=7, draws=500)
    assert first == cluster_bootstrap(clusters, seed=7, draws=500)
    assert first[0] <= 0.333 <= first[1]


def test_paired_comparison_lists_missing_cases_and_refuses_small_samples():
    values = {
        ("c1", "a"): [0.0],
        ("c1", "b"): [1.0],
        ("c2", "a"): [0.5],
        ("c2", "b"): [None],  # missing: c2 leaves the comparison, listed
        ("c3", "a"): [0.2, 0.4],  # repetitions are averaged first: 0.3
        ("c3", "b"): [0.3],
    }
    result = paired("m", "a", "b", values, {}, seed=1)
    assert result.n_pairs == 2
    assert result.excluded_cases == ["c2"]
    assert result.mean_difference == pytest.approx((1.0 + 0.0) / 2)
    assert result.permutation_p is None and result.ci_low is None
    assert "no inferential statistics" in result.note


def test_paired_comparison_clusters_variants_of_one_family():
    values = {}
    families = {}
    for index in range(MIN_PAIRS + 2):
        case = f"c{index}"
        families[case] = f"f{index // 2}"  # two variants per family
        values[(case, "a")] = [0.0]
        values[(case, "b")] = [1.0]
    result = paired("m", "a", "b", values, families, seed=3, binary=True)
    assert result.n_pairs == MIN_PAIRS + 2
    assert result.n_clusters == (MIN_PAIRS + 2) // 2
    # Four families, all +: exact permutation p = 2 / 16.
    assert result.permutation_p == pytest.approx(2 / 16)
    assert result.discordant == (0, MIN_PAIRS + 2)
    assert "resample families" in result.note


def test_cross_check_with_scipy_when_available():
    stats = pytest.importorskip("scipy.stats")
    for d in (
        [0.31, -0.12, 0.44, 0.05, 0.27, -0.33, 0.18],
        [0.1 * ((i * 7) % 11 - 4) + 0.01 * i for i in range(30)],
    ):
        ours = wilcoxon(d)
        theirs = stats.wilcoxon(d, zero_method="wilcox", correction=True)
        assert ours.p_value == pytest.approx(theirs.pvalue, rel=1e-6)
    assert mcnemar_exact(3, 12) == pytest.approx(stats.binomtest(3, 15).pvalue)
    assert math.isclose(quantile([3, 1, 4, 1, 5, 9, 2, 6], 0.9), 6.9)
