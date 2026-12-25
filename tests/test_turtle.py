"""TurtleGuard: сервер API подделан по его документации (https://turtleguard.cloud/docs/api)."""
import asyncio
import json
import uuid

import httpx
import pytest

from bot import autopilot as ap_mod, engine, hosters, luxhost as lx, services as svc, turtle as tg
from bot.runner import Runner
from tests import test_luxhost as T
from tests.test_luxhost import iso, run, web

PLANS = {'countries': [{'code': 'ca', 'country': 'Канада', 'city': 'Торонто', 'available': True, 'in_stock': True},
                       {'code': 'de', 'country': 'Германия', 'city': 'Франкфурт', 'available': True, 'in_stock': False},
                       {'code': 'fi', 'country': 'Финляндия', 'available': False}],
         'plans': [{'id': 'p-1', 'name': 'Mini', 'cpu': 1, 'ram_gb': 2, 'disk_gb': 20, 'traffic_gb': None, 'price_monthly': 500, 'currency': 'USD', 'country_prices': {'ca': 650}},
                   {'id': 'p-2', 'name': 'Без валюты', 'price_monthly': 1}]}
IMAGES = {'images': [{'os_key': 'debian-12', 'name': 'Debian 12', 'is_active': True}, {'os_key': 'ubuntu-24.04', 'name': 'Ubuntu 24.04 LTS', 'is_active': True}]}


class Fake:
    """lose — сколько платных ответов потерять (запрос при этом выполнен)."""

    def __init__(self):
        self.vm, self.bal, self.calls, self.lose, self.paid, self.keys, self.err = {}, 5000, [], 0, 0, {}, None

    def add(self, ip, days, status='running', **kw):
        i = str(uuid.uuid4())
        self.vm[i] = {'id': i, 'hostname': 'host', 'display_name': '', 'region': 'ca', 'status': status, 'public_ipv4': ip, 'expires_at': iso(days),
                      'auto_renew': False, 'price_monthly': 650, 'currency': 'USD', 'root_password': 'S3cret-tg', **kw}
        return i

    def __call__(self, r):
        path, b = r.url.path.removeprefix('/api/v1'), json.loads(r.content or b'null')
        if r.method != 'GET':
            self.calls.append((r.method, path, b))
        assert r.headers['authorization'] == 'Bearer crp_token1'
        no = lambda s, c: httpx.Response(s, json={'error': {'code': c, 'message': 'english'}})  # noqa: E731
        if self.err:
            return no(*self.err)
        if path == '/cloud/plans':
            return httpx.Response(200, json=PLANS)
        if path == '/cloud/cloud-images':
            return httpx.Response(200, json=IMAGES)
        if path == '/billing/balance':
            return httpx.Response(200, json={'currency': 'USD', 'balance': self.bal, 'accounts': []})
        if path == '/cloud/vms' and r.method == 'GET':
            return httpx.Response(200, json={'vms': [{k: v for k, v in x.items() if k != 'root_password'} for x in self.vm.values()]})
        if path == '/cloud/vms':
            dup = b['idempotency_key'] in self.keys
            if not dup:
                self.paid += 650
                self.keys[b['idempotency_key']] = self.add('45.9.9.9', 30, hostname=b['hostname'], root_password='S3cret-new')
            out = {'vm_id': self.keys[b['idempotency_key']], 'ip': '45.9.9.9', 'price': 650, 'currency': 'USD', 'duplicate': dup}
        else:
            i, _, what = path.removeprefix('/cloud/vms/').partition('/')
            if i not in self.vm:
                return no(404, 'not_found')
            s, out = self.vm[i], {'ok': True}
            if not what:
                return httpx.Response(200, json={'vm': {k: v for k, v in s.items() if k != 'root_password'}, 'live': {}, 'root_password': s['root_password']})
            if what == 'renew':
                if self.bal < 650:
                    return no(402, 'billing.insufficient_funds')
                dup = b['token'] in self.keys
                if not dup:
                    self.keys[b['token']], self.paid = 1, self.paid + 650
                    s.update(expires_at=iso(33), status='running')
                out = {'expires_at': s['expires_at'], 'duplicate': dup, 'charged': 0 if dup else 650}
            elif what == 'auto-renew':
                s['auto_renew'] = b['on']
            elif what == 'profile':
                s['display_name'] = b['name']
            elif what == 'password':
                s['root_password'] = b['password']
            elif what == 'reinstall':
                s['root_password'] = b['root_password']
            elif s['status'] == 'suspended':
                return no(402, 'cloud.suspended')
        if self.lose:
            self.lose -= 1
            raise httpx.ReadTimeout('поздно')
        return httpx.Response(200, json=out)


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    f.lux = T.Fake()
    init = lx.Lux.__init__
    monkeypatch.setattr(lx.Lux, '__init__', lambda self, key, transport=None: init(self, key, httpx.MockTransport(f if isinstance(self, tg.Turtle) else f.lux)))
    monkeypatch.setattr(tg.Turtle, 'PAUSE', 0)
    return f


env0 = T.env


@pytest.fixture
def env(env0):
    env0[0].set('luxhost_key', '')
    env0[0].set('turtle_key', 'crp_token1')
    return env0


def test_client(fake):
    c = tg.Turtle('crp_token1')
    p = run(c.products())
    assert [(x['id'], x['price'], x['place'], x['os']['slug']) for x in p] == [('p-1:ca', 650, 'Канада, Торонто', 'ubuntu-24.04')]   # нет мест, закрыта, без валюты — не показываем
    assert 'трафик без лимита' in p[0]['specs'] and 'CPU 1' in p[0]['specs']
    a = fake.add('45.0.0.1', 3)
    s = run(c.servers())[0]
    v = lx.view(s)
    assert (v['id'], v['hoster'], v['state'], v['country'], v['price_text'], v['days_left']) == ('tg-' + a, 'TurtleGuard', 'on', 'ca', '6.50 $', 3.0)
    fake.lose = 1                                                     # ответ потерялся: повтор с тем же token, списание одно
    assert run(c.renew(a))['expiresAt'] > iso(30) and fake.paid == 650 and len({x[2]['token'] for x in fake.calls}) == 1 and len(fake.calls) == 2
    fake.lose, fake.calls = 2, []
    assert run(c.buy(p[0], 'bnodes-1', True))['id'] in fake.vm and fake.paid == 1300 and len(fake.calls) == 3
    b = fake.calls[0][2]
    assert (b['plan_id'], b['region'], b['os_key'], b['hostname'], b['idempotency_key']) == ('p-1', 'ca', 'ubuntu-24.04', 'bnodes-1', 'bnodes-1') and len(b['root_password']) > 20
    assert run(c.set_password(a))['password'] == fake.vm[a]['root_password'] != 'S3cret-tg'
    run(c.reinstall(a))
    assert lx.access(run(c.server(a)))['password'] == fake.calls[-1][2]['root_password']
    fake.bal = 0
    with pytest.raises(lx.LuxError, match='не хватает денег'):
        run(c.renew(a))
    fake.err = (403, 'auth.scope')
    with pytest.raises(lx.LuxError, match='Управление VPS'):
        run(c.servers())
    with pytest.raises(lx.LuxError, match='TurtleGuard не подключён'):
        tg.Turtle('')
    with pytest.raises(lx.LuxError, match='непонятно'):               # незнакомый ответ — не «серверов нет»
        tg.rows({'что-то': 1}, 'vms')
    assert tg.rows({'vms': None}, 'vms') == []


def test_states():
    st = lambda s, **k: lx.view(tg.norm({'id': 'x', 'status': s, 'expires_at': iso(5), **k}))['state']  # noqa: E731
    assert [st(s) for s in ('running', 'stopped', 'suspended', 'creating', 'reinstalling', 'migrating', 'deleting', 'error')] == \
        ['on', 'off', 'unpaid', 'busy', 'busy', 'busy', 'other', 'other']
    x = lx.link([tg.norm({'id': 'x', 'status': 'stopped', 'public_ipv4': '45.0.0.1', 'expires_at': '2099-01-01T00:00:00.123456789Z'})], [{'address': '45.0.0.1'}], {}, None)[0]
    assert x['risk'] == '' and x['days_left'] > 1000                  # выключен сам — это не про оплату
    assert hosters.split('abc') == (lx.Lux, 'abc') and hosters.split('tg-abc') == (tg.Turtle, 'abc') and hosters.split('lux-abc') == (lx.Lux, 'abc')


def test_unpaid_node(env, fake, tmp_path):
    """Случай с Hy2: у чужого раньше хостера кончилась оплата — бот называет причину сам."""
    store, pid, ap, _ = env
    fake.add('45.0.0.1', -1, 'suspended')
    prof, ap.runner = store.profile(pid), Runner(store, None, tmp_path)
    assert run(ap.rent_why(prof, '45.0.0.1')) == 'rent' and store.get(f'hoster:{pid}:45.0.0.1') == 'TurtleGuard'
    said = []

    async def say(p, text, markup=None, type_=''):
        said.append(text)
    ap.say = say
    run(ap.check_lux(prof))
    assert 'TurtleGuard' in said[0] and 'срок аренды вышел, без оплаты сервер удалят' in said[0] and 'LuxHost' not in said[0]
    out = run(ap.lux_down(prof, [{'uuid': 'u', 'name': 'Hy2', 'address': '45.0.0.1'}], 3))
    assert 'не оплачен' in out[0]


def test_hung_reset(env, fake, tmp_path, monkeypatch):
    store, pid, ap, _ = env
    a = fake.add('45.0.0.1', 9)

    async def closed(*x, **k):
        return False
    monkeypatch.setattr(ap_mod, 'port_open', closed)
    monkeypatch.setattr(ap_mod, 'auto_cfg', lambda p: {'lux_restart': True})
    ap.runner = Runner(store, None, tmp_path)
    assert 'перезапускаю' in run(ap.lux_down(store.profile(pid), [{'uuid': 'u', 'name': 'N', 'address': '45.0.0.1'}], 3))[0]
    assert fake.calls == [('POST', f'/cloud/vms/{a}/reset', None)]


def test_one_silent(env, fake):
    """Один хостер отказал — серверы другого видны, ими можно управлять."""
    store, pid, ap, _ = env
    store.set('luxhost_key', 'lux_k')
    fake.lux.add('a', '45.0.0.1', 5)
    fake.err = (401, 'auth.invalid_token')
    r = run(ap.lux_rent(store.profile(pid)))
    assert [x['id'] for x in r['servers']] == ['lux-a'] and 'TurtleGuard: токен не подошёл' in r['error']


def test_web(env, fake, tmp_path, monkeypatch):
    from bot.pcache import CACHE
    store, pid, ap, nodes = env
    monkeypatch.setattr(CACHE, 'peek', lambda prof, what: nodes)
    a = fake.add('45.0.0.1', 2)
    made = []

    async def nocat(*x, **k):
        raise RuntimeError

    async def check(store_, p, doms, n, warns=None):
        return doms
    monkeypatch.setattr(svc, 'load_catalog', nocat)
    monkeypatch.setattr(svc, 'check_domains', check)
    real = tg.Turtle.settle
    monkeypatch.setattr(tg.Turtle, 'settle', lambda self, sid, auto: real(self, sid, auto, 3, 0))

    async def fn(call):
        u = f'/api/profiles/{pid}/rent'
        d = (await call('GET', u))[1]
        assert [x['id'] for x in d['servers']] == ['tg-' + a] and d['servers'][0]['hoster'] == 'TurtleGuard'
        assert (await call('POST', f'{u}/tg-{a}/renew'))[1]['message'].startswith('Продлено до') and fake.paid == 650
        assert (await call('POST', f'{u}/tg-{a}/autorenew', {'value': True}))[1]['auto_renew'] and fake.vm[a]['auto_renew']
        assert (await call('POST', f'{u}/tg-{a}/power', {'do': 'restart'}))[0] == 200 and fake.calls[-1][1].endswith('/reboot')
        assert (await call('POST', f'{u}/tg-{a}/rename', {'name': 'Hy2'}))[0] == 200 and fake.vm[a]['display_name'] == 'Hy2'
        assert (await call('GET', f'{u}/tg-{a}/state'))[1]['state'] == 'on'
        assert (await call('POST', f'{u}/tg-nope/renew'))[0] == 404
        s, d = await call('POST', '/api/check/turtle')
        assert d['ok'] and 'С нодами: 1' in d['message']
        order = {'h': 'tg', 'id': 'p-1:ca', 'term': 1, 'unit': 'month', 'price': 650, 'currency': 'USD', 'auto': True}
        assert (await call('POST', '/api/lux/buy', {**order, 'price': 500}))[0] == 400 and fake.paid == 650
        fake.lose = 1
        tok = (await call('POST', '/api/lux/buy', order))[1]['tok']
        for _ in range(50):
            st = (await call('GET', '/api/lux/buy/' + tok))[1]
            if st['state'] == 'ready':
                break
            await asyncio.sleep(.02)
        new = st['server']['id'][3:]
        assert st['state'] == 'ready' and fake.paid == 1300
        for _ in range(50):
            if fake.vm[new]['auto_renew']:
                break
            await asyncio.sleep(.02)
        assert fake.vm[new]['auto_renew']
        assert [x['id'] for x in (await call('GET', '/api/lux?h=tg'))[1]['servers'] if not x['busy']] == ['tg-' + new]
        s, d = await call('POST', '/api/deploy/own', {'pid': pid, 'lux_id': 'tg-' + new, 'country': 'CA', 'domain': 'ca1.example.com', 'squads': ['s1']})
        assert s == 200, d
        for _ in range(100):
            if store.job(d['ids'][0])['status'] in ('done', 'failed'):
                break
            await asyncio.sleep(.05)
        assert (await call('GET', f'/api/jobs/{d["ids"][0]}'))[1]['lux_name'] == 'TurtleGuard'
    web(store, Runner(store, None, tmp_path / 'logs', deploy=lambda n, *x: made.append(n) or 'готово'), ap, tmp_path, fn)
    assert (made[0]['ip'], made[0]['ssh_user'], made[0]['ssh_password']) == ('45.9.9.9', 'root', 'S3cret-new')
    assert store.get(f'hoster:{pid}:ca1.example.com') == 'TurtleGuard'


def test_failed_create(env, fake, tmp_path):
    store, pid, ap, _ = env
    fake.add('', 30, 'error', hostname='bnodes-t1')
    store.set('lux:buys', json.dumps({'t1': {'state': 'ok', 'at': __import__('time').time(), 'name': 'bnodes-t1', 'h': 'tg-'}}))

    async def fn(call):
        d = (await call('GET', '/api/lux/buy/t1'))[1]
        assert d['state'] == 'failed' and 'вернуться на баланс' in d['note']
    web(store, Runner(store, None, tmp_path / 'logs'), ap, tmp_path, fn)


def test_unknown_password(env, fake, tmp_path, monkeypatch):
    """TurtleGuard не знает пароль root: бот не сдаётся, а предлагает поставить новый."""
    store, pid, ap, nodes = env
    a = fake.add('45.0.0.1', 9, root_password='')

    class R:
        def __init__(self, node, lf):
            self.n = node

        def run(self, cmd, timeout=0):
            if self.n.get('ssh_password') != fake.vm[a]['root_password']:
                raise engine.StepError('SSH не принял пароль')
            return 0, '0\n'
    from bot.pcache import CACHE
    monkeypatch.setattr(engine, 'Remote', R)
    monkeypatch.setattr(CACHE, 'peek', lambda prof, what: nodes)

    async def fn(call):
        u = f'/api/profiles/{pid}/rent/tg-{a}/password'
        s, d = await call('POST', u, {'uuid': 'u', 'change': False})
        assert d.get('state') == 'bad', d
        assert not fake.calls
        d = (await call('POST', u, {'uuid': 'u', 'change': True}))[1]
        assert d['state'] == 'changed' and d['ok'], d
    web(store, Runner(store, None, tmp_path / 'logs'), ap, tmp_path, fn)


def test_busy_by_domain(env, fake, tmp_path, monkeypatch):
    """Нода записана в панели доменом: её сервер не свободен, вторую ноду на него не ставим."""
    from bot import monitor
    store, pid, ap, nodes = env
    nodes[0].update(name='Hy2', address='can.example.com')
    monkeypatch.setattr(monitor, 'resolve_all', lambda names: {'can.example.com': {'45.0.0.1'}})
    a = fake.add('45.0.0.1', 9)

    async def fn(call):
        assert (await call('GET', '/api/lux?h=tg'))[1]['servers'][0]['busy'] == 'Hy2'
        s, d = await call('POST', '/api/deploy/own', {'pid': pid, 'lux_id': 'tg-' + a, 'country': 'CA', 'domain': 'ca1.example.com', 'squads': ['s1']})
        assert s == 400 and 'уже стоит нода «Hy2»' in str(d)
    web(store, Runner(store, None, tmp_path / 'logs'), ap, tmp_path, fn)
