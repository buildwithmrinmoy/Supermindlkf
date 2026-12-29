from typing import Optional

from fastapi import Cookie, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import User, DemoIdentity, RevokedSession
from app.services.redis_cache import redis_cache
import time
from app.security import decode_session_token, is_pin_unlocked

SESSION_COOKIE_NAME = "niyam_session"


async def get_authenticated_user(
    niyam_session: Optional[str] = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> tuple[User, dict]:
    if not niyam_session:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    return await resolve_session(niyam_session, db)


async def resolve_session(token, db):
    payload = decode_session_token(token) if token else None
    if not payload or "sub" not in payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired or invalid",
        )
    if payload.get("sid") and await redis_cache.get_json(f"session:revoked:{payload['sid']}"):
        raise HTTPException(401, "Session ended. Sign in again.")
    revoked = await db.get(RevokedSession, payload["sid"]) if payload.get("sid") else None
    if revoked and revoked.reason != "locked":
        raise HTTPException(401, "Session ended. Sign in again.")
    if revoked:
        payload = {**payload, "pin_verified": False}
    try:
        user_id = int(payload["sub"])
    except (ValueError, TypeError):
        raise HTTPException(401, "Invalid session identity")
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
        )
    demo = await db.get(DemoIdentity, user_id)
    if bool(demo) != (payload.get("mode") == "demo"):
        raise HTTPException(401, "Session mode does not match its identity")
    if demo and demo.expires_at_ms <= int(time.time() * 1000):
        raise HTTPException(401, "Demo expired. Start a new demo.")
    if payload.get("mode") == "niyam_api":
        from app.services.niyam_access import validate_connection_session
        await validate_connection_session(db, payload, user)
    elif payload.get("mode", "portal") not in ("portal", "demo"):
        raise HTTPException(401, "Invalid session mode")
    return user, payload


async def require_pin_unlocked(
    auth_ctx: tuple[User, dict] = Depends(get_authenticated_user),
) -> User:
    user, payload = auth_ctx
    if not is_pin_unlocked(payload):
        raise HTTPException(status_code=status.HTTP_423_LOCKED, detail="Trading PIN required")
    return user
