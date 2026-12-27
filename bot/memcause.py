"""Из-за чего занята память ноды: что её держит, копится ли она со временем или идёт за онлайном, помог ли перезапуск и что делать.

Источники: разбивка по процессам (замер по SSH раз в 15 минут), история за сутки и время работы Xray (панель, раз в три минуты).
Сравнение протоколов — только по своим нодам и только когда их хватает: проценты у серверов с разной памятью не сравнить."""
from __future__ import annotations

import re
import statistics

LIM = 90
PART = {'xray': 'Xray', 'node': 'Сама нода', 'psiphon': 'Psiphon', 'warp': 'WARP', 'web': 'Сайт-приманка', 'docker': 'Docker', 'sock': 'Буферы сети', 'kernel': 'Ядро',
        'other': 'Остальное'}
WHO = (('xray', r'^(xray|rw-core)$'), ('psiphon', r'psiphon'), ('warp', r'^(warp|wireproxy|usque)'), ('web', r'^(nginx|haproxy|caddy|angie)$'),
       ('docker', r'^(dockerd|containerd|containerd-shim.*|docker-proxy)$'), ('node', r'^(node|MainThread|s6-.*)$'))
# суммы по именам процессов, строки ядра и буферы сокетов; старшее время работы Xray
CMD = ("ps -eo rss=,etimes=,comm= | awk '{r=$1; e=$2; $1=\"\"; $2=\"\"; sub(/^ +/,\"\"); m[$0]+=r; if(e>t[$0]) t[$0]=e} END{for(k in m) if(m[k]>3000) print \"PS\",m[k],t[k],k}'; "
       "awk '/^(SUnreclaim|KernelStack|PageTables|Shmem):/{print \"MI\",$1,$2}' /proc/meminfo; awk '/^(TCP|UDP):/{for(i=2;i<NF;i++) if($i==\"mem\") print \"SK\",$1,$(i+1),$3}' /proc/net/sockstat")


def parse(out: str, total: int | None, pct: int | None) -> dict:
    """{parts: {кто: байт}, xray_up: сек, conns} или {} — старый ps, чужой вывод."""
    parts: dict[str, int] = {}
    up = None
    for rss, sec, name in re.findall(r'^PS (\d+) (\d+) (.+?)\s*$', out, re.M):
        k = next((k for k, rx in WHO if re.search(rx, name)), 'other')
        parts[k] = parts.get(k, 0) + int(rss) * 1024
        if k == 'xray':
            up = max(up or 0, int(sec))
    if not parts:
        return {}
    parts['kernel'] = sum(int(v) * 1024 for _, v in re.findall(r'^MI (\w+): (\d+)', out, re.M))
    sk = re.findall(r'^SK (\w+): (\d+) (\d+)', out, re.M)
    parts['sock'] = sum(int(v) * 4096 for _, v, _ in sk)
    if total and pct is not None:      # общие страницы ps считает у каждого, поэтому «остальное» — остаток, а не сумма мелочи
        known = sum(v for k, v in parts.items() if k != 'other')
        parts['other'] = max(0, round(total * pct / 100) - known)
    return {'parts': {k: v for k, v in parts.items() if v >= 2 ** 20}, 'xray_up': up, 'conns': next((int(n) for t, _, n in sk if t == 'TCP'), None)}


def solve(rows: list[tuple[float, float, float]]) -> tuple[float, float] | None:
    """y ≈ c + a·x + g·t наименьшими квадратами → (a, g). x не менялся — только время."""
    n = len(rows)
    if n < 3:
        return None
    mx, mt, my = (sum(r[i] for r in rows) / n for i in range(3))
    sxx = sum((x - mx) ** 2 for x, _, _ in rows)
    stt = sum((t - mt) ** 2 for _, t, _ in rows)
    sxt = sum((x - mx) * (t - mt) for x, t, _ in rows)
    sxy = sum((x - mx) * (y - my) for x, _, y in rows)
    sty = sum((t - mt) * (y - my) for _, t, y in rows)
    det = sxx * stt - sxt * sxt
    if not stt:
        return None
    if sxx < 1e-9 or det < .02 * sxx * stt:       # онлайн шёл вместе со временем — разделить нельзя
        return (0.0, sty / stt) if sxx < 1e-9 else None
    return (sxy * stt - sty * sxt) / det, (sty * sxx - sxy * sxt) / det


def restart(hist: list[dict], start: float) -> tuple[int, int] | None:
    """Память перед перезапуском Xray и после него (без первых минут)."""
    was = [p['mem'] for p in hist if p.get('mem') is not None and start - 1800 <= p['t'] < start - 60]
    now = [p['mem'] for p in hist if p.get('mem') is not None and start + 180 <= p['t'] <= start + 2400]
    return (round(statistics.median(was)), round(statistics.median(now))) if was and now else None


def growth(hist: list[dict], start: float) -> dict | None:
    """Как память менялась с запуска Xray: {per_hour, flat, hours}. Первый час — разогрев, его не считаем."""
    pts = [(float(p.get('online') or 0), (p['t'] - start) / 3600, p['mem']) for p in hist if p.get('mem') is not None and p['t'] >= start + 3600]
    if len(pts) < 20 or pts[-1][1] - pts[0][1] < 5:
        return None
    whole, late = solve(pts), solve([p for p in pts if p[1] >= (pts[0][1] + pts[-1][1]) / 2])
    if not whole:
        return None
    g = whole[1]
    return {'per_hour': g, 'flat': g < .25 or late is not None and late[1] < g * .4, 'hours': pts[-1][1]}


def _h(v: float) -> str:
    return 'меньше часа' if v < 1 else f'~{round(v)} ч' if v < 48 else f'~{round(v / 24)} дн'


def _gb(b: float) -> str:
    return f'{b / 2 ** 30:.1f} ГБ'.replace('.', ',') if b >= 2 ** 30 else f'{round(b / 2 ** 20)} МБ'


def verdict(hist: list[dict], now: dict, at: float) -> dict:
    """{notes: [{t, s, tone}], parts: [{k, name, bytes, pct}], fix: [restart | auto | sock | size]}."""
    notes, fix = [], []
    mem, total, up = now.get('mem'), now.get('mem_total'), now.get('xray_up')
    # разбивка снята до перезапуска — уже неправда
    parts = (now.get('parts') or {}) if up is None or (now.get('parts_at') or at) >= at - up + 60 else {}
    rows = [{'k': k, 'name': PART.get(k, k), 'bytes': v, 'pct': round(100 * v / total) if total else None} for k, v in sorted(parts.items(), key=lambda x: -x[1])]
    start = at - up if up is not None else None
    drop = restart(hist, start) if start else None
    grow = growth(hist, start) if start else None
    helped = bool(drop and drop[0] - drop[1] >= 10)
    if helped:
        notes.append({'t': f'Перезапуск освободил память: было {drop[0]}%, стало {drop[1]}%', 'tone': 'near',
                      's': f'Xray работает {_h(up / 3600)}. Люди остались, а память ушла, значит, её держал сам Xray: она копилась, пока он работал.'})
        fix.append('auto')
    if grow and mem is not None:
        if not grow['flat']:
            left = (LIM - mem) / grow['per_hour']
            notes.append({'t': f'Копится: около {grow["per_hour"]:.1f}% в час'.replace('.', ','), 'tone': 'near' if left > 24 else 'hot',
                          's': 'При том же числе людей память всё равно прибавляется. ' + (f'До {LIM}% дойдёт через {_h(left)}.' if left > 0 else f'Уже выше {LIM}%.')})
            fix.append('auto')
        else:
            notes.append({'t': 'Сама по себе не копится', 'tone': 'ok', 's': f'Xray работает {_h(up / 3600)}, и память держится ровно, если онлайн не меняется.'})
    elif up is not None and up < 6 * 3600:
        notes.append({'t': f'Xray запущен недавно: {_h(up / 3600)}', 's': 'Копится ли память, будет видно через 6 часов работы.', 'tone': ''})
    if rows and total and mem is not None:
        big = rows[0]
        if big['k'] == 'xray' and (big['pct'] or 0) >= 35:
            notes.append({'t': f'Больше всего держит Xray: {_gb(big["bytes"])}', 'tone': 'near' if mem >= LIM - 10 else 'ok', 's': 'Это соединения клиентов и то, что он не вернул системе после пиков.'})
            if mem >= LIM - 10:
                fix += ['auto', 'restart']
        elif big['k'] == 'sock' and big['pct'] >= 20:
            notes.append({'t': f'Память в буферах подключений: {_gb(big["bytes"])}', 'tone': 'near', 's': 'Их держит система для медленных клиентов. Перезапуск Xray оборвёт такие подключения и освободит память, но при том же онлайне она вернётся.'})
            fix += ['restart', 'size']
        elif big['k'] in ('other', 'kernel', 'docker', 'node', 'psiphon', 'warp', 'web') and mem >= LIM - 10:
            x = parts.get('xray', 0)
            notes.append({'t': f'Дело не в Xray: он занимает только {_gb(x)}', 'tone': 'near', 's': f'Больше всего — «{big["name"]}», {_gb(big["bytes"])}. Перезапуск Xray почти не поможет, нужна перезагрузка сервера или больше памяти.'})
            fix.append('size')
    if total and total < 1.2 * 2 ** 30 and mem is not None and mem >= LIM - 10:
        notes.append({'t': f'Памяти на сервере всего {_gb(total)}', 'tone': 'near', 's': 'Система, Docker и нода сами занимают заметную часть, на людей остаётся мало. От 2 ГБ запас уже есть.'})
        fix.append('size')
    if mem is not None and mem >= LIM and 'restart' not in fix:
        fix.append('restart')
    return {'notes': notes, 'parts': rows, 'fix': list(dict.fromkeys(fix)), 'helped': helped}


NETS = {'xhttp': 'XHTTP', 'hy2': 'Hysteria2', 'ws': 'WebSocket', 'grpc': 'gRPC', 'httpupgrade': 'HTTPUpgrade', 'kcp': 'mKCP'}


def protocols(config, active: set[str]) -> list[str]:
    """Чем подключаются клиенты: по включённым входам профиля ноды (active — их теги; пусто — все)."""
    out = []
    for i in (config or {}).get('inbounds') or [] if isinstance(config, dict) else []:
        if not isinstance(i, dict) or active and i.get('tag') not in active or i.get('protocol') in ('dokodemo-door', 'socks', 'http', 'tunnel'):
            continue
        st = i.get('streamSettings') or {}
        net = 'hy2' if 'hysteria' in str(i.get('protocol')) or st.get('network') == 'hysteria' else st.get('network') or 'raw'
        flow = any((c or {}).get('flow') for c in (i.get('settings') or {}).get('clients') or []) or st.get('security') in ('tls', 'reality')
        name = 'XHTTP' if net == 'splithttp' else NETS.get(net) or ('Vision' if i.get('protocol') == 'vless' and flow else str(i.get('protocol') or '').capitalize())
        if name and name not in out:
            out.append(name)
    return out


def compare(rows: list[dict]) -> dict:
    """Ноды группы рядом: [{name, proto, online, used, up, me}] и вывод, дороже ли XHTTP. used — байты Xray, если их нет — вся занятая память."""
    rows = [r for r in rows if r.get('used') and r.get('online')]
    for r in rows:
        r['per'] = round(r['used'] / max(1, r['online']) / 2 ** 20, 1)
    note = None
    ripe = [r for r in rows if r.get('xray') and (r.get('up') or 0) >= 6 * 3600 and r['online'] >= 15]
    a, b = [r['per'] for r in ripe if 'XHTTP' in r['proto']], [r['per'] for r in ripe if r['proto'] and 'XHTTP' not in r['proto']]
    if len(a) >= 2 and len(b) >= 2:
        x, y = statistics.median(a), statistics.median(b)
        s = f'XHTTP — {round(x)} МБ на человека, без него — {round(y)} МБ. По нодам, где Xray работает от 6 часов и онлайн от 15.'
        note = {'t': 'XHTTP у вас расходует памяти больше' if x > y * 1.25 else 'Протокол почти ни при чём' if x > y * .8 else 'XHTTP у вас не дороже остальных', 's': s, 'tone': 'near' if x > y * 1.25 else 'ok'}
    return {'rows': sorted(rows, key=lambda r: -r['per'])[:12], 'note': note}
