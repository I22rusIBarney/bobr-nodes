"""Заморозка после 16 КБ: настоящая раздача, вердикты чекеров, установка и починка."""
import asyncio
import subprocess

import pytest

from bot import cut16 as c
from bot import runner as rn
from bot import speed
from tests.test_automation import env  # noqa: F401


def test_verdict():
    assert c.verdict('CUT 200 102400 0.4')['state'] == 'ok'
    assert c.verdict('CUT 200 16100 15.001') == {'kb': 16, 'state': 'frozen'}
    assert c.verdict('CUT 200 16100 2.0')['state'] == 'slow'          # оборвалось сразу — не заморозка
    assert c.verdict('CUT 200 90000 15,0')['state'] == 'slow'
    assert c.verdict('CUT 000 0 15.0')['state'] == 'none' and c.verdict('ошибка') is None


def test_real_server_and_curl(monkeypatch):
    monkeypatch.setattr(c, 'LIVE', 30)
    sh = lambda cmd, t: subprocess.run(['bash', '-c', cmd], capture_output=True, text=True, timeout=t).stdout  # noqa: E731
    r = c.check(sh, '127.0.0.1', [('мск', lambda cmd, t: sh('unset http_proxy; ' + cmd, t))], c.fetch)
    assert r and r['state'] == 'ok' and r['good'] == ['мск']


def go(*answers, up='CUT_UP', got=c.SIZE):
    said = []

    def ask(a):
        return lambda cmd, t: (said.append(cmd), a)[1]
    return c.check(lambda cmd, t: up, '1.2.3.4', [(str(i), ask(a)) for i, a in enumerate(answers)], lambda u: got, lambda s: None), said


def test_votes():
    ice, ok = 'CUT 200 16100 15.0', 'CUT 200 102400 1.0'
    r, said = go(ice, ice)
    assert r['state'] == 'frozen' and r['kb'] == 16 and len(said) == 4    # каждую заморозку — дважды
    assert go(ice, ok)[0]['state'] == 'part' and go(ok, ok)[0]['state'] == 'ok'
    assert go('CUT 000 0 15.0')[0]['state'] == 'closed'                    # из-за рубежа открыто, из России нет — закрыт адрес
    assert go('нет ответа')[0] is None
    assert go(ice, got=0)[0] is None and go(ice, up='CUT_NOPY')[0] is None
    assert 'другого хостера' in c.words(go(ice)[0]) and 'Часть' in c.words(go(ice, ok)[0])


def test_install_stops(env, tmp_path):  # noqa: F811
    store, prof, pilot, *_ = env
    r = rn.Runner(store, None, tmp_path)
    seen, res = [], {'state': 'frozen', 'kb': 16}

    async def cut(node):
        seen.append(node)
        return res

    async def render(jid, *a, **k):
        pass
    r.cut_check, r.render = cut, render
    jid = store.add_job('b', prof['id'], 1, {'ip': '1.2.3.4', 'password': 'p'})
    d = {'ip': '1.2.3.4', 'password': 'p', 'own': True, 'ssh': {'user': 'root', 'port': 22, 'password': 'p', 'key': ''}}
    with pytest.raises(rn.Fail, match='первые 16 КБ'):
        asyncio.run(r._frozen(jid, d, prof))
    assert seen[0]['ip'] == '1.2.3.4' and seen[0]['ssh_password'] == 'p'
    asyncio.run(r._frozen(jid, d, {**prof, 'mon_precheck': 'off'}))
    asyncio.run(r._frozen(jid, {**d, 'installer': 'xenc'}, prof))           # вход через CDN сеть хостера не касается
    assert len(seen) == 1
    res.update(state='part', bad=['МТС'], good=['Мегафон'])
    asyncio.run(r._frozen(jid, d, prof))
    asyncio.run(r._frozen(jid, d, prof))
    assert store.job(jid)['data']['pre_note'].count('МТС') == 1              # не молчим, но и не повторяемся


def test_repair_goes_to_new_node(env, monkeypatch):  # noqa: F811
    store, prof, pilot, *_ = env
    from bot.monitor import Monitor
    m, said = Monitor(store, pilot.runner, None, {1}), []

    async def say(p, text, markup=None, st=None, type_='', **kw):
        said.append(text)
    monkeypatch.setattr(m, 'say', say)
    monkeypatch.setattr(m, 'how_of', lambda p, s: 'freeze')
    st = {'addr': 'a.x', 'name': 'a', 'uuid': 'a', 'tok': 'aaaaaaaa', 'status': 'repairing'}
    asyncio.run(m.next_step(prof, st))
    assert st['status'] == 'confirm' and st['step'] == 'replace' and '🥶' in said[0] and 'другого хостера' in said[0]
    mem = {'u': {'h': [[1, .1, 1]], 'cut': True, 'ice': True}}
    assert 'Режут сеть хостера' in speed.text(prof, {'u': 'de1'}, mem, ['u'], [], 1)


def test_reason_when_check_fails():
    why = []
    c.check(lambda cmd, t: 'CUT_NOPY', '1.2.3.4', [('мск', lambda cmd, t: '')], lambda u: 0, lambda s: None, why=why)
    assert 'Python' in why[0]
    assert 'закрыт целиком' in c.words({'state': 'closed', 'kb': 0, 'bad': ['мск'], 'good': []})
