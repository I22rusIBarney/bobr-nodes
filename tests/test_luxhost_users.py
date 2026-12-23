"""LuxHost у каждого свой: ключ, баланс и серверы администратора и пользователей не смешиваются."""
import asyncio
import json

import httpx
import pytest

from bot import luxhost as lx, services as svc
from bot.access import Access
from bot.autopilot import Autopilot
from bot.runner import Runner
from bot.store import Store
from tests import test_luxhost as T
from tests.test_luxhost import web
from tests.test_tenant_guard import ADMIN, init_data

ANN, BOB = 501, 502


@pytest.fixture
def accs(monkeypatch):
    """Аккаунты LuxHost по ключам."""
    box = {'lux_admin_key': T.Fake(), 'lux_ann_key1': T.Fake()}
    init = lx.Lux.__init__

    def answer(r):
        key = r.headers['authorization'].removeprefix('Bearer ')
        if key not in box:
            return httpx.Response(401, json={'message': 'bad key'})
        r.headers['authorization'] = 'Bearer lux_k'
        return box[key](r)
    monkeypatch.setattr(lx.Lux, '__init__', lambda self, key, transport=None: init(self, key, httpx.MockTransport(answer)))
    return box


def test_isolated(accs, tmp_path, monkeypatch):
    from bot.pcache import CACHE
    store = Store(tmp_path / 'b.db')
    store.set('luxhost_key', 'lux_admin_key')
    for u, n in ((ANN, 'ann'), (BOB, 'bob')):
        store.save_user({'tg_id': u, 'username': n, 'first_name': n})
    base = {'panel_url': 'https://p', 'panel_token': 't', 'base_domain': 'example.com'}
    mine = store.save_profile({**base, 'name': 'adm'})
    ann = store.save_profile({**base, 'name': 'ann', 'created_by': ANN})
    ann2 = store.save_profile({**base, 'name': 'ann2', 'owner_tg_id': ANN})
    bob = store.save_profile({**base, 'name': 'bob', 'created_by': BOB})
    who = {p: svc.lux_who(store, store.profile(p), {ADMIN}) for p in (mine, ann, ann2, bob)}
    assert who == {mine: '', ann: str(ANN), ann2: str(ANN), bob: str(BOB)}
    accs['lux_admin_key'].add('x', '45.0.0.1', 2)
    accs['lux_ann_key1'].add('y', '45.0.0.1', 9)

    async def get(prof, what, stale_ok=True):
        return [{'uuid': 'u', 'name': 'N', 'address': '45.0.0.1', 'isConnected': True}], False
    monkeypatch.setattr(CACHE, 'get', get)
    ap = Autopilot(store, None, None, Access(store, {ADMIN}))

    async def fn(call):
        H = lambda u: {'X-Init-Data': init_data(u)}  # noqa: E731
        rent = lambda u, p: call('GET', f'/api/profiles/{p}/rent', headers=H(u))  # noqa: E731
        assert not (await call('GET', '/api/state', headers=H(ANN)))[1]['lux']['set']
        assert (await call('GET', '/api/lux', headers=H(ANN)))[0] == 502                 # своего ключа нет — чужим не пользуемся
        s, d = await rent(ANN, ann)
        assert s != 200 or d['servers'] == []
        s, d = await call('POST', '/api/lux/key', {'key': 'lux_wrong_key'}, H(ANN))
        assert s == 400 and 'не сохранён' in str(d) and not store.get(f'luxhost_key:{ANN}')
        s, d = await call('POST', '/api/lux/key', {'key': 'lux_ann_key1'}, H(ANN))
        assert d['lux']['set'] and 'ann_key1' not in json.dumps(d) and store.get('luxhost_key') == 'lux_admin_key'
        assert (await call('POST', '/api/lux/key', {'key': 'lux_ann_key1'}, H(ADMIN)))[0] == 400
        for p in (ann, ann2):
            d = (await rent(ANN, p))[1]
            assert [(x['id'], x['mine']) for x in d['servers']] == [('lux-y', True)]
        assert [(x['id'], x['mine']) for x in (await rent(ADMIN, ann))[1]['servers']] == [('lux-y', False)]
        assert [(x['id'], x['mine']) for x in (await rent(ADMIN, mine))[1]['servers']] == [('lux-x', True)]
        for do, b in (('renew', None), ('power', {'do': 'stop'}), ('autorenew', {'value': True}), ('password', {'uuid': 'u', 'change': True})):
            assert (await call('POST', f'/api/profiles/{ann}/rent/lux-y/{do}', b, H(ADMIN)))[0] == 403   # деньги и серверы Ann — только её
            assert (await call('POST', f'/api/profiles/{ann}/rent/lux-y/{do}', b, H(BOB)))[0] == 404
            assert (await call('POST', f'/api/profiles/{mine}/rent/lux-x/{do}', b, H(ANN)))[0] == 404
        assert not accs['lux_ann_key1'].calls and not accs['lux_admin_key'].calls
        assert (await call('POST', f'/api/profiles/{ann}/rent/lux-y/renew', None, H(ANN)))[1]['ok']
        order = {'id': 'p1', 'term': 1, 'unit': 'month', 'price': 599, 'currency': 'USD', 'auto': False}
        s, d = await call('POST', '/api/lux/buy', order, H(ANN))
        assert s == 200, d
        await asyncio.sleep(.1)
        assert (await call('GET', '/api/lux/buy/' + d['tok'], headers=H(ADMIN)))[0] == 404
        assert (await call('GET', '/api/lux/buy/' + d['tok'], headers=H(ANN)))[1]['state'] == 'ready'
        assert [p for p, _ in accs['lux_ann_key1'].calls] == ['/servers/y/prolong', '/servers/purchase'] and not accs['lux_admin_key'].calls
        m = (await call('POST', '/api/check/luxhost', None, H(ANN)))[1]['message']
        assert 'С нодами: 1' in m and 'серверов: 2' in m
        jid = store.add_job('b', ann, 1, {'domain': 'a.example.com', 'ip': '45.0.0.1', 'own': True, 'lux': 'y', 'lux_by': str(ANN)})
        store.update_job(jid, status='failed', error='x')
        assert (await call('POST', f'/api/jobs/{jid}/retry', {'reinstall': True}, H(ADMIN)))[0] == 403
        assert (await call('GET', '/api/settings', headers=H(ANN)))[0] in (403, 404, 405)
        await call('DELETE', f'/api/users/{ANN}', headers=H(ADMIN))
        assert not store.get(f'luxhost_key:{ANN}')
    rn = Runner(store, None, tmp_path / 'logs')
    rn.start = lambda jid: None
    web(store, rn, ap, tmp_path, fn)
