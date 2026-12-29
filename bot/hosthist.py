"""Как хосты проходили из России: по часам за неделю — для графика за сутки по каждому чекеру и процента доступности.

{хост: [[номер часа, ответов чекеров, из них неудач, сумма задержек мс, сколько их, {чекер: [проверок, неудач]}], …]}
Разбивка по чекерам — за последние сутки с небольшим, дальше только итог. Пишем только плановые проверки."""
from __future__ import annotations

KEEP, LANES = 7 * 24, 26


def add(hist: dict, uuid: str, v: dict, now: float) -> None:
    """v — итог проверки: data (сколько чекеров ответили), fail, by {чекер: [прошло, всего, мс]}."""
    if not v.get('data'):
        return
    h, rows = int(now // 3600), hist.setdefault(uuid, [])
    if not rows or rows[-1][0] != h:
        rows.append([h, 0, 0, 0, 0, {}])
    x, by = rows[-1], v.get('by') or {}
    ms = [r[2] for r in by.values() if r and r[2]]
    x[1] += v['data']
    x[2] += v['fail']
    if ms:
        x[3] += min(ms)
        x[4] += 1
    if len(x) > 5:            # час, начатый прежней версией, разбивки не получит
        for cid, r in by.items():
            c = x[5].setdefault(str(cid), [0, 0])
            c[0] += 1
            c[1] += not r[0]
    hist[uuid] = [r if r[0] > h - LANES else r[:5] for r in rows if h - KEEP < r[0] <= h]


def _cell(x: list | None, cid: str) -> int | None:
    """Сколько процентов проверок прошло у этого чекера за час; None — не проверял или уже не узнать."""
    if not x or not x[1]:
        return None
    if len(x) > 5:
        c = x[5].get(cid)
        return round(100 * (c[0] - c[1]) / c[0]) if c and c[0] else None
    return 100 if not x[2] else 0 if x[2] == x[1] else None


def view(rows: list | None, now: float, cids=()) -> dict | None:
    """{by: {чекер: 24 часа от давних к свежим, % прошедших}, week: % за неделю, hours: за сколько часов он посчитан}."""
    if not rows:
        return None
    h, got = int(now // 3600), {x[0]: x for x in rows}
    week = [x for x in rows if h - KEEP < x[0] <= h]
    total = sum(x[1] for x in week)
    return {'by': {str(c): [_cell(got.get(k), str(c)) for k in range(h - 23, h + 1)] for c in cids},
            'week': round(100 * (total - sum(x[2] for x in week)) / total, 1) if total else None, 'hours': len(week)}
