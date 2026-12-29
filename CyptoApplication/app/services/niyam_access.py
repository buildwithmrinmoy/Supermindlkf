"""API-key access, bound to a single verified connection, never a claimed email."""
import hashlib
import hmac
import json
import time

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from cryptography.fernet import InvalidToken

from app.config import get_settings
from app.models import (User, TradingAccount, DemoIdentity, NiyamConnectionIdentity,
                        BotConfig, AccountRuntimeState, utc_now)
from app.security import decrypt_api_credential, encrypt_api_credential, mask_api_key
from app.services.niyam_client import NiyamAPIError

CONNECTION_SESSION_SECONDS = 2 * 60 * 60


def credential_fingerprint(key, secret):
    return hmac.new(get_settings().JWT_SECRET_KEY.encode(),
                    json.dumps([key, secret], separators=(",", ":")).encode(), hashlib.sha256).hexdigest()


async def verify_connection(key, secret):
    from app.services.scheduler import bot_scheduler
    try:
        await bot_scheduler.niyam.verify_credentials(key, secret)
    except NiyamAPIError as exc:
        # Do not echo upstream responses: providers may include submitted secrets.
        if exc.error_type == "IP_NOT_WHITELISTED":
            raise HTTPException(403, "Niyam blocked this server's IP. Add the portal server IP to your Niyam API whitelist and retry.") from None
        if exc.error_type == "INVALID_KEYS":
            raise HTTPException(403, "Niyam rejected the API key or secret. Check both values and enable account-read permission in Niyam.") from None
        raise HTTPException(503, "Niyam could not verify the connection. Please try again shortly.") from None
    except httpx.HTTPError:
        raise HTTPException(503, "Could not reach Niyam. Your connection has not been opened; please retry.") from None


async def _single_account(db, user_id, account_id):
    ids = list((await db.scalars(select(TradingAccount.id).where(TradingAccount.user_id == user_id))).all())
    if ids != [account_id]:
        raise HTTPException(403, "Use portal sign-in to manage this account configuration.")


def _credentials(account):
    return decrypt_api_credential(account.api_key_encrypted), decrypt_api_credential(account.api_secret_encrypted)


async def open_connection(db, key, secret):
    """Called only after Niyam verifies the supplied credential pair."""
    fingerprint = credential_fingerprint(key, secret)
    identity = await db.get(NiyamConnectionIdentity, fingerprint)
    if identity:
        account = await db.get(TradingAccount, identity.account_id)
        await validate_binding(db, identity, account)
    else:
        # Reuse a legacy connection only for an exact credential match. Never link
        # by a claimed email, account label, or the configured operator's env keys.
        candidates = (await db.scalars(select(TradingAccount).where(
            TradingAccount.api_key_masked == mask_api_key(key)))).all()
        matches = []
        for row in candidates:
            if await db.get(DemoIdentity, row.user_id):
                continue
            try:
                existing_key, existing_secret = _credentials(row)
            except (InvalidToken, ValueError):
                raise HTTPException(503, "A stored connection needs administrator repair. Use portal sign-in.") from None
            if hmac.compare_digest(existing_key, key):
                if not hmac.compare_digest(existing_secret, secret):
                    raise HTTPException(409, "This API key has different stored credentials. Update it through portal sign-in first.")
                matches.append(row)
        if len(matches) > 1:
            raise HTTPException(409, "This key is attached to multiple portal connections. Use portal sign-in to resolve them.")
        account = matches[0] if matches else None
        if account:
            await _single_account(db, account.user_id, account.id)
            previous = await db.scalar(select(NiyamConnectionIdentity).where(NiyamConnectionIdentity.account_id == account.id))
            if previous:
                await db.delete(previous)
                await db.flush()
        else:
            user = User(email=f"api-{fingerprint}@connection.invalid", password_hash="!api-disabled",
                        pin_hash="!api-disabled")
            db.add(user)
            await db.flush()
            account = TradingAccount(user_id=user.id, label="Niyam connection",
                api_key_masked=mask_api_key(key), api_key_encrypted=encrypt_api_credential(key),
                api_secret_encrypted=encrypt_api_credential(secret), cached_balance_usdt=0)
            db.add(account)
            await db.flush()
            db.add(BotConfig(account_id=account.id, dry_run=True, bot_enabled=False))
            db.add(AccountRuntimeState(account_id=account.id))
        identity = NiyamConnectionIdentity(fingerprint=fingerprint, user_id=account.user_id,
                                           account_id=account.id, verified_at=int(time.time()))
        db.add(identity)
    if not account.is_active:
        raise HTTPException(403, "This connection is inactive. Use portal sign-in to manage it.")
    identity.verified_at = int(time.time())
    account.last_verified_at = utc_now()
    await db.commit()
    return identity


async def connect_or_reuse(db, key, secret):
    try:
        return await open_connection(db, key, secret)
    except IntegrityError:
        # Simultaneous first connections may race; the unique fingerprint/account
        # constraint keeps one identity, and the entire losing transaction rolls back.
        await db.rollback()
        identity = await db.get(NiyamConnectionIdentity, credential_fingerprint(key, secret))
        if not identity:
            raise HTTPException(409, "Connection changed. Please try connecting again.") from None
        await validate_binding(db, identity, await db.get(TradingAccount, identity.account_id))
        return identity


async def validate_binding(db, identity, account):
    if not account or not account.is_active or account.user_id != identity.user_id:
        raise HTTPException(401, "Connection ended. Reconnect to Niyam.")
    await _single_account(db, identity.user_id, identity.account_id)
    try:
        key, secret = _credentials(account)
    except (InvalidToken, ValueError):
        raise HTTPException(401, "Connection credentials are unavailable. Reconnect to Niyam.") from None
    if not hmac.compare_digest(identity.fingerprint, credential_fingerprint(key, secret)):
        raise HTTPException(401, "Connection credentials changed. Reconnect to Niyam.")
    return key, secret


async def validate_connection_session(db, payload, user):
    fingerprint = payload.get("connection")
    identity = await db.get(NiyamConnectionIdentity, fingerprint) if isinstance(fingerprint, str) else None
    if not identity or identity.user_id != user.id:
        raise HTTPException(401, "Connection expired. Reconnect to Niyam.")
    account = await db.get(TradingAccount, identity.account_id)
    key, secret = await validate_binding(db, identity, account)
    if int(time.time()) - identity.verified_at >= 60:
        await verify_connection(key, secret)
        identity.verified_at = int(time.time())
        await db.commit()
    user._auth_mode = "niyam_api"


def require_portal_management(user):
    if getattr(user, "_auth_mode", "portal") == "niyam_api":
        raise HTTPException(403, "Use portal sign-in for portal PIN or connection credential changes.")
