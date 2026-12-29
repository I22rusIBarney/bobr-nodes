"""Обычный онлайн группы по дням недели и часам — и сигнал, когда он заметно другой.

Считаем двумя способами: q — сколько людей онлайн по данным самой панели (каждый один раз), s — сумма по нодам (с балансировщиком
один человек бывает сразу на нескольких). s есть за прошлые дни уже сейчас, q точнее, но копится с нуля — переходим на него через неделю.
Обычное — медиана: тот же день недели и час за прошлые недели, пока их мало — такие же дни (будни, выходные), потом любые."""
from __future__ import annotations

import datetime as dt
import html
import statistics
import time

KEEP = 35 * 24            # часов истории
FOR = 30 * 60             # столько онлайн должен держаться необычным
MIN_USUAL, MIN_DIFF = 20, 10
WEEK_Q = 7 * 24           # столько часов истории нужно q
ON = ['понедельникам', 'вторникам', 'средам', 'четвергам', 'пятницам', 'субботам', 'воскресеньям']
SENS = (0, 25, 35, 50)    # отклонение в процентах, с которого пишем; 0 — не следить


def add(hours: list | None, v: int, now: float) -> list[list]:
    """[[номер часа, сумма, замеров, пик], …]"""
    h = int(now // 3600)
    out = [list(x) for x in hours or [] if isinstance(x, (list, tuple)) and len(x) == 4 and h - KEEP < x[0] <= h]
    if not out or out[-1][0] != h:
        out.append([h, 0, 0, 0])
    x = out[-1]
    x[1], x[2], x[3] = x[1] + v, x[2] + 1, max(x[3], v)
    return out


def seed(nodes: dict) -> list[list]:
    """Сумма по нодам за прошлые дни — из истории «онлайн на ноде упал»: {uuid: {h: [[час, сумма, замеров]]}}."""
    box: dict[int, float] = {}
    for x in nodes.values():
        for h, tot, n in (x or {}).get('h') or []:
            if n:
                box[h] = box.get(h, 0) + tot / n
    return [[h, round(v), 1, round(v)] for h, v in sorted(box.items())]


def day_of(h: int, tz: int) -> int:
    return (dt.datetime(1970, 1, 1) + dt.timedelta(hours=h, minutes=tz)).weekday()


def _at(got: dict[int, float], h: int, tz: int) -> tuple[float, float, str] | None:
    """(обычно, разброс, по чему судим: day — такие же дни недели, kind — будни или выходные, any) для часа h."""
    d, off = day_of(h, tz), lambda x: day_of(x, tz) >= 5
    same = [got[h - 168 * k] for k in range(1, 5) if h - 168 * k in got]
    kind = [got[h - 24 * k] for k in range(1, 15) if h - 24 * k in got and off(h - 24 * k) == (d >= 5)]
    every = [got[h - 24 * k] for k in range(1, 9) if h - 24 * k in got]
    vals, how = (same, 'day') if len(same) >= 3 else (kind, 'kind') if len(kind) >= 2 else (every, 'any')
    if len(vals) < 2:
        return None
    m = statistics.median(vals)
    return m, 1.48 * statistics.median(abs(v - m) for v in vals), how


def usual(hours: list, now: float, tz: int) -> tuple[float, float, str] | None:
    """Обычный онлайн прямо сейчас: между серединами соседних часов — по прямой, чтобы вечерний рост не казался сбоем."""
    got = {x[0]: x[1] / x[2] for x in hours if x[2]}
    h, part = int(now // 3600), now % 3600 / 3600 - .5
    a, b = _at(got, h, tz), _at(got, h + (1 if part > 0 else -1), tz)
    if not a:
        return None
    return (a[0] + (b[0] - a[0]) * abs(part), max(a[1], b[1]), a[2]) if b else a


def sens(prof: dict) -> int:
    v = (prof.get('auto') or {}).get('online_dev', 35)
    return v if v in SENS else 35


def limits(prof: dict, u: tuple[float, float, str]) -> tuple[float, float]:
    """С какой доли отклонения писать: (вниз, вверх). Если онлайн и так скачет, порог выше."""
    base, wild = sens(prof) / 100, 3 * u[1] / u[0] if u[0] else 0
    return min(.8, max(base, wild)), max(base * 1.4, wild)


def when(how: str, now: float, tz: int) -> str:
    d = day_of(int(now // 3600), tz)
    return f'по {ON[d]} в это время' if how == 'day' else ('в выходные' if d >= 5 else 'в будни') + ' в это время' if how == 'kind' else 'в это время'


def culprits(nodes: list[dict], mem: dict, now: float, down: bool) -> tuple[str, float]:
    """Где изменилось сильнее всего (HTML) и сколько людей обычно на нодах, которых сейчас нет на связи."""
    from .autopilot import usual_online
    rows, gone = [], 0.0
    for n in nodes:
        u = usual_online(((mem or {}).get(n.get('uuid')) or {}).get('h') or [], now) if isinstance(n, dict) else None
        if u is None or n.get('isDisabled'):
            continue
        if not n.get('isConnected'):
            gone += u
        cur = n.get('usersOnline') if n.get('isConnected') and isinstance(n.get('usersOnline'), int) else 0
        rows.append((cur - u if down else u - cur, n.get('name') or n.get('address') or '', cur, u))
    rows = [r for r in sorted(rows) if r[0] < 0]
    total = -sum(r[0] for r in rows)
    top = [r for r in rows[:3] if -r[0] >= 5]
    names = ', '.join(f'<b>{html.escape(r[1])}</b> {r[2]} вместо {round(r[3])}' for r in top)
    big = [r for r in rows if r[3] >= 5]
    wide = len(big) >= 4 and -sum(r[0] for r in rows[:2]) < .5 * total     # разошлось по всем, двух главных нет
    if not names:
        return '', gone
    if down:
        tail = 'Просели почти все ноды, значит, дело вряд ли в одном сервере. Проверьте, открывается ли подписка, проходит ли оплата и не жалуются ли на одного оператора.' if wide else \
            f'Больше всего потеряли: {names}. Начните с них: откройте ноду и нажмите «Проверить» в «Диагностике».'
    else:
        tail = f'Людей больше почти везде. Сильнее всего: {names}. Проверьте, хватает ли нодам памяти.' if wide else f'Больше всего прибавили: {names}. Проверьте, хватает ли им памяти.'
    return tail, gone


async def watch(pilot, prof: dict, nodes: list, now: float, uniq: int | None) -> None:
    """Замер в историю и сообщение, если онлайн полчаса держится необычным. Вернулся — ещё одно."""
    from .autopilot import auto_cfg
    key, mem = f'ap:gonl:{prof["id"]}', pilot.get(f'ap:onl:{prof["id"]}')
    st = pilot.get(key)
    vals = [n['usersOnline'] for n in nodes if isinstance(n, dict) and not n.get('isDisabled') and isinstance(n.get('usersOnline'), int)]
    if not vals:
        return
    st.setdefault('s', seed({k: {'h': [x for x in (v or {}).get('h') or [] if x[0] < int(now // 3600)]} for k, v in mem.items()}))
    st['s'] = add(st['s'], sum(vals), now)
    if uniq is not None:
        st['q'] = add(st.get('q'), uniq, now)
    last = [x for x in st.get('last') or [] if now - x[0] < 1800] + [[int(now), sum(vals), uniq]]
    st['last'] = last[-20:]
    remember(st)
    pilot.put(key, st)
    v = now_view(st, prof, now)
    if not v or not sens(prof) or v['usual'] < MIN_USUAL:
        if st.pop('dir', None):
            pilot.put(key, st)
        return
    cur, u = v['cur'], v['usual']
    lo, hi = limits(prof, v['u'])
    dev, big = cur / u - 1, abs(cur - u) >= MIN_DIFF
    way = 'low' if big and dev <= -lo else 'high' if big and dev >= hi else ''
    told, g = st.get('told') or '', html.escape(prof.get('name', ''))
    if told and (abs(dev) < (lo if told == 'low' else hi) / 2):
        st.pop('told')
        st.pop('dir', None)
        await pilot.say(prof, f'👍 <b>{g}</b>: онлайн снова обычный\nСейчас {cur}, обычно {when(v["how"], now, v["tz"])} около {round(u)}.', type_='group.online')
    elif way and way != told:
        if (st.get('dir') or [''])[0] != way:
            st['dir'] = [way, now]
        elif now - st['dir'][1] >= FOR:
            why, gone = culprits(nodes, mem, now, way == 'low')
            if way == 'low' and gone >= .6 * (u - cur):      # об этих нодах уже сказано «нет связи»
                pilot.put(key, st)
                return
            st['told'] = way
            st.pop('dir')
            head = f'📉 <b>{g}</b>: людей меньше обычного' if way == 'low' else f'📈 <b>{g}</b>: людей больше обычного'
            await pilot.say(prof, f'{head}\nСейчас онлайн {cur}, а обычно {when(v["how"], now, v["tz"])} около {round(u)} ({"−" if dev < 0 else "+"}{abs(round(dev * 100))}%). Держится полчаса.'
                            + (f'\n\n{why}' if why else ''), pilot.button(), type_='group.online')
    elif not way:
        st.pop('dir', None)
    pilot.put(key, st)


def tz_for(prof: dict) -> int:
    """Пояс группы; не задан — московский: от него зависит только граница суток и выходных."""
    from .autopilot import auto_cfg
    return auto_cfg(prof)['tz'] or 180


def pick(st: dict) -> str:
    q = st.get('q') or []
    return 'q' if len(q) >= WEEK_Q * .8 and q[-1][0] - q[0][0] >= WEEK_Q else 's'


def now_view(st: dict, prof: dict, now: float, src: str = '') -> dict | None:
    src, tz = src or pick(st), tz_for(prof)
    vals = [x[1 if src == 's' else 2] for x in st.get('last') or [] if now - x[0] < 1800 and x[1 if src == 's' else 2] is not None]
    u = usual(st.get(src) or [], now, tz)
    return {'cur': round(statistics.median(vals)), 'usual': u[0], 'how': u[2], 'u': u, 'tz': tz, 'src': src} if vals and u and u[0] > 0 else None


def brief(st: dict, prof: dict, now: float | None = None) -> dict | None:
    """Для карточки группы: обычная сумма по нодам сейчас (там показана она же) и идёт ли отклонение."""
    now = now or time.time()
    v = now_view(st, prof, now, 's')
    return {'usual': round(v['usual']) if v and v['usual'] >= MIN_USUAL else None, 'state': st.get('told') or ''} if v or st.get('told') else None


def remember(st: dict) -> None:
    """Рекорд и начало наблюдений: сама почасовая история живёт только KEEP часов."""
    rec = st.setdefault('rec', {})
    for k in ('s', 'q'):
        if hs := st.get(k):
            top = max(hs, key=lambda x: x[3])
            if top[3] > (rec.get(k) or [0])[0]:
                rec[k] = [top[3], top[0]]
            rec.setdefault(k + '0', hs[0][0])


def ahead(got: dict, h0: int, ratio: float, tz: int, n: int = 24) -> list[tuple[int, int]]:
    """Чего ждать: обычное для этих часов, сдвинутое на сегодняшнее отклонение, — чем дальше, тем ближе к обычному."""
    r, out = max(.2, min(3, ratio)) - 1, []
    for k in range(1, n + 1):
        if a := _at(got, h0 + k, tz):
            out.append((h0 + k, round(a[0] * (1 + r * .9 ** k))))
    return out


def movers(nodes: list, mem: dict, now: float) -> list[dict]:
    """Где людей стало больше или меньше обычного для этого часа. usual None — нода новая."""
    from .autopilot import usual_online
    out = []
    for n in nodes or []:
        if not isinstance(n, dict) or n.get('isDisabled') or not n.get('uuid'):
            continue
        u, off = usual_online(((mem or {}).get(n['uuid']) or {}).get('h') or [], now), not n.get('isConnected')
        cur = 0 if off else n.get('usersOnline') if isinstance(n.get('usersOnline'), int) else 0
        d = cur - round(u or 0)
        if d or off:
            out.append({'uuid': n['uuid'], 'name': n.get('name') or n.get('address') or '', 'country': n.get('countryCode') or '', 'cur': cur, 'usual': None if u is None else round(u), 'diff': d, 'off': off})
    return sorted(out, key=lambda x: -abs(x['diff']))


def view(st: dict, prof: dict, now: float | None = None, nodes: list | None = None, mem: dict | None = None) -> dict:
    """Экран «Онлайн» группы: сегодня против обычного и прогноз, неделя, дни недели, карта часов, рекорды, вклад нод."""
    now = now or time.time()
    src, tz = pick(st), tz_for(prof)
    hours = st.get(src) or []
    got = {x[0]: x[1] / x[2] for x in hours if x[2]}
    h0, v = int(now // 3600), now_view(st, prof, now)
    hour = lambda h: (h * 60 + tz) // 60 % 24  # noqa: E731
    fut = ahead(got, h0, v['cur'] / v['usual'], tz) if v and v['usual'] >= MIN_USUAL else []
    fc, mid = dict(fut), h0 - hour(h0)

    def pt(h: int) -> dict:
        a = _at(got, h, tz)
        val = v['cur'] if v and h == h0 else round(got[h]) if h in got and h <= h0 else None
        return {'t': h * 3600, 'v': val, 'u': round(v['usual']) if v and h == h0 else round(a[0]) if a else None, 'f': fc.get(h)}
    week, cells = {}, {}
    for h, tot, n, top in hours:
        if n and h > h0 - 28 * 24:
            week.setdefault(day_of(h, tz), []).append((tot / n, top, h))
            cells.setdefault((day_of(h, tz), hour(h)), []).append(tot / n)

    def best(since: int) -> dict | None:
        r = [x for x in hours if x[0] >= since and x[2]]
        top = max(r, key=lambda x: x[3]) if r else None
        return top and {'v': top[3], 't': top[0] * 3600}
    rec, ever = st.get('rec') or {}, best(0)
    if ever and (rec.get(src) or [0])[0] > ever['v']:
        ever = {'v': rec[src][0], 't': rec[src][1] * 3600}
    since = min([rec[src + '0']] if src + '0' in rec else [], default=hours[0][0] if hours else None)
    lim = limits(prof, v['u'] if v else (0, 0, ''))
    return {'cur': v and v['cur'], 'usual': v and round(v['usual']), 'when': v and when(v['how'], now, tz), 'src': src, 'sens': sens(prof), 'state': st.get('told') or '', 'tz': tz, 'now': h0 * 3600,
            'lim': [round(lim[0] * 100), round(lim[1] * 100)],
            'days': round((hours[-1][0] - hours[0][0]) / 24) if hours else 0, 'left': max(0, 7 - (round((st['q'][-1][0] - st['q'][0][0]) / 24) if st.get('q') else 0)), 'uniq': bool(st.get('q')),
            'today': [pt(h) for h in range(mid, mid + 24)], 'week': [pt(h) for h in range(h0 - 167, h0 + 1)],
            'dow': [{'d': d, 'avg': round(sum(x[0] for x in r) / len(r)), 'peak': max(x[1] for x in r), 'hour': hour(max(r, key=lambda x: x[1])[2])} for d, r in sorted(week.items()) if len(r) >= 12],
            'heat': [[round(statistics.mean(c)) if (c := cells.get((d, h))) else None for h in range(24)] for d in range(7)],
            'next': [{'t': h * 3600, 'v': x} for h, x in fut[:6]], 'peak': (lambda x: {'t': x[0] * 3600, 'v': x[1]})(max(fut, key=lambda x: x[1])) if len(fut) >= 20 else None,
            'rec': {'day': best(mid), 'week': best(h0 - 167), 'ever': ever, 'since': since and since * 3600}, 'nodes': movers(nodes or [], mem or {}, now)}
