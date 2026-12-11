"""State classifier for the market organism.

Implements the hysteresis-based state machine:
HEALTHY → TENSION → STRESS → ACUTE_SHOCK

Transitions are gated asymmetrically (2B):
- escalation (candidate more severe than current) applies on the first
  evaluation, gated only by `escalation_dwell_seconds` (0 = immediate);
- recovery (candidate less severe than current) must be earned: the current
  state has to be held for `recovery_dwell_seconds` AND the same lower
  candidate has to be seen `min_consecutive` times in a row.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from dpe.config import VitalSignsThresholds, settings
from dpe.models import OrganismState, StateTransition, TransitionType, VitalSign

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

    _SEVERITY: dict[OrganismState, int] = {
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

    def __init__(
        self,
        thresholds: VitalSignsThresholds | None = None,
        min_time_in_state: float | None = None,
        min_consecutive: int | None = None,
        escalation_dwell_seconds: float | None = None,
        recovery_dwell_seconds: float | None = None,
    ):
        if thresholds is None:
            thresholds = VitalSignsThresholds(critical=80, warning=60, healthy=30)
        self.thresholds = thresholds
        # Deprecated symmetric dwell (pre-2B). When passed explicitly it still
        # gates both directions; otherwise it is only kept for introspection
        # and the asymmetric 2B defaults from settings apply.
        legacy_dwell: float | None
        if min_time_in_state is None:
            self.min_time_in_state = float(settings.state_machine.min_time_in_state)
            legacy_dwell = None
        else:
            self.min_time_in_state = float(min_time_in_state)
            legacy_dwell = float(min_time_in_state)
        self.min_consecutive = (
            self._MIN_CONSECUTIVE if min_consecutive is None else int(min_consecutive)
        )
        # 2B asymmetric dwell gate: escalations are immediate by default
        # (escalation_dwell_seconds=0, no min_consecutive requirement);
        # recovery requires the current state to be held for
        # recovery_dwell_seconds AND min_consecutive consecutive evaluations
        # of the same lower candidate.
        if escalation_dwell_seconds is not None:
            self.escalation_dwell_seconds = float(escalation_dwell_seconds)
        elif legacy_dwell is not None:
            self.escalation_dwell_seconds = legacy_dwell
        else:
            self.escalation_dwell_seconds = float(settings.state_machine.escalation_dwell_seconds)
        if recovery_dwell_seconds is not None:
            self.recovery_dwell_seconds = float(recovery_dwell_seconds)
        elif legacy_dwell is not None:
            self.recovery_dwell_seconds = legacy_dwell
        else:
            self.recovery_dwell_seconds = float(settings.state_machine.recovery_dwell_seconds)
        self._current_state: OrganismState = OrganismState.HEALTHY
        self._time_in_current_state: float = 0.0
        self._consecutive_count: int = 0
        self._pending_state: OrganismState | None = None
        self._pending_count: int = 0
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
        weights: dict[str, float] | None = None,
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
    ) -> tuple[OrganismState, dict[str, Any]]:
        composite = self.calculate_composite_score(
            liquidity, volatility, stress, leverage, fear, activity
        )
        prev = self._current_state
        candidate = self.classify_state(composite)

        # 2B asymmetric dwell gate. A candidate equal to the current state
        # drops any pending recovery; a different candidate restarts the
        # consecutive counter. Escalations apply on the first evaluation;
        # recovery additionally requires `recovery_dwell_seconds` in the
        # current state and `min_consecutive` consecutive evaluations of the
        # same lower candidate.
        new_state = prev
        transition_type = "STABLE"
        if candidate == prev:
            self._pending_state = None
            self._pending_count = 0
        else:
            if candidate == self._pending_state:
                self._pending_count += 1
            else:
                self._pending_state = candidate
                self._pending_count = 1
            escalating = self._SEVERITY[candidate] > self._SEVERITY[prev]
            if escalating:
                # Immediate by default: only the (zero) escalation dwell gates
                # it, `min_consecutive` does not apply.
                dwell_required = self.escalation_dwell_seconds
                consecutive_ok = True
            else:
                dwell_required = self.recovery_dwell_seconds
                consecutive_ok = self._pending_count >= self.min_consecutive
            dwell_ok = self._time_in_current_state >= dwell_required
            if dwell_ok and consecutive_ok:
                new_state = candidate
                self._pending_state = None
                self._pending_count = 0
            else:
                logger.debug(
                    "%s %s -> %s delayed (%d/%d consecutive, %.1fs/%.1fs in state)",
                    "escalation" if escalating else "recovery",
                    prev.value,
                    candidate.value,
                    self._pending_count,
                    self.min_consecutive,
                    self._time_in_current_state,
                    dwell_required,
                )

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
                transition_type=TransitionType.ESCALATION
                if transition_type == "ESCALATION"
                else TransitionType.RECOVERY,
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
            "pending_state": self._pending_state,
            "pending_count": self._pending_count,
        }
        return new_state, info

    @staticmethod
    def _now_ms() -> float:
        return time.time() * 1000

    def get_state_info(self) -> dict[str, Any]:
        return {
            "current_state": self._current_state,
            "time_in_current_state_seconds": round(self._time_in_current_state, 2),
            "consecutive_evaluations": self._consecutive_count,
            "composite_score": self._last_composite,
        }

    def reset(self) -> None:
        self._current_state = OrganismState.HEALTHY
        self._time_in_current_state = 0.0
        self._consecutive_count = 0
        self._pending_state = None
        self._pending_count = 0
        self._state_history = []
        self._last_composite = 0.0
