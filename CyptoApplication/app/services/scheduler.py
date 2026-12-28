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
from app.services.contracts import ContractService
from app.services.currency import quote_currency
from app.services.niyam_client import NiyamAPIError, NiyamClient
from app.services.redis_cache import redis_cache
from app.services.signal_explainer import trend_of

logger = logging.getLogger(__name__)

WATCHLIST_INR_SYMBOLS = ["BTCINR", "ETHINR", "SOLINR", "BNBINR"]


class MarketFeedService:
    """Fetches real-time Niyam ticker & klines and serves via stale-while-revalidate cache."""

    # Niyam allows 60 public requests per minute per IP. One market snapshot covers
    # every scrip, so only the symbols being traded or charted need their own calls.
    SNAPSHOT_FRESH_SEC = 3.0
    TICKER_FRESH_SEC = 4.0
    TICKER_CACHE_TTL_SEC = 60
    KLINES_FRESH_SEC = 10.0
    KLINES_SLOW_FRESH_SEC = 30.0  # anything above 1m
    ATP_FRESH_SEC = 60.0
    ATP_CACHE_TTL_SEC = 300
    KLINES_CACHE_TTL_SEC = 120
    # Trend per candle size, and how old each may be. Longer candles change slowly.
    TREND_FRESH_SEC = {"5m": 60, "15m": 120, "1h": 300, "4h": 900}
    KLINES_FETCH_LIMIT = 300

    def __init__(self, niyam: NiyamClient) -> None:
        self.niyam = niyam
        self._inflight_tickers: Dict[str, asyncio.Task] = {}
        self._inflight_klines: Dict[str, asyncio.Task] = {}
        self._snapshot_lock = asyncio.Lock()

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
            "currency": quote_currency(symbol),
            "markPrice": mark,
            "lastPrice": mark,
            "openPrice": open_p,
            "highPrice": high,
            "lowPrice": low,
            "priceChange": change,
            "priceChangePercent": change_pct,
            # None means "not known"; the 24h ticker itself carries no funding rate.
            "fundingRate": (
                float(data["fundingRate"]) if data.get("fundingRate") is not None else None
            ),
            "source": "niyam_live",
            "fetched_at": time.time(),
        }

    async def _fetch_and_cache_ticker(self, symbol: str) -> Dict[str, Any]:
        raw = await self.niyam.get_ticker_24hr(symbol)
        normalized = self._parse_ticker_payload(symbol, raw)
        if normalized["fundingRate"] is None:
            row = (await self.get_market_snapshot()).get(symbol)
            if row:
                normalized["fundingRate"] = row["fundingRate"]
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

    @staticmethod
    def _parse_snapshot(raw: Any) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        for symbol, row in (raw.items() if isinstance(raw, dict) else []):
            try:
                last = float(row["lastPrice"])
                pct = float(row["priceChangePercent"])
                funding = row.get("upcomingFundingRate")
                if last <= 0 or pct <= -100:
                    continue
                out[symbol.upper()] = {
                    "price": last,
                    "pct": pct,
                    "volume": float(row.get("quoteAssetVolume") or 0),
                    "fundingRate": float(funding) if funding not in (None, "") else None,
                }
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
        return out

    async def get_market_snapshot(self) -> Dict[str, Dict[str, Any]]:
        """Every contract's price, 24h change, volume and funding from a single call.

        Returns the last good snapshot (up to a minute old) if the exchange fails.
        """
        key = "mkt:snapshot"
        cached = await redis_cache.get_json(key)
        if cached and time.time() - cached["fetched_at"] < self.SNAPSHOT_FRESH_SEC:
            return cached["rows"]
        async with self._snapshot_lock:
            cached = await redis_cache.get_json(key)
            if cached and time.time() - cached["fetched_at"] < self.SNAPSHOT_FRESH_SEC:
                return cached["rows"]
            try:
                rows = self._parse_snapshot(await self.niyam.get_market_info())
            except Exception as exc:
                logger.debug("Market snapshot failed: %s", exc)
                rows = {}
            if rows:
                await redis_cache.set_json(
                    key, {"rows": rows, "fetched_at": time.time()}, ttl_seconds=60
                )
                return rows
        return cached["rows"] if cached else {}

    async def get_watchlist_cached(
        self, symbols: Optional[List[str]] = None
    ) -> Dict[str, Dict[str, Any]]:
        targets = [s.upper() for s in (symbols or WATCHLIST_INR_SYMBOLS)]
        snapshot = await self.get_market_snapshot()
        out = {
            sym: self._ticker_from_snapshot(sym, snapshot)
            for sym in targets
            if sym in snapshot
        }
        # Per-symbol calls are only a fallback; a few at most, to stay in the rate limit.
        missing = [sym for sym in targets if sym not in out][:4]
        results = await asyncio.gather(
            *(self.get_ticker_cached(s) for s in missing),
            return_exceptions=True,
        )
        for sym, res in zip(missing, results):
            if isinstance(res, dict):
                out[sym] = res
        return out

    @staticmethod
    def _ticker_from_snapshot(
        symbol: str, snapshot: Dict[str, Dict[str, Any]]
    ) -> Dict[str, Any]:
        row = snapshot[symbol]
        price, pct = row["price"], row["pct"]
        return {
            "symbol": symbol,
            "currency": quote_currency(symbol),
            "markPrice": price,
            "lastPrice": price,
            "priceChange": price - price / (1 + pct / 100.0),
            "priceChangePercent": pct,
            "volume": row["volume"],
            "fundingRate": row["fundingRate"],
            "source": "niyam_live",
        }

    # -------- Watchlist extras: 1h average traded price and day open --------

    IST_OFFSET_SEC = 19800

    @staticmethod
    def compute_atp(
        candles: List[Dict[str, Any]], now: float, mode: str = "rolling"
    ) -> Optional[float]:
        """Volume-weighted average price (VWAP) over the last 60m or current IST clock hour."""
        if mode == "clock":
            ist_hour_start = (((int(now) + MarketFeedService.IST_OFFSET_SEC) // 3600) * 3600) - MarketFeedService.IST_OFFSET_SEC
            recent = [c for c in candles if c["time"] >= ist_hour_start and c["time"] <= now]
        else:
            recent = [c for c in candles if c["time"] > now - 3600]
        volume = sum(c["volume"] for c in recent)
        if volume <= 0:
            return None
        traded = sum((c["high"] + c["low"] + c["close"]) / 3 * c["volume"] for c in recent)
        return traded / volume

    async def get_watchlist_extras(self, symbols: List[str]) -> Dict[str, Dict[str, Any]]:
        """Cached extras for each symbol; at most two stale ones are refreshed per call.

        These are optional calls, so they stop when the exchange rate limit runs low.
        """
        now = time.time()
        today = int(now // 86400)
        out: Dict[str, Dict[str, Any]] = {}
        stale: List[tuple[float, str]] = []
        for symbol in symbols:
            atp = await redis_cache.get_json(f"mkt:atp:{symbol}")
            day = await redis_cache.get_json(f"mkt:dayopen:{symbol}")
            day_ok = bool(day) and day["day"] == today
            out[symbol] = {
                "atp1h": atp["value"] if atp else None,
                "atpHour": atp.get("clock") if atp else None,
                "dayOpen": day["open"] if day_ok else None,
            }
            age = now - atp["at"] if atp else float("inf")
            if age >= self.ATP_FRESH_SEC or not day_ok:
                stale.append((float("inf") if not day_ok else age, symbol))
        for _, symbol in sorted(stale, key=lambda s: -s[0])[:2]:
            job = self._inflight_klines.get(f"extras:{symbol}")
            if self.niyam.has_spare_rate_budget() and not (job and not job.done()):
                self._inflight_klines[f"extras:{symbol}"] = asyncio.create_task(
                    self._refresh_extras(symbol, today)
                )
        return out

    async def _refresh_extras(self, symbol: str, today: int) -> None:
        try:
            candles = await self._fetch_and_cache_klines(symbol, "1m")
            now = time.time()
            await redis_cache.set_json(
                f"mkt:atp:{symbol}",
                {
                    "value": self.compute_atp(candles, now, mode="rolling"),
                    "clock": self.compute_atp(candles, now, mode="clock"),
                    "at": now,
                },
                ttl_seconds=self.ATP_CACHE_TTL_SEC,
            )
            day = await redis_cache.get_json(f"mkt:dayopen:{symbol}")
            if not day or day["day"] != today:
                daily = (await self.get_klines_cached(symbol, "1d"))[-1]
                if daily["time"] // 86400 == today:
                    await redis_cache.set_json(
                        f"mkt:dayopen:{symbol}",
                        {"day": today, "open": daily["open"]},
                        ttl_seconds=86400,
                    )
        except Exception as exc:
            logger.debug("Watchlist extras failed for %s: %s", symbol, exc)

    async def get_trends(self, symbol: str) -> Dict[str, Optional[str]]:
        """Cached trend for each candle size; None until it is known.

        Optional like the watchlist extras: at most two refreshes per call, in the
        background, and none when the exchange rate limit runs low.
        """
        now = time.time()
        out: Dict[str, Optional[str]] = {}
        stale: List[str] = []
        for interval, fresh in self.TREND_FRESH_SEC.items():
            cached = await redis_cache.get_json(f"mkt:trend:{symbol}:{interval}")
            out[interval] = cached["trend"] if cached else None
            if not cached or now - cached["at"] >= fresh:
                stale.append(interval)
        for interval in stale[:2]:
            key = f"trend:{symbol}:{interval}"
            job = self._inflight_klines.get(key)
            if self.niyam.has_spare_rate_budget() and not (job and not job.done()):
                self._inflight_klines[key] = asyncio.create_task(
                    self._refresh_trend(symbol, interval)
                )
        return out

    async def _refresh_trend(self, symbol: str, interval: str) -> None:
        try:
            candles = await self._fetch_and_cache_klines(symbol, interval)
            await redis_cache.set_json(
                f"mkt:trend:{symbol}:{interval}",
                {"trend": trend_of([c["close"] for c in candles]), "at": time.time()},
                ttl_seconds=2 * self.TREND_FRESH_SEC[interval],
            )
        except Exception as exc:
            logger.debug("Trend %s failed for %s: %s", interval, symbol, exc)

    async def get_usd_inr_rate(self) -> Optional[float]:
        """Live USD->INR ratio from Niyam's own BTCINR and BTCUSDT prices (no fixed rates)."""
        snapshot = await self.get_market_snapshot()
        inr, usd = snapshot.get("BTCINR"), snapshot.get("BTCUSDT")
        return inr["price"] / usd["price"] if inr and usd else None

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
                            "volume": float(row.get("volume") or 0),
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
                            "volume": float(row[5]) if len(row) > 5 else 0.0,
                        }
                    )
        if not candles:
            raise NiyamAPIError(502, f"Empty live klines from Niyam for {symbol}", payload=raw)
        candles.sort(key=lambda c: c["time"])
        return candles

    async def _fetch_and_cache_klines(
        self, symbol: str, interval: str = "1m"
    ) -> List[Dict[str, Any]]:
        raw = await self.niyam.get_klines(
            symbol, interval=interval, limit=self.KLINES_FETCH_LIMIT
        )
        candles = self._parse_klines_payload(symbol, raw)
        existing_prices = await redis_cache.get_price_samples(symbol)
        if interval == "1m" and len(existing_prices) < 21:
            await redis_cache.seed_price_samples(symbol, [c["close"] for c in candles[-80:]])
        await redis_cache.set_json(
            f"mkt:klines:{symbol}:{interval}",
            {"candles": candles, "fetched_at": time.time()},
            ttl_seconds=self.KLINES_CACHE_TTL_SEC,
        )
        return candles

    def _schedule_klines_refresh(self, symbol: str, interval: str) -> None:
        key = f"{symbol}:{interval}"
        existing = self._inflight_klines.get(key)
        if existing and not existing.done():
            return

        async def _job():
            try:
                await self._fetch_and_cache_klines(symbol, interval=interval)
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
            fresh = self.KLINES_FRESH_SEC if interval == "1m" else self.KLINES_SLOW_FRESH_SEC
            if age >= fresh:
                self._schedule_klines_refresh(sym, interval)
            return cached["candles"][-limit:]

        return (await self._fetch_and_cache_klines(sym, interval=interval))[-limit:]

    async def prewarm(self) -> None:
        """Warm TCP/TLS connection pool and cache all default INR watchlist tickers & BTCINR klines."""
        try:
            await asyncio.gather(
                self.get_market_snapshot(),
                self.get_ticker_cached("BTCINR"),
                self.get_klines_cached("BTCINR", interval="1m", limit=80),
                return_exceptions=True,
            )
        except Exception as exc:
            logger.debug("Prewarm failed: %s", exc)


class BotSchedulerService:
    def __init__(self) -> None:
        self.niyam = NiyamClient()
        self.market = MarketFeedService(self.niyam)
        self.contracts = ContractService(self.niyam)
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
        from app.services.demo import expire_demos
        async with AsyncSessionLocal() as cleanup_db:
            await expire_demos(cleanup_db)
        from app.services.workspace_engine import run_workspace_tick
        await run_workspace_tick(self, t_now_ms)
        async with AsyncSessionLocal() as db:
            rows = (
                await db.execute(
                    select(TradingAccount.id, BotConfig.symbol)
                    .join(BotConfig, BotConfig.account_id == TradingAccount.id)
                    .where(
                        TradingAccount.is_active.is_(True),
                        BotConfig.bot_enabled.is_(True),
                    )
                )
            ).all()
        if not rows:
            return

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

        await asyncio.gather(*(_fetch_sym(s) for s in sorted({sym for _, sym in rows})))
        usd_inr = await self.market.get_usd_inr_rate()

        events: List[Dict[str, Any]] = []
        for account_id, _ in rows:
            if not await redis_cache.acquire_account_lock(account_id):
                continue
            try:
                result = await self._run_account(
                    account_id, tickers, prices_by_sym, usd_inr, t_now_ms
                )
                if result:
                    events.append(result)
            except Exception as exc:
                logger.exception("Cycle failed for account %s: %s", account_id, exc)
            finally:
                await redis_cache.release_account_lock(account_id)

        if events:
            await self.broadcast(
                {"type": "bot_tick", "timestamp_ms": t_now_ms, "updates": events}
            )

    async def _run_account(
        self,
        account_id: int,
        tickers: Dict[str, Dict[str, Any]],
        prices_by_sym: Dict[str, List[float]],
        usd_inr: Optional[float],
        t_now_ms: int,
    ) -> Optional[Dict[str, Any]]:
        """Load, run and commit one account while its lock is held.

        Reading inside the lock picks up the latest settings, and committing before
        the lock is released lets a waiting manual order see the new position.
        """
        async with AsyncSessionLocal() as db:
            acct = (
                await db.execute(
                    select(TradingAccount)
                    .options(
                        selectinload(TradingAccount.bot_config),
                        selectinload(TradingAccount.runtime_state),
                    )
                    .where(TradingAccount.id == account_id)
                )
            ).scalar_one_or_none()
            cfg = acct.bot_config if acct else None
            if not cfg or not cfg.bot_enabled or cfg.symbol not in tickers:
                return None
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
                spec=await self.contracts.get(cfg.symbol),
                usd_inr=usd_inr,
            )
            await db.commit()
            return result


bot_scheduler = BotSchedulerService()
