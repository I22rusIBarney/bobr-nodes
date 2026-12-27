"""Сайт-донор для REALITY и прокси-приманки: настоящий чужой сайт в той же сети, что и сервер.

Кто зайдёт на ноду без ключа, увидит донора, поэтому важно, чтобы донор был живым сайтом, а не заглушкой: у недорогих
хостеров половина соседей по подсети — чужие VPN с такими же приманками. Скан идёт с самого сервера (SCAN, только
стандартная библиотека Python), решение — здесь: judge() отсеивает заглушки, панели и имена серверов, facts() узнаёт
возраст домена, почту и место в рейтинге Tranco, best() выбирает лучшего. Крупные бренды не берём никогда: их имя на IP
чужого хостера — заметное несоответствие."""
from __future__ import annotations

import base64
import ipaddress
import json
import re
import shlex
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

from . import engine

MARK = 'BOBR_DONOR'
ADVISER = None       # нейросеть, которая смотрит на прошедших проверку (disguise.picker); ставит main
POLICY = None        # (ip) → имя хостера, который запрещает чужие сайты, или '' (own_only_rule); ставит main
OWN_ONLY = 'Astra'   # настройка own_site_only по умолчанию: хостеры через запятую
WIDE = 3            # сколько ещё /24 той же сети смотрим, если в своей никого: больше — уже похоже на сканирование
CHECK = 10          # о скольких лучших узнаём возраст домена, почту и рейтинг
YEAR = 365 * 86400
PANEL_PORTS = (2222, 2053, 54321, 62050)  # API ноды Remnawave, панели 3x-ui и Marzban
# «бренды»: сайт крупной компании на IP мелкого хостера — несоответствие, которое видно по адресу
BRANDS = re.compile(r'(^|[.-])(google|gstatic|youtube|microsoft|azure|bing|apple|icloud|amazon|aws|cloudflare|facebook|'
                    r'instagram|whatsapp|telegram|yandex|samsung)([.-]|$)|(^|\.)(vk\.com|mail\.ru)$')
# слова, которые выдают прокси, — в имени, заголовке или тексте страницы
VPN_NAME = re.compile(r'vpn|proxy|xray|reality|v2ray|vless|vmess|tunnel|shadow|wireguard|amnezia|outline|remna|marzban|hiddify')
VPN_TEXT = re.compile(r'\bvpn\b|\bвпн\b|vless|vmess|v2ray|\bxray\b|shadowsocks|wireguard|amnezia|remnawave|marzban|marzneshin|'
                      r'hiddify|3x-ui|x-ui|trojan-go|sing-box|pok[eé]habitat|\bквн\b|обход\w* блокировок', re.I)
# имя сервера, а не сайта: de1.…, nl-2.…, node3.…, mail.…, vds12345.…
HOST_NAME = re.compile(r'^((s|srv|server|node|vps|vds|host|edge|relay|panel|sub|cdn|gw|exit|entry|test|dev|stage|staging|api|git|'
                       r'mail|webmail|smtp|imap|pop|mx|ns|cpanel|whm|webdisk|autodiscover|autoconfig|pma|ftp)[-_]?\d*|'
                       r'[a-z]{2,3}[-_]?\d{1,4}|[a-z]{2,3}[-_](node|srv|vps|edge)\d*|\d+|(vds|vps|host|server|srv|ip|static)[-_]?\d[\w-]*)$')
CC = set('at au be bg br ca ch cy cz de dk ee es fi fr gb ge gr hk hr hu ie il in is it jp kr kz lt lu lv md nl no pl pt ro rs ru '
         'se sg si sk tr ua uk us usa swe ger pol fin can'.split())
STUB = re.compile(r'welcome to (nginx|caddy|openresty|centos)|nginx (http server )?test page|apache2? .{0,40}(default|works|test page)|'
                  r'^it works|index of /|default (web )?(page|site)|coming soon|under construction|maintenance|domain .{0,30}(parked|for sale)|'
                  r'website is (not|currently)|site not found|account suspended|скоро открыт|в разработке|сайт .{0,20}(не найден|отключ)|'
                  r'plesk|cpanel|ispmanager|fastpanel|hestia|vestacp|aapanel|cyberpanel|directadmin|proxmox|portainer|grafana|'
                  r'phpmyadmin|roundcube|nextcloud|gitlab|keycloak|webmin|^(log ?in|sign ?in|вход|авторизация|login page)\b|'
                  r'^(404|403|401|400|50\d|error|ошибка)\b', re.I)
# сервисы, где поддомен берёт кто угодно: возраст, почта и рейтинг — их, а не сайта на поддомене
SHARED = set('''isgood.host duckdns.org chickenkiller.com mooo.com crabdance.com strangled.net ignorelist.com jumpingcrab.com twilightparadox.com
us.to uk.to my.to afraid.org no-ip.org no-ip.com no-ip.biz ddns.net hopto.org zapto.org sytes.net myftp.org myftp.biz servebeer.com servehttp.com
redirectme.net serveo.net ddns.me dynu.net dynv6.net dedyn.io freeddns.org accesscam.org gleeze.com camdvr.org loseyourip.com kozow.com ooguy.com
theworkpc.com giize.com casacam.net nip.io sslip.io traefik.me eu.org is-a.dev js.org pp.ua eu.cc github.io gitlab.io pages.dev workers.dev web.app
firebaseapp.com netlify.app vercel.app onrender.com fly.dev herokuapp.com surge.sh glitch.me repl.co replit.app ngrok.io ngrok.app ngrok-free.app
trycloudflare.com loca.lt wixsite.com weebly.com wordpress.com blogspot.com tilda.ws ucoz.ru ucoz.net narod.ru 000webhostapp.com infinityfreeapp.com
rf.gd epizy.com altervista.org synology.me myqnapcloud.com keenetic.pro keenetic.link keenetic.name mywire.org webredirect.org'''.split())
CROWD = 3           # столько разных поддоменов одного домена на разных IP соседей — тоже общий сервис
SECOND = {'co', 'com', 'net', 'org', 'gov', 'edu', 'ac', 'or', 'ne', 'go', 'in'}


def base_of(name: str) -> str:
    """Домен, который регистрируют: www.shop.co.uk → shop.co.uk (упрощённо, без полного списка суффиксов)."""
    p = name.lower().rstrip('.').split('.')
    return '.'.join(p[-3:] if len(p) > 2 and p[-2] in SECOND and len(p[-1]) == 2 else p[-2:])


def crowds(cs: list[dict]) -> set[str]:
    """Домены, чьи поддомены стоят сразу у нескольких соседей: их раздают разным людям, хоть домена и нет в списке."""
    by: dict[str, dict] = {}
    for c in cs:
        n = c.get('name') or ''
        if n and n not in (base_of(n), 'www.' + base_of(n)):
            by.setdefault(base_of(n), {})[c.get('ip')] = n
    return {b for b, ips in by.items() if len(set(ips.values())) >= CROWD}


def shared_of(name: str, more: set[str] = frozenset()) -> str:
    """Общий сервис, на поддомене которого стоит сайт; '' — у сайта свой домен."""
    p = name.lower().rstrip('.').split('.')
    for i in range(1, len(p) - 1):
        d = '.'.join(p[i:])
        if (d in SHARED or d in more) and p[:i] != ['www']:
            return d
    return ''


def name_bad(name: str) -> str:
    """Почему имя не годится в доноры; '' — годится."""
    if not re.fullmatch(r'(?=.{4,253}$)([a-z0-9-]{1,63}\.)+[a-z][a-z0-9-]{1,62}', name):
        return 'не имя сайта'
    if BRANDS.search(name):
        return 'крупный бренд'
    if VPN_NAME.search(name):
        return 'имя похоже на VPN'
    first = name.split('.')[0]
    sub = name != base_of(name)
    if sub and (HOST_NAME.match(first) or first in CC):
        return 'имя сервера, а не сайта'
    if re.search(r'\d{1,3}[-.]\d{1,3}[-.]\d{1,3}[-.]\d{1,3}', name):
        return 'техническое имя хостера'
    return ''


# ───────── скан с сервера ─────────
SCAN = r'''
import base64, concurrent.futures as cf, hashlib, json, re, socket, ssl, subprocess, sys
A = json.loads(base64.b64decode(sys.argv[1]))
PORT = A.get("port", 443)
def ctx(verify, alpn):
    c = ssl.create_default_context()
    if not verify:
        c.check_hostname = False
        c.verify_mode = ssl.CERT_NONE
    c.minimum_version = ssl.TLSVersion.TLSv1_3
    c.set_alpn_protocols(alpn)
    return c
def names(der):
    pem = ssl.DER_cert_to_PEM_cert(der)
    o = subprocess.run(["openssl", "x509", "-noout", "-issuer", "-ext", "subjectAltName"], input=pem, capture_output=True, text=True, timeout=5).stdout
    return [x.lower() for x in re.findall(r"DNS:([^,\s]+)", o)], bool(re.search(r"Let's Encrypt|ZeroSSL|Google Trust|Buypass", o))
def grab(ip):
    """Сосед с TLS 1.3 и HTTP/2: имена из его сертификата."""
    try:
        with socket.create_connection((ip, PORT), 3) as s:
            s.settimeout(4)
            with ctx(False, ["h2", "http/1.1"]).wrap_socket(s) as t:
                if t.selected_alpn_protocol() != "h2":
                    return None
                ns, free = names(t.getpeercert(True))
        return ip, ns, free
    except Exception:
        return None
def resolves(name, ip):
    try:
        return ip in {x[4][0] for x in socket.getaddrinfo(name, PORT, socket.AF_INET, socket.SOCK_STREAM)}
    except Exception:
        return False
def h2(name, ip):
    with socket.create_connection((ip, PORT), 5) as s:
        s.settimeout(6)
        with ctx(True, ["h2", "http/1.1"]).wrap_socket(s, server_hostname=name) as t:
            return t.selected_alpn_protocol() == "h2"
def x25519(name, ip):
    """REALITY берёт у донора рукопожатие с X25519: без него клиенты не подключатся."""
    o = subprocess.run(["openssl", "s_client", "-connect", "%s:%d" % (ip, PORT), "-servername", name, "-tls1_3", "-groups", "X25519"],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=8).stdout
    return "BEGIN CERTIFICATE" in o
def page(name, ip):
    with socket.create_connection((ip, PORT), 5) as s:
        s.settimeout(8)
        with ctx(True, ["http/1.1"]).wrap_socket(s, server_hostname=name) as t:
            t.sendall(("GET / HTTP/1.1\r\nHost: %s\r\nUser-Agent: Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0\r\n"
                       "Accept: text/html,*/*;q=0.8\r\nAccept-Encoding: identity\r\nConnection: close\r\n\r\n" % name).encode())
            b = b""
            while len(b) < 300000:
                try:
                    x = t.recv(65536)
                except (socket.timeout, ssl.SSLError):
                    break
                if not x:
                    break
                b += x
    head, _, body = b.partition(b"\r\n\r\n")
    head = head.decode("latin-1")
    loc = re.search(r"(?im)^location:\s*(\S+)", head)
    return int(head.split(" ", 2)[1]), loc.group(1) if loc else "", body
def look(ip, ns, free):
    seen = []
    for n in ns:
        n = n[2:] if n.startswith("*.") else n
        for x in (n, "www." + n) if n.count(".") == 1 else (n,):
            if x not in seen:
                seen.append(x)
    # сначала имена покороче: главный сайт, а не поддомены
    for n in sorted(seen, key=lambda x: (x.count("."), len(x)))[:12]:
        if n in A["skip"] or not resolves(n, ip):
            continue
        try:
            if not h2(n, ip):
                continue
            code, loc, body = page(n, ip)
            m = re.match(r"https://([^/:]+)/?$", loc.lower())
            if code in (301, 302, 307, 308) and m and m.group(1) != n and resolves(m.group(1), ip):
                n = m.group(1)
                if not h2(n, ip):
                    continue
                code, loc, body = page(n, ip)
            if not x25519(n, ip):
                continue
        except Exception:
            continue
        t = body.decode("utf-8", "replace")
        title = re.search(r"(?is)<title[^>]*>(.*?)</title>", t)
        plain = re.sub(r"\s+", " ", re.sub(r"(?s)<[^>]+>", " ", re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", t))).strip()
        ports = []
        for p in A["ports"]:
            try:
                socket.create_connection((ip, p), 1.5).close()
                ports.append(p)
            except Exception:
                pass
        return {"ip": ip, "name": n, "code": code, "title": re.sub(r"\s+", " ", title.group(1)).strip()[:150] if title else "",
                "size": len(body), "text": plain[:1500], "words": len(plain.split()), "links": len(set(re.findall(r'href="(/[^"#]+|https?://[^"#]+)"', t))),
                "scripts": len(re.findall(r"(?i)<script", t)), "hash": hashlib.sha1(re.sub(r"\d+", "", plain).encode()).hexdigest()[:16],
                "free": free, "ports": ports}
    return {"ip": ip, "name": (seen or [""])[0], "code": 0}
ips = [n + "." + str(i) for n in A["nets"] for i in range(1, 255) if n + "." + str(i) != A["ip"]] if A.get("nets") else A["ips"]
with cf.ThreadPoolExecutor(48) as ex:
    got = [x for x in ex.map(grab, ips) if x]
with cf.ThreadPoolExecutor(16) as ex:
    for r in ex.map(lambda g: look(*g), got[:120]):
        print("DONOR " + json.dumps(r, ensure_ascii=True))
print("DONOR_END %d" % len(got))
'''


def scan_cmd(ip: str, nets: list[str], skip: set[str] = frozenset(), only: list[str] | None = None, port: int = 443) -> str:
    """Команда для сервера: пройти подсети nets («203.0.113») и описать найденные сайты строками «DONOR {json}»."""
    arg = {'ip': ip, 'nets': nets, 'ips': only or [], 'skip': sorted(skip), 'ports': PANEL_PORTS, 'port': port}
    b64 = lambda s: base64.b64encode(s.encode()).decode()  # noqa: E731
    need = '; '.join(f'command -v {c} >/dev/null || (apt-get update -qq; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq {c}) >/dev/null 2>&1'
                     for c in ('python3', 'openssl'))
    return (f'{MARK}=scan; {need}; F=$(mktemp) && echo {b64(SCAN)} | base64 -d > "$F" && '
            f'timeout 200 python3 -I "$F" {shlex.quote(b64(json.dumps(arg)))} 2>/dev/null; rm -f "$F"; true')


def parse(out: str) -> list[dict]:
    res = []
    for line in engine.strip_ansi(out or '').splitlines():
        if line.startswith('DONOR {'):
            try:
                x = json.loads(line[6:])
            except ValueError:
                continue
            if isinstance(x, dict) and isinstance(x.get('name'), str):
                res.append(x)
    return res


# ───────── отбор ─────────
def judge(c: dict, twins: set[str] = frozenset(), own: set[str] = frozenset()) -> str:
    """Почему сайт не годится в доноры; '' — годится. twins — отпечатки страниц, одинаковых у разных доменов (шаблон),
    own — свои домены: прятаться под собственную ноду нельзя."""
    name = c.get('name') or ''
    why = name_bad(name)
    if why:
        return why
    if base_of(name) in own:
        return 'свой домен'
    if not c.get('code'):
        return 'по имени не открывается'
    if c['code'] != 200:
        return f'главная отвечает {c["code"]}'
    text = f'{c.get("title", "")} {c.get("text", "")}'
    if VPN_TEXT.search(text):
        return 'страница про VPN'
    if STUB.search(c.get('title') or '') or STUB.search((c.get('text') or '')[:200]):
        return 'заглушка или панель'
    if c.get('ports'):
        return 'открыты порты VPN-панели'
    if c.get('hash') in twins:
        return 'шаблонная страница: такая же у другого домена'
    if c.get('words', 0) < 40 and not (c.get('scripts', 0) >= 2 and c.get('size', 0) > 1500):
        return 'почти пустая страница'
    return ''


def twins_of(cs: list[dict]) -> set[str]:
    by: dict[str, set] = {}
    for c in cs:
        if c.get('hash') and c.get('code') == 200:
            by.setdefault(c['hash'], set()).add(base_of(c['name']))
    return {h for h, ds in by.items() if len(ds) > 1}


def facts(name: str, get=None) -> dict:
    """Что известно о домене снаружи: age — сколько секунд назад зарегистрирован, mx — есть ли почта, rank — место в
    рейтинге Tranco. Не узнали — ключа нет: молчание справочника не вина сайта."""
    get = get or (lambda url, headers=None: httpx.get(url, timeout=8, follow_redirects=True, headers=headers))
    d, out = base_of(name), {}

    def ask(url, headers=None):
        try:
            r = get(url, headers)
            return r.json() if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            return None
    x = ask(f'https://rdap.org/domain/{d}')
    for e in (x or {}).get('events') or []:
        if e.get('eventAction') == 'registration':
            m = re.match(r'(\d{4})-(\d\d)-(\d\d)', str(e.get('eventDate') or ''))
            if m:
                out['age'] = time.time() - time.mktime((int(m[1]), int(m[2]), int(m[3]), 0, 0, 0, 0, 0, 0))
    x = ask(f'https://cloudflare-dns.com/dns-query?name={d}&type=MX', {'accept': 'application/dns-json'})
    if x is not None and x.get('Status') in (0, 3):
        out['mx'] = any(a.get('type') == 15 and str(a.get('data', '')).split()[-1:] != ['.'] for a in x.get('Answer') or [])
    x = ask(f'https://tranco-list.eu/api/ranks/domain/{d}')
    if x is not None and isinstance(x.get('ranks'), list):
        ranks = [r['rank'] for r in x['ranks'] if isinstance(r, dict) and isinstance(r.get('rank'), int)]
        out['rank'] = min(ranks) if ranks else 0
    return out


def score(c: dict, f: dict, near: str = '') -> float:
    """Чем больше похож на обычный сайт, которым пользуются, тем выше."""
    s = min(c.get('words', 0) / 300, 1.5) + min(c.get('links', 0) / 20, 1.5) - (3 if f.get('shared') else 0)
    s += .5 if not c.get('free', True) else 0           # платный сертификат — заглушке он ни к чему
    s += .5 if near and c['ip'].startswith(near + '.') else 0
    age = f.get('age')
    if age is not None:
        s += 3 if age > 3 * YEAR else 2 if age > YEAR else 0 if age > YEAR / 3 else -3
    s += 2 if f.get('mx') else 0
    s += 3 if f.get('rank') else 0
    return round(s, 2)


def solid(f: dict) -> bool:
    """Есть ли подтверждение, что сайтом живут: домену больше года, у него почта или он в рейтинге. Справочники
    не ответили вовсе — судим только по странице. Поддомен общего сервиса не подтверждён ничем."""
    if (f or {}).get('shared'):
        return False
    return not f or bool(f.get('rank') or f.get('age', 0) > YEAR or f.get('mx') and f.get('age', YEAR) > YEAR / 3)


def about(c: dict, f: dict) -> str:
    """Чем хорош донор — для журнала."""
    parts = [f'«{c["title"][:60]}»' if c.get('title') else '']
    if f.get('shared'):
        parts.append(f'поддомен общего сервиса {f["shared"]}')
    if f.get('age'):
        y = int(f['age'] / YEAR)
        parts.append(f'домену {y} ' + ('год' if y % 10 == 1 and y % 100 != 11 else 'года' if y % 10 in (2, 3, 4) and y % 100 not in (12, 13, 14) else 'лет')
                     if y else 'домену меньше года')
    if f.get('mx'):
        parts.append('есть почта')
    if f.get('rank'):
        parts.append(f'{f["rank"]}-е место в рейтинге Tranco')
    return ', '.join(p for p in parts if p)


def wide_nets(ip: str, get=None, limit: int = WIDE) -> list[str]:
    """Ближайшие /24 той же автономной системы, кроме своей: по анонсам RIPEstat. Не узнали — []."""
    get = get or (lambda url, params: httpx.get(url, params=params, timeout=15).json())
    ripe, src = 'https://stat.ripe.net/data', {'sourceapp': 'bobr-nodes'}
    try:
        asns = (get(f'{ripe}/network-info/data.json', {**src, 'resource': ip}).get('data') or {}).get('asns') or []
        ps = (get(f'{ripe}/announced-prefixes/data.json', {**src, 'resource': f'AS{asns[0]}'}).get('data') or {}).get('prefixes') or [] if asns else []
    except (httpx.HTTPError, ValueError, AttributeError):
        return []
    me = int(ipaddress.ip_address(ip)) >> 8
    near = set()
    for p in ps:
        try:
            n = ipaddress.ip_network(p.get('prefix'))
        except (ValueError, AttributeError):
            continue
        if n.version != 4 or n.prefixlen > 24:
            continue
        a, b = int(n.network_address) >> 8, int(n.broadcast_address) >> 8
        at = min(max(me, a), b)  # ближайшая к своей /24 точка анонса и её окрестность
        near |= set(range(max(a, at - limit), min(b, at + limit) + 1))
    near.discard(me)
    return [str(ipaddress.ip_address(x << 8)).rsplit('.', 1)[0] for x in sorted(near, key=lambda x: (abs(x - me), x))[:limit]]


def own_only(ip: str) -> str:
    """Хостер, у которого нельзя показывать чужой сайт и сканировать соседей, — только свой сайт. '' — можно."""
    return POLICY(ip) if POLICY and ip else ''


UNKNOWN, SAID = 'хостер неизвестен', 'так указано при установке'


def in_list(store, text: str) -> str:
    """Хостер из списка «только свой сайт», который назван в тексте, иначе ''."""
    names = [x.strip() for x in store.get('own_site_only', OWN_ONLY).split(',') if x.strip()]
    return next((n for n in names if re.search(r'(?<![a-zа-я0-9])' + re.escape(n.lower()), str(text or '').lower())), '')


def hosters_of(store) -> dict[str, set[str]]:
    """IP своих серверов → хостер, указанный при установке."""
    out: dict[str, set[str]] = {}
    for j in store.jobs(2000, include_hidden=True):
        if j['data'].get('ip') and j['data'].get('hoster'):
            out.setdefault(j['data']['ip'], set()).add(j['data']['hoster'])
    return out


def own_only_rule(store):
    """Правило по настройке own_site_only. Серверы Bobr Cloud стоят на Astra — узнаём их по покупке, остальные — по провайдеру
    в панели и хостеру, которых указал человек, потом по владельцу сети (подсеть бывает арендована, и чужое имя там — обычное дело).
    Владельца узнать не вышло — тоже только свой сайт: ошибиться в эту сторону безопасно.
    Ответ человека при установке (ownsite:ip): '1' — только свой, '0' — чужой можно, если хостер не из списка."""
    def rule(ip: str) -> str:
        said = store.get(f'ownsite:{ip}')
        who = listed(ip)
        if said == '1':
            return who if who and who != UNKNOWN else SAID
        return '' if said == '0' and who == UNKNOWN else who

    def listed(ip: str) -> str:
        from .banlab import cached_info
        names = [x.strip() for x in store.get('own_site_only', OWN_ONLY).split(',') if x.strip()]
        if not names:
            return ''
        astra = next((n for n in names if n.lower().startswith('astra')), '')
        if astra and (ip in store.cached('bcloud_ips', lambda: {j['data'].get('ip') for j in store.jobs(2000, include_hidden=True) if j['data'].get('server_id') and not j['data'].get('own')})
                      or any(x.get('ip') == ip and x.get('source') in ('server', 'buy') for x in store.relays())):
            return 'Bobr Cloud'     # покупателю Bobr Cloud чужое имя ничего не скажет

        def match(text) -> str:
            return in_list(store, text)
        told = [store.get(f'hosterip:{ip}'), *store.cached('own_hosters', lambda: hosters_of(store)).get(ip, ())]
        if (who := next(filter(None, map(match, told)), '')):       # сказал человек: провайдер в панели, хостер при установке
            return who
        holder = (cached_info(store, ip) or {}).get('holder')
        return match(holder) if holder else UNKNOWN
    return rule


def find(r, ip: str, log, skip: set[str] = frozenset(), own: set[str] = frozenset(), need=None, know=facts, wide=wide_nets) -> dict | None:
    """Лучший сайт-донор для сервера ip: {'name', 'ip', 'solid', 'about'} или None. Сначала своя /24, потом ближайшие
    подсети той же сети. solid=False — сайт настоящий на вид, но подтвердить это нечем: брать, если нет варианта лучше.
    skip — имена, занятые другими нодами; need(names) → какие прошли свою проверку вызывающего."""
    if (who := own_only(ip)):
        log(f'чужой сайт не ищу и соседей не сканирую ({who})')
        return None
    net = '.'.join(ip.split('.')[:3])
    own = {base_of(d) for d in own if d}
    spare = None
    for step in ('near', 'wide'):
        nets = [net] if step == 'near' else wide(ip)
        if not nets:
            continue
        log(f'ищу настоящий сайт среди соседей: {", ".join(n + ".0/24" for n in nets)} (до трёх минут)')
        cs = parse(r.run(scan_cmd(ip, nets, skip), 260)[1])
        twins, many = twins_of(cs), crowds(cs)
        good, out = [], {}
        for c in cs:
            why = 'уже занят другой нодой' if c.get('name') in skip else judge(c, twins, own)
            if why:
                out[why] = out.get(why, 0) + 1
            else:
                good.append(c)
        if out:
            log('не подошли: ' + ', '.join(f'{k} — {v}' for k, v in sorted(out.items(), key=lambda x: -x[1])))
        if need and good:
            ok = set(need([c['name'] for c in good]))
            good = [c for c in good if c['name'] in ok]
        good = sorted(good, key=lambda c: -score(c, {}, net))[:CHECK]
        if not good:
            continue
        with ThreadPoolExecutor(4) as ex:
            fs = list(ex.map(lambda c: {'shared': sh} if (sh := shared_of(c['name'], many)) else know(c['name']), good))
        ranked = sorted(zip(good, fs), key=lambda x: (not solid(x[1]), -score(x[0], x[1], net)))
        ranked, said = advise(ranked, net, log)
        if not ranked:
            continue
        rows = [{'name': c['name'], 'ip': c['ip'], 'solid': solid(f), 'about': about(c, f), 'why': (said.get(c['name']) or {}).get('why', '')} for c, f in ranked]
        res = {**rows[0], 'more': [x for x in rows[1:] if x['solid']][:2]}   # запасные — если первый не заработает на деле
        if res['solid']:
            return res
        spare = spare or res
    return spare


def advise(ranked: list[tuple], net: str, log) -> tuple[list[tuple], dict]:
    """Мнение нейросети о прошедших проверку: негодных убрать, остальных — по её баллу. Подтверждённые фактами всё равно выше. Нейросеть не
    ответила или о сайте промолчала — остаётся порядок кода."""
    if ADVISER is None:
        return ranked, {}
    said = ADVISER(ranked, log) or {}
    if not said:
        return ranked, {}
    who = next(iter(said.values())).get('who') or 'нейросеть'
    no = [(c['name'], said[c['name']]) for c, _ in ranked if c['name'] in said and not said[c['name']]['ok']]
    if no:
        log(f'{who} против: ' + '; '.join(f'{n} — {x["why"] or "не годится"}' for n, x in no))
    left = [x for x in ranked if (said.get(x[0]['name']) or {'ok': True})['ok']]
    left.sort(key=lambda x: (not solid(x[1]), -(said.get(x[0]['name']) or {}).get('score', 5), -score(x[0], x[1], net)))
    if left and left[0][0]['name'] in said:
        x = said[left[0][0]['name']]
        log(f'{who} выбрал {left[0][0]["name"]}: {x["why"] or "подходит"} (оценка {x["score"]:g} из 10)')
    return left, said


def own_domains(panel, profiles: list[dict] | None = None) -> tuple[set[str], set[str]]:
    """(имена доноров, занятые нодами панели; адреса своих нод) — чтобы не прятать две ноды под один сайт и не выбрать
    донором собственную ноду. Панель не ответила — пусто."""
    try:
        profiles = profiles if profiles is not None else panel.call('GET', '/api/config-profiles')['configProfiles']
        nodes = panel.call('GET', '/api/nodes')
    except (engine.StepError, KeyError, TypeError):
        return set(), set()
    used = {s for p in profiles for i in (p.get('config') or {}).get('inbounds') or []
            for s in ((i.get('streamSettings') or {}).get('realitySettings') or {}).get('serverNames') or [] if s}
    return used, {n.get('address') or '' for n in nodes or [] if n.get('address') and not engine.is_ip(n['address'])}
