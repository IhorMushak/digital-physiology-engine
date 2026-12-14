# Digital Physiology Engine — Реальний запуск (USER GUIDE)

> Покроковий гайд українською: від клонування до живого dashboard на `http://localhost:8014`.
> Технічні терміни — English (API, WebSocket, webhook, threshold, cooldown, SSRF тощо).

---

## Зміст

1. [Prerequisites](#1-prerequisites)
2. [Клонування та ініціалізація](#2-клонування-та-ініціалізація)
3. [Реальний запуск — 3 способи](#3-реальний-запуск--3-способи)
4. [Перевірка — всі ендпоїнти 200](#4-перевірка--всі-ендпоїнти-200)
5. [Як налаштувати webhooks](#5-як-налаштувати-webhooks)
6. [Як інтерпретувати vital signs та state](#6-як-інтерпретувати-vital-signs-та-state)
7. [Troubleshooting](#7-troubleshooting)
8. [Корисні команди](#8-корисні-команди)

---

## 1. Prerequisites

| Що | Версія | Перевірка | Встановлення |
|---|---|---|---|
| **Python** | 3.12 (≥3.11) | `python3 --version` | https://www.python.org/downloads/ |
| **uv** | latest | `uv --version` | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| **Docker** (опційно) | latest | `docker --version` | https://docs.docker.com/get-docker/ |
| **curl + jq** (опційно) | — | `curl --version; jq --version` | `sudo apt install curl jq` |

> `pyproject.toml:5` вимагає `requires-python = ">=3.11"`, проєкт протестовано на **3.12**.

Перевір перед стартом:
```bash
python3 --version  # має бути 3.12.x або 3.11.x
uv --version       # має вивести версію
```

Якщо `uv` не знайдено:
```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
source ~/.bashrc   # або ~/.zshrc
uv --version
```

---

## 2. Клонування та ініціалізація

```bash
# 1. Клонуй
git clone <repo-url>
cd digital-physiology-engine

# 2. Перевір структуру (має бути так)
ls -la
# .github/  .project/  config/  docs/  src/  static/  tests/  pyproject.toml  uv.lock  Makefile  docker-compose.yml  .env.example

# 3. Створи .env з шаблону
cp .env.example .env
cat .env
# APP_ENV=development
# DB_PATH=data/dpe.db
# ALERT_WEBHOOK_URL=
# ...

# 4. Встанови залежності (створює .venv)
uv sync --frozen

# 5. (опційно) Встанови пакет у editable режимі
uv pip install -e .

# 6. Запусти тести — має бути 275 passed
uv run pytest -v
# або
make test

# Очікуваний вивід:
# 275 passed, 291 warnings in ~5s
# warnings — DeprecationWarning для datetime.utcnow() (не критично)

# 7. Перевір лінт, форматування та типи
uv run ruff check src/ tests/
uv run ruff format --check src/ tests/
uv run mypy src/
# → All checks passed! / 41 files already formatted / Success: no issues found
```

**Що відбувається при `uv sync`:**
- Читає `pyproject.toml` + `uv.lock`
- Створює `.venv` (якщо немає)
- Ставить `fastapi`, `uvicorn[standard]`, `websockets`, `httpx`, `aiosqlite`, `pydantic`, `numpy` та dev-залежності

> `uv sync --frozen` не оновлює `uv.lock` — використовуй його, якщо потрібна відтворювана
> збірка (CI і Docker працюють саме так). Звичайний `uv sync` теж працює.

---

## 3. Реальний запуск — 3 способи

### Спосіб A — локально через uvicorn (рекомендовано для розробки)

```bash
# Порт 8014 — LIVE порт проєкту (згідно ТЗ)
uv run uvicorn dpe.api.main:app --app-dir src --port 8014 --reload

# Вивід:
# INFO:     Uvicorn running on http://0.0.0.0:8014 (Press CTRL+C to quit)
# INFO:     Will watch for changes in these directories: ['/.../digital-physiology-engine']
```

Відкрий у браузері:
```
http://localhost:8014        # dashboard
http://localhost:8014/health # JSON health
```

> **Важливо:** `--app-dir src` обов'язковий — без нього `ModuleNotFoundError: No module named 'dpe'` (`src` — не в `PYTHONPATH` за замовчуванням).

Альтернатива без `uv` (якщо ставив через pip):
```bash
PYTHONPATH=src uvicorn dpe.api.main:app --port 8014 --reload
```

### Спосіб B — Docker Compose

```bash
# Збілдити та запустити (порт 8000 всередині, мапиться на 8000 хоста)
docker compose up --build

# У detached режимі:
docker compose up --build -d
docker compose logs -f

# Зупинити:
docker compose down

# Збереження даних: volume dpe-data мапить /app/data (SQLite)
# У compose монтується ТІЛЬКИ volume з БД — bind mount `.:/app` прибрано,
# бо він затирав би .venv, встановлений усередині образу.
# .env необов'язковий: env_file має required: false
```

`Dockerfile` виконує `uvicorn dpe.api.main:app --host 0.0.0.0 --port 8000` всередині контейнера `python:3.12-slim` (залежності ставляться через `uv sync --frozen --no-dev`, віртуальне оточення — `/app/.venv`).

Відкрий:
```
http://localhost:8000
```

### Спосіб C — Makefile

```bash
make install   # uv sync --frozen
make dev       # uv run uvicorn dpe.api.main:app --reload --port 8000 --no-server-header
make run       # docker compose up
make test      # pytest -v
make lint      # ruff check
make format    # ruff format
make typecheck # mypy src/
make build     # docker compose build
make clean     # видалити __pycache__
```

| Спосіб | Порт | Команда | Коли використовувати |
|---|---|---|---|
| **A uvicorn 8014** | 8014 | `uv run uvicorn dpe.api.main:app --app-dir src --port 8014 --reload` | Розробка, LIVE dashboard |
| **B docker** | 8000 | `docker compose up` | Ізоляція, прод-подібний запуск |
| **C make dev** | 8000 | `make dev` | Швидкий старт без ручного набору |

> Усі 3 способи запускають **той самий FastAPI app** (`src/dpe/api/main.py`). Різниця лише в порті та способі ізоляції.

### Production-варіант — Caddy edge (prod-compose)

Для публічного інстансу є окремий стек (`deploy/`): **Caddy** (TLS + reverse-proxy) перед
FastAPI-контейнером. App **не публікує порт** — лише `expose: 8000` у внутрішній мережі
`172.30.0.0/24`; Caddy займає 80/443 (443/UDP — HTTP/3), а uvicorn всередині app працює з
`--proxy-headers --forwarded-allow-ips 172.30.0.2 --no-server-header`.

Передумови: домен + DNS (A → VPS IP), firewall 80/443, Docker Compose, `.env`:

```bash
cp .env.example .env
# У .env обов'язково:
#   APP_ENV=production
#   DOMAIN=your.domain.com
#   DPE_API_KEY=<сильний випадковий ключ, ≥32 байти>
# Опціонально (за замовчуванням уже підтриманий IP Caddy у prod-мережі):
#   DPE_RATE_LIMIT__TRUSTED_PROXIES=172.30.0.2
```

```bash
# Запуск стеку (app + caddy)
docker compose -f deploy/docker-compose.prod.yml up -d
docker compose -f deploy/docker-compose.prod.yml logs -f

# Перевірка
curl -sk https://your.domain.com/health | jq
echo '{"type":"ping"}' | wscat -c wss://your.domain.com/ws/vital_signs
```

Повний runbook (DNS, firewall, конфіг, зупинка/ротація) — [`deploy/README.md`](../deploy/README.md).

**Що автоматично вмикається в production** (`APP_ENV=production`):

- `/docs`, `/redoc`, `/openapi.json` **вимкнені** (404) — інтерактивна документація не публікується;
- security-заголовки на **кожній** HTTP-відповіді: `Content-Security-Policy-Report-Only`,
  `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`,
  `Permissions-Policy`; `Strict-Transport-Security` — лише для https-запитів;
- rate limiting увімкнено за дефолтом (`DPE_RATE_LIMIT__ENABLED`, типово `true`) — Caddy сам
  не лімітує (сторонніх плагінів немає), ліміти реалізовано на app-рівні;
- `POST /alerts/test` без `DPE_API_KEY` → **503** (ендпоїнт вимкнено повністю).

**Бюджети rate limiter** (`src/dpe/api/ratelimit.py`) — token bucket на клієнта: «сталий
потік / burst»:

| Клас | Маршрути | Сталий потік | Burst |
|---|---|---|---|
| `cheap` | решта GET (`/health`, `/symbols`, `/alerts`, …) | 120 / 60 с | 30 |
| `read-light` | `/vital_signs`, `/state` | 60 / 60 с | 20 |
| `expensive` | `/tickers`, `/narrative`, `/causal_graph`, `/vital_signs/history`, `/state/history` | 60 / 60 с | 15 |
| `mutate` | `POST /alerts/test` | 5 / 60 с | 2 |
| `ws-connect` | WS handshake `/ws/vital_signs` | 30 / 60 с | 10 |
| `global` | усі HTTP-запити разом | 300 / 60 с | 60 |

Вичерпання бюджету → `429` + заголовок `Retry-After` (тіло `{"detail":"rate limit exceeded"}`);
для WebSocket-коннекта — close `1008`. На `expensive`-маршрутах додатково семафор на 4
одночасні запити (захист від fan-out до Binance/LLM).

**Trusted proxies**: client key береться з прямого peer; `X-Forwarded-For` враховується **лише**
якщо сам peer — trusted proxy (за дефолтом `127.0.0.1` і `172.30.0.2` — IP Caddy). Ключ береться
з найправішого non-trusted XFF-entry; некоректний XFF → fallback на peer (fail-closed).
Якщо prod-мережа або reverse-proxy змінюються — синхронізуй `DPE_RATE_LIMIT__TRUSTED_PROXIES`
і `--forwarded-allow-ips` у `deploy/docker-compose.prod.yml`.

**WebSocket у production**: handshake вимагає `Origin` того самого хоста (відсутній або чужий →
close `1008`), капі — 200 з'єднань глобально і 5 на IP (close `1013`), send-timeout 5 с; дашборд
реконнектиться з експоненційним backoff 3 с → 30 с.

**Секрети**: ротація webhook-ів — dual-slot (див. §5.3); `DPE_API_KEY` у production обов'язковий.
Ніколи не коміть реальні URL/ключі в репозиторій.

---

## 4. Перевірка — всі ендпоїнти 200

Після запуску (будь-яким способом) виконай:

```bash
BASE=http://localhost:8014   # або 8000 для docker/make dev

# 1. Health
curl -s $BASE/health | jq
# {
#   "status": "ok",
#   "ws_connected": false,
#   "symbols_monitored": 10,
#   "last_vital_signs_update": null,
#   "last_state_check": null
# }

# 2. Symbols
curl -s $BASE/symbols | jq
# {
#   "symbols": ["btcusdt","ethusdt","solusdt","bnbusdt","xrpusdt","adausdt","dogeusdt","avaxusdt","linkusdt","dotusdt"],
#   "count": 10
# }

# 3. Vital Signs — 6 ключів, кожен score 0–100
curl -s $BASE/vital_signs | jq
# {
#   "liquidity":  {"name":"liquidity","score":40,"label":"Neutral","components":{...},"metadata":{...},"calculated_at":...},
#   "volatility": {"name":"volatility","score":18,"label":"Low",...},
#   "stress":     {"name":"stress","score":0,"label":"Healthy",...},
#   "leverage":   {"name":"leverage","score":13,"label":"Healthy",...},
#   "fear":       {"name":"fear","score":95,"label":"Extreme Fear",...},
#   "activity":   {"name":"activity","score":38,"label":"Low",...},
#   "timestamp":  1724670000000
# }
# Значення — живі (Binance REST + Fear&Greed), коли в SQLite ще немає історії.
# Якщо Binance недоступний — кожен vital sign = 50 / "Neutral" (fallback, а не вигадка).

# 4. State — стан організму
curl -s $BASE/state | jq
# {
#   "state": "HEALTHY",          # HEALTHY | TENSION | STRESS | ACUTE_SHOCK
#   "composite_score": 42.5,     # 0–100
#   "time_in_state": 12.34,      # секунди
#   "timestamp": 1724670000000
# }
# Стан — гейтований: його рахує background-цикл, REST-полінг гейт не просуває.

# 5. Alerts — порожньо на старті
curl -s "$BASE/alerts?limit=10" | jq
# []

# 6. Alerts з фільтрами
curl -s "$BASE/alerts?limit=5&since=0" | jq
curl -s "$BASE/alerts?severity=INFO" | jq
curl -s "$BASE/alerts?severity=WARNING" | jq

# 6b. Live tickers (Binance 24h, без auth)
curl -s $BASE/tickers | jq
# { "BTCUSDT": {"last_price":..., "change_percent":...}, "ETHUSDT": {...}, "SOLUSDT": {...} }

# 6c. Наратив
curl -s $BASE/narrative | jq
# { "headline": "Market Organism in Healthy State", "summary": "...", "segments": [...] }

# 6d. Causal graph
curl -s $BASE/causal_graph | jq
# { "edges": [], "strongest_causes": [], "timestamp": ... }
# edges порожній, поки в БД менше 10 зразків у часовому вікні — це не помилка,
# а ознака недостатньої історії (min_samples=10).

# 6e. Історія
curl -s "$BASE/vital_signs/history?hours=1" | jq
curl -s "$BASE/state/history?hours=1" | jq

# 6f. Support — посилання на добровільну підтримку (порожні, якщо не налаштовано)
curl -s $BASE/support | jq
# { "sponsor_url": "", "sponsor_label": "", "crypto_address": "" }

# 7. POST test alert — створює alert і кладе в історію
curl -s -X POST $BASE/alerts/test | jq
# {
#   "alert_id": "550e8400-...",
#   "rule_id": "test",
#   "severity": "INFO",
#   "title": "Test Alert",
#   "message": "This is a test alert dispatched via POST /alerts/test",
#   "state": "HEALTHY",
#   "composite_score": 50.0,
#   "vital_signs": {...},
#   "dispatched_at": 1724670000000,
#   "delivered": false,
#   "delivery_error": null        # "no webhook configured" якщо ALERT_WEBHOOK_URL порожній
# }

# Перевір що з'явився в історії:
curl -s "$BASE/alerts?limit=5" | jq '.[].alert_id'

# 8. Dashboard HTML
curl -s $BASE/ | head -5
# <!DOCTYPE html>
# <html lang="en">
# ...

# 9. WebSocket (потрібен wscat або браузер)
npx wscat -c ws://localhost:8014/ws/vital_signs
# < {"type":"heartbeat","timestamp":...}   # якщо vital signs ще не рахувались
# < {"type":"vital_signs","data":{"liquidity":{"name":"liquidity","score":...},...},"timestamp":...}

# У браузері:
# const ws = new WebSocket("ws://localhost:8014/ws/vital_signs");
# ws.onmessage = e => console.log(JSON.parse(e.data));
```

**Verbose перевірка статус-кодів:**
```bash
for path in /health /symbols /vital_signs /state "/alerts?limit=5" /tickers /narrative /causal_graph "/vital_signs/history?hours=1" "/state/history?hours=1" /support /; do
  echo -n "GET $path: "
  curl -s -o /dev/null -w "%{http_code}\n" http://localhost:8014$path
done
echo -n "POST /alerts/test: "
curl -s -o /dev/null -w "%{http_code}\n" -X POST http://localhost:8014/alerts/test
# Усі мають бути 200
```

---

## 5. Як налаштувати webhooks

### 5.1 Generic webhook (Slack, custom)

```bash
# 1. Додай URL у .env
echo 'ALERT_WEBHOOK_URL=https://hooks.slack.com/services/T000/B000/XXXX' >> .env
# або відредагуй .env вручну:
# ALERT_WEBHOOK_URL=https://example.com/webhook

# 2. Перезапусти сервер
# Ctrl+C, потім знову:
uv run uvicorn dpe.api.main:app --app-dir src --port 8014 --reload

# 3. Тест
curl -s -X POST http://localhost:8014/alerts/test | jq '.delivered, .delivery_error'
# true, null  — якщо доставлено
# false, "webhook returned HTTP 404" — якщо URL невірний (URL у помилці не показується)

# 4. Перевір історію
curl -s "http://localhost:8014/alerts?limit=5" | jq '.[] | {alert_id, delivered, delivery_error}'
```

### 5.2 Discord webhook

```bash
# 1. У Discord: Server Settings → Integrations → Webhooks → New Webhook → Copy URL
# 2. Додай у .env
echo 'ALERT_DISCORD_WEBHOOK=https://discord.com/api/webhooks/123/abc' >> .env

# 3. Перезапусти та тест (як вище)
curl -s -X POST http://localhost:8014/alerts/test | jq
```

Payload для Discord (`src/dpe/alerts/manager.py`):
```json
{"content": "**Alert: Test Alert**\nRule test triggered: state=HEALTHY composite=50.0 ...\nState: HEALTHY Score: 50.0"}
```

### 5.3 Перевірка доставки та SSRF

```bash
# Подивитись усі алерти з помилками:
curl -s "http://localhost:8014/alerts?limit=20" | jq '.[] | select(.delivery_error != null) | {rule_id, delivery_error}'

# Типові delivery_error:
# "no webhook configured"  — ALERT_WEBHOOK_URL порожній (норма для dev)
# "blocked unsafe url"     — URL вказує на localhost/private IP (SSRF захист)
# "webhook returned HTTP 404" — невірний URL або сервер не відповідає (URL у delivery_error ніколи не потрапляє)
```

**SSRF захист** (`src/dpe/alerts/manager.py`) — працює у два шари:

1. **Статична перевірка URL** (`_is_safe_webhook_url`):
   - лише схеми `http` / `https` (`file`, `ftp`, `gopher` відкидаються);
   - блокуються `localhost`, `metadata.google.internal`, `instance-data.ec2.internal`;
   - блокуються суфікси `.localhost`, `.internal`, `.local`;
   - trailing-dot не обходить: `metadata.google.internal.` → той самий заблокований хост;
   - **IP-літерали в будь-якій нотації**: `127.0.0.1`, `2130706433`, `0x7f000001`,
     `017700000001`, `::1`, `::ffff:127.0.0.1`;
   - блокуються всі private/loopback/link-local/reserved/multicast діапазони
     (`10/8`, `172.16-31/12`, `192.168/16`, `169.254.169.254`, `100.100.100.200`, `fd00:ec2::254`).
2. **DNS-резолв перед відправкою** (`_is_safe_webhook_url_resolved`): хост резолвиться,
   і якщо **хоч одна** адреса у private/loopback/link-local — запит не виконується.
   Це закриває wildcard-DNS (`127.0.0.1.nip.io`) та DNS-rebinding.

Для локального тестування використовуй https://webhook.site — створи тимчасовий URL і підстав у `ALERT_WEBHOOK_URL`.

#### Ротація webhook-URL та API-ключа (dual-slot)

Webhook-и можна ротувати без вікна простою: dispatch надсилає на singular-значення **і** всі непорожні entries списків `DPE_ALERTS__WEBHOOK_URLS` / `DPE_ALERTS__DISCORD_WEBHOOKS` (дедуплікація; під час ротації один алерт свідомо піде на обидва URL-и).

1. Створи новий webhook у провайдера (Slack/Discord/custom).
2. Додай його URL у список (`DPE_ALERTS__WEBHOOK_URLS` або `DPE_ALERTS__DISCORD_WEBHOOKS` — comma-separated або JSON-список); старий URL лиши в singular-поле чи попередньому entry.
3. Перезапусти застосунок (перечитати env).
4. Перевір доставку: `curl -s -X POST http://localhost:8014/alerts/test -H "X-API-Key: $DPE_API_KEY" | jq .delivered` — мають прийти тести на обидва URL-и.
5. Відкликай старий webhook у провайдера.
6. Прибери старий URL зі списку/singular і перезапусти застосунок ще раз.

Ротація `DPE_API_KEY` (ключ для `POST /alerts/test`): згенеруй новий випадковий ключ (≥32 байти), задай його в env, перезапусти застосунок, перевір тест-ендпоїнт із новим ключем, потім відкликай старий. Dual-slot для ключа немає — між перезапуском є коротке вікно, алерти в цей момент best-effort (cooldown 300 с). **Ніколи не коміть справжні URL/ключі в репозиторій і не вставляй їх у документацію чи логи з path-частиною.**

### 5.4 Cooldown

```bash
# За замовчуванням 300с (5 хв) на правило — повторний POST /alerts/test
# з тим самим rule_id не створить новий alert до спливу cooldown.
# Для тесту зменш:
echo 'ALERT_MIN_INTERVAL_SECONDS=10' >> .env
# Перезапусти

curl -s -X POST http://localhost:8014/alerts/test | jq .alert_id  # створить
curl -s -X POST http://localhost:8014/alerts/test | jq .alert_id  # теж створить (rule_id=test — окремий cooldown)
# Але state-triggered alerts (TENSION/STRESS/SHOCK) — з тим самим cooldown
```

Правила стану оцінюються у **background-циклі** (після запису історії) і додатково на
`GET /vital_signs` / `GET /state`. Обидва шляхи ділять один `AlertManager`, тому per-rule
cooldown прибирає дублікати: один і той самий rule_id не створює новий alert до спливу
cooldown, навіть якщо спрацював у циклі, а REST-полінг пішов у той самий час.

### 5.5 API Key для POST /alerts/test

```bash
# Якщо DPE_API_KEY задано — POST вимагає header
echo 'DPE_API_KEY=my-secret-key' >> .env
uv run uvicorn dpe.api.main:app --app-dir src --port 8014 --reload

curl -s -X POST http://localhost:8014/alerts/test | jq          # 401 {"detail":"invalid api key"}
curl -s -X POST http://localhost:8014/alerts/test -H "X-API-Key: my-secret-key" | jq  # 200
curl -s -X POST http://localhost:8014/alerts/test -H "X-API-Key: wrong" | jq           # 401
```

Порівняння ключа — `secrets.compare_digest` (стала-час, без таймінг-атак).

**Правила за режимами:**

| `DPE_ENV` | `DPE_API_KEY` | Результат `POST /alerts/test` |
|---|---|---|
| development / staging | порожньо | **200** — відкрито (dev-режим) |
| development / staging | заданий | **200** лише з правильним `X-API-Key`, інакше **401** |
| production | заданий | **200** лише з правильним `X-API-Key`, інакше **401** |
| production | порожньо | **503** `alerts test endpoint is disabled: DPE_API_KEY is not configured` |

> У production незахищений POST недоступний **ніколи** — ендпоїнт вимикається повністю,
> а не просто закривається ключем.

### 5.6 CORS

За замовчуванням CORS **вимкнено** — middleware не встановлюється (dashboard віддається з
того самого origin, тож cross-origin запити не потрібні). Якщо треба — вкажи origins:

```bash
# .env
DPE_CORS_ORIGINS=https://dashboard.example.com,https://admin.example.com
# або JSON-масив:
DPE_CORS_ORIGINS='["https://dashboard.example.com"]'
```

Порожнє значення = middleware не додається (safe default).

### 5.7 Підтримка проєкту (donations)

Проєкт MIT-ліцензований, без paywall. Посилання на підтримку — **opt-in**: за замовчуванням
футер дашборду порожній, а `GET /support` повертає порожні значення.

```bash
# .env
DPE_SPONSOR_URL=https://ko-fi.com/your-handle
DPE_SPONSOR_LABEL=Підтримати проєкт     # опціонально (є локалізований дефолт)
DPE_CRYPTO_ADDRESS=bc1q...               # опціонально, BTC-адреса mainnet (лише BTC)
```

Після перезапуску футер дашборду показуватиме посилання (з крипто-адресою поруч), окрема
сторінка підтримки `static/support.html` (віддається як `/static/support.html`, sidebar
дашборду веде на неї), а `GET /support` повертатиме:

```json
{
  "sponsor_url": "https://ko-fi.com/your-handle",
  "sponsor_label": "Підтримати проєкт",
  "crypto_address": "bc1q..."
}
```

**Валідація на сервері** (невалідне значення → поле порожнє, помилки не показуються):
- `sponsor_url` — тільки `https://` (`http://` лише для `localhost`/`127.0.0.1`), без
  userinfo (`user:pass@`) і без `#fragment`, максимум 2048 символів;
- `sponsor_label` — рядок до 80 символів;
- `crypto_address` — лише валідний BTC mainnet: Base58Check (P2PKH/P2SH) або bech32
  SegWit v0, обов'язково з правильним checksum; taproot відхиляється; Lightning-адреси
  не приймаються (потрібен invoice).
Значення рендеряться через DOM API, без `innerHTML`.

#### Чеклист перед публічним увімкненням каналів
1. **Тестова транзакція $1 через Ko-fi (PayPal)** — і підтвердження, що кошти реально
   дійшли. Без неї канал умовний: «Ko-fi + PayPal працює з України» власником ще **не
   підтверджено**.
2. **BTC-гаманець + тестова транзакція** — адреса валідна (checksum), але власник ще не
   підтвердив її отриманням коштів (станом на грудень 2026 — 0 транзакцій).
3. **Перевірка env-значень**: `DPE_SPONSOR_URL` — https-URL, `DPE_SPONSOR_LABEL` — до
   80 символів, `DPE_CRYPTO_ADDRESS` — валідна BTC-адреса; інакше відповідь буде з
   порожніми полями (без помилки в логах).
4. **Не просити донорів Friend & Family-платіж** — PayPal це забороняє; для донатів
   використовувати звичайний платіж Goods & Services.

**Канали й комісії (станом на грудень 2026):**

| Канал | Статус | Комісія | Посилання |
|---|---|---|---|
| Ko-fi (одноразові чайові) | **умовно** — потрібна тестова транзакція власника | Ko-fi: 0% **лише** в режимі Free (або opt-out Contributor), інші режими — до 5%; PayPal: UA внутрішні 3.40% + fixed, міжнародні 4.40% + fixed; конвертація 3–4% (South East Europe 4%); у Ko-fi немає UAH; PayPal може утримувати кошти до 21 дня | [ko-fi.com/digital_psy_engine](https://ko-fi.com/digital_psy_engine) |
| BTC (mainnet, лише BTC) | адреса валідна, гаманець не підтверджено власником | лише мінлива комісія мережі | `16PtcbaLTokaqVjKC1yFrkQfMSS3tcKThY` |
| GitHub Sponsors | недоступний UA-фізособі (Stripe) | — | waitlist / fiscal host |
| Buy Me a Coffee / Liberapay / Stripe | недоступні UA-фізособі | — | — |
| Patreon | **не активний канал**: платить в UAH, але 10% платформи + обробка; лише можливий варіант у майбутньому | 10% + обробка | — |

**Податки (Україна):** донати фізособі — «інші доходи», ПДФО 18% (ПКУ 164.2.20 / 167.1),
конвертація за курсом НБУ (164.4); ФОП для донатів не потрібен. Це не податкова
консультація.

> **Бюджет публічного інстансу — планова оцінка ~$60–85/рік** (VPS ~$50–70 + домен
> ~$10–15); сам інстанс ще не куплено.

> **GitHub Sponsors:** Україна — не підтримуваний регіон виплат (Stripe). Способи:
> waitlist на `github.com/sponsors` або fiscal host (Open Source Europe, Open Source Collective).
> Поки це не зроблено, `.github/FUNDING.yml` з `ko_fi:`/`bitcoin:` показує робочі кнопки.
> Ko-fi-сторінка вже створена: `ko-fi.com/digital_psy_engine` (display name «Support Vansum»).

---

## 6. Як інтерпретувати vital signs та state

### 6.1 Шкала vital signs

Кожен vital sign — **0–100**, і для **всіх шести** діє одна конвенція: **вище = гірше**
(0 = спокій, 100 = критична ситуація).

| Vital Sign | 0 | 50 | 100 | «Погано» коли |
|---|---|---|---|---|
| **Liquidity** | Глибока книга, вузький спред | Нейтрально | Ліквідність зникла, спред розлетівся | **HIGH** |
| **Volatility** | Штиль | Нейтрально | Екстремальна волатильність | **HIGH** |
| **Stress** | Спокій | Нейтрально | Масові ліквідації / різка зміна open interest | HIGH |
| **Leverage** | Низьке плече | Нейтрально | Перекредитовано | HIGH |
| **Fear** | Extreme Greed | Neutral | Extreme Fear | HIGH |
| **Activity** | Активність = власний baseline | Нейтрально | Активність вдвічі вища за baseline | HIGH |

> **Fear** — це **інвертований** Fear & Greed index: `score = 100 − FG`.
> FG = 100 (Extreme Greed) → score 0; FG = 0 (Extreme Fear) → score 100.
>
> **Activity** вимірюється **відносно власного baseline** ринку: медіана власних свічок
> (якщо їх ≥10), інакше — середнє за хвилиною з 24h ticker. Ratio 1 → 50 балів,
> кожне подвоєння → +25. Без baseline компонент лишається нейтральним (50),
> а не «нульовим» (щоб не вигадувати «ринок мертвий»).
>
> **Stress** складається з liquidation velocity (40%), зміни open interest (30%) і
> spread widening (30%). Background-цикл зберігає live-значення open interest у БД
> (`open_interest`, ключ `symbol + timestamp`), тому `oi_change_pct` стає реальним виміром
> після щонайменше двох циклів. Ліквідації в поточному рантаймі не записує жоден компонент
> (таблиця `liquidations` порожня), тому liquidation-velocity лишається 0 — стрес-скор
> не відображає каскад ліквідацій.

Усі 6 — реальні калькулятори (`leverage` — з funding rate + L/S ratio).
Fallback 50 / "Neutral" лишається **лише** тоді, коли дані недоступні або калькулятор кинув помилку.

**Labels** (`src/dpe/vital_signs/__init__.py` + `config/settings.yaml`):

| Vital Sign | critical | warning | healthy | Інтерпретація score |
|---|---|---|---|---|
| liquidity | 80 | 60 | 30 | >80 critical, 60–80 warning, 30–60 neutral, <30 healthy |
| volatility | 90 | 70 | 40 | >90 critical, 70–90 warning, 40–70 neutral, <40 healthy |
| stress | 80 | 60 | 30 | >80 critical, 60–80 warning, 30–60 neutral, <30 healthy |
| leverage | 85 | 70 | 40 | >85 critical ... |
| fear | 90 | 75 | 50 | >90 critical ... |
| activity | 95 | 80 | 50 | >95 critical ... |

### 6.2 Composite та стани

```
composite = 0.20*liquidity + 0.15*volatility + 0.25*stress
          + 0.15*leverage  + 0.15*fear       + 0.10*activity
```

| Стан | Composite | Що означає | Що робити |
|---|---|---|---|
| **HEALTHY** | 0–40 | Організм здоровий, усі підсистеми в нормі | Моніторинг, звичайна торгівля |
| **TENSION** | 40–60 | Напруга: одна або кілька підсистем під тиском | Підвищена увага, зменшити плече |
| **STRESS** | 60–80 | Стрес: системний тиск, можливі каскадні ефекти | Обережність, хеджування, стоп-лоси |
| **ACUTE_SHOCK** | 80–100 | Гострий шок: критичний стан, можливі флеш-креші | Захисна позиція, вихід з ризику |

**Гістерезис** (чому стан не «стрибає»):
- `HEALTHY → TENSION` при `≥40`, але `TENSION → HEALTHY` лише при `<20` (потрібне стале покращення)
- `TENSION → STRESS` при `≥60`, але `STRESS → TENSION` при `<40`
- `STRESS → SHOCK` при `≥80`, але `SHOCK → STRESS` при `<60`

**Асиметричний gate переходів** (2B, `d1de697`):
- **Ескалація** (важчий кандидат) — одразу на першій оцінці: `state_machine.escalation_dwell_seconds` = 0 за замовчуванням, `min_consecutive` не вимагається.
- **Відновлення** (легший кандидат) — лише після `state_machine.recovery_dwell_seconds` (дефолт **60 с**) у поточному стані **і** `min_consecutive` (**2**) послідовних оцінок того самого кандидата.
- Гейт рухає **лише** background-цикл: `GET /state` віддає гейтований стан з останнього циклу, а REST-полінг гейт не просуває (`GET /vital_signs` класифікує напряму для свого alert-check).
- Легаси-ключ `state_machine.min_time_in_state` (60 с) лишається deprecated: якщо передати його явно в `StateClassifier(...)`, діє симетричний gate для обох напрямків.

Перевір поточний стан:
```bash
curl -s http://localhost:8014/state | jq '{state, composite_score, time_in_state}'
curl -s http://localhost:8014/vital_signs | jq 'to_entries | map({key: .key, score: .value.score})'
```

### 6.3 Наратив

Система генерує людське пояснення стану: `GET /narrative` повертає `headline`, `summary`
та `segments` (пояснення по кожній підсистемі). Внутрішньо наратив спирається на causal graph
(`GET /causal_graph`), тому edges порожні, поки в БД менше 10 зразків у часовому вікні.

```bash
curl -s http://localhost:8014/narrative | jq '{headline, summary}'
curl -s http://localhost:8014/causal_graph | jq '{edges: (.edges | length)}'
```

### 6.4 Causal graph — реальні часові вікна й лаги

`calculate_causal_edges(history, window_seconds=300, timestamps=...)`:
- `window_seconds` — реальне часове вікно у секундах (не «кількість зразків»);
- `lag_seconds` — реальні секунди між підсистемами (обчислюється з timestamp-ів);
- `min_samples=10` — менше 10 перекриваючихся точок у вікні → edges = `[]`;
- `min_abs_correlation=0.3` — слабкі кореляції не показуються.

Тобто до накопичення історії (≈10 записів vital signs) causal graph порожній — це очікувана
поведінка, а не збій.

---

## 7. Troubleshooting

### Порт зайнятий

```bash
# Помилка: [Errno 98] Address already in use :8014
# або: Address already in use

# Знайти хто зайняв:
lsof -i :8014
# або
ss -tulpn | grep 8014
# або
fuser 8014/tcp

# Вбити:
fuser -k 8014/tcp
# або
kill -9 $(lsof -t -i:8014)

# Або запусти на іншому порті:
uv run uvicorn dpe.api.main:app --app-dir src --port 8015 --reload
# тоді BASE=http://localhost:8015
```

### DB path / SQLite

```bash
# Помилка: unable to open database file / no such table

# Перевір шлях:
cat .env | grep DB_PATH
# DB_PATH=data/dpe.db

# Створи директорію:
mkdir -p data
ls -lh data/dpe.db
# -rw-r--r-- 1 user user 64K ... data/dpe.db

# SQLite WAL mode — файл створюється автоматично при першому запиті.
# Якщо видалити — створиться заново:
rm data/dpe.db
curl -s http://localhost:8014/vital_signs | jq  # перестворить

# Кастомний шлях:
echo 'DB_PATH=/tmp/dpe.db' >> .env
uv run uvicorn dpe.api.main:app --app-dir src --port 8014 --reload
```

### ModuleNotFoundError: dpe

```bash
# Помилка: ModuleNotFoundError: No module named 'dpe'

# Причина: запускаєш без --app-dir src
# Правильно:
uv run uvicorn dpe.api.main:app --app-dir src --port 8014 --reload
# Неправильно:
uv run uvicorn dpe.api.main:app --port 8014  # ❌

# Альтернатива:
PYTHONPATH=src uv run uvicorn dpe.api.main:app --port 8014 --reload
uv pip install -e .  # тоді PYTHONPATH не потрібен
```

### BIOSCRIBE / Ingestion не стартує

```bash
# Окремий ingestion-процес не потрібен: FastAPI lifespan запускає
# background-цикл, який читає ринкові дані, рахує vital signs і сам пише
# vital_signs_history / state_history.
# Перевір, що API працює:
curl -s http://localhost:8014/health | jq
# last_vital_signs_update має оновлюватись під час роботи API.

# Логи background-циклу та live REST snapshot — дивись у stdout uvicorn.

# Перевір доступність Binance Futures REST:
curl -s https://fapi.binance.com/fapi/v1/ping | jq
# {} — ок

# WS manager (src/dpe/ingestion/ws_manager.py) НЕ стартує у lifespan FastAPI,
# тому GET /health → ws_connected залишається false, а BINANCE_FUTURES_WS
# у дефолтному запуску на живі дані не впливає.
```

Що робить background-цикл за один прохід (`src/dpe/api/main.py`):

1. оновлює кеш live snapshot (Binance Futures REST + Fear & Greed);
2. рахує 6 vital signs (`_compute_vital_signs`);
3. оцінює стан через асиметричний gate (`evaluate_transition`) і пише `vital_signs_history` / `state_history`;
4. зберігає live open interest у `open_interest` (щоб наступні цикли рахували реальну зміну OI);
5. перевіряє alert-правила і запускає async dispatch.

Тому background-цикл — єдиний writer історії та OI, а alert-правила спрацьовують навіть без
відкритого дашборду. WS manager лишається «not wired» — це відкрите product-рішення (слайс 4),
а не регресія.

### uv не знайдено

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
source ~/.cargo/env  # або ~/.bashrc
uv --version
# Альтернатива через pip:
pip install uv
```

### Webhook blocked / не доставляється

```bash
# Перевір delivery_error:
curl -s "http://localhost:8014/alerts?limit=5" | jq '.[].delivery_error'

# "blocked unsafe url" — ти вказав localhost/private IP.
# Використай https://webhook.site для тесту:
# 1. відкрий https://webhook.site, скопіюй URL типу https://webhook.site/abc-123
# 2. ALERT_WEBHOOK_URL=https://webhook.site/abc-123
# 3. curl -X POST http://localhost:8014/alerts/test

# "no webhook configured" — ALERT_WEBHOOK_URL порожній, це норма для dev.
```

### Dashboard не завантажується

```bash
# Перевір що файл існує:
ls -lh static/dashboard.html

# Перевір що FastAPI його віддає:
curl -s http://localhost:8014/ | grep -q "Digital Physiology Engine" && echo "OK" || echo "FAIL"

# Якщо 404 "Dashboard not found" — запускаєш не з кореня проєкту.
# Запускай з кореня:
cd /home/ihor/projects/digital-physiology-engine
uv run uvicorn dpe.api.main:app --app-dir src --port 8014 --reload
```

### Тести падають

```bash
uv run pytest -v
# Якщо падає через DB lock — видали tmp файли:
rm -f /tmp/*api_test.db
uv run pytest -v --tb=short

# Якщо ModuleNotFoundError — перевстанови:
uv sync --frozen
uv pip install -e .
```

### `POST /alerts/test` повертає 503

```bash
curl -s -X POST http://localhost:8014/alerts/test
# {"detail":"alerts test endpoint is disabled: DPE_API_KEY is not configured"}
```

Так і має бути в production: ендпоїнт вимкнено, поки не заданий `DPE_API_KEY`.

```bash
# Варіант A — задати ключ (тоді потрібен заголовок)
echo 'DPE_API_KEY=my-secret-key' >> .env
curl -s -X POST http://localhost:8014/alerts/test -H "X-API-Key: my-secret-key"

# Варіант B — для локальної розробки
echo 'DPE_ENV=development' >> .env
```

### CORS-помилки в браузері

За замовчуванням CORS вимкнено, і cross-origin запити з браузера блокуються — так і має бути.
Якщо dashboard віддається з іншого домену, вкажи origins:

```bash
echo 'DPE_CORS_ORIGINS=https://dashboard.example.com' >> .env
# перезапусти сервер
```

### Causal graph порожній

`{"edges": []}` — це нормально, поки в БД менше 10 зразків vital signs у часовому вікні
(`min_samples=10`). Набери історію: залиш API запущеним — його background-цикл сам
записує `vital_signs_history` — і edges з'являться.

---

## 8. Корисні команди

```bash
# Швидка перевірка що все 200 (скопіюй цілком)
BASE=http://localhost:8014
for p in /health /symbols /vital_signs /state "/alerts?limit=5" /tickers /narrative /causal_graph "/vital_signs/history?hours=1" "/state/history?hours=1" /support /; do
  printf "GET %-25s " "$p"
  curl -s -o /dev/null -w "%{http_code}\n" "$BASE$p"
done
printf "POST %-25s " "/alerts/test"
curl -s -o /dev/null -w "%{http_code}\n" -X POST "$BASE/alerts/test"

# Логи uvicorn з рівнем DEBUG
uv run uvicorn dpe.api.main:app --app-dir src --port 8014 --reload --log-level debug

# Запуск на 0.0.0.0 для доступу з мережі
uv run uvicorn dpe.api.main:app --app-dir src --host 0.0.0.0 --port 8014 --reload
# тоді відкрий http://<твій-IP>:8014 з іншого пристрою

# Docker — подивитись логи
docker compose logs -f app

# Очистити кеші
make clean
rm -rf .venv data/dpe.db
uv sync --frozen

# Перевірити конфіг який реально завантажився
uv run python -c "from dpe.config import settings; print(settings.model_dump_json(indent=2))" | jq

# Ті самі перевірки, що й у CI
uv run pytest -q && uv run ruff check src/ tests/ && uv run ruff format --check src/ tests/ && uv run mypy src/
```

---

*Повна архітектура: `.project/ARCHITECTURE.md` · Короткий огляд: `README.md` · Stack: Python 3.12 · FastAPI · Pydantic · SQLite · uv · Docker*
