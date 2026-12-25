"""Разбор блокировок: чья сеть у IP (ASN, анонс — по RIPEstat), проверка соседей по /24 из России и данные для нейросети.

Соседей проверяем дважды: сначала с сервера бота (из-за рубежа) находим живые адреса той же /24, потом стучимся к ним
с чекеров в России. Если из-за рубежа сосед открыт, а из России нет — его режут тоже: блокировка по подсети."""
from __future__ import annotations

import asyncio
import ipaddress
import json
import random
import re
import time

import httpx

RIPE = 'https://stat.ripe.net/data'
INFO_TTL = 30 * 86400
PROBE_PORTS = (443, 22, 80)
NEIGH_SCAN = 32     # сколько случайных адресов /24 пробуем из-за рубежа
LOST = 6 * 3600     # столько без проверок — за нодой больше не следят
NEIGH_KEEP = 8      # сколько живых соседей проверяем из России
_RNG = random.SystemRandom()


def ip_info(ip: str, get=None) -> dict:
    """{'asn': 'AS24940', 'holder': 'HETZNER-AS', 'prefix': '1.2.0.0/16'} по RIPEstat; пусто, если не узнали."""
    get = get or (lambda url, params: httpx.get(url, params=params, timeout=15).json())
    p = {'resource': ip, 'sourceapp': 'bobr-nodes'}
    net = (get(f'{RIPE}/network-info/data.json', p).get('data') or {})
    asn = str((net.get('asns') or [''])[0])
    holder = ''
    if asn:
        holder = str((get(f'{RIPE}/as-overview/data.json', {**p, 'resource': 'AS' + asn}).get('data') or {}).get('holder') or '')
    return {'asn': 'AS' + asn if asn else '', 'holder': holder[:120], 'prefix': str(net.get('prefix') or '')}


def cached_info(store, ip: str, fetch: bool = True) -> dict | None:
    """ip_info с кэшем в настройках на 30 дней; fetch=False — только из кэша."""
    if not ip or not is_public(ip):
        return None
    key = 'ipinfo:' + ip
    try:
        hit = json.loads(store.get(key) or 'null')
    except ValueError:
        hit = None
    if hit and time.time() - hit.get('ts', 0) < INFO_TTL or not fetch:
        return hit
    try:
        info = {**ip_info(ip), 'ts': int(time.time())}
    except (httpx.HTTPError, ValueError, AttributeError):
        return hit
    store.set(key, json.dumps(info))
    return info


def lookup_cc(ip: str, get=None) -> str:
    """Страна IP (ISO, «RU») по RIPEstat (MaxMind GeoLite) без кэша; '' — в базе нет. Сетевая ошибка — исключение."""
    get = get or (lambda url, params: httpx.get(url, params=params, timeout=15).json())
    data = get(f'{RIPE}/maxmind-geo-lite/data.json', {'resource': ip, 'sourceapp': 'bobr-nodes'}).get('data') or {}
    locs = [loc for r in data.get('located_resources') or [] for loc in r.get('locations') or []]
    return str((max(locs, key=lambda x: x.get('covered_percentage') or 0) if locs else {}).get('country') or '').upper()[:2]


def country_of(store, ip: str, get=None) -> str:
    """Страна IP (ISO, «RU») по RIPEstat (MaxMind GeoLite), кэш на 30 дней; '' — не узнали."""
    if not ip or not is_public(ip):
        return ''
    key = 'ipcc:' + ip
    try:
        hit = json.loads(store.get(key) or 'null')
    except ValueError:
        hit = None
    if hit and time.time() - hit.get('ts', 0) < INFO_TTL:
        return hit.get('cc', '')
    try:
        cc = lookup_cc(ip, get)
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        return (hit or {}).get('cc', '')
    store.set(key, json.dumps({'cc': cc, 'ts': int(time.time())}))
    return cc


def is_public(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.version == 4 and a.is_global


def net24(ip: str) -> str:
    return str(ipaddress.ip_network(ip + '/24', strict=False)) if is_public(ip) else ''


def neighbors(ip: str, k: int = NEIGH_SCAN, rng=_RNG) -> list[str]:
    """Случайные адреса той же /24, кроме самой ноды, сети и широковещательного."""
    hosts = [str(h) for h in ipaddress.ip_network(ip + '/24', strict=False).hosts() if str(h) != ip and not str(h).endswith('.255')]
    return rng.sample(hosts, min(k, len(hosts)))


async def alive_abroad(ips: list[str], tcp_open, ports=PROBE_PORTS, keep: int = NEIGH_KEEP) -> dict[str, list[int]]:
    """Какие соседи отвечают с сервера бота: {ip: [открытые порты]}, не больше keep адресов."""
    async def one(ip):
        res = await asyncio.gather(*[tcp_open(ip, p, 3) for p in ports])
        return ip, [p for p, ok in zip(ports, res) if ok]
    found = await asyncio.gather(*[one(ip) for ip in ips])
    return dict([x for x in found if x[1]][:keep])


def ru_probe_cmd(targets: dict[str, list[int]]) -> str:
    """Команда для чекера в России: по строке «OK ip port» или «NO ip port» на каждую пару."""
    parts = []
    for ip, ports in targets.items():
        if not re.fullmatch(r'\d{1,3}(\.\d{1,3}){3}', ip):
            continue
        for p in ports:
            p = int(p)
            parts.append(f"(timeout 4 bash -c '</dev/tcp/{ip}/{p}' 2>/dev/null && echo 'OK {ip} {p}' || echo 'NO {ip} {p}') &")
    return ' '.join(parts) + ' wait'


def parse_probe(out: str) -> dict[str, bool]:
    """Ответ чекера → {ip: открыт ли хоть один порт из России}."""
    res: dict[str, bool] = {}
    for m in re.finditer(r'^(OK|NO) (\S+) (\d+)', out or '', re.M):
        res[m.group(2)] = res.get(m.group(2), False) or m.group(1) == 'OK'
    return res


def verdict(abroad: dict[str, list[int]], ru: dict[str, bool]) -> dict:
    """subnet — режут и соседей (бан подсети или хостера); single — соседи открываются, значит узнали именно ноду;
    mixed — по-разному; unknown — живых соседей мало, сказать нельзя."""
    seen = [ip for ip in abroad if ip in ru]
    blocked = [ip for ip in seen if not ru[ip]]
    n = len(seen)
    kind = 'unknown' if n < 2 else 'subnet' if len(blocked) >= .7 * n else 'single' if len(blocked) <= .3 * n else 'mixed'
    return {'kind': kind, 'checked': n, 'blocked': len(blocked), 'ts': int(time.time())}


NEIGH_TEXT = {'subnet': 'режут и соседей по /24 — похоже на бан подсети или хостера',
              'single': 'соседи по /24 открываются — заблокировали именно эту ноду',
              'mixed': 'часть соседей по /24 тоже недоступна', 'unknown': 'живых соседей по /24 слишком мало для вывода'}
# нода при этом не заблокирована: о ней самой вывода не делаем
NEIGH_CALM = {**NEIGH_TEXT, 'subnet': 'соседи по /24 из России не открываются', 'single': 'соседи по /24 из России открываются'}


# ───────── что именно не проходит из России ─────────
HOW_TEXT = {'ip': 'IP закрыт целиком: не открывается ни один порт',
            'port': 'закрыт только порт для клиентов, остальные открываются',
            'closed': 'порт для клиентов закрыт; закрыт ли весь IP, проверить нечем',
            'tls': 'порт открыт, но TLS-рукопожатие с именем ноды не проходит',
            'flow': 'порт и TLS проходят, а VPN — нет: соединение замораживают по поведению',
            'freeze': 'сервер отвечает, но после первых 14–24 КБ данные пропадают: режут сеть хостера'}
HOW_ORDER = ('flow', 'tls', 'port', 'closed', 'freeze', 'ip')  # от мягкого к полному бану


def how_cmd(ip: str, ports: list[int], port: int, sni: str) -> str:
    """Команда для чекера: порты ноды и TLS-рукопожатие на порту клиентов — «OK/NO ip порт» и «TLS OK|NO|NA»."""
    tls = ''
    if port in ports and re.fullmatch(r'([a-z0-9-]+\.)+[a-z][a-z0-9-]+', sni or ''):
        tls = (f'; command -v openssl >/dev/null || {{ echo "TLS NA"; exit 0; }}; '
               f'timeout 8 openssl s_client -connect {ip}:{int(port)} -servername {sni} -alpn h2 </dev/null 2>/dev/null '
               '| grep -q "BEGIN CERTIFICATE" && echo "TLS OK" || echo "TLS NO"')
    return ru_probe_cmd({ip: ports}) + tls


def how_of(out: str, port: int) -> str:
    """Ответ одного чекера → ip | port | closed | tls | flow; '' — чекер не ответил."""
    got = {int(p): s == 'OK' for s, p in re.findall(r'^(OK|NO) \S+ (\d+)', out or '', re.M)}
    if not got:
        return ''
    others = [ok for p, ok in got.items() if p != port]
    if not any(got.values()):
        return 'ip' if others and len(got) > 1 else 'closed'
    if port not in got:       # у ноды только UDP (Hysteria2): по TCP виден лишь сам сервер
        return 'flow'
    if not got[port]:
        return 'port'
    return 'tls' if 'TLS NO' in out else 'flow'


def how_vote(hows: list[str]) -> str:
    """Общий ответ чекеров: чаще всего встретившийся, поровну — более мягкий (полный бан объявляем, только если уверены)."""
    hows = [h for h in hows if h]
    return max(sorted(set(hows), key=HOW_ORDER.index), key=hows.count) if hows else ''


def clusters(blocks: list[dict], key: str, window: float = 86400) -> list[dict]:
    """Блокировки, случившиеся почти одновременно (в пределах window) в одной сети key (net24/asn): признак бана пачкой."""
    out = []
    by: dict[str, list[dict]] = {}
    for b in sorted(blocks, key=lambda b: b['start']):
        if b.get(key):
            by.setdefault(b[key], []).append(b)
    for k, bs in by.items():
        run = [bs[0]]
        for b in bs[1:] + [None]:
            if b is not None and b['start'] - run[-1]['start'] <= window:
                run.append(b)
                continue
            if len({x['addr'] for x in run}) >= 2:
                out.append({'key': k, 'n': len({x['addr'] for x in run}), 'start': int(run[0]['start']),
                            'nodes': sorted({x.get('who') or x.get('name') or x['addr'] for x in run})[:10]})
            if b is not None:
                run = [b]
    return sorted(out, key=lambda c: -c['start'])


AI_SYSTEM = """Ты аналитик сети VPN-нод (Xray VLESS, панель Remnawave), которые блокирует ТСПУ в России: нода
перестаёт работать из России. Тебе дают статистику бота: частоту блокировок на ноду в месяц в разных
разрезах (хостер, ASN, подсеть /24, локация, тариф, порт для клиентов, TLS-отпечаток, «уникальные настройки»,
есть ли на ноде Hysteria2 — второй протокол на UDP того же IP),
пачки блокировок в одной сети за сутки, проверки соседей по /24 из России (subnet — соседей режут тоже, single — только ноду)
и последние блокировки со снимком ноды (пользователи онлайн, возраст).

Как считано. Блокировка — нода включена и панель её видит, а из России она не открывается дольше 3 часов и онлайн на ней просел
(usual — обычный онлайн для этих часов, online — каким он был; null — не измеряли). Отдельно, в rate не входят:
- partial — частичная блокировка: не открывается только у части чекеров; calm — чекеры ноду не видят, а онлайн не просел: сомнительно;
  fresh — началось меньше 3 часов назад; outages — лежал сам сервер (его не видела и панель): дело в хостере или аренде, не в блокировке.
- who — ноды этой строки («имя · группа», через двоеточие — сколько раз блокировали). Называй ноды по именам и с группой, а не
  одним IP или числом: владелец не помнит, что на каком адресе.
Блокировка — это ЭПИЗОД: записи одной ноды с перерывом меньше 6 часов склеены, flaps — лишние мигания внутри них.
- rate — баны на ноду в месяц, только по нодам с известным временем работы (rated банов за months нодо-месяцев).
  rate_lo–rate_hi — где лежит настоящая частота. Если диапазоны двух строк перекрываются, разницы между ними НЕТ — не пиши, что она есть.
- mark: often / rare — чаще или реже остальных, и это не случайность. Без mark — выделять строку нельзя.
- how — что именно не проходило из России, когда ноду заблокировали: ip — закрыт весь адрес (порт, SNI и маскировка ни при чём,
  помогает только новый IP или CDN), port — только порт клиентов, closed — порт закрыт, про весь IP неизвестно, tls — режут
  рукопожатие с этим SNI, flow — рукопожатие проходит, а туннель замораживают (дело в транспорте и числе соединений). Пусто — не проверяли.
- foreign — баны нод, у которых время работы неизвестно: в rate они не входят, сравнивать по ним нельзя.
- blips — пропадания короче 3 часов, прошедшие сами: сбои маршрута или чекера, не баны.
- dirty — бан в первые часы после установки: IP достался уже заблокированным.
- alive30 — сколько процентов нод доживает 30 дней без бана, с учётом тех, кого не банили.
- mass — ноды из разных сетей пропали почти одновременно. Это общая причина, а не хостер и не страна: сломалась проверка (подписка
  чекеров кончилась, группу перестали проверять — тогда lost больше нуля) или утёк список нод. Чекеры опрашивают все ноды одним
  циклом раз в несколько минут, поэтому одинаковое время начала до секунды — НЕ доказательство утечки. Назови обе версии.
Ноды одной сети, мигающие вместе, — скорее связность хостера, чем бан. Если признак (порт, отпечаток, Hysteria2) совпадает
с хостером у всех нод разреза, их влияние не разделить — скажи это прямо.

Найди, что сильнее всего связано с блокировками. Правила:
- Опирайся только на данные. Мало наблюдений — так и скажи, не выдумывай. high — только при mark и rated от 5.
- Отличай корреляцию от причины; оценивай уверенность: high / medium / low.
- Возможные причины: бан подсети/хостера, детект по трафику (одинаковые параметры, нагрузка), утечка подписки (баны пачкой
  разных хостеров в один день), нестандартные порты. Проверь каждую на данных.
- Советы — конкретные и выполнимые в боте: сменить хостера/локацию, включить уникальные настройки, распределить пользователей и т.п.
Пиши коротко и простыми словами, для владельца сети, а не аналитика: без названий полей (rate, episodes, end: null) и unix-времени —
даты словами («8 декабря»). evidence — до 200 знаков. findings и actions — не больше 4, need_data — не больше 2.
Отвечай по-русски. Ответ — строго JSON: {"summary": "2–4 предложения", "findings": [{"factor": "…", "evidence": "цифры из данных",
"confidence": "high|medium|low"}], "actions": ["…"], "need_data": ["чего не хватает для уверенного вывода"]}"""


def no_addr(who) -> str:
    """Имя ноды для нейросети: если вместо имени известен только адрес — без IP и полного домена."""
    t = re.sub(r'(\d+\.\d+)\.\d+\.\d+', r'\1.x.x', str(who or ''))
    return re.sub(r'\b([a-z0-9-]+)(?:\.[a-z0-9-]+)*\.[a-z]{2,}\b', r'\1', t, flags=re.I)


def ai_data(stats: dict, recent: list[dict]) -> dict:
    """Сжатые данные для нейросети: таблицы без лишних полей и до 40 последних блокировок."""
    from .blockstats import episodes
    keep = ('label', 'nodes', 'months', 'rated', 'rate', 'rate_lo', 'rate_hi', 'mark', 'foreign', 'flaps', 'blips', 'partial', 'calm', 'outages', 'dirty', 'subnet', 'alive30', 'hours')
    tables = {k: [{f: r.get(f) for f in keep} for r in v[:15]] for k, v in stats.items() if isinstance(v, list) and k not in ('clusters', 'mass')}
    for k in ('locations', 'hosters', 'nets'):   # какие именно ноды: с блокировками — все с числом, остальные — для полноты
        for row, r in zip(tables.get(k) or (), stats[k]):
            w = r.get('who') or []
            row['who'] = [f'{no_addr(x["name"])}: {x["bans"]}' if x['bans'] else no_addr(x['name']) for x in w[:15]] + ([f'и ещё {len(w) - 15}'] if len(w) > 15 else [])
    return {'partial': stats.get('partial'), 'calm': stats.get('calm'), 'fresh': stats.get('fresh'), 'days': stats.get('days'), 'total_episodes': stats.get('total_episodes'), 'total_records': stats.get('total'),
            'flapping_episodes': stats.get('flapping'), 'blips': stats.get('blips'), 'foreign': stats.get('foreign'),
            'overall': {f: (stats.get('overall') or {}).get(f) for f in keep}, 'mass': [{**m, 'nodes': [no_addr(x) for x in m['nodes']]} for m in stats.get('mass', [])[:10]], 'tables': tables,
            'clusters': [{**m, 'nodes': [no_addr(x) for x in m['nodes']]} for m in stats.get('clusters', [])[:15]], 'neighbors': stats.get('neighbors', {}), 'how': stats.get('how', {}),
            'recent': [{'who': no_addr(b.get('who') or b.get('name'))} | {k: b.get(k) for k in ('start', 'holder', 'asn', 'net24', 'location', 'config', 'port', 'fp',
                                             'stealth', 'users', 'born', 'cause', 'neigh', 'how', 'hy2', 'end', 'fix', 'n', 'lost', 'usual', 'online')}
                       for b in episodes(recent)[-40:]]}


def ai_input(stats: dict, recent: list[dict], question: str = '') -> str:
    q = question.strip()[:1000] or 'Что приводит к блокировкам нод и что сделать в первую очередь?'
    return q + '\n\n<<<DATA\n' + json.dumps(ai_data(stats, recent), ensure_ascii=False, default=str) + '\nDATA>>>'


def export(store, ps: list[dict], days: int) -> dict:
    """Всё для разбора вручную: полная история блокировок (все поля), сводные таблицы, ровно те данные и инструкция,
    что уходят нейросети, и её последний ответ. Время — unix-секунды; сеть нод — из кэша."""
    from . import blockstats as bs
    from . import selfupdate as su
    res, blocks, missing = collect(store, ps, days)
    try:
        ai_last = json.loads(store.get('banlab_ai') or 'null')
    except ValueError:
        ai_last = None
    return {'format': 'bobr-nodes/blocks-export', 'version': 3, 'bot_version': su.current(),
            'generated_at': int(time.time()), 'days': days, 'groups': [{'id': p['id'], 'name': p.get('name') or ''} for p in ps],
            'stats': res, 'episodes': bs.episodes(blocks), 'blocks': blocks, 'nodes_without_network_info': missing,
            'ai': {'system_prompt': AI_SYSTEM, 'input': ai_data(res, blocks), 'last_answer': ai_last}}


def ai_clean(raw: dict) -> dict:
    conf = {'high', 'medium', 'low'}
    return {'summary': str(raw.get('summary') or '')[:2000],
            'findings': [{'factor': str(f.get('factor') or '')[:300], 'evidence': str(f.get('evidence') or '')[:600],
                          'confidence': f.get('confidence') if f.get('confidence') in conf else 'low'}
                         for f in (raw.get('findings') or []) if isinstance(f, dict)][:10],
            'actions': [str(x)[:500] for x in (raw.get('actions') or [])][:10],
            'need_data': [str(x)[:500] for x in (raw.get('need_data') or [])][:8]}


def collect(store, ps: list[dict], days: int) -> tuple[dict, list[dict], list[str]]:
    """Статистика блокировок групп ps за days дней: (итоги, блокировки, IP нод без данных о сети в кэше).
    Ноды — поставленные ботом (и убранные — до момента, когда их убрали) и остальные ноды панелей: по ним известно, сколько
    бот за ними следил. Порт и отпечаток — с хостов из кэша панели, иначе из последней блокировки.
    Блокировка, за которой перестали следить (проверку группы выключили, чекеры не отвечают), — lost: чем она кончилась,
    неизвестно, концом считаем последнюю проверку."""
    from . import blockstats as bs
    from . import services as svc
    from .pcache import CACHE
    now = time.time()
    since = now - days * 86400
    many = len(ps) > 1
    titles: dict[tuple, str] = {}  # (группа, адрес) → имя ноды в панели

    def who(p: dict, *addrs: str, name: str = '') -> str:
        n = name or next((titles[(p['id'], a)] for a in addrs if titles.get((p['id'], a))), '') or next((a for a in addrs if a), '')
        return f'{n} · {p.get("name") or ""}' if many else n
    for p in ps:
        for st in store.mon_all(f'{p["id"]}:').values():
            if st.get('addr') and st.get('name'):
                titles[(p['id'], st['addr'])] = st['name']
        for n in CACHE.peek(p, 'nodes') or []:
            titles[(p['id'], n.get('address'))] = n.get('name') or ''
    nodes: dict[tuple, dict] = {}
    missing = []
    pids = [p['id'] for p in ps]
    blocks = store.blocks(since, pids)
    by_pid = {p['id']: p for p in ps}
    for b in blocks:
        b.update(who=who(by_pid[b['pid']], b['addr'], name=b.get('name') or ''), group=by_pid[b['pid']].get('name') or '')
    checked: dict[tuple, float] = {}
    for p in ps:
        for key, st in store.mon_all(f'{p["id"]}:').items():
            checked[(p['id'], st.get('addr') or key.split(':', 1)[1])] = float(st.get('checked_at') or 0)
    for b in blocks:
        last = checked.get((b['pid'], b['addr']), b['start'])  # состояния нет — следить перестали
        if b.get('end') is None and now - last > LOST:
            b.update(end=max(last, b['start']), lost=True)
    until = {}  # когда группу проверяли последний раз: дальше ноды без присмотра, их время не считается
    for (pid, _), t in checked.items():
        until[pid] = max(until.get(pid, 0), t)
    snap: dict[tuple, dict] = {}  # последняя блокировка ноды: порт и отпечаток, если хоста уже нет
    for b in blocks:
        snap[(b['pid'], b['addr'])] = snap.get((b['pid'], b['addr']), {}) | {k: b.get(k) for k in ('port', 'fp') if b.get(k) not in (None, '')}

    def net_of(ip: str) -> dict:
        info = cached_info(store, ip, fetch=False)
        if info is None and is_public(ip):
            missing.append(ip)
        return {'asn': (info or {}).get('asn') or None, 'holder': (info or {}).get('holder') or '', 'net24': net24(ip) or None}
    for p in ps:
        hosts = sorted(CACHE.peek(p, 'hosts') or [], key=lambda x: bool(x.get('isHidden')))
        seen_to = until.get(p['id']) or now
        stop = seen_to if now - seen_to > LOST else None

        def host_of(names: set) -> dict:
            h = next((x for x in hosts if x.get('address') in names), None)
            if h:
                return {'port': h.get('port'), 'fp': h.get('fingerprint') or None}
            h = next((snap[(p['id'], a)] for a in names if (p['id'], a) in snap), {})
            return {'port': h.get('port'), 'fp': h.get('fp') or None}
        mine: set[str] = set()
        for j in store.done_jobs(p['id']):
            d = j['data']
            if not d.get('ip') or d.get('kind') in svc.SERVICE_KINDS:
                continue
            names = {d['ip'], d.get('domain')} - {None, ''}
            mine |= names
            died = d.get('removed_at') if d.get('removed') else None
            if d.get('removed') and (not died or died < since):  # убрана давно или неизвестно когда
                continue
            # установлена — по созданию задачи: updated_at сдвигает любая правка, у убранной ноды это время удаления
            span = (float(j['created_at']), min(filter(None, (died, stop)), default=None))
            old = nodes.get((p['id'], d['ip']))
            spans = list(old['spans']) if old else []
            if spans and spans[-1][1] is None:   # переустановка на том же сервере: нода не прерывалась
                span = (spans.pop()[0], span[1])
            nodes[(p['id'], d['ip'])] = {'who': who(p, d.get('domain') or '', d['ip']), 'addrs': sorted(names | set(old['addrs'] if old else ())), 'spans': [*spans, span],
                'location': d.get('location') or '', 'loc_name': d.get('loc_name') or '', 'flag': d.get('flag') or '',
                'config': svc.config_label(store, d), 'hoster': store.get(f'hoster:{p["id"]}:{d.get("domain") or d["ip"]}'),
                **net_of(d['ip']), **host_of(names), 'stealth': int(bool((d.get('host') or {}).get('stealth'))), 'hy2': int(bool(d.get('hy2')))}
        for w in store.watched(p['id'], since):  # ноды, которые ставил не бот
            if w['addr'] in mine or w['ip'] and w['ip'] in mine:
                continue
            key, names = (p['id'], 'w', w['addr']), {w['addr'], w['ip']} - {''}
            if key in nodes:
                nodes[key]['spans'].append((w['start'], w['last']))
                continue
            nodes[key] = {'who': who(p, w['addr'], w['ip']), 'addrs': sorted(names), 'spans': [(w['start'], w['last'])], 'watched': True, 'location': w['country'].lower(),
                          'loc_name': '', 'flag': '', 'config': 'поставлены не ботом', 'hoster': store.get(f'hoster:{p["id"]}:{w["addr"]}'),
                          **net_of(w['ip']), **host_of(names)}
    return bs.summarize(blocks, list(nodes.values()), now, days), blocks, list(dict.fromkeys(missing))


async def ai_report(store, gemini, ps: list[dict], days: int = 90, question: str = '') -> dict:
    """Разбор нейросетью: данные — collect, ответ сохраняется в настройке banlab_ai (его показывает статистика)."""
    res, blocks, missing = await asyncio.to_thread(collect, store, ps, days)
    if missing:  # перед разбором — дособрать сети, иначе разрезы по хостерам неполные
        for ip in missing[:100]:
            await asyncio.to_thread(cached_info, store, ip)
        res, blocks, _ = await asyncio.to_thread(collect, store, ps, days)
    raw = await gemini.ask(AI_SYSTEM, [{'role': 'user', 'text': ai_input(res, blocks, question)}])
    out = {**ai_clean(raw), 'ts': int(time.time()), 'question': question[:1000], 'calc': 2, 'blocks': res.get('total_episodes', res['total'])}
    store.set('banlab_ai', json.dumps(out, ensure_ascii=False))
    return out


def ai_text(r: dict) -> str:
    """Отчёт нейросети для Telegram (HTML)."""
    import html
    mark = {'high': '🔴', 'medium': '🟠', 'low': '⚪'}
    lines = ['🧠 <b>Разбор блокировок</b>', html.escape(r['summary'])]
    if r['findings']:
        lines.append('')
        lines += [f"{mark[f['confidence']]} <b>{html.escape(f['factor'])}</b> — {html.escape(f['evidence'])}" for f in r['findings'][:6]]
    if r['actions']:
        lines += ['', '<b>Что сделать:</b>'] + ['• ' + html.escape(a) for a in r['actions'][:5]]
    if r['need_data']:
        lines += ['', '<i>Для уверенности не хватает: ' + html.escape('; '.join(r['need_data'][:3])) + '</i>']
    return '\n'.join(lines)[:4000]
