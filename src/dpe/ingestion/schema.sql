-- Digital Physiology Engine — SQLite Schema
-- Designed for time-series queries with appropriate indexes.
-- Uses WAL mode for concurrent reads during writes.
--
-- IMPORTANT: column names and primary keys below MUST stay in sync with
-- src/dpe/ingestion/accumulator.py (the only writer of these tables).
-- Natural keys are used as PRIMARY KEYs so INSERT OR REPLACE de-duplicates
-- rows instead of appending them.

-- ============================================================================
-- RAW MARKET DATA
-- ============================================================================

-- Kline/candlestick data (time series)
CREATE TABLE IF NOT EXISTS klines (
    symbol       TEXT    NOT NULL,
    interval     TEXT    NOT NULL,   -- '1m', '5m', '1h', etc.
    open_time    INTEGER NOT NULL,   -- Unix ms
    open         REAL    NOT NULL,
    high         REAL    NOT NULL,
    low          REAL    NOT NULL,
    close        REAL    NOT NULL,
    volume       REAL    NOT NULL,
    quote_volume REAL    NOT NULL,
    trades_count INTEGER NOT NULL,
    is_closed    INTEGER NOT NULL DEFAULT 0,  -- boolean
    PRIMARY KEY (symbol, interval, open_time)
);

CREATE INDEX IF NOT EXISTS idx_klines_symbol_time
    ON klines (symbol, open_time DESC);

CREATE INDEX IF NOT EXISTS idx_klines_symbol_interval
    ON klines (symbol, interval, open_time DESC);


-- Aggregated trades (recent window, rolling)
CREATE TABLE IF NOT EXISTS trades (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol          TEXT    NOT NULL,
    trade_id        INTEGER NOT NULL,
    price           REAL    NOT NULL,
    quantity        REAL    NOT NULL,
    quote_quantity  REAL    NOT NULL,
    side            TEXT    NOT NULL,   -- 'BUY' or 'SELL'
    timestamp       REAL    NOT NULL,   -- Unix ms
    created_at      REAL    NOT NULL DEFAULT (unixepoch('now', 'subsec') * 1000),
    UNIQUE (symbol, trade_id)
);

CREATE INDEX IF NOT EXISTS idx_trades_symbol_time
    ON trades (symbol, timestamp DESC);

-- Cleanup index for rolling window pruning
CREATE INDEX IF NOT EXISTS idx_trades_timestamp
    ON trades (timestamp);


-- Liquidation events (recent window, rolling)
CREATE TABLE IF NOT EXISTS liquidations (
    symbol    TEXT    NOT NULL,
    side      TEXT    NOT NULL,   -- 'BUY' or 'SELL'
    price     REAL    NOT NULL,
    quantity  REAL    NOT NULL,
    value_usd REAL    NOT NULL,   -- notional value in USD
    timestamp INTEGER NOT NULL,   -- Unix ms
    PRIMARY KEY (symbol, timestamp)
);

CREATE INDEX IF NOT EXISTS idx_liquidations_symbol_time
    ON liquidations (symbol, timestamp DESC);

CREATE INDEX IF NOT EXISTS idx_liquidations_timestamp
    ON liquidations (timestamp);


-- ============================================================================
-- POLLING DATA (REST APIs)
-- ============================================================================

-- Funding rates history
CREATE TABLE IF NOT EXISTS funding_rates (
    symbol       TEXT    NOT NULL,
    funding_rate REAL    NOT NULL,
    funding_time INTEGER NOT NULL,   -- Unix ms
    mark_price   REAL    NOT NULL,
    PRIMARY KEY (symbol, funding_time)
);

CREATE INDEX IF NOT EXISTS idx_funding_rates_symbol_time
    ON funding_rates (symbol, funding_time DESC);


-- Open interest history
CREATE TABLE IF NOT EXISTS open_interest (
    symbol        TEXT    NOT NULL,
    open_interest REAL    NOT NULL,
    timestamp     INTEGER NOT NULL,   -- Unix ms
    PRIMARY KEY (symbol, timestamp)
);

CREATE INDEX IF NOT EXISTS idx_open_interest_symbol_time
    ON open_interest (symbol, timestamp DESC);


-- Long/short ratio history
CREATE TABLE IF NOT EXISTS long_short_ratios (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol              TEXT    NOT NULL,
    long_short_ratio    REAL    NOT NULL,
    long_account        REAL    NOT NULL,
    short_account       REAL    NOT NULL,
    timestamp           INTEGER NOT NULL,   -- Unix ms
    created_at          REAL    NOT NULL DEFAULT (unixepoch('now', 'subsec') * 1000),
    UNIQUE (symbol, timestamp)
);

CREATE INDEX IF NOT EXISTS idx_ls_ratios_symbol_time
    ON long_short_ratios (symbol, timestamp DESC);


-- Taker buy/sell volume history
CREATE TABLE IF NOT EXISTS taker_volumes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol      TEXT    NOT NULL,
    buy_volume  REAL    NOT NULL,
    sell_volume REAL    NOT NULL,
    timestamp   INTEGER NOT NULL,   -- Unix ms
    created_at  REAL    NOT NULL DEFAULT (unixepoch('now', 'subsec') * 1000),
    UNIQUE (symbol, timestamp)
);

CREATE INDEX IF NOT EXISTS idx_taker_volumes_symbol_time
    ON taker_volumes (symbol, timestamp DESC);


-- Fear & Greed Index history
CREATE TABLE IF NOT EXISTS fear_greed_index (
    timestamp      INTEGER PRIMARY KEY,   -- Unix ms
    value          INTEGER NOT NULL,      -- 0-100
    classification TEXT    NOT NULL       -- 'Extreme Fear', 'Fear', etc.
);

CREATE INDEX IF NOT EXISTS idx_fg_index_time
    ON fear_greed_index (timestamp DESC);


-- ============================================================================
-- PROCESSED DATA
-- ============================================================================

-- Vital signs history (time series of all 6 scores)
CREATE TABLE IF NOT EXISTS vital_signs_history (
    timestamp        INTEGER PRIMARY KEY,   -- Unix ms
    liquidity_score  REAL    NOT NULL,      -- 0-100
    volatility_score REAL    NOT NULL,      -- 0-100
    stress_score     REAL    NOT NULL,      -- 0-100
    leverage_score   REAL    NOT NULL,      -- 0-100
    fear_score       REAL    NOT NULL,      -- 0-100
    activity_score   REAL    NOT NULL,      -- 0-100
    composite_score  REAL    NOT NULL,      -- 0-100 weighted composite
    overall_state    TEXT    NOT NULL       -- 'HEALTHY', 'TENSION', ...
);

CREATE INDEX IF NOT EXISTS idx_vital_signs_composite
    ON vital_signs_history (composite_score, timestamp DESC);


-- State history (time series of state changes)
CREATE TABLE IF NOT EXISTS state_history (
    timestamp       INTEGER PRIMARY KEY,   -- Unix ms
    previous_state  TEXT,                  -- 'HEALTHY', 'TENSION', ... (NULL for the first row)
    new_state       TEXT    NOT NULL,
    composite_score REAL    NOT NULL,      -- 0-100
    time_in_state   REAL    NOT NULL       -- seconds spent in previous_state
);

CREATE INDEX IF NOT EXISTS idx_state_history_new_state
    ON state_history (new_state, timestamp DESC);


-- ============================================================================
-- ALERTS
-- ============================================================================

-- Alerts log (dispatch history)
CREATE TABLE IF NOT EXISTS alerts_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id        TEXT    NOT NULL UNIQUE,
    rule_id         TEXT    NOT NULL,
    severity        TEXT    NOT NULL,   -- 'INFO', 'WARNING', 'CRITICAL'
    title           TEXT    NOT NULL,
    message         TEXT    NOT NULL,
    state           TEXT    NOT NULL,
    composite_score REAL    NOT NULL,
    vital_signs     TEXT,              -- JSON string of vital sign scores
    webhook_url     TEXT,
    delivered       INTEGER NOT NULL DEFAULT 0,  -- boolean
    delivery_error  TEXT,
    dispatched_at   REAL    NOT NULL,   -- Unix ms
    created_at      REAL    NOT NULL DEFAULT (unixepoch('now', 'subsec') * 1000)
);

CREATE INDEX IF NOT EXISTS idx_alerts_time
    ON alerts_log (dispatched_at DESC);

CREATE INDEX IF NOT EXISTS idx_alerts_severity
    ON alerts_log (severity, dispatched_at DESC);


-- ============================================================================
-- MAINTENANCE VIEWS
-- ============================================================================

-- View: recent vital signs (last 24 hours)
CREATE VIEW IF NOT EXISTS v_recent_vital_signs AS
SELECT *
FROM vital_signs_history
WHERE timestamp > (unixepoch('now', 'subsec') * 1000 - 86400000)
ORDER BY timestamp DESC;

-- View: recent state transitions (last 24 hours)
CREATE VIEW IF NOT EXISTS v_recent_state_changes AS
SELECT *
FROM state_history
WHERE timestamp > (unixepoch('now', 'subsec') * 1000 - 86400000)
ORDER BY timestamp DESC;
