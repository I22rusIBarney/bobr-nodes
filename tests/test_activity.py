"""Пользователи на карте: сбор, города, история, срок хранения, доступ и что данные не уходят в копию."""
import asyncio
import time

import pytest

from bot import activity as A, backup, migrate
from bot.store import Store


class Reader:
    DB = {'95.1.1.1': ('Moscow (Tsentralnyy administrativnyy okrug)', 55.75, 37.6), '95.1.1.2': ('Barnaul', 53.35, 83.76), '95.1.1.3': ('Barnaul', 53.35, 83.76)}

    def get(self, ip):
        if ip not in self.DB:
            return None
        n, la, lo = self.DB[ip]
        return {'city': {'names': {'en': n}}, 'country': {'iso_code': 'RU', 'names': {'ru': 'Россия'}}, 'location': {'latitude': la, 'longitude': lo}}


class Panel:
    ips = {'n1': [('u1', '95.1.1.1'), ('u1', '95.1.1.2'), ('u2', '95.1.1.3')], 'n2': [('u2', '95.1.1.3'), ('2', '95.9.9.9'), ('u1', '10.0.0.5'), ('u1', '45.7.7.7'), ('u1', '45.7.7.8')]}
    bad = ()

    def call(self, m, p, b=None):
        if p == '/api/nodes':
            return [{'uuid': u, 'name': u.upper(), 'address': a, 'isConnected': True} for u, a in (('n1', '45.7.7.7'), ('n2', '45.7.7.9'))]
        if p == '/api/hosts':
            return [{'address': '45.7.7.8'}]                       # сервер продавца
        if p.startswith('/api/users'):
            return {'users': [{'uuid': 'u1', 'id': 1, 'username': 'ivan_1'}, {'uuid': 'u2', 'id': 2, 'username': 'petr'}], 'total': 2}
        raise AssertionError(p)


@pytest.fixture
def act(tmp_path, monkeypatch):
    from bot import guard
    store = Store(tmp_path / 'bot.db')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'activity': {'on': True, 'days': 3}})
    a = A.Activity(store, tmp_path)
    a.geo.reader, a.geo.state = Reader(), 'ok'
    pl = Panel()
    a.panel = lambda prof: pl

    def conns(panel, node, *x):
        if node['uuid'] in pl.bad:
            raise ValueError('не отвечает')
        return [{'owner': o, 'ip': ip, 'last': None, 'node': node['name']} for o, ip in pl.ips[node['uuid']]]
    monkeypatch.setattr(guard, 'node_connections', conns)
    return a, store, pid, pl


def test_names_of_cities():
    names = A.Geo('/nonexistent').names
    assert [A.ru_city(n, 'RU', names) for n in ('Moscow (Tsentralnyy administrativnyy okrug)', 'Barnaul', 'Lyubertsy', 'Rzhavki', 'Shushary')] == \
        ['Москва', 'Барнаул', 'Люберцы', 'Ржавки', 'Шушары']
    assert A.ru_city('Mountain View', 'US', names) == 'Mountain View' and A.ru_city('', 'RU', names) == ''
    assert A.public('::ffff:95.1.1.1') == '95.1.1.1' and A.public('192.168.0.1') == A.public('x') == ''


def test_collect_map_history_search(act):
    a, store, pid, pl = act
    now = time.time()
    assert a.collect(store.profile(pid), now) == ''
    d = a.places(pid, 1, now)
    assert [(p['city'], p['n']) for p in d['points']] == [('Барнаул', 2), ('Москва', 1)]
    assert d['people'] == 2 and d['unknown'] == 0                              # свои серверы, продавец и внутренние адреса не в счёт
    who = a.at_place(pid, {'RU:Барнаул'}, 1, now)
    assert {(u['name'], u['ips']) for u in who} == {('ivan_1', 1), ('petr', 1)}
    h = a.history(pid, 'u2')
    assert h['name'] == 'petr' and {x['ip']: sorted(x['nodes']) for x in h['ips']} == {'95.1.1.3': ['N1', 'N2'], '95.9.9.9': ['N2']}   # id и uuid — один человек
    assert a.history(pid, 'нет') is None
    assert [u['name'] for u in a.search(pid, 'n_1')] == ['ivan_1'] and a.search(pid, 'n%1') == []
    assert [u['name'] for u in a.search(pid, '95.9.')] == ['petr'] and a.search(pid, 'p') == []
    pl.bad = ('n2',)
    assert '1 из 2' in a.collect(store.profile(pid), now)


def test_retention_and_off(act):
    a, store, pid, pl = act
    now = time.time()
    a.collect(store.profile(pid), now - 2 * 86400)
    a.book.clean({pid: 3}, now)
    assert a.history(pid, 'u1')
    a.book.clean({pid: 1}, now)
    assert a.history(pid, 'u1') is None                                        # срок вышел
    a.collect(store.profile(pid), now)
    store.save_profile({**store.profile(pid), 'activity': {'on': False, 'days': 3}})
    a.book.wipe(pid)
    a.collect(store.profile(pid), now)                                         # опрос уже шёл, когда выключили
    assert not a.book.q('SELECT * FROM seen')
    asyncio.run(a.tick(now))
    assert not a.book.q('SELECT * FROM names')


def test_not_in_backup_or_move():
    assert {'activity.db', 'activity.db-wal', 'activity.db-shm', 'geoip'} <= backup.SKIP & migrate.SKIP


def test_web(act, tmp_path):
    from aiohttp.test_utils import TestClient, TestServer

    from bot.access import Access
    from bot.runner import Runner
    from bot.web import build_web
    from tests.test_tenant_guard import ADMIN, init_data
    a, store, pid, _ = act
    store.save_profile({**store.profile(pid), 'activity': {}})
    a.geo.ensure = lambda *x: None

    async def go():
        c = TestClient(TestServer(build_web(store, Runner(store, None, tmp_path / 'logs'), '42:TEST', {ADMIN}, access=Access(store, {ADMIN}),
                                            data_dir=tmp_path, activity=a)))
        await c.start_server()
        try:
            hd, url = {'X-Init-Data': init_data(ADMIN)}, f'/api/profiles/{pid}/activity'
            assert (await (await c.get(url, headers=hd)).json())['on'] is False           # само не включается
            assert (await c.get(url)).status in (401, 403)
            assert (await c.post(url, json={'days': 5}, headers=hd)).status == 400
            assert (await (await c.post(url, json={'on': True, 'days': 7}, headers=hd)).json())['on']
            for _ in range(50):
                d = await (await c.get(url + '?hours=24', headers=hd)).json()
                if d['people']:
                    break
                await asyncio.sleep(0.05)
            assert d['people'] == 2 and len(d['points']) == 2 and d['days'] == 7
            assert len((await (await c.get(url + '/place', params={'hours': 24, 'id': 'RU:Москва'}, headers=hd)).json())['users']) == 1
            assert (await (await c.get(url + '/users/u1', headers=hd)).json())['name'] == 'ivan_1'
            assert (await c.get(url + '/users/nope', headers=hd)).status == 404
            assert any('ivan_1' in str(x) for x in store._q('SELECT * FROM audit') for x in [dict(x)])   # просмотр — в журнале
            assert (await (await c.post(url, json={'on': False}, headers=hd)).json())['people'] == 0
            assert not a.book.q('SELECT * FROM seen')
        finally:
            await c.close()
    asyncio.run(go())


def test_geo_download(tmp_path, monkeypatch):
    g = A.Geo(tmp_path / 'geoip')
    monkeypatch.setattr(g, 'fetch', lambda tmp, now: tmp.write_bytes(b'not a database'))
    g.ensure()
    assert g.state == 'error' and not g.file.exists() and not list(g.dir.iterdir())   # мусор не ставим


def test_street_map_files(tmp_path):
    """Подробная карта: файлы MapLibre лежат у бота и отдаются сжатыми, браузеру разрешён только сервер карт."""
    pytest.importorskip('aiohttp')
    import json as js
    from pathlib import Path

    from aiohttp.test_utils import TestClient, TestServer

    from bot.access import Access
    from bot.runner import Runner
    from bot.web import SEC_HEADERS, build_web
    store = Store(tmp_path / 'm.sqlite')

    async def go():
        c = TestClient(TestServer(build_web(store, Runner(store, None, tmp_path / 'logs'), '42:TEST', {1}, access=Access(store, {1}), data_dir=tmp_path)), auto_decompress=False)
        await c.start_server()
        try:
            for n in ('maplibre-gl.mjs', 'maplibre-gl-shared.mjs', 'maplibre-gl-worker.mjs'):
                r = await c.get('/static/' + n, headers={'Accept-Encoding': 'gzip'})
                assert r.status == 200 and r.content_type == 'application/javascript' and r.headers['Content-Encoding'] == 'gzip'
        finally:
            await c.close()
    asyncio.run(go())
    assert "connect-src 'self' https://tiles.openfreemap.org;" in SEC_HEADERS['Content-Security-Policy']
    labels = js.loads((Path(__file__).parent.parent / 'web/static/world-map.json').read_text(encoding='utf-8'))['labels']
    assert {'Москва', 'Барнаул', 'Польша'} <= {x[0] for x in labels}
