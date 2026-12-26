"""A shared MySQL server closes idle connections. The next request must not fail because of it."""

import asyncio

import pytest

from app.database import make_engine


class _Connection:
    """Same signature as SQLAlchemy 2.0.36's aiomysql adapter: `reconnect` is required."""

    def __init__(self):
        self.pings = []

    def ping(self, reconnect):
        self.pings.append(reconnect)


def test_mysql_connections_are_checked_before_use():
    pytest.importorskip("aiomysql")
    engine = make_engine("mysql+aiomysql://user:pw@127.0.0.1:1/none")
    assert engine.pool._pre_ping is True
    conn = _Connection()
    # Failed before with: ping() missing 1 required positional argument: 'reconnect'
    assert engine.sync_engine.dialect.do_ping(conn) is True
    assert conn.pings == [False]
    asyncio.run(engine.dispose())


def test_server_error_text_fits_the_request(client, monkeypatch):
    from app.main import app
    from app.dependencies import get_authenticated_user

    async def broken():
        raise RuntimeError("Lost connection to MySQL server during query")

    app.dependency_overrides[get_authenticated_user] = broken
    try:
        read = client.get("/api/market/klines/BNBINR")
        order = client.post("/api/positions/close", json={"account_id": 1, "trade_id": 1})
    finally:
        app.dependency_overrides.clear()
    assert read.status_code == order.status_code == 500
    # Loading a chart cannot change an order, so it must not send the user to check positions.
    assert "positions" not in read.json()["detail"]
    assert "check your positions" in order.json()["detail"]
