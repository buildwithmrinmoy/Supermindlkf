from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import require_pin_unlocked
from app.models import User, UserPreference
from app.services.scheduler import WATCHLIST_INR_SYMBOLS, bot_scheduler
from app.services.strategy_settings import GridPreferences

router = APIRouter(prefix="/api/preferences", tags=["preferences"])

Symbol = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9]{4,24}$")]


class MarketWatchPrefs(BaseModel):
    sort: Literal["name", "change", "price", "volume"] = "name"
    descending: bool = False
    change_basis: Literal["24h", "day"] = "24h"
    change_format: Literal["percent", "absolute", "both"] = "both"
    show_direction: bool = True
    show_positions: bool = False
    show_alerts: bool = True
    show_usd: bool = True
    show_atp: bool = True
    atp_basis: Literal["rolling", "clock"] = "rolling"


class Indicator(BaseModel):
    on: bool = False
    params: list[Annotated[float, Field(ge=1, le=300)]] = Field(min_length=1, max_length=3)


def _default_indicators() -> dict[str, Indicator]:
    return {
        "ema1": Indicator(on=True, params=[9]),
        "ema2": Indicator(on=True, params=[21]),
        "sma": Indicator(params=[50]),
        "vwap": Indicator(params=[60]),
        "bb": Indicator(params=[20, 2]),
        "rsi": Indicator(params=[14]),
        "macd": Indicator(params=[12, 26, 9]),
    }


class CustomIndicator(BaseModel):
    id: Annotated[str, StringConstraints(pattern=r"^[a-z0-9]{6,24}$")]
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]
    formula: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    buy: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] = ""
    sell: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] = ""
    color: Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}$")] = "#1E88E5"
    place: Literal["price", "panel"] = "price"
    on: bool = True


class ChartPrefs(BaseModel):
    interval: Literal["1m", "5m", "15m", "1h", "4h", "1d"] = "1m"
    indicators: dict[
        Literal["ema1", "ema2", "sma", "vwap", "bb", "rsi", "macd"], Indicator
    ] = Field(default_factory=_default_indicators)
    custom: list[CustomIndicator] = Field(default_factory=list, max_length=5)

    @field_validator("custom")
    @classmethod
    def _unique_custom_ids(cls, v: list[CustomIndicator]) -> list[CustomIndicator]:
        if len({item.id for item in v}) != len(v):
            raise ValueError("Custom indicator ids must be unique.")
        return v


class PriceAlert(BaseModel):
    id: Annotated[str, StringConstraints(pattern=r"^[a-z0-9]{6,24}$")]
    symbol: Symbol
    direction: Literal["above", "below"]
    price: float = Field(gt=0)


class Preferences(BaseModel):
    strategy_grid: GridPreferences = Field(default_factory=GridPreferences)
    market_watch: MarketWatchPrefs = Field(default_factory=MarketWatchPrefs)
    chart: ChartPrefs = Field(default_factory=ChartPrefs)
    alerts: list[PriceAlert] = Field(default_factory=list, max_length=30)
    watchlist: list[Symbol] = Field(
        default_factory=lambda: list(WATCHLIST_INR_SYMBOLS), max_length=30
    )


@router.get("")
async def read_preferences(
    user: User = Depends(require_pin_unlocked), db: AsyncSession = Depends(get_db)
) -> Preferences:
    row = await db.get(UserPreference, user.id)
    return Preferences(**row.data) if row else Preferences()


@router.patch("")
async def update_preferences(
    changes: dict,
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
) -> Preferences:
    """Merge the given sections, so two tabs saving different settings do not clash."""
    user_id = user.id
    try:
        return await _merge_and_save(db, user_id, changes)
    except IntegrityError:
        # Another tab created the row at the same moment: merge into that one instead.
        await db.rollback()
        return await _merge_and_save(db, user_id, changes)


async def _merge_and_save(db: AsyncSession, user_id: int, changes: dict) -> Preferences:
    row = await db.get(UserPreference, user_id)
    current = row.data if row else {}
    patch = dict(changes)
    if isinstance(patch.get("chart"), dict) and isinstance(current.get("chart"), dict):
        patch["chart"] = {**current["chart"], **patch["chart"]}
    try:
        merged = Preferences(**{**current, **patch})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Those settings are not valid.") from exc
    merged.watchlist = list(dict.fromkeys(merged.watchlist))
    if "watchlist" in changes and await bot_scheduler.contracts.ensure_loaded():
        for symbol in merged.watchlist:
            if symbol not in current.get("watchlist", WATCHLIST_INR_SYMBOLS) and not (
                await bot_scheduler.contracts.get(symbol)
            ):
                raise HTTPException(status_code=400, detail=f"{symbol} is not listed on Niyam.")
    if row is None:
        db.add(UserPreference(user_id=user_id, data=merged.model_dump()))
    else:
        row.data = merged.model_dump()
    await db.commit()
    return merged
