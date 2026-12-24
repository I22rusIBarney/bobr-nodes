"""Кнопка меню и закреплённое сообщение — у каждого по его группам."""
import asyncio
import time
from types import SimpleNamespace as NS

from bot import status as st
from tests.test_automation import env  # noqa: F401
from tests.test_avatar import mp4


class Bot:
    def __init__(self):
        self.log, self.n, self.fail = [], 0, {}

    def __getattr__(self, name):
        async def call(*a, **kw):
            uid = kw.get('chat_id') or (a[0] if a and isinstance(a[0], int) else None)
            if name in self.fail or uid in self.fail:
                raise RuntimeError(self.fail.get(name) or self.fail[uid])
            self.n += 1
            self.log.append((name, a, kw))
            return NS(message_id=self.n, animation=NS(file_id=f'id{self.n}'))
        return call

    def take(self):
        out, self.log = self.log, []
        return out


def test_texts():
    assert st.button_text([]) == '🟢 Панель' and st.button_text(['a']) == '🟠 Авария · 1' and st.button_text(list('abc')) == '🔴 Авария · 3'
    assert '&lt;b&gt;' in st.caption(['<b>']) and 'ещё 3' in st.caption([str(i) for i in range(15)])


def test_personal(env, tmp_path):  # noqa: F811
    store, prof, pilot, *_ = env
    pilot.data_dir, pilot.public_url, pilot.bot = tmp_path, 'https://b.example.com', Bot()
    from bot.access import Access
    pilot.access = Access(store, {1})
    s, b, admin = pilot.status, pilot.bot, sorted(pilot.access.admins)[0]
    store.save_user({'tg_id': 77, 'username': 'volk'})
    theirs = store.save_profile({'name': 'Чужая', 'panel_url': 'https://q', 'panel_token': 't', 'created_by': 77})
    t = time.time()

    async def go():
        await s.tick(t)
        assert {(x[2]['chat_id'], x[2]['menu_button'].text) for x in b.take()} >= {(admin, '🟢 Панель'), (77, '🟢 Панель')}
        await s.tick(t + 100)
        assert not b.take()                                             # ничего не изменилось
        store.set_mon(f'{prof["id"]}:a.x', {'status': 'down', 'name': 'a', 'addr': 'a.x'})
        await s.tick(t + 200)
        assert [(x[2]['chat_id'], x[2]['menu_button'].text) for x in b.take()] == [(admin, '🟠 Авария · 1')]     # у другого всё в порядке

        await s.turn(77, True)                                          # роликов нет — текстом
        assert [x[0] for x in b.take()] == ['send_message', 'pin_chat_message']
        store.set_mon(f'{theirs}:z.x', {'status': 'gave_up', 'name': 'z', 'addr': 'z.x'})
        await s.tick(t + 400)
        got = b.take()
        assert 'edit_message_text' in [x[0] for x in got] and any('z' in str(x[1]) for x in got if x[0] == 'edit_message_text')

        for k in ('ok', 'alert'):
            pilot.avatar.upload(k, mp4())
        await s.turn(admin, True)
        got = b.take()
        assert [x[0] for x in got] == ['send_animation', 'pin_chat_message'] and 'Авария' in got[0][2]['caption']
        store.set_mon(f'{prof["id"]}:b.x', {'status': 'down', 'name': 'b', 'addr': 'b.x'})
        await s.tick(t + 600)
        assert 'edit_message_caption' in [x[0] for x in b.take()]       # ролик тот же — меняем только подпись
        store.set_mon(f'{prof["id"]}:a.x', {'status': 'ok'})
        store.set_mon(f'{prof["id"]}:b.x', {'status': 'ok'})
        store.set_mon(f'{theirs}:z.x', {'status': 'ok'})
        await s.tick(t + 800)
        m = next(x for x in b.take() if x[0] == 'edit_message_media')
        assert 'Всё работает' in m[1][0].caption
        await s.turn(admin, False)
        assert [x[0] for x in b.take()] == ['delete_message'] and not s.get(admin)['pin']
        await s.turn(admin, True)
        assert b.take()[0][1][1].startswith('id')                       # второй раз файл не загружаем

        b.fail = {'edit_message_media': 'message to edit not found', 77: 'Forbidden: bot was blocked by the user'}
        store.set_mon(f'{prof["id"]}:a.x', {'status': 'down', 'name': 'a', 'addr': 'a.x'})
        store.set_mon(f'{theirs}:z.x', {'status': 'down', 'name': 'z', 'addr': 'z.x'})
        await s.tick(t + 1000)
        assert not s.get(admin)['pin']                                  # человек удалил сообщение — не навязываем
        assert s.get(77)['until'] > t + 80000
    asyncio.run(go())


def test_background_group(env, tmp_path):  # noqa: F811
    from bot import notify
    from bot.access import Access
    store, prof, pilot, *_ = env
    pilot.data_dir, pilot.bot = tmp_path, Bot()
    pilot.access = Access(store, {1})
    n = notify.Notifier(store, pilot.bot, pilot.access)
    store.set_mon(f'{prof["id"]}:a.x', {'status': 'down', 'name': 'a', 'addr': 'a.x'})
    assert pilot.avatar.trouble() == ['a'] and pilot.status.trouble(1) == ['a']
    notify.set_background(store, 1, prof['id'], True)
    assert pilot.avatar.trouble() == [] and pilot.status.trouble(1) == []

    async def go():
        assert await n.emit('node.down', 'упала', prof) == [] and not pilot.bot.log
        assert len(store.events_for(1)) == 1                            # в колокольчике осталась
        assert await n.emit('money.balance', 'деньги', prof) == [1]     # баланс общий на все группы
        assert await n.emit('node.down', 'упала', prof, to=[2]) == [2]  # у другого человека группа на виду
        notify.set_background(store, 1, prof['id'], False)
        assert await n.emit('node.down', 'упала', prof) == [1] and pilot.status.trouble(1) == ['a']
    asyncio.run(go())
