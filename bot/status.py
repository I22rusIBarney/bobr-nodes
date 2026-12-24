"""Состояние — каждому своё: кнопка «Панель» внизу чата и закреплённое сообщение.

Аватарка у бота одна на всех, а кнопку меню и сообщение Telegram разрешает менять для каждого человека. Светофор тот же,
что в панели управления, а группы — те, об авариях которых бот этому человеку пишет. Обновляем молча и только при смене состояния.
"""
from __future__ import annotations

import html
import json
import logging
import time

log = logging.getLogger(__name__)

GAP = 60
AWAY = 86400        # человек не запускал бота или заблокировал его — не стучимся сутки
RED = 3


def button_text(bad: list[str]) -> str:
    return f'{"🔴" if len(bad) >= RED else "🟠"} Авария · {len(bad)}' if bad else '🟢 Панель'


def caption(bad: list[str]) -> str:
    if not bad:
        return '🟢 <b>Всё работает</b>\nНоды на связи и открываются из России.'
    rows = [f'• {html.escape(x)}' for x in bad[:12]] + ([f'… и ещё {len(bad) - 12}'] if len(bad) > 12 else [])
    return f'{"🔴" if len(bad) >= RED else "🟠"} <b>Авария: {len(bad)}</b>\n' + '\n'.join(rows)


class Status:
    def __init__(self, pilot):
        self.p, self.store, self.busy = pilot, pilot.store, False

    def get(self, uid) -> dict:
        try:
            return json.loads(self.store.get(f'status:{uid}') or '{}')
        except ValueError:
            return {}

    def put(self, uid, **kw) -> dict:
        s = {**self.get(uid), **kw}
        self.store.set(f'status:{uid}', json.dumps(s, ensure_ascii=False))
        return s

    def people(self) -> list[int]:
        return list(dict.fromkeys([*sorted(self.p.access.admins), *(u['tg_id'] for u in self.store.users() if not u.get('blocked'))]))

    def trouble(self, uid: int) -> list[str]:
        # те же группы, об авариях которых ему пишут: чужая беда кнопку администратора не красит
        from .notify import background
        back = background(self.store, uid)
        return self.p.avatar.trouble([p for p in self.p.profiles() if p['id'] not in back and uid in self.p.access.recipients(p)])

    # ── кнопка ──
    async def button(self, uid: int, text: str) -> None:
        from aiogram.types import MenuButtonWebApp, WebAppInfo
        await self.p.bot.set_chat_menu_button(chat_id=uid, menu_button=MenuButtonWebApp(text=text, web_app=WebAppInfo(url=self.p.public_url.rstrip('/') + '/app')))

    # ── закреплённое сообщение ──
    def clip(self, bad: list[str]):
        """Ролик аватарки: уже загруженный в Telegram — по его номеру, иначе файлом; None — роликов нет."""
        from aiogram.types import FSInputFile
        kind, av = 'alert' if bad else 'ok', self.p.avatar
        ver = (av.get().get(kind) or {}).get('ver')
        if not av.file(kind).exists():
            return None, '', 0
        ids = self.get('files')
        return (ids[kind][1] if (ids.get(kind) or [0])[0] == ver else FSInputFile(av.file(kind))), kind, ver

    def keep(self, m, kind: str, ver) -> None:
        a = getattr(m, 'animation', None)
        if kind and a is not None:
            self.put('files', **{kind: [ver, a.file_id]})

    async def pin(self, uid: int, bad: list[str]) -> None:
        """Новое сообщение с состоянием — и закрепить, без звука."""
        clip, kind, ver = self.clip(bad)
        text = caption(bad)
        if clip is not None:
            m = await self.p.bot.send_animation(uid, clip, caption=text, parse_mode='HTML', disable_notification=True)
            self.keep(m, kind, ver)
        else:
            m = await self.p.bot.send_message(uid, text, parse_mode='HTML', disable_notification=True)
        self.put(uid, pin=True, mid=m.message_id, media=clip is not None, text=text, kind=kind)
        await self.p.bot.pin_chat_message(uid, m.message_id, disable_notification=True)

    async def repin(self, uid: int, s: dict, bad: list[str]) -> None:
        text = caption(bad)
        if text == s.get('text'):
            return
        clip, kind, ver = self.clip(bad)
        try:
            if not s.get('media') or clip is None:
                if s.get('media'):
                    await self.p.bot.edit_message_caption(chat_id=uid, message_id=s['mid'], caption=text, parse_mode='HTML')
                else:
                    await self.p.bot.edit_message_text(text, chat_id=uid, message_id=s['mid'], parse_mode='HTML')
            elif kind == s.get('kind'):
                await self.p.bot.edit_message_caption(chat_id=uid, message_id=s['mid'], caption=text, parse_mode='HTML')
            else:
                from aiogram.types import InputMediaAnimation
                m = await self.p.bot.edit_message_media(InputMediaAnimation(media=clip, caption=text, parse_mode='HTML'), chat_id=uid, message_id=s['mid'])
                self.keep(m, kind, ver)
        except Exception as e:
            if 'not modified' in str(e):
                pass
            elif 'not found' in str(e) or "can't be edited" in str(e):
                self.put(uid, pin=False, mid=None)      # сообщение удалили — значит, не нужно
                return
            else:
                raise
        self.put(uid, text=text, kind=kind)

    async def turn(self, uid: int, on: bool) -> None:
        s = self.get(uid)
        if on:
            if not s.get('pin'):
                await self.pin(uid, self.trouble(uid))
            return
        self.put(uid, pin=False, mid=None)
        if s.get('mid'):
            try:
                await self.p.bot.delete_message(uid, s['mid'])
            except Exception as e:  # noqa: BLE001 — старые сообщения Telegram удалить не даёт
                log.info('status unpin %s: %s', uid, e)
                try:
                    await self.p.bot.unpin_chat_message(uid, message_id=s['mid'])
                except Exception:  # noqa: BLE001
                    pass

    async def one(self, uid: int, now: float) -> None:
        s = self.get(uid)
        if now < s.get('until', 0) or now - s.get('at', 0) < GAP:
            return
        bad = self.trouble(uid)
        text = button_text(bad)
        try:
            if text != s.get('btn') and str(self.p.public_url).startswith('https://'):
                await self.button(uid, text)
                self.put(uid, btn=text, at=int(now))
            if s.get('pin') and s.get('mid'):
                await self.repin(uid, s, bad)
        except Exception as e:  # noqa: BLE001 — один человек не мешает остальным
            wait = int(getattr(e, 'retry_after', 0) or 0)
            gone = any(x in str(e).lower() for x in ('chat not found', 'blocked', 'deactivated', 'forbidden'))
            self.put(uid, until=int(now) + (AWAY if gone else max(600, wait + 5)))
            log.info('status %s: %s', uid, e)

    async def tick(self, now: float | None = None) -> None:
        if self.busy or self.p.bot is None:
            return
        self.busy = True
        try:
            for uid in self.people():
                await self.one(uid, now if now is not None else time.time())
        finally:
            self.busy = False
