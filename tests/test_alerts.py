"""Tests for AlertManager."""

import pytest

from dpe.alerts.manager import AlertManager
from dpe.models import (
    AlertRule,
    AlertSeverity,
    OrganismState,
    VitalSign,
    VitalSignName,
    VitalSignsSnapshot,
)


def _make_vital(name: VitalSignName, score: float) -> VitalSign:
    return VitalSign(
        name=name, score=score, label="Test", components={}, metadata={}, calculated_at=1000.0
    )


def _make_snapshot(stress_score=50, others=50) -> VitalSignsSnapshot:
    return VitalSignsSnapshot(
        liquidity=_make_vital(VitalSignName.LIQUIDITY, others),
        volatility=_make_vital(VitalSignName.VOLATILITY, others),
        stress=_make_vital(VitalSignName.STRESS, stress_score),
        leverage=_make_vital(VitalSignName.LEVERAGE, others),
        fear=_make_vital(VitalSignName.FEAR, others),
        activity=_make_vital(VitalSignName.ACTIVITY, others),
        timestamp=1000.0,
    )


class TestAlertManagerCheck:
    def test_shock_triggers_alert(self):
        mgr = AlertManager()
        snap = _make_snapshot(stress_score=90, others=50)
        alerts = mgr.check(OrganismState.ACUTE_SHOCK, 90.0, snap)
        assert len(alerts) >= 1
        assert any(a.state == OrganismState.ACUTE_SHOCK for a in alerts)

    def test_stress_vital_threshold_triggers(self):
        mgr = AlertManager(
            rules=[
                AlertRule(
                    rule_id="rule_vital_stress_high",
                    name="Stress High",
                    state_triggers=[],
                    vital_sign_thresholds={"stress": 80},
                    min_interval_seconds=0,
                )
            ]
        )
        snap = _make_snapshot(stress_score=90)
        alerts = mgr.check(OrganismState.HEALTHY, 50.0, snap)
        assert len(alerts) == 1
        assert alerts[0].rule_id == "rule_vital_stress_high"

    def test_no_alert_for_healthy(self):
        mgr = AlertManager()
        # All vital signs are stress oriented: low score = healthy
        snap = VitalSignsSnapshot(
            liquidity=_make_vital(VitalSignName.LIQUIDITY, 20),
            volatility=_make_vital(VitalSignName.VOLATILITY, 10),
            stress=_make_vital(VitalSignName.STRESS, 10),
            leverage=_make_vital(VitalSignName.LEVERAGE, 10),
            fear=_make_vital(VitalSignName.FEAR, 10),
            activity=_make_vital(VitalSignName.ACTIVITY, 10),
            timestamp=1000.0,
        )
        alerts = mgr.check(OrganismState.HEALTHY, 10.0, snap)
        assert len(alerts) == 0

    def test_liquidity_dry_up_triggers(self):
        mgr = AlertManager(
            rules=[
                AlertRule(
                    rule_id="rule_vital_liquidity_critical",
                    name="Liquidity Dry-Up",
                    state_triggers=[],
                    vital_sign_thresholds={"liquidity": 80},
                    min_interval_seconds=0,
                )
            ]
        )
        snap = _make_snapshot(others=20)
        snap.liquidity = _make_vital(VitalSignName.LIQUIDITY, 95)
        alerts = mgr.check(OrganismState.HEALTHY, 30.0, snap)
        assert len(alerts) == 1
        assert alerts[0].rule_id == "rule_vital_liquidity_critical"

    def test_healthy_liquidity_does_not_trigger(self):
        mgr = AlertManager(
            rules=[
                AlertRule(
                    rule_id="rule_vital_liquidity_critical",
                    name="Liquidity Dry-Up",
                    state_triggers=[],
                    vital_sign_thresholds={"liquidity": 80},
                    min_interval_seconds=0,
                )
            ]
        )
        snap = _make_snapshot(others=20)
        snap.liquidity = _make_vital(VitalSignName.LIQUIDITY, 15)
        alerts = mgr.check(OrganismState.HEALTHY, 20.0, snap)
        assert alerts == []

    def test_cooldown_prevents_duplicate(self):
        mgr = AlertManager(
            rules=[
                AlertRule(
                    rule_id="test_cooldown",
                    name="Test",
                    state_triggers=[OrganismState.ACUTE_SHOCK],
                    min_interval_seconds=300,
                )
            ]
        )
        snap = _make_snapshot(stress_score=90)
        first = mgr.check(OrganismState.ACUTE_SHOCK, 90.0, snap)
        assert len(first) == 1
        second = mgr.check(OrganismState.ACUTE_SHOCK, 90.0, snap)
        assert len(second) == 0, "cooldown should suppress second alert"

    def test_cooldown_expires(self, monkeypatch):
        import time

        mgr = AlertManager(
            rules=[
                AlertRule(
                    rule_id="cd_expire",
                    name="Test",
                    state_triggers=[OrganismState.ACUTE_SHOCK],
                    min_interval_seconds=1,
                )
            ]
        )
        snap = _make_snapshot(stress_score=90)
        first = mgr.check(OrganismState.ACUTE_SHOCK, 90.0, snap)
        assert len(first) == 1
        # Simulate time passing beyond interval
        orig = time.time
        monkeypatch.setattr(time, "time", lambda: orig() + 10)
        second = mgr.check(OrganismState.ACUTE_SHOCK, 90.0, snap)
        assert len(second) == 1

    def test_disabled_rule_no_alert(self):
        mgr = AlertManager(
            rules=[
                AlertRule(
                    rule_id="disabled",
                    name="Disabled",
                    enabled=False,
                    state_triggers=[OrganismState.ACUTE_SHOCK],
                    min_interval_seconds=0,
                )
            ]
        )
        snap = _make_snapshot(90)
        assert mgr.check(OrganismState.ACUTE_SHOCK, 90.0, snap) == []

    def test_severity_critical_for_shock(self):
        mgr = AlertManager()
        snap = _make_snapshot(90)
        alerts = mgr.check(OrganismState.ACUTE_SHOCK, 90.0, snap)
        assert any(a.severity == AlertSeverity.CRITICAL for a in alerts)

    def test_history_stored(self):
        mgr = AlertManager(
            rules=[
                AlertRule(
                    rule_id="hist_test",
                    name="Hist",
                    state_triggers=[OrganismState.STRESS],
                    min_interval_seconds=0,
                )
            ]
        )
        snap = _make_snapshot(50)
        mgr.check(OrganismState.STRESS, 65.0, snap)
        assert len(mgr.history) == 1
        assert mgr.get_history(limit=10)[0].state == OrganismState.STRESS

    def test_get_history_filters(self):
        mgr = AlertManager(
            rules=[
                AlertRule(
                    rule_id="r1",
                    name="R1",
                    state_triggers=[OrganismState.STRESS],
                    min_interval_seconds=0,
                ),
                AlertRule(
                    rule_id="r2",
                    name="R2",
                    state_triggers=[OrganismState.ACUTE_SHOCK],
                    min_interval_seconds=0,
                ),
            ]
        )
        snap = _make_snapshot(50)
        mgr.check(OrganismState.STRESS, 65.0, snap)
        mgr.check(OrganismState.ACUTE_SHOCK, 90.0, snap)
        critical = mgr.get_history(severity=AlertSeverity.CRITICAL)
        assert all(a.severity == AlertSeverity.CRITICAL for a in critical)


class TestDispatch:
    @pytest.mark.asyncio
    async def test_dispatch_no_webhook_does_not_raise(self):
        mgr = AlertManager(rules=[])
        from dpe.models import AlertEvent

        alert = AlertEvent(
            alert_id="test-id",
            rule_id="test",
            severity=AlertSeverity.INFO,
            title="Test",
            message="msg",
            state=OrganismState.HEALTHY,
            composite_score=10.0,
            vital_signs={},
            dispatched_at=1000.0,
            webhook_url="",
            delivered=False,
        )
        result = await mgr.dispatch(alert)
        assert result.delivered is False
        assert result.delivery_error == "no webhook configured"

    @pytest.mark.asyncio
    async def test_dispatch_with_mock_success(self, monkeypatch):
        mgr = AlertManager(
            rules=[
                AlertRule(
                    rule_id="test",
                    name="Test",
                    enabled=True,
                    state_triggers=[],
                    vital_sign_thresholds={},
                    webhook_url="http://example.com/hook",
                    min_interval_seconds=0,
                )
            ]
        )

        class FakeResp:
            status_code = 200

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return None

            async def post(self, url, json=None, timeout=None):
                return FakeResp()

        monkeypatch.setattr("httpx.AsyncClient", lambda timeout=5: FakeClient())

        from dpe.models import AlertEvent

        alert = AlertEvent(
            alert_id="test2",
            rule_id="test",
            severity=AlertSeverity.INFO,
            title="Test",
            message="msg",
            state=OrganismState.HEALTHY,
            composite_score=10.0,
            vital_signs={},
            dispatched_at=1000.0,
            webhook_url="http://example.com/hook",
        )
        result = await mgr.dispatch(alert)
        assert result.delivered is True
        assert result.delivery_error is None

    @pytest.mark.asyncio
    async def test_dispatch_with_mock_failure(self, monkeypatch):
        mgr = AlertManager(
            rules=[
                AlertRule(
                    rule_id="fail",
                    name="Fail",
                    enabled=True,
                    state_triggers=[],
                    webhook_url="http://example.com/fail",
                    min_interval_seconds=0,
                )
            ]
        )

        class FailResp:
            status_code = 500

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return None

            async def post(self, url, json=None, timeout=None):
                return FailResp()

        monkeypatch.setattr("httpx.AsyncClient", lambda timeout=5: FakeClient())

        from dpe.models import AlertEvent

        alert = AlertEvent(
            alert_id="fail-id",
            rule_id="fail",
            severity=AlertSeverity.INFO,
            title="Test",
            message="msg",
            state=OrganismState.HEALTHY,
            composite_score=10.0,
            vital_signs={},
            dispatched_at=1000.0,
            webhook_url="http://example.com/fail",
        )
        result = await mgr.dispatch(alert)
        assert result.delivered is False
        assert result.delivery_error is not None

    def test_clear_history(self):
        mgr = AlertManager(
            rules=[
                AlertRule(
                    rule_id="c",
                    name="C",
                    state_triggers=[OrganismState.STRESS],
                    min_interval_seconds=0,
                )
            ]
        )
        snap = _make_snapshot(50)
        mgr.check(OrganismState.STRESS, 65.0, snap)
        assert len(mgr.history) == 1
        mgr.clear_history()
        assert len(mgr.history) == 0
        assert len(mgr._last_sent) == 0
