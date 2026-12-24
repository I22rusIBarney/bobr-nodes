"""Окупаемость нод: сколько стоит, сколько людей держит, кто простаивает, кто перегружен и когда не хватит места.

Онлайн и трафик копятся при каждом опросе панели (раз в три минуты) по дням. Цены — из Bobr Cloud и LuxHost; для
остальных серверов цену в месяц вводит человек. Чего бот не знает, то и не считает: «нет цены» — не ноль."""
from __future__ import annotations

import datetime as dt
import json

KEEP = 30                 # дней истории
MIN_DAYS = 3              # меньше наблюдений — вывода о простое нет
IDLE_PEAK = 3             # больше стольких человек сразу не бывало — нода простаивает
IDLE_SHARE = .1           # или меньше десятой доли от средней ноды группы
FULL = .9                 # пик от такой доли предела — нода заполнена
TREND_DAYS = 7            # прогноз — от стольких дней


def day(now: float) -> str:
    return dt.datetime.fromtimestamp(now, dt.timezone.utc).strftime('%Y-%m-%d')


def remember(mem: dict, nodes: list[dict], now: float) -> dict:
    """Замер в историю: {uuid: {d: {день: [пик, сумма, замеров, байт]}, c: счётчик трафика}} и '' — вся группа сразу."""
    keep = {day(now - i * 86400) for i in range(KEEP)}
    out, today, total, seen = {}, day(now), 0, False
    for n in nodes:
        if not isinstance(n, dict) or not n.get('uuid'):
            continue
        x = mem.get(n['uuid']) or {}
        d = {k: v for k, v in (x.get('d') or {}).items() if k in keep}
        used, was = n.get('trafficUsedBytes'), x.get('c')
        used = int(used) if isinstance(used, (int, float)) else None
        if not n.get('isDisabled') and isinstance(n.get('usersOnline'), int):
            cur = d.setdefault(today, [0, 0, 0, 0])
            cur[0], cur[1], cur[2] = max(cur[0], n['usersOnline']), cur[1] + n['usersOnline'], cur[2] + 1
            if used is not None and was is not None:
                cur[3] += used - was if used >= was else used     # счётчик сбросили — считаем с нуля
            total, seen = total + n['usersOnline'], True
        out[n['uuid']] = {'d': d, 'c': used if used is not None else was}
    g = {k: v for k, v in ((mem.get('') or {}).get('d') or {}).items() if k in keep}
    if seen:
        cur = g.setdefault(today, [0, 0, 0, 0])
        cur[0], cur[1], cur[2] = max(cur[0], total), cur[1] + total, cur[2] + 1
    return {**out, '': {'d': g}}


def week(x: dict | None, now: float, days: int = 7) -> dict:
    """Пик, средний онлайн и трафик за последние дни."""
    d = (x or {}).get('d') or {}
    rows = [d[k] for k in (day(now - i * 86400) for i in range(days)) if k in d]
    n = sum(r[2] for r in rows)
    return {'days': len(rows), 'peak': max((r[0] for r in rows), default=None), 'avg': round(sum(r[1] for r in rows) / n, 1) if n else None,
            'bytes': sum(r[3] for r in rows)}


def trend(x: dict | None, now: float) -> tuple[float, float] | None:
    """(пик сейчас по линии, прирост в день) по дневным пикам; сегодняшний неполный день не в счёт. None — дней мало."""
    d = (x or {}).get('d') or {}
    pts = [(-i, d[k][0]) for i in range(1, 22) if (k := day(now - i * 86400)) in d]
    if len(pts) < TREND_DAYS:
        return None
    mx, my = sum(a for a, _ in pts) / len(pts), sum(b for _, b in pts) / len(pts)
    var = sum((a - mx) ** 2 for a, _ in pts)
    k = sum((a - mx) * (b - my) for a, b in pts) / var if var else 0
    return my - k * mx, k


def month_kop(srv: dict) -> int | None:
    """Цена сервера в копейках за 30 дней; валюта не рубли или цена неизвестна — None."""
    if srv.get('src') != 'lux':
        return int(srv.get('price_kop') or 0) or None
    if (srv.get('currency') or '').upper() not in ('RUB', 'RUR') or not srv.get('price'):
        return None
    n, _, unit = str(srv.get('period') or '1 month').partition(' ')
    days = {'d': 1, 'w': 7, 'm': 30, 'y': 365}.get(unit[:1].lower())
    return round(srv['price'] / (max(1, int(n) if n.isdigit() else 1) * days) * 30) if days else None


def view(nodes: list[dict], mem: dict, prices: dict, manual: dict, cap: int, clients: int | None, income: float, now: float) -> dict:
    """prices — {uuid: копеек в месяц} из кабинетов, manual — {uuid: рублей в месяц} вручную (главнее)."""
    rows = []
    on = [n for n in nodes if isinstance(n, dict) and n.get('uuid')]
    stats = {n['uuid']: week(mem.get(n['uuid']), now) for n in on}
    peaks = [s['peak'] for n in on if not n.get('isDisabled') and (s := stats[n['uuid']])['peak'] is not None]
    mean = sum(peaks) / len(peaks) if peaks else 0
    for n in on:
        s, u = stats[n['uuid']], n['uuid']
        kop = round(manual[u] * 100) if manual.get(u) is not None else prices.get(u)
        off = bool(n.get('isDisabled'))
        full = bool(cap and s['peak'] is not None and s['peak'] >= FULL * cap)
        idle = not off and s['days'] >= MIN_DAYS and s['peak'] is not None and (s['peak'] <= IDLE_PEAK or s['peak'] < IDLE_SHARE * mean)
        rows.append({'uuid': u, 'name': n.get('name') or n.get('address') or '', 'country': n.get('countryCode') or '', 'disabled': off,
                     'kop': kop, 'manual': u in manual, **s,
                     'per': round(kop / s['peak']) if kop and s['peak'] else None,
                     'mark': 'off' if off and kop else 'full' if full else 'idle' if idle else ''})
    order = {'idle': 0, 'off': 0, 'full': 1, '': 2}
    rows.sort(key=lambda r: (order[r['mark']], -(r['per'] or 0), r['name']))
    kop = sum(r['kop'] or 0 for r in rows)
    waste = sum(r['kop'] or 0 for r in rows if r['mark'] in ('idle', 'off'))
    live = [r for r in rows if not r['disabled']]
    out = {'rows': rows, 'kop': kop, 'waste': waste, 'unknown': sum(1 for r in rows if r['kop'] is None and not r['disabled']),
           'clients': clients, 'per_client': round(kop / clients) if clients and kop else None, 'income': income,
           'profit': round(income * 100 * clients - kop) if income and clients else None, 'cap': cap, 'room': None}
    t = trend(mem.get(''), now)
    if cap and live:
        top = cap * len(live)
        out['room'] = {'top': top, 'peak': week(mem.get(''), now)['peak'], 'days': None, 'grow': None}
        if t:
            cur, k = t
            out['room']['grow'] = round(k * 7, 1)
            if k > .05 * max(cur, 1) / 7:       # растёт хотя бы на 5% в неделю
                out['room']['days'] = max(0, round((FULL * top - cur) / k))
    return out


def clean_cost(raw) -> float | None:
    """Цена в рублях в месяц; пусто — убрать свою цену."""
    if raw in (None, ''):
        return None
    try:
        v = float(str(raw).replace(',', '.').replace(' ', ''))
    except ValueError:
        raise ValueError('Цена — число в рублях') from None
    if not 0 <= v <= 1_000_000:
        raise ValueError('Цена: от 0 до 1 000 000 ₽ в месяц')
    return v


def load(store, key: str) -> dict:
    try:
        v = json.loads(store.get(key) or '{}')
    except ValueError:
        v = {}
    return v if isinstance(v, dict) else {}


def match(nodes: list[dict], servers: list[dict], dns: dict) -> dict:
    """{uuid ноды: копеек в месяц} — по IP сервера, домену или A-записи адреса ноды."""
    by = {}
    for s in servers:
        kop = month_kop(s)
        if kop:
            for a in {s.get('ip'), s.get('domain'), *(s.get('ips') or []), *(s.get('addrs') or [])} - {None, ''}:
                by[str(a).lower()] = kop
    out = {}
    for n in nodes:
        a = str(n.get('address') or '').lower()
        hit = by.get(a) or next((by[ip] for ip in dns.get(n.get('address') or '') or () if ip in by), None)
        if hit and n.get('uuid'):
            out[n['uuid']] = hit
    return out
