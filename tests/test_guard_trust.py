"""Страж: сканеры и госсети, свои сети, доверие, повторные нарушения, подтверждение и ограниченный сквад."""
import asyncio
import datetime as dt

import pytest

from bot import guard as gd, guardx as gx
from bot.store import Store
from tests.test_guard import CONF, DAY, GB, NOW, FakeNotify, data, device, user

iso = lambda t: dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat()  # noqa: E731
day = lambda t: gd.day_of(t, 0)  # noqa: E731


def sub(owner, at, ip='5.5.5.5', ua='Happ/3.1'):
    return {'owner': owner, 'at': at, 'ip': ip, 'ua': ua, 'type': 'XRAY_JSON', 'rule': ''}


def score(d, ex=None, conf=CONF, hist=None, info=None, k='u1'):
    return gd.judge(gd.index(d), k, conf, hist or {}, info or {}, NOW, ex or {})


def codes(f):
    return {gx.sign_of(r['code']) + ('!' if r['code'].endswith('!') else '') for r in f['reasons']}


def test_nets():
    n = gx.Nets(['10.0.0.0/24', '10.0.1.0/24', '5.5.5.5', '2a00::/32', 'мусор', '0.0.0.0/0'])
    assert '10.0.1.77' in n and '5.5.5.5' in n and '2a00::1' in n and '::ffff:5.5.5.5' in n
    assert '10.0.2.0' not in n and '9.9.9.9' not in n and '' not in n and not gx.Nets()
    assert gx.clean_nets(' 1.2.3.4/24, 1.2.3.4\nRostelecom Office\n1.2.3.4') == '1.2.3.0/24\n1.2.3.4\nRostelecom Office'
    for bad in ('0.0.0.0/0', 'abc', '1.2.3.999'):
        with pytest.raises(ValueError):
            gx.clean_nets(bad)
    with pytest.raises(ValueError):
        gx.gov_list('<html>404</html>')


def test_scout():
    old = iso(NOW - 40 * DAY)
    fetch = {'fetch': {'u1': {f'd{i}': 4 for i in range(9)}}}
    d = data([user('u1', 'spy', createdAt=old)], [])
    f = score(d, fetch)
    assert codes(f) == {'scout'} and not f['level'] and 'ни разу' in f['reasons'][0]['text']       # забытое приложение — не повод писать
    d['subs'] = [sub('u1', NOW - 3600, ip='77.77.77.77', ua='')]
    f = score(d, {**fetch, 'subip': {'u1': {'77.77.77.77': NOW - 3600}}, 'gov': ['77.77.77.77']})
    assert codes(f) == {'scout!'} and f['level'] == 'warn' and 'госсети' in f['reasons'][0]['text']
    hist = {'u1': {day(NOW - i * DAY): 5 * GB for i in range(8)}}
    busy = data([user('u1', 'man', used=6 * GB, createdAt=old)], [])
    assert not score(busy, fetch, hist=hist)['reasons']                                            # пользуется — не сканер
    idle = data([user('u1', 'man', used=5 * GB, createdAt=old)], [])
    assert codes(score(idle, fetch, hist=hist)) == {'scout'}
    assert not score(idle, fetch)['reasons']                                                       # истории трафика нет — молчим
    assert not score(data([user('u1', 'x', status='EXPIRED', createdAt=old)], []), fetch)['reasons']
    assert not score(d, fetch, conf={**CONF, 'scout': False})['reasons']
    w = score(busy, {'subip': {'u1': {'77.77.77.77': NOW}}, 'gov': ['77.77.77.77']})
    assert codes(w) == {'gov'} and not w['level']                                                  # клиент на работе в госучреждении


def test_remember_fetch_counts_days():
    d = data([user('u1', 'a')], [])
    mem = {}
    for i in range(20, -1, -1):
        now = NOW - i * DAY
        d['subs'] = [sub('u1', now - 60), sub('u1', now - 120)]
        for t in (now, now + 60):
            mem = gx.remember_fetch(mem, gd.index(d), t, day)
    assert len(mem['u1']) == gx.FETCH_DAYS and set(mem['u1'].values()) == {2}


def test_quiet_sharing_rate_and_cdn():
    info = {f'9.0.{i}.1': {'holder': f'NET{i}', 'asn': f'AS{i}'} for i in range(5)}
    d = data([user('u1', 'a', hwidDeviceLimit=2, used=GB)], [])
    d['conn'] = [{'owner': 'u1', 'ip': ip, 'last': NOW, 'node': 'n'} for ip in info]
    hourly = lambda per: {'hourly': {'u1': [[NOW - (24 - i) * 3600, int(i * per * GB)] for i in range(25)]}}  # noqa: E731
    conc = {'conc': {'u1': [[NOW - i * 3600, 5, 5, []] for i in range(5)]}}
    assert codes(score(d, {**conc, **hourly(.5)}, info=info)) == {'nets-limit!', 'flat'}
    assert not score(d, {**conc, **hourly(.001)}, info=info)['level']                               # почти нет трафика — не раздача
    assert not score(d, conc, info={ip: {'holder': 'CLOUDFLARENET', 'asn': ip} for ip in info})['reasons']
    e = data([user('u1', 'a', used=GB)], [])
    assert codes(score(e, hourly(60))) >= {'rate'}
    assert 'rate' not in codes(score(data([user('u1', 'a', trafficLimitBytes=GB)], []), hourly(60)))
    assert gx.fast_hours([[NOW - 7200, 0], [NOW - 5400, 25 * GB], [NOW - 60, 900 * GB]], NOW, 40)[0] == 2   # 25 ГБ за полчаса — это 50 ГБ/ч
    assert gx.fast_hours([[NOW - 9 * 3600, 0], [NOW, 900 * GB]], NOW, 40) == (0, 0.0)              # между отметками 9 часов — не судим


def test_trust_and_repeat():
    hist = {'u1': {day(NOW - i * DAY): (50 - i) * GB for i in range(8)}}
    devs = [device(f'n{i:010d}', 'u1', created=iso(NOW - 3600), ua='', platform='', model='') if i < 1 else device(f'n{i:010d}', 'u1', created=iso(NOW - 3600)) for i in range(4)]
    mk = lambda age, used=60 * GB: data([user('u1', 'a', used=used, createdAt=iso(NOW - age * DAY))], devs)  # noqa: E731
    lv = lambda age, ex=None: (lambda f: (f['trust'], f['score'], f['level']))(score(mk(age), ex, hist=hist))  # noqa: E731
    assert lv(200) == ('trusted', 50, '') and lv(30) == ('usual', 50, 'warn') and lv(1)[0] == 'new'
    st = {'strike': {'u1': {day(NOW - 5 * DAY): 60, day(NOW - 3 * DAY): 60}}}
    assert lv(200, st) == ('usual', 70, 'warn')
    mem = gx.remember_strikes({'u1': {day(NOW - 40 * DAY): 50}, 'u2': {day(NOW): 10}}, [{'key': 'u2', 'score': 70}], NOW, day)
    assert mem == {'u2': {day(NOW): 70}}
    muted = score(mk(30), hist=hist, conf={**CONF, 'mute': ['burst']})
    assert muted['score'] == 20


SQ = 'aaaaaaaa-0000'


class Panel:
    def __init__(self):
        self.u, self.writes, self.broken = {'uuid': 'u1', 'username': 'reseller', 'activeInternalSquads': [{'uuid': 's1'}, {'uuid': 's2'}]}, [], False

    def call(self, m, path, body=None):
        if m == 'GET':
            return dict(self.u)
        if self.broken:
            raise RuntimeError('HTTP 500')
        self.writes.append(body)
        if path == '/api/users':
            self.u['activeInternalSquads'] = [{'uuid': x} for x in body['activeInternalSquads']]


@pytest.fixture
def env(tmp_path, monkeypatch):
    s = Store(tmp_path / 'b.db')
    pid = s.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'guard': {'names': '', 'on': True, 'auto': 'limit', 'squad': SQ}})
    n, p = FakeNotify(), Panel()
    monkeypatch.setattr(gd.Guard, 'panel', staticmethod(lambda prof: p))
    return gd.Guard(s, n, ipinfo=lambda ip: {'holder': 'OFFICE-NET'}), s.profile(pid), n, p


def bad(**kw):
    return {**data([user('u1', 'reseller', **kw)], [device('3x-ui-server-0001', 'u1', ua='3x-ui-outbound-sub/1.0', platform='', model='')])}


def test_limit_and_release(env):
    g, prof, n, p = env
    run = lambda h, d: asyncio.run(g.check(prof, NOW + h * 3600, d))  # noqa: E731
    run(0, bad())
    run(1, {**bad(), 'conn_err': 'нода молчит'})
    assert not p.writes                                                      # данные неполные — никого не наказываем
    run(2, bad())
    assert p.u['activeInternalSquads'] == [{'uuid': SQ}] and 'ограниченный' in n.sent[-1][1]
    clean = lambda: data([user('u1', 'reseller')], [])  # noqa: E731
    for h in range(3, 3 + gx.RELEASE_CHECKS - 1):
        run(h, clean())
    assert len(p.writes) == 1
    run(40, bad())                                                            # снова попался — счёт заново
    for h in range(41, 41 + gx.RELEASE_CHECKS):
        run(h, clean())
    assert p.u['activeInternalSquads'] == [{'uuid': 's1'}, {'uuid': 's2'}] and 'ограничение снято' in n.sent[-1][1]
    assert not g.get(f'guard:limited:{prof["id"]}', {})


def test_limit_by_hand(env):
    g, prof, n, p = env
    p.broken = True
    assert asyncio.run(g.act(prof, 'u1', 'limit')).startswith('❌') and not g.get(f'guard:limited:{prof["id"]}', {})
    p.broken = False
    asyncio.run(g.act(prof, 'u1', 'limit'))
    p.u['activeInternalSquads'] = [{'uuid': 'other'}]                         # сквад сменили руками — не перетираем
    assert 'снято' in asyncio.run(g.act(prof, 'u1', 'free')) and p.u['activeInternalSquads'] == [{'uuid': 'other'}]


def test_trusted_is_not_punished(env):
    g, prof, n, p = env
    d = lambda: bad(used=60 * GB, createdAt=iso(NOW - 300 * DAY))  # noqa: E731
    g.put(f'guard:traf:{prof["id"]}', {'u1': {day(NOW - i * DAY): (59 - i) * GB for i in range(1, 8)}})
    asyncio.run(g.check(prof, NOW, d()))
    asyncio.run(g.check(prof, NOW + 3600, d()))
    assert len(n.sent) == 1 and 'давний клиент' in n.sent[0][1] and not p.writes


def test_own_nets_gov_and_feedback(env):
    g, prof, n, p = env
    d = data([user('u1', 'a')], [device('h1aaaaaaaaaa', 'u1', ip='1.1.1.1', ua='', platform='Linux')])
    for nets in ('1.1.1.0/24', 'office-net'):
        x = {**prof, 'guard': {**prof['guard'], 'nets': nets}}
        dd = {**d, 'own': set()}
        g.crunch(x, dd, NOW)
        assert '1.1.1.1' in dd['own']
    calls = []

    def fetch(url):
        calls.append(url)
        return '\n'.join(f'77.{i}.0.0/16' for i in range(60))
    g._fetch, g._gov = fetch, None
    g.put('guard:gov', {})
    assert '77.7.1.1' in g.gov_nets(NOW) and '78.0.0.1' not in g.gov_nets(NOW + 7200) and len(calls) == 1
    g._fetch = lambda url: 1 / 0
    assert '77.7.1.1' in g.gov_nets(NOW + 2 * DAY)                             # не обновился — работает прежний
    g.put(f'guard:last:{prof["id"]}', {'found': [{'key': 'u1', 'signs': ['burst', 'repeat']}]})
    for _ in range(2):
        asyncio.run(g.act(prof, 'u1', 'ok'))
    assert g.get(f'guard:fp:{prof["id"]}', {}) == {'burst': 1}


def test_settings():
    p = {'guard': {}}
    with pytest.raises(ValueError, match='сквад'):
        gd.clean({'auto': 'limit'}, p)
    c = gd.clean({'squad': SQ, 'auto': 'limit', 'nets': '1.2.3.4', 'mute': ['day', 'day'], 'hour_gb': 0}, p)
    assert c['auto'] == 'limit' and c['mute'] == ['day'] and gd.clean({'squad': ''}, {'guard': c})['auto'] == 'off'
    with pytest.raises(ValueError):
        gd.clean({'mute': ['server']}, p)
