"""Характер трафика: служба на ноде считает числа и не оставляет адресов; вывод — по числам."""
import json
import os
import time
import types

import pytest

from bot import flow

GB = 2**30


@pytest.fixture
def node(tmp_path):
    m = types.ModuleType('bobr_flow')
    exec(compile(flow.SCRIPT, 'bobr_flow', 'exec'), m.__dict__)      # noqa: S102 — это наш же скрипт для ноды
    m.OUT = str(tmp_path / 'lib' / 'sum.json')
    return m


def line(at, user, dst, net='tcp', src='1.2.3.4'):
    return time.strftime('%Y/%m/%d %H:%M:%S', time.gmtime(at)) + f'.123456 from {src}:5555 accepted {net}:{dst} [IN >> DIRECT] email: {user}\n'


def test_counts_and_leaves_no_addresses(node, tmp_path):
    now = int(time.time()) // 600 * 600 + 300
    log = tmp_path / 'current'
    err = '2026/12/26 22:20:40.533887 [Warning] [1] transport: something broke\n'
    log.write_text(''.join(line(now, '7', f'secret{i % 3}.example:443') for i in range(9)) + err + line(now, '7', '8.8.8.8:53', 'udp')
                   + line(now, '8', '10.1.1.1:6881', 'udp') + line(now, '7', 'v1.mux.cool:9527')
                   + '2026/12/26 22:20:40 from 5.5.5.5:1 rejected  proxy/vless: bad\n' + '2026/12/26 22:20:40 from 1.2.3.4:5555 acc')
    book = node.Book()
    pos = node.eat(str(log), 0, book, now, False)
    assert log.read_text().count('accepted') == 12 and pos < log.stat().st_size      # не стёрли — читали; недописанная строка ждёт
    pos = node.eat(str(log), pos, book, now, True)
    left = log.read_text()
    assert left == err + '2026/12/26 22:20:40 from 1.2.3.4:5555 acc' and pos == len(err)
    with open(log, 'a') as f:
        f.write('epted tcp:late.example:443 [IN >> DIRECT] email: 7\n')
    node.eat(str(log), pos, book, now, True)
    assert 'late' not in log.read_text() and err in log.read_text()
    node.save(book.dump(now))
    raw = open(node.OUT).read()
    assert not any(w in raw for w in ('secret', 'example', '10.1.1.1', '1.2.3.4', 'late')) and oct(os.stat(node.OUT).st_mode)[-3:] == '600'
    d = json.loads(raw)[str(now // 600 * 600)]
    assert d['7'][:3] == [10, 0, 1] or d['7'][0] == 11
    row = dict(zip(flow.FIELDS, d['7']))
    assert (row['web'], row['uniq'], row['top'], row['src']) in ((9, 3, 3, 1), (10, 4, 3, 1))
    assert dict(zip(flow.FIELDS, d['8']))['ip'] == 1


def test_forgets_after_window_and_survives_rotation(node, tmp_path):
    now = int(time.time()) // 600 * 600 + 5
    book, log = node.Book(), tmp_path / 'current'
    log.write_text(line(now, '7', 'a.example:443') * 3)
    pos = node.eat(str(log), 0, book, now, False)
    log.write_text(line(now, '7', 'b.example:443'))                  # журнал повернули: файл стал короче
    node.eat(str(log), pos, book, now, False)
    k = str(now // 600 * 600)
    assert book.dump(now)[k]['7'][0] == 4 and book.live and book.salt
    assert book.dump(now + 700)[k]['7'][0] == 4 and not book.live and not book.salt
    assert k not in book.dump(now + 90000)
    again = node.Book({k: {'7': [4, 0, 0, 4, 2, 3, 0, 1]}})          # службу перезапустили посреди десятиминутки
    again.line(line(now, '7', 'c.example:443'), now)
    assert again.dump(now)[k]['7'][0] == 4


def R(t=0, **k):
    return {'t': t, **dict.fromkeys(flow.FIELDS, 0), **k}


@pytest.mark.parametrize('row,kind', [
    (R(n=800, udp=700, web=20, uniq=500, top=5, ip=780), 'torrent'), (R(n=900, web=900, uniq=4, top=850), 'loop'),
    (R(n=2000, web=1900, uniq=700, top=40), 'many'), (R(n=20, web=20, uniq=6, top=8), 'load'),
    (R(n=300, web=280, uniq=90, top=30, dns=20), 'usual'), (R(n=900, dns=850, web=50, uniq=10, top=20), 'load')])
def test_kinds(row, kind):
    assert flow.kind_of(row) == kind


def test_story_and_peak():
    loop = dict(n=900, web=900, uniq=4, top=850)
    calm = [R(i * 600, n=200, web=190, uniq=60, top=20) for i in range(30)]
    assert flow.story(calm)['kind'] == 'usual' and flow.story([]) is None
    assert flow.story([*calm, R(30 * 600, **loop)])['kind'] == 'usual'             # одна странная десятиминутка — не вывод
    s = flow.story([*calm, R(30 * 600, **loop)], [{'from': 29 * 600, 'to': 33 * 600, 'bytes': 140 * GB}])
    assert s['kind'] == 'loop' and s['peak']['kind'] == 'loop' and s['tone'] == 'warn'
    s = flow.story([*calm, R(40 * 600, n=9, web=9, uniq=2, top=8)], [{'from': 40 * 600, 'to': 43 * 600, 'bytes': 50 * GB}])
    assert s['kind'] == 'usual' and s['peak']['kind'] == 'load'


def test_commands_and_parse():
    assert '125' in flow.show_cmd(['7;rm', '125'])
    assert 'rm -rf /' not in flow.show_cmd(['7;rm -rf /'])
    assert flow.installed('x\nFLOW_OK\n') == '' and 'Python' in flow.installed('FLOW_NOPY')
    assert 'loglevel' in flow.installed('FLOW_WHY {"why": "off"}') and flow.installed('') == 'служба не запустилась'
    got = flow.parse('ssh шум\nFLOW {"rows":[[600,[9,1,1,8,3,4,0,1]]],"since":600,"on":true}\n')
    assert got['rows'][0]['uniq'] == 3 and flow.parse('FLOW_NONE') is None
    both = flow.merge([got, got])
    assert both[0]['n'] == 18 and both[0]['top'] == 4


def test_over_http(tmp_path, monkeypatch):
    pytest.importorskip('aiohttp')
    import asyncio

    from aiohttp.test_utils import TestClient, TestServer

    from bot import engine, guard as gd
    from bot.access import Access
    from bot.pcache import CACHE
    from bot.runner import Runner
    from bot.store import Store
    from bot.web import build_web
    from tests.test_clients_api import ADMIN, MEMBER, TOKEN, head
    from tests.test_guard import FakeNotify, data, device, user
    store = Store(tmp_path / 'db.sqlite')
    store.save_user({'tg_id': MEMBER, 'username': 'vasya'})
    pid = store.save_profile({'name': 'Main', 'panel_url': 'https://p', 'panel_token': 't', 'guard': {'names': '', 'on': True, 'ai': False}})
    g = gd.Guard(store, FakeNotify(), ipinfo=lambda ip: {})
    CACHE.put(store.profile(pid), 'nodes', [{'uuid': 'n1', 'name': 'Finland', 'address': '10.0.0.1', 'isConnected': True}])
    now, said = int(time.time()) // 600 * 600, {'out': 'FLOW_WHY {"why": "off"}'}
    monkeypatch.setattr(engine.Remote, 'run', lambda self, cmd, timeout=0: (0, said['out']))
    one = {'uuid': 'n1', 'name': 'Finland', 'address': '10.0.0.1', 'isConnected': True}
    monkeypatch.setattr(engine.Panel, 'call', lambda self, m, path, body=None: [one] if path == '/api/nodes' else one)
    monkeypatch.setattr('bot.services.node_ssh', lambda *a: {'user': 'root', 'port': 22, 'password': 'x', 'key': ''})

    async def go():
        await g.check(store.profile(pid), time.time(), data([user('u1', 'n1', used=5 * GB)], [device('hwid00000001', 'u1')]))
        async with TestClient(TestServer(build_web(store, Runner(store, None, tmp_path / 'logs'), TOKEN, {ADMIN}, access=Access(store, {ADMIN}),
                                                   data_dir=tmp_path, autopilot=types.SimpleNamespace(guard=g)))) as c:
            async def call(meth, path, h=head(ADMIN), **kw):
                r = await c.request(meth, f'/api/profiles/{pid}/{path}', headers=h, **({'json': kw} if meth == 'POST' else {}))
                return r.status, json.loads(await r.text())
            st, d = await call('GET', 'guard/users/u1/flow')
            assert st == 200 and d['nodes'] == [] and d['pick'][0]['name'] == 'Finland'
            assert (await call('POST', 'nodes/n1/flow', head(MEMBER), on=True))[0] == 404
            st, d = await call('POST', 'nodes/n1/flow', on=True)
            assert st == 400 and 'loglevel' in str(d)
            said['out'] = 'FLOW_WHY {"why": ""}\nFLOW_OK'
            assert (await call('POST', 'nodes/n1/flow', on=True))[0] == 200
            said['out'] = 'FLOW ' + json.dumps({'rows': [[now, [900, 0, 0, 900, 4, 850, 0, 1]], [now - 600, [900, 0, 0, 900, 4, 850, 0, 1]]], 'since': now - 600, 'on': True})
            st, d = await call('GET', 'guard/users/u1/flow')
            assert d['story']['kind'] == 'loop' and d['nodes'][0]['name'] == 'Finland' and d['pick'] == [] and d['errors'] == []
            said['out'] = 'FLOW_GONE'
            assert (await call('POST', 'nodes/n1/flow', on=False))[1]['nodes'] == {}
            assert any('node.flow' in str(dict(x)) for x in store._q('SELECT * FROM audit'))
    asyncio.run(go())
