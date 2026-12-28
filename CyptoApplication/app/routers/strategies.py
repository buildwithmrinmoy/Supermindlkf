"""Owned, revision-checked strategy settings and read-only financial previews."""

import time
from decimal import Decimal
from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update as sql_update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.dependencies import require_pin_unlocked
from app.models import TradingAccount, User, WorkspaceExecution, WorkspaceStrategy
from app.services.redis_cache import redis_cache
from app.services.scheduler import bot_scheduler
from app.services.strategy_settings import COLUMNS, KINDS, StrategyInput, StrategySettings, fee_preview, entry_quantity
from app.services.trading_errors import EXCHANGE_FAILURES, to_http_error
from app.services.workspace_engine import next_slot, owned_positions, uncertain_account, reference_prices

router = APIRouter(prefix="/api/strategies", tags=["strategy-workspace"])


async def account_owned(db, account_id, user_id):
    account = (await db.execute(select(TradingAccount).options(selectinload(TradingAccount.bot_config))
        .where(TradingAccount.id == account_id, TradingAccount.user_id == user_id))).scalar_one_or_none()
    if account is None:
        raise HTTPException(404, "Account not found")
    return account


async def strategy_owned(db, strategy_id, user_id):
    strategy = (await db.execute(select(WorkspaceStrategy).join(TradingAccount)
        .where(WorkspaceStrategy.id == strategy_id, TradingAccount.user_id == user_id))).scalar_one_or_none()
    if strategy is None:
        raise HTTPException(404, "Strategy not found")
    return strategy


def public(strategy):
    return {key: getattr(strategy, key) for key in (
        "id", "account_id", "name", "symbol", "kind", "settings", "revision", "enabled", "dry_run",
        "anchor_ms", "anchor_price", "next_due_ms", "entry_count", "losses", "last_status", "last_reason")}


@router.get("")
async def list_strategies(user: User = Depends(require_pin_unlocked), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(WorkspaceStrategy).join(TradingAccount)
        .where(TradingAccount.user_id == user.id).order_by(WorkspaceStrategy.id))).scalars().all()
    result = []
    for row in rows:
        item = public(row)
        item["positions"] = [{"id": t.id, "side": t.side, "quantity": str(t.quantity),
            "entry_price": str(t.entry_price), "margin": str(t.margin_used), "fee": str(t.fee_entry)}
            for t, _ in await owned_positions(db, row.id)]
        result.append(item)
    events = (await db.execute(select(WorkspaceExecution, WorkspaceStrategy.name, WorkspaceStrategy.symbol)
        .join(WorkspaceStrategy).join(TradingAccount)
        .where(TradingAccount.user_id == user.id).order_by(WorkspaceExecution.id.desc()).limit(100))).all()
    quotes = {}
    for symbol in {r.symbol for r in rows}:
        try:
            quotes[symbol] = await bot_scheduler.market.get_ticker_cached(symbol)
        except EXCHANGE_FAILURES:
            pass
    heartbeat = await redis_cache.get_json("workspace:heartbeat")
    online = bool(bot_scheduler._running or heartbeat and int(time.time() * 1000) - heartbeat.get("time", 0) < 30000)
    return {"strategies": result, "kinds": KINDS, "defaults": StrategySettings().model_dump(mode="json"), "quotes": quotes, "scheduler_online": online,
        "columns": [{"id": key, "label": label, "visible": visible} for key, label, visible in COLUMNS],
        "events": [{"id": e.id, "strategy_id": e.strategy_id, "name": name, "symbol": symbol,
            "action": e.action, "status": e.status, "reason": e.reason, "time": e.created_at_ms,
            "revision": e.revision, "trade_id": e.trade_id, "order_id": e.details.get("order_id")} for e, name, symbol in events],
        "server_time_ms": int(time.time() * 1000)}


@router.post("/pause-all")
async def pause_all(user: User = Depends(require_pin_unlocked), db: AsyncSession = Depends(get_db)):
    owned = select(TradingAccount.id).where(TradingAccount.user_id == user.id)
    result = await db.execute(sql_update(WorkspaceStrategy).where(
        WorkspaceStrategy.account_id.in_(owned), WorkspaceStrategy.enabled.is_(True)
    ).values(enabled=False, revision=WorkspaceStrategy.revision + 1, last_status="PAUSED",
             last_reason="Entries paused. Submitted orders may complete; open positions remain monitored."))
    await db.commit()
    return {"paused": result.rowcount}


async def validate_contract(payload):
    spec = await bot_scheduler.contracts.get(payload.symbol)
    if not spec:
        raise HTTPException(503, "Contract limits unavailable. Try again when the instrument list loads.")
    s = payload.settings
    if spec.quote_asset != "INR":
        raise HTTPException(422, "Choose an INR perpetual contract for this workspace.")
    if s.leverage > spec.max_leverage:
        raise HTTPException(422, f"Maximum leverage for {payload.symbol} is {spec.max_leverage}x.")
    step = Decimal(str(spec.qty_step))
    quantities = [entry_quantity(s, 0), entry_quantity(s, 1), s.quantity / s.quantity_divisor]
    if s.max_entry_quantity:
        quantities.append(s.max_entry_quantity)
    if any(not Decimal(str(spec.min_qty)) <= q <= Decimal(str(spec.max_qty)) or q % step for q in quantities) or (s.increment_quantity / s.quantity_divisor) % step:
        raise HTTPException(422, f"Quantity must be between {spec.min_qty:g} and {spec.max_qty:g}, in steps of {spec.qty_step:g}.")
    if payload.kind == "FIXED" and s.fixed_price <= 0:
        raise HTTPException(422, "Enter the fixed reference price.")
    if not payload.name.strip():
        raise HTTPException(422, "Enter a strategy name.")
    return spec


@router.post("/preview")
async def preview(payload: StrategyInput, user: User = Depends(require_pin_unlocked), db: AsyncSession = Depends(get_db)):
    account = await account_owned(db, payload.account_id, user.id)
    spec = await validate_contract(payload)
    try:
        ticker = await bot_scheduler.market.get_ticker_cached(payload.symbol)
    except EXCHANGE_FAILURES as exc:
        raise to_http_error(exc) from exc
    price = Decimal(str(ticker.get("markPrice") or ticker.get("lastPrice") or 0))
    if price <= 0:
        raise HTTPException(503, "Waiting for a valid market quote.")
    anchor, entry_count = price, 0
    if payload.strategy_id:
        existing = await strategy_owned(db, payload.strategy_id, user.id)
        if existing.account_id != payload.account_id:
            raise HTTPException(422, "Preview account must match the saved strategy.")
        if existing.symbol == payload.symbol:
            anchor = existing.anchor_price or price
            entry_count = existing.entry_count
    now = int(time.time() * 1000)
    strategy = SimpleNamespace(kind=payload.kind, settings=payload.settings.model_dump(mode="json"), symbol=payload.symbol, anchor_price=anchor)
    try:
        buy_ref, sell_ref = await reference_prices(bot_scheduler, strategy, ticker, now)
    except EXCHANGE_FAILURES as exc:
        raise to_http_error(exc) from exc
    reference = sell_ref if payload.settings.direction == "SELL" else buy_ref
    result = fee_preview(price, payload.settings, spec, reference or price, entry_count)
    result["reference_available"] = reference > 0
    result["buy_reference"], result["sell_reference"] = str(buy_ref), str(sell_ref)
    from app.engine.executor import open_margin_inr
    from app.engine.risk_guards import check_order_limits
    try:
        usd_inr = await bot_scheduler.market.get_usd_inr_rate()
        from app.services.balances import entry_funds
        funds = await entry_funds(db, account, account.bot_config.dry_run if account.bot_config else True, bot_scheduler.niyam, usd_inr)
    except EXCHANGE_FAILURES as exc:
        raise to_http_error(exc) from exc
    quantity = entry_quantity(payload.settings, entry_count)
    guard = check_order_limits(payload.symbol, float(price), float(quantity), payload.settings.leverage,
        spec.taker_fee_rate, funds.available_inr, spec, True)
    result["problem"] = None if guard.passed else guard.reason.replace("_", " ").capitalize()
    result["as_of_ms"] = int(time.time() * 1000)
    return result


@router.post("")
async def create(payload: StrategyInput, user: User = Depends(require_pin_unlocked), db: AsyncSession = Depends(get_db)):
    await account_owned(db, payload.account_id, user.id)
    await validate_contract(payload)
    row = WorkspaceStrategy(account_id=payload.account_id, name=payload.name.strip(), symbol=payload.symbol,
        kind=payload.kind, settings=payload.settings.model_dump(mode="json"))
    db.add(row)
    await db.commit()
    return public(row)


@router.put("/{strategy_id}")
async def update(strategy_id: int, payload: StrategyInput, user: User = Depends(require_pin_unlocked), db: AsyncSession = Depends(get_db)):
    row = await strategy_owned(db, strategy_id, user.id)
    if not await redis_cache.acquire_account_lock(row.account_id):
        raise HTTPException(409, "An order or settings update is in progress. Try again shortly.")
    try:
        await db.refresh(row)
        if row.revision != payload.revision:
            raise HTTPException(409, "This strategy changed in another tab. Close the editor and reopen the latest version.")
        if row.enabled:
            raise HTTPException(409, "Pause entries before editing. Existing positions will continue to be monitored.")
        if payload.account_id != row.account_id:
            raise HTTPException(422, "A strategy cannot be moved to another account.")
        if await uncertain_account(db, row.account_id):
            raise HTTPException(409, "An order needs reconciliation. Review exchange positions before changing its settings.")
        if await owned_positions(db, row.id) and (payload.symbol != row.symbol or payload.kind != row.kind or
            payload.settings.quantity != StrategySettings(**row.settings).quantity):
            raise HTTPException(409, "Close existing entries before changing the instrument, strategy type or quantity.")
        await validate_contract(payload)
        row.name, row.symbol, row.kind = payload.name.strip(), payload.symbol, payload.kind
        row.settings = payload.settings.model_dump(mode="json")
        row.revision += 1
        row.last_status, row.last_reason = "SAVED", "Settings saved. Entries are paused."
        await db.commit()
        return public(row)
    finally:
        await redis_cache.release_account_lock(row.account_id)


class Action(BaseModel):
    action: str = Field(pattern=r"^(start|stop|reset_losses)$")
    revision: int = Field(ge=1)
    confirm_live: bool = False


class ReconcileRequest(BaseModel):
    execution_id: int = Field(gt=0)


@router.post("/{strategy_id}/reconcile")
async def reconcile(strategy_id: int, payload: ReconcileRequest, user: User = Depends(require_pin_unlocked), db: AsyncSession = Depends(get_db)):
    from app.services.workspace_engine import reconcile_execution
    row = await strategy_owned(db, strategy_id, user.id)
    if not await redis_cache.acquire_account_lock(row.account_id):
        raise HTTPException(409, "An order or reconciliation is in progress. Try again shortly.")
    try:
        event = await db.scalar(select(WorkspaceExecution).where(WorkspaceExecution.id == payload.execution_id,
            WorkspaceExecution.strategy_id == row.id))
        if not event:
            raise HTTPException(404, "Execution not found")
        account = await account_owned(db, row.account_id, user.id)
        try:
            await reconcile_execution(db, bot_scheduler, account, row, event)
        except EXCHANGE_FAILURES as exc:
            raise to_http_error(exc, "reconciliation") from exc
        return {"status": "reconciled"}
    finally:
        await redis_cache.release_account_lock(row.account_id)


@router.post("/{strategy_id}/action")
async def action(strategy_id: int, payload: Action, user: User = Depends(require_pin_unlocked), db: AsyncSession = Depends(get_db)):
    row = await strategy_owned(db, strategy_id, user.id)
    if not await redis_cache.acquire_account_lock(row.account_id):
        raise HTTPException(409, "An order or strategy update is in progress. Try again shortly.")
    try:
        await db.refresh(row)
        if row.revision != payload.revision:
            raise HTTPException(409, "Strategy changed. Refresh before continuing.")
        if payload.action == "stop":
            row.enabled = False
            row.last_status, row.last_reason = "PAUSED", "New entries paused. Open positions remain monitored."
        elif payload.action == "reset_losses":
            row.losses = 0
            row.enabled = False
            row.last_status, row.last_reason = "PAUSED", "Loss counter reset. Review settings before starting new entries."
        else:
            if row.enabled:
                return public(row)  # repeated Start must not reset the schedule anchor
            account = await account_owned(db, row.account_id, user.id)
            from app.services.demo import assert_execution_mode
            await assert_execution_mode(db, account.id, live=not account.bot_config.dry_run if account.bot_config else False)
            if account.bot_config and not account.bot_config.dry_run:
                from app.services.balances import entry_funds
                try:
                    await entry_funds(db, account, False, bot_scheduler.niyam, await bot_scheduler.market.get_usd_inr_rate())
                except EXCHANGE_FAILURES as exc:
                    raise to_http_error(exc) from exc
            s = StrategySettings(**row.settings)
            await validate_contract(StrategyInput(account_id=row.account_id, name=row.name, symbol=row.symbol, kind=row.kind, settings=s))
            if not s.rules_acknowledged:
                raise HTTPException(422, "Review the entry rule in Edit and acknowledge it before starting.")
            if not account.is_active or not account.bot_config:
                raise HTTPException(409, "Account is inactive or has no bot configuration.")
            if account.bot_config.bot_enabled and account.bot_config.symbol == row.symbol:
                raise HTTPException(409, "Stop the indicator bot for this instrument before starting this strategy.")
            if not account.bot_config.dry_run and not payload.confirm_live:
                raise HTTPException(422, "Confirm live trading before starting this strategy.")
            if await uncertain_account(db, row.account_id):
                raise HTTPException(409, "An order needs review. Reconcile exchange positions and fills first.")
            if row.entry_count >= s.max_orders + s.extra_orders:
                raise HTTPException(422, "Order limit reached. Increase it in Edit to continue.")
            if row.losses >= s.max_consecutive_losses:
                raise HTTPException(422, "Consecutive loss limit reached. Review and reset losses to continue.")
            other = await db.scalar(select(WorkspaceStrategy.id).where(WorkspaceStrategy.account_id == row.account_id,
                WorkspaceStrategy.symbol == row.symbol, WorkspaceStrategy.enabled.is_(True), WorkspaceStrategy.id != row.id))
            if other:
                raise HTTPException(409, "Another strategy is already running on this instrument. Pause it first.")
            positions = await owned_positions(db, row.id)
            if positions and positions[0][0].is_dry_run != account.bot_config.dry_run:
                raise HTTPException(409, "Close the existing entries before switching Live / Dry-Run mode.")
            try:
                ticker = await bot_scheduler.market.get_ticker_cached(row.symbol)
            except EXCHANGE_FAILURES as exc:
                raise to_http_error(exc) from exc
            mark = Decimal(str(ticker.get("markPrice") or ticker.get("lastPrice") or 0))
            if mark <= 0:
                raise HTTPException(503, "Waiting for a valid market price.")
            now = int(time.time() * 1000)
            row.anchor_price = mark
            row.anchor_ms = now
            row.next_due_ms = next_slot(now, s.interval_minutes * 60000, now) if s.fixed_min_enabled else now
            row.dry_run = account.bot_config.dry_run
            row.enabled = True
            row.last_status, row.last_reason = "SCHEDULED", "Waiting for the next entry. Open entries are capped by your position limit."
        row.revision += 1
        await db.commit()
        return public(row)
    finally:
        await redis_cache.release_account_lock(row.account_id)


@router.delete("/{strategy_id}")
async def delete(strategy_id: int, revision: int, user: User = Depends(require_pin_unlocked), db: AsyncSession = Depends(get_db)):
    row = await strategy_owned(db, strategy_id, user.id)
    if not await redis_cache.acquire_account_lock(row.account_id):
        raise HTTPException(409, "An order or strategy update is in progress.")
    try:
        await db.refresh(row)
        if revision != row.revision or row.enabled or await owned_positions(db, row.id) or await uncertain_account(db, row.account_id):
            raise HTTPException(409, "Pause the strategy, close its entries and resolve pending orders before deleting. Refresh if it changed.")
        # Archive instead of deleting order history.
        row.last_status, row.last_reason = "ARCHIVED", "Archived by user. Execution history retained."
        row.revision += 1
        await db.commit()
        return {"status": "archived"}
    finally:
        await redis_cache.release_account_lock(row.account_id)
