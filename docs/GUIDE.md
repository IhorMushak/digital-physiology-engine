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
# .project/  config/  src/  static/  tests/  pyproject.toml  Makefile  docker-compose.yml  .env.example

# 3. Створи .env з шаблону
cp .env.example .env
cat .env
# APP_ENV=development
# DB_PATH=data/dpe.db
# ALERT_WEBHOOK_URL=
# ...

# 4. Встанови залежності (створює .venv)
uv sync

# 5. (опційно) Встанови пакет у editable режимі
uv pip install -e .

# 6. Запусти тести — має бути 120 passed
uv run pytest -v
# або
make test

# Очікуваний вивід:
# 120 passed, 27 warnings in ~1s
# warnings — DeprecationWarning для datetime.utcnow() (не критично)

# 7. Перевір лінт та типи (опційно)
uv run ruff check src/ tests/
uv run mypy src/
```

**Що відбувається при `uv sync`:**
- Читає `pyproject.toml` + `uv.lock`
- Створює `.venv` (якщо немає)
- Ставить `fastapi`, `uvicorn[standard]`, `websockets`, `httpx`, `aiosqlite`, `pydantic`, `numpy` та dev-залежності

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
```

`Dockerfile` виконує `uvicorn dpe.api.main:app --host 0.0.0.0 --port 8000` всередині контейнера `python:3.12-slim` (залежності ставляться через `uv sync --frozen --no-dev`, віртуальне оточення — `/app/.venv`).

Відкрий:
```
http://localhost:8000
```

### Спосіб C — Makefile

```bash
make install   # uv sync
make dev       # uv run uvicorn dpe.api.main:app --reload --port 8000
make run       # docker compose up
make test      # pytest -v
make lint      # ruff check
make typecheck # mypy src/
make build     # docker compose build
make clean     # видалити __pycache__
```

| Спосіб | Порт | Команда | Коли використовувати |
|---|---|---|---|
| **A uvicorn 8014** | 8014 | `uv run uvicorn dpe.api.main:app --app-dir src --port 8014 --reload` | Розробка, LIVE dashboard |
| **B docker** | 8000 | `docker compose up` | Ізоляція, прод-подібний запуск |
| **C make dev** | 8000 | `make dev` | Швидкий старт без ручного набору |

> Усі 3 способи запускають **той самий FastAPI app** (`src/dpe/api/main.py:43`). Різниця лише в порті та способі ізоляції.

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
#   "liquidity":  {"name":"liquidity","score":50,"label":"Neutral","components":{},"metadata":{...},"calculated_at":...},
#   "volatility": {"name":"volatility","score":...},
#   "stress":     {"name":"stress","score":...},
#   "leverage":   {"name":"leverage","score":50,"label":"Neutral","metadata":{"note":"placeholder..."}},
#   "fear":       {"name":"fear","score":...},
#   "activity":   {"name":"activity","score":...},
#   "timestamp":  1724670000000
# }

# 4. State — стан організму
curl -s $BASE/state | jq
# {
#   "state": "HEALTHY",          # HEALTHY | TENSION | STRESS | ACUTE_SHOCK
#   "composite_score": 42.5,     # 0–100
#   "time_in_state": 12.34,      # секунди
#   "timestamp": 1724670000000
# }

# 5. Alerts — порожньо на старті
curl -s "$BASE/alerts?limit=10" | jq
# []

# 6. Alerts з фільтрами
curl -s "$BASE/alerts?limit=5&since=0" | jq
curl -s "$BASE/alerts?severity=INFO" | jq
curl -s "$BASE/alerts?severity=WARNING" | jq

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
for path in /health /symbols /vital_signs /state "/alerts?limit=5" /; do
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
# false, "webhook https://... returned 404" — якщо URL невірний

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

Payload для Discord (`src/dpe/alerts/manager.py:290`):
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
# "webhook https://... returned 404" — невірний URL або сервер не відповідає
```

**SSRF захист** (`src/dpe/alerts/manager.py:22`): блокуються `localhost`, `127.0.0.1`, `::1`, `10/8`, `192.168/16`, `172.16-31/12`, `169.254.169.254`. Для локального тестування використовуй https://webhook.site — створи тимчасовий URL і підстав у `ALERT_WEBHOOK_URL`.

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

### 5.5 API Key для POST /alerts/test

```bash
# Якщо DPE_API_KEY задано — POST вимагає header
echo 'DPE_API_KEY=my-secret-key' >> .env
uv run uvicorn dpe.api.main:app --app-dir src --port 8014 --reload

curl -s -X POST http://localhost:8014/alerts/test | jq          # 401 {"detail":"invalid api key"}
curl -s -X POST http://localhost:8014/alerts/test -H "X-API-Key: my-secret-key" | jq  # 200
curl -s -X POST http://localhost:8014/alerts/test -H "X-API-Key: wrong" | jq           # 401
```

Без `DPE_API_KEY` (порожньо) — `POST /alerts/test` відкритий (dev-режим, `src/dpe/api/main.py:343`).

---

## 6. Як інтерпретувати vital signs та state

### 6.1 Шкала vital signs

Кожен vital sign — **0–100**. Напрям «погано» різний:

| Vital Sign | 0 | 50 | 100 | «Погано» коли |
|---|---|---|---|---|
| **Liquidity** | Немає ліквідності (critical) | Нейтрально | Глибока книга (healthy) | **LOW** — низький score погано |
| **Volatility** | Штиль | Нейтрально | Екстремальна волатильність | **HIGH** — високий score погано |
| **Stress** | Спокій | Нейтрально | Масові ліквідації | HIGH |
| **Leverage** | Низьке плече | Нейтрально | Перекредитовано | HIGH |
| **Fear** | Extreme Greed | Neutral | Extreme Fear | HIGH |
| **Activity** | Низька активність | Нейтрально | Екстремальна активність | HIGH |

`leverage` зараз **placeholder 50** (`src/dpe/api/main.py:210` — `metadata.note: "placeholder - funding rate integration pending"`). Інші 5 — реальні калькулятори з fallback 50 при помилці.

**Labels** (`src/dpe/vital_signs/__init__.py:31` + `config/settings.yaml:32`):

| Vital Sign | critical | warning | healthy | Інтерпретація score |
|---|---|---|---|---|
| liquidity | 20 | 40 | 70 | <20 critical, 20–40 warning, 40–70 neutral, >70 healthy |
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
- Мінімум 60с у стані перед будь-яким переходом

Перевір поточний стан:
```bash
curl -s http://localhost:8014/state | jq '{state, composite_score, time_in_state}'
curl -s http://localhost:8014/vital_signs | jq 'to_entries | map({key: .key, score: .value.score})'
```

### 6.3 Наратив

Коли стан змінюється, система генерує людське пояснення (див. `src/dpe/narrative/`). У MVP — через `GET /state` та WebSocket. Повний наратив з causal graph — у наступних фазах (див. `.project/ARCHITECTURE.md`).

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
# Ingestion pipeline (Binance WS) — окремий процес, не обов'язковий для API/dashboard.
# API працює і без нього (vital signs рахуються з Accumulator + fallback 50).

# Якщо хочеш запустити ingestion:
uv run python -m dpe.ingestion.pipeline
# Логи WS manager — дивись у stdout uvicorn

# Перевір доступність Binance:
curl -s https://fapi.binance.com/fapi/v1/ping | jq
# {} — ок

# Якщо WS не конектиться — перевір BINANCE_FUTURES_WS у .env:
cat .env | grep BINANCE
# BINANCE_FUTURES_WS=wss://fstream.binance.com  (дефолт правильний)
```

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
uv sync
uv pip install -e .
```

---

## 8. Корисні команди

```bash
# Швидка перевірка що все 200 (скопіюй цілком)
BASE=http://localhost:8014
for p in /health /symbols /vital_signs /state "/alerts?limit=5" /; do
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
uv sync

# Перевірити конфіг який реально завантажився
uv run python -c "from dpe.config import settings; print(settings.model_dump_json(indent=2))" | jq
```

---

*Повна архітектура: `.project/ARCHITECTURE.md` · Короткий огляд: `README.md` · Stack: Python 3.12 · FastAPI · Pydantic · SQLite · uv · Docker*
