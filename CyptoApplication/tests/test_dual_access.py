"""Demo isolation, session revocation and honest provider capability handling. No real exchange."""
import time
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from app.services import balances
REAL_BALANCE_FETCH = balances.fetch_live_balance


def demo(client):
    response = client.post('/api/auth/demo')
    assert response.status_code == 200, response.text
    return response.json(), client.cookies.get('niyam_session')


def use(client, token):
    client.cookies.clear()
    client.cookies.set('niyam_session', token, domain='testserver.local', path='/')


def operator(client):
    client.cookies.clear()
    result = client.post('/api/auth/login', json={'identifier':'trader@niyam.internal','password':'ChangeMeStrong!2026'})
    assert result.status_code == 200
    assert result.json()['require_pin'] is True
    assert client.get('/api/accounts').status_code == 423
    assert client.post('/api/auth/verify-pin', json={'pin':'1234'}).status_code == 200
    return client.cookies.get('niyam_session'), client.get('/api/accounts').json()['accounts'][0]['id']


@pytest.fixture
def market(monkeypatch):
    from app.services.scheduler import bot_scheduler
    async def quote(symbol): return {'markPrice':4800000, 'highPrice':4900000, 'lowPrice':4700000, 'fetched_at':time.time()}
    async def rate(): return None
    monkeypatch.setattr(bot_scheduler.market, 'get_ticker_cached', quote)
    monkeypatch.setattr(bot_scheduler.market, 'get_usd_inr_rate', rate)


def config(client, account_id, **values):
    return client.put(f'/api/bot/{account_id}/config', json={'symbol':'BTCINR','quantity':.01,'dry_run':True, **values})


def test_login_choices_and_provider_capabilities_are_honest(client):
    page = client.get('/login')
    assert page.status_code == 200
    assert 'Try Demo' in page.text and 'Connect Niyam' in page.text
    assert 'Portal password' in page.text and 'not a Niyam PIN' in page.text
    capabilities = client.get('/api/auth/capabilities').json()
    assert capabilities['connection_method'] == 'api_key'
    assert capabilities['password_login'] is False
    assert capabilities['provider_pin'] is False
    assert capabilities['live_balance'] is False


def test_demo_requires_neither_password_nor_pin_and_has_no_credentials(client):
    from app import database
    from app.models import TradingAccount
    data, _ = demo(client)
    assert data['virtual_balance_inr'] == 100000
    assert client.get('/api/auth/me').json()['mode'] == 'demo'
    account = client.get('/api/accounts').json()['accounts'][0]
    assert account['mode'] == 'demo' and account['bot_config']['dry_run'] is True
    assert account['id'] == data['account_id']
    assert 'VIRTUAL FUNDS' in client.get('/strategy').text
    assert 'Your demo account' in client.get('/accounts').text
    assert client.post('/api/auth/verify-pin', json={'pin':'1234'}).status_code == 403
    async def credentials():
        async with database.AsyncSessionLocal() as db:
            row = await db.get(TradingAccount, data['account_id'])
            return row.api_key_encrypted, row.api_secret_encrypted
    assert client.portal.call(credentials) == ('demo:disabled','demo:disabled')


def test_two_demo_visitors_have_separate_accounts_and_preferences(client):
    a, token_a = demo(client)
    client.cookies.clear()  # independent visitor, not replacing A's browser session
    b, token_b = demo(client)
    assert a['account_id'] != b['account_id']
    use(client, token_a)
    assert client.patch('/api/preferences',json={'watchlist':['ETHINR']}).status_code == 200
    use(client, token_b)
    assert client.get('/api/preferences').json()['watchlist'] != ['ETHINR']
    assert client.get('/api/accounts').json()['accounts'][0]['id'] == b['account_id']
    assert client.put(f'/api/accounts/{a["account_id"]}',json={'label':'takeover'}).status_code == 404
    assert client.post('/api/strategies',json={'account_id':a['account_id'],'name':'wrong owner','symbol':'BTCINR','kind':'CMP'}).status_code == 404


def test_guest_cannot_read_operator_or_attach_keys(client, monkeypatch):
    import app.routers.accounts as accounts
    _, real_account = operator(client)
    guest, _ = demo(client)
    async def never(*args, **kwargs): raise AssertionError('Private exchange method must not be called')
    from app.services.scheduler import bot_scheduler
    monkeypatch.setattr(bot_scheduler.niyam, 'get_open_positions', never)
    for path, method, payload in [
        ('/api/accounts','post',{'label':'Not allowed','api_key':'test-key-123456','api_secret':'test-secret-123456'}),
        (f'/api/accounts/{guest["account_id"]}','put',{'api_key':'test-key-123456'}),
        (f'/api/accounts/{guest["account_id"]}/test-connection','post',None),
        (f'/api/accounts/{guest["account_id"]}/exchange-positions','get',None),
        (f'/api/accounts/{guest["account_id"]}','delete',None),
    ]:
        result = getattr(client,method)(path, **({'json':payload} if payload is not None else {}))
        assert result.status_code == 403, result.text
    assert client.put(f'/api/accounts/{real_account}',json={'api_key':'test-key-123456'}).status_code == 404
    assert client.get('/api/accounts').json()['count'] == 1
    assert client.get('/api/accounts').json()['accounts'][0]['id'] != real_account


def test_forged_live_configuration_is_rejected(client, market):
    data, _ = demo(client)
    assert config(client,data['account_id'],dry_run=False,confirm_live=True).status_code == 403
    assert client.get('/api/accounts').json()['accounts'][0]['bot_config']['dry_run'] is True


def test_worker_and_order_boundary_reject_corrupt_demo_mode(client, market, monkeypatch):
    from app import database
    from app.models import BotConfig, WorkspaceStrategy, Trade
    from app.services.strategy_settings import StrategySettings
    from app.services.scheduler import bot_scheduler
    from app.services.workspace_engine import run_workspace_tick
    data, _ = demo(client)
    async def corrupt():
        async with database.AsyncSessionLocal() as db:
            await db.execute(update(BotConfig).where(BotConfig.account_id==data['account_id']).values(dry_run=False))
            db.add(WorkspaceStrategy(account_id=data['account_id'],name='Corrupt live flag',symbol='BTCINR',kind='CMP',
                settings=StrategySettings(rules_acknowledged=True).model_dump(mode='json'),enabled=True,dry_run=False,
                anchor_ms=1,next_due_ms=1,anchor_price=4800000))
            await db.commit()
    client.portal.call(corrupt)
    private_calls=[]
    async def never(*args, **kwargs):
        private_calls.append('private exchange attempt')
        raise AssertionError('A demo must not make private exchange calls')
    monkeypatch.setattr(bot_scheduler.niyam,'get_open_positions',never)
    monkeypatch.setattr(bot_scheduler.niyam,'place_order',never)
    response=client.post('/api/bot/manual-order',json={'account_id':data['account_id'],'symbol':'BTCINR','quantity':.01,'side':'LONG'})
    assert response.status_code == 403, response.text
    assert client.post(f'/api/bot/{data["account_id"]}/run-once').status_code == 403
    client.portal.call(run_workspace_tick,bot_scheduler,int(time.time()*1000))
    assert private_calls == []


def test_demo_simulation_and_reset_only_touch_the_guest_ledger(client, market):
    from app.services.scheduler import bot_scheduler
    from app.services.workspace_engine import run_workspace_tick
    real_token, real_id = operator(client)
    real_snapshot = client.get('/api/accounts').json()
    guest, token = demo(client)
    response = client.post('/api/bot/manual-order', json={'account_id':guest['account_id'],'symbol':'BTCINR','quantity':.01,'side':'LONG'})
    assert response.status_code == 200, response.text
    assert response.json()['is_dry_run'] is True
    strategy=client.post('/api/strategies',json={'account_id':guest['account_id'],'name':'Demo interval','symbol':'BTCINR','kind':'CMP','settings':{'rules_acknowledged':True}})
    assert strategy.status_code == 200
    assert client.get('/api/strategies').json()['strategies']
    assert client.post('/api/auth/demo/reset').status_code == 200
    assert client.get('/api/strategies').json()['strategies'] == []
    assert client.get('/api/accounts').json()['accounts'][0]['cached_balance_usdt'] == 100000
    # A fresh operator session (the earlier session was revoked when switching to Demo).
    _, same_real_id = operator(client)
    assert same_real_id == real_id
    assert client.get('/api/accounts').json() == real_snapshot


def test_demo_expiry_invalidates_cookie_and_stops_worker_jobs(client):
    from app import database
    from app.models import DemoIdentity, BotConfig, WorkspaceStrategy
    from app.services.demo import expire_demos
    data, token=demo(client)
    async def expire():
        async with database.AsyncSessionLocal() as db:
            await db.execute(update(DemoIdentity).where(DemoIdentity.account_id==data['account_id']).values(expires_at_ms=1))
            await db.execute(update(BotConfig).where(BotConfig.account_id==data['account_id']).values(bot_enabled=True))
            await db.commit()
            await expire_demos(db)
            cfg=await db.scalar(select(BotConfig).where(BotConfig.account_id==data['account_id']))
            return cfg
    # Set expiry within retention so we can inspect the disabled config after cleanup.
    async def expire_retained():
        async with database.AsyncSessionLocal() as db:
            await db.execute(update(DemoIdentity).where(DemoIdentity.account_id==data['account_id']).values(expires_at_ms=int(time.time()*1000)-1))
            await db.execute(update(BotConfig).where(BotConfig.account_id==data['account_id']).values(bot_enabled=True))
            await db.commit()
            await expire_demos(db)
            return (await db.scalar(select(BotConfig).where(BotConfig.account_id==data['account_id']))).bot_enabled
    assert client.portal.call(expire_retained) is False
    assert client.get('/api/accounts').status_code == 401
    assert client.get('/strategy',follow_redirects=False).status_code == 302


def test_logged_out_operator_cookie_is_revoked_across_cache_reset(client):
    from app.services.redis_cache import redis_cache, InMemoryCacheBackend
    token,_=operator(client)
    assert client.post('/api/auth/logout').status_code == 200
    redis_cache._memory=InMemoryCacheBackend()  # another WSGI process / cache restart
    use(client,token)
    assert client.get('/api/accounts').status_code == 401
    assert client.get('/strategy',follow_redirects=False).status_code == 302


def test_guest_logout_stops_its_session_and_cannot_reset_operator(client):
    data,token=demo(client)
    assert client.post('/api/auth/logout').status_code == 200
    use(client,token)
    assert client.get('/api/auth/me').status_code == 401
    operator(client)
    assert client.post('/api/auth/demo/reset').status_code == 403


def test_cross_origin_mutations_are_blocked(client):
    assert client.post('/api/auth/demo',headers={'Origin':'https://another-site.example'}).status_code == 403
    assert client.post('/api/auth/demo',headers={'Origin':'null'}).status_code == 403
    assert client.post('/api/auth/demo',headers={'Origin':'http://testserver'}).status_code == 200


def test_pin_policy_cannot_be_skipped_by_a_client_flag(client):
    result=client.post('/api/auth/login',json={'identifier':'trader@niyam.internal','password':'ChangeMeStrong!2026','has_pin':False,'mode':'demo'})
    assert result.status_code == 200 and result.json()['require_pin'] is True
    assert client.get('/api/accounts').status_code == 423


def test_demo_disabled_hash_cannot_authenticate_as_a_portal_user(client):
    data,_=demo(client)
    email=client.get('/api/auth/me').json()['email']
    response=client.post('/api/auth/login',json={'identifier':email,'password':'!demo-disabled'})
    assert response.status_code == 401


def test_unverified_live_balance_blocks_entry_without_private_order(client, market, monkeypatch):
    from app.services.scheduler import bot_scheduler
    token,aid=operator(client)
    assert config(client,aid,dry_run=False,confirm_live=True).status_code == 200
    monkeypatch.setattr(balances,'fetch_live_balance',REAL_BALANCE_FETCH)
    async def never(*args, **kwargs): raise AssertionError('Live order must not be submitted without authoritative funds')
    monkeypatch.setattr(bot_scheduler.niyam,'place_order',never)
    response=client.post('/api/bot/manual-order',json={'account_id':aid,'symbol':'BTCINR','quantity':.01,'side':'LONG'})
    assert response.status_code == 503, response.text
    assert 'Authoritative Niyam balance' in response.text
    assert client.post(f'/api/bot/{aid}/start').status_code == 503
    assert client.put(f'/api/accounts/{aid}',json={'cached_balance_usdt':10000000}).status_code == 403


def test_websocket_filters_other_accounts(client):
    from app.services.scheduler import bot_scheduler
    data,_=demo(client)
    with client.websocket_connect('/ws') as ws:
        client.portal.call(bot_scheduler.broadcast, {'type':'bot_tick','updates':[
            {'account_id':999999,'private':'operator information'}, {'account_id':data['account_id'],'action':'HOLD'}]})
        result=ws.receive_json()
        assert result['updates'] == [{'account_id':data['account_id'],'action':'HOLD'}]


def test_password_attempt_throttle(client):
    for _ in range(10):
        assert client.post('/api/auth/login',json={'identifier':'unknown@example.invalid','password':'wrong-password'}).status_code == 401
    assert client.post('/api/auth/login',json={'identifier':'unknown@example.invalid','password':'wrong-password'}).status_code == 429


def test_readonly_exchange_snapshot_is_owned_and_sanitized(client, monkeypatch):
    from app.services.scheduler import bot_scheduler
    _,aid=operator(client)
    async def positions(*args): return [{'contractPair':'BTCINR','side':'LONG','quantity':'.01','entryPrice':'4800000','unneededPrivateField':'never-forward'}]
    monkeypatch.setattr(bot_scheduler.niyam,'get_open_positions',positions)
    response=client.get(f'/api/accounts/{aid}/exchange-positions')
    assert response.status_code == 200
    assert response.json()['source'] == 'niyam_api'
    assert response.json()['positions'][0]['mark_price'] is None
    assert 'never-forward' not in response.text
    assert client.get(f'/api/accounts/{aid+9999}/exchange-positions').status_code == 404


def test_expired_demo_retention_purges_only_the_guest(client):
    from app import database
    from app.models import DemoIdentity, User, TradingAccount
    from app.services.demo import expire_demos
    _,real_id=operator(client)
    guest,_=demo(client)
    async def purge():
        async with database.AsyncSessionLocal() as db:
            identity=await db.scalar(select(DemoIdentity).where(DemoIdentity.account_id==guest['account_id']))
            guest_user=identity.user_id
            identity.expires_at_ms=1
            await db.commit()
            await expire_demos(db)
            return await db.get(User,guest_user), await db.get(TradingAccount,guest['account_id']), await db.get(TradingAccount,real_id)
    user,removed,real=client.portal.call(purge)
    assert user is None and removed is None and real is not None


def test_unverified_live_balance_is_displayed_as_unavailable(client,market,monkeypatch):
    from app.services.scheduler import bot_scheduler
    _,aid=operator(client)
    assert config(client,aid,dry_run=False,confirm_live=True).status_code == 200
    monkeypatch.setattr(balances,'fetch_live_balance',REAL_BALANCE_FETCH)
    async def candles(*args,**kwargs): return []
    monkeypatch.setattr(bot_scheduler.market,'get_klines_cached',candles)
    response=client.get(f'/api/dashboard/summary?account_id={aid}')
    assert response.status_code == 200, response.text
    assert response.json()['active_account']['free_margin'] is None
    assert response.json()['active_account']['balance_usdt'] is None
    assert 'not yet verified' in response.json()['active_account']['balance_problem']
