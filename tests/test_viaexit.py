"""Серверы продавца через свою ноду: сборка цепочки, скрытый выход в панели, возврат напрямую."""
import copy
import json

import pytest

from bot import mihomo, upstream as U, viaexit as V
from bot.engine import StepError, host_reach

from tests.test_upstream import SRC, Panel as Base, cfg

IB = {'configProfileUuid': 'p1', 'configProfileInboundUuid': 'mine'}
MY = {'uuid': 'nl', 'remark': 'NL мой', 'address': 'nl.example.com', 'port': 443, 'sni': 's.example', 'tags': ['NORMAL'], 'inbound': IB,
      'finalMask': {'tcp': []}, 'isHidden': False, 'isDisabled': False, 'xrayJsonTemplateUuid': None}


class Panel(Base):
    def __init__(self, hosts=(), tpls=(), net='raw', proto='vless', squads=None, keep=True):
        super().__init__(hosts, tpls)
        self.net, self.proto, self.keep = net, proto, keep
        self.squads = squads if squads is not None else [{'uuid': 's1', 'name': 'Все', 'inbounds': [{'uuid': 'i1'}, {'uuid': 'mine'}]}]

    def call(self, method, path, body=None):
        if (method, path) == ('GET', '/api/config-profiles'):
            return {'configProfiles': [{'uuid': 'p1', 'inbounds': [{'uuid': 'mine', 'tag': 'M'}, {'uuid': 'i1', 'tag': 'I'}], 'config': {'inbounds': [
                {'tag': 'M', 'protocol': self.proto, 'streamSettings': {'network': self.net}}, {'tag': 'I', 'protocol': 'vless'}]}}]}
        if (method, path) == ('GET', '/api/internal-squads'):
            return {'internalSquads': copy.deepcopy(self.squads)}
        if (method, path) == ('POST', '/api/hosts') and not self.keep:
            body = {k: v for k, v in body.items() if k != 'sockoptParams'}
        return super().call(method, path, body)


def linked(pl, *cfgs):
    items = U.items_of(list(cfgs))
    links, err = U.link_items(pl, SRC, [{'key': i['key'], 'host': ''} for i in items], items, lambda t: None)
    assert not err
    return {**SRC, 'links': links, 'via': {'host': 'nl'}}, items


def balanced():
    c = cfg('Авто', '1.1.1.1')
    a = c['outbounds'][0]
    a['tag'] = 'srv-1'
    b = copy.deepcopy(a)
    b['tag'] = 'srv-2'
    c['outbounds'] = [a, b, {'tag': 'direct', 'protocol': 'freedom'}]
    c['routing'] = {'balancers': [{'tag': 'B', 'selector': ['srv-']}], 'rules': [
        {'domain': ['geosite:ru'], 'outboundTag': 'direct'}, {'network': 'tcp,udp', 'balancerTag': 'B'}]}
    return c


def test_chain_single():
    c = cfg('DE', '1.2.3.4')
    old = c['outbounds'][0]['tag']
    c['outbounds'] += [{'tag': 'frag', 'protocol': 'freedom'}] if not any(o['tag'] == 'frag' for o in c['outbounds'][1:]) else []
    c['routing'] = {'rules': [{'domain': ['a.ru'], 'outboundTag': 'frag'}, {'domain': ['b.com'], 'outboundTag': old}]}
    src = copy.deepcopy(c)
    out = V.chain(c, 'copy')
    assert c == src                                                              # исходный конфиг не испорчен
    assert out['outbounds'][0]['tag'] == V.ENTRY
    assert [r['outboundTag'] for r in out['routing']['rules']] == ['frag', V.EXIT]
    assert out['remnawave']['injectHosts'][0]['selector'] == {'type': 'uuids', 'values': ['copy']} and V.is_chain(out)


def test_chain_balancer_goes_through_loopback():
    out = V.chain(balanced(), 'copy')
    lo = next(o for o in out['outbounds'] if o['tag'] == V.ENTRY)
    assert lo['protocol'] == 'loopback' and lo['settings'] == {'inboundTag': V.LOOP}
    r = out['routing']['rules']
    assert r[0]['inboundTag'] == [V.LOOP] and r[0]['balancerTag'] == 'B'         # вход выбирает балансировщик продавца
    assert r[1]['outboundTag'] == 'direct' and r[2]['outboundTag'] == V.EXIT and 'balancerTag' not in r[2]


def test_chain_refuses_loops_and_keeps_direct_default():
    for sel in ('', 'b', 'bn-'):
        c = balanced()
        c['routing']['balancers'][0]['selector'] = [sel]
        with pytest.raises(StepError):
            V.chain(c, 'copy')
    c = cfg('X', '1.1.1.1')
    c['outbounds'] = [{'tag': 'direct', 'protocol': 'freedom'}, c['outbounds'][0]]
    c['routing'] = {'domainStrategy': 'IPIfNonMatch', 'rules': []}
    out = V.chain(c, 'copy')
    assert out['routing']['rules'][-1]['outboundTag'] == 'direct' and out['routing']['domainStrategy'] == 'IPOnDemand'


def test_on_update_off():
    pl = Panel([MY])
    src, items = linked(pl, cfg('DE', '1.2.3.4'), balanced())
    r = U.sync(pl, src, items, lambda t: None)
    assert len(r['via']) == 2 and not r['via_error'] and len(r['via_raw']) == 2
    cp = next(h for h in pl.hosts.values() if V.is_copy(h))
    assert cp['isHidden'] and cp['tags'] == ['BN_VIA_7'] and cp['sockoptParams'] == {'dialerProxy': V.ENTRY} and 'finalMask' not in cp
    assert host_reach(list(pl.hosts.values()), pl.templates())[cp['uuid']]       # видно, через какие хосты попадает к клиентам
    n = len(pl.calls)
    src.update(via_raw=r['via_raw'])
    assert U.sync(pl, src, items, lambda t: None)['same'] == 2
    assert not [c for c in pl.calls[n:] if c[0] != 'GET']                        # повторно ничего не пишем
    assert not V.drift(pl, src)
    pl.hosts['nl']['port'] = 8443
    assert V.drift(pl, src)
    U.sync(pl, src, items, lambda t: None)
    assert pl.hosts[cp['uuid']]['port'] == 8443
    # выключили: всё как до цепочки, копии нет — даже если сервер у продавца уже пропал
    r = U.sync(pl, {**src, 'via': {}}, items[:1], lambda t: None)
    assert not any(V.is_copy(h) for h in pl.hosts.values()) and not any(V.is_chain(t['templateJson']) for t in pl.templates())
    assert r['via_raw'] == {} and all(t['templateJson']['remnawave'] == {'injectHosts': []} for t in pl.templates())


def test_exit_gone_returns_direct_even_without_seller():
    pl = Panel([MY])
    src, items = linked(pl, cfg('DE', '1.2.3.4'))
    src['via_raw'] = U.sync(pl, src, items, lambda t: None)['via_raw']
    del pl.hosts['nl']
    assert V.drift(pl, src)
    assert 'больше нет' in V.rescue(pl, src, lambda t: None)
    assert not any(V.is_chain(t['templateJson']) for t in pl.templates()) and not any(V.is_copy(h) for h in pl.hosts.values())
    assert not V.drift(pl, {**src, 'via_state': {'via_error': 'нет'}})


def test_panel_hiccup_does_not_drop_chain():
    pl = Panel([MY])
    src, items = linked(pl, cfg('DE', '1.2.3.4'))
    U.sync(pl, src, items, lambda t: None)
    real = pl.call

    def bad(m, p, b=None):
        if p == '/api/config-profiles':
            raise StepError('таймаут')
        return real(m, p, b)
    pl.call = bad
    with pytest.raises(StepError):
        U.sync(pl, src, items, lambda t: None)
    assert any(V.is_chain(t['templateJson']) for t in pl.templates())


def test_unsuitable_exits_and_squads():
    for kw, word in (({'proto': 'hysteria'}, 'протокол'), ({'net': 'kcp'}, 'транспорт'), ({'keep': False}, 'Remnawave'),
                     ({'squads': [{'uuid': 's', 'name': 'VIP', 'inbounds': [{'uuid': 'i1'}]}]}, 'VIP')):
        pl = Panel([MY], **kw)
        src, items = linked(pl, cfg('DE', '1.2.3.4'))
        r = U.sync(pl, src, items, lambda t: None)
        assert word in r['via_error'] and not r['via'], kw
        assert not any(V.is_copy(h) for h in pl.hosts.values()) and not any(V.is_chain(t['templateJson']) for t in pl.templates())
    e = V.exits(pl, src)
    assert e == [{'uuid': 'nl', 'name': 'NL мой', 'address': 'nl.example.com:443', 'why': '', 'squads': ['VIP']}]


def client(entry_only=False, bal=False):
    out = V.chain(balanced() if bal else cfg('DE', '1.2.3.4'), 'c')
    ex = copy.deepcopy(cfg('Z', 'nl.example.com')['outbounds'][0])
    ex['tag'] = V.EXIT
    ex.setdefault('streamSettings', {})['sockopt'] = {} if entry_only else {'dialerProxy': V.ENTRY}
    out['outbounds'].insert(0, ex)
    return out


def test_check_client(monkeypatch):
    body = {}
    monkeypatch.setattr(U, '_get', lambda *a: (200, json.dumps(body['v']).encode(), {}))
    for v, want in (([client()], 'ok'), ([client(True)], 'bad'), ([V.chain(cfg('DE', '1.2.3.4'), 'c')], 'bad'), ([cfg('DE', '1.2.3.4')], '')):
        body['v'] = v
        assert V.check_client('https://s/x', {'DE'}, False) == want


def test_mihomo_chain():
    import yaml
    d = yaml.safe_load(mihomo.merge('', [client(), client(bal=True)])[0])
    px = {p['name']: p for p in d['proxies']}
    assert px['DE']['server'] == 'nl.example.com' and px['DE']['dialer-proxy'] == 'DE · вход' and px['DE · вход']['server'] == '1.2.3.4'
    g = next(g for g in d['proxy-groups'] if g['name'] == 'Авто · вход')
    assert px['Авто']['dialer-proxy'] == 'Авто · вход' and g['proxies'] == ['Авто · вход 1', 'Авто · вход 2']
    assert [g['proxies'] for g in d['proxy-groups'] if g['type'] == 'select'] == [['DE', 'Авто']]


def test_web_on_verify_and_delete(tmp_path, monkeypatch):
    """Включение из панели бота: сквады — только с согласия, цепочка проверяется по подписке мониторинга, неверная — откат."""
    import asyncio

    from aiohttp.test_utils import TestClient, TestServer

    from bot import engine
    from bot.access import Access
    from bot.runner import Runner
    from bot.store import Store
    from bot.web import build_web
    from tests.test_tenant_guard import ADMIN, init_data
    pl = Panel([MY], squads=[{'uuid': 's1', 'name': 'VIP', 'inbounds': [{'uuid': 'i1'}]}])
    src, _ = linked(pl, cfg('DE', '1.2.3.4'))
    real = pl.call

    def call(m, p, b=None):
        if p == '/api/internal-squads/s1':
            return pl.squads[0]
        if m == 'PATCH' and 'squad' in p:
            pl.squads[0]['inbounds'] = [{'uuid': u} for u in b['inbounds']]
            return {}
        return real(m, p, b)
    pl.call = call
    monkeypatch.setattr(engine, 'Panel', lambda *a, **k: pl)
    store = Store(tmp_path / 'bot.db')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'mon_sub': 'https://sub/mon'})
    sid = store.save_upstream({'pid': pid, 'url': 'https://s/x', 'hwid': 'abcd', 'every': 60, 'links': src['links'], 'inbound': SRC['inbound']})
    seen = {'client': [client()], 'seller': [cfg('DE', '1.2.3.4')]}
    monkeypatch.setattr(U, '_get', lambda url, h, po: (200, json.dumps(seen['client' if 'mon' in url else 'seller']).encode(), {}))

    class N:
        async def emit(self, *a, **k):
            pass
    ups = U.Upstreams(store, N(), {ADMIN})

    async def go():
        c = TestClient(TestServer(build_web(store, Runner(store, None, tmp_path / 'logs'), '42:TEST', {ADMIN}, access=Access(store, {ADMIN}),
                                            data_dir=tmp_path, upstreams=ups)))
        await c.start_server()
        try:
            hd = {'X-Init-Data': init_data(ADMIN)}
            url = f'/api/upstreams/{sid}/via'
            lst = await (await c.get(url, headers=hd)).json()
            assert [e['squads'] for e in lst['exits']] == [['VIP']] and lst['host'] == ''
            r = await c.post(url, json={'host': 'nl'}, headers=hd)
            assert r.status == 400 and 'VIP' in await r.text() and not store.upstream(sid).get('via')
            r = await (await c.post(url, json={'host': 'nl', 'squads': True}, headers=hd)).json()
            assert r['check'] == 'ok' and len(r['state']['via']) == 1 and r['upstream']['via']['name'] == 'NL мой' and 'via_raw' not in r['upstream']
            assert {i['uuid'] for i in pl.squads[0]['inbounds']} == {'i1', 'mine'}
            seen['client'] = [client(True)]                                      # панель не поставила dialerProxy
            r = await c.post(url, json={'host': 'nl'}, headers=hd)
            assert r.status == 400 and store.upstream(sid)['via'] == {} and not any(V.is_chain(t['templateJson']) for t in pl.templates())
            seen['client'] = [client()]
            assert (await c.post(url, json={'host': 'nl'}, headers=hd)).status == 200
            assert not await ups.via_changed(store.upstream(sid), 10_000)
            pl.hosts['nl']['isDisabled'] = True                                  # ноду выключили, а продавец не отвечает
            assert await ups.via_changed(store.upstream(sid), 20_000)
            monkeypatch.setattr(U, '_get', lambda *a: (500, b'', {}))
            await ups.refresh(sid)
            x = store.upstream(sid)
            assert x['error'] and 'выключен' in x['via_state']['via_error'] and not any(V.is_chain(t['templateJson']) for t in pl.templates())
            assert (await c.delete(f'/api/upstreams/{sid}', headers=hd)).status == 200
            await asyncio.sleep(0.2)
            assert not any(V.is_copy(h) for h in pl.hosts.values()) and src['links'][0]['host'] in pl.hosts
        finally:
            await c.close()
    asyncio.run(go())
