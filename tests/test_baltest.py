"""Проба запасного пути: копии видит один клиент, рабочее не меняется, «Убрать» возвращает всё как было."""
import copy
import json
from pathlib import Path

import pytest

from bot import baltest as bt, engine

BASE = json.loads((Path(__file__).parent / 'balancer_base.json').read_text('utf-8'))


def old_se():
    """Шаблон страны, собранный до запасного пути."""
    t = engine.make_balancer_template(BASE, 'SE')
    t['routing']['balancers'][0].pop('fallbackTag')
    return t


class Store(dict):
    def set(self, k, v):
        self[k] = v


class Panel(engine.Panel):
    def __init__(self, squads=True):
        self.n, self.log, self.squads_ok, self.fail = 0, [], squads, None
        vis = {'internalSquads': {'mode': 'EXCLUDE', 'squads': []}} if squads else {}
        H = lambda u, a, tags=(), tpl=None: {'uuid': u, 'remark': '🇸🇪 Sweden' if tpl else u, 'address': a, 'port': 443, 'sni': a, 'alpn': 'h2,http/1.1', 'path': None, 'securityLayer': 'TLS', 'tags': list(tags),  # noqa: E731
                                             'isHidden': not tpl, 'isDisabled': False, 'xrayJsonTemplateUuid': tpl, 'inbound': {'configProfileUuid': 'p', 'configProfileInboundUuid': 'i'}, **vis}
        self.hosts = [H('bal', 'swe.x', tpl='tSE'), H('h1', 'swe.x', ['SE', 'NORMAL']), H('h2', 'barn.x', ['SE', 'NORMAL'])]
        self.tpls = [{'uuid': 'tSE', 'name': 'Balancer_se', 'templateType': 'XRAY_JSON', 'templateJson': old_se()}]
        self.sq = [{'uuid': 'base', 'name': 'Base', 'inbounds': [{'uuid': 'i'}]}]
        self.user = {'id': 7, 'username': 'me', 'status': 'ACTIVE', 'activeInternalSquads': [{'uuid': 'base'}]}

    def call(self, m, path, body=None):
        if m != 'GET':
            self.log.append((m, path, copy.deepcopy(body)))
            if self.fail and self.fail(m, path):
                raise engine.StepError(f'панель {m} {path}: HTTP 500')
        kind = path.split('/')[2]
        box = {'hosts': self.hosts, 'subscription-templates': self.tpls, 'internal-squads': self.sq}.get(kind)
        if kind == 'users':
            if m == 'PATCH':
                self.user['activeInternalSquads'] = [{'uuid': x} for x in body['activeInternalSquads']]
            return copy.deepcopy(self.user)
        if m == 'GET':
            one = path.split('/')[3:]
            if one:
                return next(copy.deepcopy(x) for x in box if x['uuid'] == one[0])
            return copy.deepcopy(box if kind == 'hosts' else {'templates': box, 'internalSquads': box})
        if m == 'POST':
            self.n += 1
            box.append({'uuid': f'n{self.n}', **body} if self.squads_ok != 'lies' else {'uuid': f'n{self.n}', **{k: v for k, v in body.items() if k != 'internalSquads'}})
            return copy.deepcopy(box[-1])
        if m == 'PATCH':
            x = next(x for x in box if x['uuid'] == body['uuid'])
            x.update(body)
            return x
        box[:] = [x for x in box if x['uuid'] != path.rsplit('/', 1)[1]]


def state(p):
    return copy.deepcopy((p.hosts, p.tpls, p.user))


def test_templates():
    src = old_se()
    was = copy.deepcopy(src)
    a, d, c = (bt.variant(src, k) for k in ('main', 'dead', 'probe'))
    assert src == was and 'fallbackTag' not in json.dumps(src)
    bal = a['routing']['balancers'][0]
    assert bal['fallbackTag'] == 'se' and bal['strategy'] == src['routing']['balancers'][0]['strategy'] and engine.balancer_tag_of(a) is None
    assert d['outbounds'][:-1] == src['outbounds'] and d['outbounds'][-1]['tag'] == 'se-dead' and d['outbounds'][0]['tag'] != 'se-dead'
    assert c['burstObservatory']['pingConfig']['destination'].startswith('http://192.0.2.1/')
    for bad in ({**src, 'burstObservatory': None}, {**src, 'remnawave': {}}):
        with pytest.raises(engine.StepError):
            bt.variant(bad, 'main')


def test_on_and_off():
    st, p = Store(), Panel()
    was = state(p)
    assert bt.view(st, 1, p)['countries'] == [{'tag': 'SE', 'label': '🇸🇪 Sweden', 'uuid': 'bal', 'template': 'tSE', 'nodes': 2, 'has': False}]
    rec = bt.start(st, 1, p, 'SE', '7', print)
    sq = rec['squad']
    new = [h for h in p.hosts if h['uuid'] in rec['hosts']]
    assert len(new) == 3 and all(h['internalSquads'] == {'mode': 'ALLOW_ONLY', 'squads': [sq]} and not h['isDisabled'] and not h.get('tags') for h in new)
    assert {x['uuid'] for x in p.user['activeInternalSquads']} == {'base', sq} and p.hosts[:3] == was[0] and p.tpls[:1] == was[1]
    assert all(b['isDisabled'] for m, u, b in p.log if (m, u) == ('POST', '/api/hosts'))                    # до подтверждения панели не видит никто
    assert [c['tag'] for c in bt.view(st, 1, p)['countries']] == ['SE']                                      # пробу за балансировщик не принимаем
    with pytest.raises(engine.StepError):
        bt.start(st, 1, p, 'SE', '7', print)
    bt.stop(st, 1, p, print)
    assert state(p) == was and bt.load(st, 1) == {}
    assert not [x for x in p.log if x[1].startswith('/api/internal-squads') and x[0] != 'POST']              # правка и удаление сквада перезапускают ноды
    bt.start(st, 1, p, 'SE', '7', print)
    assert len(p.sq) == 2                                                                                    # второй раз — тот же сквад


def test_failure_leaves_nothing():
    for how in (lambda m, u: m == 'PATCH' and u == '/api/hosts', lambda m, u: m == 'POST' and u == '/api/hosts', None):
        st, p = Store(), Panel('lies' if how is None else True)
        was, p.fail = state(p), how
        with pytest.raises(engine.StepError):
            bt.start(st, 1, p, 'SE', '7', print)
        assert state(p) == was and bt.load(st, 1) == {}


def test_refuses():
    for change in (lambda p: p.hosts.pop(), lambda p: p.user.update(activeInternalSquads=[]), lambda p: p.user.update(status='EXPIRED')):
        st, p = Store(), Panel()
        change(p)
        with pytest.raises(engine.StepError):
            bt.start(st, 1, p, 'SE', '7', print)
        assert p.log == []
    st, p = Store(), Panel(False)
    with pytest.raises(engine.StepError):
        bt.start(st, 1, p, 'SE', '7', print)
    assert p.log == [] and not bt.view(st, 1, p)['can']


def test_only_squad_is_kept():
    st, p = Store(), Panel()
    rec = bt.start(st, 1, p, 'SE', '7', print)
    p.user['activeInternalSquads'] = [{'uuid': rec['squad']}]
    bt.stop(st, 1, p, print)
    assert p.user['activeInternalSquads'] == [{'uuid': rec['squad']}]
