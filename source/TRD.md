# Technical Requirements Document (TRD)
## Niyam Exchange Automated Crypto Trading Web Portal

**Version:** 1.0  
**Date:** 2026-12-24  
**Base Exchange API:** `https://api.niyam.exchange`

---

## 1. System Architecture Overview

```
+-----------------------------------------------------------------------+
|                       Browser Client (Groww UI)                       |
|  HTML/JS/Tailwind + Lightweight-Charts + Chart.js (Bar/Donut/Line)    |
|  Auth: Session Cookie/JWT + 4-Digit PIN Lock + WebSocket/SSE Stream   |
+-----------------------------------+-----------------------------------+
                                    | HTTPS / WSS (Nginx Reverse Proxy)
+-----------------------------------v-----------------------------------+
|                     FastAPI Application Server                        |
|  - REST Routers: /auth, /accounts, /bot, /positions, /history,        |
|                  /analytics, /market, /assistant                       |
|  - WebSocket Hub: Pushes live ticker, Stage 1 scores & Stage 3 PnL    |
|  - APScheduler (AsyncIOScheduler): Runs 4-Stage Pipeline every N sec  |
+-------------------+-------------------------------+-------------------+
                    |                               |
       +------------v------------+     +------------v------------+
       |          Redis          |     |  SQLite / PostgreSQL    |
       |  - Shared Market Cache  |     |  - Encrypted API Keys   |
       |  - Price Ring Buffers   |     |  - User Auth & PIN Hash |
       |  - Per-Account Locks    |     |  - Strategy Configs     |
       |  - Pub/Sub Events       |     |  - Orders, Trades, Logs |
       +------------+------------+     +-------------------------+
                    |
       +------------v------------+
       |  Niyam Exchange API     |
       |  https://api.niyam.exchange
       +-------------------------+
```

### 1.1 Technology Stack
- **Backend Framework:** Python 3.11+, `FastAPI` 0.115+, `Uvicorn` (with `uvloop` on Linux VPS).
- **HTTP Client:** `httpx.AsyncClient` with connection pooling (`max_connections=100`), timeouts (`connect=5s, read=10s`), and exponential backoff retry on transient `429`/`5xx` for idempotent `GET` calls only (never blindly retry `POST /v1/order/place-order` without checking open positions first).
- **Scheduler:** `APScheduler` (`AsyncIOScheduler`) firing market-data refresh & account evaluation cycles with Redis distributed/async locks (`lock:account:{id}`) to prevent overlapping executions.
- **Cache & State Store:** `Redis 7+` (`redis.asyncio`).
- **Database & ORM:** `SQLAlchemy 2.0` (async via `aiosqlite` for dev / `asyncpg` + PostgreSQL 15+ for production) + `Alembic` migrations.
- **Security & Crypto:**
  - `cryptography.fernet` (or AES-256-GCM via `ENCRYPTION_MASTER_KEY` env var) for Niyam API keys/secrets.
  - `passlib` / `argon2-cffi` for user password and 4-digit PIN hashing.
  - `PyJWT` for short-lived access tokens (`HttpOnly`, `SameSite=Lax`, `Secure` cookies) + PIN-unlocked trading session token.
- **Frontend:**
  - Server-rendered Jinja2 templates or SPA bundle using `Tailwind CSS` (custom Groww palette tokens), `Alpine.js` / `React` (or modular Vanilla ES6 + Jinja2 for zero-build VPS simplicity), `TradingView Lightweight Charts` (Candlestick + EMA 9/21 overlays), and `Chart.js 4` (Bar Graphs, Grouped Bars, Horizontal Account Bars, Equity Curve, Allocation Donut).

---

## 2. Niyam Exchange API Integration & Signing Specification

### 2.1 Request Signing (`app/services/niyam_client.py`)
Every authenticated endpoint requires:
- Header `api-key`: `<account_api_key>`
- Header `signature`: `HMAC-SHA256(api_secret, payload)` (hex lowercase digest)
- Note: Server outbound IP must be whitelisted on Niyam Exchange for each of the 12–20 accounts.

```python
import hashlib
import hmac
import json
from typing import Any, Dict, Optional

def sign_request(
    secret: str,
    method: str,
    query_string: str = "",
    body: Optional[Dict[str, Any]] = None,
) -> str:
    if method.upper() == "GET":
        payload = query_string
    else:
        payload = json.dumps(body or {}, separators=(",", ":"))
    return hmac.new(
        secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
```

### 2.2 Endpoint Inventory & Caching Policy

| Endpoint | Method | Auth | Cache Policy (Redis) | Usage |
|----------|--------|------|----------------------|-------|
| `/v1/market/ticker24Hr/{symbol}` | `GET` | Public | TTL `3s` (`mkt:ticker:{symbol}`) | Mark price `P_t`, `H_24`, `L_24`, funding rate `f` |
| `/v1/market/klines` | `POST` | Public | TTL `15s` (`mkt:klines:{symbol}:{tf}`) | Historical warm-up (`>= 21` prices) & live chart candles |
| `/v1/positions/OPEN?timestamp={epoch_ms}` | `GET` | Signed | Per-account TTL `2s` (invalidated on order) | Stage 2 `N_open(symbol) == 0`, Stage 3/4 `M`, `P_entry`, `Q` |
| `/v1/exchange/update/preference` | `POST` | Signed | None (called on leverage/config change or pre-entry) | Set account leverage for symbol |
| `/v1/order/place-order` | `POST` | Signed | None | Stage 2 entry order; Stage 4 `MARKET` `reduceOnly=true` close |
| `/v1/user-data/trade-history?sortOrder=desc&pageSize=100&symbol={symbol}&timestamp={epoch_ms}` | `GET` | Signed | Per-account short TTL `5s` (invalidated on close) | Stage 3 `F_paid = sum(|f_k|)` & Stage 4 `P_exit`, `F_exit` |

---

## 3. Core Algorithmic Engine (`app/engine/`)

### 3.1 Stage 1: Direction Selection (`strategy.py`)
Inputs: `prices: list[float]` (`P_1 .. P_t`), `high_24h: float`, `low_24h: float`, `funding_rate: float` (default `0.0`).

1. **Warm-Up Guard:**
   - Filter/validate positive samples: if `len(prices) < 21` or any `P_i <= 0`: return `HOLD`, `reason="WARMUP_INSUFFICIENT"`, `S_long=0`, `S_short=0`.
2. **Factor A — EMA Trend & Dead-Zone Filter (Weight = 2):**
   - `EMA_n(n) = (1/n) * sum(P_1..P_n)`
   - For `i > n`: `EMA_n(i) = (P_i - EMA_n(i-1)) * (2 / (n + 1)) + EMA_n(i-1)`
   - Compute `EMA_9` (`n=9`) and `EMA_21` (`n=21`) at index `t`.
   - `spread_pct = ((EMA_9 - EMA_21) / EMA_21) * 100.0`
   - If `spread_pct > 0.15` and `P_t > EMA_21`: `S_long += 2`, `active_trend = "LONG"`
   - Else if `spread_pct < -0.15` and `P_t < EMA_21`: `S_short += 2`, `active_trend = "SHORT"`
   - Else (`-0.15 <= spread_pct <= 0.15`): `+0` (`active_trend = None`, Dead-Zone).
3. **Factor B — RSI-14 Momentum (Weight = 1 + Exhaustion Block):**
   - Using most recent 14 price changes `delta_i = P_i - P_{i-1}`:
     - `AvgGain_14 = (1/14) * sum(max(delta_i, 0))`
     - `AvgLoss_14 = (1/14) * sum(max(-delta_i, 0))`
     - If `AvgLoss_14 == 0 and AvgGain_14 > 0`: `RSI_14 = 100.0`
     - Elif `AvgLoss_14 == 0 and AvgGain_14 == 0`: `RSI_14 = 50.0`
     - Else: `RS = AvgGain_14 / AvgLoss_14`; `RSI_14 = 100.0 - (100.0 / (1.0 + RS))`
   - Scoring & Blocks:
     - If `45.0 <= RSI_14 <= 68.0`: `S_long += 1`
     - If `32.0 <= RSI_14 <= 55.0`: `S_short += 1`
     - If `RSI_14 > 68.0`: `block_long = True`
     - If `RSI_14 < 32.0`: `block_short = True`
4. **Factor C1 — 24-Hour Range Guard (Weight = 1 + S/R Block):**
   - If `H_24 > L_24`: `R = clamp((P_t - L_24) / (H_24 - L_24), 0.0, 1.0)` else `R = 0.50`
   - If `0.15 <= R <= 0.85`: add `+1` to `active_trend` (if `active_trend == "LONG"` -> `S_long += 1`; if `"SHORT"` -> `S_short += 1`).
   - If `R > 0.85`: `block_long = True`
   - If `R < 0.15`: `block_short = True`
5. **Factor C2 — Perpetual Funding Rate Bias (Weight = 1):**
   - `f = funding_rate` (default `0.0`)
   - If `f < -0.0002`: `S_long += 1`
   - Elif `f > 0.0002`: `S_short += 1`
   - Else (`-0.0002 <= f <= 0.0002`): add `+1` to `active_trend` (if set).
6. **Final Decision Matrix (Max Score = 5):**
   - `LONG`: `S_long >= 4 and S_short <= 1 and not block_long`
   - `SHORT`: `S_short >= 4 and S_long <= 1 and not block_short`
   - `HOLD`: All other cases, with diagnostic reason code (`DEAD_ZONE_EMA_SPREAD`, `RSI_EXHAUSTION_BLOCK`, `RANGE_SR_BLOCK`, `INSUFFICIENT_SCORE`, `CONFLICTING_SIGNALS`).

### 3.2 Stage 2: Pre-Entry Risk Guards & Execution (`executor.py`)
1. **Risk Guards (All 3 must pass):**
   - `N_open(symbol) == 0` (Single Position Rule)
   - `(t_now - t_last_close) >= T_cooldown` (default `30s`)
   - `L_consecutive < L_max` (default `3`)
2. **Margin Sizing:**
   - Round base quantity `Q` to exchange `min_qty` and `step_size`.
   - `Notional = P_entry * Q`
   - `Margin_required = (Notional / Leverage) + (Notional * r_taker)`
   - Abort with logged guard reason if `Available_Balance < Margin_required` or `Q < min_qty`.
3. **Execution:**
   - If `dry_run == True`: Create simulated open position record in DB/Redis (`is_dry_run=True`), emit WebSocket event, do not hit Niyam order endpoint.
   - If `dry_run == False`: Call `POST /v1/exchange/update/preference` (if leverage differs from last set), then `POST /v1/order/place-order`.

### 3.3 Stage 3: Profit / Loss Tracking
For an open position (`d = +1` for `LONG`, `d = -1` for `SHORT`):
- `PnL_unrealized = d * (P_mark - P_entry) * Q`
- `ROE_pct = (PnL_unrealized / M) * 100` (where `M` is initial/allocated margin)
- `F_paid = sum(abs(f_k))` across fills matching `position_id`
- `F_threshold = 2 * F_paid`
- `PnL_net_est = PnL_unrealized - F_threshold`

### 3.4 Stage 4: Close Order & Post-Close State Updates
- **Exit Condition:**
  - `TAKE_PROFIT_ONLY` (default): close if `PnL_unrealized > F_threshold` (exit reason: `TAKE_PROFIT`).
  - `SYMMETRIC_BRACKET`: close if `abs(PnL_unrealized) > F_threshold` (`TAKE_PROFIT` if `PnL_unrealized > F_threshold`, `STOP_LOSS` if `PnL_unrealized < -F_threshold`).
- **Execution:**
  - `dry_run == True`: Mark simulated position closed at `P_mark`, estimate `F_exit = F_paid`.
  - `dry_run == False`: Submit `POST /v1/order/place-order` with `type="MARKET"`, `reduceOnly=true`, exact `Q`, opposite side (`SELL` for `LONG`, `BUY` for `SHORT`). Poll/fetch `/v1/positions/OPEN` and `/v1/user-data/trade-history` to confirm closure and exact `P_exit`, `F_exit`.
- **State Updates (Atomic DB Transaction):**
  - `PnL_realized = d * (P_exit - P_entry) * Q`
  - `PnL_net = PnL_realized - (F_entry + F_exit)`
  - `t_last_close = t_now`
  - If `PnL_unrealized > F_threshold`: `L_consecutive = 0` else `L_consecutive += 1`
  - Upsert `daily_analytics_rollups` for fast Bar Graph queries.

---

## 4. Analytics API & Aggregation Design (`app/services/analytics.py`)

### 4.1 Endpoints
- `GET /api/analytics/overview?account_id={id|all}&period={24H|7D|30D|90D|ALL}&mode={live|dry_run|both}&symbol={all|BTCUSDT}`
  - Returns:
    - `kpis`: `net_pnl`, `gross_pnl`, `total_fees`, `win_rate_pct`, `profit_factor`, `avg_roe_pct`, `max_drawdown_pct`, `total_trades`.
    - `daily_pnl_bars`: Ordered series of `{ date, gross_pnl, fees, net_pnl, trades, win_count, loss_count }`.
    - `account_comparison_bars`: Array across all 12–20 accounts `{ account_id, label, net_pnl, gross_pnl, fees, roe_pct, win_rate_pct, trades }`.
    - `decision_distribution`: Array of Stage 1 & guard outcome counts `{ label, count }` for categorical bar chart.
    - `equity_curve`: Cumulative Net PnL points `{ timestamp, cumulative_net_pnl }`.
    - `exit_mode_breakdown`: `{ take_profit, stop_loss, manual }`.
    - `symbol_breakdown`: Per-symbol table metrics.
- `GET /api/analytics/export-csv?...`: Streams RFC 4180 CSV of closed trades matching active filters.

---

## 5. Redis Keyspace & Concurrency Design

| Redis Key Pattern | Data Type | TTL | Purpose |
|-------------------|-----------|-----|---------|
| `mkt:ticker:{symbol}` | JSON String | 3s | Cached `/v1/market/ticker24Hr/{symbol}` |
| `mkt:klines:{symbol}:{interval}` | JSON String | 15s | Cached `/v1/market/klines` array |
| `mkt:prices:{symbol}` | List (capped 200) | 24h | Warm-up price ring buffer `P_1..P_t` |
| `acct:lock:{account_id}` | String (`NX PX 15000`) | 15s | Prevents concurrent cycle overlap per account |
| `acct:open_pos:{account_id}` | JSON String | 2s | Short-lived open position cache |
| `session:pin_fails:{user_id}` | Counter | 900s | Rate-limits wrong 4-digit PIN attempts (lockout after 5 fails) |

---

## 6. Deployment & Operations (Linux VPS / KVM 2)
- **Process Topology:**
  - `nginx`: TLS termination (Let's Encrypt), reverse proxy to `127.0.0.1:8000`, WebSocket upgrade headers (`/ws`).
  - `niyam-portal.service` (`systemd` or Docker Compose): FastAPI + Uvicorn (1 worker when running embedded `AsyncIOScheduler`, or separate `worker.py` process if scaling Gunicorn workers so the scheduler only runs once!). **Critical rule:** Never run `APScheduler` inside multi-worker Uvicorn without a dedicated scheduler process or Redis leader lock; architecture uses either `--workers 1` async Uvicorn or dedicated `scheduler_worker.py` container/service.
  - `redis-server`: Localhost-bound with `requirepass` and RDB persistence.
  - `postgresql`: Localhost-bound managed database with automated daily `pg_dump` backups.
