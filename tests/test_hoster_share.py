"""Счёт пользователя у хостера открывает администратору только сам пользователь."""
import asyncio
import json

from bot import notify
from bot.access import Access
from bot.autopilot import Autopilot
from bot.runner import Runner
from bot.store import Store
from tests.test_luxhost import web
from tests.test_luxhost_users import ANN, BOB, accs  # noqa: F401 — фикстура
from tests.test_tenant_guard import ADMIN, init_data


def test_share(accs, tmp_path, monkeypatch):  # noqa: F811
    from bot.pcache import CACHE
    store = Store(tmp_path / 'b.db')
    store.set('luxhost_key', 'lux_admin_key')
    for u, n in ((ANN, 'ann'), (BOB, 'bob')):
        store.save_user({'tg_id': u, 'username': n, 'first_name': n})
    base = {'panel_url': 'https://p', 'panel_token': 't', 'base_domain': 'example.com'}
    ann, bob = (store.save_profile({**base, 'name': n, 'created_by': u}) for n, u in (('ann', ANN), ('bob', BOB)))
    store.set(f'luxhost_key:{ANN}', 'lux_ann_key1')
    F = accs['lux_ann_key1']
    F.add('y', '45.0.0.1', 9)

    async def get(prof, what, stale_ok=True):
        return [{'uuid': 'u', 'name': 'N', 'address': '45.0.0.1', 'isConnected': True}], False
    monkeypatch.setattr(CACHE, 'get', get)
    ap = Autopilot(store, None, None, Access(store, {ADMIN}))
    told = []

    async def emit(type_, text, prof=None, markup=None, to=None, **kw):
        told.append((to, text))
        return to
    ap.notify.emit = emit
    order = {'h': 'lux', 'id': 'p1', 'term': 1, 'unit': 'month', 'price': 599, 'currency': 'USD', 'auto': False, 'pid': ann}

    async def fn(call):
        H = lambda u: {'X-Init-Data': init_data(u)}  # noqa: E731

        async def closed():
            assert 'lux_client' not in next(p for p in (await call('GET', '/api/state', headers=H(ADMIN)))[1]['profiles'] if p['id'] == ann)
            assert (await call('GET', f'/api/lux?pid={ann}', headers=H(ADMIN)))[0] == 403
            assert (await call('POST', '/api/lux/buy', order, H(ADMIN)))[0] == 403
            assert (await call('GET', f'/api/lux/money?pid={ann}', headers=H(ADMIN)))[1]['rows'] == []
            assert (await call('POST', f'/api/profiles/{ann}/rent/lux-y/renew', None, H(ADMIN)))[0] == 403
            x = (await call('GET', '/api/users/hosters', headers=H(ADMIN)))[1]['rows']
            assert [(r['tg_id'], r['shared'], r['balance']) for r in x] == [(ANN, False, '')]
        await closed()
        # просьба — только просьба: доступа она не даёт; второй раз за день не шлём
        assert (await call('POST', f'/api/users/{ANN}/hosters/ask', None, H(ADMIN)))[1]['ok'] and told[-1][0] == [ANN]
        assert (await call('POST', f'/api/users/{ANN}/hosters/ask', None, H(ADMIN)))[0] == 400
        await closed()
        # администратор не может открыть сам, Bob — открыть или попросить за Ann
        assert (await call('POST', '/api/lux/share', {'h': 'lux', 'on': True}, H(ADMIN)))[0] == 400
        assert (await call('POST', '/api/lux/share', {'h': 'lux', 'on': True}, H(BOB)))[0] == 400
        assert (await call('GET', '/api/users/hosters', headers=H(BOB)))[0] == 403
        assert (await call('POST', f'/api/users/{ANN}/hosters/ask', None, H(BOB)))[0] == 403
        await closed()
        assert not F.calls

        r = (await call('POST', '/api/lux/share', {'h': 'lux', 'on': True}, H(ANN)))[1]
        assert r['lux']['shared'] and not r['turtle']['shared'] and told[-1][0] == [ADMIN]
        g = next(p for p in (await call('GET', '/api/state', headers=H(ADMIN)))[1]['profiles'] if p['id'] == ann)
        assert (g['lux_client']['who'], g['lux_client']['h']) == (str(ANN), ['lux'])
        assert (await call('GET', f'/api/lux?h=tg&pid={ann}', headers=H(ADMIN)))[0] == 403          # другой хостер не открыт
        s, d = await call('GET', f'/api/lux?pid={ann}', headers=H(ADMIN))
        assert s == 200 and d['servers'] == [] and 'ann_key1' not in json.dumps(d)                 # личные серверы не показываем
        assert (await call('GET', f'/api/lux?pid={ann}', headers=H(BOB)))[0] == 404
        row = (await call('GET', f'/api/profiles/{ann}/rent', headers=H(ADMIN)))[1]['servers'][0]
        assert row['mine'] and row['by']
        x = (await call('GET', '/api/users/hosters', headers=H(ADMIN)))[1]['rows'][0]
        assert x['shared'] and x['balance'] and x['pid'] == ann
        # личный сервер Ann: ни поставить на него ноду, ни узнать доступ
        s, d = await call('POST', '/api/deploy/own', {'pid': ann, 'lux_id': 'lux-y', 'lux_client': True, 'country': 'DE', 'domain': 'de1.example.com', 'squads': ['s1']}, H(ADMIN))
        assert s == 400 and 'купил сам' in str(d)

        s, d = await call('POST', '/api/lux/buy', order, H(ADMIN))
        assert s == 200, d
        assert told[-1][0] == [ANN] and 'купил сервер' in told[-1][1]
        await asyncio.sleep(.1)
        st = (await call('GET', '/api/lux/buy/' + d['tok'], headers=H(ADMIN)))[1]
        assert st['state'] == 'ready' and not accs['lux_admin_key'].calls
        assert st['server']['id'] in {v['id'] for v in (await call('GET', f'/api/lux?pid={ann}', headers=H(ADMIN)))[1]['servers']}
        n = len(told)
        assert (await call('POST', f'/api/profiles/{ann}/rent/lux-y/renew', None, H(ADMIN)))[1]['ok']
        assert len(told) == n + 1 and told[-1][0] == [ANN]
        assert (await call('POST', f'/api/profiles/{ann}/rent/lux-y/renew', None, H(ANN)))[1]['ok'] and len(told) == n + 1
        assert (await call('POST', f'/api/profiles/{bob}/rent/lux-y/renew', None, H(ADMIN)))[0] in (403, 404)

        # закрыла — сразу закрыто; отключила ключ — разрешение не переживает новый ключ
        await call('POST', '/api/lux/share', {'h': 'lux', 'on': False}, H(ANN))
        store.set(f'luxask:{ANN}', '')
        await closed()
        assert (await call('GET', '/api/lux/buy/' + d['tok'], headers=H(ADMIN)))[0] == 404
        await call('POST', '/api/lux/share', {'h': 'lux', 'on': True}, H(ANN))
        await call('POST', '/api/lux/key', {'h': 'lux', 'key': ''}, H(ANN))
        await call('POST', '/api/lux/key', {'h': 'lux', 'key': 'lux_ann_key1'}, H(ANN))
        await closed()
    rn = Runner(store, None, tmp_path / 'logs')
    rn.start = lambda jid: None
    web(store, rn, ap, tmp_path, fn)
    assert 'money.shared' in notify.MUST
