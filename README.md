# Digital Physiology Engine

> **Binance як живий організм.** Замість «BTC +5%» система відповідає: *«У якому фізіологічному стані організм Binance — і чому?»*

![Python 3.12](https://img.shields.io/badge/Python-3.12-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-green)
![Tests 120 passed](https://img.shields.io/badge/tests-120%20passed-brightgreen)
![Dashboard LIVE :8014](https://img.shields.io/badge/dashboard-LIVE%20%3A8014-orange)

---

## 1. Метафора організму

```
                        ┌─────────────────────────────────┐
                        │     BINANCE — ЖИВИЙ ОРГАНІЗМ     │
                        └─────────────────────────────────┘
                                     │
              ┌──────────────────────┼──────────────────────┐
              │                      │                      │
     ┌────────▼────────┐    ┌────────▼────────┐    ┌───────▼────────┐
     │  Data Layer     │    │ Processing Layer│    │ Presentation   │
     │                 │    │                 │    │ Layer          │
     │  Binance WS     │───▶│  Vital Signs    │───▶│  FastAPI REST  │
     │  (trades, depth,│    │  Engine (6)     │    │  WebSocket     │
     │   klines, liq)  │    │       │         │    │  Dashboard     │
     │  Binance REST   │    │       ▼         │    │  (Chart.js)    │
     │  (funding, OI)  │    │  State Machine  │───▶│  Alerts        │
     │  External APIs  │    │  HEALTHY→SHOCK  │    │  (webhook)     │
     │  (F&G, Gecko)   │    │       │         │    └────────────────┘
     └─────────────────┘    │  Causal Graph   │
                            │  Narrative AI   │
                            └─────────────────┘
```

**6 vital signs** — це 6 підсистем організму. Кожна оцінюється 0–100:

| Vital Sign | Що вимірює | 0 | 100 | Джерела даних |
|---|---|---|---|---|
| **Liquidity** | Глибина книги, spread, volume | Ліквідність є (healthy) | Ліквідність зникла | Order book depth, trades |
| **Volatility** | ATR-подібна метрика по klines | Спокійно | Турбулентність | Klines 1m/1h |
| **Stress** | Ліквідації + funding extremes | Спокійно | Масові ліквідації | Liquidations, funding rate |
| **Leverage** | OI / volume, funding | Консервативно | Перекредитовано | Open interest, funding |
| **Fear** | Fear & Greed + L/S ratio | Greed | Extreme Fear | Alternative.me, L/S ratio |
| **Activity** | Кількість угод, volume, OI Δ | Норма | Екстремальна активність | Trades, klines, OI |

**Composite score** = зважене середнє (weights з `config/settings.yaml`):
```
composite = 0.20*liquidity + 0.15*volatility + 0.25*stress
          + 0.15*leverage + 0.15*fear + 0.10*activity
# 0 = здоровий, 100 = критичний стрес
```

**Стани організму (з гістерезисом):**

```
HEALTHY ──(≥40)──▶ TENSION ──(≥60)──▶ STRESS ──(≥80)──▶ ACUTE_SHOCK
   ▲                 │                  │                    │
   └────(<20)────────┘                  │                    │
                     └────(<40)────────┘                    │
                                        └────(<60)──────────┘
```
Гістерезис запобігає flapping: ескалація важча, відновлення потребує сталого покращення. Мінімум 60 сек у стані перед переходом (див. `src/dpe/state_machine/classifier.py:48`).

---

## 2. Quick Start — реальний запуск за 2 хвилини

### Вимоги
Python 3.12 + [uv](https://docs.astral.sh/uv/) (рекомендовано) або pip

### Крок 1 — встановлення
```bash
git clone <repo>
cd digital-physiology-engine
uv sync
# або: pip install -e .
```

### Крок 2 — запуск API + Dashboard
```bash
# Варіант A — локально (порт 8014 — LIVE порт проєкту)
uv run uvicorn dpe.api.main:app --app-dir src --port 8014 --reload

# Варіант B — через Makefile (порт 8000 за замовчуванням)
make dev

# Варіант C — Docker
docker compose up --build
```

### Крок 3 — відкрий dashboard
```
http://localhost:8014   # якщо запускав з --port 8014
http://localhost:8000   # якщо make dev / docker compose
```

### Крок 4 — перевір API (всі ендпоїнти повертають 200)
```bash
BASE=http://localhost:8014   # або 8000

# Health — чи живий процес, скільки символів моніториться
curl -s $BASE/health | jq
# {"status":"ok","ws_connected":false,"symbols_monitored":10,...}

# Symbols — 10 USDT-M futures
curl -s $BASE/symbols | jq
# {"symbols":["btcusdt","ethusdt","solusdt",...],"count":10}

# Vital Signs — 6 показників 0–100
curl -s $BASE/vital_signs | jq
# {"liquidity":{"name":"liquidity","score":50,"label":"Neutral",...}, ...}

# State — поточний стан організму + composite
curl -s $BASE/state | jq
# {"state":"HEALTHY","composite_score":42.5,"time_in_state":12.3,"timestamp":...}

# Alerts — історія (webhook_url redacted)
curl -s "$BASE/alerts?limit=10" | jq

# Alerts з фільтром по severity
curl -s "$BASE/alerts?severity=INFO" | jq
curl -s "$BASE/alerts?limit=5&since=1714000000000" | jq

# Test alert (POST) — без DPE_API_KEY працює без auth; з ключем — header обов'язковий
curl -s -X POST $BASE/alerts/test | jq
# {"alert_id":"...","rule_id":"test","severity":"INFO","title":"Test Alert",...}

# З API-ключем:
# DPE_API_KEY=secret uv run uvicorn dpe.api.main:app --app-dir src --port 8014
curl -s -X POST $BASE/alerts/test -H "X-API-Key: secret" | jq

# Dashboard HTML
curl -s $BASE/ | head -20

# WebSocket — живий потік vital signs
# у браузері: new WebSocket("ws://localhost:8014/ws/vital_signs")
# або wscat:
npx wscat -c ws://localhost:8014/ws/vital_signs
```

> **Примітка про порт:** `config/settings.yaml:9` дефолт `8000`, `docker-compose.yml:5` мапить `8000:8000`, але LIVE dashboard проєкту працює на **8014** (запускай з `--port 8014`). Обидва порти валідні — обери один і використовуй його в `BASE`.

---

## 3. Dashboard

`GET /` віддає `static/dashboard.html` — Bootstrap 5 + Chart.js.

**Що бачиш:**
- **Header:** `Digital Physiology Engine — Real-time market organism monitoring`
- **System Health badge** (`#health-status`): `HEALTHY` (зелений) / `TENSION` (жовтий) / `STRESS` (блакитний) / `ACUTE_SHOCK` (червоний)
- **6 карток Vital Signs** (row 2–3, по 3 в ряд):
  - 🔴 Liquidity + progress-bar + `Score: X/100`
  - 🟠 Volatility
  - 🟡 Stress
  - 🟢 Leverage
  - 🔵 Fear
  - 🟣 Activity
  Кожен `progress-bar` заповнюється на `score%`, оновлюється через WebSocket.
- **State Classification** — alert-блок: `Current State: HEALTHY` + `Composite score: 0/100`
- **Real-time Chart** — `<canvas id="state-chart">` Chart.js line chart (`Composite Score` 0–100, останні 50 точок, `tension: 0.1, fill: true`)
- **WebSocket auto-reconnect:** `ws(s)://host/ws/vital_signs`, до 10 спроб з інтервалом 3с

Скриншот-опис: 6 карток з кольоровими прогрес-барами, зверху бейдж стану, внизу лінійний графік.

---

## 4. API Reference

Базовий URL: `http://localhost:8014` (або `8000`)

| Метод | Path | Опис | Auth | Response 200 |
|---|---|---|---|---|
| `GET` | `/` | Dashboard HTML (Chart.js) | ні | `text/html` |
| `GET` | `/health` | Health check | ні | `{status, ws_connected, symbols_monitored, last_vital_signs_update, last_state_check}` |
| `GET` | `/symbols` | Моніторів символи (10) | ні | `{symbols: string[], count: 10}` |
| `GET` | `/vital_signs` | 6 vital signs 0–100 | ні | `{liquidity, volatility, stress, leverage, fear, activity, timestamp}` |
| `GET` | `/state` | Стан організму + composite + time_in_state | ні | `{state: HEALTHY\|TENSION\|STRESS\|ACUTE_SHOCK, composite_score, time_in_state, timestamp}` |
| `GET` | `/alerts` | Історія алертів (newest first). Query: `limit=1..500` (def 50), `since` (ms), `severity=INFO\|WARNING\|CRITICAL` | ні | `AlertEventPublic[]` (без `webhook_url`) |
| `POST` | `/alerts/test` | Тестовий alert (async dispatch, не блокує) | `X-API-Key` якщо `DPE_API_KEY` заданий | `AlertEventPublic` (`rule_id="test"`) |
| `WS` | `/ws/vital_signs` | Push vital signs щосекунди | ні | `{type:"vital_signs", data:{liquidity:{name,score,label}...}, timestamp}` або `{type:"heartbeat"}` |

Всі REST-відповіді — JSON. Помилки: `{"detail":"..."}` (FastAPI default). `GET /alerts` і `POST /alerts/test` **не повертають `webhook_url`** — поле redacted (`src/dpe/api/main.py:94`).

**cURL шпаргалка (скопіюй цілком):**
```bash
BASE=http://localhost:8014
curl -s $BASE/health | jq
curl -s $BASE/symbols | jq
curl -s $BASE/vital_signs | jq '.liquidity, .stress'
curl -s $BASE/state | jq
curl -s "$BASE/alerts?limit=5" | jq
curl -s -X POST $BASE/alerts/test | jq
# WebSocket:
# wscat -c ws://localhost:8014/ws/vital_signs
```

---

## 5. Конфігурація

### 5.1 Пріоритет завантаження (`src/dpe/config.py:153`)
1. `config/settings.yaml` (дефолти)
2. `.env` файл
3. Environment variables (перекривають усе)

Підтримуються дві форми імен:
- **канонічна вкладена**: `DPE_ALERTS__WEBHOOK_URL`, `DPE_VITAL_SIGNS__SYMBOLS`,
  `DPE_VITAL_SIGNS__UPDATE_INTERVAL`, `DPE_SERVER__PORT`, `DPE_BINANCE__FUTURES_REST`
  (роздільник `__`), а також плоскі `DPE_DB_PATH`, `DPE_ENV`, `DPE_DEBUG`;
- **legacy (старі)**: `APP_ENV`, `APP_DEBUG`, `APP_PORT`, `BINANCE_*`,
  `ALTERNATIVE_FG_URL`, `COINGECKO_BASE_URL`, `DB_PATH`, `ALERT_*`,
  `DPE_SYMBOLS`, `DPE_VITAL_SIGNS_INTERVAL`, `DPE_STATE_CHECK_INTERVAL`.

Пріоритет: канонічна змінна → legacy змінна → YAML → вбудовані дефолти.
`DPE_VITAL_SIGNS__SYMBOLS` приймає JSON-масив (`["btcusdt","ethusdt"]`) або
comma-separated рядок (`btcusdt,ethusdt`).

### 5.2 `.env.example` — змінні оточення

| Змінна | Дефолт | Опис |
|---|---|---|
| `APP_ENV` | `development` | `development` / `staging` / `production` |
| `APP_DEBUG` | `true` | debug режим |
| `APP_PORT` | `8000` | порт (перекрий `--port 8014` в команді) |
| `BINANCE_FUTURES_WS` | `wss://fstream.binance.com` | Binance futures WS |
| `BINANCE_FUTURES_REST` | `https://fapi.binance.com` | Binance futures REST |
| `ALTERNATIVE_FG_URL` | `https://api.alternative.me/fng/` | Fear & Greed |
| `COINGECKO_BASE_URL` | `https://api.coingecko.com/api/v3` | CoinGecko trending |
| `DB_PATH` | `data/dpe.db` | SQLite шлях (WAL mode) |
| `ALERT_WEBHOOK_URL` | `` | Generic webhook (Slack/custom) |
| `ALERT_DISCORD_WEBHOOK` | `` | Discord webhook |
| `ALERT_MIN_INTERVAL_SECONDS` | `300` | Cooldown між алертами одного правила |
| `DPE_SYMBOLS` | `btcusdt,ethusdt,...` (10) | Список символів |
| `DPE_VITAL_SIGNS_INTERVAL` | `10` | Інтервал перерахунку vital signs (сек) |
| `DPE_STATE_CHECK_INTERVAL` | `30` | Інтервал перевірки стану (сек) |
| `DPE_API_KEY` | `` | Якщо задано — `POST /alerts/test` вимагає `X-API-Key` header |

Скопіюй для старту:
```bash
cp .env.example .env
# відредагуй ALERT_WEBHOOK_URL / DPE_API_KEY за потреби
```

### 5.3 `config/settings.yaml` — thresholds та state machine

```yaml
vital_signs:
  symbols: [btcusdt, ethusdt, solusdt, bnbusdt, xrpusdt, adausdt, dogeusdt, avaxusdt, linkusdt, dotusdt]
  update_interval: 10
  state_check_interval: 30

thresholds:          # для кожного vital sign — свої пороги (усі: HIGH = погано)
  liquidity: {critical: 80, warning: 60, healthy: 30}
  volatility: {critical: 90, warning: 70, healthy: 40} # HIGH = погано
  stress: {critical: 80, warning: 60, healthy: 30}
  leverage: {critical: 85, warning: 70, healthy: 40}
  fear: {critical: 90, warning: 75, healthy: 50}
  activity: {critical: 95, warning: 80, healthy: 50}

state_machine:       # гістерезис — різні пороги для ескалації та відновлення
  healthy_to_tension: 40
  tension_to_stress: 60
  stress_to_shock: 80
  shock_to_stress: 60     # відновлення: треба <60
  stress_to_tension: 40
  tension_to_healthy: 20
  min_time_in_state: 60

alerts:
  min_interval_seconds: 300
  webhook_url: ""
  discord_webhook: ""
```

Composite weights (`src/dpe/config.py:108`): `liquidity 0.20, volatility 0.15, stress 0.25, leverage 0.15, fear 0.15, activity 0.10` (сума = 1.0, валідується).

---

## 6. Архітектура — коротко

```
Data → Processing → Presentation
```

| Шар | Модуль | Файл | Відповідальність |
|---|---|---|---|
| **Data** | `BinanceWsManager` | `src/dpe/ingestion/ws_manager.py` | WS trades/depth/klines/liquidations, auto-reconnect |
| | `BinanceRestPoller` | `src/dpe/ingestion/` | Funding rates, OI, L/S ratio (кожні 5 хв) |
| | `ExternalPoller` | `src/dpe/ingestion/` | Fear & Greed, CoinGecko (кожні 30 хв) |
| | `DataAccumulator` | `src/dpe/ingestion/accumulator.py` | Sliding windows (`deque`), SQLite WAL |
| **Processing** | `Vital Signs Engine` | `src/dpe/vital_signs/` | 6 калькуляторів 0–100 + fallback 50 |
| | `StateClassifier` | `src/dpe/state_machine/classifier.py` | Composite + гістерезис + `evaluate_transition()` |
| | `Causal Graph` | `src/dpe/causal_graph/` | Кореляції між підсистемами |
| | `Narrative Engine` | `src/dpe/narrative/` | Людські пояснення стану |
| **Presentation** | `FastAPI` | `src/dpe/api/main.py` | 7 REST + 1 WS ендпоїнт |
| | `Dashboard` | `static/dashboard.html` | 6 карток + badge + Chart.js |
| | `AlertManager` | `src/dpe/alerts/manager.py` | 4 default rules, cooldown, dispatch |

**Ingestion — tiered:**
- **Real-time WS** — щосекунди → Accumulator → Vital Signs → State Machine → WS push на dashboard
- **Polling REST** — кожні 5 хв (Binance) / 30 хв (external) → SQLite → використовується в наступному циклі vital signs

Детально: `.project/ARCHITECTURE.md`

---

## 7. Alerts

**Default rules** (`src/dpe/alerts/manager.py:78`):

| Rule ID | Тригер | Severity |
|---|---|---|
| `rule_state_TENSION` | `state == TENSION` | WARNING |
| `rule_state_STRESS` | `state == STRESS` | WARNING |
| `rule_state_SHOCK` | `state == ACUTE_SHOCK` | CRITICAL |
| `rule_vital_stress_high` | `stress > 80` | WARNING |

- **Cooldown:** `min_interval_seconds` (дефолт 300с) на правило — перевіряється в `check()` перед `should_fire`.
- **Dispatch:** `async dispatch()` через `httpx.AsyncClient` (timeout 5с, `follow_redirects=False`), не кидає винятків, ставить `delivered` / `delivery_error`.
- **Два канали:** generic webhook (`ALERT_WEBHOOK_URL`) + Discord webhook (`ALERT_DISCORD_WEBHOOK`) — відправляє в обидва, якщо задані.
- **SSRF захист** (`_is_safe_webhook_url`): дозволено лише `http/https`, блокуються `localhost`, `127.0.0.1`, `::1`, `0.0.0.0`, `10/8`, `192.168/16`, `172.16-31/12`, `169.254.169.254`, `metadata.google.internal`, `is_private`/`is_loopback`/`is_link_local`.
- **Redaction (F-03):** `GET /alerts` та `POST /alerts/test` повертають `AlertEventPublic` без `webhook_url` (`src/dpe/api/main.py:110`).

**Як підключити webhook:**
```bash
# .env
ALERT_WEBHOOK_URL=https://hooks.slack.com/services/XXX/YYY/ZZZ
ALERT_DISCORD_WEBHOOK=https://discord.com/api/webhooks/XXX/YYY

# Перезапусти
uv run uvicorn dpe.api.main:app --app-dir src --port 8014 --reload

# Тест
curl -X POST http://localhost:8014/alerts/test
curl "http://localhost:8014/alerts?limit=5" | jq '.[].delivered, .[].delivery_error'

# З API-ключем (якщо DPE_API_KEY задано)
curl -X POST http://localhost:8014/alerts/test -H "X-API-Key: $DPE_API_KEY" | jq
```

---

## 8. Development

| Команда | Що робить |
|---|---|
| `make install` / `uv sync` | Встановити залежності |
| `make dev` | Запуск з reload на 8000 (`dpe.api.main:app`) |
| `uv run uvicorn dpe.api.main:app --app-dir src --port 8014 --reload` | Запуск на 8014 (LIVE) |
| `make test` / `uv run pytest -v` | 120 тестів (pytest + pytest-asyncio) |
| `make test-cov` | З покриттям |
| `make lint` | `ruff check src/ tests/` |
| `make lint-fix` | `ruff check --fix` |
| `make typecheck` | `mypy src/` (strict) |
| `make build` / `docker compose build` | Збілдити Docker |
| `make run` / `docker compose up` | Запустити в Docker (порт 8000) |
| `make clean` | Видалити `__pycache__`, `.mypy_cache` тощо |

```bash
uv run pytest -v          # 120 passed, 27 warnings
uv run ruff check src/ tests/
uv run mypy src/
docker compose up --build # http://localhost:8000
```

---

## 9. Безпека

**HIGH — виправлено (реалізовано):**
- ✅ SSRF захист webhook URL (`src/dpe/alerts/manager.py:22` — блокування private/loopback/metadata IP, лише http/https)
- ✅ Redaction `webhook_url` у всіх публічних відповідях (`AlertEventPublic`, `src/dpe/api/main.py:94`)
- ✅ `X-API-Key` gate для `POST /alerts/test` коли `DPE_API_KEY` задано (`src/dpe/api/main.py:343`)
- ✅ `follow_redirects=False` для httpx (запобігає redirect-SSRF)
- ✅ Валідація всіх входів через Pydantic (`Field(ge/le)`, `Query(ge/le)`)

**MEDIUM — залишились (не блокують MVP):**
- Rate limiting на REST/WebSocket (рекомендовано перед production)
- CORS налаштування для dashboard (зараз відкритий)
- Dashboard auth (зараз публічний, для MVP — internal network)
- Secrets rotation для webhook URLs

---

## 10. Структура проєкту

```
digital-physiology-engine/
├── README.md                 # ← цей файл
├── docs/GUIDE.md             # детальний гайд «Реальний запуск»
├── .project/
│   ├── PROJECT.md            # ціль, value prop, MVP scope
│   └── ARCHITECTURE.md       # повна архітектура (mermaid діаграми)
├── config/
│   └── settings.yaml         # thresholds, state machine, symbols
├── static/
│   └── dashboard.html        # Bootstrap + Chart.js dashboard
├── src/dpe/
│   ├── __init__.py
│   ├── main.py               # entrypoint (re-export)
│   ├── config.py             # Pydantic Settings (YAML + env + .env)
│   ├── models.py             # усі Pydantic моделі (Trade, VitalSign, State, Alert...)
│   ├── ingestion/
│   │   ├── accumulator.py    # sliding windows + SQLite WAL
│   │   ├── pipeline.py       # оркестрація WS + REST + external
│   │   ├── ws_manager.py     # Binance WS з reconnection
│   │   └── schema.sql        # DDL (klines, trades, liquidations, vital_signs_history...)
│   ├── vital_signs/
│   │   ├── liquidity.py
│   │   ├── volatility.py
│   │   ├── stress.py
│   │   ├── fear.py
│   │   ├── activity.py       # leverage — placeholder 50 (MVP)
│   │   └── __init__.py       # DEFAULT_THRESHOLDS
│   ├── state_machine/
│   │   ├── classifier.py     # StateClassifier + hysteresis
│   │   └── models.py
│   ├── causal_graph/         # кореляції між vital signs
│   ├── narrative/            # пояснення стану
│   ├── alerts/
│   │   └── manager.py        # AlertManager + SSRF + dispatch
│   ├── api/
│   │   └── main.py           # FastAPI: 7 REST + 1 WS + dashboard
│   └── dashboard/            # (static обслуговується з /static)
├── tests/
│   ├── test_api.py           # 11 тестів (health, symbols, vital_signs, state, alerts, ws)
│   ├── test_alerts.py        # 13 тестів (check, dispatch, cooldown, SSRF)
│   ├── test_config.py        # thresholds, weights, settings
│   ├── test_ingestion.py     # accumulator, schema
│   ├── test_models.py
│   ├── test_state_machine.py
│   └── test_vital_signs.py
├── data/
│   └── dpe.db                # SQLite WAL (створюється автоматично)
├── pyproject.toml            # Python 3.11+, FastAPI, uvicorn, httpx, aiosqlite...
├── uv.lock
├── Makefile                  # dev/test/lint/typecheck/build/run
├── Dockerfile                # python:3.12-slim + uv sync --frozen
├── docker-compose.yml        # app:8000 + volume dpe-data
└── .env.example              # шаблон змінних оточення
```

---

## 11. Troubleshooting

| Проблема | Рішення |
|---|---|
| `Address already in use :8014` | `fuser -k 8014/tcp` або `lsof -i :8014` → `kill -9 <pid>`; або запусти на іншому порті `--port 8015` |
| `DB path error` / `no such table` | `DB_PATH` має вказувати на існуючу директорію: `mkdir -p data && ls data/dpe.db`; WAL створюється автоматично |
| `ModuleNotFoundError: dpe` | Запускай з `--app-dir src`: `uv run uvicorn dpe.api.main:app --app-dir src --port 8014` |
| `uv: command not found` | `curl -LsSf https://astral.sh/uv/install.sh \| sh` + `source ~/.bashrc` |
| BIOSCRIBE / ingestion не стартує | Перевір `BINANCE_FUTURES_WS` доступність; WS manager має auto-reconnect — дивись логи `uvicorn` |
| Webhook не доставляється | `curl http://localhost:8014/alerts?limit=5 | jq '.[].delivery_error'` — перевір `blocked unsafe url` / `no webhook configured` |

Детальний troubleshooting — у [`docs/GUIDE.md`](docs/GUIDE.md).

---

## 12. Посилання

- Team OS: `/run/media/ihor/VanSum_Disk/AI-Team`
- Binance API: https://binance-docs.github.io/apidocs/
- ASRI (related): https://github.com/dissensus-ai/asri
- Архітектура: `.project/ARCHITECTURE.md`
- Детальний гайд: `docs/GUIDE.md`

---

*Стек: Python 3.12 · FastAPI · Pydantic · SQLite (WAL) · uv · Docker · Chart.js · WebSocket + asyncio*
