"""Activity vital sign calculator.

Calculates market activity from trade volume, trade count, and whale movements.

Score 0-100 (intensity scale, higher = busier market):
- 0-20: QUIET - very low activity
- 20-40: LOW - below normal activity
- 40-60: MODERATE - normal market activity
- 60-80: HIGH - elevated activity
- 80-100: VERY HIGH - extreme activity

The score is relative to the market's own baseline (the median of the recent
candles, or the 24h ticker average when there is no own history), so it stays
comparable across symbols and market regimes: a doubling of the baseline
activity adds 25 points. When no baseline is available the component stays
neutral (50) instead of pretending that the market is quiet.
"""

import logging
import math
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from dpe.config import VitalSignsThresholds
from dpe.ingestion.accumulator import DataAccumulator
from dpe.models import VitalSign, VitalSignName

logger = logging.getLogger(__name__)

# Number of candles used to measure the current activity.
_RECENT_CANDLES = 5
# Minimum number of candles required to build an own-history baseline.
_MIN_BASELINE_CANDLES = 10
# Points added for every doubling (halving) of the baseline activity.
_POINTS_PER_DOUBLING = 25.0
# Neutral score used when a component has no comparable baseline.
_NEUTRAL_SCORE = 50.0


def _kline_metrics(kline: dict[str, Any] | list[Any]) -> tuple[float | None, float, float]:
    """Extract (open_time, quote_volume, trades_count) from a candle.

    Supports the dict format produced by the accumulator and the raw Binance
    REST format (a list where index 7 is the quote asset volume and index 8
    the number of trades).
    """
    if isinstance(kline, dict):
        open_time = kline.get("open_time")
        open_time = float(open_time) if open_time is not None else None
        quote_volume = float(kline.get("quote_volume", 0) or 0)
        trades_count = float(kline.get("trades_count", 0) or 0)
        return open_time, quote_volume, trades_count

    open_time = float(kline[0]) if len(kline) > 0 else None
    quote_volume = float(kline[7]) if len(kline) > 7 else 0.0
    trades_count = float(kline[8]) if len(kline) > 8 else 0.0
    return open_time, quote_volume, trades_count


def _ratio_to_score(ratio: float | None) -> float:
    """Map an activity ratio (current / baseline) to a 0-100 score.

    ratio == 1 (the baseline) -> 50 points, every doubling -> +25 points.
    A missing ratio (no baseline) -> neutral 50 points.
    """
    if ratio is None or ratio <= 0 or not math.isfinite(ratio):
        return _NEUTRAL_SCORE
    score = _NEUTRAL_SCORE + _POINTS_PER_DOUBLING * math.log2(ratio)
    return max(0.0, min(100.0, score))


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def calculate_activity_vital_sign(
    recent_trades: Sequence[dict[str, Any]] | None = None,
    recent_klines: Sequence[dict[str, Any] | list[Any]] | None = None,
    whale_activity: dict[str, int] | None = None,
    accumulator: DataAccumulator | None = None,
    thresholds: VitalSignsThresholds | None = None,
    ticker: dict[str, Any] | None = None,
) -> VitalSign:
    """Calculate activity vital sign from trade and volume data.

    Score 0-100:
    - 0-20: QUIET - very low activity
    - 20-40: LOW - below normal activity
    - 40-60: MODERATE - normal market activity
    - 60-80: HIGH - elevated activity
    - 80-100: VERY HIGH - extreme activity

    Args:
        recent_trades: list of recent trade dicts (fallback trade source)
        recent_klines: list of recent candles (dict or raw Binance list format)
        whale_activity: dict with whale move counts by symbol
        accumulator: DataAccumulator for accessing historical data
        thresholds: VitalSignsThresholds (kept for API compatibility, unused)
        ticker: optional 24h ticker stats (quoteVolume, count) used as baseline

    Returns:
        VitalSign object with score 0-100 and label
    """
    try:
        metrics = [_kline_metrics(k) for k in (recent_klines or [])]
        # The accumulator returns the newest candle first, Binance returns the
        # oldest first - sort by open time so "recent" always means "latest".
        if all(m[0] is not None for m in metrics):
            metrics.sort(key=lambda m: m[0] or 0.0)
        candle_count = len(metrics)

        # ── Current rates (per minute) ────────────────────────────────────
        recent = metrics[-_RECENT_CANDLES:]
        if recent:
            quote_volume_rate = sum(q[1] for q in recent) / len(recent)
            trades_rate = sum(t[2] for t in recent) / len(recent)
        else:
            quote_volume_rate = 0.0
            trades_rate = 0.0

        trade_count = int(round(sum(t[2] for t in recent))) if recent else 0
        if not recent and recent_trades:
            # Trade feed without candles: assume the trades cover 5 minutes.
            trade_count = len(recent_trades)
            trades_rate = trade_count / 5.0

        # ── Baseline rates ─────────────────────────────────────────────────
        baseline_quote_rate: float | None = None
        baseline_trades_rate: float | None = None

        if candle_count >= _MIN_BASELINE_CANDLES:
            # Own history is the most reliable baseline.
            baseline_quote_rate = _median([q[1] for q in metrics])
            baseline_trades_rate = _median([t[2] for t in metrics])
        elif ticker:
            # 24h ticker statistics -> average per minute.
            try:
                quote_24h = float(ticker.get("quoteVolume", 0) or 0)
                count_24h = float(ticker.get("count", 0) or 0)
                if quote_24h > 0:
                    baseline_quote_rate = quote_24h / 1440.0
                if count_24h > 0:
                    baseline_trades_rate = count_24h / 1440.0
            except (TypeError, ValueError):
                logger.debug("ticker baseline unavailable")

        # ── Scores ─────────────────────────────────────────────────────────
        volume_ratio = (
            quote_volume_rate / baseline_quote_rate
            if quote_volume_rate > 0 and baseline_quote_rate
            else None
        )
        trade_ratio = (
            trades_rate / baseline_trades_rate if trades_rate > 0 and baseline_trades_rate else None
        )
        volume_score = _ratio_to_score(volume_ratio)
        trade_score = _ratio_to_score(trade_ratio)

        # Whale activity bonus
        whale_bonus = 0.0
        if whale_activity:
            total_whale_moves = sum(whale_activity.values())
            # Whale moves: 5+ moves in last hour = high activity bonus
            whale_bonus = min(20, total_whale_moves / 10 * 2)  # max +20 points

        # Weighted composite around the neutral point (50 = the market's own
        # baseline): 40% trade count, 40% volume, 20% whale activity.
        composite = (
            _NEUTRAL_SCORE
            + (trade_score - _NEUTRAL_SCORE) * 0.4
            + (volume_score - _NEUTRAL_SCORE) * 0.4
            + whale_bonus * 0.2
        )
        score = min(100, max(0, int(round(composite))))

        # Determine label (intensity scale: higher score = busier market).
        # The thresholds describe health levels of the other vital signs, they
        # do not apply to the activity intensity scale.
        if score <= 20:
            label = "Quiet"
        elif score <= 40:
            label = "Low"
        elif score <= 60:
            label = "Moderate"
        elif score <= 80:
            label = "High"
        else:
            label = "Very High"

        quote_volume = sum(q[1] for q in recent) if recent else 0.0
        whale_count = float(sum(whale_activity.values())) if whale_activity else 0.0
        components = {
            "trade_count": float(trade_count),
            "quote_volume": quote_volume,
            "whale_moves_count": whale_count,
            "quote_volume_per_min": round(quote_volume_rate, 2),
            "trades_per_min": round(trades_rate, 2),
        }
        if baseline_quote_rate is not None:
            components["baseline_quote_volume_per_min"] = round(baseline_quote_rate, 2)
        if baseline_trades_rate is not None:
            components["baseline_trades_per_min"] = round(baseline_trades_rate, 2)

        metadata = {
            "trade_count": trade_count,
            "quote_volume": components.get("quote_volume", 0),
            "whale_moves": whale_activity or {},
            "candles_used": candle_count,
            "volume_ratio": round(volume_ratio, 4) if volume_ratio is not None else None,
            "trade_ratio": round(trade_ratio, 4) if trade_ratio is not None else None,
        }

        # Add historical context from accumulator
        if accumulator:
            hist = accumulator.get_vital_signs_history(hours=1)
            if hist:
                # Get last activity score
                last_hist = hist[0]
                metadata["last_activity_score"] = last_hist.get("activity_score", 50)

        return VitalSign(
            name=VitalSignName.ACTIVITY,
            score=score,
            label=label,
            components=components,
            metadata=metadata,
            calculated_at=datetime.now().timestamp() * 1000,
        )

    except Exception as e:
        logger.error(f"Error calculating activity vital sign: {e}", exc_info=True)
        return VitalSign(
            name=VitalSignName.ACTIVITY,
            score=50,
            label="Moderate",
            components={"trade_count": 0.0, "quote_volume": 0.0, "whale_moves_count": 0.0},
            metadata={"error": str(e)},
            calculated_at=datetime.now().timestamp() * 1000,
        )
