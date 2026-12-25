import asyncio
import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.dependencies import require_pin_unlocked
from app.engine.executor import close_trade_position, compute_stage3_metrics
from app.engine.strategy import compute_ema_series, evaluate_stage1
from app.models import AccountRuntimeState, Trade, TradingAccount, User
from app.schemas import ClosePositionRequest
from app.services.analytics import compute_analytics_overview
from app.services.niyam_client import NiyamAPIError
from app.services.redis_cache import redis_cache
from app.services.scheduler import bot_scheduler

router = APIRouter(prefix="/api", tags=["positions-dashboard"])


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

    prices = await redis_cache.get_price_samples(symbol)
    if len(prices) < 21 and klines:
        prices = [c["close"] for c in klines]

    closes = [c["close"] for c in klines]
    ema9_series = compute_ema_series(closes, 9)
    ema21_series = compute_ema_series(closes, 21)
    klines_payload = {
        "symbol": symbol,
        "currency": "INR" if symbol.upper().endswith("INR") else "USDT",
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

    stage1 = evaluate_stage1(
        symbol=symbol,
        prices=prices,
        high_24h=float(ticker.get("highPrice") or 0) or None,
        low_24h=float(ticker.get("lowPrice") or 0) or None,
        funding_rate=float(ticker.get("fundingRate") or 0.0),
        timestamp_ms=int(time.time() * 1000),
    )

    open_trades = (
        await db.execute(
            select(Trade).where(
                Trade.account_id == active_acct.id,
                Trade.status == "OPEN",
            )
        )
    ).scalars().all()

    open_positions_out = []
    total_margin_used = 0.0
    total_unrealized = 0.0
    allocation_by_symbol: dict[str, float] = {}

    for t in open_trades:
        t_ticker = (
            ticker
            if t.symbol == symbol
            else await bot_scheduler.market.get_ticker_cached(t.symbol)
        )
        mark = float(t_ticker.get("markPrice") or t.entry_price)
        m = compute_stage3_metrics(
            side=t.side,
            entry_price=float(t.entry_price),
            mark_price=mark,
            quantity=float(t.quantity),
            margin_used=float(t.margin_used),
            fallback_fee_paid=float(t.fee_entry),
        )
        margin_val = float(t.margin_used)
        total_margin_used += margin_val
        total_unrealized += m.pnl_unrealized
        allocation_by_symbol[t.symbol] = allocation_by_symbol.get(t.symbol, 0.0) + margin_val
        open_positions_out.append(
            {
                "trade_id": t.id,
                "symbol": t.symbol,
                "side": t.side,
                "quantity": float(t.quantity),
                "entry_price": float(t.entry_price),
                "mark_price": mark,
                "margin_used": margin_val,
                "leverage": t.leverage,
                "pnl_unrealized": round(m.pnl_unrealized, 4),
                "roe_pct": round(m.roe_pct, 2),
                "f_paid": round(m.f_paid, 4),
                "f_threshold": round(m.f_threshold, 4),
                "pnl_net_est": round(m.pnl_net_est, 4),
                "is_dry_run": t.is_dry_run,
                "opened_at_ms": t.opened_at_ms,
            }
        )

    avail_bal = float(active_acct.cached_balance_usdt)
    free_inr = max(0.0, avail_bal - total_margin_used)
    allocation_slices = [{"label": "Available INR", "value": round(free_inr, 2)}] + [
        {"label": sym, "value": round(val, 2)} for sym, val in allocation_by_symbol.items()
    ]

    # 7D analytics preview for the Dashboard Bar Graph widget
    analytics_7d = await compute_analytics_overview(
        db=db, user_id=user.id, account_id=active_acct.id, period="7D"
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
            "balance_usdt": round(avail_bal, 2),
            "allocated_margin": round(total_margin_used, 2),
            "unrealized_pnl": round(total_unrealized, 2),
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
        "klines": klines_payload,
        "stage1": stage1.to_api_dict(),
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

    out = []
    for t in open_trades:
        ticker = await bot_scheduler.market.get_ticker_cached(t.symbol)
        mark = float(ticker.get("markPrice") or t.entry_price)
        m = compute_stage3_metrics(
            side=t.side,
            entry_price=float(t.entry_price),
            mark_price=mark,
            quantity=float(t.quantity),
            margin_used=float(t.margin_used),
            fallback_fee_paid=float(t.fee_entry),
        )
        progress = (
            min(100.0, max(0.0, (m.pnl_unrealized / m.f_threshold) * 100.0))
            if m.f_threshold > 0
            else 0.0
        )
        out.append(
            {
                "trade_id": t.id,
                "account_id": t.account_id,
                "account_label": acct_map[t.account_id].label,
                "symbol": t.symbol,
                "side": t.side,
                "quantity": float(t.quantity),
                "entry_price": float(t.entry_price),
                "mark_price": mark,
                "margin_used": float(t.margin_used),
                "leverage": t.leverage,
                "pnl_unrealized": round(m.pnl_unrealized, 4),
                "roe_pct": round(m.roe_pct, 2),
                "f_paid": round(m.f_paid, 4),
                "f_threshold": round(m.f_threshold, 4),
                "pnl_net_est": round(m.pnl_net_est, 4),
                "fee_hurdle_progress_pct": round(progress, 1),
                "is_dry_run": t.is_dry_run,
                "opened_at_ms": t.opened_at_ms,
            }
        )
    return {"positions": out}


@router.post("/positions/close")
async def manual_close_position(
    payload: ClosePositionRequest,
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

    filters = [Trade.account_id == acct.id, Trade.status == "OPEN"]
    if payload.trade_id:
        filters.append(Trade.id == payload.trade_id)
    elif payload.symbol:
        filters.append(Trade.symbol == payload.symbol.upper())

    trade = (await db.execute(select(Trade).where(and_(*filters)))).scalar_one_or_none()
    if not trade:
        raise HTTPException(status_code=404, detail="Open position not found")

    ticker = await bot_scheduler.market.get_ticker_cached(trade.symbol)
    mark = float(ticker.get("markPrice") or trade.entry_price)
    rt = acct.runtime_state or AccountRuntimeState(account_id=acct.id)
    if acct.runtime_state is None:
        db.add(rt)
        await db.flush()

    closed = await close_trade_position(
        db=db,
        niyam=bot_scheduler.niyam,
        account=acct,
        config=acct.bot_config,
        runtime=rt,
        trade=trade,
        exit_price=mark,
        exit_reason="MANUAL_CLOSE",
        t_now_ms=int(time.time() * 1000),
    )
    await db.commit()
    return {
        "status": "closed",
        "trade_id": closed.id,
        "pnl_realized": float(closed.pnl_realized or 0),
        "pnl_net": float(closed.pnl_net or 0),
        "l_consecutive": rt.l_consecutive,
    }
