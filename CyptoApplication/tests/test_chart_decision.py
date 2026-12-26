"""Data beside the full-screen chart."""

import time

import pytest

from tests.test_session_and_preferences import user  # noqa: F401  (fixture)


def _rows(step, count=60):
    now = int(time.time())
    return [{"startTime": str((now - (count - i) * 60) * 1000), "open": str(100 + i * step),
             "high": str(101 + i * step), "low": str(99 + i * step),
             "close": str(100 + i * step), "volume": "2"} for i in range(count)]


@pytest.fixture()
def market(monkeypatch):
    from app.services.scheduler import bot_scheduler
    steps = {"1m": 0.5, "5m": 0.5, "15m": -0.5, "1h": 0.0, "4h": 0.5}
    calls = []

    async def klines(symbol, interval="1m", limit=0, **_):
        calls.append(interval)
        return _rows(steps[interval])

    async def ticker(symbol):
        return {"c": "129.5", "h": "150", "l": "90", "o": "100", "fundingRate": "0.0001"}

    monkeypatch.setattr(bot_scheduler.niyam, "get_klines", klines)
    monkeypatch.setattr(bot_scheduler.niyam, "get_ticker_24hr", ticker)
    monkeypatch.setattr(bot_scheduler.market, "_inflight_klines", {})
    return calls


def test_decision_data_for_any_scrip(user, market):  # noqa: F811
    url = "/api/market/decision/bnbinr"
    first = user.get(url).json()
    assert first["trends"] == {"5m": None, "15m": None, "1h": None, "4h": None}  # not guessed
    for _ in range(40):
        body = user.get(url).json()
        if None not in body["trends"].values():
            break
        time.sleep(0.02)
    assert body["trends"] == {"5m": "LONG", "15m": "SHORT", "1h": "FLAT", "4h": "LONG"}
    assert (body["symbol"], body["high_24h"], body["low_24h"]) == ("BNBINR", 150, 90)
    assert body["atp_1h"] > 0
    signal = body["signal"]
    assert signal["symbol"] == "BNBINR"
    assert sum(f["long"] for f in signal["explained"]["factors"]) == signal["scores"]["long"]
    # Everything is cached: many polls, one exchange call per candle size.
    assert sorted(market) == sorted(["1m", "5m", "15m", "1h", "4h"])


def test_trends_wait_when_the_rate_limit_is_low(user, market, monkeypatch):  # noqa: F811
    from app.services.scheduler import bot_scheduler
    monkeypatch.setattr(bot_scheduler.niyam, "has_spare_rate_budget", lambda reserve=20: False)
    assert set(user.get("/api/market/decision/BNBINR").json()["trends"].values()) == {None}
    assert market == ["1m"]


def test_decision_needs_the_pin(client):
    assert client.get("/api/market/decision/BNBINR").status_code == 401
