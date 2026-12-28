"""Offline browser fixture: real templates/static files; no application lifespan or exchange."""
import time
from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, select_autoescape
from app.services.contracts import parse_contract
from app.services.strategy_settings import StrategySettings, default_columns
from tests.conftest import contract

root = Path(__file__).resolve().parents[1]
app = FastAPI()
app.mount('/static', StaticFiles(directory=root / 'app/static'), name='static')
env = Environment(loader=FileSystemLoader(root / 'app/templates'), autoescape=select_autoescape())


@app.get('/strategy', response_class=HTMLResponse)
def strategy_page():
    return env.get_template('strategy.html').render(active_tab='strategy', pin_idle_seconds=0)


@app.get('/fixture')
def fixture():
    now = int(time.time() * 1000)
    settings = StrategySettings(rules_acknowledged=True).model_dump(mode='json')
    spec = parse_contract({**contract('BTCINR', full='Bitcoin'), 'makerFee': .02, 'takerFee': .05}).to_public_dict()
    quote = {'markPrice': 100000, 'lastPrice': 100000, 'priceChangePercent': .72, 'highPrice': 102000, 'lowPrice': 98000,
             'fetched_at': time.time(), 'atp1h': 99500, 'volume': 100, 'fundingRate': .0001}
    row = {'id': 1, 'account_id': 1, 'name': 'BTC · disciplined entries', 'symbol': 'BTCINR', 'kind': 'CMP', 'settings': settings,
           'revision': 1, 'enabled': True, 'dry_run': True, 'anchor_ms': now, 'anchor_price': 100000, 'next_due_ms': now + 120000,
           'entry_count': 1, 'losses': 0, 'last_status': 'SIMULATED', 'last_reason': 'Opened long · quantity 0.01',
           'positions': [{'id': 1, 'side': 'LONG', 'quantity': '.01', 'entry_price': '99750', 'margin': '199.5', 'fee': '.5'}]}
    other = {**row, 'id': 2, 'name': 'BTC · range watch', 'kind': 'HIGH_LOW', 'enabled': False, 'last_status': 'DRAFT',
             'positions': [], 'entry_count': 0, 'last_reason': 'Settings saved. Entries are paused.'}
    acct = {'id': 1, 'label': 'Primary trading account', 'api_key_masked': 'offline-preview', 'is_active': True,
            'bot_config': {'symbol': 'BTCINR', 'leverage': 5, 'dry_run': True, 'bot_enabled': False, 'order_quantity': .01,
                           'max_consecutive_losses': 3, 'preset_name': 'BALANCED_MOMENTUM'},
            'runtime_state': {'l_consecutive': 0, 'last_decision': 'HOLD'}}
    return {'defaults': StrategySettings().model_dump(mode='json'), 'columns': default_columns(), 'contracts': [spec],
            'accounts': [acct], 'quotes': {'BTCINR': quote}, 'strategies': [row, other], 'scheduler_online': True,
            'events': [{'id': 1, 'strategy_id': 1, 'name': row['name'], 'symbol': 'BTCINR', 'action': 'ENTRY',
                        'status': 'SIMULATED', 'reason': 'Opened long · quantity 0.01', 'time': now - 60000}],
            'server_time_ms': now,
            'prefs': {'strategy_grid': {'columns': default_columns(), 'density': 'comfortable'}, 'alerts': [],
                      'watchlist': ['BTCINR'], 'market_watch': {'sort': 'name', 'change_basis': '24h', 'change_format': 'both'},
                      'chart': {'interval': '1m', 'custom': []}}}
