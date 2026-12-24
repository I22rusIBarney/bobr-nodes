"""Живая аватарка бота: в списке чатов видно, всё ли работает.

Администратор загружает два коротких ролика — «Всё работает» и «Авария», бот меняет их сам. Авария — то, о чём он уже
сообщил бы: нода без связи с панелью, нода не открывается из России, панель молчит. Считаются только группы
администратора: чужая авария на аватарке ни к чему. Аватарку видят все, кто пользуется ботом.
Меняем только при смене состояния и не чаще раза в пять минут; «всё хорошо» возвращаем после десяти спокойных минут.
"""
from __future__ import annotations

import json
import logging
import struct
import time
from pathlib import Path

log = logging.getLogger(__name__)

KINDS = {'ok': 'Всё работает', 'alert': 'Авария'}
MAX = 2 * 1024 * 1024        # пределы Telegram: квадрат 160–1280, до 10 секунд, до 2 МБ
CALM = 10 * 60
GAP = 5 * 60
DOWN = ('down', 'repairing', 'gave_up', 'confirm')


def boxes(b: bytes, at: int, end: int):
    while at + 8 <= end:
        size, kind, head = struct.unpack_from('>I', b, at)[0], b[at + 4:at + 8], 8
        if size == 1 and at + 16 <= end:
            size, head = struct.unpack_from('>Q', b, at + 8)[0], 16
        size = size or end - at
        if size < head or at + size > end:
            return
        yield kind, at + head, at + size
        at += size


def video(b: bytes) -> dict:
    """{w, h, sec} из заголовка MP4. ValueError — не подходит для аватарки, с понятной причиной."""
    if len(b) > MAX:
        raise ValueError(f'Ролик {len(b) / 1048576:.1f} МБ, а Telegram принимает до 2 МБ'.replace('.', ','))
    if b[4:8] != b'ftyp':
        raise ValueError('Нужен ролик MP4')
    w = h = 0
    sec = 0.0
    try:
        for k, s, e in boxes(b, 0, len(b)):
            if k != b'moov':
                continue
            for k2, s2, e2 in boxes(b, s, e):
                if k2 == b'mvhd':
                    scale, dur = struct.unpack_from('>IQ', b, s2 + 20) if b[s2] else struct.unpack_from('>II', b, s2 + 12)
                    sec = dur / scale if scale else 0
                elif k2 == b'trak':
                    for k3, _s3, e3 in boxes(b, s2, e2):
                        if k3 == b'tkhd':
                            tw, th = (x >> 16 for x in struct.unpack_from('>II', b, e3 - 8))
                            w, h = max(w, tw), max(h, th)
    except struct.error:
        w = 0
    if not w or not h or not sec:
        raise ValueError('Не прочитал ролик: пересохраните его в MP4')
    if w != h:
        raise ValueError(f'Ролик {w}×{h}, а аватарка квадратная — обрежьте до квадрата')
    if not 160 <= w <= 1280:
        raise ValueError(f'Сторона {w} точек, а нужно от 160 до 1280')
    if sec > 10.05:
        raise ValueError(f'Ролик {sec:.0f} сек., а Telegram принимает до 10')
    return {'w': w, 'h': h, 'sec': round(sec, 2)}


class Avatar:
    def __init__(self, pilot):
        self.p, self.store, self.at, self.lock = pilot, pilot.store, 0.0, False

    def get(self) -> dict:
        try:
            return json.loads(self.store.get('avatar') or '{}')
        except ValueError:
            return {}

    def put(self, **kw) -> dict:
        s = {**self.get(), **kw}
        self.store.set('avatar', json.dumps(s, ensure_ascii=False))
        return s

    def file(self, kind: str) -> Path:
        return Path(self.p.data_dir or 'data') / 'media' / f'avatar-{kind}.mp4'

    def view(self) -> dict:
        s, why, now = self.get(), self.trouble(), time.time()
        back = 0      # авария кончилась, но «Всё работает» ещё не вернули: когда вернём
        if s.get('on') and not why and s.get('set') == 'alert':
            back = max((s.get('good') or now) + CALM, s.get('at', 0) + GAP, s.get('until', 0))
        return {'on': bool(s.get('on')), 'now': s.get('set') or '', 'err': s.get('err') or '', 'why': why[:5], 'retry': int(s.get('until', 0)) if s.get('until', 0) > now else 0,
                'back': max(1, round((back - now) / 60)) if back else 0,
                'clips': {k: {**(s.get(k) or {}), 'title': t, 'has': self.file(k).exists()} for k, t in KINDS.items()}}

    def upload(self, kind: str, data: bytes) -> None:
        v = video(data)
        f = self.file(kind)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        s = self.get()
        self.put(**{kind: {**v, 'frame': 0.0, 'ver': int(time.time())}, 'set': '' if s.get('set') == kind else s.get('set') or ''})

    def frame(self, kind: str, sec: float) -> None:
        """Кадр, который виден там, где ролик не проигрывается."""
        c = self.get().get(kind)
        if not c or not 0 <= sec <= c['sec']:
            raise ValueError('Такого кадра в ролике нет')
        s = self.get()
        self.put(**{kind: {**c, 'frame': round(sec, 2)}, 'set': '' if s.get('set') == kind else s.get('set') or ''})

    # ── что сейчас ──
    def trouble(self, profs: list[dict] | None = None) -> list[str]:
        """Что не работает: в этих группах, а без них — в группах администраторов."""
        from .notify import background
        out, admins = [], {'', *map(str, self.p.access.admins)}
        back = set() if profs is not None else set().union(*[background(self.store, a) for a in self.p.access.admins])
        for p in self.p.profiles() if profs is None else profs:
            if profs is None and (str(p.get('created_by') or '') not in admins or p['id'] in back):
                continue
            if self.p.get(f'ap:pdown:{p["id"]}').get('told'):
                out.append(f'панель «{p["name"]}»')
            names = {x.get('name') or u for u, x in self.p.get(f'ap:linktold:{p["id"]}').items()}
            # заглушённые в мониторинге тоже: аватарка — тот же светофор, что и цвет панели управления
            names |= {st.get('name') or st.get('addr') or '' for st in self.store.mon_all(f'{p["id"]}:').values()
                      if st.get('status') in DOWN and st.get('kind', 'node') == 'node'}
            out += sorted(names)
        return out

    async def show(self, kind: str) -> None:
        """Поставить ролик. Ошибка Telegram — наружу."""
        from aiogram.methods import SetMyProfilePhoto
        from aiogram.types import FSInputFile, InputProfilePhotoAnimated
        c = self.get().get(kind) or {}
        await self.p.bot(SetMyProfilePhoto(photo=InputProfilePhotoAnimated(animation=FSInputFile(self.file(kind)), main_frame_timestamp=float(c.get('frame') or 0))),
                         request_timeout=60)
        self.put(set=kind, at=int(time.time()), err='', until=0)

    async def recheck(self) -> None:
        """Человек сам убрал группу в фон или вернул: выжидать спокойные минуты незачем."""
        self.put(good=1)
        await self.tick()

    async def tick(self, now: float | None = None) -> None:
        now = now if now is not None else time.time()
        s = self.get()
        if not s.get('on') or self.lock or self.p.bot is None or now < s.get('until', 0):
            return
        bad = bool(self.trouble())
        if bad and s.get('good'):
            s = self.put(good=0)
        elif not bad and not s.get('good'):
            s = self.put(good=int(now))
        want = 'alert' if bad else 'ok'
        if s.get('set') == want or not self.file(want).exists() or s.get('set') and now - s.get('at', 0) < GAP:
            return
        if want == 'ok' and s.get('set') == 'alert' and now - s['good'] < CALM:
            return
        self.lock = True
        try:
            await self.show(want)
        except Exception as e:  # noqa: BLE001 — аватарка не должна мешать остальному
            wait = max(600, int(getattr(e, 'retry_after', 0) or 0) + 5)      # Telegram просит подождать — ждём
            log.info('avatar %s: %s', want, e)
            self.put(err=str(e)[:200], until=int(now) + wait)
        finally:
            self.lock = False
