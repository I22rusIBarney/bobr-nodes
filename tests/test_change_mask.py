"""Смена сайта для REALITY без переустановки: ключи прежние, старое имя — вторым, не заработало — откат."""
import asyncio
import copy
import subprocess

import pytest

from bot import donor, engine, xenc
from bot.access import Access
from bot.runner import Runner
from bot.store import Store
from tests.test_tenant_guard import ADMIN, init_data

NODE = {'ip': '1.1.1.1', 'domain': 'sun.example.com'}


class P:
    def __init__(self, sni='studio.isgood.host', dest='', nodes=1):
        cfg = xenc.profile_config('sun', sni, 'PRIV', 'abcd', 'none', cdn=True, paths=('/a', '/b'), dest=dest)
        self.pr = {'uuid': 'cp', 'name': 'XE sun', 'config': cfg, 'inbounds': [{'tag': 'XRE-sun', 'uuid': 'in1'}]}
        self.nodes = [{'uuid': f'n{i}', 'name': 'sun', 'address': 'sun.example.com', 'configProfile': {'activeConfigProfileUuid': 'cp'}} for i in range(nodes)]
        self.hosts = [{'uuid': 'h1', 'sni': '', 'inbound': {'configProfileInboundUuid': 'in1'}}, {'uuid': 'h2', 'sni': sni, 'inbound': {'configProfileInboundUuid': 'in1'}},
                      {'uuid': 'h3', 'sni': sni, 'inbound': {'configProfileInboundUuid': 'other'}}]
        self.sent = []

    def call(self, method, path, body=None):
        if method == 'PATCH':
            self.sent.append((path, copy.deepcopy(body)))
            if path == '/api/config-profiles':
                self.pr['config'] = copy.deepcopy(body['config'])
            return {}
        return copy.deepcopy({'/api/nodes': self.nodes, '/api/config-profiles': {'configProfiles': [self.pr]}, '/api/hosts': self.hosts}[path])

    @property
    def rs(self):
        return xenc.reality_in(self.pr)['streamSettings']['realitySettings']


class R:
    def __init__(self, ok=True, fit='FIT 200 2\nFIT_X25519\n'):
        self.ok, self.fit, self.cmds = ok, fit, []

    def run(self, cmd, timeout=0):
        self.cmds.append(cmd)
        return 0, self.fit if 'FIT' in cmd else 'MASK_OK 200' if self.ok else 'MASK_BAD'


def change(p, r, **kw):
    said = []
    return xenc.change_mask(p, 'n0', r, NODE, {}, said.append, **kw), said


@pytest.fixture
def found(monkeypatch):
    box = {'d': {'name': 'shop.nl', 'solid': True, 'about': ''}, 'self': True}

    def find(r, ip, log, skip=(), own=(), **k):
        box['skip'] = skip
        return box['d']
    monkeypatch.setattr(donor, 'find', find)
    monkeypatch.setattr(xenc, 'self_site', lambda *a: box['self'])
    return box


def test_new_neighbour_keeps_keys_and_old_name(found):
    p = P()
    res, said = change(p, R())
    assert p.rs['serverNames'] == ['shop.nl', 'studio.isgood.host'] and p.rs['dest'] == 'shop.nl:443'
    assert p.rs['privateKey'] == 'PRIV' and p.rs['shortIds'] == ['abcd'] and res['donor'] == 'shop.nl' and not res['own'] and res['old_ok']
    assert [b for path, b in p.sent if path == '/api/hosts'] == [{'uuid': 'h2', 'sni': 'shop.nl'}]   # только вписанное вручную у этой ноды
    assert 'studio.isgood.host' not in found['skip'] and 'Прежние подписки' in said[-1]


def test_weak_neighbour_gives_own_site_and_button(found):
    found['d'] = {'name': 'studio.isgood.host', 'solid': False, 'about': ''}
    p = P()
    res, _ = change(p, R())
    assert p.rs['serverNames'][0] == 'sun.example.com' and p.rs['dest'] == '127.0.0.1:8443' and res['own']
    assert xenc.mask_now(p.pr) == {'mode': 'reality', 'donor': 'sun.example.com', 'own': True}
    found['self'] = False
    with pytest.raises(engine.StepError, match='осталась с прежним'):
        change(P(), R(), mode='own')


def test_rollback_and_same(found):
    p = P()
    before = copy.deepcopy(p.rs)
    with pytest.raises(engine.StepError, match='вернул studio.isgood.host'):
        change(p, R(ok=False))
    assert p.rs == before and not [1 for path, _ in p.sent if path == '/api/hosts']
    p = P(sni='shop.nl')
    assert change(p, R())[0]['same'] and not p.sent


def test_refusals(found):
    with pytest.raises(engine.StepError, match='общий у нескольких'):
        change(P(nodes=2), R())
    for name, fit, why in (('www.microsoft.com', '', 'бренд'), ('de.example.com', '', 'домен ваших'), ('a-shop.nl', 'FIT 301 2\nFIT_X25519', 'отвечает 301'),
                           ('a-shop.nl', 'FIT 200 1.1\nFIT_X25519', 'HTTP/2'), ('a-shop.nl', 'FIT 200 2', 'X25519'), ('a-shop.nl', 'FIT 000 0', 'не открывается')):
        p = P()
        with pytest.raises(engine.StepError, match=why):
            change(p, R(fit=fit), name=name)
        assert not p.sent
    p = P()
    assert change(p, R(), name='a-shop.nl')[0]['donor'] == 'a-shop.nl'
    other = {'config': {'inbounds': [{'tag': 'x', 'streamSettings': {'security': 'reality'}}]}}
    assert xenc.mask_now(other) is None and xenc.mask_now(None) is None


def test_commands_are_bash():
    for c in (xenc.seen_cmd('a.nl', 90), xenc.seen_cmd('a.nl', trust=False), xenc.fits_cmd('a.nl')):
        assert subprocess.run(['bash', '-n', '-c', c]).returncode == 0


def test_web(tmp_path, monkeypatch, found):
    from aiohttp.test_utils import TestClient, TestServer

    from bot.web import build_web
    store = Store(tmp_path / 'bot.db')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'base_domain': 'example.com'})
    j = store.add_job('b', pid, 1, {'domain': 'sun.example.com', 'ip': '1.1.1.1', 'own': True, 'node_uuid': 'n0', 'ssh': {'user': 'root', 'port': 22, 'password': 'x'}})
    store.update_job(j, status='done')
    p, r = P(), R()
    monkeypatch.setattr(engine.Panel, 'call', lambda self, m, path, body=None, *a, **k: p.call(m, path, body))
    monkeypatch.setattr(engine, 'Remote', lambda *a, **k: r)
    runner = Runner(store, None, tmp_path / 'logs')

    async def go():
        c = TestClient(TestServer(build_web(store, runner, '42:TEST', {ADMIN}, access=Access(store, {ADMIN}), data_dir=tmp_path)))
        await c.start_server()
        hd, url = {'X-Init-Data': init_data(ADMIN)}, f'/api/profiles/{pid}/nodes/n0/decoy'

        async def get(q=''):
            return await (await c.get(url + q, headers=hd)).json()
        d = await get()
        assert d.get('reality'), d
        assert d['info'] == {'mode': 'reality', 'donor': 'studio.isgood.host', 'own': False}
        assert (await get('?check=1'))['info']['up'] is True
        assert (await c.post(url, json={'undo': True}, headers=hd)).status == 400
        assert (await c.post(url, json={'mode': 'masq'}, headers=hd)).status == 200
        for _ in range(100):
            d = await get()
            if not d['run']['running']:
                break
            await asyncio.sleep(.05)
        assert d['run']['ok'], d
        assert d['info']['donor'] == 'shop.nl' and d['info']['up'] is True
        await c.close()
    asyncio.run(go())
