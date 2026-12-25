"""WSGI entrypoint for cPanel 'Setup Python App' (Phusion Passenger).

Note: Passenger (WSGI) serves HTTP routes and REST APIs but does not support
WebSockets (/ws) natively and may sleep idle workers. If your host allows
persistent background processes, prefer running `uvicorn` directly with an
`.htaccess` reverse proxy (see README.md).
"""

import os
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

os.chdir(APP_DIR)

from a2wsgi import ASGIMiddleware  # noqa: E402
from app.main import app as asgi_app  # noqa: E402

application = ASGIMiddleware(asgi_app)
