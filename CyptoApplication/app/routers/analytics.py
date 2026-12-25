from typing import Optional

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import require_pin_unlocked
from app.models import User
from app.services.analytics import compute_analytics_overview, export_trades_csv
from app.services.scheduler import bot_scheduler

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


@router.get("/overview")
async def analytics_overview(
    account_id: Optional[str] = None,
    period: str = "7D",
    mode: str = "both",
    symbol: str = "ALL",
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    parsed_acct_id: Optional[int] = None
    if account_id and account_id.lower() != "all":
        try:
            parsed_acct_id = int(account_id)
        except ValueError:
            parsed_acct_id = None

    return await compute_analytics_overview(
        db=db,
        user_id=user.id,
        account_id=parsed_acct_id,
        period=period,
        mode=mode,
        symbol=symbol,
        usd_inr=await bot_scheduler.market.get_usd_inr_rate(),
    )


@router.get("/export-csv")
async def export_csv(
    account_id: Optional[str] = None,
    period: str = "ALL",
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    parsed_acct_id: Optional[int] = None
    if account_id and account_id.lower() != "all":
        try:
            parsed_acct_id = int(account_id)
        except ValueError:
            parsed_acct_id = None

    csv_text = await export_trades_csv(
        db=db,
        user_id=user.id,
        account_id=parsed_acct_id,
        period=period,
    )
    return Response(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=niyam_trades_report.csv"},
    )
