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
