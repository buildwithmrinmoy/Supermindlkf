"""Fork-safe WSGI entrypoint for cPanel Phusion Passenger.

Lazily initializes a2wsgi.ASGIMiddleware inside each worker PID after Passenger
forks, so asyncio event loops, MySQL pools, and background tasks are never
inherited across fork() in a broken state.
"""

import asyncio
import logging
import os
import sys
import threading
import time

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

os.chdir(APP_DIR)

logger = logging.getLogger(__name__)


class CreateMissingTables:
    """Adds missing database tables on a worker's first request.

    a2wsgi never sends ASGI startup events, so the lifespan in app.main does not run
    under Passenger. Tables and the shared cache are initialized here. The bot scheduler is deliberately
    not started: Passenger may run several workers, and each would trade on its own.
    """

    def __init__(self, app, retry_seconds: float = 30.0):
        self.app = app
        self.retry_seconds = retry_seconds
        self._done = False
        self._next_try = 0.0
        self._lock = asyncio.Lock()
        self._cache_ready = False
        self._cache_next_try = 0.0

    async def __call__(self, scope, receive, send):
        # The worker publishes its heartbeat and account locks through Redis.
        # Without this connection Passenger silently uses process-local memory.
        if not self._cache_ready:
            async with self._lock:
                if not self._cache_ready and time.monotonic() >= self._cache_next_try:
                    from app.services.redis_cache import redis_cache

                    try:
                        await redis_cache.connect()
                        self._cache_ready = True
                    except Exception:
                        logger.exception("Could not connect to the shared cache; will retry")
                        self._cache_next_try = time.monotonic() + self.retry_seconds
            if not self._cache_ready:
                from starlette.responses import JSONResponse

                await JSONResponse(
                    {"detail": "Trading service cache is unavailable. Please try again shortly."},
                    status_code=503,
                )(scope, receive, send)
                return
        if not self._done and time.monotonic() >= self._next_try:
            async with self._lock:
                if not self._done and time.monotonic() >= self._next_try:
                    await self._create()
        await self.app(scope, receive, send)

    async def _create(self) -> None:
        from app import database
        from app.services.seed import bootstrap_initial_data

        try:
            await database.init_db()
            # Passenger skips FastAPI's lifespan, including operator bootstrap.
            # The bootstrap only seeds an empty database; existing credentials stay intact.
            async with database.AsyncSessionLocal() as db:
                await bootstrap_initial_data(db)
            self._done = True
        except Exception:
            # Another worker may have created the table first, or the database is down.
            logger.exception("Could not check the database tables; will retry")
            self._next_try = time.monotonic() + self.retry_seconds


_lock = threading.Lock()
_wsgi_app = None
_wsgi_pid = None


def _get_wsgi_app():
    global _wsgi_app, _wsgi_pid
    pid = os.getpid()
    if _wsgi_app is None or _wsgi_pid != pid:
        with _lock:
            pid = os.getpid()
            if _wsgi_app is None or _wsgi_pid != pid:
                from a2wsgi import ASGIMiddleware
                from app.main import app as asgi_app

                _wsgi_app = ASGIMiddleware(CreateMissingTables(asgi_app))
                _wsgi_pid = pid
    return _wsgi_app


def application(environ, start_response):
    return _get_wsgi_app()(environ, start_response)
