"""LuxHost: клиент API, аренда нод группы, продление и покупка без двойных списаний, установка на купленный сервер."""
import asyncio
import datetime as dt
import json
import time

import httpx
import pytest

from bot import luxhost as lx, services as svc
from bot.access import Access
from bot.autopilot import Autopilot
from bot.runner import Runner
from bot.store import Store
from tests.test_tenant_guard import ADMIN, init_data

iso = lambda d: (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=d)).isoformat().replace('+00:00', 'Z')  # noqa: E731
OSES = [{'name': 'Windows', 'slug': 'windows-2022'}, {'name': 'Debian 12', 'slug': 'debian-12'}, {'name': 'Ubuntu 22.04 LTS', 'slug': 'ubuntu-22-04'}]
PROD = [{'type': 'VPS', 'servers': [
    {'id': 'p1', 'name': 'VPS Starter', 'location': {'country': 'Germany', 'city': 'Frankfurt'}, 'supportedOs': OSES,
     'configuration': [{'component': 'CPU', 'type': 'Xeon', 'min': 2, 'max': 2}, {'component': 'RAM', 'min': 4, 'max': 8}],
     'prices': [{'period': 1, 'unit': 'month', 'currency': 'USD', 'price': 599}, {'period': 3, 'unit': 'month', 'currency': 'USD', 'price': 1600}]},
    {'id': 'win', 'name': 'Win', 'supportedOs': OSES[:1], 'prices': [{'period': 1, 'unit': 'month', 'currency': 'USD', 'price': 1}]}]}]


class Fake:
    """Сервер LuxHost: lose — обработать платный запрос, но ответ потерять."""

    def __init__(self):
        self.srv, self.bal, self.calls, self.lose, self.dead = {}, 5000, [], False, False

    def add(self, sid, ip, days, auto=False, **kw):
        self.srv[sid] = {'id': sid, 'name': sid, 'server': {'location': {'country': 'Germany', 'city': 'Frankfurt'}}, 'ipv4': [{'ipAddress': ip}] if ip else [],
                         'credentials': {'username': 'root', 'password': 'S3cret-pw', 'host': ip, 'port': '2222'}, 'expiresAt': iso(days),
                         'price': {'period': 1, 'unit': 'month', 'currency': 'USD', 'price': 599}, 'isRunning': True, 'isAutoprolong': auto, 'status': 'active', **kw}

    def __call__(self, r: httpx.Request) -> httpx.Response:
        path = r.url.path.removeprefix('/public/api')
        if r.method == 'POST':
            self.calls.append((path, json.loads(r.content or b'null')))
        assert r.headers['authorization'] == 'Bearer lux_k'
        if self.dead:
            raise httpx.ConnectError('нет связи')
        if path == '/accounts/balance':
            return httpx.Response(200, json={'currency': 'USD', 'balance': self.bal})
        if path == '/servers/products':
            return httpx.Response(200, json=PROD)
        if path == '/servers/list':
            a = int(r.url.params['offset'])
            rows = list(self.srv.values())
            return httpx.Response(200, json={'total': len(rows), 'servers': rows[a:a + int(r.url.params['limit'])]})
        if path == '/servers/purchase':
            b = json.loads(r.content)
            self.add('new', '45.9.9.9', 30, name=b['name'])
            out = [self.srv['new']]
        else:
            sid, _, what = path.removeprefix('/servers/').partition('/')
            if sid not in self.srv:
                return httpx.Response(404, json={'message': 'Not found'})
            s = self.srv[sid]
            if what == 'prolong':
                if self.bal < 599:
                    return httpx.Response(402, json={'message': ['no money']})
                s['expiresAt'] = iso(60)
            elif what:
                s['isAutoprolong'] = not s['isAutoprolong']
            out = s
        if self.lose and r.method == 'POST':
            raise httpx.ReadTimeout('поздно')
        return httpx.Response(200, json=out)


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    init = lx.Lux.__init__
    monkeypatch.setattr(lx.Lux, '__init__', lambda self, key, transport=None: init(self, key, httpx.MockTransport(f)))
    return f


run = lambda c: asyncio.run(c)  # noqa: E731


def test_helpers():
    assert lx.money(29900, 'RUB') == '299 ₽' and lx.money(599, 'USD') == '5.99 $' and lx.code_of('Germany') == 'de' and lx.code_of('USA') == 'us' and lx.code_of('?') == ''
    p = lx.products(PROD)
    assert [(x['id'], x['term'], x['price']) for x in p] == [('p1', 1, 599), ('p1', 3, 1600)] and p[0]['os']['slug'] == 'ubuntu-22-04'
    assert p[0]['specs'] == 'CPU 2 (Xeon) · RAM 4–8' and lx.products(None) == []
    with pytest.raises(lx.LuxError):
        lx.access({'ipv4': [], 'credentials': {'password': 'x'}})
    f = Fake()
    f.add('a', '1.2.3.4', 5)
    assert 'S3cret' not in json.dumps(lx.view(f.srv['a']))


def test_client(fake):
    c = lx.Lux('lux_k')
    for i in range(230):
        fake.add(f's{i}', f'45.1.{i // 250}.{i}', 10)
    assert len(run(c.servers())) == 230
    fake.calls.clear()
    assert run(c.set_autorenew('s1', False)) is False and not fake.calls            # уже выключено — не переключаем
    assert run(c.set_autorenew('s1', True)) and fake.srv['s1']['isAutoprolong'] and len(fake.calls) == 1
    fake.lose = True
    assert run(c.renew('s1'))['expiresAt'] > iso(50) and len(fake.calls) == 2       # ответ потерялся, но срок вырос — второй раз не платим
    fake.lose, fake.bal = False, 0
    with pytest.raises(lx.LuxError, match='не хватает денег'):
        run(c.renew('s2'))
    fake.dead = True
    with pytest.raises(lx.LuxError) as e:
        run(c.buy(lx.products(PROD)[0], 'x', True))
    assert not e.value.sent                                                          # не дошло — покупки точно не было
    with pytest.raises(lx.LuxError, match='не подключён'):
        lx.Lux('')


def test_link_and_risk():
    f = Fake()
    f.add('a', '45.0.0.1', 2)
    f.add('b', '45.0.0.2', 2, auto=True)
    f.add('c', '45.0.0.3', 20)
    f.add('d', '45.0.0.4', -1)
    f.add('e', '45.0.0.5', 9, status='suspended')
    f.add('z', '45.0.0.9', 1)
    nodes = [{'address': '45.0.0.1', 'name': 'A'}, {'address': 'b.x.com', 'name': 'B'}] + [{'address': f'45.0.0.{i}', 'name': str(i)} for i in (3, 4, 5)]
    rows = {x['id']: x for x in lx.link(list(f.srv.values()), nodes, {'b.x.com': {'45.0.0.2'}}, {'currency': 'USD', 'minor': 100, 'text': '1 $'})}
    assert set(rows) == {'lux-a', 'lux-b', 'lux-c', 'lux-d', 'lux-e'} and rows['lux-b']['domain'] == 'b.x.com'
    assert rows['lux-a']['risk'] == 'автопродление выключено' and 'нужно 5.99 $' in rows['lux-b']['risk'] and not rows['lux-c']['risk']
    assert rows['lux-d']['risk'] == 'срок аренды вышел' and 'suspended' in rows['lux-e']['risk']
    rich = {x['id']: x for x in lx.link(list(f.srv.values()), nodes, {'b.x.com': {'45.0.0.2'}}, {'currency': 'RUB', 'minor': 0, 'text': '0 ₽'})}
    assert not rich['lux-b']['risk']                                                 # валюты разные — не сравниваем


@pytest.fixture
def env(tmp_path, monkeypatch, fake):
    from bot.pcache import CACHE
    store = Store(tmp_path / 'b.db')
    store.set('luxhost_key', 'lux_k')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://lux-p', 'panel_token': 't', 'base_domain': 'example.com'})
    nodes = [{'uuid': 'u', 'name': 'Lux', 'address': '45.0.0.1', 'isConnected': True}]

    async def get(prof, what, stale_ok=True):
        return nodes, False
    monkeypatch.setattr(CACHE, 'get', get)
    ap = Autopilot(store, None, None, Access(store, {ADMIN}))
    return store, pid, ap, nodes


def test_warning_once_per_stage(env, fake):
    store, pid, ap, _ = env
    said = []

    async def say(prof, text, markup=None, type_=''):
        said.append((type_, text))
    ap.say = say
    prof = store.profile(pid)
    for d in (10, 2.5, 2.4, .5, -.1, -.2):
        fake.add('a', '45.0.0.1', d, expiresAt=iso(d))
        ap.lux_forget()
        run(ap.check_lux(prof))
    kinds = [t.split('</b>')[0] for _, t in said]
    assert said and all(k == 'money.rent' for k, _ in said) and kinds[0].endswith('Скоро конец аренды') and kinds[-1].endswith('Сервер отключают')
    n = len(said)
    ap.lux_forget()
    run(ap.check_lux(prof))
    assert len(said) == n and not any('S3cret' in t for _, t in said)
    tenant = store.profile(store.save_profile({'name': 't', 'panel_url': 'https://t', 'panel_token': 't', 'created_by': 777}))
    assert run(ap.lux_rent(tenant)) == {'servers': [], 'error': ''}                 # чужой группе серверы администратора не показываем


def web(store, runner, ap, tmp_path, fn):
    from aiohttp.test_utils import TestClient, TestServer

    from bot.web import build_web

    async def go():
        c = TestClient(TestServer(build_web(store, runner, '42:TEST', {ADMIN}, access=Access(store, {ADMIN}), data_dir=tmp_path, autopilot=ap)))
        await c.start_server()
        hd = {'X-Init-Data': init_data(ADMIN)}

        async def call(m, path, body=None, headers=None):
            r = await c.request(m, path, json=body, headers=headers or hd)
            t = await r.text()
            assert 'S3cret' not in t and 'lux_k' not in t
            return r.status, json.loads(t)
        try:
            return await fn(call)
        finally:
            await c.close()
    return asyncio.run(go())


def test_rent_web(env, fake, tmp_path):
    store, pid, ap, _ = env
    fake.add('a', '45.0.0.1', 2)
    fake.add('other', '45.0.0.7', 2)

    async def fn(call):
        url = f'/api/profiles/{pid}/rent'
        s, d = await call('GET', url)                                                # Bobr Cloud не подключён — LuxHost всё равно виден
        assert s == 200 and [x['id'] for x in d['servers']] == ['lux-a'] and d['servers'][0]['risk']
        assert (await call('POST', url + '/lux-other/renew'))[0] == 404 and not fake.calls
        assert (await call('POST', url + '/lux-a/renew'))[1]['message'].startswith('Продлено до')
        assert (await call('POST', url + '/lux-a/autorenew', {'value': True}))[1]['auto_renew'] and fake.srv['a']['isAutoprolong']
        assert (await call('GET', url))[1]['servers'][0]['risk'] == ''
        s, d = await call('POST', '/api/check/luxhost')
        assert d['ok'] and '50 $' in d['message'] and 'серверов: 2. С нодами: 1. Не совпали ни с одной нодой: 45.0.0.7' in d['message']
        assert (await call('GET', '/api/lux', headers={'X-Init-Data': init_data(999)}))[0] in (401, 403)
    web(store, Runner(store, None, tmp_path / 'logs'), ap, tmp_path, fn)


def test_buy_and_deploy(env, fake, tmp_path, monkeypatch):
    store, pid, ap, _ = env
    made = []

    def deploy(node, prof, lf, log, stage):
        made.append(node)
        return 'готово'

    async def nocat(*a, **k):
        raise RuntimeError

    async def check(store_, p, doms, n, warns=None):
        return doms
    monkeypatch.setattr(svc, 'load_catalog', nocat)
    monkeypatch.setattr(svc, 'check_domains', check)
    fake.lose = True                                                                  # сервер куплен, но ответ не пришёл
    order = {'id': 'p1', 'term': 1, 'unit': 'month', 'price': 599, 'currency': 'USD', 'auto': True}

    async def fn(call):
        assert (await call('POST', '/api/lux/buy', {**order, 'price': 500}))[0] == 400
        fake.bal = 10
        assert 'нужно' in str((await call('POST', '/api/lux/buy', order))[1])
        fake.bal = 5000
        assert not fake.calls
        (s, d), (s2, _) = await asyncio.gather(call('POST', '/api/lux/buy', order), call('POST', '/api/lux/buy', order))
        assert sorted((s, s2)) == [200, 400]                                          # двойное нажатие — одна покупка
        tok = next(iter(json.loads(store.get('lux:buys'))))
        for _ in range(50):
            st = (await call('GET', '/api/lux/buy/' + tok))[1]
            if st['state'] == 'ready':
                break
            await asyncio.sleep(.02)
        assert st['state'] == 'ready' and st['server']['ip'] == '45.9.9.9' and st['server']['country'] == 'de'
        buys = [b for p, b in fake.calls if p == '/servers/purchase']
        assert len(buys) == 1 and buys[0]['quantity'] == 1 and buys[0]['isAutoProlongation'] and buys[0]['os'] == 'ubuntu-22-04' and not buys[0]['isBackup']
        d = (await call('GET', '/api/lux'))[1]
        assert d['servers'][0]['busy'] == '' and d['products']
        s, d = await call('POST', '/api/deploy/own', {'pid': pid, 'lux_id': 'lux-new', 'ip': '6.6.6.6', 'password': 'чужой', 'country': 'DE',
                                                      'domain': 'de1.example.com', 'squads': ['s1']})
        assert s == 200, d
        for _ in range(100):
            if store.job(d['ids'][0])['status'] in ('done', 'failed'):
                break
            await asyncio.sleep(.05)
        assert (await call('GET', '/api/lux'))[1]['servers'][0]['busy']
        assert (await call('POST', '/api/deploy/own', {'pid': pid, 'lux_id': 'lux-../x', 'country': 'DE'}))[0] == 400
    web(store, Runner(store, None, tmp_path / 'logs', deploy=deploy), ap, tmp_path, fn)
    assert (made[0]['ip'], made[0]['ssh_user'], made[0]['ssh_port'], made[0]['ssh_password']) == ('45.9.9.9', 'root', 2222, 'S3cret-pw')
    assert store.get(f'hoster:{pid}:de1.example.com') == 'LuxHost'


def test_buy_lost_without_server(env, fake, tmp_path):
    store, pid, ap, _ = env
    store.set('lux:buys', json.dumps({'t1': {'state': 'unsure', 'at': time.time() - 60, 'name': 'bnodes-t1'}, 't2': {'state': 'sent', 'at': time.time() - 3600, 'name': 'bnodes-t2'}}))

    async def fn(call):
        assert (await call('GET', '/api/lux/buy/t1'))[1]['state'] == 'wait'
        assert (await call('POST', '/api/lux/buy', {'id': 'p1'}))[0] == 400           # исход неизвестен — новую не начинаем
        await call('GET', '/api/lux/buy/t2')
        assert (await call('GET', '/api/lux/buy/t2'))[1]['state'] == 'failed'
        assert (await call('GET', '/api/lux/buy/zz'))[0] == 404
    web(store, Runner(store, None, tmp_path / 'logs'), ap, tmp_path, fn)


def test_match_installed_before(env, fake):
    """Ноды стояли до подключения LuxHost: узнаём по IP, даже если список ipv4 пуст; хостер подписываем, ручное не трогаем."""
    store, pid, ap, nodes = env
    nodes.append({'uuid': 'w', 'name': 'Two', 'address': '45.0.0.2', 'isConnected': True})
    fake.add('a', '45.0.0.1', 9, ipv4=[])
    fake.add('b', '45.0.0.2', 9, ipv4=['45.0.0.2/24'])
    store.set(f'hoster:{pid}:45.0.0.2', 'Моё')
    r = run(ap.lux_rent(store.profile(pid)))['servers']
    assert {x['id']: x['addrs'] for x in r} == {'lux-a': ['45.0.0.1'], 'lux-b': ['45.0.0.2']}
    assert store.get(f'hoster:{pid}:45.0.0.1') == 'LuxHost' and store.get(f'hoster:{pid}:45.0.0.2') == 'Моё'
    assert lx.ips_of({'ipv4': None}) == [] and lx.ips_of({'ipv4': [{'ip': '1.2.3.4'}], 'credentials': {'host': 'не-ip'}}) == ['1.2.3.4']


def test_new_port_keeps_password_from_purchase(env, fake, tmp_path, monkeypatch):
    """Сменили только порт: пароль из покупки бот знает и уходит он только на сервер этой ноды."""
    from bot import engine, services as svc
    store, pid, ap, _ = env
    runner, seen = Runner(store, None, tmp_path / 'logs'), []
    node = {'uuid': 'n1', 'name': 'n1', 'address': '45.0.0.1', 'isConnected': True}
    monkeypatch.setattr(engine.Panel, 'call', lambda self, m, path, *a, **k: [node] if path == '/api/nodes' else [])
    monkeypatch.setattr(svc, 'node_ssh', lambda *a: runner.ssh_of(pid, 'n1') or {'user': 'root', 'port': 22, 'password': 'S3cret', 'key': ''})
    monkeypatch.setattr(engine.Remote, 'run', lambda self, *a, **k: (seen.append(self.n), (0, '0\n'))[1])

    async def fn(call):
        s, d = await call('POST', f'/api/profiles/{pid}/nodes/n1/ssh', {'user': 'root', 'port': '20000', 'key': '', 'password': '', 'ip': '203.0.113.9'})
        assert s == 200 and d['ok'], d
    web(store, runner, ap, tmp_path, fn)
    assert (seen[-1]['ip'], seen[-1]['ssh_port'], seen[-1]['ssh_password']) == ('45.0.0.1', 20000, 'S3cret')
    assert runner.ssh_of(pid, 'n1')['port'] == 20000 and runner.ssh_of(pid, 'n1')['password'] == 'S3cret'
