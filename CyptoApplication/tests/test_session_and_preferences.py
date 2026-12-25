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
