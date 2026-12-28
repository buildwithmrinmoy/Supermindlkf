"""Plain-language view of the Stage 1 score. It only describes the result; it never changes it."""

import time
from typing import Any, Dict, List, Optional

from app.engine.strategy import Stage1Result, evaluate_stage1

POINTS_NEEDED = 4
MAX_POINTS = 5

REASON_TEXT: Dict[str, str] = {
    # Signal
    "SIGNAL_CONFIRMED_LONG": "Buy signal: enough checks agree that price is rising.",
    "SIGNAL_CONFIRMED_SHORT": "Sell signal: enough checks agree that price is falling.",
    "WARMUP_INSUFFICIENT": "Collecting prices. The bot needs 21 price samples first.",
    "DEAD_ZONE_EMA_SPREAD": "No clear trend right now, so the bot is waiting.",
    "RSI_EXHAUSTION_BLOCK": "The move may be overdone, so the bot is not joining it now.",
    "RANGE_SR_BLOCK": "Price is too close to its 24-hour high or low to enter safely.",
    "CONFLICTING_SIGNALS": "Some checks say buy and others say sell, so the bot is waiting.",
    "INSUFFICIENT_SCORE": "There is a trend, but fewer than 4 of 5 points agree with it.",
    # Risk checks and position state
    "NOT_STARTED": "The bot has not run yet.",
    "POSITION_OPEN_TRACKING": "A position is open. The bot is watching it for the exit.",
    "OPEN_POSITION_EXISTS": "A position is already open on this scrip.",
    "COOLDOWN_ACTIVE": "Waiting for the set time after the last trade.",
    "CIRCUIT_BREAKER_TRIPPED": "Paused: too many losses in a row. Reset the loss counter to continue.",
    "INSUFFICIENT_BALANCE": "Not enough free balance for this order.",
    "LIVE_BALANCE_UNAVAILABLE": "Live entries are unavailable until Niyam's authoritative balance integration is verified. Existing exits remain monitored.",
    "CONTRACT_LIMITS_UNAVAILABLE": "Niyam's trading limits are unavailable, so live orders are blocked.",
    "LEVERAGE_ABOVE_LIMIT": "Leverage is above Niyam's limit for this scrip.",
    "ABOVE_MAX_QUANTITY": "Quantity is above Niyam's limit for one order.",
    "BELOW_MIN_NOTIONAL": "Order value is below Niyam's minimum.",
    "INVALID_QUANTITY_OR_PRICE": "The quantity or price is not valid.",
    "GUARDS_PASSED": "All safety checks passed.",
    "TAKE_PROFIT": "Closed in profit.",
    "STOP_LOSS": "Closed at the stop loss.",
    "MANUAL_CLOSE": "Closed by you.",
}


def reason_text(code: Optional[str]) -> str:
    if not code:
        return ""
    return REASON_TEXT.get(code, code.replace("_", " ").capitalize())


def _trend(r: Stage1Result) -> Optional[str]:
    if r.spread_pct is None or r.ema_21 is None:
        return None
    if r.spread_pct > 0.15 and r.price > r.ema_21:
        return "LONG"
    if r.spread_pct < -0.15 and r.price < r.ema_21:
        return "SHORT"
    return None


def trend_of(closes: List[float]) -> Optional[str]:
    """LONG, SHORT or FLAT by the bot's own trend rule; None without enough candles."""
    r = evaluate_stage1("", closes, None, None, None, 0)
    return None if r.spread_pct is None else _trend(r) or "FLAT"


def market_signal(symbol: str, prices: List[float], ticker: Dict[str, Any]) -> Dict[str, Any]:
    """The bot's Stage 1 result for a scrip, with its plain-language explanation."""
    stage1 = evaluate_stage1(
        symbol=symbol,
        prices=prices,
        high_24h=float(ticker.get("highPrice") or 0) or None,
        low_24h=float(ticker.get("lowPrice") or 0) or None,
        funding_rate=float(ticker.get("fundingRate") or 0.0),
        timestamp_ms=int(time.time() * 1000),
    )
    return {
        **stage1.to_api_dict(),
        "explained": explain_stage1(
            stage1,
            funding_known=ticker.get("fundingRate") is not None,
            range_known=bool(ticker.get("highPrice") and ticker.get("lowPrice")),
        ),
    }


def explain_stage1(
    r: Stage1Result, funding_known: bool = True, range_known: bool = True
) -> Dict[str, Any]:
    """Points per factor. For each side they always add up to the engine's own score."""
    warm = r.spread_pct is not None and r.rsi_14 is not None and r.range_r is not None
    trend = _trend(r)

    def factor(key: str, name: str, maximum: int, long: int, short: int, note: str) -> Dict[str, Any]:
        return {"key": key, "name": name, "max": maximum, "long": long, "short": short, "note": note}

    if not warm:
        note = "Collecting prices"
        factors = [
            factor("trend", "Trend", 2, 0, 0, note),
            factor("momentum", "Momentum", 1, 0, 0, note),
            factor("range", "Place in 24h range", 1, 0, 0, note),
            factor("funding", "Funding rate", 1, 0, 0, note),
        ]
    else:
        factors = _scored_factors(r, trend, funding_known, range_known, factor)

    return {
        "needed": POINTS_NEEDED,
        "max": MAX_POINTS,
        "reason_text": reason_text(r.reason),
        "factors": factors,
    }


def _scored_factors(r, trend, funding_known, range_known, factor) -> List[Dict[str, Any]]:
    with_trend = {"LONG": (1, 0), "SHORT": (0, 1), None: (0, 0)}[trend]

    trend_note = {
        "LONG": "Rising",
        "SHORT": "Falling",
        None: "Flat: averages are less than 0.15% apart"
        if abs(r.spread_pct) <= 0.15
        else "Not confirmed by the latest price",
    }[trend]

    rsi = r.rsi_14
    if rsi > 68:
        rsi_note = "Very high: buying is blocked"
    elif rsi < 32:
        rsi_note = "Very low: selling is blocked"
    else:
        rsi_note = {
            (True, True): "Fits both buy and sell",
            (True, False): "Fits a buy",
            (False, True): "Fits a sell",
        }[(rsi >= 45, rsi <= 55)]

    pos = r.range_r
    if not range_known:
        range_note = "24h high and low not available. Counted as the middle"
    elif pos > 0.85:
        range_note = "Near the 24h high: buying is blocked"
    elif pos < 0.15:
        range_note = "Near the 24h low: selling is blocked"
    else:
        range_note = "Safe distance from the 24h high and low"
    in_range = 0.15 <= pos <= 0.85

    f = r.funding_rate
    if f < -0.0002:
        funding_points, funding_note = (1, 0), "Negative: favours a buy"
    elif f > 0.0002:
        funding_points, funding_note = (0, 1), "High: favours a sell"
    else:
        funding_points, funding_note = with_trend, "Neutral: point follows the trend"
    if not funding_known:
        funding_note = "Not available from Niyam. Counted as neutral"

    return [
        factor("trend", "Trend", 2, with_trend[0] * 2, with_trend[1] * 2, trend_note),
        factor("momentum", "Momentum", 1, int(45 <= rsi <= 68), int(32 <= rsi <= 55), rsi_note),
        factor("range", "Place in 24h range", 1, *(with_trend if in_range else (0, 0)), range_note),
        factor("funding", "Funding rate", 1, *funding_points, funding_note),
    ]
