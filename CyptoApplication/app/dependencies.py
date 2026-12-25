import time
from typing import Optional

from fastapi import Cookie, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.models import User
from app.security import decode_session_token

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
    payload = decode_session_token(niyam_session)
    if not payload or "sub" not in payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired or invalid",
        )
    user_id = int(payload["sub"])
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
        )
    return user, payload


async def require_pin_unlocked(
    auth_ctx: tuple[User, dict] = Depends(get_authenticated_user),
) -> User:
    user, payload = auth_ctx
    settings = get_settings()
    if not payload.get("pin_verified"):
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail="Trading PIN required",
        )
    verified_at = int(payload.get("pin_verified_at") or 0)
    timeout_sec = (user.pin_timeout_minutes or settings.PIN_TIMEOUT_MINUTES) * 60
    if timeout_sec > 0 and (int(time.time()) - verified_at) > timeout_sec:
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail="Trading PIN locked due to inactivity",
        )
    return user
