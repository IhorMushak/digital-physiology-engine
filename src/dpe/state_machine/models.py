"""State machine models for organism state classification.

Defines:
- OrganismState enum (HEALTHY, TENSION, STRESS, ACUTE_SHOCK)
- Transition rules with hysteresis thresholds
- Composite score calculation
- State transition tracking
"""

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, Field, model_validator


class OrganismState(StrEnum):
    """Overall state of the Binance organism.

    States progress from healthy to acute shock as stress increases.
    Recovery goes in reverse, but requires sustained improvement (hysteresis).
    """

    HEALTHY = "HEALTHY"
    TENSION = "TENSION"
    STRESS = "STRESS"
    ACUTE_SHOCK = "ACUTE_SHOCK"


# State ordering for comparison (higher index = more stressed)
_STATE_SEVERITY: dict[OrganismState, int] = {
    OrganismState.HEALTHY: 0,
    OrganismState.TENSION: 1,
    OrganismState.STRESS: 2,
    OrganismState.ACUTE_SHOCK: 3,
}


class TransitionType(StrEnum):
    """Direction of state transition."""

    ESCALATION = "ESCALATION"
    RECOVERY = "RECOVERY"
    STABLE = "STABLE"


class VitalSignName(StrEnum):
    """Names of the 6 vital sign subsystems."""

    LIQUIDITY = "liquidity"
    VOLATILITY = "volatility"
    STRESS = "stress"
    LEVERAGE = "leverage"
    FEAR = "fear"
    ACTIVITY = "activity"


class TransitionRule(BaseModel):
    """A single transition rule defining when a state change occurs.

    Uses hysteresis: escalation thresholds are higher than recovery thresholds
    for the same boundary. This prevents rapid flapping between states.
    """

    from_state: OrganismState
    to_state: OrganismState
    transition_type: TransitionType
    composite_threshold: float
    # ^ For ESCALATION: composite must be >= threshold
    # ^ For RECOVERY: composite must be < threshold
    min_time_in_state: float = 60.0
    # ^ Minimum seconds in from_state before transition is allowed


class TransitionResult(BaseModel):
    """Result of evaluating a state transition."""

    transitioned: bool
    from_state: OrganismState | None = None
    to_state: OrganismState | None = None
    transition_type: TransitionType = TransitionType.STABLE
    composite_score: float = 0.0
    matched_rule: TransitionRule | None = None
    time_in_previous_state: float = 0.0
    reason: str = ""


class StateTransitionRecord(BaseModel):
    """Record of a single state transition."""

    from_state: OrganismState
    to_state: OrganismState
    transition_type: TransitionType
    composite_score: float
    vital_signs_snapshot: dict[str, float] = Field(default_factory=dict)
    timestamp: float  # Unix ms
    duration_in_previous_state: float  # seconds


class StateHistory(BaseModel):
    """History of state transitions."""

    transitions: list[StateTransitionRecord] = Field(default_factory=list)
    max_history: int = 100

    def add(self, record: StateTransitionRecord) -> None:
        """Add a transition record, trimming old entries."""
        self.transitions.append(record)
        if len(self.transitions) > self.max_history:
            self.transitions = self.transitions[-self.max_history :]


class CompositeScoreConfig(BaseModel):
    """Configuration for composite score calculation.

    Weights must sum to 1.0. Each weight determines how much
    the corresponding vital sign influences the composite score.
    """

    weights: dict[str, float] = Field(
        default_factory=lambda: {
            "liquidity": 0.20,
            "volatility": 0.15,
            "stress": 0.25,
            "leverage": 0.15,
            "fear": 0.15,
            "activity": 0.10,
        }
    )

    @model_validator(mode="after")
    def _validate_weights(self) -> Self:
        if self.weights:
            total = sum(self.weights.values())
            if abs(total - 1.0) > 0.01:
                msg = f"Weights must sum to 1.0, got {total}"
                raise ValueError(msg)
        return self


class CompositeScore(BaseModel):
    """Calculated composite stress score."""

    value: float = Field(ge=0.0, le=100.0)
    contributing_factors: list[str] = Field(default_factory=list)
    # ^ vital signs with score > 60 (high stress contributors)
    weights_used: dict[str, float] = Field(default_factory=dict)
    calculated_at: float  # Unix ms


class HysteresisConfig(BaseModel):
    """Configuration for hysteresis behavior.

    Hysteresis prevents flapping by requiring different thresholds
    for escalation vs recovery, plus minimum time in each state.
    """

    # Escalation thresholds (forward transitions)
    escalation: dict[str, float] = Field(
        default_factory=lambda: {
            "HEALTHY->TENSION": 40.0,
            "TENSION->STRESS": 60.0,
            "STRESS->ACUTE_SHOCK": 80.0,
        }
    )
    # Recovery thresholds (backward transitions -- lower than escalation)
    recovery: dict[str, float] = Field(
        default_factory=lambda: {
            "ACUTE_SHOCK->STRESS": 60.0,
            "STRESS->TENSION": 40.0,
            "TENSION->HEALTHY": 20.0,
        }
    )
    # Minimum time in state before transition (seconds)
    min_time_in_state: float = 60.0
    # Minimum number of consecutive evaluations meeting threshold
    min_consecutive: int = 2


class StateMachineSnapshot(BaseModel):
    """Complete snapshot of the state machine at a point in time."""

    current_state: OrganismState
    previous_state: OrganismState | None = None
    composite_score: float
    time_in_current_state: float  # seconds
    consecutive_count: int  # how many consecutive evaluations at this state
    last_transition: StateTransitionRecord | None = None
    history: list[StateTransitionRecord] = Field(default_factory=list)
    timestamp: float  # Unix ms

    @property
    def is_escalating(self) -> bool:
        """Check if the system is in an escalating state (STRESS or ACUTE_SHOCK)."""
        return _STATE_SEVERITY.get(self.current_state, 0) >= 2

    @property
    def severity_level(self) -> int:
        """Numeric severity level (0-3)."""
        return _STATE_SEVERITY.get(self.current_state, 0)
