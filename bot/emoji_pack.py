"""Фирменные эмодзи в Telegram: независимые наборы (bot/emoji/packs.json), каждый со своим манифестом set.json и картинками.

Тексты бота пишутся обычными эмодзи; рисунок из набора подставляется при отправке (Pack — посредник между ботом и Bot API),
поэтому работает во всех сообщениях и кнопках сразу. Подставляется только набор с "send": остальные бот лишь хранит в Telegram
для ручного использования. Набора нет или Telegram не разрешает (нужен Premium у владельца бота) — уходят обычные.

Наборы бывают двух видов: эмодзи и обычные стикеры ("kind": "stickers"). Имя бота, создавшего набор, видно в ссылке на него, поэтому
наборы для клиентов ("public") создаёт бот продаж, если он подключён; дополнять набор потом может только он же.

Добавить эмодзи: картинка 100×100 WebP и PNG + строка в конец set.json (key и emoji внутри набора не повторяются), потом
«Дозагрузить» в панели. Добавить набор: папка с set.json + строка в packs.json. Номера картинок с ID в Telegram не связаны:
ID присваивает Telegram, мы их узнаём по обычному эмодзи каждого рисунка.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path

log = logging.getLogger(__name__)
ROOT = Path(__file__).parent / 'emoji'
MAX = 90         # Telegram принимает до 100 своих эмодзи в сообщении
FIRST = 50       # столько картинок можно передать при создании набора, остальные — по одной
LIMIT = {'emoji': 200, 'stickers': 120}      # больше в одном наборе Telegram не держит
NET_TRIES = 4    # обрывов связи подряд, после которых останавливаемся

norm = lambda s: s.replace('\ufe0f', '').replace('\ufe0e', '')  # noqa: E731
TAG = re.compile(r'(<[^<>]+>)')
CLOSED = ('code', 'pre', 'tg-emoji')      # внутри них своих эмодзи быть не может


class Kit:
    """Манифест набора: что в нём есть и как искать его эмодзи в тексте."""
    def __init__(self, meta: dict):
        self.id, self.name, self.about, self.title, self.prefix = (meta[k] for k in ('id', 'name', 'about', 'title', 'prefix'))
        self.store, self.send, self.probe, self.button = meta['store'], bool(meta.get('send')), meta.get('probe', ''), meta.get('button', '')
        self.kind, self.public = meta.get('kind', 'emoji'), bool(meta.get('public'))
        self.dir = ROOT / meta.get('dir', '')
        self.items: list[dict] = json.loads((self.dir / 'set.json').read_text('utf-8'))
        self.by = {norm(i['emoji']): i['key'] for i in self.items}
        self.other = {i['key']: i['else'] for i in self.items if i.get('else')}     # чем заменить, пока рисунок не загружен
        for what, n in (('key', len({i['key'] for i in self.items})), ('emoji', len(self.by)), ('file', len({i['file'] for i in self.items}))):
            if n != len(self.items):
                raise ValueError(f'набор {self.name}: повторяется {what}')
        if len(self.items) > LIMIT[self.kind]:
            raise ValueError(f'набор {self.name}: больше {LIMIT[self.kind]}')
        # не часть составного эмодзи (с соединителем или цветом кожи)
        one = '(?<!\u200d)(' + '|'.join(sorted(map(re.escape, self.by), key=len, reverse=True)) + ')\ufe0f?(?![\u200d\U0001F3FB-\U0001F3FF])'
        self.emo, self.lead = re.compile(one), re.compile('^' + one + r'\s+(?=\S)')

    def ident(self, sym: str, ids: dict[str, str]) -> str | None:
        key = self.by[sym]
        return ids.get(key) or ids.get(self.other.get(key, ''))

    @property
    def stickers(self) -> bool:
        return self.kind == 'stickers'

    def file(self, name: str, png: bool = False, small: bool = False) -> Path | None:
        """Картинка по имени из манифеста: другие файлы наружу не отдаём. small — уменьшенная, для каталога (есть у стикеров)."""
        if name not in {i['file'] for i in self.items}:
            return None
        if self.stickers:      # у стикеров PNG не храним: весят вдвое больше, а Telegram берёт и WebP
            return None if png else self.dir / 's' / name if small else self.dir / name
        return self.dir / 'png' / (Path(name).stem + '.png') if png else self.dir / name


KITS = {m['id']: Kit(m) for m in json.loads((ROOT / 'packs.json').read_text('utf-8'))}
if len({k.store for k in KITS.values()}) != len(KITS) or len({k.prefix for k in KITS.values()}) != len(KITS) or sum(k.send for k in KITS.values()) > 1 or any(k.send and k.stickers for k in KITS.values()):
    raise ValueError('наборы эмодзи: одинаковое хранилище или имя, или два набора на отправку')
NET = next(k for k in KITS.values() if k.send)
ITEMS, BY, DIR, KEY, TITLE = NET.items, NET.by, NET.dir, NET.store, NET.title


def swap_text(text: str, ids: dict[str, str], kit: Kit = NET) -> tuple[str, int]:
    """HTML для Telegram: обычные эмодзи → рисунки набора. Второе — сколько подставили."""
    out, shut, n = [], 0, 0

    def one(m):
        nonlocal n
        ident = kit.ident(m[1], ids)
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
            out.append(part if shut else kit.emo.sub(one, part))
    return ''.join(out), n


def swap_buttons(markup, ids: dict[str, str], kit: Kit = NET):
    """Эмодзи в начале подписи кнопки → значок кнопки. (клавиатура, сколько подставили)."""
    n, rows = 0, []
    for row in markup.inline_keyboard:
        line = []
        for b in row:
            m = None if b.icon_custom_emoji_id else kit.lead.match(b.text)
            if m and (ident := kit.ident(m[1], ids)):
                b, n = b.model_copy(update={'text': b.text[m.end():], 'icon_custom_emoji_id': ident}), n + 1
            line.append(b)
        rows.append(line)
    return (type(markup)(inline_keyboard=rows), n) if n else (markup, 0)


class Lost(Exception):
    """Набора с сохранённым именем в Telegram больше нет."""


class Pack:
    def __init__(self, store, bot=None, kit: Kit = NET, shop=None):
        self.store, self.bot, self.kit, self.shop = store, bot, kit, shop      # shop() → (токен, имя) бота продаж
        self.tg = bot      # от чьего имени работаем с набором
        self.run = {'running': False, 'done': 0, 'error': ''}
        self._c: dict | None = None
        if kit.send and bot is not None and hasattr(bot, 'session'):
            bot.session.middleware(self)

    # ───────── настройки ─────────
    def cfg(self) -> dict:
        if self._c is None:
            try:
                raw = json.loads(self.store.get(self.kit.store) or '{}')
            except ValueError:
                raw = {}
            self._c = {'on': False, 'name': '', 'ids': {}, 'text': False, 'buttons': False, 'at': 0, **raw}
        return self._c

    def put(self, **kw) -> None:
        self._c = {**self.cfg(), **kw}
        self.store.set(self.kit.store, json.dumps(self._c))

    def ids(self) -> dict[str, str]:
        """Загруженные рисунки из манифеста (без тех, что из него убрали)."""
        c = self.cfg()['ids']
        return {i['key']: str(c[i['key']]) for i in self.kit.items if c.get(i['key'])}

    def link(self) -> str:
        c = self.cfg()
        return f'https://t.me/add{"stickers" if self.kit.stickers else "emoji"}/{c["name"]}' if c['name'] and self.ids() else ''

    # ───────── от чьего имени ─────────
    def via(self) -> str:
        """'shop' — набором занимается бот продаж, 'self' — сам BobrNet. У загруженного набора не меняется."""
        c = self.cfg()
        if c['name'] and c['ids']:
            return c.get('via') or 'self'
        return 'shop' if self.kit.public and self.shop and self.shop()[0] else 'self'

    def can_move(self) -> bool:
        """Набор для клиентов создан от имени бота для нод, а бот продаж подключён: можно создать такой же от него."""
        return bool(self.kit.public and self.ids() and self.via() == 'self' and self.shop and self.shop()[0])

    @asynccontextmanager
    async def _as(self):
        if self.via() == 'self':
            self.tg = self.bot
            yield
            return
        token = self.shop()[0] if self.shop else ''
        if not token:
            raise ValueError('Набор создан ботом продаж, а он отключён. Подключите его: «Настройки» → «Бот продаж»')
        from aiogram import Bot
        self.tg = bot = Bot(token)
        try:
            yield
        finally:
            self.tg = self.bot
            await bot.session.close()

    def view(self, full: bool = False) -> dict:
        """Состояние набора; full — вместе с каталогом (иначе только несколько картинок для примера)."""
        c, k, ids = self.cfg(), self.kit, self.ids()
        fresh = [i for i in k.items if i['key'] not in ids] if ids else []
        some = fresh or [*(i for i in k.items if i['key'].startswith('b_')), *k.items]
        return {'id': k.id, 'kind': k.kind, 'by': ('@' + (self.shop()[1] or 'бот продаж')) if self.via() == 'shop' and self.shop else '', 'public': k.public, 'move': self.can_move(), 'name': k.name, 'about': k.about, 'send': k.send, 'on': c['on'], 'ready': len(ids), 'total': len(k.items), 'link': self.link(),
                'text': c['text'], 'buttons': c['buttons'], 'checked': c['at'], 'synced': c.get('synced') or 0, 'lost': bool(c.get('lost')), **self.run,
                'some': [{'name': i['name'], 'file': i['file']} for i in some[:12]],
                **({'items': [{**{f: i.get(f, '') for f in ('key', 'emoji', 'name', 'file', 'cat', 'use')}, **({'more': i.get('more') or [], 'words': i.get('words') or []} if k.stickers else {}), 'id': ids.get(i['key'], '')} for i in k.items]} if full else {})}

    def export(self) -> dict:
        """Карта для других программ: ключ, обычный эмодзи и настоящий ID (строкой)."""
        ids = self.ids()
        return {'format': 'bobrnet/emoji', 'version': 1, 'pack': self.kit.id, 'title': self.kit.title, 'name': self.cfg()['name'], 'link': self.link(), 'ids': ids,
                'emoji': [{**{f: i[f] for f in ('key', 'emoji', 'name', 'cat', 'use', 'file')}, 'custom_emoji_id': ids.get(i['key'])} for i in self.kit.items]}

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
                        v, k = swap_text(v, c['ids'], self.kit)
                        if k:
                            up[f], texts = v, texts + k
            mk = getattr(method, 'reply_markup', None)
            if c['buttons'] and getattr(mk, 'inline_keyboard', None):
                mk, btns = swap_buttons(mk, c['ids'], self.kit)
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

    # ───────── набор в Telegram ─────────
    async def _name(self) -> str:
        c = self.cfg()
        return c['name'] if c['name'] and c['ids'] else f'{self.kit.prefix}_by_{(await self.tg.get_me()).username}'

    async def _ids(self, name: str) -> dict[str, str] | None:
        """ID рисунков набора из Telegram: {ключ: ID}. None — такого набора нет. Уже сохранённые ID, пока они есть в наборе, не меняются."""
        from aiogram.exceptions import TelegramBadRequest
        try:
            pack = await self._tries(lambda: self.tg.get_sticker_set(name))
        except TelegramBadRequest as e:
            if re.search(r'invalid|not found', str(e), re.I):
                return None
            raise
        c = self.cfg()
        if pack.sticker_type != ('regular' if self.kit.stickers else 'custom_emoji') or pack.title != self.kit.title and not (c['ids'] and c['name'] == name):
            raise ValueError(f'Набор с таким именем уже есть, но это не набор {self.kit.name}')
        got: dict[str, list[str]] = {}
        for s in pack.stickers:
            ident = s.file_id if self.kit.stickers else s.custom_emoji_id
            if (k := norm(s.emoji or '')) in self.kit.by and ident:
                got.setdefault(self.kit.by[k], []).append(str(ident))
        saved = self.cfg()['ids']
        return {k: saved[k] if saved.get(k) in v else v[0] for k, v in got.items()}

    async def _tries(self, fn):
        """Telegram просит подождать — ждём, сколько сказал. Обрыв связи — наружу: запрос мог дойти."""
        from aiogram.exceptions import TelegramRetryAfter
        for _ in range(4):
            try:
                return await fn()
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after + 1)
        return await fn()

    def _keep(self, name: str, ids: dict[str, str], **kw) -> None:
        c = self.cfg()
        first = not c['ids']
        self.put(name=name, ids=ids, via=self.via(), synced=int(time.time()), lost=False, **({'on': True} if first else {}), **kw)

    async def upload(self, uid: int, fresh: bool = False) -> None:
        if fresh and (self.cfg().get('lost') or self.can_move()):      # прежний набор, если он есть, в Telegram остаётся
            self.put(ids={}, name='', owner=0, lost=False, via='')
        try:
            async with self._as():
                await self._upload(uid)
        except ValueError as e:
            self.run = {'running': False, 'done': 0, 'error': str(e)}

    async def _upload(self, uid: int) -> None:
        """Создать набор от имени бота (владелец — uid) или дозагрузить недостающее, потом проверить. Прерваться можно в любой миг:
        что уже в Telegram, узнаём у него самого и второй раз не шлём. fresh — прежний набор удалён, создать новый."""
        from aiogram.exceptions import TelegramNetworkError
        from aiogram.types import FSInputFile, InputSticker

        def st(i):
            return InputSticker(sticker=FSInputFile(self.kit.dir / i['file']), format='static', emoji_list=[i['emoji'], *(i.get('more') or [])],
                                **({'keywords': i['words']} if self.kit.stickers and i.get('words') else {}))
        self.run, name, items = {'running': True, 'done': 0, 'error': ''}, '', self.kit.items
        try:
            name, owner, fails, made = await self._name(), int(self.cfg().get('owner') or 0) or uid, 0, False
            while True:
                ids = await self._ids(name)
                if ids is None and self.cfg()['ids']:      # имя помним, а набора нет: сам заново не создаю
                    self.put(lost=True)
                    raise Lost
                self.run['done'] = len(ids or {})
                todo = [i for i in items if i['key'] not in (ids or {})]
                if ids is not None and not todo:
                    break
                try:
                    if ids is None and made:      # только что создан, но Telegram его ещё не показывает
                        fails += 1
                        if fails >= NET_TRIES:
                            raise ValueError('Telegram создал набор, но пока его не показывает. Нажмите ещё раз через минуту')
                        await asyncio.sleep(3)
                    elif ids is None:
                        await self._tries(lambda: self.tg.create_new_sticker_set(user_id=uid, name=name, title=self.kit.title, stickers=[st(i) for i in items[:FIRST]],
                                                                                  **({'sticker_type': 'regular'} if self.kit.stickers else {'sticker_type': 'custom_emoji', 'needs_repainting': False}), request_timeout=300))
                        self.put(owner=uid)
                        made = True
                        await self._cover(uid, name)
                    else:
                        for i in todo:
                            await self._tries(lambda i=i: self.tg.add_sticker_to_set(user_id=owner, name=name, sticker=st(i), request_timeout=60))
                            self.run['done'] += 1
                            fails = 0
                            await asyncio.sleep(0.35)
                except TelegramNetworkError:      # ответ потерялся, а рисунок мог дойти — сначала перечитаем набор
                    fails += 1
                    if fails >= NET_TRIES:
                        raise
                    await asyncio.sleep(3 * fails)
                else:
                    left = lambda now: [i['name'] for i in todo if i['key'] not in (now or {})]  # noqa: E731
                    if ids is not None and left(await self._ids(name)):
                        await asyncio.sleep(3)      # набор обновляется не мгновенно
                    if ids is not None and (left := left(await self._ids(name))):
                        raise ValueError('Telegram принял не все: ' + ', '.join(left[:5]))
            self._keep(name, ids)
            await self._check(uid)
        except Exception as e:  # noqa: BLE001
            if not isinstance(e, Lost):
                log.exception('emoji upload')
            try:      # что успело загрузиться, уже можно показывать
                if name and not isinstance(e, Lost) and (part := await self._ids(name)):
                    self._keep(name, part)
            except Exception:  # noqa: BLE001
                pass
            self.run['error'] = why(e)
        finally:
            self.run['running'] = False

    async def _cover(self, uid: int, name: str) -> None:
        """Обложка набора. Не вышло — Telegram покажет первый рисунок, это не ошибка."""
        from aiogram.types import FSInputFile
        if (f := self.kit.dir / 'icon.png').exists():
            try:
                await self.tg.set_sticker_set_thumbnail(name=name, user_id=uid, format='static', thumbnail=FSInputFile(f))
            except Exception as e:  # noqa: BLE001
                log.info('sticker cover: %s', why(e))

    async def sync(self) -> dict:
        """Сверить с Telegram, ничего не загружая: какие рисунки там есть и какие у них ID."""
        async with self._as():
            return await self._sync()

    async def _sync(self) -> dict:
        self.run['error'] = ''
        name = await self._name()
        ids = await self._ids(name)
        if ids is None:
            if self.cfg()['ids']:
                self.put(lost=True)
                raise ValueError('Набора больше нет в Telegram: его удалили. Сохранённые ID не трогаю, набор можно создать заново')
            raise ValueError('Набор ещё не загружен')
        self._keep(name, ids)
        if not self.cfg()['at'] and self.kit.send:
            return {'message': f'Нашёл в Telegram: {len(ids)} из {len(self.kit.items)}. Нажмите «Проверить», чтобы включить их в сообщениях'}
        return {'message': f'В Telegram {len(ids)} из {len(self.kit.items)}'}

    async def check(self, uid: int) -> None:
        async with self._as():
            await self._check(uid)

    async def _check(self, uid: int) -> None:
        """Пробное сообщение администратору: по ответу Telegram видно, разрешены ли свои эмодзи в тексте и на кнопках."""
        from aiogram.exceptions import TelegramBadRequest
        from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
        ids = self.cfg()['ids']
        if self.kit.stickers:
            try:
                await self.tg.send_sticker(uid, next(iter(self.ids().values())))
                self.put(text=True, at=int(time.time()))
            except TelegramBadRequest as e:
                log.info('sticker check: %s', e)
                self.put(text=False, at=int(time.time()))
            return
        self.put(text=False, buttons=False)      # пробуем сами, без подстановки
        text, _ = swap_text(self.kit.probe, ids, self.kit)
        mk, _ = swap_buttons(InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=self.kit.button, callback_data='m:main')]]), ids, self.kit)
        ok_t = ok_b = False
        try:
            ok_t, ok_b = shown(await self.tg.send_message(uid, text, parse_mode='HTML', **({'reply_markup': mk} if self.tg is self.bot else {})))      # у бота продаж наша кнопка никуда не ведёт
        except TelegramBadRequest as e:
            log.info('emoji check: %s', e)
            try:
                ok_t = shown(await self.tg.send_message(uid, text, parse_mode='HTML'))[0]
            except TelegramBadRequest as e2:
                log.info('emoji check text: %s', e2)
        self.put(text=ok_t, buttons=ok_b, at=int(time.time()))


def why(e: Exception) -> str:
    """Почему не вышло — словами. Токен бота из текста ошибки убираем."""
    from aiogram.exceptions import TelegramNetworkError, TelegramRetryAfter
    if isinstance(e, Lost):
        return 'Набора больше нет в Telegram: его удалили. Можно создать заново — у рисунков будут новые ID'
    if isinstance(e, TelegramRetryAfter):
        return f'Telegram просит подождать {max(1, round(e.retry_after / 60))} мин. Потом нажмите ещё раз — продолжу с того же места'
    if isinstance(e, TelegramNetworkError):
        return 'Связь с Telegram обрывается. Нажмите ещё раз — продолжу с того же места'
    s = re.sub(r'\d{6,}:[\w-]{20,}', '…', str(e))[:300]
    if re.search(r'user.*not found|PEER_ID|chat not found|blocked by the user|can.t initiate', s, re.I):
        return 'Telegram не пускает: откройте в Telegram бота, который создаёт набор, нажмите у него «Старт» и попробуйте снова. Ответ: ' + s
    if re.search(r'owner|not enough rights', s, re.I):
        return 'Дополнить набор может только тот администратор, который его создал. Ответ Telegram: ' + s
    return s


def packs(store, bot=None, shop=None) -> dict[str, Pack]:
    return {k: Pack(store, bot, kit, shop) for k, kit in KITS.items()}


def shown(m) -> tuple[bool, bool]:
    """Что из своих эмодзи осталось в отправленном сообщении: (текст, кнопки)."""
    ents = [*(getattr(m, 'entities', None) or []), *(getattr(m, 'caption_entities', None) or [])]
    rows = getattr(getattr(m, 'reply_markup', None), 'inline_keyboard', None) or []
    return any(str(getattr(e.type, 'value', e.type)) == 'custom_emoji' for e in ents), any(b.icon_custom_emoji_id for r in rows for b in r)
