"""Сервер лёг совсем — это не блокировка: одно честное сообщение, без «шагов» и покупки; хосты того же сервера молчат."""
import asyncio

import pytest

from bot import checker as ck
from bot import engine
from bot import monitor as M
from bot.store import Store


@pytest.fixture
def rig(tmp_path, monkeypatch):
    store = Store(tmp_path / 'b.db')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'mon_mode': 'auto', 'mon_steps': ['mask', 'script', 'replace']})
    mon = M.Monitor(store, None, None, {1})
    sent, clock, f = [], [1_800_000_000.0], {'tcp': False, 'ssh': False}
    node = {'uuid': 'u', 'name': 'Hy2', 'address': 'can.x', 'isConnected': False, 'isDisabled': False, 'countryCode': 'CA'}
    hosts = [{'uuid': 'c1', 'address': '5.5.5.5', 'port': 443, 'remark': 'Canada'}, {'uuid': 'z', 'address': 'other.x', 'port': 443, 'remark': 'Other'}]

    async def say(prof, text, markup=None, st=None, type_='node.repair', quiet=False, ask=False, line=''):
        sent.append((type_, text, line))

    async def facts(prof, st):
        return {'checkers': [], **f}

    async def nothing(*a, **k):
        return None

    class P:
        def __init__(self, *a):
            pass

        def call(self, m, path):
            return [dict(node)] if path == '/api/nodes' else hosts

        def templates(self):
            return []
    mon.say, mon.facts, mon.investigate, mon.spares.tick, mon.plan_steps = say, facts, nothing, nothing, nothing
    mon.healthy = lambda r: True
    monkeypatch.setattr(engine, 'Panel', P)
    monkeypatch.setattr(M, 'resolve_all', lambda names: {'can.x': {'5.5.5.5'}, 'other.x': {'6.6.6.6'}})
    monkeypatch.setattr(M.time, 'time', lambda: clock[0])
    monkeypatch.setattr('bot.diagnose.verdict', lambda f, every=0: {'code': 'x', 'title': 'T', 'text': 'X', 'fixes': []})

    def cycle(n=1, up=(), **kw):
        node.update(kw)

        async def go():
            for _ in range(n):
                clock[0] += 300
                res = {i: [{'subName': ck.sub_name(pid), 'groupName': r, 'name': r, 'server': a, 'port': 443, 'online': r in up, 'lastCheck': 1}
                           for r, a in (('Hy2', 'can.x'), ('Canada', '5.5.5.5'), ('Other', 'other.x'))] for i in range(2)}
                await mon.check_group(store.profile(pid), res)
                while mon._bg:
                    await asyncio.gather(*list(mon._bg), return_exceptions=True)
        asyncio.run(go())
        return store.mon(f'{pid}:can.x')
    store.save_profile({**store.profile(pid), 'mon_hosts': {'c1': True}})
    return cycle, sent, store, pid, mon, f


def test_dead_server_is_told_once_and_nothing_is_offered(rig):
    cycle, sent, store, pid, mon, f = rig
    st = cycle(5, up=('Other',))
    assert st['status'] == 'gave_up' and st['dead'] and st['cause'] == 'down'
    node_msgs = [x for x in sent if 'Hy2' in x[1]]
    assert len(node_msgs) == 1 and 'не отвечает нигде' in node_msgs[0][1] and 'оплата' in node_msgs[0][2]
    assert not any('Canada' in x[1] for x in sent), sent               # хост на том же сервере — не отдельная беда
    cycle(5, up=('Other',))
    assert len(sent) == len(node_msgs)
    assert 'проверьте оплату' in asyncio.run(mon.action(st['tok'], 'fix'))
    st = cycle(3, up=('Hy2', 'Canada', 'Other'), isConnected=True)     # оплатили — ожил
    assert st['status'] == 'ok' and 'dead' not in st and [x[0] for x in sent][1:] == ['node.ru_up']


def test_alive_but_blocked_after_payment_is_repaired(rig, monkeypatch):
    cycle, sent, store, pid, mon, f = rig
    cycle(5, up=('Other',))
    ran = []

    async def run_step(prof, st, step, cfg):
        ran.append(step)
        raise ValueError('в тесте не чиним')
    mon.run_step = run_step
    f.update(tcp=True, ssh=True)
    st = cycle(1, up=('Other',), isConnected=True)                     # сервер ожил, у чекеров ещё старый замер
    assert not ran and st['dead'] and 'снова на связи' in sent[-1][1]
    n = len(sent)
    st = cycle(M.ALIVE_CHECKS - 2, up=('Other',), isConnected=True)
    assert not ran and len(sent) == n                                   # сказали один раз и ждём
    st = cycle(1, up=('Other',), isConnected=True)                     # замеры свежие, из России закрыт
    assert ran == ['mask', 'script'] and 'dead' not in st and st['cause'] == 'block'
    assert st['status'] == 'confirm' and 'я их не делал' in sent[-1][1]  # оба шага пропущены — не врём, что не помогли


def test_old_question_about_replacement_is_withdrawn(rig):
    cycle, sent, store, pid, mon, f = rig
    st = cycle(5, up=('Other',))
    n = len(sent)
    store.set_mon(f'{pid}:can.x', {**{k: v for k, v in st.items() if k != 'dead'}, 'status': 'confirm', 'step': 'replace', 'steps_done': []})
    st = cycle(1, up=('Other',))
    assert st['status'] == 'gave_up' and st['dead'] and len(sent) == n


def test_reason_and_done_steps():
    assert M.Monitor.tried({'steps_done': ['mask', 'script'], 'tried': ['script']}) == M.STEP_LABEL['script']
    assert M.Monitor.tried({'steps_done': ['mask']}) == ''


def test_revived_server_is_not_repaired_when_it_opens(rig):
    """Случай с sun: сервер полежал и вернулся, из России снова открыт — ни одного шага починки."""
    cycle, sent, store, pid, mon, f = rig
    cycle(5, up=('Other',))
    f.update(tcp=True, ssh=True)

    async def run_step(*a):
        raise AssertionError('чинить нечего')
    mon.run_step = run_step
    cycle(2, up=('Other',), isConnected=True)
    st = cycle(3, up=('Hy2', 'Canada', 'Other'))
    assert st['status'] == 'ok' and 'dead' not in st and 'alive' not in st and sent[-1][0] == 'node.ru_up'


def test_short_outage_is_not_a_block(rig):
    """Сервер перезагружался две проверки: на третьей он уже на связи, а чекеры отстают — это не блокировка."""
    cycle, sent, store, pid, mon, f = rig
    f.update(tcp=True, ssh=True)
    cycle(2, up=('Other',))
    st = cycle(2, up=('Other',), isConnected=True)
    assert not sent and st['status'] == 'ok'
    cycle(1, up=('Hy2', 'Canada', 'Other'))
    assert not sent

    async def run_step(*a):
        raise ValueError('в тесте не чиним')
    mon.run_step = run_step
    cycle(3, up=('Other',))                                             # а настоящая блокировка видна, как и раньше, за три проверки
    assert any('Hy2' in x[1] and 'не проходит проверку' in x[1] for x in sent)
