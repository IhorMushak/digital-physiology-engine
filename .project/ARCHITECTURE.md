# Architecture — Digital Physiology Engine

## Status: Complete
## Author: Solution Architect
## Date: 2026-08-26

---

## 1. System Overview

Digital Physiology Engine (DPE) monitors Binance as a living organism with interconnected subsystems.
Instead of tracking individual assets, it tracks the **health of the entire market ecosystem**.

```mermaid
graph TB
    subgraph "Data Layer"
        BWS["Binance WebSocket<br/>(trades, depth, klines, liquidations)"]
        BREST["Binance REST<br/>(funding rates, open interest, L/S ratio)"]
        EXT["External APIs<br/>(Fear&Greed, CoinGecko)"]
    end

    subgraph "Processing Layer"
        NORM["Normalizer<br/>Raw → Accumulated"]
        VS["Vital Signs Engine<br/>6 subsystem scores"]
        SM["State Machine<br/>HEALTHY → TENSION → STRESS → SHOCK"]
        CG["Causal Graph<br/>subsystem interactions"]
        NE["Narrative Engine<br/>human-readable explanations"]
    end

    subgraph "Presentation Layer"
        API["FastAPI REST<br/>/api/v1/*"]
        WSS["WebSocket Server<br/>/ws/*"]
        DASH["Dashboard<br/>HTML + Chart.js"]
        ALERT["Alert System<br/>webhooks"]
    end

    BWS --> NORM
    BREST --> NORM
    EXT --> NORM
    NORM --> VS
    VS --> SM
    VS --> CG
    SM --> NE
    VS --> API
    SM --> API
    CG --> API
    NE --> API
    API --> WSS
    WSS --> DASH
    SM --> ALERT
```

### Key Design Decisions

- **Binance as single organism** — MVP monitors 10 USDT-M futures symbols
- **6 Vital Signs** — each subsystem scored 0-100 (100 = most stressed)
- **Composite score** — weighted combination driving state classification
- **Hysteresis** — different thresholds for escalation vs recovery (prevents flapping)
- **SQLite MVP** — ready to migrate to PostgreSQL/TimescaleDB

---

## 2. Layer Breakdown

### 2.1 Data Layer (`src/dpe/ingestion/`)

**Responsibility**: Raw data acquisition from Binance and external APIs.

| Source | Protocol | Data | Frequency |
|--------|----------|------|-----------|
| Binance WS `/public/ws` | WebSocket | Aggregated trades, partial book depth | Real-time |
| Binance WS `/market/ws` | WebSocket | Liquidations, klines | Real-time |
| Binance REST `/fapi/v1` | HTTP polling | Funding rates, open interest | Every 5 min |
| Binance REST `/futures/data` | HTTP polling | Long/short ratio, taker volume | Every 5 min |
| Alternative.me | HTTP polling | Fear & Greed Index | Every 30 min |
| CoinGecko | HTTP polling | Trending coins | Every 30 min |

**Rate budget**: ~500 weight/min of 6000 available (8.3%).

**Components**:
- `BinanceWsManager` — manages WebSocket connections with reconnection
- `BinanceRestPoller` — HTTP polling with rate limit tracking
- `ExternalPoller` — external API polling
- `Accumulator` — maintains sliding windows of recent data in memory

### 2.2 Processing Layer

#### 2.2.1 Normalizer (`src/dpe/ingestion/normalizer.py`)
Converts raw market events into normalized, accumulation-ready formats.

#### 2.2.2 Vital Signs Engine (`src/dpe/vital_signs/`)
Calculates 6 subsystem scores (0-100).

| Vital Sign | Data Sources | Score Direction |
|------------|-------------|-----------------|
| **Liquidity** | Order book depth, spread, trade volume | LOW = bad (0=worst) |
| **Volatility** | Kline ranges, ATR-like measure | HIGH = bad (100=worst) |
| **Stress** | Liquidation volume, funding rate extremes | HIGH = bad |
| **Leverage** | Open interest vs volume, funding rates | HIGH = bad |
| **Fear** | Fear & Greed Index, long/short ratio | HIGH = bad |
| **Activity** | Trade count, volume, OI changes | HIGH = bad |

#### 2.2.3 State Machine (`src/dpe/state_machine/`)
Classifies overall organism state based on composite score.

#### 2.2.4 Causal Graph (`src/dpe/causal_graph/`)
Tracks how subsystems influence each other over time.

#### 2.2.5 Narrative Engine (`src/dpe/narrative/`)
Generates human-readable explanations of state changes.

### 2.3 Presentation Layer

#### 2.3.1 REST API (`src/dpe/api/`)
FastAPI endpoints for dashboard and external consumers.

#### 2.3.2 WebSocket Server (`src/dpe/api/ws.py`)
Real-time push of vital signs and state changes to dashboard.

#### 2.3.3 Dashboard (`src/dpe/dashboard/`)
HTML + Chart.js live dashboard showing vital signs gauges and state timeline.

#### 2.3.4 Alerts (`src/dpe/alerts/`)
Webhook-based alerting on state changes (Discord, generic).

---

## 3. Data Flow

### 3.1 Real-time Flow (every tick)

```mermaid
sequenceDiagram
    participant WS as Binance WS
    participant ACC as Accumulator
    participant VS as Vital Signs
    participant SM as State Machine
    participant API as FastAPI
    participant WS2 as Dashboard WS

    loop Every update_interval (10s)
        WS->>ACC: trades, depth, klines, liquidations
        ACC->>VS: accumulated window data
        VS->>VS: calculate 6 scores
        VS->>SM: VitalSignsSnapshot
        SM->>SM: classify state
        SM->>API: state change (if any)
        API->>WS2: push update
    end
```

### 3.2 Polling Flow (every 5-30 min)

```mermaid
sequenceDiagram
    participant REST as Binance REST
    participant EXT as External APIs
    participant POLL as Poller
    participant DB as SQLite

    loop Every 5 min
        REST->>POLL: funding rates, OI, L/S ratio
        POLL->>DB: store history
    end

    loop Every 30 min
        EXT->>POLL: Fear & Greed
        POLL->>DB: store history
    end
```

---

## 4. Component Descriptions

### 4.1 Accumulator

Maintains **sliding windows** in memory for each data type:

| Window | Duration | Purpose |
|--------|----------|---------|
| Trades | 5 min | Volume, count, buy/sell ratio |
| Order Book | Current snapshot | Depth, spread analysis |
| Klines | 1 hour | Volatility calculation |
| Liquidations | 15 min | Stress indicator |
| Funding Rates | Last 8 intervals | Leverage/stress |
| Open Interest | Last 8 intervals | Leverage/activity |

Windows are stored as `deque` collections with max size limits.

### 4.2 Vital Signs Calculators

Each calculator:
1. Reads from Accumulator windows
2. Normalizes raw data to 0-100 scale
3. Returns a `VitalSign` with score + metadata

The **composite score** is a weighted average where weights emphasize "bad direction":

```
composite = (
    0.20 * liquidity_score +    # low liquidity = high stress
    0.15 * volatility_score +   # high volatility = high stress
    0.25 * stress_score +       # high stress = high stress
    0.15 * leverage_score +     # high leverage = high stress
    0.15 * fear_score +         # high fear = high stress
    0.10 * activity_score       # extreme activity = high stress
)
```

### 4.3 State Machine

```mermaid
stateDiagram-v2
    [*] --> HEALTHY
    HEALTHY --> TENSION : composite >= 40
    TENSION --> STRESS : composite >= 60
    STRESS --> ACUTE_SHOCK : composite >= 80
    ACUTE_SHOCK --> STRESS : composite < 60
    STRESS --> TENSION : composite < 40
    TENSION --> HEALTHY : composite < 20
```

**Hysteresis** prevents flapping:
- Escalation thresholds are higher (harder to escalate)
- Recovery thresholds are lower (need sustained improvement)
- Minimum time in state: 60 seconds before any transition

### 4.4 Causal Graph

Directed graph where:
- **Nodes** = subsystems (6 vital signs)
- **Edges** = measured correlations over rolling window
- **Edge weight** = strength of correlation (-1 to +1)
- **Edge lag** = typical delay before influence manifests

Updated every state check interval using cross-correlation of recent score histories.

---

## 5. Database Schema

SQLite with WAL mode for concurrent reads.

**Tables**:
- `klines` — candlestick data (time series)
- `trades` — aggregated trades (recent, rolling window)
- `liquidations` — liquidation events (recent, rolling window)
- `funding_rates` — funding rate history
- `open_interest` — open interest history
- `vital_signs_history` — all 6 scores over time
- `state_history` — state transitions
- `alerts_log` — alert dispatch history

All tables use `REAL` for Unix timestamps (sub-second precision, index-friendly).

See `src/dpe/ingestion/schema.sql` for full DDL.

---

## 6. Project Structure

```
src/dpe/
├── __init__.py              # Package root
├── main.py                  # Application entrypoint
├── config.py                # Pydantic Settings (loads .env + settings.yaml)
├── models.py                # All Pydantic data models
├── ingestion/
│   ├── __init__.py
│   ├── schema.sql           # SQLite DDL
│   ├── database.py          # SQLite connection manager
│   ├── binance_ws.py        # WebSocket manager
│   ├── binance_rest.py      # REST poller
│   ├── external.py          # External API poller
│   └── accumulator.py       # Sliding window accumulator
├── vital_signs/
│   ├── __init__.py
│   ├── base.py              # Base calculator interface
│   ├── liquidity.py         # Liquidity score
│   ├── volatility.py        # Volatility score
│   ├── stress.py            # Stress score
│   ├── leverage.py          # Leverage score
│   ├── fear.py              # Fear score
│   ├── activity.py          # Activity score
│   └── engine.py            # Aggregates all 6 calculators
├── state_machine/
│   ├── __init__.py
│   └── models.py            # State enum, transition rules, composite scorer
├── causal_graph/
│   ├── __init__.py
│   └── engine.py            # Causal graph computation
├── narrative/
│   ├── __init__.py
│   └── engine.py            # Narrative generation
├── api/
│   ├── __init__.py
│   ├── app.py               # FastAPI app factory
│   ├── routes.py            # REST endpoints
│   └── ws.py                # WebSocket handlers
├── dashboard/
│   ├── __init__.py
│   └── static/              # HTML + JS + CSS
├── alerts/
│   ├── __init__.py
│   └── dispatcher.py        # Alert dispatching
```

---

## 7. API Design

### REST Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/v1/health` | System health check |
| `GET` | `/api/v1/vital-signs` | Current 6 vital sign scores |
| `GET` | `/api/v1/vital-signs/history` | Historical vital signs (query: hours, symbol) |
| `GET` | `/api/v1/state` | Current organism state + composite score |
| `GET` | `/api/v1/state/history` | State transition history |
| `GET` | `/api/v1/causal-graph` | Current causal relationships |
| `GET` | `/api/v1/alerts` | Alert history (query: limit, since) |
| `GET` | `/api/v1/symbols` | Monitored symbols + status |

### WebSocket Endpoints

| Path | Event | Payload |
|------|-------|---------|
| `/ws/vital-signs` | `vital_signs_update` | Full VitalSignsSnapshot |
| `/ws/state` | `state_change` | OrganismState with transition info |

### Response Format

All REST responses follow:
```json
{
  "ok": true,
  "data": { ... },
  "timestamp": "2026-08-26T12:00:00Z"
}
```

Error responses:
```json
{
  "ok": false,
  "error": "description",
  "timestamp": "2026-08-26T12:00:00Z"
}
```

---

## 8. Deployment Architecture

```mermaid
graph TB
    subgraph "Docker Container"
        UV["uvicorn<br/>FastAPI"]
        WS["WebSocket<br/>Manager"]
        POLL["Pollers<br/>(REST + External)"]
        PROC["Processing<br/>Engine"]
        DB[("SQLite<br/>WAL mode")]
    end

    subgraph "External"
        BIN["Binance API"]
        EXT2["External APIs"]
        DASH["Browser<br/>Dashboard"]
    end

    BIN <-->|WebSocket| WS
    BIN <-->|HTTP| POLL
    EXT2 <-->|HTTP| POLL
    DB <--> PROC
    DASH <-->|HTTP + WS| UV
```

**Container**: Single Docker container (MVP).
**Data**: SQLite file mounted as volume for persistence.
**Scaling**: Horizontal via multiple containers (future, needs external DB).

---

## 9. Security Considerations

- No authentication required for public Binance APIs
- Dashboard served on internal network only (MVP)
- Webhook URLs stored in environment variables, not config files
- No user data collected or stored
- Rate limiting on all external API calls
- Input validation on all API endpoints (Pydantic models)

---

## 10. ADR Proposals

| ADR | Title | Status |
|-----|-------|--------|
| ADR-001 | SQLite as MVP database with WAL mode | Proposed |
| ADR-002 | Hysteresis state machine for state classification | Proposed |
| ADR-003 | Weighted composite score for vital signs | Proposed |
| ADR-004 | In-memory sliding windows for accumulator | Proposed |
| ADR-005 | Single-container Docker deployment (MVP) | Proposed |

These ADRs should be formally documented by the ADRWriter agent.
