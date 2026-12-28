"""Contract limits (quantity, notional, leverage, fees) read live from Niyam exchangeInfo."""

import asyncio
import logging
import time
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional

from app.services.niyam_client import NiyamClient
from app.services.redis_cache import redis_cache

logger = logging.getLogger(__name__)

CACHE_KEY = "mkt:contracts"


@dataclass(frozen=True)
class ContractSpec:
    symbol: str
    name: str
    base_asset: str
    quote_asset: str
    max_leverage: int
    min_qty: float
    max_qty: float
    qty_precision: int
    min_notional: float
    price_precision: int
    taker_fee_rate: float  # fraction: 0.001 == 0.1%
    maintenance_tiers: tuple  # ((leverage_from, leverage_to, pct_of_margin), ...)
    maker_fee_rate: Optional[float] = None

    @property
    def qty_step(self) -> float:
        return round(10.0 ** -self.qty_precision, 8)

    def maintenance_pct(self, leverage: int) -> float:
        for start, end, pct in self.maintenance_tiers:
            if start <= leverage <= end:
                return float(pct)
        return float(self.maintenance_tiers[-1][2]) if self.maintenance_tiers else 0.0

    def to_public_dict(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "name": self.name,
            "base_asset": self.base_asset,
            "quote_asset": self.quote_asset,
            "max_leverage": self.max_leverage,
            "min_qty": self.min_qty,
            "max_qty": self.max_qty,
            "qty_step": self.qty_step,
            "min_notional": self.min_notional,
            "price_precision": self.price_precision,
            "taker_fee_rate": self.taker_fee_rate,
            "maker_fee_rate": self.maker_fee_rate,
        }


def parse_contract(raw: Dict[str, Any]) -> ContractSpec:
    filters = {f.get("filterType"): f for f in raw.get("filters") or []}
    # The app only sends MARKET orders, so the market quantity limits apply.
    qty = filters.get("MARKET_QTY_SIZE") or filters["LIMIT_QTY_SIZE"]
    tiers = tuple(
        (int(t["rangeStart"]), int(t["rangeEnd"]), float(t["percentageValue"]))
        for t in raw.get("maintenanceMarginConfig") or []
    ) or ((1, 10_000, float(raw.get("maintenanceMarginPercentage") or 0)),)
    return ContractSpec(
        symbol=str(raw["name"]).upper(),
        name=str(raw.get("contractName") or raw["name"]),
        base_asset=str(raw.get("baseAsset") or ""),
        quote_asset=str(raw.get("quoteAsset") or ""),
        max_leverage=int(float(raw["maxLeverage"])),
        min_qty=float(qty["minQty"]),
        max_qty=float(qty["maxQty"]),
        qty_precision=int(raw["quantityPrecision"]),
        min_notional=float((filters.get("MIN_NOTIONAL") or {}).get("notional") or 0),
        price_precision=int(raw["pricePrecision"]),
        taker_fee_rate=float(raw["takerFee"]) / 100.0,  # exchange quotes percent
        maker_fee_rate=float(raw["makerFee"]) / 100.0 if raw.get("makerFee") is not None else None,
        maintenance_tiers=tiers,
    )


class ContractService:
    REFRESH_SEC = 3600
    RETRY_SEC = 30
    CACHE_TTL_SEC = 7 * 86400  # keep the last good copy through exchange outages

    def __init__(self, niyam: NiyamClient) -> None:
        self.niyam = niyam
        self.reset()

    def reset(self) -> None:
        self._specs: Dict[str, ContractSpec] = {}
        self._fetched_at = 0.0
        self._last_attempt = 0.0
        self._lock = asyncio.Lock()

    async def ensure_loaded(self) -> bool:
        """Refresh when stale. Returns False only if no limits are available at all."""
        now = time.time()
        if self._specs and now - self._fetched_at < self.REFRESH_SEC:
            return True
        async with self._lock:
            now = time.time()
            if self._specs and now - self._fetched_at < self.REFRESH_SEC:
                return True
            if not self._specs:
                await self._load_cached()
                if self._specs and now - self._fetched_at < self.REFRESH_SEC:
                    return True
            if now - self._last_attempt >= self.RETRY_SEC:
                self._last_attempt = now
                await self._fetch()
        return bool(self._specs)

    async def _load_cached(self) -> None:
        cached = await redis_cache.get_json(CACHE_KEY)
        if not isinstance(cached, dict):
            return
        try:
            self._specs = {
                row["symbol"]: ContractSpec(
                    **{**row, "maintenance_tiers": tuple(map(tuple, row["maintenance_tiers"]))}
                )
                for row in cached["contracts"]
            }
            self._fetched_at = float(cached["fetched_at"])
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("Ignoring unreadable contract cache: %s", exc)
            self._specs = {}

    async def _fetch(self) -> None:
        try:
            raw = await self.niyam.get_exchange_info()
            rows = raw.get("contracts") if isinstance(raw, dict) else None
        except Exception as exc:
            logger.warning("Contract limits refresh failed: %s", exc)
            return
        specs: Dict[str, ContractSpec] = {}
        for row in rows or []:
            try:
                spec = parse_contract(row)
                specs[spec.symbol] = spec
            except (KeyError, TypeError, ValueError) as exc:
                logger.warning("Skipping unreadable contract %s: %s", row.get("name"), exc)
        if not specs:
            return
        self._specs = specs
        self._fetched_at = time.time()
        await redis_cache.set_json(
            CACHE_KEY,
            {
                "contracts": [asdict(s) for s in specs.values()],
                "fetched_at": self._fetched_at,
            },
            ttl_seconds=self.CACHE_TTL_SEC,
        )

    async def get(self, symbol: str) -> Optional[ContractSpec]:
        await self.ensure_loaded()
        return self._specs.get(symbol.upper())

    async def list_inr(self) -> List[ContractSpec]:
        await self.ensure_loaded()
        return [s for s in self._specs.values() if s.quote_asset == "INR"]
