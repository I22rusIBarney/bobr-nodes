"""Хостеры, которыми бот управляет по их API, кроме Bobr Cloud. id сервера в интерфейсе — с приставкой хостера."""
from __future__ import annotations

from . import services as svc
from .luxhost import Lux
from .turtle import Turtle

ALL = (Lux, Turtle)


def split(sid) -> tuple[type[Lux], str]:
    """«tg-…» → (Turtle, id у хостера). Без приставки — LuxHost: так записано в старых задачах."""
    sid = str(sid)
    h = next((h for h in ALL if sid.startswith(h.PRE)), None)
    return (h, sid[len(h.PRE):]) if h else (Lux, sid)


def known(sid) -> bool:
    return str(sid).startswith(tuple(h.PRE for h in ALL))


def by_code(code) -> type[Lux]:
    """Хостер по коду из интерфейса: lux | tg."""
    return next((h for h in ALL if h.PRE == f'{code}-'), Lux)


def key(store, who: str, h: type[Lux]) -> str:
    return svc.lux_key(store, who, h.KEY)


def share_key(h: type[Lux], who) -> str:
    return f'{h.KEY}_share:{who}'


def shared(store, who: str, h: type[Lux]) -> bool:
    """Хозяин ключа сам открыл свой счёт администратору бота."""
    return bool(who) and store.get(share_key(h, who)) == '1' and bool(key(store, who, h))


def mine(store, who: str) -> list[type[Lux]]:
    """Подключённые хостеры."""
    return [h for h in ALL if key(store, who, h)]


def client(store, who: str, sid) -> tuple[Lux, str]:
    h, raw = split(sid)
    return h(key(store, who, h)), raw
