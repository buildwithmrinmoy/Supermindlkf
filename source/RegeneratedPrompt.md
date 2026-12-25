# ROLE
You are a Principal Full-Stack Financial Systems Engineer and Lead Product Designer with 12+ years of experience building low-latency algorithmic trading engines in Python and high-trust retail fintech interfaces modeled after Groww (https://groww.in). You write clean, production-grade, well-structured code with zero filler, zero placeholder logic, and zero AI-style visual clichés.

# OBJECTIVE
Build a complete, production-ready, internal automated crypto trading web portal integrated with the **Niyam Exchange API** (`https://api.niyam.exchange`). The application is a **User Panel only** (no admin panel). It must support managing **12 to 20 separate trading accounts**, allow switching between them seamlessly, cache market data via **Redis**, execute the strict **4-stage Niyam Algo Trading Bot pipeline** automatically on a scheduler, and provide a comprehensive **Analytics Dashboard with interactive Bar Graphs, Equity Curves, and Account Comparison charts**.

---

# DESIGN SYSTEM & UI SPECIFICATION (95% GROWW-INSPIRED)
Follow a strict, restrained fintech aesthetic—**NO** neon cyber themes, **NO** purple/blue AI gradients, **NO** glassmorphism, **NO** glowing borders, **NO** generic "AI-powered" buzzwords or decorative marketing copy.

- **Backgrounds:** Primary canvas `#FFFFFF`, secondary subtle surface `#F8F9FA`, card borders `1px solid #E9ECEF`.
- **Brand & Semantic Colors:**
  - Groww Signature Green (Primary CTA / Bullish / Profit): `#00D09C` (hover: `#00B386`, soft tint bg: `#E5FBF5`)
  - Loss / Bearish / Stop-Loss Red: `#EB5B3C` (soft tint bg: `#FDEEEA`)
  - Neutral / Hold Slate: `#7C7E8C` (soft tint bg: `#F4F5F7`)
  - Primary Text: `#44475B` (headings/numbers), Secondary Text: `#7C7E8C` (labels/subtext)
  - Neutral Divider: `#ECEDEF`
- **Typography:** `Inter` or `Roboto` with strict `font-variant-numeric: tabular-nums` for all prices, PnL, ROE%, fees, and scores. Clean hierarchy, generous whitespace, flat elevation (no heavy drop shadows).
- **Layout & Navigation:**
  - **Top Navbar:** Brand mark (left), minimal tabs (`Dashboard`, `Analytics`, `Accounts`, `Strategy Bot`, `Positions`, `Trade History`), live account switcher dropdown (showing active account label + masked API key + quick balance), and Dry-Run / Live status pill (right).
  - **Authentication (Groww-Style Flow):**
    1. Minimal split-screen login page (clean white form card, subtle solid `#F4F5F7` side panel with plain copy—no illustrations or hype text).
    2. Email/Mobile + Password login, followed by a **4-digit Trading PIN pad** screen (auto-focus boxes, instant unlock, configurable session timeout auto-lock) to mirror Groww's authentication flow.
  - **Dashboard View:** Clean 2-column layout:
    - **Left Main Area:** Live Candlestick/Line Chart (with EMA 9 & EMA 21 overlay toggles), Active Account Balance & Margin Summary strip, Portfolio Allocation Donut/Pie Chart, Strategy Score Breakdown card (EMA Spread, RSI-14, 24h Range `R`, Funding Rate `f` meters), and a compact **7-Day Net PnL Bar Graph** widget linking to full Analytics.
    - **Right Sticky Panel:** Quick Manual Override / Bot Configuration Card with 6 preset strategy templates (`Conservative Scalp`, `Balanced Momentum`, `Aggressive Trend`, `Symmetric Bracket`, `Zero-Risk Dry Run`, `Funding Arbitrage`), Leverage slider, Cooldown input (`T_cooldown`), Consecutive Loss Limit (`L_max`), Exit Mode toggle (`Take-Profit Only` vs `Symmetric Bracket`), Dry-Run toggle, and a primary `#00D09C` `Start Bot` / `Save Config` button.
  - **Analytics Dashboard View (Full Reporting & Visualizations):**
    - **Filter Bar:** Timeframe selector (`24H`, `7D`, `30D`, `90D`, `ALL`), Scope selector (`Active Account` vs `All 12–20 Accounts Combined`), Symbol filter (`All Symbols` / `BTCUSDT` / `ETHUSDT` / etc.), and `Dry-Run` vs `Live` data toggle.
    - **KPI Summary Strip (6 cards, `tabular-nums`):** Net Realized PnL, Gross PnL & Fee Drag (`F_paid`), Win Rate % (`W / Total`), Profit Factor (`Gross Profit / Gross Loss`), Average ROE%, and Max Drawdown / `L_consecutive` status.
    - **Bar Graphs & Visual Charts (Groww flat style, crisp tooltips, zero clutter):**
      1. **Daily / Weekly Net PnL Bar Graph:** Vertical bars with zero-line baseline; profitable days in `#00D09C`, losing days in `#EB5B3C`, hover tooltip displaying Date, Trade Count, Gross PnL, Fees Paid, and Net PnL.
      2. **Gross PnL vs. Fee Hurdle (`F_threshold`) Grouped Bar Graph:** Side-by-side bars per period or recent trades comparing Gross Profit against Round-Trip Fees (`2 * F_paid`), highlighting fee impact on net profitability.
      3. **Multi-Account Performance Bar Graph:** Horizontal/vertical comparison bar chart across all 12–20 connected accounts ranked by Net PnL or ROE%, with clickable bars to switch active account context.
      4. **Stage 1 Decision & Hold-Reason Bar Graph:** Categorical bar chart breaking down bot cycle outcomes (`LONG`, `SHORT`, `HOLD: Dead-Zone EMA`, `HOLD: RSI Exhaustion`, `HOLD: 24h Range S/R`, `HOLD: Cooldown/Circuit Breaker`, `HOLD: Warm-Up`).
      5. **Cumulative Equity Curve (Area/Line Chart):** Running account balance / cumulative net PnL over time (`#00D09C` stroke with subtle `#E5FBF5` fill).
      6. **Trade Outcome & Exit Mode Donut Chart:** Breakdown of trades closed via `Take-Profit`, `Stop-Loss`, and `Manual Close`.
    - **Symbol & Strategy Breakdown Table:** Sortable tabular breakdown by symbol (`Trades`, `Win %`, `Avg Hold Time`, `Gross PnL`, `Total Fees`, `Net PnL`, `Avg ROE%`) with CSV export button.
  - **Optional Chatbot Drawer:** Slide-over minimal plain-text assistant panel to query live bot status, why the last cycle returned HOLD, open PnL breakdown, or today's analytics summary.

---

# BACKEND ARCHITECTURE & TECH STACK
- **Backend:** Python (`FastAPI` for async speed + clean REST & WebSocket/SSE endpoints) + `APScheduler` (with distributed/per-account async execution locks) for periodic bot cycles.
- **Caching:** `Redis` (cache public `/v1/market/ticker24Hr/{symbol}`, `/v1/market/klines`, and funding rate snapshots across all 12–20 accounts to prevent API rate limits and eliminate redundant HTTP requests; also store transient warm-up price ring buffers).
- **Database:** SQLite (dev) / PostgreSQL (production) via `SQLAlchemy` storing encrypted API keys/secrets (AES-256-GCM / Fernet), user password & 4-digit PIN hashes (`Argon2` / `bcrypt`), per-account strategy configs, order/trade logs, analytics daily rollups, `t_last_close`, and `L_consecutive`.
- **Deployment Ready:** Structured cleanly with `requirements.txt`, `.env.example`, `alembic` migrations (or auto-init), and `Dockerfile` / `Procfile` / `systemd` service files compatible with a Linux VPS (e.g., KVM 2).
- **Authentication & Request Signing (Niyam Exchange):**
  - Header: `api-key: <account_api_key>` (must originate from whitelisted VPS IP).
  - Signature: `HMAC-SHA256(api_secret, payload)`
    - For `GET` requests: `payload` = raw query string.
    - For `POST` requests: `payload` = compact JSON body (no extra whitespace: `json.dumps(body, separators=(',', ':'))`).

---

# CORE ALGORITHMIC ENGINE (EXACT 4-STAGE PIPELINE)
Implement every formula strictly as defined below inside `app/engine/strategy.py` and `app/engine/executor.py`:

## Stage 1: Long vs. Short Direction Selection
- **APIs:**
  - `GET /v1/market/ticker24Hr/{symbol}` (public, unsigned — mark price, 24h high, 24h low)
  - `POST /v1/market/klines` (public, unsigned — optional historical warm-up)
- **Warm-Up Guard:** Require at least 21 valid positive price samples (`t >= 21`, `P_i > 0`). If `t < 21`, immediately return `HOLD` with `S_long = 0`, `S_short = 0`.
- **Factor A — EMA Trend & Dead-Zone Filter (Weight: 2 points):**
  - Compute `EMA_9` (`n=9`) and `EMA_21` (`n=21`).
  - `EMA_n(n) = (1/n) * sum(P_1..P_n)`; for `i > n`, `EMA_n(i) = (P_i - EMA_n(i-1)) * (2 / (n + 1)) + EMA_n(i-1)`.
  - `spread_pct = ((EMA_9 - EMA_21) / EMA_21) * 100`.
  - If `spread_pct > +0.15%` and `P_t > EMA_21`: `+2 LONG`.
  - If `spread_pct < -0.15%` and `P_t < EMA_21`: `+2 SHORT`.
  - If `-0.15% <= spread_pct <= +0.15%`: `0` (Dead-Zone — sideways chop).
- **Factor B — RSI-14 Momentum (Weight: 1 point + Exhaustion Block):**
  - Over the most recent 14 price changes `delta_i = P_i - P_{i-1}`:
    - `AvgGain_14 = (1/14) * sum(max(delta_i, 0))`
    - `AvgLoss_14 = (1/14) * sum(max(-delta_i, 0))`
    - If `AvgLoss_14 == 0` and `AvgGain_14 > 0`: `RSI_14 = 100`. If both `0`: `RSI_14 = 50`.
    - Else: `RS = AvgGain_14 / AvgLoss_14`, `RSI_14 = 100 - (100 / (1 + RS))`.
  - If `45.0 <= RSI_14 <= 68.0`: `+1 LONG`.
  - If `32.0 <= RSI_14 <= 55.0`: `+1 SHORT`.
  - If `RSI_14 > 68.0`: **Block LONG** (overbought exhaustion).
  - If `RSI_14 < 32.0`: **Block SHORT** (oversold exhaustion).
- **Factor C1 — 24-Hour Range Guard (Weight: 1 point + S/R Block):**
  - `R = (P_t - L_24) / (H_24 - L_24)` in `[0, 1]` (default `0.50` if `H_24 <= L_24` or unavailable).
  - If `0.15 <= R <= 0.85`: `+1` to active trend side.
  - If `R > 0.85`: **Block LONG** (too close to 24h resistance).
  - If `R < 0.15`: **Block SHORT** (too close to 24h support).
- **Factor C2 — Perpetual Funding Rate Bias (Weight: 1 point):**
  - Default `f = 0`.
  - If `f < -0.0002` (`< -0.02%`): `+1 LONG`.
  - If `f > +0.0002` (`> +0.02%`): `+1 SHORT`.
  - If `-0.0002 <= f <= +0.0002`: `+1` to active trend side.
- **Final Decision Matrix (Max Score = 5 per side):**
  - `LONG` (BUY): `S_long >= 4` AND `S_short <= 1` AND `LONG` is not blocked.
  - `SHORT` (SELL): `S_short >= 4` AND `S_long <= 1` AND `SHORT` is not blocked.
  - `HOLD`: All other cases.

## Stage 2: Place Order & Pre-Entry Risk Guards
- **APIs (Signed):**
  - `GET /v1/positions/OPEN?timestamp={epoch_ms}`
  - `POST /v1/exchange/update/preference` (set leverage)
  - `POST /v1/order/place-order`
- **All 3 Risk Guards Must Pass:**
  1. Single Position Rule: `N_open(symbol) == 0`.
  2. Post-Close Cooldown: `t_now - t_last_close >= T_cooldown` (default `30s`).
  3. Consecutive Loss Circuit Breaker: `L_consecutive < L_max` (default `3`).
- **Margin Sizing:**
  - `Notional = P_entry * Q`
  - `Margin_required ≈ (Notional / Leverage) + (Notional * r_taker)`
  - Verify `Available Balance >= Margin_required` and round `Q` to contract min size and step precision.

## Stage 3: Track Profit / Loss
- **APIs:**
  - `GET /v1/positions/OPEN?timestamp={epoch_ms}` (Signed)
  - `GET /v1/market/ticker24Hr/{symbol}` (Public, cached in Redis)
  - `GET /v1/user-data/trade-history?sortOrder=desc&pageSize=100&symbol={symbol}&timestamp={epoch_ms}` (Signed)
- **Metrics:**
  - Direction multiplier: `d = +1` (LONG) or `-1` (SHORT)
  - `PnL_unrealized = d * (P_mark - P_entry) * Q`
  - `ROE_pct = (PnL_unrealized / M) * 100`
  - `F_paid = sum(|f_k|)` across fills for the position ID
  - `F_threshold = 2 * F_paid` (round-trip fee hurdle)
  - `PnL_net_est = PnL_unrealized - F_threshold`

## Stage 4: Close Order & State Updates
- **APIs (Signed):**
  - `POST /v1/order/place-order`
  - `GET /v1/positions/OPEN?timestamp={epoch_ms}`
  - `GET /v1/user-data/trade-history?...`
- **Exit Modes:**
  - **Take-Profit Only (default):** Close if `PnL_unrealized > F_threshold`.
  - **Symmetric Bracket (TP + SL):** Close if `abs(PnL_unrealized) > F_threshold` (`TAKE PROFIT` if `> +F_threshold`; `STOP LOSS` if `< -F_threshold`).
- **Execution:**
  - If `dry_run == True`: Log trigger without submitting live order.
  - If `dry_run == False`: Submit `MARKET`, `reduceOnly=true` order for exact base quantity `Q` on the opposite side (`SELL` to close `LONG`; `BUY` to close `SHORT`).
- **Post-Close State Updates:**
  - `PnL_realized = d * (P_exit - P_entry) * Q`
  - `PnL_net = PnL_realized - (F_entry + F_exit)`
  - Reset `t_last_close = t_now` immediately on close confirmation.
  - If `PnL_unrealized > F_threshold` (profitable): reset `L_consecutive = 0`. Otherwise: `L_consecutive += 1`.

---

# FEW-SHOT EXAMPLES (FOLLOW THIS EXACT STANDARD)

### Example 1: HMAC Signing Utility (Expected Code Style)
```python
import hashlib
import hmac
import json
from typing import Any, Dict, Optional

def sign_request(secret: str, method: str, query_string: str = "", body: Optional[Dict[str, Any]] = None) -> str:
    if method.upper() == "GET":
        payload = query_string
    else:
        payload = json.dumps(body or {}, separators=(",", ":"))
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
```

### Example 2: Stage 1 Decision Output Structure (Expected API JSON)
```json
{
  "symbol": "BTCUSDT",
  "decision": "HOLD",
  "reason": "DEAD_ZONE_EMA_SPREAD",
  "scores": { "long": 2, "short": 1 },
  "blocked": { "long": false, "short": false },
  "indicators": {
    "price": 94210.50,
    "ema_9": 94225.10,
    "ema_21": 94198.40,
    "spread_pct": 0.028,
    "rsi_14": 54.2,
    "range_r": 0.61,
    "funding_rate": 0.0001
  },
  "timestamp_ms": 1766564000000
}
```

### Example 3: Analytics Bar Graph API Response Structure
```json
{
  "scope": "ACTIVE_ACCOUNT",
  "period": "7D",
  "kpis": {
    "net_pnl": 412.85,
    "gross_pnl": 468.20,
    "total_fees": 55.35,
    "win_rate_pct": 68.4,
    "profit_factor": 2.31,
    "avg_roe_pct": 4.18,
    "max_drawdown_pct": -2.45
  },
  "daily_pnl_bars": [
    { "date": "2026-12-18", "gross_pnl": 95.40, "fees": 9.10, "net_pnl": 86.30, "trades": 4 },
    { "date": "2026-12-19", "gross_pnl": -32.10, "fees": 6.40, "net_pnl": -38.50, "trades": 3 }
  ],
  "decision_distribution": [
    { "label": "LONG", "count": 42 },
    { "label": "SHORT", "count": 31 },
    { "label": "HOLD_DEAD_ZONE", "count": 218 },
    { "label": "HOLD_RSI_EXHAUSTION", "count": 29 },
    { "label": "HOLD_RANGE_SR", "count": 19 }
  ]
}
```

### Example 4: UI Copy Tone (Human Fintech vs. Forbidden AI Tone)
* Bad (Do NOT use): "Unleash the power of next-gen AI trading intelligence to supercharge your crypto portfolio effortlessly!"
* Good (Use this style): "BTC/USDT · Dry-Run Active · 30s Cooldown" | "Enter 4-digit Trading PIN to unlock Account #04."

---

# DELIVERABLES
Output the implementation in this exact order:
1. Complete project folder tree.
2. Backend core files (`main.py`, `niyam_client.py`, `redis_cache.py`, `strategy.py`, `executor.py`, `analytics.py`, `models.py`, `scheduler.py`).
3. Frontend templates/components delivering the 95% Groww-style UI, split-screen + 4-digit PIN login, multi-account switcher, live candlestick/line charts, allocation donut chart, Analytics Dashboard (daily/weekly Net PnL bar graph, Gross vs. Fees grouped bar graph, Multi-Account comparison bar graph, Decision distribution bar graph, Equity curve, KPI cards, CSV export), 6 preset strategy templates, and optional plain-text status chatbot drawer.
4. `.env.example`, `requirements.txt`, and exact step-by-step VPS deployment commands.
