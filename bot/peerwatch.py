"""Боты сторожат друг друга: Bobr Cloud обычно на другом сервере и напишет, если Bobr Nodes упал (и наоборот).

Свой адрес называем Bobr Cloud раз в час (POST /api/svc/watch); сам Bobr Cloud проверяем раз в минуту.
Если они на одном сервере, толку от этого нет — в «Подключениях» так и сказано.
"""
from __future__ import annotations

import html
import json
import logging
import time

import httpx

from .bcloud import Bcloud, BcloudError
from .migrate import internal_bcloud

log = logging.getLogger(__name__)
FAILS = 5


async def online() -> bool:
    """Есть ли интернет у нас самих."""
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            await c.get('https://api.telegram.org')
        return True
    except httpx.HTTPError:
        return False


class PeerWatch:
    def __init__(self, store, notify, public_url: str = ''):
        self.store, self.notify, self.url = store, notify, public_url
        self.at = self.said = 0.0
        self.fails, self.since = 0, 0.0

    def get(self) -> dict:
        try:
            return json.loads(self.store.get('peerwatch') or '{}')
        except ValueError:
            return {}

    def put(self, **kw) -> None:
        self.store.set('peerwatch', json.dumps({**self.get(), **kw}))

    def client(self) -> Bcloud | None:
        url, tok = self.store.get('bcloud_url'), self.store.get('bcloud_token')
        if not (url and tok):
            return None
        return Bcloud(url, tok, int(self.store.get('bcloud_tg_id') or 1), timeout=15)

    def view(self) -> dict:
        """Кто сторожит этого бота: on — Bobr Cloud, same — он на том же сервере, old — его версия не умеет, none — не подключён."""
        if self.client() is None:
            return {'state': 'none'}
        if internal_bcloud(self.store.get('bcloud_url')):
            return {'state': 'same'}
        return {'state': self.get().get('mine') or 'wait', 'down': bool(self.get().get('down'))}

    async def register(self, c: Bcloud) -> None:
        if not self.url.startswith('https://') or internal_bcloud(self.store.get('bcloud_url')):
            return
        try:
            await c._call('POST', '/watch', retry_for=0, json={'url': self.url})
            self.put(mine='on')
        except BcloudError as e:
            if e.no_route:
                self.put(mine='old')
            log.info('peerwatch register: %s', e)

    async def tick(self, now: float | None = None) -> None:
        now = now if now is not None else time.time()
        if now - self.at < 55:
            return
        self.at = now
        try:
            c = self.client()
        except BcloudError:
            return
        if c is None:
            return
        down = self.get().get('down')
        try:
            await c._call('GET', '/ping', retry_for=0)
            ok = True
        except BcloudError as e:
            ok = e.status is not None and e.status < 500    # ответил отказом — значит, работает
        if ok:
            self.fails = 0
            if down:
                self.put(down=0)
                await self.notify.emit('system.peer', f'🟢 <b>Bobr Cloud снова работает</b>\nНе отвечал {round((now - down) / 60)} мин.')
            if now - self.said >= 3600:
                self.said = now
                await self.register(c)
            return
        if down or not await online():
            return
        self.fails += 1
        self.since = now if self.fails == 1 else self.since
        if self.fails >= FAILS:
            self.put(down=int(self.since))
            host = (self.store.get('bcloud_url') or '').split('//')[-1].split('/')[0]
            await self.notify.emit('system.peer', f'🔴 <b>Bobr Cloud не отвечает {max(1, round((now - self.since) / 60))} мин</b>\n{html.escape(host)}\n\n'
                                   'Клиенты не могут открыть кабинет и оплатить, а этот бот — покупать и продлевать серверы. Сами серверы работают.\n'
                                   'Проверьте, включён ли его сервер, и на нём: <code>bcloud status</code>, затем <code>bcloud restart</code>.')
