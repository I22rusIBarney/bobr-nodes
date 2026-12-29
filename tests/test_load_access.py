"""Нагрузка и диск: пароль сервера берём у хостера сами, а не когда откроют страницу ноды."""
import asyncio
import json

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


def test_port_is_learned_from_other_nodes(tmp_path, monkeypatch):
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't'})
    ap = Autopilot(store, Runner(store, None, tmp_path / 'logs'), None, None)
    nodes = [{'uuid': u, 'name': u, 'address': f'192.0.2.{i}', 'isConnected': True} for i, u in enumerate(('done', 'moved', 'dead', 'wrong'), 1)]
    real = {'192.0.2.1': 20000, '192.0.2.2': 20000, '192.0.2.4': 22}
    for n, port in zip(nodes, (20000, 22, 22, 22)):
        store.set(f'node_ssh:{pid}:{n["uuid"]}', json.dumps({'user': 'root', 'port': port, 'password': 'x', 'key': ''}))
    monkeypatch.setattr(ap, 'panel', lambda p: type('P', (), {'call': lambda s, *a, **k: nodes})())
    tried = []

    def run(self, cmd, timeout=0):
        tried.append((self.n['ip'], self.n['ssh_port']))
        if real.get(self.n['ip']) != self.n['ssh_port']:
            raise engine.StepError(f'SSH: ssh: connect to host {self.n["ip"]} port {self.n["ssh_port"]}: Connection refused')
        if self.n['ip'] == '192.0.2.4':
            raise engine.StepError('SSH не принял пароль')
        return 0, OUT
    monkeypatch.setattr(engine.Remote, 'run', run)
    asyncio.run(ap.check_load())
    port = lambda u: ap.runner.ssh_of(pid, u)['port']  # noqa: E731
    assert port('moved') == 20000 and ap.load_of(pid, 'moved')['disk'] == 41
    assert port('dead') == 22 and 'refused' in ap.load_of(pid, 'dead')['error']
    assert port('wrong') == 22 and ('192.0.2.4', 20000) not in tried      # порт отвечает, дело в пароле — другие не пробуем
