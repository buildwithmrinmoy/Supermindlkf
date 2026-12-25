"""Stage 2: Pre-Entry Risk Guards & Margin Sizing Calculator."""

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal
from typing import Optional

from app.services.contracts import ContractSpec

# Used only for simulated orders while exchange limits are unavailable.
FALLBACK_QTY_STEP = 0.001


def round_quantity_to_step(
    symbol: str, quantity: float, spec: Optional[ContractSpec] = None
) -> float:
    """Round down to the contract step. Returns 0.0 when below the minimum quantity."""
    step = spec.qty_step if spec else FALLBACK_QTY_STEP
    min_qty = spec.min_qty if spec else FALLBACK_QTY_STEP
    # Decimal avoids float errors such as 0.3 / 0.1 == 2.9999999999999996
    step_d = Decimal(str(step))
    steps = (Decimal(str(quantity)) / step_d).to_integral_value(rounding=ROUND_DOWN)
    rounded = float(steps * step_d)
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


def estimate_liquidation_price(
    side: str, entry_price: float, leverage: int, spec: Optional[ContractSpec]
) -> Optional[float]:
    """Estimate only: loss that leaves the maintenance share of the initial margin."""
    if spec is None or leverage < 1:
        return None
    usable = 1.0 - spec.maintenance_pct(leverage) / 100.0
    move = entry_price * usable / leverage
    return max(0.0, entry_price - move if side == "LONG" else entry_price + move)


@dataclass
class RiskGuardResult:
    passed: bool
    reason: str
    rounded_quantity: float
    notional: float
    margin_required: float


def _blocked(
    reason: str, qty: float = 0.0, notional: float = 0.0, margin: float = 0.0
) -> RiskGuardResult:
    return RiskGuardResult(False, reason, qty, notional, margin)


def check_order_limits(
    symbol: str,
    entry_price: float,
    requested_quantity: float,
    leverage: int,
    taker_fee_rate: float,
    available_balance: float,
    spec: Optional[ContractSpec] = None,
    require_spec: bool = False,
) -> RiskGuardResult:
    """Contract limits + margin sizing, shared by the bot and manual orders."""
    if spec is None and require_spec:
        return _blocked("CONTRACT_LIMITS_UNAVAILABLE")
    if spec is not None and leverage > spec.max_leverage:
        return _blocked("LEVERAGE_ABOVE_LIMIT")

    qty = round_quantity_to_step(symbol, requested_quantity, spec)
    if qty <= 0.0 or entry_price <= 0.0:
        return _blocked("INVALID_QUANTITY_OR_PRICE")
    if spec is not None and qty > spec.max_qty:
        return _blocked("ABOVE_MAX_QUANTITY", qty)

    notional, margin_required = compute_margin_required(
        entry_price=entry_price,
        quantity=qty,
        leverage=leverage,
        taker_fee_rate=taker_fee_rate,
    )
    if spec is not None and notional < spec.min_notional:
        return _blocked("BELOW_MIN_NOTIONAL", qty, notional, margin_required)
    if available_balance < margin_required:
        return _blocked("INSUFFICIENT_BALANCE", qty, notional, margin_required)
    return RiskGuardResult(True, "GUARDS_PASSED", qty, notional, margin_required)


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
    spec: Optional[ContractSpec] = None,
    require_spec: bool = False,
) -> RiskGuardResult:
    """All 3 risk guards + contract limits + margin sizing must pass before entry."""
    # Guard 1: Single Position Rule N_open(symbol) == 0
    if open_positions_count > 0:
        return _blocked("OPEN_POSITION_EXISTS")

    # Guard 2: Post-Close Cooldown (t_now - t_last_close >= T_cooldown)
    if t_last_close_ms > 0:
        elapsed_sec = (t_now_ms - t_last_close_ms) / 1000.0
        if elapsed_sec < float(cooldown_seconds):
            return _blocked("COOLDOWN_ACTIVE")

    # Guard 3: Consecutive Loss Circuit Breaker (L_consecutive < L_max)
    if l_consecutive >= l_max:
        return _blocked("CIRCUIT_BREAKER_TRIPPED")

    return check_order_limits(
        symbol=symbol,
        entry_price=entry_price,
        requested_quantity=requested_quantity,
        leverage=leverage,
        taker_fee_rate=taker_fee_rate,
        available_balance=available_balance,
        spec=spec,
        require_spec=require_spec,
    )
