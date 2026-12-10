"""Vital signs calculators for the market organism.

Exports:
- calculate_liquidity_vital_sign()
- calculate_volatility_vital_sign()
- calculate_stress_vital_sign()
- calculate_fear_vital_sign()
- calculate_activity_vital_sign()
- VitalSign

Each function returns a VitalSign object with score 0-100 and label.
"""

from dpe.models import VitalSign
from dpe.vital_signs.activity import calculate_activity_vital_sign
from dpe.vital_signs.fear import calculate_fear_vital_sign
from dpe.vital_signs.leverage import calculate_leverage_vital_sign
from dpe.vital_signs.liquidity import calculate_liquidity_vital_sign
from dpe.vital_signs.stress import calculate_stress_vital_sign
from dpe.vital_signs.volatility import calculate_volatility_vital_sign

__all__ = [
    "calculate_liquidity_vital_sign",
    "calculate_volatility_vital_sign",
    "calculate_stress_vital_sign",
    "calculate_fear_vital_sign",
    "calculate_activity_vital_sign",
    "calculate_leverage_vital_sign",
    "VitalSign",
]

# Default thresholds for label determination (stress oriented: higher = worse)
DEFAULT_THRESHOLDS = {
    "liquidity": {"critical": 80, "warning": 60, "healthy": 30},
    "volatility": {"critical": 90, "warning": 70, "healthy": 40},
    "stress": {"critical": 80, "warning": 60, "healthy": 30},
    "leverage": {"critical": 85, "warning": 70, "healthy": 40},
    "fear": {"critical": 90, "warning": 75, "healthy": 50},
    "activity": {"critical": 95, "warning": 80, "healthy": 50},
}
