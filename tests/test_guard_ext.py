"""Ключ Стража для магазина: только чтение, только своя группа, отзывается."""
import asyncio

from aiohttp.test_utils import TestClient, TestServer

from bot.access import Access
from bot.autopilot import Autopilot
from bot.runner import Runner
from bot.store import Store
from bot.web import build_web
from tests.test_clients_api import ADMIN, MEMBER, TOKEN, head


def test_shop_key(tmp_path):
    store = Store(tmp_path / 'bot.db')
    store.save_user({'tg_id': MEMBER, 'username': 'vasya'})
    runner, access = Runner(store, None, tmp_path / 'logs'), Access(store, {ADMIN})
    ap = Autopilot(store, runner, None, access)
    pid = store.save_profile({'name': 'Shop', 'panel_url': 'https://p', 'panel_token': 'PANEL-SECRET', 'guard': {'on': True}})
    other = store.save_profile({'name': 'Other', 'panel_url': 'https://o', 'panel_token': 't'})
    ap.guard.put(f'guard:last:{pid}', {'at': 5.7, 'users': 2, 'found': [
        {'key': 'u1', 'name': 'ivan', 'tg': 7, 'score': 120, 'level': 'crit', 'devices': 3, 'ips': 4, 'limit': 2, 'reasons': ['сверх лимита'], 'ai': '', 'ok': False, 'calm': False},
        {'key': 'u2', 'name': 'olga', 'tg': 8, 'score': 60, 'level': 'warn', 'devices': 1, 'ips': 1, 'limit': 2, 'reasons': ['r'], 'ai': '', 'ok': False, 'calm': True}]})
    ap.guard.put(f'guard:last:{other}', {'at': 5, 'found': [{'key': 'zzz', 'name': 'чужой'}]})

    async def go():
        app = build_web(store, runner, TOKEN, {ADMIN}, 'https://b.example.com/', 'bot', data_dir=tmp_path, access=access, autopilot=ap)
        async with TestClient(TestServer(app)) as c:
            url = f'/api/profiles/{pid}/guard/ext'
            assert (await c.post(url, json={}, headers=head(MEMBER))).status in (403, 404)       # чужая группа
            assert (await c.post(url, json={})).status == 403
            first = await (await c.post(url, json={}, headers=head(ADMIN))).json()
            assert first['url'] == 'https://b.example.com' and first['code'].startswith('https://b.example.com#bng_')
            first['token'] = first['code'].split('#')[1]
            assert first['token'] not in (store.get(f'guard:ext:{pid}') or '')                   # хранится только отпечаток
            ask = lambda t: c.get('/ext/guard', headers={'Authorization': 'Bearer ' + t})  # noqa: E731
            r = await ask(first['token'])
            raw = await r.text()
            d = await r.json()
            assert d['at'] == 5 and isinstance(d['at'], int)
            assert r.status == 200 and [(f['name'], f['ok']) for f in d['found']] == [('ivan', False), ('olga', True)]
            assert 'PANEL-SECRET' not in raw and 'чужой' not in raw
            view = await (await c.get(f'/api/profiles/{pid}/guard', headers=head(ADMIN))).json()
            assert view['ext']['used'] and 'hash' not in view['ext']
            second = await (await c.post(url, json={}, headers=head(ADMIN))).json()
            second['token'] = second['code'].split('#')[1]
            assert (await ask(first['token'])).status == 401 and (await ask(second['token'])).status == 200    # новый ключ отменяет старый
            assert (await ask(second['token'].replace(f'bng_{pid}_', f'bng_{other}_'))).status == 401
            assert (await c.delete(url, headers=head(ADMIN))).status == 200
            assert (await ask(second['token'])).status == 401
            third = await (await c.post(url, json={}, headers=head(ADMIN))).json()
            third['token'] = third['code'].split('#')[1]
            store.delete_profile(pid)
            assert (await ask(third['token'])).status == 401 and store.get(f'guard:ext:{pid}') == '{}'
            for _ in range(40):
                last = (await ask('bng_1_' + 'x' * 30)).status
            assert last == 429
    asyncio.run(go())
