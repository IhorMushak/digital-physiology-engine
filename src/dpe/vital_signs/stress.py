"""Stress vital sign calculator.

Calculates systemic stress from liquidation velocity, OI changes, and
correlation between assets.

Score 0-100:
- 0-30: HEALTHY - normal market operations
- 30-60: TENSION - building pressure
- 60-80: STRESS - active stress conditions
- 80-100: ACUTE_SHOCK - crisis conditions
"""

import logging
from datetime import datetime
from typing import Any

from dpe.config import VitalSignsThresholds
from dpe.ingestion.accumulator import DataAccumulator
from dpe.models import VitalSign, VitalSignName

logger = logging.getLogger(__name__)


def calculate_stress_vital_sign(
    accumulator: DataAccumulator,
    recent_liquidations: list[dict[str, Any]] | None = None,
    recent_open_interest: dict[str, float] | None = None,
    liquidation_velocity: float | None = None,
    thresholds: VitalSignsThresholds | None = None,
) -> VitalSign:
    """Calculate stress vital sign from liquidation and OI data.

    Score 0-100:
    - 0-30: HEALTHY - normal market operations
    - 30-60: TENSION - building pressure
    - 60-80: STRESS - active stress conditions
    - 80-100: ACUTE_SHOCK - crisis conditions

    Args:
        accumulator: DataAccumulator for accessing historical data
        recent_liquidations: recent liquidation events
        recent_open_interest: current open interest by symbol
        liquidation_velocity: liquidations per minute (external calc)
        thresholds: VitalSignsThresholds for label determination

    Returns:
        VitalSign object with score 0-100 and label
    """
    thresholds = thresholds or VitalSignsThresholds()

    try:
        # Gather stress indicators
        # 1. Liquidation velocity (liquidations per minute)
        if liquidation_velocity is None:
            # Calculate from recent liquidations
            if recent_liquidations and len(recent_liquidations) > 0:
                # Count liquidations in last minute
                now = datetime.now().timestamp() * 1000
                recent_time = now - 60000  # 1 minute ago
                recent_count = sum(
                    1
                    for liquidation in recent_liquidations
                    if liquidation.get("timestamp", 0) > recent_time
                )
                liquidation_velocity = recent_count  # per minute
            else:
                liquidation_velocity = 0

        # 2. Open interest change rate
        oi_change_pct = 0.0
        if recent_open_interest:
            # Calculate OI change from recent data
            # This would need historical OI - for now use provided value
            oi_current = recent_open_interest.get("total_oi", 0)
            oi_previous = recent_open_interest.get("previous_oi", oi_current)
            if oi_previous != 0:
                oi_change_pct = (oi_current - oi_previous) / oi_previous * 100

        # 3. Spread widening indicator
        spread_widening = 0.0
        if recent_liquidations:
            # Liquidations often correlate with spread widening
            pass  # Would need order book data

        # Weighted composite score
        # 40% liquidation velocity, 30% OI change, 30% spread widening
        vel_score = min(100, liquidation_velocity / 10 * 10)  # Scale: 10 liquidations/min = 100
        oi_score = min(100, abs(oi_change_pct) * 10)  # 10% OI change = 100
        spread_score = min(100, spread_widening * 10)  # 10% spread = 100

        composite = vel_score * 0.4 + oi_score * 0.3 + spread_score * 0.3
        score = min(100, max(0, int(round(composite))))

        # Determine label based on score
        if score >= 80:
            label = "Acute Shock"
        elif score >= 60:
            label = "Stress"
        elif score >= 30:
            label = "Tension"
        else:
            label = "Healthy"

        # Override with threshold-based labels if configured
        if thresholds.critical:
            if score >= thresholds.critical:
                label = "Acute Shock"
            elif score >= thresholds.warning:
                label = "Stress"
            elif score >= thresholds.healthy:
                label = "Tension"
            else:
                label = "Healthy"

        components = {
            "liquidation_velocity": liquidation_velocity,
            "oi_change_pct": round(oi_change_pct, 2),
            "spread_widening": round(spread_widening, 2),
        }

        metadata = {
            "liquidations_last_minute": liquidation_velocity,
            "oi_change_pct": oi_change_pct,
            "spread_widening": spread_widening,
        }

        return VitalSign(
            name=VitalSignName.STRESS,
            score=score,
            label=label,
            components=components,
            metadata=metadata,
            calculated_at=datetime.now().timestamp() * 1000,
        )

    except Exception as e:
        logger.error(f"Error calculating stress vital sign: {e}", exc_info=True)
        return VitalSign(
            name=VitalSignName.STRESS,
            score=50,
            label="Error",
            components={"liquidation_velocity": 0, "oi_change_pct": 0.0, "spread_widening": 0.0},
            metadata={"error": str(e)},
            calculated_at=datetime.now().timestamp() * 1000,
        )
