"""Дополнения у нод без Nuvrion: «только XHTTP» и «только Hysteria2» — поставить, убрать, не сломав саму ноду."""
import asyncio
import copy
import json
import subprocess

import pytest

from bot import engine, xenc
from bot import runner as rn
from bot.store import Store


class Panel(engine.Panel):
    """Панель с памятью: профили, нода, хосты, сквады."""

    def __init__(self, name, cfg, hosts):
        self.n = 0
        self.profiles = []
        p = self.add(name, cfg)
        by = {i['tag']: i['uuid'] for i in p['inbounds']}
        self.node = {'uuid': 'n1', 'name': 'barn', 'address': 'barn.ex.com', 'isConnected': True,
                     'configProfile': {'activeConfigProfileUuid': p['uuid'], 'activeInbounds': list(by.values())}}
        self.hosts = [{'uuid': f'h{k}', 'remark': a, 'address': a, 'port': port, 'inbound': {'configProfileUuid': p['uuid'], 'configProfileInboundUuid': by[t]}}
                      for k, (a, port, t) in enumerate(hosts)]
        self.squad = {'uuid': 's', 'name': 'S', 'inbounds': [{'uuid': u} for u in by.values()]}

    def add(self, name, cfg):
        self.n += 1
        p = {'uuid': f'p{self.n}', 'name': name, 'config': copy.deepcopy(cfg),
             'inbounds': [{'uuid': f'i{self.n}-{k}', 'tag': i['tag'], 'port': i['port']} for k, i in enumerate(cfg['inbounds'])]}
        self.profiles.append(p)
        return p

    def call(self, m, path, body=None):
        if m == 'GET':
            return copy.deepcopy({'/api/nodes': [self.node], '/api/hosts': self.hosts, '/api/config-profiles': {'configProfiles': self.profiles},
                                  '/api/internal-squads': {'internalSquads': [self.squad]}}.get(path, {}))
        if (m, path) == ('POST', '/api/config-profiles'):
            return copy.deepcopy(self.add(body['name'], body['config']))
        if (m, path) == ('POST', '/api/hosts'):
            self.hosts.append({'uuid': f'h{len(self.hosts) + 10}', **body})
        if (m, path) == ('PATCH', '/api/hosts'):
            next(h for h in self.hosts if h['uuid'] == body['uuid']).update(body)
        if (m, path) == ('PATCH', '/api/nodes'):
            self.node.update(body)
        if (m, path) == ('PATCH', '/api/internal-squads'):
            self.squad['inbounds'] = [{'uuid': u} for u in body['inbounds']]
        if m == 'DELETE':
            self.hosts = [h for h in self.hosts if not path.endswith('/' + h['uuid'])]
        return {}

    def live(self):
        return next(p for p in self.profiles if p['uuid'] == self.node['configProfile']['activeConfigProfileUuid'])


class Remote:
    n = {'ip': '203.0.113.9'}


@pytest.fixture
def env(monkeypatch):
    seen = {'cf': [], 'xray': []}

    class CF:
        def __init__(self, t): pass
        def upsert_a(self, d, ip, log, proxied=False): seen['cf'].append(('set', d))
        def delete_a(self, d, ip, log): seen['cf'].append(('del', d))
        def xhttp_rules(self, d, port, log, add=True): return True
    monkeypatch.setattr(engine, 'Cloudflare', CF)
    monkeypatch.setattr(engine, 'Remote', lambda *a: Remote())
    monkeypatch.setattr(engine, 'wait_ssh', lambda *a, **k: None)
    monkeypatch.setattr(engine, 'add_keys', lambda *a, **k: None)
    monkeypatch.setattr(engine, 'install_psiphon', lambda *a: {'address': '127.0.0.1', 'port': 1080})
    monkeypatch.setattr(engine, 'install_warp', lambda *a: None)
    monkeypatch.setattr(engine, 'open_udp_port', lambda r, p, log: p)
    monkeypatch.setattr(engine, 'open_xhttp_port', lambda r, p, log: p)
    monkeypatch.setattr(engine, 'setup_hop', lambda *a: None)
    monkeypatch.setattr(xenc, 'ensure_cert', lambda r, d, log: d)
    monkeypatch.setattr(engine, 'resolve_many', lambda names, timeout=3: {n: set() for n in names})
    monkeypatch.setattr(engine, 'xray_problem', lambda r, port, log, tries=0, every=0, udp=False: seen['xray'].append((port, udp)) or '')
    return seen


def update(panel, monkeypatch, **kw):
    monkeypatch.setattr(engine, 'Panel', lambda *a, **k: panel)
    log = []
    node = {'node_uuid': 'n1', 'ip': '203.0.113.9', 'domains': ['barn.ex.com'], **kw}
    assert engine.update_node(node, {'panel_url': 'x', 'panel_token': 't', 'cf_token': 'c'}, None, log.append, lambda s: None, 1, 0) == 'готово'
    return log


def xe():
    cfg = xenc.profile_config('barn', 'shop.example.com', 'PRIV', 'abcd', engine.vless_decryption(), cdn=True)
    d, c = xenc.tags('barn')
    return Panel('XE barn', cfg, [('barn.ex.com', 443, d), ('cdn-barn.ex.com', 443, c)])


def test_xhttp_node_gets_all_extras_and_back(env, monkeypatch):
    p = xe()
    before = json.dumps(p.live()['config'], sort_keys=True)
    update(p, monkeypatch, psiphon={'domains': 'geosite:openai'}, warp={'domains': 'geosite:tiktok'}, hy2={'port': 443, 'hop': True})
    cfg = p.live()['config']
    assert {'psiphon', 'warp', 'hy2'} <= engine.features_of(cfg)
    hy = next(i for i in cfg['inbounds'] if i['tag'].startswith('HY2-'))
    assert hy['streamSettings']['tlsSettings']['certificates'][0]['certificateFile'] == '/etc/letsencrypt/live/barn.ex.com/fullchain.pem'
    ups = {i['uuid'] for i in p.live()['inbounds']}
    assert set(p.node['configProfile']['activeInbounds']) == ups and ups <= {x['uuid'] for x in p.squad['inbounds']}
    assert {h['address'] for h in p.hosts} == {'barn.ex.com', 'cdn-barn.ex.com'} and len(p.hosts) == 3   # +хост Hysteria2 на том же домене
    assert all(h['inbound']['configProfileInboundUuid'] in ups for h in p.hosts)
    assert env['xray'][0] == (443, False)
    # убрать дополнения: нода — в своём профиле, её вход через CDN и A-запись на месте
    update(p, monkeypatch, rollback=True)
    assert p.live()['name'] == 'XE barn' and json.dumps(p.live()['config'], sort_keys=True) == before
    assert sorted(h['address'] for h in p.hosts) == ['barn.ex.com', 'cdn-barn.ex.com']
    assert ('del', 'cdn-barn.ex.com') not in env['cf']


def test_hy2_node_extras_and_back(env, monkeypatch):
    cfg = xenc.hy2_profile('barn', 'barn.ex.com', 'salt')
    p = Panel('HY barn', cfg, [('barn.ex.com', 443, cfg['inbounds'][0]['tag'])])
    update(p, monkeypatch, warp={'domains': 'geosite:tiktok'}, xhttp={'port': 2083, 'mode': 'both'}, hy2={'port': 443, 'hop': True})
    live = p.live()['config']
    assert {'warp', 'xhttp', 'hy2'} <= engine.features_of(live) and engine.hy2_of(live)['obfs'] == 'salt'
    assert env['xray'][0] == (443, True)       # живость такой ноды — по UDP
    assert {h['address'] for h in p.hosts} == {'barn.ex.com', 'cdn-barn.ex.com'}
    update(p, monkeypatch, rollback=True)
    assert p.live()['name'] == 'HY barn' and [h['address'] for h in p.hosts] == ['barn.ex.com']


def test_cert_command_is_valid_and_only_for_own_nodes():
    assert subprocess.run(['bash', '-n', '-c', xenc.le_cmd('barn.ex.com', 'a@b.c')]).returncode == 0
    ran = []

    class R:
        def __init__(self, *o): self.o = list(o)
        def run(self, cmd, t=0): ran.append(cmd); return 0, self.o.pop(0)
    assert xenc.ensure_cert(R(''), 'barn.ex.com', print) == ''                 # Nuvrion: сертификат уже в профиле
    assert xenc.ensure_cert(R('XE_MINE', 'XE_CERT'), 'barn.ex.com', print) == 'barn.ex.com'
    with pytest.raises(engine.StepError, match='порт 80'):
        xenc.ensure_cert(R('XE_MINE', 'XE_LEFAIL\nTimeout'), 'barn.ex.com', print)


def test_runner_adds_extras_after_install(tmp_path):
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't'})
    r = rn.Runner(store, None, tmp_path)
    got = []
    r.update_node = lambda node, prof, lf, log, stage: got.append(node)
    d = {'installer': 'xenc', 'name': 'barn', 'ip': '203.0.113.9', 'domain': 'barn.ex.com', 'warp': {'domains': 'x'}}
    jid = store.add_job('b', pid, 1, d)
    node = {'panel_uuid': 'n1', 'ssh_user': 'root', 'ssh_password': 'p', 'known_hosts': 'kh'}
    go = lambda: asyncio.run(r._own_extras(jid, d, node, {}, None, print, lambda s: None))  # noqa: E731
    go()
    assert got[0]['node_uuid'] == 'n1' and got[0]['ssh_password'] == 'p' and got[0]['warp'] and got[0]['domains'] == ['barn.ex.com']
    assert store.job(jid)['data']['node_uuid'] == 'n1'

    def bad(*a):
        raise engine.StepError('WARP не встал')
    r.update_node = bad
    with pytest.raises(rn.Fail, match='нода стоит и работает.*WARP не встал'):
        go()
