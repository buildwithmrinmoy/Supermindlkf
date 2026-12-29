from typing import Literal, Optional
from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    identifier: str = Field(..., min_length=3, max_length=255, description="Email or mobile number")
    password: str = Field(..., min_length=4, max_length=128)


class NiyamConnectRequest(BaseModel):
    api_key: str = Field(..., min_length=8, max_length=512, repr=False)
    api_secret: str = Field(..., min_length=8, max_length=512, repr=False)


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=255)
    mobile: Optional[str] = Field(default=None, min_length=8, max_length=32)
    password: str = Field(..., min_length=6, max_length=128)
    pin: str = Field(..., pattern=r"^\d{4}$")
    account_label: Optional[str] = Field(default=None, min_length=2, max_length=80)


class PinVerifyRequest(BaseModel):
    pin: str = Field(..., pattern=r"^\d{4}$")


class PinUpdateRequest(BaseModel):
    current_pin: str = Field(..., pattern=r"^\d{4}$")
    new_pin: str = Field(..., pattern=r"^\d{4}$")


class AccountCreateRequest(BaseModel):
    label: str = Field(..., min_length=2, max_length=80)
    api_key: str = Field(..., min_length=8)
    api_secret: str = Field(..., min_length=8)
    cached_balance_usdt: float = Field(default=0.0, ge=0.0)


class AccountUpdateRequest(BaseModel):
    label: Optional[str] = Field(default=None, min_length=2, max_length=80)
    api_key: Optional[str] = Field(default=None, min_length=8)
    api_secret: Optional[str] = Field(default=None, min_length=8)
    is_active: Optional[bool] = None
    cached_balance_usdt: Optional[float] = Field(default=None, ge=0.0)


class BotConfigUpdateRequest(BaseModel):
    preset_name: Optional[str] = None
    symbol: str = Field(default="BTCINR", min_length=4, max_length=24)
    leverage: int = Field(default=5, ge=1)  # upper limit comes from the contract
    order_quantity: float = Field(default=0.01, gt=0.0)
    cooldown_seconds: int = Field(default=30, ge=0, le=3600)
    max_consecutive_losses: int = Field(default=3, ge=1, le=20)
    exit_mode: Literal["TAKE_PROFIT_ONLY", "SYMMETRIC_BRACKET"] = "TAKE_PROFIT_ONLY"
    dry_run: bool = True
    confirm_live: bool = False
    bot_enabled: Optional[bool] = None
    cycle_interval_seconds: int = Field(default=5, ge=2, le=300)


class ManualOrderRequest(BaseModel):
    account_id: int
    symbol: str = Field(..., min_length=4, max_length=24)
    side: Literal["LONG", "SHORT"]
    quantity: float = Field(..., gt=0.0)
    leverage: Optional[int] = Field(default=None, ge=1)
    # What the user saw when confirming; the order is refused if the mode changed since.
    expect_dry_run: Optional[bool] = None


class ClosePositionRequest(BaseModel):
    account_id: int
    trade_id: Optional[int] = None
    symbol: Optional[str] = None


class AssistantQueryRequest(BaseModel):
    account_id: Optional[int] = None
    query: str = Field(..., min_length=1, max_length=500)
