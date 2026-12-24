from bot import searchrank as sr
from bot.store import Store


def test_rank(tmp_path):
    s, t = Store(tmp_path / 'db'), 1_800_000_000
    for i in range(4):
        sr.pick(s, 1, 'old', t + i)
    sr.pick(s, 1, 'new', t + 60 * 86400)
    w = sr.weights(s, 1, t + 60 * 86400)
    assert w['new'] > w['old'] > 0 and sr.weights(s, 2) == {}                 # давние привычки гаснут, у каждого свой счёт
    for i in range(100):
        w = sr.pick(s, 1, f'k{i}', t + 60 * 86400)
    assert len(w) <= sr.KEEP + 1 and 'k99' in w
    assert 'old' not in sr.weights(s, 1, t + 400 * 86400)
    s.set('search:1', 'мусор')
    assert sr.weights(s, 1) == {}


def test_web(tmp_path):
    import asyncio
    from aiohttp.test_utils import TestClient, TestServer
    from bot.runner import Runner
    from bot.web import build_web
    from tests.test_tenant_guard import ADMIN, init_data
    s = Store(tmp_path / 'db')

    async def go():
        c = TestClient(TestServer(build_web(s, Runner(s, None, tmp_path / 'logs'), '42:TEST', {ADMIN})))
        await c.start_server()
        hd = {'X-Init-Data': init_data(ADMIN)}
        try:
            for k, code in (('settings/bot', 200), ('', 400), ('x' * 200, 400), (5, 400)):
                assert (await c.post('/api/search/pick', json={'k': k}, headers=hd)).status == code
            return (await (await c.get('/api/state', headers=hd)).json())['search']
        finally:
            await c.close()
    assert asyncio.run(go()) == {'settings/bot': 1.0}
