# Digital Physiology Engine

## Goal
AI Market Intelligence System that monitors Binance (and later broader crypto markets) as a living organism — analyzing the interaction of subsystems rather than individual assets or traders.

## Users
- Crypto traders seeking systemic understanding
- Analysts monitoring market structure
- Quant funds needing early warning signals
- Researchers studying market microstructure

## Value Proposition
Instead of "BTC +5%", the system answers:
"What is the physiological state of the Binance organism — and why?"

## Stack
- Language: Python >=3.11
- Package Manager: uv
- Framework: FastAPI
- Database: SQLite (MVP) → PostgreSQL/TimescaleDB (production)
- Real-time: WebSocket + asyncio
- Frontend: HTML + Chart.js (dashboard)
- Deployment: Docker

## Links
- Global AI-Team: /run/media/ihor/VanSum_Disk/AI-Team
- Binance API Docs: https://binance-docs.github.io/apidocs/
- ASRI (related project): https://github.com/dissensus-ai/asri

## MVP Scope
- Binance as single organism
- 6 Vital Signs: Liquidity, Volatility, Stress, Leverage, Fear, Activity
- Real-time state classification: HEALTHY → TENSION → STRESS → ACUTE SHOCK
- Causal graph showing subsystem interactions
- Narrative AI explanations
- Live dashboard with vital signs
- Alert system for state changes
