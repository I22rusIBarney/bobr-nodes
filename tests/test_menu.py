"""Меню в Telegram: числа, светофор, кнопки, навигация, отмена."""
import asyncio
import datetime
import json
import time

import pytest
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from bot import autopilot as ap, cards, handlers, menu
from bot.access import Access
from bot.pcache import CACHE
from bot.store import Store
from tests import fakes

node = lambda n, up=True, on=10, off=False: {'uuid': f'u{n}', 'name': f'n{n}', 'address': f'10.0.0.{n}', 'isConnected': up, 'isDisabled': off, 'usersOnline': on}  # noqa: E731


class App:
    def __init__(self, tmp_path):
        self.store = Store(str(tmp_path / 'm.db'))
        for k in ('bcloud_url', 'bcloud_token', 'bcloud_tg_id', 'cf_token'):
            self.store.set(k, '1')
        self.sess = fakes.fake_session()
        self.bot = Bot('42:TEST', session=self.sess)
        self.access = Access(self.store, {1})
        self.pilot = ap.Autopilot(self.store, None, self.bot, self.access, 'https://x.test')
        handlers.router._parent_router = None
        self.dp = Dispatcher(storage=MemoryStorage())
        mw = handlers.AdminOnly({1}, self.access)
        self.dp.message.outer_middleware(mw)
        self.dp.callback_query.outer_middleware(mw)
        self.dp.include_router(handlers.router)

        class Runner:
            last = {}
            link = staticmethod(lambda p: None)

            def log_path(self, _):
                return tmp_path / 'no.log'

            def start(self, jid):
                pass
        self.dp['store'], self.dp['runner'], self.dp['public_url'] = self.store, Runner(), 'https://x.test'
        self.dp['access'], self.dp['autopilot'] = self.access, self.pilot
        self.n = 0
        menu._last.clear()

    def group(self, name, nodes, url=None, **kw):
        pid = self.store.save_profile({'name': name, 'panel_url': url or f'https://{name}', 'panel_token': 't', **kw})
        CACHE.drop(pid)
        if nodes is not None:
            CACHE.put(self.store.profile(pid), 'nodes', nodes)
        return pid

    async def feed(self, uid=1, **kw):
        self.n += 1
        a = len(self.sess.sent)
        u, chat = User(id=uid, is_bot=False, first_name='A'), Chat(id=uid, type='private')
        m = lambda **k: Message(date=datetime.datetime.now(), chat=chat, from_user=u, **k)  # noqa: E731
        up = {'message': m(message_id=self.n, text=kw['text'])} if 'text' in kw else {'callback_query': CallbackQuery(
            id=str(self.n), from_user=u, chat_instance='x', data=kw['data'], message=m(message_id=kw.get('mid', 500), text='…'))}
        await self.dp.feed_update(self.bot, Update(update_id=self.n, **up))
        return self.sess.sent[a:]

    def say(self, text, uid=1):
        return asyncio.run(self.feed(uid, text=text))

    def tap(self, data, uid=1, mid=500):
        return asyncio.run(self.feed(uid, data=data, mid=mid))


@pytest.fixture
def app(tmp_path):
    a = App(tmp_path)
    yield a
    for p in a.store.profiles():
        CACHE.drop(p['id'])


names = lambda out: [n for n, _ in out]  # noqa: E731
last = lambda out: [m for n, m in out if n in ('SendMessage', 'EditMessageText')][-1]  # noqa: E731
rows = lambda m: [[(b.text, b.callback_data) for b in r] for r in m.reply_markup.inline_keyboard]  # noqa: E731


def test_all_good(app):
    app.group('a', [node(1, on=1000), node(2, on=798), node(3, up=False, off=True)])       # выключенная вручную — не авария
    m = last(app.say('/start'))
    assert m.text == ('🦫 <b>BobrNet</b>\n<i>Ваша инфраструктура под контролем.</i>\n\n📊 <b>Состояние инфраструктуры</b>\n\n📶 В сети — <b>2</b> из <b>2</b>\n'
                      '🗂️ Групп — <b>1</b>\n👥 Онлайн — <b>1\u00a0798</b>\n\n✅ <b>Все системы работают штатно</b>')
    assert rows(m) == [[('🚀 Развернуть ноды', 'm:deploy')], [('📋 Задачи', 'm:jobs'), ('🗂️ Группы', 'm:groups')], [('📊 Сводка', 'm:sum'), ('❓ Решения', 'm:asks')],
                       [('🔄 Обновить', 'm:refresh')], [('⚙️ Панель управления', None)]]
    kb = m.reply_markup.inline_keyboard
    assert kb[0][0].style == 'primary' and not kb[2][1].style and kb[4][0].web_app.url == 'https://x.test/app'


def test_traffic_light(app):
    pid = app.group('a', [node(1), node(2, up=False), node(3), node(4), node(5)])
    t = last(app.say('/start')).text
    assert '📶 В сети — <b>4</b> из <b>5</b>' in t and '📵 Недоступно — <b>1</b>' in t and 'Требуется внимание' in t
    for i in (3, 4):
        app.store.set_mon(f'{pid}:10.0.0.{i}', {'status': 'down', 'uuid': f'u{i}', 'name': f'n{i}', 'addr': f'10.0.0.{i}', 'kind': 'node'})
    t = last(app.say('/start')).text
    assert '📶 В сети — <b>2</b> из <b>5</b>' in t and 'критические проблемы' in t


def test_old_or_missing_data_is_never_called_fine(app, monkeypatch):
    monkeypatch.setattr(menu, 'warm', lambda ps: None)
    a, b = app.group('a', [node(1)]), app.group('b', None)
    t = last(app.say('/start')).text
    assert 'Панель ещё не ответила — <b>1</b>' in t and 'штатно' not in t and 'Нет свежих данных — нажмите' in t
    CACHE.put(app.store.profile(b), 'nodes', [node(2)])
    k = CACHE._key(app.store.profile(a), 'nodes')
    CACHE._data[k] = (time.time() - menu.OLD - 5, CACHE._data[k][1])
    t = last(app.say('/start')).text
    assert '🕓 Нет свежих данных — <b>1</b>' in t and 'В сети — <b>1</b> из <b>2</b>' in t and 'штатно' not in t


def test_background_groups_are_left_out_as_in_the_summary(app):
    app.group('main', [node(1, on=712)])
    back = app.group('far', [node(2, on=1086), node(3, up=False, on=0)])
    app.store.set('bg:1', json.dumps([back]))
    t = last(app.say('/start')).text
    assert 'Онлайн — <b>712</b>' in t and 'из <b>1</b>' in t and 'Групп — <b>1</b> · в фоне ещё 1' in t and 'Недоступно' not in t
    assert t.endswith('✅ <b>Все системы работают штатно</b>')
    app.store.set('bg:1', json.dumps([p['id'] for p in app.store.profiles()]))
    assert 'Групп — <b>2</b>\n' in last(app.say('/start')).text          # все в фоне — показываем все
    g = {'name': 'main', 'on': 1, 'conn': 1, 'online': 1712, 'was': None, 'panel': 'https://main'}
    s, _ = ap.brief_text({'date': datetime.date(2026, 12, 28), 'groups': [g], 'back': ['f<ar']})
    assert 'Онлайн <b>1\u00a0712</b>' in s and 'Без групп в фоне: f&lt;ar' in s
    s, _ = ap.brief_text({'date': datetime.date(2026, 12, 28), 'groups': [g, {**g, 'name': 'same'}]})
    assert 'Онлайн <b>1\u00a0712</b>' in s and '1 из 1' in s and 'без ответа' not in s


def test_two_groups_on_one_panel_and_people_counted_once(app):
    a = app.group('a', [node(1, on=60), node(2, on=60)], 'https://one/')
    app.group('b', [node(1, on=60), node(2, on=60)], 'https://ONE')
    app.pilot.put(f'ap:gonl:{a}', {'last': [[int(time.time()), 120, 90]]})
    t = last(app.say('/start')).text
    assert 'из <b>2</b>' in t and 'Онлайн — <b>120</b> · разных людей <b>90</b>' in t and 'Групп — <b>2</b>' in t


def test_member_sees_only_own_groups(app):
    app.group('admins', [node(1, on=500)])
    app.access.role = lambda uid: 'member'
    app.access.touch = lambda u: None
    app.access.profiles_for = lambda uid, name='': []
    m = last(app.say('/start', uid=7))
    assert '500' not in m.text and 'создайте группу' in m.text


def test_counters_on_buttons(app):
    pid = app.group('a', [node(1)])
    app.store.active_jobs = lambda: [{'profile_id': pid}, {'profile_id': pid}, {'profile_id': 999}]
    app.pilot.decisions.put('rent:1', {'pid': pid, 'exp': time.time() + 99, 'title': 'Продлить?', 'what': 'w', 'yes': 'Да', 'no': 'Нет', 'at': 1})
    m = last(app.say('/start'))
    assert '⏳ Активных задач — <b>2</b>' in m.text and ('📋 Задачи (2)', 'm:jobs') in rows(m)[1] and ('❓ Решения (1)', 'm:asks') in rows(m)[2]
    assert m.reply_markup.inline_keyboard[2][1].style == 'primary'
    assert all(len(b.text) <= 24 for r in m.reply_markup.inline_keyboard for b in r)


def test_refresh_edits_in_place(app, monkeypatch):
    pid = app.group('a', [node(1, on=5)])
    calls = []

    async def get(prof, what, **kw):
        calls.append(prof['id'])
        CACHE.put(prof, what, [node(1, on=7)])
    monkeypatch.setattr(menu.CACHE, 'get', get)
    out = app.tap('m:refresh')
    assert calls == [pid] and 'SendMessage' not in names(out) and '<b>7</b>' in last(out).text and out[-1][1].text == 'Обновлено'
    out = app.tap('m:refresh')
    assert calls == [pid] and names(out) == ['AnswerCallbackQuery'] and out[0][1].text == 'Только что обновлял'
    menu._last.clear()
    out = app.tap('m:refresh')          # ничего не поменялось: Telegram ругается, новое сообщение не нужно
    assert names(out) == ['EditMessageText', 'AnswerCallbackQuery']


def test_every_section_stays_in_the_message_and_leads_back(app, monkeypatch):
    pid = app.group('a', [node(1)])

    async def brief(uid, inside=False):
        return 'Сводка тут', cards.rows([cards.button('⬅️ Назад', data='m:main')])
    monkeypatch.setattr(app.pilot, 'brief', brief)
    for data in ('m:jobs', 'm:groups', 'm:sum', 'm:asks', 'm:deploy', 'm:main'):
        out = app.tap(data)
        assert 'SendMessage' not in names(out) and 'AnswerCallbackQuery' in names(out), data
        if data != 'm:main' and data != 'm:deploy':
            assert rows(last(out))[-1][0] == ('⬅️ Назад', 'm:main'), data
    jid = app.store.add_job('b', pid, 1, {'domain': 'x.y', 'loc_name': 'NL'})
    m = last(app.tap(f'j:{jid}'))
    assert rows(m)[-1] == [('⬅️ Назад', 'm:jobs'), ('🏠 Главное меню', 'm:main')] and any(d == f'j:{jid}:live' for r in rows(m) for _, d in r)
    assert app.store.job(jid)['msg_id'] != 500                         # ход задачи не затрёт меню


def test_questions_are_paged_and_answered_in_place(app):
    pid = app.group('a', [node(1)])
    for i in (1, 2):
        app.pilot.decisions.put(f'reboot:{i}', {'pid': pid, 'kind': 'reboot', 'uuids': [], 'exp': time.time() + 99, 'title': f'Вопрос {i}', 'what': 'w', 'yes': 'Да', 'no': 'Нет', 'at': i})
    m = last(app.tap('m:asks'))
    assert '1 из 2' in m.text and 'Вопрос 2' in m.text
    nxt = next(d for r in rows(m) for t, d in r if 'Следующий' in t)
    m = last(app.tap(nxt))
    assert '2 из 2' in m.text and 'Вопрос 1' in m.text
    no = next(d for r in rows(m) for t, d in r if t == 'Нет')
    out = app.tap(no)
    assert 'SendMessage' not in names(out) and 'Вопрос 2' in last(out).text and out[-1][1].show_alert and 'напомню' in out[-1][1].text
    assert 'Вопрос уже решён' in app.tap(no)[-1][1].text                # второе нажатие ничего не делает
    out = app.tap('m:dec')                                               # под присланной сводкой: её не трогаем
    assert 'SendMessage' in names(out) and 'EditMessageText' not in names(out)


def test_cancel_and_stale_buttons(app):
    app.group('a', [node(1)])

    async def go():
        st = app.dp.fsm.get_context(app.bot, 1, 1)
        await st.set_state(handlers.Deploy.count)
        await st.update_data(w={'pid': app.store.profiles()[0]['id'], 'loc': 'nl', 'cat': {'periods': []}, 'period': '1m'})
        out = await app.feed(text='много')
        assert rows(last(out)) == [[('❌ Отмена', 'm:cancel')]]
        out = await app.feed(data='m:cancel')
        assert out[-1][1].text == 'Отменено' and 'Состояние' in last(out).text and await st.get_state() is None and not await st.get_data()
    asyncio.run(go())
    for d in ('d:go', 'd:l:nl', 'd:c:3', 'd:t:1m', 'd:own:go'):         # бот перезапускался — мастер забыт
        out = app.tap(d)
        assert names(out) == ['AnswerCallbackQuery'] and 'устарел' in out[0][1].text, d
    out = app.tap('old:thing')
    assert names(out) == ['AnswerCallbackQuery'] and '/start' in out[0][1].text
    out = app.say('/cancel')
    assert 'Отменено' in out[0][1].text and 'Состояние' in last(out).text


def test_wizard_checks_rights_every_time(app):
    pid = app.group('a', [node(1)])
    app.access.role = lambda uid: 'member'
    app.access.touch = lambda u: None
    app.access.can = lambda p, uid, name='': False

    async def go():
        st = app.dp.fsm.get_context(app.bot, 7, 7)
        await st.update_data(w={'pid': pid, 'domains': ['a.b']})
        out = await app.feed(7, data='d:go')
        assert names(out) == ['AnswerCallbackQuery'] and 'Нет доступа' in out[0][1].text and not await st.get_data()
    asyncio.run(go())


def test_double_press_runs_once_and_errors_stop_the_spinner(app, monkeypatch):
    app.group('a', [node(1)])
    runs = []

    async def brief(uid, inside=False):
        runs.append(uid)
        await asyncio.sleep(.05)
        raise RuntimeError('x')
    monkeypatch.setattr(app.pilot, 'brief', brief)

    async def go():
        a, b = await asyncio.gather(app.feed(data='m:sum'), app.feed(data='m:sum'))
        return [m.text for n, m in app.sess.sent if n in ('EditMessageText', 'AnswerCallbackQuery')]
    texts = asyncio.run(go())
    assert len(runs) == 1 and 'Уже выполняю…' in texts and any('не получилось' in (t or '') for t in texts)


def test_banner_is_ready_but_off(app):
    assert menu.banner(app.store, 'https://x.test') is None
    app.store.set('menu_banner', '/static/banner.webp')
    b = menu.banner(app.store, 'https://x.test')
    assert b.url == 'https://x.test/static/banner.webp' and b.show_above_text


def test_summary_from_the_menu_keeps_navigation_on_both_sides(app, monkeypatch):
    app.group('a', [node(1)])

    async def collect(uid, now=None):
        return {'full': 'подробно', 'groups': [{'name': 'a', 'on': 1, 'conn': 1, 'online': 10, 'was': None}], 'asks': 2, 'date': datetime.date(2026, 12, 28)}
    monkeypatch.setattr(app.pilot, 'collect', collect)
    out = app.tap('m:sum')
    m = last(out)
    assert [x.text[:1] for n, x in out if n == 'EditMessageText'] == ['⏳', '☕'] and rows(m)[0][0][1] == 'm:asks:s' and rows(m)[-1] == [('⬅️ Назад', 'm:main')]
    back = last(app.tap(rows(m)[1][1][1]))
    assert back.text == 'подробно' and ('🏠 Главное меню', 'm:main') in [b for r in rows(back) for b in r]
    assert rows(last(app.tap(rows(back)[-1][0][1]))) == rows(m)
    _, sent = asyncio.run(app.pilot.brief(1))                            # утренняя — без «Назад», вопросы отдельным сообщением
    assert [b.callback_data for r in sent.inline_keyboard for b in r if b.callback_data][0] == 'm:dec' and 'm:main' not in str(sent)
