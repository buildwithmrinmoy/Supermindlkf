# Product Requirements Document (PRD)
## Niyam Exchange Automated Crypto Trading Web Portal

**Version:** 1.0  
**Date:** 2026-12-24  
**Scope:** Internal User Panel Only (Multi-Account Automated Trading & Analytics)  
**Design Benchmark:** Groww (95% visual & UX parity — clean white `#FFFFFF` canvas, `#00D09C` / `#EB5B3C` semantic accents, `tabular-nums` typography, zero AI visual clichés)

---

## 1. Executive Summary
The **Niyam Exchange Automated Crypto Trading Web Portal** is a single-tenant, internal user-facing web application built to manage **12 to 20 separate Niyam Exchange trading accounts** from one unified interface. The system eliminates manual API-key juggling and rate-limit exhaustion by sharing public market data via **Redis** while executing an exact, deterministic **4-stage algorithmic trading pipeline** on a background scheduler for each enabled account.

Users authenticate with a two-step Groww-style flow (Email/Mobile + Password followed by a 4-digit Trading PIN), switch effortlessly between accounts, configure strategy presets or risk thresholds per account, inspect real-time positions and Stage 1 indicator scores, and review performance through a comprehensive **Analytics Dashboard** featuring interactive bar graphs, equity curves, fee-drag analysis, and per-account comparisons.

---

## 2. Goals & Non-Goals

### 2.1 Primary Goals
1. **Multi-Account Management (12–20 Accounts):** Store encrypted Niyam API keys/secrets per account, display live balances/open positions, and allow instant context switching from the top navbar.
2. **Deterministic 4-Stage Algo Pipeline:** Faithfully execute Stage 1 (Direction Selection), Stage 2 (Pre-Entry Risk Guards & Order Placement), Stage 3 (Unrealized PnL & Fee-Hurdle Tracking), and Stage 4 (Exit Execution & Post-Close State Updates).
3. **Rate-Limit Protection via Redis:** Cache public `ticker24Hr`, `klines`, and funding rate feeds once per cycle and broadcast across all 12–20 accounts.
4. **High-Trust Groww-Inspired UI:** Present dense financial metrics with calm clarity—flat cards, `1px solid #E9ECEF` borders, crisp `Inter`/`Roboto` `tabular-nums` alignment, and zero neon/gradient clutter.
5. **Comprehensive Analytics & Bar Graphs:** Provide multi-period and multi-account analytics covering Net PnL, Gross PnL vs. Fees (`F_threshold`), Win Rate, Profit Factor, Equity Curve, Decision/Hold Reason distribution, and per-account ranking bar charts.

### 2.2 Explicit Non-Goals
- **No Admin Panel:** There are no multi-user role hierarchies, billing tiers, KYC portals, or user-management admin dashboards.
- **No Arbitrary Custom Script Editor:** Strategy rules follow the strict Niyam 4-stage mathematical specification parameterized via approved presets and numeric bounds (Leverage, `T_cooldown`, `L_max`, Exit Mode, Dry-Run).
- **No Social/Copy-Trading Marketplace:** Internal proprietary portal only.

---

## 3. Target User & Personas
- **Primary User (Desk Trader / Account Operator):** Operates 12–20 isolated Niyam Exchange sub-accounts/accounts across different risk profiles (e.g., conservative BTC dry-run, aggressive ETH symmetric bracket, balanced momentum). Needs fast visibility into why a bot took a trade or returned `HOLD`, instant emergency stop/manual close controls, and clear daily PnL bar graphs across all accounts.

---

## 4. Functional Requirements

### 4.1 Authentication & Session Security (Groww-Style)
| ID | Requirement | Details |
|----|-------------|---------|
| AUTH-01 | Split-Screen Login | Clean white login form card on left/right with a solid `#F4F5F7` informational side panel (plain text, zero decorative illustrations or hype copy). Accepts Email or Mobile + Password. |
| AUTH-02 | 4-Digit Trading PIN Screen | After password verification, require a 4-digit PIN pad with auto-advancing digit boxes, backspace navigation, and instant unlock on 4th digit. |
| AUTH-03 | Session Inactivity Lock | Automatically lock back to the 4-digit PIN screen after configurable idle timeout (default 15 minutes) without destroying background scheduler jobs. |
| AUTH-04 | Credential Protection | Account API keys and secrets are never exposed in full in the UI after saving (masked as `nk_••••8a4f`). Secrets are encrypted at rest. |

### 4.2 Top Navigation & Multi-Account Switcher
| ID | Requirement | Details |
|----|-------------|---------|
| NAV-01 | Top Navbar | Left: Brand mark. Center: `Dashboard`, `Analytics`, `Accounts`, `Strategy Bot`, `Positions`, `Trade History`. Right: Account Switcher dropdown + Active Mode Pill (`DRY-RUN` / `LIVE`). |
| NAV-02 | Account Switcher | Lists all 12–20 accounts with Label (e.g., `Account #04 · ETH Scalp`), masked API key, bot running badge (`Running`/`Paused`), and available USDT balance. Switching updates Dashboard, Positions, and Strategy views without page reload. |
| NAV-03 | Global Emergency Pause | Optional quick-action to pause all running bots or switch all accounts to `Dry-Run` with a confirmation modal. |

### 4.3 Dashboard View (2-Column Layout)
- **Left Main Column:**
  1. **Active Account Balance Summary:** Available Balance, Allocated Margin, Unrealized PnL (`#00D09C` / `#EB5B3C`), Today's Realized Net PnL, and Consecutive Losses (`L_consecutive / L_max`) + Cooldown countdown pill.
  2. **Live Price & Indicator Chart:** Candlestick / Line chart for the selected symbol (`BTCUSDT`, `ETHUSDT`, etc.) with toggleable `EMA 9` and `EMA 21` overlays and entry/exit markers.
  3. **Strategy Score Breakdown Card:** Visual meters for Stage 1 scoring:
     - Factor A: `EMA_9`, `EMA_21`, `spread_pct` (`±0.15%` dead-zone indicator, `+2` pts)
     - Factor B: `RSI_14` gauge (`32` / `45` / `55` / `68` thresholds, `+1` pt / Block badges)
     - Factor C1: 24h Range `R` slider (`0.15` – `0.85`, `+1` pt / S/R Block badge)
     - Factor C2: Funding Rate `f` (`±0.02%`, `+1` pt)
     - Composite Decision Badge: `LONG (S_long/5)`, `SHORT (S_short/5)`, or `HOLD` with exact reason code (e.g., `DEAD_ZONE_EMA_SPREAD`).
  4. **Portfolio Allocation Donut Chart:** Distribution of margin/capital across active symbols and idle USDT.
  5. **7-Day Net PnL Bar Graph Preview:** Compact daily bar chart (`#00D09C` profit, `#EB5B3C` loss) with link to full `Analytics` tab.
- **Right Sticky Panel (Bot Control & Quick Override):**
  1. **Preset Strategy Selector (6 Presets):**
     - `Conservative Scalp` (Leverage 2x, Cooldown 60s, Take-Profit Only, `L_max=2`, Dry-Run Off/Configurable)
     - `Balanced Momentum` (Leverage 5x, Cooldown 30s, Take-Profit Only, `L_max=3`)
     - `Aggressive Trend` (Leverage 10x, Cooldown 15s, Take-Profit Only, `L_max=4`)
     - `Symmetric Bracket` (Leverage 5x, Cooldown 30s, Symmetric Bracket TP+SL, `L_max=3`)
     - `Funding Arbitrage Bias` (Leverage 3x, Cooldown 45s, Take-Profit Only, `L_max=3`)
     - `Zero-Risk Dry Run` (Leverage 5x, Cooldown 30s, Symmetric Bracket, Dry-Run Forced ON)
  2. **Controls:** Symbol selector, Leverage slider (`1x`–`20x`), Base Order Quantity / % Balance, Cooldown `T_cooldown` (seconds), Max Consecutive Losses `L_max`, Exit Mode toggle (`Take-Profit Only` vs `Symmetric Bracket`), and `Dry-Run` switch.
  3. **Actions:** Primary `#00D09C` button (`Start Bot` / `Save Config`), `Stop Bot` button, and **Manual Override** section (Manual `BUY LONG`, Manual `SELL SHORT`, `Close Open Position` with confirmation).

### 4.4 Analytics Dashboard View (Bar Graphs & Performance Intelligence)
| ID | Visualization / Component | Specification |
|----|---------------------------|---------------|
| ANL-01 | Scope & Timeframe Filters | Filter by `Active Account` or `All Accounts (12–20 Combined)`, Timeframe (`24H`, `7D`, `30D`, `90D`, `ALL`), Mode (`Live`, `Dry-Run`, `Both`), and Symbol. |
| ANL-02 | KPI Summary Strip (6 Cards) | Net Realized PnL, Gross PnL & Total Fees Paid (`F_paid`), Win Rate %, Profit Factor, Average ROE %, Max Drawdown %. All formatted in `tabular-nums`. |
| ANL-03 | **Daily / Weekly Net PnL Bar Graph** | Primary vertical bar chart with 0.00 baseline; green (`#00D09C`) above zero, red (`#EB5B3C`) below zero. Tooltip shows Date, Trades, Gross PnL, Fees, Net PnL. |
| ANL-04 | **Gross PnL vs. Fee Threshold Grouped Bar Graph** | Grouped bars showing Gross PnL alongside Total Fees (`F_paid`) and `2 × F_paid` hurdle per day or trade batch so traders spot fee erosion immediately. |
| ANL-05 | **Multi-Account Performance Bar Graph** | Horizontal or vertical bar chart comparing all 12–20 accounts sorted by Net PnL or ROE%. Clicking a bar switches the portal's active account or opens account details. |
| ANL-06 | **Stage 1 Decision & Hold-Reason Bar Graph** | Categorical horizontal bar chart counting cycle outcomes (`LONG`, `SHORT`, `WARMUP_INSUFFICIENT`, `DEAD_ZONE_EMA_SPREAD`, `RSI_EXHAUSTION_BLOCK`, `RANGE_SR_BLOCK`, `COOLDOWN_ACTIVE`, `CIRCUIT_BREAKER_TRIPPED`). |
| ANL-07 | **Cumulative Equity Curve** | Smooth area/line chart tracking cumulative Net PnL over time (`#00D09C` stroke, `#E5FBF5` fill). |
| ANL-08 | **Exit Mode & Win/Loss Donut** | Donut chart showing share of `Take-Profit`, `Stop-Loss`, and `Manual Close` exits. |
| ANL-09 | **Symbol Breakdown Table & CSV Export** | Tabular breakdown by symbol with one-click CSV download of filtered trade history. |

### 4.5 Accounts, Strategy Bot, Positions, Trade History & Chatbot Drawer
- **Accounts Page:** Grid/table of all 12–20 accounts; Add/Edit/Delete account modal (Label, API Key, API Secret, IP whitelist reminder, Test Connection button verifying `GET /v1/positions/OPEN` signature).
- **Strategy Bot Page:** Matrix view of all 12–20 accounts showing bot status, active symbol, preset, `L_consecutive`, `t_last_close`, latest Stage 1 score (`S_long` / `S_short`), and live cycle log stream. Bulk Start/Stop actions.
- **Positions Page:** Real-time Stage 3 metrics (`P_entry`, `P_mark`, `Q`, `M`, `PnL_unrealized`, `ROE_pct`, `F_paid`, `F_threshold = 2 * F_paid`, `PnL_net_est`, progress bar toward `F_threshold`), plus one-click `Close Position` (`reduceOnly=true`).
- **Trade History Page:** Paginated history of closed trades and fills synced with Niyam `/v1/user-data/trade-history`, showing entry/exit prices, fees, `PnL_realized`, `PnL_net`, exit reason, and `Dry-Run` vs `Live` badge.
- **Optional Chatbot Drawer:** Slide-over plain-text assistant panel answering structured queries from live DB/Redis state (e.g., *"Why did BTCUSDT return HOLD on Account #04?"*, *"Show open PnL across all accounts"*, *"Which account has the highest ROE this week?"*).

---

## 5. Non-Functional Requirements
- **Accuracy:** 100% mathematical parity with the 4-stage Niyam Algo Trading Bot specification using `Decimal` or strict `float64` precision handling aligned to exchange tick/step sizes.
- **Concurrency & Rate Limits:** Single public market-data fetch per symbol per cycle cached in Redis; signed per-account requests executed asynchronously with per-account mutex locks to prevent double orders.
- **Latency:** UI updates within 1–2 seconds via WebSocket/SSE push after each scheduler cycle; dashboard load < 500ms from Redis/DB cache.
- **Security:** AES-256-GCM (or Fernet) encryption at rest for API secrets, Argon2id/bcrypt hashing for user password & 4-digit PIN, HttpOnly Secure cookies / short-lived JWTs, strict CORS, and zero sensitive secret logging.
