"""Обновление системы на серверах нод."""
import asyncio
import datetime as dt
import os
import subprocess

from bot import autopilot as ap
from bot import engine
from bot import osup
from tests.test_automation import env, node  # noqa: F401


def script(tmp_path, sim, fail='', free=9000):
    """Скрипт выполняем по-настоящему, apt и df — заглушки."""
    b = tmp_path / 'bin'
    b.mkdir()
    (b / 'df').write_text(f'#!/bin/sh\necho h; echo "x 1 1 {free} 1 /"\n')
    (b / 'apt-get').write_text('#!/bin/sh\necho "$@" >> %s/calls\ncase "$*" in\n *"-s "*) cat <<X\n%s\nX\n ;;\n *install*) %s ;;\nesac\n'
                               % (tmp_path, sim, f'echo "E: {fail}"; exit 100' if fail else 'exit 0'))
    (b / 'dpkg').write_text('#!/bin/sh\nexit 0\n')
    for f in b.iterdir():
        f.chmod(0o755)
    text = osup.SCRIPT.replace('/var/lib/bnodes-os', str(tmp_path)).replace('PATH=/usr/sbin', f'PATH={b}:/usr/sbin')
    out = subprocess.run(['bash', '-c', text], capture_output=True, text=True, env=dict(os.environ)).stdout
    return osup.parse(out), (tmp_path / 'calls').read_text() if (tmp_path / 'calls').exists() else ''


SIM = '''Inst openssl [3.0.2-0ubuntu1.18] (3.0.2-0ubuntu1.19 Ubuntu:22.04/jammy-security [amd64])
Inst linux-image-6.8.0-51-generic (6.8.0-51.52 Ubuntu:24.04/noble-updates [amd64])
Inst linux-image-generic [6.8.0-50.51] (6.8.0-51.52 Ubuntu:24.04/noble-updates [amd64])
Inst docker-ce [5:27.1] (5:27.4 Docker CE:jammy [amd64])
Inst containerd.io [1.7.1] (1.7.2 Docker CE:jammy [amd64])'''


def test_script_updates_only_installed_and_never_docker(tmp_path):
    res, calls = script(tmp_path, SIM)
    assert res == {'n': 2, 'sec': 1}
    ins = next(x for x in calls.splitlines() if ' install ' in x)
    assert ins.endswith('--only-upgrade --no-remove openssl linux-image-generic') and 'force-confold' in ins


def test_script_nothing_failure_and_full_disk(tmp_path):
    for i, (kw, want) in enumerate((({'sim': ''}, {'n': 0, 'sec': 0}), ({'sim': SIM, 'fail': 'broken packages'}, {'error': 'apt: E: broken packages'}),
                                    ({'sim': SIM, 'free': 300}, {'error': 'мало места на диске: свободно 300 МБ, нужно 1,5 ГБ'}))):
        d = tmp_path / str(i)
        d.mkdir()
        assert script(d, **kw)[0] == want


def test_shell_commands_are_valid():
    for c in (osup.START.format('QUJD'), osup.POLL, osup.STATE, osup.REBOOT, osup.SCRIPT):
        assert subprocess.run(['bash', '-n', '-c', c]).returncode == 0


class Server:
    """Сервер понарошку: apt идёт два опроса, перезагрузка меняет boot_id."""

    def __init__(self, need=True, own=False, comes_back=True):
        self.need, self.own, self.back, self.boot, self.polls, self.rebooted, self.down, self.t, self.ran = need, own, comes_back, 'a', 0, 0, 0, 0, []

    def run(self, cmd, timeout):
        self.ran.append(cmd)
        if cmd == osup.REBOOT:
            self.rebooted, self.down, self.need = 1, 2, False
            raise engine.StepError('соединение закрыто')
        if self.rebooted and (self.down > 0 or not self.back):
            self.down -= 1
            raise engine.StepError('нет ответа')
        if self.rebooted:
            self.boot = 'b'
        if cmd == osup.POLL:
            self.polls += 1
            return 'OS_WAIT' if self.polls < 3 else 'OS_DONE 7 2\nOS_END'
        if cmd == osup.STATE:
            return f'OS_BOOTID {self.boot}\n' + 'OS_REBOOT\n' * self.need + 'OS_SELF\n' * self.own
        return 'OS_STARTED'

    def sleep(self, s):
        self.t += s

    def go(self, reboot, connected=lambda: True):
        return osup.update(self.run, connected, reboot, self.sleep, lambda: self.t)


def test_reboot_only_when_allowed_and_never_own_server():
    assert Server().go(False) == {'n': 7, 'sec': 2, 'need': True, 'self': False}
    s = Server()
    assert s.go(True) == {'n': 7, 'sec': 2, 'need': False, 'self': False, 'rebooted': True} and s.rebooted
    s = Server(own=True)
    assert s.go(True)['need'] and not s.rebooted
    s = Server(need=False)
    assert 'rebooted' not in s.go(True) and not s.rebooted


def test_lost_after_reboot_or_without_link():
    r = Server(comes_back=False).go(True)
    assert r['lost'] and 'не вернулся' in r['error']
    s = Server(need=False)
    r = s.go(False, connected=lambda: False)
    assert r['lost'] and 'не вышла на связь' in r['error'] and any('docker start remnanode' in c for c in s.ran)


def test_group_goes_one_by_one_and_stops_on_lost(env, monkeypatch):  # noqa: F811
    store, prof, pilot, pl, bot = env
    pl.nodes = [node('a'), node('b'), node('c'), node('off', connected=False), node('x')]
    monkeypatch.setattr(pilot.osup, 'targets', lambda p, ns: ([{'uuid': u, 'name': u} for u in 'abc'], ['x']))
    seen = []

    def one(p, t, reboot):
        seen.append((t['name'], reboot))
        return {'n': 3, 'sec': 1, 'need': True, 'self': False} if t['name'] == 'a' else {'lost': True, 'error': 'нода не вышла на связь с панелью'}
    monkeypatch.setattr(pilot.osup, 'one', one)
    store.save_profile({**prof, 'auto': {'os': True, 'os_reboot': True}})

    async def go():
        assert pilot.osup.start(prof, '2026-12-22') and not pilot.osup.start(prof)
        while pilot.osup.running:
            await asyncio.sleep(.01)
        await asyncio.sleep(.05)
    asyncio.run(go())
    st = pilot.osup.state(prof['id'])
    assert seen == [('a', True), ('b', True)] and st['stopped'] == ['c'] and st['date'] == '2026-12-22' and not st['running']
    text = bot.sent[-1][1]
    assert 'обновлено пакетов: 3' in text and 'Остальные (1) не трогал' in text and 'Нет входа по SSH: x' in text and 'Ждут перезагрузки' in text


def test_schedule_and_settings(env, monkeypatch):  # noqa: F811
    store, prof, pilot, pl, bot = env
    began = []
    monkeypatch.setattr(pilot.osup, 'start', lambda p, d='': began.append(d))
    tue4 = dt.datetime(2025, 12, 23, 4, 1, tzinfo=dt.timezone.utc).timestamp()      # вторник
    pilot.drive_os(prof, tue4)
    assert began == []                            # по умолчанию выключено
    a = ap.clean_auto({'os': True, 'os_day': 1, 'os_hour': 4}, prof)
    assert a['os'] and not a['os_reboot']
    p = {**prof, 'auto': a}
    pilot.drive_os(p, tue4 - 3600)
    pilot.drive_os(p, tue4 + 86400)
    assert began == []
    pilot.drive_os(p, tue4)
    assert began == ['2025-12-23']


def test_reboot_button(env, monkeypatch):  # noqa: F811
    store, prof, pilot, pl, bot = env
    pl.nodes = [node('a')]
    ou, t = pilot.osup, {'uuid': 'a', 'name': 'a', 'ip': '1.1.1.1', 'ssh': {'x': 1}}
    real = osup.reboot
    powered = []

    async def power():
        powered.append(1)

    def press(s, pw=None, connected=lambda: True, ssh=True):
        monkeypatch.setattr(ou, 'reach', lambda p, x: (s.run, connected))
        monkeypatch.setattr(osup, 'reboot', lambda run, conn, st: real(run, conn, st, s.sleep, lambda: s.t))

        async def go():
            await ou.reboot_now(prof, {**t, 'ssh': t['ssh'] if ssh else {}}, pw)
            assert ou.busy(prof['id'], 'a')
            try:
                await ou.reboot_now(prof, t)
                raise AssertionError('второе нажатие прошло')
            except ValueError as e:
                assert 'уже идёт' in str(e)
            while ou.reboots:
                await asyncio.sleep(.01)
            await asyncio.sleep(.05)
        n = len(bot.sent)
        err = ''
        try:
            asyncio.run(go())
        except ValueError as e:
            err = str(e)
        assert not ou.reboots
        return err, [x[1] for x in bot.sent[n:]]
    s = Server()
    err, said = press(s)
    assert not err and s.rebooted and 'снова на связи' in said[0]
    assert 'не вернулся' in press(Server(comes_back=False))[1][0]
    s = Server(own=True)                                   # сервер самого бота или панели
    err, said = press(s, power)
    assert 'сам бот или панель' in err and not s.rebooted and not said and not powered
    assert 'нет входа' in press(Server(), ssh=False)[0]

    class Hung(Server):
        def run(self, cmd, timeout):
            raise engine.StepError('таймаут')
    assert 'войти не вышло' in press(Hung())[0]
    slept = asyncio.sleep
    monkeypatch.setattr(osup.asyncio, 'sleep', lambda x: slept(min(x, .02)))
    err, said = press(Hung(), power)                       # завис — перезапускает хостер
    assert not err and powered == [1] and 'снова на связи' in said[0]


def test_broken_package_is_named(tmp_path):
    out = '\n'.join(('Setting up grub-pc ...', 'grub-install: error: cannot find a device for /boot/grub.', 'dpkg: error processing package grub-pc (--configure):',
                     ' installed grub-pc package post-installation script subprocess returned error exit status 1', 'Errors were encountered while processing:', ' grub-pc'))
    res, calls = script(tmp_path, SIM, fail=f'x"; printf "%s\\n" "{out}'.replace('\n', '" "') + '"; echo "E: Sub-process /usr/bin/dpkg returned an error code (1)')
    assert res == {'error': 'не встал пакет grub-pc: grub-install: error: cannot find a device for /boot/grub.'}
    assert '-f install' in calls and calls.count('--only-upgrade') == 2      # донастроили и попробовали ещё раз


def test_progress_and_steps():
    assert osup.progress('OS_WAIT\nOS_SET 0') == ('check', 0) and osup.progress('OS_WAIT\nOS_PKGS 0\nOS_SET 0') == ('check', 0)
    assert osup.progress('OS_WAIT\nOS_PKGS 10\nOS_SET 5') == ('install', 25) and osup.progress('OS_WAIT\nOS_PKGS 2\nOS_SET 40') == ('install', 99)
    seen, s = [], Server()
    osup.update(s.run, lambda: True, True, s.sleep, lambda: s.t, tell=lambda k, pct=0: seen.append(k))
    assert [k for i, k in enumerate(seen) if not i or seen[i - 1] != k] == ['check', 'reboot', 'link']


def test_poll_sees_packages(tmp_path):
    """Команду опроса выполняем по-настоящему: на середине установки и в конце."""
    cmd = osup.POLL.replace(osup.DIR, str(tmp_path))
    run = lambda: subprocess.run(['bash', '-c', cmd], capture_output=True, text=True).stdout  # noqa: E731
    assert osup.progress(run()) == ('check', 0)
    (tmp_path / 'part').write_text('OS_PKGS 4\n')
    (tmp_path / 'err').write_text('Unpacking a (2) over (1) ...\nUnpacking b (2) ...\nSetting up a (2) ...\nProcessing triggers\n')
    out = run()
    assert 'OS_WAIT' in out and 'OS_END' not in out and osup.progress(out) == ('install', 37)
    (tmp_path / 'out').write_text('OS_PKGS 4\nOS_DONE 4 1\n')
    assert 'OS_END' in run() and osup.parse(run()) == {'n': 4, 'sec': 1}


def drive(pilot, prof, during=None, **kw):
    async def go():
        assert pilot.osup.start(prof, **kw)
        while pilot.osup.running:
            if during:
                during()
            await asyncio.sleep(.005)
        await asyncio.sleep(.03)
    asyncio.run(go())
    return pilot.osup.state(prof['id'])


def test_stop_continue_retry_and_history(env, monkeypatch):  # noqa: F811
    store, prof, pilot, pl, bot = env
    pl.nodes = [node(x) for x in 'abcd']
    ou, seen, bad = pilot.osup, [], {'a'}
    monkeypatch.setattr(ou, 'targets', lambda p, ns: ([{'uuid': u, 'name': u} for u in 'abcd'], []))

    def one(p, t, reboot):
        seen.append(t['uuid'])
        if t['uuid'] == 'b' and len(seen) == 2:
            live = ou.state(prof['id'])
            assert live['now'] == 'b' and [x['uuid'] for x in live['rest']] == ['b', 'c', 'd'] and len(live['done']) == 1 and not live['cut']
            assert ou.stop(prof['id']) and ou.state(prof['id'])['halting']
        return {'error': 'apt: x'} if t['uuid'] in bad else {'n': 1, 'sec': 0, 'need': False, 'self': False}
    monkeypatch.setattr(ou, 'one', one)
    st = drive(pilot, prof)
    assert seen == ['a', 'b'] and st['halted'] == 2 and [x['uuid'] for x in st['rest']] == ['c', 'd'] and not st['running'] and not st['cut']
    assert 'Остановлено по вашей просьбе' in bot.sent[-1][1] and not ou.stop(prof['id'])
    st = drive(pilot, prof, pick=['c', 'd'])                    # продолжить: прежние итоги остаются
    assert seen[2:] == ['c', 'd'] and st['rest'] == [] and {x['uuid'] for x in st['done']} == set('abcd')
    bad.clear()
    st = drive(pilot, prof, pick=['a'])                         # повторить неудачный
    assert seen[4:] == ['a'] and not [x for x in st['done'] if x.get('error')] and st['avg'] >= 1
    runs = ou.runs(prof['id'])
    assert [[x['uuid'] for x in r['done']] for r in runs] == [['a'], ['c', 'd'], ['a', 'b']] and runs[2]['left'] == 2


def test_retry_of_unreachable_says_why(env, monkeypatch):  # noqa: F811
    store, prof, pilot, pl, bot = env
    pl.nodes = [node('a', connected=False)]
    monkeypatch.setattr(pilot.osup, 'targets', lambda p, ns: ([], []))
    st = drive(pilot, prof, pick=['a', 'gone'])
    assert [(x['uuid'], x['error']) for x in st['done']] == [('a', 'нода не на связи с панелью')]


def test_cut_by_restart(env):  # noqa: F811
    store, prof, pilot, pl, bot = env
    pilot.put(f'ap:os:{prof["id"]}', {'on': True, 'now': 'b', 'done': [], 'rest': [{'uuid': 'b', 'name': 'b'}]})
    st = pilot.osup.state(prof['id'])
    assert st['cut'] and not st['running'] and pilot.osup.runs(prof['id']) == []
