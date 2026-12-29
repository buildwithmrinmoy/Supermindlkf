import base64
import hashlib
import secrets
import time
from typing import Any, Optional

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError, InvalidHashError
from cryptography.fernet import Fernet

from app.config import get_settings

_ph = PasswordHasher()
SESSION_SECONDS = 86400


def _derive_fernet_key(raw_key: str, fallback_secret: str) -> bytes:
    """Return a valid 32-byte url-safe base64 Fernet key."""
    if raw_key:
        try:
            Fernet(raw_key.encode("utf-8"))
            return raw_key.encode("utf-8")
        except Exception:
            pass
    digest = hashlib.sha256(fallback_secret.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


def _get_fernet() -> Fernet:
    settings = get_settings()
    key = _derive_fernet_key(settings.ENCRYPTION_MASTER_KEY, settings.JWT_SECRET_KEY)
    return Fernet(key)


def hash_secret(plain: str) -> str:
    return _ph.hash(plain)


def verify_secret(plain: str, hashed: str) -> bool:
    try:
        return _ph.verify(hashed, plain)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def encrypt_api_credential(plain: str) -> str:
    return _get_fernet().encrypt(plain.encode("utf-8")).decode("utf-8")


def decrypt_api_credential(ciphertext: str) -> str:
    if ciphertext.startswith("demo:"):
        raise ValueError("Demo accounts have no exchange credentials")
    return _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")


def mask_api_key(api_key: str) -> str:
    clean = api_key.strip()
    if len(clean) <= 8:
        return "nk_••••" + clean[-2:] if len(clean) >= 2 else "nk_••••"
    return f"{clean[:4]}••••{clean[-4:]}"


def create_session_token(
    user_id: int,
    pin_verified: bool,
    pin_verified_at: Optional[int] = None,
    expires_at: Optional[int] = None,
    session_id: Optional[str] = None,
    mode: str = "portal",
    connection: Optional[str] = None,
) -> str:
    """`pin_verified_at` is the last confirmed activity; `expires_at` is the hard login limit."""
    settings = get_settings()
    now = int(time.time())
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "pin_verified": pin_verified,
        "pin_verified_at": pin_verified_at or (now if pin_verified else 0),
        "iat": now,
        "exp": expires_at or now + SESSION_SECONDS,
        "sid": session_id or secrets.token_hex(8),
        "mode": mode,
    }
    if connection:
        payload["connection"] = connection
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm="HS256")


def decode_session_token(token: str) -> Optional[dict[str, Any]]:
    settings = get_settings()
    try:
        return jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None


def is_pin_unlocked(payload: dict[str, Any]) -> bool:
    """True while the PIN was entered and the user has been active recently enough."""
    if payload.get("mode") in ("demo", "niyam_api"):
        return int(payload.get("exp", 0)) > int(time.time())
    if not payload.get("pin_verified"):
        return False
    idle = int(time.time()) - int(payload.get("pin_verified_at") or 0)
    return idle <= get_settings().PIN_IDLE_TIMEOUT_MINUTES * 60
