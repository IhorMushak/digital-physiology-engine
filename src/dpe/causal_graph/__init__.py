"""Causal graph for subsystem interactions.

Tracks directed edges between vital sign subsystems,
showing how one subsystem influences another with a lag.

Example edges:
- Liquidity → Volatility: order book depth affects price volatility
- Leverage → Stress: high leverage amplifies stress conditions
- Fear → Activity: sentiment drives trading activity
"""

from dpe.models import CausalEdge, CausalGraphSnapshot
from typing import List

__all__ = ["CausalEdge", "CausalGraphSnapshot", "calculate_causal_edges"]

# Default causal graph structure (learned from data, can be updated).
# Every vital sign is stress oriented (higher score = worse), so a causal
# relation between two subsystems is positive when both deteriorate together.
_DEFAULT_EDGES = [
    # (source, target, default_correlation, default_lag_seconds)
    ("liquidity", "volatility", 0.4, 30),   # Drying liquidity → higher volatility
    ("volatility", "liquidity", 0.5, 60),    # High volatility → liquidity withdrawal
    ("leverage", "stress", 0.7, 120),        # High leverage → stress conditions
    ("stress", "leverage", -0.3, 180),       # Stress → deleveraging
    ("fear", "activity", 0.6, 30),           # Fear → panic trading (more activity)
    ("activity", "fear", -0.5, 120),         # High activity → changing sentiment
    ("liquidity", "stress", 0.8, 60),        # Drying liquidity → stress
    ("stress", "liquidity", 0.4, 120),       # Stress → liquidity evaporation
]


def calculate_causal_edges(
    historical_data: dict,
    window_seconds: int = 300,
) -> List[CausalEdge]:
    """Calculate causal edges between vital sign subsystems.

    Uses historical data to compute correlations with lag between subsystems.

    Args:
        historical_data: dict with time-series vital signs data
        window_seconds: rolling window for correlation calculation

    Returns:
        List of CausalEdge objects representing significant relationships
    """
    edges = []

    # For MVP, use default structure with optional data-driven adjustments
    # In a full implementation, this would compute Pearson/Spearman correlations
    # between vital sign time series with various lags

    for source, target, default_corr, default_lag in _DEFAULT_EDGES:
        # Compute correlation from historical data if available
        corr = 0.0
        lag = default_lag

        if historical_data and source in historical_data and target in historical_data:
            # Simple correlation calculation (placeholder)
            source_data = historical_data[source]
            target_data = historical_data[target]

            if len(source_data) > 10 and len(target_data) > 10:
                # Compute correlation (simplified)
                try:
                    import numpy as np
                    s = np.array(source_data[-window_seconds:])
                    t = np.array(target_data[-window_seconds:])
                    if len(s) > 1 and len(t) > 1 and not np.any(np.isnan(s)) and not np.any(np.isnan(t)):
                        # Cross-correlation at various lags
                        correlations = []
                        max_lag = min(60, len(s) // 2)
                        for lag_idx in range(max_lag):
                            if lag_idx < len(s) - 1 and lag_idx < len(t) - 1:
                                s_lagged = s[:-lag_idx] if lag_idx > 0 else s
                                t_lagged = t[lag_idx:] if lag_idx > 0 else t
                                if len(s_lagged) > 1 and len(t_lagged) > 1:
                                    rho = np.corrcoef(s_lagged, t_lagged)[0, 1]
                                    if not np.isnan(rho):
                                        correlations.append(rho)
                        
                        if correlations:
                            # Use the lag with highest |correlation|
                            best_idx = max(range(len(correlations)), key=lambda i: abs(correlations[i]))
                            lag = best_idx
                            corr = correlations[best_idx]
                except ImportError:
                    pass  # numpy not available, use default

        # Clamp correlation to [-1, 1]
        corr = max(-1.0, min(1.0, corr))

        # Only include edges with significant correlation (|rho| > 0.3)
        if abs(corr) > 0.3:
            edges.append(CausalEdge(
                source=source,
                target=target,
                correlation=corr,
                lag_seconds=lag,
                confidence=abs(corr),
                window_seconds=window_seconds,
                updated_at=__import__("time").time() * 1000,
            ))

    return edges