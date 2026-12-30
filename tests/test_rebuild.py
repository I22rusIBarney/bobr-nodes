"""Нода заново на своём сервере: убрать прежнюю с сервера, не вышло — переустановить систему, потом — из панели."""
import asyncio

from bot import engine
from bot.runner import Runner
from bot.store import Store


class FakeBc:
    def __init__(self):
        self.reinstalls, self.polls = [], 0

    async def reinstall(self, sid, os_=''):
        self.reinstalls.append((sid, os_))
        return {'reinstalling': True}

    async def server(self, sid, sync=False):
        self.polls += 1
        if self.polls < 2:
            return {'status': 'active', 'ip': '10.0.0.7', 'root_password': 'old', 'reinstalling': True}
        return {'status': 'active', 'ip': '10.0.0.7', 'root_password': 'new', 'reinstalling': False}


def setup(tmp_path, monkeypatch, out):
    store = Store(tmp_path / 'bot.db')
    runner = Runner(store, None, tmp_path / 'logs')
    runner.poll_every = 0
    pid = store.save_profile({'name': 'G', 'panel_url': 'https://p', 'panel_token': 't'})
    jid = store.add_job('b', pid, 1, {'ip': '10.0.0.7', 'password': 'old', 'server_id': 5, 'os': 'ubuntu2404', 'domain': 'cz1.example.com',
                                      'rebuild': {'uuid': 'old-uuid', 'ip': '10.0.0.7'}})
    store.set(f'node_ssh:{pid}:old-uuid', '{"password": "x"}')
    calls = {'cmds': [], 'removed': []}

    def run(self, cmd, timeout=0):
        calls['cmds'].append(cmd)
        if isinstance(out, Exception):
            raise out
        return 0, out
    monkeypatch.setattr(engine.Remote, 'run', run)
    monkeypatch.setattr(engine, 'wait_ssh', lambda r, log, timeout=600: None)
    monkeypatch.setattr(engine, 'remove_node', lambda prof, ip, dom, log, uuid='', keep=(), extra_ips=(), keep_names=(), dns_ips=(): calls['removed'].append((ip, uuid)) or {})
    async def render(jid, force=False):
        return None
    runner.render = render
    return store, runner, pid, jid, calls


def test_wipe_then_drop_old_node(tmp_path, monkeypatch):
    store, runner, pid, jid, calls = setup(tmp_path, monkeypatch, 'CONVERT_OK\n')
    bc = FakeBc()
    d = asyncio.run(runner._rebuild(jid, store.job(jid)['data'], store.profile(pid), bc))
    assert 'bobr-masq' in calls['cmds'][0] and not bc.reinstalls
    assert calls['removed'] == [('10.0.0.7', 'old-uuid')] and d['rebuild']['done']
    assert store.get(f'node_ssh:{pid}:old-uuid') in ('', None)


def test_wipe_fails_reinstalls_os(tmp_path, monkeypatch):
    store, runner, pid, jid, calls = setup(tmp_path, monkeypatch, engine.StepError('auth failed'))
    bc = FakeBc()
    d = asyncio.run(runner._rebuild(jid, store.job(jid)['data'], store.profile(pid), bc))
    assert bc.reinstalls == [(5, 'ubuntu2404')] and d['password'] == 'new' and d['rebuild']['done']
    # повтор задачи после переустановки ничего не стирает заново
    calls['cmds'].clear()
    asyncio.run(runner._rebuild(jid, {**d, 'rebuild': {**d['rebuild'], 'done': False}}, store.profile(pid), bc))
    assert not calls['cmds'] and len(bc.reinstalls) == 1


def test_reinstall_requested_once(tmp_path, monkeypatch):
    """Бот перезапустился во время переустановки: второй раз систему не сносит, только ждёт."""
    store, runner, pid, jid, calls = setup(tmp_path, monkeypatch, 'CONVERT_OK\n')
    bc = FakeBc()
    d = store.patch_job_data(jid, rebuild={'uuid': 'old-uuid', 'ip': '10.0.0.7', 'reinstall': True, 'reinstall_at': int(__import__('time').time()), 'old_pw': 'old'})
    d = asyncio.run(runner._rebuild(jid, d, store.profile(pid), bc))
    assert bc.reinstalls == [] and d['password'] == 'new' and not calls['cmds']


def test_plain_install_reinstall_keeps_panel(tmp_path, monkeypatch):
    """У обычной установки (без прежней ноды) переустановка системы не трогает панель."""
    store, runner, pid, jid, calls = setup(tmp_path, monkeypatch, 'CONVERT_OK\n')
    d = store.patch_job_data(jid, rebuild={'uuid': '', 'ip': '', 'reinstall': True})
    d = asyncio.run(runner._rebuild(jid, d, store.profile(pid), FakeBc()))
    assert calls['removed'] == [] and d['rebuild']['done']


def test_own_server_wipe_fails_then_fresh(tmp_path, monkeypatch):
    """Свой сервер: почистить не вышло — бот просит переустановить у хостера; на повторе ставит на чистый."""
    import pytest
    from bot.runner import Fail
    store, runner, pid, jid, calls = setup(tmp_path, monkeypatch, 'CONVERT_BUSY\n')
    monkeypatch.setattr(engine, 'forget_host', lambda kh, ip, port=22: calls.setdefault('forgot', []).append(ip))
    d = store.patch_job_data(jid, own=True, server_id=None, ssh={'user': 'root', 'password': 'pw', 'key': ''},
                             rebuild={'uuid': 'old-uuid', 'ip': '10.0.0.7', 'own': True})
    with pytest.raises(Fail) as e:
        asyncio.run(runner._rebuild(jid, d, store.profile(pid), None))
    assert 'у хостера' in str(e.value)
    d = store.job(jid)['data']
    assert d['rebuild']['fresh'] and not d['rebuild'].get('done')
    calls['cmds'].clear()
    d = asyncio.run(runner._rebuild(jid, d, store.profile(pid), None))
    assert not calls['cmds'] and calls['forgot'] == ['10.0.0.7'] and calls['removed'] == [('10.0.0.7', 'old-uuid')]
    assert d['rebuild']['done']
