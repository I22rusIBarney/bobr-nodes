"""Страж подписок: сканеры, списки сетей, доверие к подписчику, память о нарушениях, ограниченный сквад.

Чистые функции без панели и базы — ими пользуется guard.py. Признаки: сканер (подписку забирают, а VPN не
пользуются), уровни доверия, повторные нарушения, неполные данные не наказывают.
"""
from __future__ import annotations

import bisect
import ipaddress
import re

DAY = 86400
FETCH_DAYS = 14           # окно, в котором считаем дни с запросами подписки
SCOUT_DAYS = 5            # столько разных дней забирали подписку, ни разу не воспользовавшись VPN
SCOUT_BYTES = 20 * 2**20  # меньше за всё окно — VPN не пользовались (проверка соединения тоже что-то тратит)
QUIET_BYTES = 512 * 2**20 # за сутки меньше — «несколько сетей сразу» ещё не раздача
STRIKE_DAYS = 30          # сколько помним дни, когда подписчик был подозрительным
CONFIRM_TTL = 3 * 3600    # подтверждение критичного признака: в следующей проверке, но не позже
RELEASE_CHECKS = 24       # столько чистых проверок подряд — и ограничение снимается само
GOV_URL = 'https://raw.githubusercontent.com/C24Be/AS_Network_List/main/blacklists/blacklist.txt'   # BSD-2, обновляется каждый день
GOV_EVERY = DAY
LEVELS = {'new': 'новый', 'usual': 'обычный', 'trusted': 'проверенный'}

# признак → как назвать в настройках (что страж может ошибочно принять за раздачу)
SIGNS = {'bare': 'устройство без платформы и модели', 'host': 'подписку забирали с хостинга', 'burst': 'много новых устройств за сутки',
         'twin': 'общее устройство у разных аккаунтов', 'farm': 'сбор пробных периодов', 'xban-pc': 'компьютер отключённого из другой группы',
         'ban-was': 'устройство раньше было у отключённого', 'peer': 'трафик больше, чем у других', 'ban-pc': 'имя компьютера как у отключённого', 'pc': 'одинаковое имя компьютера', 'ban-ip': 'IP как у отключённого',
         'nets-limit': 'сетей одновременно больше лимита', 'ips-limit': 'активных IP больше лимита', 'ips-many': 'очень много IP сразу',
         'conn-host': 'подключение с хостинга', 'sub-block': 'запрещённое приложение', 'churn': 'частая смена устройств',
         'subnets': 'ссылку забирают из многих сетей', 'flat': 'трафик круглые сутки', 'torrent': 'торренты', 'day': 'много трафика за сутки',
         'spike': 'трафик выше обычного', 'rate': 'очень быстрый расход трафика', 'scout': 'похоже на сканер', 'gov': 'госсеть'}


def sign_of(code: str) -> str:
    """Вид признака без подробностей: «nets-limit!» и «host:1.2.3.4» → «nets-limit», «host»."""
    return code.split(':')[0].rstrip('!')


# ───────── сети ─────────
class Nets:
    """Набор подсетей с быстрым ответом «входит ли IP»."""

    def __init__(self, items=()):
        rng: dict[int, list] = {4: [], 6: []}
        for x in items:
            try:
                n = ipaddress.ip_network(str(x).strip(), strict=False)
            except ValueError:
                continue
            if n.prefixlen >= (8 if n.version == 4 else 16):     # «0.0.0.0/0» в списке — ошибка, а не сеть
                rng[n.version].append((int(n.network_address), int(n.broadcast_address)))
        self.r: dict[int, tuple[list, list]] = {}
        for v, rs in rng.items():
            lo, hi = [], []
            for a, b in sorted(rs):
                if hi and a <= hi[-1] + 1:
                    hi[-1] = max(hi[-1], b)
                else:
                    lo.append(a)
                    hi.append(b)
            self.r[v] = (lo, hi)

    def __contains__(self, ip) -> bool:
        try:
            a = ipaddress.ip_address(str(ip))
        except ValueError:
            return False
        a = getattr(a, 'ipv4_mapped', None) or a
        lo, hi = self.r[a.version]
        i = bisect.bisect_right(lo, int(a)) - 1
        return i >= 0 and int(a) <= hi[i]

    def __bool__(self) -> bool:
        return any(lo for lo, _ in self.r.values())


def clean_nets(raw) -> str:
    """«Свои сети»: по одной в строке — IP, подсеть или слово из названия сети. ValueError — что не так."""
    out = []
    for ln in str(raw or '').replace(',', '\n').splitlines():
        ln = ' '.join(ln.split())
        if not ln:
            continue
        if re.fullmatch(r'[\da-fA-F.:]+(/\d+)?', ln) and ('.' in ln or ':' in ln):
            try:
                n = ipaddress.ip_network(ln, strict=False)
            except ValueError:
                raise ValueError(f'Не похоже на IP или подсеть: {ln}') from None
            if n.prefixlen < (8 if n.version == 4 else 16):
                raise ValueError(f'Слишком большая сеть: {ln}')
            ln = str(n.network_address) if n.num_addresses == 1 else str(n)
        elif len(ln) < 4 or len(ln) > 60:
            raise ValueError(f'Название сети — от 4 до 60 символов: {ln[:60]}')
        out.append(ln)
    out = list(dict.fromkeys(out))
    if len(out) > 200:
        raise ValueError('Не больше 200 сетей')
    return '\n'.join(out)


def split_nets(text: str) -> tuple[Nets, list[str]]:
    """(подсети, слова из названий сетей)."""
    rows = [x for x in (text or '').split('\n') if x]
    is_net = lambda x: bool(re.fullmatch(r'[\da-fA-F.:]+(/\d+)?', x)) and ('.' in x or ':' in x)  # noqa: E731
    return Nets(x for x in rows if is_net(x)), [x.lower() for x in rows if not is_net(x)]


def gov_list(raw: str) -> list[str]:
    """Файл со списком госсетей → подсети. Пустой или странный ответ — ValueError: старый список лучше такого."""
    out = [x.split('#')[0].strip() for x in raw.splitlines()]
    out = [x for x in out if re.fullmatch(r'[\da-fA-F.:]+/\d+', x)]
    if len(out) < 50:
        raise ValueError('в списке почти нет сетей')
    return out[:50_000]


# ───────── память ─────────
def remember_fetch(mem: dict, ix: dict, now: float, day) -> dict:
    """Сколько раз в какой день забирали подписку: {ключ: {день: раз}} за FETCH_DAYS. История панели — за сутки с
    запасом, поэтому за день берём наибольшее из увиденного, а не сумму."""
    keep = {day(now - i * DAY) for i in range(FETCH_DAYS)}
    out = {}
    for k in ix['users']:
        cur = {d: n for d, n in (mem.get(k) or {}).items() if d in keep}
        seen: dict[str, int] = {}
        for r in ix['subs'].get(k) or []:
            d = day(r['at'])
            if d in keep:
                seen[d] = seen.get(d, 0) + 1
        for d, n in seen.items():
            cur[d] = max(cur.get(d, 0), n)
        if cur:
            out[k] = cur
    return out


def remember_strikes(mem: dict, found: list[dict], now: float, day) -> dict:
    """Дни, когда подписчик был подозрительным: {ключ: {день: баллы}} за STRIKE_DAYS."""
    keep = {day(now - i * DAY) for i in range(STRIKE_DAYS)}
    out = {k: c for k, v in mem.items() if (c := {d: s for d, s in v.items() if d in keep})}
    for f in found:
        cur = out.setdefault(f['key'], {})
        cur[day(now)] = max(cur.get(day(now), 0), f['score'])
    return out


# ───────── признаки ─────────
def scout(u: dict, fetch: dict, spent: int | None, online: bool, agents: list[str], gov: list[str], now: float) -> dict | None:
    """Похож ли на сканер: подписку забирают день за днём, а VPN не пользуются. Само по себе это бывает у честного
    человека (приложение обновляется в фоне), поэтому слабый признак; вместе с госсетью или пустым User-Agent — сильный.
    spent — трафик за время наблюдения (None — не знаем: тогда годится только «ни разу не подключался»)."""
    if u['status'] != 'ACTIVE' or online:
        return None
    never = not u['used']
    if not never and (spent is None or spent >= SCOUT_BYTES):
        return None
    if len(fetch) < SCOUT_DAYS or now - (u.get('created') or 0) < SCOUT_DAYS * DAY:
        return None
    signs = ([f'запросы из госсети ({gov[0]})'] if gov else []) + (['пустой User-Agent'] if any(not a for a in agents) else [])
    what = 'ни разу не подключался' if never else 'VPN не пользуется'
    return {'strong': bool(signs), 'text': f'похоже на сканер: подписку забирали в {len(fetch)} из {FETCH_DAYS} дней, но {what}'
            + ('; ' + ', '.join(signs) if signs else '') + (' — так собирают адреса нод' if signs else '')}


def fast_hours(pts: list | None, now: float, hour_gb: int) -> tuple[int, float]:
    """(в скольких часах за сутки расход выше hour_gb ГБ/ч, самый быстрый час в ГБ). Порог — на фактическое время между
    отметками; слишком длинный разрыв и сброс счётчика не считаются."""
    pts = sorted(p for p in (pts or []) if p[0] >= now - 25 * 3600)
    rates = [(b[1] - a[1]) / 2**30 / ((b[0] - a[0]) / 3600) for a, b in zip(pts, pts[1:])
             if 1200 <= b[0] - a[0] <= 2 * 3600 and b[1] >= a[1]]
    return (sum(1 for x in rates if x > hour_gb) if hour_gb else 0), max(rates, default=0.0)


def trust(u: dict, hist: dict | None, strikes: dict | None, now: float) -> str:
    """Уровень доверия: new — до трёх дней; trusted — давно с нами, пользуется и за месяц ни разу не попадался."""
    created = u.get('created')
    if created and now - created < 3 * DAY:
        return 'new'
    h = hist or {}
    days = sorted(h)
    active = sum(1 for a, b in zip(days, days[1:]) if h[b] - h[a] >= 100 * 2**20)
    if created and now - created >= 60 * DAY and u['used'] >= 20 * 2**30 and active >= 3 and not strikes:
        return 'trusted'
    return 'usual'


def confirmed(pend: dict | None, codes: list[str], now: float) -> bool:
    """Критичный признак видели и в прошлой проверке — тогда можно действовать самим."""
    return bool(pend) and 600 <= now - pend.get('at', 0) <= CONFIRM_TTL and bool(set(pend.get('codes') or []) & set(codes))
