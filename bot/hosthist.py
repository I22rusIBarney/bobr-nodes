"""Как хосты проходили из России: по часам за неделю — для полоски за сутки и процента доступности.

{хост: [[номер часа, ответов чекеров, из них неудач, сумма задержек мс, сколько их], …]}. Пишем только плановые проверки."""
from __future__ import annotations

KEEP = 7 * 24


def add(hist: dict, uuid: str, v: dict, now: float) -> None:
    """v — итог проверки: data (сколько чекеров ответили), fail, by {чекер: [прошло, всего, мс]}."""
    if not v.get('data'):
        return
    h, rows = int(now // 3600), hist.setdefault(uuid, [])
    if not rows or rows[-1][0] != h:
        rows.append([h, 0, 0, 0, 0])
    x, ms = rows[-1], [r[2] for r in (v.get('by') or {}).values() if r and r[2]]
    x[1] += v['data']
    x[2] += v['fail']
    if ms:
        x[3] += min(ms)
        x[4] += 1
    hist[uuid] = [r for r in rows if h - KEEP < r[0] <= h]


def state(x: list) -> str:
    return 'o' if not x[2] else 'b' if x[2] * 2 > x[1] else 'w'


def view(rows: list | None, now: float) -> dict | None:
    """{day: 24 знака от давних к свежим (o — проходил, w — у части чекеров, b — нет, - — не проверяли), pct: сколько процентов проверок прошло за час, ms: задержка по часам, week: % за неделю}."""
    if not rows:
        return None
    h, got = int(now // 3600), {x[0]: x for x in rows}
    day = [got.get(k) for k in range(h - 23, h + 1)]
    week = [x for x in rows if h - KEEP < x[0] <= h]
    total = sum(x[1] for x in week)
    return {'day': ''.join(state(x) if x else '-' for x in day), 'pct': [round(100 * (x[1] - x[2]) / x[1]) if x and x[1] else None for x in day],
            'ms': [round(x[3] / x[4]) if x and x[4] else None for x in day],
            'week': round(100 * (total - sum(x[2] for x in week)) / total, 1) if total else None, 'hours': len(week)}
