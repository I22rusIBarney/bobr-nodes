"""Вебхук Torrent Blocker: срабатывания из панели → POST в VPN-бот в формате xray-torrent-blocker."""
import asyncio
import json

import pytest

from bot import tbhook as T
from bot.engine import StepError
from bot.store import Store


def rec(i, user='tg_1001', ip='203.0.113.5', node='DE-1', dur=3600, email='42'):
    return {'id': i, 'user': {'username': user}, 'node': {'name': node},
            'report': {'actionReport': {'ip': ip, 'blockDuration': dur, 'processedAt': '2026-11-29T04:05:06.000Z'},
                       'xrayReport': {'email': email}}, 'createdAt': '2026-11-29T04:05:07.000Z'}


def test_payload_like_xray_torrent_blocker():
    assert T.payload(rec(1)) == {'username': 'tg_1001', 'ip': '203.0.113.5', 'server': 'DE-1', 'action': 'block',
                                 'duration': 60, 'timestamp': '2026-11-29T04:05:06Z'}
    assert T.payload(rec(1), 'email')['username'] == '42'
    assert T.payload(rec(1, dur=30))['duration'] == 1


def test_fresh_and_clean():
    recs = [rec(5), rec(3), rec(4)]
    assert T.fresh(recs, None) == []                                   # только включили — старое не шлём
    assert [r['id'] for r in T.fresh(recs, 3)] == [4, 5]
    assert T.top_id(recs) == 5
    with pytest.raises(ValueError):
        T.clean_url('ftp://x')
    assert T.clean_header('Authorization: Bearer abc') == ('Authorization', 'Bearer abc')
    assert T.clean_header('') is None
    with pytest.raises(ValueError):
        T.clean_header('нет двоеточия')
    assert T.mask('https://adminapp.example.com/api/webhook/torrent/SECRETabcd') == 'https://adminapp.example.com/…abcd'


class Notify:
    def __init__(self):
        self.sent = []

    async def emit(self, type_, text, prof=None, **kw):
        from bot.notify import TYPES
        assert type_ in TYPES
        self.sent.append((type_, text))
        return [1]


def test_tick_sends_new_reports_once_and_retries(tmp_path, monkeypatch):
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'Моя', 'panel_url': 'https://p', 'panel_token': 't'})
    store.set(T.key(pid), json.dumps({'url': 'https://bot.example.com/hook/s3cret', 'header': ['Authorization', 'Bearer x']}))
    panel_recs = [rec(1), rec(2)]
    monkeypatch.setattr(T, 'reports', lambda pl: list(panel_recs))
    out, fail = [], {'on': False}

    def send(cfg, body, public_only):
        if fail['on']:
            raise StepError('бот ответил 502')
        out.append(body)
    monkeypatch.setattr(T, 'send', send)
    n = Notify()
    hooks = T.TorrentHooks(store, n)
    asyncio.run(hooks.tick(pid))                                       # первый раз — запомнили, с чего начинать
    assert out == [] and T.load(store, pid)['cursor'] == 2
    panel_recs += [rec(3, user='tg_2002'), rec(4, user='tg_3003')]
    asyncio.run(hooks.tick(pid))
    assert [b['username'] for b in out] == ['tg_2002', 'tg_3003']
    asyncio.run(hooks.tick(pid))
    assert len(out) == 2                                               # повторно не шлём
    panel_recs.append(rec(5))
    fail['on'] = True
    asyncio.run(hooks.tick(pid))
    asyncio.run(hooks.tick(pid))
    assert [t for t, _ in n.sent] == ['torrent.hook']                  # об ошибке — один раз
    assert T.view(T.load(store, pid))['last_err'] == 'бот ответил 502'
    fail['on'] = False
    asyncio.run(hooks.tick(pid))
    assert [b['ip'] for b in out][-1] == '203.0.113.5' and len(out) == 3   # недошедшее отправлено позже
    v = T.view(T.load(store, pid))
    assert v['sent'] == 3 and not v['last_err'] and 's3cret' not in v['url'] and len(n.sent) == 2


def test_tick_keeps_settings_changed_meanwhile(tmp_path, monkeypatch):
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'Моя', 'panel_url': 'https://p', 'panel_token': 't'})
    store.set(T.key(pid), json.dumps({'url': 'https://a.example.com/h', 'cursor': 1}))

    def reports(pl):
        store.set(T.key(pid), '')                                     # пока читали панель, вебхук убрали
        return [rec(2)]
    monkeypatch.setattr(T, 'reports', reports)
    monkeypatch.setattr(T, 'send', lambda *a: None)
    asyncio.run(T.TorrentHooks(store, Notify()).tick(pid))
    assert T.load(store, pid) == {}


def test_send_error_shows_bot_answer(monkeypatch):
    import httpx
    import pytest
    resp = httpx.Response(400, text='{"detail": "field required: user_id"}')
    monkeypatch.setattr(httpx, 'post', lambda *a, **k: resp)
    with pytest.raises(StepError) as e:
        T.send({'url': 'https://bot.example.com/hook'}, {}, False)
    assert 'бот ответил 400' in str(e.value) and 'user_id' in str(e.value)


def test_panel_user_by_tg():
    class P:
        def __init__(self, r): self.r = r
        def call(self, m, path):
            if path.startswith('/api/users/tg/'):
                raise StepError('HTTP 404')  # старая панель — другой адрес
            assert path == '/api/users/by-telegram-id/304403447'; return self.r
    assert T.panel_user_by_tg(P([{'username': '1_304403447', 'id': 1}]), '304403447')['id'] == 1
    assert T.panel_user_by_tg(P({'response': [{'username': 'u'}]}), '304403447')['username'] == 'u'
    assert T.panel_user_by_tg(P([]), '304403447') == {}


def test_tgid_mode():
    assert T.tg_id('1_304403447') == '304403447' and T.tg_id('alice') == 'alice' and T.tg_id('x', 777) == '777'
    rec = {'user': {'username': '1_304403447'}, 'node': {'name': 'n'}, 'report': {}}
    assert T.payload(rec, 'tgid')['username'] == '304403447' and T.payload(rec)['username'] == '1_304403447'


def test_rid_mode():
    rec = {'user': {'username': '1_304403447', 'id': 260}, 'node': {'name': 'n'}, 'report': {'xrayReport': {'email': '999'}}}
    assert T.payload(rec, 'rid')['username'] == '260'
    rec['user'] = {'username': '1_304403447'}
    assert T.payload(rec, 'rid')['username'] == '1_304403447' and T.rid_of({'tId': 5, 'id': 7}) == '5' and T.rid_of({}) == ''


def test_panel_user_scan_fallback_and_by_name():
    class P:
        def call(self, m, path):
            if path.startswith('/api/users/tg/') or path.startswith('/api/users/by-telegram-id/'):
                raise StepError('HTTP 404')
            if path.startswith('/api/users?'):
                return {'users': [{'username': 'a', 'id': 1, 'telegramId': 5}, {'username': '1_304403447', 'id': 7, 'telegramId': 304403447}]}
            if path == '/api/users/by-username/1_304403447':
                return {'response': {'username': '1_304403447', 'id': 7}}
            raise StepError('HTTP 404')
    assert T.panel_user_by_tg(P(), '304403447')['id'] == 7
    assert T.panel_user_by_tg(P(), '999') == {}
    assert T.panel_user_by_name(P(), '1_304403447')['id'] == 7 and T.panel_user_by_name(P(), 'zz') == {}


def test_tick_rid_resolves_number_by_panel_name(tmp_path, monkeypatch):
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'Моя', 'panel_url': 'https://p', 'panel_token': 't'})
    store.set(T.key(pid), json.dumps({'url': 'https://bot.example.com/h', 'who': 'rid', 'cursor': 1}))
    recs = [rec(1), rec(2, user='BOBR_1002442774'), rec(3, user='1_304403447'), rec(4, user='1_304403447'), rec(5, user='ghost', email='77')]
    monkeypatch.setattr(T, 'reports', lambda pl: list(recs))
    asked, out = [], []
    ids = {'BOBR_1002442774': {'username': 'BOBR_1002442774', 'id': 260}, '1_304403447': {'username': '1_304403447', 'id': 1}}
    monkeypatch.setattr(T, 'panel_user_by_name', lambda pl, n: asked.append(n) or ids.get(n, {}))
    monkeypatch.setattr(T, 'send', lambda cfg, body, pub: out.append(body['username']))
    asyncio.run(T.TorrentHooks(store, Notify()).tick(pid))
    assert out == ['260', '1', '1', '77'] and asked == ['BOBR_1002442774', '1_304403447', 'ghost']   # номер спрашиваем один раз на клиента


def test_replay_sends_past_reports_and_reports_status(tmp_path, monkeypatch):
    import pytest
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'Моя', 'panel_url': 'https://p', 'panel_token': 't'})
    store.set(T.key(pid), json.dumps({'url': 'https://bot.example.com/h', 'who': 'username', 'cursor': 9}))
    recs = [rec(i, user=f'u{i % 2}') for i in range(1, 6)]
    monkeypatch.setattr(T, 'reports', lambda pl, size=50: list(recs))
    out = []

    def send(cfg, body, pub):
        if body['username'] == 'u0':
            raise StepError('бот ответил 400: invalid username format')
        out.append(body['username'])
    monkeypatch.setattr(T, 'send', send)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(T.asyncio, 'sleep', lambda s: real_sleep(0))
    h = T.TorrentHooks(store, Notify())
    assert asyncio.run(h.replay(pid, 20, dry=True)) == {'records': 5, 'clients': 2} and out == []
    r = asyncio.run(h.replay(pid, 3))
    assert r['records'] == 3 and r['sent'] + r['failed'] == 3 and r['failed'] >= 1 and 'invalid username' in r['errors'][0]
    v = T.view(T.load(store, pid))
    assert v['replay']['records'] == 3 and T.load(store, pid)['cursor'] == 9        # курсор обычной отправки не тронут
    with pytest.raises(StepError):
        asyncio.run(T.TorrentHooks(store, Notify()).replay(store.save_profile({'name': 'Без'}), 5))


def test_server_label_flag_and_address():
    node = {'uuid': 'u1', 'name': 'Hy2'}
    nodes = {'u1': {'uuid': 'u1', 'name': 'Hy2', 'countryCode': 'DE', 'address': 'can.example.com'}}
    assert T.server_label(node, 'name', nodes) == 'Hy2'
    assert T.server_label(node, 'flag', nodes) == '🇩🇪 Hy2'
    assert T.server_label(node, 'full', nodes) == '🇩🇪 Hy2 (can.example.com)'
    assert T.server_label({'name': 'Hy2', 'countryCode': 'XX'}, 'flag') == 'Hy2'      # не страна — без флага
    assert T.server_label({'name': 'Hy2 (a.com)', 'countryCode': 'DE', 'address': 'a.com'}, 'full') == '🇩🇪 Hy2 (a.com)'
    r = rec(1)
    r['node'] = {'uuid': 'u1', 'name': 'DE-1'}
    assert T.payload(r, 'username', 'flag', nodes)['server'] == '🇩🇪 DE-1'
