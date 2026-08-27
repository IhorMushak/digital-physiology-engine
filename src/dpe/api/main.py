"""FastAPI application for the Digital Physiology Engine.

Exposes:
- REST API: /vital_signs, /state, /health, /symbols
- WebSocket: Real-time vital signs stream
- Dashboard: HTML page with Chart.js visualization
"""

import asyncio
import logging
import time
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from dpe.alerts.manager import manager as alert_manager
from dpe.config import settings
from dpe.ingestion.accumulator import DataAccumulator
from dpe.ingestion.pipeline import ws_manager
from dpe.models import AlertEvent, AlertSeverity, OrganismState, VitalSignsSnapshot
from dpe.state_machine.classifier import StateClassifier
from dpe.vital_signs import (
    VitalSign,  # Add this
    calculate_activity_vital_sign,
    calculate_fear_vital_sign,
    calculate_liquidity_vital_sign,
    calculate_stress_vital_sign,
    calculate_volatility_vital_sign,
)

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_STATIC_DIR = _PROJECT_ROOT / "static"
_STATIC_DIR.mkdir(parents=True, exist_ok=True)

# Create FastAPI app
app = FastAPI(
    title="digital-physiology-engine",
    description="AI Market Intelligence System - monitors financial markets as living organisms",
    version="0.1.0",
)

# Mount static files for dashboard if directory exists
if _STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

# Dependency: get accumulator
def get_accumulator() -> DataAccumulator:
    return DataAccumulator(db_path=settings.db_path)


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
async def get_vital_signs(accumulator: DataAccumulator = Depends(get_accumulator)):
    """Get current vital signs for all monitored symbols."""
    global last_vital_signs

    # Calculate vital signs from recent data
    # For MVP, use the calculators with placeholder data
    # In production, this would use actual market data from the accumulator

    # Get recent liquidations and OI from accumulator
    liquidations = accumulator.get_liquidations_recent("btcusdt", minutes=5)
    recent_klines = accumulator.get_recent_klines("btcusdt", "1m", hours=1)

    # Defensive calculation - each vital sign falls back to 50 on error
    from dpe.models import VitalSignName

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
        liquidity = calculate_liquidity_vital_sign(
            order_book_snapshot=None,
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
        stress = calculate_stress_vital_sign(
            accumulator=accumulator,
            recent_liquidations=liquidations,
            recent_open_interest={"total_oi": 1000000, "previous_oi": 1100000},
        )
    except Exception as e:
        logger.warning(f"stress calc failed: {e}")
        stress = _fallback(VitalSignName.STRESS)

    try:
        fear = calculate_fear_vital_sign()
    except Exception as e:
        logger.warning(f"fear calc failed: {e}")
        fear = _fallback(VitalSignName.FEAR)

    try:
        activity = calculate_activity_vital_sign(
            recent_trades=liquidations,
            recent_klines=recent_klines,
        )
    except Exception as e:
        logger.warning(f"activity calc failed: {e}")
        activity = _fallback(VitalSignName.ACTIVITY)

    from dpe.models import VitalSignName

    # Leverage placeholder - neutral for MVP
    leverage = VitalSign(
        name=VitalSignName.LEVERAGE,
        score=50,
        label="Neutral",
        components={},
        metadata={"note": "placeholder - funding rate integration pending"},
        calculated_at=datetime.now().timestamp() * 1000,
    )

    # Create snapshot
    snapshot = VitalSignsSnapshot(
        liquidity=liquidity,
        volatility=volatility,
        stress=stress,
        leverage=leverage,
        fear=fear,
        activity=activity,
        timestamp=datetime.now().timestamp() * 1000,
    )

    last_vital_signs = snapshot

    # Integrate AlertManager: evaluate rules without blocking response
    try:
        composite_for_alert = state_classifier.calculate_composite_score(
            snapshot.liquidity,
            snapshot.volatility,
            snapshot.stress,
            snapshot.leverage,
            snapshot.fear,
            snapshot.activity,
        )
        state_for_alert = state_classifier.classify_state(composite_for_alert)
        alerts = alert_manager.check(state_for_alert, composite_for_alert, snapshot)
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
async def get_state(accumulator: DataAccumulator = Depends(get_accumulator)):
    """Get current organism state classification."""
    global last_vital_signs

    if last_vital_signs is None:
        # Calculate vital signs first
        await get_vital_signs(accumulator)

    # Calculate composite score and classify state
    composite = state_classifier.calculate_composite_score(
        last_vital_signs.liquidity,
        last_vital_signs.volatility,
        last_vital_signs.stress,
        last_vital_signs.leverage,
        last_vital_signs.fear,
        last_vital_signs.activity,
    )

    new_state = state_classifier.classify_state(composite)

    # Get state info
    state_info = state_classifier.get_state_info()

    # Integrate AlertManager: evaluate and dispatch async without blocking
    try:
        if last_vital_signs is not None:
            alerts = alert_manager.check(new_state, composite, last_vital_signs)
            for _alert in alerts:
                asyncio.create_task(alert_manager.dispatch(_alert))
    except Exception as e:
        logger.warning("alert check failed in get_state: %s", e)

    return StateResponse(
        state=new_state,
        composite_score=composite,
        time_in_state=state_info["time_in_current_state_seconds"],
        timestamp=datetime.now().timestamp() * 1000,
    )


@app.get("/health", response_model=HealthResponse)
async def health_check():
    """System health check."""
    return HealthResponse(
        ws_connected=ws_manager._public_connection is not None,
        symbols_monitored=len(settings.vital_signs.symbols),
    )


@app.get("/symbols", response_model=SymbolsResponse)
async def get_symbols():
    """Get monitored symbols."""
    return SymbolsResponse(
        symbols=settings.vital_signs.symbols,
        count=len(settings.vital_signs.symbols),
    )


# ── Alerts Endpoints ───────────────────────────────────────────────────────


@app.get("/alerts", response_model=list[AlertEventPublic])
async def get_alerts(
    limit: int = Query(default=50, ge=1, le=500),
    since: float | None = Query(default=None),
    severity: AlertSeverity | None = Query(default=None),
):
    """List recent AlertEvent with optional filters (webhook_url redacted)."""
    history = alert_manager.get_history(limit=limit, since=since, severity=severity)
    return [_to_public(e) for e in history]


@app.post("/alerts/test", response_model=AlertEventPublic)
async def post_alerts_test(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
):
    """Dispatch a test alert (never blocks, delivered async).

    MVP dev: no auth if settings.api_key == "".
    If api_key is set, require X-API-Key header to match.
    Documented as intentional for MVP; POST is gated minimally to limit amplification (F-01).
    """
    # API-key gate for POST (F-01): if api_key configured, enforce
    if settings.api_key:
        if x_api_key != settings.api_key:
            raise HTTPException(status_code=401, detail="invalid api key")
    # Also optionally enforce in production even if api_key empty? Keep dev-friendly: allow if api_key empty.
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

    alert = AlertEvent(
        alert_id=str(uuid.uuid4()),
        rule_id="test",
        severity=AlertSeverity.INFO,
        title="Test Alert",
        message="This is a test alert dispatched via POST /alerts/test",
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

@app.websocket("/ws/vital_signs")
async def websocket_vital_signs(websocket: WebSocket):
    """WebSocket endpoint for real-time vital signs."""
    await websocket.accept()
    try:
        while True:
            # Send vital signs data periodically
            if last_vital_signs:
                await websocket.send_json({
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
                })
            else:
                await websocket.send_json({"type": "heartbeat", "timestamp": datetime.now().timestamp() * 1000})
            await asyncio.sleep(1)  # Update every second
    except WebSocketDisconnect:
        logger.info("WebSocket client disconnected")


# ── Dashboard ───────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def dashboard():
    """Serve the dashboard HTML page."""
    dashboard_path = _STATIC_DIR / "dashboard.html"
    if dashboard_path.exists():
        return HTMLResponse(content=dashboard_path.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>Dashboard not found</h1><p>Run from project root</p>", status_code=404)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)