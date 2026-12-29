"""Обычный онлайн группы по дням недели и часам и сигнал об отклонении."""
import asyncio
import math

from bot import autopilot as ap, online as on
from tests.test_automation import env, node  # noqa: F401

MON = 1_799_020_800          # понедельник 00:00 UTC
people = lambda t, tz=180: 300 + 200 * math.sin((((t + tz * 60) % 86400) / 3600 - 14) / 24 * 2 * math.pi) + (150 if on.day_of(int(t // 3600), tz) >= 5 else 0)  # noqa: E731


def fill(days, start=MON):
    hs = []
    for t in range(start, start + days * 86400, 1200):
        hs = on.add(hs, round(people(t)), t)
    return hs


def test_monday_is_monday():
    assert on.day_of(MON // 3600, 0) == 0


def test_usual_knows_weekday_and_hour():
    now = MON + 28 * 86400 + 5 * 86400 + 18 * 3600            # суббота, вечер
    hs = fill(33) + []
    u = on.usual(hs, now, 180)
    assert u[2] == 'day' and abs(u[0] - people(now)) < 15 and on.when('day', now, 180) == 'по субботам в это время'
    u = on.usual(fill(4), MON + 4 * 86400 + 600, 180)          # пятница, история — четыре будних дня
    assert u[2] == 'kind' and abs(u[0] - people(MON + 600)) < 15
    assert on.usual(fill(1), MON + 86400 + 600, 180) is None and on.usual([], MON, 0) is None
    a, b = on.usual(hs, now + 1799, 180)[0], on.usual(hs, now + 1801, 180)[0]
    assert abs(a - b) < 1                                       # между часами без ступеньки
    assert len(on.add([[1, 1, 1, 1]], 5, MON)) == 1 and len(fill(40)) == on.KEEP


def test_seed_from_node_history():
    s = on.seed({'a': {'h': [[10, 30, 3], [11, 40, 2]]}, 'b': {'h': [[10, 5, 1], [11, 0, 0]]}, 'c': {}})
    assert s == [[10, 15, 1, 15], [11, 20, 1, 20]]


def run(env, monkeypatch, sens=35):  # noqa: F811
    store, prof, pilot, pl, bot = env
    pid = store.save_profile({**prof, 'auto': {'online_dev': sens, 'tz': 180}})
    prof = store.profile(pid)
    names = ['a', 'b', 'c', 'd', 'e']
    now = MON + 21 * 86400 + 17 * 3600                          # понедельник, 20:00 по Москве
    share = {u: 20 for u in names}
    pilot.put(f'ap:gonl:{pid}', {'s': fill(21)})
    pilot.put(f'ap:onl:{pid}', {u: {'h': [[int(now // 3600) - 24 * d + k, round(people(now - 86400 * d) / 5), 1] for d in (3, 2, 1) for k in (0, 1, 2, 3)]} for u in names})

    def tick(t, k=None, off=()):
        ns = [{**node(u, connected=u not in off), 'usersOnline': 0 if u in off else round(people(t) / 5 * (k or {}).get(u, 1))} for u in share]
        n = len(bot.sent)
        asyncio.run(on.watch(pilot, prof, ns, t, None))
        return ' '.join(x[1] for x in bot.sent[n:])
    return now, tick, pilot, prof


def test_drop_is_told_once_and_back(env, monkeypatch):  # noqa: F811
    now, tick, pilot, prof = run(env, monkeypatch)
    said = [tick(now + m * 180) for m in range(12)]
    assert not any(said)
    low = {'a': 0, 'b': .1, 'c': .3}
    t = now + 3600
    said = [tick(t + m * 180, low) for m in range(25)]
    hit = [i for i, s in enumerate(said) if s]
    assert len(hit) == 1 and 10 <= hit[0] <= 18 and 'меньше обычного' in said[hit[0]] and 'по понедельникам' in said[hit[0]] and '<b>a</b> 0 вместо' in said[hit[0]]
    assert on.brief(pilot.get(f'ap:gonl:{prof["id"]}'), prof, t + 25 * 180)['state'] == 'low'
    said = [tick(t + 4500 + m * 180) for m in range(14)]
    assert sum(bool(s) for s in said) == 1 and 'снова обычный' in ''.join(said)


def test_everywhere_growth_and_off(env, monkeypatch):  # noqa: F811
    now, tick, pilot, prof = run(env, monkeypatch)
    said = ''.join(tick(now + m * 180, dict.fromkeys('abcde', .4)) for m in range(20))
    assert 'Просели почти все ноды' in said
    now, tick, pilot, prof = run(env, monkeypatch)
    said = ''.join(tick(now + m * 180, {'a': 5}) for m in range(20))
    assert 'больше обычного' in said and 'прибавили: <b>a</b>' in said
    now, tick, pilot, prof = run(env, monkeypatch, sens=0)
    assert not any(tick(now + m * 180, dict.fromkeys('abcde', .1)) for m in range(20))


def test_nodes_already_reported_down(env, monkeypatch):  # noqa: F811
    now, tick, pilot, prof = run(env, monkeypatch)
    assert not any(tick(now + m * 180, off=('a', 'b', 'c')) for m in range(20))


def test_view_and_settings(env, monkeypatch):  # noqa: F811
    now, tick, pilot, prof = run(env, monkeypatch)
    tick(now)
    v = on.view(pilot.get(f'ap:gonl:{prof["id"]}'), prof, now)
    assert abs(v['cur'] - v['usual']) < 20 and len(v['today']) == 24 and len(v['week']) == 168 and [x['d'] for x in v['dow']] == list(range(7)) and v['src'] == 's'
    assert v['dow'][5]['avg'] > v['dow'][0]['avg'] and v['dow'][0]['hour'] in (19, 20, 21)
    assert on.view({}, prof, now)['cur'] is None and on.brief({}, prof, now) is None
    q = {'s': [], 'q': fill(8), 'last': [[now, 900, 300]]}
    assert on.pick(q) == 'q' and on.pick({'q': fill(2)}) == 's'
    assert ap.clean_auto({'online_dev': 50}, prof)['online_dev'] == 50 and ap.auto_cfg({})['online_dev'] == 35
    for bad in (True, 10, 'x'):
        try:
            ap.clean_auto({'online_dev': bad}, prof)
            raise AssertionError(bad)
        except ValueError:
            pass


def test_analytics(env, monkeypatch):  # noqa: F811
    now, tick, pilot, prof = run(env, monkeypatch)
    tick(now, dict.fromkeys('abcde', 1.4))
    st, mem = pilot.get(f'ap:gonl:{prof["id"]}'), pilot.get(f'ap:onl:{prof["id"]}')
    ns = [{**node(u, connected=u != 'e'), 'usersOnline': {'a': 300}.get(u, round(people(now) / 5))} for u in 'abcde'] + [{**node('new'), 'usersOnline': 9}]
    v = on.view(st, prof, now, ns, mem)
    t = v['today']                                                    # 20:00 по Москве
    assert [on.day_of(x['t'] // 3600, 180) for x in t] == [0] * 24 and t[20]['t'] == v['now'] and t[20]['v'] == v['cur'] and t[21]['v'] is None
    assert t[21]['f'] > t[21]['u'] * 1.25 and t[19]['f'] is None                        # рост продолжится, но затухает
    f = on.ahead({x[0]: x[1] / x[2] for x in st['s']}, int(now // 3600), 1.4, 180)
    assert len(f) == 24 and abs(f[-1][1] / people(now + 86400) - 1) < .1 and len(v['next']) == 6 and abs(v['peak']['v'] - max(x[1] for x in f)) < 10
    assert all(x is not None for r in v['heat'] for x in r) and max(v['heat'][5]) > max(v['heat'][0])
    assert v['nodes'][0]['diff'] == max((x['diff'] for x in v['nodes']), key=abs) and {x['uuid']: (x['usual'], x['off']) for x in v['nodes']}['new'] == (None, False)
    assert next(x for x in v['nodes'] if x['uuid'] == 'e')['off'] and v['lim'] == [35, 49]
    assert v['rec']['ever']['v'] >= v['rec']['week']['v'] >= v['rec']['day']['v'] >= v['cur']
    st['rec']['s'] = [5000, 10]                                       # рекорд старше истории не теряется
    assert on.view(st, prof, now)['rec']['ever'] == {'v': 5000, 't': 36000}
    e = on.view({}, prof, now)
    assert e['next'] == [] and e['peak'] is None and e['rec']['ever'] is None and e['nodes'] == []
