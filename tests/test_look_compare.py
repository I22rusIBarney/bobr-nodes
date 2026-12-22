"""Подписка глазами клиента (что сломалось и когда об этом говорить) и сравнение двух групп нод."""
import asyncio
import base64
import copy
import json

import pytest

from bot import abtest as A, notify, routing, sublook as L, upstream as U, viaexit as V
from bot.engine import StepError
from bot.store import Store
from tests.test_upstream import cfg
from tests.test_viaexit import balanced

LINK = 'vless://11111111-1111-1111-1111-111111111111@{}:443?type=tcp&security=none#{}'
js = lambda *c: json.dumps(list(c)).encode()  # noqa: E731


class Note:
    def __init__(self):
        self.sent = []

    async def emit(self, t, text, prof=None, markup=None, **k):
        assert t in notify.TYPES
        self.sent.append(notify.plain(text))


def test_read_formats():
    r = L.read(js(cfg('DE', '1.2.3.4'), cfg('FI', '5.6.7.8')))
    assert (r['kind'], r['n'], r['names'], r['bad']) == ('json', 2, ['DE', 'FI'], [])
    r = L.read(base64.b64encode('\n'.join([LINK.format('1.2.3.4', 'A'), 'newproto://x@y:1#B']).encode()))
    assert (r['kind'], r['n'], r['bad']) == ('links', 2, [])                       # незнакомый протокол — не поломка
    y = b'port: 1\nproxies:\n  - {name: a, type: vless, server: 1.2.3.4, port: 443}\nproxy-groups:\n  - {name: G, type: select, proxies: [%s]}\nrules: ["AND,((DOMAIN,x),(NETWORK,udp)),REJECT", "MATCH,G"]\n'
    assert L.read(y % b'a')['bad'] == [] and 'нет' in L.read(y % b'zz')['bad'][0][1]
    for raw in (js(cfg('Приложение не поддерживается', '0.0.0.0')), b'<!DOCTYPE html><p>', b''):
        with pytest.raises(StepError):
            L.read(raw)


def test_broken_configs():
    ok = balanced()
    assert L.broken(ok) == '' and L.broken(routing.merge(ok, routing.cfg({}))) == '' and L.broken(V.chain(ok, ['c'])) != ''   # копий выхода «c…» в конфиге ещё нет
    b = copy.deepcopy(ok)
    b['routing']['balancers'][0]['selector'] = ['нет-таких']
    assert 'нет серверов' in L.broken(b)
    b = copy.deepcopy(ok)
    b['outbounds'].append(b['outbounds'][0])
    assert 'одним именем' in L.broken(b)
    for r in ({'outboundTag': 'zz'}, {'balancerTag': 'zz'}):
        assert 'zz' in L.broken({**cfg('DE', '1.2.3.4'), 'routing': {'rules': [r]}})
    c = cfg('DE', '1.2.3.4')
    c['outbounds'][0].setdefault('streamSettings', {})['sockopt'] = {'dialerProxy': 'zz'}
    assert 'zz' in L.broken(c)


def run(*seq, st=None):
    """Прогнать подряд ответы и собрать сообщения."""
    st, out = st or {}, []
    for i, cur in enumerate(seq):
        st, m = L.judge(st, cur, i)
        out.append(m)
    return st, out


def cur(n, kind='json', bad=()):
    return {'kind': kind, 'n': n, 'names': [f's{i}' for i in range(n)], 'bad': list(bad)}


def test_judge():
    err = {'err': 'код 500'}
    assert run(err, err, err)[1] == ['', '', '']                                   # этому приложению не отдают вовсе — так настроено
    st, m = run(cur(10), err, cur(10), err, err, err, cur(10), cur(10))
    assert m == ['', '', '', '', 'код 500', '', 'снова в порядке', ''] and not st['why']
    st, m = run(cur(10), cur(9), cur(6), cur(6), cur(6), cur(6))
    assert m[3].startswith('серверов было 9, стало 6: нет s6, s7, s8') and m.count('') == 5 and st['base']['n'] == 6
    assert run(cur(3), cur(2), cur(2))[1] == ['', '', '']
    assert run(cur(5), cur(5, 'links'), cur(5, 'links'), cur(5, 'links'))[1] == ['', '', 'раньше приходили конфиги Xray, теперь — ссылки', '']
    bad = cur(5, bad=[['DE', 'что-то'], ['FI', 'x']])
    assert run(bad, bad, bad)[1] == ['', '«DE»: что-то (и ещё таких: 1)', '']


def test_looker(tmp_path, monkeypatch):
    s = Store(tmp_path / 'b.db')
    pid = s.save_profile({'name': 'g<1>', 'panel_url': 'https://p', 'panel_token': 't', 'mon_sub': 'https://sub.x/secretlongtoken'})
    prof, note = s.profile(pid), Note()
    body, seen = {'v': js(cfg('DE', '1.2.3.4'), cfg('FI', '5.6.7.8'), cfg('NL', '5.6.7.9'))}, []

    def get(url, h, public):
        seen.append(h)
        return (200, body['v'], {}) if 'x-hwid' in h or 'mihomo' not in h['User-Agent'] else (404, b'', {})
    monkeypatch.setattr(U, '_get', get)
    k = L.Looker(s, note)
    go = lambda t: asyncio.run(k.tick(s.profile(pid), t))  # noqa: E731
    go(10_000)
    v = k.view(prof)
    assert [r['n'] for r in v['rows']] == [3, 3, 3, None] and v['rows'][3]['need'] and v['rows'][3]['never'] and 'secretlong' not in json.dumps(v)
    go(10_100)
    assert len(seen) == 4                                                          # не чаще раза в час
    body['v'] = js(cfg('DE', '1.2.3.4'))
    go(14_000)
    assert not note.sent
    go(15_000)                                                                     # сомнение перепроверяем раньше
    assert len(note.sent) == 1 and 'Happ, Incy, UxWay: серверов было 3, стало 1' in note.sent[0] and 'g<1>' in note.sent[0]
    k.tune(pid, hwid=True)
    k.look(prof, 16_000)
    assert k.view(prof)['rows'][3]['n'] == 1 and seen[-1]['x-hwid'] == seen[-2]['x-hwid']
    k.tune(pid, off=True)
    assert not k.due(prof, 99_999)
    s.save_profile({**prof, 'mon_sub': 'https://sub.x/other'})
    assert k.view(s.profile(pid))['rows'] == []


# ───────── сравнение ─────────
D = 86400


def test_compare(tmp_path):
    s, now = Store(tmp_path / 'b.db'), 1_800_000_000.0
    known = {f'n{i}' for i in range(8)}
    raw = {'a': {'name': 'один', 'addrs': ['n0', 'n1', 'n2', 'n3', 'чужая']}, 'b': {'name': 'два', 'addrs': ['n4', 'n5', 'n6', 'n7']}, 'days': 14}
    t = A.clean(raw, known, now)
    assert t['a']['addrs'] == ['n0', 'n1', 'n2', 'n3']
    for bad in ({**raw, 'days': 3}, {**raw, 'b': raw['a']}, {**raw, 'b': {'addrs': []}}, {**raw, 'b': {'name': 'ОДИН', 'addrs': ['n5']}}, {}):
        with pytest.raises(ValueError):
            A.clean(bad, known, now)
    assert 'Данных пока нет' in A.result(s, 1, t, now + 60)['text']
    for h in range(0, 14 * 24 + 1):
        s.watch(1, [(a, '', 'DE') for a in sorted(known)], now - D + h * 3600)       # следили и до начала
    s.block_open(1, 'n0', now - 9 * 3600)
    s.block_close(1, 'n0', 'reboot', now - 8 * 3600)                               # до начала сравнения
    r = A.result(s, 1, t, now + 13 * D)
    assert r['a']['days'] == r['b']['days'] == 52 and not r['a']['bans'] and not r['sure'] and 'не было' in r['text']
    for i, a in enumerate(['n4', 'n5', 'n6', 'n4', 'n7']):
        s.block_open(1, a, now + (i * 2 + 1) * D)
        s.block_close(1, a, 'reip', now + (i * 2 + 1) * D + 7200)
    s.block_open(1, 'n1', now + 2.5 * D)
    s.block_close(1, 'n1', '', now + 2.5 * D + 600)                                # короткий сбой — не бан
    r = A.result(s, 1, t, now + 13 * D)
    assert r['b']['bans'] == 5 and r['b']['hit'] == 4 and r['a']['bans'] == 0 and r['better'] == 'a' and r['sure'] and '«один» блокируют реже' in r['text']
    r2 = A.result(s, 1, t, now + 2 * D)
    assert r2['b']['bans'] == 1 and not r2['sure'] and 'слишком мало' in r2['text']
    A.save(s, 1, t)
    note, prof = Note(), {'id': 1, 'name': 'g'}
    asyncio.run(A.tick(s, note, prof, now + 13 * D))
    assert not note.sent
    for _ in range(2):
        asyncio.run(A.tick(s, note, prof, now + 14 * D))
    assert len(note.sent) == 1 and 'один: блокировок 0, нод 4' in note.sent[0] and A.load(s, 1)['end']


def test_web(tmp_path, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    from bot import engine
    from bot.access import Access
    from bot.runner import Runner
    from bot.web import build_web
    from tests.test_tenant_guard import ADMIN, init_data

    class P:
        def call(self, m, path, b=None):
            return [{'uuid': x, 'name': x, 'address': x + '.x.com', 'countryCode': 'DE'} for x in 'ab'] if path == '/api/nodes' else []
    monkeypatch.setattr(engine, 'Panel', lambda *a, **k: P())
    monkeypatch.setattr(U, '_get', lambda *a: (200, js(cfg('DE', '1.2.3.4')), {}))
    s = Store(tmp_path / 'b.db')
    pid = s.save_profile({'name': 'g', 'panel_url': 'https://p2', 'panel_token': 't'})

    async def go():
        c = TestClient(TestServer(build_web(s, Runner(s, None, tmp_path / 'logs'), '42:TEST', {ADMIN}, access=Access(s, {ADMIN}), data_dir=tmp_path)))
        await c.start_server()
        try:
            hd, url = {'X-Init-Data': init_data(ADMIN)}, f'/api/profiles/{pid}'
            post = lambda p, b: c.post(url + p, json=b, headers=hd)  # noqa: E731
            assert (await post('/look', {'run': 1})).status == 400 and (await post('/compare', {})).status == 400
            s.save_profile({**s.profile(pid), 'mon_sub': 'https://s.x/abcdefgh'})
            d = await (await post('/look', {'run': 1})).json()
            assert len(d['rows']) == 4 and d['at'] and (await (await post('/look', {'hwid': True})).json())['hwid']
            d = await (await post('/compare', {'a': {'name': '1', 'addrs': ['a.x.com']}, 'b': {'name': '2', 'addrs': ['b.x.com']}, 'days': 7})).json()
            assert d['test']['res']['left'] == 7 and len(d['nodes']) == 2
            assert (await (await c.get(url + '/compare', headers=hd)).json())['test']['a']['name'] == '1'
            assert (await (await post('/compare', {'stop': 1})).json())['test'] is None
        finally:
            await c.close()
    asyncio.run(go())
