"""Real access routes with a strictly offline, signed-exchange boundary."""
import time

import httpx
import pytest
from sqlalchemy import select, func

from app import database
from app.models import User, TradingAccount, NiyamConnectionIdentity
from app.security import decode_session_token, encrypt_api_credential
from app.services.niyam_client import NiyamClient, NiyamAPIError
from tests.test_dual_access import operator, use, demo

KEYS = {"api_key": "offline-new-key-12345", "api_secret": "offline-new-secret-12345"}
OPERATOR_KEYS = {"api_key": "test_niyam_key_12345678", "api_secret": "test_niyam_secret_12345678"}


@pytest.fixture
def exchange(monkeypatch):
    calls = []
    async def request(self, method, path, **kwargs):
        assert method == "GET" and path == "/v1/positions/OPEN"
        assert kwargs["api_key"] and kwargs["api_secret"]
        calls.append(kwargs)
        return []
    monkeypatch.setattr(NiyamClient, "_request", request)
    return calls


def connect(client, keys=KEYS):
    response = client.post("/api/auth/niyam/connect", json=keys)
    assert response.status_code == 200, response.text
    return response.json()


def counts(client):
    async def read():
        async with database.AsyncSessionLocal() as db:
            return tuple([await db.scalar(select(func.count()).select_from(model))
                          for model in (User, TradingAccount, NiyamConnectionIdentity)])
    return client.portal.call(read)


def test_connect_verifies_then_opens_single_connection_without_portal_password_or_pin(client, exchange):
    data = connect(client)
    assert len(exchange) == 1
    token = client.cookies.get("niyam_session")
    payload = decode_session_token(token)
    assert payload["mode"] == "niyam_api" and not payload["pin_verified"]
    assert 7190 <= payload["exp"] - time.time() <= 7200
    assert KEYS["api_key"] not in token and KEYS["api_secret"] not in token
    accounts = client.get("/api/accounts").json()
    assert accounts["count"] == 1
    assert accounts["accounts"][0]["id"] == data["account_id"]
    assert accounts["accounts"][0]["bot_config"]["dry_run"] is True
    assert accounts["accounts"][0]["bot_config"]["bot_enabled"] is False
    assert client.get("/api/auth/me").json()["mode"] == "niyam_api"
    assert 'title="Lock Portal PIN"' not in client.get("/strategy").text
    assert client.post("/api/auth/verify-pin", json={"pin": "1234"}).status_code == 403
    assert client.post("/api/auth/update-pin", json={"current_pin": "1234", "new_pin": "9876"}).status_code == 403
    activity = client.post("/api/auth/activity")
    assert activity.json()["mode"] == "niyam_api"
    assert decode_session_token(client.cookies.get("niyam_session"))["exp"] == payload["exp"]


@pytest.mark.parametrize("error,code,phrase", [
    (NiyamAPIError(401, "secret upstream text"), 403, "rejected the API key"),
    (NiyamAPIError(403, "IP not whitelisted"), 403, "server's IP"),
    (NiyamAPIError(503, "secret upstream text"), 503, "could not verify"),
    (httpx.ConnectError("secret upstream text"), 503, "Could not reach Niyam"),
])
def test_failed_verification_creates_no_identity_or_session(client, monkeypatch, error, code, phrase):
    async def fail(self, *args, **kwargs): raise error
    monkeypatch.setattr(NiyamClient, "_request", fail)
    before = counts(client)
    response = client.post("/api/auth/niyam/connect", json=KEYS)
    assert response.status_code == code and phrase in response.json()["detail"]
    assert "secret upstream text" not in response.text
    assert not client.cookies.get("niyam_session")
    assert counts(client) == before


@pytest.mark.parametrize("body", [{}, {"success": False}, {"data": None}, {"data": "not positions"}, [123]])
def test_success_status_with_unrecognized_payload_does_not_authenticate(client, monkeypatch, body):
    async def response(self, *args, **kwargs): return body
    monkeypatch.setattr(NiyamClient, "_request", response)
    before = counts(client)
    assert client.post("/api/auth/niyam/connect", json=KEYS).status_code == 503
    assert counts(client) == before


def test_reuses_exact_existing_connection_and_preserves_portal_credentials(client, exchange):
    _, account_id = operator(client)
    before = counts(client)
    result = connect(client, OPERATOR_KEYS)
    assert result["account_id"] == account_id
    assert counts(client) == (before[0], before[1], before[2] + 1)
    assert "trader@niyam.internal" not in client.get("/api/auth/me").text
    client.post("/api/auth/logout")
    assert operator(client)[1] == account_id


def test_reconnect_is_idempotent_and_logout_revokes_api_session(client, exchange):
    first = connect(client)
    old_token = client.cookies.get("niyam_session")
    before = counts(client)
    assert connect(client)["account_id"] == first["account_id"]
    new_token = client.cookies.get("niyam_session")
    assert counts(client) == before
    use(client, old_token)
    assert client.get("/api/accounts").status_code == 401
    use(client, new_token)
    assert client.post("/api/auth/logout").status_code == 200
    use(client, new_token)
    assert client.get("/api/accounts").status_code == 401


def test_api_access_cannot_inherit_env_account_or_replace_keys(client, exchange):
    _, operator_account = operator(client)
    own = connect(client)["account_id"]
    assert own != operator_account
    assert client.get(f"/api/accounts/{operator_account}/exchange-positions").status_code == 404
    assert client.put(f"/api/accounts/{operator_account}", json={"label": "other"}).status_code == 404
    assert client.put(f"/api/accounts/{own}", json={"api_key": "replacement-key"}).status_code == 403
    assert client.delete(f"/api/accounts/{own}").status_code == 403
    assert client.post("/api/accounts", json={"label": "extra", **KEYS}).status_code == 403
    assert client.put(f"/api/accounts/{own}", json={"label": "My connection"}).status_code == 200


def test_demo_switches_only_after_successful_verification(client, monkeypatch, exchange):
    guest, token = demo(client)
    async def refused(self, *args, **kwargs): raise NiyamAPIError(401, "invalid key")
    with monkeypatch.context() as patch:
        patch.setattr(NiyamClient, "_request", refused)
        assert client.post("/api/auth/niyam/connect", json=KEYS).status_code == 403
    assert client.cookies.get("niyam_session") == token
    assert client.get("/api/auth/me").json()["mode"] == "demo"
    assert connect(client)["account_id"] != guest["account_id"]
    use(client, token)
    assert client.get("/api/accounts").status_code == 401


def test_credential_rotation_invalidates_existing_api_session(client, exchange):
    result = connect(client, OPERATOR_KEYS)
    async def rotate():
        async with database.AsyncSessionLocal() as db:
            account = await db.get(TradingAccount, result["account_id"])
            account.api_secret_encrypted = encrypt_api_credential("rotated-secret-1234")
            await db.commit()
    client.portal.call(rotate)
    assert client.get("/api/accounts").status_code == 401


def test_existing_api_session_rechecks_niyam_after_one_minute(client, exchange, monkeypatch):
    connect(client)
    async def age():
        async with database.AsyncSessionLocal() as db:
            identity = await db.scalar(select(NiyamConnectionIdentity))
            identity.verified_at = int(time.time()) - 61
            await db.commit()
    client.portal.call(age)
    async def refused(self, *args, **kwargs): raise NiyamAPIError(401, "revoked key")
    monkeypatch.setattr(NiyamClient, "_request", refused)
    assert client.get("/api/accounts").status_code == 403


def test_multiple_account_owner_cannot_be_opened_by_one_api_key(client, exchange):
    _, account_id = operator(client)
    async def extra():
        async with database.AsyncSessionLocal() as db:
            account = await db.get(TradingAccount, account_id)
            db.add(TradingAccount(user_id=account.user_id, label="Legacy extra", api_key_masked="other",
                api_key_encrypted=encrypt_api_credential("other-key"), api_secret_encrypted=encrypt_api_credential("other-secret")))
            await db.commit()
    client.portal.call(extra)
    assert client.post("/api/auth/niyam/connect", json=OPERATOR_KEYS).status_code == 403


def test_old_pin_bookmark_renders_api_connection_and_portal_signin_remains_separate(client):
    page = client.get("/login?step=pin&access=niyam&next=%2Faccounts%3Fconnect%3Dniyam")
    assert page.status_code == 200
    assert 'id="niyamConnectForm"' in page.text
    assert 'id="stepPin" style="display: none;' in page.text
    assert operator(client)


def test_server_ip_is_available_before_connect_without_credentials(client, monkeypatch):
    import app.routers.system as system
    async def ip(): return "203.0.113.10"
    monkeypatch.setattr(system, "fetch_outbound_ipv4", ip)
    response = client.get("/api/auth/niyam/server-ip")
    assert response.status_code == 200 and response.json()["ip"] == "203.0.113.10"
    assert not client.cookies.get("niyam_session")


def test_simultaneous_first_connections_create_one_identity(client, exchange):
    import asyncio
    from app.services.niyam_access import connect_or_reuse
    async def run():
        async def connection():
            async with database.AsyncSessionLocal() as db:
                identity = await connect_or_reuse(db, **{"key": KEYS["api_key"], "secret": KEYS["api_secret"]})
                return identity.account_id
        return await asyncio.gather(connection(), connection())
    before = counts(client)
    ids = client.portal.call(run)
    assert ids[0] == ids[1]
    assert counts(client) == tuple(value + 1 for value in before)
