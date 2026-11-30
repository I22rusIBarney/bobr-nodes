from bot import engine


class R:
    def __init__(self, addrs, off_ok=True):
        self.addrs, self.off_ok, self.cmds = addrs, off_ok, []

    def run(self, cmd, timeout=120):
        self.cmds.append(cmd)
        if cmd.startswith('BOBR_IPV6=ls'):
            return 0, '\n'.join(self.addrs) + '\n'
        return 0, 'V6_OFF\n' if self.off_ok else 'V6_LEFT\n'


def test_ru_ipv6_disabled():
    r, logs = R(['2a03:6f00::1']), []
    assert engine.ipv6_guard(r, logs.append, lambda a: 'RU') is True
    assert 'disable_ipv6 = 1' in r.cmds[-1] and engine.IPV6_OFF_FILE in r.cmds[-1]


def test_foreign_ipv6_kept():
    r = R(['2a01:4f8::1'])
    assert engine.ipv6_guard(r, lambda t: None, lambda a: 'DE') is False
    assert len(r.cmds) == 1


def test_no_ipv6_no_lookup():
    def boom(a):
        raise AssertionError
    assert engine.ipv6_guard(R([]), lambda t: None, boom) is False


def test_lookup_failure_keeps_ipv6():
    def fail(a):
        raise OSError('net')
    r, logs = R(['2a03:6f00::1']), []
    assert engine.ipv6_guard(r, logs.append, fail) is False
    assert len(r.cmds) == 1 and any('оставляю' in t for t in logs)


def test_private_and_garbage_ignored():
    assert engine.server_ipv6(R(['fd00::1', 'junk', '2a03:6f00::1'])) == ['2a03:6f00::1']


def test_disable_failure_reported():
    logs = []
    assert engine.ipv6_guard(R(['2a03:6f00::1'], off_ok=False), logs.append, lambda a: 'RU') is False
    assert any('не удалось' in t for t in logs)
