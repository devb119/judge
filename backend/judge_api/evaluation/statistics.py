"""Paired, case-level statistics without third-party numerical libraries.

The unit of analysis is the benchmark case. Repetitions of one case and
condition are averaged before comparison. Claims, events and agent
executions are never treated as independent observations. Perturbation
variants of one scenario family form a cluster: bootstrap resampling and
permutation tests operate on families, not on correlated variants.

Guardrails: tests are not run below ``MIN_PAIRS`` paired cases, and every
result carries its sample size and its stage label. Pilot results are
exploratory; mock-provider results are engineering validation only.
"""

import math
import random
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import product
from statistics import fmean, median, stdev

MIN_PAIRS = 6
EXACT_PERMUTATION_CLUSTERS = 16
EXACT_WILCOXON_MAX = 50


def quantile(values: Sequence[float], q: float) -> float:
    """Linear interpolation between order statistics (type 7, as R and NumPy)."""
    ordered = sorted(values)
    if not ordered:
        raise ValueError("No values.")
    position = (len(ordered) - 1) * q
    low = math.floor(position)
    high = math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


@dataclass
class Describe:
    n: int
    mean: float | None
    median: float | None
    q1: float | None
    q3: float | None
    p90: float | None
    minimum: float | None
    maximum: float | None


def describe(values: Sequence[float | None]) -> Describe:
    data = [float(v) for v in values if v is not None]
    if not data:
        return Describe(0, None, None, None, None, None, None, None)
    return Describe(
        n=len(data),
        mean=fmean(data),
        median=median(data),
        q1=quantile(data, 0.25),
        q3=quantile(data, 0.75),
        p90=quantile(data, 0.9),
        minimum=min(data),
        maximum=max(data),
    )


def holm(p_values: dict[str, float | None]) -> dict[str, float | None]:
    """Holm-Bonferroni adjusted p-values (step-down, monotone)."""
    present = sorted((p, k) for k, p in p_values.items() if p is not None)
    m = len(present)
    adjusted: dict[str, float | None] = dict.fromkeys(p_values)
    running = 0.0
    for index, (p, key) in enumerate(present):
        running = max(running, min(1.0, (m - index) * p))
        adjusted[key] = running
    return adjusted


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar test on discordant pairs b (A only) and c (B only)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2**n
    return min(1.0, 2 * tail)


def _ranks(values: Sequence[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        rank = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[order[k]] = rank
        i = j + 1
    return ranks


@dataclass
class Wilcoxon:
    n: int  # non-zero differences used
    w_plus: float
    p_value: float | None
    method: str
    rank_biserial: float | None


def wilcoxon(differences: Sequence[float]) -> Wilcoxon:
    """Wilcoxon signed-rank test, zero differences dropped ("wilcox" method).

    Exact null distribution when there are no ties and n <= 50 (as SciPy);
    otherwise the normal approximation with tie and continuity corrections.
    """
    d = [x for x in differences if x != 0]
    n = len(d)
    if n == 0:
        return Wilcoxon(0, 0.0, None, "no non-zero differences", None)
    ranks = _ranks([abs(x) for x in d])
    w_plus = sum(r for r, x in zip(ranks, d, strict=True) if x > 0)
    total = n * (n + 1) / 2
    rank_biserial = (w_plus - (total - w_plus)) / total
    ties = len(set(ranks)) != n
    if not ties and n <= EXACT_WILCOXON_MAX:
        # Number of subsets of {1..n} with each possible rank sum.
        counts = [0] * (int(total) + 1)
        counts[0] = 1
        for r in range(1, n + 1):
            for s in range(int(total), r - 1, -1):
                counts[s] += counts[s - r]
        w = min(w_plus, total - w_plus)
        tail = sum(counts[: int(w) + 1]) / 2**n
        return Wilcoxon(n, w_plus, min(1.0, 2 * tail), "exact", rank_biserial)
    mean = total / 2
    groups = defaultdict(int)
    for r in ranks:
        groups[r] += 1
    variance = (
        n * (n + 1) * (2 * n + 1) / 24 - sum(t**3 - t for t in groups.values()) / 48
    )
    if variance <= 0:
        return Wilcoxon(n, w_plus, None, "degenerate", rank_biserial)
    z = (abs(w_plus - mean) - 0.5) / math.sqrt(variance)
    p = math.erfc(max(z, 0) / math.sqrt(2))
    return Wilcoxon(n, w_plus, min(1.0, p), "normal approximation", rank_biserial)


def sign_flip_permutation(
    clusters: Sequence[Sequence[float]], *, seed: int, draws: int = 20_000
) -> tuple[float, str]:
    """Two-sided paired permutation test on the mean difference.

    Signs are flipped per cluster (scenario family), which respects the
    dependence between variants. Exact enumeration for up to 16 clusters.
    """
    sums = [sum(c) for c in clusters]
    count = sum(len(c) for c in clusters)
    observed = abs(sum(sums)) / count
    if len(sums) <= EXACT_PERMUTATION_CLUSTERS:
        extreme = total = 0
        for signs in product((1, -1), repeat=len(sums)):
            total += 1
            stat = abs(sum(s * v for s, v in zip(signs, sums, strict=True))) / count
            extreme += stat >= observed - 1e-12
        return extreme / total, "exact"
    rng = random.Random(seed)
    extreme = 0
    for _ in range(draws):
        stat = abs(sum(v if rng.random() < 0.5 else -v for v in sums)) / count
        extreme += stat >= observed - 1e-12
    return (extreme + 1) / (draws + 1), f"monte carlo ({draws} draws)"


def cluster_bootstrap(
    clusters: Sequence[Sequence[float]],
    *,
    seed: int,
    draws: int = 4000,
    level: float = 0.95,
) -> tuple[float, float]:
    """Percentile confidence interval for the mean, resampling clusters."""
    rng = random.Random(seed)
    k = len(clusters)
    stats = []
    for _ in range(draws):
        sample = [clusters[rng.randrange(k)] for _ in range(k)]
        values = [v for c in sample for v in c]
        stats.append(fmean(values))
    alpha = (1 - level) / 2
    return quantile(stats, alpha), quantile(stats, 1 - alpha)


@dataclass
class PairedComparison:
    metric: str
    condition_a: str
    condition_b: str
    n_pairs: int
    n_clusters: int
    mean_a: float | None
    mean_b: float | None
    mean_difference: float | None  # b - a
    ci_low: float | None = None
    ci_high: float | None = None
    cohens_dz: float | None = None
    wilcoxon_p: float | None = None
    wilcoxon_method: str | None = None
    rank_biserial: float | None = None
    permutation_p: float | None = None
    permutation_method: str | None = None
    mcnemar_p: float | None = None
    discordant: tuple[int, int] | None = None
    holm_p: float | None = None
    excluded_cases: list[str] = field(default_factory=list)
    note: str = ""


def paired(
    metric: str,
    a: str,
    b: str,
    values: dict[tuple[str, str], list[float | None]],
    families: dict[str, str],
    *,
    seed: int,
    binary: bool = False,
) -> PairedComparison:
    """Compare conditions a and b on one metric.

    ``values[(case, condition)]`` holds that cell's repetitions. A case enters
    the comparison only if both cells have at least one non-missing value;
    others are listed in ``excluded_cases`` (never silently dropped).
    """
    cases = sorted({case for case, _ in values})
    pairs, excluded = [], []
    for case in cases:
        xs = [v for v in values.get((case, a), []) if v is not None]
        ys = [v for v in values.get((case, b), []) if v is not None]
        if not xs or not ys:
            excluded.append(case)
            continue
        pairs.append((case, fmean(float(x) for x in xs), fmean(float(y) for y in ys)))
    clusters: dict[str, list[float]] = defaultdict(list)
    for case, x, y in pairs:
        clusters[families.get(case, case)].append(y - x)
    result = PairedComparison(
        metric=metric,
        condition_a=a,
        condition_b=b,
        n_pairs=len(pairs),
        n_clusters=len(clusters),
        mean_a=fmean(p[1] for p in pairs) if pairs else None,
        mean_b=fmean(p[2] for p in pairs) if pairs else None,
        mean_difference=fmean(p[2] - p[1] for p in pairs) if pairs else None,
        excluded_cases=excluded,
    )
    if len(pairs) < MIN_PAIRS or len(clusters) < 2:
        result.note = (
            f"Only {len(pairs)} paired cases in {len(clusters)} families: no "
            f"inferential statistics (minimum {MIN_PAIRS} pairs, 2 families)."
        )
        return result
    diffs = [y - x for _, x, y in pairs]
    groups = list(clusters.values())
    result.ci_low, result.ci_high = cluster_bootstrap(groups, seed=seed)
    spread = stdev(diffs) if len(diffs) > 1 else 0.0
    result.cohens_dz = None if spread == 0 else fmean(diffs) / spread
    test = wilcoxon(diffs)
    result.wilcoxon_p, result.wilcoxon_method = test.p_value, test.method
    result.rank_biserial = test.rank_biserial
    result.permutation_p, result.permutation_method = sign_flip_permutation(
        groups, seed=seed
    )
    if binary:
        b_only = sum(1 for _, x, y in pairs if y >= 0.5 > x)
        a_only = sum(1 for _, x, y in pairs if x >= 0.5 > y)
        result.discordant = (a_only, b_only)
        result.mcnemar_p = mcnemar_exact(a_only, b_only)
    if len(clusters) < len(pairs):
        result.note = (
            "Cases share scenario families; the bootstrap and permutation test "
            "resample families. The Wilcoxon and McNemar tests assume independent "
            "cases and are reported for reference only."
        )
    return result
