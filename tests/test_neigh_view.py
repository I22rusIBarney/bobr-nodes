"""Вывод «узнали именно ноду» — только когда нода закрыта из России сейчас, а не по старой проверке."""
import json
import time

from bot import banlab
from bot.runner import Runner
from tests import test_luxhost as T
from tests.test_luxhost import web

fake, env = T.fake, T.env
IP = '45.0.0.1'


def test_neigh_view(env, tmp_path, monkeypatch):
    from bot.pcache import CACHE
    store, pid, ap, nodes = env
    monkeypatch.setattr(CACHE, 'peek', lambda prof, what: nodes if what == 'nodes' else None)
    monkeypatch.setattr(banlab, 'cached_info', lambda *a: {})

    async def get(prof, what, stale_ok=True):
        return (nodes if what == 'nodes' else [] if what == 'hosts' else {'configProfiles': []}), False
    monkeypatch.setattr(CACHE, 'get', get)
    now = time.time()
    old = {'kind': 'single', 'checked': 8, 'blocked': 1, 'ts': int(now - 11 * 86400)}
    store.set(f'neigh:{IP}', json.dumps(old))

    async def fn(call):
        async def hit(**st):
            store.set_mon(f'{pid}:{IP}', {'addr': IP, 'uuid': 'u', **st})
            s, d = await call('GET', f'/api/profiles/{pid}/nodes/u')
            assert s == 200, d
            return d['net']['neigh']['hit']
        assert not await hit(status='ok', since=now - 60)                      # работает
        assert not await hit(status='gave_up', cause='down', since=now - 60)   # лежит сам сервер
        assert not await hit(status='down', cause='block', since=now - 60)     # закрыта, но проверка — до этой блокировки
        assert await hit(status='down', cause='block', since=now - 12 * 86400)
    web(store, Runner(store, None, tmp_path / 'logs'), ap, tmp_path, fn)
    assert 'именно' not in banlab.NEIGH_CALM['single']
