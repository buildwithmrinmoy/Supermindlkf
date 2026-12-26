"""Idle PIN lock, saved watchlist and scrip list."""

import time
from datetime import datetime

import jwt
import pytest

import app.security as security


@pytest.fixture()
def clock(monkeypatch):
    """Move the server clock without sleeping."""
    real, shift = time.time, {"s": 0}
    monkeypatch.setattr(time, "time", lambda: real() + shift["s"])

    class ShiftedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(time.time(), tz)

    # PyJWT checks token times against its own clock.
    monkeypatch.setattr(jwt.api_jwt, "datetime", ShiftedDatetime)

    def advance(seconds):
        shift["s"] += seconds

    return advance


@pytest.fixture()
def user(client):
    client.post("/api/auth/login",
                json={"identifier": "trader@niyam.internal", "password": "ChangeMeStrong!2026"})
    assert client.post("/api/auth/verify-pin", json={"pin": "1234"}).status_code == 200
    return client


def test_active_user_is_never_asked_again(user, clock):
    for _ in range(20):
        clock(120)
        assert user.post("/api/auth/activity").status_code == 200
        assert user.get("/api/accounts").status_code == 200


def test_polling_alone_does_not_keep_the_session_open(user, clock):
    for _ in range(5):
        clock(58)
        assert user.get("/api/accounts").status_code == 200
    clock(20)
    assert user.get("/api/accounts").status_code == 423
    assert user.post("/api/auth/activity").status_code == 423


def test_activity_cannot_extend_the_24_hour_login(user, clock):
    for _ in range(24 * 60 // 4 + 1):
        clock(240)
        last = user.post("/api/auth/activity").status_code
        if last != 200:
            break
    assert last == 401
    assert user.get("/api/accounts").status_code == 401


def test_late_activity_call_cannot_undo_a_lock(user):
    old = user.cookies.get("niyam_session")
    assert user.post("/api/auth/lock").status_code == 200
    user.cookies.clear()
    user.cookies.set("niyam_session", old)
    assert user.post("/api/auth/activity").status_code == 423


def test_locked_page_remembers_where_to_return(user, clock):
    clock(400)
    res = user.get("/history?mode=live", follow_redirects=False)
    assert res.headers["location"] == "/login?step=pin&next=%2Fhistory%3Fmode%3Dlive"


def test_pin_state_ignores_unverified_tokens():
    assert not security.is_pin_unlocked({"pin_verified": False, "pin_verified_at": time.time()})


def test_watchlist_is_saved_per_user(user):
    assert user.get("/api/preferences").json()["watchlist"][0] == "BTCINR"
    res = user.patch("/api/preferences", json={"watchlist": ["XRPINR", "BTCINR", "XRPINR"]})
    assert res.json()["watchlist"] == ["XRPINR", "BTCINR"]
    assert user.get("/api/preferences").json()["watchlist"] == ["XRPINR", "BTCINR"]
    assert user.patch("/api/preferences", json={"watchlist": ["FAKEINR"]}).status_code == 400
    assert user.patch("/api/preferences", json={"watchlist": ["<script>"]}).status_code == 422

    user.post("/api/auth/register", json={
        "email": "second@example.com", "password": "StrongPassword!1", "pin": "4321"})
    assert "XRPINR" not in user.get("/api/preferences").json()["watchlist"]


def test_contract_list_has_names_and_limits(user):
    rows = {c["symbol"]: c for c in user.get("/api/market/contracts").json()["contracts"]}
    assert rows["XRPINR"]["name"] == "Ripple"
    assert rows["BTCINR"]["max_leverage"] == 25 and rows["HYPEINR"]["max_leverage"] == 50


def test_display_settings_merge_and_validate(user):
    res = user.patch("/api/preferences", json={"market_watch": {"sort": "change", "show_usd": False}})
    assert res.json()["market_watch"]["sort"] == "change"
    alert = {"id": "abc123", "symbol": "BTCINR", "direction": "above", "price": 5000000}
    saved = user.patch("/api/preferences", json={"alerts": [alert]}).json()
    assert saved["alerts"][0]["price"] == 5000000
    assert saved["market_watch"]["show_usd"] is False  # other sections are untouched
    for bad in ({"market_watch": {"sort": "x"}}, {"chart": {"interval": "7m"}},
                {"chart": {"indicators": {"rsi": {"on": True, "params": [0]}}}},
                {"alerts": [{**alert, "id": "<b>"}]}):
        assert user.patch("/api/preferences", json=bad).status_code == 422


def test_atp_is_volume_weighted_over_the_last_hour():
    from app.services.scheduler import MarketFeedService
    now = 1_000_000

    def bar(age, price, vol):
        return {"time": now - age, "high": price, "low": price, "close": price, "volume": vol}

    atp = MarketFeedService.compute_atp
    assert atp([bar(4000, 999, 50), bar(120, 100, 1), bar(60, 200, 3)], now) == 175
    assert atp([bar(60, 100, 0)], now) is None


def test_watchlist_extras_fill_in_and_respect_rate_limit(user, monkeypatch):
    from app.services.scheduler import bot_scheduler
    calls = []

    async def info():
        return {s: {"lastPrice": "110", "priceChangePercent": "10", "quoteAssetVolume": "5",
                    "upcomingFundingRate": "0.0001"} for s in ("BTCINR", "XRPINR")}

    async def klines(symbol, interval="1m", limit=0, **_):
        calls.append((symbol, interval))
        start = int(time.time()) // 86400 * 86400 if interval == "1d" else int(time.time()) - 60
        return [{"startTime": str(start * 1000), "open": "90", "high": "100", "low": "100",
                 "close": "100", "volume": "2"}]

    monkeypatch.setattr(bot_scheduler.niyam, "get_market_info", info)
    monkeypatch.setattr(bot_scheduler.niyam, "get_klines", klines)
    url = "/api/market/watchlist?symbols=BTCINR,XRPINR&extras=XRPINR"
    monkeypatch.setattr(bot_scheduler.niyam, "has_spare_rate_budget", lambda reserve=20: False)
    assert user.get(url).json()["tickers"]["XRPINR"]["atp1h"] is None
    assert calls == []
    monkeypatch.setattr(bot_scheduler.niyam, "has_spare_rate_budget", lambda reserve=20: True)
    user.get(url)
    for _ in range(20):
        row = user.get(url).json()["tickers"]["XRPINR"]
        if row["dayOpen"]:
            break
        time.sleep(0.02)
    assert row["atp1h"] == 100 and row["dayOpen"] == 90
    assert row["priceChange"] == pytest.approx(10)
    assert "atp1h" not in user.get(url).json()["tickers"]["BTCINR"]


def test_two_tabs_saving_for_the_first_time_both_succeed(user, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models import UserPreference

    assert user.patch("/api/preferences", json={"watchlist": ["BTCINR"]}).status_code == 200
    real_get, stale = AsyncSession.get, [True]

    async def get(self, model, *args, **kwargs):
        if model is UserPreference and stale:
            stale.clear()
            return None  # the other tab's row was not there yet when this tab looked
        return await real_get(self, model, *args, **kwargs)

    monkeypatch.setattr(AsyncSession, "get", get)
    saved = user.patch("/api/preferences", json={"market_watch": {"sort": "price"}})
    assert saved.status_code == 200
    assert saved.json()["market_watch"]["sort"] == "price"
    assert saved.json()["watchlist"] == ["BTCINR"]  # the other tab's change is kept
