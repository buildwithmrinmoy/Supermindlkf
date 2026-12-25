"""APScheduler periodic orchestrator & zero-latency live Niyam market feed."""

import asyncio
import logging
import time
from typing import Any, Dict, List, Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.database import AsyncSessionLocal
from app.engine.executor import run_account_cycle
from app.models import AccountRuntimeState, BotConfig, TradingAccount
from app.services.niyam_client import NiyamAPIError, NiyamClient
from app.services.redis_cache import redis_cache

logger = logging.getLogger(__name__)

WATCHLIST_INR_SYMBOLS = ["BTCINR", "ETHINR", "SOLINR", "BNBINR"]


class MarketFeedService:
    """Fetches real-time Niyam ticker & klines and serves via stale-while-revalidate cache."""

    TICKER_FRESH_SEC = 1.5
    TICKER_CACHE_TTL_SEC = 60
    KLINES_FRESH_SEC = 5.0
    KLINES_CACHE_TTL_SEC = 120

    def __init__(self, niyam: NiyamClient) -> None:
        self.niyam = niyam
        self._inflight_tickers: Dict[str, asyncio.Task] = {}
        self._inflight_klines: Dict[str, asyncio.Task] = {}

    @staticmethod
    def _parse_ticker_payload(symbol: str, raw: Any) -> Dict[str, Any]:
        data = raw.get("data", raw) if isinstance(raw, dict) else {}
        mark = float(
            data.get("c")
            or data.get("markPrice")
            or data.get("lastPrice")
            or data.get("price")
            or 0
        )
        if mark <= 0:
            raise NiyamAPIError(502, f"Empty live price from Niyam for {symbol}", payload=raw)
        high = float(data.get("h") or data.get("highPrice") or mark)
        low = float(data.get("l") or data.get("lowPrice") or mark)
        open_p = float(data.get("o") or data.get("openPrice") or mark)
        change = float(data.get("p") or data.get("priceChange") or (mark - open_p))
        change_pct = float(
            data.get("P")
            or data.get("priceChangePercent")
            or (((mark - open_p) / open_p) * 100.0 if open_p > 0 else 0.0)
        )
        return {
            "symbol": symbol,
            "pair": data.get("ps") or symbol,
            "currency": "INR" if symbol.upper().endswith("INR") else "USDT",
            "markPrice": mark,
            "lastPrice": mark,
            "openPrice": open_p,
            "highPrice": high,
            "lowPrice": low,
            "priceChange": change,
            "priceChangePercent": change_pct,
            "fundingRate": float(data.get("fundingRate") or 0.0),
            "source": "niyam_live",
            "fetched_at": time.time(),
        }

    async def _fetch_and_cache_ticker(self, symbol: str) -> Dict[str, Any]:
        raw = await self.niyam.get_ticker_24hr(symbol)
        normalized = self._parse_ticker_payload(symbol, raw)
        await redis_cache.set_json(
            f"mkt:ticker:{symbol}", normalized, ttl_seconds=self.TICKER_CACHE_TTL_SEC
        )
        await redis_cache.append_price_sample(symbol, normalized["markPrice"])
        return normalized

    def _schedule_ticker_refresh(self, symbol: str) -> None:
        existing = self._inflight_tickers.get(symbol)
        if existing and not existing.done():
            return

        async def _job():
            try:
                await self._fetch_and_cache_ticker(symbol)
            except Exception as exc:
                logger.debug("Background ticker refresh failed for %s: %s", symbol, exc)

        task = asyncio.create_task(_job())
        self._inflight_tickers[symbol] = task

    async def get_ticker_cached(self, symbol: str) -> Dict[str, Any]:
        sym = symbol.upper()
        cached = await redis_cache.get_json(f"mkt:ticker:{sym}")
        if isinstance(cached, dict) and float(cached.get("markPrice") or 0) > 0:
            age = time.time() - float(cached.get("fetched_at") or 0)
            if age >= self.TICKER_FRESH_SEC:
                self._schedule_ticker_refresh(sym)
            return cached

        existing = self._inflight_tickers.get(sym)
        if existing and not existing.done():
            await existing
            after = await redis_cache.get_json(f"mkt:ticker:{sym}")
            if isinstance(after, dict):
                return after

        return await self._fetch_and_cache_ticker(sym)

    async def get_watchlist_cached(
        self, symbols: Optional[List[str]] = None
    ) -> Dict[str, Dict[str, Any]]:
        targets = [s.upper() for s in (symbols or WATCHLIST_INR_SYMBOLS)]
        results = await asyncio.gather(
            *(self.get_ticker_cached(s) for s in targets),
            return_exceptions=True,
        )
        out: Dict[str, Dict[str, Any]] = {}
        for sym, res in zip(targets, results):
            if isinstance(res, dict):
                out[sym] = res
        return out

    async def get_usd_inr_rate(self) -> Optional[float]:
        """Derive live USD->INR ratio directly from Niyam BTCINR / BTCUSDT (zero fake rates)."""
        cached = await redis_cache.get_json("mkt:fx:usdinr")
        if isinstance(cached, dict) and float(cached.get("rate") or 0) > 0:
            if time.time() - float(cached.get("fetched_at") or 0) < 30.0:
                return float(cached["rate"])

        try:
            inr_t, usd_t = await asyncio.gather(
                self.get_ticker_cached("BTCINR"),
                self.get_ticker_cached("BTCUSDT"),
            )
            p_inr = float(inr_t.get("markPrice") or 0)
            p_usd = float(usd_t.get("markPrice") or 0)
            if p_inr > 0 and p_usd > 0:
                rate = p_inr / p_usd
                await redis_cache.set_json(
                    "mkt:fx:usdinr",
                    {"rate": rate, "fetched_at": time.time()},
                    ttl_seconds=120,
                )
                return rate
        except Exception as exc:
            logger.debug("Live USD/INR derivation failed: %s", exc)
        return float(cached["rate"]) if isinstance(cached, dict) and cached.get("rate") else None

    @staticmethod
    def _parse_klines_payload(symbol: str, raw: Any) -> List[Dict[str, Any]]:
        rows = raw.get("data", raw) if isinstance(raw, dict) else raw
        candles: List[Dict[str, Any]] = []
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict):
                    raw_t = int(
                        row.get("startTime")
                        or row.get("openTime")
                        or row.get("time")
                        or 0
                    )
                    candles.append(
                        {
                            "time": raw_t // 1000 if raw_t > 10**11 else raw_t,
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
        if not candles:
            raise NiyamAPIError(502, f"Empty live klines from Niyam for {symbol}", payload=raw)
        candles.sort(key=lambda c: c["time"])
        return candles

    async def _fetch_and_cache_klines(
        self, symbol: str, interval: str = "1m", limit: int = 80
    ) -> List[Dict[str, Any]]:
        raw = await self.niyam.get_klines(symbol, interval=interval, limit=limit)
        candles = self._parse_klines_payload(symbol, raw)
        existing_prices = await redis_cache.get_price_samples(symbol)
        if len(existing_prices) < 21:
            await redis_cache.seed_price_samples(symbol, [c["close"] for c in candles])
        await redis_cache.set_json(
            f"mkt:klines:{symbol}:{interval}",
            {"candles": candles, "fetched_at": time.time()},
            ttl_seconds=self.KLINES_CACHE_TTL_SEC,
        )
        return candles

    def _schedule_klines_refresh(self, symbol: str, interval: str, limit: int) -> None:
        key = f"{symbol}:{interval}"
        existing = self._inflight_klines.get(key)
        if existing and not existing.done():
            return

        async def _job():
            try:
                await self._fetch_and_cache_klines(symbol, interval=interval, limit=limit)
            except Exception as exc:
                logger.debug("Background klines refresh failed for %s: %s", symbol, exc)

        self._inflight_klines[key] = asyncio.create_task(_job())

    async def get_klines_cached(
        self, symbol: str, interval: str = "1m", limit: int = 80
    ) -> List[Dict[str, Any]]:
        sym = symbol.upper()
        cache_key = f"mkt:klines:{sym}:{interval}"
        cached = await redis_cache.get_json(cache_key)
        if isinstance(cached, dict) and isinstance(cached.get("candles"), list) and cached["candles"]:
            age = time.time() - float(cached.get("fetched_at") or 0)
            if age >= self.KLINES_FRESH_SEC:
                self._schedule_klines_refresh(sym, interval, limit)
            return cached["candles"]

        return await self._fetch_and_cache_klines(sym, interval=interval, limit=limit)

    async def prewarm(self) -> None:
        """Warm TCP/TLS connection pool and cache all default INR watchlist tickers & BTCINR klines."""
        try:
            await asyncio.gather(
                *(self.get_ticker_cached(s) for s in WATCHLIST_INR_SYMBOLS),
                self.get_klines_cached("BTCINR", interval="1m", limit=80),
                return_exceptions=True,
            )
        except Exception as exc:
            logger.debug("Prewarm failed: %s", exc)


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
        asyncio.create_task(self.market.prewarm())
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

            symbols = sorted({a.bot_config.symbol for a in enabled_accounts if a.bot_config})
            tickers: Dict[str, Dict[str, Any]] = {}
            prices_by_sym: Dict[str, List[float]] = {}

            async def _fetch_sym(sym: str) -> None:
                try:
                    _, tick = await asyncio.gather(
                        self.market.get_klines_cached(sym),
                        self.market.get_ticker_cached(sym),
                    )
                    tickers[sym] = tick
                    prices_by_sym[sym] = await redis_cache.get_price_samples(sym)
                except Exception as exc:
                    logger.warning("Skipping cycle for %s; live API unavailable: %s", sym, exc)

            await asyncio.gather(*(_fetch_sym(s) for s in symbols))

            events: List[Dict[str, Any]] = []
            for acct in enabled_accounts:
                cfg = acct.bot_config
                if not cfg or cfg.symbol not in tickers:
                    continue
                locked = await redis_cache.acquire_account_lock(acct.id, ttl_ms=12000)
                if not locked:
                    continue
                try:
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
