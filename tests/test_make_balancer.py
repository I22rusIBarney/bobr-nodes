"""Балансировщик из выбранных хостов группы: скрытые хосты с тегом + шаблон и хост-балансировщик."""
import pytest

from bot import engine

NORMAL = {'routing': {'balancers': [{'tag': 'Main_Balancer', 'selector': ['normal']}]},
          'remnawave': {'injectHosts': [{'selector': {'type': 'tagRegex', 'pattern': '^NORMAL$'}, 'tagPrefix': 'normal'}]},
          'burstObservatory': {'subjectSelector': ['normal']}}


class FakePanel(engine.Panel):
    def __init__(self, tpls=None):
        self.tpls = tpls if tpls is not None else [{'uuid': 'tn', 'name': 'Balancer Normal', 'templateType': 'XRAY_JSON', 'templateJson': NORMAL}]
        inb = {'inbound': {'configProfileUuid': 'p1', 'configProfileInboundUuid': 'i1'}}
        self.hosts = [{'uuid': 'h0', 'remark': 'Top', 'address': 'top.ex', 'port': 443, 'viewPosition': 1, **inb},
                      {'uuid': 'h1', 'remark': 'DE 1', 'address': 'de1.ex', 'port': 443, 'sni': 'de1.ex', 'securityLayer': 'TLS', 'viewPosition': 2, 'tags': ['OLD'], **inb},
                      {'uuid': 'h2', 'remark': 'DE 2', 'address': 'de2.ex', 'port': 8443, 'viewPosition': 3, **inb},
                      {'uuid': 'h3', 'remark': 'NL', 'address': 'nl.ex', 'port': 443, 'viewPosition': 4, **inb}]
        self.calls = []

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if path == '/api/subscription-templates' and method == 'GET':
            return {'templates': self.tpls}
        if path == '/api/subscription-templates' and method == 'POST':
            t = {'uuid': 'tnew', 'name': body['name'], 'templateType': 'XRAY_JSON', 'templateJson': None}
            self.tpls.append(t)
            return t
        if path == '/api/subscription-templates' and method == 'PATCH':
            t = next(x for x in self.tpls if x['uuid'] == body['uuid'])
            t['templateJson'] = body['templateJson']
            return t
        if path == '/api/config-profiles':
            return {'configProfiles': [{'uuid': 'p1', 'name': 'Arenda', 'inbounds': [{'uuid': 'i1', 'tag': 'Vision-NV', 'port': 443}]}]}
        if path == '/api/hosts' and method == 'GET':
            return [dict(h) for h in self.hosts]
        if path == '/api/hosts' and method == 'POST':
            h = {**body, 'uuid': 'bh', 'viewPosition': 99}
            self.hosts.append(h)
            return h
        if path == '/api/hosts' and method == 'PATCH':
            next(h for h in self.hosts if h['uuid'] == body['uuid']).update(body)
            return {}
        if path == '/api/hosts/actions/reorder':
            for c in body['hosts']:
                next(h for h in self.hosts if h['uuid'] == c['uuid'])['viewPosition'] = c['viewPosition']
            return {}
        raise AssertionError(path)


def by(p, u):
    return next(h for h in p.hosts if h['uuid'] == u)


def test_new_balancer_hides_tags_and_takes_first_place():
    p, log = FakePanel(), []
    res = p.make_balancer(['h1', 'h2'], 'de', 'Германия', None, log.append)
    assert res['created'] and res['tag'] == 'DE' and res['hidden'] == 2
    assert by(p, 'h1')['isHidden'] and by(p, 'h1')['tags'] == ['OLD', 'DE'] and by(p, 'h2')['tags'] == ['DE']
    assert not by(p, 'h3').get('isHidden')
    bh = by(p, 'bh')
    assert bh['remark'] == 'Германия' and bh['xrayJsonTemplateUuid'] == 'tnew' and not bh.get('isHidden')
    assert bh['address'] == 'de1.ex' and bh['port'] == 443
    assert engine.balancer_tag_of(p.tpls[-1]['templateJson']) == 'DE'
    order = [h['uuid'] for h in sorted(p.hosts, key=lambda h: h['viewPosition'])]
    assert order.index('bh') == order.index('h0') + 1  # на месте первого отмеченного


def test_existing_tag_just_adds_hosts():
    p = FakePanel()
    p.make_balancer(['h1', 'h2'], 'DE', 'DE', None, lambda s: None)
    res = p.make_balancer(['h3'], 'DE', 'x', None, lambda s: None)
    assert not res['created'] and by(p, 'h3')['isHidden'] and by(p, 'h3')['tags'] == ['DE']
    assert sum(1 for h in p.hosts if h.get('xrayJsonTemplateUuid') == 'tnew') == 1


def test_rejects_bad_tag_and_balancer_host():
    p = FakePanel()
    with pytest.raises(engine.StepError):
        p.make_balancer(['h1', 'h2'], 'де', '', None, lambda s: None)
    p.make_balancer(['h1', 'h2'], 'DE', 'DE', None, lambda s: None)
    with pytest.raises(engine.StepError):
        p.make_balancer(['bh', 'h3'], 'NL', '', None, lambda s: None)


def test_no_base_template_changes_nothing():
    p = FakePanel(tpls=[])
    with pytest.raises(engine.StepError):
        p.make_balancer(['h1', 'h2'], 'DE', '', None, lambda s: None)
    assert not any(m == 'PATCH' and path == '/api/hosts' for m, path, _ in p.calls)
