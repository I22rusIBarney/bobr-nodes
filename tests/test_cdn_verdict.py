"""Нода camp: прямой вход из бана, балансировщик ведёт через CDN — нода рабочая. Смена IP в Bobr Cloud — только своим серверам."""
import asyncio
import json

from bot import checker as ck
from bot import monitor as M
from bot.engine import host_reach
from bot.store import Store

TPL = [{'uuid': 't1', 'name': 'Balancer_lv', 'templateType': 'XRAY_JSON', 'templateJson': {'remnawave': {'injectHosts': [
    {'selector': {'type': 'tagRegex', 'pattern': '^LV$'}, 'tagPrefix': 'lv'}]}, 'routing': {'balancers': [{'tag': 'b', 'selector': ['lv']}]}}}]
NODE = {'uuid': 'n1', 'address': 'camp.ex.com', 'name': 'camp', 'isConnected': True, 'usersOnline': 26, 'configProfile': {'activeInbounds': ['i1', 'i2']}}


def h(u, addr, port, ib, **k):
    return {'uuid': u, 'remark': u, 'address': addr, 'port': port, 'inbound': {'configProfileInboundUuid': ib}, **k}


HOSTS = [h('Latvia 1', 'camp.ex.com', 8443, 'i1', isHidden=True, tags=['LV']), h('Latvia', 'camp.ex.com', 8443, 'i1', xrayJsonTemplateUuid='t1'),
         h('Latvia 1 cdn', 'cdn-camp.ex.com', 443, 'i2', isHidden=True, tags=['LV'])]


def res(sub, direct, cdn):
    return [{'subName': sub, 'groupName': 'Latvia', 'name': f'lv-{i}', 'server': a, 'port': p, 'online': ok, 'lastCheck': 1}
            for i, (a, p, ok) in enumerate((('camp.ex.com', 8443, direct), ('cdn-camp.ex.com', 443, cdn)))]


def rig(tmp_path, **prof):
    st = Store(tmp_path / 'db')
    pid = st.save_profile({'name': 'Barney', 'panel_url': 'https://p', 'panel_token': 't', 'mon_sub': 'https://s.ex.com/a', 'mon_auto': False, **prof})
    mon, said = M.Monitor(st, None, None, {1}), []

    async def say(prof, text, *a, **k):
        said.append(text)
    mon.say = say
    return st, pid, mon, said


def test_cdn_inside_balancer_keeps_node_alive(tmp_path):
    st, pid, mon, _ = rig(tmp_path)
    reach, sub = host_reach(HOSTS, TPL), ck.sub_name(pid)

    def vote(direct, cdn, hosts=HOSTS):
        return mon.votes(st.profile(pid), {1: res(sub, direct, cdn), 2: res(sub, direct, cdn)}, [NODE], hosts, {}, {'t1'}, reach=reach)['camp.ex.com']
    v = vote(False, True)
    assert (v['fail'], v['data'], v['by']['1'][:2]) == (0, 2, [1, 2]) and v['cdn_ok'] and v['direct_ok'] is False
    assert vote(False, False)['fail'] == 2
    assert vote(True, False)['fail'] == 0
    # прямой вход выбирают сами клиенты — тогда CDN его не заменяет
    shown = [{**HOSTS[0], 'isHidden': False}, *HOSTS[1:]]
    assert vote(False, True, shown)['fail'] == 2


def test_waiting_node_recovers_and_says_once(tmp_path, monkeypatch):
    st, pid, mon, said = rig(tmp_path, mon_mode='auto', mon_steps=['mask', 'reip'])
    panel = type('P', (), {'call': lambda s, m, p, b=None: {'/api/nodes': [NODE], '/api/hosts': HOSTS}[p], 'templates': lambda s: TPL})()
    monkeypatch.setattr(M.engine, 'Panel', lambda *a: panel)
    monkeypatch.setattr(M, 'resolve_all', lambda names: {})
    st.set_mon(f'{pid}:camp.ex.com', {'status': 'confirm', 'step': 'reip', 'steps_done': ['mask'], 'tok': 'x', 'uuid': 'n1', 'name': 'camp', 'addr': 'camp.ex.com', 'fails': 9, 'since': 5})
    data = {1: res(ck.sub_name(pid), False, True)}

    async def go():
        for _ in range(12):
            await mon.check_group(st.profile(pid), data)
        for t in list(mon._bg):
            t.cancel()
    asyncio.run(go())
    s = st.mon(f'{pid}:camp.ex.com')
    assert s['status'] == 'ok' and not s.get('step')
    assert sum('клиенты идут через Cloudflare' in x for x in said) == 1 and not any('Bobr Cloud' in x for x in said)


def test_reip_offered_only_for_bobr_cloud(tmp_path, monkeypatch):
    for server, want in ((None, 'gave_up'), (7, 'confirm')):
        d = tmp_path / str(server)
        d.mkdir()
        st, pid, mon, said = rig(d, mon_steps=['reip'])
        st.set(f'hoster:{pid}:camp.ex.com', 'Veesp')
        monkeypatch.setattr(M.svc, 'bot_jobs_by_ip', lambda s, p, server=server: {'camp.ex.com': {'domain': 'camp.ex.com', 'ip': '203.0.113.7', **({'server_id': server} if server else {})}})
        rec = {'status': 'repairing', 'tok': 'x', 'uuid': 'n1', 'name': 'camp', 'addr': 'camp.ex.com', 'steps_done': []}
        asyncio.run(mon.next_step(st.profile(pid), rec))
        assert st.mon(f'{pid}:camp.ex.com')['status'] == want, json.dumps(said, ensure_ascii=False)
        assert any('Veesp' in x and 'у хостера' in x for x in said) == (server is None)
