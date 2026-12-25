import secrets
import time
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.dependencies import (
    SESSION_COOKIE_NAME,
    get_authenticated_user,
    require_pin_unlocked,
)
from app.models import AccountRuntimeState, BotConfig, TradingAccount, User
from app.schemas import LoginRequest, PinUpdateRequest, PinVerifyRequest, RegisterRequest
from app.security import (
    SESSION_SECONDS,
    create_session_token,
    encrypt_api_credential,
    hash_secret,
    is_pin_unlocked,
    mask_api_key,
    verify_secret,
)
from app.services.redis_cache import redis_cache

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _set_session_cookie(
    response: Response, token: str, max_age: int = SESSION_SECONDS
) -> None:
    settings = get_settings()
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.SESSION_COOKIE_SECURE,
        max_age=max_age,
    )


def _lock_key(session_id: str) -> str:
    return f"session:locked:{session_id}"


@router.post("/login")
async def login(
    payload: LoginRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    ident = payload.identifier.strip()
    stmt = select(User).where(or_(User.email == ident, User.mobile == ident))
    user = (await db.execute(stmt)).scalar_one_or_none()
    if not user or not verify_secret(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email/mobile or password",
        )

    token = create_session_token(user_id=user.id, pin_verified=False)
    _set_session_cookie(response, token)
    return {"status": "password_verified", "require_pin": True, "email": user.email}


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(
    payload: RegisterRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    email = payload.email.strip().lower()
    mobile = payload.mobile.strip() if payload.mobile else None

    filters = [User.email == email]
    if mobile:
        filters.append(User.mobile == mobile)
    existing = (await db.execute(select(User).where(or_(*filters)))).scalar_one_or_none()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email or mobile already exists",
        )

    settings = get_settings()
    user = User(
        email=email,
        mobile=mobile,
        password_hash=hash_secret(payload.password),
        pin_hash=hash_secret(payload.pin),
        pin_timeout_minutes=settings.PIN_IDLE_TIMEOUT_MINUTES,
    )
    db.add(user)
    await db.commit()

    token = create_session_token(
        user_id=user.id,
        pin_verified=True,
        pin_verified_at=int(time.time()),
    )
    _set_session_cookie(response, token)
    return {"status": "registered", "redirect": "/accounts", "email": user.email}


@router.post("/verify-pin")
async def verify_pin(
    payload: PinVerifyRequest,
    response: Response,
    auth_ctx: tuple[User, dict] = Depends(get_authenticated_user),
):
    user, _ = auth_ctx
    failures = await redis_cache.get_pin_failures(user.id)
    if failures >= 5:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many invalid PIN attempts. Wait 15 minutes.",
        )

    if not verify_secret(payload.pin, user.pin_hash):
        new_count = await redis_cache.record_pin_failure(user.id)
        remaining = max(0, 5 - new_count)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Incorrect 4-digit Trading PIN ({remaining} attempts left)",
        )

    await redis_cache.clear_pin_failures(user.id)
    token = create_session_token(
        user_id=user.id,
        pin_verified=True,
        pin_verified_at=int(time.time()),
    )
    _set_session_cookie(response, token)
    return {"status": "unlocked", "redirect": "/"}


@router.post("/lock")
async def lock_pin_session(
    response: Response,
    auth_ctx: tuple[User, dict] = Depends(get_authenticated_user),
):
    user, payload = auth_ctx
    if payload.get("sid"):
        # Stops an activity call already in flight from unlocking the session again.
        await redis_cache.set_json(
            _lock_key(payload["sid"]), True, ttl_seconds=SESSION_SECONDS
        )
    token = create_session_token(user_id=user.id, pin_verified=False)
    _set_session_cookie(response, token)
    return {"status": "locked"}


@router.post("/activity")
async def record_activity(
    response: Response,
    auth_ctx: tuple[User, dict] = Depends(get_authenticated_user),
):
    """Restart the idle timer. The browser calls this only after real user input.

    The 24-hour login limit is kept, so activity can never extend a session forever.
    """
    user, payload = auth_ctx
    sid = payload.get("sid")
    if not is_pin_unlocked(payload) or (sid and await redis_cache.get_json(_lock_key(sid))):
        raise HTTPException(status_code=status.HTTP_423_LOCKED, detail="Trading PIN required")
    now = int(time.time())
    token = create_session_token(
        user_id=user.id,
        pin_verified=True,
        pin_verified_at=now,
        expires_at=payload["exp"],
        session_id=sid,
    )
    _set_session_cookie(response, token, max_age=max(1, payload["exp"] - now))
    return {"status": "active"}


@router.post("/logout")
async def logout(response: Response):
    response.delete_cookie(key=SESSION_COOKIE_NAME)
    return {"status": "logged_out"}


@router.post("/update-pin")
async def update_pin(
    payload: PinUpdateRequest,
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    if not verify_secret(payload.current_pin, user.pin_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Current PIN is incorrect",
        )
    user.pin_hash = hash_secret(payload.new_pin)
    await db.commit()
    return {"status": "pin_updated"}


@router.get("/me")
async def get_me(user: User = Depends(require_pin_unlocked)):
    return {
        "id": user.id,
        "email": user.email,
        "mobile": user.mobile,
        "pin_timeout_minutes": get_settings().PIN_IDLE_TIMEOUT_MINUTES,
    }
