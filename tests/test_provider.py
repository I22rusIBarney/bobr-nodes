"""Провайдер ноды в панели: как у таких же нод, потом по названию; ручное не трогаем."""
import json
import time

from bot import advisor, provider as pr
from bot.store import Store

AV, WC = {'uuid': 'av', 'name': 'Astravps'}, {'uuid': 'wc', 'name': 'WAIcore'}


def N(u, prov=None):
    return {'uuid': u, 'name': u, 'address': f'{u}.x.com', 'providerUuid': prov}


def S(key, names=(), make=''):
    return {'key': key, 'names': list(names), 'make': make, 'url': ''}


def test_plan_learns_from_same_nodes_then_by_name():
    mine = {'uuid': 'm', 'name': 'Мой облачный'}
    bc = S('bc', [pr.BC, 'Astra VPS', 'Astra'], pr.BC)
    assert pr.plan([N('a', 'm'), N('b')], {'a': bc, 'b': bc}, [AV, mine]) == {'b': {'uuid': 'm', 'name': 'Мой облачный', 'url': ''}}    # как у соседней
    assert pr.plan([N('b')], {'b': bc}, [AV])['b']['uuid'] == 'av'
    assert pr.plan([N('b')], {'b': bc}, [WC])['b'] == {'uuid': '', 'name': pr.BC, 'url': ''}
    assert pr.plan([N('c')], {'c': S('as:1', ['WAICORE-AS WAIcore Hosting LTD'])}, [AV, WC])['c']['uuid'] == 'wc'
    assert pr.plan([N('c')], {'c': S('as:1', ['TELLCOM-AS'])}, [AV, WC]) == {}             # по имени сети нового не заводим
    old = {k: v for k, v in N('d').items() if k != 'providerUuid'}
    assert pr.plan([old, N('e', 'wc')], {'d': bc, 'e': bc}, [AV, WC]) == {}                # старая панель и поставленное руками
    assert not pr.alike('AS', ['ASTRA']) and pr.alike('Veesp', ['VEESP-AS'])


def test_source(tmp_path):
    st = Store(tmp_path / 'db.sqlite')
    st.set('ipinfo:8.8.4.1', json.dumps({'asn': 'AS7', 'holder': 'VEESP-AS', 'ts': int(time.time())}))
    assert pr.source(st, 1, 'a.x', {'server_id': 5})['key'] == 'bc'
    assert pr.source(st, 1, 'a.x', {'server_id': 5, 'own': True}, '8.8.4.1') == {'key': 'as:AS7', 'names': ['VEESP-AS'], 'make': '', 'url': ''}
    st.set('hoster:1:a.x', 'LuxHost')
    assert pr.source(st, 1, 'a.x', {})['make'] == 'LuxHost'


class Panel:
    def __init__(self, nodes):
        self.nodes, self.sent = nodes, []

    def call(self, m, path, body=None):
        if m != 'GET':
            self.sent.append((m, path, body))
            return {'uuid': 'new'}
        return self.nodes if path == '/api/nodes' else {'total': 1, 'providers': [WC]}


def test_apply_creates_once_and_after_install(tmp_path, monkeypatch):
    p = Panel([])
    t = {'uuid': '', 'name': 'LuxHost', 'url': 'https://lux'}
    assert pr.apply(p, {'a': t, 'b': t}) == 2
    assert p.sent == [('POST', pr.URL, {'name': 'LuxHost', 'loginUrl': 'https://lux'}), ('PATCH', '/api/nodes', {'uuid': 'a', 'providerUuid': 'new'}),
                      ('PATCH', '/api/nodes', {'uuid': 'b', 'providerUuid': 'new'})]
    from bot import engine
    from bot.runner import Runner
    st, said = Store(tmp_path / 'db.sqlite'), []
    p = Panel([N('a'), N('other')])
    monkeypatch.setattr(engine, 'Panel', lambda *a: p)
    r = Runner(st, None, tmp_path / 'logs')
    prof = {'id': 1, 'panel_url': 'u', 'panel_token': 't'}
    r.set_provider(prof, {'panel_uuid': 'a', 'ip': '', 'domain': 'a.x.com'}, {'hoster': 'Waicore', 'own': True, 'ip': ''}, said.append)
    assert p.sent == [('PATCH', '/api/nodes', {'uuid': 'a', 'providerUuid': 'wc'})] and 'WAIcore' in said[0]      # чужую «other» не трогает
    monkeypatch.setattr(p, 'call', lambda *a, **k: (_ for _ in ()).throw(engine.StepError('403')))
    r.set_provider(prof, {'panel_uuid': 'a'}, {}, said.append)
    assert 'не влияет' in said[-1]


def test_advice():
    r = advisor.provider_rec({'a': {'uuid': '', 'name': 'LuxHost'}, 'b': {'uuid': 'av', 'name': 'Astravps'}}, {'a': 'fi1', 'b': 'pl1'})
    assert r['names'] == ['fi1: LuxHost', 'pl1: Astravps'] and 'новых провайдеров: LuxHost' in r['why'] and advisor.provider_rec({}, {}) is None


def test_node_found_when_installer_is_silent(tmp_path, monkeypatch):
    """XHTTP и Hysteria2 не сообщают UUID ноды: бот находит её сам, а у давно стоящих доделывает пропущенное."""
    from bot import engine
    from bot.runner import Runner
    st = Store(tmp_path / 'db.sqlite')
    pid = st.save_profile({'name': 'g', 'panel_url': 'u', 'panel_token': 't'})
    nodes = [N('barn'), N('swe', 'wc'), N('x'), N('old', 'av')]

    class P(Panel):
        def call(self, m, path, body=None):
            if path == '/api/hosts' and m == 'GET':
                return []
            return {'total': 1, 'providers': [AV, WC]} if path == pr.URL and m == 'GET' else super().call(m, path, body)

        def bind_hosts(self, uuid, doms, ips):
            self.sent.append(('bind', uuid, None))
            return 1
    p = P(nodes)
    monkeypatch.setattr(engine, 'Panel', lambda *a: p)
    r = Runner(st, None, tmp_path / 'logs')
    prof = st.profile(pid)
    assert r.find_node(prof, {'domain': 'barn.x.com', 'ip': '1.1.1.1'}) == 'barn' and r.find_node(prof, {'domain': 'no', 'ip': ''}) == ''
    jid = st.add_job('b', pid, 1, {'domain': 'barn.x.com', 'ip': '8.8.4.4', 'server_id': 7, 'installer': 'xenc'})
    st.update_job(jid, status='done')
    gone = st.add_job('b', pid, 1, {'domain': 'gone.x.com', 'server_id': 8})
    st.update_job(gone, status='done')
    assert r.finish_old(prof, nodes) == 1 and st.job(jid)['data']['node_uuid'] == 'barn' and not st.job(gone)['data'].get('node_uuid')
    assert ('bind', 'barn', None) in p.sent and ('PATCH', '/api/nodes', {'uuid': 'barn', 'providerUuid': 'av'}) in p.sent and len(p.sent) == 2
    assert r.finish_old(prof, nodes) == 0                                            # второй раз не трогаем
