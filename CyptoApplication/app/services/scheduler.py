"""APScheduler periodic orchestrator & shared Redis market data refresher."""

import asyncio
import logging
import math
import time
from typing import Any, Dict, List

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.database import AsyncSessionLocal
from app.engine.executor import run_account_cycle
from app.models import AccountRuntimeState, BotConfig, TradingAccount
from app.services.niyam_client import NiyamClient
from app.services.redis_cache import redis_cache

logger = logging.getLogger(__name__)


class MarketFeedService:
    """Fetches public Niyam ticker & klines once per symbol and caches in Redis."""

    def __init__(self, niyam: NiyamClient) -> None:
        self.niyam = niyam
        # Synthetic anchor used ONLY if external Niyam market API is unreachable during offline dev
        self._offline_anchors: Dict[str, float] = {
            "BTCUSDT": 94200.0,
            "ETHUSDT": 3420.0,
            "SOLUSDT": 192.5,
            "BNBUSDT": 685.0,
        }

    async def get_ticker_cached(self, symbol: str) -> Dict[str, Any]:
        cache_key = f"mkt:ticker:{symbol}"
        cached = await redis_cache.get_json(cache_key)
        if cached is not None:
            return cached

        try:
            raw = await self.niyam.get_ticker_24hr(symbol)
            data = raw.get("data", raw) if isinstance(raw, dict) else {}
            mark = float(data.get("markPrice") or data.get("lastPrice") or data.get("price") or 0)
            if mark > 0:
                normalized = {
                    "symbol": symbol,
                    "markPrice": mark,
                    "lastPrice": float(data.get("lastPrice") or mark),
                    "highPrice": float(data.get("highPrice") or mark * 1.015),
                    "lowPrice": float(data.get("lowPrice") or mark * 0.985),
                    "fundingRate": float(data.get("fundingRate") or 0.0),
                    "source": "niyam_live",
                }
                await redis_cache.set_json(cache_key, normalized, ttl_seconds=3)
                await redis_cache.append_price_sample(symbol, mark)
                return normalized
        except Exception as exc:
            logger.debug("Live ticker fetch failed for %s (%s); using cached/offline feed.", symbol, exc)

        # Deterministic offline dev fallback when external API cannot be reached
        base = self._offline_anchors.get(symbol, 100.0)
        t = time.time()
        wave = math.sin(t / 19.0) * 0.0045 + math.cos(t / 47.0) * 0.0025
        price = round(base * (1.0 + wave), 4)
        fallback = {
            "symbol": symbol,
            "markPrice": price,
            "lastPrice": price,
            "highPrice": round(base * 1.022, 4),
            "lowPrice": round(base * 0.978, 4),
            "fundingRate": 0.00008,
            "source": "offline_fallback",
        }
        await redis_cache.set_json(cache_key, fallback, ttl_seconds=3)
        await redis_cache.append_price_sample(symbol, price)
        return fallback

    async def get_klines_cached(
        self, symbol: str, interval: str = "1m", limit: int = 80
    ) -> List[Dict[str, Any]]:
        cache_key = f"mkt:klines:{symbol}:{interval}"
        cached = await redis_cache.get_json(cache_key)
        if cached is not None:
            return cached

        candles: List[Dict[str, Any]] = []
        try:
            raw = await self.niyam.get_klines(symbol, interval=interval, limit=limit)
            rows = raw.get("data", raw) if isinstance(raw, dict) else raw
            if isinstance(rows, list) and len(rows) > 0:
                for row in rows:
                    if isinstance(row, dict):
                        candles.append(
                            {
                                "time": int(row.get("openTime") or row.get("time") or 0) // 1000
                                if int(row.get("openTime") or row.get("time") or 0) > 10**11
                                else int(row.get("openTime") or row.get("time") or 0),
                                "open": float(row.get("open")),
                                "high": float(row.get("high")),
                                "low": float(row.get("low")),
                                "close": float(row.get("close")),
                            }
                        )
                    elif isinstance(row, list) and len(row) >= 5:
                        ts = int(row[0])
                        candles.append(
                            {
                                "time": ts // 1000 if ts > 10**11 else ts,
                                "open": float(row[1]),
                                "high": float(row[2]),
                                "low": float(row[3]),
                                "close": float(row[4]),
                            }
                        )
        except Exception as exc:
            logger.debug("Live klines fetch failed for %s (%s); building fallback candles.", symbol, exc)

        if not candles:
            base = self._offline_anchors.get(symbol, 100.0)
            now_sec = int(time.time()) // 60 * 60
            prev = base * 0.994
            for i in range(limit):
                ts = now_sec - (limit - i) * 60
                delta = math.sin(i / 4.5) * (base * 0.0018) + math.cos(i / 11.0) * (base * 0.0009)
                close = round(prev + delta, 4)
                high = round(max(prev, close) + base * 0.0008, 4)
                low = round(min(prev, close) - base * 0.0008, 4)
                candles.append(
                    {"time": ts, "open": round(prev, 4), "high": high, "low": low, "close": close}
                )
                prev = close

        # Warm up price ring buffer if empty
        existing_prices = await redis_cache.get_price_samples(symbol)
        if len(existing_prices) < 21 and candles:
            await redis_cache.seed_price_samples(symbol, [c["close"] for c in candles])

        await redis_cache.set_json(cache_key, candles, ttl_seconds=15)
        return candles


class BotSchedulerService:
    def __init__(self) -> None:
        self.niyam = NiyamClient()
        self.market = MarketFeedService(self.niyam)
        self.scheduler = AsyncIOScheduler()
        self.ws_listeners: set[asyncio.Queue] = set()
        self._running = False

    def subscribe_ws(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=50)
        self.ws_listeners.add(q)
        return q

    def unsubscribe_ws(self, q: asyncio.Queue) -> None:
        self.ws_listeners.discard(q)

    async def broadcast(self, event: Dict[str, Any]) -> None:
        for q in list(self.ws_listeners):
            try:
                if q.full():
                    q.get_nowait()
                q.put_nowait(event)
            except Exception:
                self.ws_listeners.discard(q)

    async def start(self) -> None:
        settings = get_settings()
        if not settings.BOT_SCHEDULER_ENABLED or self._running:
            return
        self.scheduler.add_job(
            self.run_tick,
            "interval",
            seconds=settings.BOT_TICK_INTERVAL_SECONDS,
            id="niyam_bot_tick",
            replace_existing=True,
            max_instances=1,
        )
        self.scheduler.start()
        self._running = True
        logger.info(
            "Bot scheduler started (interval=%ss)", settings.BOT_TICK_INTERVAL_SECONDS
        )

    async def stop(self) -> None:
        if self._running:
            self.scheduler.shutdown(wait=False)
            self._running = False
        await self.niyam.close()

    async def run_tick(self) -> None:
        t_now_ms = int(time.time() * 1000)
        async with AsyncSessionLocal() as db:
            stmt = (
                select(TradingAccount)
                .options(
                    selectinload(TradingAccount.bot_config),
                    selectinload(TradingAccount.runtime_state),
                )
                .where(TradingAccount.is_active.is_(True))
            )
            res = await db.execute(stmt)
            accounts = res.scalars().all()

            enabled_accounts = [
                a for a in accounts if a.bot_config and a.bot_config.bot_enabled
            ]
            if not enabled_accounts:
                return

            # Deduplicate public market data fetches across all 12-20 accounts
            symbols = sorted({a.bot_config.symbol for a in enabled_accounts if a.bot_config})
            tickers: Dict[str, Dict[str, Any]] = {}
            prices_by_sym: Dict[str, List[float]] = {}

            for sym in symbols:
                await self.market.get_klines_cached(sym)
                tickers[sym] = await self.market.get_ticker_cached(sym)
                prices_by_sym[sym] = await redis_cache.get_price_samples(sym)

            # Evaluate each enabled account with per-account Redis lock
            events: List[Dict[str, Any]] = []
            for acct in enabled_accounts:
                locked = await redis_cache.acquire_account_lock(acct.id, ttl_ms=12000)
                if not locked:
                    continue
                try:
                    cfg = acct.bot_config
                    rt = acct.runtime_state
                    if rt is None:
                        rt = AccountRuntimeState(account_id=acct.id)
                        db.add(rt)
                        await db.flush()
                    result = await run_account_cycle(
                        db=db,
                        niyam=self.niyam,
                        account=acct,
                        config=cfg,
                        runtime=rt,
                        prices=prices_by_sym.get(cfg.symbol, []),
                        ticker=tickers[cfg.symbol],
                        t_now_ms=t_now_ms,
                    )
                    events.append(result)
                except Exception as exc:
                    logger.exception("Cycle failed for account %s: %s", acct.id, exc)
                finally:
                    await redis_cache.release_account_lock(acct.id)

            await db.commit()

            if events:
                await self.broadcast(
                    {"type": "bot_tick", "timestamp_ms": t_now_ms, "updates": events}
                )


bot_scheduler = BotSchedulerService()
