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
    """The documented dwell time (min_time_in_state) and consecutive guard."""

    def test_defaults_come_from_settings(self):
        c = StateClassifier()
        assert c.min_time_in_state == settings.state_machine.min_time_in_state
        assert c.min_consecutive == StateClassifier._MIN_CONSECUTIVE

    def test_single_evaluation_does_not_switch_state(self):
        c = StateClassifier(min_time_in_state=60, min_consecutive=2)
        li, vo, st, le, fe, ac = _all_vs(45)
        state, info = c.evaluate_transition(li, vo, st, le, fe, ac)
        assert state == OrganismState.HEALTHY
        assert info["transition_type"] == "STABLE"
        assert info["pending_state"] == OrganismState.TENSION
        assert info["pending_count"] == 1

    def test_transition_requires_two_consecutive_evaluations(self):
        c = StateClassifier(min_time_in_state=0, min_consecutive=2)
        li, vo, st, le, fe, ac = _all_vs(45)
        state, _ = c.evaluate_transition(li, vo, st, le, fe, ac)
        assert state == OrganismState.HEALTHY
        state, info = c.evaluate_transition(li, vo, st, le, fe, ac)
        assert state == OrganismState.TENSION
        assert info["transition_type"] == "ESCALATION"

    def test_transition_requires_dwell_time(self):
        c = StateClassifier(min_time_in_state=60, min_consecutive=1)
        li, vo, st, le, fe, ac = _all_vs(45)
        # state was held for less than the required time
        state, _ = c.evaluate_transition(li, vo, st, le, fe, ac)
        assert state == OrganismState.HEALTHY
        # simulate that the state was held long enough
        c._time_in_current_state = 120.0
        state, info = c.evaluate_transition(li, vo, st, le, fe, ac)
        assert state == OrganismState.TENSION
        assert info["transition_type"] == "ESCALATION"

    def test_pending_state_is_reset_when_score_recovers(self):
        c = StateClassifier(min_time_in_state=0, min_consecutive=2)
        li, vo, st, le, fe, ac = _all_vs(45)
        c.evaluate_transition(li, vo, st, le, fe, ac)
        healthy, _, _, _, _, _ = _all_vs(10)
        state, info = c.evaluate_transition(healthy, healthy, healthy, healthy, healthy, healthy)
        assert state == OrganismState.HEALTHY
        assert info["pending_state"] is None
        assert info["pending_count"] == 0
