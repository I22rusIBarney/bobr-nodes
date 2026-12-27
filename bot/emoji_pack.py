"""Фирменные эмодзи BobrNet в Telegram. Тексты бота пишутся обычными эмодзи; рисунок из набора подставляется при отправке
(Pack — посредник между ботом и Bot API), поэтому работает во всех сообщениях и кнопках сразу. Набора нет или Telegram
не разрешает (нужен Premium у владельца бота) — уходят обычные. Набор загружает сам бот, по кнопке администратора."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path

log = logging.getLogger(__name__)
DIR = Path(__file__).parent / 'emoji'
ITEMS = json.loads((DIR / 'set.json').read_text('utf-8'))
KEY, TITLE, PREFIX = 'emoji_pack', 'BobrNet • Ноды и уведомления', 'BobrNetNodes'
MAX = 90         # Telegram принимает до 100 своих эмодзи в сообщении
FIRST = 50       # столько картинок можно передать при создании набора, остальные — по одной

norm = lambda s: s.replace('\ufe0f', '').replace('\ufe0e', '')  # noqa: E731
BY = {norm(i['emoji']): i['key'] for i in ITEMS}
# не часть составного эмодзи (с соединителем или цветом кожи)
_ONE = '(?<!\u200d)(' + '|'.join(sorted(map(re.escape, BY), key=len, reverse=True)) + ')\ufe0f?(?![\u200d\U0001F3FB-\U0001F3FF])'
EMO, LEAD, TAG = re.compile(_ONE), re.compile('^' + _ONE + r'\s+(?=\S)'), re.compile(r'(<[^<>]+>)')
CLOSED = ('code', 'pre', 'tg-emoji')      # внутри них своих эмодзи быть не может


def swap_text(text: str, ids: dict[str, str]) -> tuple[str, int]:
    """HTML для Telegram: обычные эмодзи → рисунки набора. Второе — сколько подставили."""
    out, shut, n = [], 0, 0

    def one(m):
        nonlocal n
        ident = ids.get(BY[m[1]])
        if not ident or n >= MAX:
            return m[0]
        n += 1
        return f'<tg-emoji emoji-id="{ident}">{m[0]}</tg-emoji>'
    for part in TAG.split(text):
        if part.startswith('<') and part.endswith('>'):
            name = re.match(r'</?([\w-]+)', part)
            if name and name[1] in CLOSED:
                shut += -1 if part.startswith('</') else 1
            out.append(part)
        else:
            out.append(part if shut else EMO.sub(one, part))
    return ''.join(out), n


def swap_buttons(markup, ids: dict[str, str]):
    """Эмодзи в начале подписи кнопки → значок кнопки. (клавиатура, сколько подставили)."""
    n, rows = 0, []
    for row in markup.inline_keyboard:
        line = []
        for b in row:
            m = None if b.icon_custom_emoji_id else LEAD.match(b.text)
            if m and (ident := ids.get(BY[m[1]])):
                b, n = b.model_copy(update={'text': b.text[m.end():], 'icon_custom_emoji_id': ident}), n + 1
            line.append(b)
        rows.append(line)
    return (type(markup)(inline_keyboard=rows), n) if n else (markup, 0)


class Pack:
    def __init__(self, store, bot=None):
        self.store, self.bot = store, bot
        self.run = {'running': False, 'done': 0, 'error': ''}
        self._c: dict | None = None
        if bot is not None and hasattr(bot, 'session'):
            bot.session.middleware(self)

    # ───────── настройки ─────────
    def cfg(self) -> dict:
        if self._c is None:
            try:
                raw = json.loads(self.store.get(KEY) or '{}')
            except ValueError:
                raw = {}
            self._c = {'on': False, 'name': '', 'ids': {}, 'text': False, 'buttons': False, 'at': 0, **raw}
        return self._c

    def put(self, **kw) -> None:
        self._c = {**self.cfg(), **kw}
        self.store.set(KEY, json.dumps(self._c))

    def view(self) -> dict:
        c = self.cfg()
        return {'on': c['on'], 'ready': len(c['ids']), 'total': len(ITEMS), 'link': f'https://t.me/addemoji/{c["name"]}' if c['ids'] else '',
                'text': c['text'], 'buttons': c['buttons'], 'checked': c['at'], **self.run,
                'items': [{'name': i['name'], 'file': i['file']} for i in ITEMS]}

    # ───────── подстановка ─────────
    async def __call__(self, make_request, bot, method):
        c = self.cfg()
        if not c['on'] or not c['ids'] or not (c['text'] or c['buttons']):
            return await make_request(bot, method)
        up, texts, btns = {}, 0, 0
        try:
            if c['text'] and getattr(method, 'parse_mode', None) == 'HTML':
                for f in ('text', 'caption'):
                    if isinstance(v := getattr(method, f, None), str):
                        v, k = swap_text(v, c['ids'])
                        if k:
                            up[f], texts = v, texts + k
            mk = getattr(method, 'reply_markup', None)
            if c['buttons'] and getattr(mk, 'inline_keyboard', None):
                mk, btns = swap_buttons(mk, c['ids'])
                if btns:
                    up['reply_markup'] = mk
        except Exception:  # noqa: BLE001 — оформление не должно мешать сообщению
            log.exception('emoji')
            up = {}
        if not up:
            return await make_request(bot, method)
        from aiogram.exceptions import TelegramBadRequest
        try:
            res = await make_request(bot, method.model_copy(update=up))
        except TelegramBadRequest as e:      # отказ — сообщение точно не ушло, повторить безопасно
            if re.search(r'not modified|not found|chat|message can', str(e), re.I):
                raise
            res = await make_request(bot, method)
            if re.search(r'emoji|icon|document|entit|sticker', str(e), re.I):
                log.warning('custom emoji off: %s', e)
                self.put(text=False, buttons=False, at=int(time.time()))
            return res
        self.learn(res, texts, btns)
        return res

    def learn(self, res, texts: int, btns: int) -> None:
        """Telegram молча убирает свои эмодзи, если у владельца бота кончился Premium, — перестаём их слать."""
        if not hasattr(res, 'message_id'):
            return
        seen_t, seen_b = shown(res)
        if texts and not seen_t:
            self.put(text=False, at=int(time.time()))
        if btns and res.reply_markup is not None and not seen_b:
            self.put(buttons=False, at=int(time.time()))

    # ───────── загрузка набора ─────────
    async def _ids(self, name: str) -> dict[str, str]:
        pack = await self.bot.get_sticker_set(name)
        if pack.sticker_type != 'custom_emoji' or pack.title != TITLE:
            raise ValueError('Набор с таким именем уже есть, но это не набор BobrNet')
        return {BY[k]: s.custom_emoji_id for s in pack.stickers if (k := norm(s.emoji or '')) in BY and s.custom_emoji_id}

    async def upload(self, uid: int) -> None:
        """Создать набор от имени бота (владелец — uid) или дозагрузить недостающее, потом проверить и включить."""
        from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
        from aiogram.types import FSInputFile, InputSticker

        def st(i):
            return InputSticker(sticker=FSInputFile(DIR / i['file']), format='static', emoji_list=[i['emoji']])

        async def tries(fn):
            for _ in range(4):
                try:
                    return await fn()
                except TelegramRetryAfter as e:
                    await asyncio.sleep(e.retry_after + 1)
            return await fn()
        self.run = {'running': True, 'done': 0, 'error': ''}
        try:
            name = f'{PREFIX}_by_{(await self.bot.get_me()).username}'
            try:
                ids = await self._ids(name)
            except TelegramBadRequest:       # набора ещё нет
                await tries(lambda: self.bot.create_new_sticker_set(user_id=uid, name=name, title=TITLE, stickers=[st(i) for i in ITEMS[:FIRST]],
                                                                    sticker_type='custom_emoji', needs_repainting=False, request_timeout=180))
                ids = await self._ids(name)
            self.run['done'] = len(ids)
            for i in ITEMS:
                if i['key'] not in ids:
                    await tries(lambda i=i: self.bot.add_sticker_to_set(user_id=uid, name=name, sticker=st(i), request_timeout=60))
                    self.run['done'] += 1
                    await asyncio.sleep(0.35)
            ids = await self._ids(name)
            self.put(name=name, ids=ids, on=True)
            await self.check(uid)
        except Exception as e:  # noqa: BLE001
            log.exception('emoji upload')
            self.run['error'] = re.sub(r'\d{6,}:[\w-]{20,}', '…', str(e))[:300]
        finally:
            self.run['running'] = False

    async def check(self, uid: int) -> None:
        """Пробное сообщение администратору: по ответу Telegram видно, разрешены ли свои эмодзи в тексте и на кнопках."""
        from aiogram.exceptions import TelegramBadRequest
        from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
        ids = self.cfg()['ids']
        self.put(text=False, buttons=False)      # пробуем сами, без подстановки
        text, _ = swap_text('👍 <b>Фирменные эмодзи загружены</b>\n🦫 🚀 📊 🔎 🛡️ Так теперь выглядят сообщения бота.', ids)
        mk, _ = swap_buttons(InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='🏠 Меню', callback_data='m:main')]]), ids)
        ok_t = ok_b = False
        try:
            ok_t, ok_b = shown(await self.bot.send_message(uid, text, parse_mode='HTML', reply_markup=mk))
        except TelegramBadRequest as e:
            log.info('emoji check: %s', e)
            try:
                ok_t = shown(await self.bot.send_message(uid, text, parse_mode='HTML'))[0]
            except TelegramBadRequest as e2:
                log.info('emoji check text: %s', e2)
        self.put(text=ok_t, buttons=ok_b, at=int(time.time()))


def shown(m) -> tuple[bool, bool]:
    """Что из своих эмодзи осталось в отправленном сообщении: (текст, кнопки)."""
    ents = [*(getattr(m, 'entities', None) or []), *(getattr(m, 'caption_entities', None) or [])]
    rows = getattr(getattr(m, 'reply_markup', None), 'inline_keyboard', None) or []
    return any(str(getattr(e.type, 'value', e.type)) == 'custom_emoji' for e in ents), any(b.icon_custom_emoji_id for r in rows for b in r)
