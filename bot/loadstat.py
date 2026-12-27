"""Нагрузка ноды за две недели по часам и что из неё видно: когда упирается, при каком онлайне, когда кончится диск.

Час — {h: номер часа, c|m|o: [замеров, сумма, максимум] процессора, памяти и онлайна, d: диск}. Копится при опросе панели.
Выводы — только когда данных хватает: на паре часов «пик» и «предел людей» ничего не значат."""
from __future__ import annotations

KEEP = 14 * 24
LIM = {'cpu': 85, 'mem': 90, 'disk': 90}      # те же пределы, что у предупреждений (autopilot.HIGH)
KEYS = {'cpu': 'c', 'mem': 'm', 'online': 'o'}
NAME = {'cpu': 'Процессор', 'mem': 'Память', 'disk': 'Диск'}
MIN_HOURS = 12            # меньше часов наблюдений — связь с онлайном не считаем
MIN_SPREAD = 8            # онлайн почти не менялся — тоже
DISK_DAYS = 3


def add(hours: list | None, s: dict, now: float) -> list[dict]:
    """Замер {cpu, mem, online, disk} — в свой час."""
    h = int(now // 3600)
    out = [x for x in hours or [] if isinstance(x, dict) and h - KEEP < x.get('h', 0) <= h]
    if not out or out[-1]['h'] != h:
        out.append({'h': h})
    x = out[-1] = dict(out[-1])
    for k, f in KEYS.items():
        v = s.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            n, tot, top = x.get(f) or [0, 0, 0]
            x[f] = [n + 1, round(tot + v, 1), max(top, v)]
    if s.get('disk') is not None:
        x['d'] = s['disk']
    return out


def seed(hist: list | None) -> list[dict]:
    """Первые часы — из истории за сутки, которую бот уже накопил."""
    out: list[dict] = []
    for p in sorted((p for p in hist or [] if isinstance(p, dict) and p.get('t')), key=lambda p: p['t']):
        out = add(out, p, p['t'])
    return out


def avg(x: dict, k: str) -> float | None:
    v = x.get(KEYS[k])
    return v[1] / v[0] if v and v[0] else None


def span(on: list[int]) -> tuple[int, int] | None:
    """Самый длинный промежуток часов суток подряд (через полночь тоже): (с, до). Круглые сутки — None."""
    s = set(on)
    if not s or len(s) >= 22:
        return None
    best = (0, 0)
    for a in s:
        if (a - 1) % 24 in s:
            continue
        n = 0
        while (a + n) % 24 in s:
            n += 1
        best = max(best, (n, a))
    return best[1], (best[1] + best[0]) % 24


def fit(pts: list[tuple[float, float]]) -> tuple[float, float, float] | None:
    """Прямая y = a·x + b и корреляция r. x не менялся — None."""
    n = len(pts)
    if n < 2:
        return None
    mx, my = sum(x for x, _ in pts) / n, sum(y for _, y in pts) / n
    sxx, syy = sum((x - mx) ** 2 for x, _ in pts), sum((y - my) ** 2 for _, y in pts)
    sxy = sum((x - mx) * (y - my) for x, y in pts)
    if not sxx:
        return None
    return sxy / sxx, my - sxy / sxx * mx, sxy / (sxx * syy) ** .5 if syy else 0.0


def levels(pts: list[tuple[float, float]]) -> list[dict]:
    """Средняя нагрузка при разном онлайне: до пяти ступеней по 5, 10, 20, 50… человек."""
    top = max((x for x, _ in pts), default=0)
    step = next((s for s in (5, 10, 20, 50, 100, 200, 500) if top / s <= 5), 1000)
    box: dict[int, list[float]] = {}
    for x, y in pts:
        box.setdefault(min(int(x // step), 4), []).append(y)
    return [{'from': i * step, 'to': (i + 1) * step - 1, 'avg': round(sum(v) / len(v)), 'hours': len(v)} for i, v in sorted(box.items())]


def _ru(n: int, one: str, few: str, many: str) -> str:
    return f'{n} ' + (one if n % 10 == 1 and n % 100 != 11 else few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many)


def notes(k: str, hours: list[dict], tz: int) -> list[dict]:
    """Выводы по одной строке нагрузки: [{t: заголовок, s: пояснение, tone}]. tz — смещение часов человека в минутах."""
    out, lim, week = [], LIM[k], hours[-7 * 24:]
    if k == 'disk':
        pts = [(x['h'] / 24, x['d']) for x in hours if x.get('d') is not None]
        if len(pts) < 2 or pts[-1][0] - pts[0][0] < DISK_DAYS:
            return [{'t': 'Прогноз появится через несколько дней', 's': 'Бот начал запоминать, как заполняется диск. Нужно хотя бы три дня.', 'tone': ''}]
        a, _, _ = fit(pts)
        if a >= .2 and pts[-1][1] < 97:
            days = max(1, int((97 - pts[-1][1]) / a))
            return [{'t': 'Кончится примерно через ' + _ru(days, 'день', 'дня', 'дней') if days <= 90 else 'Места хватит надолго',
                     's': f'Прибавляет около {a:.1f}% в день'.replace('.', ',') + '.', 'tone': 'bad' if days <= 7 else 'warn' if days <= 30 else 'ok'}]
        return [{'t': 'Почти не растёт' if a > -.2 else 'Место освобождается', 's': f'За {_ru(int(pts[-1][0] - pts[0][0]), "день", "дня", "дней")} заметной прибавки нет.', 'tone': 'ok'}]

    f = KEYS[k]
    seen = [x for x in week if x.get(f)]
    if len(seen) < 3:
        return [{'t': 'Пока мало данных', 's': 'Бот копит замеры раз в три минуты — загляните через несколько часов.', 'tone': ''}]
    over = [x for x in seen if x[f][2] >= lim]
    if over:
        loc = lambda x: (x['h'] * 60 + tz) // 60 % 24  # noqa: E731
        cnt: dict[int, list[int]] = {}
        for x in seen:
            c = cnt.setdefault(loc(x), [0, 0])
            c[0] += 1
            c[1] += x[f][2] >= lim
        top = max(b / a for a, b in cnt.values())
        when = span([hh for hh, (a, b) in cnt.items() if b and b / a >= top / 2]) if len(seen) >= 24 else None
        out.append({'t': f'Выше {lim}% — ' + _ru(len(over), 'час', 'часа', 'часов') + f' из {len(seen)}',
                    's': f'Чаще всего с {when[0]}:00 до {when[1]}:00.' if when else 'Почти в любое время суток.' if len(over) > len(seen) / 2 else 'Отдельные всплески.', 'tone': 'bad' if len(over) > len(seen) / 4 else 'warn'})
    else:
        peak = max(seen, key=lambda x: x[f][2])
        out.append({'t': f'До предела не доходила: пик {round(peak[f][2])}%' if k == 'mem' else f'До предела не доходил: пик {round(peak[f][2])}%',
                    's': f'Смотрел {_ru(len(seen), "час", "часа", "часов")} за последнюю неделю.', 'tone': 'ok'})

    pts = [(o, v) for x in hours if (o := avg(x, 'online')) is not None and (v := avg(x, k)) is not None]
    xs = [x for x, _ in pts]
    if len(pts) >= MIN_HOURS and max(xs) - min(xs) >= MIN_SPREAD and (ln := fit(pts)):
        a, b, r = ln
        if r >= .6 and a > 0:
            at, top = (lim - b) / a, max((x.get('o') or [0, 0, 0])[2] for x in hours)
            if 0 < at <= top * 1.1:
                out.append({'t': f'Предел — около {_ru(round(at), "человека", "человек", "человек")}', 's': f'Когда людей больше, доходит до {lim}%. Каждые 10 человек добавляют примерно {max(1, round(a * 10))}%.', 'tone': 'warn'})
            elif at <= 0:
                out.append({'t': 'Не хватает при любом онлайне', 's': 'Даже когда людей мало, нагрузка у предела. Нужен сервер побольше.', 'tone': 'bad'})
            else:
                more = f'до предела хватит примерно на {round(at)}' if at <= top * 3 else 'запас большой'
                out.append({'t': 'Растёт вместе с онлайном', 's': f'Каждые 10 человек добавляют примерно {max(1, round(a * 10))}%. Больше {round(top)} человек пока не было, {more}.', 'tone': 'ok'})
        elif abs(r) < .35:
            mid = sum(y for _, y in pts) / len(pts)
            busy = mid >= lim - 15
            out.append({'t': 'От числа людей почти не зависит', 's': ('Похоже, дело не в онлайне: память занимает сама система или она накапливается со временем. Попробуйте перезагрузку.' if k == 'mem' else
                        'Похоже, процессор занимает не онлайн, а что-то другое на сервере или отдельные большие загрузки.') if busy else f'Держится около {round(mid)}% и при {round(min(xs))}, и при {round(max(xs))} людях.', 'tone': 'warn' if busy else 'ok'})
    elif k == 'mem' or over:
        out.append({'t': 'Сколько людей потянет — пока неизвестно', 's': 'Нужно хотя бы 12 часов замеров с разным онлайном.', 'tone': ''})
    return out


def report(hist: list, hours: list[dict], now_load: dict, tz: int) -> dict:
    """Всё для экрана нагрузки."""
    r1 = lambda v: None if v is None else round(v, 1)  # noqa: E731
    pts = {k: [(o, v) for x in hours if (o := avg(x, 'online')) is not None and (v := avg(x, k)) is not None] for k in ('cpu', 'mem')}
    return {'now': now_load, 'lim': LIM,
            'day': [{'t': p['t'], **{k: p.get(k) for k in ('cpu', 'mem', 'online')}} for p in hist],
            'week': [{'t': x['h'] * 3600, 'cpu': r1(avg(x, 'cpu')), 'mem': r1(avg(x, 'mem')), 'online': r1(avg(x, 'online')), 'disk': x.get('d'),
                      'cpu_max': (x.get('c') or [0, 0, None])[2], 'mem_max': (x.get('m') or [0, 0, None])[2]} for x in hours[-7 * 24:]],
            'notes': {k: notes(k, hours, tz) for k in LIM},
            'levels': {k: levels(v) if len(v) >= MIN_HOURS else [] for k, v in pts.items()}}
