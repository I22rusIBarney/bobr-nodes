"""Кто видит ноду: дополнения не расширяют круг, выбор сквадов не задевает соседние ноды."""
import copy

import pytest

from bot import engine, squadview as V


class Panel(engine.Panel):
    def __init__(self, hosts, squads):
        self.hosts = {h['uuid']: h for h in hosts}
        self.squads = {k: list(v) for k, v in squads.items()}
        self.calls = []

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if (method, path) == ('GET', '/api/hosts'):
            return copy.deepcopy(list(self.hosts.values()))
        if (method, path) == ('GET', '/api/internal-squads'):
            return {'internalSquads': [{'uuid': k, 'name': k, 'inbounds': [{'uuid': i} for i in v], 'info': {'membersCount': 2}} for k, v in self.squads.items()]}
        if (method, path) == ('PATCH', '/api/hosts'):
            self.hosts[body['uuid']].update(body)
        if (method, path) == ('PATCH', '/api/internal-squads'):
            self.squads[body['uuid']] = list(body['inbounds'])

    def who(self, host):
        return {s for s, ids in self.squads.items() if V.sees(self.hosts[host], s, ids)}


def H(uuid, ib, mode=V.EXCEPT, squads=(), **k):
    return {'uuid': uuid, 'remark': uuid, 'address': uuid + '.example', 'inbound': {'configProfileInboundUuid': ib},
            'internalSquads': {'mode': mode, 'squads': list(squads)}, **k}


def move(p, uuids, squads=True, extra=False):
    cur = {'uuid': 'p1', 'name': 'NV Vision', 'inbounds': [{'uuid': 'old', 'tag': 'Vision-NV'}]}
    prof = {'uuid': 'p2', 'name': 'NV Vision Psiphon', 'inbounds': [{'uuid': 'new', 'tag': 'Vision-NV-PS'}] + ([{'uuid': 'hy', 'tag': 'HY2-Vision-NV-PS'}] if extra else [])}
    pnode = {'uuid': 'n', 'name': 'nl1', 'configProfile': {'activeConfigProfileUuid': 'p1', 'activeInbounds': ['old']}}
    logs = []
    p.move_node(pnode, cur, prof, {'Vision-NV': 'Vision-NV-PS'}, [copy.deepcopy(p.hosts[u]) for u in uuids], logs.append, squads=squads)
    return '\n'.join(logs)


@pytest.mark.parametrize('rule', [(V.ONLY, ['Me']), (V.EXCEPT, ['Base', 'Test'])])
def test_personal_node_stays_personal(rule):
    p = Panel([H('nl1', 'old', *rule), H('de', 'old')], {'Me': ['old'], 'Base': ['old'], 'Test': ['old']})
    log = move(p, ['nl1'], extra=True)
    assert p.who('nl1') == {'Me'} and p.who('de') == {'Me', 'Base', 'Test'}
    assert p.squads == {'Me': ['old', 'new', 'hy'], 'Base': ['old'], 'Test': ['old']}     # чужим сквадам ничего не добавили
    assert 'их не трогаю: «Base», «Test»' in log


def test_common_node_keeps_all_and_neighbours_stay_hidden():
    # на новом профиле уже стоит чужая личная нода; сквад Other новый inbound уже имеет, но нашу ноду не видел
    p = Panel([H('nl1', 'old'), H('priv', 'new')], {'Me': ['old'], 'Base': ['old'], 'Other': ['new']})
    move(p, ['nl1'])
    assert p.who('nl1') == {'Me', 'Base'} and p.who('priv') == {'Other'}


def test_rollback_without_grant_does_not_widen():
    p = Panel([H('nl1', 'old')], {'Me': ['old', 'new'], 'New': ['new']})
    move(p, ['nl1'], squads=False)
    assert p.who('nl1') == {'Me'} and p.squads == {'Me': ['old', 'new'], 'New': ['new']}


def test_old_panel_without_limits_moves_as_before():
    h = H('nl1', 'old')
    del h['internalSquads']
    p = Panel([h], {'Me': ['old'], 'Base': []})
    move(p, ['nl1'])
    assert p.squads == {'Me': ['old', 'new'], 'Base': []}


def test_choose():
    p = Panel([H('nl1', 'i'), H('de', 'i'), H('mine', 'i', V.ONLY, ['Base'])], {'Me': [], 'Base': ['i'], 'Test': ['i']})
    host = lambda: [copy.deepcopy(p.hosts['nl1'])]  # noqa: E731
    assert V.choose(p, host(), ['Me'], lambda t: None) == {'gave': ['Me']}
    assert p.who('nl1') == {'Me'} and p.who('de') == {'Base', 'Test'} and p.who('mine') == {'Base'}  # соседние ноды — как были
    v = V.view(p, host())
    assert [(s['uuid'], s['on']) for s in v['squads']] == [('Me', True), ('Base', False), ('Test', False)] and v['can']
    V.choose(p, host(), ['Me', 'Base', 'Test'], lambda t: None)
    assert p.who('nl1') == {'Me', 'Base', 'Test'} and p.hosts['nl1']['internalSquads'] == {'mode': V.EXCEPT, 'squads': []}
    n = len(p.calls)
    for bad in ([], ['nope']):
        with pytest.raises(engine.StepError):
            V.choose(p, host(), bad, lambda t: None)
    assert not any(m == 'PATCH' for m, *_ in p.calls[n:])


def test_choose_on_older_panels():
    h = H('nl1', 'i')
    del h['internalSquads']
    p = Panel([{**h, 'excludedInternalSquads': []}], {'Me': ['i'], 'Base': ['i']})
    V.choose(p, [dict(p.hosts['nl1'])], ['Me'], lambda t: None)
    assert p.hosts['nl1']['excludedInternalSquads'] == ['Base'] and p.who('nl1') == {'Me'}
    p = Panel([h], {'Me': ['i']})
    with pytest.raises(engine.StepError, match='обновите Remnawave'):
        V.choose(p, [h], ['Me'], lambda t: None)


def test_new_extra_hosts_are_limited_like_main():
    p = Panel([H('nl1', 'new', V.ONLY, ['Me']), H('x', 'hy', address='nl1.example'), H('y', 'hy', address='de.example')], {'Me': ['new', 'hy'], 'Base': ['hy']})
    V.like_main(p, {'nl1'}, [p.hosts['nl1']], {'hy'}, {'nl1.example'}, lambda t: None)
    assert p.who('x') == {'Me'} and p.who('y') == {'Me', 'Base'}


def test_web_node_squads(tmp_path, monkeypatch):
    import asyncio

    from aiohttp.test_utils import TestClient, TestServer

    from bot.access import Access
    from bot.runner import Runner
    from bot.store import Store
    from bot.web import build_web
    from tests.test_tenant_guard import ADMIN, init_data
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't'})
    pl = Panel([H('nl1', 'i', address='192.0.2.7'), H('de', 'i', address='192.0.2.8')], {'Me': ['i'], 'Base': ['i']})
    was = pl.call

    def call(method, path, body=None):
        if path == '/api/nodes':
            return [{'uuid': 'n1', 'name': 'nl1', 'address': '192.0.2.7', 'configProfile': {'activeConfigProfileUuid': 'p1', 'activeInbounds': ['i']}}]
        return was(method, path, body)
    pl.call = call
    monkeypatch.setattr(engine, 'Panel', lambda *a, **k: pl)

    async def go():
        client = TestClient(TestServer(build_web(store, Runner(store, None, tmp_path / 'logs'), '42:TEST', {ADMIN},
                                                 access=Access(store, {ADMIN}), data_dir=tmp_path)))
        await client.start_server()
        try:
            hd, url = {'X-Init-Data': init_data(ADMIN)}, f'/api/profiles/{pid}/nodes/n1/squads'
            r = await (await client.get(url, headers=hd)).json()
            assert r['can'] and r['hosts'] == ['nl1'] and [s['on'] for s in r['squads']] == [True, True]
            r = await (await client.post(url, json={'squads': ['Me']}, headers=hd)).json()
            assert [s['on'] for s in r['squads']] == [True, False]
            assert pl.who('nl1') == {'Me'} and pl.who('de') == {'Me', 'Base'}
            assert (await client.post(url, json={'squads': []}, headers=hd)).status == 400
            assert (await client.get(url.replace('n1', 'zz'), headers=hd)).status == 404
        finally:
            await client.close()
    asyncio.run(go())
