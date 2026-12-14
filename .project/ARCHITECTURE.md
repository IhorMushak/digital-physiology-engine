# Architecture — Digital Physiology Engine

## Status: Complete
## Author: Solution Architect
## Date: 2026-12-11

---

## 1. System Overview

Digital Physiology Engine (DPE) monitors Binance Futures as a living organism with interconnected subsystems. Instead of tracking individual assets, it calculates six stress-oriented vital signs, classifies the organism state, derives causal relationships from the stored history, and exposes the result through a FastAPI API and a browser dashboard.

The implemented runtime has one FastAPI process. Its lifespan starts the background cycle that refreshes market data, computes the vital signs, evaluates the gated state, writes the history tables, stores the snapshot open interest and evaluates the alert rules. There is no separate ingestion process.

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
- **Asymmetric transition gate** — escalation applies on the first evaluation, recovery has to be earned (dwell plus two consecutive candidates). The gate is advanced only by the background cycle (`d1de697`).
- **History is owned by the API background cycle** — `_compute_vital_signs()` is shared by the background cycle and the REST endpoints, and `_persist_history()` is the single writer of `vital_signs_history` and `state_history` (`48549bc`). The same cycle stores the snapshot open interest and evaluates the alert rules (`5b72011`).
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

The WebSocket manager and the two pollers remain available as reusable components in `src/dpe/ingestion/ws_manager.py`, but nothing in `src/` starts them — the module docstring states explicitly that it is not wired into the runtime. Consequently `GET /health` reports `ws_connected=false` in the default runtime.

The only raw-market table the runtime writes is `open_interest`: after each sample the background cycle stores the live snapshot value for `btcusdt` with the sample timestamp as key, so stress can compare the current value with the previous cycles (`5b72011`). The other raw series (`klines`, `trades`, `liquidations`, `funding_rates`, `long_short_ratios`, `taker_volumes`, `fear_greed_index`) have no writer in the current runtime; the vital signs are computed from the cached live snapshot.

### 2.2 Processing Layer

#### 2.2.1 Vital signs (`src/dpe/vital_signs/`)

| Vital sign | File | Main inputs | Meaning of a higher score |
|------------|------|-------------|-----------------------------|
| Liquidity | `liquidity.py` | order-book spread and depth | worse liquidity / thinner book |
| Volatility | `volatility.py` | realized volatility from 1m klines | more volatile market |
| Stress | `stress.py` | liquidation velocity, open-interest change, spread-widening component (currently a placeholder) | more systemic stress |
| Leverage | `leverage.py` | funding rate, long/short imbalance | more leverage risk |
| Fear | `fear.py` | Fear & Greed index and history | more fear (the raw F&G index is inverted) |
| Activity | `activity.py` | volume/trade baseline from klines and ticker, trade events | busier, less typical market |

All six calculators return a `VitalSign` with score, label, components, metadata and calculation timestamp. The universal convention is **higher = worse**. This includes Liquidity: the implementation computes market health and then returns `100 - health`. Activity is relative to the market's own baseline (ratio 1 → 50 points, every doubling → +25 points) and stays neutral (50) when no baseline is available.

If a calculator raises, `_compute_vital_signs()` substitutes a neutral `VitalSign` with score 50 and `metadata={"fallback": True}`; no market value is invented.

**Stress inputs in the current runtime.** The open-interest component is a real measurement: the calculator compares the live snapshot value with the previous stored sample, and the background cycle writes one `open_interest` row per cycle (`5b72011`), so `oi_change_pct` becomes meaningful once at least two samples exist. The liquidation-velocity component stays at 0 in the current runtime, because no component writes the `liquidations` table — the liquidation-driven part of the stress score is therefore still unmeasured, and the most severe stress signals (liquidation cascades) are not represented in the score yet. The spread-widening component remains a placeholder (`0`).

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

`evaluate_transition()` applies the asymmetric transition gate (`d1de697`):

- **escalation** (candidate more severe than the current state) applies on the first evaluation — `escalation_dwell_seconds` defaults to `0` and `min_consecutive` is not required;
- **recovery** (candidate less severe) has to be earned: the current state must be held for `recovery_dwell_seconds` (default `60`) **and** the same lower candidate must be seen `min_consecutive = 2` times in a row;
- the legacy symmetric gate is still available: passing `min_time_in_state` explicitly to `StateClassifier(...)` applies it to both directions (`state_machine.min_time_in_state` stays in the settings as a deprecated key).

**Runtime behaviour.** `evaluate_transition()` is the runtime path of the background cycle (`_evaluate_gated_state()` in `src/dpe/api/main.py`): the gated state and composite are the values persisted in the history tables and the values the alert check sees. The gate advances only inside the cycle — `GET /state` serves the gated state from the last cycle and REST polling never advances it, while `GET /vital_signs` still classifies directly (`_classify_snapshot()`) for its own alert check.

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

Rule evaluation supports a per-rule cooldown (default 300 seconds) and keeps up to 1000 alert events in memory. Rules are evaluated by the background cycle right after the history is persisted (`5b72011`), so a running instance notifies even when no dashboard is attached, and they are still evaluated on `GET /vital_signs` and `GET /state`. The per-rule cooldown of the shared `AlertManager` deduplicates the two paths. Dispatch is asynchronous, never raises to the caller, and can target a generic webhook and a Discord webhook. Before every request, the SSRF guard applies static URL validation and DNS resolution, rejecting loopback, private, link-local, reserved, metadata and other unsafe targets. Redirects are disabled. Public alert responses redact `webhook_url`; the same redaction is applied at the source, so `delivery_error` and the dispatch logs contain only the HTTP status and a `scheme://host` form — never the webhook path or token (`6a02411`).

Dispatch targets are resolved in a fixed order: a rule-specific URL wins outright, then a per-alert override, and otherwise the singular global value plus every entry of the rotation lists `webhook_urls` / `discord_webhooks` (JSON or comma-separated, deduplicated). The dual-slot lists allow a webhook to be rotated without a delivery gap: add the new URL, verify delivery, then revoke the old one (`01cc35b`).

### 2.3 API hardening layer (`src/dpe/api/ratelimit.py`)

`RateLimitMiddleware` is a pure-ASGI middleware that runs in front of the FastAPI app and keeps
per-client token buckets for both HTTP requests and the WebSocket handshake. Every request spends
one token of its endpoint class and one token of the shared `global` bucket; the WebSocket
handshake spends only its `ws-connect` budget. Buckets refill at `sustained / window` tokens per
second and hold `burst` tokens instantaneously.

| Class | Endpoints | Sustained | Burst |
|-------|-----------|-----------|-------|
| `cheap` | remaining GET routes (e.g. `/health`, `/symbols`, `/alerts`) | 120 / 60 s | 30 |
| `read-light` | `/vital_signs`, `/state` | 60 / 60 s | 20 |
| `expensive` | `/tickers`, `/narrative`, `/causal_graph`, `/vital_signs/history`, `/state/history` | 60 / 60 s | 15 |
| `mutate` | `POST /alerts/test` | 5 / 60 s | 2 |
| `ws-connect` | `/ws/vital_signs` handshake | 30 / 60 s | 10 |
| `global` | all HTTP requests together | 300 / 60 s | 60 |

An exhausted budget returns `429` with a `Retry-After` header; the WebSocket handshake is closed
with code `1008`. `expensive` routes additionally pass a concurrency semaphore (4) that caps the
number of simultaneous downstream (Binance/LLM) calls. The client key is the direct peer address;
`X-Forwarded-For` is honoured only when the peer itself is a configured trusted proxy, in which
case the rightmost non-trusted, IP-valid entry is used (malformed input falls back to the peer).
Idle buckets are evicted, so the bucket map cannot grow without bound. The limiter is enabled by
default and can be switched off with `DPE_RATE_LIMIT__ENABLED=false`; the test suite opts out by
default through `tests/conftest.py` (`de5622b`).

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
    participant AL as AlertManager
    participant API as REST/WS API

    APP->>BG: start _background_ingestion_loop()
    loop Every update_interval (minimum 5 s; default 10 s)
        BG->>LIVE: refresh cached Binance snapshot
        BG->>ACC: read liquidations, klines, OI history
        BG->>VS: _compute_vital_signs(accumulator)
        VS-->>BG: six VitalSign values
        BG->>SM: composite + gated state (evaluate_transition)
        BG->>ACC: _persist_history()
        ACC-->>BG: vital_signs_history + state_history
        BG->>ACC: store_open_interest() from the snapshot
        BG->>AL: check() + async dispatch
        BG->>API: update last_vital_signs / last_state_check
        API-->>API: REST snapshots and /ws/vital_signs updates
    end
```

The cycle runs independently of external HTTP traffic. `GET /vital_signs` and `GET /state` serve values but do not write history. This behavior was introduced in `48549bc` and is covered by `tests/test_background_ingestion.py`. The open-interest store and the alert evaluation were added in `5b72011`; the gated state evaluation in `d1de697`.

### 3.2 Live snapshot cache

`_fetch_live_snapshot_cached()` keeps the market snapshot in memory. Its TTL equals `vital_signs.update_interval` by default (minimum 1 s) and it is protected by an `asyncio.Lock`, so frequent dashboard requests do not multiply outbound Binance calls. The background cycle refreshes the cache before each sample and stores the snapshot open interest in the accumulator afterwards, so the next cycles can measure a real OI change; `GET /vital_signs` reuses the same cache when the accumulator has no recent klines.

### 3.3 Tickers cache

`GET /tickers` fetches three symbols with two REST calls each, so an unguarded call would issue up
to six outbound Binance requests. `_get_tickers_cached()` adds a 5-second TTL cache with a
single-flight lock: concurrent callers wait for the first fetch instead of starting their own, so
eight simultaneous dashboard polls produce one upstream fetch (`6a02411`).

---

## 4. Storage

SQLite runs in WAL mode with `synchronous=NORMAL`. `DataAccumulator` creates one connection per thread and releases all registered connections on shutdown.

Primary tables defined in `src/dpe/ingestion/schema.sql`:

- raw market series: `klines`, `trades`, `liquidations`;
- polled series: `funding_rates`, `open_interest`, `long_short_ratios`, `taker_volumes`, `fear_greed_index`;
- processed series: `vital_signs_history`, `state_history`;
- alerts: `alerts_log`.

`vital_signs_history` and `state_history` use the millisecond timestamp as the primary key, which makes repeated persistence of the same sample idempotent. The schema and accumulator support migration from legacy table shapes.

`open_interest` is the only raw market table the runtime writes: the background cycle stores the live snapshot value for `btcusdt` with the sample timestamp as key, so `(symbol, timestamp)` deduplicates a repeated store of the same sample. The remaining raw series (`klines`, `trades`, `liquidations`, `funding_rates`, `long_short_ratios`, `taker_volumes`, `fear_greed_index`) have no writer in the current runtime.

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
│   ├── main.py                  # FastAPI app, lifespan, REST, WebSocket, dashboard
│   └── ratelimit.py             # pure-ASGI token buckets per client and endpoint class
├── ingestion/
│   ├── __init__.py
│   ├── accumulator.py           # SQLite WAL accumulator
│   ├── ws_manager.py            # Binance WS + REST/external pollers (not wired into the runtime)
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
│   ├── classifier.py            # composite, hysteresis, asymmetric transition gate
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
uvicorn dpe.api.main:app --app-dir src --no-server-header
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
| `GET` | `/support` | Optional, operator-configured donation links (JSON); human page at `/static/support.html` |
| `GET` | `/vital_signs` | Current six vital signs (direct classification; does not advance the transition gate) |
| `GET` | `/state` | Gated state from the last background cycle, composite score, and time in state |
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

**Production edge.** A second, optional stack in `deploy/` adds a Caddy reverse proxy in front of the app (`fbfbb2e`):

```mermaid
graph LR
    BR["Browser"] -->|443 / 80| CAD["Caddy container<br/>auto-TLS, security headers"]
    CAD -->|HTTP 8000 (internal network 172.30.0.0/24)| APP["app container<br/>expose 8000 only"]
    APP --> ACC2[("dpe-data volume")]
```

`deploy/docker-compose.prod.yml` starts the `app` service with `expose: 8000` only — the app port is never published to the host — and the `caddy` service with `80:80`, `443:443` and `443:443/udp` (HTTP/3). The two services share the bridge network `prodnet` (`172.30.0.0/24`) with static addresses: Caddy `172.30.0.2`, app `172.30.0.3`. Caddy terminates TLS (ACME via `{$DOMAIN}`) and proxies to `app:8000`; the app runs uvicorn with `--proxy-headers --forwarded-allow-ips 172.30.0.2` so that the trusted proxy address matches the rate-limiter configuration. `deploy/README.md` holds the deployment runbook (DNS, firewall, `.env`, start, verification). The domain, DNS records and the VPS itself are still operator work — the repository provides the stack, not the infrastructure.

---

## 9. Security Considerations

- Webhook destinations are checked before DNS resolution and again after resolution; unsafe targets are blocked.
- Redirect following is disabled for webhook requests.
- Alert history and test-alert responses redact `webhook_url`; the same redaction is applied to `delivery_error` and to the dispatch logs at the source, so webhook URLs and tokens never reach a response or a log line (`6a02411`).
- `POST /alerts/test` requires `X-API-Key` when `DPE_API_KEY` is configured and is disabled in production without a configured key.
- CORS is disabled by default and enabled only for explicitly configured origins.
- Input limits are enforced by FastAPI/Pydantic query and model constraints.
- Market values are not fabricated when the source data is unavailable.
- App-level rate limiting protects the public read-only surface: per-client token buckets per endpoint class, `429` with `Retry-After`, a concurrency cap on the expensive routes and a kill switch in the environment (`de5622b`).
- The WebSocket endpoint enforces a same-origin handshake (missing or foreign `Origin` → close `1008`), caps concurrent connections globally (200) and per client IP (5, close `1013`) and drops clients whose send exceeds 5 seconds; the dashboard reconnects with an exponential backoff from 3 s to 30 s (`58623a0`).
- Every HTTP response carries `Content-Security-Policy-Report-Only`, `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy` and `Permissions-Policy`; `Strict-Transport-Security` is added only for https requests (`6a02411`).
- In production (`APP_ENV=production`) the interactive docs and the OpenAPI schema are disabled, so `/docs`, `/redoc` and `/openapi.json` do not exist (`6a02411`).
- Webhook rotation without a delivery gap is supported by the dual-slot dispatch lists and documented in `docs/GUIDE.md` (§5.3) (`01cc35b`).
- TLS termination is provided by the Caddy edge of the production stack; the domain, DNS and the host are operator work (`fbfbb2e`).

**Access model.** The public surface is read-only and intentionally unauthenticated; only `POST /alerts/test` is protected by `X-API-Key`. The limits above are the compensating control for the unauthenticated read surface; API tokens for a paid tier remain a future, product-gated decision.

---

## 10. Architecture Decision Records

| ADR | Decision | Status | Implemented evidence |
|-----|----------|--------|----------------------|
| ADR-001 | Use SQLite in WAL mode for MVP time-series storage | Accepted | `src/dpe/ingestion/accumulator.py`, `src/dpe/ingestion/schema.sql` |
| ADR-002 | Use a hysteresis state machine with an asymmetric transition gate | Accepted | `src/dpe/state_machine/classifier.py`; thresholds 40/60/80, recovery 20/40/60; `escalation_dwell_seconds=0` (immediate), `recovery_dwell_seconds=60` plus `min_consecutive=2`; legacy symmetric `min_time_in_state` retained; `d1de697` |
| ADR-003 | Use one weighted composite with the universal rule “higher = worse” | Accepted | `src/dpe/state_machine/classifier.py`, `src/dpe/config.py`; Liquidity is implemented as the inverse of market health |
| ADR-004 | Persist vital-signs and state history in SQLite with millisecond primary keys | Accepted | `src/dpe/ingestion/schema.sql`, `src/dpe/api/main.py` |
| ADR-005 | Run the application and ingestion history writer in one FastAPI process | Accepted | `src/dpe/api/main.py` lifespan and `_compute_vital_signs()`; `48549bc` |
| ADR-006 | Redesign the dashboard around themes, composite ring, radar and history ranges | Accepted | `static/dashboard.html`; `21333ed` |
| ADR-007 | Preserve live dashboard details and synchronize accessibility states | Accepted | `static/dashboard.html`; `fbbca06` |
| ADR-008 | Remove the unused legacy ingestion process | Accepted | legacy ingestion module and its dedicated tests removed; `1099671` |
| ADR-009 | Give the background cycle ownership of open-interest persistence and alert evaluation | Accepted | `src/dpe/api/main.py` `_run_background_ingestion()`: `store_open_interest` per cycle plus `alert_manager.check()` with async dispatch; REST evaluation kept, per-rule cooldown deduplicates; `5b72011` |
| ADR-010 | Serve a public read-only API without authentication, compensated by app-level rate limiting and a Caddy TLS edge | Accepted | `src/dpe/api/ratelimit.py` (per-client token buckets, `429` + `Retry-After`, concurrency cap on expensive routes, env kill switch) and `deploy/` (Caddy auto-TLS, app port published only internally); `de5622b`, `fbfbb2e` |

The ADR table records decisions implemented in the current codebase. It does not claim separate ADR documents or dates that are not present in the repository.
