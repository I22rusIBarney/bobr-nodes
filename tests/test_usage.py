import pytest

from bot import usage as us

GB = 2**30
NOW = 1_798_300_000.0


def month(vals, node='Finland'):
    return {'days': [{'day': f'2026-12-{i + 1:02d}', 'bytes': int(v * GB), 'nodes': [[node, 'FI', int(v * GB)]] if v else []} for i, v in enumerate(vals)], 'nodes': []}


def test_fetch_tries_number_then_uuid_and_reads_days_and_nodes():
    seen = []

    def call(method, path):
        seen.append(path)
        if '/users/7?' in path:
            raise RuntimeError('панель GET: HTTP 400: bad')
        return {'categories': ['2026-12-25', '2026-12-26'], 'sparklineData': [30, 5],
                'series': [{'name': 'a', 'countryCode': 'DE', 'data': [10, 5]}, {'name': 'b', 'countryCode': 'FI', 'data': [20, 0]}]}
    got = us.fetch(call, {'7', 'ab-cd'}, NOW)
    assert '/users/7?start=' in seen[0] and '/users/ab-cd?' in seen[1]
    assert got['days'][0] == {'day': '2026-12-25', 'bytes': 30, 'nodes': [['b', 'FI', 20], ['a', 'DE', 10]]}
    assert [(n['name'], n['bytes']) for n in got['nodes']] == [('b', 20), ('a', 15)]

    def gone(method, path):
        raise RuntimeError('HTTP 404: Not Found')
    assert us.fetch(gone, {'7'}, NOW) is None

    def down(method, path):
        raise RuntimeError('timeout')
    with pytest.raises(RuntimeError):
        us.fetch(down, {'7'}, NOW)


@pytest.mark.parametrize('vals,kind', [
    ([1.5] * 24 + [1], 'calm'), ([1.5] * 24 + [140], 'spike'), ([1.5] * 18 + [60, 1, 70, 1, 1, 80, 1], 'repeat'),
    ([3] * 15 + [20] * 9, 'grow'), ([0] * 23 + [2, 3], 'new'), ([.2] * 24 + [2], 'calm')])
def test_story(vals, kind):
    s = us.story(month(vals))
    assert s['kind'] == kind and s['tone'] == {'calm': 'ok', 'new': ''}.get(kind, 'warn')


def test_story_words_and_seller_node():
    s = us.story(month([1.5] * 24 + [140]), exits=['Finland'])
    assert 'Сегодня — 140.0 ГБ' in s['text'] and '93 раза больше' in s['text'] and 'серверы продавца' in s['via'] and s['tone'] == '' and s['spikes'] == ['2026-12-25']
    assert 'круглые сутки' in us.story(month([1.5] * 25), even=True)['title']


def test_steps_keep_real_minutes_and_gaps():
    pts = [[NOW - 9000, 0], [NOW - 5400, 5], [NOW - 5000, 7], [NOW - 1800, 47], [NOW, 48]]
    assert [(round(s['to'] - s['from']), s['bytes']) for s in us.steps(pts, NOW)] == [(3600, 5), (3600, 42), (1800, 1)]
    assert us.steps([[NOW - 20000, 0], [NOW, 9]], NOW)[0]['bytes'] is None and us.steps([[NOW, 9]], NOW) == []


def test_view_without_panel_uses_bot_days():
    v = us.view({'traffic': [{'day': '2026-12-25', 'bytes': 5}], 'today': {'day': '2026-12-26', 'bytes': 7}, 'steps': []}, None)
    assert v['source'] == 'bot' and [d['bytes'] for d in v['days']] == [5, 7] and v['story']['kind'] == 'new'
    assert us.view({'traffic': [], 'today': None}, None)['story'] is None


def test_facts_say_what_to_do():
    from bot import guard as gd
    base = {'limit': 3, 'devices': 2, 'conn_list': [], 'device_list': [], 'links': [], 'level': 'warn', 'daily': GB, 'much': 10 * GB}
    f = gd.facts({**base, 'month': {'story': us.story(month([1.5] * 18 + [60, 1, 70, 1, 1, 80, 1]))}})
    assert f['tone'] == 'warn' and 'Всплески повторяются' in f['items'][0]['text'] and 'Спросите клиента' in f['todo']
    f = gd.facts({**base, 'month': {'story': us.story(month([1.5] * 24 + [140]))}})
    assert 'ничего не отключайте' in f['todo']
    assert 'Всё в порядке' in gd.facts(base)['todo']
    assert 'Перевыпустите' in gd.facts({**base, 'device_list': [{'server': True}]})['todo']


def test_card_over_http(tmp_path, monkeypatch):
    """Карточка с расходом из панели; медленная панель её не держит, упавшая — не ломает."""
    pytest.importorskip('aiohttp')
    import asyncio
    import datetime as dt
    import threading
    import types
    import time

    from aiohttp.test_utils import TestClient, TestServer

    from bot import engine, guard as gd
    from bot.access import Access
    from bot.runner import Runner
    from bot.store import Store
    from bot.web import build_web
    from tests.test_guard import FakeNotify, data, device, user
    from tests.test_tenant_guard import ADMIN, init_data
    store, now, gate = Store(tmp_path / 'db.sqlite'), time.time(), threading.Event()
    pid = store.save_profile({'name': 'Main', 'panel_url': 'https://p', 'panel_token': 't', 'guard': {'names': '', 'on': True, 'ai': False}})
    g = gd.Guard(store, FakeNotify(), ipinfo=lambda ip: {})
    day = lambda i: (dt.datetime.fromtimestamp(now, dt.timezone.utc).date() - dt.timedelta(days=i)).isoformat()  # noqa: E731

    def call(self, method, path, body=None):
        assert '/api/bandwidth-stats/users/' in path
        if 'users/u2?' in path:
            raise engine.StepError('панель не отвечает')
        if 'users/u3?' in path:
            gate.wait(20)
        vals = [2 * GB] * 29 + [100 * GB]
        return {'categories': [day(29 - i) for i in range(30)], 'sparklineData': vals, 'series': [{'name': 'fi', 'countryCode': 'FI', 'data': vals}]}
    monkeypatch.setattr(engine.Panel, 'call', call)

    async def go():
        users = [user(f'u{i}', f'n{i}', used=5 * GB) for i in (1, 2, 3)]
        await g.check(store.profile(pid), now, data(users, [device(f'hwid0000000{i}', f'u{i}') for i in (1, 2, 3)]))
        c = TestClient(TestServer(build_web(store, Runner(store, None, tmp_path / 'logs'), '42:TEST', {ADMIN}, access=Access(store, {ADMIN}), data_dir=tmp_path, autopilot=types.SimpleNamespace(guard=g))))
        await c.start_server()
        try:
            get = lambda k: c.get(f'/api/profiles/{pid}/guard/users/{k}', headers={'X-Init-Data': init_data(ADMIN)})  # noqa: E731
            r = await get('u1')
            d = await r.json()
            assert r.status == 200, d
            assert d['month']['source'] == 'panel' and d['month']['story']['kind'] == 'spike' and d['month']['nodes'][0]['name'] == 'fi'
            assert 'Разовый всплеск' in str(d['facts']['items']) and 'ids' not in d
            r = await get('u2')
            assert r.status == 200 and (await r.json())['month']['source'] == 'bot'
            slow = await (await get('u3')).json()
            assert slow['month']['loading'] and slow['name'] == 'n3'
            gate.set()
            assert (await (await get('u3')).json())['month']['source'] == 'panel'
        finally:
            gate.set()
            await c.close()
    asyncio.run(go())


def test_guard_does_not_judge_volume_behind_seller(tmp_path, monkeypatch):
    """Залп через ноду-выход баллов не даёт, а через обычную ноду или у того, кого за продавцом не видели, — даёт."""
    import asyncio

    from bot import engine, guard as gd
    from bot.store import Store
    from tests.test_guard import FakeNotify, conn, data, device, user
    from tests.test_guard import NOW as T
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'Main', 'panel_url': 'https://p', 'panel_token': 't', 'guard': {'names': '', 'on': True, 'ai': False}})
    g = gd.Guard(store, FakeNotify(), ipinfo=lambda ip: {'holder': 'M247' if ip == '95.1.1.1' else 'MTS'})
    node = {'u1': 'Finland', 'u2': 'de1', 'u3': 'Finland'}
    asked = []

    def call(self, method, path, body=None):
        k = path.split('/users/')[1].split('?')[0]
        asked.append(k)
        return {'categories': ['2025-11-09', '2025-11-10'], 'sparklineData': [0, 140 * GB], 'series': [{'name': node[k], 'countryCode': 'FI', 'data': [0, 140 * GB]}]}
    monkeypatch.setattr(engine.Panel, 'call', call)
    g.put(f'guard:hourly:{pid}', {k: [[T - 14400 + i * 3600, i * 100 * GB] for i in range(4)] for k in node})
    d = {**data([user(k, k, used=400 * GB) for k in node], [device(f'hwid0000000{k}', k) for k in node]),
         'conn': [conn('u1', '95.1.1.1', node='Finland'), conn('u2', '95.1.1.1', node='Finland'), conn('u3', '31.1.1.1', node='Finland')],
         'via': {'nodes': ['Finland'], 'ips': []}}
    found = asyncio.run(g.check(store.profile(pid), T, d))
    assert sorted(f['key'] for f in found) == ['u2', 'u3'] and sorted(asked) == ['u1', 'u2']
    card = g.detail(store.profile(pid), 'u1', T)
    assert card['score'] == 0 and card['reasons'][0]['w'] == 0 and 'завышена' in card['reasons'][0]['text'] and card['exits'] == ['Finland']
    assert g.detail(store.profile(pid), 'u3', T)['exits'] == []


def test_seller_volume_when_panel_is_silent():
    from bot import guard as gd
    f = [{'key': 'a', 'reasons': [{'code': 'rate'}, {'code': 'conn-host:1'}]}]
    ix = {'users': {'a': {'ids': {'a'}}}}

    def down(ids):
        raise RuntimeError('timeout')
    assert gd.seller_volume(f, ix, {'a': 1}, ['Finland'], down) == {'a': ['rate']}
    assert gd.seller_volume(f, ix, {}, ['Finland'], down) == {} and gd.seller_volume(f, ix, {'a': 1}, [], down) == {}
