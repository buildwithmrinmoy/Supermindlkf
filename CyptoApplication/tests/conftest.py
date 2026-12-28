"""Shared fixtures. No test may reach the real exchange."""

import os
import tempfile

import httpx
import pytest
from fastapi.testclient import TestClient

from app.services.niyam_client import NiyamAPIError, NiyamClient


def contract(name, lev=25, min_qty="0.001", max_qty="25", qp=3, notional="100", pp=0, full=None):
    return {
        "name": name,
        "contractName": full or name,
        "baseAsset": name.replace("INR", ""),
        "quoteAsset": "INR",
        "maxLeverage": str(lev),
        "takerFee": 0.1,
        "makerFee": 0.05,
        "quantityPrecision": str(qp),
        "pricePrecision": str(pp),
        "filters": [
            {"filterType": "LIMIT_QTY_SIZE", "minQty": min_qty, "maxQty": "999"},
            {"filterType": "MARKET_QTY_SIZE", "minQty": min_qty, "maxQty": max_qty},
            {"filterType": "MIN_NOTIONAL", "notional": notional},
        ],
        "maintenanceMarginConfig": [
            {"rangeStart": 1, "rangeEnd": 5, "percentageValue": 5},
            {"rangeStart": 6, "rangeEnd": 25, "percentageValue": 15},
            {"rangeStart": 26, "rangeEnd": 150, "percentageValue": 30},
        ],
    }


CONTRACTS = [
    contract("BTCINR", notional="11189.5", full="Bitcoin"),
    contract("ETHINR", max_qty="650", notional="2240.2", full="Ethereum"),
    contract("SOLINR", min_qty="0.01", max_qty="1500", qp=2, notional="559.4", full="Solana"),
    contract("XRPINR", min_qty="0.1", max_qty="500000", qp=1, notional="560", pp=2, full="Ripple"),
    contract("HYPEINR", lev=50, min_qty="0.01", max_qty="5000", qp=2, full="Hyperliquid"),
]


@pytest.fixture(autouse=True)
def isolated_exchange(monkeypatch):
    """Serve fixed contract limits and fail every other call that is not mocked."""
    from app.services.redis_cache import InMemoryCacheBackend, redis_cache
    from app.services.scheduler import bot_scheduler

    async def memory_only():
        redis_cache._memory = InMemoryCacheBackend()

    # Never touch a developer's real Redis, and skip its connection timeout.
    monkeypatch.setattr(redis_cache, "connect", memory_only)

    async def exchange_info(self):
        return {"contracts": CONTRACTS}

    async def no_snapshot(self):
        raise NiyamAPIError(503, "market info not mocked")

    async def no_network(self, *args, **kwargs):
        raise httpx.ConnectError("network is disabled in tests")

    monkeypatch.setattr(NiyamClient, "get_exchange_info", exchange_info)
    monkeypatch.setattr(NiyamClient, "get_market_info", no_snapshot)
    monkeypatch.setattr(NiyamClient, "_request", no_network)
    # Simulate an authoritative exchange balance for existing trading regression fixtures.
    # Production has no verified balance endpoint and fails closed. Dedicated tests remove this fixture.
    import app.services.balances as balances
    async def fixture_balance(account, client):
        return balances.BalanceSnapshot(float(account.cached_balance_usdt), float(account.cached_balance_usdt))
    monkeypatch.setattr(balances, "fetch_live_balance", fixture_balance)
    bot_scheduler.contracts.reset()
    yield


@pytest.fixture()
def client():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test_portal.db")
        os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path}"
        os.environ["REDIS_ALLOW_MEMORY_FALLBACK"] = "true"
        os.environ["BOT_SCHEDULER_ENABLED"] = "false"
        os.environ["SESSION_COOKIE_SECURE"] = "false"
        os.environ["JWT_SECRET_KEY"] = "test-jwt-secret-key-at-least-32-bytes"
        os.environ["NIYAM_API_KEY"] = "test_niyam_key_12345678"
        os.environ["NIYAM_API_SECRET"] = "test_niyam_secret_12345678"

        # Clear cached settings and rebind SQLAlchemy engine to the temp test DB
        from app.config import get_settings
        get_settings.cache_clear()

        from sqlalchemy.ext.asyncio import (
            AsyncSession,
            async_sessionmaker,
            create_async_engine,
        )
        import app.database as db_mod
        import app.main as main_mod
        import app.services.scheduler as sched_mod

        test_engine = create_async_engine(
            os.environ["DATABASE_URL"],
            connect_args={"check_same_thread": False},
        )
        test_session_maker = async_sessionmaker(
            bind=test_engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
        orig_engine = db_mod.engine
        orig_maker = db_mod.AsyncSessionLocal
        db_mod.engine = test_engine
        db_mod.AsyncSessionLocal = test_session_maker
        main_mod.AsyncSessionLocal = test_session_maker
        sched_mod.AsyncSessionLocal = test_session_maker

        try:
            with TestClient(main_mod.app, raise_server_exceptions=False) as tc:
                yield tc
        finally:
            db_mod.engine = orig_engine
            db_mod.AsyncSessionLocal = orig_maker
            main_mod.AsyncSessionLocal = orig_maker
            sched_mod.AsyncSessionLocal = orig_maker
