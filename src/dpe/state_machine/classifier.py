"""State classifier for the market organism.

Implements the hysteresis-based state machine:
HEALTHY → TENSION → STRESS → ACUTE_SHOCK
"""

from __future__ import annotations

import logging
import time
from typing import Dict

from dpe.config import VitalSignsThresholds
from dpe.models import OrganismState, StateTransition, TransitionType, VitalSign
from dpe.state_machine.models import StateMachineSnapshot

logger = logging.getLogger(__name__)

DEFAULT_THRESHOLDS = {
    "healthy_to_tension": 40,
    "tension_to_stress": 60,
    "stress_to_shock": 80,
    "shock_to_stress": 60,
    "stress_to_tension": 40,
    "tension_to_healthy": 20,
}


class StateClassifier:
    """Classifies the organism's state based on vital signs."""

    _SEVERITY: Dict[OrganismState, int] = {
        OrganismState.HEALTHY: 0,
        OrganismState.TENSION: 1,
        OrganismState.STRESS: 2,
        OrganismState.ACUTE_SHOCK: 3,
    }

    _TRANSITION_RULES = {
        (OrganismState.HEALTHY, OrganismState.TENSION): 40.0,
        (OrganismState.TENSION, OrganismState.STRESS): 60.0,
        (OrganismState.STRESS, OrganismState.ACUTE_SHOCK): 80.0,
        (OrganismState.ACUTE_SHOCK, OrganismState.STRESS): 60.0,
        (OrganismState.STRESS, OrganismState.TENSION): 40.0,
        (OrganismState.TENSION, OrganismState.HEALTHY): 20.0,
    }

    _MIN_TIME_IN_STATE: float = 60.0
    _MIN_CONSECUTIVE: int = 2

    def __init__(self, thresholds: VitalSignsThresholds | None = None):
        if thresholds is None:
            thresholds = VitalSignsThresholds(critical=80, warning=60, healthy=30)
        self.thresholds = thresholds
        self._current_state: OrganismState = OrganismState.HEALTHY
        self._time_in_current_state: float = 0.0
        self._consecutive_count: int = 0
        self._state_history: list[StateTransition] = []
        self._last_composite: float = 0.0
        self._last_ts: float = time.time() * 1000

    def calculate_composite_score(
        self,
        liquidity: VitalSign,
        volatility: VitalSign,
        stress: VitalSign,
        leverage: VitalSign,
        fear: VitalSign,
        activity: VitalSign,
        weights: Dict[str, float] | None = None,
    ) -> float:
        """Weighted composite 0-100. Higher = more stressed."""
        weights = weights or {
            "liquidity": 0.20,
            "volatility": 0.15,
            "stress": 0.25,
            "leverage": 0.15,
            "fear": 0.15,
            "activity": 0.10,
        }
        total = sum(weights.values())
        if abs(total - 1.0) > 0.01:
            raise ValueError(f"Weights must sum to 1.0, got {total}")
        composite = (
            liquidity.score * weights["liquidity"]
            + volatility.score * weights["volatility"]
            + stress.score * weights["stress"]
            + leverage.score * weights["leverage"]
            + fear.score * weights["fear"]
            + activity.score * weights["activity"]
        )
        self._last_composite = min(100.0, max(0.0, composite))
        return self._last_composite

    def classify_state(self, composite_score: float) -> OrganismState:
        """Classify with hysteresis."""
        if composite_score >= 80.0:
            candidate = OrganismState.ACUTE_SHOCK
        elif composite_score >= 60.0:
            candidate = OrganismState.STRESS
        elif composite_score >= 40.0:
            candidate = OrganismState.TENSION
        else:
            candidate = OrganismState.HEALTHY

        cur = self._current_state
        # Hysteresis logic
        if cur == OrganismState.HEALTHY:
            if candidate != OrganismState.HEALTHY and composite_score >= 40:
                return OrganismState.TENSION
            return OrganismState.HEALTHY
        if cur == OrganismState.TENSION:
            if composite_score >= 60:
                return OrganismState.STRESS
            if composite_score < 20:
                return OrganismState.HEALTHY
            return OrganismState.TENSION
        if cur == OrganismState.STRESS:
            if composite_score >= 80:
                return OrganismState.ACUTE_SHOCK
            if composite_score < 40:
                return OrganismState.TENSION
            return OrganismState.STRESS
        if cur == OrganismState.ACUTE_SHOCK:
            if composite_score < 60:
                return OrganismState.STRESS
            return OrganismState.ACUTE_SHOCK
        return cur

    def evaluate_transition(
        self,
        liquidity: VitalSign,
        volatility: VitalSign,
        stress: VitalSign,
        leverage: VitalSign,
        fear: VitalSign,
        activity: VitalSign,
    ) -> tuple[OrganismState, dict]:
        composite = self.calculate_composite_score(liquidity, volatility, stress, leverage, fear, activity)
        prev = self._current_state
        new_state = self.classify_state(composite)
        transition_type = "STABLE"
        if new_state != prev:
            self._consecutive_count = 1
            self._time_in_current_state = 0.0
            # Determine type
            if self._SEVERITY[new_state] > self._SEVERITY[prev]:
                transition_type = "ESCALATION"
            else:
                transition_type = "RECOVERY"
            transition = StateTransition(
                from_state=prev,
                to_state=new_state,
                transition_type=TransitionType.ESCALATION if transition_type == "ESCALATION" else TransitionType.RECOVERY,
                composite_score=composite,
                trigger_vital_signs={
                    "liquidity": liquidity.score,
                    "volatility": volatility.score,
                    "stress": stress.score,
                    "leverage": leverage.score,
                    "fear": fear.score,
                    "activity": activity.score,
                },
                timestamp=time.time() * 1000,
                duration_in_previous_state=self._time_in_current_state,
            )
            self._state_history.append(transition)
            if len(self._state_history) > 100:
                self._state_history = self._state_history[-100:]
            self._current_state = new_state
        else:
            self._consecutive_count += 1
            self._time_in_current_state += (time.time() * 1000 - self._last_ts) / 1000.0
        self._last_ts = time.time() * 1000
        info = {
            "composite_score": round(composite, 2),
            "previous_state": prev,
            "new_state": new_state,
            "transition_type": transition_type,
            "time_in_current_state_seconds": round(self._time_in_current_state, 2),
            "consecutive_evaluations": self._consecutive_count,
        }
        return new_state, info

    @staticmethod
    def _now_ms() -> float:
        return time.time() * 1000

    def get_state_info(self) -> dict:
        return {
            "current_state": self._current_state,
            "time_in_current_state_seconds": round(self._time_in_current_state, 2),
            "consecutive_evaluations": self._consecutive_count,
            "composite_score": self._last_composite,
        }

    def reset(self):
        self._current_state = OrganismState.HEALTHY
        self._time_in_current_state = 0.0
        self._consecutive_count = 0
        self._state_history = []
        self._last_composite = 0.0
