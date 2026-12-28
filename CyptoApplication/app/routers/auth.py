import secrets
import time
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Response, Request, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.dependencies import (
    SESSION_COOKIE_NAME,
    get_authenticated_user,
    require_pin_unlocked,
)
from app.models import AccountRuntimeState, BotConfig, TradingAccount, User, DemoIdentity, RevokedSession
from app.schemas import LoginRequest, PinUpdateRequest, PinVerifyRequest, RegisterRequest
from app.security import (
    SESSION_SECONDS,
    create_session_token,
    encrypt_api_credential,
    hash_secret,
    is_pin_unlocked,
    mask_api_key,
    verify_secret,
    decode_session_token,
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


async def revoke_session(db, payload, reason="logout"):
    if payload and payload.get("sid"):
        row = await db.get(RevokedSession, payload["sid"])
        if row:
            row.reason = reason
        else:
            db.add(RevokedSession(session_id=payload["sid"], expires_at=payload["exp"], reason=reason))
        await db.commit()
    if payload and payload.get("mode") == "demo" and reason == "logout":
        from app.services.demo import stop_demo
        identity = await db.get(DemoIdentity, int(payload["sub"]))
        if identity:
            identity.expires_at_ms = int(time.time() * 1000)
            await stop_demo(db, identity)


@router.get("/capabilities")
async def capabilities():
    from app.services.niyam_capabilities import CAPABILITIES
    return {**CAPABILITIES, "demo_enabled": get_settings().DEMO_ENABLED}


@router.post("/demo")
async def demo_login(request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    from app.services.demo import create_demo, expire_demos
    from hashlib import sha256
    address = request.client.host if request.client else "unknown"
    key = "demo:create:" + sha256(address.encode()).hexdigest()
    count = await redis_cache.increment_window(key, 300)
    if count > 20:
        raise HTTPException(429, "Too many demo sessions. Please try again in a few minutes.")
    old = decode_session_token(request.cookies.get(SESSION_COOKIE_NAME, ""))
    await revoke_session(db, old)
    await expire_demos(db)
    user, account, expires = await create_demo(db)
    token = create_session_token(user.id, pin_verified=False, mode="demo", expires_at=expires // 1000)
    _set_session_cookie(response, token, max_age=max(1, expires // 1000 - int(time.time())))
    return {"status": "demo", "mode": "demo", "redirect": "/strategy", "expires_at_ms": expires,
            "account_id": account.id, "virtual_balance_inr": get_settings().DEMO_STARTING_BALANCE_INR}


@router.post("/demo/reset")
async def reset_guest(user: User = Depends(require_pin_unlocked), db: AsyncSession = Depends(get_db)):
    from app.services.demo import reset_demo
    identity = await db.get(DemoIdentity, user.id)
    if not identity:
        raise HTTPException(403, "Only a demo account can be reset.")
    if not await redis_cache.acquire_account_lock(identity.account_id):
        raise HTTPException(409, "A simulation is in progress. Try again shortly.")
    try:
        await reset_demo(db, identity)
        return {"status": "reset", "virtual_balance_inr": get_settings().DEMO_STARTING_BALANCE_INR}
    finally:
        await redis_cache.release_account_lock(identity.account_id)


@router.post("/login")
async def login(
    payload: LoginRequest,
    response: Response,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    ident = payload.identifier.strip()
    from hashlib import sha256
    remote = request.client.host if request.client else "unknown"
    throttle = "auth:password:" + sha256((remote + ":" + ident.lower()).encode()).hexdigest()
    if await redis_cache.increment_window(throttle, 900) > 10:
        raise HTTPException(429, "Too many login attempts. Please try again later.")
    stmt = select(User).where(or_(User.email == ident, User.mobile == ident))
    user = (await db.execute(stmt)).scalar_one_or_none()
    if not user or not verify_secret(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email/mobile or password",
        )

    await redis_cache.delete(throttle)
    await revoke_session(db, decode_session_token(request.cookies.get(SESSION_COOKIE_NAME, "")))
    token = create_session_token(user_id=user.id, pin_verified=False)
    _set_session_cookie(response, token)
    return {"status": "password_verified", "require_pin": True, "email": user.email}


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(
    payload: RegisterRequest,
    response: Response,
    request: Request,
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

    await revoke_session(db, decode_session_token(request.cookies.get(SESSION_COOKIE_NAME, "")))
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
    db: AsyncSession = Depends(get_db),
):
    user, old = auth_ctx
    if old.get("mode") == "demo":
        raise HTTPException(403, "Demo does not use a trading PIN.")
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
    await revoke_session(db, old, "rotated")
    token = create_session_token(
        user_id=user.id,
        pin_verified=True,
        pin_verified_at=int(time.time()),
        expires_at=old["exp"],
    )
    _set_session_cookie(response, token)
    return {"status": "unlocked", "redirect": "/"}


@router.post("/lock")
async def lock_pin_session(
    response: Response,
    auth_ctx: tuple[User, dict] = Depends(get_authenticated_user),
    db: AsyncSession = Depends(get_db),
):
    user, payload = auth_ctx
    if payload.get("mode") == "demo":
        raise HTTPException(403, "Demo has no PIN lock. Use Exit demo to end the session.")
    await revoke_session(db, payload, "locked")
    if payload.get("sid"):
        # Stops an activity call already in flight from unlocking the session again.
        await redis_cache.set_json(
            _lock_key(payload["sid"]), True, ttl_seconds=SESSION_SECONDS
        )
    token = create_session_token(user_id=user.id, pin_verified=False, expires_at=payload["exp"])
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
    if payload.get("mode") == "demo":
        return {"status": "active", "mode": "demo", "expires_at": payload["exp"]}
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
async def logout(request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    payload = decode_session_token(request.cookies.get(SESSION_COOKIE_NAME, ""))
    await revoke_session(db, payload)
    if payload and payload.get("mode") == "demo":
        from app.services.demo import stop_demo
        identity = await db.get(DemoIdentity, int(payload["sub"]))
        if identity:
            identity.expires_at_ms = int(time.time() * 1000)
            await stop_demo(db, identity)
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
async def get_me(user: User = Depends(require_pin_unlocked), db: AsyncSession = Depends(get_db)):
    demo = await db.get(DemoIdentity, user.id)
    return {
        "id": user.id,
        "email": user.email,
        "mobile": user.mobile,
        "pin_timeout_minutes": get_settings().PIN_IDLE_TIMEOUT_MINUTES,
        "mode": "demo" if demo else "portal",
        "expires_at_ms": demo.expires_at_ms if demo else None,
    }
