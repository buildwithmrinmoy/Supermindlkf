import time


def test_readiness_checks_database_and_cache(client):
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json()["database"] == "connected"
    assert response.json()["scheduler"] == "disabled"


def test_readiness_does_not_expose_database_errors(client, monkeypatch):
    import app.main as app
    def unavailable():
        raise RuntimeError("private-database-password")
    monkeypatch.setattr(app, "AsyncSessionLocal", unavailable)
    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json()["database"] == "error"
    assert "private-database-password" not in response.text


def test_readiness_fails_for_redis_errors(client, monkeypatch):
    from app.services.redis_cache import redis_cache
    async def unavailable():
        return {"status": "error", "backend": "redis", "detail": "private-redis-password"}
    monkeypatch.setattr(redis_cache, "health", unavailable)
    response = client.get("/ready")
    assert response.status_code == 503
    assert "private-redis-password" not in response.text


def test_readiness_requires_fresh_scheduler_heartbeat(client, monkeypatch):
    from app.config import get_settings
    from app.services.scheduler import bot_scheduler
    from app.services.redis_cache import redis_cache
    # Restore the fake scheduler state before the client lifespan shuts down.
    with monkeypatch.context() as patch:
        patch.setattr(get_settings(), "BOT_SCHEDULER_ENABLED", True)
        patch.setattr(bot_scheduler, "_running", True)
        async def stale(*args):
            return {"time": 0}
        patch.setattr(redis_cache, "get_json", stale)
        assert client.get("/ready").status_code == 503
        async def fresh(*args):
            return {"time": time.time() * 1000}
        patch.setattr(redis_cache, "get_json", fresh)
        assert client.get("/ready").status_code == 200