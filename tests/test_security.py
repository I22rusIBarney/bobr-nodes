from bot import engine


def test_ssh_pins_host_keys():
    a = engine.Remote({'ip': '192.0.2.1', 'known_hosts': '/data/ssh/known_hosts', 'ssh_password': 'x'}, None).argv('id', False)
    assert 'StrictHostKeyChecking=accept-new' in a and 'UserKnownHostsFile=/data/ssh/known_hosts' in a
    assert 'StrictHostKeyChecking=no' not in a
    legacy = engine.Remote({'ip': '192.0.2.1'}, None).argv('id', False)  # без файла — как раньше (тесты, проверки)
    assert 'StrictHostKeyChecking=no' in legacy


def test_hostkey_change_twice_stops_login(monkeypatch):
    class Child:  # ssh отказался входить ещё до команды: сменился ключ сервера — и после того, как его забыли, тоже
        before = '@@@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @@@\nHost key verification failed.\n'
        exitstatus = 255
        logfile_read = None
        sent: list = []

        def expect(self, patterns, timeout=None):
            return patterns.index(engine.pexpect.EOF)

        def sendline(self, s):
            self.sent.append(s)

        def close(self, force=False):
            pass
    forgot = []
    monkeypatch.setattr(engine.pexpect, 'spawn', lambda *a, **kw: Child())
    monkeypatch.setattr(engine, 'forget_host', lambda kh, h, p=22: forgot.append(h))
    r = engine.Remote({'ip': '192.0.2.1', 'known_hosts': '/tmp/kh', 'ssh_password': 'x'}, None)
    try:
        r.run('id -u')
    except engine.StepError as e:
        assert str(e) == engine.HOSTKEY_CHANGED and not Child.sent  # пароль не отправлен
        assert forgot == ['192.0.2.1']                             # старый ключ забыт ровно один раз
    else:
        raise AssertionError('смена ключа не остановила вход')


def test_changed_hostkey_forgotten_and_login_retried(monkeypatch):
    """Сервер переустановили: бот сам забывает старый ключ и входит заново — без кнопки «Забыть ключ сервера»."""
    tries, forgot = [], []

    def fake_spawn(self, cmd, tty, timeout):
        tries.append(cmd)
        if len(tries) == 1:
            raise engine.StepError(engine.HOSTKEY_CHANGED)
        return 'child'
    monkeypatch.setattr(engine.Remote, '_spawn', fake_spawn)
    monkeypatch.setattr(engine, 'forget_host', lambda kh, h, p=22: forgot.append((h, p)))
    r = engine.Remote({'ip': '192.0.2.1', 'known_hosts': '/tmp/kh', 'ssh_port': 2222}, None)
    assert r.spawn('id', False, 30) == 'child' and forgot == [('192.0.2.1', 2222)] and len(tries) == 2
    assert r.forgot_key is False                                   # вошли — следующую переустановку тоже переживём
    tries.clear()
    assert r.spawn('id', False, 30) == 'child' and len(forgot) == 2


def test_no_known_hosts_no_forget(monkeypatch):
    monkeypatch.setattr(engine.Remote, '_spawn', lambda self, *a: (_ for _ in ()).throw(engine.StepError(engine.HOSTKEY_CHANGED)))
    monkeypatch.setattr(engine, 'forget_host', lambda *a: (_ for _ in ()).throw(AssertionError('не должен забывать')))
    try:
        engine.Remote({'ip': '192.0.2.1'}, None).spawn('id', False, 30)
    except engine.StepError as e:
        assert str(e) == engine.HOSTKEY_CHANGED


def test_installer_forgets_changed_hostkey_once(monkeypatch):
    calls, forgot, logs = [], [], []

    def run(self, cmd, timeout=120):
        calls.append(cmd)
        if len(calls) == 1:
            raise engine.StepError(engine.HOSTKEY_CHANGED)
        return 0, '0\n'
    monkeypatch.setattr(engine.Remote, 'run', run)
    monkeypatch.setattr(engine, 'forget_host', lambda kh, h, p=22: forgot.append((kh, h, p)))
    r = engine.Remote({'ip': '192.0.2.1', 'known_hosts': '/tmp/kh', 'ssh_port': 2222}, None)
    engine.wait_ssh(r, logs.append, timeout=60)
    assert forgot == [('/tmp/kh', '192.0.2.1', 2222)] and calls.count('id -u') == 2
    assert any('забыт' in x for x in logs)


def test_installer_stops_if_hostkey_changes_again(monkeypatch):
    forgot = []

    def run(self, cmd, timeout=120):
        raise engine.StepError(engine.HOSTKEY_CHANGED)
    monkeypatch.setattr(engine.Remote, 'run', run)
    monkeypatch.setattr(engine, 'forget_host', lambda kh, h, p=22: forgot.append(h))
    r = engine.Remote({'ip': '192.0.2.1', 'known_hosts': '/tmp/kh'}, None)
    try:
        engine.wait_ssh(r, lambda m: None, timeout=60)
    except engine.StepError as e:
        assert str(e) == engine.HOSTKEY_CHANGED and forgot == ['192.0.2.1']
    else:
        raise AssertionError('повторная смена ключа не остановила установку')


def test_install_waits_for_unattended_upgrades(monkeypatch):
    class R:
        def __init__(self, *out):
            self.out, self.cmds = list(out), []

        def run(self, cmd, timeout=120):
            self.cmds.append(cmd)
            return 0, self.out.pop(0) if len(self.out) > 1 else self.out[0]
    logs = []
    r = R('APT_FREE\n')
    engine.free_apt(r, logs.append)
    assert logs == [] and len(r.cmds) == 1
    # пауза снимается сама: сначала заказан возврат таймеров, и только потом они остановлены; включённость не меняем
    cmd = r.cmds[0]
    assert cmd.index('systemd-run') < cmd.index('systemctl stop $T') and '--on-active=3600 systemctl start $T' in cmd and 'disable' not in cmd and 'mask' not in cmd
    engine.free_apt(R('APT_PAUSED\nAPT_FREE\n'), logs.append)
    assert len(logs) == 1 and 'на паузе' in logs.pop()
    engine.free_apt(R('APT_UU\nAPT_FREE\n'), logs.append)
    assert logs == ['на сервере шли автообновления системы — остановил их']
    logs.clear()
    engine.free_apt(R('APT_UU\nAPT_BUSY\n', 'APT_BUSY\nAPT_PKG linux-firmware:all\n', 'APT_FREE\n'), logs.append)
    assert 'обновления системы' in logs[0] and 'linux-firmware' in logs[1] and ':all' not in logs[1] and 'закончились' in logs[2]
    logs.clear()
    r = R('APT_BUSY\n')
    engine.free_apt(r, logs.append)
    assert len(r.cmds) == 1 + engine.APT_MINUTES and 'подождёт' in logs[-1]


def test_xray_check_hy2_over_udp_and_survives_ssh_reset(monkeypatch):
    """Нода «только Hysteria2»: порт слушают по UDP; сброс SSH на одной попытке проверку не обрывает."""
    monkeypatch.setattr(engine.time, 'sleep', lambda s: None)
    cmds, logs = [], []

    class R:
        def run(self, cmd, timeout=120):
            cmds.append(cmd)
            if len(cmds) == 2:
                raise engine.StepError('SSH: kex_exchange_identification: read: Connection reset by peer')
            return 0, ('UNCONN 0 0 0.0.0.0:443 0.0.0.0:*\n' if len(cmds) > 2 else '') + '@@@\n'
    assert engine.xray_problem(R(), 443, logs.append, tries=5, every=1, udp=True) == ''
    assert all('ss -ulnH' in c for c in cmds) and any('попробую ещё' in x for x in logs)
    assert any('443/udp ✓' in x for x in logs)


def test_xray_check_reports_ssh_failure(monkeypatch):
    monkeypatch.setattr(engine.time, 'sleep', lambda s: None)

    class R:
        def run(self, cmd, timeout=120):
            raise engine.StepError('SSH: соединение закрыто')
    assert 'не удалось проверить Xray' in engine.xray_problem(R(), 443, lambda m: None, tries=3, every=1)
