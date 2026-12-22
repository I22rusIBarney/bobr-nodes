"""16.0: автодобавление серверов продавца, отдельный IP для выхода, падение онлайна."""
import asyncio
import json
import time

import pytest

from bot import autopilot as ap, exitip as X, upstream as U
from bot.engine import StepError
from bot.store import Store
from tests.test_upstream import SRC, Panel, cfg


def head(name):
    return cfg(name, '0.0.0.0')


SUB = [cfg('DE', '1.0.0.1'), head('⬇️ Обходы белых списков ⬇️'), cfg('LTE 1', '1.0.0.2'), cfg('LTE 2', '1.0.0.3'), head('Другое'), cfg('US', '1.0.0.4')]


def test_sections_and_names():
    items = U.items_of(SUB)
    s = U.sections(items)
    assert [(x['name'], len(x['keys'])) for x in s] == [('Вся подписка', 4), ('⬇️ Обходы белых списков ⬇️', 2), ('Другое', 1)]
    src = {'auto': {'on': True, 'section': s[1]['key'], 'title': 'Белый список'}, 'links': [{'key': 'lte 1'}]}
    assert U.auto_picks(src, items, {'Белый список 1'}) == ([{'key': 'lte 2', 'host': '', 'name': 'Белый список 2'}], '')
    assert U.auto_picks({**src, 'ignored': ['lte 2']}, items, set()) == ([], '')
    picks, err = U.auto_picks({**src, 'auto': {**src['auto'], 'section': 'нет', 'name': 'Старый'}}, items, set())
    assert not picks and 'Старый' in err


class Notify:
    def __init__(self):
        self.sent = []

    async def emit(self, t, text, *a, **k):
        self.sent.append((t, text))


def setup(tmp_path, monkeypatch, auto):
    store, pl, n = Store(tmp_path / 'b.db'), Panel(), Notify()
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't'})
    sid = store.save_upstream({'pid': pid, 'url': 'https://s/x', 'hwid': 'h', 'every': 60, 'links': [], 'inbound': SRC['inbound'], 'auto': auto})
    sub = {'v': SUB}
    monkeypatch.setattr(U, '_get', lambda *a: (200, json.dumps(sub['v']).encode(), {}))
    ups = U.Upstreams(store, n)
    ups.panel = lambda prof: pl
    return store, pl, n, sid, sub, ups


def test_auto_add_hide_return(tmp_path, monkeypatch):
    store, pl, n, sid, sub, ups = setup(tmp_path, monkeypatch, {'on': True, 'section': '⬇️ обходы белых списков ⬇️', 'title': 'Белый список'})
    r = asyncio.run(ups.refresh(sid))
    assert r['added'] == ['Белый список 1', 'Белый список 2'] and len(store.upstream(sid)['links']) == 2
    assert {h['remark'] for h in pl.hosts.values()} == {'Белый список 1', 'Белый список 2'} and 'добавлены новые' in n.sent[-1][1]
    assert asyncio.run(ups.refresh(sid))['added'] == [] and len(pl.hosts) == 2          # второй раз не добавляет
    sub['v'] = SUB[:3] + SUB[4:]                                                        # LTE 2 пропал
    asyncio.run(ups.refresh(sid))
    lte = next(ln for ln in store.upstream(sid)['links'] if ln['key'] == 'lte 2')
    assert lte['gone_at'] and not pl.hosts[lte['host']].get('isDisabled')               # сразу не трогаем
    x = store.upstream(sid)
    for ln in x['links']:
        if ln['key'] == 'lte 2':
            ln['gone_at'] -= 2 * 86400
    store.save_upstream(x)
    asyncio.run(ups.refresh(sid))
    assert pl.hosts[lte['host']]['isDisabled'] and 'выключены' in n.sent[-1][1]
    sub['v'] = SUB
    asyncio.run(ups.refresh(sid))
    assert not pl.hosts[lte['host']]['isDisabled'] and 'вернулись' in n.sent[-1][1]
    assert 'gone_at' not in next(ln for ln in store.upstream(sid)['links'] if ln['key'] == 'lte 2')
    del pl.hosts[lte['host']]                                                           # человек удалил хост в панели
    asyncio.run(ups.refresh(sid))
    assert asyncio.run(ups.refresh(sid))['added'] == [] and len(pl.hosts) == 1


def test_added_links_survive_failed_sync(tmp_path, monkeypatch):
    store, pl, n, sid, sub, ups = setup(tmp_path, monkeypatch, {'on': True, 'section': '', 'title': ''})
    monkeypatch.setattr(U, 'sync', lambda *a: (_ for _ in ()).throw(StepError('таймаут')))
    assert not asyncio.run(ups.refresh(sid))['ok']
    assert len(store.upstream(sid)['links']) == len(pl.hosts) == 4


# ───────── выход ─────────
class Node:
    def __init__(self, ips, reach=(), snat=True):
        self.ips, self.reach, self.snat, self.ip, self.cmds = list(ips), set(reach), snat, '', []

    def run(self, cmd, timeout=60):
        self.cmds.append(cmd)
        if 'awk' in cmd and 'addr show scope global' in cmd:
            return 0, '\n'.join(self.ips)
        if 'IP_ADDED' in cmd:
            self.ips.append(cmd.split('ip addr add ')[1].split('/')[0])
            return 0, 'IP_ADDED'
        if 'XIP_SAVED' in cmd:
            self.ip = cmd.split(f'echo ')[2].split(' ')[0]
            return 0, 'XIP_SAVED'
        if 'rm -f ' + X.FILE in cmd:
            self.ip = ''
            return 0, ''
        if '--interface' in cmd and 'who --interface' in cmd:
            ip = cmd.split('who --interface ')[1].split(')')[0]
            return 0, 'XIP_SEEN ' + (ip if ip in self.reach else 'none')
        if 'ip addr del' in cmd:
            self.ips.remove(cmd.split('ip addr del ')[1].split('/')[0])
            return 0, ''
        return 0, f'XIP_SET {self.ip}\nXIP_SEEN ' + (self.ip if self.ip and self.snat else self.ips[0])


A, B, C = '45.10.10.1', '45.10.10.2', '45.10.10.3'


def test_exit_ip():
    n = Node([A, B, C], {B, C})
    st = X.turn_on(n, A, '', {B}, lambda t: None)               # B занят входом — берёт C
    assert st['on'] and st['ip'] == C
    assert not X.turn_off(n, lambda t: None)['on']
    for ips, reach, want, used, word in (([A], (), '', set(), 'второго'), ([A, B], (B,), B, {B}, 'вход'), ([A, B], (), B, set(), 'не получилось'),
                                         ([A], (), '10.0.0.1', set(), 'публичный')):
        with pytest.raises(StepError, match=word):
            X.turn_on(Node(ips, reach), A, want, used, lambda t: None)
    n = Node([A], ())
    with pytest.raises(StepError):
        X.turn_on(n, A, B, set(), lambda t: None)
    assert n.ips == [A]                                         # добавленный нерабочий адрес снят
    n = Node([A, B], {B}, snat=False)
    with pytest.raises(StepError, match='вернул как было'):
        X.turn_on(n, A, '', set(), lambda t: None)
    assert n.ip == '' and n.ips == [A, B]


# ───────── онлайн ─────────
def test_online_drop(tmp_path):
    store = Store(tmp_path / 'b.db')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't'})
    a = ap.Autopilot.__new__(ap.Autopilot)
    a.store, said = store, []

    async def say(prof, text, markup=None, type_=''):
        said.append((type_, text))
    a.say, a.button = say, lambda: None
    prof, t0 = store.profile(pid), int(time.time() // 3600) * 3600

    def tick(now, x, y, **k):
        nodes = [{'uuid': u, 'name': u, 'address': u, 'usersOnline': v, 'isConnected': True, **(k if u == 'x' else {})} for u, v in (('x', x), ('y', y))]
        asyncio.run(a.online_drop(prof, nodes, now))
    for d in (3, 2, 1):
        for h in range(4):
            tick(t0 - d * 86400 + h * 3600, 60, 50)
    tick(t0, 10, 50)
    tick(t0 + 1800, 10, 50)
    assert not said                                             # ещё рано
    tick(t0 + 2760, 10, 50)
    assert len(said) == 1 and said[0][0] == 'node.online' and 'Онлайн 10' in said[0][1]
    tick(t0 + 3000, 10, 50)
    assert len(said) == 1
    tick(t0 + 3700, 58, 50)
    assert len(said) == 2 and 'вернулся' in said[1][1]
    for m in range(0, 90, 10):                                  # упало на всех нодах — дело не в этой
        tick(t0 + 7200 + m * 60, 5, 5)
    assert len(said) == 2
