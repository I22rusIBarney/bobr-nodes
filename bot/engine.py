"""Движок установки одной ноды: Cloudflare DNS → SSH → Nuvrion Vision Installer → панель Remnawave → проверка.

Синхронный (pexpect + urllib), бот запускает его в отдельном потоке. Общается с внешним миром через два колбэка:
  log(text)   — строка в журнал задачи;
  stage(name) — начался этап: dns | ssh | install | panel | check.

Оригинальный установщик не изменяется: он скачивается по закреплённому коммиту, сверяется по SHA-256,
а ответы на его вопросы подставляются автоматически. Неизвестный вопрос — остановка, а не угадывание.
"""
from __future__ import annotations

import copy
import ipaddress
import json
import os
import random
import re
import secrets
import shlex
import socket
import subprocess
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

import httpx
import pexpect

DEFAULT_REF = '93297a689100a666e5d49d20750c5ede3713dad2'
DEFAULT_SHA256 = '0daa9b3887ff9d9157a7348b7025980028f153cd6fc0743d005059d455eca123'
RAW = 'https://raw.githubusercontent.com/nuvrion-kvn/Nuvrion-Vision-Installer'
# vps-psiphon — выход через Psiphon для части трафика (по умолчанию Google), закреплённый коммит
PSI_RAW = 'https://raw.githubusercontent.com/Chara-Freedom/vps-psiphon'
PSI_REF = 'c28177d18a5337419616137400ed0462cf43eb51'
PSI_SHA256 = 'e41b9aeed9f5f11a2a6f1fe2103a74e075f1703a01bc4d1e5cf734e8cf30f4f3'
PSI_TAG = 'psiphon-out'
PSI_DOMAINS = ['domain:google.com', 'domain:googleapis.com', 'domain:gstatic.com', 'domain:googleusercontent.com']
# vps-warp — WireGuard-туннель WARP на ноде; Xray пускает в него трафик меткой sockopt.mark (одинаково на всех нодах)
WARP_RAW = 'https://raw.githubusercontent.com/Chara-Freedom/vps-warp'
WARP_REF = '79f8606acf593813a4d1df3ec3ce89e197360629'
WARP_SHA256 = '26df0adb90e5a22b26399751b993e4be7142e77d93de2bb1fc7b771731eff502'
WARP_TAG = 'warp-out'
WARP_MARK = 255
WARP_DOMAINS = ['geosite:tiktok', 'domain:cloudflare.com']
# Final Mask хоста: фрагментация TLS ClientHello на клиенте (часть операторов режет его на 443/TCP)
FINAL_MASK = {'tcp': [{'type': 'fragment', 'settings': {'length': '10-20', 'packets': 'tlshello', 'interval': '10-20'}}]}
# дополнения ноды: ключ, название в имени профиля, код в теге inbound
EXTRAS = [('psiphon', 'Psiphon', 'PS'), ('warp', 'WARP', 'WP'), ('xhttp', 'XHTTP', 'XH'), ('xenc', 'Enc', 'XE'),
          ('hy2', 'Hysteria2', 'HY')]
# xenc — к запасному XHTTP: VLESS Encryption (mlkem768x25519plus) + Vision. Панель сама выводит из decryption inbound'а
# клиентский encryption и отдаёт его в подписке; flow Vision — явно в settings inbound'а (для XHTTP сама не ставит)
VLESS_ENC_PREFIX = 'mlkem768x25519plus.native.600s.'
# Hysteria2: свой inbound на UDP (тот же номер, что у TCP-входа, не мешает), сертификат ноды, хост — домен ноды
HY2_PORT = 443
HY2_PREFIX = 'HY2-'          # тег inbound: HY2-<тег основного inbound>
# смена портов (port hopping): клиент прыгает по UDP-диапазону, нода переадресует его на порт Hysteria2.
# Ниже эфемерных портов Linux (32768+), чтобы не задеть ответы на исходящие соединения ноды (WARP и т.п.)
HY2_HOP = '20000-30000'
HY2_HOP_INTERVAL = '20-40'   # секунды между прыжками, случайно в диапазоне
EXTRA_PREFIXES = ('XHTTP-', HY2_PREFIX)  # inbound'ы дополнений: на ноде вместе с основным, хосты — свои
# запасной вход XHTTP: свой inbound на порту, который проксирует Cloudflare, с сертификатом ноды;
# напрямую — домен ноды:порт, через CDN — cdn-<домен ноды> (Cloudflare на 443 → нода на порт по Origin Rule)
XHTTP_PORT = 2083
XHTTP_PREFIX = 'XHTTP-'      # тег inbound: XHTTP-<тег основного inbound>
CDN_PREFIX = 'cdn-'
CDN_MARK = '☁️'  # подпись хоста через Cloudflare CDN в подписке
CF_RULE = 'Bobr Nodes XHTTP'
XHTTP_MODES = {'both': 'напрямую и через CDN', 'direct': 'только напрямую', 'cdn': 'только через CDN'}
# XMUX клиента для хостов XHTTP: всё — в одном-двух соединениях. Частые TLS-рукопожатия к одному серверу ТСПУ
# замораживает (правило «пачки»), а maxConcurrency по нагрузке открывает новые соединения. maxConnections нельзя
# вместе с maxConcurrency — клиент не запустится
XHTTP_XMUX = {'maxConnections': 2, 'cMaxReuseTimes': 0, 'hMaxRequestTimes': '600-900', 'hMaxReusableSecs': '1800-3000'}
XHTTP_EXTRA = {'xmux': XHTTP_XMUX}


def days_ru(n) -> str:
    """«1 день», «3 дня», «12 дней»."""
    n = int(n or 0)
    a, b = abs(n) % 10, abs(n) % 100
    return f"{n} " + ('день' if a == 1 and b != 11 else 'дня' if 2 <= a <= 4 and not 12 <= b <= 14 else 'дней')


def xhttp_mode(v) -> str:
    """Режим запасного XHTTP: both (по умолчанию, как раньше), direct или cdn."""
    v = str(v or 'both').strip().lower()
    if v not in XHTTP_MODES:
        raise StepError('режим XHTTP: both, direct или cdn')
    return v  # описание правил Cloudflare (Origin Rule и Config Rule), которыми бот управляет сам
INBOUND_TAG = 'Vision-TLS'
YN = r'[^\n]*\[Д/Н; Enter — Н\]'

# Регистрация в панели идёт по очереди: сквады обновляются целым списком, параллельные записи потеряли бы inbound.
PANEL_LOCK = threading.Lock()


class StepError(Exception):
    """Ошибка этапа с понятным текстом."""


class AptBroken(StepError):
    """Установка пакетов на сервере сломана — ждать и повторять вход бесполезно."""


class Stopped(Exception):
    """Человек остановил задачу. Не StepError: шаги, которые переживают свои неудачи, не должны пережить и это."""


STOPPED: set[str] = set()             # журналы остановленных задач: по журналу команды узнают, чьи они
RUNNING: dict[str, set[int]] = {}     # журнал задачи → процессы ssh, которые сейчас работают


def stop_check(logfile) -> None:
    if getattr(logfile, 'name', None) in STOPPED:
        raise Stopped('остановлено вами')


def stop_job(path: str) -> None:
    """Прервать текущую команду задачи; следующая уже не начнётся."""
    STOPPED.add(path)
    for pid in list(RUNNING.get(path, ())):
        try:
            os.kill(pid, 15)
        except OSError:
            pass


def strip_ansi(s: str | None) -> str:
    return re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', s or '')


# ─────────────────────────────── HTTP ────────────────────────────────

def _not_json(raw: bytes, headers=None) -> dict:
    text = raw[:4000].decode('utf-8', 'replace')
    m = re.search(r'<title[^>]*>(.*?)</title>', text, re.I | re.S)
    out = {'raw': text[:500], 'not_json': True, 'title': (m.group(1).strip()[:80] if m else '')}
    if headers is not None and headers.get('Location'):
        out['location'] = headers.get('Location')
    return out


# Общий клиент с keep-alive: соединение с панелью (TCP + TLS) открывается один раз и переиспользуется.
# Без этого каждый запрос заново делал рукопожатие — при боте в США и панели в Европе это ~0,3–0,5 с на запрос.
_CLIENT = httpx.Client(follow_redirects=False, timeout=30,
                       limits=httpx.Limits(max_connections=64, max_keepalive_connections=32, keepalive_expiry=60))


def http(method, url, headers=None, body=None, timeout=30):
    """(код, JSON). Если ответ не JSON (HTML-заглушка, редирект) — словарь с not_json, raw, title, location."""
    data = json.dumps(body).encode() if body is not None else None
    hdrs = dict(headers or {})
    if data is not None:
        hdrs['Content-Type'] = 'application/json'
    try:
        r = _CLIENT.request(method, url, headers=hdrs, content=data, timeout=timeout)
    except httpx.HTTPError as e:
        raise StepError(f'{url.split("/")[2]} недоступен: {e}') from e
    raw = r.content
    if 300 <= r.status_code < 400:  # перенаправление не выполняем: для API это почти всегда заглушка прокси
        return r.status_code, _not_json(raw, r.headers)
    try:
        payload = json.loads(raw) if raw else {}
    except ValueError:
        return r.status_code, _not_json(raw, r.headers)
    if r.status_code >= 400 and not isinstance(payload, dict):
        payload = {'value': payload}
    return r.status_code, payload


# ─────────────────────────────── Cloudflare ──────────────────────────

class Cloudflare:
    API = 'https://api.cloudflare.com/client/v4'

    def __init__(self, token: str):
        if not token:
            raise StepError('не задан токен Cloudflare')
        self.h = {'Authorization': f'Bearer {token}'}
        self.zones: dict[str, str] = {}

    def call(self, method, path, body=None):
        code, data = http(method, self.API + path, self.h, body)
        if code >= 300 or not data.get('success', False):
            errs = data.get('errors') or data
            raise StepError(f'Cloudflare {method} {path.split("?")[0]}: {code} {errs}')
        return data['result']

    def verify(self) -> str:
        return self.call('GET', '/user/tokens/verify').get('status', '?')

    def zone_for(self, domain: str) -> str:
        labels = domain.split('.')
        for i in range(len(labels) - 1):
            cand = '.'.join(labels[i:])
            if cand in self.zones:
                return self.zones[cand]
        for i in range(len(labels) - 1):
            cand = '.'.join(labels[i:])
            res = self.call('GET', '/zones?' + urllib.parse.urlencode({'name': cand}))
            if res:
                self.zones[cand] = res[0]['id']
                return res[0]['id']
        raise StepError(f'зона для {domain} не найдена в аккаунте Cloudflare')

    def zone_names(self) -> list[str]:
        """Домены (зоны) аккаунта — нужен токен с правом Zone → Read."""
        out, page = [], 1
        while page <= 10:
            res = self.call('GET', f'/zones?per_page=50&page={page}')
            out += [z['name'] for z in res]
            for z in res:
                self.zones[z['name']] = z['id']
            if len(res) < 50:
                break
            page += 1
        return sorted(out)

    def name_servers(self, domain: str) -> list[str]:
        """Серверы имён зоны домена в Cloudflare (вида xxx.ns.cloudflare.com)."""
        return list(self.call('GET', f'/zones/{self.zone_for(domain)}').get('name_servers') or [])

    def names_for_ip(self, ip: str, zones: list[str] | None = None, bot_only: bool = False) -> list[str]:
        """Имена, у которых A-запись уже указывает на ip, во всех зонах аккаунта (или в zones).
        bot_only — только записи, которые создал бот (с его пометкой)."""
        out = []
        for z in zones if zones is not None else self.zone_names():
            try:
                res = self.call('GET', f'/zones/{self.zone_for(z)}/dns_records?' +
                                urllib.parse.urlencode({'type': 'A', 'content': ip, 'per_page': 100}))
            except StepError:
                continue
            out += [r['name'] for r in res if r.get('type') == 'A' and r.get('content') == ip
                    and (not bot_only or r.get('comment') == 'nv-deploy')]
        return sorted(set(out), key=lambda n: (n.count('.'), n))

    def zone_a_records(self, zid: str) -> list[dict]:
        """Все A-записи зоны (постранично)."""
        out, page = [], 1
        while page <= 50:
            res = self.call('GET', f'/zones/{zid}/dns_records?' + urllib.parse.urlencode({'type': 'A', 'per_page': 500, 'page': page}))
            out += res
            if len(res) < 500:
                break
            page += 1
        return out

    def delete_record(self, zid: str, rid: str) -> None:
        self.call('DELETE', f'/zones/{zid}/dns_records/{rid}')

    def records(self, domain: str) -> list[dict]:
        zid = self.zone_for(domain)
        return self.call('GET', f'/zones/{zid}/dns_records?' + urllib.parse.urlencode({'name': domain}))

    def delete_a(self, domain: str, ip: str, log) -> int:
        """Удаляет A-записи домена, которые указывают на ip (на чужие адреса не трогает). Возвращает, сколько удалено."""
        zid = self.zone_for(domain)
        n = 0
        for r in self.records(domain):
            if r['type'] == 'A' and r['content'] == ip:
                self.call('DELETE', f'/zones/{zid}/dns_records/{r["id"]}')
                n += 1
        if n:
            log(f'Cloudflare: A-запись {domain} → {ip} удалена')
        return n

    def drop_name(self, domain: str, ips, log) -> int:
        """Имя больше не нужно: удаляет его A-записи — созданные ботом (на любой адрес: после смены IP могла остаться
        старая) и чужие, но на адреса ips. У cdn-имени убирает и правила зоны. Возвращает, сколько записей удалено."""
        zid = self.zone_for(domain)
        n = 0
        for r in self.records(domain):
            if r['type'] == 'A' and (r['content'] in ips or r.get('comment') == 'nv-deploy'):
                self.call('DELETE', f'/zones/{zid}/dns_records/{r["id"]}')
                n += 1
                log(f'Cloudflare: A-запись {domain} → {r["content"]} удалена')
        if n and domain.startswith(CDN_PREFIX):
            self.xhttp_rules(domain, XHTTP_PORT, log, add=False)
        return n

    def upsert_a(self, domain: str, ip: str, log, proxied: bool = False):
        zid = self.zone_for(domain)
        records = self.records(domain)
        body = {'type': 'A', 'name': domain, 'content': ip, 'ttl': 1 if proxied else 60, 'proxied': proxied, 'comment': 'nv-deploy'}
        a = [r for r in records if r['type'] == 'A']
        for r in records:
            if r['type'] == 'CNAME':
                raise StepError(f'у {domain} есть CNAME — удалите его вручную')
            if r['type'] == 'AAAA':
                log(f'[!] есть AAAA {r["content"]} — установщик примет его, только если это IPv6 этого сервера')
        for r in a[1:]:
            self.call('DELETE', f'/zones/{zid}/dns_records/{r["id"]}')
            log(f'удалена лишняя A-запись {r["content"]}')
        if a:
            r = a[0]
            if r['content'] == ip and bool(r.get('proxied')) == proxied:
                log(f'DNS: A {domain} → {ip} уже есть' + (' (через Cloudflare)' if proxied else ''))
                return
            self.call('PUT', f'/zones/{zid}/dns_records/{r["id"]}', body)
            log(f'DNS: A {domain} обновлена → {ip} (было {r["content"]}, proxied={r.get("proxied")})')
        else:
            self.call('POST', f'/zones/{zid}/dns_records', body)
            log(f'DNS: A {domain} → {ip} создана' + (' (через Cloudflare)' if proxied else ''))

    RULE_KEYS = ('id', 'ref', 'description', 'expression', 'action', 'action_parameters', 'enabled', 'logging')

    def _host_rule(self, zid: str, phase: str, host: str, add: bool, action: str, params: dict) -> None:
        """Своё правило в фазе Rulesets зоны: список хостов в выражении; чужие правила фазы не трогаем."""
        code, data = http('GET', f'{self.API}/zones/{zid}/rulesets/phases/{phase}/entrypoint', self.h)
        if code == 404:
            rules = []
        elif code >= 300 or not data.get('success'):
            raise StepError(f'{code} {data.get("errors") or data}')
        else:
            rules = data['result'].get('rules') or []
        mine = next((r for r in rules if r.get('description') == CF_RULE), None)
        hosts = re.findall(r'"([^"]+)"', (mine or {}).get('expression', ''))
        if not add and host not in hosts:
            return
        hosts = sorted((set(hosts) | {host}) if add else (set(hosts) - {host}))
        keep = [{k: r[k] for k in self.RULE_KEYS if k in r} for r in rules if r is not mine]
        if hosts:
            rule = {k: mine[k] for k in ('id', 'ref') if mine and k in mine}
            rule.update({'description': CF_RULE, 'expression': '(http.host in {' + ' '.join(f'"{x}"' for x in hosts) + '})',
                         'action': action, 'action_parameters': params, 'enabled': True})
            keep.append(rule)
        code, data = http('PUT', f'{self.API}/zones/{zid}/rulesets/phases/{phase}/entrypoint', self.h, {'rules': keep})
        if code >= 300 or not data.get('success'):
            raise StepError(f'{code} {data.get("errors") or data}')

    def xhttp_rules(self, host: str, port: int, log, add: bool = True) -> bool:
        """Origin Rule (клиент на 443 → нода на port) и Config Rule (SSL Full: сертификат ноды выпущен на её домен,
        а не на cdn-имя) — только для этого имени. True — Origin Rule есть и клиенты ходят на 443, False — на сам port."""
        zid = self.zone_for(host)
        ok = True
        for phase, action, params, what, perm in (
                ('http_request_origin', 'route', {'origin': {'port': port}}, f'Origin Rule 443 → {port}', 'Origin Rules: Edit'),
                ('http_config_settings', 'set_config', {'ssl': 'full'}, 'Config Rule «SSL: Full»', 'Config Rules: Edit')):
            try:
                self._host_rule(zid, phase, host, add, action, params)
                log(f'Cloudflare: {what} для {host} ' + ('поставлено' if add else 'убрано'))
            except StepError as e:
                ok = ok and phase != 'http_request_origin'  # без Origin Rule клиенты идут через CDN прямо на port
                log(f'⚠️ Cloudflare: {what} не {"поставлено" if add else "убрано"} ({e}). '
                    f'Добавьте токену право «Zone → {perm}»' + (f' — пока клиенты ходят через CDN на порт {port}' if add and phase == 'http_request_origin' else ''))
        return ok


DOH = (('Cloudflare DNS', 'https://cloudflare-dns.com/dns-query'), ('Google DNS', 'https://dns.google/resolve'))


def doh_a(domain: str) -> list[list[str]]:
    out = []
    for _, url in DOH:
        _, data = http('GET', url + '?' + urllib.parse.urlencode({'name': domain, 'type': 'A'}),
                       {'Accept': 'application/dns-json'}, timeout=10)
        out.append(sorted({a['data'] for a in data.get('Answer', []) if a.get('type') == 1}))
    return out


def dns_query_a(server: str, name: str, timeout: float = 3) -> list[str] | None:
    """A-записи прямо у сервера имён (UDP, без кэша посредников). None — сервер не ответил."""
    import struct
    qid = secrets.randbits(16)
    q = struct.pack('>HHHHHH', qid, 0x0000, 1, 0, 0, 0)  # без рекурсии: спрашиваем авторитетный сервер
    q += b''.join(bytes([len(p)]) + p.encode('idna') for p in name.rstrip('.').split('.')) + b'\0' + struct.pack('>HH', 1, 1)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
            sk.settimeout(timeout)
            sk.sendto(q, (server, 53))
            data, _ = sk.recvfrom(4096)
    except OSError:
        return None
    if len(data) < 12 or struct.unpack('>H', data[:2])[0] != qid:
        return None
    an = struct.unpack('>H', data[6:8])[0]
    i = 12
    while data[i]:  # пропустить вопрос
        i += data[i] + 1
    i += 5
    out = []
    for _ in range(an):
        if data[i] & 0xC0 == 0xC0:
            i += 2
        else:
            while data[i]:
                i += data[i] + 1
            i += 1
        rtype, _cls, _ttl, rdlen = struct.unpack('>HHIH', data[i:i + 10])
        i += 10
        if rtype == 1 and rdlen == 4:
            out.append('.'.join(str(b) for b in data[i:i + 4]))
        i += rdlen
    return sorted(set(out))


def wait_dns(domain: str, ip: str, log, timeout=600, every=15, cf: 'Cloudflare | None' = None):
    """Ждём, пока имя начнёт указывать на ip. Достаточно, если ответили свои серверы имён зоны (Cloudflare обновляет
    их за секунды — сертификат выпустится) и хотя бы один публичный DNS; общие DNS отстают из-за кэша —
    после 2 минут ждём только свои серверы имён. Раз в минуту пишем, что отвечает каждый."""
    start = time.time()
    end = start + timeout
    auth_ips: list[str] = []
    if cf is not None:
        try:
            for ns in cf.name_servers(domain):
                auth_ips += sorted({a[4][0] for a in socket.getaddrinfo(ns, 53, socket.AF_INET)})[:1]
        except (StepError, OSError) as e:
            log(f'DNS: серверы имён зоны не узнал ({e}) — жду публичные DNS')
    told = 0.0
    while time.time() < end:
        auth = [dns_query_a(s, domain) for s in auth_ips[:2]]
        auth_ok = bool(auth) and all(a == [ip] for a in auth)
        try:
            pub = list(zip([n for n, _ in DOH], doh_a(domain)))
        except Exception:  # noqa: BLE001 — один из DNS не ответил: спросим по очереди, чтобы видеть какой
            pub = []
            for name, url in DOH:
                try:
                    _, data = http('GET', url + '?' + urllib.parse.urlencode({'name': domain, 'type': 'A'}),
                                   {'Accept': 'application/dns-json'}, timeout=10)
                    pub.append((name, sorted({a['data'] for a in data.get('Answer', []) if a.get('type') == 1})))
                except StepError as e:
                    pub.append((name, f'не ответил ({str(e)[:60]})'))
        pub_ok = [n for n, r in pub if r == [ip]]
        waited = time.time() - start
        if len(pub_ok) == len(pub) or (auth_ok and (pub_ok or waited >= 120)):
            log(f'DNS отвечает {ip}' + ('' if len(pub_ok) == len(pub) else
                                         f' (серверы имён зоны — да; {", ".join(n for n, _ in pub if n not in pub_ok)} ещё держит старый ответ в кэше)'))
            return
        if time.time() - told >= 60:
            told = time.time()
            def show(r):
                return 'не ответил' if r is None else ', '.join(r) if isinstance(r, list) and r else 'нет записи' if isinstance(r, list) else r
            parts = ([f'серверы имён зоны → {"; ".join(show(a) for a in auth)}'] if auth else []) + [f'{n} → {show(r)}' for n, r in pub]
            log(f'DNS {domain}: жду {ip} — ' + ' · '.join(parts))
        time.sleep(every)
    raise StepError(f'DNS {domain} за {timeout // 60} мин так и не стал указывать только на {ip}')


# ─────────────────────────────── Remnawave ───────────────────────────

TAG_RE = re.compile(r'^[A-Z0-9_]{1,30}$')


SHARED_PROFILE = 'NV Vision'
SHARED_TAG = 'Vision-NV'          # свой тег: Vision-TLS обычно уже занят нодами, поставленными вручную
CERT_LINK = '/etc/letsencrypt/nv-node'  # на каждой ноде — ссылка на live/<её домен>; путь одинаковый у всех


def shared_profile(config: dict, domain: str) -> dict:
    """Профиль ноды → общий для всех нод: свой тег inbound и путь к сертификату через ссылку CERT_LINK."""
    cfg = retag(config, INBOUND_TAG, SHARED_TAG)
    raw = json.dumps(cfg, ensure_ascii=False).replace(f'/etc/letsencrypt/live/{domain}/', CERT_LINK + '/')
    return json.loads(raw)


def retag(config, old: str, new: str):
    """Копия конфига, где тег inbound old заменён на new (в inbounds и в правилах маршрутизации)."""
    if isinstance(config, dict):
        return {k: (new if k in ('tag',) and v == old else retag(v, old, new)) for k, v in config.items()}
    if isinstance(config, list):
        return [new if x == old else retag(x, old, new) for x in config]
    return config


def domain_rules(raw, default: list[str], what: str) -> list[str]:
    """Список доменов для правила: «google.com» → «domain:google.com»; geosite:/full:/keyword: — как есть."""
    items = re.split(r'[\s,]+', raw) if isinstance(raw, str) else list(raw or [])
    out = []
    for x in items:
        x = str(x).strip().lower()
        if not x:
            continue
        if not re.match(r'(domain|full|keyword|geosite):', x):
            x = 'domain:' + x
        if not re.fullmatch(r'(domain|full|keyword|geosite):[a-z0-9][a-z0-9._@!-]{0,200}', x):
            raise StepError(f'{what}: непонятный домен «{x}»')
        if x not in out:
            out.append(x)
    return out or list(default)


def psiphon_rules(raw) -> list[str]:
    return domain_rules(raw, PSI_DOMAINS, 'Psiphon')


def warp_rules(raw) -> list[str]:
    return domain_rules(raw, WARP_DOMAINS, 'WARP')


def final_mask(raw):
    """Final Mask хоста: dict или JSON-строка с объектом. Пусто — маска по умолчанию (фрагментация ClientHello)."""
    if raw in (None, '', True):
        return json.loads(json.dumps(FINAL_MASK))
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError as e:
            raise StepError(f'Final Mask: это не JSON ({e})') from None
    if not isinstance(raw, dict) or not raw or len(json.dumps(raw)) > 8000:
        raise StepError('Final Mask: нужен JSON-объект, например {"tcp": [{"type": "fragment", …}]}')
    return raw


STEALTH_PORTS = (443, 8443, 2053, 2087, 2096, 9443)  # похожи на обычный HTTPS; 2083 — у запасного XHTTP
# TLS-отпечатки клиента (uTLS). Без chrome: в Xray это всё ещё Chrome 133, и ТСПУ ограничивает его соединения
# (XTLS/Xray-core#7131, октябрь 2026); safari и ios по наблюдениям тоже на подозрении. FP — по умолчанию для хостов бота
FP = 'firefox'
FINGERPRINTS = ('firefox', 'edge')
_RNG = random.SystemRandom()


def stealth(rng=_RNG) -> dict:
    """Случайные настройки хостов одной ноды, чтобы у нод не было общего отпечатка: порт для клиентов (половина —
    443 и похожие на HTTPS, половина — 20000–60000), TLS-отпечаток, фрагментация ClientHello, у запасного XHTTP —
    свой порт, padding и xmux. Профиль Xray остаётся общим: порты переадресуются на ноде."""
    def span(lo, hi):
        a = rng.randint(lo, hi)
        return f'{a}-{rng.randint(a, hi)}'

    def port():
        return rng.choice(STEALTH_PORTS) if rng.random() < .5 else rng.randint(20000, 60000)
    main = port()
    xport = port()
    while xport in (main, 443):  # 443 занят основным inbound
        xport = port()
    return {'port': None if main == 443 else main, 'fingerprint': rng.choice(FINGERPRINTS),
            'final_mask': {'tcp': [{'type': 'fragment', 'settings': {'length': span(5, 30), 'packets': 'tlshello',
                                                                     'interval': span(5, 25)}}]},
            'xhttp_port': xport, 'xhttp_fingerprint': rng.choice(FINGERPRINTS),
            'hy2_port': rng.choice((443, 8443, 2053, 2096)) if rng.random() < .5 else rng.randint(20000, 60000),  # UDP
            # xPaddingBytes — внутри 100–1000: сервер Xray отклоняет padding вне своего диапазона по умолчанию
            'xhttp_extra': {'xPaddingBytes': span(100, 1000),
                            'xmux': {'maxConnections': span(1, 3), 'cMaxReuseTimes': 0, 'hMaxRequestTimes': span(300, 900),
                                     'hMaxReusableSecs': span(900, 3000)}}}


def public_port(raw, node_port: int = 2222) -> int | None:
    """Порт для клиентов: пусто или 443 — стандартный (None), иначе 1024–65535, не порт API ноды."""
    if raw in (None, '', 443, '443'):
        return None
    try:
        p = int(raw)
    except (TypeError, ValueError):
        raise StepError('Порт: число от 1024 до 65535') from None
    if not 1024 <= p <= 65535 or p == int(node_port or 2222):
        raise StepError(f'Порт: от 1024 до 65535 и не {node_port or 2222} (порт API ноды)')
    return p


def psiphon_regions(raw) -> str:
    rs = [x.upper() for x in re.split(r'[\s,]+', raw or '') if x]
    if not all(re.fullmatch(r'[A-Z]{2}', x) for x in rs):
        raise StepError('Psiphon: страна выхода — двухбуквенный код (DE, NL…), можно несколько через запятую')
    return ','.join(rs)


def add_psiphon(config: dict, out: dict, domains: list[str]) -> dict:
    """Копия профиля Xray с выходом psiphon-out (локальный SOCKS5 Psiphon) и правилом для доменов — в конце,
    после блокировок (реклама и приватные адреса так и остаются заблокированными). Psiphon не умеет UDP — только tcp."""
    cfg = json.loads(json.dumps(config))
    cfg['outbounds'] = [o for o in cfg.get('outbounds', []) if o.get('tag') != PSI_TAG] + [
        {'tag': PSI_TAG, 'protocol': 'socks', 'settings': {'servers': [{'address': out['address'], 'port': int(out['port'])}]}}]
    routing = cfg.setdefault('routing', {})
    routing['rules'] = [r for r in routing.get('rules', []) if r.get('outboundTag') != PSI_TAG] + [
        {'type': 'field', 'domain': list(domains), 'network': 'tcp', 'outboundTag': PSI_TAG}]
    return cfg


def psiphon_of(config) -> dict | None:
    """Куда профиль шлёт трафик Psiphon: {'address', 'port'} или None, если выхода psiphon-out нет."""
    for o in (config or {}).get('outbounds', []) if isinstance(config, dict) else []:
        if o.get('tag') == PSI_TAG:
            st = o.get('settings') or {}
            srv = (st.get('servers') or [st])[0]
            return {'address': srv.get('address'), 'port': int(srv.get('port') or 0)}
    return None


def add_warp(config: dict, domains: list[str]) -> dict:
    """Копия профиля с выходом warp-out (freedom с меткой 255 → таблица vps-warp) и правилом для доменов в конце."""
    cfg = json.loads(json.dumps(config))
    cfg['outbounds'] = [o for o in cfg.get('outbounds', []) if o.get('tag') != WARP_TAG] + [
        {'tag': WARP_TAG, 'protocol': 'freedom', 'settings': {'domainStrategy': 'ForceIPv4v6'},
         'streamSettings': {'sockopt': {'mark': WARP_MARK}}}]
    routing = cfg.setdefault('routing', {})
    routing['rules'] = [r for r in routing.get('rules', []) if r.get('outboundTag') != WARP_TAG] + [
        {'type': 'field', 'domain': list(domains), 'outboundTag': WARP_TAG}]
    return cfg


def warp_of(config) -> bool:
    return isinstance(config, dict) and any(o.get('tag') == WARP_TAG for o in config.get('outbounds', []))


def _main_tls(config) -> dict | None:
    """Основной inbound с TLS (его сертификат берёт XHTTP)."""
    for i in (config or {}).get('inbounds', []) if isinstance(config, dict) else []:
        st = i.get('streamSettings') or {}
        if st.get('security') == 'tls' and st.get('network') not in ('xhttp', 'hysteria') and not str(i.get('tag', '')).startswith(EXTRA_PREFIXES):
            return i
    return None


def _cert_src(config) -> dict | None:
    """Откуда брать TLS-сертификат дополнениям: основной inbound с TLS, а у ноды «только Hysteria2» (основного TCP-входа
    нет) — сам inbound Hysteria2: у него сертификат Let's Encrypt на домен ноды."""
    main = _main_tls(config)
    if main:
        return main
    for i in (config or {}).get('inbounds', []) if isinstance(config, dict) else []:
        st = i.get('streamSettings') or {}
        if is_hy2_inbound(i) and st.get('security') == 'tls' and ((st.get('tlsSettings') or {}).get('certificates')):
            return i
    return None


def is_hy2_inbound(i: dict) -> bool:
    """Inbound Hysteria2: поставленный ботом (тег HY2-…) или свой — узнаём по протоколу и транспорту."""
    st = i.get('streamSettings') or {}
    return str(i.get('tag', '')).startswith(HY2_PREFIX) or str(i.get('protocol') or i.get('type') or '').lower() in ('hysteria', 'hysteria2') \
        or str(st.get('network') or i.get('network') or '').lower() in ('hysteria', 'hysteria2')


def inbounds_brief(config) -> str:
    """Что за входы в профиле — для текста ошибки: тег (протокол/транспорт/защита)."""
    out = []
    for i in (config or {}).get('inbounds', []) if isinstance(config, dict) else []:
        st = i.get('streamSettings') or {}
        out.append(f"{i.get('tag')} ({'/'.join(str(x) for x in (i.get('protocol'), st.get('network'), st.get('security')) if x)})")
    return ', '.join(out) or 'входов нет'



def _base_tag(tag: str) -> str:
    """Тег основного входа без приставки дополнения: HY2-SOLO-lv → SOLO-lv."""
    for p in EXTRA_PREFIXES:
        if tag.startswith(p):
            return tag[len(p):]
    return tag


def xhttp_of(config) -> dict | None:
    """Запасной XHTTP-inbound профиля: {'tag', 'port', 'path', 'decryption', 'flow'} или None.
    decryption — 'none' или строка VLESS Encryption (тогда flow — xtls-rprx-vision)."""
    for i in (config or {}).get('inbounds', []) if isinstance(config, dict) else []:
        if str(i.get('tag', '')).startswith(XHTTP_PREFIX):
            st = i.get('streamSettings') or {}
            se = i.get('settings') or {}
            return {'tag': i['tag'], 'port': int(i.get('port') or XHTTP_PORT), 'path': (st.get('xhttpSettings') or {}).get('path') or '/',
                    'decryption': str(se.get('decryption') or 'none'), 'flow': str(se.get('flow') or '')}
    return None


def _b64u(b: bytes) -> str:
    import base64
    return base64.urlsafe_b64encode(b).decode().rstrip('=')


def vless_decryption() -> str:
    """Новая серверная строка VLESS Encryption: mlkem768x25519plus, native, тикет 600 с, ключ X25519 (как xray vlessenc)."""
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
    priv = X25519PrivateKey.generate().private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    return VLESS_ENC_PREFIX + _b64u(priv)


def vless_encryption(decryption: str) -> str | None:
    """Клиентская строка VLESS Encryption по серверной — так же, как её выводит панель Remnawave:
    протокол.режим.(0rtt, если тикет не 0s, иначе 1rtt).[padding].публичные ключи. None — 'none' или ключ ML-KEM
    (его публичную часть без отдельной библиотеки не вычислить)."""
    import base64
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    parts = str(decryption or '').split('.')
    if len(parts) < 4 or parts[0] != 'mlkem768x25519plus' or parts[1] not in ('native', 'xorpub', 'random'):
        return None
    pad, keys = [], []
    for part in parts[3:]:
        try:
            raw = base64.urlsafe_b64decode(part + '=' * (-len(part) % 4)) if part else b''
        except ValueError:
            raw = b''
        if len(raw) in (32, 64):
            keys.append(raw)
        elif not keys:
            pad.append(part)
        else:
            return None
    if not keys or any(len(k) != 32 for k in keys):
        return None
    pubs = [_b64u(X25519PrivateKey.from_private_bytes(k).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)) for k in keys]
    rtt = '1rtt' if parts[2] == '0s' else '0rtt'
    return '.'.join([parts[0], parts[1], rtt] + ([p for p in pad] if any(pad) else []) + pubs)


def xhttp_mode_now(profile: dict | None, hosts: list[dict], domain: str) -> str:
    """Как сейчас опубликован запасной XHTTP ноды: both | direct | cdn | off (inbound есть, хостов нет) | '' (нет XHTTP).
    Хосты ищутся на XHTTP-inbound профиля по адресу ноды: профиль бывает общим у нескольких нод."""
    x = xhttp_of((profile or {}).get('config'))
    xin = next((i for i in (profile or {}).get('inbounds', []) if x and i.get('tag') == x['tag']), None)
    if not x or not xin or not domain:
        return ''
    addrs = {h.get('address') for h in hosts if str(((h.get('inbound') or {}).get('configProfileInboundUuid')) or '') == xin['uuid']}
    direct, cdn = domain in addrs, CDN_PREFIX + domain in addrs
    return 'both' if direct and cdn else 'cdn' if cdn else 'direct' if direct else 'off'


def add_xhttp(config: dict, port: int = XHTTP_PORT, enc: bool = False) -> dict:
    """Копия профиля с запасным VLESS XHTTP+TLS на port: сертификат и sniffing — как у основного inbound,
    путь — случайный (сохраняется, если XHTTP уже был: клиенты не теряют подписку).
    enc — VLESS Encryption + Vision: ключ — прежний, если шифрование уже было."""
    cfg = json.loads(json.dumps(config))
    main = _cert_src(cfg)
    if not main:
        raise StepError('XHTTP: в профиле нет inbound с TLS-сертификатом (у Reality своего сертификата нет). '
                        f'Входы профиля: {inbounds_brief(cfg)}')
    udp_main = is_hy2_inbound(main)  # у Hysteria2 порт UDP — TCP-порту XHTTP не мешает
    if not udp_main and int(main.get('port') or 443) == port:
        raise StepError(f'XHTTP: порт {port} уже занят основным inbound')
    old = xhttp_of(cfg)
    tls = (main.get('streamSettings') or {}).get('tlsSettings') or {}
    dec = ((old or {}).get('decryption') if (old or {}).get('decryption', 'none') != 'none' else vless_decryption()) if enc else 'none'
    ib = {'tag': XHTTP_PREFIX + _base_tag(main['tag']), 'port': port, 'listen': '0.0.0.0', 'protocol': 'vless',
          'settings': {'clients': [], 'decryption': dec, **({'flow': 'xtls-rprx-vision'} if enc else {})},
          'sniffing': {'enabled': True, 'routeOnly': True, 'destOverride': ['http', 'tls']} if udp_main else
                      json.loads(json.dumps(main.get('sniffing') or {'enabled': True, 'routeOnly': True, 'destOverride': ['http', 'tls']})),
          'streamSettings': {'network': 'xhttp', 'security': 'tls',
                             'xhttpSettings': {'path': old['path'] if old else '/' + secrets.token_hex(8), 'mode': 'auto'},
                             'tlsSettings': {'alpn': ['h2', 'http/1.1'], 'minVersion': tls.get('minVersion', '1.2'),
                                             'certificates': json.loads(json.dumps(tls.get('certificates') or [])),
                                             'rejectUnknownSni': False}}}
    cfg['inbounds'] = [i for i in cfg['inbounds'] if not str(i.get('tag', '')).startswith(XHTTP_PREFIX)] + [ib]
    return cfg


def hy2_of(config) -> dict | None:
    """Inbound Hysteria2 профиля: {'tag', 'port', 'obfs'} или None. obfs — пароль Salamander ('' — без обфускации)."""
    for i in (config or {}).get('inbounds', []) if isinstance(config, dict) else []:
        if str(i.get('tag', '')).startswith(HY2_PREFIX):
            udp = (((i.get('streamSettings') or {}).get('finalmask') or {}).get('udp')) or []
            obfs = next((str((m.get('settings') or {}).get('password') or '') for m in udp
                         if isinstance(m, dict) and m.get('type') == 'salamander'), '')
            return {'tag': i['tag'], 'port': int(i.get('port') or HY2_PORT), 'obfs': obfs}
    return None


def hy2_mask(obfs: str, hop: str, port: int) -> dict | None:
    """Final Mask хоста Hysteria2 для клиента: Salamander (как на ноде) и смена портов. Remnawave кладёт её в
    подписку (obfs=salamander и fm=…); без пароля Salamander на хосте клиент с обфускацией не подключится.
    Порядок масок: Salamander — внутренняя, udphop — внешняя."""
    udp = []
    if obfs:
        udp.append({'type': 'salamander', 'settings': {'password': obfs}})
    if hop:
        udp.append({'type': 'udphop', 'settings': {'mode': 'intervalremote', 'interval': HY2_HOP_INTERVAL,
                                                   'remotePorts': f'{hop},{port}'}})
    return {'udp': udp} if udp else None


# параметры QUIC — как в рабочем профиле Remnawave с Hysteria2
HY2_QUIC = {'congestion': 'bbr', 'maxIdleTimeout': 30, 'keepAlivePeriod': 10, 'maxIncomingStreams': 1024,
            'initStreamReceiveWindow': 8388608, 'maxStreamReceiveWindow': 8388608,
            'initConnectionReceiveWindow': 20971520, 'maxConnectionReceiveWindow': 20971520, 'disablePathMTUDiscovery': False}


def add_hy2(config: dict, port: int = HY2_PORT, obfs: str = '', cert: str = '') -> dict:
    """Копия профиля с Hysteria2 на UDP port: сертификат — как у основного inbound (TLS), ALPN h3.
    obfs — пароль Salamander: пакеты QUIC перемешиваются в случайные байты, DPI не видит в них QUIC/HTTP3.
    cert — домен, сертификат Let's Encrypt которого лежит на ноде: у ноды на REALITY своего в профиле нет."""
    cfg = json.loads(json.dumps(config))
    main = _cert_src(cfg)  # у ноды «только Hysteria2» — её же inbound: тег и сертификат прежние
    if cert and not main:
        main = next((i for i in cfg.get('inbounds') or [] if not str(i.get('tag', '')).startswith(EXTRA_PREFIXES)), None)
        if main:
            live = f'/etc/letsencrypt/live/{cert}'
            main = {'tag': main['tag'], 'sniffing': main.get('sniffing'), 'streamSettings': {'tlsSettings': {'certificates': [
                {'certificateFile': f'{live}/fullchain.pem', 'keyFile': f'{live}/privkey.pem'}]}}}
    if not main:
        raise StepError('Hysteria2: в профиле нет inbound с TLS-сертификатом (у Reality своего сертификата нет). '
                        f'Входы профиля: {inbounds_brief(cfg)}')
    tls = (main.get('streamSettings') or {}).get('tlsSettings') or {}
    ib = {'tag': HY2_PREFIX + _base_tag(main['tag']), 'port': port, 'listen': '0.0.0.0', 'protocol': 'hysteria',
          'settings': {'clients': [], 'version': 2},
          'sniffing': json.loads(json.dumps(main.get('sniffing') or {'enabled': True, 'routeOnly': True, 'destOverride': ['http', 'tls', 'quic']})),
          'streamSettings': {'network': 'hysteria', 'security': 'tls', 'hysteriaSettings': {'version': 2},
                             'finalmask': {'quicParams': dict(HY2_QUIC)},
                             'tlsSettings': {'alpn': ['h3'], 'certificates': json.loads(json.dumps(tls.get('certificates') or []))}}}
    if obfs:
        ib['streamSettings']['finalmask']['udp'] = [{'type': 'salamander', 'settings': {'password': obfs}}]
    cfg['inbounds'] = [i for i in cfg['inbounds'] if not str(i.get('tag', '')).startswith(HY2_PREFIX)] + [ib]
    return cfg


def features_of(config) -> set[str]:
    """Какие дополнения уже прописаны в профиле."""
    return {k for k, f in (('psiphon', psiphon_of(config) is not None), ('warp', warp_of(config)),
                           ('xhttp', xhttp_of(config) is not None),
                           ('xenc', (xhttp_of(config) or {}).get('decryption', 'none') != 'none'),
                           ('hy2', hy2_of(config) is not None)) if f}


def apply_extras(config: dict, extras: dict) -> dict:
    if 'psiphon' in extras:
        config = add_psiphon(config, extras['psiphon']['out'], extras['psiphon']['domains'])
    if 'warp' in extras:
        config = add_warp(config, extras['warp']['domains'])
    if 'xhttp' in extras:
        config = add_xhttp(config, int(extras['xhttp'].get('port') or XHTTP_PORT), 'xenc' in extras)
    if 'hy2' in extras:
        now = hy2_of(config)   # Hysteria2 уже есть — пароль прежний, иначе клиенты отвалятся до обновления подписки
        config = add_hy2(config, int(extras['hy2'].get('port') or HY2_PORT), (now or {}).get('obfs') or extras['hy2'].get('obfs') or '',
                         extras['hy2'].get('cert') or '')
    return config


def extras_problem(config, extras: dict, pname: str) -> str:
    """Почему готовый профиль не подходит для этих дополнений ('' — подходит)."""
    if 'psiphon' in extras:
        have, want = psiphon_of(config), extras['psiphon']['out']
        if have is None:
            return f'в профиле «{pname}» нет выхода {PSI_TAG} — добавьте его в панели или удалите профиль, бот создаст заново'
        if have != {'address': want['address'], 'port': int(want['port'])}:
            return (f'Psiphon на ноде слушает {want["address"]}:{want["port"]}, '
                    f'а профиль «{pname}» ведёт на {have["address"]}:{have["port"]}')
    if 'warp' in extras and not warp_of(config):
        return f'в профиле «{pname}» нет выхода {WARP_TAG} — добавьте его в панели или удалите профиль, бот создаст заново'
    if 'xhttp' in extras and not xhttp_of(config):
        return f'в профиле «{pname}» нет inbound {XHTTP_PREFIX}… — удалите профиль в панели, бот создаст заново'
    if 'xenc' in extras and (xhttp_of(config) or {}).get('decryption', 'none') == 'none':
        return f'в профиле «{pname}» у запасного XHTTP нет шифрования VLESS — удалите профиль в панели, бот создаст заново'
    if 'hy2' in extras and not hy2_of(config):
        return f'в профиле «{pname}» нет inbound {HY2_PREFIX}… — удалите профиль в панели, бот создаст заново'
    return ''


def _strip_extras(name: str, tags: list[str]) -> tuple[str, list[str]]:
    while True:
        cut = next((x for _, label, code in EXTRAS for x in (' ' + label, ' ' + code) if name.endswith(x)), None)
        if not cut:
            break
        name = name[:-len(cut)]
    out = []
    for t in tags:
        while any(t.endswith('-' + code) for _, _, code in EXTRAS):
            t = t.rsplit('-', 1)[0]
        out.append(t)
    return name, out


def variant(name: str, tags: list[str], feats: set[str]) -> tuple[str, dict[str, str]]:
    """Имя профиля и теги inbound для набора дополнений, в одном порядке: «NV Vision Psiphon WARP», Vision-NV-PS-WP.
    Суффиксы прежних дополнений снимаются, так что результат не зависит от того, что включали раньше."""
    base, btags = _strip_extras(name, tags)
    labels = [label for key, label, _ in EXTRAS if key in feats]
    codes = [code for key, _, code in EXTRAS if key in feats]
    full = ' '.join([base] + labels)
    if len(full) > 29:  # в панели имя профиля — меньше 30 символов
        full = (base[:29 - len(' '.join([''] + codes))].rstrip() + ' ' + ' '.join(codes)).strip()
    return full, {old: '-'.join([b] + codes) for old, b in zip(tags, btags)}


def balancer_tag_of(template_json) -> str | None:
    """Тег, хосты с которым подтягивает шаблон-балансировщик (remnawave.injectHosts tagRegex ^TAG$), или None."""
    try:
        for e in template_json['remnawave']['injectHosts']:
            sel = e.get('selector') or {}
            m = re.fullmatch(r'\^?([A-Za-z0-9_]+)\$?', sel.get('pattern', '')) if sel.get('type') == 'tagRegex' else None
            if m:
                return m.group(1).upper()
    except (KeyError, TypeError):
        pass
    return None


def host_reach(hosts: list[dict], templates: list[dict]) -> dict[str, list[str] | None]:
    """Скрытый хост попадает в подписку только через балансировщик: шаблон с remnawave.injectHosts, который выбирает
    его (по тегу или названию), и видимый включённый хост с этим шаблоном. UUID скрытого хоста → названия хостов-
    балансировщиков, которые его подтягивают; [] — ни один; None — селектор незнакомый, сказать нельзя."""
    def picks(sel: dict, h: dict) -> bool | None:
        try:
            if sel.get('type') == 'tagRegex':
                return any(re.search(sel.get('pattern') or '', t) for t in (h.get('tags') or []))
            if sel.get('type') == 'remarkRegex':
                return bool(re.search(sel.get('pattern') or '', h.get('remark') or ''))
            if sel.get('type') == 'uuids' and isinstance(sel.get('values'), list):
                return h['uuid'] in sel['values']
        except re.error:
            return None
        return None
    shown = {}  # шаблон → видимые включённые хосты с ним (их видят клиенты)
    for h in hosts:
        if h.get('xrayJsonTemplateUuid') and not h.get('isHidden') and not h.get('isDisabled'):
            shown.setdefault(h['xrayJsonTemplateUuid'], []).append(h.get('remark') or h.get('address') or '')
    out: dict[str, list[str] | None] = {}
    for h in hosts:
        if not h.get('isHidden') or h.get('isDisabled'):
            continue
        names, unknown = [], False
        for t in templates:
            tj = t.get('templateJson') if isinstance(t.get('templateJson'), dict) else {}
            inj = ((tj.get('remnawave') or {}).get('injectHosts') or []) if isinstance(tj.get('remnawave'), dict) else []
            res = [picks(e.get('selector') or {}, h) for e in inj if isinstance(e, dict)]
            if any(res):
                names += shown.get(t['uuid'], [])
            elif None in res:
                unknown = True
        out[h['uuid']] = sorted(set(names)) if names or not unknown else None
    return out


def balancer_base(xray: list[dict]) -> dict | None:
    """Шаблон, который копируем под страну: балансировщик по общему тегу NORMAL (эталон), иначе — любой
    с одной группой инжекта, иначе — любой балансировщик."""
    bal = [t for t in xray if balancer_tag_of(t.get('templateJson'))]
    one = [t for t in bal if len(((t.get('templateJson') or {}).get('remnawave') or {}).get('injectHosts') or []) == 1]
    return (next((t for t in one if balancer_tag_of(t['templateJson']) == 'NORMAL'), None)
            or next(iter(one), None) or next(iter(bal), None))


def balancer_broken(tj) -> bool:
    """Две группы инжекта с одним префиксом — у клиента «duplicate outbound tag»."""
    try:
        prefixes = [e.get('tagPrefix') for e in tj['remnawave']['injectHosts']]
    except (KeyError, TypeError):
        return False
    return len(prefixes) != len(set(prefixes))


def with_fallback(tj) -> dict | None:
    """Шаблон с запасным путём (fallbackTag) у балансировщиков или None, если менять нечего. Без него Xray при random и roundRobin
    не смотрит на проверку доступности, и упавшая нода получает свою долю соединений. Запасной — первый хост группы: block при
    ложном отказе проверки оставил бы клиента без сети, direct пустил бы трафик мимо VPN."""
    try:
        pres = [e['tagPrefix'] for e in tj['remnawave']['injectHosts'] if e.get('tagPrefix')]
        bals = tj['routing']['balancers']
        seen = (tj.get('burstObservatory') or tj.get('observatory') or {}).get('subjectSelector') or []
    except (KeyError, TypeError, AttributeError):
        return None
    out = copy.deepcopy(tj)
    n = 0
    for b, new in zip(bals, out['routing']['balancers']):
        mine = [p for p in pres if any(p.startswith(s) for s in b.get('selector') or [])]
        # без проверки доступности запасной путь для random не работает, а чужую группу не подставляем
        if b.get('fallbackTag') or not mine or not any(mine[0].startswith(s) for s in seen):
            continue
        new['fallbackTag'] = mine[0]
        n += 1
    return out if n else None


def make_balancer_template(base: dict, tag: str) -> dict:
    """Копия шаблона-балансировщика под другой тег: injectHosts ^TAG$ с префиксом tag, селекторы балансиров и наблюдателя."""
    tag = tag.upper()
    if not TAG_RE.match(tag):
        raise StepError('тег балансировщика: латиница, цифры, подчёркивание')
    t = copy.deepcopy(base)
    inject = ((t.get('remnawave') or {}).get('injectHosts')) or []
    if not inject:
        raise StepError('выбранный шаблон не похож на балансировщик: нет remnawave.injectHosts')
    old = [e.get('tagPrefix') for e in inject if e.get('tagPrefix')]
    new = tag.lower()
    # одна группа инжекта: две группы с одним тегом и префиксом дают клиенту одинаковые теги outbound'ов
    # («duplicate outbound tag» — клиент не запускается)
    e = inject[0]
    e['selector'] = {'type': 'tagRegex', 'pattern': f'^{tag}$'}
    e['tagPrefix'] = new
    e.setdefault('selectFrom', 'ALL')
    t['remnawave']['injectHosts'] = [e]

    def swap(lst):
        if not isinstance(lst, list):
            return [new]
        out = []
        for x in lst:
            x = new if x in old else x
            if x not in out:
                out.append(x)
        return out if new in out else [new]
    for b in ((t.get('routing') or {}).get('balancers') or []):
        b['selector'] = swap(b.get('selector'))
    for key in ('burstObservatory', 'observatory'):
        if isinstance(t.get(key), dict) and 'subjectSelector' in t[key]:
            t[key]['subjectSelector'] = swap(t[key]['subjectSelector'])
    for b in ((t.get('routing') or {}).get('balancers') or []):
        if b.get('fallbackTag') in old:          # запасной путь образца — на первую ноду этой страны
            b['fallbackTag'] = new
    return with_fallback(t) or t


def active_inbounds(pnode: dict) -> list[str]:
    """UUID активных inbound ноды. В ответе панели это объекты {uuid, tag, port…}, в запросах — просто UUID."""
    return [x.get('uuid') if isinstance(x, dict) else x for x in ((pnode.get('configProfile') or {}).get('activeInbounds') or [])]


_DNS: dict[str, tuple[float, set[str]]] = {}
_DNS_LOCK = threading.Lock()


def _resolve_v4(host: str) -> set[str]:
    with _DNS_LOCK:
        hit = _DNS.get(host)
    if hit and time.time() - hit[0] < 120:
        return hit[1]
    try:
        ips = {a[4][0] for a in socket.getaddrinfo(host, None, socket.AF_INET)}
    except (OSError, UnicodeError):
        ips = set()
    with _DNS_LOCK:
        _DNS[host] = (time.time(), ips)
    return ips


def resolve_many(hosts, timeout: float = 3) -> dict[str, set[str]]:
    """IPv4 адреса доменов — параллельно и с кэшем на 2 минуты. Кто не ответил за timeout — пусто сейчас
    (резолв доходит в фоне и ляжет в кэш): один медленный домен не держит страницу."""
    out = {h: {h} for h in set(hosts) if h and is_ip(h)}
    names = [h for h in set(hosts) if h and h not in out]
    if names:
        from concurrent.futures import wait
        ex = ThreadPoolExecutor(max_workers=min(16, len(names)))
        fs = {ex.submit(_resolve_v4, n): n for n in names}
        done, _ = wait(fs, timeout=timeout)
        out.update({fs[f]: f.result() if f in done else set() for f in fs})
        ex.shutdown(wait=False)
    return out


def safe_addresses(items) -> None:
    """Адрес ноды или хоста из панели попадает в команды на серверах. Панель группы может указать пользователь,
    поэтому всё, что не IP и не домен, обнуляем сразу на входе."""
    for x in items if isinstance(items, list) else []:
        a = x.get('address') if isinstance(x, dict) else None
        # IP (и IPv6), домены — в том числе .рф и xn-- — проходят; пробелы, кавычки, $ ; | и прочее — нет
        if isinstance(a, str) and a and not re.fullmatch(r'[\w.\-:\[\]]+', a):
            x['address'] = ''


def free_node_name(name: str, taken: set) -> str:
    """Имя ноды для панели (до 30 символов), которого там ещё нет: nl1 → nl1-2 → nl1-3 …"""
    base = name[:30]
    if base not in taken:
        return base
    for i in range(2, 100):
        cand = f'{name[:30 - len(str(i)) - 1]}-{i}'
        if cand not in taken:
            return cand
    return f'{name[:21]}-{secrets.token_hex(4)}'


def in_parallel(fns: list, workers: int = 8) -> list:
    """Несколько чтений из панели разом: ответы в том же порядке, первая ошибка — наружу."""
    if len(fns) < 2:
        return [f() for f in fns]
    with ThreadPoolExecutor(min(workers, len(fns))) as ex:
        return list(ex.map(lambda f: f(), fns))


class Panel:
    def __init__(self, url: str, token: str, cookie: str = '', extra_headers: dict | None = None):
        self.url = url.rstrip('/')
        self.h = {'Authorization': f'Bearer {token}', 'Accept': 'application/json'}
        if cookie:
            self.h['Cookie'] = cookie
        if self.url.startswith('http://'):
            # прямое обращение к бэкенду без reverse-proxy
            self.h['X-Forwarded-Proto'] = 'https'
            self.h['X-Forwarded-For'] = '127.0.0.1'
        self.h.update(extra_headers or {})

    def call(self, method, path, body=None):
        code, data = http(method, self.url + path, self.h, body)
        if data.get('not_json'):
            what = f'страницу «{data["title"]}»' if data.get('title') else 'не JSON'
            if data.get('location'):
                what = f'перенаправление на {data["location"][:80]}'
            hint = ('прокси не пропустил запрос: проверьте cookie-защиту (вставьте секретную ссылку входа целиком)'
                    if 'Cookie' in self.h else 'похоже, панель закрыта cookie-защитой — заполните поле «Cookie-защита»')
            raise StepError(f'панель вернула {what} (HTTP {code}) вместо API: {hint}. '
                            f'Также проверьте адрес — нужен тот, по которому открывается панель')
        if code >= 300:
            hint = ''
            if code in (403, 404, 444):
                hint = ' (проверьте cookie-защиту и адрес панели)'
            if code == 401:
                hint = ' (неверный API-токен: Панель → Настройки → API Tokens)'
            msg = data.get('message') or data.get('error') or str(data)
            errs = data.get('errors') if isinstance(data, dict) else None
            if isinstance(errs, list) and errs:  # подробности проверки: какое поле и что не так
                msg = f'{msg} — ' + '; '.join(
                    (f'{".".join(map(str, e.get("path") or []))}: {e.get("message", "")}' if isinstance(e, dict) else str(e))
                    for e in errs[:4])
            raise StepError(f'панель {method} {path}: HTTP {code}{hint}: {str(msg)[:300]}')
        out = data.get('response', data)
        if method == 'GET' and path.split('?')[0] in ('/api/nodes', '/api/hosts'):
            safe_addresses(out)
        return out

    def secret_key(self) -> str:
        return self.call('GET', '/api/keygen')['secretKey']

    def check(self) -> str:
        """Проверка доступа: ключ + список профилей. Возвращает короткое описание."""
        self.secret_key()
        total = self.call('GET', '/api/config-profiles')['total']
        nodes = len(self.call('GET', '/api/nodes'))
        return f'профилей: {total}, нод: {nodes}'

    def meta(self) -> dict:
        """Сквады и Xray-шаблоны панели (для выбора при установке)."""
        squads = [{'uuid': x['uuid'], 'name': x['name'], 'inbounds': [i.get('uuid') for i in x.get('inbounds') or [] if isinstance(i, dict)]}
                  for x in self.call('GET', '/api/internal-squads')['internalSquads']]
        tpls = []
        for t in self.templates():
            if t.get('templateType') == 'XRAY_JSON':
                tpls.append({'uuid': t['uuid'], 'name': t['name'], 'balancer_tag': balancer_tag_of(t.get('templateJson'))})
        profiles = [{'uuid': p['uuid'], 'name': p['name'],
                     'inbounds': [{'uuid': i['uuid'], 'tag': i['tag'], 'port': i.get('port'), 'type': i.get('type'),
                                   'security': i.get('security')} for i in p.get('inbounds', [])],
                     'psiphon': psiphon_of(p.get('config')) is not None, 'warp': warp_of(p.get('config'))}
                    for p in self.call('GET', '/api/config-profiles')['configProfiles']]
        btpl = {t['uuid'] for t in tpls if t['balancer_tag']}
        tname = {t['uuid']: t['name'] for t in tpls}
        pname = {p['uuid']: p['name'] for p in profiles}
        hosts = [{'uuid': x['uuid'], 'remark': x.get('remark', ''), 'address': x.get('address', ''), 'port': x.get('port'),
                  'hidden': bool(x.get('isHidden')), 'disabled': bool(x.get('isDisabled')), 'tags': x.get('tags') or [],
                  'balancer': x.get('xrayJsonTemplateUuid') in btpl,
                  'profile': pname.get((x.get('inbound') or {}).get('configProfileUuid'), ''),
                  'template': tname.get(x.get('xrayJsonTemplateUuid'), ''), 'template_uuid': x.get('xrayJsonTemplateUuid') or '',
                  'profile_uuid': (x.get('inbound') or {}).get('configProfileUuid') or '',
                  'inbound_uuid': (x.get('inbound') or {}).get('configProfileInboundUuid') or ''}
                 for x in sorted(self.call('GET', '/api/hosts'), key=lambda x: x.get('viewPosition', 0))]
        return {'squads': squads, 'templates': tpls, 'profiles': profiles, 'hosts': hosts}

    def place_hosts(self, mine: list[str], place: dict, log):
        """Ставит только что созданные хосты (mine) после хоста place['after'] ('' — в самое начало).
        Хосты с адресами из place['before'] — новые хосты той же установки, которые по плану идут раньше:
        если они уже на месте, встаём за ними, поэтому порядок не зависит от того, какая нода готова первой."""
        hosts = sorted(self.call('GET', '/api/hosts'), key=lambda x: x.get('viewPosition', 0))
        ours = [x for x in hosts if x['uuid'] in mine]
        rest = [x for x in hosts if x['uuid'] not in mine]
        if not ours:
            return
        after = place.get('after')
        if after:
            idx = next((i for i, x in enumerate(rest) if x['uuid'] == after), None)
            if idx is None:
                log('панель: хоста, после которого ставить новые, больше нет — оставил в конце')
                return
        else:
            idx = -1
        before = set(place.get('before') or [])
        while idx + 1 < len(rest) and rest[idx + 1].get('address') in before:
            idx += 1
        order = rest[:idx + 1] + ours + rest[idx + 1:]
        positions = sorted(x.get('viewPosition', i) for i, x in enumerate(hosts))
        if len(set(positions)) != len(positions):
            positions = list(range(1, len(hosts) + 1))
        changes = [{'uuid': x['uuid'], 'viewPosition': pos} for x, pos in zip(order, positions)
                   if x.get('viewPosition') != pos]
        if changes:
            self.call('POST', '/api/hosts/actions/reorder', {'hosts': changes})
        prev = rest[idx]['remark'] if idx >= 0 else None
        log('панель: хосты поставлены ' + (f'после «{prev}»' if prev else 'в начало списка'))

    def templates(self) -> list[dict]:
        """Шаблоны подписки с содержимым. Список панели отдаёт их без templateJson — Xray JSON дочитываем по одному."""
        rows = self.call('GET', '/api/subscription-templates')['templates']
        return in_parallel([lambda t=t: {**t, **(self.call('GET', f'/api/subscription-templates/{t["uuid"]}') or {})}
                            if t.get('templateType') == 'XRAY_JSON' and t.get('templateJson') is None else t for t in rows])

    def balancer_templates(self) -> set[str]:
        """UUID Xray-шаблонов с балансировкой (injectHosts по тегу). Просто шаблон у хоста — ещё не балансировщик."""
        return {t['uuid'] for t in self.templates()
                if t.get('templateType') == 'XRAY_JSON' and balancer_tag_of(t.get('templateJson'))}

    def ensure_balancer(self, tag: str, base_uuid: str | None, remark: str, prof: dict, inbound: dict,
                        node: dict, log, tls: bool = True) -> str | None:
        """Шаблон Balancer_<tag> (копия базового с подстановкой тега) и видимый хост-балансировщик с ним.
        Возвращает UUID хоста-балансировщика, если он создан сейчас.
        Если они уже есть — ничего не меняем: новые скрытые хосты с тегом подхватятся сами."""
        tag = tag.upper()
        tpls = self.templates()
        xray = [t for t in tpls if t.get('templateType') == 'XRAY_JSON']
        tpl = next((t for t in xray if balancer_tag_of(t.get('templateJson')) == tag), None)
        if tpl and balancer_broken(tpl.get('templateJson')):  # собран прошлой версией бота: две одинаковые группы
            base = next((t for t in xray if t['uuid'] == base_uuid), None) if base_uuid else None
            base = base or balancer_base([t for t in xray if t['uuid'] != tpl['uuid']])
            if base:
                from .balfix import heal
                tpl = self.call('PATCH', '/api/subscription-templates', {'uuid': tpl['uuid'],
                                                                          'templateJson': heal(make_balancer_template(base['templateJson'], tag))})
                log(f'панель: шаблон «{tpl.get("name", tag)}» пересобран из «{base["name"]}» — была ошибка duplicate outbound tag')
        elif tpl:
            log(f'панель: шаблон балансировщика для {tag} уже есть — «{tpl["name"]}»')
        else:
            base = next((t for t in xray if t['uuid'] == base_uuid), None) if base_uuid else None
            base = base or balancer_base(xray)
            if not base:
                raise StepError('в панели нет Xray-шаблона с балансировщиком (remnawave.injectHosts), чтобы скопировать его')
            from .balfix import heal
            body = heal(make_balancer_template(base['templateJson'], tag))
            name = f'Balancer_{tag.lower()}'
            tpl = self.call('POST', '/api/subscription-templates', {'name': name, 'templateType': 'XRAY_JSON'})
            tpl = self.call('PATCH', '/api/subscription-templates', {'uuid': tpl['uuid'], 'templateJson': body})
            log(f'панель: шаблон «{name}» создан из «{base["name"]}»')
        hosts = self.call('GET', '/api/hosts')
        bh = next((h for h in hosts if h.get('xrayJsonTemplateUuid') == tpl['uuid']), None)
        if bh:
            log(f'панель: хост-балансировщик «{bh["remark"]}» уже есть')
            new = None
        else:
            new = self.call('POST', '/api/hosts', {**self.host_body(prof, inbound, node, tls), 'remark': remark[:100],
                                                   'xrayJsonTemplateUuid': tpl['uuid']})['uuid']
            log(f'панель: хост-балансировщик «{remark}» создан')
        return new  # UUID нового хоста-балансировщика или None, если он уже был

    def make_balancer(self, uuids: list[str], tag: str, remark: str, base_uuid: str | None, log) -> dict:
        """Балансировщик из готовых хостов: шаблон Balancer_<tag> и видимый хост с ним (как при установке),
        выбранные хосты — скрытые с тегом tag. Если балансировщик с этим тегом уже есть — хосты просто добавляются в него.
        Хост-балансировщик берёт inbound, адрес и порт первого выбранного хоста и встаёт на его место в списке."""
        tag = (tag or '').strip().upper()
        if not TAG_RE.match(tag):
            raise StepError('тег: латиница, цифры, подчёркивание, до 30 символов')
        want = list(dict.fromkeys(uuids or []))
        hosts = sorted(self.call('GET', '/api/hosts'), key=lambda x: x.get('viewPosition', 0))
        by = {h['uuid']: h for h in hosts}
        sel = [by[u] for u in want if u in by]
        if not sel:
            raise StepError('выбранных хостов в панели нет — обновите список')
        btpl = self.balancer_templates()
        if any(h.get('xrayJsonTemplateUuid') in btpl for h in sel):
            raise StepError('среди выбранных есть хост-балансировщик — в другой балансировщик его не завернуть')
        first = sel[0]
        prof = next((p for p in self.call('GET', '/api/config-profiles')['configProfiles']
                     if p['uuid'] == (first.get('inbound') or {}).get('configProfileUuid')), None)
        inbound = next((i for i in (prof or {}).get('inbounds', [])
                        if i['uuid'] == (first.get('inbound') or {}).get('configProfileInboundUuid')), None)
        if not inbound:
            raise StepError(f'у хоста «{first.get("remark")}» нет профиля с inbound в панели')
        tls = first.get('securityLayer') == 'TLS'
        node = {'domain': first.get('sni') or first.get('address') or '', 'name': remark,
                'host': {'fingerprint': first.get('fingerprint') or 'firefox'}}
        bh = self.ensure_balancer(tag, base_uuid or None, (remark or tag).strip(), prof, inbound, node, log, tls)
        if bh:
            self.call('PATCH', '/api/hosts', {'uuid': bh, 'address': first.get('address') or node['domain'],
                                              'port': int(first.get('port') or 443)})
        hidden = 0
        for h in sel:
            tags = list(dict.fromkeys([*(h.get('tags') or []), tag]))
            if h.get('isHidden') and tag in (h.get('tags') or []):
                continue
            self.call('PATCH', '/api/hosts', {'uuid': h['uuid'], 'isHidden': True, 'tags': tags})
            hidden += 1
            log(f'панель: «{h.get("remark")}» — скрытый, тег {tag}')
        if bh:
            idx = next(i for i, x in enumerate(hosts) if x['uuid'] == first['uuid'])
            try:
                self.place_hosts([bh], {'after': hosts[idx - 1]['uuid'] if idx else ''}, log)
            except StepError as e:
                log(f'панель: не удалось переставить хост-балансировщик: {e}')
        return {'created': bool(bh), 'uuid': bh, 'tag': tag, 'hidden': hidden, 'hosts': len(sel)}

    def register(self, node: dict, profile_config: dict, squads: list[str], node_port: int, log,
                 extras: dict | None = None):
        # Один общий профиль на все ноды: тег Vision-NV (уникален в панели), сертификат — через ссылку CERT_LINK.
        # Ноды с дополнениями (Psiphon, WARP) — в своём общем профиле: там выходы, которых на остальных нодах нет.
        extras = extras or {}
        tag, pname = SHARED_TAG, SHARED_PROFILE
        profile_config = shared_profile(profile_config, node['domain'])
        if extras:
            pname, tmap = variant(SHARED_PROFILE, [SHARED_TAG], set(extras))
            tag = tmap[SHARED_TAG]
            profile_config = apply_extras(retag(profile_config, SHARED_TAG, tag), extras)
        profiles = self.call('GET', '/api/config-profiles')['configProfiles']
        prof = next((p for p in profiles if p['name'] == pname), None)
        if prof:
            # не перезаписываем: изменение профиля перезапускает Xray на всех нодах сразу
            log(f'панель: общий профиль «{pname}» уже есть')
            problem = extras_problem(prof.get('config'), extras, pname)
            if problem:
                raise StepError(problem)
        else:
            prof = self.call('POST', '/api/config-profiles', {'name': pname, 'config': profile_config})
            log(f'панель: общий профиль «{pname}» создан' + ''.join(
                f', {label} для: {", ".join(extras[key]["domains"])}' for key, label, _ in EXTRAS
                if key in extras and (extras[key] or {}).get('domains')))
        inbound = next((i for i in prof['inbounds'] if i['tag'] == tag), None)
        if not inbound:
            raise StepError(f'в профиле нет inbound {tag}')
        xin = [i for i in prof['inbounds'] if i['tag'] in {x + tag for x in EXTRA_PREFIXES}]
        self.attach(node, prof, [inbound], squads, node_port, log, tls=True, also=xin)
        return prof

    def node_hosts(self, pnode: dict, domains: set[str], ips: set[str] = frozenset(),
                   hosts: list[dict] | None = None) -> list[dict]:
        """Хосты этой ноды: привязаны к ней в панели или их адрес — её IP / известный боту домен / домен с её IP.
        hosts — уже загруженный /api/hosts (чтобы не ходить в панель второй раз)."""
        active = set(active_inbounds(pnode))
        names = {pnode['address']} | set(domains)
        names |= {CDN_PREFIX + d for d in names if d and not is_ip(d)}  # хост запасного XHTTP через Cloudflare
        mine_ips = {pnode['address']} | set(ips)
        cand = [h for h in (self.call('GET', '/api/hosts') if hosts is None else hosts)
                if (h.get('inbound') or {}).get('configProfileInboundUuid') in active]
        need = {h['address'] for h in cand
                if h.get('address') and not (pnode['uuid'] in (h.get('nodes') or []) or h.get('address') in names)}
        found = resolve_many(need)  # все домены разом, а не по очереди
        return [h for h in cand if pnode['uuid'] in (h.get('nodes') or []) or h.get('address') in names
                or (h.get('address') and mine_ips & found.get(h['address'], set()))]

    def bind_hosts(self, uuid: str, domains: set[str], ips: set[str]) -> int:
        """Поле «Ноды» у хостов этой ноды: видно, чей это хост. На подключение не влияет. Хосты-балансировщики
        общие для многих нод — их не привязываем: иначе они ушли бы вместе с одной нодой. Уже привязанные не трогаем."""
        from .viaexit import is_copy
        pnode = next((n for n in self.call('GET', '/api/nodes') if n['uuid'] == uuid), None)
        if not pnode:
            return 0
        n, btpl = 0, self.balancer_templates()
        for h in self.node_hosts(pnode, (domains | ips) - {''}, ips - {''}):
            if not (h.get('nodes') or h.get('xrayJsonTemplateUuid') in btpl or is_copy(h)):
                self.call('PATCH', '/api/hosts', {'uuid': h['uuid'], 'nodes': [uuid]})
                n += 1
        return n

    def upgrade_node(self, pnode: dict, extras: dict, hosts: list[dict], log) -> dict:
        """Переводит ноду в вариант её профиля с дополнениями: профиль-копия с выходами и правилами,
        нода, её хосты и сквады — на inbound'ы копии. Остальные ноды старого профиля не задеты."""
        cp = pnode.get('configProfile') or {}
        profiles = self.call('GET', '/api/config-profiles')['configProfiles']
        cur = next((p for p in profiles if p['uuid'] == cp.get('activeConfigProfileUuid')), None)
        if not cur:
            raise StepError('у ноды в панели нет профиля')
        feats = features_of(cur.get('config')) | set(extras)
        if feats == features_of(cur.get('config')) and not extras_problem(cur.get('config'), extras, cur['name']):
            log(f'панель: в профиле «{cur["name"]}» всё уже есть')
            return cur
        vname, tmap = variant(cur['name'], [i['tag'] for i in cur['inbounds']], feats)
        prof = next((p for p in profiles if p['name'] == vname), None)
        if prof:
            log(f'панель: профиль «{vname}» уже есть')
            problem = extras_problem(prof.get('config'), extras, vname)
            if problem:
                raise StepError(problem)
        else:
            cfg = cur.get('config') or {}
            for old, new in tmap.items():
                cfg = retag(cfg, old, new)
            prof = self.call('POST', '/api/config-profiles', {'name': vname, 'config': apply_extras(cfg, extras)})
            log(f'панель: профиль «{vname}» создан из «{cur["name"]}»')
        self.move_node(pnode, cur, prof, tmap, hosts, log)
        return prof

    def move_node(self, pnode: dict, cur: dict, prof: dict, tmap: dict[str, str], hosts: list[dict], log,
                  squads: bool = True) -> None:
        """Нода, её хосты и (если squads) сквады — с inbound'ов cur на inbound'ы prof по карте тегов tmap."""
        vname = prof['name']
        by_tag = {i['tag']: i['uuid'] for i in prof['inbounds']}
        old_tag = {i['uuid']: i['tag'] for i in cur['inbounds']}
        umap = {u: by_tag[tmap[t]] for u, t in old_tag.items() if tmap.get(t) in by_tag}
        active = [umap[u] for u in active_inbounds(pnode) if u in umap]
        if not active:
            raise StepError(f'в профиле «{vname}» нет inbound для этой ноды')
        extra_in = [i['uuid'] for i in prof['inbounds'] if i['tag'].startswith(EXTRA_PREFIXES)]
        active += [u for u in extra_in if u not in active]  # запасной XHTTP и Hysteria2 — тоже на ноде
        # Сначала сквады: панель собирает пользователей ноды из сквадов в момент смены профиля.
        # Если inbound в сквады попадёт позже, нода поднимется с новым профилем без пользователей —
        # и подключиться к ней нельзя, пока её не перезапустят.
        # Круг тех, кто видит ноду, при этом не меняется: «личная» нода остаётся личной.
        from . import squadview
        squadview.carry(self, hosts, umap, extra_in, log, vname, grant=squads)
        self.call('PATCH', '/api/nodes', {'uuid': pnode['uuid'],
                                          'configProfile': {'activeConfigProfileUuid': prof['uuid'], 'activeInbounds': active}})
        pnode['configProfile'] = {'activeConfigProfileUuid': prof['uuid'], 'activeInbounds': active}
        log(f'панель: нода «{pnode["name"]}» переведена в «{vname}»')
        for h in hosts:
            u = h['inbound']['configProfileInboundUuid']
            if u in umap:
                self.call('PATCH', '/api/hosts', {'uuid': h['uuid'], 'inbound': {
                    'configProfileUuid': prof['uuid'], 'configProfileInboundUuid': umap[u]}})
                h['inbound'] = {'configProfileUuid': prof['uuid'], 'configProfileInboundUuid': umap[u]}
        log(f'панель: хосты ноды ({len(hosts)}) — на inbound «{vname}»')
        self.restart_node(pnode, log)

    def xhttp_publish(self, prof: dict, domain: str, ip: str, remark: str, cf: 'Cloudflare | None', log,
                      mode: str = 'both', opts: dict | None = None) -> None:
        """Хосты запасного XHTTP по режиму: direct — напрямую (домен ноды:порт), cdn — через Cloudflare CDN
        (cdn-домен, оранжевое облако), both — оба. Хосты другого режима, оставшиеся с прошлого раза, убираются.
        opts — уникальные настройки ноды (stealth): свой порт прямого хоста, отпечаток, xhttpExtraParams."""
        opts = opts or {}
        own = {k: v for k, v in (('fingerprint', opts.get('xhttp_fingerprint')),
                                 ('xhttpExtraParams', opts.get('xhttp_extra') or json.loads(json.dumps(XHTTP_EXTRA)))) if v}
        mode = xhttp_mode(mode)
        x = xhttp_of(prof.get('config'))
        xin = next((i for i in prof['inbounds'] if x and i['tag'] == x['tag']), None)
        if not x or not xin:
            raise StepError(f'в профиле «{prof["name"]}» нет запасного XHTTP')
        cdn, cdn_port = CDN_PREFIX + domain, x['port']
        want_cdn = mode in ('cdn', 'both')
        if want_cdn and cf is None:
            if mode == 'cdn':
                raise StepError('XHTTP через CDN: нужен токен Cloudflare (общий в «Подключениях» или у группы)')
            log('⚠️ нет токена Cloudflare — хост через CDN не создан, только прямой')
            want_cdn = False
        if want_cdn:
            cf.upsert_a(cdn, ip, log, proxied=True)
            if cf.xhttp_rules(cdn, x['port'], log):
                cdn_port = 443
        targets = ([(domain, int(opts.get('xhttp_port') or x['port']), 'XHTTP')] if mode in ('direct', 'both') else []) + \
            ([(cdn, cdn_port, CDN_MARK)] if want_cdn else [])
        hosts = self.call('GET', '/api/hosts')
        mine = [h for h in hosts if str(((h.get('inbound') or {}).get('configProfileInboundUuid')) or '') == xin['uuid']]
        keep = {a for a, _, _ in targets}
        for h in mine:  # смена режима: лишний хост этой ноды — убрать
            if h.get('address') in {domain, cdn} - keep:
                self.call('DELETE', f'/api/hosts/{h["uuid"]}')
                log(f'панель: хост «{h.get("remark", "")}» удалён (XHTTP: {XHTTP_MODES[mode]})')
        if not want_cdn and cf is not None and any(h.get('address') == cdn for h in mine):
            try:
                cf.delete_a(cdn, ip, log)
                cf.xhttp_rules(cdn, x['port'], log, add=False)
            except StepError as e:
                log(f'⚠️ Cloudflare: {e}')
        for addr, port, label in targets:
            body = {'inbound': {'configProfileUuid': prof['uuid'], 'configProfileInboundUuid': xin['uuid']},
                    'remark': f'{remark} {label}'[:100], 'address': addr, 'port': port, 'path': x['path'], 'sni': addr, 'host': addr,
                    'alpn': 'h2,http/1.1', 'fingerprint': FP, 'securityLayer': 'TLS', **own}
            have = next((h for h in mine if h.get('address') == addr), None)
            if have:
                rem = have.get('remark') or ''
                if label == CDN_MARK and rem.endswith(' CDN'):  # прежняя подпись хоста через CDN — на облачко
                    own = {**own, 'remark': (rem[:-4] + ' ' + CDN_MARK)[:100]}
                self.call('PATCH', '/api/hosts', {'uuid': have['uuid'], 'port': port, 'path': x['path'], **own})
                log(f'панель: хост «{have.get("remark", addr)}» обновлён ({addr}:{port})')
            else:
                self.call('POST', '/api/hosts', body)
                log(f'панель: хост «{body["remark"]}» создан ({addr}:{port})')

    def xhttp_unpublish(self, cur: dict, domain: str, ip: str, cf: 'Cloudflare | None', log) -> None:
        """Убрать запасной XHTTP ноды: её хосты на XHTTP-inbound профиля cur, запись cdn-домена и правила Cloudflare."""
        x = xhttp_of(cur.get('config'))
        xin = next((i['uuid'] for i in cur.get('inbounds', []) if x and i['tag'] == x['tag']), None)
        cdn = CDN_PREFIX + domain if domain else ''
        if xin:
            for h in self.call('GET', '/api/hosts'):
                if ((h.get('inbound') or {}).get('configProfileInboundUuid') == xin and h.get('address') in {domain, cdn, ip} - {''}):
                    self.call('DELETE', f'/api/hosts/{h["uuid"]}')
                    log(f'панель: хост «{h.get("remark", "")}» удалён (запасной XHTTP)')
        if cf and cdn:
            try:
                cf.delete_a(cdn, ip, log)
                cf.xhttp_rules(cdn, (x or {}).get('port', XHTTP_PORT), log, add=False)
            except StepError as e:
                log(f'⚠️ Cloudflare: {e}')

    def hy2_publish(self, prof: dict, domain: str, remark: str, port: int | None, log, hop: str = '') -> None:
        """Хост Hysteria2 ноды: домен ноды, UDP-порт (свой при уникальных настройках), SNI — домен, ALPN h3.
        Final Mask хоста — Salamander с паролем из профиля и, если hop, смена портов по этому диапазону."""
        x = hy2_of(prof.get('config'))
        hin = next((i for i in prof['inbounds'] if x and i['tag'] == x['tag']), None)
        if not x or not hin:
            raise StepError(f'в профиле «{prof["name"]}» нет Hysteria2')
        port = int(port or x['port'])
        mask = hy2_mask(x.get('obfs') or '', hop, port)
        what = ' + '.join(w for w, on in (('Salamander', x.get('obfs')), (f'смена портов {hop}', hop)) if on)
        mine = [h for h in self.call('GET', '/api/hosts')
                if (h.get('inbound') or {}).get('configProfileInboundUuid') == hin['uuid'] and h.get('address') == domain]
        if mine:
            self.call('PATCH', '/api/hosts', {'uuid': mine[0]['uuid'], 'port': port, 'finalMask': mask})
            log(f'панель: хост «{mine[0].get("remark", domain)}» обновлён ({domain}:{port}/udp' + (f', {what}' if what else '') + ')')
            return
        body = {'inbound': {'configProfileUuid': prof['uuid'], 'configProfileInboundUuid': hin['uuid']},
                'remark': f'{remark} HY2'[:100], 'address': domain, 'port': port, 'sni': domain, 'alpn': 'h3', 'securityLayer': 'TLS'}
        if mask:
            body['finalMask'] = mask
        self.call('POST', '/api/hosts', body)
        log(f'панель: хост «{body["remark"]}» создан ({domain}:{port}/udp' + (f', {what}' if what else '') + ')')

    def hy2_unpublish(self, cur: dict, domain: str, ip: str, log) -> None:
        """Убрать хосты Hysteria2 ноды (её домен или IP) с inbound'а профиля cur."""
        x = hy2_of(cur.get('config'))
        hin = next((i['uuid'] for i in cur.get('inbounds', []) if x and i['tag'] == x['tag']), None)
        if not hin:
            return
        for h in self.call('GET', '/api/hosts'):
            if (h.get('inbound') or {}).get('configProfileInboundUuid') == hin and h.get('address') in {domain, ip} - {''}:
                self.call('DELETE', f'/api/hosts/{h["uuid"]}')
                log(f'панель: хост «{h.get("remark", "")}» удалён (Hysteria2)')

    def restart_node(self, pnode: dict, log) -> None:
        """Перезапуск ноды из панели: Xray получает актуальный профиль и список пользователей."""
        try:
            self.call('POST', f'/api/nodes/{pnode["uuid"]}/actions/restart', {'forceRestart': True})
            log(f'панель: нода «{pnode["name"]}» перезапущена — пользователи профиля подтянуты')
        except StepError as e:
            log(f'⚠️ панель: не удалось перезапустить ноду ({e}) — если к ней не подключиться, перезапустите её в панели')

    def downgrade_node(self, pnode: dict, hosts: list[dict], log) -> dict:
        """Обратно: нода и её хосты — в исходный профиль (без Psiphon/WARP). Профиль-копия остаётся для других нод."""
        profiles = self.call('GET', '/api/config-profiles')['configProfiles']
        cur = next((p for p in profiles if p['uuid'] == (pnode.get('configProfile') or {}).get('activeConfigProfileUuid')), None)
        if not cur:
            raise StepError('у ноды в панели нет профиля')
        tags = [i['tag'] for i in cur['inbounds']]
        base_name, base_tags = _strip_extras(cur['name'], tags)
        if base_name == cur['name'] and base_tags == tags:
            raise StepError(f'«{cur["name"]}» — не профиль с дополнениями, возвращать некуда')
        base = next((p for p in profiles if p['name'] == base_name), None)
        if not base:
            raise StepError(f'исходного профиля «{base_name}» в панели нет')
        self.move_node(pnode, cur, base, dict(zip(tags, base_tags)), hosts, log, squads=False)
        return base

    def existing_profile(self, uuid: str, inbound_uuids: list[str]) -> tuple[dict, list[dict]]:
        """Профиль, уже настроенный в панели (для скриптов, которые сами профиль не пишут)."""
        profiles = self.call('GET', '/api/config-profiles')['configProfiles']
        prof = next((p for p in profiles if p['uuid'] == uuid), None)
        if not prof:
            raise StepError('выбранного в группе профиля в панели больше нет — выберите другой в настройках группы')
        inbounds = [i for i in prof['inbounds'] if i['uuid'] in inbound_uuids] or prof['inbounds'][:1]
        if not inbounds:
            raise StepError(f'в профиле «{prof["name"]}» нет inbound')
        return prof, inbounds

    def node_state(self, ip: str, domain: str = '', uuid: str = '') -> dict | None:
        """Нода по UUID, либо по адресу — IP или домену (новые ноды регистрируются по домену)."""
        nodes = self.call('GET', '/api/nodes')
        if uuid:
            return next((n for n in nodes if n['uuid'] == uuid), None)
        return next((n for n in nodes if n['address'] in {ip, domain} - {''}), None)

    @staticmethod
    def host_body(prof: dict, inbound: dict, node: dict, tls: bool) -> dict:
        body = {'inbound': {'configProfileUuid': prof['uuid'], 'configProfileInboundUuid': inbound['uuid']},
                'address': node['domain']}
        if tls:  # свой TLS-профиль бота: SNI = домен ноды
            body.update({'port': 443, 'sni': node['domain'], 'alpn': 'h2,http/1.1',
                         'fingerprint': (node.get('host') or {}).get('fingerprint') or 'firefox', 'securityLayer': 'TLS'})
        else:    # чужой профиль (например Reality): параметры безопасности — из inbound
            body.update({'port': int(inbound.get('port') or 443), 'securityLayer': 'DEFAULT'})
        opts = node.get('host') or {}
        if opts.get('port'):        # нестандартный порт: на ноде он переадресован на порт inbound
            body['port'] = int(opts['port'])
        if opts.get('final_mask'):
            body['finalMask'] = opts['final_mask']
        return body

    def attach(self, node: dict, prof: dict, inbounds: list[dict], squads: list[str], node_port: int, log,
               tls: bool = True, also: list[dict] = (), adopt: bool = True) -> str:
        """Нода с профилем и inbound'ами, хосты (обычные/скрытые с тегами/балансировщик), сквады.
        also — ещё inbound'ы ноды без обычных хостов (запасной XHTTP: его хосты ставит xhttp_publish).
        adopt=False — чужую ноду с тем же адресом не занимать (мост): своей считается только node['own_uuids'].
        Возвращает UUID ноды в панели и кладёт его в node['panel_uuid'] (node['panel_created'] — создана ли сейчас)."""
        cp = {'activeConfigProfileUuid': prof['uuid'], 'activeInbounds': [i['uuid'] for i in [*inbounds, *also]]}
        # сквады — до ноды: пользователей нода получает из сквадов при запуске с профилем;
        # inbound, добавленный в сквад позже, до перезапуска ноды остаётся без пользователей
        for sq in squads:
            cur = self.call('GET', f'/api/internal-squads/{sq}')
            ids = [i['uuid'] for i in cur.get('inbounds', [])]
            new = [i['uuid'] for i in [*inbounds, *also] if i['uuid'] not in ids]
            if new:
                self.call('PATCH', '/api/internal-squads', {'uuid': sq, 'inbounds': ids + new})
                log(f'панель: inbound добавлен в сквад «{cur.get("name", sq)}»')

        nodes = self.call('GET', '/api/nodes')
        own = set(node.get('own_uuids') or ())
        # своя нода (уже записана ботом) → по домену → по IP: нода с IP-адресом может быть чужой нодой на том же сервере
        existing = (next((n for n in nodes if n['uuid'] in own), None)
                    or next((n for n in nodes if node.get('domain') and n['address'] == node['domain']), None)
                    or next((n for n in nodes if node.get('ip') and n['address'] == node['ip']), None))
        if existing and not adopt and existing['uuid'] not in own:
            raise StepError(f'в панели уже есть нода «{existing["name"]}» с адресом {existing["address"]} — '
                            'бот не займёт её под мост. Уберите её из панели или выберите другой сервер')
        if existing:
            self.call('PATCH', '/api/nodes', {'uuid': existing['uuid'], 'configProfile': cp})
            log(f'панель: нода «{existing["name"]}» уже была, профиль назначен')
            if not existing.get('activePluginUuid'):
                plugins.adopt(self, existing['uuid'], nodes, log)
            node['panel_uuid'], node['panel_created'] = existing['uuid'], False
        else:
            cc = (node.get('country') or '').upper()
            # адрес ноды — домен: при смене IP (бан адреса) достаточно поменять A-запись
            name = free_node_name(node['name'], {n.get('name') for n in nodes})
            if name != node['name'][:30]:
                log(f'панель: имя «{node["name"]}» уже занято другой нодой — новая будет «{name}»')
            body = {'name': name, 'address': node.get('domain') or node['ip'], 'port': node_port,
                    'countryCode': cc if re.fullmatch(r'[A-Z]{2}', cc) else 'XX', 'configProfile': cp}
            created = self.call('POST', '/api/nodes', body)
            log(f'панель: нода «{name}» создана')
            if isinstance(created, dict) and created.get('uuid'):  # блокировка торрентов и фильтры — как у остальных нод
                plugins.adopt(self, created['uuid'], nodes, log)
                node['panel_uuid'], node['panel_created'] = created['uuid'], True
            else:  # панель не вернула UUID — найдём новую ноду по адресу, под которым её только что создали
                fresh = next((n for n in self.call('GET', '/api/nodes') if n['address'] == body['address']
                              and n['uuid'] not in {x['uuid'] for x in nodes}), None)
                node['panel_uuid'], node['panel_created'] = (fresh or {}).get('uuid', ''), True

        opts = node.get('host') or {}
        balancer = opts.get('mode') == 'balancer'
        hidden = bool(opts.get('hidden', balancer))
        tags = [t for t in (opts.get('tags') or []) if re.fullmatch(r'[A-Z0-9_:]{1,36}', t)]
        hosts = self.call('GET', '/api/hosts')
        btpl = self.balancer_templates()
        mine = []
        for n, inbound in enumerate(inbounds, 1):
            host = next((h for h in hosts if h['address'] == node['domain']
                         and h['inbound']['configProfileInboundUuid'] == inbound['uuid']
                         and h.get('xrayJsonTemplateUuid') not in btpl), None)
            if host:
                log(f'панель: хост {inbound.get("tag", "")} уже есть')
                continue
            body = self.host_body(prof, inbound, node, tls)
            remark = (node.get('remark') or node['name'])
            body['remark'] = (remark if len(inbounds) == 1 else f'{remark} {inbound.get("tag", n)}')[:100]
            if hidden:
                body['isHidden'] = True
            if tags:
                body['tags'] = tags
            mine.append(self.call('POST', '/api/hosts', body)['uuid'])
            extra = ', '.join(([] if not hidden else ['скрытый']) + ([f'теги {", ".join(tags)}'] if tags else []))
            log(f'панель: хост {inbound.get("tag", "")} создан' + (f' ({extra})' if extra else ''))
        # несколько входов: тот же хост на каждом дополнительном IP сервера (SNI — домен ноды, сертификат его)
        for k, eip in enumerate(node.get('entry_ips') or [], 2):
            for n, inbound in enumerate(inbounds, 1):
                if any(h['address'] == eip and h['inbound']['configProfileInboundUuid'] == inbound['uuid'] for h in hosts):
                    log(f'панель: вход {eip} уже есть')
                    continue
                body = {**self.host_body(prof, inbound, node, tls), 'address': eip}
                if tls and (node.get('entry_domains') or {}).get(eip):  # свой домен входа — свой SNI
                    body['sni'] = node['entry_domains'][eip]
                remark = f'{node.get("remark") or node["name"]} · {k}'
                body['remark'] = (remark if len(inbounds) == 1 else f'{remark} {inbound.get("tag", n)}')[:100]
                if hidden:
                    body['isHidden'] = True
                if tags:
                    body['tags'] = tags
                mine.append(self.call('POST', '/api/hosts', body)['uuid'])
                log(f'панель: вход {k} — хост на {eip} создан')
        if balancer:
            b = opts.get('balancer') or {}
            bh = self.ensure_balancer(b.get('tag') or (tags[0] if tags else 'PL'), b.get('template'),
                                      b.get('remark') or node.get('remark') or node['name'], prof, inbounds[0], node, log, tls)
            if bh:
                mine.insert(0, bh)  # новый хост-балансировщик — над своими нодами
        if mine and node.get('place') is not None:
            try:
                self.place_hosts(mine, node['place'], log)
            except StepError as e:  # порядок — не повод ронять готовую ноду
                log(f'панель: не удалось переставить хосты: {e}')
        return node.get('panel_uuid', '')

    def add_entries(self, pnode: dict, hosts: list[dict], domain: str, ips: list[str], opts: dict, log) -> list[str]:
        """Несколько входов у работающей ноды: копия каждого основного хоста (на домене ноды) на каждом IP из ips.
        opts['host'] — как в установке ({mode, hidden, tags, balancer}); пусто — хосты уже в балансировщике (теги),
        копии берут их теги. Иначе основные хосты переводятся в выбранный режим вместе с копиями.
        Возвращает UUID созданных хостов."""
        profiles = self.call('GET', '/api/config-profiles')['configProfiles']
        tag_of = {i['uuid']: (i, p) for p in profiles for i in p.get('inbounds', [])}
        btpl = self.balancer_templates()
        from .viaexit import is_copy
        main = [h for h in hosts if not is_copy(h) and h.get('address') in {domain, pnode['address']} - {''}
                and h.get('xrayJsonTemplateUuid') not in btpl
                and not tag_of.get((h.get('inbound') or {}).get('configProfileInboundUuid'), ({'tag': ''}, {}))[0]['tag'].startswith(EXTRA_PREFIXES)]
        if not main:
            raise StepError('у ноды нет основного хоста на её домене — копировать нечего')
        want = opts.get('host') or {}
        if not want and not any(h.get('tags') for h in main):
            raise StepError('хосты ноды не в балансировщике — выберите общий тег или балансировщик страны')
        if want:
            tags = [t for t in (want.get('tags') or []) if re.fullmatch(r'[A-Z0-9_:]{1,36}', t)]
            for h in main:
                new_tags = list(dict.fromkeys([*(h.get('tags') or []), *tags]))
                patch = {'uuid': h['uuid'], 'tags': new_tags, 'isHidden': bool(want.get('hidden'))}
                if new_tags != (h.get('tags') or []) or bool(h.get('isHidden')) != patch['isHidden']:
                    self.call('PATCH', '/api/hosts', patch)
                    h.update(patch)
                    log(f'панель: хост «{h.get("remark", "")}» — теги {", ".join(new_tags)}' + (', скрытый' if patch['isHidden'] else ''))
        made = []
        doms = opts.get('domains') or {}
        for k, ip in enumerate(ips, 2):
            for i, h in enumerate(main, 1):
                have = next((x for x in hosts if x.get('address') == ip and (x.get('inbound') or {}).get('configProfileInboundUuid')
                             == (h.get('inbound') or {}).get('configProfileInboundUuid')), None)
                if have:
                    if doms.get(ip) and have.get('sni') and have.get('sni') != doms[ip]:
                        self.call('PATCH', '/api/hosts', {'uuid': have['uuid'], 'sni': doms[ip]})
                        have['sni'] = doms[ip]
                        log(f'панель: вход {ip} — SNI {doms[ip]}')
                    else:
                        log(f'панель: вход {ip} уже есть')
                    continue
                body = {f: h[f] for f in HOST_FIELDS if h.get(f) is not None}
                body['inbound'] = {f: (h.get('inbound') or {}).get(f) for f in ('configProfileUuid', 'configProfileInboundUuid')}
                if h.get('xrayJsonTemplateUuid'):
                    body['xrayJsonTemplateUuid'] = h['xrayJsonTemplateUuid']
                old = str(h.get('address') or '')
                if not body.get('sni') and old and not is_ip(old):
                    body['sni'] = old  # адрес — IP, SNI остаётся доменом ноды: сертификат выпущен на него
                body.pop('overrideSniFromAddress', None)
                from . import squadview
                body.update(squadview.copy_fields(h))  # новый вход видят те же сквады
                if doms.get(ip) and body.get('sni'):  # свой домен входа — свой SNI (он есть в сертификате ноды)
                    body['sni'] = doms[ip]
                remark = f'{h.get("remark") or pnode.get("name") or domain} · {k}'
                body.update({'address': ip, 'remark': remark[:100]})
                made.append(self.call('POST', '/api/hosts', body)['uuid'])
                log(f'панель: вход {k} — хост на {ip} создан')
        if want.get('mode') == 'balancer':
            b = want.get('balancer') or {}
            h = main[0]
            inbound, prof = tag_of.get((h.get('inbound') or {}).get('configProfileInboundUuid'), (None, None))
            if inbound is None:
                raise StepError('не нашёл профиль основного хоста ноды')
            node = {'domain': domain or h.get('sni') or h.get('address'), 'name': pnode.get('name') or '',
                    'host': {'fingerprint': h.get('fingerprint')}}
            bh = self.ensure_balancer(b.get('tag') or (want.get('tags') or ['NODES'])[0], b.get('template'),
                                      b.get('remark') or pnode.get('name') or domain, prof, inbound, node, log,
                                      h.get('securityLayer') == 'TLS')
            if bh:
                made.append(bh)
        if made:
            try:
                self.place_hosts(made, {'after': main[-1]['uuid']}, log)
            except StepError as e:
                log(f'панель: не удалось переставить хосты: {e}')
        return made



# ─────────────────────────────── SSH ─────────────────────────────────

# Сменившийся ключ бот забывает сам один раз за вход (переустановка или новый сервер на том же IP — обычное дело);
# эта ошибка — только если ключ сменился снова сразу после этого: на переустановку это уже не похоже
HOSTKEY_CHANGED = ('ключ SSH сервера сменился дважды подряд — бот забыл старый ключ, но и новый тут же поменялся. '
                   'Похоже на подмену сервера или сбой сети по пути к нему, пароль не отправлен. Повторите позже')


def forget_host(known_hosts: str, host: str, port: int = 22) -> None:
    """Забыть ключ сервера (новый сервер на старом IP или переустановка). Нестандартный порт ssh пишет как [IP]:порт."""
    for h in [host] + ([f'[{host}]:{int(port)}'] if int(port or 22) != 22 else []):
        try:
            subprocess.run(['ssh-keygen', '-R', h, '-f', known_hosts], capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            pass


SUDO_PROMPT = '[bnodes-sudo] '
READY = '__BN_READY__'


class Remote:
    """Команды на сервере по SSH. Вход: пароль, ключ или оба сразу; не-root пользователь — через sudo
    (пароль sudo — sudo_password, иначе пароль SSH). Все запросы входа обрабатываются здесь, до начала команды:
    команда сначала печатает READY, и только после него её вывод отдаётся дальше."""

    def __init__(self, node: dict, logfile):
        self.n = node
        self.logfile = logfile
        self.forgot_key = False  # сменившийся ключ сервера уже забыли — второй раз подряд не забываем

    @property
    def sudo(self) -> bool:
        return (self.n.get('ssh_user') or 'root') != 'root'

    def wrap(self, cmd: str, tty: bool) -> str:
        inner = f'echo {READY}; {cmd}'
        if not self.sudo:
            return inner
        return f"sudo {'' if tty else '-S '}-p '{SUDO_PROMPT}' -- bash -c {shlex.quote(inner)}"

    def argv(self, cmd, tty):
        n = self.n
        kh = n.get('known_hosts')
        # ключ сервера запоминается при первом входе (как в обычном ssh); если он сменился — останавливаемся
        hk = ['-o', 'StrictHostKeyChecking=accept-new', '-o', f'UserKnownHostsFile={kh}'] if kh else \
            ['-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null']
        a = ['-tt' if tty else '-T', *hk, '-o', 'LogLevel=ERROR',
             '-o', 'ServerAliveInterval=30', '-o', 'ServerAliveCountMax=10', '-o', 'ConnectTimeout=20',
             '-p', str(n.get('ssh_port') or 22)]
        if n.get('ssh_key'):  # ключ — и, если задан, ещё пароль (сервер может требовать оба)
            a += ['-i', os.path.expanduser(n['ssh_key']), '-o', 'IdentitiesOnly=yes', '-o',
                  'PreferredAuthentications=publickey' + (',password,keyboard-interactive' if n.get('ssh_password') else '')]
        elif n.get('ssh_password'):
            a += ['-o', 'PubkeyAuthentication=no', '-o', 'PreferredAuthentications=password,keyboard-interactive']
        return a + [f'{n.get("ssh_user") or "root"}@{n["ip"]}', cmd]

    def spawn(self, cmd, tty, timeout):
        try:
            child = self._spawn(cmd, tty, timeout)
        except StepError as e:
            if str(e) != HOSTKEY_CHANGED or not self.forget_changed_key():
                raise
            child = self._spawn(cmd, tty, timeout)
        self.forgot_key = False  # вошли — следующую переустановку тоже переживём сами
        return child

    def forget_changed_key(self) -> bool:
        """Ключ сервера сменился (переустановка, новый сервер на этом IP): забыть старый и войти заново — один раз."""
        if self.forgot_key or not self.n.get('known_hosts'):
            return False
        forget_host(self.n['known_hosts'], self.n['ip'], int(self.n.get('ssh_port') or 22))
        self.forgot_key = True
        if self.logfile is not None:
            try:
                self.logfile.write(f'\n[bnodes] ключ SSH сервера {self.n["ip"]} сменился — старый ключ забыт, вхожу заново\n')
            except (OSError, ValueError, TypeError):
                pass
        return True

    def _spawn(self, cmd, tty, timeout):
        stop_check(self.logfile)
        # echo=False: пароль sudo без TTY уходит через stdin ssh — локальное эхо отдало бы его в журнал
        child = pexpect.spawn('ssh', self.argv(self.wrap(cmd, tty), tty), encoding='utf-8', codec_errors='replace',
                              timeout=timeout, dimensions=(50, 120), echo=tty)
        child.logfile_read = self.logfile
        self.login(child, min(timeout, 90))
        return child

    def login(self, child, timeout: float) -> None:
        """Пароль SSH, пароль sudo — до READY; дальше вывод принадлежит команде."""
        user = self.n.get('ssh_user') or 'root'
        sent_pw = sent_sudo = False
        pats = [r'(?i)enter passphrase for', r'(?i)password:', re.escape(SUDO_PROMPT.strip()), READY, pexpect.EOF, pexpect.TIMEOUT]
        while True:
            i = child.expect(pats, timeout=timeout)
            if i == 0:
                child.close(force=True)
                raise StepError('SSH-ключ защищён парольной фразой — такой ключ бот не использует')
            if i == 1:
                if not self.n.get('ssh_password') or sent_pw:
                    child.close(force=True)
                    raise StepError('SSH не принял пароль' if sent_pw else 'SSH спрашивает пароль, а он не задан')
                child.sendline(self.n['ssh_password'])
                sent_pw = True
                continue
            if i == 2:
                pw = self.n.get('sudo_password') or self.n.get('ssh_password')
                if not pw or sent_sudo:
                    child.close(force=True)
                    raise StepError('sudo не принял пароль' if sent_sudo else
                                    f'sudo для {user} спрашивает пароль — укажите пароль sudo')
                child.sendline(pw)
                sent_sudo = True
                continue
            if i == 3:
                return
            text = strip_ansi(child.before or '')
            child.close(force=True)
            if 'REMOTE HOST IDENTIFICATION HAS CHANGED' in text or 'Host key verification failed' in text:
                raise StepError(HOSTKEY_CHANGED)
            if i == 5:
                raise StepError('SSH: нет ответа при входе')
            if re.search(r'not in the sudoers|may not run sudo|is not allowed to (run|execute)', text):
                raise StepError(f'пользователь {user} не может выполнять команды через sudo')
            if 'Permission denied' in text:
                raise StepError('SSH: вход не принят (Permission denied) — проверьте пользователя, ключ и пароль')
            tail = [x for x in text.strip().splitlines() if x.strip()]
            raise StepError('SSH: ' + (tail[-1][-200:] if tail else f'соединение закрыто (код {child.exitstatus})'))

    def run(self, cmd, timeout=120, say=None):
        """say — куда отдавать строки «BN_SAY …», которыми долгая команда рассказывает, что делает (иначе минуты тишины)."""
        child = self.spawn(cmd, False, timeout)
        name, end, text = getattr(self.logfile, 'name', None), time.time() + timeout, ''
        if name:
            RUNNING.setdefault(name, set()).add(child.pid)
        try:
            stop_check(self.logfile)
            while True:
                i = child.expect([pexpect.EOF, pexpect.TIMEOUT] + ([r'BN_SAY ([^\r\n]*)\r?\n'] if say else []), timeout=max(1, end - time.time()))
                text += child.before if isinstance(child.before, str) else ''
                if i != 2:
                    break
                say(child.match.group(1).strip()[:200])
                if time.time() >= end:   # команда болтает без конца — предел времени всё равно действует
                    i = 1
                    break
        finally:
            if name:
                RUNNING.get(name, set()).discard(child.pid)
        if i == 1:
            child.close(force=True)
            raise StepError(f'команда на сервере не закончилась за {round(timeout / 60)} мин' if timeout >= 600 else f'таймаут команды: {cmd[:60]}')
        child.close()
        stop_check(self.logfile)
        return child.exitstatus, text


def wait_ssh(r: Remote, log, timeout=600, fresh=False):
    """Ждёт SSH перед установкой. Сменившийся ключ сервера установщик забывает сам (один раз за вход):
    на установку идут только что купленные/переустановленные серверы или серверы, данные пользователем.
    Если ключ сменится ещё раз сразу после этого — это уже не переустановка, останавливаемся."""
    end = time.time() + timeout
    last = ''
    while time.time() < end:
        try:
            rc, out = r.run('id -u', 30)
            if rc == 0 and out.strip().splitlines()[-1:] == ['0']:
                log('SSH доступен, вход под root')
                free_apt(r, log, fresh)
                return
            stop_check(r.logfile)
            last = out.strip()[-120:] or f'код {rc}'
            if 'не принял пароль' in last:
                break
        except AptBroken:
            raise
        except StepError as e:
            last = str(e)
            if last == HOSTKEY_CHANGED and r.forget_changed_key():
                log(f'ключ SSH сервера {r.n["ip"]} сменился (переустановка или новый сервер на этом IP) — '
                    'старый ключ забыт, вхожу заново')
                continue
            if 'не принял пароль' in last or last == HOSTKEY_CHANGED:
                raise StepError(last if last == HOSTKEY_CHANGED else f'не удалось войти по SSH под root: {last}') from None
        stop_check(r.logfile)
        time.sleep(15)
    raise StepError(f'не удалось войти по SSH под root: {last}')


# Свежий сервер часто сразу после запуска ставит обновления безопасности (unattended-upgrades) и держит блокировку
# apt — установщик тогда минутами пишет «Waiting for cache lock». Просим автообновление остановиться штатно (SIGTERM:
# оно доделывает текущий пакет и выходит, dpkg не ломается) и ждём освобождения.
# Занятость смотрим по самим блокировкам (номер файла в /proc/locks) и по процессам. По одному имени процесса нельзя: в Ubuntu
# постоянно висит служба unattended-upgrade-shutdown с тем же коротким именем, она ничего не ставит — раньше бот ждал и её.
# «[u]nattended» в кавычках — чтобы не найти в списке процессов саму эту команду.
APT_BUSY = (
    'uu() { ps -eo pid=,args= 2>/dev/null | grep "[u]nattended-upgrade" | grep -v -- -shutdown | awk \'{print $1}\'; }; '
    'busy() { for f in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock; do '
    'n=$(stat -c %i "$f" 2>/dev/null) && grep -q ":$n " /proc/locks 2>/dev/null && return 0; done; '
    '[ -n "$(uu)" ] || pgrep -x apt-get >/dev/null || pgrep -x apt >/dev/null || pgrep -x dpkg >/dev/null; }; '
)
# кто держит apt и давно ли там ничего не меняется: по журналам dpkg/apt и по скачиваемым файлам
APT_WHO = (
    'holders() { { for f in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock; do '
    'n=$(stat -c %i "$f" 2>/dev/null) && awk -v n=":$n" \'index($0,n" ") && $2!="->"{print $5}\' /proc/locks; done; '
    'uu; pgrep -x apt-get; pgrep -x apt; pgrep -x dpkg; } 2>/dev/null | grep -E "^[0-9]+$" | sort -un; }; '
    'quiet() { t=$(stat -c %Y /var/log/dpkg.log /var/log/apt/term.log /var/lib/dpkg/status /var/lib/apt/lists/partial /var/lib/apt/lists/partial/* '
    '/var/cache/apt/archives/partial /var/cache/apt/archives/partial/* 2>/dev/null | sort -n | tail -1); echo $(( $(date +%s) - ${t:-0} )); }; '
    'who() { echo "APT_QUIET $(quiet)"; for p in $(holders); do ps -o etimes=,args= -p $p 2>/dev/null | sed "s/^ */APT_HOLD $p /"; done; }; '
)
# Пауза автообновлений на время установки. Маской, а не остановкой: иначе после перезагрузки сервера они запустились бы
# снова и опять заняли apt. Возвращает их бот в конце установки (RESUME_APT), а если он пропадёт — таймер на сервере через
# час, в том числе после перезагрузки. Что было выключено или замаскировано до нас, не трогаем.
APT_BACK = '/var/lib/bnodes-updates-back.sh'
PAUSE_APT = (
    f'B={APT_BACK}; if [ -d /run/systemd/system ]; then if [ ! -s $B ]; then M=""; T=""; '
    'for u in apt-daily.timer apt-daily-upgrade.timer apt-daily.service apt-daily-upgrade.service unattended-upgrades.service packagekit.service; do '
    's=$(systemctl is-enabled $u 2>/dev/null); case "$s" in enabled) M="$M $u"; T="$T $u";; static|disabled|indirect) M="$M $u";; esac; done; '
    'if [ -n "$M" ]; then '
    'printf "%s\\n" "#!/bin/sh" "systemctl unmask$M" "systemctl daemon-reload" "[ -z \\"$T\\" ] || systemctl --no-block start$T" '
    '"rm -f /etc/systemd/system/bnodes-updates-back.service /etc/systemd/system/bnodes-updates-back.timer '
    '/etc/systemd/system/timers.target.wants/bnodes-updates-back.timer $B" "systemctl --no-block stop bnodes-updates-back.timer" "systemctl daemon-reload" > $B; '
    'printf "%s\\n" "[Service]" "Type=oneshot" "ExecStart=/bin/sh $B" > /etc/systemd/system/bnodes-updates-back.service; '
    'printf "%s\\n" "[Timer]" "OnActiveSec=1h" "[Install]" "WantedBy=timers.target" > /etc/systemd/system/bnodes-updates-back.timer; '
    'systemctl daemon-reload; if systemctl enable -q --now bnodes-updates-back.timer >/dev/null 2>&1; then '
    'systemctl stop apt-daily.timer apt-daily-upgrade.timer >/dev/null 2>&1; systemctl mask $M >/dev/null 2>&1; systemctl --no-block stop $M >/dev/null 2>&1; echo APT_PAUSED; else sh $B >/dev/null 2>&1; fi; fi; '
    'else systemctl restart bnodes-updates-back.timer >/dev/null 2>&1; echo APT_PAUSED; fi; fi; '
)
RESUME_APT = f'[ -s {APT_BACK} ] && sh {APT_BACK} >/dev/null 2>&1; [ -e {APT_BACK} ] || echo APT_RESUMED'
# Прошлая попытка оборвалась (остановили, перезапустился бот), а её команда на сервере ещё живёт и ждёт apt: две установки
# сразу мешали бы друг другу. Снимаем только саму оболочку — начатый apt доделает своё и выйдет.
OLD_RUN = (
    'o=$(cat /run/bn-install.pid 2>/dev/null); [ -n "$o" ] && [ "$o" != $$ ] && tr "\\0" " " < /proc/$o/cmdline 2>/dev/null | '
    'grep -q bn-install.pid && kill -TERM $o 2>/dev/null; '
)
# первый заход: занято ли; автообновление просим остановиться
FREE_APT = (
    OLD_RUN + APT_BUSY + APT_WHO + PAUSE_APT + 'busy || { echo APT_FREE; exit 0; }; [ -n "$(uu)" ] && echo APT_UU; '
    'systemctl --no-block stop apt-daily-upgrade.service apt-daily.service >/dev/null 2>&1; '
    'for p in $(uu); do kill -TERM $p 2>/dev/null; done; sleep 2; busy || { echo APT_FREE; exit 0; }; echo APT_BUSY; who'
)
# дальше — минутами: раз в минуту снова просим остановиться и смотрим, какой пакет ставится
WAIT_APT = (
    APT_BUSY + APT_WHO + 'for p in $(uu); do kill -TERM $p 2>/dev/null; done; '
    'i=0; while [ $i -lt 55 ]; do busy || { echo APT_FREE; exit 0; }; sleep 5; i=$((i+5)); done; echo APT_BUSY; '
    'echo "APT_PKG $(tail -n 40 /var/log/dpkg.log 2>/dev/null | awk \'$3=="unpack"||$3=="configure"||$3=="upgrade"||$3=="install"{p=$4} END{print p}\')"; who'
)
# доделать прерванную установку пакетов и сказать, цела ли система
APT_FIX = (
    'export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1; timeout -k 10 400 dpkg --force-confdef --force-confold --configure -a </dev/null >/tmp/bn-apt.log 2>&1; '
    'timeout -k 10 400 apt-get -f install -y -qq </dev/null >>/tmp/bn-apt.log 2>&1; '
    'if busy || [ -n "$(dpkg --audit 2>/dev/null)" ]; then echo APT_STILL; command -v docker >/dev/null || echo "APT_BROKEN $(dpkg --audit 2>/dev/null | awk \'/^ /{print $1; exit}\')"; tail -n 5 /tmp/bn-apt.log; else echo APT_FREED; fi'
)
# Зависло: процесс живёт давно, а пакеты и загрузки столько же не меняются. Останавливаем его вместе с дочерними (сначала вежливо),
# потом dpkg доделывает прерванное — для этого у него и есть --configure -a. Чужие программы, не про пакеты, не трогаем.
STUCK_AFTER = 600
UNSTICK_APT = (
    APT_BUSY + APT_WHO +
    'tree() { for c in $(ps -o pid= --ppid $1 2>/dev/null); do tree $c; done; echo $1; }; '
    f'[ "$(quiet)" -ge {STUCK_AFTER} ] || {{ echo APT_MOVES; exit 0; }}; K=""; '
    f'for p in $(holders); do [ "$(ps -o etimes= -p $p 2>/dev/null | tr -d " ")" -ge {STUCK_AFTER} ] 2>/dev/null || continue; '
    'ps -o args= -p $p | grep -qE "apt|dpkg|[u]nattended|packagekit|needrestart|debconf" && K="$K $(tree $p)"; done; '
    '[ -n "$K" ] || { echo APT_FOREIGN; who; exit 0; }; '
    'kill -TERM $K 2>/dev/null; i=0; while busy && [ $i -lt 20 ]; do sleep 2; i=$((i+2)); done; kill -KILL $K 2>/dev/null; sleep 1; '
    + APT_FIX
)
# Перезагрузить можно только пустой сервер: наружу слушает лишь SSH. Мягкая перезагрузка ждала бы зависшую службу обновлений
# (у неё предел — 30 минут), поэтому --force: диски systemd всё равно отмонтирует. Не вышло за минуту — ядром.
BOOT_ID = 'echo "BOOT_ID $(cat /proc/sys/kernel/random/boot_id)"'
REBOOT_APT = (
    'X=$(ss -Hltnp 2>/dev/null | awk \'$4 !~ /^(127\\.|\\[::1\\])/\' | grep -oE \'\\(\\("[^"]+"\' | tr -d \'("\' | grep -vxE "sshd|sshd-session|systemd|systemd-resolve|init" | sort -u | head -3 | tr "\\n" " "); '
    '[ -z "$X" ] || { echo "REBOOT_NO $X"; exit 0; }; ' + BOOT_ID + '; '
    'setsid sh -c \'sleep 2; sync; systemctl reboot --force || reboot -f; sleep 60; sync; echo 1 > /proc/sys/kernel/sysrq; echo b > /proc/sysrq-trigger\' </dev/null >/dev/null 2>&1 & echo REBOOT_GO'
)
REBOOT_AFTER = 5     # столько минут ждём обновления на новом сервере, потом перезагружаем
REBOOT_MAX = 15      # пакеты ещё ставятся — даём доделать, но не дольше
APT_MINUTES = 20   # на слабом свежем сервере первые обновления идут и 15–20 минут


# Перед apt в установщиках бота: дождаться чужой установки пакетов (до 15 минут), самому apt — тоже ждать замок, а не падать,
# и доделать то, что прервали на полпути («dpkg was interrupted»). Настройка — своя, через APT_CONFIG: сервер не меняем.
APT_PREP = (
    OLD_RUN + 'echo $$ > /run/bn-install.pid 2>/dev/null; say() { echo "BN_SAY $*"; }; '
    + APT_BUSY + 'waitapt() { i=0; while busy && [ $i -lt 600 ]; do [ $((i%60)) -eq 0 ] && say "сервер ещё занят своими обновлениями, жду $((i/60)) мин"; '
    'sleep 5; i=$((i+5)); done; }; '
    'printf \'DPkg::Lock::Timeout "300";\\n\' > /tmp/bn-apt.conf; export APT_CONFIG=/tmp/bn-apt.conf NEEDRESTART_SUSPEND=1; waitapt; '
    'say "проверяю систему пакетов"; timeout -k 10 400 dpkg --force-confdef --force-confold --configure -a </dev/null >/tmp/bn-apt.log 2>&1; '
)


def docker_cmd(code: str) -> str:
    """Docker с Compose, если его нет: официальный скрипт, не вышло — пакет системы; три попытки. Не поставился — метка code
    и последние строки ошибки. Скрипт сначала скачиваем: при «curl | sh» неудачная загрузка выглядела бы как успех.
    У каждого шага свой предел: зависший пакет не должен держать установку часами."""
    t = 'timeout -k 10 600 apt-get install -y -qq '
    return (
        'have() { command -v docker >/dev/null && docker compose version >/dev/null 2>&1; }; S0=$(date +%s); '
        'L=/tmp/bn-docker.log; : > $L; for n in 1 2 3; do have && break; '
        '[ $n -gt 1 ] && { [ $(( $(date +%s) - S0 )) -gt 1200 ] && break; sleep 10; waitapt; }; echo "== попытка $n" >> $L; '
        '[ $n -gt 1 ] && echo "BN_SAY Docker не встал, попытка $n из 3" || echo "BN_SAY ставлю Docker"; '
        'timeout -k 10 400 dpkg --force-confdef --force-confold --configure -a </dev/null >>$L 2>&1; timeout -k 10 300 apt-get update -qq >>$L 2>&1; '
        f'if ! command -v docker >/dev/null; then command -v curl >/dev/null || {t}curl ca-certificates >>$L 2>&1; '
        'curl -fsSL --max-time 60 -o /tmp/bn-docker.sh https://get.docker.com 2>>$L && [ -s /tmp/bn-docker.sh ] && timeout -k 10 900 sh /tmp/bn-docker.sh </dev/null >>$L 2>&1; hash -r; '
        f'command -v docker >/dev/null || {t}docker.io docker-compose-v2 >>$L 2>&1 || {t}docker.io >>$L 2>&1; fi; '
        f'have || {t}docker-compose-plugin >>$L 2>&1 || {t}docker-compose-v2 >>$L 2>&1; hash -r; done; '
        f'command -v docker >/dev/null || {{ echo {code}; grep -E "^E:|rror|not get lock|curl: |No space|nable to" $L | tail -4; exit 0; }}; '
        'systemctl enable --now docker >/dev/null 2>&1; ')


def docker_fail(out: str, code: str) -> str:
    """Почему Docker не поставился — для ошибки задачи."""
    why = [x.strip()[:200] for x in strip_ansi(out).split(code, 1)[-1].splitlines() if x.strip()]
    text = 'не удалось поставить Docker, три попытки' + (': ' + ' / '.join(why[-2:]) if why else '')
    if any('lock' in x.lower() for x in why):
        text += '. Сервер всё ещё ставит свои обновления — повторите через несколько минут'
    elif any('No space' in x for x in why):
        text += '. На диске сервера кончилось место'
    return text


# Сеть сервера под VPN — как у установщика Nuvrion (он делает это сам): BBR + fq, буферы TCP/UDP по объёму памяти,
# очереди соединений, TCP Fast Open. Для установщиков бота без Nuvrion (XHTTP + VLESS Encryption, eGames).
# Cake не берём: он хорош на узком канале у пользователя, а на сервере BBR работает в паре с fq (pacing).
NET_TUNE = (
    'modprobe tcp_bbr >/dev/null 2>&1; modprobe sch_fq >/dev/null 2>&1; '
    'M=$(awk \'/MemTotal/{print int($2/1024)}\' /proc/meminfo); B=16777216; '
    '[ "$M" -ge 1536 ] && B=33554432; [ "$M" -ge 4096 ] && B=67108864; '
    '{ grep -qw bbr /proc/sys/net/ipv4/tcp_available_congestion_control && '
    'printf "net.core.default_qdisc = fq\nnet.ipv4.tcp_congestion_control = bbr\n"; '
    'printf "net.core.rmem_max = %s\nnet.core.wmem_max = %s\n" $B $B; '
    'printf "net.ipv4.tcp_rmem = 4096 131072 %s\nnet.ipv4.tcp_wmem = 4096 65536 %s\n" $B $B; '
    'printf "net.ipv4.udp_rmem_min = 8192\nnet.ipv4.udp_wmem_min = 4096\n"; '
    'printf "net.core.somaxconn = 65535\nnet.ipv4.tcp_max_syn_backlog = 65535\nnet.core.netdev_max_backlog = 16384\n"; '
    'printf "net.ipv4.tcp_fastopen = 3\nnet.ipv4.tcp_mtu_probing = 1\nnet.ipv4.tcp_slow_start_after_idle = 0\n"; '
    'printf "net.ipv4.ip_local_port_range = 1024 65535\nfs.file-max = 1048576\n"; } > /etc/sysctl.d/90-bobr-net.conf; '
    'sysctl -p /etc/sysctl.d/90-bobr-net.conf >/dev/null 2>&1; '
    '[ "$(sysctl -n net.ipv4.tcp_congestion_control 2>/dev/null)" = bbr ] && echo NET_BBR; '
)


def apt_holder(out: str) -> tuple[int, int, str]:
    """(сколько секунд пакеты не меняются, сколько живёт самый старый держатель, его команда)."""
    out = strip_ansi(out)
    q = re.search(r'APT_QUIET (\d+)', out)
    hold = [(int(m[1]), m[2].strip()) for m in re.finditer(r'APT_HOLD \d+ (\d+) ([^\r\n]*)', out)]
    age, cmd = max(hold, default=(0, ''))
    return int(q[1]) if q else 0, age, cmd


def apt_stuck(out: str) -> bool:
    quiet, age, _ = apt_holder(out)
    return quiet >= STUCK_AFTER and age >= STUCK_AFTER


def unstick_apt(r, out: str, log) -> bool:
    """Зависшую установку пакетов — остановить и доделать; True — apt свободен."""
    quiet, age, cmd = apt_holder(out)
    what = ' '.join(cmd.split())[:80]
    log(f'обновление на сервере зависло: «{what}» работает {age // 60} мин, а пакеты не меняются {quiet // 60} мин. Останавливаю его и доделываю прерванное')
    _, res = r.run(UNSTICK_APT, 1000)
    if 'APT_FREED' in res:
        log('зависшее обновление остановлено, система пакетов в порядке — продолжаю')
        return True
    if m := re.search(r'APT_BROKEN ?([\w.+:-]*)', strip_ansi(res)):
        raise AptBroken('обновление системы на сервере сломалось' + (f' на пакете {m[1]}' if m[1] else '') + ' и не доделывается: '
                        'программы туда не поставить. Перезагрузите сервер у хостера и нажмите «Повторить»')
    log('⚠️ ' + ('обновление снова пошло — жду его' if 'APT_MOVES' in res else f'установку пакетов держит не обновление, а «{what}» — сам его не трогаю'
                 if 'APT_FOREIGN' in res else 'остановить зависшее обновление не вышло — поможет перезагрузка сервера у хостера и «Повторить»'))
    return False


def reboot_for_apt(r, log) -> bool:
    """Обновления на новом сервере не отпускают apt — перезагрузить и доделать прерванное. False — перезагружать нельзя."""
    _, out = r.run(REBOOT_APT, 60)
    out = strip_ansi(out)
    was = re.search(r'BOOT_ID (\S+)', out)
    if 'REBOOT_GO' not in out or not was:
        busy = re.search(r'REBOOT_NO ([^\r\n]*)', out)
        log('сервер не перезагружаю' + (f': на нём работает {busy[1].strip()}' if busy else ''))
        return False
    log('обновления системы не отпускают сервер — перезагружаю его, это 1–3 минуты')
    end = time.time() + 600
    while time.time() < end:
        time.sleep(10)
        stop_check(getattr(r, 'logfile', None))
        try:
            _, out = r.run(BOOT_ID, 30)
        except StepError:
            continue
        now = re.search(r'BOOT_ID (\S+)', strip_ansi(out))
        if now and now[1] != was[1]:
            break
    else:
        raise AptBroken('сервер не вернулся после перезагрузки за 10 минут — проверьте его в кабинете хостера и нажмите «Повторить»')
    log('сервер перезагрузился — проверяю систему пакетов')
    _, out = r.run(FREE_APT + '; ' + BOOT_ID, 120)   # пауза пережила перезагрузку; продлеваем её
    _, out = r.run(APT_BUSY + 'i=0; while busy && [ $i -lt 120 ]; do sleep 5; i=$((i+5)); done; ' + APT_FIX, 1100)
    if m := re.search(r'APT_BROKEN ?([\w.+:-]*)', strip_ansi(out)):
        raise AptBroken('система пакетов на сервере сломана' + (f' (пакет {m[1]})' if m[1] else '') + ' и не чинится даже после перезагрузки. '
                        'Нажмите «Повторить»; если не поможет, останется переустановить систему')
    log('после перезагрузки сервер свободен — продолжаю установку')
    return True


def free_apt(r, log, fresh: bool = False) -> None:
    """Перед установкой: поставить обновления системы на паузу и дождаться, пока освободится apt.
    fresh — ставим новую ноду: через 5 минут ожидания пустой сервер перезагружаем. Иначе ждём до 20 минут, дальше — как есть.
    Пока ждём, раз в минуту пишем, что происходит: молчание выглядит как зависание."""
    start, reboot = time.time(), fresh
    try:
        _, out = r.run(FREE_APT, 120)
        if 'APT_PAUSED' in out:
            log('обновления системы на паузе на время установки')
            if isinstance(getattr(r, 'n', None), dict):
                r.n['apt_paused'] = True   # после установки вернуть
        if 'APT_FREE' in out:
            if 'APT_UU' in out:
                log('на сервере шли автообновления системы — остановил их')
            return
        if apt_stuck(out):
            if reboot and reboot_for_apt(r, log):
                return
            reboot = False
            if unstick_apt(r, out, log):
                return
        log('вход прошёл. Сервер ещё ставит обновления, начатые до нас, — жду' + (f' до {REBOOT_AFTER} минут, потом перезагружу его' if reboot else ', пока закончит'))
        for n in range(1, APT_MINUTES + 1):
            _, out = r.run(WAIT_APT, 150)
            spent = max(n, round((time.time() - start) / 60))
            if 'APT_FREE' in out:
                log(f'обновления системы закончились (ждал {spent} мин) — продолжаю')
                return
            if reboot and spent >= REBOOT_AFTER and (apt_holder(out)[0] >= 120 or spent >= REBOOT_MAX):
                if reboot_for_apt(r, log):
                    return
                reboot = False
            if apt_stuck(out) and unstick_apt(r, out, log):
                return
            m = re.search(r'APT_PKG ([\w.+:-]+)', strip_ansi(out))
            log(f'сервер ставит обновления системы, жду {spent} мин' + (f': последний пакет — {m.group(1).split(":")[0]}' if m else ''))
    except AptBroken:
        raise
    except StepError as e:
        log(f'не проверил, занята ли система обновлениями: {e}')
        return
    log('обновления идут дольше 20 минут — установка подождёт их сама (до 10 минут)')


def resume_apt(node: dict, log) -> None:
    """Нода стоит — вернуть обновления системы. Не вышло — их вернёт таймер на самом сервере."""
    try:
        _, out = Remote(node, None).run(RESUME_APT, 60)
        if 'APT_RESUMED' in out:
            log('обновления системы на сервере снова включены')
            return
    except StepError:
        pass
    log('обновления системы на сервере включатся сами в течение часа')


def remote_install_cmd(ref, sha, resume, long_key):
    icanon = 'stty -icanon min 1 time 0; ' if long_key else ''
    if resume:
        return f'{icanon}exec bash /opt/remnanode/installer.sh --resume'
    return (
        'set -e; d=$(mktemp -d /root/nv-deploy.XXXXXX); cd "$d"; '
        'if ! command -v curl >/dev/null; then apt-get update -qq && '
        'DEBIAN_FRONTEND=noninteractive apt-get install -y -qq curl ca-certificates >/dev/null; fi; '
        f'curl -fsSL -o i.sh {RAW}/{ref}/nuvrion-vision-install.sh; '
        f'echo "{sha}  i.sh" | sha256sum -c --quiet; '
        f'{icanon}exec bash ./i.sh --install'
    )


def drive_installer(child, a: dict, log) -> int:
    """Отвечает на вопросы установщика. Неизвестный вопрос — остановка, а не угадывание."""
    yn = lambda v: 'Д' if v else 'Н'  # noqa: E731
    rules = [
        (r'(?i)password:', None),
        (r'Установить на машину Nuvrion Vision\?' + YN, 'Д'),
        (r'Разрешить для текущей установки обновление APT' + YN, 'Д'),
        (r'Удалить перечисленные ненужные зависимости\?' + YN, yn(a['autoremove'])),
        (r'Начать установку с этими настройками\?' + YN, 'Д'),
        (r'Установить и включить Nuvrion Traffic Control\?' + YN, yn(a['traffic_control'])),
        (r'Продолжить установку\?' + YN, 'Д'),
        (r'Верно\?' + YN, 'Д'),
        (r'Это именно исходящие IP панели\?' + YN, 'Д'),
        (r'Домен ноды \(без https://\)[^\n]*: ', a['domain']),
        (r'Порт API ноды[^\n]*: ', str(a['node_port'])),
        (r'IP исходящих подключений панели[^\n]*: ', a['panel_ips']),
        (r"Email для сертификата[^\n]*: ", a['email']),
        (r'Секретный ключ ноды из панели[^\n]*: ', a['secret']),
        (r'Повторите только это поле|Повторите ключ|Введите Д/Y', 'FAIL_INPUT'),
        # общий шаблон начинается со скобки, поэтому конкретные вопросы (они левее) всегда выигрывают
        (r'\[Д/Н; Enter — Н\]', 'FAIL_UNKNOWN'),
        (r'введите своё значение\)?: ', 'FAIL_UNKNOWN'),
    ]
    patterns = [r for r, _ in rules] + [pexpect.EOF, pexpect.TIMEOUT]
    started = False  # пароль SSH принимаем только до первого вопроса установщика
    while True:
        i = child.expect(patterns)
        if i == len(rules):
            why = re.findall(r'ОШИБКА: ([^\r\n]+)', strip_ansi(str(child.before or '')))
            if why:
                a['why'] = why[-1].strip()[:300]
            child.close()
            return child.exitstatus if child.exitstatus is not None else 128 + (child.signalstatus or 0)
        if i == len(rules) + 1:
            child.close(force=True)
            raise StepError('установщик слишком долго ничего не выводил (таймаут)')
        pat, ans = rules[i]
        if ans is None:
            if started:
                continue
            if not a.get('ssh_password'):
                child.close(force=True)
                raise StepError('SSH спрашивает пароль, а он не задан')
            child.sendline(a['ssh_password'])
            continue
        started = True
        if ans.startswith('FAIL_'):
            tail = strip_ansi((child.before or '') + (child.after or '')).strip().splitlines()
            text = tail[-1] if tail else ''
            child.sendcontrol('c')
            child.close(force=True)
            what = 'установщик отклонил значение' if ans == 'FAIL_INPUT' else 'неизвестный вопрос установщика'
            raise StepError(f'{what}: «{text[-120:]}»')
        if 'Секретный' in pat:
            log('ответ: SECRET_KEY передан (в журнал не пишется)')
        else:
            q = strip_ansi(child.after).strip()
            log(f'ответ: {q[:70]} → {ans if len(ans) < 40 else ans[:37] + "..."}')
        child.sendline(ans)


# ─────────────────────────────── Нода целиком ────────────────────────

def install_psiphon(r: 'Remote', opts: dict, log) -> dict:
    """Ставит vps-psiphon с закреплённого коммита (или берёт уже работающий). Возвращает {'address', 'port'} SOCKS5."""
    region = psiphon_regions(opts.get('region') or '')
    env = 'test -r /etc/default/vps-psiphon && . /etc/default/vps-psiphon && echo "PSI_ADDR=$BIND PSI_PORT=$SOCKS_PORT"'
    _, out = r.run(f'systemctl is-active --quiet vps-psiphon && {env}; true')
    m = re.search(r'PSI_ADDR=(\S+) PSI_PORT=(\d+)', out)
    if m and opts.get('reuse', True):
        log(f'Psiphon уже работает на ноде: {m.group(1)}:{m.group(2)}')
        return {'address': m.group(1), 'port': int(m.group(2))}
    args = ' --socks-port 1080 --no-http' + (f' --region {region}' if region else '')
    log(f'ставлю vps-psiphon @ {PSI_REF[:12]}' + (f', страна выхода {region}' if region else ', страна выхода — авто'))
    rc, out = r.run(
        'd=$(mktemp -d /root/psiphon.XXXXXX) && cd "$d" && '
        f'curl -fsSL -o p.sh {PSI_RAW}/{PSI_REF}/psiphon_install.sh && '
        f'echo "{PSI_SHA256}  p.sh" | sha256sum -c --quiet && bash ./p.sh{args}; echo "PSI_RC=$?"; {env}; true', 900)
    text = strip_ansi(out)
    for line in [x.strip() for x in text.splitlines() if x.strip()][-12:]:
        if not line.startswith('PSI_'):
            log('psiphon: ' + line[:200])
    rcm, m = re.search(r'PSI_RC=(\d+)', text), re.search(r'PSI_ADDR=(\S+) PSI_PORT=(\d+)', text)
    if not rcm or rcm.group(1) != '0' or not m:
        tail = ' / '.join([x.strip() for x in text.splitlines() if x.strip() and not x.startswith('PSI_')][-3:])
        raise StepError('установка Psiphon не удалась' + (f': {tail[-300:]}' if tail else ''))
    log(f'Psiphon работает: SOCKS5 {m.group(1)}:{m.group(2)}')
    return {'address': m.group(1), 'port': int(m.group(2))}


def install_warp(r: 'Remote', opts: dict, log) -> None:
    """Ставит vps-warp с закреплённого коммита (или оставляет уже работающий). Вопросы установщика (язык, ключ WARP+)
    без терминала получают ответ по умолчанию: английский и без WARP+."""
    up = 'ip rule 2>/dev/null | grep -q "fwmark 0xff" && systemctl is-active --quiet wg-quick@warp && echo WARP_UP'
    _, out = r.run(f'{up}; true')
    if 'WARP_UP' in out:
        log('WARP уже работает на ноде')
        return
    log(f'ставлю vps-warp @ {WARP_REF[:12]}')
    rc, out = r.run(
        'd=$(mktemp -d /root/warp.XXXXXX) && cd "$d" && '
        f'curl -fsSL -o w.sh {WARP_RAW}/{WARP_REF}/warp_install.sh && '
        f'echo "{WARP_SHA256}  w.sh" | sha256sum -c --quiet && TERM=dumb setsid -w bash ./w.sh </dev/null; '
        f'echo "WARP_RC=$?"; sleep 2; {up}; true', 900)
    text = strip_ansi(out)
    lines = [x.strip() for x in text.splitlines() if x.strip() and not x.strip().startswith('WARP_')]
    for line in lines[-10:]:
        log('warp: ' + line[:200])
    m = re.search(r'WARP_RC=(\d+)', text)
    if not m or m.group(1) != '0' or 'WARP_UP' not in text:
        tail = ' / '.join(lines[-3:])
        raise StepError('установка WARP не удалась' + (f': {tail[-300:]}' if tail else ''))
    log(f'WARP работает: трафик с меткой {WARP_MARK} уходит в туннель')


def setup_port(r: 'Remote', public: int, target: int, log, proto: str = 'tcp') -> None:
    """Клиенты подключаются на public, ядро переадресует его на target (порт Xray). Фаервол и Traffic Control видят
    уже target, поэтому открывать ничего не нужно; target тоже продолжает работать. Правило переживает перезагрузку.
    proto — tcp или udp (Hysteria2)."""
    if public == target:
        return
    assert proto in ('tcp', 'udp')
    unit = f'bnodes-port-{public}' + ('-udp' if proto == 'udp' else '')
    rule = f'PREROUTING -p {proto} --dport {public} -j REDIRECT --to-ports {target}'
    body = (f'[Unit]\nDescription=Bobr Nodes: port {public} -> {target}\n'
            'After=network-online.target docker.service ufw.service nftables.service\n'
            f'[Service]\nType=oneshot\nRemainAfterExit=yes\n'
            f"ExecStart=/bin/sh -c 'iptables -t nat -C {rule} 2>/dev/null || iptables -t nat -I {rule}; "
            f"ip6tables -t nat -C {rule} 2>/dev/null || ip6tables -t nat -I {rule} 2>/dev/null; true'\n"
            f"ExecStop=/bin/sh -c 'iptables -t nat -D {rule}; ip6tables -t nat -D {rule}; true'\n"
            '[Install]\nWantedBy=multi-user.target\n')
    rc, out = r.run(
        # программа только на 127.0.0.1 (свой сайт ноды) не мешает: переадресуются лишь подключения снаружи
        f'if ss -{"l" + proto[0]}nH "sport = :{public}" 2>/dev/null | awk \'{{print $4}}\' | grep -vE "^(127[.]|[[]::1[]])" | grep -q .; '
        'then echo PORT_BUSY; exit 0; fi; '
        'command -v iptables >/dev/null || { apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq iptables >/dev/null; }; '
        f'printf "{body}" > /etc/systemd/system/{unit}.service && systemctl daemon-reload && '
        f'systemctl enable -q {unit} && systemctl restart {unit} && iptables -t nat -C {rule} && echo PORT_OK; true', 300)
    if 'PORT_BUSY' in out:
        raise StepError(f'порт {public} на ноде уже занят другой программой — выберите другой')
    if 'PORT_OK' not in out:
        raise StepError(f'не удалось переадресовать порт {public} → {target}: {strip_ansi(out).strip()[-200:]}')
    log(f'порт {public}{"/udp" if proto == "udp" else ""} переадресован на {target} (служба {unit})')


IPV6_OFF_FILE = '/etc/sysctl.d/99-bnodes-no-ipv6.conf'


def server_ipv6(r: 'Remote') -> list[str]:
    """Публичные (глобальные) IPv6 сервера; ULA и link-local не в счёт."""
    _, out = r.run("BOBR_IPV6=ls ip -6 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1; true")
    res = []
    for line in out.split():
        try:
            a = ipaddress.ip_address(line.strip())
        except ValueError:
            continue
        if a.version == 6 and a.is_global:
            res.append(str(a))
    return res


ENTRY_IPS_FILE = '/etc/bnodes-extra-ips'    # адреса, которые поднял бот (хостер выдал, но не настроил)
ENTRY_NAT_FILE = '/etc/bnodes-entry-ips'    # все дополнительные входы: им нужен UDP через основной адрес
ENTRY_IPS_UNIT = 'bnodes-extra-ips'
ENTRY_IPS_SCRIPT = '/usr/local/sbin/bnodes-extra-ips'
# При каждой загрузке: поднимает адреса из списка на интерфейсе маршрута по умолчанию и заворачивает UDP на входах в
# основной адрес. Xray отвечает по UDP (Hysteria2, QUIC) с основного IP, а не с того, на который пришёл пакет, — клиент
# такие ответы отбрасывает. REDIRECT меняет адрес назначения на основной адрес интерфейса, а ответ conntrack вернёт
# с адреса входа; порт не меняется, поэтому смена портов Hysteria2 и переадресации портов работают как раньше.
_ENTRY_SH = ('#!/bin/sh\n# Bobr Nodes: дополнительные IPv4 сервера (несколько входов)\n'
             "DEV=$(ip -4 route show default | awk '{print $5; exit}')\n[ -n \"$DEV\" ] || exit 0\n"
             f'for ip in $(cat {ENTRY_IPS_FILE} 2>/dev/null); do ip addr replace "$ip/32" dev "$DEV"; done\n'
             'command -v iptables >/dev/null || exit 0\n'
             f'for ip in $(cat {ENTRY_NAT_FILE} 2>/dev/null); do\n'
             '  iptables -t nat -C PREROUTING -d "$ip" -p udp -j REDIRECT 2>/dev/null || '
             'iptables -t nat -A PREROUTING -d "$ip" -p udp -j REDIRECT\n'
             'done\nexit 0\n')
_ENTRY_UNIT = ('[Unit]\nDescription=Bobr Nodes: extra IPv4 addresses\nAfter=network-online.target\nWants=network-online.target\n'
               f'[Service]\nType=oneshot\nRemainAfterExit=yes\nExecStart={ENTRY_IPS_SCRIPT}\n'
               '[Install]\nWantedBy=multi-user.target\n')


def public_v4(x: str) -> bool:
    try:
        a = ipaddress.ip_address(str(x).strip())
    except ValueError:
        return False
    return a.version == 4 and a.is_global


def server_ipv4(r: 'Remote') -> list[str]:
    """Публичные IPv4 на интерфейсах сервера (без внутренних и loopback)."""
    _, out = r.run("ip -4 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1; true")
    return list(dict.fromkeys(x.strip() for x in strip_ansi(out).split() if public_v4(x.strip())))


def host_keys(ip: str, port: int = 22, timeout: int = 8) -> set[str]:
    """Ключи SSH сервера по адресу (ssh-keyscan): одинаковые ключи на двух IP — значит, это один сервер."""
    try:
        out = subprocess.run(['ssh-keyscan', '-T', str(timeout), '-p', str(int(port or 22)), ip],
                             capture_output=True, text=True, timeout=timeout + 5).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    return {' '.join(ln.split()[1:3]) for ln in out.splitlines() if ln.strip() and not ln.startswith('#') and len(ln.split()) >= 3}


def entry_ips(r: 'Remote', main_ip: str, want=(), auto: bool = True, log=print,
              keys: Callable[[str, int], set[str]] = host_keys) -> list[str]:
    """Дополнительные IPv4 сервера для отдельных входов. auto — все публичные IPv4 на интерфейсах; want — адреса,
    которые хостер выдал (их бот поднимет сам, если на сервере их нет). Каждый адрес проверяется снаружи: по нему
    должен отвечать этот же сервер (те же ключи SSH). Не дошёл — адрес пропускаем, поднятый ботом — снимаем."""
    have = server_ipv4(r)
    cand = [x for x in dict.fromkeys([*(want or ()), *(have if auto else ())]) if public_v4(x) and x != main_ip]
    if not cand:
        log('других публичных IPv4 у сервера нет' if auto else 'дополнительных IP не задано')
        return []
    port = int(r.n.get('ssh_port') or 22)
    base = keys(main_ip, port)
    out = []
    for ip in cand:
        added = False
        if ip not in have:
            _, o = r.run(f"DEV=$(ip -4 route show default | awk '{{print $5; exit}}'); "
                         f'[ -n "$DEV" ] && ip addr add {ip}/32 dev "$DEV" && echo IP_ADDED; true')
            if 'IP_ADDED' not in o:
                log(f'⚠️ {ip}: не удалось добавить адрес на сервер — пропускаю')
                continue
            added = True
            log(f'{ip}: адреса на сервере не было — добавил')
        got = keys(ip, port)
        if not got or (base and not got & base):
            if added:
                r.run(f"DEV=$(ip -4 route show default | awk '{{print $5; exit}}'); ip addr del {ip}/32 dev \"$DEV\"; true")
            log(f'⚠️ {ip}: ' + ('снаружи не отвечает — хостер не довёл адрес до сервера' if not got else
                                'по нему отвечает другой сервер') + ' — вход на нём не делаю')
            continue
        # адрес рабочий: поднятый ботом — пусть переживает перезагрузку; UDP на любом входе — через основной адрес
        import base64
        sh = base64.b64encode(_ENTRY_SH.encode()).decode()
        unit = base64.b64encode(_ENTRY_UNIT.encode()).decode()
        keep = f'(grep -qx {ip} {ENTRY_IPS_FILE} 2>/dev/null || echo {ip} >> {ENTRY_IPS_FILE}) && ' if added else ''
        _, o = r.run('command -v iptables >/dev/null || { apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq iptables >/dev/null; }; '
                     f'echo {sh} | base64 -d > {ENTRY_IPS_SCRIPT} && chmod 755 {ENTRY_IPS_SCRIPT} && '
                     f'echo {unit} | base64 -d > /etc/systemd/system/{ENTRY_IPS_UNIT}.service && {keep}'
                     f'(grep -qx {ip} {ENTRY_NAT_FILE} 2>/dev/null || echo {ip} >> {ENTRY_NAT_FILE}) && '
                     f'systemctl daemon-reload && systemctl enable -q {ENTRY_IPS_UNIT} && systemctl restart {ENTRY_IPS_UNIT} && '
                     f'iptables -t nat -C PREROUTING -d {ip} -p udp -j REDIRECT && echo IP_SAVED; true', 300)
        if 'IP_SAVED' not in o:
            log(f'⚠️ {ip}: адрес работает, но настроить его до конца не вышло — '
                + ('после перезагрузки сервера вход пропадёт, а ' if added else '') + 'UDP (Hysteria2) на нём может не отвечать')
        log(f'{ip}: отвечает этот сервер ✓')
        out.append(ip)
    return out


def entry_name(domain: str, k: int) -> str:
    """Домен входа k: de1.example.com → de1-2.example.com (та же зона Cloudflare)."""
    label, _, rest = domain.partition('.')
    return f'{label}-{k}.{rest}'


def expand_cert_cmd(domain: str, names: list[str]) -> str:
    """Добавляет имена в сертификат ноды (certbot --expand): папка live/<домен> та же, профиль Xray не меняется.
    Способ проверки — как при выпуске (из renewal/<домен>.conf), хуки установщика pre/post — вокруг выпуска."""
    d = shlex.quote(domain)
    want = ' '.join(shlex.quote(n) for n in names)
    hooks = ("--pre-hook 'run-parts /etc/letsencrypt/renewal-hooks/pre >/dev/null 2>&1; true' "
             "--post-hook 'run-parts /etc/letsencrypt/renewal-hooks/post >/dev/null 2>&1; true'")
    return (f'CONF=/etc/letsencrypt/renewal/{d}.conf; [ -f "$CONF" ] || {{ echo CERT_NOCONF; exit 0; }}; '
            f"HAVE=$(openssl x509 -noout -ext subjectAltName -in /etc/letsencrypt/live/{d}/cert.pem 2>/dev/null "
            "| tr ',' '\n' | sed -n 's/.*DNS://p' | tr -d ' '); "
            f'MISS=0; for n in {want}; do echo "$HAVE" | grep -qx "$n" || MISS=1; done; '
            '[ $MISS = 0 ] && { echo CERT_HAVE; exit 0; }; '
            "AUTH=$(sed -n 's/^authenticator *= *//p' \"$CONF\" | head -1); "
            'case "$AUTH" in standalone) A="--standalone --preferred-challenges http";; '
            "webroot) A=\"--webroot -w $(sed -n 's/^webroot_path *= *//p' \"$CONF\" | head -1 | cut -d, -f1 | tr -d ' ')\";; "
            'nginx) A=--nginx;; *) echo "CERT_AUTH $AUTH"; exit 0;; esac; '
            f'DS=$(for n in {d} $HAVE {want}; do echo "$n"; done | awk \'!s[$0]++\' | sed \'s/^/-d /\' | tr \'\\n\' \' \'); '
            f'certbot certonly --cert-name {d} --expand --non-interactive --agree-tos $A $DS {hooks} '
            '>/tmp/bn-entry-cert.log 2>&1 && echo CERT_OK || { echo CERT_FAIL; tail -5 /tmp/bn-entry-cert.log; }; true')


def entry_domains(r: 'Remote', domain: str, ips: list[str], cf: 'Cloudflare', log,
                  dns_timeout: int = 300) -> tuple[dict[str, str], bool]:
    """Свой домен и SNI у каждого входа: A-запись <метка>-<k> → IP входа и это имя в сертификате ноды.
    Возвращает ({IP: домен}, выпущен ли сертификат заново — тогда ноде нужен перезапуск). Что не вышло — вход
    остаётся с SNI основного домена."""
    out = {}
    for k, ip in enumerate(ips, 2):
        name = entry_name(domain, k)
        try:
            recs = [x for x in cf.records(name) if x['type'] in ('A', 'AAAA', 'CNAME')]
            if any(x['type'] != 'A' or x['content'] != ip for x in recs):
                log(f'⚠️ {name} уже указывает на {", ".join(x["content"] for x in recs)} — вход {ip} остаётся с SNI {domain}')
                continue
            cf.upsert_a(name, ip, log)
            wait_dns(name, ip, log, timeout=dns_timeout, cf=cf)
        except StepError as e:
            log(f'⚠️ {name}: {e} — вход {ip} остаётся с SNI {domain}')
            continue
        out[ip] = name
    if not out:
        return {}, False
    _, o = r.run(expand_cert_cmd(domain, list(out.values())), 600)
    o = strip_ansi(o)
    if 'CERT_HAVE' in o:
        log(f'сертификат уже на {", ".join(out.values())}')
        return out, False
    if 'CERT_OK' in o:
        log(f'сертификат {domain} теперь и на {", ".join(out.values())}')
        return out, True
    why = ('нет настроек продления certbot' if 'CERT_NOCONF' in o else
           f'certbot выпускал его способом {o.split("CERT_AUTH", 1)[1].split()[0] if "CERT_AUTH " in o else "?"}, бот так не умеет'
           if 'CERT_AUTH' in o else 'certbot: ' + o.strip()[-300:])
    log(f'⚠️ не добавил домены входов в сертификат ({why}) — входы остаются с SNI {domain}')
    return {}, False


def ipv6_guard(r: 'Remote', log, country: Callable[[str], str] | None = None) -> bool:
    """Если IPv6 сервера по геобазам — Россия (так бывает у выданных адресов), отключает IPv6 на сервере: иначе
    клиенты и сервисы, идущие по IPv6, видят сервер «российским». Не удалось узнать страну — IPv6 не трогаем.
    Возвращает True, если IPv6 отключён."""
    from . import banlab
    country = country or banlab.lookup_cc
    addrs = server_ipv6(r)
    if not addrs:
        return False
    ru = []
    for a in addrs:
        try:
            cc = country(a)
        except Exception as e:  # noqa: BLE001 — геобаза недоступна: сервер из-за этого ставить не бросаем
            log(f'IPv6 {a}: страну узнать не вышло ({e}) — оставляю как есть')
            continue
        log(f'IPv6 {a}: страна {cc or "не определена"}')
        if cc == 'RU':
            ru.append(a)
    if not ru:
        return False
    body = 'net.ipv6.conf.all.disable_ipv6 = 1\nnet.ipv6.conf.default.disable_ipv6 = 1\n'
    _, out = r.run(f'BOBR_IPV6=off printf "{body}" > {IPV6_OFF_FILE} && sysctl -q -p {IPV6_OFF_FILE} >/dev/null; '
                   "ip -6 -o addr show scope global | grep -q . && echo V6_LEFT || echo V6_OFF; true")
    if 'V6_OFF' not in out:
        log(f'[!] IPv6 {", ".join(ru)} определяется как Россия, но отключить его не удалось: {strip_ansi(out).strip()[-200:]}')
        return False
    log(f'IPv6 {", ".join(ru)} определяется как Россия — IPv6 на сервере отключён ({IPV6_OFF_FILE})')
    return True


def add_keys(r: 'Remote', keys: str, log) -> None:
    for key in [k.strip().replace("'", '') for k in (keys or '').splitlines() if k.strip()]:
        r.run("umask 077; mkdir -p ~/.ssh; touch ~/.ssh/authorized_keys; "
              f"grep -qxF '{key}' ~/.ssh/authorized_keys || echo '{key}' >> ~/.ssh/authorized_keys")
    if keys and keys.strip():
        log('SSH-ключи добавлены в authorized_keys')


def install_extras(r: 'Remote', node: dict, log) -> dict:
    """Psiphon и WARP на ноде → данные для профиля."""
    extras = {}
    if node.get('psiphon'):
        extras['psiphon'] = {'out': install_psiphon(r, node['psiphon'], log),
                             'domains': psiphon_rules(node['psiphon'].get('domains'))}
    if node.get('warp'):
        install_warp(r, node['warp'], log)
        extras['warp'] = {'domains': warp_rules(node['warp'].get('domains'))}
    if node.get('xhttp'):
        extras['xhttp'] = {'port': open_xhttp_port(r, XHTTP_PORT, log), 'mode': xhttp_mode((node['xhttp'] or {}).get('mode')
                                                                                         if isinstance(node['xhttp'], dict) else None)}
        if isinstance(node['xhttp'], dict) and node['xhttp'].get('enc'):
            extras['xenc'] = {}
    if node.get('hy2'):
        hy = node['hy2'] if isinstance(node['hy2'], dict) else {}
        from . import xenc
        cert = xenc.ensure_cert(r, next(iter(node.get('domains') or []), '') or node.get('domain') or '', log)
        port = open_udp_port(r, HY2_PORT, log)
        # пароль Salamander — для нового профиля; у готового профиля хост берёт пароль из него самого
        extras['hy2'] = {'port': port, 'obfs': secrets.token_hex(16), 'hop': HY2_HOP if hy.get('hop') else '', **({'cert': cert} if cert else {})}
        if extras['hy2']['hop']:
            setup_hop(r, extras['hy2']['hop'], port, log)
    return extras


def setup_hop(r: 'Remote', hop: str, target: int, log) -> None:
    """Смена портов Hysteria2: весь UDP-диапазон hop ('20000-30000') переадресуется на target (порт Xray).
    Как и у setup_port, фаервол видит уже target. Правило переживает перезагрузку (служба bnodes-hy2-hop)."""
    lo, hi = (int(x) for x in hop.split('-'))
    unit = 'bnodes-hy2-hop'
    rule = f'PREROUTING -p udp --dport {lo}:{hi} -m comment --comment bnodes-hy2-hop -j REDIRECT --to-ports {target}'
    body = (f'[Unit]\nDescription=Bobr Nodes: Hysteria2 port hopping {lo}-{hi} -> {target}\n'
            'After=network-online.target docker.service ufw.service nftables.service\n'
            f'[Service]\nType=oneshot\nRemainAfterExit=yes\n'
            f"ExecStart=/bin/sh -c 'iptables -t nat -C {rule} 2>/dev/null || iptables -t nat -I {rule}; "
            f"ip6tables -t nat -C {rule} 2>/dev/null || ip6tables -t nat -I {rule} 2>/dev/null; true'\n"
            f"ExecStop=/bin/sh -c 'iptables -t nat -D {rule}; ip6tables -t nat -D {rule}; true'\n"
            '[Install]\nWantedBy=multi-user.target\n')
    # чужие UDP-службы в диапазоне снаружи перестанут быть доступны — тогда не ставим
    busy = (f"B=$(ss -lunpH 2>/dev/null | grep -vE 'xray|rw-core' | awk '{{n=split($4,a,\":\"); p=a[n]+0; "
            f"if (p>={lo} && p<={hi}) print p}}' | sort -un | tr '\\n' ' '); "
            'if [ -n "$B" ]; then echo "HOP_BUSY $B"; exit 0; fi; ')
    rc, out = r.run(
        busy + 'command -v iptables >/dev/null || { apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq iptables >/dev/null; }; '
        f'printf "{body}" > /etc/systemd/system/{unit}.service && systemctl daemon-reload && '
        f'systemctl enable -q {unit} && systemctl restart {unit} && iptables -t nat -C {rule} && echo HOP_OK; true', 300)
    if 'HOP_BUSY' in out:
        ports = strip_ansi(out).split('HOP_BUSY', 1)[1].strip().split('\n')[0]
        raise StepError(f'в диапазоне смены портов {hop} на ноде уже слушают UDP: {ports} — смена портов их перехватит')
    if 'HOP_OK' not in out:
        raise StepError(f'не удалось включить смену портов {hop} → {target}: {strip_ansi(out).strip()[-200:]}')
    log(f'смена портов Hysteria2: UDP {hop} → {target} (служба {unit}). '
        f'Если у хостера есть внешний фаервол — откройте в нём UDP {hop}')


def open_udp_port(r: 'Remote', port: int, log) -> int:
    """UDP-порт Hysteria2: свободен (или его уже слушает Xray) и открыт в ufw, если тот включён."""
    rc, out = r.run(f'L=$(ss -lunpH "sport = :{port}" 2>/dev/null); '
                    f'if [ -n "$L" ] && ! echo "$L" | grep -qE "xray|rw-core"; then echo HY_BUSY; exit 0; fi; '
                    f'if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then ufw allow {port}/udp >/dev/null && echo HY_UFW; fi; '
                    'echo HY_OK')
    if 'HY_BUSY' in out:
        raise StepError(f'UDP-порт {port} на ноде занят другой программой — Hysteria2 не поставить')
    if 'HY_OK' not in out:
        raise StepError(f'не удалось проверить UDP-порт {port}: {strip_ansi(out).strip()[-200:]}')
    log(f'UDP-порт {port} для Hysteria2 свободен' + (', открыт в ufw' if 'HY_UFW' in out else ''))
    return port


def open_xhttp_port(r: 'Remote', port: int, log) -> int:
    """Порт запасного XHTTP на ноде: свободен (или его уже слушает Xray) и открыт в ufw, если тот включён."""
    rc, out = r.run(f'L=$(ss -ltnpH "sport = :{port}" 2>/dev/null); '
                    f'if [ -n "$L" ] && ! echo "$L" | grep -qE "xray|rw-core"; then echo XH_BUSY; exit 0; fi; '
                    f'if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then ufw allow {port}/tcp >/dev/null && echo XH_UFW; fi; '
                    'echo XH_OK')
    if 'XH_BUSY' in out:
        raise StepError(f'порт {port} на ноде занят другой программой — запасной XHTTP не поставить')
    if 'XH_OK' not in out:
        raise StepError(f'не удалось проверить порт {port}: {strip_ansi(out).strip()[-200:]}')
    log(f'порт {port} для XHTTP свободен' + (', открыт в ufw' if 'XH_UFW' in out else ''))
    return port


def deploy(node: dict, prof: dict, logfile, log: Callable[[str], None], stage: Callable[[str], None],
           check_tries: int = 12, check_every: int = 20) -> str:
    """Разворачивает одну ноду. node: name, ip, domain, country, remark, ssh_user/ssh_port/ssh_password/ssh_key,
    traffic_control. prof: panel_url, panel_token, panel_cookie, outgoing_ips, node_port, squads, cf_token, email,
    autoremove, installer_ref, installer_sha256, silence_timeout, ssh_pubkey, skip_dns, skip_panel.
    Возвращает итог одной строкой; при ошибке — StepError."""
    panel = None
    if not prof.get('skip_panel'):
        panel = Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers'))
    secret = prof.get('secret_key') or (panel.secret_key() if panel else '')
    if not secret:
        raise StepError('нет SECRET_KEY')

    if not prof.get('skip_dns'):
        stage('dns')
        cf = Cloudflare(prof['cf_token'])
        cf.upsert_a(node['domain'], node['ip'], log)
        wait_dns(node['domain'], node['ip'], log, cf=cf)

    stage('ssh')
    r = Remote(node, logfile)
    wait_ssh(r, log, fresh=True)
    add_keys(r, prof.get('ssh_pubkey') or '', log)
    if prof.get('ipv6_guard', True):
        ipv6_guard(r, log)
    ent = (node.get('host') or {}).get('entries')
    if ent:  # несколько входов: каждый дополнительный IPv4 сервера — свой хост в балансировщике
        node['entry_ips'] = entry_ips(r, node['ip'], ent.get('ips') or [], bool(ent.get('auto', True)), log)
        log(f'входов у ноды: {1 + len(node["entry_ips"])}' + (f' (ещё {", ".join(node["entry_ips"])})' if node['entry_ips'] else ''))
    _, out = r.run('test -f /opt/remnanode/.installation-complete && echo NV_DONE; '
                   'test -e /opt/remnanode && echo NV_EXISTS; '
                   'test -f /opt/remnanode/.nuvrion-managed && echo NV_MANAGED; true')
    done, exists, managed = 'NV_DONE' in out, 'NV_EXISTS' in out, 'NV_MANAGED' in out

    stage('install')
    if done:
        log('нода уже установлена — установку пропускаю')
    else:
        if exists and not managed:
            raise StepError('/opt/remnanode уже есть, но это не управляемая установка — нужен ручной разбор')
        resume = exists and managed
        if not exists:  # ноду убрали, а сайт-приманка и защита установщика остались — он на них остановится
            from . import leftovers
            _, out = r.run(leftovers.BEFORE_INSTALL, 300)
            old = leftovers.found(strip_ansi(out))
            if old:
                log('на сервере остались следы прежней ноды — убрал их в /opt/bobr-old-<время>: ' + ', '.join(old))
        log('продолжаю прерванную установку (--resume)' if resume else 'запускаю установщик')
        a = dict(domain=node['domain'], node_port=prof.get('node_port') or 2222, panel_ips=prof['outgoing_ips'],
                 email=prof['email'], secret=secret, autoremove=prof.get('autoremove', True),
                 traffic_control=node.get('traffic_control', prof.get('traffic_control', True)),
                 ssh_password=node.get('ssh_password'))
        child = r.spawn(remote_install_cmd(prof.get('installer_ref') or DEFAULT_REF,
                                           prof.get('installer_sha256') or DEFAULT_SHA256,
                                           resume, len(secret) > 3500),
                        True, int(prof.get('silence_timeout') or 2400))
        rc = drive_installer(child, a, log)
        if rc not in (0, 2):
            raise StepError(f'установщик остановился: {a["why"]}' if a.get('why') else f'установщик завершился с кодом {rc}')
        log(f'установщик завершён, код {rc}' + (' (ждёт профиль из панели)' if rc == 2 else ''))
        if node.get('decoy', prof.get('decoy', True)):  # своя страница-приманка вместо общей у всех нод установщика
            from . import decoy
            try:
                decoy.install(r, node['domain'], log, masq=True, ip=node['ip'])
            except Exception as e:  # noqa: BLE001 — приманка не должна ронять установку ноды
                log(f'⚠️ страница-приманка: {e} — оставлена прежняя')

    host = node.get('host') or {}
    if host.get('stealth') and 'xhttp_port' not in host:
        host = node['host'] = {**host, **stealth()}
        log(f'уникальные настройки: порт {host["port"] or 443}, отпечаток {host["fingerprint"]}'
            + (f', XHTTP на {host["xhttp_port"]}' if node.get('xhttp') else ''))
    port = host.get('port')
    extras = {}
    if node.get('psiphon') or node.get('warp') or node.get('xhttp') or node.get('hy2') or port:
        stage('extras')
        extras = install_extras(r, node, log)
        if port:
            setup_port(r, int(port), 443, log)
        if 'xhttp' in extras and host.get('xhttp_port'):
            setup_port(r, int(host['xhttp_port']), extras['xhttp']['port'], log)
        if 'hy2' in extras and host.get('hy2_port'):
            setup_port(r, int(host['hy2_port']), extras['hy2']['port'], log, 'udp')
    if ent and ent.get('own_sni') and node.get('entry_ips'):
        if prof.get('cf_token') and not prof.get('skip_dns'):
            node['entry_domains'], _ = entry_domains(r, node['domain'], node['entry_ips'], Cloudflare(prof['cf_token']), log)
        else:
            log('⚠️ свои домены входов: нет токена Cloudflare — входы будут с SNI основного домена')
    if panel is None:
        return 'установлено, панель пропущена'
    stage('panel')
    # одинаковый путь к сертификату на всех нодах — для общего профиля
    rc, out = r.run(f'ln -sfn live/{node["domain"]} {CERT_LINK} && test -s {CERT_LINK}/fullchain.pem && echo LINK_OK')
    if 'LINK_OK' not in out:
        raise StepError(f'не нашёл сертификат /etc/letsencrypt/live/{node["domain"]} — установка выпустила его?')
    log(f'ссылка {CERT_LINK} → live/{node["domain"]}')
    rc, raw = r.run('cat /opt/remnanode/vision-config-profile.json')
    if rc != 0 or '{' not in raw:
        raise StepError('не удалось прочитать vision-config-profile.json')
    profile = json.loads(raw[raw.index('{'):])
    if node.get('squads') is not None:
        squads = list(node['squads'])
    else:
        squads = [x for x in re.split(r'[\s,]+', prof.get('squads') or '') if x] \
            if isinstance(prof.get('squads'), str) else list(prof.get('squads') or [])
    with PANEL_LOCK:
        pprof = panel.register(node, profile, squads, int(prof.get('node_port') or 2222), log, extras)
        if 'xhttp' in extras:
            panel.xhttp_publish(pprof, node['domain'], node['ip'], node.get('remark') or node['name'],
                                Cloudflare(prof['cf_token']) if prof.get('cf_token') else None, log, extras['xhttp']['mode'], host)
        if 'hy2' in extras:
            panel.hy2_publish(pprof, node['domain'], node.get('remark') or node['name'], host.get('hy2_port'), log,
                              extras['hy2'].get('hop') or '')

    stage('check')
    for attempt in range(check_tries):
        time.sleep(check_every)
        _, out = r.run('bash /opt/remnanode/installer.sh --check >/dev/null 2>&1; echo rc=$?', 300)
        m = re.search(r'rc=(\d+)', out)
        code = int(m.group(1)) if m else -1
        if code == 0:
            log('итоговая проверка пройдена ✓')
            return 'готово'
        log(f'проверка: код {code}, жду профиль из панели ({attempt + 1}/{check_tries})')
    raise StepError('панель настроена, но проверка на ноде так и не прошла — посмотрите ноду в панели')


# ─────────────────────────────── Установка по рецепту («Мои скрипты») ──

def drive_recipe(child, recipe: dict, values: dict, log, secret: str) -> int:
    """Отвечает на вопросы чужого скрипта строго по рецепту. Незнакомый вопрос — остановка.
    done_when — вывод, после которого установка считается законченной (скрипт прерывается Ctrl+C)."""
    from .scripts import DEFAULT_STOP, render
    rules = [(r'(?i)password:', None)] + [(p['match'], p) for p in recipe['prompts']]
    if recipe.get('done_when'):
        rules.append((recipe['done_when'], 'DONE'))
    stops = list(recipe.get('stop_on') or []) + DEFAULT_STOP
    rules += [(rx, 'STOP') for rx in stops]
    patterns = [rx for rx, _ in rules] + [pexpect.EOF, pexpect.TIMEOUT]
    started = False
    while True:
        i = child.expect(patterns)
        if i == len(rules):
            child.close()
            return child.exitstatus if child.exitstatus is not None else 128 + (child.signalstatus or 0)
        if i == len(rules) + 1:
            child.close(force=True)
            raise StepError('скрипт слишком долго ничего не выводил (таймаут)')
        _, rule = rules[i]
        if rule is None:  # пароль SSH — только до первого вопроса скрипта
            if not started and values.get('ssh_password'):
                child.sendline(values['ssh_password'])
            continue
        started = True
        if rule == 'DONE':
            log('скрипт сообщил о завершении — прерываю (done_when)')
            child.sendcontrol('c')
            try:
                child.expect(pexpect.EOF, timeout=30)
            except pexpect.TIMEOUT:
                pass
            child.close(force=True)
            return 0
        if rule == 'STOP':
            tail = strip_ansi((child.before or '') + (child.after or '')).strip().splitlines()
            text = tail[-1] if tail else ''
            child.sendcontrol('c')
            child.close(force=True)
            raise StepError(f'скрипт задал вопрос, которого нет в рецепте: «{text[-140:]}» — добавьте правило в «Мои скрипты»')
        answer = render(rule['answer'], values)
        shown = '‹SECRET_KEY›' if '{secret_key}' in rule['answer'] else answer
        q = strip_ansi(child.after).strip()
        log(f'ответ: {q[:70]} → {shown[:40]}')
        child.sendline(answer)
        if rule.get('multiline_end'):
            child.sendline('')


def deploy_recipe(node: dict, prof: dict, logfile, log: Callable[[str], None], stage: Callable[[str], None],
                  check_tries: int = 18, check_every: int = 10) -> str:
    """Установка ноды скриптом из «Моих скриптов». prof['script'] — утверждённый скрипт с рецептом."""
    from .scripts import command, render
    script = prof['script']
    rec = script['recipe']
    panel = Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers'))
    secret = panel.secret_key()
    ips = prof['outgoing_ips'].split()
    values = {'domain': node['domain'], 'ip': node['ip'], 'node_port': prof.get('node_port') or 2222,
              'panel_ips': ' '.join(ips), 'panel_ip': ips[0] if ips else '', 'email': prof.get('email', ''),
              'secret_key': secret, 'name': node['name'], 'yes': 'y', 'no': 'n',
              'ssh_password': node.get('ssh_password')}

    if not prof.get('skip_dns'):
        stage('dns')
        cf = Cloudflare(prof['cf_token'])
        cf.upsert_a(node['domain'], node['ip'], log)
        wait_dns(node['domain'], node['ip'], log, cf=cf)

    stage('ssh')
    r = Remote(node, logfile)
    wait_ssh(r, log, fresh=True)
    add_keys(r, prof.get('ssh_pubkey') or '', log)
    if prof.get('ipv6_guard', True):
        ipv6_guard(r, log)

    stage('install')
    existing = panel.node_state(node['ip'], node.get('domain', ''))
    if existing and existing.get('isConnected'):
        log('нода уже подключена к панели — установку пропускаю')
    else:
        log(f'запускаю {script["path"]} ({script["owner"]}/{script["repo"]} @ {script["sha"][:12]})')
        child = r.spawn(command(script, values), True, int(prof.get('silence_timeout') or 2400))
        rc = drive_recipe(child, rec, values, log, secret)
        if rc not in rec['success_codes']:
            raise StepError(f'скрипт завершился с кодом {rc}')
        log(f'скрипт завершён, код {rc}')
        for cmd in rec['post_commands']:
            rc, out = r.run(render(cmd, values), 300)
            log(f'после установки: {render(cmd, {**values, "secret_key": "‹SECRET_KEY›"})} → код {rc}')
            if rc != 0:
                raise StepError(f'команда после установки завершилась с кодом {rc}: {strip_ansi(out).strip()[-200:]}')

    extras = {}
    port = (node.get('host') or {}).get('port')
    if node.get('psiphon') or node.get('warp') or port:
        stage('extras')
        extras = install_extras(r, node, log)

    stage('panel')
    squads = list(node['squads']) if node.get('squads') is not None else \
        [x for x in re.split(r'[\s,]+', prof.get('squads') or '') if x]
    with PANEL_LOCK:
        if rec['profile']['mode'] == 'file':
            rc, raw = r.run(f"cat {rec['profile']['path']}")
            if rc != 0 or '{' not in raw:
                raise StepError(f"не удалось прочитать профиль {rec['profile']['path']} на ноде")
            cfg = json.loads(raw[raw.index('{'):])
            tag = rec['profile'].get('inbound_tag') or (cfg.get('inbounds') or [{}])[0].get('tag', '')
            pname = re.sub(r'[^A-Za-z0-9_ -]', '-', f'NV {node["name"]}')[:30]
            new_tag = f'{tag}-{node["name"]}'[:60]
            cfg = retag(cfg, tag, new_tag)  # теги inbound в панели уникальны
            cfg = apply_extras(cfg, extras)
            if port:
                setup_port(r, int(port), int(next((i.get('port') for i in cfg.get('inbounds', []) if i.get('tag') == new_tag), 443)), log)
            profiles = panel.call('GET', '/api/config-profiles')['configProfiles']
            pr = next((p for p in profiles if p['name'] == pname), None) or \
                panel.call('POST', '/api/config-profiles', {'name': pname, 'config': cfg})
            inbounds = [i for i in pr['inbounds'] if i['tag'] == new_tag] or pr['inbounds'][:1]
            panel.attach(node, pr, inbounds, squads, int(values['node_port']), log, tls=False)
        else:
            if not prof.get('panel_profile_uuid'):
                raise StepError('в группе не выбран профиль панели для этого скрипта (Настройки группы → Скрипт установки)')
            pr, inbounds = panel.existing_profile(prof['panel_profile_uuid'], prof.get('panel_inbounds') or [])
            log(f'панель: профиль «{pr["name"]}», inbound: {", ".join(i["tag"] for i in inbounds)}')
            problem = extras_problem(pr.get('config'), extras, pr['name'])
            if problem:  # чужой профиль бот не меняет — только предупреждает
                log(f'⚠️ {problem}. Дополнение поставлено на ноду, но трафик в него не идёт, пока выхода нет в профиле')
            if port:
                setup_port(r, int(port), int(inbounds[0].get('port') or 443), log)
            panel.attach(node, pr, inbounds, squads, int(values['node_port']), log, tls=False)

    stage('check')
    if rec.get('check_command'):
        rc, out = r.run(render(rec['check_command'], values), 120)
        if rc != 0:
            raise StepError(f'проверка из рецепта не прошла (код {rc}): {strip_ansi(out).strip()[-200:]}')
    for attempt in range(check_tries):
        st = panel.node_state(node['ip'], node.get('domain', '')) or {}
        if st.get('isConnected'):
            log('нода подключилась к панели ✓')
            return 'готово'
        log(f'жду подключения ноды к панели ({attempt + 1}/{check_tries})' +
            (f': {st["lastStatusMessage"]}' if st.get('lastStatusMessage') else ''))
        time.sleep(check_every)
    raise StepError('нода установлена, но к панели так и не подключилась — проверьте порт API и фаервол')


# ─────────────────────────────── Дополнения на уже работающей ноде ──

def xray_problem(r: 'Remote', port: int, log, tries: int = 12, every: float = 10, udp: bool = False) -> str:
    """После смены профиля панель перезапускает Xray на ноде. Ждём, пока он снова слушает порт inbound, и смотрим
    его ошибки в логах контейнера. '' — всё хорошо, иначе — что не так (строки ошибок уходят в журнал).
    udp — порт Hysteria2: его слушают по UDP, TCP-сокета на нём нет. Сбой SSH на одной попытке (сервер сбросил
    соединение) — не повод бросать проверку: Xray уже переключён, пробуем дальше."""
    errs: list[str] = []
    what = f'{port}/udp' if udp else str(port)
    ssh_err = ''
    for attempt in range(max(tries, 2)):
        time.sleep(every if attempt else max(every, 1) * 2)  # сначала даём панели перезапустить Xray
        try:
            _, out = r.run(f'ss -{"u" if udp else "t"}lnH "sport = :{port}" 2>/dev/null | head -3; echo "@@@"; '
                           '(docker logs --since 3m remnanode 2>&1 || true) | grep -iE "failed|error|panic|invalid|unknown" | tail -8', 60)
        except StepError as e:
            if str(e) == HOSTKEY_CHANGED:
                raise
            ssh_err = str(e)
            log(f'жду Xray на порту {what} ({attempt + 1}/{max(tries, 2)}): {ssh_err} — попробую ещё')
            time.sleep(every)  # сервер сбросил вход — даём ему передышку
            continue
        listen, _, logs = strip_ansi(out).partition('@@@')
        errs = [x.strip()[:300] for x in logs.splitlines() if x.strip()]
        if listen.strip() and attempt:
            log(f'Xray слушает порт {what} ✓')
            return ''
        log(f'жду Xray на порту {what} ({attempt + 1}/{max(tries, 2)})')
    for e in errs:
        log('xray: ' + e)
    if ssh_err and not errs:
        return f'не удалось проверить Xray на ноде: {ssh_err}'
    return f'Xray на ноде не слушает порт {what} после смены профиля'


def update_node(node: dict, prof: dict, logfile, log: Callable[[str], None], stage: Callable[[str], None],
                check_tries: int = 12, check_every: int = 10) -> str:
    """Нода из панели: ставит Psiphon/WARP по SSH и переводит ноду в вариант её профиля с этими выходами;
    по желанию — нестандартный порт (переадресация на ноде + порт хостов) и Final Mask на её хостах.
    node: node_uuid, ip, name, domains, ssh_*, psiphon, warp, port ('' — оставить, 443 — стандартный), final_mask
    (None — не трогать, False — убрать, dict — поставить)."""
    panel = Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers'))
    pnode = next((n for n in panel.call('GET', '/api/nodes') if n['uuid'] == node['node_uuid']), None)
    if not pnode:
        raise StepError('ноды больше нет в панели')
    src = node  # сюда же — итог для задачи (найденные входы)
    node = {**node, 'ip': node.get('ip') or pnode['address']}
    domain = next(iter(node.get('domains') or []), '') or ('' if is_ip(pnode['address']) else pnode['address'])
    cf = Cloudflare(prof['cf_token']) if prof.get('cf_token') else None

    def ipv4() -> str:  # для A-записи cdn-домена нужен сам IP, а адрес ноды в панели — часто домен
        if is_ip(node['ip']):
            return node['ip']
        try:
            return socket.getaddrinfo(node['ip'], None, socket.AF_INET)[0][4][0]
        except (OSError, IndexError):
            raise StepError(f'не узнал IP ноды по {node["ip"]}') from None

    if node.get('rollback'):  # убрать дополнения: нода и хосты — обратно в исходный профиль
        stage('panel')
        with PANEL_LOCK:
            hosts = panel.node_hosts(pnode, set(node.get('domains') or []), {node['ip']} if is_ip(node['ip']) else set())
            was = next((p for p in panel.call('GET', '/api/config-profiles')['configProfiles']
                        if p['uuid'] == (pnode.get('configProfile') or {}).get('activeConfigProfileUuid')), None)
            base = panel.downgrade_node(pnode, hosts, log)
            # у нод «только XHTTP» и «только Hysteria2» эти входы — сама нода, а не дополнение: в исходном профиле они тоже есть
            if was and xhttp_of(was.get('config')) and not xhttp_of(base.get('config')):
                panel.xhttp_unpublish(was, domain, ipv4(), cf, log)
            if was and hy2_of(was.get('config')) and not hy2_of(base.get('config')):
                panel.hy2_unpublish(was, domain, ipv4(), log)
        stage('check')
        for attempt in range(check_tries):
            time.sleep(check_every)
            if (panel.node_state('', uuid=pnode['uuid']) or {}).get('isConnected'):
                log(f'нода снова в «{base["name"]}» и на связи ✓')
                return 'готово'
        raise StepError('после возврата профиля нода не вышла на связь — посмотрите её в панели')
    want_port = node.get('port')
    fp = None
    if node.get('stealth'):  # уникальные настройки для уже стоящей ноды: свой порт, отпечаток и маска
        sv = stealth()
        want_port, fp = sv['port'] or 443, sv['fingerprint']
        node = {**node, 'final_mask': sv['final_mask']}
        log(f'уникальные настройки: порт {want_port}, отпечаток {fp}')
    if node.get('xhttp') and not domain:
        raise StepError('для запасного XHTTP нужен домен ноды: сертификат на ноде выпущен на домен, а не на IP')
    if isinstance(node.get('xhttp'), dict) and node['xhttp'].get('mode') == 'cdn' and cf is None:
        raise StepError('XHTTP через CDN: нужен токен Cloudflare (общий в «Подключениях» или у группы)')
    if node.get('hy2') and not domain:
        raise StepError('для Hysteria2 нужен домен ноды: сертификат на ноде выпущен на домен, а не на IP')
    ent = node.get('entries')
    if ent and not domain:
        raise StepError('для нескольких входов нужен домен ноды: на IP-адресах клиенты идут с SNI домена')
    known = [x for x in (node.get('entry_ips') or []) if is_ip(x)]
    need_ssh = bool(node.get('psiphon') or node.get('warp') or node.get('xhttp') or node.get('hy2') or ent
                    or want_port not in (None, '', 443, '443'))
    extras, r = {}, None
    if need_ssh:
        stage('ssh')
        r = Remote(node, logfile)
        wait_ssh(r, log)
        add_keys(r, prof.get('ssh_pubkey') or '', log)
        stage('extras')
        extras = install_extras(r, node, log)
        if ent:
            found = entry_ips(r, ipv4(), ent.get('ips') or [], bool(ent.get('auto', True)), log)
            if not found:
                raise StepError('других рабочих IPv4 у сервера нет — входы не добавлены. Если хостер выдал адрес, '
                                'укажите его: бот поднимет его на сервере сам')
            node['entry_ips'] = src['entry_ips'] = list(dict.fromkeys([*known, *found]))
            known = node['entry_ips']
            if ent.get('own_sni'):
                if cf is None:
                    raise StepError('свои домены входов: нужен токен Cloudflare (общий в «Подключениях» или у группы)')
                doms, renewed = entry_domains(r, domain, known, cf, log)
                ent = {**ent, 'domains': doms, 'renewed': renewed}

    stage('panel')
    mine_ips = ({node['ip']} if is_ip(node.get('ip') or '') else set()) | set(known)
    with PANEL_LOCK:
        hosts = panel.node_hosts(pnode, set(node.get('domains') or []), mine_ips)
        log(f'панель: хостов у ноды — {len(hosts)}' + (': ' + ', '.join(h['remark'] for h in hosts) if hosts else ''))
        profiles = panel.call('GET', '/api/config-profiles')['configProfiles']
        cur = next((p for p in profiles if p['uuid'] == (pnode.get('configProfile') or {}).get('activeConfigProfileUuid')), None)
        before = cur
        had = {h['uuid'] for h in panel.call('GET', '/api/hosts')} if {'xhttp', 'hy2'} & set(extras) else set()
        if extras:
            cur = panel.upgrade_node(pnode, extras, hosts, log)
        if 'xhttp' in extras:
            main_in = {i['uuid'] for i in (cur or {}).get('inbounds', []) if not i['tag'].startswith(XHTTP_PREFIX)}
            remark = next((h['remark'] for h in hosts if (h.get('inbound') or {}).get('configProfileInboundUuid') in main_in
                           and h.get('address') == domain), None) or pnode['name']
            mode = extras['xhttp']['mode']
            if (node['xhttp'] if isinstance(node.get('xhttp'), dict) else {}).get('keep') and mode == 'cdn' \
                    and xhttp_mode_now(before, hosts, domain) in ('direct', 'both'):
                mode = 'both'   # починка добавляет вход через CDN, а прямой хост XHTTP не убирает
            panel.xhttp_publish(cur, domain, ipv4(), remark, cf, log, mode)
        if 'hy2' in extras:
            main_in = {i['uuid'] for i in (cur or {}).get('inbounds', []) if not i['tag'].startswith(EXTRA_PREFIXES)}
            remark = next((h['remark'] for h in hosts if (h.get('inbound') or {}).get('configProfileInboundUuid') in main_in
                           and h.get('address') == domain), None) or pnode['name']
            panel.hy2_publish(cur, domain, remark, None, log, extras['hy2'].get('hop') or '')
        if had:
            from . import squadview
            own = {h['uuid']: h for h in panel.call('GET', '/api/hosts')}
            squadview.like_main(panel, had, [own[h['uuid']] for h in hosts if h['uuid'] in own],
                                {i['uuid'] for i in (cur or {}).get('inbounds', []) if i['tag'].startswith(EXTRA_PREFIXES)},
                                {domain, CDN_PREFIX + domain}, log)
        if want_port is not None and want_port != '':
            active = set(active_inbounds(pnode))
            ib = next((i for i in (cur or {}).get('inbounds', []) if i['uuid'] in active and i.get('port')), None)
            target = int((ib or {}).get('port') or 443)
            public = public_port(want_port, int(prof.get('node_port') or 2222)) or target
            if public != target:
                setup_port(r, public, target, log)
            xh_in = {i['uuid'] for i in (cur or {}).get('inbounds', []) if i['tag'].startswith(EXTRA_PREFIXES)}
            for h in hosts:  # у хостов запасного XHTTP и Hysteria2 свой порт — его не трогаем
                if h.get('port') != public and (h.get('inbound') or {}).get('configProfileInboundUuid') not in xh_in:
                    panel.call('PATCH', '/api/hosts', {'uuid': h['uuid'], 'port': public})
            log(f'панель: порт хостов — {public}' + ('' if public == target else f' (на ноде → {target})'))
        # отпечаток и маска (фрагментация TCP) — не для QUIC: хосты Hysteria2 пропускаем
        hy_in = {i['uuid'] for i in (cur or {}).get('inbounds', []) if i['tag'].startswith(HY2_PREFIX)}
        tcp_hosts = [h for h in hosts if (h.get('inbound') or {}).get('configProfileInboundUuid') not in hy_in]
        if fp:
            for h in tcp_hosts:
                panel.call('PATCH', '/api/hosts', {'uuid': h['uuid'], 'fingerprint': fp})
            log(f'панель: отпечаток {fp} на хостах ({len(tcp_hosts)})')
        if node.get('final_mask') is not None:
            mask = node['final_mask'] or None
            hosts = tcp_hosts
            for h in hosts:
                panel.call('PATCH', '/api/hosts', {'uuid': h['uuid'], 'finalMask': mask})
            log('панель: Final Mask ' + ('поставлен' if mask else 'убран') + f' на хостах ({len(hosts)})')
        if ent:  # после дополнений: у ноды могли смениться профиль и inbound'ы — берём её свежей
            fresh = panel.node_state('', uuid=pnode['uuid']) or pnode
            made = panel.add_entries(fresh, panel.node_hosts(fresh, set(node.get('domains') or []), mine_ips), domain,
                                     known, ent, log)
            log(f'панель: входов у ноды — {1 + len(known)}, новых хостов — {len(made)}')
            if ent.get('renewed') and not extras:  # Xray читает сертификат при запуске — новые имена увидит после перезапуска
                panel.restart_node(fresh, log)

    if extras and r is not None:
        stage('check')
        main_ib = next((i for i in (cur or {}).get('inbounds', []) if i['uuid'] in active_inbounds(pnode) and i.get('port')
                        and not i['tag'].startswith(EXTRA_PREFIXES)), None)
        # нода «только Hysteria2»: TCP-входа нет, живость видно по её UDP-порту
        main_ib = main_ib or next((i for i in (cur or {}).get('inbounds', []) if i['tag'].startswith(HY2_PREFIX)), None)
        port = int((main_ib or {}).get('port') or 443)
        raw = next((i for i in ((cur or {}).get('config') or {}).get('inbounds', []) if main_ib and i.get('tag') == main_ib['tag']), {})
        udp = bool(main_ib) and (is_hy2_inbound(main_ib) or is_hy2_inbound(raw))  # Hysteria2 слушает UDP
        problem = xray_problem(r, port, log, tries=check_tries, every=check_every, udp=udp)
        xh = xhttp_of((cur or {}).get('config'))
        if not problem and xh:
            problem = xray_problem(r, xh['port'], log, tries=max(3, check_tries // 2), every=check_every)
        if problem:  # Xray не поднялся с новым профилем — сразу возвращаем ноду, чтобы клиенты не остались без связи
            log(f'⚠️ {problem} — возвращаю ноду в профиль «{before["name"]}»')
            if before and cur and before['uuid'] != cur['uuid']:
                base = lambda t: _strip_extras('', [t])[1][0]  # noqa: E731
                back = {base(i['tag']): i['tag'] for i in before['inbounds']}
                with PANEL_LOCK:
                    panel.move_node(pnode, cur, before, {i['tag']: back[base(i['tag'])] for i in cur['inbounds']
                                                        if base(i['tag']) in back}, hosts, log, squads=False)
                    if xh and not xhttp_of(before.get('config')):
                        panel.xhttp_unpublish(cur, domain, ipv4(), cf, log)
                    if hy2_of(cur.get('config')) and not hy2_of(before.get('config')):
                        panel.hy2_unpublish(cur, domain, ipv4(), log)
            raise StepError(f'{problem}. Нода возвращена в профиль «{before["name"]}», клиенты снова подключаются. '
                            'Строки ошибок Xray — в журнале задачи')
    if extras:
        stage('check')
        for attempt in range(check_tries):
            time.sleep(check_every)
            st = panel.node_state('', uuid=node['node_uuid']) or {}
            if st.get('isConnected'):
                log('нода на связи с панелью ✓')
                return 'готово'
            log(f'жду, пока нода перезапустит Xray ({attempt + 1}/{check_tries})')
        raise StepError('после смены профиля нода не вышла на связь с панелью — посмотрите её в панели')
    return 'готово'


# ─────────────────────────────── Перепривязка IP (адрес в бане) ──

def is_ip(x: str) -> bool:
    import ipaddress
    try:
        ipaddress.ip_address(x)
        return True
    except ValueError:
        return False


def reip(node: dict, prof: dict, logfile, log: Callable[[str], None], stage: Callable[[str], None],
         check_tries: int = 30, check_every: int = 10, dns_timeout: int = 600) -> str:
    """Нода переехала на новый IP: A-записи её доменов в Cloudflare → новый IP, вход по SSH на новом IP,
    адрес ноды в панели — домен (или новый IP, если домена нет), хосты, где был старый IP, — на новый.
    node: node_uuid, old_ip, new_ip, domains, ssh_*. Старый IP в DNS меняем только там, где он и был."""
    old, new = node['old_ip'], node['new_ip']
    domains = [d for d in dict.fromkeys(node.get('domains') or []) if d and not is_ip(d)]
    panel = Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers'))
    pnode = panel.node_state('', uuid=node['node_uuid'])
    if not pnode:
        raise StepError('ноды больше нет в панели')
    with PANEL_LOCK:  # домены хостов ноды: кроме известных боту — те, что сейчас указывают на старый IP
        for h in panel.node_hosts(pnode, set(domains) | {old}, {old}):
            a = h.get('address') or ''
            if a and not is_ip(a) and a not in domains:
                domains.append(a)
    if not is_ip(pnode['address']) and pnode['address'] not in domains:
        domains.insert(0, pnode['address'])

    stage('dns')
    changed, clouds = [], []
    if domains:
        cf = Cloudflare(prof['cf_token']) if prof.get('cf_token') else None
        public = resolve_many(domains)  # домен не в Cloudflare бота: его поправили сами — смотрим публичный DNS
        for d in domains:
            try:
                if cf is None:
                    raise StepError('нет токена Cloudflare')
                recs = [r for r in cf.records(d) if r['type'] == 'A']
            except StepError as e:
                if new in public.get(d, set()):
                    log(f'{d}: в Cloudflare бота не нашёл ({e}), но домен уже ведёт на {new}')
                    changed.append(d)
                else:
                    log(f'{d}: пропускаю — {e}; поправьте запись домена на {new} сами')
                continue
            cdn = d.startswith(CDN_PREFIX) or bool(recs) and all(r.get('proxied') for r in recs)   # вход через CDN: облако обязано остаться
            if recs and all(r['content'] == new and (not cdn or r.get('proxied')) for r in recs):
                log(f'{d}: уже {new}')
                (clouds if cdn else changed).append(d)
                continue
            if recs and not any(r['content'] == old for r in recs) and d not in (node.get('domains') or []):
                log(f'{d}: указывает на {", ".join(r["content"] for r in recs)}, не на {old} — не трогаю')
                continue
            cf.upsert_a(d, new, log, proxied=cdn)
            (clouds if cdn else changed).append(d)   # имя за облаком отвечает адресами Cloudflare — ждать там нечего
        with _DNS_LOCK:
            for d in domains:
                _DNS.pop(d, None)   # старый адрес в кэше — уже неправда
        for d in changed:
            wait_dns(d, new, log, timeout=dns_timeout, cf=cf)
    changed += [d for d in clouds if not d.startswith(CDN_PREFIX)]
    if not changed:
        log('доменов этой ноды в Cloudflare не нашёл — адрес ноды в панели будет новым IP')

    stage('ssh')
    r = Remote({**node, 'ip': new}, logfile)
    wait_ssh(r, log, timeout=900)
    if prof.get('ipv6_guard', True):
        ipv6_guard(r, log)

    stage('panel')
    addr = pnode['address'] if (not is_ip(pnode['address']) and pnode['address'] in changed) else (changed[0] if changed else new)
    with PANEL_LOCK:
        if pnode['address'] != addr:
            panel.call('PATCH', '/api/nodes', {'uuid': pnode['uuid'], 'address': addr})
            log(f'панель: адрес ноды {pnode["address"]} → {addr}')
        else:
            log(f'панель: адрес ноды — {addr}, менять не нужно')
        for h in panel.call('GET', '/api/hosts'):
            if h.get('address') == old:
                panel.call('PATCH', '/api/hosts', {'uuid': h['uuid'], 'address': addr})
                log(f'панель: хост «{h.get("remark", "")}» {old} → {addr}')

    stage('check')
    for attempt in range(check_tries):
        st = panel.node_state('', uuid=pnode['uuid']) or {}
        if st.get('isConnected'):
            log('нода на связи с панелью ✓')
            return 'готово'
        log(f'жду подключения ноды ({attempt + 1}/{check_tries})')
        time.sleep(check_every)
    raise StepError('нода не вышла на связь с панелью на новом IP — проверьте её в панели')


# ─────────────────────────────── Сервер удалён в bcloud ──

def nodes_to_remove(all_nodes: list[dict], ip: str, domain: str, uuid: str = '', keep=()) -> list[dict]:
    """Какие ноды панели убирать. uuid известен — только эта нода. Иначе — по домену, а если по домену
    ничего нет — по IP, но не обе сразу: на том же IP бывает чужая нода, добавленная руками.
    keep — ноды, которые по адресу не трогаем никогда (входы мостов и т. п.)."""
    if uuid:
        return [n for n in all_nodes if n['uuid'] == uuid]
    keep = set(keep or ())
    cand = [n for n in all_nodes if n['uuid'] not in keep]
    by_dom = [n for n in cand if domain and n['address'] == domain]
    if by_dom:
        return by_dom
    by_ip = [n for n in cand if ip and n['address'] == ip]
    return by_ip if len(by_ip) == 1 else []  # несколько нод на одном IP — какая из них наша, по адресу не понять


def hosts_to_remove(all_hosts: list[dict], gone: list[dict], all_nodes: list[dict], ip: str, domain: str,
                    extra_ips=()) -> list[dict]:
    """Хосты удаляемых нод: привязанные к ним в панели или с их адресом (домен, cdn-домен, IP, дополнительные входы
    extra_ips). Без поиска по DNS и без хостов, которые относятся к оставшимся нодам (привязаны к ним или стоят на их адресе)."""
    gone_ids = {n['uuid'] for n in gone}
    stay = [n for n in all_nodes if n['uuid'] not in gone_ids]
    stay_ids, stay_addr = {n['uuid'] for n in stay}, {n['address'] for n in stay}
    # IP — только если нода сама записана по IP (или ноды уже нет и домена нет): хост на голом IP может быть
    # хостом чужой ноды, которая зарегистрирована в панели по своему домену на тот же сервер
    own = {n['address'] for n in gone} | ({domain} if domain else set()) | ({ip} if ip and not gone and not domain else set())
    own -= {''}
    own |= {CDN_PREFIX + a for a in own if not is_ip(a)}
    own |= {a for a in extra_ips or () if a and is_ip(a)}
    own -= stay_addr
    out = []
    for h in all_hosts:
        bound = set(h.get('nodes') or [])
        if bound & gone_ids or (h.get('address') in own and not bound & stay_ids):
            out.append(h)
    return out


NAME_RE = re.compile(r'(?<![\w.-])(?:[a-z0-9_](?:[a-z0-9_-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]', re.I)


def names_in(*data) -> set[str]:
    """Все доменные имена, которые встречаются в данных: по ним решаем, что имя ещё нужно."""
    return {x.lower() for d in data for x in NAME_RE.findall(json.dumps(d, ensure_ascii=False).replace('\\n', ' '))}


def spare_names(gone: list[dict], dropped: list[dict], nodes: list[dict], hosts: list[dict], domain: str, keep=()) -> set[str]:
    """Имена убранной ноды (её домен, адреса её хостов и их cdn-двойники), которых больше нет ни у оставшихся нод,
    ни у оставшихся хостов. keep — имена, которые вот-вот понадобятся (нода встаёт заново с тем же доменом)."""
    own = {domain} | {n.get('address') or '' for n in gone} | {h.get('address') or '' for h in dropped}
    own = {a.strip().lower() for a in own if a and not is_ip(a) and '.' in a}
    own |= {CDN_PREFIX + a for a in own if not a.startswith(CDN_PREFIX)}
    return own - names_in(nodes, hosts) - {k.lower() for k in keep if k}


def remove_node(prof: dict, ip: str, domain: str, log: Callable[[str], None], uuid: str = '', keep=(),
                extra_ips=(), keep_names=(), dns_ips=()) -> dict:
    """Сервер удалён (в Bobr Cloud или истёк): нода и её хосты — из панели, A-запись домена — из Cloudflare.
    Профиль, шаблоны и общие хосты-балансировщики остаются: ими пользуются другие ноды.
    uuid — нода в панели, если бот её знает (так убирается ровно она); keep — UUID нод, которые не трогать."""
    panel = Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers'))
    removed = {'nodes': 0, 'hosts': 0, 'dns': 0}
    entry_dns: set[tuple[str, str]] = set()
    with PANEL_LOCK:
        all_nodes = panel.call('GET', '/api/nodes')
        nodes = nodes_to_remove(all_nodes, ip, domain, uuid, keep)
        if not uuid and not nodes and ip and sum(1 for n in all_nodes if n['address'] == ip) > 1:
            log(f'панель: на {ip} несколько нод — какую убрать, по адресу не понять; ничего не трогаю')
        all_hosts = panel.call('GET', '/api/hosts')
        hosts = {h['uuid']: h for h in hosts_to_remove(all_hosts, nodes, all_nodes, ip, domain, extra_ips if nodes else ())}
        dropped = []
        btpl = panel.balancer_templates()
        for h in hosts.values():
            if h.get('xrayJsonTemplateUuid') in btpl:  # хост-балансировщик страны общий — оставляем
                log(f'панель: хост-балансировщик «{h.get("remark", "")}» оставлен (общий для страны)')
                continue
            panel.call('DELETE', f'/api/hosts/{h["uuid"]}')
            removed['hosts'] += 1
            dropped.append(h)
            log(f'панель: хост «{h.get("remark", "")}» удалён')
            if h.get('address') in set(extra_ips or ()) and h.get('sni') and h['sni'] not in (domain, ''):
                entry_dns.add((h['sni'], h['address']))  # свой домен входа — убрать и его A-запись
        for n in nodes:
            panel.call('DELETE', f'/api/nodes/{n["uuid"]}')
            removed['nodes'] += 1
            log(f'панель: нода «{n["name"]}» удалена')
    gone_ids, drop_ids = {n['uuid'] for n in nodes}, {h['uuid'] for h in dropped}
    names = spare_names(nodes, dropped, [n for n in all_nodes if n['uuid'] not in gone_ids],
                        [h for h in all_hosts if h['uuid'] not in drop_ids and h.get('xrayJsonTemplateUuid') not in btpl], domain, keep_names)
    for name in sorted(names) if prof.get('cf_token') and (nodes or domain) else ():
        try:
            removed['dns'] += Cloudflare(prof['cf_token']).drop_name(name, {ip, *(dns_ips or ()), *(extra_ips or ())} - {''}, log)
        except StepError as e:
            log(f'Cloudflare: {e}')
    for name, eip in sorted(entry_dns) if prof.get('cf_token') else ():
        try:
            removed['dns'] += Cloudflare(prof['cf_token']).delete_a(name, eip, log)
        except StepError as e:
            log(f'Cloudflare: {e}')
    return removed


# ─────────────────────────────── Перенос хостов между панелями ──

BUNDLE_KIND = 'bobr-nodes/hosts'
HOST_FIELDS = ['remark', 'address', 'port', 'path', 'sni', 'host', 'alpn', 'fingerprint', 'isDisabled', 'securityLayer',
               'xhttpExtraParams', 'muxParams', 'sockoptParams', 'finalMask', 'serverDescription', 'tags', 'isHidden',
               'overrideSniFromAddress', 'keepSniBlank', 'pinnedPeerCertSha256', 'verifyPeerCertByName', 'vlessRouteId',
               'shuffleHost', 'mihomoX25519', 'mihomoIpVersion', 'excludeFromSubscriptionTypes', 'mapper']


def export_hosts(panel: 'Panel', uuids: list[str]) -> dict:
    """Набор для переноса: хосты со всеми полями + их профили (конфиг Xray) и Xray JSON-шаблоны.
    Ссылки внутри — по именам и тегам, а не UUID: в другой панели UUID свои."""
    hosts = {h['uuid']: h for h in panel.call('GET', '/api/hosts')}
    profiles = {p['uuid']: p for p in panel.call('GET', '/api/config-profiles')['configProfiles']}
    tpls = {t['uuid']: t for t in panel.templates()}
    out = {'kind': BUNDLE_KIND, 'version': 1, 'profiles': [], 'templates': [], 'hosts': []}
    seen_p, seen_t = set(), set()
    for u in uuids:
        h = hosts.get(u)
        if not h:
            raise StepError('хоста больше нет в панели — обновите список')
        ib = h.get('inbound') or {}
        prof = profiles.get(ib.get('configProfileUuid'))
        inbound = next((i for i in (prof or {}).get('inbounds', []) if i['uuid'] == ib.get('configProfileInboundUuid')), None)
        if not prof or not inbound:
            raise StepError(f'у хоста «{h.get("remark", "")}» нет профиля или inbound')
        if prof['uuid'] not in seen_p:
            seen_p.add(prof['uuid'])
            out['profiles'].append({'name': prof['name'], 'config': prof.get('config') or {}})
        tpl = tpls.get(h.get('xrayJsonTemplateUuid')) if h.get('xrayJsonTemplateUuid') else None
        if tpl and tpl['uuid'] not in seen_t:
            seen_t.add(tpl['uuid'])
            out['templates'].append({'name': tpl['name'], 'templateType': tpl.get('templateType') or 'XRAY_JSON',
                                     'templateJson': tpl.get('templateJson')})
        item = {k: h[k] for k in HOST_FIELDS if h.get(k) is not None}
        item.update({'profile': prof['name'], 'inbound': inbound['tag'], 'template': tpl['name'] if tpl else None})
        out['hosts'].append(item)
    return out


def _safe_name(name: str, limit: int) -> str:
    return (re.sub(r'[^A-Za-z0-9_\s-]', '-', str(name or '')).strip() or 'Imported')[:limit]


def check_bundle(b) -> dict:
    if isinstance(b, str):
        try:
            b = json.loads(b)
        except ValueError as e:
            raise StepError(f'это не JSON: {e}') from None
    if not isinstance(b, dict) or b.get('kind') != BUNDLE_KIND:
        raise StepError('это не набор хостов BobrNet (нет "kind": "bobr-nodes/hosts")')
    hosts, profiles, tpls = b.get('hosts') or [], b.get('profiles') or [], b.get('templates') or []
    if not isinstance(hosts, list) or not 1 <= len(hosts) + len(tpls) <= 300:
        raise StepError('в наборе нет хостов и шаблонов (или их слишком много)')
    pnames = {p.get('name') for p in profiles if isinstance(p, dict)}
    tnames = {t.get('name') for t in tpls if isinstance(t, dict)}
    for t in tpls:  # всё проверяем до того, как что-то менять в панели
        if not isinstance(t, dict) or not t.get('name') or (t.get('templateType') or 'XRAY_JSON') != 'XRAY_JSON' \
                or not isinstance(t.get('templateJson'), dict):
            raise StepError(f'шаблон «{(t or {}).get("name", "?")}»: нужен Xray JSON-шаблон с содержимым')
    for p in profiles:
        if not isinstance(p, dict) or not p.get('name') or not isinstance(p.get('config'), dict):
            raise StepError('в наборе профиль без имени или конфига')
    for h in hosts:
        if not isinstance(h, dict) or h.get('profile') not in pnames or not h.get('inbound') or not h.get('remark'):
            raise StepError('в наборе хост без профиля, inbound или названия')
        prof = next(p for p in profiles if p['name'] == h['profile'])
        if h['inbound'] not in [i.get('tag') for i in prof['config'].get('inbounds', [])]:
            raise StepError(f'хост «{h["remark"]}»: в профиле «{prof["name"]}» нет inbound {h["inbound"]}')
        if h.get('template') and h['template'] not in tnames:
            raise StepError(f'шаблона «{h["template"]}» нет в наборе')
    return b


def import_bundle(panel: 'Panel', bundle, squads: list[str], template_mode: str, log) -> dict:
    """Создаёт в панели хосты из набора. Профили: одноимённый с тем же конфигом — берём его, иначе — копия с новыми
    тегами inbound (теги в панели уникальны). Шаблоны: одноимённый — обновить (template_mode='update') или копия.
    Хост с тем же названием, адресом и портом — обновляется, а не дублируется. inbound'ы — в выбранные сквады."""
    b = check_bundle(bundle)
    res = {'profiles': 0, 'templates': 0, 'created': 0, 'updated': 0}
    profiles = panel.call('GET', '/api/config-profiles')['configProfiles']
    taken = {i['tag'] for p in profiles for i in p['inbounds']}
    pmap: dict[str, tuple[dict, dict]] = {}   # имя в наборе → (профиль в панели, тег из набора → тег в панели)
    for p in b.get('profiles') or []:
        if not any(h['profile'] == p['name'] for h in b['hosts']):
            continue
        cfg = p.get('config') or {}
        tags = [i.get('tag') for i in cfg.get('inbounds', []) if i.get('tag')]
        same = next((x for x in profiles if x['name'] == p['name'] and (x.get('config') or {}) == cfg), None)
        if same:
            pmap[p['name']] = (same, {t: t for t in tags})
            log(f'профиль «{p["name"]}» уже есть такой же — использую его')
            continue
        tmap = {}
        for t in tags:
            new, n = t, 1
            while new in taken:
                n += 1
                new = f'{t}-{n}'
            tmap[t] = new
            taken.add(new)
        for old, new in tmap.items():
            if old != new:
                cfg = retag(cfg, old, new)
        names = {x['name'] for x in profiles}
        name, n = _safe_name(p['name'], 29), 1
        while name in names:
            n += 1
            name = f'{_safe_name(p["name"], 26)} {n}'
        created = panel.call('POST', '/api/config-profiles', {'name': name, 'config': cfg})
        profiles.append(created)
        pmap[p['name']] = (created, tmap)
        res['profiles'] += 1
        log(f'профиль «{name}» создан' + (f' (теги: {", ".join(f"{a}→{c}" for a, c in tmap.items() if a != c)})'
                                          if any(a != c for a, c in tmap.items()) else ''))
    tpls = panel.templates()
    tmap_t: dict[str, str] = {}
    for t in b.get('templates') or []:
        if (t.get('templateType') or 'XRAY_JSON') != 'XRAY_JSON' or not isinstance(t.get('templateJson'), dict):
            raise StepError(f'шаблон «{t.get("name")}»: переносятся только Xray JSON-шаблоны')
        cur = next((x for x in tpls if x['name'] == t['name'] and x.get('templateType') == 'XRAY_JSON'), None)
        if cur and (cur.get('templateJson') == t['templateJson'] or template_mode == 'update'):
            if cur.get('templateJson') != t['templateJson']:
                panel.call('PATCH', '/api/subscription-templates', {'uuid': cur['uuid'], 'templateJson': t['templateJson']})
                log(f'шаблон «{cur["name"]}» обновлён')
            else:
                log(f'шаблон «{cur["name"]}» уже такой же')
            tmap_t[t['name']] = cur['uuid']
            continue
        names = {x['name'] for x in tpls}
        name, n = _safe_name(t['name'], 250), 1
        while name in names:
            n += 1
            name = f'{_safe_name(t["name"], 240)} {n}'
        new = panel.call('POST', '/api/subscription-templates', {'name': name, 'templateType': 'XRAY_JSON'})
        new = panel.call('PATCH', '/api/subscription-templates', {'uuid': new['uuid'], 'templateJson': t['templateJson']})
        tpls.append(new)
        tmap_t[t['name']] = new['uuid']
        res['templates'] += 1
        log(f'шаблон «{name}» создан')
    existing = panel.call('GET', '/api/hosts')
    used_inbounds = set()
    for h in b['hosts']:
        prof, tagmap = pmap[h['profile']]
        tag = tagmap.get(h['inbound'], h['inbound'])
        ib = next((i for i in prof['inbounds'] if i['tag'] == tag), None)
        if not ib:
            raise StepError(f'в профиле «{prof["name"]}» нет inbound {tag}')
        used_inbounds.add(ib['uuid'])
        body = {k: h[k] for k in HOST_FIELDS if h.get(k) is not None}
        body['inbound'] = {'configProfileUuid': prof['uuid'], 'configProfileInboundUuid': ib['uuid']}
        if h.get('template') and tmap_t.get(h['template']):
            body['xrayJsonTemplateUuid'] = tmap_t[h['template']]
        else:  # у переносимого хоста шаблона нет — свой шаблон у совпавшего хоста (например, из подписки продавца) не стираем
            body.pop('xrayJsonTemplateUuid', None)
        same = next((x for x in existing if x.get('remark') == h['remark'] and x.get('address') == h.get('address')
                     and x.get('port') == h.get('port')), None)
        if same:
            panel.call('PATCH', '/api/hosts', {'uuid': same['uuid'], **body})
            res['updated'] += 1
            log(f'хост «{h["remark"]}» обновлён')
        else:
            panel.call('POST', '/api/hosts', body)
            res['created'] += 1
            log(f'хост «{h["remark"]}» создан')
    for sq in squads:
        cur = panel.call('GET', f'/api/internal-squads/{sq}')
        ids = [i['uuid'] for i in cur.get('inbounds', [])]
        add = [u for u in used_inbounds if u not in ids]
        if add:
            panel.call('PATCH', '/api/internal-squads', {'uuid': sq, 'inbounds': ids + add})
            log(f'inbound добавлен в сквад «{cur.get("name", sq)}»')
    return res


def template_bundle(name: str, raw) -> dict:
    """Просто Xray JSON (присланный роутинг) → набор из одного шаблона, без хостов."""
    try:
        tj = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError as e:
        raise StepError(f'это не JSON: {e}') from None
    if not isinstance(tj, dict):
        raise StepError('шаблон Xray JSON — это объект { … }')
    if not name or not name.strip():
        raise StepError('укажите имя шаблона')
    return {'kind': BUNDLE_KIND, 'version': 1, 'profiles': [], 'hosts': [],
            'templates': [{'name': name.strip(), 'templateType': 'XRAY_JSON', 'templateJson': tj}]}


from . import plugins  # noqa: E402 — plugins импортирует engine
