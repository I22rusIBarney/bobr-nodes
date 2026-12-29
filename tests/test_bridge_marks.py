import asyncio

from bot import services as svc
from bot.store import Store


class FakeBc:
    servers_by: dict = {}
    calls: list = []

    def __init__(self, tg):
        self.tg = tg

    async def servers(self):
        return self.servers_by.get(self.tg, [])

    async def set_bridge(self, sid, role, peer='', link=None):
        self.calls.append((self.tg, sid, role, peer, link or []))


def srv(sid, name, role='', peer='', link=None):
    return {'id': sid, 'name': name, 'bridge_role': role, 'bridge_peer': peer, 'bridge_link': link or []}


def test_marks_entry_and_exit_and_clears_stale(tmp_path, monkeypatch):
    store = Store(tmp_path / 'db.sqlite')
    store.set('bcloud_url', 'https://bc.test')
    store.set('bcloud_token', 't')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'owner_tg_id': 5})
    store.add_job('b', pid, 0, {'domain': 'de.example', 'ip': '192.0.2.1', 'server_id': 10})  # нода-выход
    store.save_relay({'pid': pid, 'node_name': 'Germany', 'target': 'de.example', 'ip': '192.0.2.2', 'server_id': 11, 'status': 'ok'})
    store.save_relay({'pid': pid, 'node_name': 'Germany', 'target': 'de.example', 'ip': '203.0.113.9', 'status': 'ok'})  # свой сервер
    FakeBc.servers_by = {5: [srv(10, 'de-exit'), srv(11, 'de-in'), srv(12, 'old', 'entry', 'Latvia')]}
    FakeBc.calls = []
    monkeypatch.setattr(svc, 'bcloud_from', lambda st, tg: FakeBc(tg))
    assert asyncio.run(svc.sync_bridge_marks(store)) == 3
    assert sorted(FakeBc.calls) == [(5, 10, 'exit', 'de-in, 203.0.113.9', [11]), (5, 11, 'entry', 'Germany', [10]), (5, 12, '', '', [])]
    # совпадает — ничего не трогаем
    FakeBc.servers_by = {5: [srv(10, 'de-exit', 'exit', 'de-in, 203.0.113.9', [11]), srv(11, 'de-in', 'entry', 'Germany', [10]), srv(12, 'old')]}
    FakeBc.calls = []
    assert asyncio.run(svc.sync_bridge_marks(store)) == 0 and FakeBc.calls == []


def test_old_bcloud_without_marks_is_skipped(tmp_path, monkeypatch):
    store = Store(tmp_path / 'db.sqlite')
    store.set('bcloud_url', 'https://bc.test')
    store.set('bcloud_token', 't')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'owner_tg_id': 5})
    store.save_relay({'pid': pid, 'node_name': 'Germany', 'target': 'de.example', 'ip': '192.0.2.2', 'server_id': 11, 'status': 'ok'})
    FakeBc.servers_by = {5: [{'id': 11, 'name': 'de-in'}]}
    FakeBc.calls = []
    monkeypatch.setattr(svc, 'bcloud_from', lambda st, tg: FakeBc(tg))
    assert asyncio.run(svc.sync_bridge_marks(store)) == 0 and FakeBc.calls == []


def test_reinstalled_server_is_free_and_old_node_dropped(tmp_path, monkeypatch):
    import time
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'owner_tg_id': 5})
    jid = store.add_job('b', pid, 0, {'domain': 'old.example', 'ip': '192.0.2.7', 'server_id': 20})
    store.add_job('b', pid, 0, {'domain': 'busy.example', 'ip': '192.0.2.8', 'server_id': 21})
    later = time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime(time.time() + 60))
    base = {'status': 'active', 'os': 'debian12', 'location': 'de'}

    class Bc(FakeBc):
        async def servers(self):
            return [{**base, 'id': 20, 'ip': '192.0.2.7', 'reinstalled_at': later},
                    {**base, 'id': 21, 'ip': '192.0.2.8', 'reinstalled_at': None}]
    monkeypatch.setattr(svc, 'bcloud_from', lambda st, tg: Bc(tg))
    out = {x['id']: x for x in asyncio.run(svc.own_servers(store, store.profile(pid)))}
    assert out[20]['ready'] and not out[20]['used'] and out[20]['stale']['job'] == jid
    assert out[21]['used'] and not out[21]['ready'] and out[21]['stale'] is None
    removed = []
    monkeypatch.setattr(svc.engine, 'remove_node', lambda prof, ip, dom, log, uuid='', keep=(), extra_ips=(): removed.append((ip, dom)))
    asyncio.run(svc.drop_stale(store, out[20]['stale'], lambda t: None))
    assert removed == [('192.0.2.7', 'old.example')]
    assert store.job(jid)['data']['removed'] and store.job(jid)['data']['os_reinstalled']


def _server(monkeypatch, **kw):
    class Bc(FakeBc):
        async def servers(self):
            return [{'status': 'active', 'os': 'debian12', 'location': 'pl', 'id': 20, 'ip': '192.0.2.7', 'reinstalled_at': None, **kw}]
    monkeypatch.setattr(svc, 'bcloud_from', lambda st, tg: Bc(tg))


def test_deleted_node_frees_bcloud_server(tmp_path, monkeypatch):
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'owner_tg_id': 5})
    jid = store.add_job('b', pid, 0, {'domain': 'blog.example', 'ip': '192.0.2.7', 'server_id': 20, 'node_uuid': 'u1'})
    store.update_job(jid, status='done')
    _server(monkeypatch)
    row = lambda: asyncio.run(svc.own_servers(store, store.profile(pid)))[0]  # noqa: E731
    assert row()['used'] and 'blog.example' in store.used_domains()
    svc.node_gone(store, pid, {'blog.example'}, 'u1')
    x = row()
    assert x['ready'] and not x['used'] and x['gone'] == 'blog.example' and 'blog.example' not in store.used_domains()
    assert not store.job(jid)['data'].get('removed')                          # сервер жив — уборка за ним следит


def test_all_nodes_before_reinstall_are_dropped(tmp_path, monkeypatch):
    import time
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'owner_tg_id': 5})
    ids = [store.add_job('b', pid, 0, {'domain': f'n{i}.example', 'ip': '192.0.2.7', 'server_id': 20}) for i in (1, 2)]
    _server(monkeypatch, reinstalled_at=time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime(time.time() + 60)))
    x = asyncio.run(svc.own_servers(store, store.profile(pid)))[0]
    assert x['stale']['domain'] == 'n2.example' and [o['domain'] for o in x['stale']['others']] == ['n1.example']
    monkeypatch.setattr(svc.engine, 'remove_node', lambda *a, **k: None)
    asyncio.run(svc.drop_stale(store, x['stale'], lambda t: None))
    assert all(store.job(i)['data']['removed'] for i in ids)
    assert asyncio.run(svc.own_servers(store, store.profile(pid)))[0]['stale'] is None


def test_ip_history(tmp_path):
    import time
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't'})
    now = time.time()
    for dom in ('a.example', 'b.example', 'c.example'):
        store.update_job(store.add_job('b', pid, 0, {'domain': dom, 'ip': '192.0.2.7'}), status='done')
    store.db.execute('UPDATE jobs SET created_at=?', (now - 86400,))
    store.block_open(pid, 'a.example', start=now - 80000, cause='ru_block', how='flow', ip='192.0.2.7')
    store.block_open(pid, 'b.example', start=now - 80000, cause='down')        # сервер лежал — не блокировка
    store.block_open(pid, 'c.example', start=now - 600, cause='ru_block')      # только что — судить рано
    r = svc.ip_history(store, [pid], '192.0.2.7')
    assert r['nodes'] == 3 and [b['domain'] for b in r['bad']] == ['a.example'] and r['bad'][0]['how'] == 'flow'
    assert svc.ip_history(store, [pid], '192.0.2.8') == {'nodes': 0, 'bad': []}
    assert svc.ip_history(store, [], '192.0.2.7') == {'nodes': 0, 'bad': []}


def test_bridge_remark_uses_exit_country():
    assert svc.bridge_remark({'name': 'Germany test', 'countryCode': 'DE'}) == '🇩🇪 Germany ⇄'
    assert svc.bridge_remark({'name': 'swe', 'country': 'se'}) == '🇸🇪 Sweden ⇄'
    assert svc.bridge_remark({'name': 'Somewhere', 'countryCode': 'XX'}) == 'Somewhere ⇄'


def test_web_servers_and_ipcheck(tmp_path, monkeypatch):
    import time

    from aiohttp.test_utils import TestClient, TestServer

    from bot import engine
    from bot.access import Access
    from bot.runner import Runner
    from bot.web import build_web
    from tests.test_tenant_guard import ADMIN, init_data
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'owner_tg_id': 5})
    now = time.time()
    for dom in ('gone.example', 'here.example'):
        store.update_job(store.add_job('b', pid, 0, {'domain': dom, 'ip': '89.125.1.7', 'server_id': 20}), status='done')
    store.db.execute('UPDATE jobs SET created_at=?', (now - 86400,))
    store.block_open(pid, 'here.example', start=now - 80000, cause='ru_block', how='flow')
    _server(monkeypatch, ip='89.125.1.7', reinstalled_at=time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime(now)))

    class P:
        def __init__(self, *a, **k):
            pass

        def templates(self):
            return []

        def balancer_templates(self):
            return set()

        def call(self, method, path, body=None):
            return [{'uuid': 'x', 'name': 'n', 'address': 'here.example'}] if path == '/api/nodes' else []
    monkeypatch.setattr(engine, 'Panel', P)
    runner = Runner(store, None, tmp_path / 'logs')

    async def ip_check(ip, **k):
        return {'blocked': False, 'ports': [22], 'checkers': 3, 'good': ['a', 'b'], 'bad': ['c']}
    runner.ip_check = ip_check

    async def go():
        client = TestClient(TestServer(build_web(store, runner, '42:TEST', {ADMIN}, access=Access(store, {ADMIN}), data_dir=tmp_path)))
        await client.start_server()
        try:
            hd = {'X-Init-Data': init_data(ADMIN)}
            sv = (await (await client.get(f'/api/profiles/{pid}/servers', headers=hd)).json())['servers'][0]
            assert sv['ready'] and sv['stale']['left'] == ['here.example']     # удалённую раньше ноду не вспоминаем
            for _ in range(2):                                                 # и свежий ответ, и из кэша
                r = await (await client.post('/api/ipcheck', json={'pid': pid, 'ip': '89.125.1.7'}, headers=hd)).json()
                assert r['blocked'] is False and r['part'] and (r['bad'], r['total']) == (1, 3)
                assert r['past']['nodes'] == 2 and r['past']['bad'][0]['domain'] == 'here.example' and 'VPN' in r['past']['bad'][0]['how']
        finally:
            await client.close()
    asyncio.run(go())
