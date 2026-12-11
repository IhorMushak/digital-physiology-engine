"""Tests for the background ingestion cycle.

The cycle is the single writer of `vital_signs_history` and `state_history`:
the history of a running instance must grow without any external HTTP
request, and the REST endpoints must not write the same rows a second time.
"""

import asyncio
import sqlite3

import pytest
from fastapi.testclient import TestClient

import dpe.api.main as api_main
from dpe.api.main import app, get_accumulator
from dpe.ingestion.accumulator import DataAccumulator
from dpe.models import OrganismState
from dpe.state_machine.classifier import StateClassifier

_STATES = {"HEALTHY", "TENSION", "STRESS", "ACUTE_SHOCK"}


def _fake_live_snapshot() -> dict:
    """A deterministic Binance-shaped snapshot (no network access)."""
    return {
        "klines": [
            [
                1_700_000_000_000 + i * 60_000,  # open time
                "100.0",  # open
                "101.0",  # high
                "99.0",  # low
                "100.5",  # close
                "10.0",  # volume
                1_700_000_059_999,  # close time
                "1005.0",  # quote asset volume
                50,  # number of trades
                "0.0",
                "0.0",
                "0.0",
            ]
            for i in range(20)
        ],
        "ticker": {"quoteVolume": 1_000_000.0, "count": 100_000},
        "depth": {"bids": [["100.4", "2.0"]], "asks": [["100.6", "2.0"]]},
        "fear_greed": {"value": 45, "classification": "Fear"},
        "open_interest": 1000.0,
        "funding_rate": 0.0001,
    }


@pytest.fixture
def acc(tmp_path):
    """A real accumulator on a real SQLite file."""
    accumulator = DataAccumulator(db_path=str(tmp_path / "background.db"))
    yield accumulator
    accumulator.close()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """The tests must never touch the network."""
    calls: list[str] = []

    async def fake_fetch(symbol: str = "BTCUSDT") -> dict:
        calls.append(symbol)
        return _fake_live_snapshot()

    monkeypatch.setattr(api_main, "_fetch_live_snapshot", fake_fetch)
    monkeypatch.setattr(api_main, "_live_snapshot_cache", {})
    monkeypatch.setattr(api_main, "_live_snapshot_cache_at", 0.0)
    return calls


@pytest.fixture(autouse=True)
def reset_globals():
    """Every test starts with a clean classifier and no cached snapshot."""
    api_main.state_classifier = StateClassifier()
    api_main.last_vital_signs = None
    api_main.last_state_check = 0
    yield
    api_main.state_classifier = StateClassifier()
    api_main.last_vital_signs = None
    api_main.last_state_check = 0


async def test_background_cycle_writes_history_without_external_requests(acc, monkeypatch):
    """One cycle stores a vital-signs sample and a state transition."""
    monkeypatch.setattr(api_main, "_resolve_accumulator", lambda: acc)

    await api_main._run_background_ingestion()

    vital = acc.get_vital_signs_history(hours=1)
    states = acc.get_state_history(hours=1)
    assert len(vital) == 1
    assert len(states) == 1
    assert vital[0]["composite_score"] > 0
    assert vital[0]["overall_state"] in _STATES
    assert states[0]["new_state"] in _STATES
    assert states[0]["timestamp"] == vital[0]["timestamp"]

    # The rows really sit in the SQLite file on disk.
    with sqlite3.connect(str(acc.db_path)) as db:
        assert db.execute("SELECT COUNT(*) FROM vital_signs_history").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM state_history").fetchone()[0] == 1


async def test_background_loop_stores_one_sample_per_cycle(acc, monkeypatch):
    """The loop keeps writing, one sample per cycle."""
    monkeypatch.setattr(api_main, "_resolve_accumulator", lambda: acc)

    cycles = 0

    async def fake_sleep(seconds: float) -> None:
        nonlocal cycles
        cycles += 1
        # A real (short) sleep keeps the millisecond timestamps distinct.
        await asyncio.sleep(0.01)
        if cycles >= 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(api_main, "_sleep", fake_sleep)

    await api_main._background_ingestion_loop()

    assert cycles == 2
    assert len(acc.get_vital_signs_history(hours=1)) == 2
    assert len(acc.get_state_history(hours=1)) == 2


async def test_background_cycle_honours_the_accumulator_override(acc):
    """The cycle writes into the overridden database, not the production one."""
    app.dependency_overrides[get_accumulator] = lambda: acc
    try:
        await api_main._run_background_ingestion()
    finally:
        app.dependency_overrides.clear()

    assert len(acc.get_vital_signs_history(hours=1)) == 1
    assert len(acc.get_state_history(hours=1)) == 1


async def test_history_write_is_idempotent(acc, monkeypatch):
    """The same sample stored twice must not duplicate rows."""
    monkeypatch.setattr(api_main, "_resolve_accumulator", lambda: acc)

    await api_main._run_background_ingestion()
    snapshot = api_main.last_vital_signs
    assert snapshot is not None
    composite, state = api_main._classify_snapshot(snapshot)
    api_main._persist_history(acc, snapshot, composite, state)

    assert len(acc.get_vital_signs_history(hours=1)) == 1
    assert len(acc.get_state_history(hours=1)) == 1


async def test_rest_endpoints_do_not_write_history(acc, monkeypatch):
    """The endpoints serve values, the background cycle owns the history."""

    async def _no_background() -> None:
        return None

    monkeypatch.setattr(api_main, "_background_ingestion_loop", _no_background)
    app.dependency_overrides[get_accumulator] = lambda: acc
    try:
        with TestClient(app) as client:
            assert client.get("/vital_signs").status_code == 200
            assert client.get("/state").status_code == 200
    finally:
        app.dependency_overrides.clear()

    assert acc.get_vital_signs_history(hours=1) == []
    assert acc.get_state_history(hours=1) == []


async def test_history_endpoints_serve_background_samples(acc, monkeypatch):
    """A sample written by the cycle is served by the history endpoints."""

    async def _no_background() -> None:
        return None

    monkeypatch.setattr(api_main, "_background_ingestion_loop", _no_background)
    monkeypatch.setattr(api_main, "_resolve_accumulator", lambda: acc)
    await api_main._run_background_ingestion()

    app.dependency_overrides[get_accumulator] = lambda: acc
    try:
        with TestClient(app) as client:
            vital = client.get("/vital_signs/history?hours=1")
            states = client.get("/state/history?hours=1")
    finally:
        app.dependency_overrides.clear()

    assert vital.status_code == 200
    assert vital.json()["count"] == 1
    assert vital.json()["points"][0]["overall_state"] in _STATES
    assert states.status_code == 200
    assert states.json()["count"] == 1
    assert states.json()["points"][0]["new_state"] in _STATES


async def test_background_cycle_stores_open_interest(acc, monkeypatch):
    """Each cycle records the snapshot open interest for the next cycles."""
    monkeypatch.setattr(api_main, "_resolve_accumulator", lambda: acc)

    await api_main._run_background_ingestion()
    history = acc.get_open_interest_history("btcusdt", hours=1)
    assert len(history) == 1
    assert history[0]["symbol"] == "btcusdt"
    assert history[0]["open_interest"] == 1000.0

    # A short real sleep keeps the next snapshot timestamp distinct.
    await asyncio.sleep(0.01)
    await api_main._run_background_ingestion()
    assert len(acc.get_open_interest_history("btcusdt", hours=1)) == 2


async def test_background_cycle_evaluates_alerts(acc, monkeypatch):
    """The cycle checks alerts itself, with the persisted state/composite."""

    class _FakeAlertManager:
        def __init__(self) -> None:
            self.check_calls: list[tuple] = []
            self.dispatched: list[object] = []

        def check(self, state, composite, snapshot):
            self.check_calls.append((state, composite, snapshot))
            return ["alert-1"]

        async def dispatch(self, alert):
            self.dispatched.append(alert)
            return alert

    fake = _FakeAlertManager()
    monkeypatch.setattr(api_main, "alert_manager", fake)
    monkeypatch.setattr(api_main, "_resolve_accumulator", lambda: acc)

    await api_main._run_background_ingestion()
    # Let the scheduled dispatch task run.
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    assert len(fake.check_calls) == 1
    state, composite, snapshot = fake.check_calls[0]
    persisted = acc.get_vital_signs_history(hours=1)
    assert len(persisted) == 1
    assert state.value == persisted[0]["overall_state"]
    assert composite == pytest.approx(persisted[0]["composite_score"])
    assert snapshot is api_main.last_vital_signs
    assert fake.dispatched == ["alert-1"]


async def test_background_alert_failure_does_not_break_cycle(acc, monkeypatch):
    """A failing alert check is logged, the sample is still persisted."""

    class _RaisingAlertManager:
        def check(self, state, composite, snapshot):
            raise RuntimeError("alerts unavailable")

    monkeypatch.setattr(api_main, "alert_manager", _RaisingAlertManager())
    monkeypatch.setattr(api_main, "_resolve_accumulator", lambda: acc)

    await api_main._run_background_ingestion()

    assert len(acc.get_vital_signs_history(hours=1)) == 1
    assert len(acc.get_state_history(hours=1)) == 1


class _NoAlerts:
    """Alert manager stand-in that never fires (records check calls)."""

    def __init__(self) -> None:
        self.check_calls: list[tuple] = []

    def check(self, state, composite, snapshot):
        self.check_calls.append((state, composite, snapshot))
        return []

    async def dispatch(self, alert):
        return alert


async def test_state_endpoint_serves_the_gated_history_state(acc, monkeypatch):
    """GET /state reports the gated state from the cycle/history, not the
    direct classification of the same snapshot."""

    async def _no_background() -> None:
        return None

    fake_alerts = _NoAlerts()
    monkeypatch.setattr(api_main, "alert_manager", fake_alerts)
    monkeypatch.setattr(api_main, "_background_ingestion_loop", _no_background)
    monkeypatch.setattr(api_main, "_resolve_accumulator", lambda: acc)

    # Simulate a previously gated STRESS: the fresh sample classifies directly
    # one level lower, but the recovery is gated (dwell + consecutive), so the
    # cycle keeps STRESS and persists it.
    api_main.state_classifier._current_state = OrganismState.STRESS
    await api_main._run_background_ingestion()

    persisted = acc.get_vital_signs_history(hours=1)[0]
    _composite, direct_state = api_main._classify_snapshot(api_main.last_vital_signs)
    assert direct_state.value != persisted["overall_state"]  # sanity: paths differ

    app.dependency_overrides[get_accumulator] = lambda: acc
    try:
        with TestClient(app) as client:
            resp = client.get("/state")
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 200
    assert resp.json()["state"] == persisted["overall_state"]
    assert resp.json()["composite_score"] == pytest.approx(persisted["composite_score"])
    # The alert check on /state saw the same gated state as the cycle did.
    assert {call[0].value for call in fake_alerts.check_calls} == {persisted["overall_state"]}


async def test_rest_polling_does_not_advance_the_recovery_gate(acc, monkeypatch):
    """Only the background cycle moves the dwell counters; REST polling is
    read-only and must not let a recovery slip through."""

    async def _no_background() -> None:
        return None

    monkeypatch.setattr(api_main, "alert_manager", _NoAlerts())
    monkeypatch.setattr(api_main, "_background_ingestion_loop", _no_background)
    monkeypatch.setattr(api_main, "_resolve_accumulator", lambda: acc)

    api_main.state_classifier._current_state = OrganismState.STRESS
    await api_main._run_background_ingestion()  # gated STRESS, recovery pending 1/2
    assert api_main.state_classifier._pending_count == 1

    app.dependency_overrides[get_accumulator] = lambda: acc
    try:
        with TestClient(app) as client:
            for _ in range(5):
                state_resp = client.get("/state")
                assert state_resp.status_code == 200
                assert state_resp.json()["state"] == "STRESS"
                assert client.get("/vital_signs").status_code == 200
    finally:
        app.dependency_overrides.clear()

    # REST polling left the gate untouched: the recovery is still pending and
    # the dwell clock was not advanced by the requests.
    assert api_main.state_classifier._pending_count == 1
    assert api_main.state_classifier.get_state_info()["time_in_current_state_seconds"] < 60

    # The next cycle alone still cannot recover (dwell not elapsed).
    await api_main._run_background_ingestion()
    # get_vital_signs_history returns the newest sample first.
    assert acc.get_vital_signs_history(hours=1)[0]["overall_state"] == "STRESS"

    # Once the state was held long enough, the cycle applies the recovery.
    api_main.state_classifier._time_in_current_state = 120.0
    await api_main._run_background_ingestion()
    assert acc.get_vital_signs_history(hours=1)[0]["overall_state"] == "TENSION"
