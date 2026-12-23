"""Клиент публичного API LuxHost (https://api.luxhost.net/public/api): серверы, срок аренды, продление, покупка.

Ключ — администратора бота. Платные запросы (покупка, продление) у LuxHost не идемпотентны: повтор спишет деньги ещё раз,
поэтому их не повторяем никогда, а после обрыва связи смотрим, что получилось на самом деле.
Ответы содержат пароли серверов: наружу (в интерфейс, журнал) отдаём только то, что собирает view().
"""
from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path

import httpx

from . import engine

BASE = 'https://api.luxhost.net/public/api'
CABINET = 'https://app.luxhost.net'
PAGE = 100
PRE = 'lux-'           # id сервера LuxHost в интерфейсе: у Bobr Cloud они числовые
SIGN = {'RUB': '₽', 'USD': '$', 'EUR': '€'}
OS_ORDER = ('ubuntu-24', 'ubuntu-22', 'debian-12', 'ubuntu-20', 'debian-11')
_CODES = {v.lower(): k for k, v in json.loads((Path(__file__).parent / 'countries_en.json').read_text(encoding='utf-8')).items()}
_CODES.update({'usa': 'us', 'united states of america': 'us', 'uk': 'gb', 'england': 'gb', 'great britain': 'gb', 'czech republic': 'cz',
               'the netherlands': 'nl', 'holland': 'nl', 'turkey': 'tr', 'russian federation': 'ru', 'hong kong': 'hk', 'uae': 'ae'})


class LuxError(Exception):
    """Понятная человеку ошибка. sent — запрос мог дойти, ответа нет: платное могло выполниться."""

    def __init__(self, msg: str, status: int | None = None, sent: bool = False):
        super().__init__(msg)
        self.status, self.sent = status, sent


def money(minor, currency: str) -> str:
    """Сумма в копейках или центах → «299 ₽», «24.99 $»."""
    v = int(minor or 0)
    return (f'{v // 100}' if v % 100 == 0 else f'{v / 100:.2f}') + ' ' + SIGN.get(currency or '', currency or '')


def code_of(country: str) -> str:
    c = str(country or '').strip().lower()
    return c if len(c) == 2 and c.isalpha() else _CODES.get(c, '')


def ips_of(s: dict) -> list[str]:
    """Адреса сервера: список ipv4 и адрес из доступа по SSH — список у хостера бывает пустым."""
    raw = s.get('ipv4') or []
    raw = raw if isinstance(raw, list) else [raw]
    out = [str((x.get('ipAddress') or x.get('ip') or x.get('address') or '') if isinstance(x, dict) else x) for x in raw]
    out.append(str((s.get('credentials') or {}).get('host') or ''))
    return list(dict.fromkeys(ip for ip in (x.strip().split('/')[0] for x in out) if engine.is_ip(ip)))


def _exp(s: dict) -> dt.datetime | None:
    try:
        d = dt.datetime.fromisoformat(str(s.get('expiresAt') or '').replace('Z', '+00:00'))
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def specs(conf) -> str:
    """Состав тарифа строкой: «CPU 2 · RAM 4 GB»."""
    out = []
    for c in conf or []:
        lo, hi = c.get('min'), c.get('max')
        n = '' if lo is None and hi is None else f' {lo if lo is not None else hi}' + (f'–{hi}' if None not in (lo, hi) and lo != hi else '')
        out.append(f'{c.get("component") or ""}{n}' + (f' ({c["type"]})' if c.get('type') else ''))
    return ' · '.join(x for x in out if x)[:160]


def view(s: dict, now: float | None = None) -> dict:
    """Сервер для интерфейса — без пароля и прочего доступа."""
    exp, p, loc = _exp(s), s.get('price') or {}, (s.get('server') or {}).get('location') or {}
    ips = ips_of(s)
    return {'id': PRE + str(s.get('id')), 'src': 'lux', 'name': str(s.get('name') or '')[:80], 'ip': ips[0] if ips else '', 'ips': ips,
            'country': code_of(loc.get('country')), 'place': ', '.join(x for x in (loc.get('country'), loc.get('city')) if x),
            'price': int(p.get('price') or 0), 'currency': p.get('currency') or '', 'price_kop': 0,
            'price_text': money(p.get('price'), p.get('currency')) if p.get('price') else '',
            'period': f'{p.get("period") or 1} {p.get("unit") or "month"}', 'auto_renew': bool(s.get('isAutoprolong')),
            'expires_at': s.get('expiresAt'), 'status': str(s.get('status') or ''), 'running': s.get('isRunning'),
            'days_left': round((exp.timestamp() - (now or time.time())) / 86400, 1) if exp else None}


def access(s: dict) -> dict:
    """Доступ по SSH: {ip, user, port, password}. LuxError — сервер ещё не готов."""
    c, ips = s.get('credentials') or {}, ips_of(s)
    if not ips or not c.get('password'):
        raise LuxError('LuxHost ещё готовит сервер: нет IP или пароля')
    port = str(c.get('port') or '22')
    return {'ip': c['host'] if c.get('host') in ips else ips[0], 'user': c.get('username') or 'root',
            'port': int(port) if port.isdigit() else 22, 'password': c['password']}


def best_os(oses) -> dict | None:
    """Система для ноды: свежая Ubuntu, потом Debian; None — подходящей нет."""
    for want in OS_ORDER:
        for o in oses or []:
            if str(o.get('slug') or '').lower().replace('_', '-').replace('.', '-').startswith(want):
                return {'slug': o['slug'], 'name': o.get('name') or o['slug']}
    return None


def products(raw) -> list[dict]:
    """Тарифы, на которые встанет нода: по одной строке на срок оплаты, дешёвые сначала."""
    out = []
    for g in raw or []:
        for s in g.get('servers') or []:
            osx, loc = best_os(s.get('supportedOs')), s.get('location') or {}
            if not osx or not s.get('id'):
                continue
            for p in s.get('prices') or []:
                if p.get('price') and p.get('unit'):
                    out.append({'id': str(s['id']), 'type': g.get('type') or '', 'name': str(s.get('name') or '')[:80], 'os': osx,
                                'country': code_of(loc.get('country')), 'place': ', '.join(x for x in (loc.get('country'), loc.get('city')) if x),
                                'specs': specs(s.get('configuration')), 'term': int(p.get('period') or 1), 'unit': p['unit'],
                                'price': int(p['price']), 'currency': p.get('currency') or '', 'price_text': money(p['price'], p.get('currency'))})
    return sorted(out, key=lambda x: (x['place'], x['price']))


class Lux:
    def __init__(self, key: str, transport=None):
        if not key:
            raise LuxError('LuxHost не подключён: задайте ключ API в «Подключениях»')
        self.h = {'Authorization': f'Bearer {key}', 'Accept': 'application/json'}
        self.transport = transport

    async def _call(self, method: str, path: str, timeout: float = 30, **kw):
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10), transport=self.transport) as c:
                r = await c.request(method, BASE + path, headers=self.h, **kw)
        except httpx.HTTPError as e:
            sent = method != 'GET' and not isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout))
            raise LuxError('LuxHost не отвечает', sent=sent) from None
        try:
            data = r.json()
        except ValueError:
            data = None
        if r.status_code >= 300:
            msg = data.get('message') if isinstance(data, dict) else ''
            msg = '; '.join(map(str, msg)) if isinstance(msg, list) else str(msg or '')
            hint = {401: 'ключ не подошёл или запрос с этого IP запрещён в кабинете LuxHost', 402: 'на балансе LuxHost не хватает денег',
                    404: 'сервера нет в LuxHost', 409: 'не хватает денег или действие сейчас невозможно',
                    429: 'слишком частые запросы, попробуйте позже'}.get(r.status_code, '')
            raise LuxError(f'LuxHost: {hint or msg[:200] or "ошибка " + str(r.status_code)}', r.status_code,
                           sent=method != 'GET' and r.status_code >= 500)
        if data is None:
            raise LuxError('LuxHost ответил не JSON', r.status_code, sent=method != 'GET')
        return data

    async def balance(self) -> dict:
        d = await self._call('GET', '/accounts/balance')
        return {'minor': int(d.get('balance') or 0), 'currency': d.get('currency') or '', 'text': money(d.get('balance'), d.get('currency'))}

    async def servers(self) -> list[dict]:
        out, off = [], 0
        while off < 2000:
            d = await self._call('GET', '/servers/list', params={'offset': off, 'limit': PAGE, 'sort_by': 'createdAt', 'sort_direction': 'desc'})
            part = [s for s in d.get('servers') or [] if isinstance(s, dict) and s.get('id')]
            out += part
            off += len(d.get('servers') or [])
            if not part or off >= int(d.get('total') or 0):
                break
        return out

    async def server(self, sid: str) -> dict:
        return await self._call('GET', f'/servers/{sid}')

    async def products(self) -> list[dict]:
        return products(await self._call('GET', '/servers/products'))

    async def renew(self, sid: str) -> dict:
        """Продлить на период тарифа. Связь оборвалась — сверяем срок, а не платим второй раз."""
        was = await self.server(sid)
        try:
            return await self._call('POST', f'/servers/{sid}/prolong', timeout=130)
        except LuxError as e:
            if not e.sent:
                raise
            try:
                cur = await self.server(sid)
            except LuxError:
                cur = {}
            a, b = _exp(was), _exp(cur)
            if a and b and b > a:
                return cur
            raise LuxError('LuxHost не подтвердил продление. Деньги могли списаться: проверьте срок и баланс в кабинете, прежде чем повторять') from None

    async def set_autorenew(self, sid: str, value: bool) -> bool:
        """У LuxHost это переключатель без значения: сначала смотрим, что стоит сейчас."""
        if bool((await self.server(sid)).get('isAutoprolong')) != bool(value):
            await self._call('POST', f'/servers/{sid}/autoprolongation/toggle')
            if bool((await self.server(sid)).get('isAutoprolong')) != bool(value):
                raise LuxError('LuxHost не переключил автопродление — попробуйте в его кабинете')
        return bool(value)

    async def buy(self, p: dict, name: str, auto: bool) -> dict:
        """Купить один сервер по тарифу p (из products). Имя уникальное: по нему найдём сервер, если ответ потеряется."""
        r = await self._call('POST', '/servers/purchase', timeout=130, json={
            'id': p['id'], 'quantity': 1, 'term': p['term'], 'unit': p['unit'], 'name': name, 'os': p['os']['slug'], 'totalIps': 1,
            'isBackup': False, 'isAntiddos': False, 'isAutoProlongation': bool(auto)})
        got = r[0] if isinstance(r, list) and r else r if isinstance(r, dict) else {}
        return got


def risk(x: dict, bal: dict | None, need: dict[str, int]) -> str:
    """Почему сервер скоро отключат; '' — всё в порядке. need — сколько нужно на ближайшие продления по валютам."""
    if x['days_left'] is not None and x['days_left'] <= 0:
        return 'срок аренды вышел'
    if x['status'] and x['status'].lower() not in ('active', 'running', 'pending', 'creating', 'installing'):
        return f'сервер не активен в LuxHost ({x["status"]})'
    if x['days_left'] is None or x['days_left'] > 3:
        return ''
    if not x['auto_renew']:
        return 'автопродление выключено'
    if bal and bal['currency'] == x['currency'] and bal['minor'] < need.get(x['currency'], 0):
        return f'на балансе LuxHost {bal["text"]}, на продление нужно {money(need[x["currency"]], x["currency"])}'
    return ''


def link(servers: list[dict], nodes: list[dict], dns: dict[str, set[str]], bal: dict | None, now: float | None = None) -> list[dict]:
    """Серверы LuxHost, на которых стоят ноды группы (по IP): с адресом ноды и риском."""
    by = {}
    for n in nodes:
        a = n.get('address') or ''
        for ip in {a} | set(dns.get(a) or ()):
            by.setdefault(ip, []).append(n)
    out = []
    for s in servers:
        x = view(s, now)
        on = [n for ip in x['ips'] for n in by.get(ip, ())]
        if on:
            n = on[0]
            out.append({**x, 'addrs': sorted({m.get('address') or '' for m in on}), 'domain': n.get('address') or '', 'node': n.get('name') or '', 'flag': ''})
    need: dict[str, int] = {}
    for x in out:
        if x['auto_renew'] and x['days_left'] is not None and x['days_left'] <= 3:
            need[x['currency']] = need.get(x['currency'], 0) + x['price']
    for x in out:
        x['risk'] = risk(x, bal, need)
    return sorted(out, key=lambda x: (x['days_left'] is None, x['days_left'] or 0))
