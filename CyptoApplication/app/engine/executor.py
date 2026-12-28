"""Stages 2, 3 & 4: Order Execution, PnL Tracking, Exit Rules & Rollup Updates."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine.risk_guards import check_pre_entry_guards, compute_margin_required
from app.engine.strategy import Stage1Result, evaluate_stage1
from app.models import (
    AccountRuntimeState,
    BotConfig,
    DailyPnlRollup,
    Order,
    StrategySignal,
    Trade,
    TradingAccount,
)
from app.security import decrypt_api_credential
from app.services.contracts import ContractSpec
from app.services.currency import CurrencyRateUnavailable, quote_to_inr
from app.services.niyam_client import (
    NiyamAPIError,
    NiyamClient,
    order_id_of,
    position_symbol,
)

logger = logging.getLogger(__name__)


def effective_taker_fee(config: BotConfig, spec: Optional[ContractSpec]) -> float:
    """Prefer the fee the exchange publishes over the stored default."""
    return spec.taker_fee_rate if spec else float(config.taker_fee_rate)


def average_fill(fills: List[Dict[str, Any]], order_id: str) -> Optional[tuple[float, float]]:
    """Return (average price, total fee) over every partial fill of one order."""
    matched = [f for f in fills if order_id and order_id_of(f) == order_id]
    qty = sum(float(f.get("quantity") or 0) for f in matched)
    if qty <= 0:
        return None
    price = sum(float(f["price"]) * float(f["quantity"]) for f in matched) / qty
    fee = sum(abs(float(f.get("fee") or 0)) for f in matched)
    return price, fee


async def reconcile_fill(
    niyam: NiyamClient, api_key: str, api_secret: str, symbol: str, order_id: str
) -> Optional[tuple[float, float]]:
    """Read the real fill price and fee. MARKET fills can lag the order response."""
    for delay in (0.0, 0.7):
        await asyncio.sleep(delay)
        try:
            fills = await niyam.get_trade_history(api_key, api_secret, symbol)
            found = average_fill(fills, order_id)
        except Exception as exc:
            logger.warning("Could not read fills for order %s: %s", order_id, exc)
            return None
        if found:
            return found
    return None


@dataclass
class Stage3Metrics:
    direction: int
    pnl_unrealized: float
    roe_pct: float
    f_paid: float
    f_threshold: float
    pnl_net_est: float


def compute_stage3_metrics(
    side: str,
    entry_price: float,
    mark_price: float,
    quantity: float,
    margin_used: float,
    fills_fees: Optional[List[float]] = None,
    fallback_fee_paid: float = 0.0,
) -> Stage3Metrics:
    """Compute Stage 3 unrealized PnL, ROE%, round-trip fee hurdle, and net estimate."""
    d = 1 if side.upper() == "LONG" else -1
    pnl_unrealized = d * (mark_price - entry_price) * quantity
    roe_pct = (pnl_unrealized / margin_used) * 100.0 if margin_used > 0 else 0.0
    if fills_fees is not None and len(fills_fees) > 0:
        f_paid = sum(abs(float(x)) for x in fills_fees)
    else:
        f_paid = abs(float(fallback_fee_paid))
    f_threshold = 2.0 * f_paid
    pnl_net_est = pnl_unrealized - f_threshold
    return Stage3Metrics(
        direction=d,
        pnl_unrealized=pnl_unrealized,
        roe_pct=roe_pct,
        f_paid=f_paid,
        f_threshold=f_threshold,
        pnl_net_est=pnl_net_est,
    )


def evaluate_stage4_exit(
    exit_mode: str,
    pnl_unrealized: float,
    f_threshold: float,
) -> Optional[str]:
    """Evaluate Stage 4 exit rules.

    - TAKE_PROFIT_ONLY (default): Close if PnL_unrealized > F_threshold
    - SYMMETRIC_BRACKET: Close if abs(PnL_unrealized) > F_threshold
      (TAKE_PROFIT if > +F_threshold; STOP_LOSS if < -F_threshold)
    """
    if exit_mode == "SYMMETRIC_BRACKET":
        if abs(pnl_unrealized) > f_threshold:
            return "TAKE_PROFIT" if pnl_unrealized > f_threshold else "STOP_LOSS"
        return None
    # Default: TAKE_PROFIT_ONLY
    if pnl_unrealized > f_threshold:
        return "TAKE_PROFIT"
    return None


async def upsert_daily_rollup(
    db: AsyncSession,
    account_id: int,
    symbol: str,
    is_dry_run: bool,
    closed_at_ms: int,
    gross_pnl: float,
    total_fees: float,
    net_pnl: float,
) -> None:
    trade_date = datetime.fromtimestamp(closed_at_ms / 1000.0, tz=timezone.utc).date()
    stmt = select(DailyPnlRollup).where(
        and_(
            DailyPnlRollup.account_id == account_id,
            DailyPnlRollup.trade_date == trade_date,
            DailyPnlRollup.symbol == symbol,
            DailyPnlRollup.is_dry_run == is_dry_run,
        )
    )
    res = await db.execute(stmt)
    rollup = res.scalar_one_or_none()
    is_win = net_pnl > 0.0
    if rollup is None:
        rollup = DailyPnlRollup(
            account_id=account_id,
            trade_date=trade_date,
            symbol=symbol,
            is_dry_run=is_dry_run,
            total_trades=1,
            win_count=1 if is_win else 0,
            loss_count=0 if is_win else 1,
            gross_pnl=Decimal(str(round(gross_pnl, 8))),
            total_fees=Decimal(str(round(total_fees, 8))),
            net_pnl=Decimal(str(round(net_pnl, 8))),
        )
        db.add(rollup)
    else:
        rollup.total_trades += 1
        if is_win:
            rollup.win_count += 1
        else:
            rollup.loss_count += 1
        rollup.gross_pnl += Decimal(str(round(gross_pnl, 8)))
        rollup.total_fees += Decimal(str(round(total_fees, 8)))
        rollup.net_pnl += Decimal(str(round(net_pnl, 8)))


async def close_trade_position(
    db: AsyncSession,
    niyam: NiyamClient,
    account: TradingAccount,
    config: BotConfig,
    runtime: AccountRuntimeState,
    trade: Trade,
    exit_price: float,
    exit_reason: str,
    t_now_ms: int,
    spec: Optional[ContractSpec] = None,
    usd_inr: Optional[float] = None,
) -> Trade:
    """Execute Stage 4 close (Dry-Run or Live reduceOnly MARKET) & post-close state updates."""
    from app.services.demo import assert_execution_mode
    await assert_execution_mode(db, account.id, live=not trade.is_dry_run)
    to_inr = quote_to_inr(trade.symbol, usd_inr)
    if trade.is_dry_run and to_inr is None:
        raise CurrencyRateUnavailable()
    side_close = "SELL" if trade.side == "LONG" else "BUY"
    qty = float(trade.quantity)
    entry_price = float(trade.entry_price)
    fee_entry = float(trade.fee_entry)
    fee_exit = abs(exit_price * qty * effective_taker_fee(config, spec))
    exchange_order_id = f"DRY-EXIT-{t_now_ms}-{trade.id}"
    raw_resp: Dict[str, Any] = {"simulated": True, "price": exit_price}

    if not trade.is_dry_run:
        api_key = decrypt_api_credential(account.api_key_encrypted)
        api_secret = decrypt_api_credential(account.api_secret_encrypted)
        resp = await niyam.place_order(
            api_key=api_key,
            api_secret=api_secret,
            symbol=trade.symbol,
            side=side_close,
            quantity=qty,
            order_type="MARKET",
            reduce_only=True,
        )
        raw_resp = resp
        exchange_order_id = order_id_of(resp) or f"LIVE-EXIT-{t_now_ms}-{trade.id}"
        filled = await reconcile_fill(
            niyam, api_key, api_secret, trade.symbol, order_id_of(resp)
        )
        if filled:
            exit_price, fee_exit = filled

    d = 1 if trade.side == "LONG" else -1
    pnl_realized = d * (exit_price - entry_price) * qty
    pnl_net = pnl_realized - (fee_entry + fee_exit)
    margin_used = float(trade.margin_used)
    roe_pct = (pnl_realized / margin_used) * 100.0 if margin_used > 0 else 0.0

    # Stage 4 profitability condition: PnL_unrealized > F_threshold (2 * F_entry)
    f_threshold = 2.0 * fee_entry
    if pnl_realized > f_threshold:
        runtime.l_consecutive = 0
    else:
        runtime.l_consecutive += 1
    runtime.t_last_close_ms = t_now_ms

    trade.exit_price = Decimal(str(round(exit_price, 8)))
    trade.fee_exit = Decimal(str(round(fee_exit, 8)))
    trade.pnl_realized = Decimal(str(round(pnl_realized, 8)))
    trade.pnl_net = Decimal(str(round(pnl_net, 8)))
    trade.roe_pct = Decimal(str(round(roe_pct, 4)))
    trade.exit_reason = exit_reason
    trade.status = "CLOSED"
    trade.closed_at_ms = t_now_ms

    if trade.is_dry_run:
        # The balance is held in INR, so USDT results are converted first.
        account.cached_balance_usdt += Decimal(str(round(pnl_net * to_inr, 8)))

    close_order = Order(
        account_id=account.id,
        trade_id=trade.id,
        exchange_order_id=exchange_order_id,
        symbol=trade.symbol,
        side=side_close,
        order_type="MARKET",
        reduce_only=True,
        quantity=Decimal(str(qty)),
        fill_price=Decimal(str(round(exit_price, 8))),
        fee_paid=Decimal(str(round(fee_exit, 8))),
        status="DRY_RUN" if trade.is_dry_run else "FILLED",
        is_dry_run=trade.is_dry_run,
        raw_response=raw_resp,
        created_at_ms=t_now_ms,
    )
    db.add(close_order)

    await upsert_daily_rollup(
        db=db,
        account_id=account.id,
        symbol=trade.symbol,
        is_dry_run=trade.is_dry_run,
        closed_at_ms=t_now_ms,
        gross_pnl=pnl_realized,
        total_fees=fee_entry + fee_exit,
        net_pnl=pnl_net,
    )
    return trade


async def open_margin_inr(
    db: AsyncSession, account_id: int, is_dry_run: bool, usd_inr: Optional[float]
) -> float:
    """INR margin already locked by open trades of the same mode."""
    rows = await db.execute(
        select(Trade.symbol, Trade.margin_used).where(
            Trade.account_id == account_id,
            Trade.status == "OPEN",
            Trade.is_dry_run.is_(is_dry_run),
        )
    )
    total = 0.0
    for symbol, margin in rows.all():
        rate = quote_to_inr(symbol, usd_inr)
        if rate is None:
            raise CurrencyRateUnavailable()
        total += float(margin) * rate
    return total


async def open_trade_position(
    db: AsyncSession,
    niyam: NiyamClient,
    account: TradingAccount,
    config: BotConfig,
    runtime: AccountRuntimeState,
    symbol: str,
    side: str,  # "LONG" | "SHORT"
    quantity: float,
    entry_price: float,
    leverage: int,
    t_now_ms: int,
    spec: Optional[ContractSpec] = None,
) -> Trade:
    """Execute Stage 2 entry (Dry-Run or Live MARKET order) and persist Trade + Order."""
    from app.services.demo import assert_execution_mode
    await assert_execution_mode(db, account.id, live=not config.dry_run)
    order_side = "BUY" if side == "LONG" else "SELL"
    fee_rate = effective_taker_fee(config, spec)
    notional, _ = compute_margin_required(entry_price, quantity, leverage, fee_rate)
    fee_entry = abs(notional * fee_rate)
    exchange_order_id = f"DRY-ENTRY-{t_now_ms}-{account.id}"
    exchange_pos_id = f"DRY-POS-{t_now_ms}-{account.id}"
    raw_resp: Dict[str, Any] = {"simulated": True, "price": entry_price}

    if not config.dry_run:
        api_key = decrypt_api_credential(account.api_key_encrypted)
        api_secret = decrypt_api_credential(account.api_secret_encrypted)
        # Leverage is stored per contract on the exchange and can also be changed
        # there, so it is set before every entry instead of trusting a local copy.
        await niyam.update_leverage(api_key, api_secret, symbol, leverage)
        runtime.last_leverage_synced = leverage

        resp = await niyam.place_order(
            api_key=api_key,
            api_secret=api_secret,
            symbol=symbol,
            side=order_side,
            quantity=quantity,
            order_type="MARKET",
            reduce_only=False,
        )
        raw_resp = resp
        exchange_order_id = order_id_of(resp) or f"LIVE-ENTRY-{t_now_ms}-{account.id}"
        # Fills carry the order id, so the entry order id is what identifies this trade.
        exchange_pos_id = exchange_order_id
        filled = await reconcile_fill(
            niyam, api_key, api_secret, symbol, order_id_of(resp)
        )
        if filled:
            entry_price, fee_entry = filled
        elif float(resp.get("price") or 0) > 0:
            entry_price = float(resp["price"])

    margin_used = entry_price * quantity / float(max(leverage, 1))

    trade = Trade(
        account_id=account.id,
        exchange_position_id=exchange_pos_id,
        symbol=symbol,
        side=side,
        quantity=Decimal(str(quantity)),
        entry_price=Decimal(str(round(entry_price, 8))),
        margin_used=Decimal(str(round(margin_used, 8))),
        leverage=leverage,
        fee_entry=Decimal(str(round(fee_entry, 8))),
        status="OPEN",
        is_dry_run=config.dry_run,
        opened_at_ms=t_now_ms,
    )
    db.add(trade)
    await db.flush()

    order = Order(
        account_id=account.id,
        trade_id=trade.id,
        exchange_order_id=exchange_order_id,
        symbol=symbol,
        side=order_side,
        order_type="MARKET",
        reduce_only=False,
        quantity=Decimal(str(quantity)),
        fill_price=Decimal(str(round(entry_price, 8))),
        fee_paid=Decimal(str(round(fee_entry, 8))),
        status="DRY_RUN" if config.dry_run else "FILLED",
        is_dry_run=config.dry_run,
        raw_response=raw_resp,
        created_at_ms=t_now_ms,
    )
    db.add(order)
    return trade


async def run_account_cycle(
    db: AsyncSession,
    niyam: NiyamClient,
    account: TradingAccount,
    config: BotConfig,
    runtime: AccountRuntimeState,
    prices: List[float],
    ticker: Dict[str, Any],
    t_now_ms: int,
    spec: Optional[ContractSpec] = None,
    usd_inr: Optional[float] = None,
) -> Dict[str, Any]:
    """Execute one full 4-stage pipeline tick for a single account."""
    symbol = config.symbol
    from app.services.demo import assert_execution_mode
    await assert_execution_mode(db, account.id, live=not config.dry_run)
    # Workspace entries have their own target and exit monitor, including multiple layers.
    from app.models import WorkspacePosition, WorkspaceStrategy
    from app.services.workspace_engine import uncertain_account
    owned = await db.scalar(select(WorkspacePosition.id).join(Trade, Trade.id == WorkspacePosition.trade_id)
        .where(Trade.account_id == account.id, Trade.symbol == symbol, Trade.status == "OPEN").limit(1))
    active_workspace = await db.scalar(select(WorkspaceStrategy.id).where(WorkspaceStrategy.account_id == account.id,
        WorkspaceStrategy.symbol == symbol, WorkspaceStrategy.enabled.is_(True)).limit(1))
    if owned or active_workspace or await uncertain_account(db, account.id):
        return {"account_id": account.id, "action": "WORKSPACE_MANAGED"}
    mark_price = float(ticker.get("markPrice") or ticker.get("lastPrice") or (prices[-1] if prices else 0.0))
    high_24h = float(ticker["highPrice"]) if ticker.get("highPrice") else None
    low_24h = float(ticker["lowPrice"]) if ticker.get("lowPrice") else None
    funding_rate = float(ticker.get("fundingRate") or 0.0)

    # Check open positions in DB (and sync live if not dry-run)
    open_res = await db.execute(
        select(Trade).where(
            and_(
                Trade.account_id == account.id,
                Trade.symbol == symbol,
                Trade.status == "OPEN",
            )
        )
    )
    open_trade = open_res.scalar_one_or_none()

    # Always compute Stage 1 indicators so UI meters stay current
    stage1: Stage1Result = evaluate_stage1(
        symbol=symbol,
        prices=prices,
        high_24h=high_24h,
        low_24h=low_24h,
        funding_rate=funding_rate,
        timestamp_ms=t_now_ms,
    )

    if open_trade is not None:
        # Stage 3 & Stage 4: Track PnL and check exit trigger
        fills_fees: Optional[List[float]] = None
        if not open_trade.is_dry_run:
            try:
                api_key = decrypt_api_credential(account.api_key_encrypted)
                api_secret = decrypt_api_credential(account.api_secret_encrypted)
                fills = await niyam.get_trade_history(api_key, api_secret, symbol)
                entry_fill = average_fill(fills, open_trade.exchange_position_id or "")
                if entry_fill:
                    fills_fees = [entry_fill[1]]
            except Exception as exc:
                logger.warning("Account %s trade-history fetch failed: %s", account.id, exc)

        metrics = compute_stage3_metrics(
            side=open_trade.side,
            entry_price=float(open_trade.entry_price),
            mark_price=mark_price,
            quantity=float(open_trade.quantity),
            margin_used=float(open_trade.margin_used),
            fills_fees=fills_fees,
            fallback_fee_paid=float(open_trade.fee_entry),
        )
        exit_trigger = evaluate_stage4_exit(
            exit_mode=config.exit_mode,
            pnl_unrealized=metrics.pnl_unrealized,
            f_threshold=metrics.f_threshold,
        )
        runtime.last_decision = open_trade.side
        runtime.last_reason = exit_trigger or "POSITION_OPEN_TRACKING"
        runtime.last_cycle_at = datetime.fromtimestamp(t_now_ms / 1000.0, tz=timezone.utc)

        if exit_trigger is not None:
            await close_trade_position(
                db=db,
                niyam=niyam,
                account=account,
                config=config,
                runtime=runtime,
                trade=open_trade,
                exit_price=mark_price,
                exit_reason=exit_trigger,
                t_now_ms=t_now_ms,
                spec=spec,
                usd_inr=usd_inr,
            )
            return {
                "account_id": account.id,
                "action": f"CLOSED_{exit_trigger}",
                "stage1": stage1.to_api_dict(),
                "pnl_unrealized": round(metrics.pnl_unrealized, 4),
            }

        return {
            "account_id": account.id,
            "action": "TRACKING_OPEN",
            "stage1": stage1.to_api_dict(),
            "stage3": {
                "trade_id": open_trade.id,
                "side": open_trade.side,
                "entry_price": float(open_trade.entry_price),
                "mark_price": mark_price,
                "pnl_unrealized": round(metrics.pnl_unrealized, 4),
                "roe_pct": round(metrics.roe_pct, 2),
                "f_threshold": round(metrics.f_threshold, 4),
                "pnl_net_est": round(metrics.pnl_net_est, 4),
            },
        }

    # No open position in DB: check live exchange count if live mode
    live_open_count = 0
    if not config.dry_run:
        try:
            api_key = decrypt_api_credential(account.api_key_encrypted)
            api_secret = decrypt_api_credential(account.api_secret_encrypted)
            live_positions = await niyam.get_open_positions(api_key, api_secret)
            live_open_count = sum(
                1 for p in live_positions if position_symbol(p) == symbol.upper()
            )
        except Exception as exc:
            logger.warning("Account %s open position check failed: %s", account.id, exc)
            live_open_count = 1  # Fail-safe: do not enter if exchange check fails

    final_decision = stage1.decision
    final_reason = stage1.reason
    action = "HOLD"

    if stage1.decision in ("LONG", "SHORT"):
        to_inr = quote_to_inr(symbol, usd_inr)
        if to_inr is None:
            raise CurrencyRateUnavailable()
        from app.services.balances import entry_funds, LiveBalanceUnavailable
        from app.engine.risk_guards import RiskGuardResult
        try:
            funds = await entry_funds(db, account, config.dry_run, niyam, usd_inr)
        except LiveBalanceUnavailable:
            guard = RiskGuardResult(False, "LIVE_BALANCE_UNAVAILABLE", 0, 0, 0)
        else:
            guard = check_pre_entry_guards(
                symbol=symbol,
                open_positions_count=live_open_count,
                t_now_ms=t_now_ms,
                t_last_close_ms=runtime.t_last_close_ms,
                cooldown_seconds=config.cooldown_seconds,
                l_consecutive=runtime.l_consecutive,
                l_max=config.max_consecutive_losses,
                entry_price=mark_price,
                requested_quantity=float(config.order_quantity),
                leverage=config.leverage,
                taker_fee_rate=effective_taker_fee(config, spec),
                available_balance=funds.available_inr / to_inr,
                spec=spec,
                require_spec=not config.dry_run,
            )
        if guard.passed:
            await open_trade_position(
                db=db,
                niyam=niyam,
                account=account,
                config=config,
                runtime=runtime,
                symbol=symbol,
                side=stage1.decision,
                quantity=guard.rounded_quantity,
                entry_price=mark_price,
                leverage=config.leverage,
                t_now_ms=t_now_ms,
                spec=spec,
            )
            action = f"OPENED_{stage1.decision}"
        else:
            final_decision = "HOLD"
            final_reason = guard.reason
            action = f"BLOCKED_{guard.reason}"

    runtime.last_decision = final_decision
    runtime.last_reason = final_reason
    runtime.last_cycle_at = datetime.fromtimestamp(t_now_ms / 1000.0, tz=timezone.utc)

    signal_row = StrategySignal(
        account_id=account.id,
        symbol=symbol,
        decision=final_decision,
        reason=final_reason,
        s_long=stage1.s_long,
        s_short=stage1.s_short,
        block_long=stage1.block_long,
        block_short=stage1.block_short,
        price=Decimal(str(round(stage1.price, 8))),
        ema_9=Decimal(str(round(stage1.ema_9, 8))) if stage1.ema_9 is not None else None,
        ema_21=Decimal(str(round(stage1.ema_21, 8))) if stage1.ema_21 is not None else None,
        spread_pct=(
            Decimal(str(round(stage1.spread_pct, 6)))
            if stage1.spread_pct is not None
            else None
        ),
        rsi_14=(
            Decimal(str(round(stage1.rsi_14, 4))) if stage1.rsi_14 is not None else None
        ),
        range_r=(
            Decimal(str(round(stage1.range_r, 4))) if stage1.range_r is not None else None
        ),
        funding_rate=Decimal(str(round(stage1.funding_rate, 8))),
        timestamp_ms=t_now_ms,
    )
    db.add(signal_row)

    return {
        "account_id": account.id,
        "action": action,
        "stage1": stage1.to_api_dict(),
    }
