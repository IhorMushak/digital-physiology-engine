"""Fear vital sign calculator.

Calculates market fear/sentiment from Fear & Greed Index and social sentiment.

Score 0-100:
- 0-20: EXTREME GREED
- 20-40: GREED
- 40-60: NEUTRAL
- 60-80: FEAR
- 80-100: EXTREME FEAR

Note: Lower score = more fear, higher score = more greed.
This is inverted compared to other vital signs.
"""

import logging
from datetime import datetime

from dpe.config import VitalSignsThresholds
from dpe.ingestion.accumulator import DataAccumulator
from dpe.models import VitalSign, VitalSignName

logger = logging.getLogger(__name__)


def calculate_fear_vital_sign(
    fear_greed_index: dict | None = None,
    external_poller=None,
    accumulator: DataAccumulator | None = None,
    thresholds: VitalSignsThresholds | None = None,
) -> VitalSign:
    """Calculate fear vital sign from Fear & Greed Index and sentiment data.

    Score 0-100 (inverted):
    - 0-20: EXTREME GREED (high score = greed)
    - 20-40: GREED
    - 40-60: NEUTRAL
    - 60-80: FEAR
    - 80-100: EXTREME FEAR

    Args:
        fear_greed_index: dict with "value" (0-100) and "classification"
        external_poller: ExternalApiPoller for fetching F&G
        accumulator: DataAccumulator for accessing historical F&G
        thresholds: VitalSignsThresholds for label determination

    Returns:
        VitalSign object with score 0-100 and label
    """
    thresholds = thresholds or VitalSignsThresholds()

    try:
        # Get Fear & Greed Index value
        if fear_greed_index and "value" in fear_greed_index:
            fg_value = fear_greed_index["value"]
        else:
            # Fetch from external source
            if external_poller:
                fg_data = external_poller.get_fear_greed_index()
                if fg_data and "value" in fg_data:
                    fg_value = fg_data["value"]
                else:
                    fg_value = 50  # default neutral
            else:
                fg_value = 50  # default neutral

        # Invert: Fear & Greed Index has 0=Extreme Fear, 100=Extreme Greed
        # But our scale: 0=Extreme Fear, 100=Extreme Greed
        # So we use the value directly but need to map:
        # F&G: 0-100 where 0=Extreme Fear, 100=Extreme Greed
        # Our scale: 0-100 where 0=Extreme Fear, 100=Extreme Greed
        # They're the same direction, so use fg_value directly

        score = int(fg_value)  # 0-100

        # Determine label
        if score <= 20:
            label = "Extreme Fear"
        elif score <= 40:
            label = "Fear"
        elif score <= 60:
            label = "Neutral"
        elif score <= 80:
            label = "Greed"
        else:
            label = "Extreme Greed"

        # Override with threshold-based labels if configured
        if thresholds.critical:
            # Fear thresholds (lower score = more fear)
            if score <= thresholds.critical:
                label = "Extreme Fear"
            elif score <= thresholds.warning:
                label = "Fear"
            elif score <= thresholds.healthy:
                label = "Neutral"
            else:
                label = "Greed"

        fg_class = "Neutral"
        if fear_greed_index and isinstance(fear_greed_index, dict):
            fg_class = fear_greed_index.get("classification", "Neutral")
        components = {
            "fear_greed_value": float(fg_value),
        }
        # Store classification in metadata, not components (components expects float)
        metadata_class = fg_class

        # Get historical context from accumulator
        metadata = {
            "fear_greed_value": fg_value,
            "classification": metadata_class,
        }

        if accumulator:
            # Get historical F&G data
            hist = accumulator.get_fear_greed_history(hours=24)
            if hist:
                # Calculate trend
                recent_values = [h.get("value", 50) for h in hist[:5]]
                if len(recent_values) >= 2:
                    trend = recent_values[-1] - recent_values[0]
                    metadata["fear_greed_trend"] = round(trend, 2)
                    metadata["fear_greed_history"] = recent_values

        return VitalSign(
            name=VitalSignName.FEAR,
            score=score,
            label=label,
            components=components,
            metadata=metadata,
            calculated_at=datetime.now().timestamp() * 1000,
        )

    except Exception as e:
        logger.error(f"Error calculating fear vital sign: {e}", exc_info=True)
        return VitalSign(
            name=VitalSignName.FEAR,
            score=50,
            label="Neutral",
            components={"fear_greed_value": 50.0},
            metadata={"error": str(e)},
            calculated_at=datetime.now().timestamp() * 1000,
        )