"""Dedicated scheduler for WSGI hosts: python -m app.worker (one worker, shared Redis)."""
import asyncio
from app.config import get_settings
from app.database import init_db
from app.services.redis_cache import redis_cache
from app.services.scheduler import bot_scheduler


async def main():
    if not get_settings().BOT_SCHEDULER_ENABLED:
        raise RuntimeError("Dedicated worker requires BOT_SCHEDULER_ENABLED=true")
    await redis_cache.connect()
    try:
        if redis_cache.using_memory_fallback:
            raise RuntimeError("Dedicated worker requires shared Redis; memory fallback cannot coordinate with Passenger")
        await init_db()
        await bot_scheduler.start()
        await asyncio.Event().wait()
    finally:
        await bot_scheduler.stop()
        await redis_cache.close()


if __name__ == "__main__":
    asyncio.run(main())
