"""Запасные ноды: убрать в резерв, поставить вместо заблокированной, вернуть; состояние панели после — как было."""
import asyncio
import copy

import pytest

from bot import engine, monitor as M, spare as S
from bot.engine import StepError
from bot.store import Store

IP = {'A': '45.10.0.1', 'B': '45.10.0.2', 'S': '45.10.0.3', 'T': '45.10.0.4'}


class P:
    def __init__(self):
        self.nodes = [{'uuid': k, 'name': 'n' + k, 'address': ip, 'isConnected': True, 'countryCode': 'FI' if k == 'T' else 'DE',
                       'configProfile': {'activeInbounds': ['i' + k]}} for k, ip in IP.items()]
        self.hosts = [{'uuid': 'h' + k, 'remark': k, 'address': ip, 'port': 443, 'viewPosition': i, 'isDisabled': False, 'isHidden': k != 'S',
                       'tags': ['AUTO'] if k != 'S' else ['OLD'], 'inbound': {'configProfileInboundUuid': 'i' + k}} for i, (k, ip) in enumerate(IP.items())]
        self.hosts.append({'uuid': 'bal', 'remark': 'Авто', 'address': IP['A'], 'port': 443, 'viewPosition': 9, 'xrayJsonTemplateUuid': 't', 'inbound': {'configProfileInboundUuid': 'iA'}})
        self.squads = {'sq': ['iA', 'iB'], 'other': ['iB']}
        self.tpl, self.fail, self.writes = {'remnawave': {'injectHosts': [{'selector': {'type': 'tagRegex', 'pattern': 'AUTO'}}]}}, '', 0

    def templates(self):
        return [{'uuid': 't', 'templateJson': self.tpl}]

    def place_hosts(self, mine, place, log):
        self.placed = (mine, place['after'])

    def h(self, k):
        x = next(x for x in self.hosts if x['uuid'] == 'h' + k)
        return x['isDisabled'], x['isHidden'], x['tags']

    def call(self, m, path, b=None):
        if m == 'GET':
            if path == '/api/nodes':
                return copy.deepcopy(self.nodes)
            if path == '/api/hosts':
                return copy.deepcopy(self.hosts)
            sq = [{'uuid': u, 'name': u, 'inbounds': [{'uuid': i} for i in v]} for u, v in self.squads.items()]
            return {'internalSquads': sq} if path.endswith('squads') else next(x for x in sq if path.endswith('/' + x['uuid']))
        self.writes += 1
        if self.fail and self.fail == path:
            self.fail = ''
            raise StepError('панель оборвалась')
        if path == '/api/hosts':
            next(x for x in self.hosts if x['uuid'] == b['uuid']).update(b)
        else:
            self.squads[b['uuid']] = b['inbounds']


@pytest.fixture
def env(tmp_path):
    s = Store(tmp_path / 'b.db')
    return s, s.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'mon_sub': 'https://s/x'}), P()


def test_mark_and_back(env):
    s, pid, p = env
    was = copy.deepcopy(p.hosts)
    S.mark(p, s, pid, 'S', print)
    assert p.h('S')[0] and not p.h('A')[0] and S.idle(s, pid) == {'S'}
    S.mark(p, s, pid, 'S', print)
    assert p.writes == 1
    S.unmark(p, s, pid, 'S', print)
    assert p.hosts == was and not s.get(f'spare:{pid}')


def test_mark_refuses(env):
    s, pid, p = env
    s.set_mon(f'{pid}:{IP["A"]}', {'status': 'down', 'uuid': 'A'})
    with pytest.raises(StepError, match='недоступна'):
        S.mark(p, s, pid, 'A', print)
    s.save_upstream({'pid': pid, 'url': 'https://s', 'name': 'x', 'via': {'hosts': ['hB']}, 'links': []})
    with pytest.raises(StepError, match='продавца'):
        S.mark(p, s, pid, 'B', print)
    p.hosts = [h for h in p.hosts if h['uuid'] in ('hS',)]
    with pytest.raises(StepError, match='других рабочих'):
        S.mark(p, s, pid, 'S', print)
    with pytest.raises(StepError, match='нет своих хостов'):
        S.mark(p, s, pid, 'T', print)
    assert not p.writes


def spares(s, blocked=(), said=None):
    said = said if said is not None else []

    async def say(prof, text):
        said.append(text)

    async def check(ip, tries=0):
        return None if ip in blocked and blocked[ip] is None else {'blocked': ip in blocked}
    return S.Spares(s, say, check, lambda prof, n: n['address']), said


def test_life_cycle(env):
    s, pid, p = env
    for u in ('S', 'T'):
        S.mark(p, s, pid, u, print)
    idle, prof, blocked = copy.deepcopy((p.hosts, p.squads)), s.profile(pid), {IP['S']: 1}
    sp, said = spares(s, blocked)
    t = 1_800_000_000
    key = f'{pid}:{IP["A"]}'
    go = lambda now: asyncio.run(sp.tick(prof, p, p.nodes, now))  # noqa: E731
    go(t)
    assert len(said) == 1 and 'не открывается из России' in said[0]                        # суточная проверка резерва
    s.set_mon(key, {'status': 'down', 'uuid': 'A', 'name': 'nA', 'kind': 'node', 'data': 3})
    go(t + 60)
    # своя страна заблокирована — встала запасная из другой; теги, видимость и сквад — как у заблокированной
    assert p.h('T') == (False, True, ['AUTO']) and p.h('S')[0] and p.squads == {'sq': ['iA', 'iB', 'iT'], 'other': ['iB']}
    assert p.placed == (['hT'], 'hA') and not p.h('A')[0] and len(said) == 2 and 'Страна другая' in said[1]
    v = {x['uuid']: x for x in S.view(s, pid, p.nodes)['nodes']}
    assert v['T']['for'] == 'nA' and v['S']['ok'] is False and v['A']['why']
    go(t + 120)
    assert len(said) == 2
    s.set_mon(key, {'status': 'ok', 'uuid': 'A', 'kind': 'node', 'data': 3})
    go(t + 1000)
    s.set_mon(key, {'status': 'down', 'uuid': 'A', 'kind': 'node', 'data': 3})
    go(t + 2000)                                                                            # снова упала — час заново
    s.set_mon(key, {'status': 'ok', 'uuid': 'A', 'kind': 'node', 'data': 3})
    go(t + 3000)
    go(t + 4700)
    assert len(said) == 2
    go(t + 6700)
    assert len(said) == 3 and 'снова в резерве' in said[2] and (p.hosts, p.squads) == idle
    # та же страна, если жива, — первой; видимый хост остаётся видимым, свои теги запасной не теряются
    blocked.clear()
    next(h for h in p.hosts if h['uuid'] == 'hB')['isHidden'] = False
    s.set_mon(f'{pid}:{IP["B"]}', {'status': 'gave_up', 'uuid': 'B', 'name': 'nB', 'data': 3})
    go(t + 7000)
    assert p.h('S') == (False, False, ['OLD', 'AUTO']) and p.h('T')[0]
    s.set_mon(f'{pid}:{IP["B"]}', {'status': 'replaced', 'uuid': 'B', 'data': 0})
    go(t + 7100)
    assert p.h('S')[0] and 'заменена новой' in said[-1]


def test_node_removed_and_panel_breaks(env):
    s, pid, p = env
    S.mark(p, s, pid, 'S', print)
    idle, prof = copy.deepcopy((p.hosts, p.squads)), s.profile(pid)
    sp, said = spares(s, {})
    s.set_mon(f'{pid}:{IP["A"]}', {'status': 'down', 'uuid': 'A', 'name': 'nA', 'data': 3})
    p.fail = '/api/hosts'
    asyncio.run(sp.tick(prof, p, p.nodes, 1e9))
    assert (p.hosts, p.squads) == idle and 'не получилось' in said[-1] and not S.load(s, pid)['swaps']
    S.save(s, pid, {**S.load(s, pid), 'tried': {}})
    asyncio.run(sp.tick(prof, p, p.nodes, 1e9 + 10))
    assert not p.h('S')[0]
    p.nodes = [n for n in p.nodes if n['uuid'] != 'A']
    asyncio.run(sp.tick(prof, p, p.nodes, 1e9 + 20))
    assert not p.h('S')[0] and not S.load(s, pid)['nodes'] and 'осталась работать' in said[-1]


def test_unsure_and_ignored(env):
    s, pid, p = env
    S.mark(p, s, pid, 'S', print)
    sp, said = spares(s, {IP['S']: None})
    w = p.writes
    s.set_mon(f'{pid}:{IP["A"]}', {'status': 'down', 'uuid': 'A', 'data': 3})
    asyncio.run(sp.tick(s.profile(pid), p, p.nodes, 1e9))
    s.set_mon(f'{pid}:{IP["A"]}', {'status': 'ignored', 'uuid': 'A', 'data': 3})
    sp2, _ = spares(s, {})
    asyncio.run(sp2.tick(s.profile(pid), p, p.nodes, 1e9 + 9999))
    assert p.writes == w and not said                                                       # не уверены или «не трогать» — ничего не делаем


def test_tag_by_uuid_is_noticed(env):
    s, pid, p = env
    S.mark(p, s, pid, 'S', print)
    p.tpl = {'remnawave': {'injectHosts': [{'selector': {'type': 'uuids', 'values': ['hA']}}]}}
    assert 'поимённо' in S.swap_in(p, s, pid, 'A', 'S', 1e9, print)[0]


def test_monitor_hook_and_web(env, tmp_path, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    from bot.access import Access
    from bot.runner import Runner
    from bot.web import build_web
    from tests.test_tenant_guard import ADMIN, init_data
    s, pid, p = env
    monkeypatch.setattr(engine, 'Panel', lambda *a, **k: p)
    mon = M.Monitor(s, None, None, {1})
    seen = []

    async def tick(prof, panel, nodes):
        seen.append(len(nodes))
    mon.spares.tick = tick
    assert mon.ip_of(s.profile(pid), p.nodes[0]) == IP['A']

    async def go():
        await mon.check_group(s.profile(pid), {}, count=False)
        await mon.check_group(s.profile(pid), {})
        await asyncio.sleep(0)
        assert seen == [4]
        c = TestClient(TestServer(build_web(s, Runner(s, None, tmp_path / 'logs'), '42:TEST', {ADMIN}, access=Access(s, {ADMIN}), data_dir=tmp_path)))
        await c.start_server()
        try:
            hd, url = {'X-Init-Data': init_data(ADMIN)}, f'/api/profiles/{pid}/spares'
            d = await (await c.post(url, json={'uuid': 'S', 'on': True}, headers=hd)).json()
            assert [n['uuid'] for n in d['nodes'] if n['on']] == ['S'] and p.h('S')[0]
            assert (await c.post(url, json={'uuid': 'zz', 'on': True}, headers=hd)).status == 400
            d = await (await c.post(url, json={'uuid': 'S', 'on': False}, headers=hd)).json()
            assert not any(n['on'] for n in (await (await c.get(url, headers=hd)).json())['nodes']) and not p.h('S')[0]
        finally:
            await c.close()
    asyncio.run(go())
