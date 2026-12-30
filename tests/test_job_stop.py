"""Остановить идущую установку; обновить бота, не дожидаясь задач; ход долгой команды."""
import subprocess
import sys
import time

import pytest

from bot import engine, selfupdate
from bot.store import Store


class Local(engine.Remote):
    """Вместо ssh — та же оболочка на месте."""
    def _spawn(self, cmd, tty, timeout):
        import pexpect
        engine.stop_check(self.logfile)
        c = pexpect.spawn('bash', ['-c', cmd], encoding='utf-8', timeout=timeout, echo=False)
        c.logfile_read = self.logfile
        return c


def test_say_and_result(tmp_path):
    said = []
    with open(tmp_path / 'l', 'w') as lf:
        rc, out = Local({'ip': '203.0.113.1'}, lf).run('echo A; echo "BN_SAY ставлю Docker"; echo "BN_SAY качаю"; echo XE_OK; exit 3', 20, say=said.append)
    assert said == ['ставлю Docker', 'качаю'] and 'A' in out and 'XE_OK' in out and rc == 3


def test_time_limit(tmp_path):
    with pytest.raises(engine.StepError):
        Local({'ip': '203.0.113.1'}, None).run('while :; do echo "BN_SAY x"; sleep 0.3; done', 2, say=lambda t: None)


def test_stop_kills_command_and_blocks_next(tmp_path):
    import threading
    lf = open(tmp_path / 'job-1.log', 'w')
    r, res = Local({'ip': '203.0.113.1'}, lf), []

    def work():
        try:
            try:
                r.run('sleep 60', 90)
            except engine.StepError:
                pass            # шаг, который переживает свои неудачи
            res.append('дальше')
        except engine.Stopped as e:
            res.append(str(e))
    t = threading.Thread(target=work)
    t.start()
    time.sleep(1)
    t0 = time.time()
    engine.stop_job(lf.name)
    t.join(10)
    assert res == ['остановлено вами'] and time.time() - t0 < 5
    with pytest.raises(engine.Stopped):
        r.run('true', 5)
    engine.STOPPED.discard(lf.name)
    assert r.run('true', 5)[0] == 0


def test_update_does_not_wait_when_forced(tmp_path, monkeypatch):
    monkeypatch.setenv('DATA_DIR', str(tmp_path))
    st = Store(f'{tmp_path}/bot.db')
    jobs = [{'status': 'deploying'}]
    monkeypatch.setattr(Store, 'active_jobs', lambda self: jobs)
    assert selfupdate.main(['x', 'check', '--now']) == 1
    st.set('self_update_force', '1')
    jobs[0]['status'] = 'buying'
    assert selfupdate.main(['x', 'check', '--now']) == 1
    jobs[0]['status'] = 'deploying'
    assert selfupdate.main(['x', 'check', '--now']) == 0 and not st.get('self_update_force')


def test_broken_packages_stop_the_job():
    class R:
        logfile = None
        n = {'ip': '203.0.113.1'}
        outs = ['0', 'APT_BUSY\nAPT_QUIET 3000\nAPT_HOLD 8 3000 dpkg --configure\n', 'APT_STILL\nAPT_BROKEN shim-signed\n']

        def run(self, cmd, timeout=0):
            return 0, self.outs.pop(0)
    with pytest.raises(engine.AptBroken, match='shim-signed.*Переустановите'):
        engine.wait_ssh(R(), lambda t: None, 5)


def test_old_shell_is_replaced(tmp_path):
    if sys.platform != 'linux':
        return
    cmd = (engine.OLD_RUN + 'echo $$ > /run/bn-install.pid; ').replace('/run/bn-install.pid', f'{tmp_path}/bn-install.pid')
    a = subprocess.Popen(['bash', '-c', cmd + 'sleep 30; echo no'])
    time.sleep(0.7)
    subprocess.run(['bash', '-c', cmd + 'true'], timeout=10)
    assert a.wait(5) != 0


def test_runner_stops_install_and_can_repeat(tmp_path):
    import asyncio

    from bot.runner import Runner

    async def go():
        st = Store(f'{tmp_path}/bot.db')
        pid = st.save_profile({'name': 'Тест', 'panel_url': 'https://p.example.com', 'panel_token': 't', 'domain_zone': 'example.com'}) \
            if hasattr(st, 'save_profile') else st.add_profile({'name': 'Тест'})
        calls = []

        def deploy(node, prof, lf, log, stage):
            calls.append(1)
            log('ставлю')
            if len(calls) == 1:
                Local({'ip': '203.0.113.1'}, lf).run('sleep 60', 90)
            node['panel_uuid'] = ''
        r = Runner(st, None, tmp_path / 'logs')
        r.deploy_xenc = deploy
        r.find_node = lambda *a: ''
        sent = []
        r.feedback = type('F', (), {'job_failed': lambda s, j: sent.append(j), 'job_done': lambda s, j: None})()

        async def same(jid, d, prof, bc):
            return d
        r._precheck = same
        d = {'own': True, 'ip': '203.0.113.1', 'domain': 'a.example.com', 'name': 'a', 'password': 'x', 'installer': 'xenc'}
        jid = st.add_job('b', pid, 0, d)
        r.start(jid)
        for _ in range(50):
            await asyncio.sleep(0.1)
            if st.job(jid)['status'] == 'deploying' and engine.RUNNING.get(str(r.log_path(jid))):
                break
        assert r.can_stop(st.job(jid))
        assert await r.stop(jid)
        assert st.job(jid)['error'] == 'остановлено вами' and not sent
        st.update_job(jid, status='queued', error='')
        r.start(jid)
        await asyncio.wait_for(r.wait_all(), 20)
        assert len(calls) == 2 and st.job(jid)['status'] == 'done', st.job(jid)['error']
    asyncio.run(go())
