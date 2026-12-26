# SuperMind LKF — Niyam Exchange Algo Trading Portal & 4-Stage Bot Complete Guide (Hinglish)

**Live Portal:** `https://supermindlkf.in.shreesaisamiti.in`  
**Currency Mode:** Indian Rupee (INR — ₹) · Live Niyam Exchange API Data Only  
**Architecture:** FastAPI + MySQL (`aiomysql`) + In-Memory/Redis Cache + 4-Stage Deterministic Algo Engine

---

## Table of Contents

1. [Portal Overview aur Core Architecture](#1-portal-overview-aur-core-architecture)
2. [Website Walkthrough (Step-by-Step + Live Screenshots)](#2-website-walkthrough-step-by-step--live-screenshots)
   - [2.1 Sign In, Create Account & 4-Digit Trading PIN](#21-sign-in-create-account--4-digit-trading-pin)
   - [2.2 My Account, Server Outbound IP & API Whitelisting](#22-my-account-server-outbound-ip--api-whitelisting)
   - [2.3 Dashboard, Live INR MarketWatch & Order Ticket](#23-dashboard-live-inr-marketwatch--order-ticket)
   - [2.4 Bot Status Assistant (Status Desk)](#24-bot-status-assistant-status-desk)
   - [2.5 Strategy Bot Control & Stage 1 Signal Telemetry](#25-strategy-bot-control--stage-1-signal-telemetry)
   - [2.6 Open Positions (Stage 3 Live Tracker)](#26-open-positions-stage-3-live-tracker)
   - [2.7 Trade History & CSV Audit Export](#27-trade-history--csv-audit-export)
   - [2.8 Console Analytics & Performance Graphs](#28-console-analytics--performance-graphs)
3. [Algo Trading Bot Deep-Dive (4-Stage Pipeline + Real INR Examples)](#3-algo-trading-bot-deep-dive-4-stage-pipeline--real-inr-examples)
   - [3.1 Stage 1: Signal & Direction Selection (LONG / SHORT / HOLD)](#31-stage-1-signal--direction-selection-long--short--hold)
   - [3.2 Stage 1 Complete Numerical Examples (BTCINR)](#32-stage-1-complete-numerical-examples-btcinr)
   - [3.3 Stage 2: Pre-Entry Risk Guards & Margin Sizing](#33-stage-2-pre-entry-risk-guards--margin-sizing)
   - [3.4 Stage 3: Live PnL Tracking & Round-Trip Fee Hurdle (2 × F)](#34-stage-3-live-pnl-tracking--round-trip-fee-hurdle-2--f)
   - [3.5 Stage 4: Exit Rules & Loss Circuit Breaker Reset](#35-stage-4-exit-rules--loss-circuit-breaker-reset)
   - [3.6 Built-In Strategy Presets Comparison](#36-built-in-strategy-presets-comparison)
4. [Dry-Run vs Live Mode Safety Checklist & Troubleshooting](#4-dry-run-vs-live-mode-safety-checklist--troubleshooting)

---

## 1. Portal Overview aur Core Architecture

**SuperMind LKF** ek automated crypto perpetual futures trading terminal hai jo **Niyam Exchange API** (`https://api.niyam.exchange`) ke saath directly connect hota hai.

### Key Highlights:
- **Strict User Isolation (1 User = 1 Trading Account):** Har registered user apna alag account banata hai aur sirf apna hi 1 Niyam Exchange trading account, balance, positions, aur bot settings dekh sakta hai. Koi doosre user ka data access nahi kar sakta.
- **100% Live API Data (Zero Fake Data):** Portal koi bhi hardcoded ya synthetic prices generate nahi karta. Sabhi live market prices aur 1-minute candlesticks directly Niyam Exchange se aate hain (Niyam ke sabhi INR scrips). Agar Niyam API down ho aur cache khaali ho, to system HTTP `502` error dikhata hai, fake price nahi banata.
- **Everything in INR (₹):** Sabhi market tickers, charts, margin, unrealized PnL, realized PnL, aur fees Indian Rupees (`₹`) me dikhte hain. Price ke saath andaazan dollar price (`≈ $`) bhi dikhta hai.
- **Low-Latency Design (Stale-While-Revalidate + Parallel Fetch):**
  - Watchlist sabhi scrips ke price, 24h change aur funding ek hi Niyam call se leta hai, isliye rate limit bachta hai.
  - Dashboard (`/api/dashboard/summary`) ek hi round-trip me ticker, 80 candles, EMA-9/EMA-21 overlays, Stage 1 score, aur 7-day KPIs bhej deta hai.
  - Cached real Niyam data milliseconds me serve hota hai aur background me non-blocking refresh chalta rehta hai.
- **Security at Rest:** Har user ki Niyam `API Key` aur `API Secret` database me **Fernet symmetric encryption** se encrypted store hoti hain. Password aur 4-digit Trading PIN **Argon2** se hashed hote hain.

### End-to-End Request Flow:
```text
Browser UI (3s Watchlist Poll + Dashboard)
   |
   v
cPanel Passenger WSGI (wsgi_app.py -> a2wsgi -> FastAPI)
   |
   +--> MySQL (shreesaisamiti_crpto) : Users, Encrypted Keys, BotConfig, Trades, Orders, Signals
   +--> Cache (Redis / In-Memory SWR)  : Live Tickers (3-4s fresh), Klines (10s fresh), Outbound IP (1h)
   +--> Niyam Exchange REST API        : Public (/v1/market/*) + Signed HMAC-SHA256 (/v1/positions/*, /v1/order/*)
```

---

## 2. Website Walkthrough (Step-by-Step + Live Screenshots)

### 2.1 Sign In, Create Account & 4-Digit Trading PIN

Website open karne par (`/login`) aapko 2 tabs dikhte hain: **Sign In** aur **Create Account**.

1. **Create Account (New User Registration):**
   - Apna **Email**, optional **Mobile**, optional **Trading Account Label**, **Password** (minimum 6 characters), aur ek **4-Digit Trading PIN** dalein.
   - Register hone ke baad system aapko automatically `/accounts` page par redirect karta hai taaki aap apni real Niyam Exchange API Key & Secret link kar sakein.
2. **Sign In (2-Step Security):**
   - Pehle Step me **Email or Mobile** aur **Password** verify hota hai.
   - Doosre Step me **4-Digit Trading PIN** pad khulta hai.
   - Security Guard: Agar aap **5 baar galat PIN** daalte hain, to account **15 minutes** ke liye lock ho jata hai (`HTTP 429`). PIN sirf tab dobara maanga jata hai jab aap **5 minute tak kuch na karein** (koi click, typing ya scroll nahi). 30 second pehle warning aati hai. PIN dalne ke baad aap usi page par wapas aate hain. Ek tab lock hua to sab tabs lock hote hain.

![Login Sign In Tab](./screenshots/01_login_signin.png)

![Create Account Tab](./screenshots/02_login_register.png)

![4-Digit Trading PIN Pad](./screenshots/03_login_pin.png)

---

### 2.2 My Account, Server Outbound IP & API Whitelisting

Login unlock karne ke baad **My Account** (`/accounts`) tab par jayein. Yeh page aapke single Niyam Exchange account aur IP security ko manage karta hai.

- **Server Outbound IP Card:**
  - Upar ek compact card me server ka live public IPv4 address (`tabular-nums` font me, jaise `160.236.186.30`) dikhta hai.
  - **Copy IP** button dabane par IP clipboard me copy hota hai (`Copied` feedback milta hai). **Refresh (`↻`)** button se cached IP force-refresh (`?refresh=true`) hota hai.
  - Niyam Exchange par signed trading APIs (orders, positions, trade history) tabhi chalenge jab aap is IP ko Niyam Exchange ke **API IP Whitelist** me add kar dein.
- **Add / Edit Account:**
  - Har user maximum **1 trading account** add kar sakta hai (agar 2nd account add karne ki koshish karein to backend `400` reject karta hai).
  - **Edit** button se label, API key/secret, ya balance update kar sakte hain.
- **Test API Verification Flow:**
  - Jab aap **Test API** button dabate hain, server 2 checks sequentially run karta hai:
    1. Public unsigned API (`GET /v1/market/ticker24Hr/BTCINR`) — server ki basic reachability check karta hai (`public_api_ok`).
    2. Signed API (`GET /v1/positions/OPEN?timestamp=...`) — HMAC-SHA256 signature aur IP whitelist check karta hai (`signed_api_ok`).
  - Agar Niyam Exchange IP reject karta hai (`403` / `"IP address not whitelisted"`), to screen ke top par flat red banner dikhta hai:
    > *"IP not whitelisted on Niyam Exchange. Copy the server IP from Settings and add it to your API panel."*

![My Account, Server Outbound IP & IP Whitelist Banner](./screenshots/06_accounts_ip_whitelist.png)

---

### 2.3 Dashboard, Live INR MarketWatch & Order Ticket

**Dashboard** (`/`) terminal ka main workspace hai:

- **Top Ticker Strip & Navbar:** Left me `BTCINR` aur `ETHINR` ka live `₹` rate chalta hai. Right me current mode pill (`DRY-RUN · RUNNING` ya `LIVE · IDLE`), aapka account label, **Status Desk**, **Lock PIN**, aur **Logout** buttons hain.
- **Left MarketWatch (scrip list):**
  - **Search:** Upar search box me naam ya symbol likhein (jaise `btc`, `solana`, `xrp`). Niyam ke sabhi INR scrips milte hain. `+` se scrip apni list me jodein, `✕` se hatayein (maximum 30).
  - Har scrip me live `₹` price, `≈ $` price, price ka fark aur `%` change, aur **1h ATP** dikhta hai. ATP = pichle 1 ghante ka average traded price (volume ke hisaab se).
  - Scrip par mouse le jayein (mobile par buttons hamesha dikhte hain): **B** (Buy), **S** (Sell), **Chart**, **Alert**.
  - **Settings** button (neeche): sort (A-Z, %, LTP, Volume), change kahan se ginna hai (24 ghante pehle ya subah 5:30 AM IST ka day open), change ka format, aur kya-kya dikhana hai. Aapki setting save rehti hai.
  - **Alert:** Price dalein. Price wahan pahunchne par message aata hai. Alert tabhi chalta hai jab portal kisi tab me khula ho.
- **Buy / Sell Order Window:**
  - **B** ya **S** dabane par seedha order nahi lagta. Ek window khulti hai jisme quantity, leverage, margin, fees, order ke baad bacha balance aur andaazan liquidation price dikhta hai. Order tabhi lagta hai jab aap confirm karte hain.
  - Upar **DRY-RUN** ya **LIVE** saaf likha hota hai. Galti ho (jaise quantity kam hai) to window me hi reason dikhta hai.
  - Order ke liye **My Account** me balance dala hona chahiye, dry-run me bhi.
- **Leverage kitna milega?** Limit Niyam Exchange tay karta hai, portal nahi. December 2026 me `BTCINR`, `ETHINR`, `SOLINR`, `BNBINR` par **25x** tak hai aur kisi bhi scrip par **50x** se zyada nahi. **200x Niyam par available nahi hai**. Niyam limit badhayega to portal apne aap nayi limit dikhayega.
- **Equity & Margin + 7D Performance Cards:** Available Margin, Margins Used, Unrealized PnL, open positions, 7 din ka Net PnL, Win Rate, **Losses in a row**, aur **Wait after trade** timer.
- **Live Chart:**
  - Candle size chunein: `1m`, `5m`, `15m`, `1h`, `4h`, `1d`. Time IST me hai aur price Indian comma ke saath (`48,00,000`).
  - **Indicators kaise badlein:** Chart ke upar **Indicators** button dabayein. EMA, SMA, VWAP, Bollinger Bands, RSI, MACD ko on/off karein aur period badlein, phir **Apply**. Setting save rehti hai.
  - Yeh indicators sirf dekhne ke liye hain. Bot ki strategy inse **nahi** badalti; bot hamesha EMA 9/21 aur RSI 14 use karta hai.
- **Full Screen Chart:** Chart ke upar **Full screen** button dabayein (keyboard par `F`). Band karne ke liye **Exit**, `Esc`, ya phone ka back button.
  - **Upar:** scrip badalne ki list, live price, 24h change, high, low, volume, funding, aur **Buy / Long**, **Sell / Short** buttons. Buy/Sell dabane par wahi confirm window khulti hai, seedha order nahi lagta.
  - **Your position:** profit ya loss, fees ke baad ka andaaza, entry price, andaazan liquidation price, aur **Exit position** button (pehle confirm karta hai). Entry, liquidation aur alert ki lines chart par bhi dikhti hain, jab wo price chart ke andar ho.
  - **Bot Signal Score:** jo scrip khula hai uska score. Bot khud sirf apne chune hue scrip par trade karta hai.
  - **Trend by candle size:** 5m, 15m, 1h aur 4h par trend Up, Down ya Flat hai.
  - **Readings:** EMA, RSI, MACD, ek candle me aam taur par kitna price hilta hai, volume, 1 ghante ka average, aur 24h range me price ki jagah.
  - Yeh numbers sirf faisla lene me madad ke liye hain. Yeh advice nahi hai aur price ki guarantee nahi hai.
- **Bot Signal Score** (pehle iska naam "Stage 1 Strategy Score Breakdown" tha):
  - Bot 4 cheezein check karke Buy aur Sell ko 5 me se points deta hai: **Trend** (2), **Momentum / RSI** (1), **24h range me jagah** (1), **Funding rate** (1).
  - Trade ke liye ek side ko **5 me se 4** points chahiye aur doosri side 1 se zyada nahi honi chahiye. Warna **HOLD**, yaani bot kuch nahi karta. HOLD ka reason seedhi bhasha me likha hota hai.
- **Bot Settings:** (har setting ke paas `?` dabane par matlab khulta hai)
  - **Wait after trade (sec)** (pehle "Cooldown"): Trade close hone ke baad bot itne second rukta hai, phir hi agla trade leta hai. `30` matlab 30 second. Manual order par iska asar nahi hota.
  - **Max losses in a row:** Lagataar itne loss hone par bot naya trade lena band karta hai jab tak aap counter reset na karein.
  - **Exit mode:** `Take-Profit Only` me stop loss **nahi** hota. `Profit + Stop Loss` me loss par bhi trade close hota hai.
  - **Dry-Run Mode:** Live price, lekin asli paisa nahi. LIVE karne par portal confirm karta hai.
- **Manual Order:** **Buy Long**, **Sell Short** (order window kholte hain), aur **Run bot check once**.

![Main Trading Dashboard in INR](./screenshots/04_dashboard_full.png)

![Full screen chart](./screenshots/12_full_screen_chart.png)

![Order window](./screenshots/11_order_window.png)

---

### 2.4 Bot Status Assistant (Status Desk)

Top bar me **Status Desk** button dabane par right side me ek plain-text diagnostic drawer khulta hai. Yeh koi random AI guess nahi deta — seedha database aur live indicators padhkar jawab deta hai:
- **Why HOLD?:** Seedhi bhasha me batata hai ki bot ne `HOLD` kyu diya (exact EMA9, EMA21, Spread%, RSI-14, Range R, aur Funding Rate ke saath).
- **Open PnL:** Sabhi open positions ka current unrealized PnL (`₹`), ROE%, aur `2×F` fee hurdle dikhata hai.
- **7D Summary:** Pichle 7 dino ka Net PnL, Gross PnL, Total Fees, Win Rate, aur Profit Factor batata hai.

![Bot Status Assistant Drawer](./screenshots/05_assistant_desk.png)

---

### 2.5 Strategy Bot Control & Stage 1 Signal Telemetry

**Strategy Bot** (`/strategy`) page par:
- **Bot status:** Aapke account ka active symbol, leverage, preset, exit mode, Losses in a row, last decision, aur `Start/Stop` + `Run 1x` buttons milte hain.
- **Recent bot signals:** Har cycle ka exact record table me save hota hai — Decision (`LONG`/`SHORT`/`HOLD`), Reason (seedhi bhasha me), Points (buy / sell), Live Price (`₹`), Spread %, RSI-14, aur Range R.

![Strategy Bot Matrix & Live Signals](./screenshots/07_strategy_signals.png)

---

### 2.6 Open Positions (Stage 3 Live Tracker)

**Positions** (`/positions`) page par har open trade ki Stage 3 live monitoring hoti hai:
- **Entry → Mark (`₹`):** Trade kis price par open hua aur abhi live mark price kya hai.
- **Margin (`M`):** Kitni margin lock hui hai.
- **Unrealized PnL & ROE %:** Live profit ya loss aur percentage return on margin.
- **Fee Hurdle (`2 × F`):** Round-trip fee target aur progress percentage (`0%–100%`). Jab Unrealized PnL is threshold ko cross karta hai, tabhi trade profit me close hota hai.
- **Red matlab minus:** Portal me har negative number (loss, balance, % ya quantity) **red** me dikhta hai. Profit **green** me hota hai. Short (sell) position ki quantity minus ke saath dikhti hai, jaise `-0.02`.
- **Exit Button:** Instant `MARKET` `reduceOnly=true` order se manually position close karne ke liye.

![Open Positions Stage 3 Tracker](./screenshots/08_positions_tracker.png)

---

### 2.7 Trade History & CSV Audit Export

**Trade History** (`/history`) page par sabhi closed trades ka audit record hota hai:
- Filter options: **Live + Dry-Run**, **Live Only**, ya **Dry-Run Only**.
- Columns: Closed UTC timestamp, Account, Symbol & Side (`LONG`/`SHORT`), Mode badge (`DRY` / `LIVE`), Quantity, `Entry → Exit` (`₹`), Gross PnL, Fees (`fee_entry + fee_exit`), **Net PnL (`₹`)**, ROE %, aur Exit Reason (`TAKE_PROFIT`, `STOP_LOSS`, ya `MANUAL_CLOSE`).
- **Export CSV** button se poora history spreadsheet me download kar sakte hain.

![Trade & Order History](./screenshots/09_trade_history.png)

---

### 2.8 Console Analytics & Performance Graphs

**Console Analytics** (`/analytics`) page par 6 KPI cards aur 6 interactive charts milte hain:
- **6 KPI Cards:** Net Realized PnL (`₹`), Gross PnL / Fees (`₹`), Win Rate %, Profit Factor, Average ROE %, aur Max Drawdown (`₹`).
- **Graphs:**
  1. **Daily Net PnL Bar Graph** (Green profit, Red loss).
  2. **Gross PnL vs. Fees Paid** (Grouped bar chart showing fee drag).
  3. **Account Performance Bar Graph** (Net PnL for your account).
  4. **Bot decisions and why it waited** (Sabse zyada kis reason se bot ne HOLD kiya ya entry li).
  5. **Cumulative Equity Curve** (Running cumulative Net PnL line chart).
  6. **Exit Mode Breakdown Donut** (Take-Profit vs Stop-Loss vs Manual Close ratio).

![Console Analytics Dashboard](./screenshots/10_analytics_console.png)

---

## 3. Algo Trading Bot Deep-Dive (4-Stage Pipeline + Real INR Examples)

Bot har scheduled tick par (default `5` seconds) ya jab aap **Run bot check once** dabate hain, tab strictly **4 deterministic stages** execute karta hai:

```text
[Stage 1: Direction Selection] --> (LONG or SHORT?)
                                      | Yes
                                      v
[Stage 2: Pre-Entry Risk Guards] --> (Open=0, Cooldown OK, Loss Breaker OK, Margin OK?)
                                      | Pass
                                      v
[Stage 3: Live PnL & Fee Hurdle] --> (Track Unrealized PnL vs F_threshold = 2 * F_paid)
                                      | Crossed Threshold
                                      v
[Stage 4: Exit Execution & Reset] -> (Close Position, Update L_consecutive & Rollups)
```

---

### 3.1 Stage 1: Signal & Direction Selection (`LONG` / `SHORT` / `HOLD`)

Bot sirf tab entry signal deta hai jab multiple technical checks ek hi direction confirm karein. Maximum score **5 points** hota hai per side (`S_long` aur `S_short`).

#### Step 0 — Warm-Up Guard:
- Bot ko kam se kam **`21` positive live prices** (`P_1, P_2, ..., P_t`, `t >= 21`, har `P_i > 0`) chahiye.
- Agar 21 samples poore nahi hue (ya koi price `<= 0` hai), to bot turant **`HOLD`** return karta hai with reason **`WARMUP_INSUFFICIENT`**.

#### Factor A — EMA Trend & ±0.15% Dead-Zone Filter (Weight: **2 Points**):
- **EMA Formula:**
  - Seed: `EMA_n(n) = (P_1 + P_2 + ... + P_n) / n`
  - Step (`i > n`): `EMA_n(i) = (P_i - EMA_n(i-1)) * (2 / (n + 1)) + EMA_n(i-1)`
- **EMA Spread %:**
  - `Spread% = ((EMA_9 - EMA_21) / EMA_21) * 100`
- **Scoring Rules:**
  - Agar `Spread% > +0.15%` **AND** current price `P_t > EMA_21` → **`S_long += 2`** (`active_trend = LONG`).
  - Agar `Spread% < -0.15%` **AND** current price `P_t < EMA_21` → **`S_short += 2`** (`active_trend = SHORT`).
  - Agar `-0.15% <= Spread% <= +0.15%` (market flat/sideways hai) → **`active_trend = None`** (0 points — dead-zone me fake trades block ho jate hain).

#### Factor B — RSI-14 Momentum & Exhaustion Block (Weight: **1 Point + Hard Block**):
- Last 14 price changes (`delta_i = P_i - P_{i-1}`) se average gain aur average loss nikal kar `RSI_14` calculate hota hai.
- **Scoring Rules:**
  - Agar `45 <= RSI_14 <= 68` → **`S_long += 1`**
  - Agar `32 <= RSI_14 <= 55` → **`S_short += 1`**
- **Exhaustion Hard Blocks:**
  - Agar `RSI_14 > 68` (overbought zone) → **`block_long = True`** (LONG entry completely blocked!)
  - Agar `RSI_14 < 32` (oversold zone) → **`block_short = True`** (SHORT entry completely blocked!)

#### Factor C1 — 24-Hour Range Guard `R` & Support/Resistance Block (Weight: **1 Point + Hard Block**):
- **Formula:** `R = clamp((P_t - Low_24h) / (High_24h - Low_24h), 0.0, 1.0)`
- **Scoring Rules:**
  - Agar `0.15 <= R <= 0.85` (price 24h range ke beech safe zone me hai):
    - Agar `active_trend == LONG` → **`S_long += 1`**
    - Agar `active_trend == SHORT` → **`S_short += 1`**
- **S/R Hard Blocks:**
  - Agar `R > 0.85` (price 24h high / resistance ke bilkul paas hai) → **`block_long = True`**
  - Agar `R < 0.15` (price 24h low / support ke bilkul paas hai) → **`block_short = True`**

#### Factor C2 — Perpetual Funding Rate Bias `f` (Weight: **1 Point**):
- Agar `f < -0.0002` (`-0.02%`, shorts crowded hain) → **`S_long += 1`**
- Agar `f > +0.0002` (`+0.02%`, longs crowded hain) → **`S_short += 1`**
- Agar funding neutral hai (`-0.0002 <= f <= +0.0002`): active trend ke side ko **`+1`** point milta hai (`S_long += 1` agar `LONG`, `S_short += 1` agar `SHORT`).

#### Final Decision Matrix:
| Condition | Decision | Reason Code |
|---|---|---|
| `S_long >= 4` AND `S_short <= 1` AND `block_long == False` | **`LONG`** | `SIGNAL_CONFIRMED_LONG` |
| `S_short >= 4` AND `S_long <= 1` AND `block_short == False` | **`SHORT`** | `SIGNAL_CONFIRMED_SHORT` |
| `active_trend is None` | **`HOLD`** | `DEAD_ZONE_EMA_SPREAD` |
| Active trend side blocked by `RSI > 68` or `RSI < 32` | **`HOLD`** | `RSI_EXHAUSTION_BLOCK` |
| Active trend side blocked by `R > 0.85` or `R < 0.15` | **`HOLD`** | `RANGE_SR_BLOCK` |
| `S_long > 1` AND `S_short > 1` | **`HOLD`** | `CONFLICTING_SIGNALS` |
| Any other case | **`HOLD`** | `INSUFFICIENT_SCORE` |

---

### 3.2 Stage 1 Complete Numerical Examples (`BTCINR`)

#### Example A — Confirmed `LONG` Trade (5 / 5 Score)
Maan lijiye `BTCINR` ka live data hai:
- Current Price `P_t = ₹48,95,000`
- `EMA_9 = ₹48,92,000`, `EMA_21 = ₹48,80,000`
- `RSI_14 = 58.4`
- `High_24h = ₹49,30,000`, `Low_24h = ₹46,85,000`
- `Funding Rate f = 0.0000` (`0.00%`)

**Step-by-step calculation:**
1. **Factor A (EMA Spread):**  
   `Spread% = ((48,92,000 - 48,80,000) / 48,80,000) * 100 = +0.246%`  
   Kyunki `+0.246% > +0.15%` aur `P_t (48,95,000) > EMA_21 (48,80,000)` → **`S_long = 2`**, `active_trend = LONG`.
2. **Factor B (RSI-14):**  
   `RSI_14 = 58.4` (`45` aur `68` ke beech hai) → **`S_long += 1` (Total: 3)**, `block_long = False`.
3. **Factor C1 (24h Range R):**  
   `R = (48,95,000 - 46,85,000) / (49,30,000 - 46,85,000) = 2,10,000 / 2,45,000 = 0.857`  
   *Dhyan dein:* Yahan `R = 0.857 > 0.85`, isliye `block_long = True` ho jayega aur `RANGE_SR_BLOCK` ki wajah se `HOLD` aayega!  
   Ab maan lijiye `P_t = ₹48,88,000` hota:  
   `R = (48,88,000 - 46,85,000) / 2,45,000 = 2,03,000 / 2,45,000 = 0.829` (`0.15` aur `0.85` ke beech!) → **`S_long += 1` (Total: 4)**, `block_long = False`.
4. **Factor C2 (Funding Rate):**  
   `f = 0.0000` (neutral zone me hai) → `active_trend = LONG` ko **`+1`** → **`S_long = 5`**, `S_short = 0`.
5. **Final Decision:** `S_long (5) >= 4`, `S_short (0) <= 1`, `block_long = False` → **`LONG (SIGNAL_CONFIRMED_LONG)`**!

#### Example B — `HOLD` Case (`DEAD_ZONE_EMA_SPREAD`)
Maan lijiye live data yeh hai:
- `BTCINR`: `P_t = ₹48,92,420.00`
- `EMA_9 = ₹48,93,967.13`, `EMA_21 = ₹48,94,701.16`
- `Spread% = ((48,93,967.13 - 48,94,701.16) / 48,94,701.16) * 100 = -0.015%`
- `RSI_14 = 32.6`, `Range R = 0.85`, `Funding = 0.0000`

**Calculation:**
1. **Factor A:** `Spread% = -0.015%` jo `-0.15%` aur `+0.15%` ke dead-zone ke andar hai → `0` points, `active_trend = None`.
2. **Factor B:** `RSI = 32.6` (`32–55` ke beech hai) → `S_short = 1`.
3. **Factor C1 & C2:** `active_trend = None` hone se extra points nahi mile.
4. **Final Score:** `LONG 0/5 · SHORT 1/5` → **`HOLD (DEAD_ZONE_EMA_SPREAD)`**. Bot ne sideways market me bekaar fee loss bacha liya!

---

### 3.3 Stage 2: Pre-Entry Risk Guards & Margin Sizing

Jab Stage 1 `LONG` ya `SHORT` signal deta hai, tab Stage 2 check karta hai ki trade lena safe hai ya nahi:

1. **Guard 1 — Single Position Rule (`N_open(symbol) == 0`):**  
   Ek symbol par ek time me sirf **1 open position** ho sakti hai. Agar pehle se open position hai, to reason `OPEN_POSITION_EXISTS` se entry block ho jati hai.
2. **Guard 2 — Post-Close Cooldown (`t_now - t_last_close >= T_cooldown`):**  
   Pichli trade close hone ke baad `cooldown_seconds` (e.g., `30s`) wait karna zaroori hai, warna `COOLDOWN_ACTIVE` aata hai.
3. **Guard 3 — Consecutive Loss Circuit Breaker (`L_consecutive < L_max`):**  
   Agar lagataar `L_max` (default `3`) trades loss me close hui hain, to bot ruk jata hai (`CIRCUIT_BREAKER_TRIPPED`) jab tak aap reset na karein.
4. **Step-Size Rounding & Margin Sizing:**
   - Quantity Niyam ke step size ke hisaab se neeche round hoti hai. Min/max quantity, minimum order value aur leverage limit bhi Niyam se live aati hai.
   - **Formulas:**
     - `Notional = P_entry × Quantity`
     - `Margin Required = (Notional / Leverage) + (Notional × r_taker)` (Niyam ki taker fee `r_taker = 0.001` = `0.1%`)
   - **INR Numerical Example (`BTCINR`):**
     - `P_entry = ₹48,90,000`, `Quantity = 0.01 BTC`, `Leverage = 5x`, `r_taker = 0.001`
     - `Notional = ₹48,90,000 × 0.01 = ₹48,900`
     - `Position Margin = ₹48,900 / 5 = ₹9,780`
     - `Entry Taker Fee (F_entry) = ₹48,900 × 0.001 = ₹48.90`
     - `Total Margin Required = ₹9,780 + ₹48.90 = ₹9,828.90`
   - Agar `Available Balance < ₹9,828.90`, to bot **`INSUFFICIENT_BALANCE`** return karta hai (Dry-Run me bhi balance zero ho to entry block hoti hai!).

---

### 3.4 Stage 3: Live PnL Tracking & Round-Trip Fee Hurdle (`2 × F`)

Jab trade open ho jati hai, tab har cycle me bot live mark price se exact PnL aur fee hurdle check karta hai:

- **Direction Multiplier:** `d = +1` (LONG) ya `d = -1` (SHORT)
- **Unrealized PnL:** `PnL_unrealized = d × (P_mark - P_entry) × Quantity`
- **ROE %:** `ROE% = (PnL_unrealized / Margin_used) × 100`
- **Round-Trip Fee Hurdle:**  
  Kyunki entry aur exit dono par fee lagti hai, bot ek minimum hurdle set karta hai:  
  `F_threshold = 2 × F_paid`
- **Net Estimated PnL:** `PnL_net_est = PnL_unrealized - F_threshold`

**INR Example (`LONG` 0.01 `BTCINR` @ `₹48,90,000`, `Margin = ₹9,780`, `F_paid = ₹48.90`):**
- `F_threshold = 2 × ₹48.90 = ₹97.80`
- **Case 1 (Price badhkar `₹48,93,000` hua):**  
  `PnL_unrealized = +1 × (48,93,000 - 48,90,000) × 0.01 = +₹30.00`  
  `₹30.00 < ₹97.80 (F_threshold)` → Bot **EXIT NAHI KAREGA** (kyunki exit karne par net fee katne ke baad profit nahi bachega!).
- **Case 2 (Price badhkar `₹49,01,000` hua):**  
  `PnL_unrealized = +1 × (49,01,000 - 48,90,000) × 0.01 = +₹110.00`  
  `ROE% = (110 / 9,780) × 100 = +1.12%`  
  `PnL_net_est = ₹110.00 - ₹97.80 = +₹12.20` → **`PnL_unrealized (₹110.00) > F_threshold (₹97.80)`**! Stage 4 exit trigger ho jayega!

---

### 3.5 Stage 4: Exit Rules & Loss Circuit Breaker Reset

Bot ke paas 2 exit modes hain jo aap Dashboard ticket se choose kar sakte hain:

1. **`TAKE_PROFIT_ONLY` (Default):**
   - Sirf tab exit hota hai jab `PnL_unrealized > +F_threshold` (`TAKE_PROFIT`).
   - Stop-loss auto trigger nahi hota; user jab chahe **Positions → Exit** se manually close kar sakta hai.
2. **`SYMMETRIC_BRACKET`:**
   - **Profit Exit:** `PnL_unrealized > +F_threshold` → **`TAKE_PROFIT`**
   - **Stop-Loss Exit:** `PnL_unrealized < -F_threshold` (e.g., `< -₹97.80`) → **`STOP_LOSS`**

**Post-Close State Update:**
- **Circuit Breaker Rule:**
  - Agar `PnL_realized > F_threshold` (clean profitable trade) → **`L_consecutive = 0`** (counter reset!).
  - Warna (`STOP_LOSS` ya chhota manual exit) → **`L_consecutive += 1`**.
- **Cooldown Start:** `t_last_close_ms = current_time`.
- **Execution:**
  - **Dry-Run Mode:** Local database me trade close hota hai aur `cached_balance` `PnL_net` se update hota hai.
  - **Live Mode:** Niyam Exchange par `POST /v1/order/place-order` (`type="MARKET"`, `reduceOnly=true`) bheja jata hai aur `/v1/user-data/trade-history` se actual `P_exit` & `F_exit` reconcile hota hai.

---

### 3.6 Built-In Strategy Presets Comparison

| Preset Name | Symbol | Leverage | Qty | Wait after trade | Max Losses (`L_max`) | Exit Mode |
|---|---|---|---|---|---|---|
| **Conservative Scalp** | `BTCINR` | `2x` | `0.005` | `60s` | `2` | `TAKE_PROFIT_ONLY` |
| **Balanced Momentum** | `BTCINR` | `5x` | `0.01` | `30s` | `3` | `TAKE_PROFIT_ONLY` |
| **Aggressive Trend** | `ETHINR` | `10x` | `0.1` | `15s` | `4` | `TAKE_PROFIT_ONLY` |
| **Profit + Stop Loss** | `BTCINR` | `5x` | `0.01` | `30s` | `3` | `SYMMETRIC_BRACKET` |
| **Funding Arbitrage Bias** | `SOLINR` | `3x` | `1.0` | `45s` | `3` | `TAKE_PROFIT_ONLY` |
| **Zero-Risk Dry Run** | `BTCINR` | `5x` | `0.01` | `30s` | `3` | `SYMMETRIC_BRACKET` |

Preset kabhi bhi Dry-Run/Live mode nahi badalta. LIVE sirf aap khud confirm karke kar sakte hain.

---

## 4. Dry-Run vs Live Mode Safety Checklist & Troubleshooting

### Live Trading Start Karne Se Pehle 5-Point Checklist:
1. **IP Whitelist:** **My Account** (`/accounts`) me jakar **Server Outbound IP** (`160.236.186.30`) copy karein aur Niyam Exchange ke API panel me whitelist karein.
2. **Test API Pass:** **Test API** click karne par `Public API: OK · Signed API: OK` aana chahiye (koi red IP banner nahi dikhna chahiye).
3. **Verify Dry-Run First:** Pehle `Dry-Run Mode` ON rakhkar **Run bot check once** aur **Manual Order** test karein.
4. **Set Balance & Sizing:** Apne real capital ke hisaab se `Order Qty`, `Leverage`, aur `L_max` set karein.
5. **Uncheck Dry-Run & Start:** Jab sab verify ho jaye, tab `Dry-Run Mode` uncheck karke **Save Config → Start Bot** karein.

### Common Troubleshooting:
- **Red Banner ("IP not whitelisted on Niyam Exchange"):** Server Outbound IP copy karke Niyam Exchange API settings me save karein, phir 30 seconds baad **Test API** dobara click karein.
- **Bot hamesha HOLD hai aur "No clear trend right now" dikha raha hai:** Market abhi sideways range (`±0.15%` ke andar) me hai; bot intentionally chop aur fees bacha raha hai.
- **Bot `INSUFFICIENT_BALANCE` dikha raha hai:** **My Account → Edit** me account balance check karein ya **Order Qty** kam karein / **Leverage** adjust karein.
- **"Order value is below Niyam's minimum":** Quantity badhayein. Har scrip ka minimum order value Niyam tay karta hai.
- **cPanel Passenger vs VPS Note:** cPanel Phusion Passenger shared hosting par HTTP pages aur REST APIs fast chalte hain, lekin idle workers sleep ho sakte hain. 24/7 uninterrupted 5-second bot background ticks ke liye VPS (`docker compose up -d`) recommended hai.

---

## 5. Apna indicator kaise banayein

Chart ke **Indicators** button par click karke aap **My indicators** section me apna khud ka formula likh sakte hain (maximum 5 indicators save kiye ja sakte hain). Yeh normal dashboard chart aur **Full screen** chart dono par dikhte hain.

> **Zaroori Note:** Yeh indicators sirf aapke dekhne ke liye hain — inka trading bot ke signals, score ya orders par koi asar nahi padta, aur Buy/Sell arrows koi trading advice nahi hain.

### Kaise banayein (Step-by-step):
1. Chart par **Indicators** click karein aur **My indicators → Add my indicator** dabayein.
2. **Name** daalein (1–30 letters) aur chunein ki line **Price chart** par dikhani hai ya neeche **Separate panel** me, aur apna pasandida **Colour** select karein.
3. **Formula** box me formula likhein — type karte hi neeche live check dikh jayega (`Works. Latest value: ...` ya error ki exact jagah).
4. Chahein to **Buy arrow when (optional)** (green up arrow) aur **Sell arrow when (optional)** (red down arrow) condition daalein. Arrows sirf **closed candles** par aur condition `false → true` hone par ek hi baar bante hain.
5. **Save indicator** click karein.

### Ready Examples (1-click me bhar sakte hain):
1. **EMA difference** (*Separate panel*):
   - Formula: `ema(close,9) - ema(close,21)`
   - Buy arrow: `crossover(ema(close,9), ema(close,21))`
   - Sell arrow: `crossunder(ema(close,9), ema(close,21))`
2. **20-candle high** (*Price chart*):
   - Formula: `highest(high,20)`
3. **Smoothed RSI** (*Separate panel*):
   - Formula: `sma(rsi(close,14),5)`

### MarketWatch me 1h ATP (Teji / Mandi):
- Watchlist me **ATP (Average Traded Price)** volume-weighted (**VWAP**) hota hai: `Σ(((High + Low + Close) / 3) × Volume) / Σ(Volume)`.
- MarketWatch **Settings (⚙)** se aap **Live last 1 hour (rolling 60m)** ya **This hour (12–1, 1–2… IST)** window chunein.
- Jab **LTP > ATP** hota hai, **Blue** colour me **Teji** dikhta hai; jab **LTP < ATP** hota hai, **Red** colour me **Mandi** dikhta hai.
