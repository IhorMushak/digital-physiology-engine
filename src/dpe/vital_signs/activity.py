"""Activity vital sign calculator.

Calculates market activity from trade volume, trade count, and whale movements.

Score 0-100:
- 0-20: QUIET - very low activity
- 20-40: LOW - below normal activity
- 40-60: MODERATE - normal market activity
- 60-80: HIGH - elevated activity
- 80-100: VERY HIGH - extreme activity
"""

import logging
from datetime import datetime

from dpe.config import VitalSignsThresholds
from dpe.ingestion.accumulator import DataAccumulator
from dpe.models import VitalSign, VitalSignName

logger = logging.getLogger(__name__)


def calculate_activity_vital_sign(
    recent_trades: list[dict] | None = None,
    recent_klines: list[dict] | None = None,
    whale_activity: dict[str, int] | None = None,
    accumulator: DataAccumulator | None = None,
    thresholds: VitalSignsThresholds | None = None,
) -> VitalSign:
    """Calculate activity vital sign from trade and volume data.

    Score 0-100:
    - 0-20: QUIET - very low activity
    - 20-40: LOW - below normal activity
    - 40-60: MODERATE - normal market activity
    - 60-80: HIGH - elevated activity
    - 80-100: VERY HIGH - extreme activity

    Args:
        recent_trades: list of recent trade dicts
        recent_klines: list of recent kline dicts
        whale_activity: dict with whale move counts by symbol
        accumulator: DataAccumulator for accessing historical data
        thresholds: VitalSignsThresholds for label determination

    Returns:
        VitalSign object with score 0-100 and label
    """
    thresholds = thresholds or VitalSignsThresholds()

    try:
        # Calculate trade-based activity
        if recent_trades and len(recent_trades) > 0:
            trade_count = len(recent_trades)
            # Use last trade price change as activity proxy
            # Count trades in last 5 minutes / 1 hour period
            # Normalize: ~100 trades/5min = moderate activity
            trade_score = min(100, trade_count / 100 * 50)  # 100 trades = 50 points
        else:
            trade_score = 50  # neutral default

        # Calculate volume-based activity from klines
        if recent_klines and len(recent_klines) > 0:
            last_k = recent_klines[-1]
            if isinstance(last_k, dict):
                quote_volume = float(last_k.get("quote_volume", 0))
            else:
                quote_volume = float(last_k[6]) if len(last_k) > 6 else 0.0
            # Normalize: compare to typical daily volume
            # For USDT-M futures, daily volume can be billions
            # Use relative: 1M quote volume = ~100 score points
            volume_score = min(100, quote_volume / 1e7 * 10)  # rough normalization
        else:
            volume_score = 50  # neutral default

        # Whale activity bonus/penalty
        whale_bonus = 0
        if whale_activity:
            # Count total whale moves across symbols
            total_whale_moves = sum(whale_activity.values())
            # Whale moves: 5+ moves in last hour = high activity bonus
            whale_bonus = min(20, total_whale_moves / 10 * 2)  # max +20 points

        # Weighted composite: 40% trade count, 40% volume, 20% whale activity
        composite = trade_score * 0.4 + volume_score * 0.4 + whale_bonus * 0.2
        score = min(100, max(0, int(round(composite))))

        # Determine label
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

        # Override with threshold-based labels if configured
        if thresholds.critical:
            if score <= thresholds.critical:
                label = "Quiet"
            elif score <= thresholds.warning:
                label = "Low"
            elif score <= thresholds.healthy:
                label = "Moderate"
            elif score <= 80:
                label = "High"
            else:
                label = "Very High"

        whale_count = float(sum(whale_activity.values())) if whale_activity else 0.0
        # Handle both list and dict kline formats
        if recent_klines and len(recent_klines) > 0:
            lk = recent_klines[-1]
            if isinstance(lk, dict):
                qv = float(lk.get("quote_volume", 0))
            else:
                qv = float(lk[6]) if len(lk) > 6 else 0.0
        else:
            qv = 0.0
        components = {
            "trade_count": float(len(recent_trades) if recent_trades else 0),
            "quote_volume": qv,
            "whale_moves_count": whale_count,
        }

        metadata = {
            "trade_count": len(recent_trades) if recent_trades else 0,
            "quote_volume": components.get("quote_volume", 0),
            "whale_moves": whale_activity or {},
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