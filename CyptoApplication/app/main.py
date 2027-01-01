from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from urllib.parse import urlsplit

from app.config import get_settings
from app.database import AsyncSessionLocal, init_db
from app.routers import (
    accounts,
    analytics,
    assistant,
    auth,
    bot,
    history,
    market,
    pages,
    positions,
    preferences,
    system,
    strategies,
    ws,
)
from app.services.redis_cache import redis_cache
from app.services.scheduler import bot_scheduler
from app.services.seed import bootstrap_initial_data

settings = get_settings()
logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await init_db()
    await redis_cache.connect()
    async with AsyncSessionLocal() as db:
        await bootstrap_initial_data(db)
    await bot_scheduler.start()
    try:
        yield
    finally:
        await bot_scheduler.stop()
        await redis_cache.close()


app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    docs_url="/api/docs" if settings.APP_ENV != "production" else None,
    redoc_url=None,
    lifespan=lifespan,
)


@app.middleware("http")
async def same_origin_mutations(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        source = request.headers.get("origin") or request.headers.get("referer")
        if source:
            origin = urlsplit(source)
            if origin.scheme not in {"http", "https"} or origin.netloc.lower() != request.url.netloc.lower():
                return JSONResponse(status_code=403, content={"detail": "This request must originate from this portal."})
    return await call_next(request)


@app.exception_handler(Exception)
async def unexpected_error(request: Request, __: Exception) -> JSONResponse:
    # Starlette still logs the traceback; the UI needs JSON it can show.
    if request.method == "GET":
        detail = "This did not load because of a problem on our server. Please try again."
    else:
        detail = "Something went wrong on our server. Nothing was confirmed; check your positions before retrying."
    return JSONResponse(status_code=500, content={"detail": detail})


app.mount("/static", StaticFiles(directory="app/static"), name="static")

app.include_router(pages.router)
app.include_router(auth.router)
app.include_router(accounts.router)
app.include_router(bot.router)
app.include_router(strategies.router)
app.include_router(positions.router)
app.include_router(history.router)
app.include_router(preferences.router)
app.include_router(analytics.router)
app.include_router(market.router)
app.include_router(assistant.router)
app.include_router(system.router)
app.include_router(ws.router)


@app.get("/health")
async def health_check():
    redis_status = await redis_cache.health()
    return {"status": "ok", "redis": redis_status}


@app.get("/ready")
async def readiness_check():
    """Read-only readiness; never includes private connection strings or errors."""
    import time
    from sqlalchemy import text

    current = get_settings()
    database_status = "error"
    try:
        async with AsyncSessionLocal() as db:
            await db.execute(text("SELECT 1"))
        database_status = "connected"
    except Exception:
        pass
    cache_status = {"status": "error", "backend": "unknown"}
    try:
        cache_status = await redis_cache.health()
    except Exception:
        pass
    cache_ok = cache_status.get("status") == "connected"
    if not current.REDIS_ALLOW_MEMORY_FALLBACK:
        cache_ok = cache_ok and cache_status.get("backend") == "redis"
    scheduler_status = "disabled"
    scheduler_ok = True
    if current.BOT_SCHEDULER_ENABLED:
        scheduler_status = "stale"
        scheduler_ok = False
        try:
            heartbeat = await redis_cache.get_json("workspace:heartbeat")
            age = time.time() * 1000 - float((heartbeat or {}).get("time", 0))
            scheduler_ok = bot_scheduler._running and 0 <= age < max(30000, current.BOT_TICK_INTERVAL_SECONDS * 3000)
            if scheduler_ok:
                scheduler_status = "running"
        except Exception:
            pass
    ready = database_status == "connected" and cache_ok and scheduler_ok
    return JSONResponse(status_code=200 if ready else 503, content={
        "status": "ready" if ready else "degraded", "database": database_status,
        "redis": {"status": "connected" if cache_ok else "error",
                  "backend": cache_status.get("backend", "unknown")},
        "scheduler": scheduler_status,
    })