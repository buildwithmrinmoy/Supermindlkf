# Database Schema Specification
## Niyam Exchange Automated Crypto Trading Web Portal

**ORM:** SQLAlchemy 2.0 (Async)  
**Target Engines:** PostgreSQL 15+ (Production VPS) / SQLite 3 (Local Dev)

---

## 1. Entity-Relationship Diagram

```mermaid
erDiagram
    USERS ||--o{ TRADING_ACCOUNTS : owns
    TRADING_ACCOUNTS ||--|| BOT_CONFIGS : has
    TRADING_ACCOUNTS ||--|| ACCOUNT_RUNTIME_STATES : tracks
    TRADING_ACCOUNTS ||--o{ STRATEGY_SIGNALS : logs
    TRADING_ACCOUNTS ||--o{ ORDERS : submits
    TRADING_ACCOUNTS ||--o{ TRADES : executes
    TRADING_ACCOUNTS ||--o{ DAILY_PNL_ROLLUPS : aggregates
    ORDERS }o--|| TRADES : belongs_to

    USERS {
        int id PK
        string email UK
        string mobile UK
        string password_hash
        string pin_hash
        int pin_timeout_minutes
        datetime created_at
    }

    TRADING_ACCOUNTS {
        int id PK
        int user_id FK
        string label
        string api_key_masked
        text api_key_encrypted
        text api_secret_encrypted
        boolean is_active
        datetime last_verified_at
        datetime created_at
    }

    BOT_CONFIGS {
        int id PK
        int account_id FK
        string preset_name
        string symbol
        int leverage
        numeric order_quantity
        int cooldown_seconds
        int max_consecutive_losses
        string exit_mode
        boolean dry_run
        boolean bot_enabled
        numeric taker_fee_rate
        datetime updated_at
    }

    ACCOUNT_RUNTIME_STATES {
        int account_id PK_FK
        bigint t_last_close_ms
        int l_consecutive
        string last_decision
        string last_reason
        datetime last_cycle_at
    }

    STRATEGY_SIGNALS {
        bigint id PK
        int account_id FK
        string symbol
        string decision
        string reason
        int s_long
        int s_short
        boolean block_long
        boolean block_short
        numeric price
        numeric ema_9
        numeric ema_21
        numeric spread_pct
        numeric rsi_14
        numeric range_r
        numeric funding_rate
        bigint timestamp_ms
    }

    TRADES {
        bigint id PK
        int account_id FK
        string exchange_position_id
        string symbol
        string side
        numeric quantity
        numeric entry_price
        numeric exit_price
        numeric margin_used
        int leverage
        numeric fee_entry
        numeric fee_exit
        numeric pnl_realized
        numeric pnl_net
        numeric roe_pct
        string exit_reason
        string status
        boolean is_dry_run
        bigint opened_at_ms
        bigint closed_at_ms
    }

    ORDERS {
        bigint id PK
        int account_id FK
        bigint trade_id FK
        string exchange_order_id
        string symbol
        string side
        string order_type
        boolean reduce_only
        numeric quantity
        numeric fill_price
        numeric fee_paid
        string status
        boolean is_dry_run
        jsonb raw_response
        bigint created_at_ms
    }

    DAILY_PNL_ROLLUPS {
        bigint id PK
        int account_id FK
        date trade_date
        string symbol
        boolean is_dry_run
        int total_trades
        int win_count
        int loss_count
        numeric gross_pnl
        numeric total_fees
        numeric net_pnl
    }
```

---

## 2. Table Definitions (PostgreSQL DDL)

### 2.1 `users` (Single Internal User / Operator Auth)
```sql
CREATE TABLE users (
    id                  SERIAL PRIMARY KEY,
    email               VARCHAR(255) UNIQUE NOT NULL,
    mobile              VARCHAR(32) UNIQUE,
    password_hash       VARCHAR(255) NOT NULL,
    pin_hash            VARCHAR(255) NOT NULL,          -- Argon2id hash of 4-digit PIN
    pin_timeout_minutes INTEGER NOT NULL DEFAULT 15,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

### 2.2 `trading_accounts` (12 to 20 Niyam Exchange Accounts)
```sql
CREATE TABLE trading_accounts (
    id                   SERIAL PRIMARY KEY,
    user_id              INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    label                VARCHAR(80) NOT NULL,           -- e.g., "Account #04 - ETH Scalp"
    api_key_masked       VARCHAR(32) NOT NULL,           -- e.g., "nk_••••8a4f"
    api_key_encrypted    TEXT NOT NULL,                  -- Fernet/AES-256-GCM ciphertext
    api_secret_encrypted TEXT NOT NULL,                  -- Fernet/AES-256-GCM ciphertext
    is_active            BOOLEAN NOT NULL DEFAULT TRUE,
    last_verified_at     TIMESTAMPTZ,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_trading_accounts_user_active ON trading_accounts(user_id, is_active);
```

### 2.3 `bot_configs` (Per-Account Strategy & Preset Parameters)
```sql
CREATE TABLE bot_configs (
    id                     SERIAL PRIMARY KEY,
    account_id             INTEGER UNIQUE NOT NULL REFERENCES trading_accounts(id) ON DELETE CASCADE,
    preset_name            VARCHAR(50) NOT NULL DEFAULT 'BALANCED_MOMENTUM',
    symbol                 VARCHAR(24) NOT NULL DEFAULT 'BTCUSDT',
    leverage               INTEGER NOT NULL DEFAULT 5 CHECK (leverage BETWEEN 1 AND 50),
    order_quantity         NUMERIC(20, 8) NOT NULL DEFAULT 0.001,
    cooldown_seconds       INTEGER NOT NULL DEFAULT 30 CHECK (cooldown_seconds >= 0),
    max_consecutive_losses INTEGER NOT NULL DEFAULT 3 CHECK (max_consecutive_losses >= 1),
    exit_mode              VARCHAR(24) NOT NULL DEFAULT 'TAKE_PROFIT_ONLY'
                           CHECK (exit_mode IN ('TAKE_PROFIT_ONLY', 'SYMMETRIC_BRACKET')),
    dry_run                BOOLEAN NOT NULL DEFAULT TRUE,
    bot_enabled            BOOLEAN NOT NULL DEFAULT FALSE,
    taker_fee_rate         NUMERIC(10, 6) NOT NULL DEFAULT 0.0005,
    cycle_interval_seconds INTEGER NOT NULL DEFAULT 5 CHECK (cycle_interval_seconds >= 2),
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

### 2.4 `account_runtime_states` (Risk Guard & Circuit Breaker Persistence)
Persisting `t_last_close` and `l_consecutive` in DB guarantees risk guards survive server restarts.
```sql
CREATE TABLE account_runtime_states (
    account_id       INTEGER PRIMARY KEY REFERENCES trading_accounts(id) ON DELETE CASCADE,
    t_last_close_ms  BIGINT NOT NULL DEFAULT 0,
    l_consecutive    INTEGER NOT NULL DEFAULT 0,
    last_decision    VARCHAR(16) NOT NULL DEFAULT 'HOLD',
    last_reason      VARCHAR(64) NOT NULL DEFAULT 'NOT_STARTED',
    last_cycle_at    TIMESTAMPTZ
);
```

### 2.5 `strategy_signals` (Stage 1 Telemetry & Hold-Reason Bar Graph Source)
```sql
CREATE TABLE strategy_signals (
    id           BIGSERIAL PRIMARY KEY,
    account_id   INTEGER NOT NULL REFERENCES trading_accounts(id) ON DELETE CASCADE,
    symbol       VARCHAR(24) NOT NULL,
    decision     VARCHAR(16) NOT NULL CHECK (decision IN ('LONG', 'SHORT', 'HOLD')),
    reason       VARCHAR(64) NOT NULL,                   -- e.g., DEAD_ZONE_EMA_SPREAD, COOLDOWN_ACTIVE
    s_long       SMALLINT NOT NULL,
    s_short      SMALLINT NOT NULL,
    block_long   BOOLEAN NOT NULL DEFAULT FALSE,
    block_short  BOOLEAN NOT NULL DEFAULT FALSE,
    price        NUMERIC(20, 8) NOT NULL,
    ema_9        NUMERIC(20, 8),
    ema_21       NUMERIC(20, 8),
    spread_pct   NUMERIC(12, 6),
    rsi_14       NUMERIC(8, 4),
    range_r      NUMERIC(8, 4),
    funding_rate NUMERIC(12, 8) NOT NULL DEFAULT 0,
    timestamp_ms BIGINT NOT NULL
);

CREATE INDEX idx_signals_acct_time ON strategy_signals(account_id, timestamp_ms DESC);
CREATE INDEX idx_signals_reason ON strategy_signals(account_id, decision, reason);
```

### 2.6 `trades` (Position Lifecycle, Stage 3 & Stage 4 Accounting)
```sql
CREATE TABLE trades (
    id                   BIGSERIAL PRIMARY KEY,
    account_id           INTEGER NOT NULL REFERENCES trading_accounts(id) ON DELETE CASCADE,
    exchange_position_id VARCHAR(128),
    symbol               VARCHAR(24) NOT NULL,
    side                 VARCHAR(8) NOT NULL CHECK (side IN ('LONG', 'SHORT')),
    quantity             NUMERIC(20, 8) NOT NULL,
    entry_price          NUMERIC(20, 8) NOT NULL,
    exit_price           NUMERIC(20, 8),
    margin_used          NUMERIC(20, 8) NOT NULL,
    leverage             INTEGER NOT NULL,
    fee_entry            NUMERIC(20, 8) NOT NULL DEFAULT 0,
    fee_exit             NUMERIC(20, 8) NOT NULL DEFAULT 0,
    pnl_realized         NUMERIC(20, 8),
    pnl_net              NUMERIC(20, 8),
    roe_pct              NUMERIC(12, 4),
    exit_reason          VARCHAR(32) CHECK (exit_reason IN ('TAKE_PROFIT', 'STOP_LOSS', 'MANUAL_CLOSE')),
    status               VARCHAR(16) NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLOSED')),
    is_dry_run           BOOLEAN NOT NULL DEFAULT TRUE,
    opened_at_ms         BIGINT NOT NULL,
    closed_at_ms         BIGINT
);

CREATE INDEX idx_trades_acct_status ON trades(account_id, status);
CREATE INDEX idx_trades_closed_analytics ON trades(account_id, status, is_dry_run, closed_at_ms DESC);
CREATE INDEX idx_trades_symbol_analytics ON trades(symbol, status, closed_at_ms DESC);
```

### 2.7 `orders` (Audit Log of All Order Submissions)
```sql
CREATE TABLE orders (
    id                BIGSERIAL PRIMARY KEY,
    account_id        INTEGER NOT NULL REFERENCES trading_accounts(id) ON DELETE CASCADE,
    trade_id          BIGINT REFERENCES trades(id) ON DELETE SET NULL,
    exchange_order_id VARCHAR(128),
    symbol            VARCHAR(24) NOT NULL,
    side              VARCHAR(8) NOT NULL CHECK (side IN ('BUY', 'SELL')),
    order_type        VARCHAR(24) NOT NULL DEFAULT 'MARKET',
    reduce_only       BOOLEAN NOT NULL DEFAULT FALSE,
    quantity          NUMERIC(20, 8) NOT NULL,
    fill_price        NUMERIC(20, 8),
    fee_paid          NUMERIC(20, 8) NOT NULL DEFAULT 0,
    status            VARCHAR(24) NOT NULL,                -- FILLED, REJECTED, DRY_RUN
    is_dry_run        BOOLEAN NOT NULL DEFAULT TRUE,
    raw_response      JSONB,
    created_at_ms     BIGINT NOT NULL
);

CREATE INDEX idx_orders_account_time ON orders(account_id, created_at_ms DESC);
```

### 2.8 `daily_pnl_rollups` (Pre-Aggregated Analytics Bar Graph Table)
Updated atomically upon every trade closure to serve instant Bar Graphs across 12–20 accounts over 30D/90D/ALL timeframes.
```sql
CREATE TABLE daily_pnl_rollups (
    id           BIGSERIAL PRIMARY KEY,
    account_id   INTEGER NOT NULL REFERENCES trading_accounts(id) ON DELETE CASCADE,
    trade_date   DATE NOT NULL,
    symbol       VARCHAR(24) NOT NULL,
    is_dry_run   BOOLEAN NOT NULL DEFAULT TRUE,
    total_trades INTEGER NOT NULL DEFAULT 0,
    win_count    INTEGER NOT NULL DEFAULT 0,
    loss_count   INTEGER NOT NULL DEFAULT 0,
    gross_pnl    NUMERIC(20, 8) NOT NULL DEFAULT 0,
    total_fees   NUMERIC(20, 8) NOT NULL DEFAULT 0,
    net_pnl      NUMERIC(20, 8) NOT NULL DEFAULT 0,
    UNIQUE (account_id, trade_date, symbol, is_dry_run)
);

CREATE INDEX idx_rollups_date_acct ON daily_pnl_rollups(trade_date DESC, account_id);
```

---

## 3. Data Retention & Indexing Notes
- `strategy_signals` can grow rapidly (~12–20 rows every 5 seconds = ~250k rows/day). Schedule a daily cleanup job retaining detailed signals for `14 days` while preserving aggregated decision counts or partitioning by day if on PostgreSQL.
- `trades`, `orders`, and `daily_pnl_rollups` are retained indefinitely for full tax/audit/analytics history.
- For SQLite local development, `JSONB` maps seamlessly via SQLAlchemy `JSON` type and `BIGSERIAL`/`SERIAL` map to `INTEGER PRIMARY KEY AUTOINCREMENT`.
