"""Окупаемость нод и настоящая скорость через чекеры."""
import asyncio
import os
import subprocess

import pytest

from bot import econ
from bot import speed as sp
from bot.store import Store

NOW = 1_798_100_000.0
DAY = 86400


def node(u, online=0, used=0, **kw):
    return {'uuid': u, 'name': u, 'address': u + '.example.com', 'usersOnline': online, 'trafficUsedBytes': used, **kw}


def fill(days, fn):
    mem = {}
    for i in range(days, -1, -1):
        for h in (0, 1):
            mem = econ.remember(mem, fn(days - i, h), NOW - i * DAY + h * 60)
    return mem


def test_online_and_traffic_by_day():
    mem = econ.remember({}, [node('a', 10, 100), node('b', 5, None)], NOW)
    mem = econ.remember(mem, [node('a', 30, 400), node('b', 5, None)], NOW + 60)
    mem = econ.remember(mem, [node('a', 20, 50), node('b', 5, None)], NOW + 120)     # счётчик сбросили
    w = econ.week(mem['a'], NOW + 120)
    assert w == {'days': 1, 'peak': 30, 'avg': 20.0, 'bytes': 350}
    assert econ.week(mem[''], NOW)['peak'] == 35
    assert 'a' not in econ.remember(mem, [node('b')], NOW)              # ноды больше нет


def test_view_marks_and_money():
    ns = [node('busy', 95), node('ok', 40), node('empty', 1), node('off', 0, isDisabled=True), node('unknown', 40)]
    mem = fill(4, lambda *_: ns)
    v = econ.view(ns, mem, {'busy': 50000, 'ok': 50000, 'empty': 30000, 'off': 20000}, {'ok': 600}, 100, 200, 150, NOW)
    r = {x['uuid']: x for x in v['rows']}
    assert {k: x['mark'] for k, x in r.items()} == {'busy': 'full', 'ok': '', 'empty': 'idle', 'off': 'off', 'unknown': ''}
    assert r['ok']['kop'] == 60000 and r['ok']['per'] == 1500 and v['kop'] == 160000 and v['waste'] == 50000 and v['unknown'] == 1
    assert v['per_client'] == 800 and v['profit'] == 200 * 15000 - 160000
    assert econ.view(ns, {}, {}, {}, 0, None, 0, NOW)['per_client'] is None


def test_room_forecast():
    mem = fill(10, lambda d, h: [node('a', 40 + 3 * d)])
    v = econ.view([node('a')], mem, {}, {}, 100, None, 0, NOW)
    assert v['room']['top'] == 100 and v['room']['grow'] == 21 and v['room']['days'] == 7     # 70 → 90 по 3 в день
    calm = econ.view([node('a')], fill(10, lambda d, h: [node('a', 40)]), {}, {}, 100, None, 0, NOW)
    assert calm['room']['days'] is None and calm['room']['grow'] == 0


def test_prices_and_match():
    lux = {'src': 'lux', 'price': 60000, 'currency': 'RUB', 'period': '1 month', 'ips': ['1.1.1.1']}
    assert econ.month_kop(lux) == 60000 and econ.month_kop({**lux, 'currency': 'EUR'}) is None and econ.month_kop({**lux, 'period': '3 month'}) == 20000
    got = econ.match([node('a'), node('b')], [lux, {'price_kop': 59000, 'domain': 'b.example.com'}], {'a.example.com': {'1.1.1.1'}})
    assert got == {'a': 60000, 'b': 59000}
    assert econ.clean_cost('1 250,5') == 1250.5 and econ.clean_cost('') is None
    with pytest.raises(ValueError):
        econ.clean_cost('-3')


def test_slots():
    msk = lambda h: 1_798_070_400 - 3 * 3600 + h * 3600 - (1_798_070_400 % DAY)  # noqa: E731
    assert [sp.slot(msk(h)) and sp.slot(msk(h))[-2:] for h in (9, 10, 11, 13, 16, 21, 23)] == [None, '10', '10', None, '16', '21', None]


def test_command_runs_and_parses(tmp_path):
    """Команду выполняем по-настоящему, вместо docker — заглушка: второй адрес нужен, только если первый не ответил."""
    fake = tmp_path / 'docker'
    fake.write_text('#!/bin/sh\ncase "$*" in\n *mirror.yandex*) printf "206 10000000 0.1 1.1";;\n *:10000*cloudflare*) printf "200 10000000 0.2 1.0";;\n'
                    ' *:10001*cloudflare*) printf "200 16000 0.2 12.0"; exit 28;;\n *:10002*cloudflare*) printf "429 0 0.1 0.1";;\n'
                    ' *:10002*cachefly*) printf "200 10000000 0.5 4.5";;\n *) printf "000 0 0.0 12.0"; exit 7;;\nesac\n')
    fake.chmod(0o755)
    out = subprocess.run(['bash', '-c', sp.command([10000, 10001, 10002, 10003])], capture_output=True, text=True,
                         env={**os.environ, 'PATH': f'{tmp_path}:{os.environ["PATH"]}'}).stdout
    base, got = sp.parse(out)
    assert base == 80 and got == {10000: {'mbit': 100.0, 'cut': False}, 10001: {'mbit': 0.0, 'cut': True}, 10002: {'mbit': 20.0, 'cut': False}}


def test_slow_twice_then_back():
    mem = {}
    for _ in range(5):
        mem, s, b = sp.merge(mem, {'a': [{'mbit': 60, 'cut': False}]}, NOW)
        assert not s and not b
    bad = {'a': [{'mbit': 9, 'cut': False}, {'mbit': 2, 'cut': False}]}
    mem, s, _ = sp.merge(mem, bad, NOW)
    assert s == [] and mem['a']['usual'] == 60                      # один раз — ещё не повод
    mem, s, _ = sp.merge(mem, bad, NOW)
    assert s == ['a'] and 'обычно 60' in sp.text({'name': 'M'}, {'a': 'de1'}, mem, s, [], 5)
    mem, s, _ = sp.merge(mem, bad, NOW)
    assert s == [] and sp.view(mem)['a']['slow']                    # второй раз не пишем
    mem, s, b = sp.merge(mem, {'a': [{'mbit': 55, 'cut': False}]}, NOW)
    assert b == ['a'] and 'вернулась' in sp.text({'name': 'M'}, {'a': 'de1'}, mem, [], b, 5)
    assert not sp.is_slow(40, 200) and sp.is_slow(25, 100) and sp.is_slow(3, None)


def test_run_uses_ports_and_skips_weak_checker(tmp_path):
    store = Store(tmp_path / 'db')
    pid = store.save_profile({'name': 'M', 'panel_url': 'https://p', 'panel_token': 't', 'mon_sub': 'https://s/1'})
    store.set_mon(f'{pid}:a', {'uuid': 'ua', 'name': 'de1', 'status': 'ok', 'kind': 'node', 'ports': {'1': 10003, '2': 10001}})
    store.set_mon(f'{pid}:b', {'uuid': 'ub', 'name': 'nl1', 'status': 'down', 'kind': 'node', 'ports': {'1': 10004}})
    sent = []

    class Mon:
        def __init__(self):
            self.store = store
            self.notify = self

        async def emit(self, type_, text, prof=None, markup=None, **kw):
            sent.append(type_)
    s = sp.Speed(Mon())
    asked = {}

    def ask(cid, ports):
        asked[cid] = ports
        return (100.0, {ports[0]: {'mbit': 2.0, 'cut': False}}) if cid == 1 else (3.0, {ports[0]: {'mbit': 0.1, 'cut': True}})
    s.ask = ask
    asyncio.run(s.run(now=NOW))
    asyncio.run(s.run(now=NOW + 60))
    assert asked == {1: [10003], 2: [10001]}                        # упавшую не меряем
    assert sent == ['node.slow'] and sp.view(s.load(pid))['ua']['mbit'] == 2.0      # слабый чекер не в счёт
    t = 1_798_070_400 - (1_798_070_400 % DAY) + 7 * 3600 + 60
    assert s.due(t) and not s.due(t)
    store.save_profile({**store.profile(pid), 'mon_speed': False})
    assert s.groups() == []
