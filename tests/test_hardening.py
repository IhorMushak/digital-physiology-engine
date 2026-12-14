"""Tests for the H0 hardening slice.

Covers: /tickers outbound-cycle cache, sanitised alert delivery errors and
logs, security headers middleware (incl. HSTS scheme gating), neutral Server
header and production docs disabling.
"""

import os
import subprocess
import sys

import httpx
import pytest
from fastapi.testclient import TestClient

import dpe.api.main as api_main
from dpe.alerts.manager import manager as alert_manager
from dpe.api.main import app
from dpe.models import AlertEvent, AlertRule, AlertSeverity, OrganismState

# Public IP literal (no DNS needed for the SSRF resolved-check) carrying a
# token-shaped path, so a leak of path/token into errors/logs is detectable.
_WEBHOOK_URL = "http://93.184.216.34/api/webhooks/123/SECRET-TOKEN-ABC"
# Distinct from the generic URL: dispatch skips the discord branch when both
# point at the same address.
_DISCORD_WEBHOOK_URL = "http://93.184.216.35/api/webhooks/999/DISCORD-TOKEN-XYZ"


@pytest.fixture(autouse=True)
def _isolate_shared_state():
    """Keep module-global caches/alert history isolated between tests."""
    alert_manager.clear_history()
    api_main._tickers_cache = {}
    api_main._tickers_cache_at = 0.0
    yield
    alert_manager.clear_history()
    api_main._tickers_cache = {}
    api_main._tickers_cache_at = 0.0


def _reset_tickers_cache() -> None:
    api_main._tickers_cache = {}
    api_main._tickers_cache_at = 0.0


# ── /tickers cache ───────────────────────────────────────────────────────────


def test_tickers_two_fast_calls_make_one_outbound_cycle(monkeypatch):
    """Two quick GET /tickers within the TTL trigger a single fetch cycle."""
    calls: list[int] = []

    async def fake_fetch() -> dict:
        calls.append(1)
        return {
            "BTCUSDT": {
                "symbol": "BTCUSDT",
                "price": 100.0,
                "priceChangePercent": 1.0,
                "volume": 1.0,
                "quoteVolume": 1.0,
                "fundingRate": 0.01,
            }
        }

    monkeypatch.setattr(api_main, "_fetch_tickers", fake_fetch)
    monkeypatch.setattr(api_main, "_TICKERS_TTL_SECONDS", 60.0)
    _reset_tickers_cache()

    # No context manager on purpose: entering it starts the background
    # ingestion lifespan task, which must not interfere with call counting.
    client = TestClient(app)
    first = client.get("/tickers")
    second = client.get("/tickers")

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json() == first.json()
    assert len(calls) == 1, "second call within TTL must be served from cache"


def test_tickers_refetched_after_cache_reset(monkeypatch):
    """Clearing the cache state forces a fresh outbound cycle."""
    calls: list[int] = []

    async def fake_fetch() -> dict:
        calls.append(1)
        return {}

    monkeypatch.setattr(api_main, "_fetch_tickers", fake_fetch)
    monkeypatch.setattr(api_main, "_TICKERS_TTL_SECONDS", 60.0)
    _reset_tickers_cache()

    client = TestClient(app)
    client.get("/tickers")
    _reset_tickers_cache()
    client.get("/tickers")

    assert len(calls) == 2


def test_tickers_error_payload_is_cached(monkeypatch):
    """A fully failed Binance cycle (per-symbol errors) is cached for the TTL.

    Otherwise an outage would turn every incoming request into six outbound
    HTTPS calls (the snapshot-cache defect must not be repeated here).
    """
    http_calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        http_calls.append(1)
        return httpx.Response(500, json={"code": -1, "msg": "maintenance"})

    transport = httpx.MockTransport(handler)

    class MockAsyncClient(httpx.AsyncClient):
        def __init__(self, **kwargs: object) -> None:
            super().__init__(transport=transport)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "AsyncClient", MockAsyncClient)
    monkeypatch.setattr(api_main, "_TICKERS_TTL_SECONDS", 60.0)
    _reset_tickers_cache()

    client = TestClient(app)
    first = client.get("/tickers")
    second = client.get("/tickers")

    assert first.status_code == 200
    payload = first.json()
    assert set(payload.keys()) == {"BTCUSDT", "ETHUSDT", "SOLUSDT"}
    for entry in payload.values():
        assert entry["price"] is None
        assert "error" in entry
    assert second.json() == payload
    # One cycle = 3 ticker requests; the second endpoint call must add none.
    assert len(http_calls) == 3


# ── Alert delivery_error / log sanitisation ─────────────────────────────────


def _install_transport(monkeypatch, handler) -> None:
    """Route every httpx.AsyncClient created by the manager through `handler`."""
    transport = httpx.MockTransport(handler)

    class MockAsyncClient(httpx.AsyncClient):
        def __init__(self, **kwargs: object) -> None:
            super().__init__(transport=transport)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "AsyncClient", MockAsyncClient)


def _make_alert() -> AlertEvent:
    return AlertEvent(
        alert_id="hardening-test",
        rule_id="hardening",
        severity=AlertSeverity.CRITICAL,
        title="Test",
        message="msg",
        state=OrganismState.ACUTE_SHOCK,
        composite_score=90.0,
        vital_signs={},
        dispatched_at=1000.0,
        webhook_url=_WEBHOOK_URL,
    )


async def test_delivery_error_http_500_has_no_url_or_token(monkeypatch):
    """HTTP >= 400: delivery_error carries only the status code."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"msg": "boom"})

    _install_transport(monkeypatch, handler)
    result = await alert_manager.dispatch(_make_alert())

    assert result.delivered is False
    assert result.delivery_error == "webhook returned HTTP 500"
    assert _WEBHOOK_URL not in (result.delivery_error or "")
    assert "/api/webhooks" not in (result.delivery_error or "")
    assert "SECRET-TOKEN-ABC" not in (result.delivery_error or "")


async def test_discord_delivery_error_http_500_has_no_url_or_token(monkeypatch):
    """Same guarantee for the discord branch (its URL is a bearer token)."""
    original_rules = alert_manager.rules
    alert_manager.rules = [
        AlertRule(
            rule_id="hardening",
            name="Hardening",
            state_triggers=[],
            discord_webhook=_DISCORD_WEBHOOK_URL,
            min_interval_seconds=0,
        )
    ]
    try:
        alert = _make_alert()

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, json={"msg": "boom"})

        _install_transport(monkeypatch, handler)
        result = await alert_manager.dispatch(alert)
    finally:
        alert_manager.rules = original_rules

    assert result.delivered is False
    assert result.delivery_error == "discord webhook returned HTTP 500"
    assert "SECRET-TOKEN-ABC" not in (result.delivery_error or "")
    assert "/api/webhooks" not in (result.delivery_error or "")


async def test_delivery_error_transport_exception_has_no_exception_text(monkeypatch):
    """Transport errors: only the exception class - str(e) may embed the URL."""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(
            "Connection refused for url 'http://93.184.216.34/api/webhooks/123/SECRET-TOKEN-ABC'"
        )

    _install_transport(monkeypatch, handler)
    result = await alert_manager.dispatch(_make_alert())

    assert result.delivered is False
    assert result.delivery_error == "webhook request failed (ConnectError)"
    assert "SECRET-TOKEN-ABC" not in (result.delivery_error or "")
    assert "93.184" not in (result.delivery_error or "")


async def test_blocked_unsafe_url_logs_no_url(caplog):
    """The SSRF-blocked branch logs host-level context, never path/port/token."""
    import logging

    alert = _make_alert()
    alert.webhook_url = "http://127.0.0.1:8080/api/webhooks/123/SECRET-TOKEN-ABC"

    with caplog.at_level(logging.WARNING, logger="dpe.alerts.manager"):
        result = await alert_manager.dispatch(alert)

    assert result.delivery_error == "blocked unsafe url"
    joined = caplog.text
    assert "/api/webhooks" not in joined
    assert ":8080" not in joined
    assert "SECRET-TOKEN-ABC" not in joined
    # Context is still debuggable via alert id and the bare host.
    assert "hardening-test" in joined
    assert "http://127.0.0.1" in joined


async def test_failed_delivery_logs_no_url_or_token(monkeypatch, caplog):
    """HTTP failure logs: host only, no path, no token."""
    import logging

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"msg": "boom"})

    _install_transport(monkeypatch, handler)
    with caplog.at_level(logging.ERROR, logger="dpe.alerts.manager"):
        result = await alert_manager.dispatch(_make_alert())

    assert result.delivered is False
    joined = caplog.text
    assert "SECRET-TOKEN-ABC" not in joined
    assert "/api/webhooks" not in joined
    assert _WEBHOOK_URL not in joined
    # Host-level context survives (IP literal = host without a path).
    assert "93.184.216.34" in joined


async def test_get_alerts_delivery_error_has_no_url(monkeypatch):
    """GET /alerts must not expose URL/path/token through delivery_error."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"msg": "boom"})

    _install_transport(monkeypatch, handler)
    alert = _make_alert()
    alert_manager._history.append(alert)
    await alert_manager.dispatch(alert)

    client = TestClient(app)
    resp = client.get("/alerts")
    assert resp.status_code == 200
    events = [e for e in resp.json() if e["alert_id"] == "hardening-test"]
    assert events, "alert must be listed in GET /alerts"
    err = events[0]["delivery_error"]
    assert err == "webhook returned HTTP 500"
    assert "SECRET-TOKEN-ABC" not in err
    assert "/api/webhooks" not in err
    # F-03 redaction stays intact: webhook_url is not part of the public model.
    assert "webhook_url" not in events[0]


# ── Security headers ─────────────────────────────────────────────────────────


def test_security_headers_on_root_and_health():
    """Every HTTP response carries the hardening headers."""
    client = TestClient(app)
    for path in ("/", "/health"):
        resp = client.get(path)
        assert resp.status_code == 200
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.headers["x-frame-options"] == "DENY"
        assert resp.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert resp.headers["permissions-policy"] == "camera=(), microphone=(), geolocation=()"
        csp = resp.headers["content-security-policy-report-only"]
        assert csp == (
            "default-src 'self'; "
            "script-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; "
            "style-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; "
            "img-src 'self' data:; "
            "connect-src 'self' ws: wss:; "
            "font-src 'self' data:; "
            "frame-ancestors 'self'; "
            "base-uri 'self'; "
            "form-action 'self'"
        )
        assert resp.headers["server"] == "dpe"


def test_security_headers_on_404_and_static():
    """Headers are applied to framework-generated 404s and static files too."""
    client = TestClient(app)
    resp = client.get("/nonexistent-path-404")
    assert resp.status_code == 404
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    support = client.get("/static/support.html")
    assert support.status_code == 200
    assert support.headers["x-frame-options"] == "DENY"


def test_hsts_present_over_https_and_absent_over_http():
    """HSTS only for https requests (proxy-aware via scope scheme)."""
    https_client = TestClient(app, base_url="https://testserver")
    resp = https_client.get("/health")
    assert resp.headers["strict-transport-security"] == "max-age=31536000; includeSubDomains"

    http_client = TestClient(app, base_url="http://testserver")
    resp = http_client.get("/health")
    assert "strict-transport-security" not in resp.headers


# ── Docs gating ──────────────────────────────────────────────────────────────


def test_docs_kwargs_helper(monkeypatch):
    """Helper returns disabled docs in production, defaults otherwise."""
    monkeypatch.setattr(api_main.settings, "env", "production")
    assert api_main._docs_kwargs_for_env() == {
        "docs_url": None,
        "redoc_url": None,
        "openapi_url": None,
    }
    monkeypatch.setattr(api_main.settings, "env", "development")
    assert api_main._docs_kwargs_for_env() == {
        "docs_url": "/docs",
        "redoc_url": "/redoc",
        "openapi_url": "/openapi.json",
    }


def _app_docs_from_subprocess(env_value: str) -> str:
    """Import the app in a subprocess with APP_ENV set and report docs URLs.

    The app is built at import time from the settings singleton, so a
    subprocess is the reliable way to test the production behaviour.
    """
    code = "from dpe.api.main import app; print(app.docs_url, app.redoc_url, app.openapi_url)"
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env={**os.environ, "APP_ENV": env_value},
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_docs_disabled_in_production_subprocess():
    assert _app_docs_from_subprocess("production") == "None None None"


def test_docs_available_in_development_subprocess():
    assert _app_docs_from_subprocess("development") == "/docs /redoc /openapi.json"


def test_openapi_json_served_in_dev_by_default():
    """Local dev keeps /openapi.json (and thus /docs) by default."""
    client = TestClient(app)
    resp = client.get("/openapi.json")
    assert resp.status_code == 200
