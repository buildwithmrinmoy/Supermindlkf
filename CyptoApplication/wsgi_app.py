"""Fork-safe WSGI entrypoint for cPanel Phusion Passenger.

Lazily initializes a2wsgi.ASGIMiddleware inside each worker PID after Passenger
forks, so asyncio event loops, MySQL pools, and background tasks are never
inherited across fork() in a broken state.
"""

import os
import sys
import threading

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

os.chdir(APP_DIR)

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

                _wsgi_app = ASGIMiddleware(asgi_app)
                _wsgi_pid = pid
    return _wsgi_app


def application(environ, start_response):
    return _get_wsgi_app()(environ, start_response)
