"""cPanel serves the app through a2wsgi, which never sends ASGI startup events."""

import asyncio

import httpx
import pytest
from sqlalchemy import inspect, text, select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

import app.database as db_mod
import app.models  # noqa: F401
from wsgi_app import CreateMissingTables
from app.services.redis_cache import RedisCacheService, redis_cache
from app.services import seed

REAL_BOOTSTRAP = seed.bootstrap_initial_data


@pytest.fixture(autouse=True)
def cache_connection(monkeypatch):
    async def connect():
        pass

    monkeypatch.setattr(redis_cache, "connect", connect)
    async def bootstrap(db):
        pass

    monkeypatch.setattr(seed, "bootstrap_initial_data", bootstrap)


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


def test_passenger_bootstraps_portal_login_without_resetting_existing_password(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from fastapi import FastAPI
    from app.routers.auth import router
    from app.models import User
    from app.security import hash_secret

    monkeypatch.setattr(seed, "bootstrap_initial_data", REAL_BOOTSTRAP)
    monkeypatch.setattr(seed, "get_settings", lambda: SimpleNamespace(
        DEFAULT_OPERATOR_EMAIL="operator@example.test", DEFAULT_OPERATOR_MOBILE="9876543210",
        DEFAULT_OPERATOR_PASSWORD="Initial-test-password", DEFAULT_OPERATOR_PIN="1234",
        PIN_IDLE_TIMEOUT_MINUTES=5, NIYAM_API_KEY="", NIYAM_API_SECRET="",
    ))

    async def run():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'passenger.db'}")
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setattr(db_mod, "engine", engine)
        monkeypatch.setattr(db_mod, "AsyncSessionLocal", sessions)
        app = FastAPI()
        app.include_router(router)
        try:
            transport = httpx.ASGITransport(app=CreateMissingTables(app))
            async with httpx.AsyncClient(transport=transport, base_url="http://x") as client:
                login = await client.post("/api/auth/login", json={
                    "identifier": "operator@example.test", "password": "Initial-test-password"})
                assert login.status_code == 200
                assert login.json()["require_pin"] is True
            async with sessions() as db:
                user = (await db.execute(select(User))).scalar_one()
                user.password_hash = hash_secret("Updated-test-password")
                await db.commit()
            # Simulate a Passenger restart; the environment is not a password reset.
            transport = httpx.ASGITransport(app=CreateMissingTables(app))
            async with httpx.AsyncClient(transport=transport, base_url="http://x") as client:
                assert (await client.post("/api/auth/login", json={
                    "identifier": "operator@example.test", "password": "Initial-test-password"})).status_code == 401
                assert (await client.post("/api/auth/login", json={
                    "identifier": "operator@example.test", "password": "Updated-test-password"})).status_code == 200
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_passenger_reads_shared_worker_heartbeat(monkeypatch):
    worker_cache = RedisCacheService()
    web_cache = RedisCacheService()
    connections = []

    async def connect():
        connections.append(1)
        # Stand in for a shared Redis server without making a network request.
        web_cache._redis = worker_cache._memory

    async def page(scope, receive, send):
        assert await web_cache.get_json("workspace:heartbeat") == {"time": 12345}
        await _ok(scope, receive, send)

    async def init_db():
        pass

    monkeypatch.setattr(redis_cache, "connect", connect)
    monkeypatch.setattr(db_mod, "init_db", init_db)

    async def run():
        await worker_cache.set_json("workspace:heartbeat", {"time": 12345}, ttl_seconds=30)
        assert await web_cache.get_json("workspace:heartbeat") is None
        replies = await _get(CreateMissingTables(page), times=5)
        assert [r.status_code for r in replies] == [200] * 5

    asyncio.run(run())
    assert len(connections) == 1


def test_shared_cache_failure_blocks_requests_until_reconnected(monkeypatch):
    connections, requests = [], []

    async def connect():
        connections.append(1)
        if len(connections) == 1:
            raise RuntimeError("Redis unavailable and memory fallback disabled")

    async def page(scope, receive, send):
        requests.append(1)
        await _ok(scope, receive, send)

    async def init_db():
        pass

    monkeypatch.setattr(redis_cache, "connect", connect)
    monkeypatch.setattr(db_mod, "init_db", init_db)
    app = CreateMissingTables(page, retry_seconds=0)

    async def run():
        assert (await _get(app))[0].status_code == 503
        assert requests == []
        assert (await _get(app))[0].status_code == 200
        assert (await _get(app))[0].status_code == 200

    asyncio.run(run())
    assert len(connections) == 2
    assert requests == [1, 1]
