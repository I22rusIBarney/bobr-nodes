"""Новые хосты сами попадают в проверку из России; пользователь чекеров получает недостающие сквады."""
import asyncio
import json

import pytest

from bot import autowatch as A
from bot import checker as ck
from bot import monitor as M
from bot.engine import StepError
from bot.store import Store

TPL = [{'uuid': 't1', 'name': 'Balancer_nl', 'templateType': 'XRAY_JSON', 'templateJson': {'remnawave': {'injectHosts': [
    {'selector': {'type': 'tagRegex', 'pattern': '^NL$'}, 'tagPrefix': 'nl'}]}, 'routing': {'balancers': [{'tag': 'b', 'selector': ['nl']}]}}}]


def host(u, name, ib='', port=443, **k):
    return {'uuid': u, 'remark': name, 'address': f'{u}.ex.com', 'port': port, 'inbound': {'configProfileInboundUuid': ib}, **k}


HOSTS = [host('h1', 'XRE-media', 'i1', isHidden=True, tags=['NL']), host('h2', 'Netherlands', 'i1', xrayJsonTemplateUuid='t1'),
         host('h3', 'Старый', 'i2'), host('h4', 'Потерянный', 'i1', isHidden=True), host('h5', 'Выключен', 'i1', isDisabled=True),
         host('h6', 'АВТО-ВЫБОР', 'i1', xrayJsonTemplateUuid='t1'),
         host('h7', 'Проба', 'i1', internalSquads={'mode': 'ALLOW_ONLY', 'squads': ['s9']})]


class Panel:
    def __init__(self, squads=('s1',), known=True):
        self.user, self.known, self.calls = {'uuid': 'u1', 'username': 'checker', 'activeInternalSquads': [{'uuid': s} for s in squads]}, known, []

    def templates(self):
        return TPL

    def call(self, m, path, body=None):
        self.calls.append((m, path))
        if path == '/api/users/by-short-uuid/AbC123':
            if not self.known:
                raise StepError('Панель: 404 Not Found')
            return self.user
        if path == '/api/internal-squads':
            return {'internalSquads': [{'uuid': 's1', 'name': 'Default', 'inbounds': [{'uuid': 'i2'}]}, {'uuid': 's2', 'name': 'Все', 'inbounds': [{'uuid': 'i1'}, {'uuid': 'i9'}]},
                                       {'uuid': 's3', 'name': 'NL', 'inbounds': [{'uuid': 'i1'}]}, {'uuid': 's9', 'name': 'Bobr Test NL', 'inbounds': [{'uuid': 'i1'}]}]}
        if (m, path) == ('PATCH', '/api/users'):
            self.user['activeInternalSquads'] = [{'uuid': s} for s in body['activeInternalSquads']]
            return {}
        if path == '/api/nodes':
            return [{'uuid': 'n1', 'address': 'h1.ex.com', 'name': 'media', 'isConnected': True, 'configProfile': {'activeInbounds': ['i1']}}]
        if path == '/api/hosts':
            return HOSTS
        raise AssertionError(path)


def skip(name):
    return M.Monitor.skip_group(name, M.SKIP_DEFAULT)


def test_pick_only_what_clients_get():
    assert A.pick(HOSTS, TPL, {'t1'}, skip) == {'h1', 'h2', 'h3'}


def test_adds_smallest_missing_squad(tmp_path):
    st, p = Store(tmp_path / 'db'), Panel()
    prof = {'id': 1, 'mon_sub': 'https://sub.ex.com/api/sub/AbC123'}
    assert A.cover(st, prof, p, HOSTS, {'h1', 'h2', 'h3'}) == {'added': ['NL'], 'user': 'checker'}
    assert {s['uuid'] for s in p.user['activeInternalSquads']} == {'s1', 's3'}      # прежние на месте, «Bobr Test» не взяли
    n = len(p.calls)
    assert A.cover(st, prof, p, HOSTS, {'h1', 'h2', 'h3'}) == {} and len(p.calls) == n      # без перемен панель не дёргаем
    assert A.cover(st, prof, p, HOSTS, {'h1', 'h3'}, force=True) == {} and ('PATCH', '/api/users') not in p.calls[n:]


def test_unknown_user_is_explained(tmp_path):
    st = Store(tmp_path / 'db')
    assert A.cover(st, {'id': 1, 'mon_sub': 'https://sub.ex.com/AbC123'}, Panel(known=False), HOSTS, {'h1'}) == {}
    assert 'нет пользователя' in json.loads(st.get('mon_cover:1'))['err']


@pytest.mark.parametrize('auto', [True, False])
def test_group_check_uses_it(tmp_path, monkeypatch, auto):
    st, panel = Store(tmp_path / 'db'), Panel()
    pid = st.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'mon_sub': 'https://sub.ex.com/AbC123', 'mon_auto': auto, 'mon_hosts': {'h3': False}})
    monkeypatch.setattr(M.engine, 'Panel', lambda *a: panel)
    monkeypatch.setattr(M, 'resolve_all', lambda names: {})
    mon, sent = M.Monitor(st, None, None, {1}), []

    async def emit(t, text, *a, **k):
        sent.append((t, text))
    mon.notify = type('N', (), {'emit': staticmethod(emit)})()
    sub = ck.sub_name(pid)
    res = {1: [{'subName': sub, 'groupName': 'Netherlands', 'name': 'nl-1', 'server': 'h1.ex.com', 'port': 443, 'online': True, 'lastCheck': 1}]}

    async def go():
        await mon.check_group(st.profile(pid), res)
        for t in list(mon._bg):
            t.cancel()
    asyncio.run(go())
    seen = {k.split(':host:')[1] for k in st.mon_all(f'{pid}:host:')}
    if auto:
        assert seen == {'h1', 'h2'} and mon.covered and sent[0][0] == 'node.checkers' and 'NL' in sent[0][1]      # h3 выключили руками
        assert st.mon(f'{pid}:host:h1')['data'] == 1
    else:
        assert not seen & {'h1', 'h2'} and not sent
