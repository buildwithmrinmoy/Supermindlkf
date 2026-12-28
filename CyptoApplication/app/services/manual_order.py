"""Shared checks for manual orders, so the preview and the real order never disagree."""

from dataclasses import dataclass
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.engine.executor import effective_taker_fee, open_margin_inr
from app.engine.risk_guards import (
    RiskGuardResult,
    check_order_limits,
    estimate_liquidation_price,
)
from app.models import Trade, TradingAccount
from app.schemas import ManualOrderRequest
from app.services.contracts import ContractSpec
from app.services.currency import CurrencyRateUnavailable, quote_to_inr
from app.services.scheduler import BotSchedulerService
from app.services.trading_errors import EXCHANGE_FAILURES, describe_guard, to_http_error


@dataclass
class PreparedOrder:
    account: TradingAccount
    symbol: str
    side: str
    quantity: float
    leverage: int
    mark_price: float
    fee_rate: float
    spec: Optional[ContractSpec]
    guard: RiskGuardResult
    available_inr: float
    to_inr: float
    usd_inr: Optional[float]
    problem: Optional[str]
    problem_status: int = 400

    def preview(self) -> dict:
        notional = self.mark_price * self.quantity
        margin = notional / self.leverage
        fee = notional * self.fee_rate
        liquidation = estimate_liquidation_price(
            self.side, self.mark_price, self.leverage, self.spec
        )
        return {
            "symbol": self.symbol,
            "side": self.side,
            "is_dry_run": self.account.bot_config.dry_run,
            "account_label": self.account.label,
            "quantity": self.quantity,
            "leverage": self.leverage,
            "mark_price": self.mark_price,
            "usd_inr": self.usd_inr,
            "notional": round(notional * self.to_inr, 2),
            "margin": round(margin * self.to_inr, 2),
            "entry_fee": round(fee * self.to_inr, 2),
            "round_trip_fee": round(2 * fee * self.to_inr, 2),
            "round_trip_fee_pct_of_margin": round(
                2 * self.fee_rate * self.leverage * 100, 2
            ),
            "available": round(self.available_inr, 2),
            "available_after": round(self.available_inr - (margin + fee) * self.to_inr, 2),
            "liquidation_price_est": liquidation,
            "contract": self.spec.to_public_dict() if self.spec else None,
            "problem": self.problem,
        }


async def prepare_manual_order(
    db: AsyncSession,
    scheduler: BotSchedulerService,
    user_id: int,
    payload: ManualOrderRequest,
) -> PreparedOrder:
    acct = (
        await db.execute(
            select(TradingAccount)
            .options(
                selectinload(TradingAccount.bot_config),
                selectinload(TradingAccount.runtime_state),
            )
            .where(
                TradingAccount.id == payload.account_id,
                TradingAccount.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if not acct or not acct.bot_config:
        raise HTTPException(status_code=404, detail="Account not found")
    config = acct.bot_config
    from app.services.demo import assert_execution_mode
    await assert_execution_mode(db, acct.id, live=not config.dry_run)
    from app.services.workspace_engine import uncertain_account
    if await uncertain_account(db, acct.id):
        raise HTTPException(409, "A strategy order needs review. Reconcile exchange positions and fills before placing another order.")
    symbol = payload.symbol.upper().strip()
    leverage = payload.leverage or config.leverage
    spec = await scheduler.contracts.get(symbol)

    try:
        ticker = await scheduler.market.get_ticker_cached(symbol)
        usd_inr = await scheduler.market.get_usd_inr_rate()
        to_inr = quote_to_inr(symbol, usd_inr)
        if to_inr is None:
            raise CurrencyRateUnavailable()
        from app.services.balances import entry_funds
        funds = await entry_funds(db, acct, config.dry_run, scheduler.niyam, usd_inr)
    except EXCHANGE_FAILURES as exc:
        raise to_http_error(exc) from exc

    mark = float(ticker["markPrice"])
    fee_rate = effective_taker_fee(config, spec)
    available_inr = funds.available_inr
    guard = check_order_limits(
        symbol=symbol,
        entry_price=mark,
        requested_quantity=payload.quantity,
        leverage=leverage,
        taker_fee_rate=fee_rate,
        available_balance=available_inr / to_inr,
        spec=spec,
        require_spec=not config.dry_run,
    )

    problem, status = None, 400
    if not guard.passed:
        problem = describe_guard(guard, symbol, spec, available_inr / to_inr)
    elif guard.rounded_quantity != payload.quantity:
        step = spec.qty_step if spec else 0.001
        problem = f"Quantity for {symbol} must be in steps of {step:g}."

    # A symbol should have one open trade, but older data may hold more than one.
    existing = (
        (
            await db.execute(
                select(Trade).where(
                    Trade.account_id == acct.id,
                    Trade.symbol == symbol,
                    Trade.status == "OPEN",
                )
            )
        )
        .scalars()
        .first()
    )
    if existing:
        status = 409
        problem = (
            f"You already have an open {existing.side} position in {symbol}. "
            "Close it before opening a new one."
        )

    return PreparedOrder(
        account=acct,
        symbol=symbol,
        side=payload.side,
        quantity=payload.quantity,
        leverage=leverage,
        mark_price=mark,
        fee_rate=fee_rate,
        spec=spec,
        guard=guard,
        available_inr=available_inr,
        to_inr=to_inr,
        usd_inr=usd_inr,
        problem=problem,
        problem_status=status,
    )
