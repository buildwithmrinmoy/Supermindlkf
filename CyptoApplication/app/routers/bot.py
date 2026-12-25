import asyncio
from decimal import Decimal
import time
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.dependencies import require_pin_unlocked
from app.engine.executor import open_trade_position, run_account_cycle
from app.engine.risk_guards import round_quantity_to_step
from app.models import (
    AccountRuntimeState,
    BotConfig,
    StrategySignal,
    Trade,
    TradingAccount,
    User,
)
from app.schemas import BotConfigUpdateRequest, ManualOrderRequest
from app.services.presets import PRESET_BY_ID, STRATEGY_PRESETS
from app.services.redis_cache import redis_cache
from app.services.scheduler import bot_scheduler

router = APIRouter(prefix="/api/bot", tags=["bot"])


class BulkBotActionRequest(BaseModel):
    action: Literal["START_ALL", "STOP_ALL", "FORCE_DRY_RUN", "RESET_CIRCUIT_BREAKERS"]


@router.get("/presets")
async def list_presets(_: User = Depends(require_pin_unlocked)):
    return {"presets": STRATEGY_PRESETS}


@router.put("/{account_id}/config")
async def update_bot_config(
    account_id: int,
    payload: BotConfigUpdateRequest,
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(TradingAccount)
        .options(selectinload(TradingAccount.bot_config))
        .where(TradingAccount.id == account_id, TradingAccount.user_id == user.id)
    )
    acct = (await db.execute(stmt)).scalar_one_or_none()
    if not acct:
        raise HTTPException(status_code=404, detail="Account not found")

    cfg = acct.bot_config
    if cfg is None:
        cfg = BotConfig(account_id=acct.id)
        db.add(cfg)

    cfg.preset_name = payload.preset_name or cfg.preset_name
    if payload.preset_name and payload.preset_name in PRESET_BY_ID:
        cfg.preset_name = payload.preset_name
    cfg.symbol = payload.symbol.upper().strip()
    cfg.leverage = payload.leverage
    cfg.order_quantity = Decimal(str(payload.order_quantity))
    cfg.cooldown_seconds = payload.cooldown_seconds
    cfg.max_consecutive_losses = payload.max_consecutive_losses
    cfg.exit_mode = payload.exit_mode
    cfg.dry_run = payload.dry_run
    if payload.bot_enabled is not None:
        cfg.bot_enabled = payload.bot_enabled
    cfg.taker_fee_rate = Decimal(str(payload.taker_fee_rate))
    cfg.cycle_interval_seconds = payload.cycle_interval_seconds

    await db.commit()
    return {
        "status": "updated",
        "account_id": acct.id,
        "bot_enabled": cfg.bot_enabled,
        "dry_run": cfg.dry_run,
    }


@router.post("/{account_id}/start")
async def start_bot(
    account_id: int,
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    acct = (
        await db.execute(
            select(TradingAccount)
            .options(selectinload(TradingAccount.bot_config))
            .where(TradingAccount.id == account_id, TradingAccount.user_id == user.id)
        )
    ).scalar_one_or_none()
    if not acct or not acct.bot_config:
        raise HTTPException(status_code=404, detail="Account or config not found")
    acct.bot_config.bot_enabled = True
    await db.commit()
    return {"account_id": account_id, "bot_enabled": True}


@router.post("/{account_id}/stop")
async def stop_bot(
    account_id: int,
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    acct = (
        await db.execute(
            select(TradingAccount)
            .options(selectinload(TradingAccount.bot_config))
            .where(TradingAccount.id == account_id, TradingAccount.user_id == user.id)
        )
    ).scalar_one_or_none()
    if not acct or not acct.bot_config:
        raise HTTPException(status_code=404, detail="Account or config not found")
    acct.bot_config.bot_enabled = False
    await db.commit()
    return {"account_id": account_id, "bot_enabled": False}


@router.post("/{account_id}/reset-circuit-breaker")
async def reset_circuit_breaker(
    account_id: int,
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    acct = (
        await db.execute(
            select(TradingAccount)
            .options(selectinload(TradingAccount.runtime_state))
            .where(TradingAccount.id == account_id, TradingAccount.user_id == user.id)
        )
    ).scalar_one_or_none()
    if not acct or not acct.runtime_state:
        raise HTTPException(status_code=404, detail="Account not found")
    acct.runtime_state.l_consecutive = 0
    await db.commit()
    return {"account_id": account_id, "l_consecutive": 0}


@router.post("/bulk-action")
async def bulk_bot_action(
    payload: BulkBotActionRequest,
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    accts = (
        await db.execute(
            select(TradingAccount)
            .options(
                selectinload(TradingAccount.bot_config),
                selectinload(TradingAccount.runtime_state),
            )
            .where(TradingAccount.user_id == user.id)
        )
    ).scalars().all()
    affected = 0
    for acct in accts:
        if payload.action == "START_ALL" and acct.bot_config:
            acct.bot_config.bot_enabled = True
            affected += 1
        elif payload.action == "STOP_ALL" and acct.bot_config:
            acct.bot_config.bot_enabled = False
            affected += 1
        elif payload.action == "FORCE_DRY_RUN" and acct.bot_config:
            acct.bot_config.dry_run = True
            affected += 1
        elif payload.action == "RESET_CIRCUIT_BREAKERS" and acct.runtime_state:
            acct.runtime_state.l_consecutive = 0
            affected += 1
    await db.commit()
    return {"action": payload.action, "affected": affected}


@router.post("/{account_id}/run-once")
async def run_single_cycle_now(
    account_id: int,
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    acct = (
        await db.execute(
            select(TradingAccount)
            .options(
                selectinload(TradingAccount.bot_config),
                selectinload(TradingAccount.runtime_state),
            )
            .where(TradingAccount.id == account_id, TradingAccount.user_id == user.id)
        )
    ).scalar_one_or_none()
    if not acct or not acct.bot_config:
        raise HTTPException(status_code=404, detail="Account not found")

    if acct.runtime_state is None:
        acct.runtime_state = AccountRuntimeState(account_id=acct.id)
        db.add(acct.runtime_state)
        await db.flush()

    sym = acct.bot_config.symbol
    _, ticker = await asyncio.gather(
        bot_scheduler.market.get_klines_cached(sym),
        bot_scheduler.market.get_ticker_cached(sym),
    )
    prices = await redis_cache.get_price_samples(sym)
    t_now_ms = int(time.time() * 1000)

    res = await run_account_cycle(
        db=db,
        niyam=bot_scheduler.niyam,
        account=acct,
        config=acct.bot_config,
        runtime=acct.runtime_state,
        prices=prices,
        ticker=ticker,
        t_now_ms=t_now_ms,
    )
    await db.commit()
    return res


@router.post("/manual-order")
async def place_manual_order(
    payload: ManualOrderRequest,
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    acct = (
        await db.execute(
            select(TradingAccount)
            .options(
                selectinload(TradingAccount.bot_config),
                selectinload(TradingAccount.runtime_state),
            )
            .where(
                TradingAccount.id == payload.account_id,
                TradingAccount.user_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if not acct or not acct.bot_config:
        raise HTTPException(status_code=404, detail="Account not found")

    open_existing = (
        await db.execute(
            select(Trade).where(
                Trade.account_id == acct.id,
                Trade.symbol == payload.symbol.upper(),
                Trade.status == "OPEN",
            )
        )
    ).scalar_one_or_none()
    if open_existing:
        raise HTTPException(
            status_code=409,
            detail=f"Single Position Rule: Open {open_existing.side} position already exists for {payload.symbol}",
        )

    sym = payload.symbol.upper()
    qty = round_quantity_to_step(sym, payload.quantity)
    if qty <= 0:
        raise HTTPException(status_code=400, detail="Quantity below contract minimum step size")

    ticker = await bot_scheduler.market.get_ticker_cached(sym)
    mark = float(ticker.get("markPrice") or 0)
    if mark <= 0:
        raise HTTPException(status_code=503, detail="Market price unavailable")

    rt = acct.runtime_state or AccountRuntimeState(account_id=acct.id)
    if acct.runtime_state is None:
        db.add(rt)
        await db.flush()

    trade = await open_trade_position(
        db=db,
        niyam=bot_scheduler.niyam,
        account=acct,
        config=acct.bot_config,
        runtime=rt,
        symbol=sym,
        side=payload.side,
        quantity=qty,
        entry_price=mark,
        leverage=payload.leverage or acct.bot_config.leverage,
        t_now_ms=int(time.time() * 1000),
    )
    await db.commit()
    return {
        "status": "opened",
        "trade_id": trade.id,
        "symbol": trade.symbol,
        "side": trade.side,
        "entry_price": float(trade.entry_price),
        "quantity": float(trade.quantity),
        "is_dry_run": trade.is_dry_run,
    }


@router.get("/signals")
async def get_recent_signals(
    account_id: Optional[int] = None,
    limit: int = 50,
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    accts = (
        await db.execute(
            select(TradingAccount).where(TradingAccount.user_id == user.id)
        )
    ).scalars().all()
    acct_map = {a.id: a.label for a in accts}
    target_ids = [account_id] if account_id and account_id in acct_map else list(acct_map.keys())
    if not target_ids:
        return {"signals": []}

    rows = (
        await db.execute(
            select(StrategySignal)
            .where(StrategySignal.account_id.in_(target_ids))
            .order_by(desc(StrategySignal.id))
            .limit(min(limit, 200))
        )
    ).scalars().all()

    return {
        "signals": [
            {
                "id": s.id,
                "account_id": s.account_id,
                "account_label": acct_map.get(s.account_id, ""),
                "symbol": s.symbol,
                "decision": s.decision,
                "reason": s.reason,
                "s_long": s.s_long,
                "s_short": s.s_short,
                "block_long": s.block_long,
                "block_short": s.block_short,
                "price": float(s.price),
                "ema_9": float(s.ema_9) if s.ema_9 is not None else None,
                "ema_21": float(s.ema_21) if s.ema_21 is not None else None,
                "spread_pct": float(s.spread_pct) if s.spread_pct is not None else None,
                "rsi_14": float(s.rsi_14) if s.rsi_14 is not None else None,
                "range_r": float(s.range_r) if s.range_r is not None else None,
                "funding_rate": float(s.funding_rate),
                "timestamp_ms": s.timestamp_ms,
            }
            for s in rows
        ]
    }
