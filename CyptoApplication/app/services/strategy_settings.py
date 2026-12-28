"""Workspace contracts and Decimal calculations shared by preview and execution."""

from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

KINDS = ["CMP", "ATP", "FIXED", "HIGH_LOW", "REVERSE", "CLOSE"]
Kind = Literal["CMP", "ATP", "FIXED", "HIGH_LOW", "REVERSE", "CLOSE"]

COLUMNS = [
    ("name", "Strategy", True), ("symbol", "Instrument", True),
    ("kind", "Type", True), ("direction", "Buy / Sell", True),
    ("status", "Status", True), ("ltp", "LTP", True),
    ("quantity", "Quantity", True), ("interval", "Fixed Min", True),
    ("difference", "Fixed Diff", False), ("target", "Buy & Sell Target", True),
    ("next_due", "Next trade", True), ("net_qty", "Net quantity", False),
    ("entry_price", "Average entry", False), ("pnl", "Open P/L", True),
    ("leverage", "Leverage", False), ("margin", "Margin used", False),
    ("entries", "Entries", False), ("max_orders", "Order limit", False),
    ("maker_fee", "Est. maker round trip", False), ("taker_fee", "Est. taker round trip", False),
    ("reference", "Reference price", False), ("high", "24h high", False),
    ("low", "24h low", False), ("revision", "Revision", False),
    ("account", "Account", False), ("reason", "Last activity", False),
]

# Original top-grid labels, backed by the documented workspace equivalents.
LEGACY_COLUMNS = [
    ("quantity", "Qty"), ("start_quantity", "SSQ Start Qty"), ("interval", "Fixed Min"),
    ("max_position_quantity", "Max Po Range"), ("position_cut_extra", "Po Cut at Extra"),
    ("start_delay_seconds", "Strant Second"), ("difference", "Fixed Diff"),
    ("is_hl", "Is HL"), ("fixed_min_enabled", "IsEvery"), ("cmp_by_time", "Cmp By Time"),
    ("initial_stop_pct", "ITC %"), ("buy_target", "Buy Tgt"), ("sell_target", "Sell Tgt"),
    ("trailing_activation_pct", "Tgt 1"), ("quantity_divisor", "Divides"),
    ("stop_loss_pct", "StopLoss"), ("every_min", "After Every Min"),
    ("advance_buy_pct", "Diff 1st/Adv buy"), ("advance_sell_pct", "Diff 2nd/Adv Sell"),
    ("fixed_price", "Fixed Price"), ("max_orders", "No. of Orders"), ("product", "Mis/CNC"),
    ("basket_profit_pct", "Cut Profit %"), ("increment_quantity", "Incre Lot"),
    ("max_entry_quantity", "Max Incre Lot"), ("averaging_gap_pct", "Average %"),
    ("square_off_time", "Sq off Time"), ("extra_orders", "Extra Orders (M25 P25)"),
    ("use_target", "SL TGT"), ("trailing_start_seconds", "Initial 1 SLTT"),
    ("pending_only", "Pending Order Only"), ("trailing_wait_seconds", "SLTT Second"),
    ("profit_lock_pct", "MST ITC - TC %"), ("cut_stop_loss", "Cut SL"),
    ("max_margin_pct", "Margin %"), ("max_open_entries", "Margin Counter"),
    ("ssq_timer_seconds", "SSQ Timer"), ("ssq_pct", "SSQ %"), ("fixed_min_pct", "FM %"),
    ("close_extra_position", "Close Extra Po"), ("close_restart_pct", "Close Restart %"),
    ("close_as_net_position", "Close as Net Position"), ("close_target_pct", "Close Tgt %"),
    ("save", "Save"),
]
for key, label in LEGACY_COLUMNS:
    existing = next((i for i, c in enumerate(COLUMNS) if c[0] == key), None)
    if existing is None:
        COLUMNS.append((key, label, False))
    else:
        _, _, visible = COLUMNS[existing]
        COLUMNS[existing] = (key, label, visible)


def default_columns():
    return [{"id": key, "label": label, "visible": visible} for key, label, visible in COLUMNS]


class ColumnSetting(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    label: str = Field(min_length=1, max_length=40)
    visible: bool = True


class GridPreferences(BaseModel):
    columns: list[ColumnSetting] = Field(default_factory=lambda: [ColumnSetting(**c) for c in default_columns()], max_length=80)
    density: Literal["comfortable", "compact"] = "comfortable"

    @model_validator(mode="after")
    def valid_columns(self):
        known = {key for key, _, _ in COLUMNS}
        ids = [c.id for c in self.columns]
        if len(ids) != len(set(ids)) or any(key not in known for key in ids):
            raise ValueError("Choose unique, supported grid columns.")
        if not any(c.id == "name" and c.visible for c in self.columns):
            raise ValueError("Keep the Strategy column visible.")
        return self


class StrategySettings(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    direction: Literal["BUY", "SELL", "BOTH"] = "BUY"
    quantity: Decimal = Field(default=Decimal("0.01"), gt=0, le=100000000)
    leverage: int = Field(default=5, ge=1, le=1000)
    fixed_price: Decimal = Field(default=Decimal("0"), ge=0)
    difference_source: Literal["percent", "amount"] = "percent"
    difference_pct: Decimal = Field(default=Decimal("0.3"), ge=0, le=99)
    difference_amount: Decimal = Field(default=Decimal("0"), ge=0)
    target_source: Literal["percent", "amount"] = "percent"
    target_pct: Decimal = Field(default=Decimal("0.5"), gt=0, le=99)
    target_amount: Decimal = Field(default=Decimal("0"), ge=0)
    amount_basis: Literal["price", "profit"] = "price"
    fixed_min_enabled: bool = True
    interval_minutes: int = Field(default=3, ge=1, le=1440)
    max_orders: int = Field(default=10, ge=1, le=100000)
    max_open_entries: int = Field(default=3, ge=1, le=20)
    start_quantity: Decimal = Field(default=Decimal("0"), ge=0)
    quantity_divisor: int = Field(default=1, ge=1, le=1000)
    max_position_quantity: Decimal = Field(default=Decimal("0"), ge=0)
    position_cut_extra: Decimal = Field(default=Decimal("0"), ge=0)
    start_delay_seconds: int = Field(default=0, ge=0, le=86400)
    initial_stop_pct: Decimal = Field(default=Decimal("0"), ge=0, le=99)
    trailing_activation_pct: Decimal = Field(default=Decimal("0"), ge=0, le=99)
    advance_buy_pct: Decimal = Field(default=Decimal("0"), ge=0, le=99)
    advance_sell_pct: Decimal = Field(default=Decimal("0"), ge=0, le=99)
    basket_profit_pct: Decimal = Field(default=Decimal("0"), ge=0, le=99)
    increment_quantity: Decimal = Field(default=Decimal("0"), ge=0)
    max_entry_quantity: Decimal = Field(default=Decimal("0"), ge=0)
    averaging_gap_pct: Decimal = Field(default=Decimal("0"), ge=0, le=99)
    extra_orders: int = Field(default=0, ge=0, le=100)
    use_target: bool = True
    trailing_start_seconds: int = Field(default=0, ge=0, le=86400)
    pending_only: bool = False
    trailing_wait_seconds: int = Field(default=0, ge=0, le=86400)
    profit_lock_pct: Decimal = Field(default=Decimal("0"), ge=0, le=99)
    cut_stop_loss: bool = True
    max_margin_pct: Decimal = Field(default=Decimal("100"), gt=0, le=100)
    ssq_timer_seconds: int = Field(default=0, ge=0, le=86400)
    ssq_pct: Decimal = Field(default=Decimal("0"), ge=0, le=99)
    fixed_min_pct: Decimal = Field(default=Decimal("0"), ge=0, le=99)
    close_extra_position: bool = False
    close_restart_pct: Decimal = Field(default=Decimal("0"), ge=0, le=99)
    close_as_net_position: bool = False
    close_target_pct: Decimal = Field(default=Decimal("0"), ge=0, le=99)
    max_consecutive_losses: int = Field(default=3, ge=1, le=20)
    cooldown_seconds: int = Field(default=30, ge=0, le=86400)
    stop_loss_pct: Decimal = Field(default=Decimal("1"), ge=0, le=99)
    trailing_pct: Decimal = Field(default=Decimal("0"), ge=0, le=99)
    square_off_time: Optional[str] = Field(default=None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    surcharge_pct: Decimal = Field(default=Decimal("25"), ge=0, le=100)
    rules_acknowledged: bool = False
    notes: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def targets(self):
        if self.target_source == "amount" and self.target_amount <= 0:
            raise ValueError("Buy & Sell Target must be greater than zero.")
        if not self.use_target and not (self.cut_stop_loss and (self.stop_loss_pct > 0 or self.initial_stop_pct > 0)) and not self.trailing_pct and not self.square_off_time and not self.basket_profit_pct and not self.close_target_pct:
            raise ValueError("Keep at least one target, stop, trailing exit or square-off time enabled.")
        if self.increment_quantity > 0 and self.max_entry_quantity <= 0:
            raise ValueError("Set a maximum entry quantity before enabling quantity increases.")
        return self


class StrategyInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    account_id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=80)
    symbol: str = Field(pattern=r"^[A-Z0-9]{4,24}$")
    kind: Kind
    settings: StrategySettings = Field(default_factory=StrategySettings)
    revision: Optional[int] = Field(default=None, ge=1)
    strategy_id: Optional[int] = Field(default=None, ge=1)


def entry_quantity(settings, entry_count=0):
    base = settings.start_quantity if entry_count == 0 and settings.start_quantity > 0 else settings.quantity
    quantity = (base + settings.increment_quantity * entry_count) / settings.quantity_divisor
    return min(quantity, settings.max_entry_quantity) if settings.max_entry_quantity > 0 else quantity


def distance(price: Decimal, settings: StrategySettings, prefix: str = "difference", quantity=None) -> Decimal:
    if getattr(settings, prefix + "_source") == "percent":
        return price * getattr(settings, prefix + "_pct") / 100
    amount = getattr(settings, prefix + "_amount")
    return amount / (quantity or entry_quantity(settings)) if settings.amount_basis == "profit" else amount


def fee_preview(price, settings, spec, reference_price=None, entry_count=0):
    price = Decimal(str(price))
    quantity = entry_quantity(settings, entry_count)
    notional = price * quantity
    factor = 1 + settings.surcharge_pct / 100
    def fee(rate):
        if rate is None:
            return None
        base = notional * Decimal(str(rate)) * 2
        return {"base": str(base), "surcharge": str(base * (factor - 1)), "total": str(base * factor)}
    reference = Decimal(str(reference_price or price))
    diff = distance(reference, settings, quantity=quantity)
    target = distance(price, settings, "target", quantity)
    return {
        "price": str(price), "notional": str(notional),
        "margin": str(notional / settings.leverage),
        "difference": str(diff), "difference_pct": str(diff / reference * 100), "reference_price": str(reference),
        "target": str(target), "target_pct": str(target / price * 100),
        "target_profit": str(target * quantity), "effective_quantity": str(quantity),
        "maker": fee(spec.maker_fee_rate), "taker": fee(spec.taker_fee_rate),
        "surcharge_pct": str(settings.surcharge_pct), "currency": spec.quote_asset,
        "contract": spec.to_public_dict(),
    }
