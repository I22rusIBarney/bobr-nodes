"""Несколько входов: дополнительные IPv4 сервера — по хосту на каждый, в балансировщике."""
import uuid as _uuid

import pytest

from bot import engine


# ── сервер: поиск, подъём и проверка адресов ──

class R:
    def __init__(self, have, add_ok=True, save_ok=True, port=22):
        self.have, self.add_ok, self.save_ok, self.cmds = list(have), add_ok, save_ok, []
        self.n = {'ssh_port': port}

    def run(self, cmd, timeout=120):
        self.cmds.append(cmd)
        if cmd.startswith('ip -4 -o addr'):
            return 0, '\n'.join(self.have) + '\n10.0.0.5\n'
        if 'ip addr add' in cmd:
            return 0, 'IP_ADDED\n' if self.add_ok else ''
        if 'base64 -d' in cmd:
            return 0, 'IP_SAVED\n' if self.save_ok else ''
        return 0, ''


KEYS = {'1.1.1.10': {'ssh-ed25519 AAAmine'}, '1.1.1.11': {'ssh-ed25519 AAAmine'}, '2.2.2.20': {'ssh-ed25519 AAAmine'},
        '3.3.3.30': {'ssh-ed25519 AAAother'}}


def keys(ip, port):
    return KEYS.get(ip, set())


def test_auto_finds_second_ip_on_server():
    r, logs = R(['1.1.1.10', '1.1.1.11']), []
    assert engine.entry_ips(r, '1.1.1.10', [], True, logs.append, keys) == ['1.1.1.11']
    assert not any('ip addr add' in c for c in r.cmds)  # адрес уже на сервере — ничего не добавляем
    save = next(c for c in r.cmds if 'base64 -d' in c)  # но UDP на нём заворачиваем в основной адрес
    assert engine.ENTRY_NAT_FILE in save and engine.ENTRY_IPS_FILE not in save
    assert '-d 1.1.1.11 -p udp -j REDIRECT' in save
    assert engine.server_ipv4(r) == ['1.1.1.10', '1.1.1.11']  # внутренний 10.0.0.5 не в счёт


def test_entry_script_redirects_udp():
    sh = engine._ENTRY_SH
    assert 'ip addr replace' in sh and '-p udp -j REDIRECT' in sh and '-A PREROUTING' in sh  # после правил смены портов


def test_hoster_ip_brought_up_and_saved():
    r, logs = R(['1.1.1.10']), []
    assert engine.entry_ips(r, '1.1.1.10', ['2.2.2.20'], False, logs.append, keys) == ['2.2.2.20']
    assert any('ip addr add 2.2.2.20/32' in c for c in r.cmds)
    assert any(engine.ENTRY_IPS_FILE in c and 'systemctl enable' in c for c in r.cmds)


def test_unreachable_ip_rolled_back():
    r, logs = R(['1.1.1.10']), []
    assert engine.entry_ips(r, '1.1.1.10', ['4.4.4.40'], False, logs.append, keys) == []
    assert any('ip addr del 4.4.4.40/32' in c for c in r.cmds)
    assert not any('base64 -d' in c for c in r.cmds)
    assert any('не довёл' in t for t in logs)


def test_other_server_rejected():
    r, logs = R(['1.1.1.10']), []
    assert engine.entry_ips(r, '1.1.1.10', ['3.3.3.30'], False, logs.append, keys) == []
    assert any('другой сервер' in t for t in logs)


def test_single_ip_server():
    logs = []
    assert engine.entry_ips(R(['1.1.1.10']), '1.1.1.10', [], True, logs.append, keys) == []
    assert any('нет' in t for t in logs)


# ── панель ──

class FakePanel(engine.Panel):
    def __init__(self, hosts, profiles, templates=()):
        self.hosts, self.profiles, self.tpls = hosts, profiles, list(templates)
        self.nodes = [{'uuid': 'node-1', 'name': 'de1', 'address': 'de1.example.com', 'activePluginUuid': 'p',
                       'configProfile': {'activeConfigProfileUuid': 'prof-1', 'activeInbounds': ['in-main']}}]

    def call(self, method, path, body=None):
        path = path.split('?')[0]
        if path == '/api/config-profiles':
            return {'configProfiles': self.profiles}
        if path == '/api/subscription-templates' and method == 'GET':
            return {'templates': self.tpls}
        if path == '/api/subscription-templates' and method == 'POST':
            t = {**body, 'uuid': 'tpl-' + body['name'], 'templateJson': None}
            self.tpls.append(t)
            return t
        if path == '/api/subscription-templates' and method == 'PATCH':
            t = next(t for t in self.tpls if t['uuid'] == body['uuid'])
            t.update(body)
            return t
        if path.startswith('/api/subscription-templates/'):
            return next(t for t in self.tpls if t['uuid'] == path.rsplit('/', 1)[1])
        if path == '/api/hosts' and method == 'GET':
            return [dict(h) for h in self.hosts]
        if path == '/api/hosts' and method == 'POST':
            h = {**body, 'uuid': str(_uuid.uuid4()), 'viewPosition': 100 + len(self.hosts)}
            self.hosts.append(h)
            return h
        if path == '/api/hosts' and method == 'PATCH':
            next(h for h in self.hosts if h['uuid'] == body['uuid']).update(body)
            return {}
        if path == '/api/hosts/actions/reorder':
            for x in body['hosts']:
                next(h for h in self.hosts if h['uuid'] == x['uuid'])['viewPosition'] = x['viewPosition']
            return {}
        if path == '/api/nodes' and method == 'GET':
            return self.nodes
        if path == '/api/nodes':
            return {}
        if path.startswith('/api/internal-squads/'):
            return {'name': 'Default', 'inbounds': [{'uuid': 'in-main'}]}
        raise AssertionError((method, path))


PROFILES = [{'uuid': 'prof-1', 'name': 'Vision', 'inbounds': [{'uuid': 'in-main', 'tag': 'Vision-NV', 'port': 443},
                                                               {'uuid': 'in-xh', 'tag': 'XHTTP-Vision-NV', 'port': 2083}]}]
BAL_BASE = {'remnawave': {'injectHosts': [{'selector': {'type': 'tagRegex', 'pattern': '^NORMAL$'}, 'tagPrefix': 'normal'}]},
            'routing': {'balancers': [{'tag': 'auto', 'selector': ['normal']}]}}


def main_host(**kw):
    return {'uuid': 'h-main', 'remark': '🇩🇪 Germany 1', 'address': 'de1.example.com', 'port': 443, 'sni': 'de1.example.com',
            'securityLayer': 'TLS', 'fingerprint': 'chrome', 'viewPosition': 10,
            'inbound': {'configProfileUuid': 'prof-1', 'configProfileInboundUuid': 'in-main'}, **kw}


def xhttp_host():  # запасной XHTTP напрямую — тоже на домене ноды, но его не копируем
    return {'uuid': 'h-xh', 'remark': 'de1 XHTTP', 'address': 'de1.example.com', 'port': 2083, 'viewPosition': 20,
            'inbound': {'configProfileUuid': 'prof-1', 'configProfileInboundUuid': 'in-xh'}}


def test_existing_node_with_tags_copies_them():
    p = FakePanel([main_host(tags=['DE', 'NORMAL'], isHidden=True), xhttp_host()], PROFILES)
    made = p.add_entries(p.nodes[0], list(p.hosts), 'de1.example.com', ['1.1.1.11'], {}, print)
    assert len(made) == 1
    e = next(h for h in p.hosts if h['uuid'] == made[0])
    assert e['address'] == '1.1.1.11' and e['sni'] == 'de1.example.com' and e['port'] == 443
    assert e['tags'] == ['DE', 'NORMAL'] and e['isHidden'] is True and e['remark'] == '🇩🇪 Germany 1 · 2'
    assert e['inbound']['configProfileInboundUuid'] == 'in-main'
    # повтор ничего не дублирует
    assert p.add_entries(p.nodes[0], list(p.hosts), 'de1.example.com', ['1.1.1.11'], {}, print) == []


def test_untagged_node_needs_balancer_choice():
    p = FakePanel([main_host()], PROFILES)
    with pytest.raises(engine.StepError, match='балансировщик'):
        p.add_entries(p.nodes[0], list(p.hosts), 'de1.example.com', ['1.1.1.11'], {}, print)


def test_country_balancer_wraps_main_and_entries():
    p = FakePanel([main_host(), xhttp_host()], PROFILES,
                  [{'uuid': 'tpl-n', 'name': 'Normal', 'templateType': 'XRAY_JSON', 'templateJson': BAL_BASE}])
    want = {'host': {'mode': 'balancer', 'hidden': True, 'tags': ['DE', 'NORMAL'],
                     'balancer': {'tag': 'DE', 'remark': '🇩🇪 Germany', 'template': None}}}
    made = p.add_entries(p.nodes[0], list(p.hosts), 'de1.example.com', ['1.1.1.11', '2.2.2.20'], want, print)
    main = next(h for h in p.hosts if h['uuid'] == 'h-main')
    assert main['isHidden'] is True and main['tags'] == ['DE', 'NORMAL']
    entries = [h for h in p.hosts if h['address'] in ('1.1.1.11', '2.2.2.20')]
    assert len(entries) == 2 and all(h['isHidden'] and h['tags'] == ['DE', 'NORMAL'] for h in entries)
    bal = [h for h in p.hosts if h.get('xrayJsonTemplateUuid') == 'tpl-Balancer_de']
    assert len(bal) == 1 and not bal[0].get('isHidden') and bal[0]['remark'] == '🇩🇪 Germany'
    assert len(made) == 3
    assert engine.balancer_tag_of(next(t for t in p.tpls if t['uuid'] == 'tpl-Balancer_de')['templateJson']) == 'DE'
    # новые хосты — сразу под основным, XHTTP-хост не скопирован
    order = [h['uuid'] for h in sorted(p.hosts, key=lambda h: h['viewPosition'])]
    assert order.index('h-main') < order.index(entries[0]['uuid']) < order.index('h-xh')
    assert not any(h['address'] in ('1.1.1.11', '2.2.2.20') and h['port'] == 2083 for h in p.hosts)


def test_new_node_attach_makes_entry_hosts():
    p = FakePanel([], PROFILES)
    node = {'name': 'de1', 'domain': 'de1.example.com', 'ip': '1.1.1.10', 'remark': '🇩🇪 Germany 1', 'own_uuids': ['node-1'],
            'host': {'mode': 'normal', 'hidden': False, 'tags': ['NORMAL']}, 'entry_ips': ['1.1.1.11']}
    p.attach(node, PROFILES[0], [PROFILES[0]['inbounds'][0]], [], 2222, print)
    by = {h['address']: h for h in p.hosts}
    assert set(by) == {'de1.example.com', '1.1.1.11'}
    assert by['1.1.1.11']['sni'] == 'de1.example.com' and by['1.1.1.11']['tags'] == ['NORMAL']
    assert by['1.1.1.11']['remark'] == '🇩🇪 Germany 1 · 2'


def test_entry_hosts_removed_with_node():
    hosts = [{'uuid': 'a', 'address': 'de1.example.com'}, {'uuid': 'b', 'address': '1.1.1.11'},
             {'uuid': 'c', 'address': '9.9.9.9', 'sni': 'de1.example.com'}]  # вход через Россию — не наш адрес
    gone = [{'uuid': 'node-1', 'address': 'de1.example.com'}]
    got = engine.hosts_to_remove(hosts, gone, gone, '1.1.1.10', 'de1.example.com', ['1.1.1.11'])
    assert [h['uuid'] for h in got] == ['a', 'b']


# ── установка на свой сервер: проверки и что уходит в задачу ──

def test_deploy_own_with_entries(tmp_path, monkeypatch):
    import asyncio

    from aiohttp.test_utils import TestClient, TestServer

    from bot import services as svc
    from bot.access import Access
    from bot.runner import Runner
    from bot.store import Store
    from bot.web import build_web
    from tests.test_tenant_guard import ADMIN, init_data
    store = Store(tmp_path / 'bot.db')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'base_domain': 'example.com'})
    seen = []

    def deploy(node, prof, lf, log, stage):
        seen.append(node)
        node['panel_uuid'], node['entry_ips'] = 'node-1', ['185.215.4.11']
        return 'готово'
    runner = Runner(store, None, tmp_path / 'logs', deploy=deploy)

    async def no_catalog(*a, **k):
        raise RuntimeError('нет')

    async def check(store_, p, doms, n, warns=None):
        return doms
    monkeypatch.setattr(svc, 'load_catalog', no_catalog)
    monkeypatch.setattr(svc, 'check_domains', check)

    async def go():
        client = TestClient(TestServer(build_web(store, runner, '42:TEST', {ADMIN}, access=Access(store, {ADMIN}), data_dir=tmp_path)))
        await client.start_server()
        try:
            hd = {'X-Init-Data': init_data(ADMIN)}
            base = {'pid': pid, 'ip': '185.215.4.10', 'country': 'DE', 'user': 'root', 'password': 'pw',
                    'domain': 'de1.example.com', 'squads': ['s1'], 'host_mode': 'balancer',
                    'entries': {'auto': True, 'ips': '185.215.4.12'}}
            bad = []
            for x in ({'host_mode': 'simple'}, {'entries': {'ips': ['10.0.0.2']}}, {'entries': {'ips': ['185.215.4.10']}}):
                r = await client.post('/api/deploy/own', json={**base, **x}, headers=hd)
                bad.append((r.status, (await r.json()).get('detail', '')))
            r = await client.post('/api/deploy/own', json=base, headers=hd)
            j = await r.json()
            for _ in range(100):
                if store.job(j['ids'][0])['status'] in ('done', 'failed'):
                    break
                await asyncio.sleep(0.05)
            return bad, r.status, j
        finally:
            await client.close()
    bad, status, j = asyncio.run(go())
    assert [s for s, _ in bad] == [400, 400, 400] and 'балансировщик' in bad[0][1]
    assert status == 200, j
    assert seen[0]['host']['entries'] == {'auto': True, 'ips': ['185.215.4.12']}
    assert seen[0]['host']['mode'] == 'balancer'
    assert store.job(j['ids'][0])['data']['entry_ips'] == ['185.215.4.11']
    assert store.entry_ips(pid, 'node-1') == ['185.215.4.11']


def test_update_node_adds_entries(monkeypatch):
    p = FakePanel([main_host(tags=['DE', 'NORMAL'], isHidden=True)], PROFILES)
    monkeypatch.setattr(engine, 'Panel', lambda *a, **k: p)
    monkeypatch.setattr(engine, 'Remote', lambda node, lf: R(['1.1.1.10', '1.1.1.11']))
    monkeypatch.setattr(engine, 'wait_ssh', lambda r, log: None)
    monkeypatch.setattr(engine, 'host_keys', keys)
    monkeypatch.setattr(engine.entry_ips, '__defaults__', ((), True, print, keys))
    node = {'node_uuid': 'node-1', 'name': 'de1', 'ip': '1.1.1.10', 'domains': ['de1.example.com'],
            'entries': {'auto': True, 'ips': [], 'host': None}, 'entry_ips': []}
    stages = []
    prof = {'panel_url': 'x', 'panel_token': 't'}
    assert engine.update_node(node, prof, None, print, stages.append) == 'готово'
    assert stages == ['ssh', 'extras', 'panel']
    assert node['entry_ips'] == ['1.1.1.11']
    assert [h['address'] for h in p.hosts] == ['de1.example.com', '1.1.1.11']


# ── свой домен и SNI у каждого входа ──

class CF:
    def __init__(self, recs=None):
        self.recs, self.upserts = dict(recs or {}), []

    def records(self, name):
        return self.recs.get(name, [])

    def upsert_a(self, name, ip, log):
        self.upserts.append((name, ip))
        self.recs[name] = [{'type': 'A', 'content': ip}]


class RC(R):
    def __init__(self, reply):
        super().__init__([])
        self.reply = reply

    def run(self, cmd, timeout=120):
        self.cmds.append(cmd)
        return 0, self.reply


def test_entry_domains_records_and_cert(monkeypatch):
    monkeypatch.setattr(engine, 'wait_dns', lambda *a, **k: None)
    cf = CF({'de1-3.example.com': [{'type': 'A', 'content': '5.5.5.5'}]})  # имя занято чужим адресом
    r, logs = RC('CERT_OK\n'), []
    doms, renewed = engine.entry_domains(r, 'de1.example.com', ['1.1.1.11', '1.1.1.12'], cf, logs.append)
    assert doms == {'1.1.1.11': 'de1-2.example.com'} and renewed
    assert cf.upserts == [('de1-2.example.com', '1.1.1.11')]
    assert '--expand' in r.cmds[0] and 'de1-2.example.com' in r.cmds[0] and 'de1-3' not in r.cmds[0]
    assert any('5.5.5.5' in t for t in logs)


def test_entry_domains_cert_fails_keeps_main_sni(monkeypatch):
    monkeypatch.setattr(engine, 'wait_dns', lambda *a, **k: None)
    logs = []
    assert engine.entry_domains(RC('CERT_AUTH manual\n'), 'de1.example.com', ['1.1.1.11'], CF(), logs.append) == ({}, False)
    assert any('manual' in t for t in logs)
    assert engine.entry_domains(RC('CERT_HAVE\n'), 'de1.example.com', ['1.1.1.11'], CF(), print) == ({'1.1.1.11': 'de1-2.example.com'}, False)


def test_add_entries_own_sni_new_and_existing():
    p = FakePanel([main_host(tags=['NORMAL']),
                   {**main_host(tags=['NORMAL']), 'uuid': 'h-e2', 'address': '1.1.1.11', 'remark': 'Germany 1 · 2'}], PROFILES)
    doms = {'1.1.1.11': 'de1-2.example.com', '1.1.1.12': 'de1-3.example.com'}
    p.add_entries(p.nodes[0], list(p.hosts), 'de1.example.com', ['1.1.1.11', '1.1.1.12'], {'domains': doms}, print)
    by = {h['address']: h for h in p.hosts}
    assert by['1.1.1.11']['sni'] == 'de1-2.example.com' and by['1.1.1.11']['uuid'] == 'h-e2'  # прежний хост — новый SNI
    assert by['1.1.1.12']['sni'] == 'de1-3.example.com' and by['de1.example.com']['sni'] == 'de1.example.com'


def test_remove_node_drops_entry_dns(monkeypatch):
    p = FakePanel([main_host(), {**main_host(), 'uuid': 'h-e2', 'address': '1.1.1.11', 'sni': 'de1-2.example.com'}], PROFILES)
    deleted, gone = [], []
    p.call = (lambda orig: lambda m, path, body=None: gone.append(path) if m == 'DELETE' else orig(m, path, body))(p.call)

    class CFD:
        def __init__(self, t):
            pass

        def delete_a(self, name, ip, log):
            deleted.append((name, ip))
            return 1

        def drop_name(self, name, ips, log):
            if name.startswith('cdn-'):
                return 0
            deleted.append((name, '1.1.1.10' if '1.1.1.10' in ips else ''))
            return 1
    monkeypatch.setattr(engine, 'Panel', lambda *a, **k: p)
    monkeypatch.setattr(engine, 'Cloudflare', CFD)
    res = engine.remove_node({'panel_url': 'x', 'panel_token': 't', 'cf_token': 'c'}, '1.1.1.10', 'de1.example.com',
                             print, 'node-1', (), ['1.1.1.11'])
    assert res['hosts'] == 2 and res['dns'] == 2
    assert deleted == [('de1.example.com', '1.1.1.10'), ('de1-2.example.com', '1.1.1.11')]
