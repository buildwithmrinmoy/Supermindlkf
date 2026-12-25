"""cPanel serves the app through a2wsgi, which never sends ASGI startup events."""

import asyncio

import httpx
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine

import app.database as db_mod
import app.models  # noqa: F401
from wsgi_app import CreateMissingTables


async def _ok(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


async def _get(app, times=1):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://x") as c:
        return await asyncio.gather(*(c.get("/") for _ in range(times)))


def test_first_request_adds_a_new_table_and_keeps_old_data(tmp_path, monkeypatch):
    async def run():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'old.db'}")
        monkeypatch.setattr(db_mod, "engine", engine)
        old = [t for t in db_mod.Base.metadata.sorted_tables if t.name != "user_preferences"]
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: db_mod.Base.metadata.create_all(c, tables=old))
            await conn.execute(text("CREATE TABLE marker (id INTEGER)"))
            await conn.execute(text("INSERT INTO marker VALUES (7)"))
        replies = await _get(CreateMissingTables(_ok), times=5)
        assert [r.status_code for r in replies] == [200] * 5
        async with engine.connect() as conn:
            assert "user_preferences" in await conn.run_sync(lambda c: inspect(c).get_table_names())
            assert (await conn.execute(text("SELECT id FROM marker"))).scalar() == 7
        await engine.dispose()

    asyncio.run(run())


def test_table_check_runs_once_and_a_failure_does_not_block_pages(monkeypatch):
    calls = []

    async def init_db():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("database is down")

    monkeypatch.setattr(db_mod, "init_db", init_db)
    app = CreateMissingTables(_ok, retry_seconds=0)

    async def run():
        for _ in range(4):
            assert (await _get(app))[0].status_code == 200

    asyncio.run(run())
    assert len(calls) == 2  # failed once, worked once, then never again


def test_real_bridge_serves_requests():
    pytest.importorskip("a2wsgi")
    import wsgi_app

    assert isinstance(wsgi_app._get_wsgi_app().app, CreateMissingTables)
