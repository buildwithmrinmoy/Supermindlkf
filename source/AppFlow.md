# Application Flow & System Journeys (`AppFlow`)
## Niyam Exchange Automated Crypto Trading Web Portal

**Version:** 1.0  
**Date:** 2026-12-24

---

## 1. Authentication & Groww-Style 4-Digit PIN Flow

```mermaid
flowchart TD
    A["User visits Portal URL"] --> B{"Valid Session Cookie?"}
    B -- No --> C["Split-Screen Login Page\n(White Card + #F4F5F7 Side Panel)"]
    C --> D["Submit Email/Mobile + Password"]
    D --> E{"Credentials Valid?"}
    E -- No --> C
    E -- Yes --> F["Issue Pre-PIN Session Token"]
    B -- Yes --> G{"PIN Unlocked & Within Timeout?"}
    F --> H["4-Digit Trading PIN Pad Screen\n(Auto-focus boxes, instant submit on 4th digit)"]
    G -- No (Idle Lock) --> H
    G -- Yes --> I["Redirect to Dashboard\n(Active Account Context Loaded)"]
    H --> J{"PIN Valid? (< 5 attempts)"}
    J -- No --> K["Show inline #EB5B3C error\nIncrement Redis fail counter"]
    K --> H
    J -- Yes --> L["Set PIN Unlock Timestamp\nLoad Dashboard + Connect WebSocket"]
```

### Key UX Details
- **Inactivity Auto-Lock:** Frontend tracks user interaction (pointer/keyboard) and backend enforces `pin_timeout_minutes` (default 15m). On timeout, the UI transitions cleanly to the 4-digit PIN overlay without stopping any background APScheduler bot cycles.
- **Zero-Friction PIN Pad:** Typing digits auto-advances focus from Box 1 → 2 → 3 → 4; pressing `Backspace` clears and moves backward; entering the 4th digit immediately fires `POST /api/auth/verify-pin`.

---

## 2. Multi-Account Switcher & Context Flow (12–20 Accounts)

```mermaid
sequenceDiagram
    actor User
    participant Navbar as Top Navbar Switcher
    participant API as FastAPI Backend
    participant Redis as Redis Cache
    participant DB as SQL DB

    User->>Navbar: Click Account Dropdown (Account #04)
    Navbar->>User: Render list of 12-20 accounts (Label, Masked Key, Bot Status, Balance)
    User->>Navbar: Select Account #09 (SOL Trend)
    Navbar->>API: GET /api/dashboard/summary?account_id=9
    API->>DB: Fetch Account #09 bot_config, runtime_state, open trades
    API->>Redis: Fetch cached ticker & klines for Account #09 symbol
    API-->>Navbar: Return Dashboard Payload + Score Breakdown + 7D PnL Bars
    Navbar->>API: Subscribe WebSocket channel acct:9
    Note over User,Navbar: Entire view updates in-place with tabular-nums, no full reload
```

---

## 3. Automated 4-Stage Bot Execution Pipeline (Scheduler Cycle)

Every `cycle_interval_seconds` (e.g., 5s), the scheduler runs one shared market fetch followed by concurrent per-account evaluations:

```mermaid
flowchart TD
    S0["Scheduler Tick (Every 5s)"] --> S1["Collect unique active symbols across enabled accounts"]
    S1 --> S2["Fetch Public Ticker & Klines once per symbol\nStore in Redis (mkt:ticker:{sym}, mkt:prices:{sym})"]
    S2 --> S3["Fan-out async tasks per enabled account\nAcquire Redis Lock acct:lock:{id}"]

    S3 --> P1{"Open Position Exists?\n(GET /v1/positions/OPEN or Dry-Run DB)"}

    %% Branch A: No Open Position -> Stage 1 + Stage 2
    P1 -- No --> ST1["STAGE 1: Direction Selection\n1. Warm-up Guard (t >= 21, P_i > 0)\n2. Factor A: EMA_9 vs EMA_21 (±0.15% dead-zone)\n3. Factor B: RSI-14 (45-68 LONG, 32-55 SHORT, Blocks)\n4. Factor C1: 24h Range R (0.15-0.85, S/R Blocks)\n5. Factor C2: Funding Rate f (±0.0002)"]
    ST1 --> ST1D{"S_long >= 4 & S_short <= 1 & Unblocked\nOR\nS_short >= 4 & S_long <= 1 & Unblocked?"}
    ST1D -- No (HOLD) --> LOGH["Persist StrategySignal (HOLD + reason)\nPush WebSocket update"]
    ST1D -- Yes (LONG/SHORT) --> ST2["STAGE 2: Pre-Entry Risk Guards\n1. N_open(symbol) == 0\n2. t_now - t_last_close >= T_cooldown\n3. L_consecutive < L_max\n4. Available Balance >= Margin_required"]
    ST2 --> ST2G{"All Guards Pass?"}
    ST2G -- No --> LOGG["Log HOLD + Guard Reason\nPush WebSocket update"]
    ST2G -- Yes --> ENT{"dry_run == True?"}
    ENT -- Yes --> SIM_E["Insert Simulated OPEN Trade & Order\nPush WebSocket update"]
    ENT -- No --> LIVE_E["POST /v1/exchange/update/preference (Leverage)\nPOST /v1/order/place-order (MARKET)\nPersist Trade & Order"]

    %% Branch B: Open Position Exists -> Stage 3 + Stage 4
    P1 -- Yes --> ST3["STAGE 3: Track PnL\n- PnL_unrealized = d * (P_mark - P_entry) * Q\n- ROE_pct = (PnL_unrealized / M) * 100\n- F_paid = sum(|f_k|), F_threshold = 2 * F_paid\n- PnL_net_est = PnL_unrealized - F_threshold"]
    ST3 --> ST4{"STAGE 4: Exit Trigger Met?\n- Take-Profit Only: PnL_unrealized > F_threshold\n- Symmetric Bracket: |PnL_unrealized| > F_threshold"}
    ST4 -- No --> PUSH_PNL["Push Live Stage 3 PnL & ROE% to UI via WS"]
    ST4 -- Yes --> EXIT{"dry_run == True?"}
    EXIT -- Yes --> SIM_X["Close Simulated Trade at P_mark"]
    EXIT -- No --> LIVE_X["POST /v1/order/place-order (MARKET, reduceOnly=true)\nVerify close & fetch trade-history for P_exit, F_exit"]
    SIM_X --> POST_C
    LIVE_X --> POST_C["Post-Close Atomic State Update:\n- Compute PnL_realized & PnL_net\n- t_last_close = t_now\n- L_consecutive = 0 if PnL_unrealized > F_threshold else +1\n- Upsert daily_pnl_rollups"]
```

---

## 4. Analytics Dashboard & Bar Graph Interaction Flow

1. **Navigation:** User clicks `Analytics` in the top navbar.
2. **Initial Load:** Frontend calls `GET /api/analytics/overview?account_id=active&period=7D&mode=both&symbol=all`.
3. **Rendering:**
   - **KPI Strip** renders 6 `tabular-nums` cards (`Net PnL`, `Gross PnL / Fees`, `Win Rate %`, `Profit Factor`, `Avg ROE%`, `Max Drawdown`).
   - **Daily Net PnL Bar Graph** renders `#00D09C` positive bars and `#EB5B3C` negative bars around a `0.00` dashed baseline.
   - **Gross PnL vs. Fees Grouped Bar Graph** renders side-by-side bars showing fee drag (`F_paid` vs Gross).
   - **Multi-Account Comparison Bar Graph** ranks all 12–20 accounts by Net PnL or ROE%. Clicking any account bar switches `scope` to that account or jumps to its Dashboard.
   - **Decision & Hold-Reason Bar Graph** summarizes `LONG`, `SHORT`, and specific `HOLD` reasons (`DEAD_ZONE_EMA_SPREAD`, `RSI_EXHAUSTION`, etc.).
   - **Cumulative Equity Curve** & **Exit Mode Donut** (`Take-Profit` vs `Stop-Loss` vs `Manual`) render alongside the Symbol Breakdown table.
4. **Filter / Export:** Changing timeframe (`24H` / `7D` / `30D` / `90D` / `ALL`), toggling `All 12–20 Accounts Combined`, or clicking `Export CSV` triggers an instant API refresh or streaming CSV download.

---

## 5. Manual Override & Emergency Controls Flow

- **Config Update:** User selects one of the 6 preset templates (or adjusts Leverage, `T_cooldown`, `L_max`, Exit Mode, `Dry-Run`) in the right sticky panel and clicks `Save Config` / `Start Bot` → `PUT /api/accounts/{id}/config`.
- **Manual Entry / Close:** User clicks `Manual Close` on an open position → confirmation modal displays current `PnL_unrealized`, `F_threshold`, and estimated `PnL_net_est` → confirms → backend executes `MARKET` `reduceOnly=true` close (or simulated close if `dry_run=True`), updates `t_last_close`, updates `L_consecutive`, and refreshes Analytics rollups.
- **Plain-Text Assistant Drawer:** User opens the side drawer and asks *"Why did Account #04 return HOLD?"* → `POST /api/assistant/query` inspects the latest `strategy_signals` and `account_runtime_states` rows and returns a concise, factual breakdown with indicator values (no fabricated metrics).
