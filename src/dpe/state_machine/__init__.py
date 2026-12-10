"""State machine for organism state classification.

Defines:
- OrganismState enum (HEALTHY, TENSION, STRESS, ACUTE_SHOCK)
- Transition rules with hysteresis thresholds
- Composite score calculation
- State transition tracking
- State classifier

Exports:
- OrganismState
- StateClassifier
- calculate_composite_score
- classify_state
- evaluate_transitions
- StateMachineSnapshot
"""

# Default thresholds for label determination (stress oriented: higher = worse)
DEFAULT_THRESHOLDS = {
    "liquidity": {"critical": 80, "warning": 60, "healthy": 30},
    "volatility": {"critical": 90, "warning": 70, "healthy": 40},
    "stress": {"critical": 80, "warning": 60, "healthy": 30},
    "leverage": {"critical": 85, "warning": 70, "healthy": 40},
    "fear": {"critical": 90, "warning": 75, "healthy": 50},
    "activity": {"critical": 95, "warning": 80, "healthy": 50},
}
