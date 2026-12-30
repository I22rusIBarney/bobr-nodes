"""Новый вид в Telegram: фирменные эмодзи при отправке, карточки с оборотом, короткая сводка, подтверждения Стража."""
import asyncio
import datetime as dt
import json
import time
from types import SimpleNamespace as NS

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendMessage
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot import autopilot as ap, cards, duty, emoji_pack as ep, handlers
from bot.store import Store

IDS = {i['key']: str(1000 + n) for n, i in enumerate(ep.ITEMS)}


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / 'db.sqlite')


def kb(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d) for t, d in r] for r in rows])


def test_set_is_whole():
    assert len(ep.ITEMS) == len(ep.BY) == 144 and all((ep.DIR / i['file']).read_bytes()[8:12] == b'WEBP' for i in ep.ITEMS)


def test_swap_text():
    t, n = ep.swap_text('🛡 <b>🛡️ Страж</b> <code>🚀</code> 👨‍🚀 👍🏽 <a href="x">📄</a> ▫️ 🇫🇮', IDS)
    assert n == 3 and t.startswith(f'<tg-emoji emoji-id="{IDS["shield"]}">🛡</tg-emoji> <b><tg-emoji') and '<code>🚀</code>' in t and '👍🏽' in t
    assert ep.swap_text('✅' * 150, IDS)[1] == ep.MAX and ep.swap_text('✅ a', {})[1] == 0


def test_swap_buttons():
    m, n = ep.swap_buttons(kb([('🚀 Развернуть ноды', 'a'), ('Без значка', 'b')], [('✅', 'c')]), IDS)
    b = m.inline_keyboard[0][0]
    assert n == 1 and b.text == 'Развернуть ноды' and b.icon_custom_emoji_id == IDS['deploy'] and b.callback_data == 'a' and m.inline_keyboard[1][0].text == '✅'


def test_pack_falls_back_once_and_learns(store):
    bot, sent = Bot('1:' + 'a' * 35), []
    p = ep.Pack(store)
    p.put(on=True, ids=IDS, text=True, buttons=True)
    msg = SendMessage(chat_id=1, text='✅ да', parse_mode='HTML', reply_markup=kb([('🔎 К ноде', 'x')]))

    async def refuse(b, m):
        sent.append(m)
        if 'tg-emoji' in m.text:
            raise TelegramBadRequest(method=m, message='Bad Request: DOCUMENT_INVALID')
        return NS(message_id=1)
    asyncio.run(p(refuse, bot, msg))
    assert [m.text for m in sent][1] == '✅ да' and len(sent) == 2 and not p.cfg()['text']      # ушло обычными, больше не пробуем
    asyncio.run(p(refuse, bot, msg))
    assert len(sent) == 3
    p.put(text=True, buttons=True)

    async def strip(b, m):       # Premium кончился: Telegram молча убрал рисунки
        return NS(message_id=2, entities=None, caption_entities=None, reply_markup=msg.reply_markup)
    asyncio.run(p(strip, bot, msg))
    assert not p.cfg()['text'] and not p.cfg()['buttons'] and json.loads(store.get(ep.KEY))['on']
    p.put(text=True)

    async def same(b, m):
        sent.append(m)
        raise TelegramBadRequest(method=m, message='Bad Request: message is not modified')
    k = len(sent)
    with pytest.raises(TelegramBadRequest):
        asyncio.run(p(same, bot, msg))
    assert len(sent) == k + 1 and p.cfg()['text']                                             # это не отказ в эмодзи


def test_upload_resumes(store):
    st = [NS(emoji=i['emoji'], custom_emoji_id=IDS[i['key']]) for i in ep.ITEMS]

    class B:
        have, made, added = 0, 0, 0

        async def get_me(self):
            return NS(username='x_bot')

        async def get_sticker_set(self, name):
            if not self.have:
                raise TelegramBadRequest(method=None, message='STICKERSET_INVALID')
            return NS(sticker_type='custom_emoji', title=ep.TITLE, stickers=st[:self.have])

        async def create_new_sticker_set(self, **k):
            self.made, self.have = self.made + 1, len(k['stickers'])

        async def add_sticker_to_set(self, **k):
            self.added, self.have = self.added + 1, self.have + 1

        async def send_message(self, uid, text, **k):
            return NS(entities=[NS(type='custom_emoji')], caption_entities=None, reply_markup=None)
    p = ep.Pack(store)
    p.bot = b = B()
    real, asyncio.sleep = asyncio.sleep, lambda *_: real(0)
    try:
        asyncio.run(p.upload(7))
    finally:
        asyncio.sleep = real
    v = p.view()
    assert b.made == 1 and b.added == 94 and v['ready'] == 144 and v['on'] and v['text'] and not v['buttons'] and not v['error'] and v['link'].endswith('_by_x_bot')


class Call:
    """Нажатие кнопки: запоминает, что стало с сообщением."""
    def __init__(self, data, uid=1, text='т'):
        self.data, self.from_user, self.alerts, self.edits = data, NS(id=uid), [], []

        async def edit(*a, **k):
            self.edits.append((a, k))
        self.message = NS(text=text, edit_text=edit, edit_caption=edit, edit_reply_markup=edit)

    async def answer(self, t=None, show_alert=False):
        self.alerts.append(t)


def test_card_flips_and_checks_rights(store):
    pid = store.save_profile({'name': 'g'})
    tok = cards.token()
    mk = cards.rows([cards.flip(tok, '📊 За сутки')])
    cards.save(store, tok, 'перёд', 'оборот', mk, uid=1)
    c = Call(f'cd:b:{tok}')
    asyncio.run(handlers.card_flip(c, store, role='user', uid=1))
    assert c.edits[0][0][0] == 'оборот' and c.edits[0][1]['reply_markup'].inline_keyboard[-1][0].callback_data == f'cd:f:{tok}'
    alien = Call(f'cd:b:{tok}', 2)
    asyncio.run(handlers.card_flip(alien, store, role='admin', uid=2))                        # чужая сводка — личная
    assert not alien.edits and alien.alerts == ['Нет доступа']
    cards.save(store, tok, 'a', 'b', None, pid=pid + 5)                                       # группы больше нет
    gone = Call(f'cd:b:{tok}')
    asyncio.run(handlers.card_flip(gone, store, uid=1))
    assert not gone.edits
    old = Call('cd:b:0123456789')
    asyncio.run(handlers.card_flip(old, store, uid=1))
    assert 'старое' in old.alerts[0]
    f = Call(f'cd:b:{tok}', text=None)                                                        # файл: меняется подпись
    cards.save(store, tok, 'a', 'b', None)
    asyncio.run(handlers.card_flip(f, store, uid=1))
    assert f.edits[0][1]['caption'] == 'b'
    assert not duty.is_ask('node.repair', mk) and duty.is_ask('node.repair', kb([('Да', 'dc:y:1')]))   # «Подробнее» — не вопрос


def test_cards_are_pruned(store, monkeypatch):
    monkeypatch.setattr(cards, 'KEEP', 2)
    for t in 'abc':
        cards.save(store, t, '1', '2', None)
    assert cards.side(store, 'a', True) is None and cards.side(store, 'c', True)[0] == '2'


def G(**k):
    return {'name': 'Volk', 'on': 7, 'conn': 7, 'online': 18, 'was': 10, 'rent': [], 'down': [], 'ru': [], **k}


def test_brief_summary():
    day = dt.datetime(2026, 12, 27)
    t, node = ap.brief_text({'date': day, 'groups': [G(name='Barney', on=17, conn=17, online=522, was=469), G(ru=[{'name': 'BS-1', 'fix': False, 'ref': '2~u'}])]})
    assert t.startswith('😱 <b>Сводка · 27 декабря</b>') and 'Недоступна из России.' in t and 'Онлайн <b>540</b> · +61 за сутки' in t and '<b>24 из 24</b>' in t and node == '2~u'
    t, node = ap.brief_text({'date': day, 'groups': [G(was=None)]})
    assert t.startswith('☕') and 'сутки' not in t and 'Всё в порядке' in t and not node
    t, _ = ap.brief_text({'date': day, 'groups': [G(), {'name': 'Gis<em', 'err': True}]})
    assert 'Gis&lt;em' in t and 'не считая панелей без ответа' in t and 'Всё в порядке' not in t
    many = [{'name': f'n{i}', 'fix': True, 'ref': f'1~{i}'} for i in range(5)]
    t, _ = ap.brief_text({'date': day, 'groups': [G(ru=many, down=[{'name': 'n0', 'ref': '1~0'}], rent=[('a.ru', 0), ('b.ru', 3)])]})
    assert t.count('🔴') == 2 and 'И ещё 3' in t and 'кончается сегодня, и ещё 1' in t


def test_online_yesterday(store):
    pilot, now = ap.Autopilot(store, None, None, None, ''), time.time()
    assert pilot.online_was(1, 479, now - 86400) is None and pilot.online_was(1, 500, now - 82800 + 7200 * 2) is None
    assert pilot.online_was(1, 540, now) == 479


def test_guard_actions_ask_first(store):
    from bot.guard import Guard
    pid = store.save_profile({'name': 'g', 'guard': {'on': True}})

    class N:
        async def emit(self, t, text, prof, mk):
            self.got = text, mk
    n, did = N(), []
    g = Guard(store, n)
    f = {'key': 'u1', 'name': 'Клиент', 'handle': '', 'devices': 7, 'limit': 7, 'nets': 3, 'ips': 4, 'level': 'warn', 'trust': '', 'dev_list': [],
         'reasons': [{'text': f'признак {i}', 'crit': i == 4, 'code': 'x'} for i in range(5)]}
    asyncio.run(g.alert(store.profile(pid), f, '', {'verdict': 'unclear', 'confidence': 60, 'action': 'watch', 'summary': ''}))
    text, mk = n.got
    assert 'Страж советует наблюдать' in text and '7 из 7 устр. · 3 сети' in text and '🔴 признак 4' in text and 'и ещё 2' in text
    datas = [b.callback_data for r in mk.inline_keyboard for b in r]
    tok = datas[0].split(':')[-1]
    assert datas == [f'gd:o:{pid}:{tok}', f'gd:a:{pid}:{tok}', next(d for d in datas if d.startswith('cd:b:'))]
    assert cards.side(store, datas[2][5:], True)[0].count('признак') == 5

    async def act(prof, key, what):
        did.append((key, what))
        return 'готово'
    g.act = act

    def press(w):
        c = Call(f'gd:{w}:{pid}:{tok}')
        asyncio.run(handlers.guard_button(c, store, guard=g, uid=1))
        return c, [b.callback_data for r in (c.edits[0][1]['reply_markup'] or NS(inline_keyboard=[])).inline_keyboard for b in r]
    assert press('a')[1] == [f'gd:r:{pid}:{tok}', f'gd:d:{pid}:{tok}', f'gd:b:{pid}:{tok}']
    c, k = press('d')
    assert k == [f'gd:D:{pid}:{tok}', f'gd:b:{pid}:{tok}'] and 'потеряет доступ' in c.alerts[0] and not did
    assert press('b')[1] == datas and not did
    press('D')
    assert did == [('u1', 'disable')]


def test_installed_card_hides_password():
    from bot.runner import job_text
    job = {'id': 146, 'status': 'done', 'stage': 'check', 'error': '', 'profile_id': 1,
           'data': {'domain': 'pl.ex.com', 'loc_name': 'Польша', 'flag': '🇵🇱', 'spec': '1 vCPU · 2 ГБ', 'ip': '1.2.3.4', 'password': 'sekret', 'ru_check': 'ok', 'node_uuid': 'u', 'host': {'port': 8433}}}
    t = job_text(job, 'Barney', panel=True)
    assert 'Нода установлена · №146' in t and 'sekret' not in t and 'порт 8433' in t and 'Из России' in t
    assert 'sekret' in job_text(job, 'Barney')                                               # панели нет — смотреть негде
    rows = handlers.job_kb(job, lambda p: 'https://x/' + p).inline_keyboard
    assert rows[0][0].web_app.url.endswith('node/1~u') and len(rows) == 2
    assert len(handlers.job_kb(job).inline_keyboard) == 1


def test_job_message_opens_task_until_node_is_ready():
    from bot import handlers
    link = lambda p: 'https://x/' + p  # noqa: E731
    first = lambda st, **d: handlers.job_kb({'id': 172, 'status': st, 'profile_id': 1, 'data': d}, link).inline_keyboard[0][0]  # noqa: E731
    for st in ('deploying', 'failed', 'queued'):
        b = first(st, node_uuid='u1')
        assert 'Открыть задачу' in b.text and 'task/172' in (b.web_app.url if b.web_app else b.url)
    assert 'Открыть ноду' in first('done', node_uuid='u1').text and 'Открыть задачу' in first('done').text
