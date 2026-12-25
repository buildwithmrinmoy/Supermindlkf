from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.dependencies import require_pin_unlocked
from app.engine.strategy import compute_ema_series
from app.models import User
from app.services.currency import quote_currency
from app.services.niyam_client import NiyamAPIError
from app.services.scheduler import WATCHLIST_INR_SYMBOLS, bot_scheduler

router = APIRouter(prefix="/api/market", tags=["market"])


@router.get("/watchlist")
async def get_watchlist(
    symbols: Optional[str] = Query(default=None),
    _: User = Depends(require_pin_unlocked),
):
    sym_list = (
        [s.strip().upper() for s in symbols.split(",") if s.strip()]
        if symbols
        else WATCHLIST_INR_SYMBOLS
    )
    tickers = await bot_scheduler.market.get_watchlist_cached(sym_list[:80])
    if not tickers:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unable to fetch live market data from Niyam Exchange",
        )
    return {
        "currency": "INR",
        "tickers": tickers,
        "usd_inr": await bot_scheduler.market.get_usd_inr_rate(),
    }


@router.get("/contracts")
async def list_contracts(_: User = Depends(require_pin_unlocked)):
    """Every INR scrip Niyam lists, with its order limits."""
    specs = await bot_scheduler.contracts.list_inr()
    if not specs:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unable to load the scrip list from Niyam Exchange",
        )
    return {"contracts": [s.to_public_dict() for s in specs]}


@router.get("/ticker/{symbol}")
async def get_ticker(symbol: str, _: User = Depends(require_pin_unlocked)):
    try:
        return await bot_scheduler.market.get_ticker_cached(symbol.upper())
    except NiyamAPIError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=exc.message) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Live ticker unavailable: {exc}",
        ) from exc


@router.get("/klines/{symbol}")
async def get_klines(
    symbol: str,
    interval: str = "1m",
    limit: int = 80,
    _: User = Depends(require_pin_unlocked),
):
    sym = symbol.upper()
    try:
        candles = await bot_scheduler.market.get_klines_cached(
            sym, interval=interval, limit=min(limit, 200)
        )
    except NiyamAPIError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=exc.message) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Live klines unavailable: {exc}",
        ) from exc

    closes = [c["close"] for c in candles]
    ema9 = compute_ema_series(closes, 9)
    ema21 = compute_ema_series(closes, 21)
    return {
        "symbol": sym,
        "currency": quote_currency(sym),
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
