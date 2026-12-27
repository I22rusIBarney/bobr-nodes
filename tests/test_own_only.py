"""Хостеры, которые запрещают чужие сайты (Astra): только свой сайт и никаких сканов соседей."""
import json
import time

import pytest

from bot import advisor, decoy, donor, engine, forms, xenc
from bot.store import Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / 'db.sqlite')


def holder(store, ip, name):
    store.set('ipinfo:' + ip, json.dumps({'asn': 'AS1', 'holder': name, 'ts': int(time.time())}))


def test_rule(store, monkeypatch):
    monkeypatch.setattr('bot.banlab.ip_info', lambda ip: (_ for _ in ()).throw(ValueError('нет связи')))
    rule = donor.own_only_rule(store)
    holder(store, '8.8.4.1', 'ASTRAVPS-AS ASTRA NETWORKS LTD')
    holder(store, '8.8.4.2', 'WAICORE-AS')
    holder(store, '8.8.4.3', 'CADASTRAL-NET')
    assert rule('8.8.4.1') == 'Astra' and rule('8.8.4.2') == '' and rule('8.8.4.3') == ''
    assert rule('8.8.4.9') == 'хостер неизвестен'                              # не узнали — безопаснее свой
    j = store.add_job('b', 1, 0, {'ip': '8.8.4.2', 'server_id': 5})             # куплен в Bobr Cloud: это Astra, чья бы ни была сеть
    assert rule('8.8.4.2') == 'Bobr Cloud'
    store.patch_job_data(j, own=True)
    assert rule('8.8.4.2') == ''
    store.set('own_site_only', forms.v_hosters('waicore, astra, waicore'))
    assert store.get('own_site_only') == 'waicore, astra' and rule('8.8.4.2') == 'waicore'
    store.set('own_site_only', forms.v_hosters('-'))
    assert rule('8.8.4.1') == '' and rule('8.8.4.9') == ''


class R:
    n = {'ip': '8.8.4.1'}

    def __init__(self):
        self.cmds = []

    def run(self, cmd, timeout=0):
        self.cmds.append(cmd)
        return 0, 'DECOY_OK'


def test_nuvrion_install_gets_own_site(monkeypatch):
    monkeypatch.setattr(donor, 'POLICY', lambda ip: 'Astra')
    monkeypatch.setattr(donor, 'scan_cmd', lambda *a: pytest.fail('соседей сканировать нельзя'))
    r, said = R(), []
    got = decoy.install(r, 'de1.example.com', said.append, masq=True, ip='8.8.4.1')
    assert got['mode'] == 'static' and len(r.cmds) == 1 and 'Astra' in said[0]
    assert decoy.install(R(), 'de1.example.com', said.append, masq=True, donor='shop.nl')['mode'] == 'static'   # и если сайт указали руками
    assert donor.find(r, '8.8.4.1', said.append) is None and len(r.cmds) == 1


def test_reality_takes_own_site_or_stops(monkeypatch):
    monkeypatch.setattr(donor, 'POLICY', lambda ip: 'Astra')
    node, ok = {'ip': '8.8.4.1', 'domain': 'de1.example.com'}, [True]
    monkeypatch.setattr(xenc, 'self_site', lambda *a: ok[0])
    assert xenc.pick_sni(R(), node, {}, None, print) == ('de1.example.com', f'127.0.0.1:{xenc.SELF_PORT}')
    ok[0] = False
    with pytest.raises(engine.StepError, match='чужой у этого хостера'):
        xenc.pick_sni(R(), node, {}, None, print)


def test_advice():
    assert advisor.foreign_rec([]) is None
    r = advisor.foreign_rec([{'uuid': 'a', 'name': 'lodge', 'donor': 'x.ru', 'reality': False}, {'uuid': 'b', 'name': 'cz1', 'donor': 'y.ru', 'reality': True}])
    assert r['nodes'] == ['a', 'b'] and r['reality'] == ['b'] and 'lodge: x.ru' in r['names'] and 'обновить подписку' in r['why']
    assert advisor.sort_recs([{'id': 'decoy', 'kind': 'decoy', 'blocked': ''}, r])[0]['id'] == 'foreign'


def test_advice_replaces_foreign_site_over_http(tmp_path, monkeypatch):
    """Рекомендация находит чужой сайт (и у REALITY, и у приманки), применяется и больше не появляется; вручную чужой не поставить."""
    pytest.importorskip('aiohttp')
    import asyncio

    from aiohttp.test_utils import TestClient, TestServer

    from bot import services
    from bot.access import Access
    from bot.runner import Runner
    from bot.web import build_web
    from tests.test_clients_api import ADMIN, TOKEN, head
    st = Store(tmp_path / 'w.sqlite')
    pid = st.save_profile({'name': 'Main', 'panel_url': 'https://p', 'panel_token': 't'})
    node = lambda u, cp: {'uuid': u, 'name': u, 'address': f'{u}.example.com', 'isConnected': True, 'configProfile': {'activeConfigProfileUuid': cp, 'activeInbounds': []}}  # noqa: E731
    rs = {'serverNames': ['shop.nl'], 'dest': 'shop.nl:443'}
    profs = [{'uuid': 'P1', 'name': 'NV Vision', 'config': {'inbounds': [{'tag': 'Vision-TLS'}]}, 'inbounds': []},
             {'uuid': 'P2', 'name': 'x', 'config': {'inbounds': [{'tag': xenc.DIRECT_PREFIX + 'a', 'streamSettings': {'security': 'reality', 'realitySettings': rs}}]}, 'inbounds': []}]
    monkeypatch.setattr(engine.Panel, 'call', lambda self, m, path, body=None: {'/api/nodes': [node('lodge', 'P1'), node('cz1', 'P2'), node('free', 'P1')], '/api/hosts': [],
                                                                               '/api/config-profiles': {'configProfiles': profs}}.get(path, {}))
    for i, n in enumerate(('lodge', 'cz1', 'free')):
        j = st.add_job('b', pid, 0, {'domain': f'{n}.example.com', 'ip': f'8.8.4.{i + 1}', 'node_uuid': n})
        st.update_job(j, status='done')
    monkeypatch.setattr(services, 'node_ssh', lambda *a: {'user': 'root', 'port': 22, 'password': 'x', 'key': ''})
    monkeypatch.setattr(donor, 'POLICY', lambda ip: '' if ip == '8.8.4.3' else 'Astra')
    monkeypatch.setattr(engine.Remote, 'run', lambda self, cmd, timeout=0: (0, 'ST_NUV\nST_PROXIED\nST_DONOR status59.x.ru\nST_DECOY_UP\n' if 'ST_NUV' in cmd else 'HAVE\nNUV\n'))
    did = []
    monkeypatch.setattr(decoy, 'install', lambda r, dom, log, masq=True, donor='', ip='', detail=None: did.append((dom, masq)) or {'mode': 'static', 'name': 's', 'kind': 'k', 'up': True})

    def change(pl, uuid, r, n, p, log, mode='auto', name=''):
        did.append((n['domain'], mode))
        rs.update(serverNames=[n['domain']], dest='127.0.0.1:8443')
        return {'mode': 'reality', 'donor': n['domain'], 'own': True, 'up': True}
    monkeypatch.setattr(xenc, 'change_mask', change)

    async def go():
        async with TestClient(TestServer(build_web(st, Runner(st, None, tmp_path / 'logs'), TOKEN, {ADMIN}, access=Access(st, {ADMIN}), data_dir=tmp_path))) as c:
            async def call(meth, path, **kw):
                r = await c.request(meth, f'/api/profiles/{pid}/{path}', headers=head(ADMIN), **({'json': kw} if meth == 'POST' else {}))
                return r.status, json.loads(await r.text())

            async def recs():
                for _ in range(100):
                    d = (await call('GET', 'advice?fresh=1'))[1]
                    if d.get('recs') is not None and not d.get('loading') and not (d.get('run') or {}).get('running'):
                        return {r['id']: r for r in d['recs']}
                    await asyncio.sleep(.05)
                raise AssertionError(d)
            r = (await recs())['foreign']
            assert r['nodes'] == ['lodge', 'cz1'] and r['names'] == ['lodge (Astra): status59.x.ru', 'cz1 (Astra): shop.nl']
            s, d = await call('POST', 'nodes/lodge/decoy', mode='masq')
            assert s == 400 and 'Astra' in str(d)
            assert (await call('GET', 'nodes/lodge/decoy'))[1]['own_only'] == 'Astra' and (await call('GET', 'nodes/free/decoy'))[1]['own_only'] == ''
            assert (await call('POST', 'advice/apply', ids=['foreign']))[0] == 200
            await asyncio.sleep(.3)
            assert 'foreign' not in await recs()
            assert did == [('lodge.example.com', False), ('cz1.example.com', 'own')]
    asyncio.run(go())


def test_provider_in_panel_beats_network_owner(store):
    rule = donor.own_only_rule(store)
    holder(store, '8.8.4.2', 'SOME-LEASED-NET')
    assert rule('8.8.4.2') == ''
    store.set('hosterip:8.8.4.2', 'Astravps')                                  # провайдер ноды в панели
    assert rule('8.8.4.2') == 'Astra'
    holder(store, '8.8.4.5', 'SOME-LEASED-NET')
    store.add_job('b', 1, 0, {'ip': '8.8.4.5', 'own': True, 'hoster': 'Astra VPS'})
    assert rule('8.8.4.5') == 'Astra'


def test_decoy_advice_says_what_it_will_do():
    a, b = {'uuid': 'a', 'name': 'nl1', 'own': 'Astra'}, {'uuid': 'b', 'name': 'de1', 'own': ''}
    r = advisor.decoy_rec([a])
    assert 'по соседству' not in r['why'] and 'свой небольшой сайт на домене' in r['why'] and r['names'] == ['nl1 (Astra)']
    assert 'Для nl1 — сразу свой сайт' in advisor.decoy_rec([a, b])['why'] and 'чужие' not in advisor.decoy_rec([b])['why']
    f = advisor.foreign_rec([{'uuid': 'c', 'name': 'cz1', 'donor': 'x.cc', 'reality': False, 'own': advisor.UNKNOWN}])
    assert 'Хостер запрещает' not in f['why'] and f['names'] == ['cz1 (хостер неизвестен): x.cc']


def test_answer_in_wizard(store):
    rule = donor.own_only_rule(store)
    holder(store, '8.8.4.2', 'WAICORE-AS')
    holder(store, '8.8.4.1', 'ASTRA-NET')
    store.set('ipinfo:8.8.4.7', json.dumps({'asn': '', 'holder': '', 'ts': int(time.time())}))
    store.set('ownsite:8.8.4.2', '1')
    assert rule('8.8.4.2') == donor.SAID                       # хостера нет в списке, но человек сказал «нельзя»
    store.set('ownsite:8.8.4.2', '0')
    assert rule('8.8.4.2') == ''
    store.set('ownsite:8.8.4.7', '0')
    assert rule('8.8.4.7') == ''                                # неизвестный хостер, но человек разрешил
    store.set('ownsite:8.8.4.1', '0')
    assert rule('8.8.4.1') == 'Astra'                           # известный запрет ответ не снимает
    store.set('own_site_only', '')
    store.set('ownsite:8.8.4.2', '1')
    assert rule('8.8.4.2') == donor.SAID and donor.in_list(store, 'Astra') == ''
