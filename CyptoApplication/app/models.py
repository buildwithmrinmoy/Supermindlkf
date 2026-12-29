from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    mobile: Mapped[Optional[str]] = mapped_column(String(32), unique=True, nullable=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    pin_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    pin_timeout_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=15)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    accounts: Mapped[list["TradingAccount"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class TradingAccount(Base):
    __tablename__ = "trading_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    api_key_masked: Mapped[str] = mapped_column(String(32), nullable=False)
    api_key_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    api_secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    cached_balance_usdt: Mapped[Decimal] = mapped_column(
        Numeric(20, 8), nullable=False, default=Decimal("0.0")
    )
    last_verified_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    user: Mapped["User"] = relationship(back_populates="accounts")
    bot_config: Mapped[Optional["BotConfig"]] = relationship(
        back_populates="account", uselist=False, cascade="all, delete-orphan"
    )
    runtime_state: Mapped[Optional["AccountRuntimeState"]] = relationship(
        back_populates="account", uselist=False, cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("idx_trading_accounts_user_active", "user_id", "is_active"),
    )


class DemoIdentity(Base):
    """Guest identity and ledger lifetime; no alteration of existing users/accounts."""
    __tablename__ = "demo_identities"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("trading_accounts.id", ondelete="CASCADE"), unique=True)
    expires_at_ms: Mapped[int] = mapped_column(BigInteger, index=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)


class NiyamConnectionIdentity(Base):
    """A verified credential pair grants access to exactly one trading connection."""
    __tablename__ = "niyam_connection_identities"
    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("trading_accounts.id", ondelete="CASCADE"), unique=True)
    verified_at: Mapped[int] = mapped_column(BigInteger)


class RevokedSession(Base):
    __tablename__ = "revoked_sessions"
    session_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[int] = mapped_column(BigInteger, index=True)
    reason: Mapped[str] = mapped_column(String(16))


class BotConfig(Base):
    __tablename__ = "bot_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("trading_accounts.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    preset_name: Mapped[str] = mapped_column(
        String(50), nullable=False, default="BALANCED_MOMENTUM"
    )
    symbol: Mapped[str] = mapped_column(String(24), nullable=False, default="BTCINR")
    leverage: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    order_quantity: Mapped[Decimal] = mapped_column(
        Numeric(20, 8), nullable=False, default=Decimal("0.01")
    )
    cooldown_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    max_consecutive_losses: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    exit_mode: Mapped[str] = mapped_column(
        String(24), nullable=False, default="TAKE_PROFIT_ONLY"
    )
    dry_run: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    bot_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    taker_fee_rate: Mapped[Decimal] = mapped_column(
        Numeric(10, 6), nullable=False, default=Decimal("0.001")
    )
    cycle_interval_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    account: Mapped["TradingAccount"] = relationship(back_populates="bot_config")


class AccountRuntimeState(Base):
    __tablename__ = "account_runtime_states"

    account_id: Mapped[int] = mapped_column(
        ForeignKey("trading_accounts.id", ondelete="CASCADE"), primary_key=True
    )
    t_last_close_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    l_consecutive: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_decision: Mapped[str] = mapped_column(String(16), nullable=False, default="HOLD")
    last_reason: Mapped[str] = mapped_column(
        String(64), nullable=False, default="NOT_STARTED"
    )
    last_leverage_synced: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    last_cycle_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    account: Mapped["TradingAccount"] = relationship(back_populates="runtime_state")


class UserPreference(Base):
    """Per-user display settings. Kept in its own table so create_all can add it."""

    __tablename__ = "user_preferences"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class WorkspaceStrategy(Base):
    """Independent strategy settings; legacy account bot configuration stays intact."""

    __tablename__ = "workspace_strategies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("trading_accounts.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    symbol: Mapped[str] = mapped_column(String(24))
    kind: Mapped[str] = mapped_column(String(16))
    settings: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    dry_run: Mapped[bool] = mapped_column(Boolean, default=True)
    anchor_price: Mapped[Optional[Decimal]] = mapped_column(Numeric(24, 8), nullable=True)
    anchor_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    next_due_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    entry_count: Mapped[int] = mapped_column(Integer, default=0)
    losses: Mapped[int] = mapped_column(Integer, default=0)
    last_closed_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    last_entry_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    last_close_price: Mapped[Optional[Decimal]] = mapped_column(Numeric(24, 8), nullable=True)
    basket_exit: Mapped[bool] = mapped_column(Boolean, default=False)
    trade_id: Mapped[Optional[int]] = mapped_column(ForeignKey("trades.id", ondelete="SET NULL"), nullable=True)
    last_status: Mapped[str] = mapped_column(String(32), default="DRAFT")
    last_reason: Mapped[str] = mapped_column(String(300), default="Saved. Review the entry rule before starting.")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class WorkspaceExecution(Base):
    """A durable intent is committed before sending any order. Never retry an unknown intent."""

    __tablename__ = "workspace_executions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_id: Mapped[int] = mapped_column(ForeignKey("workspace_strategies.id", ondelete="CASCADE"), index=True)
    slot: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(String(300))
    revision: Mapped[int] = mapped_column(Integer)
    trade_id: Mapped[Optional[int]] = mapped_column(ForeignKey("trades.id", ondelete="SET NULL"), nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    __table_args__ = (UniqueConstraint("strategy_id", "slot", name="uq_workspace_strategy_slot"),)


class WorkspacePosition(Base):
    __tablename__ = "workspace_positions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_id: Mapped[int] = mapped_column(ForeignKey("workspace_strategies.id", ondelete="CASCADE"), index=True)
    trade_id: Mapped[int] = mapped_column(ForeignKey("trades.id", ondelete="CASCADE"), unique=True)
    peak_price: Mapped[Decimal] = mapped_column(Numeric(24, 8))


class StrategySignal(Base):
    __tablename__ = "strategy_signals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("trading_accounts.id", ondelete="CASCADE"), nullable=False
    )
    symbol: Mapped[str] = mapped_column(String(24), nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(String(64), nullable=False)
    s_long: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    s_short: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    block_long: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    block_short: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    price: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    ema_9: Mapped[Optional[Decimal]] = mapped_column(Numeric(20, 8), nullable=True)
    ema_21: Mapped[Optional[Decimal]] = mapped_column(Numeric(20, 8), nullable=True)
    spread_pct: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 6), nullable=True)
    rsi_14: Mapped[Optional[Decimal]] = mapped_column(Numeric(8, 4), nullable=True)
    range_r: Mapped[Optional[Decimal]] = mapped_column(Numeric(8, 4), nullable=True)
    funding_rate: Mapped[Decimal] = mapped_column(
        Numeric(12, 8), nullable=False, default=Decimal("0")
    )
    timestamp_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)

    __table_args__ = (
        Index("idx_signals_acct_time", "account_id", "timestamp_ms"),
        Index("idx_signals_reason", "account_id", "decision", "reason"),
    )


class Trade(Base):
    __tablename__ = "trades"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("trading_accounts.id", ondelete="CASCADE"), nullable=False
    )
    exchange_position_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    symbol: Mapped[str] = mapped_column(String(24), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)  # LONG | SHORT
    quantity: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    entry_price: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    exit_price: Mapped[Optional[Decimal]] = mapped_column(Numeric(20, 8), nullable=True)
    margin_used: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    leverage: Mapped[int] = mapped_column(Integer, nullable=False)
    fee_entry: Mapped[Decimal] = mapped_column(
        Numeric(20, 8), nullable=False, default=Decimal("0")
    )
    fee_exit: Mapped[Decimal] = mapped_column(
        Numeric(20, 8), nullable=False, default=Decimal("0")
    )
    pnl_realized: Mapped[Optional[Decimal]] = mapped_column(Numeric(20, 8), nullable=True)
    pnl_net: Mapped[Optional[Decimal]] = mapped_column(Numeric(20, 8), nullable=True)
    roe_pct: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 4), nullable=True)
    exit_reason: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="OPEN")
    is_dry_run: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    opened_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    closed_at_ms: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)

    __table_args__ = (
        Index("idx_trades_acct_status", "account_id", "status"),
        Index(
            "idx_trades_closed_analytics",
            "account_id",
            "status",
            "is_dry_run",
            "closed_at_ms",
        ),
        Index("idx_trades_symbol_analytics", "symbol", "status", "closed_at_ms"),
    )


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("trading_accounts.id", ondelete="CASCADE"), nullable=False
    )
    trade_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("trades.id", ondelete="SET NULL"), nullable=True
    )
    exchange_order_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    symbol: Mapped[str] = mapped_column(String(24), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)  # BUY | SELL
    order_type: Mapped[str] = mapped_column(String(24), nullable=False, default="MARKET")
    reduce_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    fill_price: Mapped[Optional[Decimal]] = mapped_column(Numeric(20, 8), nullable=True)
    fee_paid: Mapped[Decimal] = mapped_column(
        Numeric(20, 8), nullable=False, default=Decimal("0")
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    is_dry_run: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    raw_response: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    created_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)

    __table_args__ = (Index("idx_orders_account_time", "account_id", "created_at_ms"),)


class DailyPnlRollup(Base):
    __tablename__ = "daily_pnl_rollups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("trading_accounts.id", ondelete="CASCADE"), nullable=False
    )
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    symbol: Mapped[str] = mapped_column(String(24), nullable=False)
    is_dry_run: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    total_trades: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    win_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    loss_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    gross_pnl: Mapped[Decimal] = mapped_column(
        Numeric(20, 8), nullable=False, default=Decimal("0")
    )
    total_fees: Mapped[Decimal] = mapped_column(
        Numeric(20, 8), nullable=False, default=Decimal("0")
    )
    net_pnl: Mapped[Decimal] = mapped_column(
        Numeric(20, 8), nullable=False, default=Decimal("0")
    )

    __table_args__ = (
        UniqueConstraint(
            "account_id",
            "trade_date",
            "symbol",
            "is_dry_run",
            name="uq_daily_rollup_acct_date_sym_mode",
        ),
        Index("idx_rollups_date_acct", "trade_date", "account_id"),
    )
