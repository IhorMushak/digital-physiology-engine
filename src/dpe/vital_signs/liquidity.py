"""Vital signs calculators for the market organism.

Each calculator takes raw market data and produces a score 0-100
with a human-readable label and components breakdown.

States: HEALTHY → TENSION → STRESS → ACUTE_SHOCK
"""

import logging
from datetime import datetime

from dpe.config import VitalSignsThresholds
from dpe.models import VitalSign, VitalSignName

logger = logging.getLogger(__name__)


# ── 🔴 LIQUIDITY ──────────────────────────────────────────────────────────────

def calculate_liquidity_vital_sign(
    order_book_snapshot,
    recent_trades: list,
    thresholds: VitalSignsThresholds | None = None,
) -> VitalSign:
    """Calculate liquidity vital sign from order book and trade data.

    Score 0-100:
    - 0-20: CRITICAL - liquidity evaporated, spread huge
    - 20-40: WARNING - spread widening, depth thinning
    - 70-100: HEALTHY - tight spread, deep book

    Args:
        order_book_snapshot: OrderBookSnapshot or dict with bids/asks
        recent_trades: list of recent trade dicts with price/quantity
        thresholds: VitalSignsThresholds for label determination

    Returns:
        VitalSign object with score 0-100 and label
    """
    thresholds = thresholds or VitalSignsThresholds()

    try:
        # Calculate spread percentage
        best_bid = getattr(order_book_snapshot, "best_bid", None)
        best_ask = getattr(order_book_snapshot, "best_ask", None)

        if best_bid is None or best_ask is None or best_ask <= best_bid:
            # No valid order book data
            return VitalSign(
                name=VitalSignName.LIQUIDITY,
                score=50,
                label="Neutral",
                components={"spread_pct": 50.0, "depth_score": 50.0, "volume_score": 50.0},
                metadata={"note": "no valid order book data"},
                calculated_at=datetime.now().timestamp() * 1000,
            )

        # Spread as percentage of mid price
        mid_price = (best_bid + best_ask) / 2
        if mid_price == 0:
            spread_pct = 0.0
        else:
            spread_pct = (best_ask - best_bid) / mid_price

        spread_score = min(100, spread_pct * 200)  # 5% spread = 100 score (inverted)
        # Lower spread = higher score (tighter spread = more liquid)

        # Depth score: based on number of price levels
        bids_count = len(getattr(order_book_snapshot, "bids", []))
        asks_count = len(getattr(order_book_snapshot, "asks", []))
        depth_score = min(100, (bids_count + asks_count) / 200 * 100)

        # Volume score: based on recent trade count
        trade_count = len(recent_trades) if recent_trades else 0
        volume_score = min(100, trade_count / 50 * 100)  # 50 trades = 100 score

        # Weighted composite: 50% spread, 30% depth, 30% volume
        composite = spread_score * 0.5 + depth_score * 0.3 + volume_score * 0.3
        score = min(100, max(0, int(round(composite))))

        # Determine label based on thresholds
        if spread_pct > 0.05:  # > 5% spread = critical
            label = "Critical"
        elif 0.01 < spread_pct <= 0.03:  # 1-5% spread = warning
            label = "Warning"
        else:
            label = "Healthy"

        # Override with threshold-based labels if configured
        if thresholds.critical < thresholds.warning:
            # Standard: lower score = worse
            if score <= thresholds.critical:
                label = "Critical"
            elif score <= thresholds.warning:
                label = "Warning"
            else:
                label = "Healthy"

        components = {
            "spread_pct": round(spread_pct * 100, 2),
            "depth_score": round(depth_score, 2),
            "volume_score": round(volume_score, 2),
        }

        return VitalSign(
            name=VitalSignName.LIQUIDITY,
            score=score,
            label=label,
            components=components,
            metadata={
                "spread_pct": spread_pct,
                "bids_count": bids_count,
                "asks_count": asks_count,
                "trade_count": trade_count,
            },
            calculated_at=datetime.now().timestamp() * 1000,
        )

    except Exception as e:
        logger.error(f"Error calculating liquidity vital sign: {e}", exc_info=True)
        return VitalSign(
            name=VitalSignName.LIQUIDITY,
            score=50,
            label="Error",
            components={"spread_pct": 50.0, "depth_score": 50.0, "volume_score": 50.0},
            metadata={"error": str(e)},
            calculated_at=datetime.now().timestamp() * 1000,
        )