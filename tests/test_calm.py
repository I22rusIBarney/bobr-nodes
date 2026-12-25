"""Спокойный режим: авария — одним сообщением; «Решения»; «Минимум участия»."""
import asyncio
import json
import time

import pytest

from bot import autopilot as ap
from bot import calm, duty
from bot import guard as gd
from bot.monitor import settings_of
from bot.notify import Notifier
from tests.test_automation import env, node  # noqa: F401


class Bot:
    def __init__(self):
        self.sent, self.edits, self.gone, self.n = [], [], [], 0

    async def send_message(self, uid, text, **kw):
        self.n += 1
        self.sent.append((uid, text, kw))
        return type('M', (), {'message_id': self.n})()

    async def edit_message_text(self, text, chat_id, message_id, **kw):
        self.edits.append((message_id, text))

    async def delete_message(self, uid, mid):
        self.gone.append(mid)


def nt(store, uid=1, **p):
    b = Bot()
    n = Notifier(store, b, admins={uid})
    n.save_prefs(uid, {'calm': True, 'tz': 0, 'quiet': {'on': False}, **p})
    return n, b


def ab(name, src='ru', **kw):
    return [{'key': f'1:{name}', 'name': name, 'group': 'Г', 'src': src, **kw}]


def test_incident_is_one_message(env):  # noqa: F811
    store = env[0]
    n, b = nt(store)
    t = 1_800_000_000.0

    async def go():
        e = n.emit
        await e('node.ru_down', '🔴 de1 · Г\nне проходит у 3 из 3', about=ab('de1', new=True), auto=True, now=t)
        assert len(b.sent) == 1 and 'не проходит у 3 из 3' in b.sent[0][1] and 'ничего не нужно' in b.sent[0][1]
        await e('node.down', '🔴 Нода потеряла связь\nde1', about=ab('de1', 'panel', new=True, line='нет связи с панелью'), now=t + 60)
        await e('node.repair', '🛠 de1 · Г\nшаг «маскировка»: меняю', about=ab('de1'), auto=True, now=t + 120)
        assert len(b.sent) == 1 and len(b.edits) == 2 and 'шаг «маскировка»' in b.edits[-1][1]
        await e('node.up', '🟢 связь', about=ab('de1', 'panel', end=True, line='снова на связи'), now=t + 180)
        assert '🔴 <b>de1</b>' in b.edits[-1][1]                       # из России всё ещё нет
        await e('node.ru_down', '🔴 nl1 · Г\nне проходит', about=ab('nl1', new=True), now=t + 300)
        assert len(b.sent) == 2 and b.gone == [1] and 'Не работают: 2 из 2' in b.sent[-1][1]   # вторая нода — заново, со звуком
        await e('node.repair', '🟠 nl1\nплатный шаг', about=ab('nl1'), ask=True, now=t + 360)
        assert len(b.sent) == 3 and 'платный шаг' in b.sent[-1][1] and 'Нужны вы' in b.edits[-1][1]     # вопрос — отдельно
        await e('node.ru_up', '🟢 de1\nснова доступна', about=ab('de1', end=True), now=t + 400)
        await e('node.ru_up', '🟢 nl1\nснова доступна', about=ab('nl1', end=True), now=t + 600)
        assert len(b.sent) == 3 and 'Всё снова работает' in b.edits[-1][1] and '10 мин' in b.edits[-1][1]
        await e('node.ru_down', '🔴 fi1\nснова', about=ab('fi1', new=True), now=t + 90000)
        assert len(b.sent) == 4 and 'nl1' not in b.sent[-1][1]        # новая авария — новое сообщение
    asyncio.run(go())


def test_rest_waits_for_summary(env):  # noqa: F811
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
    store = env[0]
    n, b = nt(store)
    ask = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='Да', callback_data='gd:o:1:x')]])
    panel = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='Панель', web_app=WebAppInfo(url='https://x.y/app'))]])

    async def go():
        await n.emit('task.osupdate', 'Обновил 3 сервера')
        await n.emit('node.load', 'Нагрузка', markup=panel)
        await n.emit('survey.ask', 'Как дела?', markup=ask)
        await n.emit('node.repair', 'конец починки без начала', about=ab('de1'))
        assert not b.sent
        await n.emit('security.guard', 'Клиент', markup=ask)
        await n.emit('money.rent', 'Кончается аренда')
        await n.emit('node.load', 'Докупить?', markup=panel, ask=True)
        assert len(b.sent) == 3 and len(store.events_for(1)) == 7
        n.save_prefs(1, {'calm': False})
        await n.emit('task.osupdate', 'Обновил 3 сервера')
        assert len(b.sent) == 4
    asyncio.run(go())
    rows = duty.digest([{'type': 'a', 'text': 'x\ny'}, {'type': 'a', 'text': 'z'}, {'type': 'b', 'text': '<q>'}], str)
    assert rows == ['• a ×2: x — y', '• b: &lt;q&gt;']


def test_calm_preset_and_back(env):  # noqa: F811
    store, prof, *_ = env
    prof = {**store.profile(prof['id']), 'auto': {'bal_days': 14, 'os_reboot': True}, 'guard': {'on': False, 'auto': 'disable', 'day_gb': 70}, 'mon_mode': 'ask'}
    p = calm.turn(store, prof, True)
    a = ap.auto_cfg(p)
    assert a['update'] and a['os'] and a['scale'] == 'ask' and a['bal_days'] == 14 and a['os_reboot'] and not a['ssh_lock'] and a['renew'] is None
    assert settings_of(p)['mon_mode'] == 'auto' and gd.cfg(p)['auto'] == 'off' and gd.cfg(p)['day_gb'] == 70
    assert calm.view(store, p)['on'] and calm.view(store, p)['changed'] == []
    p['auto']['load'] = False
    p['mon_mode'] = 'notify'
    assert calm.view(store, p)['changed'] == ['нагрузка', 'починка']
    b = calm.turn(store, p, False)
    assert not ap.auto_cfg(b)['update'] and gd.cfg(b)['auto'] == 'disable' and not gd.cfg(b)['on'] and b['mon_mode'] == 'notify'
    assert not calm.view(store, b)['on']


def test_decisions(env, monkeypatch):  # noqa: F811
    store, prof, pilot, pl, bot = env
    d, pid, log = pilot.decisions, prof['id'], []

    class Mon:
        tried = staticmethod(lambda st: '')

        async def action(self, tok, what):
            log.append((tok, what))
            return 'ок'
    d.monitor = Mon()
    srv = [{'id': 7, 'expires_at': '2027-01-01T00:00:00+00:00'}]

    class Bc:
        async def servers(self):
            return srv

        async def renew(self, sid):
            log.append(('renew', sid))
    monkeypatch.setattr('bot.decisions.bcloud_from', lambda *a: Bc())
    starts = []
    monkeypatch.setattr(pilot.osup, 'start', lambda p, date='', only=None: starts.append(only) or True)
    store.set_mon(f'{pid}:a.x', {'tok': 'aaaaaaaa', 'status': 'confirm', 'step': 'reip', 'name': 'a', 'addr': 'a.x', 'uuid': 'a', 'since': 5})
    store.set_mon(f'{pid}:b.x', {'tok': 'bbbbbbbb', 'status': 'confirm', 'step': 'replace', 'name': 'b', 'addr': 'b.x', 'uuid': 'b'})
    store.set_mon(f'{pid}:c.x', {'tok': 'cccccccc', 'status': 'down', 'name': 'c', 'addr': 'c.x'})
    pilot.guard.put(f'guard:last:{pid}', {'at': 1, 'found': [{'key': k, 'name': k, 'reasons': ['много IP'], 'calm': k == 'u3'} for k in ('u1', 'u2', 'u3')]})
    pilot.guard.put(f'guard:tok:{pid}', {'t': {'key': 'u1', 'ts': time.time()}, 'r': {'key': 'u3', 'ts': time.time()}})

    async def go():
        s = {'id': 7, 'domain': 'de1.x', 'name': '', 'ip': '1.1.1.1', 'days_left': 2.5, 'price_kop': 50000, 'expires_at': srv[0]['expires_at']}
        await d.ask_rent(prof, s)
        assert 'Продлить de1.x?' in bot.sent[-1][1] and '500 ₽' in bot.sent[-1][1]
        await d.ask_reboot(prof, [{'uuid': 'a', 'name': 'a'}, {'uuid': 'b', 'name': 'b'}])
        ps = [prof]
        keys = {x['key'] for x in await d.items(ps)}
        assert keys == {'mon:aaaaaaaa', 'mon:bbbbbbbb', f'guard:{pid}:u1', 'rent:7', f'reboot:{pid}'}
        assert await d.items([]) == []                                      # чужих вопросов не видно
        with pytest.raises(ValueError):
            await d.answer('rent:7', True, [])
        with pytest.raises(ValueError):
            await d.answer('mon:bbbbbbbb', True, ps)                        # покупку без выбора тарифа не подтвердить
        assert await d.answer('rent:7', True, ps) == 'Продлил на 30 дней'
        with pytest.raises(ValueError):
            await d.answer('rent:7', True, ps)                              # второй раз не продлит
        await d.ask_rent(prof, {**s, 'expires_at': 'старый срок'})
        assert 'уже продлён' in await d.answer('rent:7', True, ps)
        await d.ask_rent(prof, s)
        await d.answer('rent:7', False, ps)
        assert pilot.get('ap:rent:7')['no'] == srv[0]['expires_at']
        await d.answer('mon:aaaaaaaa', True, ps)
        await d.answer(f'reboot:{pid}', True, ps)
        await d.answer(f'guard:{pid}:u1', False, ps)
        assert log == [('renew', 7), ('aaaaaaaa', 'confirm')] and starts == [['a', 'b']]
        assert pilot.guard.get(f'guard:ok:{pid}', []) == ['u1']
        assert [x['key'] for x in await d.items(ps) if x['kind'] == 'guard'] == []
    asyncio.run(go())
    assert json.loads(store.get('dec:items')) == {}
