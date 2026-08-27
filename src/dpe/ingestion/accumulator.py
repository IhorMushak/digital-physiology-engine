"""Data accumulator - stores normalized market data into SQLite.

Handles time-series storage for:
- klines (OHLCV)
- trades
- liquidations
- funding rates
- open interest
- vital signs history
- state history
- fear & greed index
"""

import logging
import sqlite3
from datetime import datetime
from pathlib import Path

from dpe.config import settings

DB_PATH = Path(settings.db_path)
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger(__name__)


class DataAccumulator:
    """Accumulates and stores market data into SQLite database."""

    def __init__(self, db_path: str | None = None):
        self.db_path = Path(db_path or settings.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: sqlite3.Connection | None = None
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        """Get or create database connection."""
        if self._conn is None:
            self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
        return self._conn

    def _init_db(self):
        """Initialize database tables."""
        conn = self._get_conn()
        schema_relative = "src/dpe/ingestion/schema.sql"
        schema_path = Path(__file__).parent.parent / schema_relative
        if schema_path.exists():
            with open(schema_path) as f:
                conn.executescript(f.read())
        else:
            # Fallback: create basic tables
            self._create_basic_tables(conn)
        logger.info(f"Database initialized at {self.db_path}")

    def _create_basic_tables(self, conn: sqlite3.Connection):
        """Create basic tables if schema.sql is not available."""
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS klines (
                symbol TEXT NOT NULL,
                interval TEXT NOT NULL,
                open_time INTEGER NOT NULL,
                open REAL NOT NULL,
                high REAL NOT NULL,
                low REAL NOT NULL,
                close REAL NOT NULL,
                volume REAL NOT NULL,
                quote_volume REAL NOT NULL,
                trades_count INTEGER NOT NULL,
                is_closed INTEGER NOT NULL,
                PRIMARY KEY (symbol, interval, open_time)
            );
            CREATE TABLE IF NOT EXISTS liquidations (
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                price REAL NOT NULL,
                quantity REAL NOT NULL,
                value_usd REAL NOT NULL,
                timestamp INTEGER NOT NULL,
                PRIMARY KEY (symbol, timestamp)
            );
            CREATE TABLE IF NOT EXISTS funding_rates (
                symbol TEXT NOT NULL,
                funding_rate REAL NOT NULL,
                funding_time INTEGER NOT NULL,
                mark_price REAL NOT NULL,
                PRIMARY KEY (symbol, funding_time)
            );
            CREATE TABLE IF NOT EXISTS open_interest (
                symbol TEXT NOT NULL,
                open_interest REAL NOT NULL,
                timestamp INTEGER NOT NULL,
                PRIMARY KEY (symbol, timestamp)
            );
            CREATE TABLE IF NOT EXISTS vital_signs_history (
                timestamp INTEGER NOT NULL,
                liquidity_score REAL NOT NULL,
                volatility_score REAL NOT NULL,
                stress_score REAL NOT NULL,
                leverage_score REAL NOT NULL,
                fear_score REAL NOT NULL,
                activity_score REAL NOT NULL,
                composite_score REAL NOT NULL,
                overall_state TEXT NOT NULL,
                PRIMARY KEY (timestamp)
            );
            CREATE TABLE IF NOT EXISTS state_history (
                timestamp INTEGER NOT NULL,
                previous_state TEXT,
                new_state TEXT NOT NULL,
                composite_score REAL NOT NULL,
                time_in_state REAL NOT NULL,
                PRIMARY KEY (timestamp)
            );
            CREATE TABLE IF NOT EXISTS fear_greed_index (
                timestamp INTEGER NOT NULL,
                value INTEGER NOT NULL,
                classification TEXT NOT NULL,
                PRIMARY KEY (timestamp)
            );
        """)

    def store_klines(self, symbol: str, interval: str, kline_data: list[dict]):
        """Store kline/candlestick data."""
        conn = self._get_conn()
        for kline in kline_data:
            conn.execute("""
                INSERT OR REPLACE INTO klines
                (symbol, interval, open_time, open, high, low, close, volume,
                 quote_volume, trades_count, is_closed)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                symbol,
                interval,
                kline[0],  # open_time
                float(kline[1]),  # open
                float(kline[2]),  # high
                float(kline[3]),  # low
                float(kline[4]),  # close
                float(kline[5]),  # volume
                float(kline[6]),  # quote_volume
                int(kline[8]),  # trades_count
                int(kline[9])   # is_closed
            ))
        conn.commit()

    def store_liquidation(self, symbol: str, side: str, price: float, quantity: float,
                          value_usd: float, timestamp: int):
        """Store liquidation event."""
        conn = self._get_conn()
        conn.execute("""
            INSERT OR REPLACE INTO liquidations
            (symbol, side, price, quantity, value_usd, timestamp)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (symbol, side, price, quantity, value_usd, timestamp))
        conn.commit()

    def store_funding_rate(self, symbol: str, funding_rate: float, funding_time: int,
                           mark_price: float):
        """Store funding rate record."""
        conn = self._get_conn()
        conn.execute("""
            INSERT OR REPLACE INTO funding_rates
            (symbol, funding_rate, funding_time, mark_price)
            VALUES (?, ?, ?, ?)
        """, (symbol, funding_rate, funding_time, mark_price))
        conn.commit()

    def store_open_interest(self, symbol: str, open_interest: float, timestamp: int):
        """Store open interest record."""
        conn = self._get_conn()
        conn.execute("""
            INSERT OR REPLACE INTO open_interest
            (symbol, open_interest, timestamp)
            VALUES (?, ?, ?)
        """, (symbol, open_interest, timestamp))
        conn.commit()

    def store_vital_signs(self, timestamp: int, snapshot: dict, composite_score: float,
                          overall_state: str):
        """Store vital signs history."""
        conn = self._get_conn()
        conn.execute("""
            INSERT OR REPLACE INTO vital_signs_history
            (timestamp, liquidity_score, volatility_score, stress_score,
             leverage_score, fear_score, activity_score, composite_score,
             overall_state)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            timestamp,
            snapshot.get("liquidity", {}).get("score", 0),
            snapshot.get("volatility", {}).get("score", 0),
            snapshot.get("stress", {}).get("score", 0),
            snapshot.get("leverage", {}).get("score", 0),
            snapshot.get("fear", {}).get("score", 0),
            snapshot.get("activity", {}).get("score", 0),
            composite_score,
            overall_state
        ))
        conn.commit()

    def store_state_transition(self, timestamp: int, previous_state: str | None,
                               new_state: str, composite_score: float,
                               time_in_state: float):
        """Store state history."""
        conn = self._get_conn()
        conn.execute("""
            INSERT OR REPLACE INTO state_history
            (timestamp, previous_state, new_state, composite_score, time_in_state)
            VALUES (?, ?, ?, ?, ?)
        """, (timestamp, previous_state, new_state, composite_score, time_in_state))
        conn.commit()

    def store_fear_greed(self, timestamp: int, value: int, classification: str):
        """Store fear & greed index."""
        conn = self._get_conn()
        conn.execute("""
            INSERT OR REPLACE INTO fear_greed_index
            (timestamp, value, classification)
            VALUES (?, ?, ?)
        """, (timestamp, value, classification))
        conn.commit()

    def get_recent_klines(self, symbol: str, interval: str = "1m", hours: int = 1) -> list[dict]:
        """Get recent kline data from DB."""
        conn = self._get_conn()
        cutoff = int(datetime.utcnow().timestamp() * 1000) - hours * 3600 * 1000
        rows = conn.execute("""
            SELECT open_time, open, high, low, close, volume, quote_volume, trades_count
            FROM klines
            WHERE symbol = ? AND interval = ? AND open_time > ?
            ORDER BY open_time DESC
        """, (symbol, interval, cutoff)).fetchall()

        result = []
        for row in rows:
            result.append({
                "open_time": row[0],
                "open": row[1],
                "high": row[2],
                "low": row[3],
                "close": row[4],
                "volume": row[5],
                "quote_volume": row[6],
                "trades_count": row[7]
            })
        return result

    def get_liquidations_recent(self, symbol: str, minutes: int = 60) -> list[dict]:
        """Get recent liquidations from DB."""
        conn = self._get_conn()
        cutoff = int(datetime.utcnow().timestamp() * 1000) - minutes * 60 * 1000
        rows = conn.execute("""
            SELECT symbol, side, price, quantity, value_usd, timestamp
            FROM liquidations
            WHERE symbol = ? AND timestamp > ?
            ORDER BY timestamp DESC
        """, (symbol, cutoff)).fetchall()

        result = []
        for row in rows:
            result.append({
                "symbol": row[0],
                "side": row[1],
                "price": row[2],
                "quantity": row[3],
                "value_usd": row[4],
                "timestamp": row[5]
            })
        return result

    def get_vital_signs_history(self, hours: int = 1) -> list[dict]:
        """Get vital signs history from DB."""
        conn = self._get_conn()
        cutoff = int(datetime.utcnow().timestamp() * 1000) - hours * 3600 * 1000
        rows = conn.execute("""
            SELECT timestamp, liquidity_score, volatility_score, stress_score,
                   leverage_score, fear_score, activity_score, composite_score,
                   overall_state
            FROM vital_signs_history
            WHERE timestamp > ?
            ORDER BY timestamp DESC
        """, (cutoff,)).fetchall()

        result = []
        for row in rows:
            result.append({
                "timestamp": row[0],
                "liquidity_score": row[1],
                "volatility_score": row[2],
                "stress_score": row[3],
                "leverage_score": row[4],
                "fear_score": row[5],
                "activity_score": row[6],
                "composite_score": row[7],
                "overall_state": row[8]
            })
        return result

    def get_state_history(self, hours: int = 1) -> list[dict]:
        """Get state history from DB."""
        conn = self._get_conn()
        cutoff = int(datetime.utcnow().timestamp() * 1000) - hours * 3600 * 1000
        rows = conn.execute("""
            SELECT timestamp, previous_state, new_state, composite_score, time_in_state
            FROM state_history
            WHERE timestamp > ?
            ORDER BY timestamp DESC
        """, (cutoff,)).fetchall()

        result = []
        for row in rows:
            result.append({
                "timestamp": row[0],
                "previous_state": row[1],
                "new_state": row[2],
                "composite_score": row[3],
                "time_in_state": row[4]
            })
        return result

    def get_fear_greed_history(self, hours: int = 24) -> list[dict]:
        """Get fear & greed index history from DB."""
        conn = self._get_conn()
        cutoff = int(datetime.utcnow().timestamp() * 1000) - hours * 3600 * 1000
        rows = conn.execute("""
            SELECT timestamp, value, classification
            FROM fear_greed_index
            WHERE timestamp > ?
            ORDER BY timestamp DESC
        """, (cutoff,)).fetchall()

        result = []
        for row in rows:
            result.append({
                "timestamp": row[0],
                "value": row[1],
                "classification": row[2]
            })
        return result

    def close(self):
        """Close database connection."""
        if self._conn:
            self._conn.close()
            self._conn = None
        logger.info("Database connection closed")