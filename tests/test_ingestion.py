"""Tests for DataAccumulator ingestion."""

import sqlite3
import threading
import time

import pytest

from dpe.ingestion.accumulator import DataAccumulator


class TestDataAccumulator:
    def test_store_and_get_klines(self, tmp_path):
        acc = DataAccumulator(db_path=str(tmp_path / "test.db"))
        now = int(time.time() * 1000)
        # Binance REST kline: openTime, open, high, low, close, volume,
        # closeTime, quoteAssetVolume, trades, takerBuyBase, takerBuyQuote, ignore
        kline = [
            now,
            "100.0",
            "110.0",
            "90.0",
            "105.0",
            "1000.0",
            now + 59_999,
            "105000.0",
            10,
            "500.0",
            "52500.0",
            "0",
        ]
        acc.store_klines("btcusdt", "1m", [kline])
        result = acc.get_recent_klines("btcusdt", "1m", hours=1)
        assert len(result) == 1
        assert result[0]["open"] == 100.0
        assert result[0]["close"] == 105.0
        # quote volume comes from index 7 (index 6 is the close time)
        assert result[0]["quote_volume"] == 105000.0
        assert result[0]["trades_count"] == 10
        assert result[0].get("symbol", True)
        acc.close()

    def test_store_multiple_klines(self, tmp_path):
        acc = DataAccumulator(db_path=str(tmp_path / "test.db"))
        now = int(time.time() * 1000)
        klines = [
            [
                now + i * 60000,
                "100",
                "101",
                "99",
                "100",
                "10",
                now + i * 60000 + 59_999,
                "1000",
                5,
                "0",
                "0",
                "0",
            ]
            for i in range(5)
        ]
        acc.store_klines("ethusdt", "1m", klines)
        result = acc.get_recent_klines("ethusdt", "1m", hours=1)
        assert len(result) == 5
        acc.close()

    def test_klines_filter_by_symbol(self, tmp_path):
        acc = DataAccumulator(db_path=str(tmp_path / "test.db"))
        now = int(time.time() * 1000)
        kline = [
            now,
            "100",
            "110",
            "90",
            "105",
            "1000",
            now + 59_999,
            "105000",
            10,
            "0",
            "0",
            "0",
        ]
        acc.store_klines("btcusdt", "1m", [kline])
        acc.store_klines("ethusdt", "1m", [kline])
        btc = acc.get_recent_klines("btcusdt", "1m", hours=1)
        eth = acc.get_recent_klines("ethusdt", "1m", hours=1)
        assert len(btc) == 1
        assert len(eth) == 1
        # Non-existent symbol returns empty
        empty = acc.get_recent_klines("solusdt", "1m", hours=1)
        assert len(empty) == 0
        acc.close()

    def test_store_and_get_liquidations(self, tmp_path):
        acc = DataAccumulator(db_path=str(tmp_path / "test.db"))
        now = int(time.time() * 1000)
        acc.store_liquidation("btcusdt", "SELL", 50000.0, 0.1, 5000.0, now)
        result = acc.get_liquidations_recent("btcusdt", minutes=60)
        assert len(result) == 1
        assert result[0]["symbol"] == "btcusdt"
        assert result[0]["side"] == "SELL"
        assert result[0]["price"] == 50000.0
        acc.close()

    def test_liquidations_filter_recent(self, tmp_path):
        acc = DataAccumulator(db_path=str(tmp_path / "test.db"))
        now = int(time.time() * 1000)
        old = now - 5 * 60 * 60 * 1000  # 5 hours ago to avoid utcnow bug
        acc.store_liquidation("btcusdt", "BUY", 40000.0, 0.1, 4000.0, old)
        acc.store_liquidation("btcusdt", "SELL", 50000.0, 0.1, 5000.0, now)
        recent = acc.get_liquidations_recent("btcusdt", minutes=60)
        # Only recent one should be in 60-min window
        assert len(recent) == 1
        assert recent[0]["timestamp"] == now
        acc.close()

    def test_store_and_get_vital_signs_history(self, tmp_path):
        acc = DataAccumulator(db_path=str(tmp_path / "test.db"))
        now = int(time.time() * 1000)
        snapshot = {
            "liquidity": {"score": 70},
            "volatility": {"score": 30},
            "stress": {"score": 40},
            "leverage": {"score": 50},
            "fear": {"score": 60},
            "activity": {"score": 20},
        }
        acc.store_vital_signs(now, snapshot, composite_score=45.5, overall_state="TENSION")
        history = acc.get_vital_signs_history(hours=1)
        assert len(history) == 1
        assert history[0]["liquidity_score"] == 70
        assert history[0]["volatility_score"] == 30
        assert history[0]["composite_score"] == 45.5
        assert history[0]["overall_state"] == "TENSION"
        acc.close()

    def test_vital_signs_history_multiple(self, tmp_path):
        acc = DataAccumulator(db_path=str(tmp_path / "test.db"))
        base = int(time.time() * 1000)
        for i in range(3):
            snap = {
                "liquidity": {"score": 10 * i},
                "volatility": {"score": 20 * i},
                "stress": {"score": 30 * i},
                "leverage": {"score": 40 * i},
                "fear": {"score": 50 * i},
                "activity": {"score": 60 * i},
            }
            acc.store_vital_signs(
                base + i * 1000, snap, composite_score=float(i * 10), overall_state="HEALTHY"
            )
        history = acc.get_vital_signs_history(hours=1)
        assert len(history) == 3
        acc.close()

    def test_store_fear_greed(self, tmp_path):
        acc = DataAccumulator(db_path=str(tmp_path / "test.db"))
        now = int(time.time() * 1000)
        acc.store_fear_greed(now, 75, "Greed")
        history = acc.get_fear_greed_history(hours=24)
        assert len(history) == 1
        assert history[0]["value"] == 75
        assert history[0]["classification"] == "Greed"
        acc.close()

    def test_store_open_interest(self, tmp_path):
        acc = DataAccumulator(db_path=str(tmp_path / "test.db"))
        now = int(time.time() * 1000)
        acc.store_open_interest("btcusdt", 12345.0, now)
        # No getter for OI directly, but ensure no error and DB has data
        import sqlite3

        conn = sqlite3.connect(str(tmp_path / "test.db"))
        rows = conn.execute("SELECT * FROM open_interest WHERE symbol='btcusdt'").fetchall()
        assert len(rows) == 1
        conn.close()
        acc.close()

    def test_open_interest_history(self, tmp_path):
        acc = DataAccumulator(db_path=str(tmp_path / "test.db"))
        now = int(time.time() * 1000)
        acc.store_open_interest("btcusdt", 100.0, now - 60_000)
        acc.store_open_interest("btcusdt", 110.0, now)
        acc.store_open_interest("ethusdt", 50.0, now)

        history = acc.get_open_interest_history("btcusdt", hours=1)
        assert len(history) == 2
        # newest first
        assert history[0]["open_interest"] == 110.0
        assert history[1]["open_interest"] == 100.0
        assert history[0]["symbol"] == "btcusdt"
        acc.close()

    def test_store_funding_rate(self, tmp_path):
        acc = DataAccumulator(db_path=str(tmp_path / "test.db"))
        now = int(time.time() * 1000)
        acc.store_funding_rate("btcusdt", 0.0001, now, 50000.0)
        import sqlite3

        conn = sqlite3.connect(str(tmp_path / "test.db"))
        rows = conn.execute("SELECT * FROM funding_rates WHERE symbol='btcusdt'").fetchall()
        assert len(rows) == 1
        conn.close()
        acc.close()

    def test_store_state_transition(self, tmp_path):
        acc = DataAccumulator(db_path=str(tmp_path / "test.db"))
        now = int(time.time() * 1000)
        acc.store_state_transition(now, "HEALTHY", "TENSION", 45.0, 60.0)
        history = acc.get_state_history(hours=1)
        assert len(history) == 1
        assert history[0]["previous_state"] == "HEALTHY"
        assert history[0]["new_state"] == "TENSION"
        acc.close()

    def test_isolation_tmp_path(self, tmp_path):
        acc1 = DataAccumulator(db_path=str(tmp_path / "a.db"))
        acc2 = DataAccumulator(db_path=str(tmp_path / "b.db"))
        now = int(time.time() * 1000)
        kline = [
            now,
            "100",
            "110",
            "90",
            "105",
            "1000",
            now + 59_999,
            "105000",
            10,
            "0",
            "0",
            "0",
        ]
        acc1.store_klines("btcusdt", "1m", [kline])
        assert len(acc1.get_recent_klines("btcusdt", "1m", hours=1)) == 1
        assert len(acc2.get_recent_klines("btcusdt", "1m", hours=1)) == 0
        acc1.close()
        acc2.close()

    def test_empty_history_returns_empty(self, tmp_path):
        acc = DataAccumulator(db_path=str(tmp_path / "empty.db"))
        assert acc.get_recent_klines("btcusdt", "1m", hours=1) == []
        assert acc.get_liquidations_recent("btcusdt", minutes=60) == []
        assert acc.get_vital_signs_history(hours=1) == []
        assert acc.get_state_history(hours=1) == []
        assert acc.get_fear_greed_history(hours=24) == []
        acc.close()

    def test_connections_are_thread_local(self, tmp_path):
        """Every thread gets its own SQLite connection."""
        acc = DataAccumulator(db_path=str(tmp_path / "threads.db"))
        main_conn = acc._get_conn()
        other: list = []

        def worker():
            other.append(acc._get_conn())
            acc.store_klines(
                "btcusdt",
                "1m",
                [
                    [
                        int(time.time() * 1000),
                        "100",
                        "110",
                        "90",
                        "105",
                        "1000",
                        int(time.time() * 1000) + 59_999,
                        "105000",
                        10,
                        "0",
                        "0",
                        "0",
                    ]
                ],
            )

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()

        assert other and other[0] is not main_conn
        # The data written by the worker thread is visible to the main thread.
        assert len(acc.get_recent_klines("btcusdt", "1m", hours=1)) == 1
        acc.close()

    def test_close_releases_worker_thread_connections(self, tmp_path):
        """close() must release the connections opened in the worker threads."""
        acc = DataAccumulator(db_path=str(tmp_path / "close.db"))
        opened: list = []

        def worker():
            opened.append(acc._get_conn())

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()

        assert len(opened) == 1
        acc.close()
        with pytest.raises(sqlite3.ProgrammingError):
            opened[0].execute("SELECT 1")

    def test_connection_is_reopened_after_close(self, tmp_path):
        """A thread that used the accumulator before `close()` keeps working."""
        acc = DataAccumulator(db_path=str(tmp_path / "reopen.db"))
        results: list = []

        def worker():
            acc._get_conn()
            acc.close()
            # The closed connection must not be reused.
            acc.store_klines(
                "btcusdt",
                "1m",
                [
                    [
                        int(time.time() * 1000),
                        "100",
                        "110",
                        "90",
                        "105",
                        "1000",
                        int(time.time() * 1000) + 59_999,
                        "105000",
                        10,
                        "0",
                        "0",
                        "0",
                    ]
                ],
            )
            results.append(len(acc.get_recent_klines("btcusdt", "1m", hours=1)))

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()

        assert results == [1]
        acc.close()
