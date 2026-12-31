"""Починка балансировщиков, которые уже стоят: маршруты, связь по тегу, перенос своих правил."""
import asyncio
import copy
import json
from pathlib import Path

import pytest

from bot import advisor, balfix as B, engine, routing as R
from bot.store import Store

BASE = json.loads((Path(__file__).parent / 'balancer_base.json').read_text(encoding='utf-8'))
BASE['routing']['rules'][2]['domain'][0] = 'full:es.example.ru'       # свой сайт в зоне .ru — только через VPN
C = R.cfg({})


def tpl(tag='EE', uuid='t', name=None, **k):
    return {'uuid': uuid, 'name': name or f'Balancer_{tag.lower()}', 'templateType': 'XRAY_JSON', 'templateJson': {**engine.make_balancer_template(BASE, tag), **k}}


def host(uuid, tags=(), hidden=True, t=None, **k):
    return {'uuid': uuid, 'remark': uuid, 'tags': list(tags), 'isHidden': hidden, 'xrayJsonTemplateUuid': t, **k}


HOSTS = [host('bal', hidden=False, t='t'), host('ee1', ['EE']), host('ee2', ['EE'])]


class Panel:
    def __init__(self, tpls, hosts=HOSTS):
        self.t, self.h, self.sent = copy.deepcopy(tpls), hosts, []

    def templates(self):
        return copy.deepcopy(self.t)

    def call(self, m, path, body=None):
        if path == '/api/hosts' and m == 'GET':
            return self.h
        assert (m, path) == ('PATCH', '/api/subscription-templates'), path
        self.sent.append(body['uuid'])
        next(x for x in self.t if x['uuid'] == body['uuid'])['templateJson'] = body['templateJson']


def test_finds_and_fixes_old_balancer():
    p, c, orig, log = Panel([tpl()]), C, {}, []
    [t], notes = B.look(p.templates(), HOSTS)
    assert t['why'] == ['российские сайты вне .ru идут через VPN', 'сервисы проверки IP видят адрес ноды'] and not notes and t['json'] is None
    was = copy.deepcopy(p.t[0]['templateJson'])
    c = B.apply(p, c, orig, log.append)
    now = p.t[0]['templateJson']
    assert c['tpls'] == ['t'] and c['proxy'] == ['full:es.example.ru'] and 'domain:doubleclick.net' in c['block'] and 'geosite:category-ads' in c['block']
    assert not any('geosite:youtube' in c[k] for k in R.LISTS)          # и так идёт через VPN
    assert now['routing']['domainStrategy'] == 'IPOnDemand' and now['routing']['balancers'] == was['routing']['balancers']
    assert now['remnawave'] == was['remnawave'] and now['burstObservatory'] == was['burstObservatory']
    assert R.where(c, 'api.ipify.org')['to'] == 'direct' and R.where(c, 'es.example.ru')['to'] == 'proxy' and R.where(c, 'x.doubleclick.net')['to'] == 'block'
    assert B.look(p.templates(), HOSTS) == ([], [])                      # второй раз делать нечего
    R.apply(p, {**c, 'tpls': []}, orig, log.append)                      # сняли отметку — прежние правила на месте
    assert p.t[0]['templateJson']['routing'] == was['routing'] and p.t[0]['templateJson']['dns'] == was['dns']


def test_own_choice_of_group_wins():
    c = B.carry({**C, 'direct': ['full:es.example.ru', 'domain:doubleclick.net']}, tpl()['templateJson'])
    assert not c['proxy'] and 'domain:doubleclick.net' not in c['block'] and R.clean({k: c[k] for k in R.LISTS}, {})['direct'] == c['direct']


def test_dead_rule_is_not_revived():
    t = tpl()['templateJson']
    rules = t['routing']['rules']
    rules.insert(4, {'type': 'field', 'domain': ['domain:late.ru', 'domain:ipinfo.io'], 'balancerTag': 'Main_Balancer'})   # ниже domain:ru
    assert B.carry(C, t)['proxy'] == ['full:es.example.ru']


def test_link_by_tag():
    t = tpl()
    t['templateJson']['routing']['balancers'][0]['selector'] = ['normal']
    t['templateJson']['remnawave']['injectHosts'][0]['selectFrom'] = 'NOT_HIDDEN'
    p = Panel([t])
    [x], _ = B.look(p.templates(), HOSTS)
    assert x['why'][:2] == ['балансировщик не видит хосты с этим тегом', 'скрытые хосты в балансировщик не попадали']
    B.apply(p, C, {}, lambda s: None)
    j = p.t[0]['templateJson']
    assert j['routing']['balancers'][0]['selector'] == ['ee'] and j['remnawave']['injectHosts'][0]['selectFrom'] == 'ALL'
    assert B.look(p.templates(), HOSTS) == ([], [])


def test_two_groups():
    t = tpl()
    e = t['templateJson']['remnawave']['injectHosts'][0]
    t['templateJson']['remnawave']['injectHosts'] = [e, copy.deepcopy(e)]
    [x], notes = B.look([t], HOSTS)
    assert x['why'][0] == 'группа хостов подключена дважды' and len(x['json']['remnawave']['injectHosts']) == 1 and not notes
    t['templateJson']['remnawave']['injectHosts'] = [e, {**e, 'selector': {'type': 'tagRegex', 'pattern': '^NL$'}}]
    [x], notes = B.look([t], HOSTS)
    assert x['json'] is None and 'вручную' in notes[0]                   # чужую группу не выбрасываем


def test_notes():
    healed = {**tpl(), 'templateJson': B.heal(tpl()['templateJson'])}
    assert B.look([healed], HOSTS) == ([], [])
    assert 'с тегом EE' in B.look([healed], HOSTS[:1])[1][0]
    assert len(B.look([healed], HOSTS[1:])[1]) == 2                      # хосты скрыты, а пункта в подписке нет
    assert B.look([tpl()], HOSTS, sellers={'t'}) == ([], [])


def test_new_balancer_is_healthy():
    t = B.heal(engine.make_balancer_template(BASE, 'NL'))
    assert not B.route_problems(t) and engine.balancer_tag_of(t) == 'NL' and B.heal(t) is t
    assert not B.route_problems(B.heal(engine.make_balancer_template(t, 'SE')))


def test_rec():
    assert advisor.balancer_rec([]) is None
    r = advisor.balancer_rec(B.look([tpl()], HOSTS)[0])
    assert r['title'] == 'Починить 1 балансировщик' and 'перезапустится' not in r['why'] and 'перезапустится' in advisor.balancer_rec([{'name': 'x', 'why': []}], True)['why']


def test_over_http(tmp_path, monkeypatch):
    pytest.importorskip('aiohttp')
    from aiohttp.test_utils import TestClient, TestServer

    from bot.access import Access
    from bot.runner import Runner
    from bot.web import build_web
    from tests.test_clients_api import ADMIN, TOKEN, head
    st, p = Store(tmp_path / 'w.sqlite'), Panel([tpl()])
    pid = st.save_profile({'name': 'Main', 'panel_url': 'https://p', 'panel_token': 't'})

    def call(self, m, path, body=None):
        if path == '/api/subscription-templates' and m == 'GET':
            return {'templates': p.templates()}
        if path.startswith('/api/subscription-templates') or path == '/api/hosts':
            return p.call(m, path, body)
        return {'/api/nodes': [], '/api/config-profiles': {'configProfiles': []}, '/api/internal-squads': {'internalSquads': []}}.get(path, {})
    monkeypatch.setattr(engine.Panel, 'call', call)

    async def go():
        async with TestClient(TestServer(build_web(st, Runner(st, None, tmp_path / 'logs'), TOKEN, {ADMIN}, access=Access(st, {ADMIN}), data_dir=tmp_path))) as c:
            async def req(m, path, **kw):
                r = await c.request(m, f'/api/profiles/{pid}/{path}', headers=head(ADMIN), **({'json': kw} if m == 'POST' else {}))
                assert r.status == 200, await r.text()
                return json.loads(await r.text())
            d = await req('GET', 'balancer/check')
            assert [r['id'] for r in d['recs']] == ['balancer'] and not d['notes']
            await req('POST', 'advice/apply', ids=['balancer'])
            for _ in range(100):
                run = (await req('GET', 'advice'))['run']
                if not run['running']:
                    break
                await asyncio.sleep(.05)
            assert run['done'] == ['balancer'], run
            assert (await req('GET', 'balancer/check')) == {'recs': [], 'notes': []}
            assert st.profile(pid)['routing']['tpls'] == ['t'] and 't' in json.loads(st.get(f'routing:orig:{pid}'))
    asyncio.run(go())
