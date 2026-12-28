import asyncio
import logging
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
from app.models import (
    AccountRuntimeState,
    BotConfig,
    StrategySignal,
    Trade,
    TradingAccount,
    User,
)
from app.schemas import BotConfigUpdateRequest, ManualOrderRequest
from app.security import decrypt_api_credential
from app.services.manual_order import prepare_manual_order
from app.services.niyam_client import position_symbol
from app.services.presets import PRESET_BY_ID, STRATEGY_PRESETS
from app.services.redis_cache import redis_cache
from app.services.signal_explainer import reason_text
from app.services.scheduler import bot_scheduler
from app.services.trading_errors import EXCHANGE_FAILURES, to_http_error

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/bot", tags=["bot"])

ACCOUNT_BUSY = "Another order or bot cycle is running on this account. Try again in a few seconds."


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

    symbol = payload.symbol.upper().strip()
    spec = await bot_scheduler.contracts.get(symbol)
    if spec is None and await bot_scheduler.contracts.ensure_loaded():
        raise HTTPException(status_code=400, detail=f"{symbol} is not listed on Niyam.")
    if spec is None:
        raise HTTPException(
            status_code=503,
            detail="Niyam's trading limits are unavailable, so settings cannot be checked. Try again shortly.",
        )
    if payload.leverage > spec.max_leverage:
        raise HTTPException(
            status_code=400,
            detail=f"{symbol} allows up to {spec.max_leverage}x leverage on Niyam.",
        )

    cfg = acct.bot_config
    from app.services.demo import assert_execution_mode
    await assert_execution_mode(db, acct.id, live=not payload.dry_run)
    going_live = not payload.dry_run and (cfg is None or cfg.dry_run)
    if going_live and not payload.confirm_live:
        raise HTTPException(
            status_code=400,
            detail="Switching from Dry-Run to Live needs your confirmation.",
        )
    if cfg is None:
        cfg = BotConfig(account_id=acct.id)
        db.add(cfg)
    elif cfg.bot_enabled and cfg.symbol != symbol:
        # The bot only tracks its configured symbol, so an open trade would be orphaned.
        tracked = await db.scalar(
            select(Trade.id).where(
                Trade.account_id == acct.id,
                Trade.symbol == cfg.symbol,
                Trade.status == "OPEN",
            ).limit(1)
        )
        if tracked is not None:
            raise HTTPException(
                status_code=409,
                detail=f"The bot is managing an open {cfg.symbol} position. Close it before switching to {symbol}.",
            )

    cfg.preset_name = payload.preset_name or cfg.preset_name
    if payload.preset_name and payload.preset_name in PRESET_BY_ID:
        cfg.preset_name = payload.preset_name
    cfg.symbol = symbol
    cfg.leverage = payload.leverage
    cfg.order_quantity = Decimal(str(payload.order_quantity))
    cfg.cooldown_seconds = payload.cooldown_seconds
    cfg.max_consecutive_losses = payload.max_consecutive_losses
    cfg.exit_mode = payload.exit_mode
    cfg.dry_run = payload.dry_run
    if payload.bot_enabled is not None:
        cfg.bot_enabled = payload.bot_enabled
    cfg.taker_fee_rate = Decimal(str(spec.taker_fee_rate))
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
    if not acct.bot_config.dry_run:
        from app.services.balances import entry_funds
        try:
            await entry_funds(db, acct, False, bot_scheduler.niyam, await bot_scheduler.market.get_usd_inr_rate())
        except EXCHANGE_FAILURES as exc:
            raise to_http_error(exc) from exc
    acct.bot_config.bot_enabled = True
    from app.services.workspace_engine import ensure_indicator_available
    await ensure_indicator_available(db, acct.id, acct.bot_config.symbol)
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
    if payload.action == "START_ALL":
        from app.services.workspace_engine import ensure_indicator_available
        for acct in accts:
            if acct.bot_config:
                await ensure_indicator_available(db, acct.id, acct.bot_config.symbol)
                from app.services.demo import assert_execution_mode
                await assert_execution_mode(db, acct.id, live=not acct.bot_config.dry_run)
                if not acct.bot_config.dry_run:
                    from app.services.balances import entry_funds
                    try:
                        await entry_funds(db, acct, False, bot_scheduler.niyam, await bot_scheduler.market.get_usd_inr_rate())
                    except EXCHANGE_FAILURES as exc:
                        raise to_http_error(exc) from exc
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
    owned = await db.scalar(
        select(TradingAccount.id).where(
            TradingAccount.id == account_id, TradingAccount.user_id == user.id
        )
    )
    if owned is None:
        raise HTTPException(status_code=404, detail="Account not found")
    if not await redis_cache.acquire_account_lock(account_id):
        raise HTTPException(status_code=409, detail=ACCOUNT_BUSY)
    try:
        return await _run_cycle_locked(account_id, db)
    except EXCHANGE_FAILURES as exc:
        logger.warning("Manual cycle failed for account %s: %r", account_id, exc)
        raise to_http_error(exc, "cycle") from exc
    finally:
        await redis_cache.release_account_lock(account_id)


async def _run_cycle_locked(account_id: int, db: AsyncSession) -> dict:
    acct = (
        await db.execute(
            select(TradingAccount)
            .options(
                selectinload(TradingAccount.bot_config),
                selectinload(TradingAccount.runtime_state),
            )
            .where(TradingAccount.id == account_id)
        )
    ).scalar_one()
    if not acct.bot_config:
        raise HTTPException(status_code=404, detail="Account not found")

    from app.services.demo import assert_execution_mode
    await assert_execution_mode(db, acct.id, live=not acct.bot_config.dry_run)
    from app.services.workspace_engine import ensure_indicator_available
    await ensure_indicator_available(db, acct.id, acct.bot_config.symbol)
    if acct.runtime_state is None:
        acct.runtime_state = AccountRuntimeState(account_id=acct.id)
        db.add(acct.runtime_state)
        await db.flush()

    sym = acct.bot_config.symbol
    _, ticker = await asyncio.gather(
        bot_scheduler.market.get_klines_cached(sym),
        bot_scheduler.market.get_ticker_cached(sym),
    )
    res = await run_account_cycle(
        db=db,
        niyam=bot_scheduler.niyam,
        account=acct,
        config=acct.bot_config,
        runtime=acct.runtime_state,
        prices=await redis_cache.get_price_samples(sym),
        ticker=ticker,
        t_now_ms=int(time.time() * 1000),
        spec=await bot_scheduler.contracts.get(sym),
        usd_inr=await bot_scheduler.market.get_usd_inr_rate(),
    )
    await db.commit()
    return res


@router.post("/order-preview")
async def preview_manual_order(
    payload: ManualOrderRequest,
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    """Margin, fees, limits and any blocking problem. Places nothing."""
    order = await prepare_manual_order(db, bot_scheduler, user.id, payload)
    return order.preview()


@router.post("/manual-order")
async def place_manual_order(
    payload: ManualOrderRequest,
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    owned = await db.scalar(
        select(TradingAccount.id).where(
            TradingAccount.id == payload.account_id, TradingAccount.user_id == user.id
        )
    )
    if owned is None:
        raise HTTPException(status_code=404, detail="Account not found")
    # Same lock as the bot, so the two can never open a position together.
    if not await redis_cache.acquire_account_lock(payload.account_id):
        raise HTTPException(status_code=409, detail=ACCOUNT_BUSY)
    try:
        return await _place_locked(payload, user, db)
    finally:
        await redis_cache.release_account_lock(payload.account_id)


async def _place_locked(payload: ManualOrderRequest, user: User, db: AsyncSession) -> dict:
    order = await prepare_manual_order(db, bot_scheduler, user.id, payload)
    if order.problem:
        raise HTTPException(status_code=order.problem_status, detail=order.problem)
    acct = order.account
    if payload.expect_dry_run is not None and payload.expect_dry_run != acct.bot_config.dry_run:
        raise HTTPException(
            status_code=409,
            detail="The Live / Dry-Run mode changed since you opened this order. Review it again.",
        )

    try:
        if not acct.bot_config.dry_run:
            live = await bot_scheduler.niyam.get_open_positions(
                decrypt_api_credential(acct.api_key_encrypted),
                decrypt_api_credential(acct.api_secret_encrypted),
            )
            if any(position_symbol(p) == order.symbol for p in live):
                raise HTTPException(
                    status_code=409,
                    detail=f"Niyam already shows an open {order.symbol} position on this account.",
                )

        rt = acct.runtime_state
        if rt is None:
            rt = AccountRuntimeState(account_id=acct.id)
            db.add(rt)
            await db.flush()
        trade = await open_trade_position(
            db=db,
            niyam=bot_scheduler.niyam,
            account=acct,
            config=acct.bot_config,
            runtime=rt,
            symbol=order.symbol,
            side=payload.side,
            quantity=order.quantity,
            entry_price=order.mark_price,
            leverage=order.leverage,
            t_now_ms=int(time.time() * 1000),
            spec=order.spec,
        )
    except EXCHANGE_FAILURES as exc:
        logger.warning("Manual order failed for account %s: %r", payload.account_id, exc)
        raise to_http_error(exc) from exc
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
                "reason_text": reason_text(s.reason),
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
