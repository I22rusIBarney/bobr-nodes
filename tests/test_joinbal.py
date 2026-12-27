"""Балансировщик страны собирает и ноды, которые стояли до него."""
from bot import advisor, engine, joinbal as jb

T = {'tplSE': 'SE', 'tplN': 'NORMAL'}


def N(u, cc, day, ibt='NV', **k):
    return {'uuid': u, 'name': u, 'countryCode': cc, 'createdAt': f'2026-12-{day:02d}', 'viewPosition': day, 'configProfile': {'activeInbounds': [{'uuid': f'i-{u}', 'tag': ibt}]}, **k}


def H(u, node, remark, pos, tags=(), hidden=False, tpl=None):
    return {'uuid': u, 'node': node, 'remark': remark, 'viewPosition': pos, 'tags': list(tags), 'isHidden': hidden, 'xrayJsonTemplateUuid': tpl,
            'inbound': {'configProfileInboundUuid': f'i-{node}'}}


def run(nodes, hosts, squads=None, **k):
    squads = squads or [{'uuid': 's', 'name': 'Base', 'inbounds': [{'uuid': f'i-{n["uuid"]}'} for n in nodes]}]
    return jb.plan(nodes, hosts, T, squads, lambda n: [h for h in hosts if h['node'] == n['uuid']], **k)


NODES = [N('swe', 'SE', 1), N('de1', 'DE', 2), N('barn', 'SE', 20)]
HOSTS = [H('hs', 'swe', '🇸🇪 Швеция быстрая', 1), H('hd', 'de1', '🇩🇪 Germany', 2),
         H('b', 'barn', '🇸🇪 Sweden', 3, tpl='tplSE'), H('hb', 'barn', '🇸🇪 Sweden 1', 4, ['SE', 'NORMAL'], True), H('hc', 'barn', '🇸🇪 Sweden 1 ☁️', 5, ['SE', 'NORMAL'], True)]


def test_like_user_asked():
    [t] = run(NODES, HOSTS, only='SE', new='barn')
    p = {x['uuid']: x for x in t['patch']}
    assert p['hs'] == {'uuid': 'hs', 'remark': '🇸🇪 Sweden 1', 'isHidden': True, 'tags': ['SE', 'NORMAL']}
    assert p['hb'] == {'uuid': 'hb', 'remark': '🇸🇪 Sweden 2'} and p['hc'] == {'uuid': 'hc', 'remark': '🇸🇪 Sweden 2 ☁️'} and 'hd' not in p
    assert t['order'] == ['b', 'hs', 'hd', 'hb', 'hc'] and t['nodes'] == ['swe']            # балансировщик — на место прежнего хоста
    done = [{**h, **p.get(h['uuid'], {})} for h in HOSTS]
    assert run(NODES, done) == []                                                             # собрано — второй раз делать нечего


def test_recommendation_keeps_numbers_inside():
    [t] = run(NODES, HOSTS)                                                                   # без установки: старшая — первая
    assert [x['remark'] for x in t['patch']] == ['🇸🇪 Sweden 1', '🇸🇪 Sweden 2', '🇸🇪 Sweden 2 ☁️']
    own = [{**h, 'remark': 'SE fast'} if h['uuid'] == 'hb' else h for h in HOSTS[:4]]
    assert [x['uuid'] for x in run(NODES, own)[0]['patch']] == ['hs']                         # имя, данное руками, остаётся
    three = [*NODES, N('new', 'SE', 25)]
    full = [H('b', 'barn', '🇸🇪 Sweden', 1, tpl='tplSE'), H('h1', 'swe', '🇸🇪 Sweden 2', 2, ['SE'], True), H('h2', 'barn', '🇸🇪 Sweden 1', 3, ['SE'], True),
            H('h3', 'new', '🇸🇪 Sweden 1', 4, ['SE'], True)]
    assert run(three, [*full[:3], {**full[3], 'remark': '🇸🇪 Sweden 7'}], new='new') == []             # номер свободен — имя как в мастере
    assert run(three, full, new='new')[0]['patch'] == [{'uuid': 'h3', 'remark': '🇸🇪 Sweden 3'}]    # третья: прежние номера на месте
    r = advisor.join_rec([t])
    assert r['names'] == ['swe → 🇸🇪 Sweden'] and 'ещё 1 ноду' in r['title'] and advisor.join_rec([]) is None


def test_nobody_loses_country():
    sq = [{'uuid': 's', 'name': 'Base', 'inbounds': [{'uuid': 'i-swe'}, {'uuid': 'i-barn'}]}, {'uuid': 'v', 'name': 'Vip', 'inbounds': ['i-swe']}]
    [t] = run(NODES, HOSTS, sq)
    assert not t['patch'] and not t['nodes'] and t['left'] == [('swe', 'сквады Vip не видят балансировщик')]


def test_left_alone():
    def one(node=None, **h):
        return run([node or NODES[0], *NODES[1:]], [{**HOSTS[0], **h}, *HOSTS[1:]])
    assert one(isHidden=True) == [] and one(tags=['BN_VIA_X']) == [] and one(isDisabled=True) == []
    assert one(N('swe', 'SE', 1, 'HY2-NV')) == [] and one(N('swe', 'SE', 1, 'XHTTP-NV')) == [] and len(one(N('swe', 'SE', 1, 'XHTTP-XENC-swe'))) == 1
    assert one(N('swe', 'SE', 1, isDisabled=True)) == [] and run(NODES, HOSTS, skip={'swe'}) == []
    assert run(NODES, [{**h, 'xrayJsonTemplateUuid': 'tplN'} if h['uuid'] == 'b' else h for h in HOSTS]) == []      # общий балансировщик
    mixed = [*HOSTS, H('hd2', 'de1', 'x', 9, ['SE'], True)]
    assert run(NODES, mixed) == []                                                            # тег на двух странах


def test_new_host_goes_to_its_country():
    [t] = run(NODES, HOSTS, only='SE', new='barn', near=True)
    assert t['order'] == ['b', 'hs', 'hb', 'hc', 'hd']                                       # место не выбирали — к своей стране
    done = [{**h, 'isHidden': True, 'tags': ['SE'], 'remark': 'SE x'} if h['uuid'] == 'hs' else h for h in HOSTS]
    [t] = run(NODES, [done[0], {**done[2], 'viewPosition': 2}, {**done[1], 'viewPosition': 3}, *done[3:]], only='SE', new='barn', near=True)
    assert not t['nodes'] and t['order'].index('hb') == t['order'].index('b') + 1             # прежняя уже внутри — новая всё равно встаёт рядом
    assert run(NODES, HOSTS, only='SE', new='barn')[0]['order'][-2:] == ['hb', 'hc']           # место выбрали — не спорим


def test_inside_common_balancer_joins_too():
    auto = [{**HOSTS[0], 'isHidden': True, 'tags': ['NORMAL']}, *HOSTS[1:]]
    [t] = run(NODES, auto)
    assert t['nodes'] == ['swe'] and next(x for x in t['patch'] if x['uuid'] == 'hs')['tags'] == ['NORMAL', 'SE']


def test_hand_made_node_is_recognized(monkeypatch):
    """Как в Gisem: нода и хост заведены руками, домены разные, бот о них ничего не знает."""
    dns = {'pl-01.x': {'9.9.9.9'}, 'n09.y': {'9.9.9.9'}, 'relay.y': {'5.5.5.5'}, 'blog.z': {'8.8.8.8'}}
    monkeypatch.setattr(engine, 'resolve_many', lambda hs, timeout=3: {h: dns.get(h, set()) for h in hs})

    def go(addr, shared=False):
        nodes = [{**N('PL-01', 'PL', 1, 'PL-01-HY2'), 'address': 'pl-01.x'}, {**N('blog', 'PL', 20), 'address': 'blog.z'}]
        if shared:
            nodes.append({**N('cz', 'CZ', 5), 'address': 'cz.x', 'configProfile': nodes[0]['configProfile']})
        hosts = [{**H('old', 'PL-01', '🇵🇱 Польша ⚡', 1), 'address': addr}, {**H('bal', 'blog', '🇵🇱 Poland', 2, tpl='t'), 'address': 'blog.z'},
                 {**H('new', 'blog', '🇵🇱 Poland 1', 3, ['PL', 'NORMAL'], True), 'address': 'blog.z'}]

        class P(engine.Panel):
            def __init__(self):
                pass

            def templates(self):
                return [{'uuid': 't', 'templateType': 'XRAY_JSON', 'templateJson': {}}]

            def call(self, m, path, body=None):
                return {'/api/nodes': nodes, '/api/hosts': hosts, '/api/internal-squads': {'internalSquads': [{'uuid': 's', 'name': 'B', 'inbounds': ['i-PL-01', 'i-blog']}]}}[path]
        monkeypatch.setattr(engine, 'balancer_tag_of', lambda j: 'PL')
        return jb.look(P(), {}, only='PL', new='blog', near=True)[0]
    for addr in ('n09.y', 'relay.y'):                      # другой домен того же IP; вовсе чужой IP, но вход есть только на этой ноде
        [t] = go(addr)
        p = {x['uuid']: x for x in t['patch']}
        assert t['nodes'] == ['PL-01'] and p['old'] == {'uuid': 'old', 'remark': '🇵🇱 Poland 1', 'isHidden': True, 'tags': ['PL', 'NORMAL']} and p['new']['remark'] == '🇵🇱 Poland 2'
        assert t['order'] == ['bal', 'old', 'new']
    assert not any(t['nodes'] for t in go('relay.y', shared=True))      # вход на двух нодах — чей хост, неизвестно


def test_left_is_visible():
    r = advisor.join_rec([{'nodes': [], 'label': 'Poland', 'left': [('PL-01', 'сквады Vip не видят балансировщик')]}])
    assert r['blocked'] and 'вне балансировщика' in r['title'] and r['names'] == ['PL-01 — сквады Vip не видят балансировщик']


def test_apply_order():
    sent = []

    class P:
        def call(self, m, path, body):
            sent.append((path, body))
    said = []
    assert jb.apply(P(), run(NODES, HOSTS, new='barn'), HOSTS, said.append) == 3
    assert sent[0][1]['uuid'] == 'hs' and sent[-1][0].endswith('/reorder') and {x['uuid']: x['viewPosition'] for x in sent[-1][1]['hosts']} == {'b': 1, 'hs': 2, 'hd': 3}
    assert any('теперь и swe' in t for t in said)


def test_runner_respects_switch(tmp_path, monkeypatch):
    from bot.runner import Runner
    from bot.store import Store
    r, calls = Runner(Store(tmp_path / 'db'), None, tmp_path / 'l'), []
    monkeypatch.setattr(engine, 'Panel', lambda *a: None)
    monkeypatch.setattr(jb, 'look', lambda *a, **k: (calls.append(k), ([], []))[1])
    prof, node = {'id': 1, 'panel_url': 'u', 'panel_token': 't'}, {'panel_uuid': 'barn', 'domain': 'd'}
    for bal, mode in (({'tag': 'SE', 'join': False}, 'balancer'), ({'tag': 'SE'}, 'simple'), ({'tag': 'SE'}, 'balancer')):
        r.join_country(prof, node, {'domain': 'd', 'ip': '1.1.1.1', 'host': {'mode': mode, 'balancer': bal}}, print)
    assert len(calls) == 1 and calls[0]['only'] == 'SE' and calls[0]['new'] == 'barn'
