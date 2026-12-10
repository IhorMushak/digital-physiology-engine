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
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from dpe.config import settings

DB_PATH = Path(settings.db_path)
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger(__name__)

SCHEMA_FILENAME = "schema.sql"

# Columns expected in the tables this module writes to. If an existing
# database has a different shape (e.g. it was created by an older revision of
# schema.sql), the table is rebuilt and the data is copied over.
_EXPECTED_COLUMNS: dict[str, tuple[str, ...]] = {
    "klines": (
        "symbol",
        "interval",
        "open_time",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "quote_volume",
        "trades_count",
        "is_closed",
    ),
    "liquidations": ("symbol", "side", "price", "quantity", "value_usd", "timestamp"),
    "funding_rates": ("symbol", "funding_rate", "funding_time", "mark_price"),
    "open_interest": ("symbol", "open_interest", "timestamp"),
    "fear_greed_index": ("timestamp", "value", "classification"),
    "vital_signs_history": (
        "timestamp",
        "liquidity_score",
        "volatility_score",
        "stress_score",
        "leverage_score",
        "fear_score",
        "activity_score",
        "composite_score",
        "overall_state",
    ),
    "state_history": (
        "timestamp",
        "previous_state",
        "new_state",
        "composite_score",
        "time_in_state",
    ),
}

# SQL expressions used to fill a current column from a legacy table.
# Format: current column -> (referenced legacy columns, SQL expression).
_LEGACY_COLUMN_SOURCES: dict[str, dict[str, tuple[tuple[str, ...], str]]] = {
    "klines": {"is_closed": (("is_closed",), "COALESCE(is_closed, 0)")},
    "liquidations": {"value_usd": (("price", "quantity"), "COALESCE(price * quantity, 0)")},
    "funding_rates": {"mark_price": (("mark_price",), "COALESCE(mark_price, 0)")},
    "fear_greed_index": {},
    "vital_signs_history": {
        "liquidity_score": (("liquidity",), "COALESCE(liquidity, 0)"),
        "volatility_score": (("volatility",), "COALESCE(volatility, 0)"),
        "stress_score": (("stress",), "COALESCE(stress, 0)"),
        "leverage_score": (("leverage",), "COALESCE(leverage, 0)"),
        "fear_score": (("fear",), "COALESCE(fear, 0)"),
        "activity_score": (("activity",), "COALESCE(activity, 0)"),
        "overall_state": ((), "'UNKNOWN'"),
    },
    "state_history": {
        "previous_state": (("from_state",), "from_state"),
        "new_state": (("to_state",), "to_state"),
        "time_in_state": (
            ("duration_in_previous_state",),
            "COALESCE(duration_in_previous_state, 0)",
        ),
    },
}

# Fallback literals used when neither the column nor its legacy source exists.
_FALLBACK_COLUMN_VALUES: dict[str, str] = {
    "is_closed": "0",
    "value_usd": "0",
    "mark_price": "0",
    "overall_state": "'UNKNOWN'",
    "previous_state": "NULL",
    "new_state": "'UNKNOWN'",
    "time_in_state": "0",
}


class DataAccumulator:
    """Accumulates and stores market data into SQLite database."""

    def __init__(self, db_path: str | None = None):
        self.db_path = Path(db_path or settings.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # One connection per thread: FastAPI serves sync dependencies from a
        # thread pool, a shared connection would be used concurrently.
        self._local = threading.local()
        # Registry of every connection created so `close()` can release the
        # connections opened by the worker threads as well.
        self._connections: list[sqlite3.Connection] = []
        self._connections_lock = threading.Lock()
        # Bumped by `close()`: a thread whose connection was released opens a
        # fresh one instead of reusing the closed handle.
        self._generation = 0
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        """Get or create the database connection of the current thread."""
        conn = getattr(self._local, "conn", None)
        if conn is None or getattr(self._local, "generation", -1) != self._generation:
            conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = conn
            self._local.generation = self._generation
            with self._connections_lock:
                self._connections.append(conn)
        return conn

    def _init_db(self) -> None:
        """Initialize database tables (and migrate outdated ones)."""
        conn = self._get_conn()
        schema_path = Path(__file__).parent / SCHEMA_FILENAME
        legacy_tables = self._detect_legacy_tables(conn)
        if legacy_tables:
            logger.info("Migrating legacy tables: %s", ", ".join(sorted(legacy_tables)))
            self._detach_legacy_tables(conn, legacy_tables)
        if schema_path.exists():
            with open(schema_path) as f:
                conn.executescript(f.read())
        else:
            # Fallback: create basic tables
            self._create_basic_tables(conn)
        if legacy_tables:
            self._copy_legacy_data(conn, legacy_tables)
            conn.commit()
        logger.info("Database initialized at %s", self.db_path)

    # ── schema migration helpers ───────────────────────────────────────────

    @staticmethod
    def _table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
        """Return column names of `table` (empty list if the table is absent)."""
        return [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]

    def _detect_legacy_tables(self, conn: sqlite3.Connection) -> set[str]:
        """Find tables whose columns do not match the current schema.

        A table is considered legacy when it misses expected columns or when
        it still carries the surrogate ``id`` primary key of the old schema
        (which would make INSERT OR REPLACE append duplicates).
        """
        legacy: set[str] = set()
        for table, expected in _EXPECTED_COLUMNS.items():
            columns = self._table_columns(conn, table)
            if not columns:
                continue
            if not set(expected).issubset(columns) or "id" in columns:
                legacy.add(table)
        return legacy

    @staticmethod
    def _detach_legacy_tables(conn: sqlite3.Connection, tables: set[str]) -> None:
        """Rename legacy tables and drop their indexes/views.

        Renaming happens before the current schema is applied, so the fresh
        tables are created from scratch. Explicit indexes and the maintenance
        views are dropped first: SQLite would otherwise attach them to the
        renamed table.
        """
        conn.execute("DROP VIEW IF EXISTS v_recent_vital_signs")
        conn.execute("DROP VIEW IF EXISTS v_recent_state_changes")
        for table in tables:
            legacy_name = f"{table}__legacy"
            indexes = [
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index' "
                    "AND tbl_name = ? AND sql IS NOT NULL",
                    (table,),
                )
            ]
            for index in indexes:
                conn.execute(f"DROP INDEX IF EXISTS {index}")
            conn.execute(f"ALTER TABLE {table} RENAME TO {legacy_name}")

    @staticmethod
    def _copy_legacy_data(conn: sqlite3.Connection, tables: set[str]) -> None:
        """Copy data from the renamed legacy tables into the current ones."""
        for table in tables:
            legacy_name = f"{table}__legacy"
            expected = _EXPECTED_COLUMNS[table]
            sources = _LEGACY_COLUMN_SOURCES.get(table, {})
            legacy_columns = set(
                row[1] for row in conn.execute(f"PRAGMA table_info({legacy_name})")
            )
            expressions: list[str] = []
            for column in expected:
                if column in legacy_columns:
                    expressions.append(column)
                    continue
                refs, expression = sources.get(column, ((), ""))
                if expression and all(ref in legacy_columns for ref in refs):
                    expressions.append(expression)
                    continue
                fallback = _FALLBACK_COLUMN_VALUES.get(column, "NULL")
                expressions.append(fallback)
            conn.execute(
                f"INSERT OR REPLACE INTO {table} ({', '.join(expected)}) "
                f"SELECT {', '.join(expressions)} FROM {legacy_name}"
            )
            conn.execute(f"DROP TABLE {legacy_name}")

    def _create_basic_tables(self, conn: sqlite3.Connection) -> None:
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

    def store_klines(self, symbol: str, interval: str, kline_data: list[list[Any]]) -> None:
        """Store kline/candlestick data.

        Accepts the raw Binance REST kline list:
        [openTime, open, high, low, close, volume, closeTime, quoteAssetVolume,
         trades, takerBuyBase, takerBuyQuote, ignore]
        """
        conn = self._get_conn()
        now_ms = int(datetime.utcnow().timestamp() * 1000)
        for kline in kline_data:
            close_time = int(kline[6]) if len(kline) > 6 else now_ms
            conn.execute(
                """
                INSERT OR REPLACE INTO klines
                (symbol, interval, open_time, open, high, low, close, volume,
                 quote_volume, trades_count, is_closed)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    symbol,
                    interval,
                    kline[0],  # open_time
                    float(kline[1]),  # open
                    float(kline[2]),  # high
                    float(kline[3]),  # low
                    float(kline[4]),  # close
                    float(kline[5]),  # volume
                    float(kline[7]) if len(kline) > 7 else 0.0,  # quote_volume
                    int(kline[8]) if len(kline) > 8 else 0,  # trades_count
                    1 if close_time <= now_ms else 0,  # is_closed
                ),
            )
        conn.commit()

    def store_liquidation(
        self,
        symbol: str,
        side: str,
        price: float,
        quantity: float,
        value_usd: float,
        timestamp: int,
    ) -> None:
        """Store liquidation event."""
        conn = self._get_conn()
        conn.execute(
            """
            INSERT OR REPLACE INTO liquidations
            (symbol, side, price, quantity, value_usd, timestamp)
            VALUES (?, ?, ?, ?, ?, ?)
        """,
            (symbol, side, price, quantity, value_usd, timestamp),
        )
        conn.commit()

    def store_funding_rate(
        self, symbol: str, funding_rate: float, funding_time: int, mark_price: float
    ) -> None:
        """Store funding rate record."""
        conn = self._get_conn()
        conn.execute(
            """
            INSERT OR REPLACE INTO funding_rates
            (symbol, funding_rate, funding_time, mark_price)
            VALUES (?, ?, ?, ?)
        """,
            (symbol, funding_rate, funding_time, mark_price),
        )
        conn.commit()

    def store_open_interest(self, symbol: str, open_interest: float, timestamp: int) -> None:
        """Store open interest record."""
        conn = self._get_conn()
        conn.execute(
            """
            INSERT OR REPLACE INTO open_interest
            (symbol, open_interest, timestamp)
            VALUES (?, ?, ?)
        """,
            (symbol, open_interest, timestamp),
        )
        conn.commit()

    def store_vital_signs(
        self,
        timestamp: int,
        snapshot: dict[str, Any],
        composite_score: float,
        overall_state: str,
    ) -> None:
        """Store vital signs history."""
        conn = self._get_conn()
        conn.execute(
            """
            INSERT OR REPLACE INTO vital_signs_history
            (timestamp, liquidity_score, volatility_score, stress_score,
             leverage_score, fear_score, activity_score, composite_score,
             overall_state)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                timestamp,
                snapshot.get("liquidity", {}).get("score", 0),
                snapshot.get("volatility", {}).get("score", 0),
                snapshot.get("stress", {}).get("score", 0),
                snapshot.get("leverage", {}).get("score", 0),
                snapshot.get("fear", {}).get("score", 0),
                snapshot.get("activity", {}).get("score", 0),
                composite_score,
                overall_state,
            ),
        )
        conn.commit()

    def store_state_transition(
        self,
        timestamp: int,
        previous_state: str | None,
        new_state: str,
        composite_score: float,
        time_in_state: float,
    ) -> None:
        """Store state history."""
        conn = self._get_conn()
        conn.execute(
            """
            INSERT OR REPLACE INTO state_history
            (timestamp, previous_state, new_state, composite_score, time_in_state)
            VALUES (?, ?, ?, ?, ?)
        """,
            (timestamp, previous_state, new_state, composite_score, time_in_state),
        )
        conn.commit()

    def store_fear_greed(self, timestamp: int, value: int, classification: str) -> None:
        """Store fear & greed index."""
        conn = self._get_conn()
        conn.execute(
            """
            INSERT OR REPLACE INTO fear_greed_index
            (timestamp, value, classification)
            VALUES (?, ?, ?)
        """,
            (timestamp, value, classification),
        )
        conn.commit()

    def get_recent_klines(
        self, symbol: str, interval: str = "1m", hours: int = 1
    ) -> list[dict[str, Any]]:
        """Get recent kline data from DB."""
        conn = self._get_conn()
        cutoff = int(datetime.utcnow().timestamp() * 1000) - hours * 3600 * 1000
        rows = conn.execute(
            """
            SELECT open_time, open, high, low, close, volume, quote_volume, trades_count
            FROM klines
            WHERE symbol = ? AND interval = ? AND open_time > ?
            ORDER BY open_time DESC
        """,
            (symbol, interval, cutoff),
        ).fetchall()

        result: list[dict[str, Any]] = []
        for row in rows:
            result.append(
                {
                    "open_time": row[0],
                    "open": row[1],
                    "high": row[2],
                    "low": row[3],
                    "close": row[4],
                    "volume": row[5],
                    "quote_volume": row[6],
                    "trades_count": row[7],
                }
            )
        return result

    def get_liquidations_recent(self, symbol: str, minutes: int = 60) -> list[dict[str, Any]]:
        """Get recent liquidations from DB."""
        conn = self._get_conn()
        cutoff = int(datetime.utcnow().timestamp() * 1000) - minutes * 60 * 1000
        rows = conn.execute(
            """
            SELECT symbol, side, price, quantity, value_usd, timestamp
            FROM liquidations
            WHERE symbol = ? AND timestamp > ?
            ORDER BY timestamp DESC
        """,
            (symbol, cutoff),
        ).fetchall()

        result: list[dict[str, Any]] = []
        for row in rows:
            result.append(
                {
                    "symbol": row[0],
                    "side": row[1],
                    "price": row[2],
                    "quantity": row[3],
                    "value_usd": row[4],
                    "timestamp": row[5],
                }
            )
        return result

    def get_open_interest_history(self, symbol: str, hours: int = 1) -> list[dict[str, Any]]:
        """Get stored open interest records for a symbol (newest first)."""
        conn = self._get_conn()
        cutoff = int(datetime.utcnow().timestamp() * 1000) - hours * 3600 * 1000
        rows = conn.execute(
            """
            SELECT symbol, open_interest, timestamp
            FROM open_interest
            WHERE symbol = ? AND timestamp > ?
            ORDER BY timestamp DESC
        """,
            (symbol, cutoff),
        ).fetchall()

        return [
            {
                "symbol": row[0],
                "open_interest": row[1],
                "timestamp": row[2],
            }
            for row in rows
        ]

    def get_vital_signs_history(self, hours: int = 1) -> list[dict[str, Any]]:
        """Get vital signs history from DB."""
        conn = self._get_conn()
        cutoff = int(datetime.utcnow().timestamp() * 1000) - hours * 3600 * 1000
        rows = conn.execute(
            """
            SELECT timestamp, liquidity_score, volatility_score, stress_score,
                   leverage_score, fear_score, activity_score, composite_score,
                   overall_state
            FROM vital_signs_history
            WHERE timestamp > ?
            ORDER BY timestamp DESC
        """,
            (cutoff,),
        ).fetchall()

        result: list[dict[str, Any]] = []
        for row in rows:
            result.append(
                {
                    "timestamp": row[0],
                    "liquidity_score": row[1],
                    "volatility_score": row[2],
                    "stress_score": row[3],
                    "leverage_score": row[4],
                    "fear_score": row[5],
                    "activity_score": row[6],
                    "composite_score": row[7],
                    "overall_state": row[8],
                }
            )
        return result

    def get_state_history(self, hours: int = 1) -> list[dict[str, Any]]:
        """Get state history from DB."""
        conn = self._get_conn()
        cutoff = int(datetime.utcnow().timestamp() * 1000) - hours * 3600 * 1000
        rows = conn.execute(
            """
            SELECT timestamp, previous_state, new_state, composite_score, time_in_state
            FROM state_history
            WHERE timestamp > ?
            ORDER BY timestamp DESC
        """,
            (cutoff,),
        ).fetchall()

        result: list[dict[str, Any]] = []
        for row in rows:
            result.append(
                {
                    "timestamp": row[0],
                    "previous_state": row[1],
                    "new_state": row[2],
                    "composite_score": row[3],
                    "time_in_state": row[4],
                }
            )
        return result

    def get_fear_greed_history(self, hours: int = 24) -> list[dict[str, Any]]:
        """Get fear & greed index history from DB."""
        conn = self._get_conn()
        cutoff = int(datetime.utcnow().timestamp() * 1000) - hours * 3600 * 1000
        rows = conn.execute(
            """
            SELECT timestamp, value, classification
            FROM fear_greed_index
            WHERE timestamp > ?
            ORDER BY timestamp DESC
        """,
            (cutoff,),
        ).fetchall()

        result: list[dict[str, Any]] = []
        for row in rows:
            result.append({"timestamp": row[0], "value": row[1], "classification": row[2]})
        return result

    def close(self) -> None:
        """Close every database connection opened by this accumulator."""
        with self._connections_lock:
            connections = list(self._connections)
            self._connections.clear()
            self._generation += 1
        for conn in connections:
            try:
                conn.close()
            except sqlite3.Error as e:  # pragma: no cover - best effort cleanup
                logger.warning("failed to close database connection: %s", e)
        logger.info("Database connections closed (%d)", len(connections))
