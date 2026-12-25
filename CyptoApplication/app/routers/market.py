from fastapi import APIRouter, Depends

from app.dependencies import require_pin_unlocked
from app.engine.strategy import compute_ema_series
from app.models import User
from app.services.scheduler import bot_scheduler

router = APIRouter(prefix="/api/market", tags=["market"])


@router.get("/ticker/{symbol}")
async def get_ticker(symbol: str, _: User = Depends(require_pin_unlocked)):
    return await bot_scheduler.market.get_ticker_cached(symbol.upper())


@router.get("/klines/{symbol}")
async def get_klines(
    symbol: str,
    interval: str = "1m",
    limit: int = 80,
    _: User = Depends(require_pin_unlocked),
):
    sym = symbol.upper()
    candles = await bot_scheduler.market.get_klines_cached(
        sym, interval=interval, limit=min(limit, 200)
    )
    closes = [c["close"] for c in candles]
    ema9 = compute_ema_series(closes, 9)
    ema21 = compute_ema_series(closes, 21)
    return {
        "symbol": sym,
        "interval": interval,
        "candles": candles,
        "ema_9": [
            {"time": candles[i]["time"], "value": round(ema9[i], 4)}
            for i in range(len(candles))
            if ema9[i] is not None
        ],
        "ema_21": [
            {"time": candles[i]["time"], "value": round(ema21[i], 4)}
            for i in range(len(candles))
            if ema21[i] is not None
        ],
    }
