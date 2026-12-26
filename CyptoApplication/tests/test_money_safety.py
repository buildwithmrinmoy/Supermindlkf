"""Orders, leverage, fees, limits and currency handling."""

import json

import httpx
import pytest

from app.engine.executor import average_fill
from app.engine.risk_guards import (
    check_order_limits,
    estimate_liquidation_price,
    round_quantity_to_step,
)
from app.services.contracts import ContractService, parse_contract
from app.services.niyam_client import (
    NiyamAPIError,
    NiyamClient,
    OrderOutcomeUnknown,
    position_symbol,
    sign_request,
)
from tests.conftest import contract

PRICES = {"BTCINR": 4_800_000.0, "ETHINR": 154_000.0, "SOLINR": 6_000.0, "XRPINR": 80.0,
          "BTCUSDT": 49_000.0, "HYPEINR": 4_000.0}


class FakeExchange:
    """Records signed calls instead of sending them."""

    def __init__(self):
        self.leverage_calls = []
        self.orders = []
        self.positions = []
        self.fills = []
        self.order_error = None

    async def ticker(self, symbol):
        p = PRICES[symbol]
        return {"data": {"c": str(p), "h": str(p * 1.01), "l": str(p * 0.99), "o": str(p)}}

    async def klines(self, symbol, **_):
        return [
            {"startTime": str(1798198320000 + i * 60000), "open": "1", "high": "1", "low": "1",
             "close": str(PRICES[symbol]), "volume": "1"}
            for i in range(30)
        ]

    async def market_info(self):
        return {
            s: {"lastPrice": str(p), "priceChangePercent": "1.0", "quoteAssetVolume": "10",
                "upcomingFundingRate": "0.0001"}
            for s, p in PRICES.items()
        }

    async def update_leverage(self, _k, _s, symbol, leverage):
        self.leverage_calls.append((symbol, leverage))
        return {}

    async def place_order(self, **kw):
        if self.order_error:
            raise self.order_error
        self.orders.append(kw)
        return {"clientOrderId": f"ord-{len(self.orders)}", "price": PRICES[kw["symbol"]]}

    async def open_positions(self, _k, _s):
        return self.positions

    async def trade_history(self, *_a, **_k):
        return self.fills


@pytest.fixture()
def exchange(monkeypatch):
    from app.services.scheduler import bot_scheduler

    fake = FakeExchange()
    for name, fn in {
        "get_ticker_24hr": fake.ticker,
        "get_klines": fake.klines,
        "get_market_info": fake.market_info,
        "update_leverage": fake.update_leverage,
        "place_order": fake.place_order,
        "get_open_positions": fake.open_positions,
        "get_trade_history": fake.trade_history,
    }.items():
        monkeypatch.setattr(bot_scheduler.niyam, name, fn)
    return fake


@pytest.fixture()
def acct(client, exchange):
    client.post("/api/auth/login",
                json={"identifier": "trader@niyam.internal", "password": "ChangeMeStrong!2026"})
    client.post("/api/auth/verify-pin", json={"pin": "1234"})
    account_id = client.get("/api/accounts").json()["accounts"][0]["id"]
    client.put(f"/api/accounts/{account_id}", json={"cached_balance_usdt": 1_000_000})
    return account_id


def order(client, account_id, symbol="BTCINR", qty=0.01, **extra):
    return client.post("/api/bot/manual-order", json={
        "account_id": account_id, "symbol": symbol, "side": "LONG", "quantity": qty, **extra})


def go_live(client, account_id, **extra):
    res = client.put(f"/api/bot/{account_id}/config", json={
        "symbol": "BTCINR", "dry_run": False, "confirm_live": True, "leverage": 5, **extra})
    assert res.status_code == 200, res.text


# ---- request format, from Niyam's API reference ----

def test_order_and_leverage_bodies_match_niyam_docs(monkeypatch):
    import asyncio
    sent = []

    def handler(request):
        body = json.loads(request.content)
        assert request.headers["signature"] == sign_request("sec", "POST", body=body)
        sent.append((request.url.path, body))
        return httpx.Response(200, json={}, headers={"x-rate-limit-remaining-1m": "12"})

    async def run():
        monkeypatch.undo()  # use the real _request against a mock transport
        c = NiyamClient(base_url="https://exchange.test")
        c._client = httpx.AsyncClient(base_url=c.base_url, transport=httpx.MockTransport(handler))
        await c.place_order("key", "sec", "BTCINR", "buy", 0.01)
        await c.update_leverage("key", "sec", "ETHINR", 7)
        return c

    c = asyncio.run(run())
    path, body = sent[0]
    assert path == "/v1/order/place-order"
    assert isinstance(body.pop("timestamp"), str)
    assert body == {"placeType": "ORDER_FORM", "quantity": 0.01, "side": "BUY", "symbol": "BTCINR",
                    "type": "MARKET", "reduceOnly": False, "marginAsset": "INR"}
    path, body = sent[1]
    assert path == "/v1/exchange/update/leverage"
    body.pop("timestamp")
    assert body == {"leverage": 7, "contractName": "ETHINR"}
    assert not c.has_spare_rate_budget(20)


@pytest.mark.parametrize("failure,expected", [
    (httpx.ReadTimeout("slow"), OrderOutcomeUnknown),
    (httpx.ConnectError("down"), httpx.ConnectError),
    (NiyamAPIError(500, "Order execution error"), OrderOutcomeUnknown),
    (NiyamAPIError(400, "Insufficient margin"), NiyamAPIError),
])
def test_order_failures_separate_unknown_from_rejected(monkeypatch, failure, expected):
    import asyncio

    async def boom(self, *a, **k):
        raise failure

    monkeypatch.setattr(NiyamClient, "_request", boom)
    with pytest.raises(expected):
        asyncio.run(NiyamClient().place_order("k", "s", "BTCINR", "BUY", 1))


def test_exchange_field_names():
    assert position_symbol({"contractPair": "btcinr"}) == "BTCINR"
    fills = [{"clientOrderId": "a", "price": 100, "quantity": 1, "fee": 1},
             {"clientOrderId": "a", "price": 200, "quantity": 3, "fee": 2},
             {"clientOrderId": "b", "price": 999, "quantity": 9, "fee": 9}]
    assert average_fill(fills, "a") == (175.0, 3.0)
    assert average_fill(fills, "") is None


# ---- limits ----

def test_quantity_rounding_has_no_float_error():
    spec = parse_contract(contract("XRPINR", min_qty="0.1", qp=1))
    assert round_quantity_to_step("XRPINR", 0.3, spec) == 0.3
    assert round_quantity_to_step("XRPINR", 0.05, spec) == 0.0


def test_order_limits_use_contract():
    spec = parse_contract(contract("BTCINR", notional="11189.5"))
    assert spec.taker_fee_rate == 0.001

    def check(qty=0.01, lev=5, balance=1e6, s=spec, need=True):
        return check_order_limits("BTCINR", 4_800_000, qty, lev, 0.001, balance, s, need).reason

    assert check() == "GUARDS_PASSED"
    assert check(qty=0.001) == "BELOW_MIN_NOTIONAL"
    assert check(qty=26) == "ABOVE_MAX_QUANTITY"
    assert check(lev=26) == "LEVERAGE_ABOVE_LIMIT"
    assert check(balance=100) == "INSUFFICIENT_BALANCE"
    assert check(s=None) == "CONTRACT_LIMITS_UNAVAILABLE"
    assert check(s=None, need=False) == "GUARDS_PASSED"


def test_liquidation_estimate_is_on_the_losing_side():
    spec = parse_contract(contract("BTCINR"))
    assert estimate_liquidation_price("LONG", 1000, 10, spec) == pytest.approx(915)
    assert estimate_liquidation_price("SHORT", 1000, 10, spec) == pytest.approx(1085)


def test_contract_limits_survive_exchange_outage(monkeypatch):
    import asyncio

    async def run():
        svc = ContractService(NiyamClient())
        assert (await svc.get("BTCINR")).max_leverage == 25

        async def down(self):
            raise httpx.ConnectError("down")

        monkeypatch.setattr(NiyamClient, "get_exchange_info", down)
        svc._fetched_at = svc._last_attempt = 0
        assert (await svc.get("BTCINR")).max_leverage == 25

    asyncio.run(run())


# ---- manual orders ----

def test_rejection_reason_reaches_the_user(client, acct, exchange):
    go_live(client, acct)
    exchange.order_error = NiyamAPIError(400, "Insufficient margin")
    res = order(client, acct)
    assert res.status_code == 400
    assert "Insufficient margin" in res.json()["detail"]
    assert client.get("/api/positions/open").json()["positions"] == []

    exchange.order_error = OrderOutcomeUnknown("timeout")
    res = order(client, acct)
    assert res.status_code == 504
    assert "Check your positions" in res.json()["detail"]

    # The account lock is released after failures.
    exchange.order_error = None
    assert order(client, acct).status_code == 200


def test_leverage_is_set_for_every_symbol(client, acct, exchange):
    go_live(client, acct)
    assert order(client, acct, "ETHINR", 0.1).status_code == 200
    assert order(client, acct, "XRPINR", 100).status_code == 200
    assert exchange.leverage_calls == [("ETHINR", 5), ("XRPINR", 5)]


def test_live_fill_price_and_fee_are_used(client, acct, exchange):
    go_live(client, acct)
    exchange.fills = [{"clientOrderId": "ord-1", "price": 4_810_000, "quantity": 0.01, "fee": 48.1}]
    res = order(client, acct)
    assert res.json()["entry_price"] == 4_810_000
    pos = client.get("/api/positions/open").json()["positions"][0]
    assert pos["f_paid"] == 48.1
    # 5x with 5% maintenance margin: 95% of the 20% margin can be lost.
    assert pos["liquidation_price_est"] == pytest.approx(4_810_000 * (1 - 0.95 / 5))


def test_existing_exchange_position_blocks_order(client, acct, exchange):
    go_live(client, acct)
    exchange.positions = [{"contractPair": "BTCINR"}]
    assert order(client, acct).status_code == 409
    assert exchange.orders == []


def test_manual_order_validation(client, acct, exchange):
    assert "up to 25x" in order(client, acct, leverage=26).json()["detail"]
    assert "minimum" in order(client, acct, qty=0.001).json()["detail"].lower()
    assert "steps of 0.01" in order(client, acct, "SOLINR", 1.005).json()["detail"]
    client.put(f"/api/accounts/{acct}", json={"cached_balance_usdt": 10})
    assert "Not enough balance" in order(client, acct).json()["detail"]


def test_order_refused_if_mode_changed_after_review(client, acct, exchange):
    go_live(client, acct)
    assert order(client, acct, expect_dry_run=True).status_code == 409
    assert exchange.orders == []


def test_order_waits_for_account_lock(client, acct, exchange):
    from app.services.redis_cache import redis_cache
    portal = client.portal
    assert portal.call(redis_cache.acquire_account_lock, acct)
    assert order(client, acct).status_code == 409
    portal.call(redis_cache.release_account_lock, acct)
    assert order(client, acct).status_code == 200


def test_preview_matches_order_and_places_nothing(client, acct, exchange):
    go_live(client, acct)
    res = client.post("/api/bot/order-preview", json={
        "account_id": acct, "symbol": "BTCINR", "side": "SHORT", "quantity": 0.01, "leverage": 10})
    p = res.json()
    assert p["problem"] is None and p["is_dry_run"] is False
    assert p["notional"] == 48000 and p["margin"] == 4800 and p["entry_fee"] == 48
    assert p["round_trip_fee_pct_of_margin"] == 2.0
    assert p["liquidation_price_est"] > p["mark_price"]
    assert exchange.orders == []


def test_close_error_keeps_position_open(client, acct, exchange):
    go_live(client, acct)
    trade_id = order(client, acct).json()["trade_id"]
    exchange.order_error = NiyamAPIError(400, "Order declined")
    res = client.post("/api/positions/close", json={"account_id": acct, "trade_id": trade_id})
    assert res.status_code == 400 and "Order declined" in res.json()["detail"]
    assert len(client.get("/api/positions/open").json()["positions"]) == 1


# ---- settings ----

def test_config_leverage_and_live_confirmation(client, acct):
    url = f"/api/bot/{acct}/config"
    assert client.put(url, json={"symbol": "BTCINR", "leverage": 200}).status_code == 400
    assert client.put(url, json={"symbol": "HYPEINR", "leverage": 50}).status_code == 200
    assert client.put(url, json={"symbol": "BTCUSDT"}).status_code == 400
    assert client.put(url, json={"symbol": "BTCINR", "dry_run": False}).status_code == 400
    go_live(client, acct)
    # Already live: later saves do not ask again.
    assert client.put(url, json={"symbol": "BTCINR", "dry_run": False}).status_code == 200


def test_presets_do_not_choose_the_mode(client, acct):
    assert all("dry_run" not in p for p in client.get("/api/bot/presets").json()["presets"])


def test_running_bot_cannot_abandon_its_position(client, acct):
    url = f"/api/bot/{acct}/config"
    client.put(url, json={"symbol": "BTCINR", "bot_enabled": True})
    assert order(client, acct).status_code == 200
    assert client.put(url, json={"symbol": "ETHINR"}).status_code == 409


def test_negative_free_margin_is_reported_not_hidden(client, acct):
    assert order(client, acct, "BTCINR", 0.01).status_code == 200
    assert client.put(f"/api/accounts/{acct}", json={"cached_balance_usdt": 100}).status_code == 200
    dash = client.get(f"/api/dashboard/summary?account_id={acct}").json()
    assert dash["active_account"]["free_margin"] == pytest.approx(100 - 4_800_000 * 0.01 / 5, abs=0.01)
    assert dash["allocation_slices"][0]["value"] == 0  # a pie slice cannot be negative


# ---- currency ----

def test_usdt_position_is_converted_to_inr(client, acct):
    assert order(client, acct, "BTCUSDT", 0.01).status_code == 200
    dash = client.get(f"/api/dashboard/summary?account_id={acct}").json()
    rate = PRICES["BTCINR"] / PRICES["BTCUSDT"]
    assert dash["usd_inr"] == pytest.approx(rate)
    margin = 49_000 * 0.01 / 5 * rate
    assert dash["active_account"]["allocated_margin"] == pytest.approx(margin, abs=0.01)
    assert [s["label"] for s in dash["allocation_slices"]] == ["Available INR", "BTCUSDT (in ₹)"]
    assert dash["ticker"]["fundingRate"] == 0.0001


def test_bot_tick_commits_each_account(client, acct, exchange):
    from app.services.scheduler import bot_scheduler
    client.put(f"/api/bot/{acct}/config", json={"symbol": "BTCINR", "bot_enabled": True})
    client.portal.call(bot_scheduler.run_tick)
    signals = client.get("/api/bot/signals").json()["signals"]
    assert len(signals) == 1 and signals[0]["symbol"] == "BTCINR"
