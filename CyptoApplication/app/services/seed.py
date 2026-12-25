"""Database bootstrap (operator user only; no hardcoded demo trades or dummy users)."""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import (
    AccountRuntimeState,
    BotConfig,
    TradingAccount,
    User,
)
from app.security import encrypt_api_credential, hash_secret, mask_api_key


async def bootstrap_initial_data(db: AsyncSession) -> None:
    """Ensure the operator user exists; attach a trading account only if keys are set in .env."""
    settings = get_settings()
    user_count = (await db.execute(select(func.count(User.id)))).scalar_one()

    if user_count == 0:
        operator = User(
            email=settings.DEFAULT_OPERATOR_EMAIL,
            mobile=settings.DEFAULT_OPERATOR_MOBILE,
            password_hash=hash_secret(settings.DEFAULT_OPERATOR_PASSWORD),
            pin_hash=hash_secret(settings.DEFAULT_OPERATOR_PIN),
            pin_timeout_minutes=settings.PIN_IDLE_TIMEOUT_MINUTES,
        )
        db.add(operator)
        await db.flush()

        if settings.NIYAM_API_KEY and settings.NIYAM_API_SECRET:
            acct = TradingAccount(
                user_id=operator.id,
                label="Operator · Primary Account",
                api_key_masked=mask_api_key(settings.NIYAM_API_KEY),
                api_key_encrypted=encrypt_api_credential(settings.NIYAM_API_KEY),
                api_secret_encrypted=encrypt_api_credential(settings.NIYAM_API_SECRET),
                is_active=True,
                cached_balance_usdt=Decimal("0.00"),
            )
            db.add(acct)
            await db.flush()
            db.add(
                BotConfig(
                    account_id=acct.id,
                    preset_name="BALANCED_MOMENTUM",
                    symbol=settings.NIYAM_DEFAULT_SYMBOL or "BTCINR",
                    leverage=5,
                    order_quantity=Decimal("0.01"),
                    cooldown_seconds=30,
                    max_consecutive_losses=3,
                    exit_mode="TAKE_PROFIT_ONLY",
                    dry_run=True,
                    bot_enabled=False,
                )
            )
            db.add(AccountRuntimeState(account_id=acct.id))

    await db.commit()
