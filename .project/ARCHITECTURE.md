# Architecture — Digital Physiology Engine

## Status: Complete
## Author: Solution Architect
## Date: 2026-12-11

---

## 1. System Overview

Digital Physiology Engine (DPE) monitors Binance Futures as a living organism with interconnected subsystems. Instead of tracking individual assets, it calculates six stress-oriented vital signs, classifies the organism state, derives causal relationships from the stored history, and exposes the result through a FastAPI API and a browser dashboard.

The implemented runtime has one FastAPI process. Its lifespan starts the background cycle that refreshes market data, computes the vital signs, classifies the state and writes the history tables. There is no separate ingestion process.

```mermaid
graph TB
    subgraph "Market data (public endpoints)"
        BF["Binance Futures REST<br/>depth, klines, ticker, OI, funding, L/S"]
        FNG["Alternative.me<br/>Fear & Greed"]
    end

    subgraph "Storage"
        ACC[("DataAccumulator<br/>SQLite WAL")]
    end

    subgraph "Processing (FastAPI lifespan)"
        LIVE["_fetch_live_snapshot<br/>cached live snapshot"]
        BG["Background cycle<br/>_compute_vital_signs"]
        VS["6 vital-sign calculators<br/>higher = worse"]
        SM["StateClassifier<br/>hysteresis thresholds"]
        CG["Causal graph<br/>Pearson correlation + lags"]
        NE["Narrative engine<br/>state explanation"]
        ALERT["AlertManager<br/>rules, cooldown, webhooks"]
    end

    subgraph "Presentation"
        API["FastAPI REST<br/>12 GET + 1 POST"]
        WSS["WebSocket<br/>/ws/vital_signs"]
        DASH["Dashboard<br/>static/dashboard.html"]
    end

    BF --> LIVE
    FNG --> LIVE
    LIVE --> BG
    ACC --> BG
    BG --> VS
    VS --> SM
    SM --> CG
    SM --> NE
    SM --> ALERT
    VS --> API
    SM --> API
    CG --> API
    NE --> API
    ALERT --> API
    API --> WSS
    WSS --> DASH
    API --> DASH
```

### Key design decisions

- **Binance Futures as the monitored organism** — the configured universe contains 10 USDT-M futures symbols.
- **One stress scale** — all six vital signs use `0–100`, where higher always means worse. Liquidity is the inverse of market health: a deep, tight book scores low, while a thin or wide book scores high.
- **Weighted composite** — the six scores form one 0–100 stress score that drives state classification.
- **Hysteresis** — escalation and recovery thresholds differ, so a state does not flap on a single borderline sample. The classifier additionally implements a dwell-time and consecutive-evaluation gate in `evaluate_transition()` (see §2.2.2 for the runtime behaviour).
- **History is owned by the API background cycle** — `_compute_vital_signs()` is shared by the background cycle and the REST endpoints, and `_persist_history()` is the single writer of `vital_signs_history` and `state_history` (`48549bc`).
- **SQLite WAL for the MVP** — persisted time series and state history, with a thread-local connection per worker thread.
- **Single-container deployment** — FastAPI, the background cycle and the static dashboard run in the same container.

---

## 2. Layer Breakdown

### 2.1 Data Layer (`src/dpe/ingestion/`)

| Component | File | Responsibility |
|-----------|------|----------------|
| `DataAccumulator` | `ingestion/accumulator.py` | SQLite WAL storage, schema initialization/migration, thread-local connections, time-series queries |
| `BinanceWebSocketManager` | `ingestion/ws_manager.py` | Binance Futures public/market WebSocket connections and subscriptions |
| `BinanceRESTPoller` | `ingestion/ws_manager.py` | Binance Futures REST: klines, funding, OI, long/short and taker ratios, 24h ticker |
| `ExternalApiPoller` | `ingestion/ws_manager.py` | Alternative.me Fear & Greed and CoinGecko trending helpers |
| Schema | `ingestion/schema.sql` | DDL for market data, vital-signs history, state history, alerts and maintenance views |

**Runtime data sources.** The FastAPI lifespan starts only the background cycle (`src/dpe/api/main.py`); it does not call `ws_manager.start()` and does not run the REST/external pollers. The cycle therefore acquires market data through `_fetch_live_snapshot()` in `src/dpe/api/main.py`, which calls public Binance Futures REST endpoints (order-book depth, 1m klines, 24h ticker, open interest, funding/premium index, long/short ratio) and the Alternative.me Fear & Greed endpoint. The accumulator supplies the series that were already persisted: recent liquidations (5 min), 1m klines (1 h) and open-interest history (1 h).

The WebSocket manager and the two pollers remain available as reusable components in `src/dpe/ingestion/ws_manager.py`, but nothing in `src/` starts them or writes the raw-market tables. Consequently `GET /health` reports `ws_connected=false` in the default runtime, and the raw series (`klines`, `trades`, `liquidations`, …) stay empty until a component writes them — the vital signs are then computed from the cached live snapshot.

### 2.2 Processing Layer

#### 2.2.1 Vital signs (`src/dpe/vital_signs/`)

| Vital sign | File | Main inputs | Meaning of a higher score |
|------------|------|-------------|-----------------------------|
| Liquidity | `liquidity.py` | order-book spread and depth | worse liquidity / thinner book |
| Volatility | `volatility.py` | realized volatility from 1m klines | more volatile market |
| Stress | `stress.py` | liquidation velocity, OI change, spread-widening component (currently a placeholder) | more systemic stress |
| Leverage | `leverage.py` | funding rate, long/short imbalance | more leverage risk |
| Fear | `fear.py` | Fear & Greed index and history | more fear (the raw F&G index is inverted) |
| Activity | `activity.py` | volume/trade baseline from klines and ticker, trade events | busier, less typical market |

All six calculators return a `VitalSign` with score, label, components, metadata and calculation timestamp. The universal convention is **higher = worse**. This includes Liquidity: the implementation computes market health and then returns `100 - health`. Activity is relative to the market's own baseline (ratio 1 → 50 points, every doubling → +25 points) and stays neutral (50) when no baseline is available.

If a calculator raises, `_compute_vital_signs()` substitutes a neutral `VitalSign` with score 50 and `metadata={"fallback": True}`; no market value is invented.

#### 2.2.2 State classifier (`src/dpe/state_machine/classifier.py`)

The classifier calculates the weighted composite and maps it to:

```text
HEALTHY → TENSION → STRESS → ACUTE_SHOCK
```

Default composite weights:

```text
0.20 Liquidity + 0.15 Volatility + 0.25 Stress
+ 0.15 Leverage + 0.15 Fear + 0.10 Activity
```

`classify_state()` applies a state-dependent hysteresis on top of the candidate thresholds 40 / 60 / 80:

- `HEALTHY` → `TENSION` at `>= 40`;
- `TENSION` → `HEALTHY` only at `< 20`, `TENSION` → `STRESS` at `>= 60`;
- `STRESS` → `TENSION` only at `< 40`, `STRESS` → `ACUTE_SHOCK` at `>= 80`;
- `ACUTE_SHOCK` → `STRESS` only at `< 60`.

`evaluate_transition()` adds the stricter transition gate:

- `min_time_in_state = 60` seconds (`state_machine.min_time_in_state`);
- `min_consecutive = 2` consecutive candidate evaluations.

**Runtime note.** The API background cycle classifies through `_classify_snapshot()` → `classify_state()`, so the runtime applies the threshold hysteresis and writes one state row per cycle. The dwell-time/consecutive gate is implemented and covered by the classifier tests, but `evaluate_transition()` is not called by the API runtime.

#### 2.2.3 Causal graph (`src/dpe/causal_graph/__init__.py`)

The graph aligns the six stored score series, applies a real timestamp window (300 seconds at the API boundary, over the last hour of `vital_signs_history`), and computes Pearson correlation for the eight configured source/target relationships. Lags are measured in seconds from the stored timestamps. An edge is reported only with at least 10 aligned samples and `abs(correlation) > 0.3`. When several lags reach the same correlation magnitude, the sign expected from the prior relation wins and the shortest lag is preferred.

#### 2.2.4 Narrative engine (`src/dpe/narrative/__init__.py`)

The narrative engine combines the current state and composite score with the vital-sign snapshot, an optional previous state, and up to three causal edges. It returns a headline, summary, severity segments, key drivers and a recommendation.

#### 2.2.5 Alerts (`src/dpe/alerts/manager.py`)

`AlertManager` owns seven enabled default rules:

| Rule | Trigger |
|------|---------|
| `rule_state_TENSION` | state == `TENSION` |
| `rule_state_STRESS` | state == `STRESS` |
| `rule_state_SHOCK` | state == `ACUTE_SHOCK` |
| `rule_vital_stress_high` | stress > 80 |
| `rule_vital_volatility_high` | volatility > 70 |
| `rule_vital_fear_high` | fear > 80 |
| `rule_vital_liquidity_critical` | liquidity > 80 |

Rule evaluation supports a per-rule cooldown (default 300 seconds) and keeps up to 1000 alert events in memory. Rules are evaluated on `GET /vital_signs` and `GET /state` requests, not inside the background cycle. Dispatch is asynchronous, never raises to the caller, and can target a generic webhook and a Discord webhook. Before every request, the SSRF guard applies static URL validation and DNS resolution, rejecting loopback, private, link-local, reserved, metadata and other unsafe targets. Redirects are disabled. Public alert responses redact `webhook_url`.

---

## 3. Runtime Data Flow

### 3.1 FastAPI lifespan and background cycle

```mermaid
sequenceDiagram
    participant APP as FastAPI lifespan
    participant BG as Background cycle
    participant LIVE as Live snapshot cache
    participant ACC as DataAccumulator
    participant VS as Vital-sign calculators
    participant SM as StateClassifier
    participant API as REST/WS API

    APP->>BG: start _background_ingestion_loop()
    loop Every update_interval (minimum 5 s; default 10 s)
        BG->>LIVE: refresh cached Binance snapshot
        BG->>ACC: read liquidations, klines, OI history
        BG->>VS: _compute_vital_signs(accumulator)
        VS-->>BG: six VitalSign values
        BG->>SM: composite + state classification
        BG->>ACC: _persist_history()
        ACC-->>BG: vital_signs_history + state_history
        BG->>API: update last_vital_signs / last_state_check
        API-->>API: REST snapshots and /ws/vital_signs updates
    end
```

The cycle runs independently of external HTTP traffic. `GET /vital_signs` and `GET /state` serve values but do not write history. This behavior was introduced in `48549bc` and is covered by `tests/test_background_ingestion.py`.

### 3.2 Live snapshot cache

`_fetch_live_snapshot_cached()` keeps the market snapshot in memory. Its TTL equals `vital_signs.update_interval` by default (minimum 1 s) and it is protected by an `asyncio.Lock`, so frequent dashboard requests do not multiply outbound Binance calls. The background cycle refreshes the cache before each sample, and `GET /vital_signs` reuses the same cache when the accumulator has no recent klines.

---

## 4. Storage

SQLite runs in WAL mode with `synchronous=NORMAL`. `DataAccumulator` creates one connection per thread and releases all registered connections on shutdown.

Primary tables defined in `src/dpe/ingestion/schema.sql`:

- raw market series: `klines`, `trades`, `liquidations`;
- polled series: `funding_rates`, `open_interest`, `long_short_ratios`, `taker_volumes`, `fear_greed_index`;
- processed series: `vital_signs_history`, `state_history`;
- alerts: `alerts_log`.

`vital_signs_history` and `state_history` use the millisecond timestamp as the primary key, which makes repeated persistence of the same sample idempotent. The schema and accumulator support migration from legacy table shapes.

---

## 5. Actual Project Structure

```text
src/dpe/
├── __init__.py
├── main.py                      # package-level docstring only; not the app entrypoint
├── config.py                    # Pydantic settings, YAML/env precedence, weights
├── models.py                    # shared Pydantic domain/API models and runtime enums
├── api/
│   ├── __init__.py
│   └── main.py                  # FastAPI app, lifespan, REST, WebSocket, dashboard
├── ingestion/
│   ├── __init__.py
│   ├── accumulator.py           # SQLite WAL accumulator
│   ├── ws_manager.py            # Binance WS + REST/external pollers
│   └── schema.sql               # SQLite DDL
├── vital_signs/
│   ├── __init__.py
│   ├── liquidity.py
│   ├── volatility.py
│   ├── stress.py
│   ├── leverage.py
│   ├── fear.py
│   └── activity.py
├── state_machine/
│   ├── __init__.py
│   ├── classifier.py            # composite, hysteresis, dwell time
│   └── models.py                # state/transition configuration models
├── causal_graph/
│   └── __init__.py              # Pearson correlation and real-time lags
├── narrative/
│   └── __init__.py              # narrative generation
├── alerts/
│   ├── __init__.py
│   └── manager.py               # rules, cooldown, dispatch, SSRF guard
└── dashboard/
    └── __init__.py              # package marker; UI is static/dashboard.html
```

The application entrypoint is:

```bash
uvicorn dpe.api.main:app --app-dir src
```

`src/dpe/main.py` contains only a package-level docstring and does not start the application. The unused legacy ingestion process was removed in `1099671`; there is no separate ingestion entrypoint.

---

## 6. API Surface

All REST routes are rooted at `/`; there is no `/api/v1` prefix.

### REST endpoints

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/` | Dashboard HTML from `static/dashboard.html` |
| `GET` | `/health` | WS state, symbol count, last vital-signs and state timestamps |
| `GET` | `/symbols` | Configured monitoring symbols |
| `GET` | `/support` | Optional, operator-configured donation links |
| `GET` | `/vital_signs` | Current six vital signs |
| `GET` | `/state` | Current state, composite score, and time in state |
| `GET` | `/vital_signs/history?hours=1..168` | Stored vital-sign history |
| `GET` | `/state/history?hours=1..168` | Stored state history |
| `GET` | `/tickers` | BTC/ETH/SOL live tickers and funding |
| `GET` | `/narrative` | Human-readable state explanation |
| `GET` | `/causal_graph` | Causal edges and strongest causes |
| `GET` | `/alerts?limit=1..500&since=&severity=` | Alert history with filters |
| `POST` | `/alerts/test` | Asynchronous test alert; API-key gated when configured |

There are 12 `GET` routes (the dashboard is `GET /`), one `POST` route and one WebSocket endpoint. The static directory is additionally mounted at `/static`.

### WebSocket endpoint

| Path | Messages |
|------|----------|
| `/ws/vital_signs` | `{"type":"vital_signs", ...}` every second when a snapshot exists; otherwise `{"type":"heartbeat", ...}` |

The WebSocket payload contains each vital sign's name, score and label. REST remains the source for detailed components and metadata.

---

## 7. Dashboard

The dashboard is served by `GET /` from `static/dashboard.html`; `/static` exposes the static directory. The implemented UI includes light/dark themes, Ukrainian/English localization, a sticky sidebar, a composite-score ring, a six-sign radar, vital-sign cards, a composite history chart with `live`/`1h`/`6h`/`24h`/`168`-hour ranges, live tickers, alerts, causal edges and a narrative. The dashboard preserves real detail values across WebSocket ticks, marks stale data after HTTP failures, and exposes synchronized accessibility state (`21333ed`, `fbbca06`).

---

## 8. Deployment Architecture

```mermaid
graph TB
    subgraph "Single Docker Container"
        UV["FastAPI + lifespan"]
        BG["Background ingestion cycle"]
        LIVE["Live snapshot (public REST)"]
        ACC[("SQLite WAL volume")]
        DASH["static dashboard"]
    end

    subgraph "External"
        BIN["Binance Futures API"]
        EXT["Alternative.me"]
        BROWSER["Browser"]
    end

    UV --> BG
    UV --> DASH
    BG --> LIVE
    BG --> ACC
    LIVE --> BIN
    LIVE --> EXT
    BROWSER <-->|REST + WebSocket| UV
```

The container is the current MVP boundary: `Dockerfile` starts `uvicorn dpe.api.main:app`, and `docker-compose.yml` persists the database in the named volume `dpe-data` mounted at `/app/data`. A multi-instance deployment would require replacing the local SQLite file with a shared database and coordinating the background writers.

---

## 9. Security Considerations

- Webhook destinations are checked before DNS resolution and again after resolution; unsafe targets are blocked.
- Redirect following is disabled for webhook requests.
- Alert history and test-alert responses redact `webhook_url`.
- `POST /alerts/test` requires `X-API-Key` when `DPE_API_KEY` is configured and is disabled in production without a configured key.
- CORS is disabled by default and enabled only for explicitly configured origins.
- Input limits are enforced by FastAPI/Pydantic query and model constraints.
- Market values are not fabricated when the source data is unavailable.

Rate limiting, production dashboard/API authentication, secret rotation and TLS termination remain deployment work outside the current MVP.

---

## 10. Architecture Decision Records

| ADR | Decision | Status | Implemented evidence |
|-----|----------|--------|----------------------|
| ADR-001 | Use SQLite in WAL mode for MVP time-series storage | Accepted | `src/dpe/ingestion/accumulator.py`, `src/dpe/ingestion/schema.sql` |
| ADR-002 | Use a hysteresis state machine with dwell time and consecutive evaluations | Accepted | `src/dpe/state_machine/classifier.py`; thresholds 40/60/80, recovery 20/40/60, dwell 60 s, `min_consecutive=2` |
| ADR-003 | Use one weighted composite with the universal rule “higher = worse” | Accepted | `src/dpe/state_machine/classifier.py`, `src/dpe/config.py`; Liquidity is implemented as the inverse of market health |
| ADR-004 | Persist vital-signs and state history in SQLite with millisecond primary keys | Accepted | `src/dpe/ingestion/schema.sql`, `src/dpe/api/main.py` |
| ADR-005 | Run the application and ingestion history writer in one FastAPI process | Accepted | `src/dpe/api/main.py` lifespan and `_compute_vital_signs()`; `48549bc` |
| ADR-006 | Redesign the dashboard around themes, composite ring, radar and history ranges | Accepted | `static/dashboard.html`; `21333ed` |
| ADR-007 | Preserve live dashboard details and synchronize accessibility states | Accepted | `static/dashboard.html`; `fbbca06` |
| ADR-008 | Remove the unused legacy ingestion process | Accepted | legacy ingestion module and its dedicated tests removed; `1099671` |

The ADR table records decisions implemented in the current codebase. It does not claim separate ADR documents or dates that are not present in the repository.
