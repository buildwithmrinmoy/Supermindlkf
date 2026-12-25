"""End-to-end API, Auth/PIN, Multi-Account, Engine Cycle & Analytics Bar Graph tests."""

import os
import tempfile

import pytest
from fastapi.testclient import TestClient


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
            with TestClient(main_mod.app) as tc:
                yield tc
        finally:
            db_mod.engine = orig_engine
            db_mod.AsyncSessionLocal = orig_maker
            main_mod.AsyncSessionLocal = orig_maker
            sched_mod.AsyncSessionLocal = orig_maker


def test_full_auth_pin_multi_account_analytics_and_cycle(client: TestClient, monkeypatch):
    # Mock Niyam API with live-format INR responses (no fake internal anchors)
    from app.services.scheduler import bot_scheduler

    async def fake_ticker(symbol: str):
        base = {"BTCINR": 4888343.0, "ETHINR": 156554.0, "SOLINR": 6068.0, "BNBINR": 46079.0}.get(symbol, 4888343.0)
        return {
            "data": {
                "s": symbol,
                "ps": symbol.replace("INR", "USDT"),
                "c": str(base),
                "h": str(base * 1.015),
                "l": str(base * 0.985),
                "o": str(base * 0.995),
                "p": str(base * 0.005),
                "P": "0.50",
            }
        }

    async def fake_klines(symbol: str, interval: str = "1m", limit: int = 80, **_kw):
        base = 4885000.0
        now_ms = 1798198320000
        return [
            {
                "startTime": str(now_ms + i * 60000),
                "open": str(base + i * 100),
                "high": str(base + i * 100 + 300),
                "low": str(base + i * 100 - 200),
                "close": str(base + i * 100 + 50),
            }
            for i in range(30)
        ]

    monkeypatch.setattr(bot_scheduler.niyam, "get_ticker_24hr", fake_ticker)
    monkeypatch.setattr(bot_scheduler.niyam, "get_klines", fake_klines)

    # 1. Protected API returns 401 before login
    assert client.get("/api/accounts").status_code == 401

    # 2. Login with default operator credentials
    res = client.post(
        "/api/auth/login",
        json={"identifier": "trader@niyam.internal", "password": "ChangeMeStrong!2026"},
    )
    assert res.status_code == 200
    assert res.json()["require_pin"] is True

    # 3. Pre-PIN request returns 423 Locked
    assert client.get("/api/accounts").status_code == 423

    # 4. Verify 4-digit PIN
    res_pin = client.post("/api/auth/verify-pin", json={"pin": "1234"})
    assert res_pin.status_code == 200
    assert res_pin.json()["status"] == "unlocked"

    # 5. Each user has strictly 1 trading account; creating a 2nd is blocked
    res_accts = client.get("/api/accounts")
    assert res_accts.status_code == 200
    accts = res_accts.json()["accounts"]
    assert len(accts) == 1
    acct1_id = accts[0]["id"]

    res_second = client.post(
        "/api/accounts",
        json={
            "label": "Extra Account",
            "api_key": "nk_extra_12345678",
            "api_secret": "ns_extra_12345678",
        },
    )
    assert res_second.status_code == 400

    # 6. Fetch Watchlist, Dashboard Summary (with inline klines) & Analytics
    res_wl = client.get("/api/market/watchlist")
    assert res_wl.status_code == 200
    wl = res_wl.json()
    assert wl["currency"] == "INR"
    assert "BTCINR" in wl["tickers"]
    assert wl["tickers"]["BTCINR"]["markPrice"] == 4888343.0

    res_dash = client.get(f"/api/dashboard/summary?account_id={acct1_id}")
    assert res_dash.status_code == 200
    dash = res_dash.json()
    assert "stage1" in dash
    assert "klines" in dash and len(dash["klines"]["candles"]) == 30

    res_anl = client.get("/api/analytics/overview?account_id=all&period=30D")
    assert res_anl.status_code == 200
    anl = res_anl.json()
    assert len(anl["account_comparison_bars"]) == 1
    assert "kpis" in anl

    # 7. Run 1 Pipeline Cycle & Manual Dry-Run Order + Close
    res_run = client.post(f"/api/bot/{acct1_id}/run-once")
    assert res_run.status_code == 200
    assert "stage1" in res_run.json()

    res_order = client.post(
        "/api/bot/manual-order",
        json={"account_id": acct1_id, "symbol": "BTCINR", "side": "LONG", "quantity": 0.01},
    )
    assert res_order.status_code == 200
    trade_id = res_order.json()["trade_id"]

    res_close = client.post(
        "/api/positions/close",
        json={"account_id": acct1_id, "trade_id": trade_id},
    )
    assert res_close.status_code == 200
    assert res_close.json()["status"] == "closed"

    # 8. Assistant query & CSV Export
    res_ast = client.post(
        "/api/assistant/query",
        json={"account_id": acct1_id, "query": "Why did the last cycle return HOLD?"},
    )
    assert res_ast.status_code == 200
    assert len(res_ast.json()["reply"]) > 10

    res_csv = client.get("/api/analytics/export-csv")
    assert res_csv.status_code == 200
    assert "trade_id,account_label,symbol" in res_csv.text

    # 9. Verify all Groww UI pages, health endpoint & static assets return HTTP 200
    assert client.get("/health").status_code == 200
    for route in ("/", "/analytics", "/accounts", "/strategy", "/positions", "/history"):
        page_res = client.get(route)
        assert page_res.status_code == 200, f"Route {route} failed"

    for static_path in (
        "/static/css/zerodha.css",
        "/static/js/app.js",
        "/static/js/charts_dashboard.js",
        "/static/js/charts_analytics.js",
    ):
        assert client.get(static_path).status_code == 200

    # 10. Self-registration creates an isolated user with 0 accounts until they add their own keys
    client.post("/api/auth/logout")
    res_reg = client.post(
        "/api/auth/register",
        json={
            "email": "newtrader@example.com",
            "mobile": "9111111111",
            "password": "StrongPassword!1",
            "pin": "4321",
        },
    )
    assert res_reg.status_code == 201
    reg_accts = client.get("/api/accounts").json()["accounts"]
    assert len(reg_accts) == 0
    assert client.get(f"/api/dashboard/summary?account_id={acct1_id}").status_code == 404

    # New user adds their own 1 trading account
    res_create = client.post(
        "/api/accounts",
        json={
            "label": "New Trader BTC",
            "api_key": "nk_real_user_12345678",
            "api_secret": "ns_real_user_12345678",
        },
    )
    assert res_create.status_code == 201
    reg_accts_after = client.get("/api/accounts").json()["accounts"]
    assert len(reg_accts_after) == 1
    assert reg_accts_after[0]["label"] == "New Trader BTC"


def test_outbound_ip_cache_and_connection_verification(client: TestClient, monkeypatch):
    # Login & unlock PIN
    assert client.post(
        "/api/auth/login",
        json={"identifier": "trader@niyam.internal", "password": "ChangeMeStrong!2026"},
    ).status_code == 200
    assert client.post("/api/auth/verify-pin", json={"pin": "1234"}).status_code == 200
    acct_id = client.get("/api/accounts").json()["accounts"][0]["id"]

    # 1. Outbound IP endpoint caches for 1 hour & supports ?refresh=true
    calls = {"count": 0}

    async def fake_fetch_ip():
        calls["count"] += 1
        return f"203.0.113.{calls['count']}"

    from app.routers import system as system_router

    monkeypatch.setattr(system_router, "fetch_outbound_ipv4", fake_fetch_ip)

    r1 = client.get("/api/system/outbound-ip")
    assert r1.status_code == 200
    assert r1.json()["ip"] == "203.0.113.1"
    assert r1.json()["cached"] is False

    r2 = client.get("/api/system/outbound-ip")
    assert r2.status_code == 200
    assert r2.json()["ip"] == "203.0.113.1"
    assert r2.json()["cached"] is True

    r3 = client.get("/api/system/outbound-ip?refresh=true")
    assert r3.status_code == 200
    assert r3.json()["ip"] == "203.0.113.2"
    assert r3.json()["cached"] is False

    # 2. Connection test classifies IP_NOT_WHITELISTED, INVALID_KEYS, and NONE
    from app.services.niyam_client import NiyamAPIError
    from app.services.scheduler import bot_scheduler

    async def ok_ticker(_symbol: str):
        return {"symbol": "BTCUSDT", "lastPrice": "50000"}

    async def ip_rejected(_k: str, _s: str):
        raise NiyamAPIError(
            403,
            "IP address not whitelisted: 203.0.113.2",
            payload={"error": "4009", "message": "Access denied"},
        )

    monkeypatch.setattr(bot_scheduler.niyam, "get_ticker_24hr", ok_ticker)
    monkeypatch.setattr(bot_scheduler.niyam, "get_open_positions", ip_rejected)

    t1 = client.post(f"/api/accounts/{acct_id}/test-connection")
    assert t1.status_code == 200
    b1 = t1.json()
    assert b1["public_api_ok"] is True
    assert b1["signed_api_ok"] is False
    assert b1["error_type"] == "IP_NOT_WHITELISTED"

    async def bad_keys(_k: str, _s: str):
        raise NiyamAPIError(401, "Invalid API key or signature")

    monkeypatch.setattr(bot_scheduler.niyam, "get_open_positions", bad_keys)
    t2 = client.post(f"/api/accounts/{acct_id}/test-connection")
    assert t2.status_code == 200
    b2 = t2.json()
    assert b2["public_api_ok"] is True
    assert b2["signed_api_ok"] is False
    assert b2["error_type"] == "INVALID_KEYS"

    async def ok_positions(_k: str, _s: str):
        return []

    monkeypatch.setattr(bot_scheduler.niyam, "get_open_positions", ok_positions)
    t3 = client.post(f"/api/accounts/{acct_id}/test-connection")
    assert t3.status_code == 200
    b3 = t3.json()
    assert b3["connected"] is True
    assert b3["public_api_ok"] is True
    assert b3["signed_api_ok"] is True
    assert b3["error_type"] == "NONE"

    # 3. Zero fake fallback: cold-cache ticker fails with 502 when Niyam API is unreachable
    async def broken_ticker(_symbol: str):
        raise NiyamAPIError(503, "Niyam exchange unreachable")

    monkeypatch.setattr(bot_scheduler.niyam, "get_ticker_24hr", broken_ticker)
    bad_tick = client.get("/api/market/ticker/XRPUSDT")
    assert bad_tick.status_code == 502
