# Implementation Plan
## Niyam Exchange Automated Crypto Trading Web Portal

**Version:** 1.0  
**Date:** 2026-12-24  
**Estimated Delivery:** 6 Structured Engineering Phases

---

## 1. Target Project Folder Structure

```text
niyam-trading-portal/
├── .env.example
├── .gitignore
├── Dockerfile
├── docker-compose.yml
├── Procfile
├── requirements.txt
├── alembic.ini
├── alembic/
│   └── versions/
├── app/
│   ├── __init__.py
│   ├── main.py                      # FastAPI app, lifespan (Redis + APScheduler), router mounts
│   ├── config.py                    # Pydantic Settings (.env loader, encryption & JWT config)
│   ├── database.py                  # Async SQLAlchemy engine, session maker, Base
│   ├── models.py                    # ORM models (Users, TradingAccounts, BotConfigs, Trades, Rollups, etc.)
│   ├── schemas.py                   # Pydantic v2 request/response DTOs
│   ├── security.py                  # Argon2 hashing, JWT + PIN session validation, Fernet encryption
│   ├── dependencies.py              # FastAPI Depends (current_user, pin_unlocked, db_session)
│   ├── engine/
│   │   ├── __init__.py
│   │   ├── strategy.py              # Stage 1: Warm-up, EMA_9/21, RSI-14, Range R, Funding f, Decision Matrix
│   │   ├── risk_guards.py           # Stage 2: Single position, Cooldown, L_consecutive, Margin sizing
│   │   └── executor.py              # Stage 2/3/4: PnL tracking, Exit modes, Niyam/Dry-Run execution & state update
│   ├── services/
│   │   ├── __init__.py
│   │   ├── niyam_client.py          # Async httpx client + exact HMAC-SHA256 signing utility
│   │   ├── redis_cache.py           # Shared ticker/klines cache, price ring buffer, distributed account locks
│   │   ├── scheduler.py             # APScheduler periodic cycle orchestrator across 12-20 accounts
│   │   ├── analytics.py             # KPIs, Daily PnL bars, Fee drag bars, Account comparison, Equity curve, CSV
│   │   ├── presets.py               # 6 built-in Groww-style strategy preset templates
│   │   └── assistant.py             # Plain-text status & HOLD diagnostic query resolver
│   ├── routers/
│   │   ├── auth.py                  # /api/auth/login, /verify-pin, /lock, /logout
│   │   ├── accounts.py              # /api/accounts CRUD + connection test (12-20 accounts)
│   │   ├── bot.py                   # /api/bot/config, /start, /stop, /manual-order, /presets
│   │   ├── positions.py             # /api/positions/open, /close
│   │   ├── history.py               # /api/history/trades, /orders
│   │   ├── analytics.py             # /api/analytics/overview, /export-csv
│   │   ├── market.py                # /api/market/klines, /ticker
│   │   ├── assistant.py             # /api/assistant/query
│   │   └── ws.py                    # /ws WebSocket live stream (prices, Stage 1 scores, Stage 3 PnL)
│   ├── templates/
│   │   ├── base.html                # Groww light-theme shell, top navbar, account switcher, chatbot drawer
│   │   ├── login.html               # Split-screen login + 4-digit PIN pad
│   │   ├── dashboard.html           # 2-col Dashboard (Charts, Scores, 7D PnL Bar, Sticky Bot Control)
│   │   ├── analytics.html           # Full Analytics Dashboard (4 Bar Graphs, Equity Curve, Donut, Table)
│   │   ├── accounts.html            # 12-20 Account Manager & API Key/Secret encrypted onboarding
│   │   ├── strategy.html            # Multi-account bot matrix & live cycle signal log
│   │   ├── positions.html           # Live Stage 3 open positions & fee-hurdle tracker
│   │   └── history.html             # Closed trades & fill audit log
│   └── static/
│       ├── css/groww.css            # Custom Groww design tokens (#FFFFFF, #00D09C, #EB5B3C, tabular-nums)
│       └── js/
│           ├── app.js               # Account switcher, PIN idle timer, WebSocket client, Chatbot drawer
│           ├── charts_dashboard.js  # TradingView Lightweight Charts (Candles + EMA) & 7D PnL bar preview
│           └── charts_analytics.js  # Chart.js Bar Graphs, Grouped Fee Bars, Account Bars, Equity & Donut
└── tests/
    ├── test_strategy.py             # Unit tests for all Stage 1 formulas & edge cases
    ├── test_executor.py             # Unit tests for Stage 2-4 guards, fee thresholds, L_consecutive resets
    ├── test_signing.py              # HMAC-SHA256 GET/POST payload signing verification
    └── test_analytics.py            # Rollup & Bar Graph aggregation accuracy tests
```

---

## 2. Phased Build & Verification Plan

### Phase 1: Foundation, Security & Database Layer
- **Tasks:**
  1. Initialize FastAPI project structure, `requirements.txt`, and `.env.example`.
  2. Implement `config.py`, `database.py`, and `models.py` matching `DatabaseSchema.md`.
  3. Implement `security.py`: Argon2 password & 4-digit PIN hashing, JWT session + PIN unlock middleware, Fernet API key/secret encryption, and Redis PIN brute-force rate limiter.
  4. Build `/api/auth/*` endpoints and seed script for initial internal operator account.
- **Verification:**
  - Confirm encrypted API secrets are unreadable raw in DB and decrypt accurately in memory.
  - Verify login → 4-digit PIN → auto-lock cycle and 5-attempt PIN rate limit.

### Phase 2: Niyam Exchange Client & Redis Market Cache
- **Tasks:**
  1. Implement `niyam_client.py` with exact `sign_request` (`GET` raw query string, `POST` compact JSON `separators=(',', ':')`).
  2. Implement all public (`ticker24Hr`, `klines`) and signed (`positions/OPEN`, `update/preference`, `order/place-order`, `trade-history`) methods.
  3. Implement `redis_cache.py` for 3s ticker cache, 15s klines cache, 21+ sample price ring buffer (`mkt:prices:{symbol}`), and distributed per-account lock (`acct:lock:{id}`).
  4. Build `/api/accounts` CRUD with `Test Connection` button calling `GET /v1/positions/OPEN`.
- **Verification:**
  - Unit test HMAC signatures against known test vectors (`test_signing.py`).
  - Verify 20 concurrent simulated accounts trigger only **1** HTTP request to `ticker24Hr` per symbol per cycle.

### Phase 3: 4-Stage Algorithmic Engine & Scheduler
- **Tasks:**
  1. Implement `app/engine/strategy.py`: exact Warm-up guard (`t >= 21`), EMA-9/21 & `±0.15%` dead-zone, RSI-14 & exhaustion blocks (`>68`, `<32`), 24h Range `R` & S/R blocks (`>0.85`, `<0.15`), Funding Rate `f` bias, and `S_long`/`S_short` decision matrix.
  2. Implement `app/engine/risk_guards.py`: `N_open == 0`, `t_now - t_last_close >= T_cooldown`, `L_consecutive < L_max`, and `Margin_required` validation with step/min size rounding.
  3. Implement `app/engine/executor.py`: Stage 3 (`PnL_unrealized`, `ROE_pct`, `F_paid`, `F_threshold = 2 * F_paid`, `PnL_net_est`), Stage 4 (`Take-Profit Only` vs `Symmetric Bracket`, `dry_run` simulation vs `MARKET reduceOnly=true` live close), post-close `t_last_close` & `L_consecutive` updates, and `daily_pnl_rollups` upsert.
  4. Implement `services/scheduler.py` (`APScheduler` single-leader loop) + `services/presets.py` (6 templates).
- **Verification:**
  - Comprehensive pytest suite (`test_strategy.py`, `test_executor.py`) covering dead-zone, RSI exhaustion, S/R boundaries, warm-up `<21`, fee-hurdle threshold crossing, and `L_consecutive` reset vs increment.

### Phase 4: Analytics Engine & Groww-Inspired Frontend UI
- **Tasks:**
  1. Implement `services/analytics.py` + `/api/analytics/overview` & `/export-csv`.
  2. Build Groww CSS design system (`#FFFFFF`, `#F8F9FA`, `#E9ECEF`, `#00D09C`, `#EB5B3C`, `#44475B`, `#7C7E8C`, `tabular-nums`, zero gradients/glow).
  3. Build `login.html` (split-screen + 4-digit auto-focus PIN pad) and `base.html` (Navbar, 12–20 Account Switcher, Dry-Run/Live badge, Chatbot Drawer).
  4. Build `dashboard.html` (Live Candlestick + EMA 9/21 chart, Balance Summary, Allocation Donut, Strategy Score meters, 7D Net PnL Bar Preview, Sticky Bot Config + Manual Override).
  5. Build `analytics.html` featuring all **4 Bar Graphs** (Daily/Weekly Net PnL, Gross vs. Fees Grouped Bar, Multi-Account Comparison Bar, Decision/Hold-Reason Bar), **Cumulative Equity Curve**, **Exit Mode Donut**, **KPI Strip**, and **Symbol Table + CSV Export**.
  6. Build `accounts.html`, `strategy.html`, `positions.html`, and `history.html`.
- **Verification:**
  - Visual & responsive check ensuring zero AI clichés, crisp `tabular-nums` alignment, accurate hover tooltips on all bar graphs, and real-time WebSocket updates across account switches.

### Phase 5: Plain-Text Assistant Drawer & End-to-End Dry-Run Testing
- **Tasks:**
  1. Implement `services/assistant.py` querying live `strategy_signals`, `trades`, and `analytics` without external LLM hallucinations.
  2. Run a 24-hour multi-account Dry-Run soak test with 12–20 configured accounts in Redis + SQLite/PostgreSQL.
- **Verification:**
  - Confirm zero rate-limit errors, accurate `daily_pnl_rollups` matching `trades` sum, and instant PIN lock/unlock behavior.

### Phase 6: Linux VPS (KVM 2) Deployment & Hardening
- **Tasks:**
  1. Provision Ubuntu 24.04 VPS, install Docker/Compose or Python 3.11 + Redis + PostgreSQL + Nginx.
  2. Configure VPS static outbound IP in Niyam Exchange whitelist for all 12–20 accounts.
  3. Enable Let's Encrypt HTTPS, `systemd` auto-restart (`--workers 1` or dedicated scheduler worker), UFW firewall (`22, 80, 443` only), and daily automated PostgreSQL backups.
