"""Database bootstrap & optional multi-account demo sandbox seeder."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import time

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import (
    AccountRuntimeState,
    BotConfig,
    DailyPnlRollup,
    Order,
    StrategySignal,
    Trade,
    TradingAccount,
    User,
)
from app.security import encrypt_api_credential, hash_secret, mask_api_key
from app.services.presets import STRATEGY_PRESETS


async def bootstrap_initial_data(db: AsyncSession) -> None:
    """Ensure the single internal operator user and at least Account #01 exist."""
    settings = get_settings()
    res = await db.execute(select(func.count(User.id)))
    user_count = res.scalar_one()

    if user_count == 0:
        user = User(
            email=settings.DEFAULT_OPERATOR_EMAIL,
            mobile=settings.DEFAULT_OPERATOR_MOBILE,
            password_hash=hash_secret(settings.DEFAULT_OPERATOR_PASSWORD),
            pin_hash=hash_secret(settings.DEFAULT_OPERATOR_PIN),
            pin_timeout_minutes=settings.PIN_TIMEOUT_MINUTES,
        )
        db.add(user)
        await db.flush()
    else:
        user = (await db.execute(select(User).order_by(User.id.asc()))).scalar_one()

    acct_count = (
        await db.execute(
            select(func.count(TradingAccount.id)).where(TradingAccount.user_id == user.id)
        )
    ).scalar_one()

    if acct_count == 0:
        sample_key = "nk_demo_01_primary_key_9f2a"
        sample_sec = "ns_demo_01_primary_secret_placeholder"
        acct = TradingAccount(
            user_id=user.id,
            label="Account #01 · BTC Momentum",
            api_key_masked=mask_api_key(sample_key),
            api_key_encrypted=encrypt_api_credential(sample_key),
            api_secret_encrypted=encrypt_api_credential(sample_sec),
            is_active=True,
            cached_balance_usdt=Decimal("10000.00"),
        )
        db.add(acct)
        await db.flush()
        db.add(
            BotConfig(
                account_id=acct.id,
                preset_name="BALANCED_MOMENTUM",
                symbol="BTCUSDT",
                leverage=5,
                order_quantity=Decimal("0.01"),
                cooldown_seconds=30,
                max_consecutive_losses=3,
                exit_mode="TAKE_PROFIT_ONLY",
                dry_run=True,
                bot_enabled=False,
            )
        )
        db.add(AccountRuntimeState(account_id=acct.id))

    await db.commit()


async def seed_multi_account_sandbox(db: AsyncSession, user_id: int, target_total: int = 12) -> int:
    """Create up to `target_total` (12-20) dry-run trading accounts & sample closed history
    when the user explicitly requests a sandbox fleet preview.
    """
    existing = (
        await db.execute(
            select(TradingAccount).where(TradingAccount.user_id == user_id)
        )
    ).scalars().all()
    created = 0
    symbols = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"]
    now_ms = int(time.time() * 1000)

    for idx in range(len(existing) + 1, target_total + 1):
        preset = STRATEGY_PRESETS[(idx - 1) % len(STRATEGY_PRESETS)]
        sym = symbols[(idx - 1) % len(symbols)]
        fake_key = f"nk_sandbox_{idx:02d}_dryrun_{idx:04x}"
        fake_sec = f"ns_sandbox_{idx:02d}_secret_{idx:08x}"
        acct = TradingAccount(
            user_id=user_id,
            label=f"Account #{idx:02d} · {sym.replace('USDT', '')} {preset['name'].split()[0]}",
            api_key_masked=mask_api_key(fake_key),
            api_key_encrypted=encrypt_api_credential(fake_key),
            api_secret_encrypted=encrypt_api_credential(fake_sec),
            is_active=True,
            cached_balance_usdt=Decimal(str(10000 + idx * 750)),
        )
        db.add(acct)
        await db.flush()

        db.add(
            BotConfig(
                account_id=acct.id,
                preset_name=preset["id"],
                symbol=sym,
                leverage=preset["leverage"],
                order_quantity=Decimal(str(preset["order_quantity"])),
                cooldown_seconds=preset["cooldown_seconds"],
                max_consecutive_losses=preset["max_consecutive_losses"],
                exit_mode=preset["exit_mode"],
                dry_run=True,
                bot_enabled=False,
            )
        )
        db.add(
            AccountRuntimeState(
                account_id=acct.id,
                last_decision="HOLD",
                last_reason="DEAD_ZONE_EMA_SPREAD",
            )
        )

        # Populate 7-day sample closed trades so Analytics Bar Graphs render meaningfully
        for day_offset in range(6, -1, -1):
            dt = datetime.now(timezone.utc) - timedelta(days=day_offset)
            t_close = int(dt.timestamp() * 1000)
            t_open = t_close - 420000
            win_pattern = ((idx + day_offset) % 3) != 0
            gross = (42.5 + idx * 3.2) if win_pattern else -(18.0 + idx * 1.4)
            fee_e = 2.4
            fee_x = 2.4
            net = gross - (fee_e + fee_x)
            entry_p = 94000.0 if sym == "BTCUSDT" else (3400.0 if sym == "ETHUSDT" else 190.0)
            exit_p = entry_p * (1.0045 if win_pattern else 0.998)
            qty = float(preset["order_quantity"])

            trade = Trade(
                account_id=acct.id,
                exchange_position_id=f"DRY-SBX-{acct.id}-{day_offset}",
                symbol=sym,
                side="LONG" if day_offset % 2 == 0 else "SHORT",
                quantity=Decimal(str(qty)),
                entry_price=Decimal(str(round(entry_p, 4))),
                exit_price=Decimal(str(round(exit_p, 4))),
                margin_used=Decimal("188.00"),
                leverage=preset["leverage"],
                fee_entry=Decimal(str(fee_e)),
                fee_exit=Decimal(str(fee_x)),
                pnl_realized=Decimal(str(round(gross, 4))),
                pnl_net=Decimal(str(round(net, 4))),
                roe_pct=Decimal(str(round((gross / 188.0) * 100.0, 2))),
                exit_reason="TAKE_PROFIT" if win_pattern else "STOP_LOSS",
                status="CLOSED",
                is_dry_run=True,
                opened_at_ms=t_open,
                closed_at_ms=t_close,
            )
            db.add(trade)
            await db.flush()
            db.add(
                Order(
                    account_id=acct.id,
                    trade_id=trade.id,
                    exchange_order_id=f"DRY-ORD-{trade.id}",
                    symbol=sym,
                    side="BUY",
                    order_type="MARKET",
                    reduce_only=False,
                    quantity=Decimal(str(qty)),
                    fill_price=Decimal(str(round(entry_p, 4))),
                    fee_paid=Decimal(str(fee_e)),
                    status="DRY_RUN",
                    is_dry_run=True,
                    created_at_ms=t_open,
                )
            )
            db.add(
                DailyPnlRollup(
                    account_id=acct.id,
                    trade_date=dt.date(),
                    symbol=sym,
                    is_dry_run=True,
                    total_trades=1,
                    win_count=1 if net > 0 else 0,
                    loss_count=0 if net > 0 else 1,
                    gross_pnl=Decimal(str(round(gross, 4))),
                    total_fees=Decimal(str(fee_e + fee_x)),
                    net_pnl=Decimal(str(round(net, 4))),
                )
            )

        # Add a few signal telemetry records for the Decision Distribution bar graph
        for s_idx, (dec, rsn) in enumerate(
            [
                ("HOLD", "DEAD_ZONE_EMA_SPREAD"),
                ("HOLD", "DEAD_ZONE_EMA_SPREAD"),
                ("HOLD", "RSI_EXHAUSTION_BLOCK"),
                ("HOLD", "RANGE_SR_BLOCK"),
                ("LONG", "SIGNAL_CONFIRMED_LONG"),
                ("SHORT", "SIGNAL_CONFIRMED_SHORT"),
            ]
        ):
            db.add(
                StrategySignal(
                    account_id=acct.id,
                    symbol=sym,
                    decision=dec,
                    reason=rsn,
                    s_long=4 if dec == "LONG" else 2,
                    s_short=4 if dec == "SHORT" else 1,
                    block_long=(rsn == "RSI_EXHAUSTION_BLOCK"),
                    block_short=(rsn == "RANGE_SR_BLOCK"),
                    price=Decimal("94210.50"),
                    ema_9=Decimal("94225.10"),
                    ema_21=Decimal("94198.40"),
                    spread_pct=Decimal("0.028"),
                    rsi_14=Decimal("54.2"),
                    range_r=Decimal("0.61"),
                    funding_rate=Decimal("0.0001"),
                    timestamp_ms=now_ms - s_idx * 5000,
                )
            )
        created += 1

    await db.commit()
    return created
