"""Клиенты: почему не работает, кто тихо пропал, кого задела упавшая нода."""
import asyncio

import pytest

from bot import clients as cl
from bot import guard as gd
from bot.store import Store
from tests.test_guard import DAY, GB, NOW, FakeNotify, data, device, user
from tests.test_guard_rules import iso

LIVE = {'expireAt': iso(NOW + 20 * DAY)}


def u(**kw):
    t = {'lifetimeUsedTrafficBytes': 9 * GB, 'usedTrafficBytes': kw.pop('spent', 0), 'onlineAt': kw.pop('online', None),
         'lastConnectedNodeUuid': kw.pop('node', None)}
    return gd.norm_user({'uuid': 'u1', 'username': 'BOBR_1', 'status': 'ACTIVE', **LIVE, 'userTraffic': t, **kw})


def dev(h='h1aaaaaaaaaa', ua='Happ/4.3.1', platform='Android'):
    return gd.norm_device(device(h, 'u1', ua=ua, platform=platform))


def codes(user_, devs=(), subs=(), trouble=None, base=None):
    r = cl.reasons(user_, list(devs), list(subs), trouble or {}, base or {}, NOW)
    assert all(x['reply'].startswith('Здравствуйте') for x in r)
    return [x['code'] for x in r]


def sub(ago=60, type_='XRAY_JSON', ua='Happ/4.3.1'):
    return {'owner': 'u1', 'at': NOW - ago, 'ip': '', 'ua': ua, 'type': type_, 'rule': 'Браузеры'}


def test_reasons_in_order_of_certainty():
    on = iso(NOW - 5 * 3600)
    assert codes(u(status='EXPIRED', expireAt=iso(NOW - DAY))) == ['expired']
    assert codes(u(expireAt=iso(NOW - DAY))) == ['expired']                      # панель ещё не сменила статус
    assert codes(u(status='DISABLED')) == ['disabled']
    assert codes(u(trafficLimitBytes=5 * GB, spent=5 * GB)) == ['traffic']
    assert codes(u(online=on), [dev()], [sub()]) == ['clean']
    assert codes(u(online=on), [dev()], [sub(60, 'BLOCK', 'Mozilla/5.0'), sub(3600)])[0] == 'app'
    assert 'app' not in codes(u(online=on), [dev()], [sub(60), sub(3600, 'BLOCK', 'Mozilla/5.0')])   # потом взял нормальным приложением
    bad = {'n1': {'name': 'Германия', 'what': 'Не открывается из России'}}
    assert codes(u(online=on, node='n1'), [dev()], [sub()], bad) == ['node']
    assert codes(u(online=iso(NOW - 60), node='n1'), [dev()], [sub()], bad) == ['online', 'node']
    assert codes(u(online=on, hwidDeviceLimit=1), [dev()], [sub()]) == ['devices']
    assert codes(u(online=on, subLastOpenedAt=iso(NOW - 9 * DAY)), [dev()]) == ['stale']


def test_old_app_against_others():
    base = cl.versions([dev(f'h{i:011d}') for i in range(20)] + [dev(ua='Happ/3.1.0')])
    assert cl.outdated(dev(ua='Happ/3.1.0'), base) == 'Happ 3.1.0, у большинства 4.3.1'
    assert cl.outdated(dev(), base) == '' and cl.outdated(dev(ua='Happ/3.1.0', platform='iOS'), base) == ''


def marks(days):
    """Трафик по дням (первый — давний, последний — сегодня) → отметки начала дней и счётчик сейчас."""
    total, h = 0, {}
    for i, mb in enumerate(days):
        h[gd.day_of(NOW - (len(days) - 1 - i) * DAY, 0)] = total
        total += mb * 2**20
    return h, total


@pytest.mark.parametrize('days,lost', [([300] * 6 + [0, 0, 0], True), ([300] * 9, False), ([300] * 7 + [0, 0], False), ([0, 300, 0, 0, 0, 0, 0, 0, 0], False),
                                       ([300, 0, 300, 0, 0, 0, 0, 0, 0], False)])
def test_who_went_silent(days, lost):
    h, used = marks(days)
    ix = gd.index(data([user('u1', 'a', used=used, **LIVE)], []))
    assert bool(cl.lost_now(ix, {'u1': h}, NOW, 0)) == lost
    ix = gd.index(data([user('u1', 'a', used=used, expireAt=iso(NOW - DAY))], []))
    assert not cl.lost_now(ix, {'u1': h}, NOW, 0)      # срок вышел — понятно, почему пропал


def test_common_cause_needs_to_stand_out():
    way = {f'k{i}': [1, 'Германия' if i < 4 else 'Нидерланды', 'MTS' if i % 2 else 'Beeline', 'Happ'] for i in range(20)}
    c = cl.common(['k0', 'k1', 'k2', 'k3'], way)
    assert c['what'] == 'node' and c['n'] == 4 and 'Германия' in cl.common_text(c)
    assert cl.common(['k4', 'k5', 'k6', 'k7'], way) is None        # Нидерланды и так почти у всех


def test_lost_are_told_once_and_leave_when_back(tmp_path):
    store, n = Store(tmp_path / 'db'), FakeNotify()
    pid = store.save_profile({'name': 'M', 'panel_url': 'https://p', 'panel_token': 't', 'guard': {'names': '', 'on': True}})
    prof, g = store.profile(pid), gd.Guard(store, n, ipinfo=lambda ip: {})
    c = g.clients = cl.Clients(store, n, g)
    h, used = marks([300] * 6 + [0, 0, 0])
    g.put(f'guard:traf:{pid}', {'u1': h})
    d = data([user('u1', 'BOBR_1', used=used, description='@vasya1', **LIVE)], [device('h1aaaaaaaaaa', 'u1', ua='Happ/4.3.1')])
    asyncio.run(g.check(prof, NOW, d))
    assert [t for t, *_ in n.sent] == ['client.lost'] and '@vasya1' in n.sent[0][1]
    asyncio.run(g.check(prof, NOW + 2 * DAY, d))
    assert len(n.sent) == 1 and c.view(prof, NOW + 2 * DAY)['lost'][0]['gap'] >= 4
    back = data([user('u1', 'BOBR_1', used=used + GB, **LIVE)], [])
    asyncio.run(g.check(prof, NOW + 2 * DAY + 3600, back))
    assert c.view(prof, NOW + 2 * DAY + 3600)['lost'] == []


def test_impact():
    was = {'a': ('n1', 1000, 'A', '@a'), 'b': ('n1', 1000, 'B', ''), 'c': ('n1', 1000, 'C', ''), 'd': ('n2', 1000, 'D', ''), 'e': ('n1', 1000 - 7200, 'E', '')}
    cur = {'a': ('n2', 2400, 'A', '@a'), 'b': ('n1', 1000, 'B', ''), 'c': ('n1', 2400, 'C', ''), 'd': ('n2', 2400, 'D', '')}
    r = cl.impact({'uuid': 'n1'}, 1010, was, cur)
    assert (r['total'], r['moved'], r['stay'], r['gone']) == (3, 1, 1, 1) and r['who'][0]['name'] == 'B'
    t = cl.impact_text({'name': 'M'}, {**r, 'name': '<de1>'})
    assert '&lt;de1&gt;' in t and 'без VPN: 1' in t
    assert cl.impact({'uuid': 'zz'}, 1010, was, cur) is None


def test_follow_sends_once(tmp_path, monkeypatch):
    store, n = Store(tmp_path / 'db'), FakeNotify()
    g = gd.Guard(store, n, ipinfo=lambda ip: {})
    c = cl.Clients(store, n, g, wait=0)
    t = cl.time.time()
    seq = [{f'k{i}': ('n1', t, f'K{i}', '') for i in range(5)}, {f'k{i}': ('n2', t + 1200, f'K{i}', '') for i in range(4)}]
    monkeypatch.setattr(c, 'people', lambda p: seq.pop(0))
    prof = {'id': 1, 'name': 'M'}

    async def go():
        c.follow(prof, {'uuid': 'n1', 'name': 'de1'})
        c.follow(prof, {'uuid': 'n1', 'name': 'de1'})
        while c._tasks:
            await asyncio.sleep(.01)
    asyncio.run(go())
    assert [x[0] for x in n.sent] == ['node.impact'] and 'перешли на другие ноды: 4' in n.sent[0][1]


def test_live_card_falls_back_to_last_check(tmp_path):
    store, n = Store(tmp_path / 'db'), FakeNotify()
    pid = store.save_profile({'name': 'M', 'panel_url': 'https://p', 'panel_token': 't', 'guard': {'names': '', 'on': True}})
    prof, g = store.profile(pid), gd.Guard(store, n, ipinfo=lambda ip: {})
    c = cl.Clients(store, n, g)

    class Dead:
        def call(self, *_a, **_k):
            raise OSError('нет связи')
    g.panel = lambda p: Dead()
    asyncio.run(g.check(prof, NOW, data([user('u1', 'BOBR_1', used=GB, description='@vasya1', **LIVE)], [device('h1aaaaaaaaaa', 'u1')])))
    assert c.why(prof, 'zzz', NOW) is None
    d = c.why(prof, 'u1', NOW)
    assert not d['fresh'] and d['devices'] == 1 and d['reasons']
    assert [x['key'] for x in c.find(prof, '@VASYA')] == ['u1'] and c.find(prof, 'nobody') == []


def test_old_app_names_every_device():
    base = cl.versions([dev(f'h{i:011d}') for i in range(20)])
    devs = [dev(), {**dev('h2', ua='Happ/3.1.0'), 'model': 'SM-S931B', 'os': '16'}, {**dev('h3', ua='Happ/3.2.0'), 'model': '', 'os': ''}]
    r = next(x for x in cl.reasons(u(online=iso(NOW - 5 * 3600)), devs, [sub()], {}, base, NOW) if x['code'] == 'old')
    assert r['title'].endswith(': 2') and r['text'].split('\n') == ['SM-S931B (Android 16): Happ 3.1.0, у большинства 4.3.1', 'Android: Happ 3.2.0, у большинства 4.3.1']
    assert 'SM-S931B (Android 16), Android.' in r['reply']
    r = next(x for x in cl.reasons(u(), devs[:2], [sub()], {}, base, NOW) if x['code'] == 'old')
    assert r['title'] == 'Старое приложение'
