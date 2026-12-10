"""Tests for the ingestion pipeline."""

import sqlite3
import time

import pytest

from dpe.ingestion.pipeline import IngestionPipeline, pipeline


class TestIngestionPipeline:
    def test_module_instance_is_lazy(self):
        """Importing the module must not open a database connection."""
        assert pipeline._accumulator is None

    def test_accumulator_is_created_on_first_use(self, tmp_path, monkeypatch):
        monkeypatch.setattr("dpe.ingestion.accumulator.settings.db_path", str(tmp_path / "p.db"))
        pipe = IngestionPipeline()
        assert pipe._accumulator is None
        acc = pipe.accumulator
        try:
            assert pipe.accumulator is acc
            assert pipe._accumulator is acc
        finally:
            pipe._accumulator = None
            acc.close()

    async def test_rest_poll_uses_the_configured_symbols(self, tmp_path, monkeypatch):
        """The poll loop must use the symbols from the configuration.

        It used to read `ws_manager.vital_signs_config`, an attribute the
        WebSocket manager never had - the loop died with an AttributeError.
        """
        monkeypatch.setattr("dpe.ingestion.accumulator.settings.db_path", str(tmp_path / "p.db"))
        monkeypatch.setattr(
            "dpe.ingestion.pipeline.settings.vital_signs.symbols",
            ["btcusdt", "ethusdt"],
        )

        calls: list[str] = []

        class _FakeRestPoller:
            async def get_funding_rate(self, symbol: str):
                calls.append(symbol)
                return {
                    "symbol": symbol,
                    "funding_rate": 0.0001,
                    "funding_time": 1,
                    "mark_price": 100.0,
                }

            async def get_open_interest(self, symbol: str):
                return {
                    "symbol": symbol,
                    "open_interest": 1000.0,
                    "timestamp": int(time.time() * 1000),
                }

            async def get_long_short_ratio(self, symbol: str):
                return None

            async def get_taker_buy_sell_ratio(self, symbol: str):
                return None

            async def close(self):
                return None

        monkeypatch.setattr("dpe.ingestion.pipeline.rest_poller", _FakeRestPoller())

        pipe = IngestionPipeline()
        pipe._running = True

        async def _stop_after_first_cycle(_seconds: float) -> None:
            pipe._running = False

        monkeypatch.setattr("dpe.ingestion.pipeline.asyncio.sleep", _stop_after_first_cycle)

        await pipe._periodic_rest_poll()

        assert calls == ["btcusdt", "ethusdt"]
        history = pipe.accumulator.get_open_interest_history("btcusdt", hours=1)
        assert len(history) == 1
        assert history[0]["open_interest"] == 1000.0
        pipe._accumulator = None
        pipe.accumulator.close()

    async def test_stop_closes_the_accumulator(self, tmp_path, monkeypatch):
        monkeypatch.setattr("dpe.ingestion.accumulator.settings.db_path", str(tmp_path / "s.db"))

        class _FakeWs:
            async def stop(self):
                return None

        class _FakePoller:
            async def close(self):
                return None

        monkeypatch.setattr("dpe.ingestion.pipeline.ws_manager", _FakeWs())
        monkeypatch.setattr("dpe.ingestion.pipeline.rest_poller", _FakePoller())
        monkeypatch.setattr("dpe.ingestion.pipeline.external_poller", _FakePoller())

        pipe = IngestionPipeline()
        acc = pipe.accumulator
        connection = acc._get_conn()
        await pipe.stop()
        assert pipe._accumulator is None
        # The connection opened before `stop()` must be closed.
        with pytest.raises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")
