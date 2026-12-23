"""Ошибки, найденные при разборе бота: деньги не списываются дважды, правки не теряются, одна группа не роняет остальные."""
import asyncio
import json

import pytest

from bot import bcloud as bc_mod
from bot import billing as bm
from bot import monitor as M
from bot import runner as R
from bot import upstream as ups
from bot.bcloud import BcloudError, BcloudUnavailable
from bot.store import Store

DAY = 86400


class Note:
    def __init__(self):
        self.out = []

    async def emit(self, type_, text, *a, **k):
        self.out.append(text)
        return []


def lost():
    e = BcloudUnavailable('ответ не пришёл')
    e.sent = True
    return e


# ───────── подписка ─────────
class Bank:
    """Bobr Cloud: списывает один раз на ref; answers — пропадает ли ответ."""
    def __init__(self, lose=0):
        self.refs, self.kop, self.lose = set(), 0, lose

    async def charge(self, kop, ref, comment=''):
        repeat = ref in self.refs
        if not repeat:
            self.refs.add(ref)
            self.kop += kop
        if self.lose:
            self.lose -= 1
            raise lost()
        return {'repeat': repeat}

    async def balance(self):
        return 10 ** 9


def billing(tmp_path, monkeypatch, bank):
    s = Store(str(tmp_path / 'b.db'))
    s.set(bm.KEY, json.dumps({'on': True, 'price_rub': 300}))
    monkeypatch.setattr(bm, 'bcloud_from', lambda store, uid=None: bank)
    return s, bm.Billing(s, Note())


def test_lost_answer_does_not_charge_twice(tmp_path, monkeypatch):
    bank = Bank(lose=1)
    s, b = billing(tmp_path, monkeypatch, bank)
    now = 1_800_000_000.0
    s.save_user({'tg_id': 7, 'access_until': now - 5})
    with pytest.raises(BcloudError):
        asyncio.run(b.renew(7, 'auto', now))
    u = asyncio.run(b.renew(7, 'auto', now + 6 * 3600))      # следующая попытка — через 6 часов
    assert bank.kop == 300_00 and u['access_until'] == int(now + 6 * 3600 + 30 * DAY) and 'pay_ref' not in u
    asyncio.run(b.renew(7, 'manual', now + 7 * 3600))         # следующий период — новое списание
    assert bank.kop == 600_00


def test_tick_does_not_undo_payment_made_meanwhile(tmp_path, monkeypatch):
    bank = Bank()
    s, b = billing(tmp_path, monkeypatch, bank)
    now = 1_800_000_000.0
    for uid in (1, 2):                                        # обоим пора напомнить
        s.save_user({'tg_id': uid, 'access_until': int(now + DAY)})
    orig = b.check_user

    async def check(c, u, t):
        await orig(c, u, t)
        if u['tg_id'] == 1:                                   # пока бот занят первым, второй платит сам
            await b.renew(2, 'manual', now)
    b.check_user = check
    asyncio.run(b.tick(now))
    u = s.user(2)
    assert bank.kop == 300_00 and len(u['payments']) == 1 and u['access_until'] == int(now + 31 * DAY)


# ───────── смена IP ─────────
class IpCloud:
    def __init__(self, store, applied):
        self.changes, self.applied, self.ip = 0, applied, '203.0.113.1'

    async def server(self, sid, sync=False):
        return {'ip': self.ip, 'status': 'active', 'change_ip_price_kop': 100}

    async def change_ip(self, sid):
        self.changes += 1
        if self.applied:
            self.ip = '203.0.113.2'
        raise lost()


@pytest.mark.parametrize('applied', [True, False])
def test_change_ip_with_lost_answer(tmp_path, applied):
    s = Store(str(tmp_path / 'b.db'))
    pid = s.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't'})
    cloud = IpCloud(s, applied)
    r = R.Runner(s, None, tmp_path / 'logs', bcloud_factory=lambda *a: cloud, poll_every=0, reip=lambda *a: None)
    r.reip_timeout = 0
    jid = s.add_job('b', pid, 0, {'kind': 'reip', 'mode': 'bcloud', 'server_id': 5, 'old_ip': '203.0.113.1', 'node_uuid': 'u', 'name': 'n',
                                  'ip': '203.0.113.1', 'domains': [], 'buyer': 1})
    asyncio.run(r._run(jid))
    j = s.job(jid)
    if applied:
        assert j['status'] == 'done' and j['data']['new_ip'] == '203.0.113.2'
    else:                                                      # IP так и не сменился — повтор попросит смену снова
        assert j['status'] == 'failed' and not j['data']['change_sent']
    assert cloud.changes == 1


def test_unavailable_tells_if_request_could_arrive(monkeypatch):
    import httpx

    def client(exc):
        class C:
            def __init__(self, **k): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False
            async def request(self, *a, **k): raise exc
        return C
    b = bc_mod.Bcloud('https://x', 't', 1)
    b.RETRY_FOR = 0
    for exc, sent in ((httpx.ReadTimeout('t'), True), (httpx.ConnectError('c'), False)):
        monkeypatch.setattr(bc_mod.httpx, 'AsyncClient', client(exc))
        with pytest.raises(BcloudUnavailable) as e:
            asyncio.run(b.change_ip(1))
        assert e.value.sent is sent


# ───────── мониторинг ─────────
def monitor(tmp_path):
    s = Store(str(tmp_path / 'b.db'))
    ids = [s.save_profile({'name': n, 'panel_url': 'https://p', 'panel_token': 't', 'mon_sub': 'https://s', 'mon_mode': 'notify'}) for n in 'ab']
    return s, ids, M.Monitor(s, None, None, {1})


def test_broken_group_does_not_stop_others(tmp_path):
    s, ids, mon = monitor(tmp_path)
    seen = []

    async def nothing(*a, **k):
        return {}

    async def group(prof, results, count=True):
        seen.append(prof['id'])
        if prof['id'] == ids[0]:
            raise KeyError('uuid')
    mon._resync = mon.poll_all = nothing
    mon.check_group = group
    asyncio.run(mon.tick())
    assert seen == ids


def test_extra_checks_do_not_speed_up_alarm(tmp_path, monkeypatch):
    s, ids, mon = monitor(tmp_path)
    prof, alerts = s.profile(ids[0]), []
    node = {'uuid': 'u', 'name': 'A', 'address': 'a.example.com', 'isConnected': True}
    vote = {'uuid': 'u', 'name': 'A', 'address': 'a.example.com', 'data': 2, 'fail': 2, 'pos': 0, 'hosts': [], 'cdn_hosts': [], 'kind': 'node',
            'up': 0, 'total': 1, 'connected': True, 'country': 'DE'}
    monkeypatch.setattr(M.engine.Panel, 'call', lambda self, m, p, b=None: [node] if 'nodes' in p else [])
    monkeypatch.setattr(M.engine.Panel, 'templates', lambda self: [])
    monkeypatch.setattr(M, 'resolve_all', lambda names: {})
    mon.votes = lambda *a, **k: {'a.example.com': dict(vote)}
    mon.track_block = lambda *a: None

    async def alert(p, st, cfg):
        alerts.append(st['fails'])
    mon.alert = alert

    async def go():
        await mon.check_group(prof, {})
        for _ in range(5):                                    # новая нода ставится: опрос каждую минуту
            await mon.check_group(prof, {}, count=False)
        assert not alerts and s.mon(f'{prof["id"]}:a.example.com')['fails'] == 1
        await mon.check_group(prof, {})
        await mon.check_group(prof, {})
    asyncio.run(go())
    assert alerts == [3]


def test_recovery_seen_by_manual_check(tmp_path, monkeypatch):
    """Нода ожила: вторая удачная проверка через OK_GAP снимает отметку, даже если её запустили кнопкой; подряд — нет."""
    s, ids, mon = monitor(tmp_path)
    prof, said, clock = s.profile(ids[0]), [], [2e9]
    key = f'{prof["id"]}:a.example.com'
    vote = {'uuid': 'u', 'name': 'A', 'address': 'a.example.com', 'data': 2, 'fail': 0, 'pos': 0, 'hosts': [], 'cdn_hosts': [], 'kind': 'node',
            'up': 1, 'total': 1, 'connected': True, 'country': 'DE'}
    monkeypatch.setattr(M.engine.Panel, 'call', lambda self, m, p, b=None: [{'uuid': 'u', 'name': 'A', 'address': 'a.example.com'}] if 'nodes' in p else [])
    monkeypatch.setattr(M.engine.Panel, 'templates', lambda self: [])
    monkeypatch.setattr(M, 'resolve_all', lambda names: {})
    monkeypatch.setattr(M.time, 'time', lambda: clock[0])
    mon.votes = lambda *a, **k: {'a.example.com': dict(vote)}

    async def recovered(p, st):
        said.append(clock[0])
    mon.recovered = recovered

    def poll(dt, count, fail=0):
        clock[0] += dt
        vote['fail'] = fail
        asyncio.run(mon.check_group(prof, {}, count=count))
        return s.mon(key)['status']
    s.set_mon(key, {'status': 'down', 'uuid': 'u', 'addr': 'a.example.com', 'fails': 5})
    assert [poll(0, False), poll(30, False), poll(30, False)] == ['down'] * 3
    assert poll(M.OK_GAP, False) == 'ok' and len(said) == 1 and 'ok_at' not in s.mon(key)
    s.set_mon(key, {'status': 'down', 'uuid': 'u', 'addr': 'a.example.com', 'fails': 5})
    assert [poll(60, False), poll(60, False, fail=2), poll(M.OK_GAP, False)] == ['down'] * 3      # между удачами была неудача — счёт заново
    assert [poll(10, True), poll(10, True)] == ['down', 'ok']                                     # две плановые подряд — как раньше


# ───────── подписки продавцов ─────────
def test_refresh_keeps_edits_made_meanwhile(tmp_path, monkeypatch):
    s = Store(str(tmp_path / 'b.db'))
    pid = s.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't'})
    ln = lambda h, k: {'host': h, 'key': k, 'tpl': 't', 'remark': k}  # noqa: E731
    sid = s.save_upstream({'pid': pid, 'url': 'https://s', 'name': 'old', 'hwid': 'h', 'links': [ln('h1', 'k1'), ln('h2', 'k2')]})

    def fetch(src, public):
        cur = s.upstream(sid)                                 # пока подписка читается: назвали, поставили на паузу, отвязали и добавили хост
        s.save_upstream({**cur, 'name': 'new', 'paused': True, 'links': [ln('h1', 'k1'), ln('h3', 'k3')]})
        return {'configs': [], 'info': {}, 'kind': 'json'}
    monkeypatch.setattr(ups, 'fetch', fetch)
    monkeypatch.setattr(ups, 'items_of', lambda c: [])
    monkeypatch.setattr(ups, 'sync', lambda panel, src, *a: {
        'links': [{**x, 'key': x['key'] + '!'} for x in src['links']], 'updated': [], 'updated_hosts': [], 'same': 2, 'missing': [], 'stub': [],
        'gone': [], 'renamed': [], 'new': [], 'new_keys': []})
    u = ups.Upstreams(s, Note(), {1})
    assert asyncio.run(u.refresh(sid))['ok']
    x = s.upstream(sid)
    assert x['name'] == 'new' and x['paused'] and x['last_ok'] and [i['key'] for i in x['links']] == ['k1!', 'k3']


# ───────── уведомления ─────────
def test_long_message_is_split(tmp_path):
    from bot.notify import Notifier
    sent = []

    class Bot:
        async def send_message(self, uid, text, **k):
            assert len(text) <= 4096
            sent.append((text, k.get('reply_markup')))
    s = Store(str(tmp_path / 'b.db'))
    text = '\n'.join(f'<b>{i}</b> ' + 'слово ' * 30 for i in range(60))
    assert asyncio.run(Notifier(s, Bot(), None, {1}).emit('system.update', text, markup='KB')) == [1]
    assert len(sent) > 1 and [m for _, m in sent] == [None] * (len(sent) - 1) + ['KB'] and '\n'.join(t for t, _ in sent) == text


def test_internal_host():
    from bot.services import internal_host
    assert internal_host('http://127.0.0.1:2019') and internal_host('http://10.0.0.5/x') and internal_host('http://[::1]')
    assert not internal_host('https://8.8.8.8') and not internal_host('https://no-such-host.invalid')
