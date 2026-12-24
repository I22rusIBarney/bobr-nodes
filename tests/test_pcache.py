import asyncio

from bot import pcache


class FakePanel:
    def __init__(self, calls):
        self.calls = calls

    def call(self, method, path):
        self.calls.append(path)
        return [{'n': len(self.calls)}]


def make(monkeypatch):
    calls = []
    c = pcache.PanelCache()
    monkeypatch.setattr(c, 'panel', lambda prof: FakePanel(calls))
    return c, calls


PROF = {'id': 1, 'panel_url': 'https://p.example', 'panel_token': 't'}


def test_fresh_hit_skips_panel(monkeypatch):
    c, calls = make(monkeypatch)

    async def go():
        a, st1 = await c.get(PROF, 'nodes')
        b, st2 = await c.get(PROF, 'nodes')
        return a, b, st1, st2
    a, b, st1, st2 = asyncio.run(go())
    assert a == b and calls == ['/api/nodes'] and not st1 and not st2


def test_stale_served_and_refreshed(monkeypatch):
    c, calls = make(monkeypatch)
    c.put(PROF, 'nodes', ['old'])
    k = c._key(PROF, 'nodes')
    c._data[k] = (c._data[k][0] - pcache.FRESH - 1, ['old'])

    async def go():
        d, stale = await c.get(PROF, 'nodes')
        fresh, st = await c.get(PROF, 'nodes', stale_ok=False)  # ждёт уже идущий фоновый запрос
        return d, stale, fresh, st
    d, stale, fresh, st = asyncio.run(go())
    assert d == ['old'] and stale and fresh == [{'n': 1}] and not st and calls == ['/api/nodes']


def test_concurrent_cold_requests_share_one_call(monkeypatch):
    c, calls = make(monkeypatch)

    async def go():
        return await asyncio.gather(*(c.get(PROF, 'hosts') for _ in range(5)))
    asyncio.run(go())
    assert calls == ['/api/hosts']


def test_drop_and_panel_change(monkeypatch):
    c, calls = make(monkeypatch)
    c.put(PROF, 'nodes', ['x'])
    assert c.age({**PROF, 'panel_url': 'https://other'}, 'nodes') is None  # другая панель — другой ключ
    c.drop(1)
    assert c.age(PROF, 'nodes') is None


def test_answer_asked_before_a_change_is_not_cached(monkeypatch):
    """Запрос ушёл, потом в панели что-то поменяли: прежний ответ в кэш не попадает, следующий спрашивает заново."""
    import threading
    gate, calls, c = threading.Event(), [], pcache.PanelCache()

    class Slow:
        def call(self, method, path):
            calls.append(path)
            if len(calls) == 1:
                gate.wait(5)
                return ['old']
            return ['new']
    monkeypatch.setattr(c, 'panel', lambda prof: Slow())

    async def go():
        t = asyncio.create_task(c.get(PROF, 'nodes'))
        await asyncio.sleep(.05)
        c.drop(1)
        fresh, _ = await c.get(PROF, 'nodes')
        gate.set()
        old, _ = await t
        return fresh, old, c.peek(PROF, 'nodes')
    assert asyncio.run(go()) == (['new'], ['old'], ['new'])


def test_snap_shows_old_at_once_and_warm_fills_the_rest(monkeypatch):
    c, calls = pcache.PanelCache(), []

    class P:
        def call(self, method, path):
            calls.append(path)
            return {'internalSquads': []} if 'squads' in path else []

        def templates(self):
            calls.append('templates')
            return [{'uuid': 't', 'name': 'new'}]
    monkeypatch.setattr(c, 'panel', lambda prof: P())
    c._data[c._key(PROF, 'templates')] = (pcache.time.time() - 3600, [{'uuid': 't', 'name': 'old'}])
    c.put(PROF, 'hosts', [{'uuid': 'h'}])

    async def go():
        s, stale = await c.snap(PROF, 'templates', 'hosts')
        assert stale and s.templates()[0]['name'] == 'old' and s.call('GET', '/api/hosts') == [{'uuid': 'h'}]
        s, stale = await c.snap(PROF, 'templates', 'hosts', fresh=True)
        assert not stale and s.templates()[0]['name'] == 'new' and sorted(calls) == ['/api/hosts', 'templates']
        calls.remove('/api/hosts')
        k = c._key(PROF, 'hosts')           # скачано 10 секунд назад: показать сразу, но спросить заново
        c._data[k] = (pcache.time.time() - 10, ['old'])
        s, stale = await c.snap(PROF, 'hosts')
        assert stale and s.call('GET', '/api/hosts') == ['old']
        s, stale = await c.snap(PROF, 'hosts', fresh=True)
        assert not stale and s.call('GET', '/api/hosts') == []
        calls.remove('/api/hosts')
        for method, path in (('GET', '/api/nodes'), ('PATCH', '/api/hosts')):
            try:
                s.call(method, path)
                raise AssertionError('в сеть ходить нельзя')
            except pcache.engine.StepError:
                pass
        c.warm(PROF)
        await asyncio.sleep(.1)
        assert sorted(calls) == sorted(['templates', '/api/nodes', '/api/config-profiles', '/api/internal-squads'])
        c.drop(1)
        c.warm(PROF)                      # только что грели — не долбим
        assert len(calls) == 4
    asyncio.run(go())


def test_templates_are_read_together_in_order(monkeypatch):
    import time as t
    pl = pcache.engine.Panel('https://p', 't')

    def call(method, path, body=None):
        t.sleep(.05)
        if path == '/api/subscription-templates':
            return {'templates': [{'uuid': str(i), 'templateType': 'XRAY_JSON', 'templateJson': None} for i in range(16)] + [{'uuid': 'c', 'templateType': 'CLASH'}]}
        return {'templateJson': {'n': path.rsplit('/', 1)[1]}}
    monkeypatch.setattr(pl, 'call', call)
    began = t.time()
    got = pl.templates()
    assert t.time() - began < .4                       # по одному было бы 0,85 с
    assert [x['templateJson']['n'] for x in got[:16]] == [str(i) for i in range(16)] and got[16] == {'uuid': 'c', 'templateType': 'CLASH'}


def test_settings_that_do_not_touch_the_panel_keep_the_cache():
    from bot.web import NOT_PANEL
    assert all(NOT_PANEL.match(f'/api/profiles/3/{x}') for x in ('auto', 'monitor', 'econ', 'guard/check', 'hosts/watch', 'routing/where', 'clients/u1/hide'))
    assert not any(NOT_PANEL.match(f'/api/profiles/3{x}') for x in ('', '/routing', '/shield', '/balancer', '/nodes/x', '/guardian', '/hosts/h'))
