"""Leverage vital sign calculator.

Calculates leverage risk from funding rate and long/short imbalance.

Score 0-100:
- 0-40: Healthy - low leverage risk
- 40-70: Elevated - building leverage
- 70-100: Critical - crowded / high funding

Score formula (MVP):
score = min(100, abs(funding_rate)*10000 + abs(longs-0.5)*100)
where longs is proportion of longs (0-1). If long_short_ratio is provided as
ratio longs/shorts, it is converted to proportion.
"""

import logging
import time
from typing import Any

from dpe.models import VitalSign, VitalSignName

logger = logging.getLogger(__name__)


def _parse_funding_rate(funding_rate: float | dict[str, Any] | None) -> float | None:
    if funding_rate is None:
        return None
    try:
        if isinstance(funding_rate, dict):
            # dict with fundingRate or funding_rate or lastFundingRate
            for k in (
                "fundingRate",
                "funding_rate",
                "lastFundingRate",
                "fundingRateValue",
                "value",
            ):
                if k in funding_rate:
                    return float(funding_rate[k])
            return None
        return float(funding_rate)
    except Exception:
        return None


def _parse_long_proportion(long_short_ratio: float | dict[str, Any] | None) -> float | None:
    if long_short_ratio is None:
        return None
    try:
        if isinstance(long_short_ratio, dict):
            # Binance longShortRatio endpoint: {"longShortRatio": "1.2", ...} or longAccount
            for k in ("long_short_ratio", "longShortRatio", "long_short_ratio_value", "ratio"):
                if k in long_short_ratio:
                    v = float(long_short_ratio[k])
                    # if ratio >2 likely ratio not proportion, convert
                    if v > 2 or v < 0:
                        # assume ratio longs/shorts, convert
                        if v < 0:
                            return None
                        return v / (1 + v) if v >= 0 else None
                    if 0 <= v <= 2:
                        # could be 0-1 proportion or ratio ~1; treat >1 as ratio
                        if v > 1:
                            return v / (1 + v)
                        return v
            # fallback: try longAccount
            if "longAccount" in long_short_ratio:
                # longAccount is proportion 0-1
                return float(long_short_ratio["longAccount"])
            return None
        v = float(long_short_ratio)
        # v could be proportion 0-1 or ratio
        if v < 0:
            return None
        if 0 <= v <= 1:
            return v
        # ratio >1
        return v / (1 + v)
    except Exception:
        return None


def calculate_leverage_vital_sign(
    funding_rate: float | dict[str, Any] | None = None,
    long_short_ratio: float | dict[str, Any] | None = None,
    long_short_account_ratio: float | dict[str, Any] | None = None,
) -> VitalSign:
    """Calculate leverage vital sign.

    Args:
        funding_rate: funding rate (e.g., 0.0001 = 0.01%). Can be float or dict.
        long_short_ratio: long proportion 0-1 or ratio longs/shorts or dict.
        long_short_account_ratio: alias for long_short_ratio.

    Returns:
        VitalSign with score 0-100 and label Healthy/Elevated/Critical
    """
    # allow alias
    if long_short_ratio is None and long_short_account_ratio is not None:
        long_short_ratio = long_short_account_ratio

    try:
        funding = _parse_funding_rate(funding_rate)
        longs = _parse_long_proportion(long_short_ratio)

        # Components for scoring
        funding_component = 0.0
        if funding is not None:
            funding_component = abs(funding) * 10000  # 0.01 (1%) => 100

        imbalance_component = 0.0
        if longs is not None:
            imbalance_component = abs(longs - 0.5) * 100  # 0.5 neutral =>0, 1.0 =>50

        raw = funding_component + imbalance_component
        score = min(100, max(0, int(round(raw))))

        # If no data at all, neutral 50
        if funding is None and longs is None:
            score = 50
            label = "Neutral"
        else:
            if score < 40:
                label = "Healthy"
            elif score <= 70:
                label = "Elevated"
            else:
                label = "Critical"

        components = {
            "funding_component": round(funding_component, 2),
            "imbalance_component": round(imbalance_component, 2),
        }
        metadata = {
            "funding_rate": funding,
            "longs_proportion": longs,
            "raw_score": raw,
        }

        return VitalSign(
            name=VitalSignName.LEVERAGE,
            score=score,
            label=label,
            components=components,
            metadata=metadata,
            calculated_at=time.time() * 1000,
        )
    except Exception as e:
        logger.error(f"Error calculating leverage vital sign: {e}", exc_info=True)
        return VitalSign(
            name=VitalSignName.LEVERAGE,
            score=50,
            label="Neutral",
            components={"funding_component": 0.0, "imbalance_component": 0.0},
            metadata={"error": str(e)},
            calculated_at=time.time() * 1000,
        )
