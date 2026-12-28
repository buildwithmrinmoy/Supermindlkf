"""Redis cache & distributed lock manager with safe in-memory fallback for dev."""

import asyncio
import json
import logging
import time
from collections import deque
from typing import Any, Dict, List, Optional

import redis.asyncio as aioredis

from app.config import get_settings

logger = logging.getLogger(__name__)


class InMemoryCacheBackend:
    """Async Redis-compatible subset used only when REDIS_ALLOW_MEMORY_FALLBACK=True."""

    def __init__(self) -> None:
        self._kv: dict[str, tuple[str, Optional[float]]] = {}
        self._lists: dict[str, deque[str]] = {}
        self._locks: dict[str, float] = {}
        self._mu = asyncio.Lock()

    def _is_expired(self, key: str) -> bool:
        if key not in self._kv:
            return True
        _, exp = self._kv[key]
        if exp is not None and time.monotonic() > exp:
            del self._kv[key]
            return True
        return False

    async def get(self, key: str) -> Optional[str]:
        async with self._mu:
            if self._is_expired(key):
                return None
            return self._kv[key][0]

    async def set(
        self,
        key: str,
        value: str,
        ex: Optional[int] = None,
        px: Optional[int] = None,
        nx: bool = False,
    ) -> bool:
        async with self._mu:
            if nx and not self._is_expired(key):
                return False
            ttl = (px / 1000.0) if px is not None else (float(ex) if ex is not None else None)
            exp = (time.monotonic() + ttl) if ttl is not None else None
            self._kv[key] = (value, exp)
            return True

    async def delete(self, key: str) -> None:
        async with self._mu:
            self._kv.pop(key, None)

    async def incr(self, key: str) -> int:
        async with self._mu:
            val = 0
            if not self._is_expired(key):
                val = int(self._kv[key][0])
            val += 1
            exp = self._kv[key][1] if key in self._kv else None
            self._kv[key] = (str(val), exp)
            return val

    async def expire(self, key: str, seconds: int) -> None:
        async with self._mu:
            if key in self._kv:
                self._kv[key] = (self._kv[key][0], time.monotonic() + seconds)

    async def rpush_trim(self, key: str, value: str, max_len: int = 200) -> None:
        async with self._mu:
            dq = self._lists.setdefault(key, deque(maxlen=max_len))
            dq.append(value)

    async def lrange(self, key: str, start: int = 0, end: int = -1) -> List[str]:
        async with self._mu:
            items = list(self._lists.get(key, []))
            if end == -1:
                return items[start:]
            return items[start : end + 1]

    async def ping(self) -> bool:
        return True

    async def close(self) -> None:
        return None


class RedisCacheService:
    def __init__(self) -> None:
        self._redis: Optional[aioredis.Redis] = None
        self._memory: InMemoryCacheBackend = InMemoryCacheBackend()
        self.using_memory_fallback = True

    async def increment_window(self, key: str, seconds: int) -> int:
        backend = self._redis if self._redis is not None else self._memory
        count = int(await backend.incr(key))
        if count == 1:
            await backend.expire(key, seconds)
        return count

    async def connect(self) -> None:
        settings = get_settings()
        try:
            client = aioredis.from_url(
                settings.REDIS_URL,
                encoding="utf-8",
                decode_responses=True,
                socket_connect_timeout=2.0,
            )
            await client.ping()
            self._redis = client
            self.using_memory_fallback = False
            logger.info("Connected to Redis at %s", settings.REDIS_URL)
        except Exception as exc:
            if not settings.REDIS_ALLOW_MEMORY_FALLBACK:
                raise RuntimeError(f"Redis connection failed: {exc}") from exc
            logger.warning(
                "Redis unavailable (%s); using in-memory cache fallback (dev mode).",
                exc,
            )
            self._memory = InMemoryCacheBackend()
            self.using_memory_fallback = True

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
        if self._memory is not None:
            await self._memory.close()

    async def health(self) -> Dict[str, Any]:
        if self._redis is not None:
            try:
                ok = await self._redis.ping()
                return {"status": "connected" if ok else "error", "backend": "redis"}
            except Exception as exc:
                return {"status": "error", "backend": "redis", "detail": str(exc)}
        return {"status": "connected", "backend": "memory_fallback"}

    async def get_json(self, key: str) -> Optional[Any]:
        raw = (
            await self._redis.get(key)
            if self._redis is not None
            else await self._memory.get(key)  # type: ignore[union-attr]
        )
        if raw is None:
            return None
        return json.loads(raw)

    async def set_json(self, key: str, value: Any, ttl_seconds: int) -> None:
        serialized = json.dumps(value)
        if self._redis is not None:
            await self._redis.set(key, serialized, ex=ttl_seconds)
        else:
            await self._memory.set(key, serialized, ex=ttl_seconds)  # type: ignore[union-attr]

    async def delete(self, key: str) -> None:
        if self._redis is not None:
            await self._redis.delete(key)
        else:
            await self._memory.delete(key)  # type: ignore[union-attr]

    # -------- Price Ring Buffer (Warm-up Samples P_1..P_t) --------

    async def append_price_sample(
        self, symbol: str, price: float, max_samples: int = 200
    ) -> None:
        key = f"mkt:prices:{symbol}"
        val = str(price)
        if self._redis is not None:
            pipe = self._redis.pipeline()
            pipe.rpush(key, val)
            pipe.ltrim(key, -max_samples, -1)
            pipe.expire(key, 86400)
            await pipe.execute()
        else:
            await self._memory.rpush_trim(key, val, max_len=max_samples)  # type: ignore[union-attr]

    async def seed_price_samples(self, symbol: str, prices: List[float]) -> None:
        key = f"mkt:prices:{symbol}"
        if self._redis is not None:
            await self._redis.delete(key)
            if prices:
                pipe = self._redis.pipeline()
                pipe.rpush(key, *[str(p) for p in prices[-200:]])
                pipe.expire(key, 86400)
                await pipe.execute()
        else:
            await self._memory.delete(key)  # type: ignore[union-attr]
            for p in prices[-200:]:
                await self._memory.rpush_trim(key, str(p), max_len=200)  # type: ignore[union-attr]

    async def get_price_samples(self, symbol: str) -> List[float]:
        key = f"mkt:prices:{symbol}"
        if self._redis is not None:
            raw = await self._redis.lrange(key, 0, -1)
        else:
            raw = await self._memory.lrange(key, 0, -1)  # type: ignore[union-attr]
        out: List[float] = []
        for item in raw:
            try:
                val = float(item)
                if val > 0:
                    out.append(val)
            except ValueError:
                continue
        return out

    # -------- Distributed Per-Account Execution Lock --------

    async def acquire_account_lock(self, account_id: int, ttl_ms: int = 60000) -> bool:
        key = f"acct:lock:{account_id}"
        if self._redis is not None:
            res = await self._redis.set(key, "1", px=ttl_ms, nx=True)
            return bool(res)
        return await self._memory.set(key, "1", px=ttl_ms, nx=True)  # type: ignore[union-attr]

    async def release_account_lock(self, account_id: int) -> None:
        await self.delete(f"acct:lock:{account_id}")

    # -------- PIN Brute-Force Counter --------

    async def record_pin_failure(self, user_id: int, window_sec: int = 900) -> int:
        key = f"session:pin_fails:{user_id}"
        if self._redis is not None:
            count = await self._redis.incr(key)
            if count == 1:
                await self._redis.expire(key, window_sec)
            return int(count)
        count = await self._memory.incr(key)  # type: ignore[union-attr]
        if count == 1:
            await self._memory.expire(key, window_sec)  # type: ignore[union-attr]
        return count

    async def get_pin_failures(self, user_id: int) -> int:
        key = f"session:pin_fails:{user_id}"
        raw = (
            await self._redis.get(key)
            if self._redis is not None
            else await self._memory.get(key)  # type: ignore[union-attr]
        )
        return int(raw) if raw else 0

    async def clear_pin_failures(self, user_id: int) -> None:
        await self.delete(f"session:pin_fails:{user_id}")


redis_cache = RedisCacheService()
