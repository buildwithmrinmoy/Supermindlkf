"""Server-owned schedules and bounded entry layers for the Strategy Bot workspace."""

import asyncio
import logging
import time
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.engine.executor import close_trade_position, open_margin_inr, open_trade_position
from app.engine.risk_guards import check_order_limits
from app.models import Trade, TradingAccount, WorkspaceExecution, WorkspacePosition, WorkspaceStrategy
from app.security import decrypt_api_credential
from app.services.currency import quote_to_inr
from app.services.niyam_client import OrderOutcomeUnknown, order_id_of, position_symbol
from app.services.redis_cache import redis_cache
from app.services.strategy_settings import StrategySettings, distance, entry_quantity

logger = logging.getLogger(__name__)


def next_slot(anchor, interval_ms, now):
    """First future slot, anchored to activation rather than the last delayed tick."""
    return anchor + (max(0, (now - anchor) // interval_ms) + 1) * interval_ms


async def uncertain_account(db, account_id):
    return await db.scalar(
        select(WorkspaceExecution.id).join(WorkspaceStrategy)
        .where(WorkspaceStrategy.account_id == account_id,
               WorkspaceExecution.status.in_(["SUBMITTING", "NEEDS_REVIEW"]))
        .limit(1)
    )


async def owned_positions(db, strategy_id):
    return (await db.execute(
        select(Trade, WorkspacePosition).join(WorkspacePosition, WorkspacePosition.trade_id == Trade.id)
        .where(WorkspacePosition.strategy_id == strategy_id, Trade.status == "OPEN")
        .order_by(Trade.id)
    )).all()


async def ensure_indicator_available(db, account_id, symbol):
    """Reject conflicting manual/bulk starts, rather than showing a running bot that cannot trade."""
    from fastapi import HTTPException
    active = await db.scalar(select(WorkspaceStrategy.id).where(WorkspaceStrategy.account_id == account_id,
        WorkspaceStrategy.symbol == symbol, WorkspaceStrategy.enabled.is_(True)).limit(1))
    position = await db.scalar(select(WorkspacePosition.id).join(Trade, WorkspacePosition.trade_id == Trade.id)
        .where(Trade.account_id == account_id, Trade.symbol == symbol, Trade.status == "OPEN").limit(1))
    if active or position or await uncertain_account(db, account_id):
        raise HTTPException(409, "A workspace strategy manages this instrument or an order needs review. Pause its entries and close its positions before running the indicator bot.")


async def reference_prices(scheduler, strategy, ticker, now):
    """Explicit workspace reference definitions, shown in the editor before enabling."""
    kind = strategy.kind
    settings = StrategySettings(**strategy.settings)
    if kind == "FIXED":
        return settings.fixed_price, settings.fixed_price
    if kind == "HIGH_LOW":
        return Decimal(str(ticker.get("lowPrice") or 0)), Decimal(str(ticker.get("highPrice") or 0))
    if kind in ("ATP", "CLOSE"):
        candles = await scheduler.market.get_klines_cached(strategy.symbol)
        # Only fully closed minute candles qualify for CLOSE.
        closed = [c for c in candles if float(c["time"]) + 60 <= now / 1000]
        value = scheduler.market.compute_atp(candles, now / 1000) if kind == "ATP" else (closed[-1]["close"] if closed else 0)
        value = Decimal(str(value or 0))
        return value, value
    value = Decimal(str(strategy.anchor_price or 0))
    return value, value


def entry_side(kind, settings, mark, buy_ref, sell_ref, quantity=None):
    # Time-driven single-side entries are unconditional at the due slot.
    if settings.fixed_min_enabled and not settings.pending_only and settings.direction != "BOTH":
        return "LONG" if settings.direction == "BUY" else "SHORT"
    if buy_ref <= 0 or sell_ref <= 0:
        return None
    buy_gap = distance(buy_ref, settings, quantity=quantity)
    sell_gap = distance(sell_ref, settings, quantity=quantity)
    if kind == "REVERSE":
        buy = mark >= buy_ref + buy_gap
        sell = mark <= sell_ref - sell_gap
    else:
        buy = mark <= buy_ref - buy_gap
        sell = mark >= sell_ref + sell_gap
    if buy == sell:
        return None
    if buy and settings.direction in ("BUY", "BOTH"):
        return "LONG"
    if sell and settings.direction in ("SELL", "BOTH"):
        return "SHORT"
    return None


class VerifiedClient:
    """Do not let the older executor record an assumed full fill for a workspace order."""

    def __init__(self, client, on_submitted=None):
        self.client = client
        self.fills = None
        self.on_submitted = on_submitted
        self.order_attempted = False

    def __getattr__(self, name):
        return getattr(self.client, name)

    async def place_order(self, **kwargs):
        self.order_attempted = True
        result = await self.client.place_order(**kwargs)
        order_id = order_id_of(result)
        if self.on_submitted:
            await self.on_submitted(order_id)
        for delay in (0, 0.7, 1.5):
            await asyncio.sleep(delay)
            try:
                rows = await self.client.get_trade_history(kwargs["api_key"], kwargs["api_secret"], kwargs["symbol"])
                matched = [f for f in rows if order_id and order_id_of(f) == order_id]
                qty = sum(Decimal(str(f.get("quantity") or 0)) for f in matched)
                if qty == Decimal(str(kwargs["quantity"])):
                    self.fills = rows
                    return result
            except Exception:
                logger.warning("Workspace fill verification unavailable for %s", order_id)
        raise OrderOutcomeUnknown(f"Order {order_id or '(id unavailable)'} has not confirmed a full fill. Review exchange positions and fills; automatic retries are paused.")

    async def get_trade_history(self, *args, **kwargs):
        return self.fills if self.fills is not None else await self.client.get_trade_history(*args, **kwargs)


async def record_event(db, strategy, slot, action, status, reason, now, details=None):
    event = WorkspaceExecution(strategy_id=strategy.id, slot=slot, action=action, status=status,
                               reason=reason[:300], revision=strategy.revision, created_at_ms=now, details=details or {},
                               trade_id=(details or {}).get("trade_id"))
    db.add(event)
    strategy.last_status = status
    strategy.last_reason = reason[:300]
    await db.commit()
    return event


async def next_exit_slot(db, strategy_id, trade_id):
    previous = await db.scalar(select(WorkspaceExecution).where(WorkspaceExecution.strategy_id == strategy_id,
        WorkspaceExecution.trade_id == trade_id, WorkspaceExecution.action == "EXIT").order_by(WorkspaceExecution.id.desc()).limit(1))
    if not previous:
        return f"exit:{trade_id}"
    # Only a failure proved to precede submission may be attempted again.
    return f"exit:{trade_id}:retry:{previous.id}" if previous.status == "REJECTED" else None


def trading_config(account, strategy, spec):
    return SimpleNamespace(dry_run=strategy.dry_run, taker_fee_rate=spec.taker_fee_rate)


async def execute_intent(db, scheduler, account, strategy, settings, spec, mark, now, slot, trade=None):
    """Persist intent first; a crash leaves a reviewable record instead of a resubmission."""
    action = "EXIT" if trade else "ENTRY"
    from app.services.demo import assert_execution_mode
    await assert_execution_mode(db, account.id, live=not (trade.is_dry_run if trade else strategy.dry_run))
    if not trade:
        await db.refresh(strategy, attribute_names=["enabled", "revision"])
        if not strategy.enabled:
            return  # A bulk pause that arrived during price/guard work wins before submission.
    details = {"settings": strategy.settings, "symbol": strategy.symbol, "dry_run": strategy.dry_run,
               "side": trade.side if trade else strategy._entry_side,
               "quantity": str(trade.quantity if trade else entry_quantity(settings, strategy.entry_count)),
               "leverage": trade.leverage if trade else settings.leverage,
               "price": str(mark), "trade_id": trade.id if trade else None,
               "maker_fee_rate": spec.maker_fee_rate, "taker_fee_rate": spec.taker_fee_rate}
    event = await record_event(db, strategy, slot, action, "SUBMITTING", "Waiting for exchange confirmation", now, details)
    strategy_id, event_id = strategy.id, event.id
    runtime = SimpleNamespace(l_consecutive=strategy.losses, t_last_close_ms=strategy.last_closed_ms,
                              last_leverage_synced=None)
    async def remember_order(order_id):
        event.details = {**event.details, "order_id": order_id}
        await db.commit()
    client = VerifiedClient(scheduler.niyam, remember_order)
    try:
        config = trading_config(account, strategy, spec)
        if trade:
            # Closing must use the trade's original mode even if account settings changed.
            config.dry_run = trade.is_dry_run
            await close_trade_position(db, client, account, config, runtime, trade, float(mark),
                                       "WORKSPACE_EXIT", now, spec, await scheduler.market.get_usd_inr_rate())
            strategy.losses = runtime.l_consecutive
            strategy.last_closed_ms = runtime.t_last_close_ms
            strategy.last_close_price = Decimal(trade.exit_price)
            if strategy.kind == "REVERSE":
                strategy.anchor_price = Decimal(trade.exit_price)
        else:
            trade = await open_trade_position(db, client, account, config, runtime, strategy.symbol,
                strategy._entry_side, float(entry_quantity(settings, strategy.entry_count)), float(mark), settings.leverage, now, spec)
            db.add(WorkspacePosition(strategy_id=strategy.id, trade_id=trade.id, peak_price=mark))
            strategy.entry_count += 1
            strategy.last_entry_ms = now
            strategy.trade_id = trade.id
        event.trade_id = trade.id
        event.status = "FILLED" if not trade.is_dry_run else "SIMULATED"
        event.reason = f"{'Closed' if action == 'EXIT' else 'Opened'} {trade.side.lower()} · quantity {trade.quantity}"
        strategy.last_status, strategy.last_reason = event.status, event.reason
        await db.commit()
    except Exception:
        # Any error after durable intent could follow an exchange side effect, including a DB failure.
        # Keep the intent; never guess that no money moved and retry it automatically.
        await db.rollback()
        row = await db.get(WorkspaceStrategy, strategy_id)
        intent = await db.get(WorkspaceExecution, event_id)
        row.enabled = False
        row.last_status = "NEEDS_REVIEW" if client.order_attempted else "REJECTED"
        row.last_reason = "Order outcome needs review. Automatic entries and exits are paused; inspect exchange positions and fills." if client.order_attempted else "Order setup failed before submission. Review the account connection and leverage before restarting."
        intent.status, intent.reason = row.last_status, row.last_reason
        await db.commit()
        logger.exception("Workspace order needs review; strategy %s, event %s", row.id, intent.id)


async def reconcile_execution(db, scheduler, account, strategy, event):
    """Re-read a known order's fills; reconstruct accounting without submitting any new order."""
    from fastapi import HTTPException
    from app.engine.executor import average_fill
    data = event.details
    from app.services.demo import assert_execution_mode
    await assert_execution_mode(db, account.id, live=not data.get("dry_run", False))
    if event.status not in ("SUBMITTING", "NEEDS_REVIEW"):
        raise HTTPException(409, "This execution has already been resolved.")
    if data.get("dry_run"):
        event.status, event.reason = "RECONCILED", "Interrupted simulation cleared. No exchange order was submitted."
        strategy.enabled = False
        strategy.last_status, strategy.last_reason = "PAUSED", event.reason
        await db.commit()
        return
    order_id = data.get("order_id")
    if not order_id:
        raise HTTPException(409, "The exchange did not return an order ID. Automatic reconciliation is unavailable; verify pending orders, fills and positions directly on Niyam before requesting manual reconciliation. No retry has been submitted.")
    key, secret = decrypt_api_credential(account.api_key_encrypted), decrypt_api_credential(account.api_secret_encrypted)
    fills = await scheduler.niyam.get_trade_history(key, secret, data["symbol"])
    matched = [f for f in fills if order_id_of(f) == order_id]
    filled_qty = sum((Decimal(str(f.get("quantity") or 0)) for f in matched), Decimal(0))
    requested = Decimal(data["quantity"])
    expected_side = ("SELL" if data["side"] == "LONG" else "BUY") if event.action == "EXIT" else ("BUY" if data["side"] == "LONG" else "SELL")
    if filled_qty != requested or any(f.get("side") and str(f["side"]).upper() != expected_side for f in matched):
        raise HTTPException(409, f"Order {order_id}: verified {filled_qty} of {requested} units. Full expected fills are required before automatic accounting can resume. No order was resubmitted.")
    layers = await owned_positions(db, strategy.id)
    tracked_qty = sum((t.quantity for t, _ in layers), Decimal(0))
    expected_qty = tracked_qty + requested if event.action == "ENTRY" else tracked_qty - requested
    live = [p for p in await scheduler.niyam.get_open_positions(key, secret) if position_symbol(p) == data["symbol"]]
    exchange_qty = Decimal(0)
    for p in live:
        value = next((p[k] for k in ("quantity", "positionAmt", "positionAmount", "positionQuantity") if p.get(k) is not None), None)
        if value is None:
            raise HTTPException(409, "Cannot verify the exchange position quantity. Reconciliation remains paused.")
        exchange_qty += abs(Decimal(str(value)))
    if exchange_qty != expected_qty:
        raise HTTPException(409, "Exchange exposure does not match these fills and tracked entries. Review manual trades and pending orders before reconciling.")
    spec = await scheduler.contracts.get(data["symbol"])
    if not spec:
        raise HTTPException(503, "Contract details are unavailable.")
    class Replay:
        async def update_leverage(self, *args): return {}
        async def place_order(self, **kwargs): return {"clientOrderId": order_id}
        async def get_trade_history(self, *args): return fills
    runtime = SimpleNamespace(l_consecutive=strategy.losses, t_last_close_ms=strategy.last_closed_ms, last_leverage_synced=None)
    config = SimpleNamespace(dry_run=False, taker_fee_rate=data["taker_fee_rate"])
    average, _ = average_fill(fills, order_id)
    if event.action == "ENTRY":
        trade = await open_trade_position(db, Replay(), account, config, runtime, data["symbol"], data["side"],
            float(requested), average, int(data["leverage"]), event.created_at_ms, spec)
        db.add(WorkspacePosition(strategy_id=strategy.id, trade_id=trade.id, peak_price=Decimal(str(average))))
        strategy.entry_count += 1
        strategy.last_entry_ms = event.created_at_ms
        strategy.trade_id = trade.id
    else:
        trade = await db.get(Trade, data["trade_id"])
        if not trade or trade.status != "OPEN" or trade.account_id != account.id:
            raise HTTPException(409, "The original open trade is unavailable. Manual reconciliation is required.")
        await close_trade_position(db, Replay(), account, config, runtime, trade, average, "WORKSPACE_RECONCILED",
            event.created_at_ms, spec, await scheduler.market.get_usd_inr_rate())
        strategy.losses, strategy.last_closed_ms = runtime.l_consecutive, runtime.t_last_close_ms
        strategy.last_close_price = Decimal(str(average))
        if strategy.kind == "REVERSE":
            strategy.anchor_price = Decimal(str(average))
    event.trade_id = trade.id
    event.status, event.reason = "FILLED", f"Exchange order {order_id} reconciled from verified fills. No order resubmitted."
    strategy.enabled = False
    strategy.last_status, strategy.last_reason = "PAUSED", "Order reconciled. Review positions before starting new entries."
    strategy.revision += 1
    await db.commit()


async def process_strategy(db, scheduler, strategy_id, now):
    strategy = await db.get(WorkspaceStrategy, strategy_id)
    if not strategy:
        return
    account = (await db.execute(select(TradingAccount).options(selectinload(TradingAccount.bot_config))
                               .where(TradingAccount.id == strategy.account_id))).scalar_one()
    if not account.is_active or not account.bot_config or await uncertain_account(db, account.id):
        return
    from app.services.demo import assert_execution_mode
    await assert_execution_mode(db, account.id, live=not strategy.dry_run)
    positions = await owned_positions(db, strategy.id)
    if not strategy.enabled and not positions:
        return
    settings = StrategySettings(**strategy.settings)
    ticker = await scheduler.market.get_ticker_cached(strategy.symbol)
    # The market service retains a last good ticker for outages. Check its receipt time as well.
    cached = await redis_cache.get_json(f"mkt:ticker:{strategy.symbol}")
    if cached and time.time() - float(cached.get("fetched_at", 0)) > 30:
        strategy.last_status, strategy.last_reason = "WAITING", "Market price is stale; waiting for a fresh quote."
        await db.commit()
        return
    mark = Decimal(str(ticker.get("markPrice") or ticker.get("lastPrice") or 0))
    spec = await scheduler.contracts.get(strategy.symbol)
    if mark <= 0 or not spec:
        return
    cutoff = False
    if settings.square_off_time:
        anchor_day = datetime.fromtimestamp(strategy.anchor_ms / 1000, timezone.utc).astimezone(ZoneInfo("Asia/Kolkata"))
        hour, minute = map(int, settings.square_off_time.split(":"))
        cutoff = now >= int(anchor_day.replace(hour=hour, minute=minute, second=0, microsecond=0).timestamp() * 1000)
    total_qty = sum((Decimal(t.quantity) for t, _ in positions), Decimal(0))
    if positions and not positions[0][0].is_dry_run:
        live_positions = await scheduler.niyam.get_open_positions(decrypt_api_credential(account.api_key_encrypted),
            decrypt_api_credential(account.api_secret_encrypted))
        same = [p for p in live_positions if position_symbol(p) == strategy.symbol]
        verified_qty = Decimal(0)
        mismatch = False
        for p in same:
            value = next((p[k] for k in ("quantity", "positionAmt", "positionAmount", "positionQuantity") if p.get(k) is not None), None)
            reported_side = str(p.get("side") or p.get("positionSide") or "").upper()
            expected = positions[0][0].side
            if value is None or reported_side in ("BUY", "LONG") and expected != "LONG" or reported_side in ("SELL", "SHORT") and expected != "SHORT":
                mismatch = True
                break
            verified_qty += abs(Decimal(str(value)))
        if mismatch or verified_qty != total_qty:
            strategy.enabled = False
            strategy.last_status = "NEEDS_REVIEW"
            strategy.last_reason = "Exchange exposure differs from tracked entries. Entries and automatic exits are paused until positions are reconciled."
            await db.commit()
            return
    if positions and (settings.close_as_net_position or settings.basket_profit_pct > 0 or settings.close_target_pct > 0):
        avg = sum((t.entry_price * t.quantity for t, _ in positions), Decimal(0)) / total_qty
        net_side = 1 if positions[0][0].side == "LONG" else -1
        net_gain = (mark - avg) * net_side
        net_target = distance(avg, settings, "target", total_qty)
        pct_target = settings.basket_profit_pct or settings.close_target_pct
        if (settings.close_as_net_position and settings.use_target and net_gain >= net_target) or (pct_target > 0 and net_gain >= avg * pct_target / 100):
            strategy.basket_exit = True
        if settings.close_as_net_position and settings.cut_stop_loss and settings.stop_loss_pct > 0 and net_gain <= -avg * settings.stop_loss_pct / 100:
            strategy.basket_exit = True
    for trade, layer in positions:
        entry = Decimal(trade.entry_price)
        side = 1 if trade.side == "LONG" else -1
        layer.peak_price = max(layer.peak_price, mark) if side == 1 else min(layer.peak_price, mark)
        target = distance(entry, settings, "target", Decimal(trade.quantity))
        gain = (mark - entry) * side
        initial = settings.initial_stop_pct if trade.id == (positions[0][0].id if positions else None) else Decimal(0)
        stop = entry * (initial or settings.stop_loss_pct) / 100
        trail = layer.peak_price * settings.trailing_pct / 100
        activated = (layer.peak_price - entry) * side >= entry * settings.trailing_activation_pct / 100
        held = now - trade.opened_at_ms >= (settings.trailing_start_seconds + settings.trailing_wait_seconds) * 1000
        trailing_hit = settings.trailing_pct > 0 and activated and held and (layer.peak_price - entry) * side > 0 and (layer.peak_price - mark) * side >= trail
        profit_lock = settings.profit_lock_pct > 0 and activated and (layer.peak_price - entry) * side > entry * settings.profit_lock_pct / 100 and gain <= entry * settings.profit_lock_pct / 100
        extra = settings.close_extra_position and settings.max_position_quantity > 0 and total_qty > settings.max_position_quantity + settings.position_cut_extra
        individual_target = not settings.close_as_net_position and settings.use_target and gain >= target
        individual_stop = not settings.close_as_net_position and settings.cut_stop_loss and stop > 0 and gain <= -stop
        if cutoff or strategy.basket_exit or extra or individual_target or individual_stop or trailing_hit or profit_lock:
            slot = await next_exit_slot(db, strategy.id, trade.id)
            if slot:
                await execute_intent(db, scheduler, account, strategy, settings, spec, mark, now, slot, trade)
                # One exit per tick keeps order submissions bounded. Entry resumes next tick.
                return
    if not positions:
        strategy.basket_exit = False
    await db.commit()  # keep trailing peaks through restarts
    if not strategy.enabled:
        return
    if cutoff:
        strategy.enabled = False
        strategy.last_status, strategy.last_reason = "STOPPED", "Square-off time reached (IST)."
        await db.commit()
        return
    if settings.fixed_min_enabled and now < strategy.next_due_ms:
        return
    interval = settings.interval_minutes * 60000
    slot_ms = strategy.next_due_ms if settings.fixed_min_enabled else now // 1000 * 1000
    slot = f"entry:{strategy.anchor_ms}:{slot_ms}"
    if settings.fixed_min_enabled:
        if now - slot_ms >= interval:
            strategy.next_due_ms = next_slot(strategy.anchor_ms, interval, now)
            await record_event(db, strategy, slot, "ENTRY", "SKIPPED", "Missed intervals after an outage; resumed at the next future slot.", now)
            return
        strategy.next_due_ms = next_slot(strategy.anchor_ms, interval, now)
    if await db.scalar(select(WorkspaceExecution.id).where(WorkspaceExecution.strategy_id == strategy.id, WorkspaceExecution.slot == slot)):
        return
    reason = None
    if account.bot_config.dry_run != strategy.dry_run:
        reason = "Account Live / Dry-Run mode changed. Stop and review this strategy before restarting."
        strategy.enabled = False
    elif strategy.entry_count >= settings.max_orders + settings.extra_orders:
        reason = "Order limit reached. Increase the limit to continue."
        strategy.enabled = False
    elif strategy.losses >= settings.max_consecutive_losses:
        reason = "Consecutive loss limit reached. Review the strategy and reset losses to continue."
        strategy.enabled = False
    elif strategy.last_closed_ms and now - strategy.last_closed_ms < settings.cooldown_seconds * 1000:
        reason = "Waiting for the post-close cooldown."
    elif len(positions) >= settings.max_open_entries:
        reason = f"Open-entry limit reached ({settings.max_open_entries})."
    elif now < strategy.anchor_ms + settings.start_delay_seconds * 1000:
        reason = "Waiting for the configured start delay."
    elif strategy.last_entry_ms and now - strategy.last_entry_ms < settings.ssq_timer_seconds * 1000:
        reason = "Waiting for the entry-spacing timer (SSQ Timer)."
    requested_quantity = entry_quantity(settings, strategy.entry_count)
    if settings.max_position_quantity > 0 and total_qty + requested_quantity > settings.max_position_quantity:
        reason = reason or "Maximum total position quantity reached (Max Po Range)."
    if positions:
        last_price = Decimal(positions[-1][0].entry_price)
        if abs(mark - last_price) < last_price * max(settings.averaging_gap_pct, settings.ssq_pct) / 100:
            reason = reason or "Waiting for the minimum price gap before adding another entry."
        advance = settings.advance_buy_pct if positions[-1][0].side == "LONG" else settings.advance_sell_pct
        if advance and abs(mark - last_price) < last_price * advance / 100:
            reason = reason or "Waiting for the configured additional-entry price difference."
    elif strategy.last_close_price and settings.close_restart_pct and abs(mark - strategy.last_close_price) < strategy.last_close_price * settings.close_restart_pct / 100:
        reason = reason or "Waiting for the restart price movement."
    if settings.fixed_min_enabled and settings.fixed_min_pct and abs(mark - strategy.anchor_price) < strategy.anchor_price * settings.fixed_min_pct / 100:
        reason = reason or "Waiting for the minimum timed-entry price movement (FM %)."
    buy_ref, sell_ref = await reference_prices(scheduler, strategy, ticker, now)
    side = entry_side(strategy.kind, settings, mark, buy_ref, sell_ref, requested_quantity)
    if not side:
        reason = reason or "Price has not reached the configured entry band."
    if any(t.side != side for t, _ in positions):
        reason = reason or "An opposite-side entry would offset the existing position; waiting for it to close."
    # Do not share a net position with another strategy, manual trade or old account bot.
    all_open = (await db.execute(select(Trade.id).where(Trade.account_id == account.id,
        Trade.symbol == strategy.symbol, Trade.status == "OPEN"))).scalars().all()
    if set(all_open) - {t.id for t, _ in positions}:
        reason = reason or "Another strategy or manual trade owns an open position in this instrument."
    if account.bot_config.bot_enabled and account.bot_config.symbol == strategy.symbol:
        reason = reason or "The indicator bot is enabled for this instrument. Stop it before starting workspace entries."
    if not reason and not strategy.dry_run:
        live = await scheduler.niyam.get_open_positions(decrypt_api_credential(account.api_key_encrypted),
            decrypt_api_credential(account.api_secret_encrypted))
        same = [p for p in live if position_symbol(p) == strategy.symbol]
        if same and not positions:
            reason = "Exchange already has a position that this strategy does not own."
        if positions:
            live_qty = []
            for p in same:
                value = next((p[k] for k in ("quantity", "positionAmt", "positionAmount", "positionQuantity") if p.get(k) is not None), None)
                if value is None:
                    reason = "Cannot verify the exchange position quantity; additional entries are paused."
                    break
                live_qty.append(abs(Decimal(str(value))))
            if not reason and sum(live_qty, Decimal(0)) != total_qty:
                reason = "Exchange position quantity differs from tracked entries. Review positions before adding."
    if not reason:
        usd_inr = await scheduler.market.get_usd_inr_rate()
        rate = quote_to_inr(strategy.symbol, usd_inr)
        if not rate:
            reason = "Currency conversion unavailable."
        else:
            from app.services.balances import entry_funds, LiveBalanceUnavailable
            try:
                funds = await entry_funds(db, account, strategy.dry_run, scheduler.niyam, usd_inr)
            except LiveBalanceUnavailable as exc:
                strategy.enabled = False
                await record_event(db, strategy, slot, "ENTRY", "SKIPPED", str(exc), now)
                return
            used = funds.equity_inr - funds.available_inr
            guard = check_order_limits(strategy.symbol, float(mark), float(requested_quantity), settings.leverage,
                spec.taker_fee_rate, funds.available_inr / rate, spec, True)
            if not guard.passed or Decimal(str(guard.rounded_quantity)) != requested_quantity:
                reason = guard.reason if not guard.passed else "Quantity must match the exchange step."
            elif (used + guard.margin_required * rate) > funds.equity_inr * float(settings.max_margin_pct) / 100:
                reason = "Account margin-use cap reached (Margin %)."
    if reason:
        if settings.fixed_min_enabled or strategy.last_reason != reason:
            await record_event(db, strategy, slot, "ENTRY", "SKIPPED", reason, now)
        else:
            await db.commit()
        return
    if not settings.rules_acknowledged:
        strategy.enabled = False
        await record_event(db, strategy, slot, "ENTRY", "SKIPPED", "Review and acknowledge the entry rule before starting.", now)
        return
    strategy._entry_side = side
    await execute_intent(db, scheduler, account, strategy, settings, spec, mark, now, slot)


async def run_workspace_tick(scheduler, now):
    from app import database
    await redis_cache.set_json("workspace:heartbeat", {"time": now}, ttl_seconds=30)
    async with database.AsyncSessionLocal() as db:
        ids = (await db.execute(select(WorkspaceStrategy.id, WorkspaceStrategy.account_id)
            .where((WorkspaceStrategy.enabled.is_(True)) | WorkspaceStrategy.id.in_(
                select(WorkspacePosition.strategy_id).join(Trade, Trade.id == WorkspacePosition.trade_id)
                .where(Trade.status == "OPEN"))))).all()
    for strategy_id, account_id in ids:
        if not await redis_cache.acquire_account_lock(account_id):
            continue
        try:
            async with database.AsyncSessionLocal() as db:
                await process_strategy(db, scheduler, strategy_id, now)
        except IntegrityError:
            # Unique strategy/slot claim lost to another worker. No order is submitted.
            logger.info("Workspace slot was already claimed for strategy %s", strategy_id)
        except Exception:
            logger.exception("Workspace cycle failed for strategy %s", strategy_id)
        finally:
            await redis_cache.release_account_lock(account_id)
