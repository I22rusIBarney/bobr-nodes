"""Аватарки другого бота (например, бота продаж) по временам года, с отдельной на Новый год.

Токен того бота нужен, чтобы спросить, как его зовут, поменять ему аватарку и создать от его имени наборы эмодзи и стикеров для
клиентов (emoji_pack.py, по кнопке администратора; проба приходит только ему). Сообщения не читаем — работе самого бота это не мешает. Меняем только в день смены сезона; нет картинки на сезон — берём
«Обычную», нет и её — оставляем как есть.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import secrets
import time
from pathlib import Path

from .avatar import MAX, video

log = logging.getLogger(__name__)

SLOTS = {'winter': 'Зима', 'spring': 'Весна', 'summer': 'Лето', 'autumn': 'Осень', 'newyear': 'Новый год', 'base': 'Обычная'}
NY = ('12-20', '01-14')          # с какого по какое число — новогодняя
TOKEN = re.compile(r'\d{6,12}:[A-Za-z0-9_-]{30,}')
NAME = re.compile(r'shop-[a-z]+-[0-9a-f]{12}\.(jpg|mp4)')
RETRY = 3600


def season(d: dt.date) -> str:
    return ('winter', 'spring', 'summer', 'autumn')[d.month % 12 // 3]


def is_newyear(d: dt.date, ny) -> bool:
    x, (a, b) = f'{d.month:02d}-{d.day:02d}', ny
    return a <= x <= b if a <= b else x >= a or x <= b


def day(v) -> str:
    """«12-20» → то же, если такой день бывает. ValueError — нет."""
    m = re.fullmatch(r'(\d{2})-(\d{2})', str(v or ''))
    try:
        dt.date(2024, int(m[1]), int(m[2]))
    except (TypeError, ValueError):
        raise ValueError('Дата: день и месяц') from None
    return str(v)


def picture(b: bytes) -> dict:
    """Что загрузили: JPG или ролик MP4."""
    if b[:3] == b'\xff\xd8\xff':
        if len(b) > MAX:
            raise ValueError('Картинка больше 2 МБ')
        return {'ext': 'jpg'}
    return {'ext': 'mp4', **video(b)}


class ShopBot:
    def __init__(self, pilot):
        self.p, self.store, self.lock = pilot, pilot.store, False

    def get(self) -> dict:
        try:
            return json.loads(self.store.get('shop_bot') or '{}')
        except ValueError:
            return {}

    def put(self, **kw) -> dict:
        s = {**self.get(), **kw}
        self.store.set('shop_bot', json.dumps(s, ensure_ascii=False))
        return s

    def dir(self) -> Path:
        return Path(self.p.data_dir or 'data') / 'media'

    def file(self, slot: str) -> Path | None:
        n = (self.get().get('pics') or {}).get(slot, {}).get('file')
        f = self.dir() / n if n else None
        return f if f and f.exists() else None

    def today(self, now: float | None = None) -> dt.date:
        now = now if now is not None else time.time()
        return (dt.datetime.fromtimestamp(now, dt.timezone.utc) + dt.timedelta(minutes=int(self.get().get('tz') or 0))).date()

    def want(self, now: float | None = None) -> tuple[str, str]:
        """(что по календарю, что из загруженного подходит или '')."""
        d, s = self.today(now), self.get()
        cal = 'newyear' if s.get('ny_on', True) and is_newyear(d, s.get('ny') or NY) else season(d)
        order = [cal, season(d), 'base'] if cal == 'newyear' else [cal, 'base']
        return cal, next((x for x in order if self.file(x)), '')

    def view(self) -> dict:
        s = self.get()
        cal, use = self.want()
        return {'token': bool(self.store.get('shop_bot_token')), 'name': s.get('name') or '', 'username': s.get('username') or '', 'on': bool(s.get('on')),
                'ny': list(s.get('ny') or NY), 'ny_on': s.get('ny_on', True), 'cal': cal, 'use': use, 'now': s.get('set') or '', 'err': s.get('err') or '',
                'slots': [{'id': k, 'title': t, **{x: v for x, v in ((s.get('pics') or {}).get(k) or {}).items()}, 'has': bool(self.file(k))} for k, t in SLOTS.items()]}

    # ── Telegram ──
    async def call(self, method, token: str = ''):
        """Один запрос от имени того бота. Токен в текст ошибки не попадает."""
        from aiogram import Bot
        token = token or self.store.get('shop_bot_token') or ''
        bot = Bot(token)
        try:
            return await bot(method, request_timeout=60)
        except Exception as e:
            err = RuntimeError(str(e).replace(token, '…')[:200])
            err.retry_after = int(getattr(e, 'retry_after', 0) or 0)
            raise err from None
        finally:
            await bot.session.close()

    async def connect(self, token: str) -> None:
        from aiogram.methods import GetMe
        token = token.strip()
        if not TOKEN.fullmatch(token):
            raise ValueError('Это не похоже на токен. Он выглядит так: 123456789:AAE… — его даёт @BotFather')
        me = await self.call(GetMe(), token)
        if me.id == getattr(self.p.bot, 'id', None):
            raise ValueError('Это токен самого BobrNet. Его аватарка — в «Интерфейс и тема»')
        self.store.set('shop_bot_token', token)
        self.put(name=me.full_name, username=me.username or '', set='', err='', until=0)

    def forget(self) -> None:
        self.store.set('shop_bot_token', '')
        self.put(on=False, name='', username='', set='', err='')

    def upload(self, slot: str, data: bytes) -> None:
        if slot not in SLOTS:
            raise ValueError('Неизвестный сезон')
        info = picture(data)
        self.dir().mkdir(parents=True, exist_ok=True)
        name, old, s = f'shop-{slot}-{secrets.token_hex(6)}.{info["ext"]}', self.file(slot), self.get()
        (self.dir() / name).write_bytes(data)
        self.put(pics={**(s.get('pics') or {}), slot: {**info, 'file': name, 'frame': 0.0}}, set='' if s.get('set') == slot else s.get('set') or '', until=0)
        if old:
            old.unlink(missing_ok=True)

    def remove(self, slot: str) -> None:
        old, s = self.file(slot), self.get()
        self.put(pics={k: v for k, v in (s.get('pics') or {}).items() if k != slot}, set='' if s.get('set') == slot else s.get('set') or '')
        if old:
            old.unlink(missing_ok=True)

    async def show(self, slot: str) -> None:
        from aiogram.methods import SetMyProfilePhoto
        from aiogram.types import FSInputFile, InputProfilePhotoAnimated, InputProfilePhotoStatic
        f = self.file(slot)
        if f is None:
            raise ValueError('Сначала загрузите картинку')
        photo = InputProfilePhotoStatic(photo=FSInputFile(f)) if f.suffix == '.jpg' else InputProfilePhotoAnimated(animation=FSInputFile(f), main_frame_timestamp=0.0)
        await self.call(SetMyProfilePhoto(photo=photo))
        self.put(set=slot, err='', until=0)

    async def tick(self, now: float | None = None) -> None:
        now = now if now is not None else time.time()
        s = self.get()
        if not s.get('on') or self.lock or now < s.get('until', 0) or not self.store.get('shop_bot_token'):
            return
        _, use = self.want(now)
        if not use or use == s.get('set'):
            return
        self.lock = True
        try:
            await self.show(use)
        except Exception as e:  # noqa: BLE001 — аватарка не должна мешать остальному
            log.info('shop avatar %s: %s', use, e)
            self.put(err=str(e)[:200], until=int(now) + max(RETRY, getattr(e, 'retry_after', 0) + 5))
        finally:
            self.lock = False
