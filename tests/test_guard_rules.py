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
    assert codes(j) == ['peer'] and '33.0 ГБ в сутки' in j['reasons'][0]['text'] and 'от 15.0 ГБ' in j['reasons'][0]['text'] and j['level'] == 'warn'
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


def test_silent_when_ai_says_the_client_is_fine(tmp_path):
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'Main', 'panel_url': 'https://p', 'panel_token': 't', 'guard': {'names': '', 'on': True, 'ai': True}})
    prof, n = store.profile(pid), FakeNotify()
    gem = FakeGemini({'verdict': 'honest', 'confidence': 62, 'summary': 'Второй VPN.', 'action': 'watch'})
    g = gd.Guard(store, n, ipinfo=lambda ip: {'holder': 'M247'}, gemini=gem)

    def d(ip, server=False):
        ds = [device('phone0000001', 'u1', ua='NewApp/1', platform='', model='', ip=ip)]
        if server:
            ds.append(device('3x-ui-server-0001', 'u1', ua='3x-ui-outbound-sub/1.0', platform='', model=''))
        return data([user('u1', 'a', hwidDeviceLimit=10)], ds)
    asyncio.run(g.check(prof, NOW, d('84.20.4.225')))
    f = g.get(f'guard:last:{pid}', {})['found'][0]
    assert n.sent == [] and f['calm'] and f['ai'] == 'честный клиент' and len(gem.asked) == 1
    assert list(g.get(f'guard:daily:{pid}', {}).values())[0]['warn'] == 0
    asyncio.run(g.check(prof, NOW + 3600, d('84.20.9.9')))            # у чужого VPN другой выход — тот же признак
    assert n.sent == [] and len(gem.asked) == 1 and g.get(f'guard:last:{pid}', {})['found'][0]['calm']
    asyncio.run(g.check(prof, NOW + 7200, d('84.20.9.9', server=True)))   # критичный факт — пишем, что бы ни решила нейросеть
    assert len(n.sent) == 1 and not g.get(f'guard:last:{pid}', {})['found'][0]['calm']


def test_ai_agrees_or_is_silent_then_we_write(tmp_path):
    for answer in ({'verdict': 'relay', 'confidence': 70, 'summary': 'x', 'action': 'watch'}, None):
        store = Store(tmp_path / f'{bool(answer)}.sqlite')
        pid = store.save_profile({'name': 'Main', 'panel_url': 'https://p', 'panel_token': 't', 'guard': {'names': '', 'on': True, 'ai': True}})
        n = FakeNotify()
        g = gd.Guard(store, n, ipinfo=lambda ip: {'holder': 'M247'}, gemini=FakeGemini(answer) if answer else None)
        asyncio.run(g.check(store.profile(pid), NOW, data([user('u1', 'a')], [device('phone0000001', 'u1', ua='NewApp/1', platform='', model='', ip='84.20.4.225')])))
        assert len(n.sent) == 1


def test_uxway_is_an_ordinary_app():
    ix = gd.index(data([user('u1', 'a')], [device('phone0000001', 'u1', ua='UXway/iPhone17,3/1.2.3', platform='IOS', model='iPhone17,3', ip='84.20.4.225')]))
    j = gd.judge(ix, 'u1', CONF, {}, {'84.20.4.225': {'holder': 'CDNEXT Datacamp Limited'}}, NOW)
    assert [r['w'] for r in j['reasons']] == [15] and j['level'] == ''


def test_shared_cdn_node_and_operator_addresses_are_not_links():
    users = [user('u1', 'a'), user('u2', 'b', status='DISABLED')] + [user(f'm{i}', f'm{i}') for i in range(6)]
    cf, home, many, host, node = '162.159.98.3', '188.186.4.36', '31.13.1.7', '5.9.1.1', '9.9.9.1'
    d = {**data(users, []), 'conn': [conn(u, ip) for ip in (cf, home, host, node) for u in ('u1', 'u2')]
         + [conn(u['uuid'], many) for u in users], 'own': {node}}
    ix = gd.index(d)
    info = {host: {'holder': 'HETZNER-AS', 'asn': 'AS24940'}}
    assert gd.relay({}, cf) and gd.relay({}, '172.71.219.40') and not gd.relay({}, home)      # Cloudflare — и без справки о владельце
    assert [ip for ip in (cf, home, many, host, node) if gd.same_ip(ix, ip, info)] == [home]
    assert [c for c in codes(gd.judge(ix, 'u1', CONF, {}, info, NOW)) if c.startswith('ban')] == ['ban-ip:u2']


def test_same_gigabytes_count_once():
    users = [user(f'u{i}', f'n{i}') for i in range(24)] + [user('fam', 'fam', hwidDeviceLimit=7), user('hog', 'hog')]
    devs = [device(f'one{i:09d}', f'u{i}') for i in range(24)] + [device(f'fam{i:09d}', 'fam') for i in range(5)] + [device('hogphone0001', 'hog')]
    ix = gd.index(data(users, devs))
    jump = lambda base, last: {gd.day_of(NOW - i * DAY, 0): int(((8 - i) * base + (last - base if i == 0 else 0)) * GB) for i in range(8)}  # noqa: E731
    h = {**{f'u{i}': hist(3) for i in range(24)}, 'fam': jump(13, 28.4), 'hog': jump(33, 70)}
    conf = {**CONF, 'day_gb': 25, 'spike': 2}
    j = gd.judge(ix, 'fam', conf, h, {}, NOW)
    assert set(codes(j)) == {'day', 'spike'} and j['score'] == max(r['w'] for r in j['reasons']) and j['level'] == ''         # 7 мест куплено, 5 занято — это не много
    j = gd.judge(ix, 'hog', conf, h, {}, NOW)
    assert set(codes(j)) == {'peer', 'day', 'spike'} and j['score'] == max(r['w'] for r in j['reasons']) and j['level'] == 'warn'
    assert sum(1 for r in j['reasons'] if r.get('same')) == 2


def test_headline_does_not_ask_for_red_when_there_is_none():
    base = {'limit': 3, 'devices': 2, 'conn_list': [], 'device_list': [], 'links': [], 'level': 'crit', 'daily': 20 * GB, 'much': 10 * GB}
    f = gd.facts({**base, 'reasons': [{'crit': False}]})
    assert f['tone'] == 'warn' and 'красное' not in f['title'] and 'критичный' not in f['todo']
    assert 'красное' in gd.facts({**base, 'reasons': [{'crit': True}]})['title']


def test_nodes_of_other_groups_of_the_owner_are_own(tmp_path):
    s = Store(str(tmp_path / 'g.db'))
    a, b = (s.save_profile({'name': n, 'owner_tg': 1, 'panel_url': 'https://' + n, 'panel_token': 't'}) for n in 'ab')
    g = gd.Guard(s, FakeNotify())
    g.put(f'guard:nodes:{b}', ['9.9.9.1'])
    assert g.own_ips(s.profile(a)) == {'9.9.9.1'}
