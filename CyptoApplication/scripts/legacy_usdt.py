"""List settings and open positions left over from USDT symbols.

    python scripts/legacy_usdt.py            read-only report
    python scripts/legacy_usdt.py --apply    move bot settings from XXXUSDT to XXXINR

--apply never touches trades or positions. It skips running bots, bots with an open
position in the old symbol, and symbols Niyam does not list in INR. SQLite databases
are backed up first; for MySQL/PostgreSQL take a backup yourself and add --backed-up.
"""

import argparse
import asyncio
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.database import AsyncSessionLocal, engine  # noqa: E402
from app.models import BotConfig, Trade  # noqa: E402
from app.services.contracts import ContractService  # noqa: E402
from app.services.niyam_client import NiyamClient  # noqa: E402


async def main(apply: bool, backed_up: bool) -> int:
    niyam = NiyamClient()
    contracts = ContractService(niyam)
    async with AsyncSessionLocal() as db:
        configs = (
            await db.scalars(select(BotConfig).where(BotConfig.symbol.like("%USDT")))
        ).all()
        trades = (
            await db.scalars(
                select(Trade).where(Trade.symbol.like("%USDT"), Trade.status == "OPEN")
            )
        ).all()
        print(f"Open USDT positions: {len(trades)}")
        for t in trades:
            mode = "dry-run" if t.is_dry_run else "LIVE"
            print(f"  trade {t.id}, account {t.account_id}: {t.side} {t.quantity} {t.symbol} ({mode})")
        held = {(t.account_id, t.symbol) for t in trades}

        movable = []
        print(f"USDT bot settings: {len(configs)}")
        for c in configs:
            target = c.symbol[:-4] + "INR"
            spec = await contracts.get(target)
            if c.bot_enabled:
                note = "skip: bot is running"
            elif (c.account_id, c.symbol) in held:
                note = "skip: has an open position"
            elif spec is None:
                note = f"skip: {target} not confirmed on Niyam"
            else:
                note = f"can move to {target}"
                movable.append((c, target, spec))
            print(f"  account {c.account_id}: {c.symbol} -> {note}")

        if apply and movable:
            if engine.url.get_backend_name() == "sqlite":
                source = Path(engine.url.database)
                backup = source.with_name(f"{source.stem}.backup-{int(time.time())}.db")
                shutil.copy2(source, backup)
                print(f"Backup: {backup}")
            elif not backed_up:
                print("Not applied. Back up the database, then add --backed-up.")
                return 1
            for config, target, spec in movable:
                config.symbol = target
                config.leverage = min(config.leverage, spec.max_leverage)
            await db.commit()
            print(f"Moved {len(movable)} setting(s).")
    await niyam.close()
    await engine.dispose()
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--backed-up", action="store_true")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.apply, args.backed_up)))
