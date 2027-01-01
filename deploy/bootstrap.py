#!/usr/bin/env python3
"""Generate server-only secrets once; never print or replace existing secrets."""
import os
from pathlib import Path
import pwd
import secrets
from cryptography.fernet import Fernet

root = Path("/www/supermind-portal")
shared = root / "shared"
shared.mkdir(mode=0o750, parents=True, exist_ok=True)
www = pwd.getpwnam("www")
os.chown(shared, www.pw_uid, www.pw_gid)
os.chmod(shared, 0o750)
env_path = shared / ".env"
if not env_path.exists():
    values = {
        "APP_NAME": "Supermind LKF Trading Portal", "APP_ENV": "production",
        "HOST": "127.0.0.1", "PORT": "8000", "LOG_LEVEL": "INFO",
        "JWT_SECRET_KEY": secrets.token_hex(48),
        "ENCRYPTION_MASTER_KEY": Fernet.generate_key().decode(),
        "SESSION_COOKIE_SECURE": "true", "PIN_IDLE_TIMEOUT_MINUTES": "5",
        "DEMO_ENABLED": "true", "DEMO_SESSION_SECONDS": "7200",
        "DEMO_STARTING_BALANCE_INR": "100000",
        "DEFAULT_OPERATOR_EMAIL": "operator@supermindlkf.in",
        "DEFAULT_OPERATOR_MOBILE": "9" + "".join(secrets.choice("0123456789") for _ in range(9)),
        "DEFAULT_OPERATOR_PASSWORD": secrets.token_urlsafe(30),
        "DEFAULT_OPERATOR_PIN": "".join(secrets.choice("0123456789") for _ in range(4)),
        "DATABASE_URL": "sqlite+aiosqlite:////www/supermind-portal/shared/portal.db",
        "REDIS_URL": "redis://127.0.0.1:6379/1", "REDIS_ALLOW_MEMORY_FALLBACK": "false",
        "NIYAM_API_BASE_URL": "https://api.niyam.exchange",
        "NIYAM_BASE_URL": "https://api.niyam.exchange",
        "NIYAM_API_KEY": "", "NIYAM_API_SECRET": "",
        "NIYAM_DEFAULT_SYMBOL": "BTCINR", "NIYAM_HTTP_TIMEOUT_SECONDS": "6.0",
        "BOT_SCHEDULER_ENABLED": "true", "BOT_TICK_INTERVAL_SECONDS": "5",
    }
    # Quoted values work with both Pydantic dotenv and aaPanel's environment loader.
    with open(env_path, "x", opener=lambda path, flags: os.open(path, flags, 0o640)) as stream:
        for key, value in values.items():
            stream.write(f'{key}="{value}"\n')
    os.chown(env_path, 0, www.pw_gid)
    print("Created private production configuration; generated credentials remain on the server")
else:
    print("Preserving existing production configuration")
app_env = root / "repository/CyptoApplication/.env"
if not app_env.exists() and not app_env.is_symlink():
    app_env.symlink_to(env_path)
backups = root / "backups"
backups.mkdir(mode=0o700, exist_ok=True)
os.chmod(backups, 0o700)