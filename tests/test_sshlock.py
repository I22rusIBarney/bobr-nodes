"""SSH на нодах только для бота: правила, самооткрытие, проба, расписание, переезд."""
import asyncio
import os
import shutil
import subprocess
import time

import pytest

from bot import autopilot as ap
from bot import engine
from bot import sshlock as sl
from tests.test_automation import env, node  # noqa: F401

FAKE = r'''#!/usr/bin/env python3
"""iptables понарошку: цепочки в файле."""
import json, os, sys
f = os.environ['FW'] + '/' + os.path.basename(sys.argv[0])
ch = json.load(open(f)) if os.path.exists(f) else {'INPUT': ['-p tcp --dport 22 -j ACCEPT']}
a = sys.argv[1:]
if a[0] == '-w': a = a[2:]
op, c, r = a[0], a[1], ' '.join(a[2:])
if op == '-S':
    if c not in ch: sys.exit(1)
    print('-P INPUT ACCEPT' if c == 'INPUT' else '-N ' + c)
    for x in ch[c]: print('-A', c, x)
elif op == '-N':
    if c in ch: sys.exit(1)
    ch[c] = []
elif c not in ch: sys.exit(1)
elif op == '-F': ch[c] = []
elif op == '-X': del ch[c]
elif op == '-A': ch[c].append(r)
elif op == '-I': ch[c].insert(0, ' '.join(a[3:]))
elif op == '-D': ch[c].remove(r)
json.dump(ch, open(f, 'w'))
'''


class Box:
    """Настоящий скрипт с поддельным iptables в своей папке."""

    def __init__(self, tmp):
        self.t, self.c = tmp, tmp / 'conf'
        self.c.mkdir()
        (tmp / 'bin').mkdir()
        for n in ('iptables', 'ip6tables'):
            (tmp / 'bin' / n).write_text(FAKE)
            (tmp / 'bin' / n).chmod(0o755)
        self.s = sl.SCRIPT.replace('/etc/bnodes-ssh', str(self.c)).replace('PATH=/usr/sbin', f'PATH={tmp}/bin:/usr/sbin').replace('/run/', f'{tmp}/')
        self.put(ips='203.0.113.5\n2001:db8::5\n', ports='22,2200', alive=int(time.time()))

    def put(self, **kw):
        for k, v in kw.items():
            (self.c / k).write_text(str(v))

    def go(self, *a):
        return subprocess.run(['bash', '-c', self.s, 'x', *a], capture_output=True, text=True, env={**os.environ, 'FW': str(self.t)}).stdout.strip()

    def rules(self, n='iptables', c='INPUT'):
        r = subprocess.run([str(self.t / 'bin' / n), '-S', c], capture_output=True, text=True, env={**os.environ, 'FW': str(self.t)}).stdout
        return [x for x in r.splitlines() if x.startswith('-A')]


@pytest.mark.skipif(not shutil.which('flock'), reason='нет flock')
def test_script_closes_and_opens_itself(tmp_path):
    b = Box(tmp_path)
    assert b.go() == 'SSHL_OFF' and len(b.rules()) == 1
    b.put(closed='', trial=int(time.time()) + 240)
    assert b.go() == 'SSHL_CLOSED'
    assert '--dports 22,2200' in b.rules()[0] and '--syn' in b.rules()[0]
    assert b.rules(c='BNSSH') == ['-A BNSSH -s 203.0.113.5 -j ACCEPT', '-A BNSSH -j DROP']
    assert b.rules('ip6tables', 'BNSSH') == ['-A BNSSH -s 2001:db8::5 -j ACCEPT', '-A BNSSH -j DROP']
    assert b.go() == 'SSHL_CLOSED' and len(b.rules()) == 2          # повтор ничего не множит
    b.put(until=int(time.time()) + 3600)
    assert b.go() == 'SSHL_OPEN hour' and len(b.rules()) == 1
    b.put(until=1)
    assert b.go() == 'SSHL_CLOSED'
    b.put(alive=int(time.time()) - 4 * 86400)                       # бот пропал
    assert b.go() == 'SSHL_OPEN alive' and len(b.rules()) == 1
    b.put(alive=int(time.time()))
    assert b.go() == 'SSHL_CLOSED'
    b.put(trial=5)                                                  # проба кончилась, бот не подтвердил
    assert b.go() == 'SSHL_OFF' and len(b.rules()) == 1 and not (b.c / 'closed').exists()
    b.put(closed='', ips='')                                        # адреса бота нет — стену не ставим
    assert b.go() == 'SSHL_BAD' and not any('DROP' in x for x in b.rules(c='BNSSH'))
    assert b.go('off') == 'SSHL_OFF' and len(b.rules()) == 1


def test_bot_address_found_through_parents():
    cmd = sl.WHO + 'echo "[$A]"'
    e = {k: v for k, v in os.environ.items() if k != 'SSH_CONNECTION'}
    run = lambda c, x: subprocess.run(['bash', '-c', c], capture_output=True, text=True, env={**e, **x}).stdout.strip()  # noqa: E731
    assert run(cmd, {'SSH_CONNECTION': '::ffff:203.0.113.5 50000 10.0.0.1 22'}) == '[203.0.113.5]'
    import shlex
    assert run(f'env -u SSH_CONNECTION bash -c {shlex.quote(cmd)}; true', {'SSH_CONNECTION': '203.0.113.9 1 10.0.0.1 22'}) == '[203.0.113.9]'   # как под sudo


def test_commands_are_valid_and_safe():
    for c in (sl.close_cmd(22, ['1.2.3.4', '2001:db8::/32']), sl.CONFIRM, sl.keep_cmd([]), sl.hour_cmd(), sl.OPEN, sl.SCRIPT):
        assert subprocess.run(['bash', '-n', '-c', c], capture_output=True).returncode == 0
    assert sl.clean_ips(' 1.2.3.4, 10.1.2.3/24\n1.2.3.4 2001:DB8::1') == ['1.2.3.4', '10.1.2.0/24', '2001:db8::1']
    for bad in ("1.2.3.4'; reboot", '0.0.0.0/0', 'дом', '::/0'):
        with pytest.raises(ValueError):
            sl.clean_ips(bad)


class Srv:
    def __init__(self, own=False, answer='SSHL_CLOSED', enters=True):
        self.own, self.answer, self.enters, self.ran = own, answer, enters, []

    def run(self, cmd, timeout):
        self.ran.append(cmd)
        if cmd == sl.STATE:
            return 'OS_SELF' if self.own else 'OS_BOOTID a'
        if cmd == sl.CONFIRM and not self.enters:
            raise engine.StepError('нет ответа')
        return 'SSHL_OFF' if cmd == sl.OPEN else self.answer


def test_close_is_a_trial_until_bot_enters_again():
    go = lambda s: sl.close(s.run, 22, [], lambda _: None)  # noqa: E731
    s = Srv()
    assert go(s)['state'] == 'closed' and s.ran[-1] == sl.CONFIRM
    s = Srv(own=True)
    assert go(s)['state'] == 'skip' and len(s.ran) == 1             # сервер бота не трогаем
    s = Srv(enters=False)
    r = go(s)
    assert r['state'] == 'err' and 'откроет вход сам' in r['err'] and s.ran.count(sl.CONFIRM) == 3
    s = Srv(answer='SSHL_NOIP')
    assert 'с какого адреса' in go(s)['err'] and s.ran[-1] == sl.OPEN and sl.CONFIRM not in s.ran


def test_group_flow(env, monkeypatch):  # noqa: F811
    store, prof, pilot, pl, bot = env
    pl.nodes = [node('a'), node('b'), node('c')]
    lock, calls, off = pilot.sshlock, [], set()

    def targets(p, ns):
        return [{'uuid': n['uuid'], 'name': n['uuid'], 'ip': '1.1.1.1', 'ssh': {}} for n in ns if n.get('isConnected') and not n.get('isDisabled')], []

    def one(p, t, what):
        calls.append((t['uuid'], what, t['was']))
        now = int(time.time())
        if what == 'open':
            return {'state': 'open', 'err': '', 'at': now}
        if what == 'hour':
            return {'until': now + 3600, 'at': now, 'err': ''}
        return {'state': 'err', 'err': 'нет входа', 'at': now} if t['uuid'] == 'b' else {'state': 'closed', 'err': '', 'at': now}
    monkeypatch.setattr(pilot.osup, 'targets', targets)
    monkeypatch.setattr(lock, 'one', one)

    async def go():
        now = time.time()
        await lock.tick(now)
        assert calls == []                                          # по умолчанию выключено
        a = ap.clean_auto({'ssh_lock': True, 'ssh_ips': '5.5.5.5'}, prof)
        p = store.profile(prof['id'])
        store.save_profile({**p, 'auto': a})
        p = store.profile(prof['id'])
        await lock.tick(now + 4000)
        assert sorted(x[0] for x in calls) == ['a', 'b', 'c']
        text = bot.sent[-1][1]
        assert 'Закрыл вход для остальных: a, c' in text and 'b — нет входа' in text
        n = len(calls)
        await lock.tick(now + 8000)
        assert len(calls) == n                                      # только что обходили — ни закрытых, ни упавших не дёргаем
        await lock.safe(p, 'hour', 'a', True)
        assert calls[-1] == ('a', 'hour', 'closed')
        v = {r['uuid']: r['state'] for r in lock.view(p, pl.nodes)['rows']}
        assert v == {'a': 'hour', 'b': 'err', 'c': 'closed'}
        pl.nodes[2]['isConnected'] = False                          # закрытую ведём и без связи с панелью
        calls.clear()
        assert lock.extra(p) == ['5.5.5.5'] and await lock.allow_move(['9.9.9.9', 'мусор']) == ['b']
        assert lock.extra(p) == ['5.5.5.5', '9.9.9.9'] and ('c', 'keep', 'closed') in calls
        await lock.allow_move([])
        assert lock.extra(p) == ['5.5.5.5']
        store.save_profile({**p, 'auto': {**a, 'ssh_lock': False}})
        calls.clear()
        await lock.tick(now + 12000)
        assert {(x[0], x[1]) for x in calls} >= {('a', 'open'), ('c', 'open')}
        assert not any(r['state'] == 'closed' for r in lock.view(p, pl.nodes)['rows'])
    asyncio.run(go())


def test_peer_watch(env, monkeypatch):  # noqa: F811
    store, prof, pilot, pl, bot = env
    from bot import peerwatch as pw
    from bot.bcloud import BcloudError, BcloudUnavailable
    w = pw.PeerWatch(store, pilot.notify, 'https://nodes.example.com')
    st, calls = {'up': True, 'net': True, 'old': False}, []

    class C:
        async def _call(self, m, path, retry_for=None, **kw):
            calls.append((path, kw.get('json')))
            if not st['up']:
                raise BcloudUnavailable('нет')
            if st['old'] and path == '/watch':
                raise BcloudError('x', 404, 'Not Found')

    async def online():
        return st['net']
    monkeypatch.setattr(w, 'client', C)
    monkeypatch.setattr(pw, 'online', online)
    store.set('bcloud_url', 'https://cloud.example.com')

    async def go():
        t = 1_800_000_000.0
        n0 = len(bot.sent)
        await w.tick(t)
        assert ('/watch', {'url': 'https://nodes.example.com'}) in calls and w.view()['state'] == 'on'
        st.update(up=False, net=False)
        for i in range(1, 8):
            await w.tick(t + 60 * i)
        assert len(bot.sent) == n0                                  # интернета нет у нас
        st['net'] = True
        for i in range(8, 16):
            await w.tick(t + 60 * i)
        assert len(bot.sent) == n0 + 1 and 'не отвечает' in bot.sent[-1][1] and w.view()['down']
        st.update(up=True, old=True)
        await w.tick(t + 7200)
        assert 'снова работает' in bot.sent[-1][1] and w.view() == {'state': 'old', 'down': False}
        store.set('bcloud_url', 'http://bot:8000')
        assert w.view()['state'] == 'same'
    asyncio.run(go())
