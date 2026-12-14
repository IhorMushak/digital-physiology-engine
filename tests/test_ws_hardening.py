"""Tests for the W-1 WebSocket hardening slice.

Origin enforcement (same-origin only), global/per-IP connection caps with
distinct close codes, the send-timeout for slow clients, and the dashboard
reconnect backoff markers.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import dpe.api.main as api_main
from dpe.api.main import app

_ORIGIN = {"Origin": "http://testserver"}


def _client() -> TestClient:
    return TestClient(app)


def test_ws_missing_origin_rejected_1008():
    client = _client()
    with pytest.raises(WebSocketDisconnect) as exc, client.websocket_connect("/ws/vital_signs"):
        pass
    assert exc.value.code == 1008


def test_ws_foreign_origin_rejected_1008():
    client = _client()
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect("/ws/vital_signs", headers={"Origin": "https://evil.example"}),
    ):
        pass
    assert exc.value.code == 1008


def test_ws_same_origin_accepted_and_receives():
    client = _client()
    with client.websocket_connect("/ws/vital_signs", headers=_ORIGIN) as ws:
        msg = ws.receive_json()
        assert msg["type"] in ("vital_signs", "heartbeat")


def test_ws_per_ip_cap_rejects_with_1013(monkeypatch):
    monkeypatch.setattr(api_main, "_WS_MAX_PER_IP", 2)
    client = _client()
    with (
        client.websocket_connect("/ws/vital_signs", headers=_ORIGIN),
        client.websocket_connect("/ws/vital_signs", headers=_ORIGIN),
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect("/ws/vital_signs", headers=_ORIGIN),
    ):
        pass
    assert exc.value.code == 1013
    # Slots were released on disconnect: a fresh connection fits again.
    with client.websocket_connect("/ws/vital_signs", headers=_ORIGIN) as ws:
        assert ws.receive_json()["type"] in ("vital_signs", "heartbeat")
    assert api_main._ws_connections == set()


def test_ws_global_cap_rejects_with_1013(monkeypatch):
    monkeypatch.setattr(api_main, "_WS_MAX_CONNECTIONS", 2)
    monkeypatch.setattr(api_main, "_WS_MAX_PER_IP", 10)
    client = _client()
    with (
        client.websocket_connect("/ws/vital_signs", headers=_ORIGIN),
        client.websocket_connect("/ws/vital_signs", headers=_ORIGIN),
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect("/ws/vital_signs", headers=_ORIGIN),
    ):
        pass
    assert exc.value.code == 1013
    assert api_main._ws_connections == set()


async def test_ws_send_json_times_out_on_slow_client(monkeypatch):
    monkeypatch.setattr(api_main, "_WS_SEND_TIMEOUT_SECONDS", 0.01)

    class _SlowWs:
        async def send_json(self, payload: object) -> None:
            import asyncio

            await asyncio.sleep(10)

    assert await api_main._ws_send_json(_SlowWs(), {"x": 1}) is False


async def test_ws_send_json_fast_client_ok():
    sent: list[object] = []

    class _FastWs:
        async def send_json(self, payload: object) -> None:
            sent.append(payload)

    assert await api_main._ws_send_json(_FastWs(), {"x": 1}) is True
    assert sent == [{"x": 1}]


def test_dashboard_reconnect_uses_exponential_backoff():
    html = (Path(__file__).resolve().parent.parent / "static" / "dashboard.html").read_text(
        encoding="utf-8"
    )
    assert "wsReconnectDelay" in html
    assert "Math.min(wsReconnectDelay * 2, 30000)" in html
    assert "wsReconnectDelay = 3000" in html  # reset on successful open
