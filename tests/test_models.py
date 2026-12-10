"""Tests for Pydantic models validation."""

import pytest
from pydantic import ValidationError

from dpe.models import (
    AlertEvent,
    AlertRule,
    AlertSeverity,
    CompositeScore,
    FearGreedIndex,
    KlineEvent,
    KlineInterval,
    OrderBookLevel,
    OrderBookSnapshot,
    OrganismState,
    StateTransition,
    TradeEvent,
    TradeSide,
    TransitionType,
    VitalSign,
    VitalSignName,
    VitalSignsSnapshot,
)


def _make_vital(name=VitalSignName.LIQUIDITY, score=50.0, label="Healthy") -> VitalSign:
    return VitalSign(
        name=name,
        score=score,
        label=label,
        components={},
        metadata={},
        calculated_at=1_000.0,
    )


class TestOrganismState:
    def test_values(self):
        assert OrganismState.HEALTHY == "HEALTHY"
        assert OrganismState.TENSION == "TENSION"
        assert OrganismState.STRESS == "STRESS"
        assert OrganismState.ACUTE_SHOCK == "ACUTE_SHOCK"

    def test_is_string_enum(self):
        assert isinstance(OrganismState.HEALTHY, str)


class TestVitalSignName:
    def test_all_names(self):
        assert VitalSignName.LIQUIDITY == "liquidity"
        assert VitalSignName.VOLATILITY == "volatility"
        assert VitalSignName.STRESS == "stress"
        assert VitalSignName.LEVERAGE == "leverage"
        assert VitalSignName.FEAR == "fear"
        assert VitalSignName.ACTIVITY == "activity"


class TestVitalSign:
    def test_valid(self):
        vs = _make_vital(score=75.5)
        assert vs.score == 75.5
        assert vs.name == VitalSignName.LIQUIDITY

    def test_score_boundaries(self):
        assert _make_vital(score=0).score == 0
        assert _make_vital(score=100).score == 100

    def test_score_out_of_range_low(self):
        with pytest.raises(ValidationError):
            _make_vital(score=-1)

    def test_score_out_of_range_high(self):
        with pytest.raises(ValidationError):
            _make_vital(score=101)

    def test_with_components(self):
        vs = VitalSign(
            name=VitalSignName.VOLATILITY,
            score=60,
            label="Moderate",
            components={"realized_vol_pct": 30.0},
            metadata={"sample_size": 20},
            calculated_at=1000,
        )
        assert vs.components["realized_vol_pct"] == 30.0

    def test_label_preserved(self):
        vs = _make_vital(label="Critical")
        assert vs.label == "Critical"


class TestVitalSignsSnapshot:
    def test_scores_property(self):
        snap = VitalSignsSnapshot(
            liquidity=_make_vital(VitalSignName.LIQUIDITY, 10),
            volatility=_make_vital(VitalSignName.VOLATILITY, 20),
            stress=_make_vital(VitalSignName.STRESS, 30),
            leverage=_make_vital(VitalSignName.LEVERAGE, 40),
            fear=_make_vital(VitalSignName.FEAR, 50),
            activity=_make_vital(VitalSignName.ACTIVITY, 60),
            timestamp=1000,
        )
        scores = snap.scores
        assert scores[VitalSignName.LIQUIDITY] == 10
        assert scores[VitalSignName.ACTIVITY] == 60
        assert len(scores) == 6


class TestCompositeScore:
    def test_valid(self):
        cs = CompositeScore(value=55.0, calculated_at=1000)
        assert cs.value == 55.0

    def test_out_of_range(self):
        with pytest.raises(ValidationError):
            CompositeScore(value=150, calculated_at=1000)

    def test_contributing_factors_default(self):
        cs = CompositeScore(value=10, calculated_at=1000)
        assert cs.contributing_factors == []


class TestStateTransition:
    def test_valid(self):
        t = StateTransition(
            from_state=OrganismState.HEALTHY,
            to_state=OrganismState.TENSION,
            transition_type=TransitionType.ESCALATION,
            composite_score=45.0,
            trigger_vital_signs={"stress": 80},
            timestamp=1000,
            duration_in_previous_state=60.0,
        )
        assert t.from_state == OrganismState.HEALTHY
        assert t.transition_type == TransitionType.ESCALATION

    def test_recovery(self):
        t = StateTransition(
            from_state=OrganismState.STRESS,
            to_state=OrganismState.TENSION,
            transition_type=TransitionType.RECOVERY,
            composite_score=35.0,
            trigger_vital_signs={},
            timestamp=2000,
            duration_in_previous_state=120.0,
        )
        assert t.transition_type == TransitionType.RECOVERY


class TestOrderBookSnapshot:
    def test_best_bid_ask(self):
        snap = OrderBookSnapshot(
            symbol="btcusdt",
            bids=[
                OrderBookLevel(price=100.0, quantity=1.0),
                OrderBookLevel(price=99.0, quantity=2.0),
            ],
            asks=[OrderBookLevel(price=101.0, quantity=1.0)],
            timestamp=1000,
        )
        assert snap.best_bid == 100.0
        assert snap.best_ask == 101.0
        assert snap.spread == 1.0
        assert snap.mid_price == 100.5

    def test_empty_book(self):
        snap = OrderBookSnapshot(symbol="btcusdt", bids=[], asks=[], timestamp=1000)
        assert snap.best_bid is None
        assert snap.best_ask is None
        assert snap.spread is None
        assert snap.mid_price is None

    def test_frozen(self):
        snap = OrderBookSnapshot(symbol="btcusdt", bids=[], asks=[], timestamp=1000)
        with pytest.raises(ValidationError):
            snap.symbol = "ethusdt"  # type: ignore[misc]


class TestTradeEvent:
    def test_valid(self):
        te = TradeEvent(
            symbol="btcusdt",
            trade_id=123,
            price=50000.0,
            quantity=0.1,
            quote_quantity=5000.0,
            side=TradeSide.BUY,
            timestamp=1000,
        )
        assert te.side == TradeSide.BUY


class TestFearGreedIndex:
    def test_valid(self):
        fg = FearGreedIndex(value=50, classification="Neutral", timestamp=1000)
        assert fg.value == 50

    def test_out_of_range(self):
        with pytest.raises(ValidationError):
            FearGreedIndex(value=200, classification="Invalid", timestamp=1000)
        with pytest.raises(ValidationError):
            FearGreedIndex(value=-1, classification="Invalid", timestamp=1000)


class TestKlineEvent:
    def test_valid(self):
        k = KlineEvent(
            symbol="btcusdt",
            interval=KlineInterval.M1,
            open_time=1000,
            open=1.0,
            high=2.0,
            low=0.5,
            close=1.5,
            volume=100.0,
            quote_volume=150.0,
            trades_count=10,
            is_closed=True,
        )
        assert k.interval == KlineInterval.M1
        assert k.is_closed is True


class TestAlertRule:
    def test_defaults(self):
        rule = AlertRule(rule_id="test", name="Test")
        assert rule.enabled is True
        assert rule.state_triggers == []
        assert rule.min_interval_seconds == 300.0

    def test_with_triggers(self):
        rule = AlertRule(
            rule_id="r1",
            name="Shock",
            state_triggers=[OrganismState.ACUTE_SHOCK],
            vital_sign_thresholds={"stress": 80},
        )
        assert OrganismState.ACUTE_SHOCK in rule.state_triggers


class TestAlertEvent:
    def test_create(self):
        ev = AlertEvent(
            alert_id="a1",
            rule_id="r1",
            severity=AlertSeverity.CRITICAL,
            title="Test",
            message="msg",
            state=OrganismState.ACUTE_SHOCK,
            composite_score=90.0,
            vital_signs={"stress": 90},
            dispatched_at=1000,
            webhook_url="",
        )
        assert ev.severity == AlertSeverity.CRITICAL
        assert ev.delivered is False
