"""Plain-language messages for guard results and exchange failures."""

from typing import Optional

import httpx
from fastapi import HTTPException

from app.engine.risk_guards import RiskGuardResult
from app.services.contracts import ContractSpec
from app.services.currency import CurrencyRateUnavailable
from app.services.niyam_client import NiyamAPIError, OrderOutcomeUnknown
from app.services.balances import LiveBalanceUnavailable

EXCHANGE_FAILURES = (
    LiveBalanceUnavailable,
    NiyamAPIError,
    OrderOutcomeUnknown,
    CurrencyRateUnavailable,
    httpx.HTTPError,
)


def _num(value: float) -> str:
    return f"{value:,.8f}".rstrip("0").rstrip(".")


def describe_guard(
    guard: RiskGuardResult,
    symbol: str,
    spec: Optional[ContractSpec],
    available_balance: float,
) -> str:
    cur = "$" if symbol.endswith("USDT") else "₹"
    if guard.reason == "INSUFFICIENT_BALANCE":
        return (
            f"Not enough balance. This order needs {cur}{guard.margin_required:,.2f} "
            f"but {cur}{max(0.0, available_balance):,.2f} is free. Lower the quantity, "
            "or update your balance in My Account."
        )
    if guard.reason == "CONTRACT_LIMITS_UNAVAILABLE":
        return (
            f"Niyam's trading limits for {symbol} are not available, so live orders "
            "are blocked. The scrip may not be listed, or the exchange is unreachable."
        )
    if spec is None:
        return f"Enter a valid quantity for {symbol}."
    if guard.reason == "LEVERAGE_ABOVE_LIMIT":
        return f"{symbol} allows up to {spec.max_leverage}x leverage on Niyam."
    if guard.reason == "ABOVE_MAX_QUANTITY":
        return f"Maximum quantity for one {symbol} order is {_num(spec.max_qty)}."
    if guard.reason == "BELOW_MIN_NOTIONAL":
        return (
            f"Order value is {cur}{guard.notional:,.2f}. Niyam's minimum for "
            f"{symbol} is {cur}{spec.min_notional:,.2f}. Increase the quantity."
        )
    return (
        f"Minimum quantity for {symbol} is {_num(spec.min_qty)}, "
        f"in steps of {_num(spec.qty_step)}."
    )


def to_http_error(exc: Exception, action: str = "order") -> HTTPException:
    if isinstance(exc, LiveBalanceUnavailable):
        return HTTPException(503, str(exc))
    if isinstance(exc, OrderOutcomeUnknown):
        return HTTPException(
            504,
            f"Niyam did not confirm this {action}, so it may or may not have gone through. "
            "Check your positions on Niyam before trying again.",
        )
    if isinstance(exc, CurrencyRateUnavailable):
        return HTTPException(503, str(exc))
    if isinstance(exc, NiyamAPIError):
        if exc.error_type == "IP_NOT_WHITELISTED":
            return HTTPException(
                403, "This server's IP is not whitelisted on Niyam. Add it in your Niyam API settings."
            )
        if exc.error_type == "INVALID_KEYS":
            return HTTPException(
                403, f"Niyam refused your API key ({exc.message}). Check the key and its trade permission in My Account."
            )
        if exc.status_code == 429:
            return HTTPException(503, "Niyam's request limit was reached. Wait a minute and try again.")
        if exc.status_code < 500:
            return HTTPException(400, f"Niyam rejected this {action}: {exc.message}")
        return HTTPException(502, f"Niyam had a server error: {exc.message}")
    return HTTPException(502, f"Could not reach Niyam, so no {action} was placed. Try again shortly.")
