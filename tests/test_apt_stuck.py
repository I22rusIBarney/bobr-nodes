"""Зависшее обновление на свежем сервере: заметить, остановить, продолжить. Живое — не трогать."""
import subprocess

from bot import engine

BUSY = 'APT_PAUSED\nAPT_BUSY\nAPT_QUIET {q}\nAPT_HOLD 812 {a} /usr/bin/python3 /usr/bin/unattended-upgrade\nAPT_HOLD 990 40 dpkg --configure\n'


class R:
    def __init__(self, *outs):
        self.outs, self.cmds = list(outs), []

    def run(self, cmd, timeout=0):
        self.cmds.append(cmd)
        return 0, self.outs.pop(0)


def test_stuck_update_is_stopped_at_once():
    r, log = R(BUSY.format(q=2400, a=3000), 'APT_FREED\n'), []
    engine.free_apt(r, log.append)
    assert r.cmds == [engine.FREE_APT, engine.UNSTICK_APT]
    assert 'зависло' in log[1] and '50 мин' in log[1] and '40 мин' in log[1] and 'продолжаю' in log[-1]


def test_working_update_is_left_alone():
    r, log = R(BUSY.format(q=30, a=3000), 'APT_BUSY\nAPT_PKG shim-signed:amd64\nAPT_QUIET 90\n', 'APT_FREE\n'), []
    engine.free_apt(r, log.append)
    assert engine.UNSTICK_APT not in r.cmds and 'shim-signed' in log[-2]
    # давно тихо, но держатель только что запустился — тоже не зависание
    assert not engine.apt_stuck(BUSY.format(q=5000, a=60))


def test_foreign_program_is_not_killed_and_named():
    log = []
    assert not engine.unstick_apt(R('APT_FOREIGN\n'), BUSY.format(q=2400, a=3000), log.append)
    assert 'сам его не трогаю' in log[-1]
    assert not engine.unstick_apt(R('APT_STILL\n'), BUSY.format(q=2400, a=3000), log.append)
    assert 'перезагрузка' in log[-1]


def test_commands_are_valid_shell():
    for c in (engine.FREE_APT, engine.WAIT_APT, engine.UNSTICK_APT):
        assert subprocess.run(['bash', '-n', '-c', c], capture_output=True).returncode == 0
