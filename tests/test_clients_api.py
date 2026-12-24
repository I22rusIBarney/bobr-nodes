"""Адреса разделов «Клиенты», «Окупаемость» и замера скорости."""
import asyncio
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

from aiohttp.test_utils import TestClient, TestServer

from bot.access import Access
from bot.autopilot import Autopilot
from bot.monitor import Monitor
from bot.pcache import CACHE
from bot.runner import Runner
from bot.store import Store
from bot.web import build_web
from tests.test_guard import data, device, user
from tests.test_guard_rules import iso

TOKEN, ADMIN, MEMBER = '1:abc', 1, 77


def head(uid):
    d = {'auth_date': str(int(time.time())), 'user': json.dumps({'id': uid, 'first_name': 'A'})}
    check = '\n'.join(f'{k}={v}' for k, v in sorted(d.items()))
    key = hmac.new(b'WebAppData', TOKEN.encode(), hashlib.sha256).digest()
    return {'X-Init-Data': urlencode({**d, 'hash': hmac.new(key, check.encode(), hashlib.sha256).hexdigest()})}


def test_endpoints(tmp_path, monkeypatch):
    now = time.time()
    store = Store(tmp_path / 'bot.db')
    store.save_user({'tg_id': MEMBER, 'username': 'vasya'})
    runner = Runner(store, None, tmp_path / 'logs')
    access = Access(store, {ADMIN})
    mon = Monitor(store, runner, None, {ADMIN}, access=access)
    ap = Autopilot(store, runner, None, access)
    pid = store.save_profile({'name': 'M', 'panel_url': 'https://p', 'panel_token': 't', 'mon_sub': 'https://s/1', 'guard': {'names': '', 'on': True}})
    prof = store.profile(pid)

    class Dead:
        def call(self, *_a, **_k):
            raise OSError('нет связи')
    monkeypatch.setattr(ap.guard, 'panel', lambda p: Dead())
    ap.guard._ipinfo = lambda ip: {}
    nodes = [{'uuid': 'n1', 'name': 'de1', 'address': '10.0.0.1', 'usersOnline': 4, 'isConnected': True}]
    CACHE.put(prof, 'nodes', nodes)

    async def rent(_p):
        return {'servers': [{'id': 1, 'ip': '10.0.0.1', 'price_kop': 59000, 'days_left': 20, 'auto_renew': True, 'expires_at': None}], 'balance_kop': 0, 'buyer': '', 'forecast': None}
    monkeypatch.setattr(ap, 'rent', rent)
    ran = []

    async def run(only=None, now=None):
        ran.append(only)
    mon.speed.run = run

    async def go():
        await ap.guard.check(prof, now, data([user('u1', 'BOBR_1', used=5, expireAt=iso(now + 9e5), description='@vasya1')], [device('h1aaaaaaaaaa', 'u1')]))
        app = build_web(store, runner, TOKEN, {ADMIN}, '', 'bot', monitor=mon, access=access, autopilot=ap, data_dir=str(tmp_path))
        async with TestClient(TestServer(app)) as c:
            async def call(method, path, uid=ADMIN, **kw):
                r = await c.request(method, '/api/' + path, headers=head(uid), **kw)
                return r.status, await r.json()
            st, r = await call('GET', 'clients')
            assert st == 200 and r['groups'][0]['on'] and r['groups'][0]['lost'] == []
            st, r = await call('GET', 'clients/find?q=vasya')
            assert st == 200 and r['users'][0]['key'] == 'u1' and r['users'][0]['pid'] == pid
            st, r = await call('GET', f'profiles/{pid}/clients/u1')
            assert st == 200 and r['reasons'] and not r['fresh']
            assert (await call('GET', f'profiles/{pid}/clients/zz'))[0] == 404
            st, r = await call('GET', f'profiles/{pid}/econ')
            assert st == 200 and r['kop'] == 59000 and r['clients'] == 1 and r['per_client'] == 59000, r
            assert (await call('POST', f'profiles/{pid}/econ', json={'uuid': 'n1', 'cost': '700'}))[0] == 200
            assert (await call('POST', f'profiles/{pid}/econ', json={'income': '-1'}))[0] == 400
            CACHE.put(prof, 'nodes', nodes)      # после правки группы кэш панели сбрасывается
            assert (await call('GET', f'profiles/{pid}/econ'))[1]['kop'] == 70000
            assert (await call('POST', f'profiles/{pid}/speed', json={}))[0] == 200
            assert (await call('POST', f'profiles/{pid}/monitor', json={'mon_speed': False}))[0] == 200
            assert (await call('POST', f'profiles/{pid}/speed', json={}))[0] == 400
            st, r = await call('GET', 'monitor')
            assert st == 200 and r['groups'][0]['mon_speed'] is False and r['groups'][0]['speed'] == {}
            for path in (f'profiles/{pid}/clients/u1', f'profiles/{pid}/econ'):      # чужая группа — как несуществующая
                assert (await call('GET', path, MEMBER))[0] in (403, 404)
            assert (await call('GET', 'clients/find?q=vasya', MEMBER))[1].get('users', []) == []
    asyncio.run(go())
    assert ran == [pid]
