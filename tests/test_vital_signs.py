
"""Tests for vital signs calculators."""

import time

from dpe.ingestion.accumulator import DataAccumulator
from dpe.models import OrderBookLevel, OrderBookSnapshot, VitalSignName


class MockSnapshot:
    """Minimal order book mock with required attributes."""

    def __init__(self, bids, asks):
        self.bids = bids
        self.asks = asks
        self.best_bid = bids[0].price if bids else None
        self.best_ask = asks[0].price if asks else None


def _make_snapshot(bid_price=100.0, ask_price=100.1, levels=10):
    bids = [OrderBookLevel(price=bid_price - i * 0.01, quantity=1.0) for i in range(levels)]
    asks = [OrderBookLevel(price=ask_price + i * 0.01, quantity=1.0) for i in range(levels)]
    snap = MockSnapshot(bids, asks)
    # Also test with real OrderBookSnapshot
    return snap


class TestLiquidity:
    def test_fallback_no_book(self):
        from dpe.vital_signs.liquidity import calculate_liquidity_vital_sign

        result = calculate_liquidity_vital_sign(order_book_snapshot=None, recent_trades=[])
        assert result.name == VitalSignName.LIQUIDITY
        assert result.score == 50
        assert result.label == "Neutral"

    def test_fallback_empty_bids(self):
        from dpe.vital_signs.liquidity import calculate_liquidity_vital_sign

        snap = MockSnapshot([], [])
        result = calculate_liquidity_vital_sign(snap, [])
        assert result.score == 50

    def test_healthy_tight_spread(self):
        from dpe.vital_signs.liquidity import calculate_liquidity_vital_sign

        snap = _make_snapshot(bid_price=100.0, ask_price=100.05, levels=50)
        trades = [{"price": 100.0, "quantity": 1.0}] * 30
        result = calculate_liquidity_vital_sign(snap, trades)
        assert 0 <= result.score <= 100
        assert result.name == VitalSignName.LIQUIDITY
        # Liquidity is stress oriented: a deep book with a tight spread => low score
        assert result.score < 40
        assert result.label == "Healthy"
        assert "spread_pct" in result.components

    def test_with_real_snapshot(self):
        from dpe.vital_signs.liquidity import calculate_liquidity_vital_sign

        snap = OrderBookSnapshot(
            symbol="btcusdt",
            bids=[OrderBookLevel(price=100, quantity=5), OrderBookLevel(price=99.9, quantity=10)],
            asks=[OrderBookLevel(price=100.1, quantity=5)],
            timestamp=1000,
        )
        result = calculate_liquidity_vital_sign(snap, [{"price": 100, "quantity": 1}] * 10)
        assert result.score >= 0

    def test_wide_spread_critical(self):
        from dpe.vital_signs.liquidity import calculate_liquidity_vital_sign

        snap = _make_snapshot(bid_price=100, ask_price=120, levels=5)
        result = calculate_liquidity_vital_sign(snap, [])
        assert result.score >= 0
        # A wide spread means dry liquidity => high stress score
        assert result.score > 80
        assert result.label == "Critical"
        assert result.components["spread_pct"] > 10  # 20% spread


class TestVolatility:
    def test_fallback_none(self):
        from dpe.vital_signs.volatility import calculate_volatility_vital_sign

        result = calculate_volatility_vital_sign(klines_1m=None)
        assert result.name == VitalSignName.VOLATILITY
        assert result.score == 50

    def test_fallback_empty(self):
        from dpe.vital_signs.volatility import calculate_volatility_vital_sign

        result = calculate_volatility_vital_sign(klines_1m=[])
        assert result.score == 50

    def test_fallback_insufficient_data(self):
        from dpe.vital_signs.volatility import calculate_volatility_vital_sign

        result = calculate_volatility_vital_sign(klines_1m=[[0, "100", "101", "99", "100", "10", "1000", "0", 10, 1]] * 5)
        # Only 5 klines, less than 20
        assert result.score == 50

    def test_healthy_stable_list_format(self):
        from dpe.vital_signs.volatility import calculate_volatility_vital_sign

        # 20 klines with constant close price -> zero realized vol
        klines = []
        for i in range(20):
            k = [i * 60000, "100", "101", "99", "100.0", "10", "1000", "0", 10, 1]
            klines.append(k)
        result = calculate_volatility_vital_sign(klines_1m=klines)
        assert 0 <= result.score <= 100
        assert result.name == VitalSignName.VOLATILITY
        assert result.score <= 60

    def test_dict_format(self):
        from dpe.vital_signs.volatility import calculate_volatility_vital_sign

        klines = [{"close": 100.0 + i * 0.01} for i in range(20)]
        result = calculate_volatility_vital_sign(klines_1m=klines)
        assert 0 <= result.score <= 100

    def test_high_volatility(self):
        from dpe.vital_signs.volatility import calculate_volatility_vital_sign

        # Large swings: alternating 100 and 150
        klines = []
        for i in range(20):
            close = 100.0 if i % 2 == 0 else 150.0
            klines.append([i * 60000, "100", "150", "100", str(close), "10", "1000", "0", 10, 1])
        result = calculate_volatility_vital_sign(klines_1m=klines)
        assert result.score > 40


class TestStress:
    def test_fallback_no_data(self, tmp_path):
        from dpe.vital_signs.stress import calculate_stress_vital_sign

        acc = DataAccumulator(db_path=str(tmp_path / "test.db"))
        result = calculate_stress_vital_sign(accumulator=acc, recent_liquidations=[], recent_open_interest=None)
        assert result.name == VitalSignName.STRESS
        assert 0 <= result.score <= 100
        assert result.label in ("Healthy", "Tension", "Stress", "Acute Shock")

    def test_with_liquidations(self, tmp_path):
        from dpe.vital_signs.stress import calculate_stress_vital_sign

        acc = DataAccumulator(db_path=str(tmp_path / "test.db"))
        now = time.time() * 1000
        liqs = [{"timestamp": now - 1000 * i, "price": 100, "quantity": 1} for i in range(5)]
        result = calculate_stress_vital_sign(accumulator=acc, recent_liquidations=liqs)
        assert result.score >= 0
        assert result.components["liquidation_velocity"] >= 0

    def test_high_liquidation_velocity(self, tmp_path):
        from dpe.vital_signs.stress import calculate_stress_vital_sign

        acc = DataAccumulator(db_path=str(tmp_path / "test.db"))
        result = calculate_stress_vital_sign(
            accumulator=acc, liquidation_velocity=50, recent_open_interest=None
        )
        assert result.score > 10

    def test_oi_change(self, tmp_path):
        from dpe.vital_signs.stress import calculate_stress_vital_sign

        acc = DataAccumulator(db_path=str(tmp_path / "test.db"))
        result = calculate_stress_vital_sign(
            accumulator=acc,
            recent_liquidations=[],
            recent_open_interest={"total_oi": 1100000, "previous_oi": 1000000},
        )
        assert "oi_change_pct" in result.components
        assert result.components["oi_change_pct"] == 10.0


class TestFear:
    def test_with_value_extreme_fear(self):
        from dpe.vital_signs.fear import calculate_fear_vital_sign

        result = calculate_fear_vital_sign(fear_greed_index={"value": 10, "classification": "Extreme Fear"})
        assert result.name == VitalSignName.FEAR
        # Fear is stress oriented: Fear & Greed 10 (Extreme Fear) => score 90
        assert result.score == 90
        assert result.label == "Extreme Fear"

    def test_neutral(self):
        from dpe.vital_signs.fear import calculate_fear_vital_sign

        result = calculate_fear_vital_sign(fear_greed_index={"value": 50, "classification": "Neutral"})
        assert result.score == 50
        assert isinstance(result.label, str)
        assert result.name == VitalSignName.FEAR

    def test_extreme_greed(self):
        from dpe.vital_signs.fear import calculate_fear_vital_sign

        result = calculate_fear_vital_sign(fear_greed_index={"value": 90, "classification": "Extreme Greed"})
        # Fear & Greed 90 (Extreme Greed) => low stress score
        assert result.score == 10
        assert result.label in ("Greed", "Extreme Greed")

    def test_fallback_none(self):
        from dpe.vital_signs.fear import calculate_fear_vital_sign

        result = calculate_fear_vital_sign(fear_greed_index=None)
        assert result.score == 50
        assert isinstance(result.label, str)

    def test_fallback_no_value_key(self):
        from dpe.vital_signs.fear import calculate_fear_vital_sign

        result = calculate_fear_vital_sign(fear_greed_index={"foo": "bar"})
        assert result.score == 50

    def test_with_accumulator(self, tmp_path):
        from dpe.vital_signs.fear import calculate_fear_vital_sign

        acc = DataAccumulator(db_path=str(tmp_path / "test.db"))
        result = calculate_fear_vital_sign(
            fear_greed_index={"value": 30, "classification": "Fear"}, accumulator=acc
        )
        assert result.score == 70
        assert result.label == "Fear"


class TestActivity:
    def test_fallback_none(self):
        from dpe.vital_signs.activity import calculate_activity_vital_sign

        result = calculate_activity_vital_sign(recent_trades=None, recent_klines=None)
        assert result.name == VitalSignName.ACTIVITY
        assert 0 <= result.score <= 100

    def test_with_trades(self):
        from dpe.vital_signs.activity import calculate_activity_vital_sign

        trades = [{"price": 100, "quantity": 1}] * 80
        result = calculate_activity_vital_sign(recent_trades=trades, recent_klines=None)
        assert result.score >= 0
        assert result.components["trade_count"] == 80

    def test_with_klines_dict(self):
        from dpe.vital_signs.activity import calculate_activity_vital_sign

        klines = [{"quote_volume": 5_000_000}]
        result = calculate_activity_vital_sign(recent_trades=[], recent_klines=klines)
        assert result.score >= 0

    def test_with_klines_list_format(self):
        from dpe.vital_signs.activity import calculate_activity_vital_sign

        # list format: index 6 is quote_volume
        kline = [0, "100", "101", "99", "100", "10", "5000000", "0", 10, 1]
        result = calculate_activity_vital_sign(recent_trades=[], recent_klines=[kline])
        assert result.score >= 0

    def test_whale_bonus(self):
        from dpe.vital_signs.activity import calculate_activity_vital_sign

        result = calculate_activity_vital_sign(
            recent_trades=[{"price": 100, "quantity": 1}] * 10,
            recent_klines=[{"quote_volume": 1000000}],
            whale_activity={"btcusdt": 10, "ethusdt": 5},
        )
        # whale moves total 15 => bonus min(20, 15/10*2)=3
        assert result.components["whale_moves_count"] == 15

    def test_with_accumulator(self, tmp_path):
        from dpe.vital_signs.activity import calculate_activity_vital_sign

        acc = DataAccumulator(db_path=str(tmp_path / "test.db"))
        result = calculate_activity_vital_sign(recent_trades=[], recent_klines=[], accumulator=acc)
        assert 0 <= result.score <= 100
