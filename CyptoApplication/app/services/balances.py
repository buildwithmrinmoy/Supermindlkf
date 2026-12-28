"""Live available margin must be supplied by a verified provider contract, never local edits."""
from dataclasses import dataclass


class LiveBalanceUnavailable(Exception):
    def __init__(self):
        super().__init__("Authoritative Niyam balance integration is not yet verified. Live entries are unavailable; existing positions and authorized exits remain accessible. Use Dry-Run to simulate.")


@dataclass(frozen=True)
class BalanceSnapshot:
    equity_inr: float
    available_inr: float  # Already excludes exchange-reserved margin.


async def fetch_live_balance(account, client) -> BalanceSnapshot:
    # Deliberately no guessed endpoint, manually configured balance, or .env fallback.
    raise LiveBalanceUnavailable()


async def entry_funds(db, account, dry_run, client, usd_inr):
    from app.engine.executor import open_margin_inr
    from app.services.demo import assert_execution_mode
    await assert_execution_mode(db, account.id, live=not dry_run)
    if not dry_run:
        snapshot = await fetch_live_balance(account, client)
        return snapshot
    used = await open_margin_inr(db, account.id, True, usd_inr)
    equity = float(account.cached_balance_usdt)
    return BalanceSnapshot(equity, equity - used)
