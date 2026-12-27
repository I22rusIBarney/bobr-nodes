"""Карточки с оборотом: коротко — главное, а подробности открываются кнопкой в том же сообщении и так же закрываются.
Обе стороны хранятся готовыми, поэтому и через неделю видно то, о чём было сообщение, а не то, что сейчас."""
from __future__ import annotations

import json
import secrets

KEEP = 400


def button(text: str, *, data: str = '', url: str | None = '', style: str | None = None):
    """Кнопка: data — действие, url — экран приложения. Нет ни того ни другого — None (ряд соберёт без неё)."""
    from aiogram.types import InlineKeyboardButton, WebAppInfo
    if data:
        return InlineKeyboardButton(text=text, callback_data=data, style=style)
    return InlineKeyboardButton(text=text, web_app=WebAppInfo(url=url), style=style) if url else None


def rows(*lines):
    """Клавиатура из рядов; пустые кнопки и ряды пропускаем. Нет ни одной — None."""
    from aiogram.types import InlineKeyboardMarkup
    out = [r for line in lines if (r := [b for b in line if b])]
    return InlineKeyboardMarkup(inline_keyboard=out) if out else None


def flip(tok: str, label: str):
    return button(label, data=f'cd:b:{tok}')


def token() -> str:
    return secrets.token_hex(5)


def save(store, tok: str, front: str, back: str, markup, *, pid: int | None = None, uid: int | None = None, extra=()) -> None:
    """pid — чья группа, uid — чьё личное (сводка): при нажатии права проверяются заново. extra — ряды кнопок на обороте."""
    dump = lambda m: m.model_dump(exclude_none=True, mode='json') if m else None  # noqa: E731
    store.set(f'card:{tok}', json.dumps({'f': front, 'b': back, 'mf': dump(markup), 'mb': dump(rows(*extra, [button('⬅️ Назад', data=f'cd:f:{tok}')])),
                                         'pid': pid, 'uid': uid}, ensure_ascii=False))
    toks = json.loads(store.get('cards') or '[]') + [tok]
    for old in toks[:-KEEP]:
        store.unset(f'card:{old}')
    store.set('cards', json.dumps(toks[-KEEP:]))


def side(store, tok: str, back: bool):
    """(текст, клавиатура, карточка) или None — карточка слишком старая."""
    from aiogram.types import InlineKeyboardMarkup
    raw = store.get(f'card:{tok}')
    if not raw:
        return None
    c = json.loads(raw)
    m = c['mb' if back else 'mf']
    return c['b' if back else 'f'], InlineKeyboardMarkup.model_validate(m) if m else None, c


def plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n))
    return one if n % 10 == 1 and n % 100 != 11 else few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many


def num(n: int) -> str:
    """1798 → «1 798» (неразрывный пробел: число не рвётся на две строки)."""
    return f'{int(n):,}'.replace(',', '\u00a0')
