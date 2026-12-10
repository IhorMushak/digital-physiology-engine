"""Vital signs calculators for the market organism.

Each calculator takes raw market data and produces a score 0-100
with a human-readable label and components breakdown.

States: HEALTHY → TENSION → STRESS → ACUTE_SHOCK
"""

import logging
from datetime import datetime
from typing import Any

from dpe.config import VitalSignsThresholds
from dpe.models import OrderBookSnapshot, VitalSign, VitalSignName

logger = logging.getLogger(__name__)


# ── 🔴 LIQUIDITY ──────────────────────────────────────────────────────────────


def calculate_liquidity_vital_sign(
    order_book_snapshot: OrderBookSnapshot | Any,
    recent_trades: list[dict[str, Any]],
    thresholds: VitalSignsThresholds | None = None,
) -> VitalSign:
    """Calculate liquidity vital sign from order book and trade data.

    Score 0-100 (stress oriented, higher = worse, like every other vital sign):
    - 0-30: HEALTHY - tight spread, deep book
    - 30-60: NEUTRAL
    - 60-80: WARNING - spread widening, depth thinning
    - 80-100: CRITICAL - liquidity evaporated, spread huge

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

        # Spread as fraction of mid price
        mid_price = (best_bid + best_ask) / 2
        spread_pct = 0.0 if mid_price == 0 else (best_ask - best_bid) / mid_price

        # spread_score penalizes wide spread: 0.2% (0.002) *5000 =10, 2% (0.02)*5000=100
        spread_score = min(100, spread_pct * 5000)

        # Depth score: based on number of price levels (200 levels = 100)
        bids_count = len(getattr(order_book_snapshot, "bids", []))
        asks_count = len(getattr(order_book_snapshot, "asks", []))
        depth_score = min(100, (bids_count + asks_count) / 200 * 100)

        # Volume score removed per spec; liquidity = depth + spread only.
        # health = depth*0.5 + (100 - spread_score)*0.5  -> high health = liquid market.
        # The vital sign score is stress oriented, so it is the inverse of health.
        trade_count = len(recent_trades) if recent_trades else 0
        health = depth_score * 0.5 + (100 - spread_score) * 0.5
        score = min(100, max(0, int(round(100 - health))))

        # Fixed label mapping (thresholds param kept but ignored)
        if score <= 30:
            label = "Healthy"
        elif score <= 60:
            label = "Neutral"
        elif score <= 80:
            label = "Warning"
        else:
            label = "Critical"

        components = {
            "spread_pct": round(spread_pct * 100, 2),
            "depth_score": round(depth_score, 2),
            "spread_score": round(spread_score, 2),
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
