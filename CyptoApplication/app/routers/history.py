from typing import Optional

from fastapi import APIRouter, Depends
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import require_pin_unlocked
from app.models import Order, Trade, TradingAccount, User
from app.services.currency import quote_currency

router = APIRouter(prefix="/api/history", tags=["history"])


@router.get("/trades")
async def get_trade_history(
    account_id: Optional[int] = None,
    mode: str = "both",
    limit: int = 100,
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
        return {"trades": []}

    filters = [Trade.account_id.in_(target_ids), Trade.status == "CLOSED"]
    if mode == "live":
        filters.append(Trade.is_dry_run.is_(False))
    elif mode == "dry_run":
        filters.append(Trade.is_dry_run.is_(True))

    rows = (
        await db.execute(
            select(Trade)
            .where(*filters)
            .order_by(desc(Trade.closed_at_ms))
            .limit(min(limit, 500))
        )
    ).scalars().all()

    return {
        "trades": [
            {
                "id": t.id,
                "account_id": t.account_id,
                "account_label": acct_map.get(t.account_id, ""),
                "symbol": t.symbol,
                "currency": quote_currency(t.symbol),
                "side": t.side,
                "quantity": float(t.quantity),
                "entry_price": float(t.entry_price),
                "exit_price": float(t.exit_price or 0),
                "margin_used": float(t.margin_used),
                "leverage": t.leverage,
                "fee_entry": float(t.fee_entry),
                "fee_exit": float(t.fee_exit),
                "pnl_realized": float(t.pnl_realized or 0),
                "pnl_net": float(t.pnl_net or 0),
                "roe_pct": float(t.roe_pct or 0),
                "exit_reason": t.exit_reason,
                "is_dry_run": t.is_dry_run,
                "opened_at_ms": t.opened_at_ms,
                "closed_at_ms": t.closed_at_ms,
            }
            for t in rows
        ]
    }


@router.get("/orders")
async def get_order_history(
    account_id: Optional[int] = None,
    limit: int = 100,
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
        return {"orders": []}

    rows = (
        await db.execute(
            select(Order)
            .where(Order.account_id.in_(target_ids))
            .order_by(desc(Order.created_at_ms))
            .limit(min(limit, 500))
        )
    ).scalars().all()

    return {
        "orders": [
            {
                "id": o.id,
                "account_id": o.account_id,
                "account_label": acct_map.get(o.account_id, ""),
                "exchange_order_id": o.exchange_order_id,
                "symbol": o.symbol,
                "side": o.side,
                "order_type": o.order_type,
                "reduce_only": o.reduce_only,
                "quantity": float(o.quantity),
                "fill_price": float(o.fill_price or 0),
                "fee_paid": float(o.fee_paid),
                "status": o.status,
                "is_dry_run": o.is_dry_run,
                "created_at_ms": o.created_at_ms,
            }
            for o in rows
        ]
    }
