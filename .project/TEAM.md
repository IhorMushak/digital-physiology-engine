# Team

## Generated: 2026-08-26
## Task: Digital Physiology Engine — AI Market Intelligence System

## Analysis

### Goal
Build a real-time system that monitors Binance as a living organism, calculates vital signs (Liquidity, Volatility, Stress, Leverage, Fear, Activity), classifies systemic state, and provides causal narrative explanations.

### Unknowns
- Exact WebSocket tier behavior for futures (public vs market paths)
- Optimal thresholds for state transitions
- Computational cost of order book reconstruction at scale
- How to handle rate limits during high-volatility events

### Constraints
- MVP scope: Binance only
- Public APIs only (no auth required for core features)
- Latency: seconds (not milliseconds)
- Budget: $0 for data sources
- 10 symbols for MVP monitoring

## Agents

| # | Agent | Role | Capabilities | Status |
|---|-------|------|--------------|--------|
| 1 | Solution Architect | Architecture | system design, data model, state machine, API contracts | pending |
| 2 | Backend Engineer | Data Layer | WebSocket/REST ingestion, DB, normalization | pending |
| 3 | Backend Engineer | Processing | Vital signs calculators, state classifier | pending |
| 4 | Backend Engineer | Intelligence | Causal graph, narrative engine | pending |
| 5 | Backend Engineer | API | REST endpoints, WebSocket server | pending |
| 6 | Frontend Engineer | Dashboard | HTML/JS real-time dashboard | pending |
| 7 | Backend Engineer | Alerts | Alert system, webhooks | pending |
| 8 | QA Engineer | Testing | Full test suite | pending |
| 9 | Security Reviewer | Security | API security, input validation | pending |

## Dependency Graph

```
Research (DONE — via Technical Researcher)
    ↓
Architecture (Phase 1)
    ↓
Data Layer (Phase 2)
    ↓
Vital Signs (Phase 3)
    ↓
State + Causal + Narrative (Phase 4)
    ↓
API Layer (Phase 5)
    ↓
Dashboard (Phase 6) ←→ Alerts (Phase 7)
    ↓
QA (Phase 8)
    ↓
Security (Phase 9)
```

## Execution Plan

### Phase 1: Architecture
- Solution Architect: System design, data model, state machine, API contracts

### Phase 2: Data Layer
- Backend Engineer: Binance WS + REST ingestion, external API polling, SQLite accumulation

### Phase 3: Vital Signs
- Backend Engineer: 6 vital sign calculators (Liquidity, Volatility, Stress, Leverage, Fear, Activity)

### Phase 4: Intelligence
- Backend Engineer: State classifier, causal graph, narrative AI engine

### Phase 5: API
- Backend Engineer: FastAPI REST + WebSocket for real-time data

### Phase 6: Dashboard
- Frontend Engineer: HTML + Chart.js live dashboard

### Phase 7: Alerts
- Backend Engineer: Alert system with webhooks (Discord, generic)

### Phase 8: Quality
- QA Engineer: Test suite for all components

### Phase 9: Security
- Security Reviewer: Audit
