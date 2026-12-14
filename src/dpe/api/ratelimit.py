"""App-level rate limiting (R-1).

Per-client token buckets in front of the ASGI app, covering HTTP routes and
the WebSocket connect handshake. Design:

- Every request consumes one token from its class bucket and one from a
  shared per-client ``global`` bucket (HTTP only; WS has its own budget).
- Buckets refill at ``sustained / window`` tokens per second (monotonic
  clock), with ``burst`` as the instantaneous capacity, so a dashboard tab
  polling 7 requests per 3 seconds passes while a flood gets 429s.
- The client key is the direct peer address. ``X-Forwarded-For`` is honoured
  only when the peer itself is an explicitly trusted proxy; then the key is
  the rightmost non-trusted, IP-valid XFF entry. Anything malformed falls
  back to the peer (fail-closed), so header rotation cannot bypass a bucket.
- Expensive HTTP routes additionally pass through a semaphore that caps how
  many run against downstream (Binance/LLM) calls at the same time.
- The middleware is wired INSIDE the security-headers middleware: Starlette
  runs the last-added middleware first, so the headers wrapper sees and
  decorates the 429 short-circuit responses too (single source of truth for
  the hardening headers; proven by tests).
"""

from __future__ import annotations

import asyncio
import ipaddress
import math
import time
from collections.abc import Callable, MutableMapping
from dataclasses import dataclass
from typing import NamedTuple

from starlette.types import ASGIApp, Receive, Scope, Send

# ── Budgets (per client key; approved for R-1) ──────────────────────────────


class Budget(NamedTuple):
    """Token-bucket shape: ``burst`` capacity refilled at sustained/window."""

    sustained: int  # requests per window (steady state)
    burst: int  # bucket capacity (instantaneous)
    window: float = 60.0  # seconds


BUDGET_CHEAP = Budget(sustained=120, burst=30)
BUDGET_READ_LIGHT = Budget(sustained=60, burst=20)
BUDGET_EXPENSIVE = Budget(sustained=60, burst=15)
BUDGET_MUTATE = Budget(sustained=5, burst=2)
BUDGET_WS_CONNECT = Budget(sustained=30, burst=10)
BUDGET_GLOBAL = Budget(sustained=300, burst=60)

CLASS_CHEAP = "cheap"
CLASS_READ_LIGHT = "read-light"
CLASS_EXPENSIVE = "expensive"
CLASS_MUTATE = "mutate"
CLASS_WS_CONNECT = "ws-connect"
CLASS_GLOBAL = "global"

DEFAULT_BUDGETS: dict[str, Budget] = {
    CLASS_CHEAP: BUDGET_CHEAP,
    CLASS_READ_LIGHT: BUDGET_READ_LIGHT,
    CLASS_EXPENSIVE: BUDGET_EXPENSIVE,
    CLASS_MUTATE: BUDGET_MUTATE,
    CLASS_WS_CONNECT: BUDGET_WS_CONNECT,
    CLASS_GLOBAL: BUDGET_GLOBAL,
}

DEFAULT_EXPENSIVE_CONCURRENCY = 4
_WS_RATE_LIMITED_CLOSE_CODE = 1008

# Eviction: a bucket that is back to full and has not been seen for this long
# is dropped, so the buckets dict cannot grow without bound under key churn.
DEFAULT_EVICT_AFTER_SECONDS = 600.0
DEFAULT_SWEEP_INTERVAL_SECONDS = 60.0

_RATE_LIMIT_BODY = b'{"detail":"rate limit exceeded"}'

# ── Path classification ─────────────────────────────────────────────────────

# Exact paths on purpose: /vital_signs/history and /state/history are
# expensive and must never fall into the read-light class.
_EXPENSIVE_PATHS = frozenset(
    {"/tickers", "/narrative", "/causal_graph", "/vital_signs/history", "/state/history"}
)
_READ_LIGHT_PATHS = frozenset({"/vital_signs", "/state"})


def classify(method: str, path: str) -> str:
    """Map an HTTP request to its rate-limit class (default: cheap)."""
    verb = method.upper()
    if verb == "GET":
        if path in _EXPENSIVE_PATHS:
            return CLASS_EXPENSIVE
        if path in _READ_LIGHT_PATHS:
            return CLASS_READ_LIGHT
    if verb == "POST" and path == "/alerts/test":
        return CLASS_MUTATE
    return CLASS_CHEAP


# ── Token bucket ────────────────────────────────────────────────────────────


class TokenBucket:
    """Classic token bucket: refills continuously, spends one per request."""

    def __init__(
        self,
        budget: Budget,
        clock: Callable[[], float],
        now: float | None = None,
    ) -> None:
        self._budget = budget
        self._clock = clock
        self.capacity = float(budget.burst)
        self._refill_per_second = budget.sustained / budget.window
        self.tokens = self.capacity
        self.updated_at = now if now is not None else clock()
        self.last_seen = self.updated_at

    def is_full_at(self, now: float) -> bool:
        """Fullness including the lazy refill that has not been applied yet."""
        elapsed = max(0.0, now - self.updated_at)
        tokens = min(self.capacity, self.tokens + elapsed * self._refill_per_second)
        return tokens >= self.capacity

    def take(self, now: float | None = None) -> float | None:
        """Spend one token.

        Returns ``None`` on success, otherwise the number of seconds until
        the next token is available (used for ``Retry-After``).
        """
        current = now if now is not None else self._clock()
        elapsed = max(0.0, current - self.updated_at)
        self.tokens = min(self.capacity, self.tokens + elapsed * self._refill_per_second)
        self.updated_at = current
        self.last_seen = current
        if self.tokens >= 1.0:
            self.tokens -= 1.0
            return None
        return (1.0 - self.tokens) / self._refill_per_second


# ── Client key extraction ───────────────────────────────────────────────────


def _iter_xff(scope: Scope) -> list[str]:
    """X-Forwarded-For entries in header order (comma-split, stripped)."""
    entries: list[str] = []
    for raw_name, raw_value in scope.get("headers") or []:
        if raw_name.lower() == b"x-forwarded-for":
            entries.extend(part.strip() for part in raw_value.decode("latin-1").split(","))
    return [entry for entry in entries if entry]


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


# ── Limiter ─────────────────────────────────────────────────────────────────


@dataclass
class _SweepState:
    last_sweep_at: float


class RateLimiter:
    """Token buckets per (client key, class) with injectable clock.

    The instance is created once at app startup and exposed on ``api_main``,
    so tests can ``reset()`` it or swap ``budgets``/``trusted_proxies``
    without restarting the application.
    """

    def __init__(
        self,
        enabled_fn: Callable[[], bool] = lambda: True,
        trusted_proxies: tuple[str, ...] = (),
        budgets: MutableMapping[str, Budget] | None = None,
        clock: Callable[[], float] = time.monotonic,
        expensive_concurrency: int = DEFAULT_EXPENSIVE_CONCURRENCY,
        evict_after: float = DEFAULT_EVICT_AFTER_SECONDS,
        sweep_interval: float = DEFAULT_SWEEP_INTERVAL_SECONDS,
    ) -> None:
        self._enabled_fn = enabled_fn
        self.clock = clock
        self.trusted_proxies = frozenset(trusted_proxies)
        self.budgets: MutableMapping[str, Budget] = (
            dict(DEFAULT_BUDGETS) if budgets is None else budgets
        )
        self.evict_after = evict_after
        self.sweep_interval = sweep_interval
        self._buckets: dict[tuple[str, str], TokenBucket] = {}
        self._sweep = _SweepState(last_sweep_at=clock())
        self._expensive_concurrency = expensive_concurrency
        self.expensive_semaphore = asyncio.Semaphore(expensive_concurrency)

    @property
    def enabled(self) -> bool:
        """Read per request, so tests/ops can toggle without a restart."""
        return bool(self._enabled_fn())

    def reset(self) -> None:
        """Drop all buckets (and loop-bound primitives) - for tests."""
        self._buckets.clear()
        self.expensive_semaphore = asyncio.Semaphore(self._expensive_concurrency)

    def _bucket_for(self, key: str, klass: str, now: float) -> TokenBucket:
        bucket = self._buckets.get((key, klass))
        if bucket is None:
            budget = self.budgets.get(klass)
            if budget is None:  # unknown class: fall back to the cheap budget
                budget = self.budgets[CLASS_CHEAP]
            bucket = TokenBucket(budget, self.clock, now=now)
            self._buckets[(key, klass)] = bucket
        bucket.last_seen = now
        return bucket

    def sweep(self, now: float) -> int:
        """Drop full buckets idle for longer than ``evict_after``; return count.

        A full bucket carries no rate-limit state, so dropping it is safe: it
        is recreated full on the next request from the same key.
        """
        stale = [
            identity
            for identity, bucket in self._buckets.items()
            if bucket.is_full_at(now) and (now - bucket.last_seen) > self.evict_after
        ]
        for identity in stale:
            del self._buckets[identity]
        return len(stale)

    def _maybe_sweep(self, now: float) -> None:
        if now - self._sweep.last_sweep_at < self.sweep_interval:
            return
        self._sweep.last_sweep_at = now
        self.sweep(now)

    def hit(self, key: str, klass: str) -> float | None:
        """Consume one token for (key, class).

        Returns ``None`` when allowed, else seconds until the next token.
        """
        now = self.clock()
        self._maybe_sweep(now)
        return self._bucket_for(key, klass, now).take(now)

    # ── client key ──

    def client_key(self, scope: Scope) -> str:
        """Stable per-client key: peer, or a validated XFF entry behind a
        trusted proxy (rightmost non-trusted entry; malformed → peer)."""
        client = scope.get("client")
        peer = str(client[0]) if client else ""
        if peer and peer in self.trusted_proxies:
            for entry in reversed(_iter_xff(scope)):
                if self._is_trusted_ip(entry):
                    continue  # intermediate proxy hop: keep walking left
                if _is_ip(entry):
                    return entry
                return peer  # malformed non-trusted entry: fail closed
            return peer  # XFF empty or entirely trusted: fail closed
        # Direct client (or non-IP peer such as the TestClient): the peer
        # string itself is the opaque key; XFF is never honoured.
        return peer or "unknown"

    def _is_trusted_ip(self, value: str) -> bool:
        return value in self.trusted_proxies and _is_ip(value)


# ── Middleware ──────────────────────────────────────────────────────────────


async def _send_rate_limited(send: Send, retry_after: float) -> None:
    """429 JSON response; hardening headers are added by the outer wrapper."""
    headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(_RATE_LIMIT_BODY)).encode()),
        (b"retry-after", str(max(1, math.ceil(retry_after))).encode()),
    ]
    await send({"type": "http.response.start", "status": 429, "headers": headers})
    await send({"type": "http.response.body", "body": _RATE_LIMIT_BODY})


async def _close_websocket(send: Send) -> None:
    """Reject the WS handshake before the endpoint can accept it."""
    await send(
        {
            "type": "websocket.close",
            "code": _WS_RATE_LIMITED_CLOSE_CODE,
            "reason": "rate limit exceeded",
        }
    )


class RateLimitMiddleware:
    """Pure ASGI middleware: budget gates for http and websocket scopes."""

    def __init__(self, app: ASGIApp, limiter: RateLimiter) -> None:
        self.app = app
        self.limiter = limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope_type = scope["type"]
        if scope_type not in ("http", "websocket") or not self.limiter.enabled:
            await self.app(scope, receive, send)
            return

        key = self.limiter.client_key(scope)

        if scope_type == "websocket":
            retry_after = self.limiter.hit(key, CLASS_WS_CONNECT)
            if retry_after is not None:
                await _close_websocket(send)
                return
            await self.app(scope, receive, send)
            return

        klass = classify(scope.get("method", "GET"), scope.get("path", "/"))
        retry_after = self.limiter.hit(key, klass)
        if retry_after is None:
            retry_after = self.limiter.hit(key, CLASS_GLOBAL)
        if retry_after is not None:
            await _send_rate_limited(send, retry_after)
            return

        if klass == CLASS_EXPENSIVE:
            # Cap concurrent downstream work (Binance/LLM calls) per app.
            async with self.limiter.expensive_semaphore:
                await self.app(scope, receive, send)
            return

        await self.app(scope, receive, send)
