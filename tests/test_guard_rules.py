"""Правила стража: лимит куплен — устройствами распоряжаются как хотят; важны IP сверх лимита, отключённые и трафик."""
import asyncio
import datetime as dt
import json

from bot import guard as gd
from bot.store import Store
from tests.test_guard import CONF, DAY, GB, NOW, FakeGemini, FakeNotify, conn, data, device, nets, user

iso = lambda t: dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat()  # noqa: E731
codes = lambda j: [r['code'] for r in j['reasons']]  # noqa: E731


def test_many_devices_within_the_limit_are_not_a_sign():
    models = ['iPhone 15', 'Redmi Note 14', 'SberBox', 'MacBookPro18,1', 'SM-S921B']
    devs = [device(f'hwid{i:08d}', 'u1', platform=('iOS', 'Android')[i % 2], model=models[i % 5], created=iso(NOW - 600 * i)) for i in range(47)]
    ix = gd.index(data([user('u1', 'big', hwidDeviceLimit=50)], devs))
    j = gd.judge(ix, 'u1', CONF, {}, {}, NOW)
    assert j['reasons'] == [] and j['level'] == '' and not j['over']


def test_active_addresses_over_the_limit():
    ips = [f'31.13.{i}.7' for i in range(5)]
    one = {ip: {'asn': 'AS8359'} for ip in ips}      # все — один оператор, поэтому по сетям не видно
    d = {**data([user('u1', 'a', hwidDeviceLimit=3)], [device('phone0000001', 'u1')]), 'conn': [conn('u1', ip) for ip in ips]}
    ix = gd.index(d)
    j = gd.judge(ix, 'u1', CONF, {}, one, NOW)
    assert codes(j) == ['ips-limit'] and j['level'] == '' and j['over'] and j['addrs'] == 5     # разово — наблюдаем
    mem = {}
    for t in (NOW - 7200, NOW - 3600, NOW):
        mem = gd.remember_conc(mem, ix, one, t)
    j = gd.judge(ix, 'u1', CONF, {}, one, NOW, {'conc': mem})
    assert codes(j) == ['ips-limit!'] and j['reasons'][0]['w'] == 80 and j['level'] == 'warn'
    assert gd.addresses(['31.13.1.7', '31.13.1.99', '2a00:1::1', '2a00:1::2', 'x:y']) == 1       # один телефон


def test_device_of_a_disabled_account():
    on, off = user('u2', 'second', createdAt=iso(NOW - 2 * DAY)), user('u1', 'banned', status='DISABLED', expireAt=iso(NOW + 9 * DAY))
    devs = [device('samehwid0001', 'u1'), device('samehwid0001', 'u2')]
    ix = gd.index(data([off, on], devs))
    j = gd.judge(ix, 'u2', CONF, {}, {}, NOW, {'off': {'u1': [NOW - 5 * DAY, False]}})
    assert j['crit'] and 'создан уже после отключения' in j['reasons'][0]['text']
    # отключили, когда срок уже вышел, — это не бан: сообщить, но не наказывать
    j = gd.judge(ix, 'u2', CONF, {}, {}, NOW, {'off': {'u1': [NOW - 5 * DAY, True]}})
    assert not j['crit'] and 'возможно, это не бан' in j['reasons'][0]['text']
    # просто истёкший — не признак
    ix = gd.index(data([user('u1', 'gone', status='EXPIRED'), on], devs))
    assert not any(c.startswith('ban') for c in codes(gd.judge(ix, 'u2', CONF, {}, {}, NOW)))
    # устройство удалили у отключённого, но бот его помнит
    ix = gd.index(data([off, on], devs[1:]))
    j = gd.judge(ix, 'u2', CONF, {}, {}, NOW, {'hw': {'u1': {'samehwid0001': [NOW - 9 * DAY, NOW - DAY]}}})
    assert codes(j) == ['ban-was:u1'] and not j['crit'] and j['reasons'][0]['w'] == 75


def test_when_disabled_is_remembered():
    ix = lambda st: gd.index(data([user('u1', 'a', status=st, expireAt=iso(NOW + DAY))], []))  # noqa: E731
    mem = gd.remember_off({}, ix('ACTIVE'), NOW)
    assert mem and gd.remember_off(mem, ix('DISABLED'), NOW + 60)['u1'] == [NOW + 60, False]
    assert gd.remember_off({}, ix('DISABLED'), NOW)['u1'] == [None, False]    # отключён ещё до бота
    kept = gd.remember_off({'u1': [NOW, False]}, ix('DISABLED'), NOW + 5 * DAY)
    assert kept['u1'] == [NOW, False]                                         # срок бана вышел позже — всё равно бан


def hist(gb_day):
    return {gd.day_of(NOW - i * DAY, 0): int((8 - i) * gb_day * GB) for i in range(8)}


def test_traffic_against_people_with_as_many_devices():
    users = [user(f'u{i}', f'n{i}') for i in range(24)] + [user('hog', 'hog'), user('fam', 'fam')]
    devs = [device(f'one{i:09d}', f'u{i}') for i in range(24)] + [device('hogphone0001', 'hog')] + [device(f'fam{i:09d}', 'fam') for i in range(12)]
    ix = gd.index(data(users, devs))
    h = {**{f'u{i}': hist(3) for i in range(24)}, 'hog': hist(33), 'fam': hist(30)}
    j = gd.judge(ix, 'hog', CONF, h, {}, NOW)
    assert codes(j) == ['peer'] and 'в 11 раз' in j['reasons'][0]['text'] and j['level'] == 'warn'
    assert gd.judge(ix, 'fam', CONF, h, {}, NOW)['reasons'] == []           # 12 устройств — столько и положено
    assert gd.judge(ix, 'u1', CONF, h, {}, NOW)['reasons'] == []
    few = gd.index(data(users[:5] + users[24:25], devs[:5] + devs[24:25]))
    assert 'peer' not in codes(gd.judge(few, 'hog', CONF, h, {}, NOW))      # сравнивать не с кем


def test_ai_cannot_call_it_sharing_within_the_limit(tmp_path):
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'Main', 'panel_url': 'https://p', 'panel_token': 't', 'guard': {'names': '', 'on': True}})
    prof = store.profile(pid)
    gem = FakeGemini({'verdict': 'sharing', 'confidence': 55, 'summary': 'Много телефонов.', 'action': 'message'})
    g = gd.Guard(store, FakeNotify(), ipinfo=lambda ip: {}, gemini=gem)
    g.put(f'guard:ai:{pid}:u1', {'verdict': 'sharing'})
    g.put(f'guard:strike:{pid}', {'u1': {'2025-11-01': 60, '2025-11-02': 60}})
    devs = [device(f'hwid{i:08d}', 'u1', ip=f'31.{i}.0.1') for i in range(22)] + [device('hwid00000001', 'b')]
    asyncio.run(g.check(prof, NOW, data([user('u1', 'a', hwidDeviceLimit=22), user('b', 'banned', status='DISABLED')], devs)))
    assert g.ai_cached(pid, 'u1') is None and '2025-11-01' not in str(g.get(f'guard:strike:{pid}', {}))   # прежние выводы забыты
    a = asyncio.run(g.ai(prof, 'u1', NOW))
    assert a['verdict'] == 'unclear' and a['action'] == 'none' and 'не превышен' in a['summary']
    sent = json.loads(gem.asked[-1])
    assert sent['linked_accounts'][0]['expired_before_disable'] is False and 'active_addresses_right_now' in sent
    over = {'over': True, 'limit': 3, 'devices': 1}
    assert gd.settle({'verdict': 'sharing', 'action': 'message', 'summary': 'x'}, over)['verdict'] == 'sharing'
