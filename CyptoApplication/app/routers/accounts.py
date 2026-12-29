from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.dependencies import require_pin_unlocked
from app.models import AccountRuntimeState, BotConfig, TradingAccount, User, DemoIdentity
from app.schemas import AccountCreateRequest, AccountUpdateRequest
from app.security import (
    decrypt_api_credential,
    encrypt_api_credential,
    mask_api_key,
)
from app.config import get_settings
from app.services.niyam_client import NiyamAPIError, classify_niyam_error
from app.services.scheduler import bot_scheduler
from app.services.signal_explainer import reason_text
from app.services.trading_errors import EXCHANGE_FAILURES, to_http_error
from app.services.niyam_client import position_symbol
from app.services.niyam_access import require_portal_management

router = APIRouter(prefix="/api/accounts", tags=["accounts"])


@router.get("/{account_id}/exchange-positions")
async def exchange_positions(account_id: int, user: User = Depends(require_pin_unlocked), db: AsyncSession = Depends(get_db)):
    if await db.get(DemoIdentity, user.id):
        raise HTTPException(403, "Demo has no private exchange access.")
    account = await db.scalar(select(TradingAccount).where(TradingAccount.id == account_id, TradingAccount.user_id == user.id))
    if not account:
        raise HTTPException(404, "Account not found")
    try:
        rows = await bot_scheduler.niyam.get_open_positions(decrypt_api_credential(account.api_key_encrypted),
            decrypt_api_credential(account.api_secret_encrypted))
    except EXCHANGE_FAILURES as exc:
        raise to_http_error(exc, "positions request") from exc
    return {"account_id": account.id, "source": "niyam_api", "as_of": datetime.now(timezone.utc).isoformat(),
        "positions": [{"symbol": position_symbol(row), "side": row.get("side"), "quantity": row.get("quantity"),
                       "entry_price": row.get("entryPrice"), "mark_price": row.get("markPrice")} for row in rows]}


def _serialize_account(acct: TradingAccount) -> dict:
    cfg = acct.bot_config
    rt = acct.runtime_state
    return {
        "id": acct.id,
        "label": acct.label,
        "api_key_masked": acct.api_key_masked,
        "is_active": acct.is_active,
        "cached_balance_usdt": float(acct.cached_balance_usdt),
        "last_verified_at": (
            acct.last_verified_at.isoformat() if acct.last_verified_at else None
        ),
        "bot_config": {
            "preset_name": cfg.preset_name if cfg else "BALANCED_MOMENTUM",
            "symbol": cfg.symbol if cfg else "BTCINR",
            "leverage": cfg.leverage if cfg else 5,
            "order_quantity": float(cfg.order_quantity) if cfg else 0.01,
            "cooldown_seconds": cfg.cooldown_seconds if cfg else 30,
            "max_consecutive_losses": cfg.max_consecutive_losses if cfg else 3,
            "exit_mode": cfg.exit_mode if cfg else "TAKE_PROFIT_ONLY",
            "dry_run": cfg.dry_run if cfg else True,
            "bot_enabled": cfg.bot_enabled if cfg else False,
            "taker_fee_rate": float(cfg.taker_fee_rate) if cfg else 0.001,
            "cycle_interval_seconds": cfg.cycle_interval_seconds if cfg else 5,
        },
        "runtime_state": {
            "t_last_close_ms": rt.t_last_close_ms if rt else 0,
            "l_consecutive": rt.l_consecutive if rt else 0,
            "last_decision": rt.last_decision if rt else "HOLD",
            "last_reason": rt.last_reason if rt else "NOT_STARTED",
            "last_reason_text": reason_text(rt.last_reason if rt else "NOT_STARTED"),
            "last_cycle_at": (
                rt.last_cycle_at.isoformat() if (rt and rt.last_cycle_at) else None
            ),
        },
    }


@router.get("")
async def list_accounts(
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(TradingAccount)
        .options(
            selectinload(TradingAccount.bot_config),
            selectinload(TradingAccount.runtime_state),
        )
        .where(TradingAccount.user_id == user.id)
        .order_by(TradingAccount.id.asc())
    )
    rows = (await db.execute(stmt)).scalars().all()
    demo = await db.get(DemoIdentity, user.id)
    return {"accounts": [{**_serialize_account(a), "mode": "demo" if demo else getattr(user, "_auth_mode", "portal")} for a in rows], "count": len(rows)}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_account(
    payload: AccountCreateRequest,
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    require_portal_management(user)
    if await db.get(DemoIdentity, user.id):
        raise HTTPException(403, "Demo accounts cannot attach exchange credentials.")
    count_res = await db.execute(
        select(func.count(TradingAccount.id)).where(TradingAccount.user_id == user.id)
    )
    if count_res.scalar_one() >= 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Each user is limited to 1 trading account",
        )

    acct = TradingAccount(
        user_id=user.id,
        label=payload.label.strip(),
        api_key_masked=mask_api_key(payload.api_key),
        api_key_encrypted=encrypt_api_credential(payload.api_key.strip()),
        api_secret_encrypted=encrypt_api_credential(payload.api_secret.strip()),
        is_active=True,
        cached_balance_usdt=Decimal(str(payload.cached_balance_usdt)),
    )
    db.add(acct)
    await db.flush()

    db.add(BotConfig(account_id=acct.id))
    db.add(AccountRuntimeState(account_id=acct.id))
    await db.commit()

    stmt = (
        select(TradingAccount)
        .options(
            selectinload(TradingAccount.bot_config),
            selectinload(TradingAccount.runtime_state),
        )
        .where(TradingAccount.id == acct.id)
    )
    created = (await db.execute(stmt)).scalar_one()
    return {"account": _serialize_account(created)}


@router.put("/{account_id}")
async def update_account(
    account_id: int,
    payload: AccountUpdateRequest,
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(TradingAccount)
        .options(
            selectinload(TradingAccount.bot_config),
            selectinload(TradingAccount.runtime_state),
        )
        .where(TradingAccount.id == account_id, TradingAccount.user_id == user.id)
    )
    acct = (await db.execute(stmt)).scalar_one_or_none()
    if not acct:
        raise HTTPException(status_code=404, detail="Account not found")

    if await db.get(DemoIdentity, user.id):
        raise HTTPException(403, "Use Reset Demo to change virtual funds. Demo credentials cannot be edited.")
    if payload.api_key is not None or payload.api_secret is not None:
        require_portal_management(user)
    if acct.bot_config and not acct.bot_config.dry_run and payload.cached_balance_usdt is not None:
        raise HTTPException(403, "Live funds must come from Niyam. Manual balance edits are available only for simulation.")

    if payload.label is not None:
        acct.label = payload.label.strip()
    if payload.api_key is not None:
        acct.api_key_masked = mask_api_key(payload.api_key)
        acct.api_key_encrypted = encrypt_api_credential(payload.api_key.strip())
    if payload.api_secret is not None:
        acct.api_secret_encrypted = encrypt_api_credential(payload.api_secret.strip())
    if payload.is_active is not None:
        acct.is_active = payload.is_active
    if payload.cached_balance_usdt is not None:
        acct.cached_balance_usdt = Decimal(str(payload.cached_balance_usdt))

    await db.commit()
    return {"account": _serialize_account(acct)}


@router.delete("/{account_id}")
async def delete_account(
    account_id: int,
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    require_portal_management(user)
    if await db.get(DemoIdentity, user.id):
        raise HTTPException(403, "Use Exit demo or Reset Demo.")
    acct = (
        await db.execute(
            select(TradingAccount).where(
                TradingAccount.id == account_id, TradingAccount.user_id == user.id
            )
        )
    ).scalar_one_or_none()
    if not acct:
        raise HTTPException(status_code=404, detail="Account not found")

    await db.delete(acct)
    await db.commit()
    return {"status": "deleted", "account_id": account_id}


@router.post("/{account_id}/test-connection")
async def test_account_connection(
    account_id: int,
    user: User = Depends(require_pin_unlocked),
    db: AsyncSession = Depends(get_db),
):
    if await db.get(DemoIdentity, user.id):
        raise HTTPException(403, "Demo uses public prices and simulated orders; no private Niyam connection exists.")
    acct = (
        await db.execute(
            select(TradingAccount).where(
                TradingAccount.id == account_id, TradingAccount.user_id == user.id
            )
        )
    ).scalar_one_or_none()
    if not acct:
        raise HTTPException(status_code=404, detail="Account not found")

    settings = get_settings()
    symbol = settings.NIYAM_DEFAULT_SYMBOL or "BTCINR"

    # 1. Test public unsigned endpoint for basic reachability
    public_api_ok = False
    try:
        await bot_scheduler.niyam.get_ticker_24hr(symbol)
        public_api_ok = True
    except NiyamAPIError as exc:
        return {
            "connected": False,
            "public_api_ok": False,
            "signed_api_ok": False,
            "error_type": "NETWORK_ERROR",
            "status_code": exc.status_code,
            "detail": exc.message,
        }
    except Exception as exc:
        return {
            "connected": False,
            "public_api_ok": False,
            "signed_api_ok": False,
            "error_type": "NETWORK_ERROR",
            "detail": str(exc),
        }

    # 2. Test signed endpoint using the account's API key & secret
    api_key = decrypt_api_credential(acct.api_key_encrypted)
    api_secret = decrypt_api_credential(acct.api_secret_encrypted)
    try:
        positions = await bot_scheduler.niyam.get_open_positions(api_key, api_secret)
        acct.last_verified_at = datetime.now(timezone.utc)
        await db.commit()
        return {
            "connected": True,
            "public_api_ok": public_api_ok,
            "signed_api_ok": True,
            "error_type": "NONE",
            "open_positions_count": len(positions),
            "verified_at": acct.last_verified_at.isoformat(),
        }
    except NiyamAPIError as exc:
        error_type = exc.error_type or classify_niyam_error(
            exc.status_code, exc.message, exc.payload
        )
        return {
            "connected": False,
            "public_api_ok": public_api_ok,
            "signed_api_ok": False,
            "error_type": error_type,
            "status_code": exc.status_code,
            "detail": exc.message,
        }
    except Exception as exc:
        return {
            "connected": False,
            "public_api_ok": public_api_ok,
            "signed_api_ok": False,
            "error_type": "NETWORK_ERROR",
            "detail": str(exc),
        }
