# Project State

## Last Updated: 2026-12-12T10:32:53Z

## Current Phase
Пауза після завершення soft-monetization кроків 1–3. Фактичний стан реалізації:

- **Background-цикл — єдиний writer історії, OI і тригер alert-правил.** FastAPI lifespan
  запускає один цикл: snapshot → vital signs → гейтований стан → `vital_signs_history` /
  `state_history` → `open_interest` → alert-check + async dispatch. Окремого ingestion-процесу
  немає.
- **OI реальний, але стрес частковий.** `oi_change_pct` рахується за реальними записами
  `open_interest`; натомість `liquidations` не пише жоден компонент (writer-а немає), тому
  liquidation-velocity лишається 0, а stress-скор **не відображає каскадів ліквідацій** —
  верхній стан ACUTE_SHOCK фактично обмежений наявними сигналами.
- **Асиметричний dwell (2B) wired у рантаймі.** `evaluate_transition()` — runtime-шлях циклу:
  ескалації негайні (`escalation_dwell_seconds` = 0), відновлення — `recovery_dwell_seconds`
  (60 с) **і** 2 послідовні кандидати. Гейт рухає лише цикл; `/state` віддає гейтований
  стан, REST-полінг гейт не рухає.
- **Alerts оцінюються і в циклі, і на REST** (`GET /vital_signs`, `GET /state`), дедуп —
  per-rule cooldown спільного `AlertManager`.
- **`ws_manager` лишається «not wired»** (жоден `src/`-код його не стартує; `/health`
  → `ws_connected=false`) — це відкрите **product-gated** рішення слайсу 4 (див. Pending №11).
- **М'яка монетизація, кроки 1–3 виконані в коді та доках:** валідація sponsor URL і BTC
  адреси (`2546820`), сторінка підтримки `static/support.html` (`8978964`), правдивість
  формулювань у README/GUIDE (`85126f9`). **Канали Ko-fi і BTC залишаються УМОВНИМИ** до
  тестових транзакцій власника (Ko-fi: $1 через PayPal; BTC: гаманець + тестова транзакція);
  сторінка Ko-fi створена, але приймання платежу з України власником не підтверджено.
- **Публічного інстансу ще немає** (інстанс не куплено; домен не придбано). Бюджет
  ~$60–85/рік — планова оцінка (VPS ~$50–70 + домен ~$10–15).
- Репозиторій `IhorMushak/digital-physiology-engine` на момент snapshot **синхронізовано з
  origin на `85126f9`** (`git ls-remote origin main` → `85126f9`). Цей snapshot-коміт буде
  лише локальним (main — ahead origin) і не застосується до публікації без окремого кроку
  push.

## Completed Tasks
| # | Task | Agent | Status | Files Changed / Evidence |
|---|------|-------|--------|-------------------------|
| 1 | Project scaffolding | orchestrator | done | project structure, pyproject.toml, Dockerfile, docker-compose.yml, .gitignore, Makefile, .env.example, config/settings.yaml, .project/PROJECT.md, .project/TEAM.md |
| 2 | Architecture design | Solution Architect | done | `.project/ARCHITECTURE.md` |
| 3 | Data layer implementation | Backend Engineer | done | `src/dpe/ingestion/` (ws_manager, accumulator, schema.sql) |
| 4 | Vital signs calculators | Backend Engineer | done | `src/dpe/vital_signs/` (6 калькуляторів + polarity fix) |
| 5 | State classifier + causal graph + narrative | Backend Engineer | done | `src/dpe/state_machine/`, `src/dpe/causal_graph/`, `src/dpe/narrative/` |
| 6 | API layer (REST + WebSocket) | Backend Engineer | done | `src/dpe/api/main.py` — 12 GET + 1 POST REST + 1 WS + dashboard |
| 7 | Dashboard | Frontend Engineer | done | `static/dashboard.html` |
| 8 | Alerts system | Backend Engineer | done | `src/dpe/alerts/manager.py` + SSRF |
| 9 | Test suite | QA Engineer | done | `tests/` — 220 тестів |
| 10 | Security review | Security Reviewer | done | SSRF, auth gate, CORS default-off, redaction |
| 11 | **P0** — runnable in Docker / from a clean clone | Engineering | done | `ca77a6e` — packaging, Dockerfile, compose, config, accumulator/schema, polarity, docs |
| 12 | **P1-A** — real market data, SSRF, test-endpoint gate | Engineering | done | `4f770d9` — Binance REST шляхи/формати, реальний OI, SSRF (DNS + numeric IP), auth, CORS |
| 13 | **P1-B** — truthful live data path | Engineering | done | `f03474e` — snapshot cache + singleton accumulator, activity baseline, causal lags, dwell-time |
| 14 | **P2-C** — ruff clean | Engineering | done | `a6f874a` — ruff 142 → 0 (форматування + B008 config) |
| 15 | **P2-D** — mypy strict clean | Engineering | done | `333c65d` — mypy 158 → 0; 3 дефекти виправлено, +4 регресійних тести |
| 16 | **P2-E** — CI pipeline | DevOps | done | `84d4f1b` — `.github/workflows/ci.yml` (quality + docker smoke) |
| 17 | **P2-F** — documentation sync | Engineering | done | README.md, docs/GUIDE.md, .project/state/PROJECT_STATE.md, Makefile, config/settings.yaml |
| 18 | **P3** — м'яка монетизація: MIT + opt-in `/support` | Engineering | done | `LICENSE` (MIT), `GET /support`, футер дашборду (i18n uk/en), `.env.example`, README §10, GUIDE §5.7, +5 тестів |
| 19 | **P4** — публікація на GitHub | Engineering | done | `IhorMushak/digital-physiology-engine` (public), `[project.urls]`, `.github/FUNDING.yml`, CI-бейдж, README §14 Contributing, topics, опис |
| 20 | **P5** — робочі донат-канали (Ko-fi створено) | Engineering | done | `79eac76` + Ko-fi-юзернейм виправлено з `ihormushak` (404) на `digital_psy_engine` (200); *уточнення 2026-12-12:* сторінка створена, але сам канал лишається **умовним** до тестової транзакції власника (Decision 17) |
| 21 | Background ingestion owns vital-signs history | Engineering | done | `48549bc` — фоновий ingestion-цикл сам пише `vital_signs_history` / `state_history`; єдина точка `_compute_vital_signs`; `/health` показує `last_vital_signs_update`; +6 тестів у `tests/test_background_ingestion.py` |
| 22 | Dashboard redesign: themes, composite ring, history ranges | Engineering | done | `21333ed` — light/dark теми, sticky sidebar, composite ring, radar, range-switch `live`/`1h`/`6h`/`24h`/`168`; leverage-картка показує реальні funding rate і longs share із `metadata`; відновлено `vs_*` i18n-ключі |
| 23 | Dashboard live-details stabilization and accessibility sync | Engineering | done | `fbbca06` — збереження теми/мови в `localStorage` та anti-FOUC до першого рендера; `detailCache` зберігає останні реальні деталі без стирання fallback-only даними; stale-маркер для HTTP-помилок; синхронізація `aria-pressed`, `aria-label`, `:focus-visible` і `prefers-reduced-motion`; статусні слова через i18n; 190 тестів |
| 24 | Remove legacy ingestion process | Engineering | done | `1099671` — видалено невикористовуваний legacy-модуль ingestion та 5 його тестів; background-цикл API лишається єдиним writer історії; тепер 190 тестів; ruff clean; mypy — 24 source files |
| 25 | Background cycle owns open-interest persistence and alert evaluation | Engineering | done | `5b72011` — цикл після `_persist_history` пише live open interest у `open_interest` (PK `symbol + timestamp` дедупує) → stress рахує реальний `oi_change_pct`; alert-правила оцінюються в циклі (`check()` + async dispatch у try/except), REST-оцінювання лишається, дедуп — per-rule cooldown singleton; `ws_manager` задокументовано як «not wired»; +3 тести, 190 → 193 |
| 26 | Asymmetric dwell gate for state transitions (2B) | Engineering | done | `d1de697` — ескалація негайна (`escalation_dwell_seconds` = 0, `min_consecutive` не вимагається), відновлення — `recovery_dwell_seconds` = 60 **і** 2 послідовні кандидати; параметри в `StateMachineConfig` + `config/settings.yaml`; легаси `min_time_in_state` (deprecated) лишається симетричним gate при явній передачі; гейт рухає лише background-цикл, `/state` віддає гейтований стан; +10 тестів, 193 → 203 |
| 27 | Soft-monetization step 1: sponsor/BTC validation hardening | Engineering | done | `2546820` — sponsor URL лише https (http тільки localhost), без userinfo/фрагментів, ≤2048; label ≤80; BTC-адреса валідується за checksum (Base58Check / bech32 SegWit v0, mainnet); футер: BTC-only мітка + copy-кнопка; +15 тестів, 203 → 218 |
| 28 | Soft-monetization step 2: static support page | Engineering | done | `8978964` — `static/support.html` (без зовнішніх ассетів і трекінгу) рендерить Ko-fi/BTC канали з валідованого `/support`, бюджет і дисклеймери uk/en; sidebar дашборду веде на сторінку замість сирого JSON; +2 тести, 218 → 220 |
| 29 | Docs sync after soft-monetization steps 1–2 | Engineering | done | `85126f9` — README §10 / GUIDE §5.7 / PROJECT_STATE переведені на правдиві формулювання: Ko-fi і BTC — умовні до тестових транзакцій власника, комісії Ko-fi/PayPal із контекстом Free-режиму, бюджет як планова оцінка, податковий дисклеймер; лічильники 203 → 220; +0 тестів (лише документація); evidence — independent review PASS |

## In Progress
(none)

## Pending Tasks
| # | Task | Owner | Dependencies |
|---|------|-------|--------------|
| 1 | Увімкнути GitHub Sponsors у акаунті `IhorMushak` (Settings → Sponsors) | Founder | `.github/FUNDING.yml` вже у репо — кнопка з'явиться автоматично; потрібен waitlist або fiscal host (напр. Open Source Europe), UA не в регіонах виплат Stripe |
| 2 | Створити BTC-гаманець (адреса відома: `16PtcbaLTokaqVjKC1yFrkQfMSS3tcKThY`) | Founder | адреса валідна за checksum, але 0 транзакцій (грудень 2026); потрібні створення/підтвердження гаманця і тестова транзакція власника |
| 3 | Публічний інстанс + Telegram-канал (тижневий дайджест стану) | Founder | п.2; production-передумови №4–№7; без трафіку донати не працюють |
| 4 | Rate limiting на REST/WebSocket | Backend | перед production |
| 5 | Dashboard/API auth (зараз публічні) | Backend | перед production |
| 6 | Secrets rotation для webhook URL | DevOps | перед production |
| 7 | TLS termination (HTTPS перед публікацією) | DevOps | перед production |
| 8 | PostgreSQL/TimescaleDB замість SQLite | Backend | scale phase |
| 9 | Pro-рівень (L3): API-токени, історія, більше символів | Backend | після підтвердження попиту |
| 10 | Розширення підсистем (macro/micro organism) | Architecture | post-MVP |
| 11 | **WS-рішення (слайс 4)**: або повний wire (`ws_manager` + підписки, writers для `liquidations`/`trades`, freshness-контроль, retention-політика), або deprecate/remove `ws_manager` і raw-таблиці без writer-а | Architecture + Engineering | перевірка доступності Binance Futures WS у регіоні майбутнього деплою + продуктове рішення, чи потрібні реальні `liquidations` (без них stress-скор частковий) |
| 12 | **Owner-верифікація Ko-fi**: тестова транзакція $1 через PayPal (підтвердити реальне отримання на UA-акаунт), display name → «Digital Physiology Engine», goal під бюджет інстансу | Founder | після — оновлення статусів каналів у README/GUIDE з умовних на робочі **лише за фактом** |

## Next Steps — Pause Checkpoint (2026-12-12)

Упорядкований план після паузи (порядок важливий — кожен крок відкриває наступний):

1. **Owner-докази каналів** — BTC: створити/підтвердити гаманець і зробити тестову
   транзакцію; Ko-fi: тестова транзакція $1 через PayPal, display name → «Digital Physiology
   Engine», goal під бюджет інстансу. **Лише після фактичного підтвердження** перевести
   статуси каналів у README/GUIDE з умовних на робочі (Pending №2, №12).
2. **Production-hardening слайс** — rate limiting (№4), TLS termination (№7), secrets
   rotation (№6), auth-рішення (№5) — за участю архітектора й security-рев'юера; обов'язково
   **перед** публічним інстансом.
3. **Публічний інстанс + домен + sponsor-конфіг** — `DPE_SPONSOR_URL`, `DPE_SPONSOR_LABEL`,
   `DPE_CRYPTO_ADDRESS`; перевірити `/static/support.html` у сконфігурованому стані
   (канали показані, бюджет/дисклеймери на місці, кнопка копіювання BTC-адреси працює).
4. **Дистрибуція і прозорість** — Telegram-тижневий дайджест стану, квартальний бюджетний
   звіт, opt-in список SUPPORTERS; метрики **без трекінгу**: лічильник імпрешнів `/support`
   на боці сервера (без cookie, fingerprint і сторонніх пікселів), за потреби — короткі
   `/go-*` redirect-лінки без ідентифікації відвідувача.
5. **WS-рішення слайсу 4** (Pending №11) — wire vs deprecate, за результатами регіональної
   проби доступності Binance WS.
6. **Scale/Pro — лише за підтвердженого попиту**: PostgreSQL/TimescaleDB замість SQLite (№8),
   L3 API-токени й розширена історія (№9), мультисимвол понад поточний `btcusdt`-розрахунок
   (конфіг на 10 символів — **майбутня вимога, не скорочувати**).

**Примітка паузи:** In Progress — none; робоче дерево чисте; локальний контейнер зібрано з
`85126f9`. Розробка зупинена на snapshot-коміті — push цього snapshot-коміту виконується
окремим кроком після підтвердження власника.

## Decisions
| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Polarity vital signs: **вище = гірше** для всіх шести | Універсальна конвенція; `Fear` = `100 − Fear&Greed`, `Liquidity` 0 = здорова книга |
| 2 | `uv.lock` комітиться; Dockerfile/compose без bind mount `.:/app`; `.env` в compose — optional | Відтворювана збірка з чистого клону; bind mount затирав би `.venv` усередині образу |
| 3 | Env: канонічні вкладені `DPE_*__*` + legacy плоскі через власну мапу | Пріоритет: канонічна env → legacy env → YAML → дефолти |
| 4 | Binance REST: `/fapi/v1/ticker/24hr`; futures-поля `volume`/`count`/`closeTime`; `fundingRate`, L/S, taker — списки | Відповідає актуальному API Binance; раніше парсились spot-поля |
| 5 | OI зміна = live `openInterest` + попередній запис з БД; без історії — не повідомляється | Заборона вигаданих ринкових даних |
| 6 | SSRF: статичні перевірки + DNS-резолв перед відправкою | Закриває numeric-IP, trailing-dot, wildcard-DNS, DNS-rebinding |
| 7 | `/alerts/test`: `secrets.compare_digest`; у production без ключа — 503 | Незахищений POST недоступний у production ніколи |
| 8 | CORS вимкнено за замовчуванням, вмикається `DPE_CORS_ORIGINS` | Safe default; dashboard served з того самого origin |
| 9 | Live snapshot кеш TTL = `update_interval` під `asyncio.Lock`; `DataAccumulator` — singleton із thread-local з'єднаннями | Не бити по Binance на кожен poll dashboard; без витоку з'єднань |
| 10 | `StateClassifier`: асиметричний gate — ескалація негайна (`escalation_dwell_seconds` = 0), відновлення потребує `recovery_dwell_seconds` (60 с) **і** `min_consecutive` (2); гейт рухає лише background-цикл | Захист від flapping станів без затримки ескалації |
| 11 | Activity = відносна до baseline (ratio 1 → 50, подвоєння → +25) | Абсолютний volume не порівнянний між символами та режимами ринку |
| 12 | Causal graph: реальне часове вікно й реальні лаги, `min_samples=10`, `min_abs_correlation=0.3` | Не показати кореляцію, вираховану з «псевдочасу» |
| 13 | `mypy --strict` залишається strict; виправлення — анотаціями, не послабленням конфігу | Типова дисципліна — не декоративна |
| 14 | CI: два job-и — `quality` (pytest + ruff + ruff format + mypy) та `docker` (build + `/health` smoke) | Раннє виявлення регресій та зламаного образу |
| 15 | Ліцензія MIT + підтримка лише через opt-in змінні (`DPE_SPONSOR_*`, `DPE_CRYPTO_ADDRESS`) | Донати не мають блокувати ядро; self-host не показує нікого; посилання валідуються на сервері |
| 16 | Background-цикл — єдиний writer історії, `open_interest` та тригер alert-правил; `ws_manager` лишається не підключеним | Один процес, один writer; cooldown дедуплює цикл і REST; підключення WS — окреме product-рішення |
| 17 | Канали підтримки — умовні до тестової транзакції власника | Твердження «Ko-fi + PayPal працює з України» і контроль BTC-гаманця не підтверджені тестовими транзакціями; комісії, податковий дисклеймер і статуси каналів розкриваються в README/GUIDE чесно, без безумовних обіцянок |

## Verification Evidence
| Check | Result |
|-------|--------|
| `pytest -q` | 220 passed, 271 warnings in 3.75s (2026-12-12) |
| `fbbca06` dashboard verification | `node --check` обох inline-блоків — OK; runtime `GET /` — HTTP 200 (85 531 bytes) |
| `ruff check src/ tests/` | All checks passed! |
| `ruff format --check src/ tests/` | 36 files already formatted |
| `mypy src/` | Success: no issues found in 24 source files |
| Clean clone → `uv sync --frozen` → `pytest` | passed (виконано на P0) |
| `docker build` + container `/health` | HTTP 200, `{"status":"ok",...}` |
| `docker compose up` | працює (виконано на P0) |
| Live Binance API | vital signs 6/6 з реальними значеннями; activity baseline-relative (38 «Low» та 82 «Very High» у різні запуски), а не 100 «завжди» |
| WebSocket `/ws/vital_signs` | live-потік vital signs OK |
| `POST /alerts/test` | 200, severity INFO, title з drivers |
| `uv build --wheel` | wheel зібрано; `license: MIT`, `[project.urls]` присутні у метаданих |
| `git ls-remote origin` | доступ до `IhorMushak/digital-physiology-engine` — OK (push-права) |
| Ko-fi сторінка | `ko-fi.com/digital_psy_engine` → HTTP 200, display name «Support Vansum», About-текст про DPE присутній, PayPal-кнопки в HTML (`PaypalButton`, `PayPalExpressCheckout`), gallery 200. Старий юзернейм `ko-fi.com/ihormushak` → **404** (виправлено) |
| `1099671` legacy-ingestion removal | `pytest -q` — 190 passed, 143 warnings; `ruff check src/ tests/` — All checks passed!; `ruff format --check src/ tests/` — 36 files already formatted; `mypy src/` — no issues in 24 source files; `from dpe.api.main import app` — API_IMPORT=OK |
| `5b72011` background-cycle OI + alerts | independent review: `pytest -q` — 193 passed, 164 warnings; runtime `GET /` — HTTP 200; OI-рядки пишуться в БД циклом; `ws_connected=false` у рантаймі |
| `d1de697` asymmetric dwell gate (2B) | independent review + повторний прогін у цій сесії: `pytest -q` — 203 passed, 203 warnings in 2.91s; `ruff check src/ tests/` — All checks passed!; `ruff format --check src/ tests/` — 36 files already formatted; `mypy src/` — no issues in 24 source files; runtime `GET /` — HTTP 200 |

| `2546820` sponsor/BTC validation hardening | security audit: `pytest -q` — 218 passed; ruff/mypy/format clean; URL/BTC bypass-тестування (userinfo/фрагменти/localhost-пастки, checksum-вектори) — bypass не знайдено; runtime обидві env-гілки `/support` OK |
| `8978964` static support page | independent review: `pytest -q` — 220 passed; `node --check` обох inline-блоків сторінки; runtime `/static/support.html` — HTTP 200 в обох env-станах (без env і з Ko-fi+BTC) |
| `85126f9` docs-sync (soft-monetization 1–2) | independent review — PASS по всіх пунктах (комісії з контекстом Free/PayPal, умовні статуси каналів, бюджет як планова оцінка, податковий дисклеймер, лічильники 220, Pending №1–3 лише факт-уточнення, Decision 17, FUNDING.yml без змін); повторний прогін у snapshot-сесії: collect-only — 220 collected, `pytest -q` — 220 passed, 271 warnings in 3.75s |
| push діапазону `69f5820..85126f9` | `git ls-remote origin main` → `85126f9d4c3cd1dbc1bc3f977d412c6ca9b72ed5` (== локальний HEAD на момент snapshot); `main...origin/main` — синхронізовано; snapshot-коміт після цієї точки лишається локальним (ahead) |

## Metrics
- Commits: 18 feature-мільстоунів (P0 + P1-A + P1-B + P2-C + P2-D + P2-E + P2-F + P3 + P4 + P5 + background ingestion + dashboard redesign + dashboard live-details stabilization + legacy ingestion removal + background-cycle OI/alerts + asymmetric dwell gate + sponsor/BTC validation hardening + static support page).
  *Примітка:* лічильник веде **продуктові/інженерні里程碑**, а не всі коміти гілки. Docs-only
  коміти (`de5dd61`, `69f5820`, `85126f9` та ін.) у цей перелік **не** входять і лічильник
  не збільшують. Усього в гілці 34 коміти, з них 11 docs-only.*
- Tests: 220 (122 + 98 регресійних)
- ruff findings: 142 → 0
- mypy findings (strict): 158 → 0
- REST endpoints: 13 (12 GET + 1 POST) + 1 WebSocket
- Python files audited: 24
- License: MIT (з 2026-12-10)
