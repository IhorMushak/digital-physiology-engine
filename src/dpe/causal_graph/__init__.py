"""Causal graph for subsystem interactions.

Tracks directed edges between vital sign subsystems,
showing how one subsystem influences another with a lag.

Example edges:
- Liquidity → Volatility: order book depth affects price volatility
- Leverage → Stress: high leverage amplifies stress conditions
- Fear → Activity: sentiment drives trading activity
"""

import time
from itertools import pairwise

from dpe.models import CausalEdge, CausalGraphSnapshot

__all__ = ["CausalEdge", "CausalGraphSnapshot", "calculate_causal_edges"]

# Default causal graph structure (learned from data, can be updated).
# Every vital sign is stress oriented (higher score = worse), so a causal
# relation between two subsystems is positive when both deteriorate together.
# (source, target, prior_correlation, prior_lag_seconds)
_DEFAULT_EDGES = [
    ("liquidity", "volatility", 0.4, 30),   # Drying liquidity → higher volatility
    ("volatility", "liquidity", 0.5, 60),    # High volatility → liquidity withdrawal
    ("leverage", "stress", 0.7, 120),        # High leverage → stress conditions
    ("stress", "leverage", -0.3, 180),       # Stress → deleveraging
    ("fear", "activity", 0.6, 30),           # Fear → panic trading (more activity)
    ("activity", "fear", -0.5, 120),         # High activity → changing sentiment
    ("liquidity", "stress", 0.8, 60),        # Drying liquidity → stress
    ("stress", "liquidity", 0.4, 120),       # Stress → liquidity evaporation
]

# Minimum number of aligned samples required to report an edge: with fewer
# points a correlation is noise, not a relation.
_MIN_SAMPLES = 10


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    """Pearson correlation of two equally long series.

    Returns None when the correlation is not defined (less than two points or
    a constant series), so that undefined values never leak into the graph.
    """
    n = len(xs)
    if n < 2 or n != len(ys):
        return None
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True))
    var_x = sum((x - mean_x) ** 2 for x in xs)
    var_y = sum((y - mean_y) ** 2 for y in ys)
    if var_x <= 0 or var_y <= 0:
        return None
    rho = cov / ((var_x ** 0.5) * (var_y ** 0.5))
    # Guard against floating point overshoot (1.0000000000000002).
    return max(-1.0, min(1.0, rho))


def _median_interval(timestamps: list[float]) -> float:
    """Median distance between two samples, in seconds."""
    diffs = sorted(
        (b - a) / 1000.0 for a, b in pairwise(timestamps) if b > a
    )
    if not diffs:
        return 0.0
    mid = len(diffs) // 2
    if len(diffs) % 2:
        return diffs[mid]
    return (diffs[mid - 1] + diffs[mid]) / 2


def calculate_causal_edges(
    historical_data: dict,
    window_seconds: int = 300,
    timestamps: list[float] | None = None,
    sample_interval_seconds: float = 10.0,
    min_abs_correlation: float = 0.3,
    min_samples: int = _MIN_SAMPLES,
) -> list[CausalEdge]:
    """Calculate causal edges between vital sign subsystems.

    Uses historical data to compute lagged correlations between subsystems.

    Args:
        historical_data: dict with a time series of scores per vital sign
            (all series must be aligned, oldest sample first)
        window_seconds: length of the rolling window used for the correlation
        timestamps: optional Unix-ms timestamps of the samples (same order as
            the series). When given, the window and the lag are real times.
        sample_interval_seconds: distance between two samples, used when no
            timestamps are available
        min_abs_correlation: minimum |correlation| of a reported edge
        min_samples: minimum number of samples in the window required to
            report any edge

    Returns:
        List of CausalEdge objects representing significant relationships
    """
    edges: list[CausalEdge] = []

    if not historical_data:
        return edges

    # Align all series to the shortest one: the samples must refer to the
    # same moments in time, otherwise the lag would be meaningless.
    series: dict[str, list[float]] = {}
    length: int | None = None
    for name, values in historical_data.items():
        vals = [float(v) for v in values]
        series[name] = vals
        length = len(vals) if length is None else min(length, len(vals))

    if not length or length < min_samples:
        return edges

    for name in series:
        series[name] = series[name][-length:]

    ts: list[float] | None = None
    if timestamps is not None and len(timestamps) >= length:
        ts = [float(t) for t in timestamps[-length:]]

    # Restrict the analysis to the requested time window.
    if ts is not None:
        cutoff = ts[-1] - window_seconds * 1000.0
        start = next((i for i, t in enumerate(ts) if t >= cutoff), length - 1)
    else:
        interval = sample_interval_seconds if sample_interval_seconds > 0 else 1.0
        start = max(0, length - int(window_seconds / interval))

    if ts is not None:
        ts = ts[start:]
    for name in series:
        series[name] = series[name][start:]

    n = len(series[next(iter(series))])
    if n < min_samples:
        return edges

    interval = _median_interval(ts) if ts else sample_interval_seconds
    if interval <= 0:
        interval = sample_interval_seconds if sample_interval_seconds > 0 else 1.0
    # The lag must still leave at least `min_samples` overlapping points,
    # otherwise a correlation of two points would always be +1 or -1.
    max_lag_samples = min(int(window_seconds / interval), n - min_samples)

    for source, target, prior_corr, _prior_lag in _DEFAULT_EDGES:
        s = series.get(source)
        t = series.get(target)
        if not s or not t:
            continue

        correlations: list[tuple[int, float]] = []
        for lag in range(0, max_lag_samples + 1):
            # source leads target: source[i] is compared with target[i + lag]
            rho = _pearson(s[: n - lag] if lag else s, t[lag:])
            if rho is not None:
                correlations.append((lag, rho))

        if not correlations:
            continue

        best_abs = max(abs(rho) for _lag, rho in correlations)
        # Lags that reach the maximum correlation (within float noise).
        candidates = [
            (lag, rho)
            for lag, rho in correlations
            if abs(rho) >= best_abs - 1e-6
        ]
        # Among them prefer the sign expected from the prior and the shortest
        # lag: the shortest explanation for the same correlation.
        candidates.sort(
            key=lambda item: (
                0 if (item[1] >= 0) == (prior_corr >= 0) else 1,
                item[0],
            )
        )
        best_lag, best_rho = candidates[0]

        if abs(best_rho) <= min_abs_correlation:
            continue

        if ts is not None:
            lag_seconds = (ts[-1] - ts[-1 - best_lag]) / 1000.0 if best_lag else 0.0
        else:
            lag_seconds = best_lag * sample_interval_seconds

        edges.append(
            CausalEdge(
                source=source,  # type: ignore[arg-type]
                target=target,  # type: ignore[arg-type]
                correlation=best_rho,
                lag_seconds=lag_seconds,
                confidence=abs(best_rho),
                window_seconds=window_seconds,
                updated_at=time.time() * 1000,
            )
        )

    return edges
