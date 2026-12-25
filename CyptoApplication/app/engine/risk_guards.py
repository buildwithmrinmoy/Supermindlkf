"""Stage 2: Pre-Entry Risk Guards & Margin Sizing Calculator."""

import math
from dataclasses import dataclass
from typing import Dict, Tuple


SYMBOL_SPECS: Dict[str, Tuple[float, float]] = {
    # symbol: (min_qty, step_size)
    "BTCINR": (0.001, 0.001),
    "ETHINR": (0.01, 0.01),
    "SOLINR": (0.1, 0.1),
    "BNBINR": (0.01, 0.01),
    "BTCUSDT": (0.001, 0.001),
    "ETHUSDT": (0.01, 0.01),
    "SOLUSDT": (0.1, 0.1),
    "BNBUSDT": (0.01, 0.01),
    "XRPUSDT": (1.0, 1.0),
    "ADAUSDT": (1.0, 1.0),
    "DOGEUSDT": (1.0, 1.0),
}


def round_quantity_to_step(symbol: str, quantity: float) -> float:
    min_qty, step = SYMBOL_SPECS.get(symbol.upper(), (0.001, 0.001))
    if quantity < min_qty:
        return 0.0
    steps = math.floor(quantity / step)
    rounded = round(steps * step, 8)
    return rounded if rounded >= min_qty else 0.0


def compute_margin_required(
    entry_price: float,
    quantity: float,
    leverage: int,
    taker_fee_rate: float,
) -> tuple[float, float]:
    """Return (notional, margin_required):
    Notional = P_entry * Q
    Margin_required ≈ (Notional / Leverage) + (Notional * r_taker)
    """
    notional = entry_price * quantity
    margin_required = (notional / float(max(leverage, 1))) + (notional * taker_fee_rate)
    return notional, margin_required


@dataclass
class RiskGuardResult:
    passed: bool
    reason: str
    rounded_quantity: float
    notional: float
    margin_required: float


def check_pre_entry_guards(
    symbol: str,
    open_positions_count: int,
    t_now_ms: int,
    t_last_close_ms: int,
    cooldown_seconds: int,
    l_consecutive: int,
    l_max: int,
    entry_price: float,
    requested_quantity: float,
    leverage: int,
    taker_fee_rate: float,
    available_balance: float,
) -> RiskGuardResult:
    """All 3 risk guards + margin sizing check must pass before entry."""
    # Guard 1: Single Position Rule N_open(symbol) == 0
    if open_positions_count > 0:
        return RiskGuardResult(
            passed=False,
            reason="OPEN_POSITION_EXISTS",
            rounded_quantity=0.0,
            notional=0.0,
            margin_required=0.0,
        )

    # Guard 2: Post-Close Cooldown (t_now - t_last_close >= T_cooldown)
    if t_last_close_ms > 0:
        elapsed_sec = (t_now_ms - t_last_close_ms) / 1000.0
        if elapsed_sec < float(cooldown_seconds):
            return RiskGuardResult(
                passed=False,
                reason="COOLDOWN_ACTIVE",
                rounded_quantity=0.0,
                notional=0.0,
                margin_required=0.0,
            )

    # Guard 3: Consecutive Loss Circuit Breaker (L_consecutive < L_max)
    if l_consecutive >= l_max:
        return RiskGuardResult(
            passed=False,
            reason="CIRCUIT_BREAKER_TRIPPED",
            rounded_quantity=0.0,
            notional=0.0,
            margin_required=0.0,
        )

    # Margin Sizing & Rounding
    qty = round_quantity_to_step(symbol, requested_quantity)
    if qty <= 0.0 or entry_price <= 0.0:
        return RiskGuardResult(
            passed=False,
            reason="INVALID_QUANTITY_OR_PRICE",
            rounded_quantity=0.0,
            notional=0.0,
            margin_required=0.0,
        )

    notional, margin_required = compute_margin_required(
        entry_price=entry_price,
        quantity=qty,
        leverage=leverage,
        taker_fee_rate=taker_fee_rate,
    )
    if available_balance < margin_required:
        return RiskGuardResult(
            passed=False,
            reason="INSUFFICIENT_BALANCE",
            rounded_quantity=qty,
            notional=notional,
            margin_required=margin_required,
        )

    return RiskGuardResult(
        passed=True,
        reason="GUARDS_PASSED",
        rounded_quantity=qty,
        notional=notional,
        margin_required=margin_required,
    )
