"""Что считать блокировкой: включена и видна панели, а из России не открывается часами и онлайн просел. Отдельно — частичная, отвал
сервера, выключенная в панели, сомнительная (онлайн на месте) и короткий сбой."""
import asyncio
import json

import pytest

from bot import banlab, blockstats as bs, checker as ck, engine, monitor as M
from bot.store import Store

H = 3600
NOW = 1_800_000_000


def ep(**k):
    return {'addr': 'a', 'start': NOW - 10 * H, 'end': NOW - H, 'cause': 'ru_block', 'fix': '', **k}


def kind(**k):
    e = bs.episodes([ep(**k)])
    bs.mark_kinds(e, NOW)
    return e[0]['kind'] if e else None


def test_kinds():
    assert kind() == 'ban' and kind(usual=40, online=5) == 'ban' and kind(usual=4, online=4) == 'ban'
    assert kind(usual=40, online=38) == 'calm' and kind(usual=40, online=38, how='ip') == 'ban'
    assert kind(end=NOW - 8 * H) == 'blip' and kind(end=NOW - 8 * H, fix='mask') == 'ban'
    assert kind(start=NOW - H, end=None) == 'fresh' and kind(cause='ru_partial') == 'partial'
    for c in ('offline', 'server_off', 'disabled', 'dns'):
        assert kind(cause=c) is None
    both = bs.episodes([ep(cause='ru_partial', end=NOW - 6 * H), ep(start=NOW - 5 * H)])       # началось с части чекеров, стало полной
    bs.mark_kinds(both, NOW)
    assert [e['kind'] for e in both] == ['ban']


def test_rows_name_nodes_and_groups(tmp_path):
    s = Store(tmp_path / 'db')
    a, b = (s.save_profile({'name': n}) for n in ('Первая', 'Вторая'))
    import time
    now = time.time()
    for pid, addr, name in ((a, '45.1.1.1', 'de2'), (b, '45.1.1.2', '')):
        s.watch(pid, [(addr, addr, 'DE')], now - 40 * 86400)
        s.db.execute('UPDATE watch SET last=? WHERE pid=?', (now, pid))
        s.set_mon(f'{pid}:{addr}', {'addr': addr, 'name': name, 'checked_at': now})
    s.block_open(a, '45.1.1.1', now - 5 * 86400, name='de2', cause='ru_block', net24='45.1.1.0/24')
    s.block_open(b, '45.1.1.2', now - 4 * 86400, cause='ru_partial')
    res, blocks, _ = banlab.collect(s, s.profiles(), 90)
    de = res['locations'][0]
    assert de['who'] == [{'name': 'de2 · Первая', 'bans': 1}, {'name': '45.1.1.2 · Вторая', 'bans': 0}] and de['partial'] == 1 and de['episodes'] == 1
    sent = json.dumps(banlab.ai_data(res, blocks), ensure_ascii=False)
    assert 'de2 · Первая: 1' in sent and '45.1.1.2' not in sent and '45.1.x.x · Вторая' in sent
    assert banlab.no_addr('garden.example.com · Первая') == 'garden · Первая'


@pytest.fixture
def rig(tmp_path, monkeypatch):
    store = Store(tmp_path / 'db')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'mon_mode': 'notify', 'mon_sub': 'https://s'})
    mon = M.Monitor(store, None, None, {1})
    sent, clock = [], [float(NOW)]
    node = {'uuid': 'u', 'name': 'nl1', 'address': '198.51.100.9', 'isConnected': True, 'isDisabled': False, 'countryCode': 'NL', 'usersOnline': 40}

    async def say(prof, text, markup=None, st=None, type_='', quiet=False):
        sent.append(type_)

    async def nothing(*a, **k):
        return ''

    async def why(prof, addr):
        return 'rent'

    class P:
        def __init__(self, *a):
            pass

        def call(self, m, path):
            return [dict(node)] if path == '/api/nodes' else [{'uuid': 'h', 'address': node['address'], 'port': 443, 'remark': 'nl1'}]

        def templates(self):
            return []
    mon.say, mon.diagnose_into, mon.investigate, mon.rent_why = say, nothing, nothing, why
    mon.spares.tick = nothing
    mon.healthy = lambda r: True
    monkeypatch.setattr(engine, 'Panel', P)
    monkeypatch.setattr(M, 'resolve_all', lambda names: {})
    monkeypatch.setattr(M.time, 'time', lambda: clock[0])
    h = NOW // H
    store.set(f'ap:onl:{pid}', json.dumps({'u': {'h': [[h - 24 * d + i, 40, 1] for d in (3, 2, 1) for i in range(12)]}}))

    def cycle(*ok, n=1, **kw):
        node.update(kw)

        async def go():
            for _ in range(n):
                clock[0] += 300
                res = {i: [{'subName': ck.sub_name(pid), 'groupName': 'nl1', 'name': 'nl1', 'server': node['address'], 'port': 443, 'online': o, 'lastCheck': 1}]
                       for i, o in enumerate(ok)}
                await mon.check_group(store.profile(pid), res)
                while mon._bg:
                    await asyncio.gather(*list(mon._bg))
        asyncio.run(go())
        rows = store.blocks(0)
        return rows[-1] if rows else None
    return cycle, sent, store, clock


def test_full_block_and_online(rig):
    cycle, sent, *_ = rig
    b = cycle(False, False, False, n=40, usersOnline=6)
    assert b['cause'] == 'ru_block' and b['end'] is None and (b['usual'], b['online']) == (40, 6)
    e = bs.episodes([b])
    bs.mark_kinds(e, NOW + 40 * 300)
    assert e[0]['kind'] == 'ban' and sent == ['node.ru_down']


def test_partial_is_recorded_and_can_become_full(rig):
    cycle, sent, store, _ = rig
    assert cycle(True, True, False, n=5) is None                       # меньше получаса — ещё не запись
    b = cycle(True, True, False, n=3)
    assert b['cause'] == 'ru_partial' and b['end'] is None
    b = cycle(False, False, False, n=6)
    assert b['cause'] == 'ru_block' and len(store.blocks(0)) == 1      # та же запись стала полной
    b = cycle(True, True, True, n=3)
    assert b['end'] and len(store.blocks(0)) == 1


def test_most_but_not_all_checkers_is_partial(rig):
    cycle, *_ = rig
    assert cycle(False, False, True, n=6)['cause'] == 'ru_partial'


def test_offline_with_reason(rig):
    cycle, *_ = rig
    b = cycle(False, False, n=6, isConnected=False)
    assert b['cause'] == 'offline' and b['why'] == 'rent' and not bs.episodes([b])


def test_disabled_node_is_not_a_block(rig):
    cycle, sent, store, clock = rig
    assert cycle(False, False, n=10, isDisabled=True, isConnected=False) is None and not sent
    b = cycle(False, False, n=40, isDisabled=False, isConnected=True)   # включили — вот это уже блокировка
    was = clock[0]
    b = cycle(False, False, n=5, isDisabled=True, isConnected=False)
    assert b['fix'] == 'disabled' and b['end'] == int(was) and b['cause'] == 'ru_block'   # конец — когда ещё была включена
    assert cycle(False, False, n=5)['end'] == int(was) and sent == ['node.ru_down']


def test_old_open_record_of_disabled_node(rig):
    cycle, sent, store, clock = rig
    pid = store.profiles()[0]['id']
    store.set_mon(f'{pid}:198.51.100.9', {'status': 'down', 'fails': 900, 'since': NOW - 15 * 86400, 'addr': '198.51.100.9'})
    store.block_open(pid, '198.51.100.9', NOW - 15 * 86400, cause='ru_block')
    b = cycle(False, isDisabled=True, isConnected=False)
    assert b['cause'] == 'disabled' and b['end'] and not bs.episodes([b])
