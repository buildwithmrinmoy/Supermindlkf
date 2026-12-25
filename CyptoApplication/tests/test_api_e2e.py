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

        # Clear cached settings before importing app
        from app.config import get_settings
        get_settings.cache_clear()

        from app.main import app

        with TestClient(app) as tc:
            yield tc


def test_full_auth_pin_multi_account_analytics_and_cycle(client: TestClient):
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

    # 5. Seed 12-account fleet & verify multi-account listing
    res_seed = client.post("/api/accounts/seed-sandbox?target_total=12")
    assert res_seed.status_code == 200
    res_accts = client.get("/api/accounts")
    assert res_accts.status_code == 200
    accts = res_accts.json()["accounts"]
    assert len(accts) == 12
    acct1_id = accts[0]["id"]

    # 6. Fetch Dashboard Summary & Analytics Bar Graph data
    res_dash = client.get(f"/api/dashboard/summary?account_id={acct1_id}")
    assert res_dash.status_code == 200
    assert "stage1" in res_dash.json()

    res_anl = client.get("/api/analytics/overview?account_id=all&period=30D")
    assert res_anl.status_code == 200
    anl = res_anl.json()
    assert len(anl["account_comparison_bars"]) == 12
    assert len(anl["daily_pnl_bars"]) >= 1
    assert len(anl["decision_distribution"]) >= 1
    assert anl["kpis"]["total_trades"] > 0

    # 7. Run 1 Pipeline Cycle & Manual Dry-Run Order + Close
    res_run = client.post(f"/api/bot/{acct1_id}/run-once")
    assert res_run.status_code == 200
    assert "stage1" in res_run.json()

    res_order = client.post(
        "/api/bot/manual-order",
        json={"account_id": acct1_id, "symbol": "BTCUSDT", "side": "LONG", "quantity": 0.01},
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
