import asyncio
import json
import time

import pytest

from bot import autopilot as ap
from bot import selfupdate as su
from bot.pcache import CACHE
from bot.store import Store


class Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, uid, text, **kw):
        self.sent.append((uid, text))


class Access:
    admins = {1}

    def recipients(self, prof):
        return [1]


class Panel:
    def __init__(self, nodes):
        self.nodes, self.bound, self.fail = nodes, [], None

    def call(self, method, path, body=None):
        if self.fail:
            from bot import engine
            raise engine.StepError(self.fail)
        if (method, path) == ('GET', '/api/nodes'):
            return [dict(n) for n in self.nodes]
        if (method, path) == ('POST', '/api/nodes/bulk-actions/update'):
            self.bound.append(body)
            return {}
        if (method, path) == ('GET', '/api/system/stats') and getattr(self, 'uptime', None) is not None:
            return {'uptime': self.uptime}
        if path in ('/api/system/metadata',) and getattr(self, 'version', None):
            return {'version': self.version}
        from bot import engine
        raise engine.StepError(f'HTTP 404 {path}')


def node(uuid, plugin=None, connected=True, address=None):
    return {'uuid': uuid, 'name': uuid, 'address': address or f'{uuid}.example', 'isDisabled': False,
            'isConnected': connected, 'activePluginUuid': plugin}


@pytest.fixture
def env(tmp_path, monkeypatch):
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g', 'panel_url': f'https://p{tmp_path.name}', 'panel_token': 't'})
    bot = Bot()
    pilot = ap.Autopilot(store, None, bot, Access())
    pl = Panel([])
    pl.url = f'https://p{tmp_path.name}'
    monkeypatch.setattr(pilot, 'panel', lambda prof: pl)
    return store, store.profile(pid), pilot, pl, bot


def test_panel_watchdog_tells_once_and_on_recovery(env):
    store, prof, pilot, pl, bot = env
    pl.fail = 'HTTP 502'
    t = 1_000_000.0
    asyncio.run(pilot.panel_load(now=t))
    asyncio.run(pilot.panel_load(now=t + 180))
    assert bot.sent == []                       # меньше 5 минут — молчим
    asyncio.run(pilot.panel_load(now=t + 360))
    asyncio.run(pilot.panel_load(now=t + 540))
    assert len(bot.sent) == 1 and 'не отвечает' in bot.sent[0][1]
    pl.fail = None
    asyncio.run(pilot.panel_load(now=t + 720))
    assert len(bot.sent) == 2 and 'снова отвечает' in bot.sent[1][1]
    asyncio.run(pilot.panel_load(now=t + 900))
    assert len(bot.sent) == 2


def test_short_outage_is_silent(env):
    store, prof, pilot, pl, bot = env
    pl.fail = 'timeout'
    asyncio.run(pilot.panel_load(now=1000.0))
    pl.fail = None
    asyncio.run(pilot.panel_load(now=1180.0))
    assert bot.sent == []


def test_plugin_guard_binds_only_free_nodes(env):
    store, prof, pilot, pl, bot = env
    pl.nodes = [node('a', 'p1'), node('b', 'p1'), node('manual'), node('other', 'p2')]
    asyncio.run(pilot.panel_load(now=1000.0))
    assert pl.bound == [{'uuids': ['manual'], 'fields': {'activePluginUuid': 'p1'}}]


def test_plugin_guard_does_nothing_without_group_plugin(env):
    store, prof, pilot, pl, bot = env
    pl.nodes = [node('a'), node('b')]
    asyncio.run(pilot.panel_load(now=1000.0))
    assert pl.bound == []


def test_offline_tracking_and_cleanup(env, monkeypatch):
    store, prof, pilot, pl, bot = env
    now = time.time()
    pl.nodes = [node('dead', connected=False), node('ok'), node('mine', connected=False, address='mine.example')]
    asyncio.run(pilot.panel_load(now=now - 8 * 86400))
    asyncio.run(pilot.panel_load(now=now))
    # сервер бота без ноды в панели (установка не удалась) и сервер мёртвой ноды
    j1 = store.add_job('b', prof['id'], 1, {'server_id': 11, 'ip': '203.0.113.1', 'domain': 'lost.example'})
    store.update_job(j1, status='failed')
    j2 = store.add_job('b', prof['id'], 1, {'server_id': 12, 'ip': '203.0.113.2', 'domain': 'mine.example'})
    store.update_job(j2, status='done')
    for j in (j1, j2):  # покупки давние — не «установка ещё идёт»
        store._q('UPDATE jobs SET updated_at=? WHERE id=?', (now - 86400, j))

    class BC:
        RETRY_FOR = 0

        async def servers(self):
            return [{'id': 11, 'ip': '203.0.113.1', 'price_kop': 30000}, {'id': 12, 'ip': '203.0.113.2', 'price_kop': 30000},
                    {'id': 99, 'ip': '198.51.100.9', 'price_kop': 1}]
    monkeypatch.setattr(ap, 'bcloud_from', lambda store, tg: BC())
    monkeypatch.setattr(ap, 'buyer_of', lambda store, prof: 1)
    monkeypatch.setattr('bot.monitor.resolve_all', lambda names: {})
    CACHE.put(prof, 'nodes', pl.nodes)
    # первая проверка без ноды — ещё не повод: ждём CLEAN_CONFIRM подряд
    assert asyncio.run(pilot.cleanup(prof, now - ap.CLEAN_CONFIRM - 60))['servers'] == []
    c = asyncio.run(pilot.cleanup(prof, now))
    assert [x['id'] for x in c['servers']] == [11] and c['servers'][0]['why'] == 'установка не удалась'
    assert c['waste_kop'] == 30000
    assert sorted((x['uuid'], x['server_id']) for x in c['dead']) == [('dead', None), ('mine', 12)]
    asyncio.run(pilot.report_cleanup(now))
    asyncio.run(pilot.report_cleanup(now + 3600))
    clean = [t for _, t in bot.sent if 'Можно убрать' in t]
    assert len(clean) == 1   # тот же список — не чаще раза в неделю


def _cleanup_env(env, monkeypatch, servers, resolved=None):
    store, prof, pilot, pl, bot = env

    class BC:
        RETRY_FOR = 0

        async def servers(self):
            return servers
    monkeypatch.setattr(ap, 'bcloud_from', lambda store, tg: BC())
    monkeypatch.setattr(ap, 'buyer_of', lambda store, prof: 1)
    monkeypatch.setattr('bot.monitor.resolve_all', lambda names: {k: v for k, v in (resolved or {}).items() if k in names})
    CACHE.put(prof, 'nodes', pl.nodes)


def _old_job(store, prof, data, status, age=86400):
    j = store.add_job('b', prof['id'], 1, data)
    store.update_job(j, status=status)
    store._q('UPDATE jobs SET updated_at=? WHERE id=?', (time.time() - age, j))
    return j


def _twice(pilot, prof, now):
    asyncio.run(pilot.cleanup(prof, now - ap.CLEAN_CONFIRM - 60))
    return asyncio.run(pilot.cleanup(prof, now))


def test_cleanup_retry_on_same_server_is_not_failed(env, monkeypatch):
    """Первая установка упала, повтор на том же сервере удался: сервер занят нодой, а не «установка не удалась»."""
    store, prof, pilot, pl, bot = env
    pl.nodes = [node('n1', address='de1.example')]
    _old_job(store, prof, {'server_id': 21, 'ip': '203.0.113.21', 'domain': 'de1.example'}, 'failed', age=3 * 86400)
    _old_job(store, prof, {'server_id': 21, 'ip': '203.0.113.21', 'domain': 'de1.example', 'node_uuid': 'n1'}, 'done')
    _cleanup_env(env, monkeypatch, [{'id': 21, 'ip': '203.0.113.21', 'price_kop': 42000}])
    assert _twice(pilot, prof, time.time())['servers'] == []


def test_cleanup_follows_node_by_uuid_after_address_change(env, monkeypatch):
    """Адрес ноды в панели сменили на другой домен — нода та же (UUID), сервер не «лишний»."""
    store, prof, pilot, pl, bot = env
    pl.nodes = [node('n2', address='new-name.example')]
    _old_job(store, prof, {'server_id': 22, 'ip': '203.0.113.22', 'domain': 'old-name.example', 'node_uuid': 'n2'}, 'done')
    _cleanup_env(env, monkeypatch, [{'id': 22, 'ip': '203.0.113.22', 'price_kop': 45000}])
    assert _twice(pilot, prof, time.time())['servers'] == []
    assert pilot.get(f'ap:srv:{prof["id"]}')['22']['uuid'] == 'n2'


def test_cleanup_matches_node_domain_resolving_to_server_ip(env, monkeypatch):
    """Ноду завели руками под своим доменом: A-запись ведёт на IP сервера — сервер занят."""
    store, prof, pilot, pl, bot = env
    pl.nodes = [node('n3', address='manual.example')]
    _old_job(store, prof, {'server_id': 23, 'ip': '203.0.113.23', 'domain': 'auto.example'}, 'failed')
    _cleanup_env(env, monkeypatch, [{'id': 23, 'ip': '203.0.113.23', 'price_kop': 1}],
                 resolved={'manual.example': {'203.0.113.23'}})
    assert _twice(pilot, prof, time.time())['servers'] == []


def test_cleanup_remembers_node_and_reports_when_it_vanished(env, monkeypatch):
    """Нода была на сервере и пропала из панели: в списке с датой, когда её видели; пока не прошло CLEAN_CONFIRM — молчим."""
    store, prof, pilot, pl, bot = env
    now = time.time()
    pl.nodes = [node('n4', address='203.0.113.24')]
    _old_job(store, prof, {'server_id': 24, 'ip': '203.0.113.24', 'domain': 'x.example'}, 'done')
    _cleanup_env(env, monkeypatch, [{'id': 24, 'ip': '203.0.113.24', 'price_kop': 100}])
    assert asyncio.run(pilot.cleanup(prof, now - 2 * 86400))['servers'] == []
    pl.nodes = []
    CACHE.put(prof, 'nodes', pl.nodes)
    assert asyncio.run(pilot.cleanup(prof, now - 3600))['servers'] == []   # только что пропала
    c = asyncio.run(pilot.cleanup(prof, now - 3600 + ap.CLEAN_CONFIRM + 60))
    assert [x['id'] for x in c['servers']] == [24] and c['servers'][0]['why'].startswith('нода пропала из панели')


def test_cleanup_stale_domain_pointing_elsewhere_does_not_hide_server(env, monkeypatch):
    """Домен из задачи теперь ведёт на другой сервер: по нему эту покупку занятой не считаем."""
    store, prof, pilot, pl, bot = env
    pl.nodes = [node('n5', address='moved.example')]
    _old_job(store, prof, {'server_id': 25, 'ip': '203.0.113.25', 'domain': 'moved.example'}, 'done')
    _cleanup_env(env, monkeypatch, [{'id': 25, 'ip': '203.0.113.25', 'price_kop': 100}],
                 resolved={'moved.example': {'198.51.100.77'}})
    assert [x['id'] for x in _twice(pilot, prof, time.time())['servers']] == [25]


def test_cleanup_node_with_old_ip_after_ip_change(env, monkeypatch):
    """IP сервера сменили, а в панели у ноды (заведённой руками) остался старый: нода этого сервера, он не лишний."""
    store, prof, pilot, pl, bot = env
    now = time.time()
    pl.nodes = [node('n6', address='203.0.113.60')]
    _old_job(store, prof, {'server_id': 26, 'ip': '203.0.113.99', 'domain': 'other.example'}, 'failed')
    srv = [{'id': 26, 'ip': '203.0.113.61', 'price_kop': 100}]   # Астра уже выдала новый IP
    _cleanup_env(env, monkeypatch, srv)
    pilot.put(f'ap:srv:{prof["id"]}', {'26': {'ips': ['203.0.113.60']}})  # прежний IP помним, связи с нодой ещё не было
    asyncio.run(pilot.cleanup(prof, now - ap.CLEAN_CONFIRM - 60))
    assert pilot.get(f'ap:srv:{prof["id"]}')['26']['how'] == 'old_ip'
    assert asyncio.run(pilot.cleanup(prof, now))['servers'] == []
    assert pilot.get(f'ap:srv:{prof["id"]}')['26']['uuid'] == 'n6'
    assert pilot.get(f'ap:srv:{prof["id"]}')['26']['ips'] == ['203.0.113.60', '203.0.113.61']


def test_cleanup_old_ip_now_at_another_server_is_ignored(env, monkeypatch):
    """Прежний IP сервера теперь у другого нашего сервера — по нему не связываем."""
    store, prof, pilot, pl, bot = env
    pl.nodes = [node('n7', address='203.0.113.70')]
    _old_job(store, prof, {'server_id': 27, 'ip': '203.0.113.70', 'domain': 'a.example'}, 'failed')
    _old_job(store, prof, {'server_id': 28, 'ip': '203.0.113.80', 'domain': 'b.example', 'node_uuid': 'n7'}, 'done')
    _cleanup_env(env, monkeypatch, [{'id': 27, 'ip': '203.0.113.71', 'price_kop': 100},
                                    {'id': 28, 'ip': '203.0.113.70', 'price_kop': 100}])
    assert [x['id'] for x in _twice(pilot, prof, time.time())['servers']] == [27]


def test_selfupdate_due():
    c = {'on': True, 'hour': 4, 'tz': 0, 'last': ''}
    import calendar
    at = lambda h: calendar.timegm(time.strptime(f'2026-11-02 {h:02d}:30', '%Y-%m-%d %H:%M'))  # noqa: E731
    assert su.due({**c, 'on': False}, False, at(4))[0] is False
    assert su.due(c, False, at(3))[0] is False
    ok, day = su.due(c, False, at(4))
    assert ok and day == '2026-11-02'
    assert su.due(c, False, at(6))[0] is True          # окно 3 часа
    assert su.due(c, False, at(7))[0] is False
    assert su.due({**c, 'last': '2026-11-02'}, False, at(5))[0] is False
    assert su.due(c, True, at(4)) == (False, 'идут задачи — попробую через час')
    assert su.due({**c, 'hour': 23}, False, at(1))[0] is True  # через полночь


def test_selfupdate_clean_and_note(tmp_path):
    assert su.clean({'on': True, 'hour': 5}, {'on': False, 'hour': 4, 'tz': 0}) == {'on': True, 'hour': 5, 'tz': 0}
    with pytest.raises(ValueError):
        su.clean({'hour': 24}, {})
    (tmp_path / 'update-note.txt').write_text('abc1234 def5678\nПлагины нод\n<b>x</b>\n', encoding='utf-8')
    note = su.take_note(str(tmp_path))
    assert 'abc1234 → def5678' in note and '• Плагины нод' in note and '&lt;b&gt;' in note
    assert su.take_note(str(tmp_path)) is None
    (tmp_path / 'version.txt').write_text('0123456789abcdef\t01.11.2026 07:00\tКэш\n', encoding='utf-8')
    assert su.version(str(tmp_path)) == {'number': su.current(), 'sha': '0123456', 'date': '01.11.2026 07:00', 'subject': 'Кэш'}
    assert json.loads(json.dumps(su.cfg(type('S', (), {'get': lambda self, k: ''})()))) == {'on': False, 'hour': 4, 'tz': 0, 'last': '', 'once': False}


def test_node_links_debounced_and_batched(env):
    store, prof, pilot, pl, bot = env
    t = 1_000_000.0
    pl.nodes = [node('a', connected=False), node('b', connected=False), node('c')]
    asyncio.run(pilot.panel_load(now=t))
    asyncio.run(pilot.panel_load(now=t + 180))
    assert bot.sent == []                                   # меньше 5 минут — ещё не пишем
    asyncio.run(pilot.panel_load(now=t + 360))
    assert len(bot.sent) == 1 and '2 нод потеряли связь' in bot.sent[0][1]
    asyncio.run(pilot.panel_load(now=t + 540))
    assert len(bot.sent) == 1                               # повторно не пишем
    pl.nodes = [node('a'), node('b', connected=False), node('c')]
    asyncio.run(pilot.panel_load(now=t + 720))
    assert len(bot.sent) == 2 and 'снова на связи' in bot.sent[1][1] and '<b>a</b>' in bot.sent[1][1]
    feed = pilot.notify.feed(1)['items']
    assert [x['type'] for x in feed] == ['node.up', 'node.down']


def test_versions_and_panel_restart(env):
    store, prof, pilot, pl, bot = env
    n = {**node('a'), 'versions': {'node': '2.2.0', 'xray': '25.1.1'}}
    pl.nodes, pl.uptime, pl.version = [n], 5000, '2.2.0'
    asyncio.run(pilot.panel_load(now=1000.0))
    assert bot.sent == []                                   # первое наблюдение — просто запоминаем
    pl.nodes = [{**n, 'versions': {'node': '2.2.1', 'xray': '25.1.1'}}]
    pl.uptime = 30                                          # аптайм стал меньше — перезапуск
    asyncio.run(pilot.panel_load(now=1200.0))
    feed = [x['type'] for x in pilot.notify.feed(1)['items']]
    assert 'panel.restart' in feed                          # «колокольчик» по умолчанию — в Telegram не уходит
    assert all('перезапустилась' not in t for _, t in bot.sent)
    assert 'node.version' in feed


def test_node_fill_by_online(env):
    store, prof, pilot, pl, bot = env
    store.save_profile({**prof, 'auto': {'online_max': 100}})
    t = 1_000_000.0
    pl.nodes = [{**node('a'), 'usersOnline': 95}]
    for i in range(4):
        asyncio.run(pilot.panel_load(now=t + i * 180))
    assert not [x for _, x in bot.sent if 'Онлайн' in x]          # ~12 минут — ещё не пишем
    asyncio.run(pilot.panel_load(now=t + 4 * 180))
    full = [x for _, x in bot.sent if 'Онлайн 95 из 100' in x]
    assert len(full) == 1 and 'заполняется' in full[0]
    asyncio.run(pilot.panel_load(now=t + 5 * 180))
    assert len([x for _, x in bot.sent if 'Онлайн' in x]) == 1     # повторно не пишем
    pl.nodes = [{**node('a'), 'usersOnline': 60}]
    asyncio.run(pilot.panel_load(now=t + 6 * 180))
    assert 'снова свободно' in bot.sent[-1][1]
    peaks = pilot.online_peaks(prof['id'], pl.nodes, now=t + 6 * 180)
    assert peaks == [{'uuid': 'a', 'name': 'a', 'country': '', 'now': 60, 'peak': 95}]


def test_node_fill_off_by_default(env):
    store, prof, pilot, pl, bot = env
    pl.nodes = [{**node('a'), 'usersOnline': 5000}]
    for i in range(8):
        asyncio.run(pilot.panel_load(now=1000.0 + i * 180))
    assert bot.sent == []
