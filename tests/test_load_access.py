"""Нагрузка и диск: пароль сервера берём у хостера сами, а не когда откроют страницу ноды."""
import asyncio

from bot import engine
from bot.autopilot import Autopilot
from bot.runner import Runner
from bot.store import Store

OUT = 'CPU1 cpu 1 0 1 10 0\nCPU2 cpu 2 0 2 20 0\nMEM 1000 600\nDISK 41% 1000 590\nNPROC 1\n'


def test_password_is_taken_from_hoster(tmp_path, monkeypatch):
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't'})
    ap = Autopilot(store, Runner(store, None, tmp_path / 'logs'), None, None)
    nodes = [{'uuid': u, 'name': u, 'address': f'192.0.2.{i}', 'isConnected': True} for i, u in enumerate(('lux', 'alien', 'broken'), 1)]
    monkeypatch.setattr(ap, 'panel', lambda p: type('P', (), {'call': lambda s, *a, **k: nodes})())
    monkeypatch.setattr(engine.Remote, 'run', lambda self, cmd, timeout=0: (0, OUT))
    asked = []

    async def find(p, n):
        asked.append(n['uuid'])
        if n['uuid'] == 'broken':
            raise RuntimeError('хостер не ответил')
        return ({'user': 'root', 'port': 22, 'password': 'x', 'key': ''}, '') if n['uuid'] == 'lux' else ({}, 'нет такого сервера')
    asyncio.run(ap.check_load())
    assert ap.load_of(pid, 'lux') == {}                      # без хостеров — как раньше
    ap.find_ssh = find
    asyncio.run(ap.check_load())
    assert ap.load_of(pid, 'lux')['disk'] == 41 and ap.load_of(pid, 'alien') == {}
    assert asked == ['lux', 'alien', 'broken']
    asyncio.run(ap.check_load())
    assert asked == ['lux', 'alien', 'broken']               # не нашлось — хостера не дёргаем каждые 15 минут
