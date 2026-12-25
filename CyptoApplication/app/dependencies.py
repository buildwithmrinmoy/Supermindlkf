from typing import Optional

from fastapi import Cookie, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import User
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
    if not is_pin_unlocked(payload):
        raise HTTPException(status_code=status.HTTP_423_LOCKED, detail="Trading PIN required")
    return user
