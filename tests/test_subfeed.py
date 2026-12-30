"""Подписка не открывается с чекера: бот замечает, передаёт её файлом и объясняет, если дело в другом."""
import asyncio
import json
import subprocess

import pytest

from bot import checker as ck
from bot import engine
from bot import monitor as M
from bot import subfeed as F
from bot.store import Store


def cfg(name, addr, port=443, extra=()):
    return {'remarks': name, 'outbounds': [{'tag': 'proxy', 'protocol': 'vless', 'settings': {'vnext': [{'address': addr, 'port': port, 'users': [{'id': 'x', 'encryption': 'none'}]}]}},
                                           *extra, {'tag': 'direct', 'protocol': 'freedom'}]}


CFGS = [cfg('🇺🇸 USA', 'n04.ex.com', 8443), cfg('Франция', 'fr.ex.com', 443, [{'tag': 'hy', 'protocol': 'hysteria', 'settings': {'address': 'hy.ex.com', 'port': 44562}}])]


def answer(monkeypatch, body, code=200):
    monkeypatch.setattr(F.ups, '_get', lambda url, h, pub: (code, body if isinstance(body, bytes) else json.dumps(body).encode(), {}))


def test_load_and_reasons(monkeypatch):
    answer(monkeypatch, CFGS)
    got = F.load('https://sub.ex.com/A')
    assert F.has(got, {'address': 'n04.ex.com', 'port': 8443}) and F.has(got, {'address': 'hy.ex.com', 'port': 44562})
    assert F.has(got, {'address': 'other', 'port': 1, 'remark': 'франция'}) and not F.has(got, {'address': 'n04.ex.com', 'port': 443, 'remark': 'x'})
    for body, code, why in ((b'', 404, 'ошибкой 404'), (b'<html>', 200, 'веб-страница'), ([cfg('Подписка истекла', '0.0.0.0', 1)], 200, 'Подписка истекла')):
        answer(monkeypatch, body, code)
        with pytest.raises(engine.StepError, match=why):
            F.load('https://sub.ex.com/A')


def test_names_come_back():
    items = json.loads(F.text(CFGS, 'bnodes-g7'))
    assert items[0]['remarks'] == 'bnodes-g7¦🇺🇸 USA'
    p = ck.unmark({'subName': '', 'groupName': '', 'name': 'bnodes-g7¦🇺🇸 USA'})
    assert (p['subName'], p['name']) == ('bnodes-g7', '🇺🇸 USA')
    p = ck.unmark({'subName': 'bnodes-g1', 'groupName': 'bnodes-g7¦NL', 'name': 'bnodes-g7¦NL | proxy'})
    assert p['subName'] == 'bnodes-g1'          # у подписок по ссылке имя уже есть
    p = ck.unmark({'subName': '', 'groupName': 'bnodes-g7¦NL', 'name': 'bnodes-g7¦NL | proxy'})
    assert (p['subName'], p['groupName'], p['name']) == ('bnodes-g7', 'NL', 'NL | proxy')
    assert 'SUBSCRIPTION_URL="https://a/1#bnodes-g1,file:///subs/bnodes-g7.json"' in ck.env_text([(1, 'https://a/1'), (7, ck.feed_url(7))], 'p')


class Shell:
    def run(self, cmd, timeout=0):
        r = subprocess.run(['bash', '-c', cmd], capture_output=True, text=True)
        return r.returncode, r.stdout


def test_file_is_delivered_whole(tmp_path, monkeypatch):
    monkeypatch.setattr(ck, 'DIR', str(tmp_path))
    (tmp_path / 'subs').mkdir()
    import random
    body = json.dumps([{'remarks': 'Ж', 'x': ''.join(random.choice('0123456789abcdef') for _ in range(400000))}], ensure_ascii=False)
    ck.put_file(Shell(), 7, body)
    assert (tmp_path / 'subs/bnodes-g7.json').read_text() == body and len(list((tmp_path / 'subs').iterdir())) == 1


def test_probe_words(tmp_path):
    def curl(body):
        (tmp_path / 'curl').write_text('#!/bin/bash\nwhile [ $# -gt 0 ]; do [ "$1" = -o ] && O=$2; shift; done\n' + body)
        (tmp_path / 'curl').chmod(0o755)

        class R:
            def run(self, cmd, timeout=0):
                return 0, subprocess.run(['bash', '-c', f'PATH={tmp_path}:$PATH; {cmd}'], capture_output=True, text=True).stdout
        return F.probe(R(), "https://sub.ex.com/A'b")
    assert curl('printf 000; exit 6') == 'адрес подписки не открывается из России'
    assert 'ошибкой 403' in curl('printf 403') and curl('echo "[{}]" > $O; printf 200') == ''
    assert 'другое' in curl('echo "<html>" > $O; printf 200')


@pytest.mark.parametrize('probe', ['адрес подписки не открывается из России', ''])
def test_monitor_heals(tmp_path, monkeypatch, probe):
    st = Store(tmp_path / 'db')
    a = st.save_profile({'name': 'a', 'panel_url': 'https://p', 'panel_token': 't', 'mon_sub': 'https://sub.a/1'})
    b = st.save_profile({'name': 'b', 'panel_url': 'https://p', 'panel_token': 't', 'mon_sub': 'https://sub.b/1'})
    cid = st.save_checker({'name': 'Москва', 'ip': '203.0.113.1', 'status': 'running', 'api_password': 'x', 'subs_mark': 'm'})
    runner = type('R', (), {'bot_key': staticmethod(lambda: ('k', 'p')), 'known_hosts': staticmethod(lambda: 'kh')})()
    mon = M.Monitor(st, runner, None, {1})
    answer(monkeypatch, CFGS)
    monkeypatch.setattr(M.subfeed, 'probe', lambda r, url: probe)
    res = {cid: [{'subName': ck.sub_name(a), 'lastCheck': 1, 'online': True}]}
    assert not asyncio.run(mon.heal_subs(res))                  # первый раз — чекер мог только запуститься
    assert asyncio.run(mon.heal_subs(res))
    ch, why = st.checker(cid), mon.why_of(b)['by'][str(cid)]
    if probe:
        assert mon.subs(ch) == [(a, 'https://sub.a/1'), (b, 'file:///subs/bnodes-g%d.json' % b)] and 'передаю' in why['text']
        assert 'USA' in mon.feed_files(ch)[b] and a not in mon.feed_files(ch)
    else:
        assert not ch.get('fed') and ch['subs_mark'] == '' and 'не перечитал' in why['text']
    assert not asyncio.run(mon.heal_subs(res))                  # разобрались — час не дёргаем


def test_bad_subscription_is_not_blamed_on_russia(tmp_path, monkeypatch):
    st = Store(tmp_path / 'db')
    b = st.save_profile({'name': 'b', 'panel_url': 'https://p', 'panel_token': 't', 'mon_sub': 'https://sub.b/1'})
    cid = st.save_checker({'name': 'Москва', 'ip': '203.0.113.1', 'status': 'running', 'api_password': 'x'})
    mon = M.Monitor(st, type('R', (), {'bot_key': staticmethod(lambda: ('k', 'p')), 'known_hosts': staticmethod(lambda: 'kh')})(), None, {1})
    answer(monkeypatch, b'', 404)
    asyncio.run(mon.heal_subs({cid: []}))
    assert not asyncio.run(mon.heal_subs({cid: []})) and 'ошибкой 404' in mon.why_of(b)['by'][str(cid)]['text'] and not st.checker(cid).get('fed')


class Panel:
    """Панель с пользователями: чужой с тем же именем, свой просроченный или никого."""
    def __init__(self, users=()):
        self.users = {u['username']: u for u in users}

    def call(self, m, path, body=None):
        if path == '/api/internal-squads':
            return {'internalSquads': [{'uuid': 's1', 'name': 'A', 'inbounds': [{'uuid': 'i'}]}, {'uuid': 's2', 'name': 'B', 'inbounds': [{'uuid': 'j'}]},
                                       {'uuid': 's3', 'name': 'Пустой', 'inbounds': []}, {'uuid': 's4', 'name': 'Bobr Test NL', 'inbounds': [{'uuid': 'i'}]}]}
        if path.startswith('/api/users/by-username/'):
            u = self.users.get(path.rsplit('/', 1)[1])
            if not u:
                raise engine.StepError('404')
            return u
        if m == 'POST':
            self.users[body['username']] = {**body, 'uuid': 'new', 'subscriptionUrl': 'https://sub.ex.com/New1'}
            return self.users[body['username']]
        if m == 'PATCH':
            u = next(x for x in self.users.values() if x['uuid'] == body['uuid'])
            u.update(body)
            return u
        raise engine.StepError('404')


def test_make_user():
    p = Panel()
    u, new = F.make_user(p)
    assert new and u['username'] == 'bobr_checker' and u['activeInternalSquads'] == ['s1', 's2'] and u['trafficLimitBytes'] == 0 and u['hwidDeviceLimit'] == 0
    # уже заводили, но истёк и без нового сквада — чиним его, второго не создаём
    p = Panel([{'username': 'bobr_checker', 'uuid': 'u1', 'description': F.NOTE, 'status': 'EXPIRED', 'activeInternalSquads': [{'uuid': 's9'}], 'subscriptionUrl': 'https://sub.ex.com/Old1'}])
    u, new = F.make_user(p)
    assert not new and u['status'] == 'ACTIVE' and set(u['activeInternalSquads']) == {'s1', 's2', 's9'} and len(p.users) == 1
    # чужой с таким именем не тронут
    p = Panel([{'username': 'bobr_checker', 'uuid': 'u1', 'description': 'клиент', 'activeInternalSquads': []}])
    u, new = F.make_user(p)
    assert new and u['username'] == 'bobr_checker_2' and p.users['bobr_checker']['activeInternalSquads'] == []


def test_button_connects_group(tmp_path, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    from bot.access import Access
    from bot.runner import Runner
    from bot.web import build_web
    from tests.test_tenant_guard import ADMIN, init_data
    headers = lambda u: {'X-Init-Data': init_data(u)}  # noqa: E731
    st = Store(tmp_path / 'db')
    pid = st.save_profile({'name': 'gisem', 'panel_url': 'https://p', 'panel_token': 't'})
    runner = Runner(st, None, tmp_path / 'logs')
    mon = M.Monitor(st, runner, None, {1})
    monkeypatch.setattr(engine, 'Panel', lambda *a: Panel())
    answer(monkeypatch, CFGS)

    async def go():
        c = TestClient(TestServer(build_web(st, runner, '42:TEST', {1}, access=Access(st, {1}), data_dir=tmp_path, monitor=mon)))
        await c.start_server()
        try:
            r = await c.post(f'/api/profiles/{pid}/monitor/make-sub', json={}, headers=headers(1))
            d = await r.json()
            assert r.status == 200 and d['user'] == 'bobr_checker' and 'добавьте чекер' in d['warn'], d
            assert st.profile(pid)['mon_sub'] == 'https://sub.ex.com/New1'
            assert (await c.post(f'/api/profiles/{pid}/monitor/make-sub', json={}, headers=headers(1))).status == 400
        finally:
            await c.close()
    asyncio.run(go())


def test_reason_is_shown_at_once(tmp_path, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    from bot.access import Access
    from bot.pcache import CACHE
    from bot.runner import Runner
    from bot.web import build_web
    from tests.test_tenant_guard import init_data
    st = Store(tmp_path / 'db')
    pid = st.save_profile({'name': 'gisem', 'panel_url': 'https://p-why', 'panel_token': 't', 'mon_sub': 'https://sub.ex.com/A'})
    runner = Runner(st, None, tmp_path / 'logs')
    mon = M.Monitor(st, runner, None, {1})
    cid = st.save_checker({'name': 'Москва', 'ip': '203.0.113.1', 'status': 'running', 'api_password': 'x'})
    hosts = [{'uuid': 'h1', 'remark': 'USA', 'address': 'n04.ex.com', 'port': 8443}, {'uuid': 'h2', 'remark': 'Нет в подписке', 'address': 'zz', 'port': 1}]

    async def go():
        c = TestClient(TestServer(build_web(st, runner, '42:TEST', {1}, access=Access(st, {1}), data_dir=tmp_path, monitor=mon)))
        await c.start_server()

        async def why():
            CACHE.put(st.profile(pid), 'hosts', hosts)
            r = await c.get(f'/api/profiles/{pid}/hosts/why', headers={'X-Init-Data': init_data(1)})
            assert r.status == 200, await r.text()
            return await r.json()
        try:
            answer(monkeypatch, CFGS)
            d = await why()
            assert '1 из 2' in d['text'] and d['by'] == [['Москва', 'бот ещё не опрашивал его после запуска']]
            row = {'subName': ck.sub_name(pid), 'server': 'n04.ex.com', 'port': 8443, 'lastCheck': 1, 'online': True}
            for res, say in ((None, 'не отвечает'), ([], 'ни одного сервера'), ([{**row, 'lastCheck': 0}], 'первый замер'), ([{**row, 'online': False}] * 3, 'нет выхода в интернет'),
                             ([row], 'открываются: 1'), ([{**row, 'server': 'чужой'}], 'от другой панели')):
                mon.results = {cid: res}
                assert say in (await why())['by'][0][1], say
            answer(monkeypatch, [cfg('Другая', 'other.ex.com')])
            d = await why()
            assert d['renew'] and 'другой панели' in d['text']
            answer(monkeypatch, b'', 404)
            d = await why()
            assert d['renew'] and 'не годится' in d['text'] and '/A' not in d['text']      # саму ссылку не показываем
        finally:
            await c.close()
    asyncio.run(go())
