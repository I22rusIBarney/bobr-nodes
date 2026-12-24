"""LuxHost: состояние и питание сервера, причина пропажи ноды, автоперезапуск, пароль root, переустановка системы."""
import asyncio
import json
import time

import httpx
import pytest

from bot import autopilot as ap_mod, engine, luxhost as lx, services as svc
from bot.runner import Fail, Runner
from tests import test_luxhost as T
from tests.test_luxhost import OSES, iso, run, web
from tests.test_tenant_guard import init_data


class Fake(T.Fake):
    provider = False   # пароль придумывает хостер
    metrics = {'type': 'cpu', 'datapoints': [[1, 45.5], [2, 52.34]], 'latest': [52.3, 2048, 80]}

    def __call__(self, r):
        path = r.url.path.removeprefix('/public/api/servers/')
        sid, _, what = path.partition('/')
        if what == 'metrics':
            return httpx.Response(200, json=self.metrics)
        if what not in ('restart', 'start', 'stop', 'rename', 'change-password', 'reinstall'):
            return super().__call__(r)
        b = json.loads(r.content or b'null')
        self.calls.append((what, b))
        s = self.srv[sid]
        if what in ('start', 'stop'):
            s['isRunning'] = what == 'start'
        elif what == 'rename':
            s['name'] = b['name']
        elif what == 'reinstall':
            assert b == {'os': 'ubuntu-22-04'}
            s['credentials'] = {**s['credentials'], 'password': 'after-os'}
        elif what == 'change-password':
            s['credentials'] = {**s['credentials'], 'password': 'from-hoster' if self.provider else b['password']}
        if self.lose:
            raise httpx.ReadTimeout('поздно')
        return httpx.Response(200, json=s)


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    init = lx.Lux.__init__
    monkeypatch.setattr(lx.Lux, '__init__', lambda self, key, transport=None: init(self, key, httpx.MockTransport(f)))
    return f


env = T.env


def test_state_and_metrics():
    st = lambda d=5, **k: lx.state_of(k, d)[0]  # noqa: E731
    assert (st(status='active', isRunning=True), st(status='active', isRunning=False), st(status='stopped'), st(-1, status='active'),
            st(status='installing', isRunning=False), st(status='suspended')) == ('on', 'off', 'off', 'unpaid', 'busy', 'other')
    assert lx.cpu_of(Fake.metrics) == 52.3 and lx.cpu_of([{'type': 'ram'}, Fake.metrics]) == 52.3
    assert lx.cpu_of({}) is None and lx.cpu_of([{'type': 'cpu', 'datapoints': []}]) is None and lx.cpu_of('x') is None


def test_set_password(fake):
    fake.add('a', '45.0.0.1', 9)
    c = lx.Lux('lux_k')
    a = run(c.set_password('a'))
    assert a['password'] == fake.srv['a']['credentials']['password'] != 'S3cret-pw' and len(a['password']) >= 20
    fake.provider = True
    fake.srv['a']['selfPasswordManage'] = False
    fake.lose = True                                              # ответ потерялся — пароль дочитываем, второй раз не меняем
    n = len(fake.calls)
    assert run(c.set_password('a'))['password'] == 'from-hoster' and len(fake.calls) == n + 1 and fake.calls[-1][1] is None
    fake.srv['a']['server']['supportedOs'] = OSES[:1]
    with pytest.raises(lx.LuxError, match='ни Ubuntu'):
        run(c.reinstall('a'))


def test_down_reason_and_autorestart(env, fake, monkeypatch, tmp_path):
    store, pid, ap, nodes = env
    alive = {'v': False}
    ap.runner = Runner(store, None, tmp_path / 'logs')

    async def port(ip, p, wait=6):
        return alive['v']
    monkeypatch.setattr(ap_mod, 'port_open', port)
    n = nodes[0]
    other = {'address': '9.9.9.9', 'uuid': 'z', 'name': 'Чужая'}
    fake.add('a', '45.0.0.1', 9)
    say = lambda total=3, down=None: run(ap.lux_down(store.profile(pid), down or [n, other], total))  # noqa: E731
    assert len(say()) == 1 and 'не отвечает — перезапустить можно в карточке' in say()[0] and not fake.calls
    store.save_profile({**store.profile(pid), 'auto': {'lux_restart': True}})
    assert 'перезапускаю' not in say(1 + 1, [n, other])[0] and not fake.calls    # пропали все сразу — серверы не трогаем
    alive['v'] = True
    assert 'не работает сама нода' in say()[0] and not fake.calls
    alive['v'] = False
    assert 'перезапускаю' in say()[0] and [c[0] for c in fake.calls] == ['restart']
    assert 'недавно уже перезапускал' in say()[0] and len(fake.calls) == 1
    store.set('ap:luxfix:a', '{}')
    fake.srv['a']['isRunning'] = False
    assert 'включаю' in say()[0] and fake.calls[-1][0] == 'start'
    fake.srv['a']['isRunning'] = False
    ap.put('ap:luxfix:a', {'stopped': True})
    assert 'выключили его сами' in say()[0] and len(fake.calls) == 2
    fake.srv['a']['expiresAt'] = iso(-1)
    assert 'не оплачен' in say()[0] and len(fake.calls) == 2


def test_node_down_message(env, fake, tmp_path):
    store, pid, ap, nodes = env
    ap.runner = Runner(store, None, tmp_path / 'logs')
    fake.add('a', '45.0.0.1', -1)
    said = []

    async def say(prof, text, markup=None, type_="", **kw):
        said.append((type_, text))
    ap.say = say
    nodes[0]['isConnected'] = False
    ap.put(f'ap:off:{pid}', {'u': time.time() - 3600})
    run(ap.node_links(store.profile(pid), nodes, time.time()))
    assert said[0][0] == 'node.down' and '🖥 Lux: сервер не оплачен: срок аренды вышел.' in said[0][1] and 'завис' not in said[0][1]


def test_web_power_password(env, fake, tmp_path, monkeypatch):
    store, pid, ap, nodes = env
    fake.add('a', '45.0.0.1', 9)
    good = {'pw': 'S3cret-pw', 'down': False}
    tried = []

    class R:
        def __init__(self, node, lf):
            self.n = node

        def run(self, cmd, timeout=0):
            tried.append(self.n.get('ssh_password'))
            if good['down']:
                raise engine.StepError('SSH: нет ответа при входе')
            if self.n.get('ssh_password') != (good['pw'] or fake.srv['a']['credentials']['password']):
                raise engine.StepError('SSH не принял пароль')
            return 0, '0\n'
    monkeypatch.setattr(engine, 'Remote', R)
    runner = Runner(store, None, tmp_path / 'logs')
    monkeypatch.setattr(svc, 'own_servers', lambda *a: (_ for _ in ()).throw(RuntimeError('нет ключа')))
    key = f'node_ssh:{pid}:u'
    from bot.pcache import CACHE
    monkeypatch.setattr(CACHE, 'peek', lambda prof, what: nodes)

    async def fn(call):
        url = f'/api/profiles/{pid}/rent/lux-a'
        s, d = await call('GET', url + '/state')
        assert d['state'] == 'on' and d['cpu'] == 52.3
        assert (await call('POST', url + '/power', {'do': 'rm'}))[0] == 400 and not fake.calls
        assert (await call('POST', url + '/power', {'do': 'stop'}))[1]['ok'] and ap.get('ap:luxfix:a') == {'stopped': True}
        assert (await call('POST', url + '/power', {'do': 'start'}))[1]['ok'] and not ap.get('ap:luxfix:a').get('stopped')
        assert (await call('POST', url + '/rename', {'name': ' Lux  1 '}))[1]['name'] == 'Lux 1'
        assert (await call('POST', url + '/power', {'do': 'stop'}, headers={'X-Init-Data': init_data(999)}))[0] in (401, 403, 404)
        fake.calls.clear()
        store.set(key, json.dumps({'user': 'root', 'port': 22, 'password': 'старый'}))
        ap.put(f'ap:load:{pid}:u', {'error': 'SSH не принял пароль', 'cpu': 5})
        go = lambda **k: call('POST', url + '/password', {'uuid': 'u', **k})  # noqa: E731
        assert (await go())[1]['state'] == 'found' and json.loads(store.get(key))['password'] == 'S3cret-pw'
        assert ap.get(f'ap:load:{pid}:u') == {'cpu': 5}
        assert (await go(change=True))[1]['state'] == 'works' and not fake.calls   # вход есть — не меняем, даже если попросили
        good['down'] = True
        d = (await go(change=True))[1]
        assert d['state'] == 'down' and not fake.calls                              # сервер молчит — пароль ни при чём
        good.update(down=False, pw=None)
        store.set(key, json.dumps({'user': 'root', 'port': 22, 'password': 'старый'}))
        good['pw'] = 'никакой'
        assert (await go())[1]['state'] == 'bad' and not fake.calls
        good['pw'] = None
        fake.srv['a']['credentials']['password'] = 'S3cret-pw'
        tried.clear()
        real = fake.srv['a']['credentials']
        good['pw'] = 'никакой'
        orig = fake.__class__.__call__

        def opened(self, r):
            out = orig(self, r)
            if r.url.path.endswith('change-password'):
                good['pw'] = self.srv['a']['credentials']['password']
            return out
        monkeypatch.setattr(fake.__class__, '__call__', opened)
        d = (await go(change=True))[1]
        assert d['ok'] and d['state'] == 'changed' and len(fake.calls) == 1 and real is not None
        assert json.loads(store.get(key))['password'] == good['pw'] and good['pw'] not in json.dumps(d)
        d = (await call('GET', f'/api/profiles/{pid}/nodes/u/rebuild'))[1]
        assert d['own'] and d['lux'] == 'lux-a' and d['ip'] == '45.0.0.1'           # Bobr Cloud не подключён — не помеха
    web(store, runner, ap, tmp_path, fn)


def job(store, pid, **rb):
    return store.add_job('b', pid, 1, {'domain': 'de1.example.com', 'ip': '45.0.0.1', 'own': True, 'ssh': {'user': 'root', 'port': 22, 'password': 'S3cret-pw'},
                                  'rebuild': {'uuid': '', 'ip': '', 'own': True, 'lux': 'a', 'reinstall': True, **rb}})


def test_reinstall(env, fake, tmp_path, monkeypatch):
    store, pid, ap, nodes = env
    fake.add('a', '45.0.0.1', 9)
    fake.srv['a']['server']['supportedOs'] = OSES
    seen = {'n': 0}

    class R:
        def __init__(self, node, lf):
            self.n = node

        def run(self, cmd, timeout=0):
            if 'BN_CLEAN' in cmd:
                seen['n'] += 1
                if seen['n'] < 3:
                    return (0, 'BN_OLD') if seen['n'] == 1 else (_ for _ in ()).throw(engine.StepError('SSH: нет ответа при входе'))
                assert self.n['ssh_password'] == 'after-os' and self.n['ssh_port'] == 2222
                return 0, 'BN_CLEAN'
            return 0, '0'
    monkeypatch.setattr(engine, 'Remote', R)
    monkeypatch.setattr(engine, 'wait_ssh', lambda r, log: None)
    monkeypatch.setattr(engine, 'forget_host', lambda *a: None)
    rn = Runner(store, None, tmp_path / 'logs')
    rn.poll_every = 0

    async def quiet(*a, **k):
        return None
    rn.render = quiet
    jid = job(store, pid)
    fake.lose = True                                              # ответ на переустановку потерялся — ждём, а не повторяем
    d = run(rn._rebuild(jid, store.job(jid)['data'], store.profile(pid), None))
    assert d['rebuild']['done'] and d['rebuild']['wiped'] and not d['rebuild']['reinstall'] and 'reinstall_at' not in d['rebuild']
    assert d['ssh'] == {'user': 'root', 'port': 2222, 'password': 'after-os', 'key': ''} and [c[0] for c in fake.calls] == ['reinstall']
    assert 'after-os' not in rn.log_path(jid).read_text()
    fake.lose, seen['n'] = False, 5
    jid = job(store, pid, reinstall_at=int(time.time()))          # бот перезапустился посреди — второй раз не стираем
    run(rn._rebuild(jid, store.job(jid)['data'], store.profile(pid), None))
    assert len(fake.calls) == 1
    jid = job(store, pid)
    fake.srv['a']['server']['supportedOs'] = []
    with pytest.raises(Fail, match='ни Ubuntu'):
        run(rn._rebuild(jid, store.job(jid)['data'], store.profile(pid), None))
    assert 'reinstall_at' not in store.job(jid)['data']['rebuild'] and len(fake.calls) == 1


def test_rebuild_job_and_retry(env, fake, tmp_path, monkeypatch):
    store, pid, ap, nodes = env
    from bot.pcache import CACHE
    monkeypatch.setattr(CACHE, 'peek', lambda prof, what: nodes)
    fake.add('a', '45.0.0.1', 9)

    async def nocat(*a, **k):
        raise RuntimeError

    async def check(store_, p, doms, n, warns=None, **k):
        return doms
    monkeypatch.setattr(svc, 'load_catalog', nocat)
    monkeypatch.setattr(svc, 'check_domains', check)
    rn = Runner(store, None, tmp_path / 'logs')
    started = []
    rn.start = started.append

    async def fn(call):
        base = {'pid': pid, 'ip': '6.6.6.6', 'country': 'DE', 'domain': 'de1.example.com', 'squads': ['s1'], 'lux_id': 'lux-чужой'}
        s, d = await call('POST', '/api/deploy/own', {**base, 'rebuild': {'uuid': 'u', 'mode': 'lux'}})
        assert s == 200, d
        j = store.job(d['ids'][0])['data']
        rb = j['rebuild']
        assert (rb['lux'], rb['reinstall'], rb['fresh'], rb['uuid']) == ('a', True, False, 'u') and j['ip'] == '45.0.0.1' and j['ssh']['password'] == 'S3cret-pw'
        store.update_job(d['ids'][0], status='failed', error='прежнюю ноду убрать не вышло')
        store.patch_job_data(d['ids'][0], rebuild={**rb, 'reinstall': False, 'fresh': True, 'reinstall_at': 1})
        v = (await call('GET', f'/api/jobs/{d["ids"][0]}'))[1]
        assert v['lux'] and v['can_reinstall']
        r = (await call('POST', f'/api/jobs/{d["ids"][0]}/retry', {'reinstall': True}))[1]
        assert 'LuxHost переустановит' in r['message']
        rb = store.job(d['ids'][0])['data']['rebuild']
        assert rb['reinstall'] and 'fresh' not in rb and 'reinstall_at' not in rb and not fake.calls
        fake.srv.clear()
        ap.lux_forget()
        assert (await call('POST', '/api/deploy/own', {**base, 'rebuild': {'uuid': 'u', 'mode': 'lux'}}))[0] == 400
    web(store, rn, ap, tmp_path, fn)
