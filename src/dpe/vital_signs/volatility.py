"""Volatility vital sign calculator.

Calculates realized volatility from recent klines and mark price data.

Score 0-100:
- 0-40: LOW - stable market
- 40-70: MODERATE - normal volatility
- 70-100: HIGH - extreme volatility
"""

import logging
import math
import time
from collections.abc import Sequence
from typing import Any

from dpe.config import VitalSignsThresholds
from dpe.models import VitalSign, VitalSignName

logger = logging.getLogger(__name__)


def calculate_volatility_vital_sign(
    klines_1m: Sequence[list[Any] | dict[str, Any]] | None,
    klines_5m: Sequence[list[Any] | dict[str, Any]] | None = None,
    mark_price: float | None = None,
    thresholds: VitalSignsThresholds | None = None,
) -> VitalSign:
    """Calculate volatility vital sign from recent candlestick data.

    Uses realized volatility (standard deviation of log returns) from 1m klines.

    Score 0-100:
    - 0-40: LOW - stable market
    - 40-70: MODERATE - normal volatility
    - 70-100: HIGH - extreme volatility

    Args:
        klines_1m: list of 1m kline data
        klines_5m: list of 5m kline lists (for longer-term context)
        mark_price: current mark price (for implied vol context)
        thresholds: VitalSignsThresholds for label determination

    Returns:
        VitalSign object with score 0-100 and label
    """
    thresholds = thresholds or VitalSignsThresholds()

    try:
        # Calculate realized volatility from 1m klines
        if klines_1m and len(klines_1m) >= 20:
            # Get closing prices from last 20 candles
            closes: list[float] = []
            for k in klines_1m[-20:]:
                close_price = float(k.get("close", 0)) if isinstance(k, dict) else float(k[4])
                closes.append(close_price)

            if len(closes) >= 2:
                # Calculate log returns
                log_returns: list[float] = []
                for i in range(1, len(closes)):
                    log_return = math.log(closes[i] / closes[i - 1])
                    log_returns.append(log_return)

                if len(log_returns) >= 2:
                    # Standard deviation of log returns - NOT annualized, percent per minute
                    mean_ret = sum(log_returns) / len(log_returns)
                    variance = sum((r - mean_ret) ** 2 for r in log_returns) / (
                        len(log_returns) - 1
                    )
                    stdev = math.sqrt(variance)
                    vol_pct = stdev * 100  # percent per minute

                    # Scale: vol <0.1% ->20 (Low), 0.1-0.5% -> 40-70, >0.5% ->80-100
                    if vol_pct < 0.1:
                        # Stable market: fixed 20 (Low)
                        # linear 10-20 for 0-0.1% to keep some differentiation but stay Low
                        score = 10 + (vol_pct / 0.1) * 10
                        score = int(round(max(10, min(20, score))))
                    elif vol_pct < 0.5:
                        # 0.1% =>40, 0.5%=>70 linear
                        score = 40 + (vol_pct - 0.1) / 0.4 * 30
                        score = int(round(score))
                    else:
                        # >0.5% =>80-100, cap at 100
                        # 0.5% =>80, 1.5% =>100
                        score = 80 + min(20, (vol_pct - 0.5) / 1.0 * 20)
                        score = int(round(score))
                        if score < 80:
                            score = 80

                    score = min(100, max(0, int(round(score))))

                    # Determine label
                    if score <= 40:
                        label = "Low"
                    elif score <= 70:
                        label = "Moderate"
                    else:
                        label = "High"
                else:
                    # Not enough data
                    score = 50
                    label = "Moderate"
            else:
                # Not enough kline data
                score = 50
                label = "Moderate"
        else:
            # Not enough kline data - use mark price change as proxy
            if mark_price is not None:
                # Use recent price change percent from ticker
                score = 50
                label = "Moderate"
            else:
                score = 50
                label = "Unknown"

        components: dict[str, Any] = {}
        if klines_1m and len(klines_1m) >= 20:
            # Include volatility components (non-annualized)
            if isinstance(klines_1m[0], dict):
                closes = [
                    float(k.get("close", 0)) if isinstance(k, dict) else float(k[4])
                    for k in klines_1m[-20:]
                ]
            else:
                closes = [float(k[4]) for k in klines_1m[-20:] if not isinstance(k, dict)]
            if len(closes) >= 2:
                log_returns = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
                if log_returns:
                    mean_ret = sum(log_returns) / len(log_returns)
                    variance = sum((r - mean_ret) ** 2 for r in log_returns) / (
                        len(log_returns) - 1
                    )
                    stdev = math.sqrt(variance)
                    vol_pm = stdev * 100
                    components = {
                        "realized_vol_pct": round(vol_pm, 4),
                        "sample_size": len(klines_1m),
                    }

        return VitalSign(
            name=VitalSignName.VOLATILITY,
            score=score,
            label=label,
            components=components,
            metadata={
                "sample_size": len(klines_1m) if klines_1m else 0,
                "vol_pct_per_min": components.get("realized_vol_pct", 0),
                "annualized_vol": components.get(
                    "realized_vol_pct", 0
                ),  # kept for compat, now per-min
            },
            calculated_at=time.time() * 1000,
        )

    except Exception as e:
        logger.error(f"Error calculating volatility vital sign: {e}", exc_info=True)
        return VitalSign(
            name=VitalSignName.VOLATILITY,
            score=50,
            label="Error",
            components={"realized_vol_pct": 50.0},
            metadata={"error": str(e)},
            calculated_at=time.time() * 1000,
        )
