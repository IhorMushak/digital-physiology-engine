"""Tests for configuration."""

import pytest
from pydantic import ValidationError

from dpe.config import (
    AlertsConfig,
    CompositeWeights,
    Settings,
    StateMachineConfig,
    VitalSignsConfig,
    VitalSignsThresholds,
)


class TestVitalSignsThresholds:
    def test_defaults(self):
        t = VitalSignsThresholds()
        assert t.critical == 80
        assert t.warning == 60
        assert t.healthy == 30

    def test_custom(self):
        t = VitalSignsThresholds(critical=20, warning=40, healthy=70)
        assert t.critical == 20


class TestCompositeWeights:
    def test_defaults_sum_to_one(self):
        w = CompositeWeights()
        total = w.liquidity + w.volatility + w.stress + w.leverage + w.fear + w.activity
        assert abs(total - 1.0) < 0.01

    def test_custom_valid(self):
        w = CompositeWeights(
            liquidity=0.2, volatility=0.15, stress=0.25, leverage=0.15, fear=0.15, activity=0.10
        )
        assert (
            abs(sum([w.liquidity, w.volatility, w.stress, w.leverage, w.fear, w.activity]) - 1.0)
            < 0.01
        )

    def test_invalid_sum_raises(self):
        with pytest.raises(ValidationError):
            CompositeWeights(
                liquidity=0.5, volatility=0.5, stress=0.5, leverage=0.0, fear=0.0, activity=0.0
            )

    def test_weights_sum_validation_message(self):
        with pytest.raises(ValidationError, match="must sum to 1.0"):
            CompositeWeights(
                liquidity=0.9, volatility=0.0, stress=0.0, leverage=0.0, fear=0.0, activity=0.0
            )


class TestVitalSignsConfig:
    def test_default_symbols(self):
        cfg = VitalSignsConfig()
        assert len(cfg.symbols) == 10
        assert "btcusdt" in cfg.symbols
        assert "ethusdt" in cfg.symbols

    def test_intervals(self):
        cfg = VitalSignsConfig()
        assert cfg.update_interval == 10.0
        assert cfg.state_check_interval == 30.0


class TestStateMachineConfig:
    def test_defaults(self):
        cfg = StateMachineConfig()
        assert cfg.healthy_to_tension == 40.0
        assert cfg.tension_to_stress == 60.0
        assert cfg.stress_to_shock == 80.0
        assert cfg.shock_to_stress == 60.0
        assert cfg.stress_to_tension == 40.0
        assert cfg.tension_to_healthy == 20.0

    def test_hysteresis_gap(self):
        cfg = StateMachineConfig()
        assert cfg.healthy_to_tension > cfg.tension_to_healthy
        assert cfg.stress_to_shock > cfg.shock_to_stress


class TestAlertsConfig:
    def test_defaults(self):
        cfg = AlertsConfig()
        assert cfg.min_interval_seconds == 300.0
        assert cfg.webhook_url == ""
        assert cfg.discord_webhook == ""


class TestSettings:
    def test_defaults(self):
        s = Settings(_env_file=None)
        assert s.app.name == "digital-physiology-engine"
        assert s.server.port == 8000
        assert len(s.vital_signs.symbols) == 10
        assert s.db_path == "data/dpe.db"

    def test_thresholds_defaults_populated(self):
        s = Settings(_env_file=None)
        assert "liquidity" in s.thresholds
        assert "volatility" in s.thresholds
        assert "stress" in s.thresholds
        # All vital signs are stress oriented: critical > warning > healthy
        assert s.thresholds["liquidity"].critical == 80
        assert s.thresholds["liquidity"].warning == 60
        assert s.thresholds["liquidity"].healthy == 30
        assert s.thresholds["volatility"].critical == 90

    def test_composite_weights_default_valid(self):
        s = Settings(_env_file=None)
        total = (
            s.composite_weights.liquidity
            + s.composite_weights.volatility
            + s.composite_weights.stress
            + s.composite_weights.leverage
            + s.composite_weights.fear
            + s.composite_weights.activity
        )
        assert abs(total - 1.0) < 0.01

    def test_env_override(self, monkeypatch):
        monkeypatch.setenv("DPE_DB_PATH", "/tmp/custom.db")
        s = Settings(_env_file=None)
        assert s.db_path == "/tmp/custom.db"

    def test_state_machine_thresholds(self):
        s = Settings(_env_file=None)
        assert s.state_machine.healthy_to_tension == 40.0
