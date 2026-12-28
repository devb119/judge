"""Inter-rater agreement for rubric annotations.

Raw agreement, Cohen's weighted kappa (two raters) and Krippendorff's alpha
(any number of raters, missing values allowed). "N/A" ratings are missing
values, never zeros.
"""

from collections import Counter, defaultdict
from collections.abc import Sequence
from itertools import permutations


def raw_agreement(pairs: Sequence[tuple[int, int]]) -> float | None:
    if not pairs:
        return None
    return sum(a == b for a, b in pairs) / len(pairs)


def weighted_kappa(
    pairs: Sequence[tuple[int, int]],
    categories: Sequence[int] = (1, 2, 3, 4, 5),
    weights: str = "quadratic",
) -> float | None:
    """Cohen's weighted kappa for two raters on ordered categories."""
    if not pairs:
        return None
    index = {c: i for i, c in enumerate(categories)}
    k = len(categories)
    n = len(pairs)
    observed = [[0.0] * k for _ in range(k)]
    for a, b in pairs:
        observed[index[a]][index[b]] += 1 / n
    rows = [sum(r) for r in observed]
    cols = [sum(observed[i][j] for i in range(k)) for j in range(k)]

    def weight(i: int, j: int) -> float:
        distance = abs(i - j) / (k - 1)
        return distance**2 if weights == "quadratic" else distance

    disagreement = sum(
        weight(i, j) * observed[i][j] for i in range(k) for j in range(k)
    )
    expected = sum(weight(i, j) * rows[i] * cols[j] for i in range(k) for j in range(k))
    if expected == 0:
        return None
    return 1 - disagreement / expected


def krippendorff_alpha(
    units: dict[str, dict[str, float | None]], level: str = "ordinal"
) -> float | None:
    """Krippendorff's alpha. ``units[item][rater]`` is a rating or None.

    ``level`` is "nominal", "ordinal" or "interval". Units with fewer than two
    ratings are not pairable and are ignored, as the coefficient prescribes.
    """
    values_by_unit = {
        u: [v for v in r.values() if v is not None] for u, r in units.items()
    }
    values_by_unit = {u: v for u, v in values_by_unit.items() if len(v) >= 2}
    if not values_by_unit:
        return None
    # Coincidence matrix.
    coincidence: dict[tuple[float, float], float] = defaultdict(float)
    for values in values_by_unit.values():
        m = len(values)
        for a, b in permutations(range(m), 2):
            coincidence[(values[a], values[b])] += 1 / (m - 1)
    totals: Counter = Counter()
    for (c, _), count in coincidence.items():
        totals[c] += count
    n = sum(totals.values())
    categories = sorted(totals)

    def delta(c: float, k: float) -> float:
        if level == "nominal":
            return 0.0 if c == k else 1.0
        if level == "interval":
            return (c - k) ** 2
        # Ordinal: squared sum of marginal frequencies between c and k.
        lo, hi = sorted((c, k))
        between = sum(totals[g] for g in categories if lo <= g <= hi)
        return (between - (totals[c] + totals[k]) / 2) ** 2

    observed = sum(count * delta(c, k) for (c, k), count in coincidence.items())
    expected = sum(
        totals[c] * totals[k] * delta(c, k) for c in categories for k in categories
    ) / (n - 1)
    if expected == 0:
        return None
    return 1 - observed / expected
