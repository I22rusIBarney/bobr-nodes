"""Статистика блокировок: где и как поставленные ноды живут дольше. Чистые функции — без сети и базы."""
from __future__ import annotations

import math
import re
import statistics

# не блокировка из России: сервер или нода упали; offline — пока нода не проходила, её не видела и панель; dns, ip_moved — домен
# вёл не на тот сервер; disabled — ноду выключили в панели
OUTAGE = ('down', 'node_down', 'server_off', 'panel', 'offline', 'dns', 'ip_moved', 'disabled')
PARTIAL = 'ru_partial'    # не открывается только у части чекеров
MONTH = 30 * 86400
# блокировки одной ноды с перерывом меньше этого — один эпизод: после бана IP часто «мигает» (то открывается
# из России, то нет), и каждое мигание — отдельная запись. Частоту считаем по эпизодам, мигания — отдельно
EPISODE_GAP = 6 * 3600
# пустые поля снимка блокировки (старые записи, кэш хостов был пуст) — из данных ноды
FILL = ('location', 'loc_name', 'flag', 'config', 'hoster', 'holder', 'asn', 'net24', 'port', 'fp', 'stealth', 'hy2', 'born')


# короче, без починки и прошло само — сбой маршрута или чекера, а не бан: в частоту не идёт
BLIP = 3 * 3600
# онлайн: обычный меньше USUAL_MIN — судить не по чему; осталось не меньше CALM от обычного — люди ноду не потеряли
USUAL_MIN, CALM = 10, 0.7
# столько нод из разных сетей «пропали» почти одновременно — общая причина (подписка чекеров, сама проверка, утечка
# списка нод), а не свойства хостера или страны: в частоту не идёт, показываем отдельно
MASS_NODES, MASS_NETS, MASS_WINDOW = 3, 3, 600
DIRTY = 2 * 3600   # заблокирована в первые часы после установки — IP, скорее всего, достался уже забаненным
SLACK = 3600       # начало блокировки может чуть выходить за срок ноды: установка и удаление занимают время
P_SURE = .1        # разница с остальными — не случайность (односторонняя проверка)

# код страны → название по-русски: панель и бот пишут их по-разному («Finland», «FI», опечатка «FL»)
COUNTRY = {'de': 'Германия', 'nl': 'Нидерланды', 'pl': 'Польша', 'ee': 'Эстония', 'cz': 'Чехия', 'ch': 'Швейцария', 'dk': 'Дания',
           'se': 'Швеция', 'fi': 'Финляндия', 'ru': 'Россия', 'us': 'США', 'kz': 'Казахстан', 'gb': 'Великобритания', 'ca': 'Канада',
           'fr': 'Франция', 'lv': 'Латвия', 'lt': 'Литва', 'no': 'Норвегия', 'at': 'Австрия', 'it': 'Италия', 'es': 'Испания',
           'pt': 'Португалия', 'be': 'Бельгия', 'ie': 'Ирландия', 'is': 'Исландия', 'ro': 'Румыния', 'bg': 'Болгария', 'rs': 'Сербия',
           'md': 'Молдова', 'ua': 'Украина', 'by': 'Беларусь', 'am': 'Армения', 'ge': 'Грузия', 'az': 'Азербайджан', 'tr': 'Турция',
           'il': 'Израиль', 'ae': 'ОАЭ', 'in': 'Индия', 'sg': 'Сингапур', 'hk': 'Гонконг', 'jp': 'Япония', 'kr': 'Корея', 'hu': 'Венгрия',
           'sk': 'Словакия', 'gr': 'Греция', 'hr': 'Хорватия', 'si': 'Словения', 'lu': 'Люксембург', 'cy': 'Кипр', 'al': 'Албания'}
CC_FIX = {'fl': 'fi', 'uk': 'gb', 'xx': ''}


def cc_of(x: dict) -> str:
    cc = str(x.get('location') or '').strip().lower()
    return CC_FIX.get(cc, cc)


def flag_of(cc: str) -> str:
    return ''.join(chr(0x1F1E6 + ord(c) - 97) for c in cc) if re.fullmatch('[a-z]{2}', cc) else ''


def spans_of(n: dict, since: float, now: float) -> list[tuple]:
    """Когда нода работала под наблюдением: [(начало, конец)]; неизвестное начало — с начала периода."""
    return [(a or since, b or now) for a, b in (n.get('spans') or [(n.get('born'), n.get('died'))])]


def more_often(k1: int, m1: float, k2: int, m2: float) -> float:
    """Насколько вероятно случайно получить k1 и больше блокировок за m1 нодо-месяцев, если на деле частота такая же,
    как у остальных (k2 за m2): точная проверка для редких событий. Меньше P_SURE — разница настоящая."""
    n = k1 + k2
    if not n or m1 <= 0 or m2 <= 0:
        return 1.0
    q = m1 / (m1 + m2)
    return min(1.0, sum(math.comb(n, i) * q ** i * (1 - q) ** (n - i) for i in range(k1, n + 1)))


def rate_range(k: int, months: float) -> tuple[float, float]:
    """В каких пределах лежит настоящая частота (80 %): при 1 блокировке за месяц — от 0,1 до 3,9."""
    def cdf(x: float, lam: float) -> float:
        return sum(math.exp(-lam + i * math.log(lam) - math.lgamma(i + 1)) for i in range(int(x) + 1)) if lam > 0 else 1.0

    def solve(f, target: float) -> float:
        lo, hi = 0.0, k + 10 * math.sqrt(k + 1) + 10
        for _ in range(60):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if f(mid) > target else (lo, mid)
        return lo
    low = 0.0 if not k else solve(lambda v: cdf(k - 1, v), .9)
    return round(low / months, 2), round(solve(lambda v: cdf(k, v), .1) / months, 2)


def alive_share(lives: list[tuple], days: int = 30) -> int | None:
    """Какая доля нод доживает до days дней без блокировки, % — с учётом и тех, кого не блокировали (Каплан — Мейер).
    lives: [(сколько прожила до блокировки или до сих пор, была ли блокировка)]. None — судить рано."""
    end = days * 86400
    if len(lives) < 5 or max(t for t, _ in lives) < end:
        return None
    s = 1.0
    for t in sorted({t for t, hit in lives if hit and t <= end}):
        risk = sum(1 for x, _ in lives if x >= t)
        s *= 1 - sum(1 for x, hit in lives if hit and x == t) / risk
    return round(s * 100)


def mark_mass(eps: list[dict]) -> list[dict]:
    """Отметить массовые пропадания (mass=True) и вернуть их списком: [{start, n, nets, nodes, open}]."""
    out, i, eps = [], 0, sorted(eps, key=lambda e: e['start'])
    while i < len(eps):
        run = [e for e in eps[i:] if e['start'] - eps[i]['start'] <= MASS_WINDOW]
        nets = {e.get('asn') or e.get('net24') or '' for e in run} - {''}
        if len({e.get('addr') for e in run}) >= MASS_NODES and len(nets) >= MASS_NETS:
            for e in run:
                e['mass'] = True
            out.append({'start': int(run[0]['start']), 'n': len({e.get('addr') for e in run}), 'nets': len(nets),
                        'nodes': sorted({e.get('who') or e.get('name') or e.get('addr') or '' for e in run})[:10],
                        'lost': sum(1 for e in run if e.get('lost'))})
            i += len(run)
        else:
            i += 1
    return out[::-1]


def is_blip(e: dict) -> bool:
    return bool(e.get('end')) and e.get('fix') in (None, '', 'disabled') and e['end'] - e['start'] < BLIP


def dropped(e: dict) -> bool | None:
    """Просел ли онлайн на ноде против обычного для этих часов; None — данных нет."""
    if e.get('usual') is None or e.get('online') is None or e['usual'] < USUAL_MIN:
        return None
    return e['online'] < CALM * e['usual']


KIND = {'ban': 'блокировка', 'partial': 'частичная блокировка: не открывается у части чекеров', 'mass': 'пропала вместе с нодами из других сетей: общая причина',
        'blip': 'короткий сбой, прошёл сам', 'fresh': 'началось недавно, судить рано', 'calm': 'сомнительно: чекеры ноду не видят, а онлайн не просел'}


def mark_kinds(eps: list[dict], now: float) -> list[dict]:
    """Что это было (kind, см. KIND) — у каждого эпизода; возвращает массовые пропадания. Блокировка — только ban: нода включена и на связи
    с панелью, а из России не открывается дольше BLIP, и онлайн на ней просел (или о нём нет данных). Если бот сам проверил, что из
    России закрыт весь IP, онлайн не важен: люди могли остаться через CDN или мост."""
    mass = mark_mass(eps)
    for e in eps:
        e['kind'] = 'mass' if e.get('mass') else 'blip' if is_blip(e) else 'partial' if e.get('cause') == PARTIAL else \
            'fresh' if not e.get('end') and now - e['start'] < BLIP else 'calm' if dropped(e) is False and e.get('how') != 'ip' else 'ban'
        e['blip'] = e['kind'] == 'blip'
    return mass


def hoster_names(items: list[dict]) -> None:
    """Один хостер — одно имя: владелец сети переименовался («ASTRAVPS-AS Paul Sagov» → «ASTRAVPS-AS ASTRA NETWORKS LTD»)
    или подписан вручную тем же именем короче («Veesp»). Перепродавец с другим именем остаётся отдельно."""
    def norm(v) -> str:
        return re.sub(r'[^a-zа-я0-9]', '', str(v or '').lower())
    names: dict[str, str] = {}
    for x in items:   # от старых к новым: побеждает последнее имя владельца
        if x.get('asn') and x.get('holder'):
            names[x['asn']] = x['holder']
    for x in items:
        own, holder = x.get('hoster') or '', names.get(x.get('asn') or '', x.get('holder') or '')
        if own and own != x.get('holder') and not (len(norm(own)) >= 4 and norm(own) in norm(holder) + ' ' + norm(x.get('holder'))):
            continue
        x['hoster'] = holder or own


def episodes(blocks: list[dict]) -> list[dict]:
    """Блокировки (без падений сервера), склеенные в эпизоды по ноде: поля — первой записи эпизода,
    end и fix — последней, n — сколько раз нода блокировалась за эпизод (1 — без миганий)."""
    by: dict = {}
    for i, b in enumerate(sorted((b for b in blocks if b.get('cause') not in OUTAGE), key=lambda b: b['start'])):
        by.setdefault(b.get('addr') or ('#', i), []).append(b)
    out = []
    for bs_ in by.values():
        cur = None
        for b in bs_:
            last = None if cur is None else (cur['end'] if cur['end'] is not None else float('inf'))
            if cur is not None and b['start'] - last < EPISODE_GAP:
                cur.update(n=cur['n'] + 1, end=b.get('end'), fix=b.get('fix') or '',
                           subnet=cur['subnet'] or b.get('neigh') == 'subnet', neigh=cur.get('neigh') or b.get('neigh'),
                           how=b.get('how') or cur.get('how'))  # бан мог ужесточиться: порт → весь IP
                if cur.get('cause') == PARTIAL and b.get('cause') != PARTIAL:   # началось с части провайдеров, стало полным
                    cur['cause'] = b.get('cause')
                if cur.get('usual') is None:
                    cur.update(usual=b.get('usual'), online=b.get('online'))
                continue
            cur = {**b, 'n': 1, 'subnet': b.get('neigh') == 'subnet'}
            out.append(cur)
    return sorted(out, key=lambda e: e['start'])


def summarize(blocks: list[dict], nodes: list[dict], now: float, days: int) -> dict:
    """blocks — записи истории (store.blocks); nodes — ноды, чьё время работы известно: [{location, loc_name, flag, config,
    born, died, addrs}] (died — когда нода убрана, addrs — её IP и домен; несколько периодов — spans; watched — ноду ставил
    не бот, известно только, сколько за ней следили).

    Частота (rate) — баны на ноду в месяц. Считаются только баны нод, чьё время работы известно: иначе числитель и
    знаменатель о разных нодах. Баны остальных — foreign. Не бан: короткий сбой (blips) и массовое пропадание (mass)."""
    since = now - days * 86400
    idx: dict[str, list[dict]] = {}
    for n in nodes:
        for a in n.get('addrs') or ():
            if a:
                idx.setdefault(a, []).append(n)

    def owner(b: dict) -> tuple[dict | None, tuple | None]:
        """Чья это блокировка: нода с таким адресом, работавшая в тот момент (домен мог перейти к другому серверу)."""
        for n in [*idx.get(b.get('ip') or '', ()), *idx.get(b.get('addr') or '', ())]:
            for sp in spans_of(n, since, now):
                if sp[0] - SLACK <= b['start'] <= sp[1] + SLACK:
                    return n, sp
        return None, None
    filled = []
    for b in blocks:
        n, sp = owner(b)
        # без адресов у нод сопоставить нечем — считаем, что блокировки их
        b = {**b, '_own': n is not None or not idx or not b.get('addr')}
        if n:
            b.update({k: n[k] for k in FILL if b.get(k) in (None, '') and n.get(k) not in (None, '') and k not in ('location', 'loc_name', 'flag', 'born')})
            if n.get('location'):
                b.update(location=n['location'], loc_name=n.get('loc_name') or '', flag=n.get('flag') or '')
            if not n.get('watched'):  # в старых записях born — время правки задачи, а не установки
                b['born'] = sp[0] if n.get('spans') or n.get('born') else None
        filled.append(b)
    nodes = [dict(n) for n in nodes]
    for x in [*nodes, *filled]:
        x['location'], x['_all'] = cc_of(x), 'all'
    hoster_names([*nodes, *sorted(filled, key=lambda b: b['start'])])
    blocks = filled
    eps = episodes(blocks)
    mass = mark_kinds(eps, now)
    bans = [e for e in eps if e['kind'] == 'ban']

    def group(key: str, skip_empty: bool = False) -> list[dict]:
        out: dict[str, dict] = {}

        def g(x: dict) -> dict | None:
            k = '' if x.get(key) is None else str(x.get(key))
            if skip_empty and k == '':
                return None
            if k not in out:
                label = (COUNTRY.get(k) or x.get('loc_name') or k.upper()) if key == 'location' else LABELS[key](x) if key in LABELS else k
                out[k] = {'key': k, 'label': label, 'flag': (x.get('flag') or flag_of(k)) if key == 'location' else '', 'nodes': 0, 'months': 0.0,
                          'blocks': 0, 'episodes': 0, 'foreign': 0, 'flaps': 0, 'blips': 0, 'partial': 0, 'calm': 0, '_who': {}, 'dirty': 0, 'blocked_nodes': 0, 'outages': 0,
                          'subnet': 0, 'fixes': {}, '_dur': [], '_life': [], '_addrs': set()}
            return out[k]
        first: dict[tuple, float] = {}  # первый бан ноды в каждом периоде её жизни
        for e in bans:
            if e['_own'] and e.get('born'):
                first.setdefault((e.get('ip') or e.get('addr'), round(e['born'])), e['start'])
        for n in nodes:
            r = g(n)
            if r is None:
                continue
            r['nodes'] += 1
            if n.get('who'):
                r['_who'].setdefault(n['who'], 0)
            for a, b in spans_of(n, since, now):
                r['months'] += max(0.0, min(b, now) - max(a, since)) / MONTH
                if n.get('watched') or not (n.get('spans') or n.get('born')) or a < since:
                    continue
                hit = min((first[(x, round(a))] for x in n.get('addrs') or () if (x, round(a)) in first), default=None)
                r['_life'].append((max(0.0, (hit if hit is not None else min(b, now)) - a), hit is not None))
        for b in blocks:
            if b.get('cause') in OUTAGE and b['cause'] != 'disabled' and (r := g(b)) is not None:
                r['outages'] += 1
        for e in eps:
            if e['kind'] in ('blip', 'partial', 'calm') and (r := g(e)) is not None:
                r['blips' if e['kind'] == 'blip' else e['kind']] += 1
        for e in bans:
            r = g(e)
            if r is None:
                continue
            r['episodes'] += 1
            if e.get('who'):
                r['_who'][e['who']] = r['_who'].get(e['who'], 0) + 1
            r['foreign'] += not e['_own']
            r['blocks'] += e['n']
            r['flaps'] += e['n'] - 1
            r['_addrs'].add(e.get('addr') or id(e))
            r['subnet'] += bool(e['subnet'])  # проверка соседей: резали всю /24
            r['dirty'] += bool(e.get('born') and -SLACK <= e['start'] - e['born'] < DIRTY)
            if e.get('end') and not e.get('lost'):
                r['_dur'].append(e['end'] - e['start'])
                r['fixes'][e.get('fix') or 'self'] = r['fixes'].get(e.get('fix') or 'self', 0) + 1
        res = []
        for r in out.values():
            dur, life = r.pop('_dur'), r.pop('_life')
            r['blocked_nodes'] = len(r.pop('_addrs'))
            r['who'] = [{'name': w, 'bans': c} for w, c in sorted(r.pop('_who').items(), key=lambda x: (-x[1], x[0]))][:40]
            m, k = r['months'], r['episodes'] - r['foreign']
            r['months'], r['rated'] = round(m, 1), k
            # банили только ноды с неизвестным сроком — «ноль» был бы неправдой
            known = m >= 0.5 and not (k == 0 and r['foreign'])
            r['rate'] = round(k / m, 2) if known else None
            r['rate_lo'], r['rate_hi'] = rate_range(k, m) if known else (None, None)
            r['hours'] = round(statistics.median(dur) / 3600, 1) if dur else None
            r['alive30'] = alive_share(life)
            r['mark'] = ''
            res.append(r)
        # «реже» и «чаще остальных» — только если это не случайность
        tk, tm = sum(r['rated'] for r in res), sum(r['months'] for r in res)
        for r in res:
            if r['rate'] is not None and r['months'] >= 1 and tm - r['months'] >= 1:
                k, m = r['rated'], r['months']
                r['mark'] = 'often' if more_often(k, m, tk - k, tm - m) <= P_SURE and k > 1 else \
                    'rare' if more_often(tk - k, tm - m, k, m) <= P_SURE else ''
        res.sort(key=lambda r: (-r['nodes'], -r['blocks'], r['label']))
        return res
    from .banlab import clusters
    step = {30: 3, 90: 7, 180: 14, 365: 30}.get(days, max(1, round(days / 12))) * 86400
    line = [{'t': int(max(since, now - (i + 1) * step)), 'end': int(now - i * step), 'n': 0, 'who': []} for i in range(math.ceil(days * 86400 / step))][::-1]
    for e in bans:   # когда начались: столбики на первом экране «Статистики», их сумма — число блокировок
        x = next((x for x in line if e['start'] < x['end']), line[-1])
        x['n'] += 1
        if (w := e.get('who') or e.get('name') or e.get('addr') or '') and w not in x['who']:
            x['who'].append(w)
    neigh: dict[str, int] = {}  # проверки соседей — по эпизоду: мигания одной ноды не множат «single»
    for e in bans:
        if e.get('neigh'):
            neigh[e['neigh']] = neigh.get(e['neigh'], 0) + 1
    how: dict[str, int] = {}
    for e in bans:
        if e.get('how'):
            how[e['how']] = how.get(e['how'], 0) + 1
    return {'days': days, 'timeline': line, 'how': how, 'locations': group('location'), 'configs': group('config'),
            'hosters': group('hoster', True), 'asns': group('asn', True), 'nets': group('net24', True),
            'ports': group('port', True), 'fps': group('fp', True), 'stealth': group('stealth', True), 'hy2': group('hy2', True),
            'clusters': clusters(bans, 'net24') + clusters(bans, 'asn'), 'mass': mass, 'neighbors': neigh,
            'total': sum(e['n'] for e in bans), 'total_episodes': len(bans), 'blips': sum(e['blip'] for e in eps),
            **{k: sum(e['kind'] == k for e in eps) for k in ('partial', 'calm', 'fresh')},
            'foreign': sum(not e['_own'] for e in bans), 'flapping': sum(1 for e in bans if e['n'] > 1),
            'overall': (group('_all') or [None])[0]}


LABELS = {'asn': lambda x: f"{x.get('asn')} {x.get('holder') or ''}".strip(),
          'port': lambda x: f"порт {x.get('port')}",
          'fp': lambda x: f"отпечаток {x.get('fp')}",
          'stealth': lambda x: 'уникальные настройки' if str(x.get('stealth')) == '1' else 'обычные настройки',
          'hy2': lambda x: 'с Hysteria2' if str(x.get('hy2')) == '1' else 'без Hysteria2'}


def advice(stats: dict, location: str) -> dict | None:
    """Совет при покупке: если в этой локации блокируют заметно и не случайно чаще, чем в лучшей (с данными хотя бы за месяц),
    — {here, best}. Иначе None: советовать не на чем."""
    locs = [r for r in stats['locations'] if r['rate'] is not None and r['months'] >= 1 and r['key']]
    here = next((r for r in locs if r['key'] == location), None)
    if not here or len(locs) < 2:
        return None
    best = min(locs, key=lambda r: (r['rate'], -r['months']))
    worse = here['rate'] >= max(best['rate'] * 2, best['rate'] + 0.5) and \
        more_often(here['rated'], here['months'], best['rated'], best['months']) <= P_SURE
    # совет и тогда, когда частота не хуже, но здесь уже не раз резали подсеть целиком (бан хостера)
    if best['key'] == location or not worse and here.get('subnet', 0) < 2:
        return None
    return {'here': here, 'best': best}


COST_KINDS = {'new': 'Новые ноды', 'replace': 'Замены заблокированных', 'scale': 'Докупка при нагрузке', 'reip': 'Смены IP'}


def costs(jobs: list[dict], hoster_of=None) -> dict:
    """Разовые траты бота по задачам: покупки серверов (новые ноды, замены, докупка) и смены IP.
    Покупка считается, если сервер куплен (есть server_id и он не был уже существующим) — даже если установка потом упала.
    hoster_of(job) → хостер заблокированной ноды: во что обошлись блокировки (замены и смены IP) у каждого хостера."""
    out = {k: {'kind': k, 'label': v, 'kop': 0, 'n': 0} for k, v in COST_KINDS.items()}
    items, by_host = [], {}
    for j in jobs:
        d = j['data']
        found = []
        if d.get('kind') == 'reip':
            found.append((d.get('charged_kop'), 'reip'))
        elif not d.get('kind') and d.get('server_id') and not d.get('existing'):
            found.append((d.get('price_kop'), 'replace' if d.get('monitor') else 'scale' if d.get('autoscale') else 'new'))
        if d.get('precheck_kop'):  # IP нового сервера пришёл заблокированным — смена до установки
            found.append((d['precheck_kop'], 'reip'))
        for kop, kind in found:
            if not kop:
                continue
            out[kind]['kop'] += int(kop)
            out[kind]['n'] += 1
            items.append({'ts': j['created_at'], 'kind': kind, 'kop': int(kop), 'name': d.get('domain') or d.get('name') or '', 'pid': j['profile_id'], 'job': j['id']})
            if kind in ('replace', 'reip') and hoster_of is not None:
                who = hoster_of(j) or 'не известен'
                x = by_host.setdefault(who, {'label': who, 'kop': 0, 'n': 0})
                x['kop'] += int(kop)
                x['n'] += 1
    return {'total_kop': sum(x['kop'] for x in out.values()), 'kinds': [x for x in out.values() if x['n']], 'items': items[::-1][:50],
            'hosters': sorted(by_host.values(), key=lambda x: -x['kop'])}
