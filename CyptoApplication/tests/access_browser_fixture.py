"""Offline UI server using real authentication and database routes, never real exchange credentials."""
import os
import time
from pathlib import Path

root=Path(__file__).resolve().parents[1]
runtime=root/'.test-tmp-access-browser'
runtime.mkdir(exist_ok=True)
os.environ.update(DATABASE_URL=f'sqlite+aiosqlite:///{runtime / "access.db"}',
    JWT_SECRET_KEY='offline-browser-session-key-32-characters-minimum',
    ENCRYPTION_MASTER_KEY='', SESSION_COOKIE_SECURE='false', BOT_SCHEDULER_ENABLED='false',
    NIYAM_API_KEY='', NIYAM_API_SECRET='', DEFAULT_OPERATOR_EMAIL='preview@example.invalid',
    DEFAULT_OPERATOR_PASSWORD='PreviewOnly!2026', DEFAULT_OPERATOR_PIN='2468')

from app.main import app
from app.services.scheduler import bot_scheduler
from app.services.niyam_client import NiyamClient, NiyamAPIError
from app.services.redis_cache import InMemoryCacheBackend, redis_cache
from tests.conftest import CONTRACTS

async def memory():
    redis_cache._redis=None
    redis_cache._memory=InMemoryCacheBackend()
redis_cache.connect=memory

async def no_network(self,*args,**kwargs):
    if args[:2] == ('GET', '/v1/positions/OPEN'):
        if kwargs.get('api_key')=='browser-offline-key-123' and kwargs.get('api_secret')=='browser-offline-secret-123':
            return []
        raise NiyamAPIError(401, 'Invalid offline fixture credentials')
    raise AssertionError('Offline fixture forbids exchange network requests')
NiyamClient._request=no_network

async def contracts(): return {'contracts':CONTRACTS}
bot_scheduler.niyam.get_exchange_info=contracts

async def ticker(symbol):
    price={'BTCINR':4800000,'ETHINR':154000,'SOLINR':6000,'XRPINR':80}.get(symbol,4000)
    return {'symbol':symbol,'markPrice':price,'lastPrice':price,'openPrice':price*.99,'highPrice':price*1.02,
            'lowPrice':price*.98,'priceChange':price*.01,'priceChangePercent':1,'fundingRate':.0001,'fetched_at':time.time()}

async def watchlist(symbols): return {symbol:await ticker(symbol) for symbol in symbols}
async def rate(): return 90
async def candles(symbol,interval='1m',limit=80):
    value=(await ticker(symbol))['markPrice']
    now=int(time.time()//60*60)
    return [{'time':now-(limit-i)*60,'open':value,'high':value*1.001,'low':value*.999,'close':value,'volume':100} for i in range(limit)]
bot_scheduler.market.get_ticker_cached=ticker
bot_scheduler.market.get_watchlist_cached=watchlist
bot_scheduler.market.get_usd_inr_rate=rate
bot_scheduler.market.get_klines_cached=candles
