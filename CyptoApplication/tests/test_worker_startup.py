"""A Passenger worker must never silently run with isolated account locks."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import worker


@pytest.mark.parametrize("enabled,memory,phrase", [
    (False, False, "BOT_SCHEDULER_ENABLED"),
    (True, True, "shared Redis"),
])
def test_worker_refuses_disabled_scheduler_or_memory_fallback(monkeypatch, enabled, memory, phrase):
    monkeypatch.setattr(worker, "get_settings", lambda: SimpleNamespace(BOT_SCHEDULER_ENABLED=enabled))
    cache = SimpleNamespace(connect=AsyncMock(), close=AsyncMock(), using_memory_fallback=memory)
    scheduler = SimpleNamespace(start=AsyncMock(), stop=AsyncMock())
    init = AsyncMock()
    monkeypatch.setattr(worker, "redis_cache", cache)
    monkeypatch.setattr(worker, "bot_scheduler", scheduler)
    monkeypatch.setattr(worker, "init_db", init)
    with pytest.raises(RuntimeError, match=phrase):
        asyncio.run(worker.main())
    init.assert_not_awaited()
    scheduler.start.assert_not_awaited()
    if enabled:
        cache.close.assert_awaited_once()
