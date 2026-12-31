"""Набор «Россия напрямую»: что меняется в шаблоне, возврат, конфиги продавцов, «куда пойдёт сайт», защита нод."""
import asyncio
import copy
import json

import pytest

from bot import geosets, hosttpl, mihomo, routing as R, shield as S, upstream as U, viaexit as V
from bot.engine import StepError
from bot.store import Store
from tests.test_upstream import SRC, Panel, cfg
from tests.test_viaexit import balanced

C = R.cfg({})
OWN = {'dns': {'servers': ['8.8.8.8'], 'hosts': {'a.b': '1.2.3.4'}}, 'inbounds': [{'protocol': 'socks', 'tag': 'socks'}],
       'outbounds': [{'tag': 'direct', 'protocol': 'freedom'}, {'tag': 'block', 'protocol': 'blackhole'}],
       'routing': {'domainStrategy': 'AsIs', 'rules': [{'inboundTag': ['api'], 'outboundTag': 'api'}, {'domain': ['x.com'], 'outboundTag': 'proxy'}]}}


def last(t):
    return t['routing']['rules'][-1]


def test_plain_template():
    src = copy.deepcopy(OWN)
    t = R.merge(OWN, C)
    assert OWN == src and t['outbounds'] == OWN['outbounds']
    r = t['routing']['rules']
    assert r[0]['inboundTag'] == ['api'] and last(t) == {'type': 'field', 'network': 'tcp,udp', 'outboundTag': 'proxy'}   # сервер добавит панель
    assert any('geoip:ru' in x.get('ip', []) and x['outboundTag'] == 'direct' for x in r) and t['routing']['domainStrategy'] == 'IPOnDemand'
    assert t['dns']['hosts'] == {'a.b': '1.2.3.4'} and t['dns']['servers'][0]['address'] == '77.88.8.8'
    assert t['inbounds'][0]['sniffing']['enabled'] and R.merge(t, C) == t               # второй раз ничего не меняет
    back = R.unmerge(t, OWN)
    assert back['routing'] == OWN['routing'] and back['dns'] == OWN['dns']


def test_balancers_keep_working():
    bal = {'outbounds': OWN['outbounds'], 'remnawave': {'injectHosts': [{'selector': {'type': 'tagRegex', 'pattern': '^DE$'}, 'tagPrefix': 'de'}]},
           'routing': {'balancers': [{'tag': 'B', 'selector': ['de']}], 'rules': [{'network': 'tcp,udp', 'balancerTag': 'B'}]}}
    t = R.merge(bal, C)
    assert last(t)['balancerTag'] == 'B' and t['routing']['balancers'] == bal['routing']['balancers'] and t['remnawave'] == bal['remnawave']
    s = R.merge(balanced(), C)
    assert last(s)['balancerTag'] == 'B'
    ch = V.chain(s, ['c'])                                                              # и вместе с выходом через свою ноду
    r = ch['routing']['rules']
    assert r[0]['inboundTag'] == [V.LOOP] and last(ch)['balancerTag'] == V.ANY and ch['routing']['domainStrategy'] == 'IPOnDemand'
    assert not any(x.get('balancerTag') == 'B' for x in r[1:])


def test_tags_of_seller():
    c = cfg('DE', '1.2.3.4')
    c['outbounds'] = [c['outbounds'][0], {'tag': 'direct', 'protocol': 'freedom', 'settings': {'fragment': {'length': '1'}}}]
    tag = c['outbounds'][0]['tag']
    t = R.merge(c, C)
    to = {x.get('outboundTag') for x in t['routing']['rules']}
    assert to == {tag, 'bn-direct', 'block'} and {'bn-direct', 'block'} <= {o['tag'] for o in t['outbounds']}   # фрагментация — не «напрямую»
    assert last(R.merge({'outbounds': [{'tag': 'direct', 'protocol': 'freedom'}], 'remnawave': {'injectHosts': [{'tagPrefix': 'x'}]}}, C))['outboundTag'] == 'x'
    with pytest.raises(StepError):
        R.merge({'outbounds': [], 'remnawave': {'injectHosts': [{'useHostRemarkAsTag': True}]}}, C)


def test_own_sites():
    c = R.clean({'direct': 'https://www.Сайт.рф/путь\n10.1.0.0/16', 'proxy': ['*.bank.ru', 'keyword:music']}, {})
    assert c['direct'] == ['domain:xn--80aswg.xn--p1ai', '10.1.0.0/16'] and c['proxy'] == ['domain:bank.ru', 'keyword:music']
    for bad in ('две буквы?', 'a b', 'http://', 'пр ивет!'):
        with pytest.raises(ValueError):
            [R.clean_site(x) for x in [bad]]
    with pytest.raises(ValueError, match='двух списках'):
        R.clean({'direct': 'a.com', 'block': 'a.com'}, {})
    sets = {'category-ru': ['domain:shop.example'], 'private': [], 'telegram': ['domain:t.me'], 'apple': ['domain:apple.com']}.get
    w = lambda s, **k: R.where(c, s, sets, **k)  # noqa: E731
    assert w('online.bank.ru')['to'] == 'proxy' and w('online.bank.ru')['own']           # свой список важнее набора
    assert w('gosuslugi.ru')['to'] == 'direct' and w('shop.example')['to'] == 'direct' and w('ipinfo.io')['to'] == 'direct'
    assert w('youtube.com', ips=['8.8.8.8'], country=lambda i: 'US') == {'to': 'proxy', 'why': 'остальные сайты', 'own': False, 'sure': True}
    assert w('foo.com', ips=['5.5.5.5'], country=lambda i: 'RU')['to'] == 'direct'
    assert not R.where(c, 'foo.com', ips=['5.5.5.5'])['sure'] and w('10.1.2.3')['own']


def test_apply_and_off():
    pl = Panel([], [{'uuid': u, 'name': u, 'templateType': 'XRAY_JSON', 'templateJson': copy.deepcopy(OWN)} for u in ('a', 'b')])
    orig = {}
    c = {**C, 'tpls': ['a', 'gone']}
    assert R.apply(pl, c, orig, print) == {'on': 1, 'off': 0, 'same': 0, 'gone': ['gone']} and set(orig) == {'a'}
    assert pl.tpls['b']['templateJson'] == OWN
    assert R.apply(pl, c, orig, print)['same'] == 1 and orig['a']['routing'] == OWN['routing']
    pl.tpls['a']['templateJson']['outbounds'].append({'tag': 'new', 'protocol': 'freedom'})   # пока набор стоял, шаблон правили
    assert R.apply(pl, C, orig, print)['off'] == 1 and not orig
    assert pl.tpls['a']['templateJson']['routing'] == OWN['routing'] and len(pl.tpls['a']['templateJson']['outbounds']) == 3


def test_seller_sync():
    pl = Panel()
    items = U.items_of([cfg('DE', '1.2.3.4')])
    links, _ = U.link_items(pl, SRC, [{'key': 'de', 'host': ''}], items, lambda t: None)
    src = {**SRC, 'links': links}
    sh = R.shape({'routing': {'sellers': True}})
    assert R.shape({}) is None
    U.sync(pl, src, items, lambda t: None, sh)
    t = pl.tpls[links[0]['tpl']]['templateJson']
    assert hosttpl.main_of(t)['address'] == '1.2.3.4' and any('geoip:ru' in r.get('ip', []) for r in t['routing']['rules'])
    assert U.sync(pl, src, items, lambda t: None, sh)['same'] == 1                       # лишних записей в панель нет
    U.sync(pl, src, items, lambda t: None)
    assert pl.tpls[links[0]['tpl']]['templateJson']['routing'] == cfg('DE', '1.2.3.4').get('routing', {}) or 'routing' not in cfg('DE', '1.2.3.4')


def test_mihomo_rules():
    import yaml
    base = 'proxies: [{name: a, type: direct}]\nproxy-groups: [{name: G, type: select, proxies: [a]}]\nrules: ["DOMAIN,x.com,DIRECT", "MATCH,G"]\n'
    assert yaml.safe_load(mihomo.merge(base, [], '', C)[0])['rules'] == ['DOMAIN,x.com,DIRECT', 'MATCH,G']
    r = yaml.safe_load(mihomo.merge(base, [], '', {**C, 'mihomo': True, 'block': ['domain:ads.com']})[0])['rules']
    assert r[0] == 'DOMAIN-SUFFIX,ads.com,REJECT' and 'GEOIP,RU,DIRECT' in r and 'GEOIP,telegram,G' in r and r[-1] == 'MATCH,G' and 'DOMAIN,x.com,DIRECT' in r


def test_geosets_text():
    files = {'top': 'include:sub @x\nfoo.com # c\nfull:a.b.com @ads\n\n', 'sub': 'include:top\nregexp:^z\\.', 'bad': None}

    def get(url):
        v = files[url.rsplit('/', 1)[1]]
        if v is None:
            raise OSError('нет')
        return v
    assert geosets.get('top', get) == ['regexp:^z\\.', 'domain:foo.com', 'full:a.b.com'] and geosets.get('bad', get) is None


# ───────── ноды ─────────
def prof(name='NV Vision', rules=(), warp=False):
    outs = [{'tag': 'DIRECT', 'protocol': 'freedom'}, {'tag': 'BLOCK', 'protocol': 'blackhole'}] + ([{'tag': 'warp-out', 'protocol': 'freedom'}] if warp else [])
    return {'uuid': name, 'name': name, 'config': {'outbounds': outs, 'routing': {'rules': [{'inboundTag': ['API'], 'outboundTag': 'API'}, *rules, {'domain': ['geosite:ads'], 'outboundTag': 'BLOCK'}]}}}


class P:
    def __init__(self, *profs, cc=None):
        self.p = {x['uuid']: x for x in profs}
        self.cc, self.writes = cc or {}, []

    def call(self, m, path, b=None):
        if path == '/api/nodes':
            return [{'uuid': u, 'name': 'n-' + u, 'countryCode': self.cc.get(u, 'DE'), 'configProfile': {'activeConfigProfileUuid': u}} for u in self.p if u != 'empty']
        if m == 'GET':
            return {'configProfiles': copy.deepcopy(list(self.p.values()))}
        self.writes.append(b['uuid'])
        self.p[b['uuid']]['config'] = b['config']


def test_shield():
    own = {'ip': ['geoip:ru'], 'outboundTag': 'DIRECT'}
    pl = P(prof('A'), prof('W', warp=True), prof('Bridge 1'), prof('RU'), prof('own', [own]), prof('empty'), cc={'RU': 'RU'})
    was = copy.deepcopy(pl.p)
    assert S.apply(pl, 'warp', ['domain:bank.ru'], print) == ['A', 'W']                   # мосты, Россия, своё правило и пустые — нет
    r = pl.p['A']['config']['routing']['rules']
    assert r[0]['inboundTag'] == ['API'] and [x.get('ruleTag') for x in r[1:4]] == [*S.TAGS[:2], S.KEEP] and r[2]['outboundTag'] == 'BLOCK'
    assert 'domain:bank.ru' in r[1]['domain'] and r[1]['outboundTag'] == 'DIRECT'
    assert not any('ipify' in d for d in r[2]['domain'])                                  # иначе чекеры решат, что нода лежит
    assert pl.p['W']['config']['routing']['rules'][2]['outboundTag'] == 'warp-out'
    pl.writes.clear()
    assert S.apply(pl, 'warp', ['domain:bank.ru'], print) == [] and not pl.writes         # лишний раз Xray не перезапускаем
    pl.p['A']['config']['routing']['rules'][1]['domain'].reverse()
    assert S.apply(pl, 'warp', ['domain:bank.ru'], print, only_missing=True) == []
    S.apply(pl, '', [], print)
    assert pl.p == was


def test_shield_does_not_leak():
    everything = {'network': 'tcp,udp', 'outboundTag': 'DIRECT'}
    api, entry = {'inboundTag': ['API'], 'outboundTag': 'API'}, {'inboundTag': ['VN'], 'outboundTag': 'DIRECT'}

    def cfg_(how, *rules):
        return {'inbounds': [{'tag': 'VN'}], 'outbounds': prof()['config']['outbounds'], 'routing': {**({'domainStrategy': how} if how else {}), 'rules': [api, *rules]}}
    for c, how in ((cfg_(None), 'IPOnDemand'), (cfg_('AsIs'), 'IPOnDemand'), (cfg_('IPIfNonMatch'), 'IPIfNonMatch'), (cfg_('IPIfNonMatch', everything), 'IPOnDemand'),
                   (cfg_('IPIfNonMatch', entry), 'IPOnDemand'), (cfg_('IPOnDemand', entry), 'IPOnDemand')):
        n = S.put(c, 'block')
        r = n['routing']['rules']
        assert n['routing']['domainStrategy'] == how and r[0] == api and r[2]['ruleTag'] == S.TAGS[1] and r[3]['ip'] == ['geoip:ru'], c
        assert S.has(n) == 'block' and not S.leaks(n) and S.put(n, 'block') == n and S.strip(n) == c      # снимаем — всё как было
    old = {**prof('A'), 'config': cfg_(None)}                                             # так защита стояла раньше: IP сайта не проверялся
    old['config']['routing']['rules'] += [{'ruleTag': t, 'domain': ['domain:ru'], 'outboundTag': 'BLOCK'} for t in S.TAGS]
    pl = P(old)
    assert S.scan(pl)[0]['leaks'] and S.apply(pl, 'block', [], print, only_missing=True) == ['A']
    assert not S.scan(pl)[0]['leaks'] and S.apply(pl, 'block', [], print, only_missing=True) == []


def test_web(tmp_path, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    from bot import engine
    from bot.access import Access
    from bot.runner import Runner
    from bot.web import build_web
    from tests.test_tenant_guard import ADMIN, init_data
    pl = Panel([{'uuid': 'h', 'remark': 'DE', 'xrayJsonTemplateUuid': 'a'}], [{'uuid': 'a', 'name': 'Мой', 'templateType': 'XRAY_JSON', 'templateJson': copy.deepcopy(OWN)}])
    np = P(prof('A'))
    real = pl.call
    pl.call = lambda m, p, b=None: np.call(m, p, b) if p in ('/api/nodes', '/api/config-profiles') else real(m, p, b)
    monkeypatch.setattr(engine, 'Panel', lambda *a, **k: pl)
    monkeypatch.setattr(geosets, 'get', lambda n: [])
    monkeypatch.setattr(engine, 'resolve_many', lambda h, *a: {})
    store = Store(tmp_path / 'b.db')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't'})

    async def go():
        c = TestClient(TestServer(build_web(store, Runner(store, None, tmp_path / 'logs'), '42:TEST', {ADMIN}, access=Access(store, {ADMIN}), data_dir=tmp_path)))
        await c.start_server()
        try:
            hd, url = {'X-Init-Data': init_data(ADMIN)}, f'/api/profiles/{pid}'
            d = await (await c.get(url + '/routing', headers=hd)).json()
            assert d['templates'] == [{'uuid': 'a', 'name': 'Мой', 'hosts': ['DE'], 'why': ''}] and d['tpls'] == [] and 'config' not in d['profiles'][0]
            assert (await c.post(url + '/routing', json={'direct': 'a.com', 'proxy': 'a.com'}, headers=hd)).status == 400
            r = await (await c.post(url + '/routing', json={'tpls': ['a'], 'proxy': 'bank.ru'}, headers=hd)).json()
            assert r['on'] == 1 and store.profile(pid)['routing']['proxy'] == ['domain:bank.ru'] and json.loads(store.get(f'routing:orig:{pid}'))
            w = await (await c.post(url + '/routing/where', json={'site': 'https://lk.bank.ru/x'}, headers=hd)).json()
            assert w['to'] == 'proxy' and w['own'] and w['site'] == 'lk.bank.ru'
            assert (await (await c.post(url + '/shield', json={'mode': 'block'}, headers=hd)).json())['profiles'] == ['A']
            assert (await c.post(url + '/shield', json={'mode': 'x'}, headers=hd)).status == 400
            assert 'domain:bank.ru' in np.p['A']['config']['routing']['rules'][1]['domain']
            assert (await (await c.post(url + '/routing', json={'tpls': []}, headers=hd)).json())['off'] == 1
            assert pl.tpls['a']['templateJson'] == {**OWN, 'inbounds': pl.tpls['a']['templateJson']['inbounds']}
        finally:
            await c.close()
    asyncio.run(go())


def test_ai_always_via_vpn():
    sets = {'category-ru': [], 'private': [], 'telegram': [], 'apple': []}.get
    for fake, cc in (('198.18.0.7', None), ('5.5.5.5', 'RU')):       # роутер подменил адрес; база стран ошиблась
        w = lambda s: R.where(C, s, sets, ips=[fake], country=lambda i: cc)['to']  # noqa: E731,B023
        for s in ('claude.ai', 'www.anthropic.com', 'chatgpt.com', 'gemini.google.com', 'grok.com', 'ip.net.coffee', '2026.ip138.com', 'my.ip.cn'):
            assert w(s) == 'proxy', s
        assert w('some-foreign-site.com') == ('direct' if cc else 'proxy')   # подменный адрес — ещё не локальный сайт
        assert w('2ip.ru') == w('ipinfo.io') == w('gosuslugi.ru') == 'direct'
    own = R.clean({'direct': ['chatgpt.com']}, {})
    assert R.where(own, 'chatgpt.com', sets)['to'] == 'direct'       # свой список важнее
    assert 'DOMAIN-SUFFIX,claude.ai,G' in R.mihomo_rules(C, 'G')
    r = R.merge(OWN, C)['routing']['rules']
    q = next(i for i, x in enumerate(r) if x.get('port') == '443')
    assert r[q] == {'type': 'field', 'network': 'udp', 'port': '443', 'outboundTag': 'block'} and all(x.get('protocol') or x.get('inboundTag') for x in r[:q])
    fake, private = (next(i for i, x in enumerate(r) if n in x.get('ip', [])) for n in (R.FAKE, 'geoip:private'))
    assert fake < private and r[fake] == {'type': 'field', 'ip': [R.FAKE], 'outboundTag': 'proxy'}
    assert not any(R.FAKE in x for x in R.mihomo_rules(C, 'G'))
