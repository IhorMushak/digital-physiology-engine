# Digital Physiology Engine

> **Binance як живий організм.** Замість «BTC +5%» система відповідає: *«У якому фізіологічному стані організм Binance — і чому?»*

![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-green)
![Tests 275 passed](https://img.shields.io/badge/tests-275%20passed-brightgreen)
![mypy strict](https://img.shields.io/badge/mypy-strict%20clean-brightgreen)
![ruff](https://img.shields.io/badge/ruff-clean-brightgreen)
![License MIT](https://img.shields.io/badge/license-MIT-blue)
[![CI](https://github.com/IhorMushak/digital-physiology-engine/actions/workflows/ci.yml/badge.svg)](https://github.com/IhorMushak/digital-physiology-engine/actions/workflows/ci.yml)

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
     │  Binance public │───▶│  Vital Signs    │───▶│  FastAPI REST  │
     │  (depth, klines,│    │  Engine (6)     │    │  WebSocket     │
     │   funding, OI)  │    │       │         │    │  Dashboard     │
     │  External API   │    │       ▼         │    │  (Chart.js)    │
     │  (F&G)          │    │  State Machine  │───▶│  Alerts        │
     │  SQLite history │    │  HEALTHY→SHOCK  │    │  (webhook)     │
     │                 │    │       │         │    └────────────────┘
     └─────────────────┘    │  Causal Graph   │
                            │  Narrative AI   │
                            └─────────────────┘
```

**6 vital signs** — це 6 підсистем організму. Кожна оцінюється 0–100:

| Vital Sign | Що вимірює | 0 | 100 | Джерела даних |
|---|---|---|---|---|
| **Liquidity** | Глибина книги, spread, volume | Ліквідність є (healthy) | Ліквідність зникла | Order book depth, trades |
| **Volatility** | ATR-подібна метрика по klines | Спокійно | Турбулентність | Klines 1m/1h |
| **Stress** | Ліквідації + зміна open interest | Спокійно | Масові ліквідації / різкий рух OI | Liquidations, open interest |
| **Leverage** | OI / volume, funding | Консервативно | Перекредитовано | Open interest, funding |
| **Fear** | Fear & Greed + L/S ratio | Greed | Extreme Fear | Alternative.me, L/S ratio |
| **Activity** | Кількість угод, volume, OI Δ | Норма | Екстремальна активність | Trades, klines, OI |

> **Універсальна конвенція: вище = гірше** для всіх шести vital signs (0 = спокій, 100 = критична ситуація).
> Тому `Fear` = `100 − Fear & Greed index` (індекс 100 = Greed → score 0; індекс 0 = Extreme Fear → score 100),
> а `Liquidity` 0 = глибока книга, 100 = ліквідність зникла.
> `Activity` вимірюється **відносно власного baseline ринку**: ratio 1 → 50 балів, кожне подвоєння → +25;
> без baseline (немає історії свічок і 24h ticker) компонент лишається нейтральним (50), а не «нульовим».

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
Гістерезис запобігає flapping: ескалація важча, відновлення потребує сталого покращення.
Асиметричний gate переходів (2B, `d1de697`): **ескалація** застосовується одразу на першій
оцінці (`escalation_dwell_seconds` = 0, `min_consecutive` не вимагається), **відновлення** — лише
після `recovery_dwell_seconds` (дефолт **60 с**) у поточному стані **і** `min_consecutive`
(дефолт **2**) послідовних оцінок того самого нижчого кандидата. Гейт рухає **лише**
background-цикл: `GET /state` віддає гейтований стан з останнього циклу, а REST-полінг гейт
не просуває. Легаси-ключ `min_time_in_state` (deprecated) лишається: якщо передати його явно в
`StateClassifier(...)`, діє симетричний gate для обох напрямків — див.
`src/dpe/state_machine/classifier.py`.

---

## 2. Quick Start — реальний запуск за 2 хвилини

### Вимоги
Python 3.12 + [uv](https://docs.astral.sh/uv/) (рекомендовано) або pip

### Крок 1 — встановлення
```bash
git clone <repo>
cd digital-physiology-engine
uv sync --frozen          # точні версії з uv.lock (рекомендовано)
# або: pip install -e .
```

> `uv.lock` і `pyproject.toml` — в репозиторії, тож чистий клон піднімається без ручного
> підбору версій. `uv sync` (без `--frozen`) теж працює, але може оновити lock-файл.

### Крок 2 — запуск API + Dashboard
```bash
# Варіант A — локально (порт 8014 — LIVE порт проєкту)
uv run uvicorn dpe.api.main:app --app-dir src --port 8014 --reload --no-server-header

# Варіант B — через Makefile (порт 8000 за замовчуванням)
make dev

# Варіант C — Docker
docker compose up --build
```

> **Docker:** образ збирається з `uv.lock` (`uv sync --frozen --no-dev`), у compose монтується
> **лише** volume з БД (`dpe-data:/app/data`) — bind mount `.:/app` не використовується, бо він
> затирав би `.venv` всередині образу. `.env` в compose **необов'язковий** (`required: false`).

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
# DPE_API_KEY=secret uv run uvicorn dpe.api.main:app --app-dir src --port 8014 --no-server-header
curl -s -X POST $BASE/alerts/test -H "X-API-Key: secret" | jq

# Live tickers (Binance, без auth)
curl -s $BASE/tickers | jq

# Наратив стану
curl -s $BASE/narrative | jq

# Causal graph (реальні часові вікна й лаги)
curl -s $BASE/causal_graph | jq

# Історія vital signs / станів
curl -s "$BASE/vital_signs/history?hours=1" | jq
curl -s "$BASE/state/history?hours=1" | jq

# Dashboard HTML
curl -s $BASE/ | head -20

# WebSocket — живий потік vital signs
# у браузері: new WebSocket("ws://localhost:8014/ws/vital_signs")
# або wscat:
npx wscat -c ws://localhost:8014/ws/vital_signs
```

> **`/alerts/test` у production:** якщо `DPE_ENV=production` і `DPE_API_KEY` не задано —
> ендпоїнт повертає **503** (`alerts test endpoint is disabled: DPE_API_KEY is not configured`).
> Незахищений POST у production не доступний ніколи.

> **Примітка про порт:** `config/settings.yaml` має дефолт `8000`, `docker-compose.yml` мапить `8000:8000`, але LIVE dashboard проєкту працює на **8014** (запускай з `--port 8014`). Обидва порти валідні — обери один і використовуй його в `BASE`.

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
- **WebSocket auto-reconnect:** `ws(s)://host/ws/vital_signs`, повторне підключення через 3 с після закриття з'єднання

Скриншот-опис: 6 карток з кольоровими прогрес-барами, зверху бейдж стану, внизу лінійний графік.

---

## 4. API Reference

Базовий URL: `http://localhost:8014` (або `8000`)

| Метод | Path | Опис | Auth | Response 200 |
|---|---|---|---|---|
| `GET` | `/` | Dashboard HTML (Chart.js) | ні | `text/html` |
| `GET` | `/health` | Health check | ні | `{status, ws_connected, symbols_monitored, last_vital_signs_update, last_state_check}` |
| `GET` | `/symbols` | Моніторів символи (10) | ні | `{symbols: string[], count: 10}` |
| `GET` | `/support` | Посилання на добровільну підтримку (donations) | ні | `{sponsor_url, sponsor_label, crypto_address}` (порожні, якщо не налаштовано) |
| `GET` | `/vital_signs` | 6 vital signs 0–100 (пряма класифікація; гейт переходів не рухається) | ні | `{liquidity, volatility, stress, leverage, fear, activity, timestamp}` |
| `GET` | `/state` | Гейтований стан з останнього background-циклу + composite + time_in_state | ні | `{state: HEALTHY\|TENSION\|STRESS\|ACUTE_SHOCK, composite_score, time_in_state, timestamp}` |
| `GET` | `/vital_signs/history` | Історія vital signs. Query: `hours=1..168` | ні | `{points: [...], interval_seconds, hours, count}` |
| `GET` | `/state/history` | Історія станів. Query: `hours=1..168` | ні | `{points: [...], interval_seconds, hours, count}` |
| `GET` | `/tickers` | Live 24h-тикери BTC/ETH/SOL (Binance REST) | ні | `{BTCUSDT: {...}, ETHUSDT: {...}, SOLUSDT: {...}}` |
| `GET` | `/narrative` | Людське пояснення поточного стану | ні | `{headline, summary, segments[], ...}` |
| `GET` | `/causal_graph` | Кореляції між підсистемами | ні | `{edges[], strongest_causes[], timestamp}` |
| `GET` | `/alerts` | Історія алертів (newest first). Query: `limit=1..500` (def 50), `since` (ms), `severity=INFO\|WARNING\|CRITICAL` | ні | `AlertEventPublic[]` (без `webhook_url`) |
| `POST` | `/alerts/test` | Тестовий alert (async dispatch, не блокує) | `X-API-Key` якщо `DPE_API_KEY` заданий; у production без ключа → **503** | `AlertEventPublic` (`rule_id="test"`) |
| `WS` | `/ws/vital_signs` | Push vital signs щосекунди | ні | `{type:"vital_signs", data:{liquidity:{name,score,label}...}, timestamp}` або `{type:"heartbeat"}` |

Всього **13 REST** (12 `GET` + 1 `POST`) + **1 WebSocket**; dashboard — це `GET /`
(`src/dpe/api/main.py`). Окремо статикою (mount `/static`) віддається
`/static/support.html` — сторінка підтримки; це не REST-ендпоїнт.

Всі REST-відповіді — JSON. Помилки: `{"detail":"..."}` (FastAPI default). `GET /alerts` і `POST /alerts/test` **не повертають `webhook_url`** — поле redacted (`src/dpe/api/main.py`).

**Джерело даних `/vital_signs`:** API бере **живий snapshot з Binance REST** (order book,
klines, funding, OI, L/S, 24h ticker, Fear & Greed), а з SQLite — накопичені ліквідації,
свічки та історію OI. Snapshot кешується на TTL = `settings.vital_signs.update_interval`
(дефолт 10 с) під `asyncio.Lock`, тож часті опитування dashboard не б'є по Binance.

**cURL шпаргалка (скопіюй цілком):**
```bash
BASE=http://localhost:8014
curl -s $BASE/health | jq
curl -s $BASE/symbols | jq
curl -s $BASE/vital_signs | jq '.liquidity, .stress'
curl -s $BASE/state | jq
curl -s $BASE/narrative | jq
curl -s $BASE/causal_graph | jq
curl -s "$BASE/alerts?limit=5" | jq
curl -s -X POST $BASE/alerts/test | jq
# WebSocket:
# wscat -c ws://localhost:8014/ws/vital_signs
```

---

## 5. Конфігурація

### 5.1 Пріоритет завантаження (`src/dpe/config.py`)
`config/settings.yaml` — база (дефолти), далі її перекривають змінні оточення:

1. `config/settings.yaml` (дефолти)
2. `.env` файл
3. Environment variables (перекривають усе)

Підтримуються дві форми імен:
- **канонічна вкладена**: `DPE_ALERTS__WEBHOOK_URL`, `DPE_VITAL_SIGNS__SYMBOLS`,
  `DPE_VITAL_SIGNS__UPDATE_INTERVAL`, `DPE_SERVER__PORT`, `DPE_BINANCE__FUTURES_REST`,
  `DPE_CORS_ORIGINS` (роздільник `__`), а також плоскі `DPE_DB_PATH`, `DPE_ENV`, `DPE_DEBUG`,
  `DPE_API_KEY`;
- **legacy (старі)**: `APP_ENV`, `APP_DEBUG`, `APP_PORT`, `BINANCE_*`,
  `ALTERNATIVE_FG_URL`, `COINGECKO_BASE_URL`, `DB_PATH`, `ALERT_*`,
  `DPE_SYMBOLS`, `DPE_VITAL_SIGNS_INTERVAL`, `DPE_STATE_CHECK_INTERVAL`.

Пріоритет: **канонічна змінна → legacy змінна → YAML → вбудовані дефолти**.
Legacy-змінні беруться з `.env` та з реального оточення (реальне оточення перекриває `.env`).
`DPE_VITAL_SIGNS__SYMBOLS` приймає JSON-масив (`["btcusdt","ethusdt"]`) або
comma-separated рядок (`btcusdt,ethusdt`); `DPE_CORS_ORIGINS` — так само.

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
| `DPE_CORS_ORIGINS` | `` (вимкнено) | Cross-origin origins; порожньо = CORS middleware не встановлюється |
| `DPE_ENV` | `development` | `development` / `staging` / `production` (production → `/alerts/test` без ключа = 503) |
| `DPE_SPONSOR_URL` | `` (вимкнено) | Посилання на добровільну підтримку; порожньо = футер без посилань |
| `DPE_SPONSOR_LABEL` | `` | Текст посилання (порожньо = локалізований дефолт) |
| `DPE_CRYPTO_ADDRESS` | `` | BTC-адреса (mainnet, лише BTC) для донату |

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
  # Асиметричний gate (2B): ескалація — одразу, відновлення — після dwell + 2 оцінок
  escalation_dwell_seconds: 0
  recovery_dwell_seconds: 60
  min_time_in_state: 60   # deprecated: діє лише при явній передачі в StateClassifier(...)

alerts:
  min_interval_seconds: 300
  webhook_url: ""
  discord_webhook: ""
```

Асиметричний gate переходів: **ескалація** застосовується одразу (`escalation_dwell_seconds` = 0,
`min_consecutive` не вимагається), **відновлення** — лише після `recovery_dwell_seconds` (дефолт
**60 с**) у поточному стані **і** `min_consecutive` (дефолт **2**) послідовних оцінок того самого
кандидата. Гейт рухає лише background-цикл. Деталі — у §1 та `docs/GUIDE.md` §6.2.

Composite weights (`src/dpe/config.py`): `liquidity 0.20, volatility 0.15, stress 0.25, leverage 0.15, fear 0.15, activity 0.10` (сума = 1.0, валідується).

---

## 6. Архітектура — коротко

```
Data → Processing → Presentation
```

| Шар | Модуль | Файл | Відповідальність |
|---|---|---|---|
| **Data** | `_fetch_live_snapshot` | `src/dpe/api/main.py` | Живий snapshot з Binance Futures REST + Fear & Greed (кеш TTL = `update_interval`) |
| | `BinanceWebSocketManager` | `src/dpe/ingestion/ws_manager.py` | WS trades/depth/klines/liquidations; **не стартує** у lifespan FastAPI |
| | `BinanceRESTPoller` | `src/dpe/ingestion/ws_manager.py` | Klines, funding, OI, L/S, taker ratio, 24h ticker (`fapi/v1/...`) |
| | `ExternalApiPoller` | `src/dpe/ingestion/ws_manager.py` | Fear & Greed, CoinGecko (кожні 30 хв) |
| | `DataAccumulator` | `src/dpe/ingestion/accumulator.py` | SQLite WAL, thread-local з'єднання, singleton у процесі |
| **Processing** | `Vital Signs Engine` | `src/dpe/vital_signs/` | 6 калькуляторів 0–100 + fallback 50 |
| | `StateClassifier` | `src/dpe/state_machine/classifier.py` | Composite + гістерезис + асиметричний gate (`evaluate_transition()`) |
| | `Causal Graph` | `src/dpe/causal_graph/` | Кореляції в реальному часі (`window_seconds`, `lag_seconds`) |
| | `Narrative Engine` | `src/dpe/narrative/` | Людські пояснення стану |
| **Presentation** | `FastAPI` | `src/dpe/api/main.py` | 12 GET + 1 POST REST + 1 WS ендпоінт |
| | `Dashboard` | `static/dashboard.html` | 6 карток + badge + Chart.js |
| | `AlertManager` | `src/dpe/alerts/manager.py` | 7 default rules, cooldown, dispatch |

**Ingestion — фактична схема:**
- **Background-цикл у lifespan FastAPI** — кожні `update_interval` (дефолт 10 с) бере живий
  snapshot, рахує 6 vital signs, оцінює стан через асиметричний gate і сам пише
  `vital_signs_history` / `state_history`, зберігає live open interest у `open_interest` та
  перевіряє alert-правила — окремий ingestion-процес не потрібен
- **SQLite (WAL)** — історія vital signs і станів, а також open interest (по одному запису на
  цикл, ключ `symbol + timestamp`); `GET /vital_signs/history` і `GET /state/history` читають саме
  цю історію. `klines`, `trades` і `liquidations` у поточному рантаймі не наповнюються —
  writer-а для них немає, поки WS manager не підключено
- **Live snapshot** — order book, klines, funding, OI, L/S, 24h ticker, Fear & Greed з публічних
  Binance REST (кеш TTL = `update_interval`, під `asyncio.Lock`) — тож API працює «з нуля»
  без накопиченої історії
- **WS manager і pollers** (`src/dpe/ingestion/ws_manager.py`) — реалізовані компоненти, але
  FastAPI lifespan їх не запускає; `GET /health` → `ws_connected` залишається `false`

Детально: `.project/ARCHITECTURE.md`

---

## 7. Alerts

**Default rules** (`src/dpe/alerts/manager.py`):

| Rule ID | Тригер | Номінальний severity |
|---|---|---|
| `rule_state_TENSION` | `state == TENSION` | WARNING |
| `rule_state_STRESS` | `state == STRESS` | WARNING |
| `rule_state_SHOCK` | `state == ACUTE_SHOCK` | CRITICAL |
| `rule_vital_stress_high` | `stress > 80` | WARNING |
| `rule_vital_volatility_high` | `volatility > 70` | WARNING |
| `rule_vital_fear_high` | `fear > 80` | WARNING |
| `rule_vital_liquidity_critical` | `liquidity > 80` | CRITICAL |

- **Cooldown:** `min_interval_seconds` (дефолт 300с) на правило — перевіряється в `check()` перед `should_fire`.
- **Де оцінюються:** background-цикл (після запису історії) + `GET /vital_signs` / `GET /state`. Обидва шляхи ділять один `AlertManager`, тому cooldown прибирає дублікати.
- **Dispatch:** `async dispatch()` через `httpx.AsyncClient` (timeout 5с, `follow_redirects=False`), не кидає винятків, ставить `delivered` / `delivery_error`.
- **Два канали:** generic webhook (`ALERT_WEBHOOK_URL`) + Discord webhook (`ALERT_DISCORD_WEBHOOK`) — відправляє в обидва, якщо задані.
- **SSRF захист** (двоповерховий):
  - *Статика* (`_is_safe_webhook_url`): лише `http/https`; блокуються `localhost`,
    `metadata.google.internal`, `instance-data.ec2.internal`, суфікси `.localhost`/`.internal`/`.local`,
    trailing-dot (`metadata.google.internal.`), **IP-літерали в будь-якій нотації**
    (`127.0.0.1`, `2130706433`, `0x7f000001`, `017700000001`, `::1`, IPv4-mapped IPv6),
    а також всі private/loopback/link-local/reserved/multicast діапазони
    (`10/8`, `172.16-31/12`, `192.168/16`, `169.254.169.254`, `100.100.100.200`, `fd00:ec2::254`).
  - *DNS* (`_is_safe_webhook_url_resolved`): перед відправкою хост резолвиться — якщо
    **хоч одна** адреса у private/loopback/link-local, запит не виконується
    (закриває wildcard-DNS на кшталт `127.0.0.1.nip.io` та DNS-rebinding).
- **Redaction:** `GET /alerts` та `POST /alerts/test` повертають `AlertEventPublic` без `webhook_url`.

**Як підключити webhook:**
```bash
# .env
ALERT_WEBHOOK_URL=https://hooks.slack.com/services/XXX/YYY/ZZZ
ALERT_DISCORD_WEBHOOK=https://discord.com/api/webhooks/XXX/YYY

# Перезапусти
uv run uvicorn dpe.api.main:app --app-dir src --port 8014 --reload --no-server-header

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
| `make install` / `uv sync --frozen` | Встановити залежності за `uv.lock` |
| `make dev` | Запуск з reload на 8000 (`dpe.api.main:app`) |
| `uv run uvicorn dpe.api.main:app --app-dir src --port 8014 --reload --no-server-header` | Запуск на 8014 (LIVE) |
| `make test` / `uv run pytest -v` | 275 тестів (pytest + pytest-asyncio) |
| `make test-cov` | З покриттям |
| `make lint` | `ruff check src/ tests/` |
| `make lint-fix` | `ruff check --fix` |
| `make format` | `ruff format src/ tests/` |
| `make format-check` | `ruff format --check src/ tests/` |
| `make typecheck` | `mypy src/` (strict) |
| `make build` / `docker compose build` | Збілдити Docker |
| `make run` / `docker compose up` | Запустити в Docker (порт 8000) |
| `make clean` | Видалити `__pycache__`, `.mypy_cache` тощо |

```bash
uv run pytest -q                    # 275 passed
uv run ruff check src/ tests/       # All checks passed
uv run ruff format --check src/ tests/
uv run mypy src/                    # Success: no issues found in 25 source files
docker compose up --build           # http://localhost:8000
```

### 8.1 CI (GitHub Actions)

`.github/workflows/ci.yml` — два job-и на кожен push/PR у `main`:

| Job | Кроки | Gate |
|---|---|---|
| `quality` | `uv sync --frozen --all-extras --dev` → `pytest -q` → `ruff check` → `ruff format --check` → `mypy src/` | тести, стиль, типи |
| `docker` | `docker build` → запуск контейнера → очікування `GET /health` | образ збирається і піднімається |

Локально цей же набір перевірок відтворюється командами вище.

---

## 9. Безпека

**HIGH / CRITICAL — виправлено (реалізовано):**
- ✅ SSRF захист webhook URL — статика + DNS-резолв (`src/dpe/alerts/manager.py`):
  лише `http/https`, блокування IP-літералів у будь-якій нотації, private/loopback/link-local/
  metadata-діапазонів, `*.internal`/`*.local`/trailing-dot, і хоста, який резолвиться у
  private-адресу
- ✅ Redaction `webhook_url` у всіх публічних відповідях (`AlertEventPublic`)
- ✅ `X-API-Key` gate для `POST /alerts/test` (порівняння через `secrets.compare_digest`)
- ✅ `POST /alerts/test` **вимкнено (503) у production**, якщо `DPE_API_KEY` не задано —
  незахищений POST недоступний ніколи
- ✅ CORS **вимкнено за замовчуванням**; middleware додається лише якщо задано `DPE_CORS_ORIGINS`
- ✅ `follow_redirects=False` для httpx (запобігає redirect-SSRF)
- ✅ Валідація всіх входів через Pydantic (`Field(ge/le)`, `Query(ge/le)`)
- ✅ Жодних фейкових ринкових даних: OI береться з реального `openInterest` і попереднього
  запису в БД; без попереднього вимірювання зміна OI **не** повідомляється
- ✅ **Rate limiting на REST і WebSocket** — app-level token buckets per endpoint-клас
  (`src/dpe/api/ratelimit.py`): 429 + `Retry-After`, WS-коннект закривається з 1008; увімкнено
  за дефолтом, вимикається лише `DPE_RATE_LIMIT__ENABLED=false`
- ✅ **Webhook-и не потрапляють у `delivery_error` і логи** — у публічній помилці лише код
  HTTP; у логах — тільки `scheme://host` без path/токена
- ✅ **Security-заголовки на всіх HTTP-відповідях** — CSP (Report-Only), `nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`; HSTS — лише для https
- ✅ **Docs вимкнено в production** — при `APP_ENV=production` `/docs`, `/redoc` і
  `/openapi.json` не існують
- ✅ **WebSocket**: same-origin handshake (відсутній/чужий `Origin` → 1008), капі 200
  з'єднань глобально і 5 на IP (1013), send-timeout 5 с
- ✅ **Ротація секретів без вікна простою** — dual-slot webhook-и (`DPE_ALERTS__WEBHOOK_URLS`,
  `DPE_ALERTS__DISCORD_WEBHOOKS`) поряд із singular; runbook — `docs/GUIDE.md` §5.3
- ✅ **Production edge** — Caddy з auto-TLS + `deploy/docker-compose.prod.yml`: app не
  публікує порт, лише внутрішня мережа; runbook — [`deploy/README.md`](deploy/README.md)

**Рішення щодо доступу:** публічний read-only API **без auth**; під ключем (`X-API-Key`) лише
`POST /alerts/test`. Dashboard/API-токени — на Pro-рівні (L3).

**Лишається owner-дією перед публічним інстансом:**
- домен + DNS + VPS, `DOMAIN` / `APP_ENV=production` / `DPE_API_KEY` / sponsor-секрети в `.env`
- підтвердження на прод-стенді: 429 від rate limiter, TLS/HSTS, доставка alerts на ротаційних
  webhook-ах, `/static/support.html` у сконфігурованому стані
- фактична ротація робочих webhook-ів і `DPE_API_KEY` (механізм уже в коді)

---

## 10. Підтримати проєкт

<!-- SUPPORT_LINKS -->

| Канал | Посилання | Статус | Кому |
|---|---|---|---|
| **Ko-fi** | [ko-fi.com/digital_psy_engine](https://ko-fi.com/digital_psy_engine) | **умовно**: сторінка створена, але приймання платежу з України ще **не підтверджено тестовою транзакцією власника** | західні донатери (PayPal) |
| **BTC** (mainnet, лише BTC) | `16PtcbaLTokaqVjKC1yFrkQfMSS3tcKThY` | адреса валідна (checksum), але гаманець ще **не підтверджено власником** — станом на грудень 2026 у ньому **0 транзакцій** | будь-яка країна |

> **Канали, недоступні UA-фізособі:** GitHub Sponsors (Україна не в списку регіонів
> виплат Stripe — потрібен waitlist або fiscal host, наприклад Open Source Europe),
> **Buy Me a Coffee**, **Liberapay**, **Stripe**.
> **Patreon** технічно платить в UAH, але 10% платформи + обробка — це лише можливий
> варіант у майбутньому за регулярної аудиторії, **не активний канал**.
> **Заявлені канали — Ko-fi (умовно) та BTC (до підтвердження гаманця власником).**

### Комісії та обмеження
- **Ko-fi** — 0% платформи діє **лише** для одноразових чайових у режимі **Free**
  (або за opt-out програми Contributor); інші режими Ko-fi — **до 5%**. Поверх цього
  PayPal бере: внутрішні UA-платежі — **3.40% + fixed**, міжнародні — **4.40% + fixed**,
  конвертація валюти — **3–4%** (South East Europe — 4%). У Ko-fi **немає UAH**, тож
  оплата йде через конвертацію; PayPal може утримувати кошти подекуди **до 21 дня**.
  > **Статус:** твердження «Ko-fi + PayPal працює з України» **не підтверджено власником**
  > тестовою транзакцією — канал позначено умовним, а не робочим.
- **BTC** — приймається **лише BTC** (mainnet; USDT-токени на цій адресі не проходять —
  валідатор перевіряє формат і checksum). Lightning-адреси не приймаються: потрібен
  invoice. Мережева комісія **змінна** (залежить від завантаження мережі).

### Податки (Україна)
Донати фізособі в UA — це «інші доходи»: ПДФО **18%** (ПКУ 164.2.20 / 167.1), конвертація
за курсом НБУ (164.4). ФОП для донатів **не потрібен**. PayPal **забороняє** просити
для донату Friend & Family-платіж. Це не податкова консультація — умови варто уточнити
з податковим спеціалістом.

### На що йдуть донати (планова оцінка)
| Стаття | Оцінка |
|---|---|
| VPS (публічний інстанс) | ~$50–70 / рік |
| Домен | ~$10–15 / рік |
| **Разом** | **~$60–85 / рік** |

> Публічний інстанс **ще не куплено** — це планова оцінка. Якщо донати перевищать
> бюджет, різниця йде на розвиток проєкту. Донати нічого не відкривають і не закривають:
> платних функцій у проєкті немає, і донати не є платою за інвестиційні поради.

Проєкт — **MIT-ліцензія** (`LICENSE`), без paywall, без телеметрії, без обмежень ядра.
Донати **добровільні** і не відкривають жодних додаткових можливостей: вони фінансують
інфраструктуру (VPS, домен) та розвиток.

**Як це працює в коді.** Посилання на підтримку — це **opt-in конфігурація**, а не
захардкоджане посилання:

| Змінна | Приклад | Дія |
|---|---|---|
| `DPE_SPONSOR_URL` | `https://ko-fi.com/your-handle` | Посилання у футері дашборду, на сторінці підтримки + `GET /support` |
| `DPE_SPONSOR_LABEL` | `Підтримати проєкт` | Текст посилання (до 80 символів; порожньо → локалізований дефолт uk/en) |
| `DPE_CRYPTO_ADDRESS` | `bc1q...` | BTC-адреса (mainnet, лише BTC), показується поруч |

```bash
# .env
DPE_SPONSOR_URL=https://ko-fi.com/your-handle
DPE_CRYPTO_ADDRESS=bc1q...
```

- **За замовчуванням усі три порожні** → `GET /support` повертає порожні значення, а футер
  дашборду не показує нічого. Self-hosted інстанс нікого не рекламує.
- Значення **валідуються на сервері**: `sponsor_url` — лише `https://` (`http://` тільки
  для localhost), без userinfo та фрагментів; `sponsor_label` — до 80 символів;
  `crypto_address` — лише валідний BTC (Base58Check / bech32 SegWit v0, з перевіркою
  checksum; taproot відхиляється). Невалідне значення → поле порожнє. Посилання
  рендеряться через DOM API, без `innerHTML`.
- Сторінка підтримки — окремий самодостатній файл `static/support.html` (без зовнішніх
  ресурсів і трекінгу); sidebar дашборду веде на неї, а JSON `GET /support` не змінювався.
- Підтримка **не блокує нічого**: жодна фіча не привʼязана до донату.

---

## 11. Структура проєкту

```
digital-physiology-engine/
├── README.md                 # ← цей файл
├── LICENSE                   # MIT
├── docs/GUIDE.md             # детальний гайд «Реальний запуск»
├── .github/workflows/
│   └── ci.yml                # CI: pytest + ruff + mypy + docker smoke
├── .project/
│   ├── PROJECT.md            # ціль, value prop, MVP scope
│   ├── ARCHITECTURE.md       # повна архітектура (mermaid діаграми)
│   └── state/PROJECT_STATE.md # стан проєкту, завершені задачі, рішення
├── config/
│   └── settings.yaml         # thresholds, state machine, symbols, alerts, rate_limit
├── deploy/
│   ├── Caddyfile             # production edge: auto-TLS, reverse-proxy на app:8000
│   ├── docker-compose.prod.yml # app (expose) + caddy (80/443) у внутрішній мережі
│   └── README.md             # production runbook (DNS, VPS, .env, запуск)
├── static/
│   ├── dashboard.html        # Bootstrap + Chart.js dashboard
│   └── support.html          # сторінка підтримки (Ko-fi / BTC, бюджет, дисклеймери)
├── src/dpe/
│   ├── __init__.py
│   ├── main.py               # package-level docstring; app entrypoint is api/main.py
│   ├── config.py             # Pydantic Settings (YAML + env + .env)
│   ├── models.py             # усі Pydantic моделі (Trade, VitalSign, State, Alert...)
│   ├── ingestion/
│   │   ├── accumulator.py    # SQLite WAL, thread-local з'єднання
│   │   ├── ws_manager.py     # Binance Futures WS + REST/external pollers
│   │   └── schema.sql        # DDL (klines, trades, liquidations, vital_signs_history...)
│   ├── vital_signs/
│   │   ├── liquidity.py
│   │   ├── volatility.py
│   │   ├── stress.py
│   │   ├── leverage.py
│   │   ├── fear.py
│   │   ├── activity.py       # score відносно baseline ринку
│   │   └── __init__.py       # DEFAULT_THRESHOLDS
│   ├── state_machine/
│   │   ├── classifier.py     # StateClassifier + hysteresis + асиметричний gate
│   │   └── models.py
│   ├── causal_graph/         # кореляції між vital signs (реальні лаги)
│   ├── narrative/            # пояснення стану
│   ├── alerts/
│   │   └── manager.py        # AlertManager + SSRF + dispatch
│   ├── api/
│   │   ├── main.py           # FastAPI: 12 GET + 1 POST REST + 1 WS + dashboard
│   │   └── ratelimit.py      # app-level token buckets (R-1): 429 + Retry-After
│   └── dashboard/            # (static обслуговується з /static)
├── tests/                    # 275 тестів
│   ├── test_api.py           # health, symbols, vital_signs, state, alerts, ws
│   ├── test_alerts.py        # check, dispatch, cooldown
│   ├── test_background_ingestion.py # background history writer
│   ├── test_causal_graph.py  # часові вікна, лаги, min_samples
│   ├── test_config.py        # thresholds, weights, settings, env precedence
│   ├── test_ingestion.py     # accumulator, schema
│   ├── test_models.py
│   ├── test_rest_poller.py   # Binance Futures REST формат
│   ├── test_ssrf.py          # webhook SSRF checks
│   ├── test_state_machine.py # гістерезис, асиметричний gate, min_consecutive
│   └── test_vital_signs.py   # polarity, activity baseline, fear inversion
├── data/
│   └── dpe.db                # SQLite WAL (створюється автоматично)
├── pyproject.toml            # Python 3.11+, FastAPI, uvicorn, httpx, aiosqlite...
├── uv.lock                   # зафіксовані версії залежностей
├── Makefile                  # dev/test/lint/format/typecheck/build/run
├── Dockerfile                # python:3.12-slim + uv sync --frozen
├── docker-compose.yml        # app:8000 + volume dpe-data (без bind mount)
└── .env.example              # шаблон змінних оточення
```

---

## 12. Troubleshooting

| Проблема | Рішення |
|---|---|
| `Address already in use :8014` | `fuser -k 8014/tcp` або `lsof -i :8014` → `kill -9 <pid>`; або запусти на іншому порті `--port 8015` |
| `DB path error` / `no such table` | `DB_PATH` має вказувати на існуючу директорію: `mkdir -p data && ls data/dpe.db`; WAL створюється автоматично |
| `ModuleNotFoundError: dpe` | Запускай з `--app-dir src`: `uv run uvicorn dpe.api.main:app --app-dir src --port 8014 --no-server-header` |
| `uv: command not found` | `curl -LsSf https://astral.sh/uv/install.sh \| sh` + `source ~/.bashrc` |
| BIOSCRIBE / ingestion не стартує | Окремий ingestion-процес не потрібен: перевір `curl -s http://localhost:8014/health \| jq` — `last_vital_signs_update` має оновлюватись (background-цикл у lifespan FastAPI); логи циклу — у stdout `uvicorn` |
| Webhook не доставляється | `curl http://localhost:8014/alerts?limit=5 | jq '.[].delivery_error'` — перевір `blocked unsafe url` / `no webhook configured` |
| `POST /alerts/test` → 503 | `DPE_ENV=production` без `DPE_API_KEY` — ендпоїнт вимкнено; задай `DPE_API_KEY` або `DPE_ENV=development` |
| `uv sync` ламається на lock-файлі | Використай `uv sync --frozen` (не оновлює `uv.lock`) |

Детальний troubleshooting — у [`docs/GUIDE.md`](docs/GUIDE.md).

---

## 13. Посилання

- Репозиторій: https://github.com/IhorMushak/digital-physiology-engine
- Issues: https://github.com/IhorMushak/digital-physiology-engine/issues
- Team OS: `/run/media/ihor/VanSum_Disk/AI-Team`
- Binance API: https://binance-docs.github.io/apidocs/
- ASRI (related): https://github.com/dissensus-ai/asri
- Архітектура: `.project/ARCHITECTURE.md`
- Детальний гайд: `docs/GUIDE.md`

---

## 14. Contributing

Проєкт MIT — форки та PR приймаються.

**Локальна перевірка перед PR (обов'язково):**
```bash
uv sync --frozen --all-extras --dev
uv run pytest -q                    # тести
uv run ruff check src/ tests/       # lint
uv run ruff format --check src/ tests/
uv run mypy src/                    # типи (strict)
```

**Правила:**
- `mypy` лишається `strict` — не послаблюйте конфіг, анотуйте типи.
- Не додавайте вигаданих ринкових даних: OI/стан беруться з реальних джерел Binance.
- Асиметричний gate переходів не вимикайте без тестів на регресію: ескалація — одразу,
  відновлення — після `recovery_dwell_seconds` і `min_consecutive` послідовних оцінок.
- Зміни конфігурації → `.env.example` + `docs/GUIDE.md` + `README.md` (§5).
- Не комітьте `.env`, БД (`data/`) чи ключі.

---

*Стек: Python 3.11+ · FastAPI · Pydantic · SQLite (WAL) · uv · Docker · Chart.js · WebSocket + asyncio*
