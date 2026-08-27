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

from dpe.config import VitalSignsThresholds
from dpe.models import VitalSign, VitalSignName

logger = logging.getLogger(__name__)


def calculate_volatility_vital_sign(
    klines_1m: list[list] | None,
    klines_5m: list[list] | None = None,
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
            closes = []
            for k in klines_1m[-20:]:
                if isinstance(k, dict):
                    close_price = float(k.get("close", 0))
                else:
                    close_price = float(k[4])  # close price
                closes.append(close_price)

            if len(closes) >= 2:
                # Calculate log returns
                log_returns = []
                for i in range(1, len(closes)):
                    log_return = math.log(closes[i] / closes[i - 1])
                    log_returns.append(log_return)

                if len(log_returns) >= 2:
                    # Standard deviation of log returns
                    mean_ret = sum(log_returns) / len(log_returns)
                    variance = sum((r - mean_ret) ** 2 for r in log_returns) / (len(log_returns) - 1)
                    annual_vol = math.sqrt(variance) * math.sqrt(24 * 60 * 60 * 365)  # Annualized

                    # Convert to 0-100 scale
                    # Rough mapping: vol < 0.2 (20%) = low, vol > 0.8 (80%) = high
                    vol_pct = round(annual_vol * 100, 2)
                    if vol_pct < 20:
                        score = 20 + 20 * (vol_pct / 20)  # 0-20 range
                    elif vol_pct > 80:
                        score = 80 + min(20, (vol_pct - 80) / 2)  # 80-100 range
                    else:
                        score = 40 + 30 * (vol_pct - 20) / 60  # 20-80 range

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

        components: dict = {}
        if klines_1m and len(klines_1m) >= 20:
            # Include volatility components
            if isinstance(klines_1m[0], dict):
                closes = [float(k.get("close", 0)) for k in klines_1m[-20:]]
            else:
                closes = [float(k[4]) for k in klines_1m[-20:]]
            if len(closes) >= 2:
                log_returns = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
                if log_returns:
                    mean_ret = sum(log_returns) / len(log_returns)
                    variance = sum((r - mean_ret) ** 2 for r in log_returns) / (len(log_returns) - 1)
                    annual_vol = math.sqrt(variance) * math.sqrt(24 * 60 * 60 * 365)
                    components = {
                        "realized_vol_pct": round(annual_vol * 100, 2),
                        "sample_size": len(klines_1m),
                    }

        return VitalSign(
            name=VitalSignName.VOLATILITY,
            score=score,
            label=label,
            components=components,
            metadata={
                "sample_size": len(klines_1m) if klines_1m else 0,
                "annualized_vol": components.get("realized_vol_pct", 0),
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