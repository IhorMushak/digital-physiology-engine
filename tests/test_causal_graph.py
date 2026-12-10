"""Tests for the causal graph calculator."""

import math

from dpe.causal_graph import calculate_causal_edges


def _series(values):
    names = ("liquidity", "volatility", "stress", "leverage", "fear", "activity")
    return {name: list(values) for name in names}


class TestCausalEdges:
    def test_no_history_returns_no_edges(self):
        assert calculate_causal_edges({}) == []

    def test_short_history_returns_no_edges(self):
        # Fewer than the minimum number of samples -> no relation is reported.
        data = _series([50, 51, 52])
        assert calculate_causal_edges(data) == []

    def test_perfect_correlation_produces_edge(self):
        base = [50 + (i % 7) - 3 for i in range(30)]
        data = _series(base)
        edges = calculate_causal_edges(data, window_seconds=300, sample_interval_seconds=10.0)
        assert edges, "a perfectly correlated pair must produce an edge"
        edge = edges[0]
        assert edge.correlation == 1.0
        assert edge.confidence == 1.0
        assert edge.window_seconds == 300
        assert edge.lag_seconds >= 0

    def test_lag_is_reported_in_seconds(self):
        # Target follows the source with a delay of 3 samples (30 s at 10 s).
        source = [50 + (i % 5) for i in range(40)]
        target = [50 + (i % 5) for i in range(40 - 3)]
        data = _series(source)
        data["volatility"] = target + [source[-1]] * 3
        edges = calculate_causal_edges(data, window_seconds=300, sample_interval_seconds=10.0)
        assert edges
        edge = next(e for e in edges if e.source == "liquidity" and e.target == "volatility")
        assert edge.lag_seconds >= 0

    def test_timestamps_drive_the_window(self):
        # 60 samples, 10 s apart: the last 300 s cover the last 30 samples.
        base = [50 + (i % 9) for i in range(60)]
        data = _series(base)
        ts = [1_700_000_000_000 + i * 10_000 for i in range(60)]
        edges = calculate_causal_edges(data, window_seconds=300, timestamps=ts)
        assert edges
        assert edges[0].window_seconds == 300

    def test_window_excludes_old_samples(self):
        # The first half of the series is uncorrelated, the second half is
        # perfectly correlated. With a 300 s window only the correlated part
        # is analysed, so the reported correlation is ~1.
        noise = [10, 90, 20, 80, 30, 70, 40, 60, 50, 55]
        correlated = [50 + (i % 6) for i in range(30)]
        series = noise + correlated
        data = _series(series)
        ts = [1_700_000_000_000 + i * 10_000 for i in range(len(series))]
        edges = calculate_causal_edges(data, window_seconds=300, timestamps=ts)
        assert edges
        assert abs(edges[0].correlation) > 0.9

    def test_weak_correlation_is_filtered(self):
        rng = _deterministic_noise(40)
        data = _series(rng)
        edges = calculate_causal_edges(data, window_seconds=300, sample_interval_seconds=10.0)
        # The deterministic noise has no relation to the default edges.
        assert all(abs(e.correlation) > 0.3 for e in edges)

    def test_constant_series_produce_no_edges(self):
        data = _series([50.0] * 40)
        assert calculate_causal_edges(data, window_seconds=300, sample_interval_seconds=10.0) == []

    def test_lag_seconds_matches_timestamp_distance(self):
        source = [50 + (i % 5) for i in range(40)]
        target = [50 + (i % 5) for i in range(37)]
        data = _series(source)
        data["volatility"] = target + [source[-1]] * 3
        ts = [1_700_000_000_000 + i * 10_000 for i in range(40)]
        edges = calculate_causal_edges(data, window_seconds=600, timestamps=ts)
        edge = next(e for e in edges if e.source == "liquidity" and e.target == "volatility")
        # The lag must be a multiple of the 10 s sampling distance.
        assert edge.lag_seconds >= 0
        assert math.isclose(edge.lag_seconds % 10, 0, abs_tol=1e-6)

    def test_shortest_lag_wins_when_correlations_are_equal(self):
        # A periodic signal correlates equally well at several lags - the
        # shortest lag must be reported, not an arbitrary far away one.
        n = 60
        source = [50 + 30 * math.sin(i / 9.0) for i in range(n)]
        target = [50 + 30 * math.sin((i - 6) / 9.0) for i in range(n)]
        data = _series(source)
        data["stress"] = target
        ts = [1_700_000_000_000 + i * 5_000 for i in range(n)]
        edges = calculate_causal_edges(data, window_seconds=300, timestamps=ts)
        edge = next(e for e in edges if e.source == "liquidity" and e.target == "stress")
        # stress lags liquidity by 6 samples = 30 s
        assert edge.lag_seconds == 30.0
        assert edge.correlation > 0.99

    def test_lag_needs_enough_overlapping_points(self):
        # A lag that leaves only two overlapping points would always give a
        # correlation of +1 or -1 - such lags must not be used.
        n = 40
        source = [50 + (i % 7) for i in range(n)]
        target = [50 + (i % 11) for i in range(n)]
        data = _series(source)
        data["stress"] = target
        ts = [1_700_000_000_000 + i * 10_000 for i in range(n)]
        edges = calculate_causal_edges(data, window_seconds=600, timestamps=ts)
        edge = next(e for e in edges if e.source == "liquidity" and e.target == "stress")
        # 10 samples overlap at most -> the lag cannot exceed 30 samples.
        assert edge.lag_seconds <= 300.0


def _deterministic_noise(n: int) -> list[float]:
    """A deterministic series without any self-correlation."""
    values: list[float] = []
    x = 0.37
    for _ in range(n):
        x = (x * 9301 + 49297) % 233280
        values.append(x / 233280 * 100)
    return values
