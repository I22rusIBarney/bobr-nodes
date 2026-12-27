"""Разбор нагрузки ноды: часы пика, предел по онлайну, прогноз по диску — и молчание, когда данных мало."""
import math

from bot import autopilot as ap, loadstat as ls
from tests.test_automation import env, node  # noqa: F401

T0 = 1_800_000_000 // 86400 * 86400


def week(f, days=7, disk=None):
    """f(час суток UTC) → (cpu, mem, online)."""
    hs = []
    for h in range(days * 24):
        for m in (0, 20, 40):
            c, me, o = f(h % 24)
            hs = ls.add(hs, {'cpu': c, 'mem': me, 'online': o, 'disk': disk(h / 24) if disk else None}, T0 + h * 3600 + m * 60)
    return hs


day = lambda h: round(30 + 28 * math.sin((h - 9) / 24 * 2 * math.pi))  # noqa: E731 — онлайн, пик в 15 UTC


def test_hours_are_kept_two_weeks():
    hs = week(lambda h: (10, 40, 5), 16)
    assert len(hs) == ls.KEEP and hs[-1]['c'] == [3, 30, 10] and ls.avg(hs[0], 'mem') == 40
    assert ls.add(hs, {'cpu': True, 'mem': None}, T0 + 16 * 86400)[-1] == {'h': hs[-1]['h'] + 1}
    assert len(ls.seed([{'t': T0 + i * 180, 'cpu': 5, 'mem': 6, 'online': 7} for i in range(40)])) == 2


def test_memory_follows_people():
    hs = week(lambda h: (day(h) * .4, 45 + day(h) * .85, day(h)))
    over, people = ls.notes('mem', hs, 420)
    assert over['t'].startswith('Выше 90%') and 'с 19:00 до' in over['s'] or 'с 20:00 до' in over['s'], over   # 12–13 UTC = 19–20 Барнаул
    assert people['t'].startswith('Предел — около 5') and 'Каждые 10 человек' in people['s'], people
    calm, grow = ls.notes('cpu', hs, 0)
    assert 'не доходил' in calm['t'] and grow['t'] == 'Растёт вместе с онлайном'
    lv = ls.report([], hs, {}, 0)['levels']['mem']
    assert 2 <= len(lv) <= 5 and [x['avg'] for x in lv] == sorted(x['avg'] for x in lv)


def test_memory_not_about_people():
    n = ls.notes('mem', week(lambda h: (5, 88 + h % 2, day(h))), 0)
    assert n[-1]['t'] == 'От числа людей почти не зависит' and 'перезагрузку' in n[-1]['s']
    n = ls.notes('mem', week(lambda h: (5, 30 + h % 2, day(h))), 0)
    assert n[-1]['tone'] == 'ok' and 'перезагрузку' not in n[-1]['s']


def test_few_data_says_nothing():
    assert ls.notes('mem', [], 0)[0]['t'] == 'Пока мало данных'
    n = ls.notes('mem', week(lambda h: (5, 50, 20)), 0)                       # онлайн не менялся
    assert 'неизвестно' in n[-1]['t']
    assert ls.report([], [], {}, 0)['levels'] == {'cpu': [], 'mem': []}


def test_disk_forecast():
    n = ls.notes('disk', week(lambda h: (1, 1, 1), 7, lambda d: 70 + d * 1.5), 0)[0]
    assert n['t'] == 'Кончится примерно через 11 дней' and '1,5% в день' in n['s'] and n['tone'] == 'warn'
    assert ls.notes('disk', week(lambda h: (1, 1, 1), 7, lambda d: 70), 0)[0]['t'] == 'Почти не растёт'
    assert 'Прогноз появится' in ls.notes('disk', week(lambda h: (1, 1, 1), 1, lambda d: 70), 0)[0]['t']


def test_span():
    assert ls.span([22, 23, 0, 1, 9]) == (22, 2) and ls.span(list(range(24))) is None and ls.span([]) is None


def test_limits_are_the_same():
    assert ls.LIM == ap.HIGH


def test_panel_loop_fills_hours(env):  # noqa: F811
    import asyncio
    store, prof, pilot, pl, bot = env
    pl.nodes = [{**node('a'), 'usersOnline': 12, 'system': {'info': {'cpus': 1, 'memoryTotal': 100}, 'stats': {'memoryUsed': 50, 'memoryFree': 50, 'loadAvg': [.2]}}}]
    pilot.put(f'ap:load:{prof["id"]}:a', {'at': T0, 'disk': 71, 'cpu': 99})
    for i in range(3):
        asyncio.run(pilot.panel_load(now=T0 + i * 180))
    r = pilot.load_report(prof['id'], 'a', 0)
    assert r['week'] == [{'t': T0, 'cpu': 20, 'mem': 50, 'online': 12, 'disk': 71, 'cpu_max': 20, 'mem_max': 50}] and len(r['day']) == 3
