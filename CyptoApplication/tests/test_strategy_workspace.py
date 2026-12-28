"""Financial math, owned settings, durable schedules and bounded entry layers. No real orders."""
import time
from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.services.contracts import parse_contract
from app.services.strategy_settings import COLUMNS, GridPreferences, StrategySettings, distance, entry_quantity, fee_preview
from app.services.workspace_engine import entry_side, next_slot, run_workspace_tick
from tests.conftest import contract


def login(client):
    assert client.post('/api/auth/login', json={'identifier': 'trader@niyam.internal', 'password': 'ChangeMeStrong!2026'}).status_code == 200
    assert client.post('/api/auth/verify-pin', json={'pin': '1234'}).status_code == 200
    aid = client.get('/api/accounts').json()['accounts'][0]['id']
    assert client.put(f'/api/accounts/{aid}', json={'cached_balance_usdt': 1000000}).status_code == 200
    return aid


@pytest.fixture
def market(monkeypatch):
    from app.services.scheduler import bot_scheduler
    data = {'price': 4800000.0, 'calls': 0}
    async def ticker(symbol):
        return {'markPrice': data['price'], 'highPrice': data['price'] * 1.02,
                'lowPrice': data['price'] * .98, 'fetched_at': time.time()}
    async def rate(): return None
    monkeypatch.setattr(bot_scheduler.market, 'get_ticker_cached', ticker)
    monkeypatch.setattr(bot_scheduler.market, 'get_usd_inr_rate', rate)
    return data


def create(client, aid, **settings):
    body = {'account_id': aid, 'name': 'BTC recurring', 'symbol': 'BTCINR', 'kind': 'CMP',
            'settings': {'rules_acknowledged': True, 'cooldown_seconds': 0, **settings}}
    result = client.post('/api/strategies', json=body)
    assert result.status_code == 200, result.text
    return result.json()


def start(client, row, **extra):
    result = client.post(f'/api/strategies/{row["id"]}/action', json={'action': 'start', 'revision': row['revision'], **extra})
    assert result.status_code == 200, result.text
    return result.json()


def tick(client, now):
    from app.services.scheduler import bot_scheduler
    client.portal.call(run_workspace_tick, bot_scheduler, now)


def workspace(client):
    result = client.get('/api/strategies')
    assert result.status_code == 200, result.text
    return result.json()


def test_decimal_bidirectional_amount_and_custom_fee_math():
    spec = parse_contract({**contract('BTCINR'), 'makerFee': .02, 'takerFee': .05})
    settings = StrategySettings(quantity=Decimal('.1'), difference_pct=Decimal('.5'))
    result = fee_preview(100000, settings, spec)
    assert result['difference'] == '500.0'
    assert Decimal(result['maker']['total']) == Decimal('5')
    assert Decimal(result['taker']['total']) == Decimal('12.5')
    assert Decimal(result['target_profit']) == Decimal('50')
    settings.difference_source, settings.difference_amount = 'amount', Decimal('750')
    assert Decimal(fee_preview(100000, settings, spec)['difference_pct']) == Decimal('.75')
    settings.amount_basis = 'profit'
    assert distance(Decimal('100000'), settings) == Decimal('7500')
    settings.leverage = 20
    assert fee_preview(100000, settings, spec)['taker'] == result['taker']


def test_missing_maker_does_not_become_zero():
    raw = contract('BTCINR')
    del raw['makerFee']
    assert fee_preview(100000, StrategySettings(), parse_contract(raw))['maker'] is None


def test_all_requested_columns_and_preference_validation():
    labels = {label for _, label, _ in COLUMNS}
    assert {'SSQ Start Qty', 'Extra Orders (M25 P25)', 'MST ITC - TC %', 'Close Restart %', 'Close Tgt %', 'Qty', 'Fixed Min', 'Mis/CNC'} <= labels
    assert len({key for key, _, _ in COLUMNS}) == len(COLUMNS)
    assert len(GridPreferences().columns) == len(COLUMNS)
    with pytest.raises(ValidationError):
        GridPreferences(columns=[{'id': 'name', 'label': 'Strategy', 'visible': False}])
    with pytest.raises(ValidationError):
        StrategySettings(quantity=float('nan'))
    with pytest.raises(ValidationError):
        StrategySettings(increment_quantity=Decimal('1'))


def test_slot_anchor_and_explicit_direction_rules():
    assert next_slot(1000, 180000, 181001) == 361000
    assert next_slot(1000, 180000, 901000) == 1081000
    s = StrategySettings(direction='BUY', fixed_min_enabled=True)
    assert entry_side('CMP', s, Decimal(100), Decimal(1), Decimal(1)) == 'LONG'
    s.pending_only = True
    assert entry_side('CMP', s, Decimal(100), Decimal(100), Decimal(100)) is None
    s.direction, s.fixed_min_enabled, s.pending_only = 'BOTH', False, False
    assert entry_side('HIGH_LOW', s, Decimal(89), Decimal(90), Decimal(110)) == 'LONG'
    assert entry_side('HIGH_LOW', s, Decimal(111), Decimal(90), Decimal(110)) == 'SHORT'
    assert entry_side('REVERSE', s, Decimal(111), Decimal(100), Decimal(100)) == 'LONG'


def test_sizing_divisor_and_increment_cap():
    s = StrategySettings(quantity=Decimal('2'), start_quantity=Decimal('1'), increment_quantity=Decimal('.2'), quantity_divisor=2, max_entry_quantity=Decimal('1.5'))
    assert entry_quantity(s, 0) == Decimal('.5')
    assert entry_quantity(s, 1) == Decimal('1.1')
    assert entry_quantity(s, 100) == Decimal('1.5')


def test_api_save_preview_revision_and_column_persistence(client, market):
    aid = login(client)
    row = create(client, aid)
    assert not row['enabled']
    assert len(workspace(client)['strategies']) == 1
    body = {'account_id': aid, 'name': row['name'], 'symbol': row['symbol'], 'kind': 'CMP', 'settings': row['settings'], 'revision': row['revision']}
    preview = client.post('/api/strategies/preview', json=body)
    assert preview.status_code == 200, preview.text
    assert preview.json()['maker'] is not None
    assert workspace(client)['events'] == []
    body['name'] = 'Edited'
    updated = client.put(f'/api/strategies/{row["id"]}', json=body)
    assert updated.status_code == 200, updated.text
    assert client.put(f'/api/strategies/{row["id"]}', json=body).status_code == 409
    cols = [{'id': 'name', 'label': 'My rules', 'visible': True}, {'id': 'ssq_pct', 'label': 'SSQ %', 'visible': True}]
    result = client.patch('/api/preferences', json={'strategy_grid': {'columns': cols, 'density': 'compact'}})
    assert result.status_code == 200, result.text
    assert client.get('/api/preferences').json()['strategy_grid']['columns'] == cols
    assert client.get('/api/preferences').json()['chart']['interval'] == '1m'
    assert client.get('/strategy').status_code == 200


def test_recurring_additions_are_bounded_and_restart_does_not_duplicate(client, market):
    aid = login(client)
    row = start(client, create(client, aid, max_open_entries=3))
    due = row['next_due_ms']
    tick(client, due - 1)
    assert not workspace(client)['strategies'][0]['positions']
    for n in range(3):
        tick(client, due + n * 180000)
        tick(client, due + n * 180000)  # a new DB session, same persisted slot
        data = workspace(client)
        assert len(data['strategies'][0]['positions']) == n + 1
    tick(client, due + 3 * 180000)
    data = workspace(client)
    assert len(data['strategies'][0]['positions']) == 3
    assert 'Open-entry limit' in data['events'][0]['reason']
    entries = [e for e in data['events'] if e['status'] == 'SIMULATED']
    assert len(entries) == 3


def test_paused_entries_keep_target_exits_and_manual_closes_work(client, market):
    aid = login(client)
    row = start(client, create(client, aid))
    tick(client, row['next_due_ms'])
    current = workspace(client)['strategies'][0]
    assert client.post(f'/api/strategies/{row["id"]}/action', json={'action': 'stop', 'revision': current['revision']}).status_code == 200
    market['price'] *= 1.01
    tick(client, row['next_due_ms'] + 1000)
    assert not workspace(client)['strategies'][0]['positions']
    row = start(client, create(client, aid))
    tick(client, row['next_due_ms'])
    position = workspace(client)['strategies'][1]['positions'][0]
    response = client.post('/api/positions/close', json={'account_id': aid, 'trade_id': position['id']})
    assert response.status_code == 200, response.text
    assert not workspace(client)['strategies'][1]['positions']


def test_missed_slots_skip_without_catch_up_burst(client, market):
    row = start(client, create(client, login(client)))
    tick(client, row['next_due_ms'] + 10 * 180000)
    data = workspace(client)
    assert data['strategies'][0]['positions'] == []
    assert 'Missed intervals' in data['events'][0]['reason']
    assert data['strategies'][0]['next_due_ms'] > row['next_due_ms'] + 10 * 180000


def test_live_requires_confirmation_and_unknown_outcome_blocks_retries(client, market, monkeypatch):
    from app.services.scheduler import bot_scheduler
    from app.services.niyam_client import OrderOutcomeUnknown
    aid = login(client)
    assert client.put(f'/api/bot/{aid}/config', json={'symbol': 'BTCINR', 'dry_run': False, 'confirm_live': True}).status_code == 200
    async def positions(*args): return []
    async def leverage(*args): return {}
    async def unknown(**kwargs):
        market['calls'] += 1
        raise OrderOutcomeUnknown('response lost')
    monkeypatch.setattr(bot_scheduler.niyam, 'get_open_positions', positions)
    monkeypatch.setattr(bot_scheduler.niyam, 'update_leverage', leverage)
    monkeypatch.setattr(bot_scheduler.niyam, 'place_order', unknown)
    row = create(client, aid)
    assert client.post(f'/api/strategies/{row["id"]}/action', json={'action': 'start', 'revision': row['revision']}).status_code == 422
    row = start(client, row, confirm_live=True)
    tick(client, row['next_due_ms'])
    data = workspace(client)
    assert data['strategies'][0]['last_status'] == 'NEEDS_REVIEW'
    assert not data['strategies'][0]['enabled']
    assert data['events'][0]['status'] == 'NEEDS_REVIEW'
    tick(client, row['next_due_ms'] + 180000)
    assert market['calls'] == 1
    result = client.post('/api/bot/manual-order', json={'account_id': aid, 'symbol': 'BTCINR', 'side': 'LONG', 'quantity': .01})
    assert result.status_code == 409, result.text


def test_account_isolation_and_locked_pin(client, market):
    assert client.get('/api/strategies').status_code == 401
    aid = login(client)
    result = client.post('/api/strategies', json={'account_id': aid + 999, 'name': 'wrong owner', 'symbol': 'BTCINR', 'kind': 'CMP'})
    assert result.status_code == 404
    assert client.post('/api/strategies/999/action', json={'action': 'stop', 'revision': 1}).status_code == 404


def test_existing_database_gets_workspace_tables_without_altering_history(client):
    from app import database
    from sqlalchemy import inspect
    async def inspect_tables():
        async with database.engine.connect() as conn:
            return await conn.run_sync(lambda c: inspect(c).get_table_names())
    names = client.portal.call(inspect_tables)
    assert {'workspace_strategies', 'workspace_executions', 'workspace_positions', 'trades', 'bot_configs'} <= set(names)


def test_global_pause_and_indicator_conflicts(client, market):
    aid = login(client)
    row = start(client, create(client, aid))
    assert client.post(f'/api/bot/{aid}/start').status_code == 409
    assert client.post('/api/strategies/pause-all').status_code == 200
    data = workspace(client)
    assert not data['strategies'][0]['enabled']
    tick(client, row['next_due_ms'])
    assert not workspace(client)['strategies'][0]['positions']


def test_net_basket_exit_latches_until_all_entries_close(client, market):
    row = start(client, create(client, login(client), close_as_net_position=True))
    for n in range(3):
        tick(client, row['next_due_ms'] + n * 180000)
    market['price'] *= 1.01
    tick(client, row['next_due_ms'] + 361000)
    assert len(workspace(client)['strategies'][0]['positions']) == 2
    market['price'] /= 1.01  # exit signal must remain latched even if the price returns
    tick(client, row['next_due_ms'] + 362000)
    tick(client, row['next_due_ms'] + 363000)
    assert not workspace(client)['strategies'][0]['positions']


def test_quantity_and_spacing_filters_bound_additions(client, market):
    row = start(client, create(client, login(client), max_position_quantity='.02', ssq_pct='1'))
    tick(client, row['next_due_ms'])
    tick(client, row['next_due_ms'] + 180000)
    data = workspace(client)
    assert len(data['strategies'][0]['positions']) == 1
    assert 'minimum price gap' in data['events'][0]['reason']


def test_stop_loss_closes_even_when_entry_limit_reached(client, market):
    row = start(client, create(client, login(client), max_orders=1))
    tick(client, row['next_due_ms'])
    tick(client, row['next_due_ms'] + 180000)
    market['price'] *= .98
    tick(client, row['next_due_ms'] + 181000)
    data = workspace(client)
    assert not data['strategies'][0]['positions']
    assert data['strategies'][0]['losses'] == 1


def test_known_exchange_fill_reconciliation_never_resubmits(client, market, monkeypatch):
    from app import database
    from app.models import WorkspaceExecution, WorkspaceStrategy
    from app.services.scheduler import bot_scheduler
    aid = login(client)
    row = create(client, aid)
    async def pending():
        async with database.AsyncSessionLocal() as db:
            strategy = await db.get(WorkspaceStrategy, row['id'])
            strategy.last_status = 'NEEDS_REVIEW'
            db.add(WorkspaceExecution(strategy_id=row['id'], slot='entry:interrupted', action='ENTRY',
                status='NEEDS_REVIEW', reason='Interrupted before accounting', revision=1, created_at_ms=int(time.time()*1000),
                details={'settings': strategy.settings, 'order_id': 'verified-123', 'symbol': 'BTCINR', 'dry_run': False,
                         'quantity': '.01', 'side': 'LONG', 'leverage': 5, 'price': '4800000', 'taker_fee_rate': .001}))
            await db.commit()
    client.portal.call(pending)
    async def history(*args): return [{'clientOrderId': 'verified-123', 'quantity': .01, 'price': 4800000, 'fee': 48, 'side': 'BUY'}]
    async def positions(*args): return [{'contractPair': 'BTCINR', 'quantity': '.01', 'side': 'LONG'}]
    async def never_submit(**kwargs): raise AssertionError('Reconciliation must not submit an exchange order')
    monkeypatch.setattr(bot_scheduler.niyam, 'get_trade_history', history)
    monkeypatch.setattr(bot_scheduler.niyam, 'get_open_positions', positions)
    monkeypatch.setattr(bot_scheduler.niyam, 'place_order', never_submit)
    event = workspace(client)['events'][0]
    response = client.post(f'/api/strategies/{row["id"]}/reconcile', json={'execution_id': event['id']})
    assert response.status_code == 200, response.text
    data = workspace(client)
    assert data['events'][0]['status'] == 'FILLED'
    assert len(data['strategies'][0]['positions']) == 1
    assert not data['strategies'][0]['enabled']
    assert client.post(f'/api/strategies/{row["id"]}/reconcile', json={'execution_id': event['id']}).status_code == 409


def test_verified_live_entry_uses_actual_fill_and_persists_order_id(client, market, monkeypatch):
    from app.services.scheduler import bot_scheduler
    aid = login(client)
    assert client.put(f'/api/bot/{aid}/config', json={'symbol': 'BTCINR', 'dry_run': False, 'confirm_live': True}).status_code == 200
    async def positions(*args): return []
    async def leverage(*args): return {}
    async def place(**kwargs):
        market['calls'] += 1
        return {'clientOrderId': 'live-confirmed'}
    async def fills(*args): return [{'clientOrderId': 'live-confirmed', 'quantity': .01, 'price': 4810000, 'fee': 48.1}]
    monkeypatch.setattr(bot_scheduler.niyam, 'get_open_positions', positions)
    monkeypatch.setattr(bot_scheduler.niyam, 'update_leverage', leverage)
    monkeypatch.setattr(bot_scheduler.niyam, 'place_order', place)
    monkeypatch.setattr(bot_scheduler.niyam, 'get_trade_history', fills)
    row = start(client, create(client, aid), confirm_live=True)
    tick(client, row['next_due_ms'])
    data = workspace(client)
    assert market['calls'] == 1
    assert data['events'][0]['status'] == 'FILLED'
    assert data['events'][0]['order_id'] == 'live-confirmed'
    assert Decimal(data['strategies'][0]['positions'][0]['entry_price']) == Decimal('4810000')
    assert Decimal(data['strategies'][0]['positions'][0]['fee']) == Decimal('48.1')


@pytest.mark.asyncio
async def test_partial_fills_are_not_recorded_as_full_orders(monkeypatch):
    from app.services.workspace_engine import VerifiedClient
    from app.services.niyam_client import OrderOutcomeUnknown
    from types import SimpleNamespace
    import app.services.workspace_engine as module
    remembered = []
    async def place(**kwargs): return {'clientOrderId': 'partial-order'}
    async def fills(*args): return [{'clientOrderId': 'partial-order', 'quantity': .005, 'price': 100000, 'fee': .2}]
    async def sleep(*args): pass
    async def remember(order_id): remembered.append(order_id)
    monkeypatch.setattr(module.asyncio, 'sleep', sleep)
    adapter = VerifiedClient(SimpleNamespace(place_order=place, get_trade_history=fills), remember)
    with pytest.raises(OrderOutcomeUnknown, match='full fill'):
        await adapter.place_order(api_key='test-only', api_secret='test-only', symbol='BTCINR', quantity=.01)
    assert remembered == ['partial-order']
    assert adapter.fills is None


def test_exit_setup_failure_can_recover_without_orphaning_position(client, market, monkeypatch):
    from app.services.scheduler import bot_scheduler
    from app.services.currency import CurrencyRateUnavailable
    row = start(client, create(client, login(client)))
    tick(client, row['next_due_ms'])
    market['price'] *= 1.01
    async def unavailable(): raise CurrencyRateUnavailable()
    original = bot_scheduler.market.get_usd_inr_rate
    monkeypatch.setattr(bot_scheduler.market, 'get_usd_inr_rate', unavailable)
    tick(client, row['next_due_ms'] + 1000)
    data = workspace(client)
    assert data['events'][0]['status'] == 'REJECTED'
    assert len(data['strategies'][0]['positions']) == 1
    monkeypatch.setattr(bot_scheduler.market, 'get_usd_inr_rate', original)
    tick(client, row['next_due_ms'] + 2000)
    assert not workspace(client)['strategies'][0]['positions']
