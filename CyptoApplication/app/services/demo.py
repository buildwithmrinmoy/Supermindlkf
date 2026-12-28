"""Isolated virtual accounts. No API key is created, inherited, or decrypted."""
import secrets
import time
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import delete, select, update, or_

from app.config import get_settings
from app.models import (AccountRuntimeState, BotConfig, DailyPnlRollup, DemoIdentity, Order,
    StrategySignal, Trade, TradingAccount, User, UserPreference, WorkspaceExecution,
    WorkspacePosition, WorkspaceStrategy)


async def demo_for_account(db, account_id):
    return await db.scalar(select(DemoIdentity).where(DemoIdentity.account_id == account_id))


async def assert_execution_mode(db, account_id, live=False):
    demo = await demo_for_account(db, account_id)
    if demo:
        if demo.expires_at_ms <= int(time.time() * 1000):
            raise HTTPException(401, "Demo session expired. Start a new demo.")
        if live:
            raise HTTPException(403, "Demo accounts can only simulate trades. Connect a separate Niyam account to trade live.")
    return demo


async def create_demo(db):
    settings = get_settings()
    if not settings.DEMO_ENABLED:
        raise HTTPException(503, "Demo is temporarily unavailable.")
    now = int(time.time() * 1000)
    uid = secrets.token_hex(16)
    # Disabled hashes cannot authenticate through portal password/PIN routes.
    user = User(email=f"demo-{uid}@guest.invalid", password_hash="!demo-disabled", pin_hash="!demo-disabled", pin_timeout_minutes=0)
    db.add(user)
    await db.flush()
    account = TradingAccount(user_id=user.id, label="My Demo · Virtual INR", api_key_masked="DEMO · no API keys",
        api_key_encrypted="demo:disabled", api_secret_encrypted="demo:disabled", is_active=True,
        cached_balance_usdt=Decimal(settings.DEMO_STARTING_BALANCE_INR))
    db.add(account)
    await db.flush()
    db.add_all([BotConfig(account_id=account.id, dry_run=True, bot_enabled=False),
        AccountRuntimeState(account_id=account.id), DemoIdentity(user_id=user.id, account_id=account.id,
        created_at_ms=now, expires_at_ms=now + settings.DEMO_SESSION_SECONDS * 1000)])
    await db.commit()
    return user, account, now + settings.DEMO_SESSION_SECONDS * 1000


async def stop_demo(db, identity):
    await db.execute(update(BotConfig).where(BotConfig.account_id == identity.account_id).values(bot_enabled=False, dry_run=True))
    await db.execute(update(WorkspaceStrategy).where(WorkspaceStrategy.account_id == identity.account_id).values(enabled=False))
    await db.commit()


async def reset_demo(db, identity, recreate=True):
    """Caller holds the account execution lock. Only guest-owned rows can be removed."""
    account_id = identity.account_id
    strategy_ids = select(WorkspaceStrategy.id).where(WorkspaceStrategy.account_id == account_id)
    await db.execute(delete(WorkspacePosition).where(WorkspacePosition.strategy_id.in_(strategy_ids)))
    await db.execute(delete(WorkspaceExecution).where(WorkspaceExecution.strategy_id.in_(strategy_ids)))
    await db.execute(delete(WorkspaceStrategy).where(WorkspaceStrategy.account_id == account_id))
    for model in (Order, StrategySignal, DailyPnlRollup, Trade):
        await db.execute(delete(model).where(model.account_id == account_id))
    await db.execute(delete(UserPreference).where(UserPreference.user_id == identity.user_id))
    await db.execute(delete(BotConfig).where(BotConfig.account_id == account_id))
    await db.execute(delete(AccountRuntimeState).where(AccountRuntimeState.account_id == account_id))
    if recreate:
        await db.execute(update(TradingAccount).where(TradingAccount.id == account_id).values(
            cached_balance_usdt=Decimal(get_settings().DEMO_STARTING_BALANCE_INR), is_active=True))
        db.add_all([BotConfig(account_id=account_id, dry_run=True, bot_enabled=False), AccountRuntimeState(account_id=account_id)])
    await db.commit()


async def expire_demos(db):
    """Stop expired jobs; remove expired guest ledgers after a 24-hour retention window."""
    now = int(time.time() * 1000)
    from app.models import RevokedSession
    await db.execute(delete(RevokedSession).where(RevokedSession.expires_at < now // 1000))
    expired = (await db.execute(select(DemoIdentity).join(TradingAccount, TradingAccount.id == DemoIdentity.account_id)
        .where(DemoIdentity.expires_at_ms <= now, or_(TradingAccount.is_active.is_(True), DemoIdentity.expires_at_ms < now - 86400000)))).scalars().all()
    for identity in expired:
        await stop_demo(db, identity)
        await db.execute(update(TradingAccount).where(TradingAccount.id == identity.account_id).values(is_active=False))
        if identity.expires_at_ms < now - 86400000:
            await reset_demo(db, identity, recreate=False)
            await db.execute(delete(BotConfig).where(BotConfig.account_id == identity.account_id))
            await db.execute(delete(AccountRuntimeState).where(AccountRuntimeState.account_id == identity.account_id))
            await db.execute(delete(DemoIdentity).where(DemoIdentity.user_id == identity.user_id))
            await db.execute(delete(TradingAccount).where(TradingAccount.id == identity.account_id))
            await db.execute(delete(User).where(User.id == identity.user_id))
    await db.commit()
