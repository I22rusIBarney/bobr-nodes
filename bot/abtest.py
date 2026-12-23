"""Сравнение двух групп нод: чьи настройки блокируют реже. Человек ставит на часть нод одни настройки, на часть —
другие и называет их; бот с этого дня считает, сколько ноды проработали под проверкой и сколько раз их заблокировали.

Запись — store `ab:{pid}`: {start, days, a, b: {name, addrs: [адрес]}, told, end}.
"""
from __future__ import annotations

import html
import json
import math

from . import blockstats as bs, engine

DAY = 86400
DAYS = (7, 14, 30)
SURE_MIN = 3          # меньше трёх блокировок на двоих — о разнице говорить рано


def load(store, pid: int) -> dict | None:
    try:
        return json.loads(store.get(f'ab:{pid}') or 'null')
    except ValueError:
        return None


def save(store, pid: int, t: dict | None) -> None:
    store.set(f'ab:{pid}', json.dumps(t, ensure_ascii=False) if t else '')


def clean(raw: dict, known: set[str], now: float) -> dict:
    """Новое сравнение; ValueError — почему нельзя."""
    out = {'start': int(now)}
    try:
        out['days'] = int(raw.get('days') or 14)
    except (TypeError, ValueError):
        out['days'] = 0
    if out['days'] not in DAYS:
        raise ValueError('Срок — 7, 14 или 30 дней')
    for k, d in (('a', 'Первые'), ('b', 'Вторые')):
        g = raw.get(k) if isinstance(raw.get(k), dict) else {}
        addrs = [a for a in dict.fromkeys(str(x) for x in g.get('addrs') or [] if isinstance(x, str)) if a in known]
        if not addrs:
            raise ValueError('Отметьте ноды в обеих группах')
        out[k] = {'name': str(g.get('name') or '').strip()[:40] or d, 'addrs': addrs}
    if set(out['a']['addrs']) & set(out['b']['addrs']):
        raise ValueError('Одна и та же нода отмечена в обеих группах')
    if out['a']['name'].casefold() == out['b']['name'].casefold():
        raise ValueError('Назовите группы по-разному')
    return out


def side(addrs: list[str], watched: list[dict], eps: list[dict], start: float, now: float) -> dict:
    s = set(addrs)
    days = sum(max(0.0, min(w['last'], now) - max(w['start'], start)) for w in watched if w['addr'] in s) / DAY
    bans = [e for e in eps if e.get('addr') in s and e['start'] >= start and not e.get('mass') and not e['blip']]
    k, m = len(bans), days * DAY / bs.MONTH
    return {'nodes': len(s), 'seen': len({w['addr'] for w in watched if w['addr'] in s}), 'days': round(days, 1), 'bans': k,
            'hit': len({e['addr'] for e in bans}), 'rate': round(k / m, 1) if m >= .2 else None, '_m': m}


def result(store, pid: int, t: dict, now: float) -> dict:
    """{a, b, better: 'a'|'b'|'', sure, text, left} — text говорит, можно ли уже верить разнице."""
    now = min(now, t.get('end') or now)
    start = t['start']
    watched = store.watched(pid, start)
    eps = bs.episodes([b for b in store.blocks(start, [pid]) if b['start'] <= now])
    bs.mark_mass(eps)
    for e in eps:
        e['blip'] = not e.get('mass') and bs.is_blip(e)
    a, b = (side(t[k]['addrs'], watched, eps, start, now) for k in 'ab')
    ma, mb = a.pop('_m'), b.pop('_m')
    left = max(0, math.ceil((start + t['days'] * DAY - now) / DAY))
    out = {'a': a, 'b': b, 'better': '', 'sure': False, 'left': left}
    if not a['days'] or not b['days']:
        out['text'] = 'Данных пока нет: ноды ещё не попали в проверки из России.' if not a['days'] and not b['days'] else 'У одной из групп нет проверок из России — сравнить не с чем.'
        return out
    n = a['bans'] + b['bans']
    if not n:
        out['text'] = 'Блокировок не было ни у кого, разницы пока не видно.'
        return out
    lo, hi = ('a', 'b') if a['bans'] / ma < b['bans'] / mb else ('b', 'a')
    x, y = (out[hi], ma if hi == 'a' else mb), (out[lo], ma if lo == 'a' else mb)
    p = bs.more_often(x[0]['bans'], x[1], y[0]['bans'], y[1])
    if n >= SURE_MIN and p <= bs.P_SURE:
        out.update(better=lo, sure=True, text=f'«{t[lo]["name"]}» блокируют реже. Вероятность, что это случайность, — около {max(1, round(p * 100))} %.')
    else:
        out['text'] = 'Разница пока может быть случайной: ' + ('блокировок слишком мало.' if n < SURE_MIN else 'для уверенного вывода нужно больше нод или времени.')
    return out


def report(t: dict, r: dict, group: str) -> str:
    rows = [f'<b>{html.escape(t[k]["name"])}</b>: блокировок {r[k]["bans"]}, нод {r[k]["nodes"]}' for k in 'ab']
    return f'⚖️ <b>Сравнение настроек</b> · {html.escape(group)}\nПрошло {engine.days_ru(t["days"])}\n' + '\n'.join(rows) + '\n\n' + html.escape(r['text'])


async def tick(store, notify, prof: dict, now: float, markup=None) -> None:
    t = load(store, prof['id'])
    if not t or t.get('told') or now < t['start'] + t['days'] * DAY:
        return
    t.update(told=int(now), end=int(now))
    r = result(store, prof['id'], t, now)
    save(store, prof['id'], t)
    await notify.emit('stats.compare', report(t, r, prof.get('name', '')), prof, markup)
