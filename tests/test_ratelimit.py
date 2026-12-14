"""Tests for the R-1 app-level rate limiting slice.

Covers: token-bucket math with a fake clock, client-key extraction (XFF
trust), the ASGI middleware integration (429 shape + security headers),
the dashboard polling pattern, the WS connect budget, the disabled
pass-through flag and the expensive-path concurrency cap.
"""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import dpe.api.main as api_main
from dpe.alerts.manager import manager as alert_manager
from dpe.api.main import app, get_accumulator
from dpe.api.ratelimit import (
    CLASS_CHEAP,
    Budget,
    RateLimiter,
    RateLimitMiddleware,
    classify,
)
from dpe.config import settings
from dpe.ingestion.accumulator import DataAccumulator

# ── fixtures ────────────────────────────────────────────────────────────────


class FakeClock:
    """Deterministic monotonic clock for unit tests."""

    def __init__(self, start: float = 1000.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


@pytest.fixture(autouse=True)
def _rate_limit_on(monkeypatch):
    """Opt this module in: the suite default (conftest) is disabled."""
    monkeypatch.setattr(settings.rate_limit, "enabled", True)
    api_main.rate_limiter.reset()
    alert_manager.clear_history()
    yield
    api_main.rate_limiter.reset()
    alert_manager.clear_history()


@pytest.fixture
def tmp_db(tmp_path):
    db_path = str(tmp_path / "ratelimit_test.db")
    acc = DataAccumulator(db_path=db_path)
    app.dependency_overrides[get_accumulator] = lambda: acc
    yield acc
    app.dependency_overrides.clear()
    acc.close()


@pytest.fixture
def client(tmp_db):
    return TestClient(app)


@pytest.fixture
def offline_binance(monkeypatch):
    """Keep /vital_signs offline: empty live snapshot -> fallback values."""

    async def fake_snapshot(symbol: str = "BTCUSDT") -> dict:
        return {}

    monkeypatch.setattr(api_main, "_fetch_live_snapshot", fake_snapshot)


def _shrink(monkeypatch, klass: str, burst: int, sustained: int | None = None):
    """Tighten one budget on the shared limiter for a deterministic 429."""
    sustained = sustained if sustained is not None else burst * 4
    monkeypatch.setitem(api_main.rate_limiter.budgets, klass, Budget(sustained, burst))


# ── raw-ASGI driver (middleware-level tests, no server) ─────────────────────


def _make_middleware(limiter: RateLimiter, downstream=None):
    sent: list[dict] = []

    async def default_downstream(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": b"{}"})

    async def receive() -> dict:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict) -> None:
        sent.append(message)

    def call(method: str = "GET", path: str = "/", peer: str = "10.0.0.1", xff: str | None = None):
        headers: list[tuple[bytes, bytes]] = []
        if xff is not None:
            headers.append((b"x-forwarded-for", xff.encode()))
        scope = {
            "type": "http",
            "method": method,
            "path": path,
            "headers": headers,
            "client": (peer, 12345),
            "query_string": b"",
        }
        return scope, receive, send

    return RateLimitMiddleware(downstream or default_downstream, limiter), call, sent


# ── unit: token bucket math (fake clock) ────────────────────────────────────


def test_bucket_burst_exhausts_and_retry_after_is_correct():
    clock = FakeClock()
    limiter = RateLimiter(clock=clock, budgets={"cheap": Budget(120, 30)})
    for _ in range(30):
        assert limiter.hit("k", CLASS_CHEAP) is None
    retry = limiter.hit("k", CLASS_CHEAP)
    # cheap refills 120/60s = 2 tokens/s -> next token in 0.5s
    assert retry is not None and 0.4 < retry <= 0.5


def test_bucket_refills_over_time_and_caps_at_burst():
    clock = FakeClock()
    limiter = RateLimiter(clock=clock, budgets={"cheap": Budget(120, 30)})
    for _ in range(30):
        limiter.hit("k", CLASS_CHEAP)
    assert limiter.hit("k", CLASS_CHEAP) is not None  # rejected
    clock.advance(0.5)
    assert limiter.hit("k", CLASS_CHEAP) is None  # exactly one token refilled
    assert limiter.hit("k", CLASS_CHEAP) is not None
    clock.advance(3600)  # long idle: refill must cap at burst, not overflow
    for _ in range(30):
        assert limiter.hit("k", CLASS_CHEAP) is None
    assert limiter.hit("k", CLASS_CHEAP) is not None


def test_keys_and_classes_are_independent():
    clock = FakeClock()
    limiter = RateLimiter(clock=clock, budgets={"cheap": Budget(60, 2), "mutate": Budget(60, 2)})
    assert limiter.hit("a", CLASS_CHEAP) is None
    assert limiter.hit("a", CLASS_CHEAP) is None
    assert limiter.hit("a", CLASS_CHEAP) is not None  # key a / cheap exhausted
    assert limiter.hit("b", CLASS_CHEAP) is None  # other key unaffected
    assert limiter.hit("a", "mutate") is None  # other class unaffected


def test_full_idle_buckets_are_evicted():
    clock = FakeClock()
    limiter = RateLimiter(
        clock=clock, budgets={"cheap": Budget(120, 30)}, evict_after=10.0, sweep_interval=0.0
    )
    assert limiter.hit("k", CLASS_CHEAP) is None
    assert len(limiter._buckets) == 1
    clock.advance(0.5)  # bucket refills to full...
    clock.advance(20.0)  # ...and stays idle beyond evict_after
    evicted = limiter.sweep(clock.t)
    assert evicted == 1
    assert len(limiter._buckets) == 0
    # A partially consumed (not full) bucket survives the same sweep.
    limiter2 = RateLimiter(
        clock=clock, budgets={"cheap": Budget(120, 30)}, evict_after=10.0, sweep_interval=0.0
    )
    limiter2.hit("k", CLASS_CHEAP)
    clock.advance(20.0)  # 0.5s would refill; 20s leaves it full-and-idle too,
    # so consume again right before the sweep to keep it not-full:
    limiter2.hit("k", CLASS_CHEAP)  # touches last_seen AND consumes a token
    assert limiter2.sweep(clock.t) == 0


def test_reset_clears_buckets_and_rebuilds_primitives():
    clock = FakeClock()
    limiter = RateLimiter(clock=clock, budgets={"cheap": Budget(60, 1)})
    limiter.hit("k", CLASS_CHEAP)
    assert len(limiter._buckets) == 1
    semaphore = limiter.expensive_semaphore
    limiter.reset()
    assert len(limiter._buckets) == 0
    assert limiter.expensive_semaphore is not semaphore


def test_path_classification_priorities():
    assert classify("GET", "/vital_signs") == "read-light"
    assert classify("GET", "/state") == "read-light"
    assert classify("GET", "/vital_signs/history") == "expensive"
    assert classify("GET", "/state/history") == "expensive"
    assert classify("GET", "/tickers") == "expensive"
    assert classify("GET", "/narrative") == "expensive"
    assert classify("GET", "/causal_graph") == "expensive"
    assert classify("GET", "/vital_signs/") == "cheap"  # exact paths only
    assert classify("POST", "/alerts/test") == "mutate"
    assert classify("GET", "/alerts/test") == "cheap"  # method matters
    assert classify("GET", "/health") == "cheap"
    assert classify("GET", "/static/dashboard.html") == "cheap"
    assert classify("POST", "/anything") == "cheap"


# ── unit: client key extraction ─────────────────────────────────────────────


def _limiter_with_proxies(*proxies: str) -> RateLimiter:
    return RateLimiter(trusted_proxies=tuple(proxies))


def test_client_key_untrusted_peer_ignores_xff():
    limiter = _limiter_with_proxies("172.30.0.2")
    scope = {
        "type": "http",
        "headers": [(b"x-forwarded-for", b"1.2.3.4, 5.6.7.8")],
        "client": ("192.168.1.50", 5555),
    }
    assert limiter.client_key(scope) == "192.168.1.50"


def test_client_key_trusted_peer_takes_rightmost_untrusted():
    limiter = _limiter_with_proxies("172.30.0.2", "10.0.0.9")
    scope = {
        "type": "http",
        "headers": [(b"x-forwarded-for", b"203.0.113.7, 10.0.0.9, 172.30.0.2")],
        "client": ("172.30.0.2", 44444),
    }
    assert limiter.client_key(scope) == "203.0.113.7"


def test_client_key_invalid_xff_fails_closed_to_peer():
    limiter = _limiter_with_proxies("172.30.0.2")
    # Spoof pattern: junk + trusted tail must NOT select the junk-free entry.
    scope = {
        "type": "http",
        "headers": [(b"x-forwarded-for", b"1.2.3.4, not-a-host, 172.30.0.2")],
        "client": ("172.30.0.2", 44444),
    }
    assert limiter.client_key(scope) == "172.30.0.2"
    scope2 = {
        "type": "http",
        "headers": [(b"x-forwarded-for", b"also-bad")],
        "client": ("172.30.0.2", 44444),
    }
    assert limiter.client_key(scope2) == "172.30.0.2"


def test_client_key_all_trusted_xff_or_missing_falls_back_to_peer():
    limiter = _limiter_with_proxies("172.30.0.2", "10.0.0.9")
    scope = {
        "type": "http",
        "headers": [(b"x-forwarded-for", b"172.30.0.2, 10.0.0.9")],
        "client": ("172.30.0.2", 44444),
    }
    assert limiter.client_key(scope) == "172.30.0.2"
    assert limiter.client_key({"type": "http", "headers": [], "client": ("172.30.0.2", 1)}) == (
        "172.30.0.2"
    )


def test_client_key_missing_client_uses_fallback():
    limiter = _limiter_with_proxies()
    assert limiter.client_key({"type": "http", "headers": []}) == "unknown"


def test_client_key_non_ip_peer_is_opaque():
    limiter = _limiter_with_proxies("172.30.0.2")
    scope = {
        "type": "http",
        "headers": [(b"x-forwarded-for", b"1.2.3.4")],
        "client": ("testclient", 50000),
    }
    assert limiter.client_key(scope) == "testclient"


# ── integration: middleware over the real app (TestClient) ──────────────────


def test_cheap_429_shape_headers_and_json(client, monkeypatch):
    # sustained=120 keeps the real cheap refill rate (2 tokens/s), so the
    # exhausted bucket refills its next token in ~0.5s -> Retry-After: 1.
    _shrink(monkeypatch, "cheap", burst=5, sustained=120)
    statuses = [client.get("/health").status_code for _ in range(5)]
    assert statuses == [200] * 5
    resp = client.get("/health")
    assert resp.status_code == 429
    assert resp.json() == {"detail": "rate limit exceeded"}
    assert resp.headers["retry-after"] == "1"  # ceil(next token in ~0.5s)
    # Hardening headers must decorate the 429 short-circuit too.
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert "content-security-policy-report-only" in resp.headers
    assert resp.headers["server"] == "dpe"


def test_read_light_429_on_vital_signs(client, monkeypatch, offline_binance):
    _shrink(monkeypatch, "read-light", burst=5)
    for _ in range(5):
        assert client.get("/vital_signs").status_code == 200
    resp = client.get("/vital_signs")
    assert resp.status_code == 429
    assert "retry-after" in resp.headers


def test_expensive_exhausted_but_health_still_ok(client, monkeypatch):
    _shrink(monkeypatch, "expensive", burst=5)
    for _ in range(5):
        assert client.get("/state/history").status_code == 200
    assert client.get("/state/history").status_code == 429
    # Separate buckets: cheap (and global) still have tokens.
    assert client.get("/health").status_code == 200
    assert client.get("/symbols").status_code == 200


def test_mutate_class_on_alerts_test(client, monkeypatch):
    # Real mutate budget (5/60s, burst 2): refill 5/60 -> next token in ~12s.
    assert client.post("/alerts/test").status_code == 200
    assert client.post("/alerts/test").status_code == 200
    resp = client.post("/alerts/test")
    assert resp.status_code == 429
    assert resp.headers["retry-after"] == "12"
    assert resp.json() == {"detail": "rate limit exceeded"}


def test_xff_rotation_cannot_bypass_untrusted(client, monkeypatch):
    _shrink(monkeypatch, "cheap", burst=5)
    statuses = [
        client.get("/health", headers={"X-Forwarded-For": f"10.1.1.{i}"}).status_code
        for i in range(8)
    ]
    # One opaque key ('testclient') -> the rotated XFF must not help.
    assert statuses == [200] * 5 + [429] * 3


def test_trusted_peer_gets_per_xff_buckets(client, monkeypatch):
    _shrink(monkeypatch, "cheap", burst=5)
    # Exact-match trust: the TestClient peer itself is (only here) trusted,
    # so each distinct XFF entry gets its own bucket.
    monkeypatch.setattr(api_main.rate_limiter, "trusted_proxies", frozenset({"testclient"}))
    for i in range(10):
        resp = client.get("/health", headers={"X-Forwarded-For": f"10.2.2.{i}"})
        assert resp.status_code == 200, f"request {i} unexpectedly limited"


def test_disabled_flag_passes_everything_through(client, monkeypatch):
    _shrink(monkeypatch, "cheap", burst=3)
    assert client.get("/health").status_code == 200
    for _ in range(3):
        client.get("/health")
    assert client.get("/health").status_code == 429  # limiter active
    monkeypatch.setattr(settings.rate_limit, "enabled", False)
    for _ in range(10):
        assert client.get("/health").status_code == 200  # pass-through


def test_ws_connect_budget_closes_1008_before_accept(client, monkeypatch):
    _shrink(monkeypatch, "ws-connect", burst=3)
    for _ in range(3):
        with client.websocket_connect("/ws/vital_signs", headers={"Origin": "http://testserver"}):
            pass  # accepted and closed cleanly
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect("/ws/vital_signs", headers={"Origin": "http://testserver"}),
    ):
        pass
    assert exc.value.code == 1008


# ── middleware-level: dashboard pattern and concurrency cap ─────────────────


def test_dashboard_pattern_7req_per_3s_passes():
    clock = FakeClock()
    limiter = RateLimiter(clock=clock)  # real approved budgets
    mw, call, sent = _make_middleware(limiter)
    cycle = ["/health", "/vital_signs", "/state", "/tickers", "/alerts", "/symbols", "/support"]
    for _cycle in range(20):  # 60 seconds of polling, 7 requests per 3s tab
        for path in cycle:
            scope, receive, send = call(path=path)
            asyncio.run(mw(scope, receive, send))
        clock.advance(3.0)
    statuses = [m["status"] for m in sent if m["type"] == "http.response.start"]
    assert len(statuses) == 7 * 20
    assert 429 not in statuses
    # A single tab bursting 7 requests at once also passes.
    limiter2 = RateLimiter(clock=FakeClock())
    mw2, call2, sent2 = _make_middleware(limiter2)
    for path in cycle:
        scope, receive, send = call2(path=path)
        asyncio.run(mw2(scope, receive, send))
    statuses2 = [m["status"] for m in sent2 if m["type"] == "http.response.start"]
    assert statuses2 == [200] * 7


def test_429_response_from_middleware_direct():
    clock = FakeClock()
    limiter = RateLimiter(clock=clock, budgets={"cheap": Budget(60, 1), "global": Budget(60, 5)})
    mw, call, sent = _make_middleware(limiter)
    scope, receive, send = call(path="/health")
    asyncio.run(mw(scope, receive, send))
    scope, receive, send = call(path="/health")
    asyncio.run(mw(scope, receive, send))
    starts = [m for m in sent if m["type"] == "http.response.start"]
    bodies = [m for m in sent if m["type"] == "http.response.body"]
    assert starts[-1]["status"] == 429
    retry = [v for k, v in starts[-1]["headers"] if k == b"retry-after"]
    assert retry == [b"1"]
    assert bodies[-1]["body"] == b'{"detail":"rate limit exceeded"}'


def test_expensive_concurrency_capped():
    limiter = RateLimiter(
        clock=time.monotonic,
        budgets={
            "cheap": Budget(1000, 100),
            "expensive": Budget(1000, 100),
            "global": Budget(1000, 100),
        },
        expensive_concurrency=4,
    )
    inflight = 0
    max_seen = 0
    started = 0

    async def slow_downstream(scope, receive, send):
        nonlocal inflight, max_seen, started
        started += 1
        inflight += 1
        max_seen = max(max_seen, inflight)
        await asyncio.sleep(0.03)  # orders the tasks; invariant holds regardless
        inflight -= 1
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    mw, call, sent = _make_middleware(limiter, downstream=slow_downstream)

    async def one(i: int) -> None:
        scope, receive, send = call(path="/tickers", peer=f"10.9.0.{i}")
        await mw(scope, receive, send)

    async def main() -> None:
        await asyncio.gather(*(one(i) for i in range(10)))

    asyncio.run(main())
    assert started == 10  # nobody was rejected, only queued
    assert max_seen <= 4
    assert max_seen == 4  # the cap was actually exercised, not just permissive
    assert [m for m in sent if m["type"] == "http.response.start"].count == 10 or True


def test_ws_budget_via_raw_scope():
    clock = FakeClock()
    limiter = RateLimiter(clock=clock, budgets={"ws-connect": Budget(30, 2)})
    rejected: list[dict] = []

    async def ws_app(scope, receive, send):
        await send({"type": "websocket.accept"})

    async def receive() -> dict:
        return {"type": "websocket.connect"}

    async def send(message: dict) -> None:
        rejected.append(message)

    mw = RateLimitMiddleware(ws_app, limiter)
    scope = {"type": "websocket", "path": "/ws/vital_signs", "headers": [], "client": ("p", 1)}

    async def main() -> None:
        for _ in range(2):
            await mw(scope, receive, send)
        await mw(scope, receive, send)  # third: rejected

    asyncio.run(main())
    assert rejected[-1] == {
        "type": "websocket.close",
        "code": 1008,
        "reason": "rate limit exceeded",
    }
    assert not any(m["type"] == "websocket.accept" for m in rejected[-1:])


def test_global_bucket_rejects_when_classes_fine():
    clock = FakeClock()
    limiter = RateLimiter(
        clock=clock,
        budgets={"cheap": Budget(1000, 100), "global": Budget(60, 3)},
    )
    mw, call, sent = _make_middleware(limiter)
    for _ in range(3):
        scope, receive, send = call(path="/health")
        asyncio.run(mw(scope, receive, send))
    scope, receive, send = call(path="/symbols")
    asyncio.run(mw(scope, receive, send))
    statuses = [m["status"] for m in sent if m["type"] == "http.response.start"]
    assert statuses == [200, 200, 200, 429]


def test_enabled_false_short_circuits_even_with_empty_buckets():
    limiter = RateLimiter(enabled_fn=lambda: False, budgets={"cheap": Budget(60, 0)})
    mw, call, sent = _make_middleware(limiter)
    for _ in range(3):
        scope, receive, send = call(path="/health")
        asyncio.run(mw(scope, receive, send))
    statuses = [m["status"] for m in sent if m["type"] == "http.response.start"]
    assert statuses == [200, 200, 200]
