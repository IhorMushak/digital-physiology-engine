"""FastAPI application for the Digital Physiology Engine.

Exposes:
- REST API: /vital_signs, /state, /health, /symbols
- WebSocket: Real-time vital signs stream
- Dashboard: HTML page with Chart.js visualization
"""

import asyncio
import logging
import secrets
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import (
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.base import RequestResponseEndpoint

from dpe.alerts.manager import manager as alert_manager
from dpe.api.ratelimit import RateLimiter, RateLimitMiddleware
from dpe.config import settings
from dpe.ingestion.accumulator import DataAccumulator
from dpe.ingestion.ws_manager import ws_manager
from dpe.models import (
    AlertEvent,
    AlertSeverity,
    CausalGraphSnapshot,
    NarrativeOutput,
    OrganismState,
    VitalSignName,
    VitalSignsSnapshot,
)
from dpe.state_machine.classifier import StateClassifier

try:
    from dpe.narrative import generate_narrative
except Exception:  # pragma: no cover
    generate_narrative = None  # type: ignore

try:
    from dpe.causal_graph import calculate_causal_edges
except Exception:  # pragma: no cover
    calculate_causal_edges = None  # type: ignore
from dpe.vital_signs import (
    VitalSign,  # Add this
    calculate_activity_vital_sign,
    calculate_fear_vital_sign,
    calculate_leverage_vital_sign,
    calculate_liquidity_vital_sign,
    calculate_stress_vital_sign,
    calculate_volatility_vital_sign,
)

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_STATIC_DIR = _PROJECT_ROOT / "static"
_STATIC_DIR.mkdir(parents=True, exist_ok=True)

# ── LIVE Binance fetch helper (real mode without mocks) ─────────────────


async def _fetch_live_snapshot(symbol: str = "BTCUSDT") -> dict[str, Any]:
    """Fetch live Binance data for symbol to compute real vital signs.
    Returns dict with depth, klines, ticker, funding, fear_greed.
    Never raises - returns empty dict on failure."""
    sym = (symbol or "BTCUSDT").upper()
    # normalize to BTCUSDT style (no slash)
    sym = sym.replace("/", "").replace("-", "")
    out: dict[str, Any] = {}
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            # Order book depth for liquidity
            try:
                r = await client.get(
                    "https://fapi.binance.com/fapi/v1/depth", params={"symbol": sym, "limit": 20}
                )
                r.raise_for_status()
                out["depth"] = r.json()
            except Exception as e:
                logger.debug(f"live depth fetch failed: {e}")
            # Klines for volatility
            try:
                r = await client.get(
                    "https://fapi.binance.com/fapi/v1/klines",
                    params={"symbol": sym, "interval": "1m", "limit": 20},
                )
                r.raise_for_status()
                out["klines"] = r.json()
            except Exception as e:
                logger.debug(f"live klines fetch failed: {e}")
            # 24hr ticker for activity
            try:
                r = await client.get(
                    "https://fapi.binance.com/fapi/v1/ticker/24hr", params={"symbol": sym}
                )
                r.raise_for_status()
                out["ticker"] = r.json()
            except Exception as e:
                logger.debug(f"live ticker fetch failed: {e}")
            # Open interest for stress (real value, never fabricated)
            try:
                r = await client.get(
                    "https://fapi.binance.com/fapi/v1/openInterest", params={"symbol": sym}
                )
                r.raise_for_status()
                j = r.json()
                if isinstance(j, dict) and "openInterest" in j:
                    out["open_interest"] = float(j["openInterest"])
            except Exception as e:
                logger.debug(f"live openInterest fetch failed: {e}")
            # Fear & Greed live
            try:
                r = await client.get("https://api.alternative.me/fng/", params={"limit": 1})
                r.raise_for_status()
                j = r.json()
                out["fear_greed"] = {
                    "value": int(j["data"][0]["value"]),
                    "classification": j["data"][0]["value_classification"],
                }
            except Exception as e:
                logger.debug(f"live f&g fetch failed: {e}")
            # Funding rate for leverage (premiumIndex contains lastFundingRate)
            try:
                r = await client.get(
                    "https://fapi.binance.com/fapi/v1/premiumIndex", params={"symbol": sym}
                )
                r.raise_for_status()
                j = r.json()
                # response may be list or dict
                if isinstance(j, list) and j:
                    j = j[0]
                fr = j.get("lastFundingRate") or j.get("fundingRate")
                if fr is not None:
                    out["funding_rate"] = float(fr)
                    logger.debug(f"live fundingRate via premiumIndex: {out['funding_rate']}")
            except Exception as e:
                logger.debug(f"live premiumIndex fetch failed: {e}")
                # fallback to fundingRate endpoint
                try:
                    r = await client.get(
                        "https://fapi.binance.com/fapi/v1/fundingRate",
                        params={"symbol": sym, "limit": 1},
                    )
                    r.raise_for_status()
                    j = r.json()
                    if isinstance(j, list) and j:
                        fr = j[0].get("fundingRate")
                        if fr is not None:
                            out["funding_rate"] = float(fr)
                    elif isinstance(j, dict) and "fundingRate" in j:
                        out["funding_rate"] = float(j["fundingRate"])
                except Exception as e2:
                    logger.debug(f"live fundingRate fetch failed: {e2}")
            # Optional: long/short ratio for leverage (global account)
            try:
                r = await client.get(
                    "https://fapi.binance.com/futures/data/globalLongShortAccountRatio",
                    params={"symbol": sym, "period": "5m", "limit": 1},
                )
                r.raise_for_status()
                j = r.json()
                if isinstance(j, list) and j:
                    j = j[0]
                # j contains longShortRatio, longAccount, shortAccount
                if isinstance(j, dict):
                    if "longAccount" in j:
                        # longAccount is string proportion 0-1
                        with suppress(Exception):
                            out["long_short_ratio"] = float(j["longAccount"])
                    elif "longShortRatio" in j:
                        with suppress(Exception):
                            ratio = float(j["longShortRatio"])
                            # convert ratio to proportion
                            out["long_short_ratio"] = ratio / (1 + ratio) if ratio >= 0 else 0.5
            except Exception as e:
                logger.debug(f"live longShortRatio fetch failed: {e}")
    except Exception as e:
        logger.warning(f"_fetch_live_snapshot failed: {e}")
    return out


# Background ingestion task handle
_background_task: asyncio.Task[None] | None = None

# Cache for the live Binance snapshot: /vital_signs is polled by the dashboard
# every few seconds, without a cache every poll triggered 5 REST calls.
_LIVE_SNAPSHOT_TTL_SECONDS = max(1.0, float(settings.vital_signs.update_interval))
_live_snapshot_cache: dict[str, Any] = {}
_live_snapshot_cache_at: float = 0.0
_live_snapshot_lock = asyncio.Lock()


async def _fetch_live_snapshot_cached(symbol: str = "BTCUSDT") -> dict[str, Any]:
    """Return the live snapshot, refetching it at most every TTL seconds."""
    global _live_snapshot_cache, _live_snapshot_cache_at

    now = time.monotonic()
    if _live_snapshot_cache and (now - _live_snapshot_cache_at) < _LIVE_SNAPSHOT_TTL_SECONDS:
        return _live_snapshot_cache

    async with _live_snapshot_lock:
        now = time.monotonic()
        if _live_snapshot_cache and (now - _live_snapshot_cache_at) < _LIVE_SNAPSHOT_TTL_SECONDS:
            return _live_snapshot_cache
        data = await _fetch_live_snapshot(symbol)
        _live_snapshot_cache = data
        _live_snapshot_cache_at = time.monotonic()
        return data


# Cache for /tickers: three symbols x two REST calls each = up to six outbound
# HTTPS requests per call. A short TTL with single-flight keeps concurrent
# dashboard polls from fanning out into six Binance requests each. Unlike the
# snapshot cache above, a partially failed (or even empty) payload is cached
# too, so a Binance outage does not turn every incoming request into a fresh
# outbound cycle of timeouts.
_TICKERS_TTL_SECONDS = 5.0
_tickers_cache: dict[str, Any] = {}
_tickers_cache_at: float = 0.0
_tickers_lock = asyncio.Lock()


# ── Background ingestion cycle ───────────────────────────────────────────────
#
# The cycle owns the history: it computes one sample, writes it to
# `vital_signs_history` / `state_history` and keeps the live snapshot warm.
# It runs without any external HTTP request, so a public instance keeps
# accumulating data even when nobody polls the API.


async def _run_background_ingestion() -> None:
    """Compute one sample and persist it in the history tables."""
    global last_vital_signs, last_state_check

    accumulator = _resolve_accumulator()
    live_snapshot: dict[str, Any] = {}
    try:
        # Keep the live snapshot warm (the cache TTL expires between cycles).
        live_snapshot = await _fetch_live_snapshot_cached()
    except Exception as e:
        logger.warning("live snapshot refresh failed: %s", e)
    snapshot = await _compute_vital_signs(accumulator)
    # The cycle owns the dwell gate: the gated state it evaluates is the one
    # persisted and the one the alert check sees (escalation alerts fire
    # immediately, recovery alerts only after the recovery dwell).
    pre_state_info = state_classifier.get_state_info()
    composite, state = _evaluate_gated_state(snapshot)
    _persist_history(
        accumulator,
        snapshot,
        composite,
        state,
        previous_state=pre_state_info["current_state"],
        time_in_previous_state=float(pre_state_info["time_in_current_state_seconds"]),
    )
    # Record this cycle's open interest from the live snapshot so the stress
    # calculator can measure real OI change against previous cycles. The
    # (symbol, timestamp) primary key makes a repeated store idempotent.
    open_interest = live_snapshot.get("open_interest")
    if open_interest is not None:
        try:
            accumulator.store_open_interest(
                "btcusdt", float(open_interest), int(snapshot.timestamp)
            )
        except Exception as e:
            logger.warning("open interest store failed: %s", e)
    # Evaluate alerts from the cycle itself, not only on REST requests, so a
    # running instance notifies even with no dashboard attached. The REST
    # handlers evaluate too; the per-rule cooldown deduplicates them.
    try:
        alerts = alert_manager.check(state, composite, snapshot)
        for _alert in alerts:
            asyncio.create_task(alert_manager.dispatch(_alert))
    except Exception as e:
        logger.warning("alert check failed in background ingestion: %s", e)
    last_vital_signs = snapshot
    last_state_check = float(snapshot.timestamp)
    logger.info(
        "background ingestion stored %s (composite %.1f) at %d",
        state.value,
        composite,
        int(snapshot.timestamp),
    )


async def _sleep(seconds: float) -> None:
    """Sleep seam - the tests replace it to control the background cadence."""
    await asyncio.sleep(seconds)


async def _background_ingestion_loop() -> None:
    """Periodically refresh the cached live Binance snapshot and persist history."""
    interval = max(5.0, float(settings.vital_signs.update_interval))
    while True:
        try:
            await _run_background_ingestion()
            await _sleep(interval)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.warning(f"background ingestion error: {e}")
            await _sleep(5)


# ── Vital signs computation (shared by the background cycle and the API) ────


async def _compute_vital_signs(accumulator: DataAccumulator) -> VitalSignsSnapshot:
    """Compute the current vital signs from the market data.

    The background cycle and the REST endpoints share this function, so the
    values written to the history tables and the values served by the API come
    from exactly the same calculation.
    """
    # Get recent liquidations and OI from accumulator
    liquidations = accumulator.get_liquidations_recent("btcusdt", minutes=5)
    recent_klines = accumulator.get_recent_klines("btcusdt", "1m", hours=1)

    # REAL MODE: if DB empty, fetch live Binance snapshot (no mocks)
    live_snapshot: dict[str, Any] = {}
    if not recent_klines or len(recent_klines) < 5:
        try:
            live_snapshot = await _fetch_live_snapshot_cached()
            if live_snapshot.get("klines"):
                recent_klines = live_snapshot["klines"]
                logger.info(f"Real mode: using live klines {len(recent_klines)} candles BTCUSDT")
        except Exception as e:
            logger.warning(f"live fetch fallback failed: {e}")

    # Defensive calculation - each vital sign falls back to 50 on error

    def _fallback(name: VitalSignName) -> VitalSign:
        return VitalSign(
            name=name,
            score=50,
            label="Neutral",
            components={},
            metadata={"fallback": True},
            calculated_at=datetime.now().timestamp() * 1000,
        )

    try:
        # Build OrderBookSnapshot from live depth if available (real order book)
        order_book = None
        if live_snapshot.get("depth"):
            try:
                from dpe.models import OrderBookLevel, OrderBookSnapshot

                d = live_snapshot["depth"]
                bids = [
                    OrderBookLevel(price=float(p), quantity=float(q))
                    for p, q in d.get("bids", [])[:20]
                ]
                asks = [
                    OrderBookLevel(price=float(p), quantity=float(q))
                    for p, q in d.get("asks", [])[:20]
                ]
                order_book = OrderBookSnapshot(
                    symbol="BTCUSDT",
                    bids=bids,
                    asks=asks,
                    timestamp=datetime.now().timestamp() * 1000,
                )
            except Exception as e:
                logger.debug(f"order book build failed: {e}")
        liquidity = calculate_liquidity_vital_sign(
            order_book_snapshot=order_book,
            recent_trades=liquidations,
        )
    except Exception as e:
        logger.warning(f"liquidity calc failed: {e}")
        liquidity = _fallback(VitalSignName.LIQUIDITY)

    try:
        volatility = calculate_volatility_vital_sign(
            klines_1m=recent_klines if recent_klines else None,
        )
    except Exception as e:
        logger.warning(f"volatility calc failed: {e}")
        volatility = _fallback(VitalSignName.VOLATILITY)

    try:
        # Open interest change: real current OI vs. the previous stored value.
        # Without a previous measurement no change is reported (no fabricated data).
        oi_current = live_snapshot.get("open_interest")
        recent_oi = None
        if oi_current:
            try:
                oi_history = accumulator.get_open_interest_history("btcusdt", hours=1)
            except Exception as e:
                logger.debug(f"open interest history unavailable: {e}")
                oi_history = []
            if len(oi_history) >= 2:
                recent_oi = {
                    "total_oi": float(oi_current),
                    "previous_oi": float(oi_history[1]["open_interest"]),
                }
        stress = calculate_stress_vital_sign(
            accumulator=accumulator,
            recent_liquidations=liquidations,
            recent_open_interest=recent_oi,
        )
    except Exception as e:
        logger.warning(f"stress calc failed: {e}")
        stress = _fallback(VitalSignName.STRESS)

    try:
        fear = calculate_fear_vital_sign(fear_greed_index=live_snapshot.get("fear_greed"))
    except Exception as e:
        logger.warning(f"fear calc failed: {e}")
        fear = _fallback(VitalSignName.FEAR)

    try:
        activity = calculate_activity_vital_sign(
            recent_trades=liquidations,
            recent_klines=recent_klines,
            accumulator=accumulator,
            ticker=live_snapshot.get("ticker"),
        )
    except Exception as e:
        logger.warning(f"activity calc failed: {e}")
        activity = _fallback(VitalSignName.ACTIVITY)

    # Leverage: real via funding_rate + long/short imbalance, fallback 50
    try:
        funding = live_snapshot.get("funding_rate")
        lsr = live_snapshot.get("long_short_ratio")
        if funding is not None or lsr is not None:
            leverage = calculate_leverage_vital_sign(funding_rate=funding, long_short_ratio=lsr)
        else:
            leverage = VitalSign(
                name=VitalSignName.LEVERAGE,
                score=50,
                label="Neutral",
                components={},
                metadata={"note": "placeholder - funding rate integration pending"},
                calculated_at=datetime.now().timestamp() * 1000,
            )
    except Exception as e:
        logger.warning(f"leverage calc failed: {e}")
        leverage = VitalSign(
            name=VitalSignName.LEVERAGE,
            score=50,
            label="Neutral",
            components={},
            metadata={"note": "placeholder - funding rate integration pending"},
            calculated_at=datetime.now().timestamp() * 1000,
        )

    return VitalSignsSnapshot(
        liquidity=liquidity,
        volatility=volatility,
        stress=stress,
        leverage=leverage,
        fear=fear,
        activity=activity,
        timestamp=datetime.now().timestamp() * 1000,
    )


def _classify_snapshot(snapshot: VitalSignsSnapshot) -> tuple[float, OrganismState]:
    """Return the weighted composite score and the classified organism state.

    Direct classification only: this never advances the dwell gate. It backs
    the REST early-warning paths (/vital_signs alert check and the /state
    fallback before the first background cycle).
    """
    composite = state_classifier.calculate_composite_score(
        snapshot.liquidity,
        snapshot.volatility,
        snapshot.stress,
        snapshot.leverage,
        snapshot.fear,
        snapshot.activity,
    )
    state = state_classifier.classify_state(composite)
    return float(composite), state


def _evaluate_gated_state(snapshot: VitalSignsSnapshot) -> tuple[float, OrganismState]:
    """Run one gated evaluation through the state machine.

    This is the only path that advances the dwell gate (escalation immediate,
    recovery behind recovery_dwell_seconds + min_consecutive). The returned
    composite is the exact one evaluate_transition computed, so the value
    persisted by _persist_history and the value the alert check sees are the
    same.
    """
    state, info = state_classifier.evaluate_transition(
        snapshot.liquidity,
        snapshot.volatility,
        snapshot.stress,
        snapshot.leverage,
        snapshot.fear,
        snapshot.activity,
    )
    return float(info["composite_score"]), state


def _persist_history(
    accumulator: DataAccumulator,
    snapshot: VitalSignsSnapshot,
    composite: float,
    state: OrganismState,
    previous_state: OrganismState | None = None,
    time_in_previous_state: float | None = None,
) -> None:
    """Persist one sample of vital signs and the matching state transition.

    This is the single writer of `vital_signs_history` and `state_history`.
    Both tables use the millisecond timestamp as primary key, so storing the
    same sample twice is idempotent.

    `previous_state` / `time_in_previous_state` describe the classifier state
    before the cycle's gated evaluation (the classifier already holds the new
    state by the time this runs). Direct callers may omit them; the current
    classifier state is used as a fallback.
    """
    timestamp = int(snapshot.timestamp)
    snap_dict = {
        "liquidity": {"score": float(snapshot.liquidity.score)},
        "volatility": {"score": float(snapshot.volatility.score)},
        "stress": {"score": float(snapshot.stress.score)},
        "leverage": {"score": float(snapshot.leverage.score)},
        "fear": {"score": float(snapshot.fear.score)},
        "activity": {"score": float(snapshot.activity.score)},
    }
    try:
        accumulator.store_vital_signs(
            timestamp=timestamp,
            snapshot=snap_dict,
            composite_score=float(composite),
            overall_state=state.value,
        )
    except Exception as e:
        logger.warning("store_vital_signs failed: %s", e)

    current = previous_state if previous_state is not None else state_classifier._current_state
    prev_state = current.value if hasattr(current, "value") else str(current)
    try:
        t_in_state = (
            float(time_in_previous_state)
            if time_in_previous_state is not None
            else float(state_classifier.get_state_info().get("time_in_current_state_seconds", 0))
        )
    except Exception:
        t_in_state = 0.0
    try:
        accumulator.store_state_transition(
            timestamp=timestamp,
            previous_state=prev_state,
            new_state=state.value,
            composite_score=float(composite),
            time_in_state=t_in_state,
        )
    except Exception as e:
        logger.warning("store_state_transition failed: %s", e)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    global _background_task
    # Startup: launch background live ingestion (real mode)
    _background_task = asyncio.create_task(_background_ingestion_loop())
    logger.info("Real mode background ingestion started (live Binance)")
    yield
    # Shutdown
    if _background_task:
        _background_task.cancel()
        with suppress(asyncio.CancelledError):
            await _background_task
    _close_accumulator()
    logger.info("Background ingestion stopped")


def _docs_kwargs_for_env() -> dict[str, str | None]:
    """Docs endpoints per environment.

    The API is a public read-only surface: in production the interactive
    docs (/docs, /redoc) and the machine-readable schema (/openapi.json)
    are disabled. Development and staging keep the FastAPI defaults so
    local dev access is unchanged.
    """
    if settings.env == "production":
        return {"docs_url": None, "redoc_url": None, "openapi_url": None}
    return {"docs_url": "/docs", "redoc_url": "/redoc", "openapi_url": "/openapi.json"}


# Create FastAPI app
_docs_kwargs = _docs_kwargs_for_env()
app = FastAPI(
    title="digital-physiology-engine",
    description="AI Market Intelligence System - monitors financial markets as living organisms",
    version="0.1.0",
    lifespan=lifespan,
    docs_url=_docs_kwargs["docs_url"],
    redoc_url=_docs_kwargs["redoc_url"],
    openapi_url=_docs_kwargs["openapi_url"],
)

# CORS: the dashboard is served from the same origin, so cross-origin access
# is disabled by default and only enabled for explicitly allowed origins.
if settings.cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )
    logger.info("CORS enabled for origins: %s", ", ".join(settings.cors_origins))

# ── Rate limiting (R-1) ──────────────────────────────────────────────────────
#
# Added BEFORE the security-headers middleware below: Starlette runs the
# last-added middleware first, so the headers wrapper stays OUTSIDE and every
# 429 short-circuit response still passes through it and carries the
# hardening headers (single source of truth; covered by tests).
rate_limiter = RateLimiter(
    enabled_fn=lambda: settings.rate_limit.enabled,
    trusted_proxies=tuple(settings.rate_limit.trusted_proxies),
)
app.add_middleware(RateLimitMiddleware, limiter=rate_limiter)

# ── Security headers ─────────────────────────────────────────────────────────
#
# Applied to every HTTP response. The CSP is Report-Only on purpose: the
# dashboard and support page still use inline <script>/<style> and the
# jsdelivr CDN (Chart.js, Bootstrap), so an enforcing policy needs a
# dedicated frontend slice first.
_CSP_REPORT_ONLY = (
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
_HSTS_HEADER = "max-age=31536000; includeSubDomains"


@app.middleware("http")
async def security_headers_middleware(
    request: Request, call_next: RequestResponseEndpoint
) -> Response:
    """Attach hardening headers to every HTTP response."""
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy-Report-Only"] = _CSP_REPORT_ONLY
    # HSTS only makes sense on https. With uvicorn --proxy-headers (see
    # deploy/docker-compose.prod.yml) scope scheme already reflects
    # X-Forwarded-Proto for trusted proxies.
    if request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = _HSTS_HEADER
    # Neutral server header instead of the framework/version banner
    # (uvicorn keeps the app-provided value when present).
    response.headers["Server"] = "dpe"
    return response


# Mount static files for dashboard if directory exists
if _STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

# Dependency: get accumulator
_accumulator: DataAccumulator | None = None


def get_accumulator() -> DataAccumulator:
    """Return the shared accumulator (one SQLite connection per thread).

    A new accumulator per request used to leak a SQLite connection on every
    call, so the instance is created once and closed on shutdown.
    """
    global _accumulator
    if _accumulator is None:
        _accumulator = DataAccumulator(db_path=settings.db_path)
    return _accumulator


def _resolve_accumulator() -> DataAccumulator:
    """Return the accumulator used by the background cycle.

    FastAPI dependency overrides are honoured, so a test (or an embedding
    application) can redirect the background writes to its own database
    instead of the production one.
    """
    override = app.dependency_overrides.get(get_accumulator)
    if override is not None:
        candidate = override()
        if isinstance(candidate, DataAccumulator):
            return candidate
    return get_accumulator()


def _close_accumulator() -> None:
    """Close the shared accumulator (called on application shutdown)."""
    global _accumulator
    if _accumulator is not None:
        try:
            _accumulator.close()
        except Exception as e:  # pragma: no cover - best effort cleanup
            logger.warning("failed to close accumulator: %s", e)
        _accumulator = None


# ── Models ──────────────────────────────────────────────────────────────────


class VitalSignsResponse(BaseModel):
    """Response for vital signs endpoint."""

    liquidity: VitalSign
    volatility: VitalSign
    stress: VitalSign
    leverage: VitalSign
    fear: VitalSign
    activity: VitalSign
    timestamp: float = Field(default_factory=lambda: datetime.now().timestamp() * 1000)


class StateResponse(BaseModel):
    """Response for state endpoint."""

    state: OrganismState
    composite_score: float
    time_in_state: float
    timestamp: float = Field(default_factory=lambda: datetime.now().timestamp() * 1000)


class HealthResponse(BaseModel):
    """System health check response."""

    status: str = "ok"
    ws_connected: bool = False
    symbols_monitored: int = len(settings.vital_signs.symbols)
    last_vital_signs_update: float | None = None
    last_state_check: float | None = None


class SymbolsResponse(BaseModel):
    """Response for monitored symbols."""

    symbols: list[str]
    count: int


class AlertEventPublic(BaseModel):
    """Public view of AlertEvent without webhook_url (F-03 redaction)."""

    alert_id: str
    rule_id: str
    severity: AlertSeverity
    title: str
    message: str
    state: OrganismState
    composite_score: float
    vital_signs: dict[str, float]
    dispatched_at: float
    delivered: bool = False
    delivery_error: str | None = None


def _to_public(event: AlertEvent) -> AlertEventPublic:
    """Map internal AlertEvent -> public (strip webhook_url)."""
    return AlertEventPublic(
        alert_id=event.alert_id,
        rule_id=event.rule_id,
        severity=event.severity,
        title=event.title,
        message=event.message,
        state=event.state,
        composite_score=event.composite_score,
        vital_signs=event.vital_signs,
        dispatched_at=event.dispatched_at,
        delivered=event.delivered,
        delivery_error=event.delivery_error,
    )


# ── State Tracker ───────────────────────────────────────────────────────────

# Global state classifier instance
state_classifier = StateClassifier()

# Track last vital signs for API responses
last_vital_signs: VitalSignsSnapshot | None = None
last_state_check: float = 0


# ── REST API Endpoints ─────────────────────────────────────────────────────


@app.get("/vital_signs", response_model=VitalSignsResponse)
async def get_vital_signs(
    accumulator: DataAccumulator = Depends(get_accumulator),
) -> VitalSignsResponse:
    """Get current vital signs for all monitored symbols.

    The history tables are written by the background ingestion cycle, this
    endpoint only serves the current values.
    """
    global last_vital_signs

    snapshot = await _compute_vital_signs(accumulator)
    last_vital_signs = snapshot

    # Integrate AlertManager: evaluate rules without blocking response
    try:
        composite, state = _classify_snapshot(snapshot)
        alerts = alert_manager.check(state, composite, snapshot)
        for _alert in alerts:
            asyncio.create_task(alert_manager.dispatch(_alert))
    except Exception as e:
        logger.warning("alert check failed in get_vital_signs: %s", e)

    return VitalSignsResponse(
        liquidity=snapshot.liquidity,
        volatility=snapshot.volatility,
        stress=snapshot.stress,
        leverage=snapshot.leverage,
        fear=snapshot.fear,
        activity=snapshot.activity,
        timestamp=snapshot.timestamp,
    )


@app.get("/state", response_model=StateResponse)
async def get_state(
    accumulator: DataAccumulator = Depends(get_accumulator),
) -> StateResponse:
    """Get current organism state classification.

    Serves the gated state the background ingestion cycle evaluated and
    persisted — the same state the history tables hold. The dwell gate only
    moves inside the cycle: polling this endpoint never advances it. Before
    the first cycle there is no gated sample yet, so the endpoint falls back
    to the direct classification (also without advancing the gate).
    """
    global last_vital_signs

    snapshot = last_vital_signs
    if snapshot is None:
        # Calculate vital signs first
        await get_vital_signs(accumulator)
        snapshot = last_vital_signs
    if snapshot is None:
        raise HTTPException(status_code=503, detail="vital signs are not available yet")

    state_info = state_classifier.get_state_info()
    state: OrganismState
    if last_state_check:
        # The background cycle owns the gate: report the gated state the
        # history tables hold, not a fresh direct candidate.
        state = state_info["current_state"]
        composite = float(state_info["composite_score"])
    else:
        # No gated sample yet: direct classification, gate untouched.
        composite, state = _classify_snapshot(snapshot)

    # Integrate AlertManager: evaluate and dispatch async without blocking
    try:
        alerts = alert_manager.check(state, composite, snapshot)
        for _alert in alerts:
            asyncio.create_task(alert_manager.dispatch(_alert))
    except Exception as e:
        logger.warning("alert check failed in get_state: %s", e)

    return StateResponse(
        state=state,
        composite_score=composite,
        time_in_state=state_info["time_in_current_state_seconds"],
        timestamp=datetime.now().timestamp() * 1000,
    )


@app.get("/vital_signs/history")
async def get_vital_signs_history(
    hours: int = Query(default=1, ge=1, le=168),
    accumulator: DataAccumulator = Depends(get_accumulator),
) -> dict[str, Any]:
    """Return vital signs history for the last N hours. Always 200, empty list if none."""
    try:
        points = accumulator.get_vital_signs_history(hours=hours)
    except Exception as e:
        logger.warning("get_vital_signs_history failed: %s", e)
        points = []
    # Return ascending for chart consumption
    with suppress(Exception):
        points = sorted(points, key=lambda x: x.get("timestamp", 0))
    return {"points": points, "interval_seconds": 3, "hours": hours, "count": len(points)}


@app.get("/state/history")
async def get_state_history(
    hours: int = Query(default=1, ge=1, le=168),
    accumulator: DataAccumulator = Depends(get_accumulator),
) -> dict[str, Any]:
    """Return state history for the last N hours. Always 200, empty list if none."""
    try:
        points = accumulator.get_state_history(hours=hours)
    except Exception as e:
        logger.warning("get_state_history failed: %s", e)
        points = []
    with suppress(Exception):
        points = sorted(points, key=lambda x: x.get("timestamp", 0))
    return {"points": points, "interval_seconds": 3, "hours": hours, "count": len(points)}


@app.get("/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    """System health check."""
    return HealthResponse(
        ws_connected=ws_manager._public_connection is not None,
        symbols_monitored=len(settings.vital_signs.symbols),
        last_vital_signs_update=(last_vital_signs.timestamp if last_vital_signs else None),
        last_state_check=(last_state_check or None),
    )


@app.get("/symbols", response_model=SymbolsResponse)
async def get_symbols() -> SymbolsResponse:
    """Get monitored symbols."""
    return SymbolsResponse(
        symbols=settings.vital_signs.symbols,
        count=len(settings.vital_signs.symbols),
    )


def _safe_sponsor_url(url: str) -> str:
    """Return the sponsor link only when it is a safe absolute http(s) URL.

    The value comes from the operator's own environment, but a misconfigured
    variable must not be able to turn the dashboard into a script or
    open-redirect vector. Rules:
    - the URL must parse with a real scheme and a non-empty hostname;
    - scheme must be https (plain http is tolerated only for localhost and
      127.0.0.1, so local dev without TLS still works);
    - no embedded credentials (user:pass@host) and no #fragment: payment
      pages never need one, and rewriting the link could hide a mistake;
    - at most 2048 characters.
    No host allowlist on purpose: https-only already blocks MITM injection,
    and self-hosted operators may point at any donation platform.
    """
    value = (url or "").strip()
    if not value or len(value) > 2048:
        return ""
    try:
        parsed = urlparse(value)
    except ValueError:
        return ""
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme not in ("https", "http") or not host:
        return ""
    if scheme == "http" and host not in ("localhost", "127.0.0.1"):
        return ""
    if parsed.username is not None or parsed.password is not None:
        return ""
    if parsed.fragment:
        return ""
    return value


def _safe_sponsor_label(label: str) -> str:
    """Return the label only when it is a short plain string (≤ 80 chars).

    A longer label would break the footer layout; it is treated as a
    configuration mistake and rejected, like the other safe-* validators.
    """
    value = (label or "").strip()
    if not value or len(value) > 80:
        return ""
    return value


# ── BTC address validation (stdlib only, mainnet) ──────────────────────

_BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_BECH32_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
# Legacy P2PKH ("1...") and P2SH ("3...") version bytes on mainnet.
_BTC_LEGACY_VERSIONS = (0x00, 0x05)


def _sha256d(data: bytes) -> bytes:
    """Bitcoin's double-SHA256."""
    return sha256(sha256(data).digest()).digest()


def _base58check_decode(value: str) -> bytes | None:
    """Decode Base58Check text into raw bytes, or None on any bad character."""
    if not value:
        return None
    num = 0
    for ch in value:
        idx = _BASE58_ALPHABET.find(ch)
        if idx < 0:
            return None
        num = num * 58 + idx
    raw = num.to_bytes((num.bit_length() + 7) // 8, "big")
    # Every leading '1' in the text encodes one leading zero byte.
    return b"\x00" * (len(value) - len(value.lstrip("1"))) + raw


def _bech32_polymod(values: list[int]) -> int:
    generator = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    checksum = 1
    for value in values:
        top = checksum >> 25
        checksum = ((checksum & 0x1FFFFFF) << 5) ^ value
        for i in range(5):
            if (top >> i) & 1:
                checksum ^= generator[i]
    return checksum


def _bech32_hrp_expand(hrp: str) -> list[int]:
    return [ord(ch) >> 5 for ch in hrp] + [0] + [ord(ch) & 31 for ch in hrp]


def _bech32_decode(value: str) -> tuple[str, list[int]] | None:
    """Decode a bech32 string per BIP-173; returns (hrp, payload 5-bit values)."""
    # Mixed case is forbidden; only all-lower or all-upper is valid.
    if value != value.lower() and value != value.upper():
        return None
    value = value.lower()
    pos = value.rfind("1")
    if pos < 1 or pos + 7 > len(value) or len(value) > 90:
        return None
    if not all(33 <= ord(ch) <= 126 for ch in value):
        return None
    hrp, data_part = value[:pos], value[pos + 1 :]
    if not all(ch in _BECH32_CHARSET for ch in data_part):
        return None
    data = [_BECH32_CHARSET.index(ch) for ch in data_part]
    if _bech32_polymod(_bech32_hrp_expand(hrp) + data) != 1:
        return None
    return hrp, data[:-6]


def _bech32_convert_bits(data: list[int], from_bits: int, to_bits: int) -> list[int] | None:
    """Regroup 5-bit bech32 values into whole bytes (strict: no padding)."""
    acc = 0
    bits = 0
    out: list[int] = []
    max_value = (1 << to_bits) - 1
    max_acc = (1 << (from_bits + to_bits - 1)) - 1
    for value in data:
        if value < 0 or value >> from_bits:
            return None
        acc = ((acc << from_bits) | value) & max_acc
        bits += from_bits
        while bits >= to_bits:
            bits -= to_bits
            out.append((acc >> bits) & max_value)
    # Leftover bits must be fewer than a source value and all zero.
    if bits >= from_bits or (acc << (to_bits - bits)) & max_value:
        return None
    return out


def _validate_bech32_btc_address(value: str) -> bool:
    """BIP-173 SegWit v0 mainnet check: hrp 'bc', program 20 or 32 bytes."""
    decoded = _bech32_decode(value)
    if decoded is None:
        return False
    hrp, data = decoded
    if hrp != "bc":  # 'tb' (testnet) and any other hrp are rejected
        return False
    if len(data) < 2 or data[0] != 0:  # witness version 0 only
        return False
    program = _bech32_convert_bits(data[1:], 5, 8)
    return program is not None and len(program) in (20, 32)


def _safe_crypto_address(address: str) -> str:
    """Return the donation address only when it is a valid mainnet BTC address.

    Exactly two formats are accepted:
    - legacy Base58Check P2PKH (version 0x00, "1...") / P2SH (version 0x05,
      "3..."): 25 decoded bytes whose last 4 must equal the double-SHA256 of
      the first 21;
    - bech32 SegWit v0 (BIP-173): hrp "bc", valid polymod checksum, witness
      program of 20 or 32 bytes.
    Testnet ("tb1...", "m..."/"n..."), other formats, spaces and typos are
    rejected, so a misconfigured variable can never be shown as a payment
    target.
    """
    value = (address or "").strip()
    if not value or len(value) > 100:
        return ""
    if value[:3].lower() == "bc1":
        return value if _validate_bech32_btc_address(value) else ""
    decoded = _base58check_decode(value)
    if decoded is None or len(decoded) != 25:
        return ""
    if decoded[0] not in _BTC_LEGACY_VERSIONS:
        return ""
    if _sha256d(decoded[:21])[:4] != decoded[21:]:
        return ""
    return value


@app.get("/support")
async def get_support() -> dict[str, Any]:
    """Links for voluntary support (donations).

    Opt-in: every field is empty unless the deployment sets it explicitly
    (`DPE_SPONSOR_URL`, `DPE_SPONSOR_LABEL`, `DPE_CRYPTO_ADDRESS`), so a
    self-hosted instance exposes nothing and the dashboard shows no link.
    """
    return {
        "sponsor_url": _safe_sponsor_url(settings.sponsor_url),
        "sponsor_label": _safe_sponsor_label(settings.sponsor_label),
        "crypto_address": _safe_crypto_address(settings.crypto_address),
    }


async def _fetch_tickers() -> dict[str, Any]:
    """Fetch multi-symbol live tickers for BTC/ETH/SOL from Binance.

    Never raises. The payload shape (including per-symbol error entries)
    is exactly what GET /tickers returns - cached or not.
    """
    symbols = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
    out: dict[str, Any] = {}
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            for sym in symbols:
                try:
                    r = await client.get(
                        "https://fapi.binance.com/fapi/v1/ticker/24hr", params={"symbol": sym}
                    )
                    r.raise_for_status()
                    j = r.json()
                    # try premiumIndex for funding
                    funding = None
                    try:
                        rf = await client.get(
                            "https://fapi.binance.com/fapi/v1/premiumIndex", params={"symbol": sym}
                        )
                        rf.raise_for_status()
                        jf = rf.json()
                        if isinstance(jf, list) and jf:
                            jf = jf[0]
                        fr = jf.get("lastFundingRate") or jf.get("fundingRate")
                        if fr is not None:
                            funding = float(fr)
                    except Exception:
                        funding = None
                    out[sym] = {
                        "symbol": sym,
                        "price": float(j.get("lastPrice") or j.get("price") or 0),
                        "priceChangePercent": float(j.get("priceChangePercent") or 0),
                        "volume": float(j.get("volume") or 0),
                        "quoteVolume": float(j.get("quoteVolume") or 0),
                        "fundingRate": funding,
                    }
                except Exception as e:
                    logger.debug(f"tickers {sym} failed: {e}")
                    out[sym] = {
                        "symbol": sym,
                        "price": None,
                        "priceChangePercent": None,
                        "volume": None,
                        "quoteVolume": None,
                        "fundingRate": None,
                        "error": str(e),
                    }
    except Exception as e:
        logger.warning(f"get_tickers failed: {e}")
    return out


async def _get_tickers_cached() -> dict[str, Any]:
    """Return the tickers payload, refetching it at most every TTL seconds.

    Single-flight: concurrent callers share one outbound cycle. The result is
    cached unconditionally (even when Binance returned errors for every
    symbol) so an unreachable Binance is hit at most once per TTL instead of
    once per incoming request. Freshness is tracked via ``_tickers_cache_at``
    (a stored timestamp > 0) rather than dict truthiness, so an empty payload
    from a total Binance outage is still served from cache within the TTL.
    """
    global _tickers_cache, _tickers_cache_at

    now = time.monotonic()
    if _tickers_cache_at > 0 and (now - _tickers_cache_at) < _TICKERS_TTL_SECONDS:
        return _tickers_cache

    async with _tickers_lock:
        now = time.monotonic()
        if _tickers_cache_at > 0 and (now - _tickers_cache_at) < _TICKERS_TTL_SECONDS:
            return _tickers_cache
        data = await _fetch_tickers()
        _tickers_cache = data
        _tickers_cache_at = time.monotonic()
        return data


@app.get("/tickers")
async def get_tickers() -> dict[str, Any]:
    """Multi-symbol live tickers for BTC/ETH/SOL via Binance (public, no auth)."""
    return await _get_tickers_cached()


def _build_causal_history(
    accumulator: DataAccumulator,
) -> tuple[dict[str, list[float]], list[float]]:
    """Build aligned vital-sign series and their timestamps from the history.

    The series are sorted oldest first and the matching Unix-ms timestamps are
    returned, so the causal graph can work with real time windows and lags
    instead of sample indexes.
    """
    hd: dict[str, list[float]] = {
        "liquidity": [],
        "volatility": [],
        "stress": [],
        "leverage": [],
        "fear": [],
        "activity": [],
    }
    hist: list[dict[str, Any]] = []
    try:
        hist = accumulator.get_vital_signs_history(hours=1)
    except Exception as e:
        logger.warning(f"causal history fetch failed: {e}")
        hist = []

    timestamps: list[float] = []
    for p in sorted(hist, key=lambda x: x.get("timestamp", 0)):
        hd["liquidity"].append(float(p.get("liquidity_score", 50)))
        hd["volatility"].append(float(p.get("volatility_score", 50)))
        hd["stress"].append(float(p.get("stress_score", 50)))
        hd["leverage"].append(float(p.get("leverage_score", 50)))
        hd["fear"].append(float(p.get("fear_score", 50)))
        hd["activity"].append(float(p.get("activity_score", 50)))
        timestamps.append(float(p.get("timestamp", 0)))
    return hd, timestamps


@app.get("/narrative", response_model=NarrativeOutput)
async def get_narrative(
    accumulator: DataAccumulator = Depends(get_accumulator),
) -> NarrativeOutput:
    """Generate narrative from the current snapshot (last_vital_signs).

    Public, no auth. Always 200 or a 500 with a fallback narrative.
    """
    try:
        global last_vital_signs
        if last_vital_signs is None:
            try:
                await get_vital_signs(accumulator)
            except Exception as e:
                logger.warning(f"get_narrative warmup get_vital_signs failed: {e}")
        if last_vital_signs is None:
            # fallback neutral narrative without vital signs
            from dpe.models import VitalSign, VitalSignName

            def _fb(n: VitalSignName) -> VitalSign:
                return VitalSign(
                    name=n,
                    score=50,
                    label="Neutral",
                    components={},
                    metadata={"fallback": True},
                    calculated_at=time.time() * 1000,
                )

            snap = VitalSignsSnapshot(
                liquidity=_fb(VitalSignName.LIQUIDITY),
                volatility=_fb(VitalSignName.VOLATILITY),
                stress=_fb(VitalSignName.STRESS),
                leverage=_fb(VitalSignName.LEVERAGE),
                fear=_fb(VitalSignName.FEAR),
                activity=_fb(VitalSignName.ACTIVITY),
                timestamp=time.time() * 1000,
            )
            last_vital_signs = snap
        # compute composite & state
        try:
            composite = state_classifier.calculate_composite_score(
                last_vital_signs.liquidity,
                last_vital_signs.volatility,
                last_vital_signs.stress,
                last_vital_signs.leverage,
                last_vital_signs.fear,
                last_vital_signs.activity,
            )
        except Exception:
            composite = 50.0
        try:
            state = state_classifier.classify_state(composite)
        except Exception:
            state = OrganismState.HEALTHY
        # previous_state
        previous_state = None
        try:
            if state_classifier._state_history:
                previous_state = state_classifier._state_history[-1].from_state
            elif state_classifier._current_state != state:
                previous_state = state_classifier._current_state
        except Exception:
            previous_state = None
        # causal edges optional
        causal_edges = None
        if calculate_causal_edges is not None:
            try:
                hd, hist_ts = _build_causal_history(accumulator)
                causal_edges = calculate_causal_edges(hd, window_seconds=300, timestamps=hist_ts)
            except Exception as e:
                logger.debug(f"narrative causal edges failed: {e}")
                causal_edges = None
        if generate_narrative is None:
            raise RuntimeError("narrative module unavailable")
        narrative = generate_narrative(
            state,
            composite,
            last_vital_signs,
            previous_state=previous_state,
            causal_edges=causal_edges,
        )
        return narrative
    except Exception as e:
        logger.warning(f"get_narrative failed: {e}")
        # fallback: still return NarrativeOutput 200 to keep dashboard alive
        try:
            from dpe.models import VitalSign, VitalSignName

            # attempt minimal narrative fallback without generate_narrative
            if generate_narrative is not None and last_vital_signs is not None:
                # try again with minimal args
                fallback_state = OrganismState.HEALTHY
                try:
                    fallback_state = state_classifier.classify_state(50)
                except Exception:
                    logger.debug("state classification failed in the narrative fallback")
                return generate_narrative(
                    fallback_state,
                    50,
                    last_vital_signs,
                    previous_state=None,
                    causal_edges=None,
                )
        except Exception as fallback_error:
            logger.warning(f"narrative fallback failed: {fallback_error}")
        raise HTTPException(status_code=500, detail=f"narrative generation failed: {e}") from e


@app.get("/causal_graph", response_model=CausalGraphSnapshot)
async def get_causal_graph(
    accumulator: DataAccumulator = Depends(get_accumulator),
) -> CausalGraphSnapshot:
    """Return causal graph snapshot via calculate_causal_edges from the history. Always 200."""
    try:
        if calculate_causal_edges is None:
            return CausalGraphSnapshot(edges=[], strongest_causes=[], timestamp=time.time() * 1000)
        hd, hist_ts = _build_causal_history(accumulator)
        edges = []
        try:
            edges = calculate_causal_edges(hd, window_seconds=300, timestamps=hist_ts)
        except Exception as e:
            logger.warning(f"calculate_causal_edges failed: {e}")
            edges = []
        strongest = (
            sorted(edges, key=lambda e: abs(e.correlation), reverse=True)[:3] if edges else []
        )
        return CausalGraphSnapshot(
            edges=edges, strongest_causes=strongest, timestamp=time.time() * 1000
        )
    except Exception as e:
        logger.warning(f"get_causal_graph failed: {e}")
        return CausalGraphSnapshot(edges=[], strongest_causes=[], timestamp=time.time() * 1000)


# ── Alerts Endpoints ───────────────────────────────────────────────────────


@app.get("/alerts", response_model=list[AlertEventPublic])
async def get_alerts(
    limit: int = Query(default=50, ge=1, le=500),
    since: float | None = Query(default=None),
    severity: AlertSeverity | None = Query(default=None),
) -> list[AlertEventPublic]:
    """List recent AlertEvent with optional filters (webhook_url redacted)."""
    history = alert_manager.get_history(limit=limit, since=since, severity=severity)
    return [_to_public(e) for e in history]


@app.post("/alerts/test", response_model=AlertEventPublic)
async def post_alerts_test(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> AlertEventPublic:
    """Dispatch a test alert (never blocks, delivered async).

    Auth rules:
    - if `DPE_API_KEY` is configured, the `X-API-Key` header must match;
    - in production the endpoint is disabled unless a key is configured;
    - outside production without a key the endpoint stays open (MVP/dev).
    """
    # API-key gate for POST (F-01): if api_key configured, enforce
    if settings.api_key:
        if not x_api_key or not secrets.compare_digest(x_api_key, settings.api_key):
            raise HTTPException(status_code=401, detail="invalid api key")
    elif settings.env == "production":
        # Never expose an unauthenticated POST endpoint in production.
        raise HTTPException(
            status_code=503,
            detail="alerts test endpoint is disabled: DPE_API_KEY is not configured",
        )
    now_ms = time.time() * 1000
    # Use current state/composite if available, otherwise defaults
    state = OrganismState.HEALTHY
    composite = 50.0
    vital_dict: dict[str, float] = {}
    if last_vital_signs is not None:
        try:
            composite = state_classifier.calculate_composite_score(
                last_vital_signs.liquidity,
                last_vital_signs.volatility,
                last_vital_signs.stress,
                last_vital_signs.leverage,
                last_vital_signs.fear,
                last_vital_signs.activity,
            )
            state = state_classifier.classify_state(composite)
            vital_dict = {k.value: float(v) for k, v in last_vital_signs.scores.items()}
        except Exception:
            pass

    # Build rich title/message with drivers/recommendation when vital signs available
    def _fallback_recommendation(state: OrganismState) -> str:
        return "Continue monitoring."

    _alert_reco: Callable[[OrganismState], str] = _fallback_recommendation
    try:
        from dpe.alerts.manager import _recommendation as _manager_reco

        _alert_reco = _manager_reco
    except Exception:
        logger.warning("alert recommendation helper unavailable, using the fallback")
    title = "Test Alert"
    message = "This is a test alert dispatched via POST /alerts/test"
    if last_vital_signs is not None and vital_dict:
        try:
            # Build drivers from snapshot
            _vbn = {
                "liquidity": last_vital_signs.liquidity,
                "volatility": last_vital_signs.volatility,
                "stress": last_vital_signs.stress,
                "leverage": last_vital_signs.leverage,
                "fear": last_vital_signs.fear,
                "activity": last_vital_signs.activity,
            }
            _risk = []
            for _k, _vs in _vbn.items():
                _sc = float(_vs.score)
                if _sc > 60:
                    _risk.append((_k, _vs, _sc))
            _risk.sort(key=lambda t: t[2], reverse=True)
            _emoji_map = {
                OrganismState.HEALTHY: "🟢",
                OrganismState.TENSION: "🟡",
                OrganismState.STRESS: "🟠",
                OrganismState.ACUTE_SHOCK: "🔴",
            }
            _emoji = _emoji_map.get(state, "⚠️")
            if _risk:
                _drv = ", ".join([f"{k} {int(vs.score)} ({vs.label})" for k, vs, _ in _risk[:3]])
            else:
                _drv = f"composite {composite:.0f}"
            title = f"{_emoji} {state.value} — {_drv} — Test Alert"
            # Rich message
            _lines = [
                f"Test alert dispatched via POST /alerts/test — Organism in {state.value} "
                f"(composite {composite:.1f})"
            ]
            if _risk:
                _lines.append(f"Drivers ({len(_risk)} elevated):")
                for _k, _vs, _ in _risk[:3]:
                    _comp = _vs.components or {}
                    _cstr = ""
                    if _k == "volatility" and "realized_vol_pct" in _comp:
                        _cstr = f" — realized {_comp['realized_vol_pct']:.2f}%/min"
                    elif _k == "fear" and "fear_greed_value" in _comp:
                        _cstr = f" — F&G={int(float(_comp['fear_greed_value']))}"
                    elif _k == "liquidity" and "spread_pct" in _comp:
                        _cstr = f" — spread {_comp['spread_pct']}%"
                    _lines.append(f"  • {_k} {int(_vs.score)} ({_vs.label}){_cstr}")
            else:
                _lines.append(
                    "Vitals: "
                    + ", ".join(
                        [f"{kk} {int(v)} ({_vbn[kk].label})" for kk, v in vital_dict.items()]
                    )
                )
            _lines.append(f"Recommendation: {_alert_reco(state)}")
            _lines.append(f"Vitals snapshot: {vital_dict}")
            message = "\n".join(_lines)
        except Exception:
            pass

    alert = AlertEvent(
        alert_id=str(uuid.uuid4()),
        rule_id="test",
        severity=AlertSeverity.INFO,
        title=title,
        message=message,
        state=state,
        composite_score=composite,
        vital_signs=vital_dict,
        dispatched_at=now_ms,
        webhook_url=settings.alerts.webhook_url,
        delivered=False,
    )
    # Store in history for GET /alerts
    alert_manager._history.append(alert)
    if len(alert_manager._history) > alert_manager._max_history:
        alert_manager._history = alert_manager._history[-alert_manager._max_history :]
    # Dispatch async without blocking response
    asyncio.create_task(alert_manager.dispatch(alert))
    return _to_public(alert)


# ── WebSocket Endpoint ─────────────────────────────────────────────────────


_WS_MAX_CONNECTIONS = 200
_WS_MAX_PER_IP = 5
_WS_SEND_TIMEOUT_SECONDS = 5.0
_ws_connections: set[WebSocket] = set()
_ws_connections_by_key: dict[str, set[WebSocket]] = {}


def _ws_origin_allowed(websocket: WebSocket) -> bool:
    """Same-origin check for the WebSocket handshake (W-1).

    Browser clients always send Origin; non-browser clients without one and
    cross-site pages are rejected. Default ports are normalized so that
    ``https://example.com`` matches a bare ``example.com`` Host header.
    """
    origin = websocket.headers.get("origin", "")
    host_header = websocket.headers.get("host", "")
    if not origin or not host_header:
        return False
    try:
        parsed = urlparse(origin)
        if parsed.scheme not in ("http", "https"):
            return False
        host_parsed = urlparse(f"//{host_header}")
        origin_host = (parsed.hostname or "").lower()
        host_host = (host_parsed.hostname or "").lower()
        if not origin_host or origin_host != host_host:
            return False

        def _effective_port(scheme: str, port: int | None) -> int:
            if port is not None:
                return port
            return 443 if scheme in ("https", "wss") else 80

        return _effective_port(parsed.scheme, parsed.port) == _effective_port(
            parsed.scheme, host_parsed.port
        )
    except Exception:
        return False


async def _ws_send_json(websocket: WebSocket, payload: Any) -> bool:
    """Send one message, giving up on a client that does not drain."""
    try:
        await asyncio.wait_for(websocket.send_json(payload), timeout=_WS_SEND_TIMEOUT_SECONDS)
    except TimeoutError:
        return False
    return True


@app.websocket("/ws/vital_signs")
async def websocket_vital_signs(websocket: WebSocket) -> None:
    """WebSocket endpoint for real-time vital signs."""
    if not _ws_origin_allowed(websocket):
        await websocket.close(code=1008, reason="origin not allowed")
        return
    client_key = rate_limiter.client_key(websocket.scope)
    # Check-and-register with no await in between, so concurrent handshakes
    # cannot race past the caps inside this event loop.
    if (
        len(_ws_connections) >= _WS_MAX_CONNECTIONS
        or len(_ws_connections_by_key.get(client_key, ())) >= _WS_MAX_PER_IP
    ):
        await websocket.close(code=1013, reason="too many connections")
        return
    _ws_connections.add(websocket)
    _ws_connections_by_key.setdefault(client_key, set()).add(websocket)
    try:
        await websocket.accept()
        while True:
            # Send vital signs data periodically
            if last_vital_signs:
                payload = {
                    "type": "vital_signs",
                    "data": {
                        "liquidity": {
                            "name": last_vital_signs.liquidity.name,
                            "score": last_vital_signs.liquidity.score,
                            "label": last_vital_signs.liquidity.label,
                        },
                        "volatility": {
                            "name": last_vital_signs.volatility.name,
                            "score": last_vital_signs.volatility.score,
                            "label": last_vital_signs.volatility.label,
                        },
                        "stress": {
                            "name": last_vital_signs.stress.name,
                            "score": last_vital_signs.stress.score,
                            "label": last_vital_signs.stress.label,
                        },
                        "leverage": {
                            "name": last_vital_signs.leverage.name,
                            "score": last_vital_signs.leverage.score,
                            "label": last_vital_signs.leverage.label,
                        },
                        "fear": {
                            "name": last_vital_signs.fear.name,
                            "score": last_vital_signs.fear.score,
                            "label": last_vital_signs.fear.label,
                        },
                        "activity": {
                            "name": last_vital_signs.activity.name,
                            "score": last_vital_signs.activity.score,
                            "label": last_vital_signs.activity.label,
                        },
                    },
                    "timestamp": last_vital_signs.timestamp,
                }
            else:
                payload = {"type": "heartbeat", "timestamp": datetime.now().timestamp() * 1000}
            if not await _ws_send_json(websocket, payload):
                logger.warning("websocket client send timed out; disconnecting")
                break
            await asyncio.sleep(1)  # Update every second
    except WebSocketDisconnect:
        logger.info("WebSocket client disconnected")
    finally:
        _ws_connections.discard(websocket)
        peers = _ws_connections_by_key.get(client_key)
        if peers is not None:
            peers.discard(websocket)
            if not peers:
                del _ws_connections_by_key[client_key]


# ── Dashboard ───────────────────────────────────────────────────────────────


@app.get("/", response_class=HTMLResponse)
async def dashboard() -> HTMLResponse:
    """Serve the dashboard HTML page."""
    dashboard_path = _STATIC_DIR / "dashboard.html"
    if dashboard_path.exists():
        return HTMLResponse(content=dashboard_path.read_text(encoding="utf-8"))
    return HTMLResponse(
        content="<h1>Dashboard not found</h1><p>Run from project root</p>", status_code=404
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
