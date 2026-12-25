"""Нода поставлена не ботом и записана по домену: форма входа показывает IP, тот же сервер — не переезд; отказ в соединении объяснён."""
import asyncio

from bot import engine
from bot.access import Access
from bot.runner import Runner
from bot.store import Store
from tests.test_tenant_guard import ADMIN, init_data

ERR = 'SSH: ssh: connect to host market.example.com port 22: Connection refused'


def test_domain_node_access(tmp_path, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    from bot import web
    store = Store(tmp_path / 'bot.db')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'base_domain': 'example.com'})
    jid = store.add_job('b', pid, 1, {'kind': 'upgrade', 'domain': 'market.example.com', 'ip': 'market.example.com', 'node_uuid': 'n1', 'name': 'Germany'})
    store.update_job(jid, status='failed', error=ERR)
    real = web.socket.getaddrinfo
    monkeypatch.setattr(web.socket, 'getaddrinfo', lambda h, *a, **k: [(2, 1, 6, '', ('95.85.233.86', 0))] if h == 'market.example.com' else real(h, *a, **k))
    monkeypatch.setattr(web.httpx, 'get', lambda *a, **k: type('R', (), {'text': '158.1.1.1\n'})())
    box, went = {'refuse': True}, []

    class R:
        def __init__(self, node, lf):
            went.append(node['ip'])

        def run(self, cmd, timeout=0):
            if box['refuse']:
                raise engine.StepError('ssh: connect to host 95.85.233.86 port 22: Connection refused')
            return 0, '0\n'
    monkeypatch.setattr(engine, 'Remote', R)
    runner = Runner(store, None, tmp_path / 'logs')
    started = []
    monkeypatch.setattr(runner, 'start', started.append)

    async def go():
        c = TestClient(TestServer(web.build_web(store, runner, '42:TEST', {ADMIN}, access=Access(store, {ADMIN}), data_dir=tmp_path)))
        await c.start_server()
        hd = {'X-Init-Data': init_data(ADMIN)}

        async def send(ip):
            r = await c.post(f'/api/jobs/{jid}/access', json={'ip': ip, 'user': 'root', 'port': 22, 'password': 'pw'}, headers=hd)
            return r.status, await r.json()
        a = (await (await c.get(f'/api/jobs/{jid}', headers=hd)).json())['access']
        assert a['ip'] == '95.85.233.86' and 'unban 158.1.1.1' in a['why']
        s, d = await send('95.85.233.86')
        assert s == 200 and not d['ok'] and 'fail2ban' in d['message'] and not started
        box['refuse'] = False
        for ip in ('market.example.com', '95.85.233.86'):
            store.update_job(jid, status='failed', error=ERR)
            s, d = await send(ip)
            assert s == 200 and d['ok'] and 'reip' not in d, d
        assert started == [jid, jid] and set(went) == {'95.85.233.86'}
        await c.close()
    asyncio.run(go())


def test_busy_node_knows_its_job(tmp_path, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    from bot import web
    store = Store(tmp_path / 'bot.db')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'base_domain': 'example.com'})
    jid = store.add_job('b', pid, 1, {'kind': 'upgrade', 'domain': 'Germany', 'ip': 'market.example.com', 'node_uuid': 'n1', 'name': 'Germany'})
    store.update_job(jid, status='deploying')
    nodes = [{'uuid': u, 'name': u, 'address': f'{u}.example.com', 'countryCode': 'DE', 'isConnected': True, 'isDisabled': False, 'usersOnline': 1, 'configProfile': {}} for u in ('n1', 'n2')]
    monkeypatch.setattr(engine.Panel, 'call', lambda self, m, path, *a, **k: nodes if path == '/api/nodes' else {'configProfiles': []} if path == '/api/config-profiles' else [])

    async def go():
        c = TestClient(TestServer(web.build_web(store, Runner(store, None, tmp_path / 'logs'), '42:TEST', {ADMIN}, access=Access(store, {ADMIN}), data_dir=tmp_path)))
        await c.start_server()
        r = await (await c.get(f'/api/profiles/{pid}/nodes?fresh=1', headers={'X-Init-Data': init_data(ADMIN)})).json()
        await c.close()
        return {n['uuid']: (n['busy'], n['busy_job']) for n in r['nodes']}
    assert asyncio.run(go()) == {'n1': (True, jid), 'n2': (False, None)}
