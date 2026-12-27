"""Кэш ответов панели: ноды, профили, хосты по каждой группе.

Фоновые опросы (монитор, автопилот) кладут сюда то, что уже скачали, а веб-апп берёт отсюда, вместо того чтобы
ждать панель при каждом открытии страницы. Данные моложе FRESH отдаются как есть; постарше (до STALE) — тоже
отдаются сразу, но в фоне запрашиваются свежие. Старше STALE или кэша нет — ждём панель.
После любого изменения группы через веб-апп и после завершения задачи кэш группы сбрасывается.
"""
from __future__ import annotations

import asyncio
import logging
import time

from . import engine

log = logging.getLogger(__name__)

FRESH = 30         # секунд: моложе — не идём в панель вовсе
STALE = 10 * 60    # секунд: старше — не показываем, ждём панель
HOT = 6 * 3600     # для экранов, которые сами тут же перезапрашивают свежее: показать прежнее лучше, чем пустоту
JUST = 3           # для тех же экранов свежее — только что скачанное: в самой панели могли что-то поменять минуту назад
WARM_EVERY = 300   # заранее греем не чаще: панель не отвечает — не долбим её на каждое открытие

PATHS = {'nodes': '/api/nodes', 'profiles': '/api/config-profiles', 'hosts': '/api/hosts', 'squads': '/api/internal-squads'}
KINDS = (*PATHS, 'templates')   # templates — Xray-шаблоны с содержимым: список и каждый шаблон отдельно


class Snap(engine.Panel):
    """Панель «только для чтения» поверх кэша: отдаёт уже скачанное, в сеть не ходит."""

    def __init__(self, data: dict) -> None:
        self.data = data

    def call(self, method, path, body=None):
        what = next((k for k, v in PATHS.items() if v == path), None)
        if method != 'GET' or what not in self.data:
            raise engine.StepError(f'нет в кэше: {method} {path}')
        return self.data[what]

    def templates(self) -> list[dict]:
        return self.data['templates']


class PanelCache:
    def __init__(self) -> None:
        self._data: dict[tuple[int, str, str], tuple[float, object]] = {}
        self._inflight: dict[tuple[int, str, str], asyncio.Task] = {}
        self._gen: dict[int, int] = {}       # группа → сколько раз сбрасывали: ответ, запрошенный до сброса, в кэш не кладём
        self._warmed: dict[tuple, float] = {}

    @staticmethod
    def _key(prof: dict, what: str) -> tuple[int, str, str]:
        # адрес панели в ключе: сменили панель у группы — старые данные не подхватятся
        return int(prof['id']), str(prof.get('panel_url') or '').rstrip('/'), what

    @staticmethod
    def panel(prof: dict) -> engine.Panel:
        return engine.Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers'))

    def put(self, prof: dict, what: str, data) -> None:
        """Положить то, что уже скачано из панели (фоновые опросы)."""
        self._data[self._key(prof, what)] = (time.time(), data)

    def age(self, prof: dict, what: str) -> float | None:
        hit = self._data.get(self._key(prof, what))
        return None if hit is None else time.time() - hit[0]

    def peek(self, prof: dict, what: str):
        """Что уже есть в кэше (любой свежести), без похода в панель; None — ничего нет."""
        hit = self._data.get(self._key(prof, what))
        return hit[1] if hit else None

    def drop(self, pid: int) -> None:
        """Сбросить кэш группы: что-то в панели поменялось."""
        pid = int(pid)
        self._gen[pid] = self._gen.get(pid, 0) + 1
        for k in [k for k in self._inflight if k[0] == pid]:
            self._inflight.pop(k, None)      # начат до правки — следующий спросит заново
        for k in [k for k in self._data if k[0] == pid]:
            self._data.pop(k, None)

    def _fetch(self, prof: dict, what: str) -> asyncio.Task:
        """Один поход в панель на ключ, даже если страницу открыли несколько раз подряд."""
        key = self._key(prof, what)
        t = self._inflight.get(key)
        if t is None or t.done():
            gen = self._gen.get(key[0], 0)

            async def run():
                try:
                    pl = self.panel(prof)
                    data = await (asyncio.to_thread(pl.templates) if what == 'templates' else asyncio.to_thread(pl.call, 'GET', PATHS[what]))
                    if self._gen.get(key[0], 0) == gen:
                        self._data[key] = (time.time(), data)
                    return data
                finally:
                    if self._inflight.get(key) is asyncio.current_task():
                        self._inflight.pop(key, None)
            t = self._inflight[key] = asyncio.ensure_future(run())
            t.add_done_callback(lambda f: f.cancelled() or f.exception())  # ошибка фонового обновления — не в лог asyncio
        return t

    def touch(self, prof: dict, what: str) -> None:
        """Попросить свежее в фоне — но не чаще WARM_EVERY: панель может и молчать."""
        key, now = self._key(prof, what), time.time()
        if now - self._warmed.get(key, 0) > WARM_EVERY:
            self._warmed[key] = now
            self._fetch(prof, what)

    def warm(self, prof: dict, force: bool = False) -> None:
        """Скачать в фоне то, чего нет или что устарело, — пока человек дойдёт до экрана, всё готово."""
        now = time.time()
        for what in KINDS:
            key, age = self._key(prof, what), self.age(prof, what)
            if (age is None or age > STALE) and (force or now - self._warmed.get(key, 0) > WARM_EVERY):
                self._warmed[key] = now
                self._fetch(prof, what)

    async def snap(self, prof: dict, *what: str, fresh: bool = False) -> tuple[Snap, bool]:
        """(панель поверх кэша с нужными данными, устарело ли). Экран показывает её сразу и сам спрашивает свежее."""
        res = await asyncio.gather(*(self.get(prof, w, not fresh, HOT, 0 if fresh else JUST) for w in what))
        return Snap({w: d for w, (d, _) in zip(what, res)}), any(st for _, st in res)

    async def get(self, prof: dict, what: str, stale_ok: bool = True, max_age: float = STALE, fresh_for: float = FRESH) -> tuple[object, bool]:
        """(данные, устарели ли). stale_ok: устаревшие отдаются сразу, а свежие уже запрошены в фоне;
        иначе ждём свежие (или уже идущий за ними запрос)."""
        hit = self._data.get(self._key(prof, what))
        age = None if hit is None else time.time() - hit[0]
        if age is not None and age < fresh_for:
            return hit[1], False
        if stale_ok and age is not None and age < max_age:
            self._fetch(prof, what)
            return hit[1], True
        return await asyncio.shield(self._fetch(prof, what)), False


CACHE = PanelCache()
