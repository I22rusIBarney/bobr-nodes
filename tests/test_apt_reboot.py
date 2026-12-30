"""Новый сервер занят обновлениями: 5 минут ждём, перезагружаем, продолжаем; после установки обновления возвращаем."""
import subprocess

import pytest

from bot import engine


class R:
    """Сервер, на котором обновления не кончаются, пока его не перезагрузят."""
    logfile = None

    def __init__(self, quiet=300, listens='', broken=False, back=True, moving=False):
        self.n, self.boot, self.cmds = {'ip': '203.0.113.5'}, 1, []
        self.quiet, self.listens, self.broken, self.back, self.moving, self.waits, self.down = quiet, listens, broken, back, moving, 0, 0

    def run(self, cmd, timeout=0, say=None):
        self.cmds.append(cmd)
        if cmd == engine.REBOOT_APT:
            if self.listens:
                return 0, f'REBOOT_NO {self.listens}\n'
            self.down = 2 if self.back else 10 ** 6
            return 0, 'BOOT_ID aaa\nREBOOT_GO\n'
        if cmd == engine.BOOT_ID:
            if self.down:
                self.down -= 1
                raise engine.StepError('SSH: нет ответа при входе')
            self.boot = 2
            return 0, 'BOOT_ID bbb\n'
        if cmd == engine.FREE_APT:
            return 0, f'APT_PAUSED\nAPT_BUSY\nAPT_QUIET {self.quiet}\nAPT_HOLD 5 {self.quiet + 60} dpkg --configure\n'
        if cmd == engine.WAIT_APT:
            self.waits += 1
            q = 5 if self.moving else self.quiet
            return 0, f'APT_BUSY\nAPT_PKG shim-signed:amd64\nAPT_QUIET {q}\n'
        if cmd == engine.UNSTICK_APT:
            return 0, 'APT_FREED\n'
        if engine.APT_FIX in cmd:
            return 0, 'APT_STILL\nAPT_BROKEN shim-signed\n' if self.broken else 'APT_FREED\n'
        return 0, 'APT_PAUSED\nAPT_FREE\n'


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(engine.time, 'sleep', lambda s: t.__setitem__(0, t[0] + s))
    monkeypatch.setattr(engine.time, 'time', lambda: t[0])


def test_reboots_new_server_after_five_minutes():
    r, log = R(), []
    engine.free_apt(r, log.append, fresh=True)
    assert r.waits == 5 and r.boot == 2 and r.n['apt_paused']
    assert 'перезагружаю' in ' '.join(log) and 'продолжаю установку' in log[-1]


def test_stuck_before_us_means_no_waiting():
    r = R(quiet=2400)
    engine.free_apt(r, lambda t: None, fresh=True)
    assert r.waits == 0 and r.boot == 2


def test_moving_update_gets_more_time():
    r = R(moving=True)
    engine.free_apt(r, lambda t: None, fresh=True)
    assert r.waits == engine.REBOOT_MAX and r.boot == 2


def test_server_with_something_on_it_is_not_rebooted():
    r, log = R(quiet=2400, listens='nginx'), []
    engine.free_apt(r, log.append, fresh=True)
    assert r.boot == 1 and any('nginx' in x for x in log) and engine.UNSTICK_APT in r.cmds
    r = R(quiet=2400)       # работающая нода: дополнения, смена IP
    engine.free_apt(r, lambda t: None)
    assert engine.REBOOT_APT not in r.cmds


def test_server_lost_or_still_broken():
    with pytest.raises(engine.AptBroken, match='не вернулся'):
        engine.free_apt(R(back=False), lambda t: None, fresh=True)
    with pytest.raises(engine.AptBroken, match='shim-signed.*Повторить'):
        engine.free_apt(R(broken=True), lambda t: None, fresh=True)


def test_shell_is_valid_and_sees_listeners(tmp_path):
    for c in (engine.PAUSE_APT, engine.RESUME_APT, engine.REBOOT_APT, engine.FREE_APT, engine.UNSTICK_APT, engine.APT_BUSY + engine.APT_FIX):
        assert subprocess.run(['bash', '-n', '-c', c], capture_output=True).returncode == 0
    # только проверка портов, без самой перезагрузки
    look = engine.REBOOT_APT.split('; ' + engine.BOOT_ID)[0] + '; echo CLEAN'

    def seen(lines):
        (tmp_path / 'ss').write_text('#!/bin/sh\ncat <<X\n' + lines + '\nX\n')
        (tmp_path / 'ss').chmod(0o755)
        return subprocess.run(['bash', '-c', f'PATH={tmp_path}:$PATH; {look}'], capture_output=True, text=True).stdout
    ssh = 'LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=1,fd=3))\nLISTEN 0 1 127.0.0.53%lo:53 0.0.0.0:* users:(("systemd-resolve",pid=2,fd=3))'
    assert 'CLEAN' in seen(ssh) and 'REBOOT_NO' not in seen(ssh)
    assert 'REBOOT_NO nginx' in seen(ssh + '\nLISTEN 0 9 0.0.0.0:80 0.0.0.0:* users:(("nginx",pid=9,fd=3))')
