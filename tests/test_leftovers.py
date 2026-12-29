"""Следы прежней ноды: убираем то, на чём останавливается установщик, и только когда ноды на сервере нет."""
import asyncio
import os
import subprocess

import pytest

from bot import engine, leftovers as L
from bot.runner import Runner
from bot.store import Store


def _box(tmp_path, *, container=False):
    """Команда с путями внутри tmp_path и заглушками systemctl, docker, ss, nft — настоящий сервер не трогаем."""
    root, bin_ = tmp_path / 'root', tmp_path / 'bin'
    bin_.mkdir()
    for name, code in (('systemctl', 0), ('ss', 0), ('nft', 1), ('nginx', 0), ('apt-get', 0), ('docker', 0 if container else 1), ('id', 1)):
        f = bin_ / name
        f.write_text(f'#!/bin/sh\necho "{name} $*" >> {tmp_path}/calls\nexit {code}\n')
        f.chmod(0o755)
    cmd = L.BEFORE_INSTALL
    for p in ('/opt/', '/usr/local/', '/var/lib/', '/var/www/', '/etc/'):
        cmd = cmd.replace(f' {p}', f' {root}{p}').replace(f'={p}', f'={root}{p}')
        (root / p.strip('/')).mkdir(parents=True, exist_ok=True)

    def run():
        out = subprocess.run(['bash', '-c', cmd], capture_output=True, text=True, env={'PATH': f'{bin_}:{os.environ["PATH"]}'}, check=True).stdout
        return [x.replace(str(root), '') for x in L.found(out)]
    return root, run, tmp_path / 'calls'


def _litter(root):
    (root / 'opt/nuvrion-node/bin').mkdir(parents=True)
    (root / 'opt/nuvrion-node/bin/node').write_text('x')
    for p in ('usr/local/lib/nuvrion-pokehabitat', 'var/lib/nuvrion-pokehabitat'):
        (root / p).mkdir(parents=True)
    (root / 'etc/systemd/system').mkdir(parents=True)
    (root / 'etc/systemd/system/nuvrion-decoy.service').write_text('x')
    (root / 'etc/systemd/system/nginx.service').symlink_to('/dev/null')
    (root / 'etc/nuvrion-pokehabitat.env').write_text('x')


def test_sweep_moves_installer_leftovers(tmp_path):
    root, run, calls = _box(tmp_path)
    assert run() == []                                                     # чистый сервер не трогаем
    assert not list((root / 'opt').iterdir()) and 'purge' not in calls.read_text()
    _litter(root)
    assert set(run()) == {'/opt/nuvrion-node', '/usr/local/lib/nuvrion-pokehabitat', '/var/lib/nuvrion-pokehabitat', '/etc/nuvrion-pokehabitat.env',
                          '/etc/systemd/system/nuvrion-decoy.service', 'nginx'}
    old, = (root / 'opt').iterdir()
    assert old.name.startswith('bobr-old-') and next(old.glob('*opt_nuvrion-node/bin/node')).read_text() == 'x' and len(list(old.iterdir())) == 5
    assert 'apt-get purge' in calls.read_text() and run() == []


@pytest.mark.parametrize('why', ['dir', 'container'])
def test_living_node_is_untouched(tmp_path, why):
    root, run, calls = _box(tmp_path, container=why == 'container')
    _litter(root)
    if why == 'dir':
        (root / 'opt/remnanode').mkdir()
    assert run() == [] and (root / 'opt/nuvrion-node').exists()
    assert not calls.exists() or 'purge' not in calls.read_text()


def test_every_installer_guard_is_covered():
    """Пути, из-за которых установщик отказывается ставить (preflight закреплённой версии)."""
    for p in ('/opt/nuvrion-node', '/usr/local/lib/nuvrion-pokehabitat', '/var/lib/nuvrion-pokehabitat', '/etc/nuvrion-pokehabitat.env', '/var/www/decoy',
              'nuvrion-decoy.service', 'nuvrion-acme-cleanup.service', 'nuvrion-pokehabitat.service', '/usr/local/bin/ntc'):
        assert p in L.SWEEP
    assert 'userdel nuvrion-game' in L.SWEEP


def test_installer_reason_is_shown():
    class Child:
        before, exitstatus, signalstatus = '\x1b[31m ✗ ОШИБКА: Путь /opt/nuvrion-node уже существует; данные не перезаписываются.\x1b[0m\r\n', 1, None

        def expect(self, patterns):
            return len(patterns) - 2

        def close(self, **k):
            pass
    a = dict(domain='a', node_port=1, panel_ips='', email='', secret='s', autoremove=True, traffic_control=True, ssh_password='')
    assert engine.drive_installer(Child(), a, lambda t: None) == 1 and a['why'].startswith('Путь /opt/nuvrion-node уже существует')


def test_wipe_and_retry(tmp_path, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    from bot.access import Access
    from bot.web import build_web
    from tests.test_tenant_guard import ADMIN, init_data
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't'})
    jid = store.add_job('b', pid, 0, {'domain': 'a.example', 'ip': '192.0.2.7', 'own': True, 'ssh': {'user': 'root', 'password': 'x'}})
    store.update_job(jid, status='failed', error='установщик остановился: Путь /opt/nuvrion-node уже существует; данные не перезаписываются.')
    runner = Runner(store, None, tmp_path / 'logs')
    monkeypatch.setattr(runner, 'start', lambda j: None)
    cmds = []
    monkeypatch.setattr(engine.Remote, 'run', lambda self, cmd, timeout=0: cmds.append(cmd) or (0, 'CONVERT_OK'))

    async def go():
        client = TestClient(TestServer(build_web(store, runner, '42:TEST', {ADMIN}, access=Access(store, {ADMIN}), data_dir=tmp_path)))
        await client.start_server()
        try:
            hd = {'X-Init-Data': init_data(ADMIN)}
            kind = lambda: client.get(f'/api/jobs/{jid}', headers=hd)  # noqa: E731
            assert (await (await kind()).json())['retry_kind'] == 'wipe'
            assert (await client.post(f'/api/jobs/{jid}/retry', json={'wipe': True}, headers=hd)).status == 200
            d = await runner._rebuild(jid, store.job(jid)['data'], store.profile(pid), None)
            assert 'bn_sweep; ' in cmds[0] and d['rebuild']['done']
            store.update_job(jid, status='failed', error='порт 443 уже занят')      # чистка не помогла — вторую не предлагаем
            assert (await (await kind()).json())['retry_kind'] == 'retry'
            store.patch_job_data(jid, server_id=5)
            assert (await (await kind()).json())['retry_kind'] == 'reinstall'
        finally:
            await client.close()
    asyncio.run(go())
