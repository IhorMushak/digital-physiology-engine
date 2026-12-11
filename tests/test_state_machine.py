"""Tests for StateClassifier."""

import pytest

from dpe.config import settings
from dpe.models import OrganismState, VitalSign, VitalSignName
from dpe.state_machine.classifier import StateClassifier


def _vs(name: VitalSignName, score: float) -> VitalSign:
    return VitalSign(
        name=name, score=score, label="Test", components={}, metadata={}, calculated_at=1000.0
    )


def _all_vs(score: float) -> tuple:
    return (
        _vs(VitalSignName.LIQUIDITY, score),
        _vs(VitalSignName.VOLATILITY, score),
        _vs(VitalSignName.STRESS, score),
        _vs(VitalSignName.LEVERAGE, score),
        _vs(VitalSignName.FEAR, score),
        _vs(VitalSignName.ACTIVITY, score),
    )


def _fast_classifier() -> StateClassifier:
    """Classifier without the dwell time gate (transitions applied at once)."""
    return StateClassifier(min_time_in_state=0, min_consecutive=1)


class TestComposite:
    def test_weighted_composite(self):
        c = StateClassifier()
        li, vo, st, le, fe, ac = _all_vs(50)
        assert c.calculate_composite_score(li, vo, st, le, fe, ac) == 50.0

    def test_weighted_custom(self):
        c = StateClassifier()
        # liquidity 100, others 0 => composite 0.2*100=20
        li = _vs(VitalSignName.LIQUIDITY, 100)
        rest = [
            _vs(n, 0)
            for n in [
                VitalSignName.VOLATILITY,
                VitalSignName.STRESS,
                VitalSignName.LEVERAGE,
                VitalSignName.FEAR,
                VitalSignName.ACTIVITY,
            ]
        ]
        vo, st, le, fe, ac = rest
        comp = c.calculate_composite_score(li, vo, st, le, fe, ac)
        assert comp == pytest.approx(20.0)

    def test_range_0_100(self):
        c = StateClassifier()
        li, vo, st, le, fe, ac = _all_vs(100)
        assert c.calculate_composite_score(li, vo, st, le, fe, ac) == 100
        li0, vo0, st0, le0, fe0, ac0 = _all_vs(0)
        assert c.calculate_composite_score(li0, vo0, st0, le0, fe0, ac0) == 0

    def test_invalid_weights_sum(self):
        c = StateClassifier()
        li, vo, st, le, fe, ac = _all_vs(50)
        with pytest.raises(ValueError, match="must sum to 1.0"):
            c.calculate_composite_score(
                li,
                vo,
                st,
                le,
                fe,
                ac,
                weights={
                    "liquidity": 1.0,
                    "volatility": 1.0,
                    "stress": 0,
                    "leverage": 0,
                    "fear": 0,
                    "activity": 0,
                },
            )

    def test_custom_weights_valid(self):
        c = StateClassifier()
        li, vo, st, le, fe, ac = _all_vs(50)
        w = {
            "liquidity": 0.2,
            "volatility": 0.15,
            "stress": 0.25,
            "leverage": 0.15,
            "fear": 0.15,
            "activity": 0.10,
        }
        assert c.calculate_composite_score(li, vo, st, le, fe, ac, weights=w) == 50.0


class TestHysteresisTransitions:
    def test_healthy_stays_healthy(self):
        c = StateClassifier()
        assert c._current_state == OrganismState.HEALTHY
        assert c.classify_state(10) == OrganismState.HEALTHY
        assert c.classify_state(39) == OrganismState.HEALTHY

    def test_healthy_to_tension(self):
        c = _fast_classifier()
        assert c.classify_state(40) == OrganismState.TENSION
        # Escalation requires evaluate to actually transition state
        li, vo, st, le, fe, ac = _all_vs(45)
        new_state, info = c.evaluate_transition(li, vo, st, le, fe, ac)
        assert new_state == OrganismState.TENSION
        assert info["transition_type"] == "ESCALATION"

    def test_full_escalation_path(self):
        c = _fast_classifier()
        # HEALTHY -> TENSION
        li, vo, st, le, fe, ac = _all_vs(45)
        s, _ = c.evaluate_transition(li, vo, st, le, fe, ac)
        assert s == OrganismState.TENSION
        # TENSION -> STRESS
        li, vo, st, le, fe, ac = _all_vs(65)
        s, _ = c.evaluate_transition(li, vo, st, le, fe, ac)
        assert s == OrganismState.STRESS
        # STRESS -> SHOCK
        li, vo, st, le, fe, ac = _all_vs(85)
        s, _ = c.evaluate_transition(li, vo, st, le, fe, ac)
        assert s == OrganismState.ACUTE_SHOCK

    def test_recovery_path(self):
        c = _fast_classifier()
        # Get to SHOCK first
        for score in [45, 65, 85]:
            li, vo, st, le, fe, ac = _all_vs(score)
            c.evaluate_transition(li, vo, st, le, fe, ac)
        assert c._current_state == OrganismState.ACUTE_SHOCK
        # SHOCK -> STRESS when <60
        li, vo, st, le, fe, ac = _all_vs(59)
        s, info = c.evaluate_transition(li, vo, st, le, fe, ac)
        assert s == OrganismState.STRESS
        assert info["transition_type"] == "RECOVERY"
        # STRESS -> TENSION when <40
        li, vo, st, le, fe, ac = _all_vs(39)
        s, _ = c.evaluate_transition(li, vo, st, le, fe, ac)
        assert s == OrganismState.TENSION
        # TENSION -> HEALTHY when <20
        li, vo, st, le, fe, ac = _all_vs(19)
        s, _ = c.evaluate_transition(li, vo, st, le, fe, ac)
        assert s == OrganismState.HEALTHY

    def test_hysteresis_prevents_flapping(self):
        c = _fast_classifier()
        # In TENSION, score 45 should stay TENSION not go back to HEALTHY (needs <20)
        li, vo, st, le, fe, ac = _all_vs(45)
        c.evaluate_transition(li, vo, st, le, fe, ac)
        assert c._current_state == OrganismState.TENSION
        # 30 should still be TENSION (needs <20 to recover)
        assert c.classify_state(30) == OrganismState.TENSION
        assert c.classify_state(19) == OrganismState.HEALTHY

    def test_shock_recovery_needs_sustained(self):
        c = _fast_classifier()
        for score in [45, 65, 85]:
            li, vo, st, le, fe, ac = _all_vs(score)
            c.evaluate_transition(li, vo, st, le, fe, ac)
        # At 75 stays SHOCK (needs <60)
        assert c.classify_state(75) == OrganismState.ACUTE_SHOCK
        assert c.classify_state(59) == OrganismState.STRESS

    def test_one_step_escalation_only(self):
        c = _fast_classifier()
        # From HEALTHY, even 85 should only go to TENSION in one step via classify_state
        assert c.classify_state(85) == OrganismState.TENSION
        # Need multiple evaluate calls to reach SHOCK
        li, vo, st, le, fe, ac = _all_vs(85)
        c.evaluate_transition(li, vo, st, le, fe, ac)
        assert c._current_state == OrganismState.TENSION
        c.evaluate_transition(li, vo, st, le, fe, ac)
        assert c._current_state == OrganismState.STRESS

    def test_reset(self):
        c = StateClassifier()
        li, vo, st, le, fe, ac = _all_vs(85)
        c.evaluate_transition(li, vo, st, le, fe, ac)
        c.reset()
        assert c._current_state == OrganismState.HEALTHY
        assert c._last_composite == 0.0

    def test_get_state_info(self):
        c = StateClassifier()
        info = c.get_state_info()
        assert info["current_state"] == OrganismState.HEALTHY
        assert "composite_score" in info
        assert "time_in_current_state_seconds" in info

    def test_evaluate_stable(self):
        c = StateClassifier()
        li, vo, st, le, fe, ac = _all_vs(10)
        s, info = c.evaluate_transition(li, vo, st, le, fe, ac)
        assert s == OrganismState.HEALTHY
        assert info["transition_type"] == "STABLE"


class TestDwellTime:
    """The 2B dwell gate and its legacy symmetric override."""

    def test_defaults_come_from_settings(self):
        c = StateClassifier()
        assert c.min_consecutive == StateClassifier._MIN_CONSECUTIVE
        # 2B asymmetric defaults: escalation immediate, recovery delayed.
        assert c.escalation_dwell_seconds == settings.state_machine.escalation_dwell_seconds
        assert settings.state_machine.escalation_dwell_seconds == 0.0
        assert c.recovery_dwell_seconds == settings.state_machine.recovery_dwell_seconds
        assert settings.state_machine.recovery_dwell_seconds == 60.0
        # The deprecated symmetric knob is still loaded for old configs.
        assert c.min_time_in_state == settings.state_machine.min_time_in_state

    def test_single_recovery_evaluation_does_not_switch_state(self):
        """A first recovery candidate stays pending (2B: dwell + consecutive)."""
        c = StateClassifier()
        # Escalation applies on the first evaluation.
        c.evaluate_transition(*_all_vs(45))
        assert c._current_state == OrganismState.TENSION
        # A single recovery candidate is pending, not applied.
        state, info = c.evaluate_transition(*_all_vs(10))
        assert state == OrganismState.TENSION
        assert info["transition_type"] == "STABLE"
        assert info["pending_state"] == OrganismState.HEALTHY
        assert info["pending_count"] == 1

    def test_legacy_min_time_in_state_keeps_symmetric_gate(self):
        """Explicit legacy min_time_in_state gates escalation too (pre-2B)."""
        c = StateClassifier(min_time_in_state=60, min_consecutive=2)
        li, vo, st, le, fe, ac = _all_vs(45)
        state, info = c.evaluate_transition(li, vo, st, le, fe, ac)
        assert state == OrganismState.HEALTHY
        assert info["transition_type"] == "STABLE"
        assert info["pending_state"] == OrganismState.TENSION
        assert info["pending_count"] == 1
        # ... and applies the escalation once the dwell has elapsed.
        c._time_in_current_state = 120.0
        state, info = c.evaluate_transition(li, vo, st, le, fe, ac)
        assert state == OrganismState.TENSION
        assert info["transition_type"] == "ESCALATION"

    def test_recovery_requires_two_consecutive_evaluations(self):
        """min_consecutive applies to recovery; escalation is immediate."""
        c = StateClassifier(min_time_in_state=0, min_consecutive=2)
        li, vo, st, le, fe, ac = _all_vs(45)
        state, _ = c.evaluate_transition(li, vo, st, le, fe, ac)
        assert state == OrganismState.TENSION  # escalation on the first evaluation
        healthy = _all_vs(10)
        state, info = c.evaluate_transition(*healthy)
        assert state == OrganismState.TENSION  # 1/2 consecutive - not enough
        assert info["pending_count"] == 1
        state, info = c.evaluate_transition(*healthy)
        assert state == OrganismState.HEALTHY
        assert info["transition_type"] == "RECOVERY"

    def test_recovery_requires_dwell_time(self):
        c = StateClassifier(min_consecutive=1)
        c.evaluate_transition(*_all_vs(45))  # immediate escalation to TENSION
        c.evaluate_transition(*_all_vs(65))  # immediate escalation to STRESS
        down = _all_vs(39)
        # the state was held for less than the required recovery dwell
        state, _ = c.evaluate_transition(*down)
        assert state == OrganismState.STRESS
        # simulate that the state was held long enough
        c._time_in_current_state = 120.0
        state, info = c.evaluate_transition(*down)
        assert state == OrganismState.TENSION
        assert info["transition_type"] == "RECOVERY"

    def test_pending_state_is_reset_when_candidate_returns_to_current(self):
        """A candidate equal to the current state drops the pending recovery."""
        c = StateClassifier()
        c.evaluate_transition(*_all_vs(45))  # immediate escalation to TENSION
        c.evaluate_transition(*_all_vs(65))  # immediate escalation to STRESS
        c.evaluate_transition(*_all_vs(39))  # pending recovery (TENSION, 1)
        # candidate back at the current state resets the pending counter
        state, info = c.evaluate_transition(*_all_vs(65))
        assert state == OrganismState.STRESS
        assert info["pending_state"] is None
        assert info["pending_count"] == 0
        # a single new down candidate is not enough even with dwell elapsed
        c._time_in_current_state = 120.0
        state, info = c.evaluate_transition(*_all_vs(39))
        assert state == OrganismState.STRESS
        assert info["pending_count"] == 1


class TestAsymmetricDwellGate:
    """2B: escalation is immediate, recovery must be earned."""

    def test_escalation_is_immediate_on_first_evaluation(self):
        c = StateClassifier()  # defaults: escalation dwell 0, recovery 60s/2x
        assert c._time_in_current_state == 0.0
        state, info = c.evaluate_transition(*_all_vs(45))
        assert state == OrganismState.TENSION
        assert info["transition_type"] == "ESCALATION"
        assert c._time_in_current_state == 0.0  # no dwell was required

    def test_escalation_ignores_min_consecutive(self):
        c = StateClassifier(min_consecutive=5)
        for score, expected in [
            (45, OrganismState.TENSION),
            (65, OrganismState.STRESS),
            (85, OrganismState.ACUTE_SHOCK),
        ]:
            state, info = c.evaluate_transition(*_all_vs(score))
            assert state == expected
            assert info["transition_type"] == "ESCALATION"

    def test_configured_escalation_dwell_blocks_until_elapsed(self):
        c = StateClassifier(escalation_dwell_seconds=30, min_consecutive=5)
        state, info = c.evaluate_transition(*_all_vs(45))
        assert state == OrganismState.HEALTHY
        assert info["pending_state"] == OrganismState.TENSION
        c._time_in_current_state = 31.0
        state, info = c.evaluate_transition(*_all_vs(45))
        assert state == OrganismState.TENSION  # a single evaluation is enough
        assert info["transition_type"] == "ESCALATION"

    def test_recovery_requires_dwell_and_two_consecutive(self):
        c = StateClassifier()  # defaults
        c.evaluate_transition(*_all_vs(45))  # immediate escalation to TENSION
        c.evaluate_transition(*_all_vs(65))  # immediate escalation to STRESS
        down = _all_vs(39)  # classify_state(STRESS, 39) -> TENSION
        # first recovery candidate: pending (1/2), dwell not elapsed
        state, info = c.evaluate_transition(*down)
        assert state == OrganismState.STRESS
        assert info["pending_state"] == OrganismState.TENSION
        assert info["pending_count"] == 1
        # second consecutive candidate: counter satisfied, dwell still not
        state, info = c.evaluate_transition(*down)
        assert state == OrganismState.STRESS
        assert info["pending_count"] == 2
        # dwell elapsed -> the recovery applies on the next evaluation
        c._time_in_current_state = 120.0
        state, info = c.evaluate_transition(*down)
        assert state == OrganismState.TENSION
        assert info["transition_type"] == "RECOVERY"

    def test_different_down_candidate_restarts_the_counter(self):
        c = StateClassifier()
        c.evaluate_transition(*_all_vs(45))  # TENSION
        c.evaluate_transition(*_all_vs(65))  # STRESS
        c._time_in_current_state = 120.0
        # classify_state gives STRESS a single down neighbour (TENSION), so a
        # different down candidate is injected to exercise the restart rule.
        c._pending_state = OrganismState.HEALTHY
        c._pending_count = 1
        state, info = c.evaluate_transition(*_all_vs(39))
        assert state == OrganismState.STRESS
        assert info["pending_state"] == OrganismState.TENSION
        assert info["pending_count"] == 1  # restarted from 1

    def test_recovery_dwell_seconds_parameter(self):
        c = StateClassifier(recovery_dwell_seconds=5)
        c.evaluate_transition(*_all_vs(45))  # immediate escalation to TENSION
        healthy = _all_vs(10)
        state, info = c.evaluate_transition(*healthy)
        assert state == OrganismState.TENSION  # dwell 0 < 5
        c._time_in_current_state = 6.0
        state, info = c.evaluate_transition(*healthy)
        assert state == OrganismState.HEALTHY
        assert info["transition_type"] == "RECOVERY"

    def test_backwards_compatible_call_without_new_parameters(self):
        """Existing StateClassifier(...) calls keep working."""
        c = StateClassifier()
        state, info = c.evaluate_transition(*_all_vs(45))
        assert state == OrganismState.TENSION  # 2B default: escalation immediate
        legacy = StateClassifier(min_time_in_state=60, min_consecutive=2)
        state, info = legacy.evaluate_transition(*_all_vs(45))
        assert state == OrganismState.HEALTHY  # legacy symmetric gate honoured
        assert info["pending_state"] == OrganismState.TENSION
