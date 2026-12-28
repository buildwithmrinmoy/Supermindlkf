"""Dedicated scheduler for WSGI hosts: python -m app.worker (one worker, shared Redis)."""
import asyncio
from app.database import init_db
from app.services.redis_cache import redis_cache
from app.services.scheduler import bot_scheduler


async def main():
    await init_db()
    await redis_cache.connect()
    await bot_scheduler.start()
    try:
        await asyncio.Event().wait()
    finally:
        await bot_scheduler.stop()
        await redis_cache.close()


if __name__ == "__main__":
    asyncio.run(main())
