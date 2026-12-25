"""WSGI entrypoint for cPanel 'Setup Python App' (Phusion Passenger).

Delegates to wsgi_app.application (fork-safe lazy a2wsgi initialization).
"""

import os
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

os.chdir(APP_DIR)

from wsgi_app import application  # noqa: E402, F401
