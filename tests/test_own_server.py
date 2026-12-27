"""Нода на своём сервере (другой хостер): задача без Bobr Cloud, вход по присланному SSH, хостер — сразу в статистике."""
import asyncio

from bot import engine, services as svc
from bot.access import Access
from bot.runner import Runner
from bot.store import Store
from tests.test_tenant_guard import ADMIN, init_data


def test_deploy_own_server(tmp_path, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    from bot.web import build_web
    store = Store(tmp_path / 'bot.db')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'base_domain': 'example.com'})
    calls = {'deploy': [], 'bcloud': 0}

    def deploy(node, prof, lf, log, stage):
        calls['deploy'].append(node)
        return 'готово'

    def no_bcloud(*a, **k):
        calls['bcloud'] += 1
        raise AssertionError('Bobr Cloud для своего сервера не нужен')
    runner = Runner(store, None, tmp_path / 'logs', deploy=deploy, bcloud_factory=no_bcloud)

    async def no_catalog(*a, **k):
        raise RuntimeError('Bobr Cloud не подключён')

    async def check(store_, p, doms, n, warns=None):
        return doms
    monkeypatch.setattr(svc, 'load_catalog', no_catalog)
    monkeypatch.setattr(svc, 'check_domains', check)
    real = engine.Panel.call
    monkeypatch.setattr(engine.Panel, 'call', lambda self, m, path, *x, **k: [{'uuid': 'h1'}, {'uuid': 'h2'}] if (m, path) == ('GET', '/api/hosts') else real(self, m, path, *x, **k))

    async def go():
        client = TestClient(TestServer(build_web(store, runner, '42:TEST', {ADMIN}, access=Access(store, {ADMIN}), data_dir=tmp_path)))
        await client.start_server()
        try:
            hd = {'X-Init-Data': init_data(ADMIN)}
            base = {'pid': pid, 'ip': '185.215.4.10', 'country': 'DE', 'hoster': 'Aeza', 'user': 'root', 'port': 2200,
                    'password': 'pw', 'domain': 'de1.example.com', 'squads': ['s1'], 'port_client': 8443}
            bad = [(await client.post('/api/deploy/own', json={**base, **x}, headers=hd)).status
                   for x in ({'ip': '10.0.0.1'}, {'country': 'Germany'}, {'password': ''}, {'squads': []})]
            store.set('ipinfo:185.215.4.10', '{"asn": "AS1", "holder": "AEZA-AS", "ts": 9999999999}')
            q = '/api/profiles/%d/ownsite?ip=%s&hoster=%s'
            assert await (await client.get(q % (pid, '185.215.4.10', 'Aeza'), headers=hd)).json() == {'must': '', 'said': ''}
            assert (await (await client.get(q % (pid, '', 'Astra VPS'), headers=hd)).json())['must'] == 'Astra'
            r = await client.post('/api/deploy/own', json={**base, 'own_site': True, 'host_order': ['h1', '#de', 'h2']}, headers=hd)
            assert await (await client.get(q % (pid, '185.215.4.11', 'AEZA'), headers=hd)).json() == {'must': '', 'said': '1'}    # тот же хостер
            assert store.get('ownsite:185.215.4.10') == '1'
            j = await r.json()
            for _ in range(100):
                if store.job(j['ids'][0])['status'] in ('done', 'failed'):
                    break
                await asyncio.sleep(0.05)
            return bad, r.status, j
        finally:
            await client.close()
    bad, status, j = asyncio.run(go())
    assert bad == [400, 400, 400, 400] and status == 200
    job = store.job(j['ids'][0])
    assert job['data']['place'] == {'after': 'h1', 'before': []}      # выбранное место в списке хостов не теряется
    d = job['data']
    assert job['status'] == 'done', job['error']
    assert d['own'] and d['ip'] == '185.215.4.10' and d['location'] == 'de' and d['flag'] == '🇩🇪' and 'Aeza' in d['spec']
    assert d['host']['port'] == 8443 and calls['bcloud'] == 0
    node = calls['deploy'][0]
    assert (node['ssh_user'], node['ssh_port'], node['ssh_password']) == ('root', 2200, 'pw')
    assert store.get(f'hoster:{pid}:de1.example.com') == 'Aeza'
    assert svc.node_ssh(store, runner, pid, 'u', '185.215.4.10')['port'] == 2200   # доступ — тот, с которым ставили


def test_server_free_after_delete(tmp_path, monkeypatch):
    """Ноду на своём сервере удалили: сервер и имя свободны, остатки на нём убираются; нода жива — отказ с именем."""
    from aiohttp.test_utils import TestClient, TestServer

    from bot import engine
    from bot.pcache import CACHE
    from bot.web import build_web
    store = Store(tmp_path / 'bot.db')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'base_domain': 'example.com'})
    ip, old = '185.215.4.10', {'uuid': 'u1', 'name': 'Старая', 'address': 'old.example.com'}
    nodes, cmds, deploys, dirty = [old], [], [], [True]

    def done(dom, server_id=None, uuid='u1', addr=ip):
        j = store.add_job('b', pid, 1, {'domain': dom, 'ip': addr, 'own': True, 'node_uuid': uuid, 'location': 'nl', **({'server_id': server_id} if server_id else {})})
        store.update_job(j, status='done')
        return j
    first = done('old.example.com')

    class R:
        def __init__(self, node, lf):
            pass

        def run(self, cmd, timeout=0):
            cmds.append(cmd)
            return 0, 'CONVERT_OK'
    monkeypatch.setattr(engine, 'Remote', R)

    async def no_catalog(*a, **k):
        raise RuntimeError

    async def check(store_, p, doms, n, warns=None, free=()):
        return doms
    monkeypatch.setattr(svc, 'load_catalog', no_catalog)
    monkeypatch.setattr(svc, 'check_domains', check)
    monkeypatch.setattr(engine.Panel, 'call', lambda self, m, path, *a, **k: list(nodes) if path == '/api/nodes' else [])
    monkeypatch.setattr(CACHE, 'peek', lambda prof, what: list(nodes) if what == 'nodes' else None)
    runner = Runner(store, None, tmp_path / 'logs', deploy=lambda n, *a: deploys.append(n) or 'готово')

    async def go():
        c = TestClient(TestServer(build_web(store, runner, '42:TEST', {ADMIN}, access=Access(store, {ADMIN}), data_dir=tmp_path)))
        await c.start_server()
        hd = {'X-Init-Data': init_data(ADMIN)}

        async def put(**x):
            r = await c.post('/api/deploy/own', json={'pid': pid, 'ip': ip, 'country': 'NL', 'password': 'pw', 'domain': 'sun.example.com', 'squads': ['s1'], **x}, headers=hd)
            return r.status, await r.json()
        s, d = await put()
        assert s == 400 and 'уже стоит нода «Старая»' in d['detail'] and not store.job(first)['data'].get('removed')
        nodes.clear()                                                      # удалили раньше, запись у бота осталась
        s, d = await put(squads=[])
        assert s == 400 and not store.job(first)['data'].get('removed')     # ошибка в форме — ничего не меняем
        s, d = await put()
        assert s == 200, d
        for _ in range(100):
            if store.job(d['ids'][0])['status'] in ('done', 'failed'):
                break
            await asyncio.sleep(.05)
        j = store.job(d['ids'][0])
        assert j['status'] == 'done', j['error']
        assert store.job(first)['data']['removed'] and deploys[0]['ip'] == ip
        assert 'if [ ! -d /opt/remnanode ]' in cmds[0] and 'docker rm -f remnanode' in cmds[0]
        # на сервере нода другой группы — её установка стёрла бы
        done('x1.example.com', None, 'u8', '185.215.4.88')
        other = store.save_profile({'name': 'g2', 'panel_url': 'https://p2', 'panel_token': 't', 'base_domain': 'example.org'})
        oj = store.add_job('b', other, 1, {'domain': 'x.example.org', 'ip': '185.215.4.88', 'own': True, 'node_uuid': 'u9'})
        store.update_job(oj, status='done')
        s, d = await put(ip='185.215.4.88')
        assert s == 400 and 'другой группы' in d['detail']
        # сервер из Bobr Cloud так не занимаем
        done('bc.example.com', 77, 'u7', '185.215.4.77')
        s, d = await put(ip='185.215.4.77')
        assert s == 400 and 'Уже купленные' in d['detail']
        # новая нода удаляется через бота — запись снимается сразу
        nodes.append({'uuid': 'u2', 'name': 'Sun', 'address': 'sun.example.com'})
        monkeypatch.setattr(engine, 'remove_node', lambda *a, **k: {'nodes': 1, 'hosts': 1, 'dns': 1})
        r = await c.delete(f'/api/profiles/{pid}/nodes/u2', headers=hd)
        assert r.status == 200, await r.text()
        assert ip not in {x.get('ip') for x in svc.bot_jobs_by_ip(store, pid).values()}
        await c.close()
    asyncio.run(go())
