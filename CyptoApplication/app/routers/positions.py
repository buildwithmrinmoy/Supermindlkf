import asyncio
import logging
import time
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.dependencies import require_pin_unlocked
from app.engine.executor import close_trade_position, compute_stage3_metrics
from app.engine.risk_guards import estimate_liquidation_price
from app.engine.strategy import compute_ema_series
from app.models import AccountRuntimeState, Trade, TradingAccount, User
from app.routers.bot import ACCOUNT_BUSY
from app.schemas import ClosePositionRequest
from app.services.analytics import compute_analytics_overview
from app.services.currency import quote_currency, quote_to_inr
from app.services.niyam_client import NiyamAPIError
from app.services.redis_cache import redis_cache
from app.services.scheduler import bot_scheduler
from app.services.signal_explainer import market_signal
from app.services.trading_errors import EXCHANGE_FAILURES, to_http_error

router = APIRouter(prefix="/api", tags=["positions-dashboard"])
logger = logging.getLogger(__name__)


async def _position_view(t: Trade, usd_inr: Optional[float]) -> dict:
    """One open trade with money in INR. Prices stay in the contract's own currency.

    Money fields are None when a USDT trade cannot be converted right now.
    """
    try:
        # The market snapshot covers every scrip, so this costs no extra exchange call.
        ticker = (await bot_scheduler.market.get_watchlist_cached([t.symbol]))[t.symbol]
        mark = float(ticker["markPrice"])
    except Exception as exc:
        logger.warning("No live price for open trade %s (%s): %s", t.id, t.symbol, exc)
        mark = None
    rate = quote_to_inr(t.symbol, usd_inr)
    margin = float(t.margin_used)
    view = {
        "trade_id": t.id,
        "symbol": t.symbol,
        "side": t.side,
        "currency": quote_currency(t.symbol),
        "quantity": float(t.quantity),
        "entry_price": float(t.entry_price),
        "mark_price": mark,
        "liquidation_price_est": estimate_liquidation_price(
            t.side,
            float(t.entry_price),
            t.leverage,
            await bot_scheduler.contracts.get(t.symbol),
        ),
        "margin_used": round(margin * rate, 2) if rate else None,
        "leverage": t.leverage,
        "pnl_unrealized": None,
        "roe_pct": None,
        "f_paid": None,
        "f_threshold": None,
        "pnl_net_est": None,
        "fee_hurdle_progress_pct": None,
        "is_dry_run": t.is_dry_run,
        "opened_at_ms": t.opened_at_ms,
    }
    if mark is None or rate is None:
        return view
    m = compute_stage3_metrics(
        side=t.side,
        entry_price=float(t.entry_price),
        mark_price=mark,
        quantity=float(t.quantity),
        margin_used=margin,
        fallback_fee_paid=float(t.fee_entry),
    )
    progress = m.pnl_unrealized / m.f_threshold * 100.0 if m.f_threshold > 0 else 0.0
    view.update(
        pnl_unrealized=round(m.pnl_unrealized * rate, 4),
        roe_pct=round(m.roe_pct, 2),
        f_paid=round(m.f_paid * rate, 4),
        f_threshold=round(m.f_threshold * rate, 4),
        pnl_net_est=round(m.pnl_net_est * rate, 4),
        fee_hurdle_progress_pct=round(min(100.0, max(0.0, progress)), 1),
    )
    return view


@router.get("/dashboard/summary")
async def get_dashboard_summary(
    account_id: Optional[int] = None,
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
            .order_by(TradingAccount.id.asc())
        )
    ).scalars().all()
    if not accts:
        raise HTTPException(status_code=404, detail="No accounts found")

    if account_id is not None:
        active_acct = next((a for a in accts if a.id == account_id), None)
        if not active_acct:
            raise HTTPException(status_code=404, detail="Account not found")
    else:
        active_acct = accts[0]
    cfg = active_acct.bot_config
    rt = active_acct.runtime_state
    symbol = cfg.symbol if cfg else "BTCINR"

    try:
        klines, ticker = await asyncio.gather(
            bot_scheduler.market.get_klines_cached(symbol),
            bot_scheduler.market.get_ticker_cached(symbol),
        )
    except NiyamAPIError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=exc.message) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Live market data unavailable: {exc}",
        ) from exc

    spec = await bot_scheduler.contracts.get(symbol)
    prices = await redis_cache.get_price_samples(symbol)
    if len(prices) < 21 and klines:
        prices = [c["close"] for c in klines]

    closes = [c["close"] for c in klines]
    ema9_series = compute_ema_series(closes, 9)
    ema21_series = compute_ema_series(closes, 21)
    klines_payload = {
        "symbol": symbol,
        "currency": quote_currency(symbol),
        "interval": "1m",
        "candles": klines,
        "ema_9": [
            {"time": klines[i]["time"], "value": round(ema9_series[i], 4)}
            for i in range(len(klines))
            if ema9_series[i] is not None
        ],
        "ema_21": [
            {"time": klines[i]["time"], "value": round(ema21_series[i], 4)}
            for i in range(len(klines))
            if ema21_series[i] is not None
        ],
    }

    open_trades = (
        await db.execute(
            select(Trade).where(
                Trade.account_id == active_acct.id,
                Trade.status == "OPEN",
            )
        )
    ).scalars().all()

    usd_inr = await bot_scheduler.market.get_usd_inr_rate()
    open_positions_out = [await _position_view(t, usd_inr) for t in open_trades]
    # The balance belongs to the active mode, so only that mode's margin reduces it.
    is_dry_run = cfg.dry_run if cfg else True
    mode_positions = [p for p in open_positions_out if p["is_dry_run"] == is_dry_run]
    total_margin_used = sum(p["margin_used"] or 0.0 for p in mode_positions)
    total_unrealized = sum(p["pnl_unrealized"] or 0.0 for p in mode_positions)
    unpriced_positions = sum(1 for p in mode_positions if p["pnl_unrealized"] is None)
    allocation_by_symbol: dict[str, float] = {}
    for p in mode_positions:
        if p["margin_used"] is not None:
            allocation_by_symbol[p["symbol"]] = (
                allocation_by_symbol.get(p["symbol"], 0.0) + p["margin_used"]
            )

    avail_bal = float(active_acct.cached_balance_usdt)
    free_inr = avail_bal - total_margin_used  # may be negative: the UI shows that in red
    balance_problem = None
    if not is_dry_run:
        from app.services.balances import fetch_live_balance, LiveBalanceUnavailable
        try:
            snapshot = await fetch_live_balance(active_acct, bot_scheduler.niyam)
            avail_bal, free_inr = snapshot.equity_inr, snapshot.available_inr
        except LiveBalanceUnavailable as exc:
            avail_bal, free_inr, balance_problem = None, None, str(exc)
    allocation_slices = ([] if free_inr is None else [{"label": "Available INR", "value": round(max(0.0, free_inr), 2)}]) + [
        {
            "label": f"{sym} (in ₹)" if quote_currency(sym) == "USDT" else sym,
            "value": round(val, 2),
        }
        for sym, val in allocation_by_symbol.items()
    ]

    # 7D analytics preview for the Dashboard Bar Graph widget
    analytics_7d = await compute_analytics_overview(
        db=db, user_id=user.id, account_id=active_acct.id, period="7D", usd_inr=usd_inr
    )

    cooldown_remaining = 0
    if rt and rt.t_last_close_ms > 0 and cfg:
        elapsed = (int(time.time() * 1000) - rt.t_last_close_ms) / 1000.0
        cooldown_remaining = max(0, int(cfg.cooldown_seconds - elapsed))

    return {
        "active_account": {
            "id": active_acct.id,
            "label": active_acct.label,
            "api_key_masked": active_acct.api_key_masked,
            "balance_usdt": round(avail_bal, 2) if avail_bal is not None else None,
            "balance_problem": balance_problem,
            "allocated_margin": round(total_margin_used, 2),
            "unrealized_pnl": round(total_unrealized, 2),
            "free_margin": round(free_inr, 2) if free_inr is not None else None,
            "unpriced_positions": unpriced_positions,
            "bot_enabled": cfg.bot_enabled if cfg else False,
            "dry_run": cfg.dry_run if cfg else True,
            "symbol": symbol,
            "leverage": cfg.leverage if cfg else 5,
            "order_quantity": float(cfg.order_quantity) if cfg else 0.01,
            "cooldown_seconds": cfg.cooldown_seconds if cfg else 30,
            "cooldown_remaining": cooldown_remaining,
            "max_consecutive_losses": cfg.max_consecutive_losses if cfg else 3,
            "l_consecutive": rt.l_consecutive if rt else 0,
            "exit_mode": cfg.exit_mode if cfg else "TAKE_PROFIT_ONLY",
            "preset_name": cfg.preset_name if cfg else "BALANCED_MOMENTUM",
        },
        "ticker": ticker,
        "usd_inr": usd_inr,
        "contract": spec.to_public_dict() if spec else None,
        "klines": klines_payload,
        "stage1": market_signal(symbol, prices, ticker),
        "open_positions": open_positions_out,
        "allocation_slices": allocation_slices,
        "daily_pnl_7d": analytics_7d["daily_pnl_bars"],
        "kpis_7d": analytics_7d["kpis"],
    }


@router.get("/positions/open")
async def list_open_positions(
    account_id: Optional[int] = None,
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    accts = (
        await db.execute(
            select(TradingAccount).where(TradingAccount.user_id == user.id)
        )
    ).scalars().all()
    acct_map = {a.id: a for a in accts}
    target_ids = [account_id] if account_id and account_id in acct_map else list(acct_map.keys())
    if not target_ids:
        return {"positions": []}

    open_trades = (
        await db.execute(
            select(Trade).where(
                Trade.account_id.in_(target_ids),
                Trade.status == "OPEN",
            )
        )
    ).scalars().all()

    usd_inr = await bot_scheduler.market.get_usd_inr_rate()
    return {
        "positions": [
            {
                **await _position_view(t, usd_inr),
                "account_id": t.account_id,
                "account_label": acct_map[t.account_id].label,
            }
            for t in open_trades
        ]
    }


@router.post("/positions/close")
async def manual_close_position(
    payload: ClosePositionRequest,
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    if not payload.trade_id and not payload.symbol:
        raise HTTPException(status_code=400, detail="Choose a position to close")
    owned = await db.scalar(
        select(TradingAccount.id).where(
            TradingAccount.id == payload.account_id, TradingAccount.user_id == user.id
        )
    )
    if owned is None:
        raise HTTPException(status_code=404, detail="Account not found")
    if not await redis_cache.acquire_account_lock(payload.account_id):
        raise HTTPException(status_code=409, detail=ACCOUNT_BUSY)
    try:
        return await _close_locked(payload, db)
    except EXCHANGE_FAILURES as exc:
        logger.warning("Close failed for account %s: %r", payload.account_id, exc)
        raise to_http_error(exc, "close order") from exc
    finally:
        await redis_cache.release_account_lock(payload.account_id)


async def _close_locked(payload: ClosePositionRequest, db: AsyncSession) -> dict:
    acct = (
        await db.execute(
            select(TradingAccount)
            .options(
                selectinload(TradingAccount.bot_config),
                selectinload(TradingAccount.runtime_state),
            )
            .where(TradingAccount.id == payload.account_id)
        )
    ).scalar_one()
    if not acct.bot_config:
        raise HTTPException(status_code=404, detail="Account not found")

    filters = [Trade.account_id == acct.id, Trade.status == "OPEN"]
    if payload.trade_id:
        filters.append(Trade.id == payload.trade_id)
    else:
        filters.append(Trade.symbol == payload.symbol.upper())

    trade = (await db.execute(select(Trade).where(and_(*filters)))).scalars().first()
    if not trade:
        raise HTTPException(status_code=404, detail="Open position not found")

    from app.models import WorkspacePosition, WorkspaceStrategy, WorkspaceExecution
    from app.services.strategy_settings import StrategySettings
    from app.services.workspace_engine import execute_intent, uncertain_account, next_exit_slot
    position = await db.scalar(select(WorkspacePosition).where(WorkspacePosition.trade_id == trade.id))
    if position:
        if await uncertain_account(db, acct.id):
            raise HTTPException(409, "An order outcome needs review. Check exchange positions and fills before submitting another close.")
        strategy = await db.get(WorkspaceStrategy, position.strategy_id)
        slot = await next_exit_slot(db, strategy.id, trade.id)
        if not slot:
            raise HTTPException(409, "This exit was already submitted. Refresh positions before continuing.")
        ticker = await bot_scheduler.market.get_ticker_cached(trade.symbol)
        spec = await bot_scheduler.contracts.get(trade.symbol)
        if not spec:
            raise HTTPException(503, "Contract details unavailable. Try again shortly.")
        await execute_intent(db, bot_scheduler, acct, strategy, StrategySettings(**strategy.settings), spec,
            Decimal(str(ticker["markPrice"])), int(time.time() * 1000), slot, trade)
        await db.refresh(trade)
        if trade.status != "CLOSED":
            raise HTTPException(409, "The close needs exchange review. Automatic retries are paused.")
        return {"status": "closed", "trade_id": trade.id, "pnl_realized": float(trade.pnl_realized or 0),
            "pnl_net": float(trade.pnl_net or 0), "l_consecutive": strategy.losses}

    ticker = await bot_scheduler.market.get_ticker_cached(trade.symbol)
    rt = acct.runtime_state
    if rt is None:
        rt = AccountRuntimeState(account_id=acct.id)
        db.add(rt)
        await db.flush()

    closed = await close_trade_position(
        db=db,
        niyam=bot_scheduler.niyam,
        account=acct,
        config=acct.bot_config,
        runtime=rt,
        trade=trade,
        exit_price=float(ticker["markPrice"]),
        exit_reason="MANUAL_CLOSE",
        t_now_ms=int(time.time() * 1000),
        spec=await bot_scheduler.contracts.get(trade.symbol),
        usd_inr=await bot_scheduler.market.get_usd_inr_rate(),
    )
    await db.commit()
    return {
        "status": "closed",
        "trade_id": closed.id,
        "pnl_realized": float(closed.pnl_realized or 0),
        "pnl_net": float(closed.pnl_net or 0),
        "l_consecutive": rt.l_consecutive,
    }
