"""Своя нода — по UUID, а не по имени или адресу: удаление, мост и починка не задевают чужие ноды с тем же адресом."""
import pytest

from bot import engine
from bot import xbridge as xb

MINE = {'uuid': 'u-bot', 'name': 'de1', 'address': 'de1.example.com'}
HAND = {'uuid': 'u-hand', 'name': 'de1', 'address': '203.0.113.7'}   # добавлена руками на тот же сервер, по IP
OTHER = {'uuid': 'u-other', 'name': 'de1', 'address': '198.51.100.9'}


def test_remove_by_uuid_only_that_node():
    got = engine.nodes_to_remove([MINE, HAND, OTHER], '203.0.113.7', 'de1.example.com', uuid='u-bot')
    assert [n['uuid'] for n in got] == ['u-bot']


def test_remove_by_address_prefers_domain_and_never_both():
    got = engine.nodes_to_remove([MINE, HAND], '203.0.113.7', 'de1.example.com')
    assert [n['uuid'] for n in got] == ['u-bot']                    # нода по IP на том же сервере не задета
    # домена нет — по IP, но только если такая нода одна
    assert [n['uuid'] for n in engine.nodes_to_remove([HAND], '203.0.113.7', '')] == ['u-hand']
    twin = {**HAND, 'uuid': 'u-hand2'}
    assert engine.nodes_to_remove([HAND, twin], '203.0.113.7', '') == []


def test_remove_by_address_skips_kept_nodes():
    assert engine.nodes_to_remove([HAND], '203.0.113.7', '', keep={'u-hand'}) == []


def test_hosts_of_staying_nodes_are_kept():
    hosts = [
        {'uuid': 'h-mine', 'address': 'de1.example.com', 'nodes': []},
        {'uuid': 'h-cdn', 'address': 'cdn-de1.example.com', 'nodes': []},
        {'uuid': 'h-bound', 'address': 'any.example.com', 'nodes': ['u-bot']},
        {'uuid': 'h-hand', 'address': '203.0.113.7', 'nodes': []},              # хост ноды, добавленной руками
        {'uuid': 'h-hand-bound', 'address': 'de1.example.com', 'nodes': ['u-hand']},
    ]
    got = {h['uuid'] for h in engine.hosts_to_remove(hosts, [MINE], [MINE, HAND], '203.0.113.7', 'de1.example.com')}
    assert got == {'h-mine', 'h-cdn', 'h-bound'}


class NodesPanel(engine.Panel):
    def __init__(self, nodes):
        self.nodes, self.calls = [dict(n) for n in nodes], []

    def balancer_templates(self):
        return set()

    def call(self, method, path, body=None):
        self.calls.append((method, path))
        if (method, path) == ('GET', '/api/nodes'):
            return self.nodes
        if (method, path) == ('POST', '/api/nodes'):
            n = {'uuid': f'u-new{len(self.nodes)}', **body}
            self.nodes.append(n)
            return n
        if (method, path) == ('PATCH', '/api/nodes'):
            return {}
        if (method, path) == ('GET', '/api/hosts'):
            return []
        if (method, path) == ('GET', '/api/internal-squads'):
            return {'internalSquads': []}
        if (method, path) == ('POST', '/api/hosts'):
            return {'uuid': 'h-new'}
        if path.startswith('/api/node-plugins'):
            return {'nodePlugins': []} if method == 'GET' else {}
        if method == 'DELETE':
            self.nodes = [n for n in self.nodes if not path.endswith(n['uuid'])]
            return {}
        raise AssertionError((method, path))


PROF = {'uuid': 'p1', 'inbounds': [{'uuid': 'i1', 'tag': 'T', 'port': 443}]}


def test_bridge_does_not_take_someone_elses_node():
    pl = NodesPanel([HAND])
    node = {'ip': '203.0.113.7', 'domain': '203.0.113.7', 'name': 'Bridge', 'remark': 'Bridge'}
    with pytest.raises(engine.StepError, match='не займёт'):
        pl.attach(node, PROF, PROF['inbounds'], [], 2222, lambda t: None, tls=False, adopt=False)
    assert ('PATCH', '/api/nodes') not in pl.calls                   # профиль чужой ноды не тронут


def test_attach_reports_created_and_own_node():
    pl = NodesPanel([])
    node = {'ip': '203.0.113.50', 'domain': '203.0.113.50', 'name': 'Bridge', 'remark': 'Bridge'}
    uuid = pl.attach(node, PROF, PROF['inbounds'], [], 2222, lambda t: None, tls=False, adopt=False)
    assert uuid and node['panel_uuid'] == uuid and node['panel_created'] is True
    again = {**node, 'own_uuids': [uuid]}                              # переустановка моста — своя нода
    assert pl.attach(again, PROF, PROF['inbounds'], [], 2222, lambda t: None, tls=False, adopt=False) == uuid
    assert again['panel_created'] is False


def test_deploy_prefers_domain_over_ip():
    pl = NodesPanel([HAND, MINE])
    node = {'ip': '203.0.113.7', 'domain': 'de1.example.com', 'name': 'de1', 'remark': 'de1'}
    assert pl.attach(node, PROF, PROF['inbounds'], [], 2222, lambda t: None, tls=False) == 'u-bot'


def test_teardown_keeps_node_bridge_did_not_create():
    log = []
    pl = NodesPanel([HAND])
    xb.teardown_panel(pl, {'node': 'u-hand', 'node_created': False}, True, log.append)
    assert ('DELETE', '/api/nodes/u-hand') not in pl.calls and any('оставлена' in t for t in log)
    # мост, записанный до пометки своих нод: удаляем, только если имя ноды — имя входа моста
    pl = NodesPanel([HAND])
    xb.teardown_panel(pl, {'node': 'u-hand'}, True, log.append, names={'Bridge 203-0-113-7'})
    assert ('DELETE', '/api/nodes/u-hand') not in pl.calls
    own = {'uuid': 'u-entry', 'name': 'Bridge 203-0-113-7', 'address': '203.0.113.7'}
    pl = NodesPanel([own])
    xb.teardown_panel(pl, {'node': 'u-entry'}, True, log.append, names={'Bridge 203-0-113-7'})
    assert ('DELETE', '/api/nodes/u-entry') in pl.calls
    pl = NodesPanel([own])
    xb.teardown_panel(pl, {'node': 'u-entry', 'node_created': True}, True, log.append)
    assert ('DELETE', '/api/nodes/u-entry') in pl.calls


def test_repair_picks_the_node_from_its_group(tmp_path):
    """Две группы, в обеих нода de1. Чужую уже починили, моя лежит: со страницы моей ноды бот чинит мою,
    даже если токен кнопки устарел или достался от ноды другой группы."""
    import asyncio

    from bot import monitor as M
    from bot.store import Store
    store = Store(tmp_path / 'db.sqlite')
    mine = store.save_profile({'name': 'Моя', 'panel_url': 'https://a', 'panel_token': 't', 'mon_mode': 'ask'})
    other = store.save_profile({'name': 'Чужая', 'panel_url': 'https://b', 'panel_token': 't', 'mon_mode': 'ask'})
    store.set_mon(f'{other}:de1.b.com', {'addr': 'de1.b.com', 'uuid': 'u-b', 'name': 'de1', 'status': 'ok', 'tok': 'tb',
                                         'data': 3, 'fail': 0})
    store.set_mon(f'{mine}:de1.a.com', {'addr': 'de1.a.com', 'uuid': 'u-a', 'name': 'de1', 'status': 'down', 'tok': 'ta',
                                        'data': 3, 'fail': 3, 'steps_done': []})
    mon = M.Monitor(store, None, None, {1})
    started = []

    async def start_repair(prof, st, only_replace=False):
        started.append((prof['id'], st['uuid']))
        return 'Шаг: Final Mask'
    mon.start_repair = start_repair
    # токен от de1 чужой группы: по одному токену бот честно скажет, что та нода в порядке — и назовёт её
    msg = asyncio.run(mon.action('tb', 'fix'))
    assert 'de1.b.com' in msg and '«Чужая»' in msg and not started
    # со страницы моей ноды (группа + UUID) тот же устаревший токен не мешает — чинится моя
    assert asyncio.run(mon.action('tb', 'fix', None, mine, 'u-a')) == 'Шаг: Final Mask'
    assert started == [(mine, 'u-a')]
    # токена нет вовсе (страница из кэша) — тоже моя
    started.clear()
    asyncio.run(mon.action('', 'fix', None, mine, 'u-a'))
    assert started == [(mine, 'u-a')]
    # подпись в сообщениях — с адресом и группой
    head = mon.head(store.profile(mine), store.mon(f'{mine}:de1.a.com'))
    assert 'de1.a.com' in head and 'Моя' in head


def test_xhttp_mode_now():
    prof = {'config': {'inbounds': [{'tag': 'VLESS', 'port': 443}, {'tag': 'XHTTP-VLESS', 'port': 2083}]},
            'inbounds': [{'uuid': 'i-main', 'tag': 'VLESS'}, {'uuid': 'i-xh', 'tag': 'XHTTP-VLESS'}]}
    on = lambda a: {'address': a, 'inbound': {'configProfileInboundUuid': 'i-xh'}}  # noqa: E731
    assert engine.xhttp_mode_now(prof, [on('de1.a.com')], 'de1.a.com') == 'direct'
    assert engine.xhttp_mode_now(prof, [on('cdn-de1.a.com')], 'de1.a.com') == 'cdn'
    assert engine.xhttp_mode_now(prof, [on('de1.a.com'), on('cdn-de1.a.com')], 'de1.a.com') == 'both'
    assert engine.xhttp_mode_now(prof, [on('de2.a.com')], 'de1.a.com') == 'off'     # общий профиль: хосты другой ноды
    assert engine.xhttp_mode_now({'config': {'inbounds': []}, 'inbounds': []}, [], 'de1.a.com') == ''


def test_diagnose_offers_cdn_when_blocked():
    from bot import diagnose as dg
    f = {'panel': True, 'domain': 'de1.a.com', 'ip': '203.0.113.7', 'dns': ['203.0.113.7'], 'tcp': True, 'ssh': True,
         'target': '203.0.113.7', 'russia': {'c': ['bad'], 'nw': ['bad']}, 'checked_at': None}
    ids = [x['id'] for x in dg.verdict({**f, 'xhttp': 'direct'})['fixes']]
    assert ids[:2] == ['fix', 'cdn'] and 'reip' in ids
    assert 'cdn' not in [x['id'] for x in dg.verdict({**f, 'xhttp': 'both'})['fixes']]       # вход через CDN уже есть
    assert 'cdn' not in [x['id'] for x in dg.verdict({**f, 'domain': ''})['fixes']]          # без домена CDN не поставить


def test_bridge_retry_recognizes_its_own_entry_node():
    """Прошлая попытка моста создала ноду входа и упала дальше — повтор узнаёт её по адресу и имени входа моста."""
    pl = NodesPanel([{'uuid': 'u-entry', 'name': 'Bridge 203-0-113-50', 'address': '203.0.113.50'}])
    x = {'ip': '203.0.113.50', 'address': '203.0.113.50'}
    node = {'ip': '203.0.113.50', 'domain': '203.0.113.50', 'name': 'Bridge 203-0-113-50', 'remark': 'Bridge 203-0-113-50',
            'own_uuids': [n['uuid'] for n in pl.nodes if n['name'] in xb.entry_names(x)]}
    assert pl.attach(node, PROF, PROF['inbounds'], [], 2222, lambda t: None, tls=False, adopt=False) == 'u-entry'
