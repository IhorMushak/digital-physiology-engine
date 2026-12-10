"""Tests for FastAPI endpoints."""

import pytest
from fastapi.testclient import TestClient

import dpe.api.main as api_main
from dpe.alerts.manager import manager as alert_manager
from dpe.api.main import app, get_accumulator
from dpe.ingestion.accumulator import DataAccumulator
from dpe.state_machine.classifier import StateClassifier


@pytest.fixture
def tmp_db(tmp_path):
    db_path = str(tmp_path / "api_test.db")
    acc = DataAccumulator(db_path=db_path)
    app.dependency_overrides[get_accumulator] = lambda: acc
    yield acc
    app.dependency_overrides.clear()
    acc.close()


@pytest.fixture(autouse=True)
def isolate_state():
    # Clear alert history and reset classifier before each test
    alert_manager.clear_history()
    api_main.state_classifier = StateClassifier()
    api_main.last_vital_signs = None
    yield
    alert_manager.clear_history()
    api_main.state_classifier = StateClassifier()
    api_main.last_vital_signs = None


@pytest.fixture
def client(tmp_db):
    with TestClient(app) as c:
        yield c


def test_health(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert "ws_connected" in data
    assert data["symbols_monitored"] == 10
    assert isinstance(data["symbols_monitored"], int)


def test_symbols(client):
    resp = client.get("/symbols")
    assert resp.status_code == 200
    data = resp.json()
    assert "symbols" in data
    assert "count" in data
    assert data["count"] == 10
    assert len(data["symbols"]) == 10
    assert "btcusdt" in data["symbols"]


def test_vital_signs_has_six_keys(client):
    resp = client.get("/vital_signs")
    assert resp.status_code == 200
    data = resp.json()
    for key in ["liquidity", "volatility", "stress", "leverage", "fear", "activity"]:
        assert key in data, f"missing {key}"
        assert "score" in data[key]
        assert 0 <= data[key]["score"] <= 100
        assert "label" in data[key]
        assert "name" in data[key]
    assert "timestamp" in data


def test_state(client):
    resp = client.get("/state")
    assert resp.status_code == 200
    data = resp.json()
    assert "state" in data
    assert data["state"] in ["HEALTHY", "TENSION", "STRESS", "ACUTE_SHOCK"]
    assert "composite_score" in data
    assert 0 <= data["composite_score"] <= 100
    assert "time_in_state" in data


def test_state_after_vital_signs(client):
    client.get("/vital_signs")
    resp = client.get("/state")
    assert resp.status_code == 200


def test_alerts_empty(client):
    resp = client.get("/alerts")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)


def test_alerts_with_limit(client):
    resp = client.get("/alerts?limit=10")
    assert resp.status_code == 200


def test_post_alerts_test(client):
    resp = client.post("/alerts/test")
    assert resp.status_code == 200
    data = resp.json()
    assert "alert_id" in data
    assert "rule_id" in data
    assert data["rule_id"] == "test"
    assert "severity" in data
    assert "title" in data

    # Verify it appears in history
    resp2 = client.get("/alerts")
    assert resp2.status_code == 200
    alerts = resp2.json()
    assert len(alerts) >= 1
    assert any(a["alert_id"] == data["alert_id"] for a in alerts)


def test_root_html(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "Digital Physiology Engine" in resp.text or "html" in resp.text.lower()


def test_support_is_empty_by_default(client, monkeypatch):
    """Support links are opt-in: a self-hosted instance exposes nothing."""
    monkeypatch.setattr(api_main.settings, "sponsor_url", "")
    monkeypatch.setattr(api_main.settings, "sponsor_label", "")
    monkeypatch.setattr(api_main.settings, "crypto_address", "")

    resp = client.get("/support")
    assert resp.status_code == 200
    data = resp.json()
    assert data["sponsor_url"] == ""
    assert data["sponsor_label"] == ""
    assert data["crypto_address"] == ""


def test_support_returns_configured_links(client, monkeypatch):
    monkeypatch.setattr(api_main.settings, "sponsor_url", "https://ko-fi.com/example")
    monkeypatch.setattr(api_main.settings, "sponsor_label", "Підтримати")
    monkeypatch.setattr(api_main.settings, "crypto_address", "bc1qexampleaddress")

    data = client.get("/support").json()
    assert data["sponsor_url"] == "https://ko-fi.com/example"
    assert data["sponsor_label"] == "Підтримати"
    assert data["crypto_address"] == "bc1qexampleaddress"


def test_support_rejects_non_http_sponsor_url(client, monkeypatch):
    """A misconfigured value must not become a script/redirect vector."""
    monkeypatch.setattr(api_main.settings, "sponsor_url", "javascript:alert(1)")
    monkeypatch.setattr(api_main.settings, "crypto_address", "")

    data = client.get("/support").json()
    assert data["sponsor_url"] == ""


def test_support_rejects_malformed_crypto_address(client, monkeypatch):
    monkeypatch.setattr(api_main.settings, "sponsor_url", "")
    monkeypatch.setattr(api_main.settings, "crypto_address", "<script>alert(1)</script>")

    data = client.get("/support").json()
    assert data["crypto_address"] == ""


def test_dashboard_has_support_placeholder(client):
    """The footer contains the opt-in container (hidden until configured)."""
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'id="support-links"' in resp.text
    assert "/support" in resp.text


def test_post_alerts_test_requires_api_key_when_configured(client, monkeypatch):
    monkeypatch.setattr(api_main.settings, "api_key", "s3cret")
    resp = client.post("/alerts/test")
    assert resp.status_code == 401
    resp = client.post("/alerts/test", headers={"X-API-Key": "wrong"})
    assert resp.status_code == 401
    resp = client.post("/alerts/test", headers={"X-API-Key": "s3cret"})
    assert resp.status_code == 200


def test_post_alerts_test_disabled_in_production_without_key(client, monkeypatch):
    monkeypatch.setattr(api_main.settings, "api_key", "")
    monkeypatch.setattr(api_main.settings, "env", "production")
    resp = client.post("/alerts/test")
    assert resp.status_code == 503


def test_alerts_filter_severity(client):
    client.post("/alerts/test")
    resp = client.get("/alerts?severity=INFO")
    assert resp.status_code == 200
    data = resp.json()
    for a in data:
        assert a["severity"] == "INFO"


def test_404_not_found(client):
    resp = client.get("/nonexistent")
    assert resp.status_code == 404


def test_get_accumulator_is_a_singleton(tmp_path, monkeypatch):
    """The dependency must reuse one accumulator instead of opening a new
    SQLite connection on every request."""
    monkeypatch.setattr(api_main.settings, "db_path", str(tmp_path / "singleton.db"))
    api_main._accumulator = None
    try:
        first = api_main.get_accumulator()
        second = api_main.get_accumulator()
        assert first is second
    finally:
        api_main._close_accumulator()
    assert api_main._accumulator is None


async def test_live_snapshot_is_cached(monkeypatch):
    """The dashboard polls /vital_signs every few seconds - the live Binance
    snapshot must not be fetched again within the cache TTL."""
    calls: list[str] = []

    async def fake_fetch(symbol: str = "BTCUSDT") -> dict:
        calls.append(symbol)
        return {"klines": [], "ticker": {"quoteVolume": 1.0, "count": 1}}

    monkeypatch.setattr(api_main, "_fetch_live_snapshot", fake_fetch)
    monkeypatch.setattr(api_main, "_LIVE_SNAPSHOT_TTL_SECONDS", 60.0)
    api_main._live_snapshot_cache = {}
    api_main._live_snapshot_cache_at = 0.0

    first = await api_main._fetch_live_snapshot_cached()
    second = await api_main._fetch_live_snapshot_cached()

    assert first is second
    assert len(calls) == 1


async def test_live_snapshot_cache_expires(monkeypatch):
    calls: list[str] = []

    async def fake_fetch(symbol: str = "BTCUSDT") -> dict:
        calls.append(symbol)
        return {"klines": [], "ticker": {"quoteVolume": 1.0, "count": 1}}

    monkeypatch.setattr(api_main, "_fetch_live_snapshot", fake_fetch)
    monkeypatch.setattr(api_main, "_LIVE_SNAPSHOT_TTL_SECONDS", 0.0)
    api_main._live_snapshot_cache = {}
    api_main._live_snapshot_cache_at = 0.0

    await api_main._fetch_live_snapshot_cached()
    await api_main._fetch_live_snapshot_cached()

    assert len(calls) == 2


def test_pipeline_accumulator_is_lazy():
    """Importing the ingestion module must not open a database connection."""
    from dpe.ingestion.pipeline import pipeline

    assert pipeline._accumulator is None
    acc = pipeline.accumulator
    try:
        assert pipeline.accumulator is acc
    finally:
        pipeline._accumulator = None
        acc.close()
