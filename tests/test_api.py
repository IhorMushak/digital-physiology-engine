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
    # BIP-173 valid P2WPKH vector: the crypto validator now verifies real
    # checksums, so the fixture must be a checksum-valid address.
    bip173_p2wpkh = "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"
    monkeypatch.setattr(api_main.settings, "crypto_address", bip173_p2wpkh)

    data = client.get("/support").json()
    assert data["sponsor_url"] == "https://ko-fi.com/example"
    assert data["sponsor_label"] == "Підтримати"
    assert data["crypto_address"] == "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"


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


def test_support_accepts_https_sponsor_url(client, monkeypatch):
    monkeypatch.setattr(api_main.settings, "sponsor_url", "https://ko-fi.com/digital_psy_engine")
    data = client.get("/support").json()
    assert data["sponsor_url"] == "https://ko-fi.com/digital_psy_engine"


def test_support_rejects_http_non_localhost_sponsor_url(client, monkeypatch):
    """Plain http is a MITM risk unless it is local dev."""
    monkeypatch.setattr(api_main.settings, "sponsor_url", "http://example.com/donate")
    data = client.get("/support").json()
    assert data["sponsor_url"] == ""


def test_support_allows_http_localhost_sponsor_url(client, monkeypatch):
    """Dev convenience: plain http stays allowed for localhost/127.0.0.1."""
    monkeypatch.setattr(api_main.settings, "sponsor_url", "http://localhost:8014/donate")
    data = client.get("/support").json()
    assert data["sponsor_url"] == "http://localhost:8014/donate"


def test_support_rejects_sponsor_url_with_userinfo(client, monkeypatch):
    """user:pass@host URLs would leak credentials into the UI."""
    monkeypatch.setattr(api_main.settings, "sponsor_url", "https://user:pass@example.com/donate")
    data = client.get("/support").json()
    assert data["sponsor_url"] == ""


def test_support_rejects_sponsor_url_with_fragment(client, monkeypatch):
    """A fragment is never needed for payment links - reject, don't rewrite."""
    monkeypatch.setattr(api_main.settings, "sponsor_url", "https://example.com/donate#utm")
    data = client.get("/support").json()
    assert data["sponsor_url"] == ""


def test_support_rejects_oversized_sponsor_url(client, monkeypatch):
    monkeypatch.setattr(api_main.settings, "sponsor_url", "https://example.com/" + "a" * 3000)
    data = client.get("/support").json()
    assert data["sponsor_url"] == ""


def test_support_rejects_oversized_sponsor_label(client, monkeypatch):
    monkeypatch.setattr(api_main.settings, "sponsor_label", "x" * 81)
    data = client.get("/support").json()
    assert data["sponsor_label"] == ""


def test_support_accepts_80_char_sponsor_label(client, monkeypatch):
    label = "x" * 80
    monkeypatch.setattr(api_main.settings, "sponsor_label", label)
    data = client.get("/support").json()
    assert data["sponsor_label"] == label


def test_support_accepts_legacy_p2pkh_address(client, monkeypatch):
    """The real project donation address: Base58Check P2PKH, version 0x00."""
    addr = "16PtcbaLTokaqVjKC1yFrkQfMSS3tcKThY"
    monkeypatch.setattr(api_main.settings, "crypto_address", addr)
    data = client.get("/support").json()
    assert data["crypto_address"] == addr


def test_support_accepts_bech32_p2wpkh_address(client, monkeypatch):
    """BIP-173 valid mainnet P2WPKH vector."""
    addr = "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"
    monkeypatch.setattr(api_main.settings, "crypto_address", addr)
    data = client.get("/support").json()
    assert data["crypto_address"] == addr


def test_support_rejects_broken_checksum_address(client, monkeypatch):
    """Same length as the real address, last char changed -> checksum fails."""
    monkeypatch.setattr(api_main.settings, "crypto_address", "16PtcbaLTokaqVjKC1yFrkQfMSS3tcKThZ")
    data = client.get("/support").json()
    assert data["crypto_address"] == ""


def test_support_rejects_address_with_inner_space(client, monkeypatch):
    monkeypatch.setattr(api_main.settings, "crypto_address", "16PtcbaL TokaqVjKC1yFrkQfMSS3tcKThY")
    data = client.get("/support").json()
    assert data["crypto_address"] == ""


def test_support_rejects_testnet_bech32_address(client, monkeypatch):
    """Valid BIP-173 testnet vector (hrp 'tb') must not pass as mainnet."""
    monkeypatch.setattr(
        api_main.settings,
        "crypto_address",
        "tb1qrp33g0q5c5txsp9arysrx4k6zdkfs4nce4xj0gdcccefvpysxf3q0sl5k7",
    )
    data = client.get("/support").json()
    assert data["crypto_address"] == ""


def test_support_rejects_testnet_legacy_address(client, monkeypatch):
    """Legacy testnet P2PKH (version 0x6f) fails the version check."""
    monkeypatch.setattr(api_main.settings, "crypto_address", "mipcBbFg9gMiCh81Kj8tqqdgoZub1ZJRfn")
    data = client.get("/support").json()
    assert data["crypto_address"] == ""


def test_support_rejects_plain_text_address(client, monkeypatch):
    monkeypatch.setattr(api_main.settings, "crypto_address", "hello world")
    data = client.get("/support").json()
    assert data["crypto_address"] == ""


def test_dashboard_has_support_placeholder(client):
    """The footer contains the opt-in container (hidden until configured)."""
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'id="support-links"' in resp.text
    assert "/support" in resp.text


def test_support_page_served_with_markers(client):
    """The dedicated support page is served via the /static mount."""
    resp = client.get("/static/support.html")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    # Loads channel data from the JSON API...
    assert "fetch('/support')" in resp.text
    # ...labels BTC strictly (never the old BTC/USDT wording)...
    assert "BTC:" in resp.text
    assert "BTC/USDT" not in resp.text
    # ...and carries the transparency budget block.
    assert "На що йдуть донати" in resp.text
    assert "~$60–85" in resp.text


def test_dashboard_links_to_support_page_not_raw_api(client):
    """The sidebar points at the support page, not the raw JSON endpoint.

    fetch('/support') in the footer JS stays, so the assertion targets
    href attributes only.
    """
    resp = client.get("/")
    assert resp.status_code == 200
    assert 'href="/static/support.html"' in resp.text
    assert 'href="/support"' not in resp.text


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
