from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import require_pin_unlocked
from app.models import User, UserPreference
from app.services.scheduler import WATCHLIST_INR_SYMBOLS, bot_scheduler

router = APIRouter(prefix="/api/preferences", tags=["preferences"])

Symbol = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9]{4,24}$")]


class Preferences(BaseModel):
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
    row = await db.get(UserPreference, user.id)
    current = row.data if row else {}
    try:
        merged = Preferences(**{**current, **changes})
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
        db.add(UserPreference(user_id=user.id, data=merged.model_dump()))
    else:
        row.data = merged.model_dump()
    await db.commit()
    return merged
