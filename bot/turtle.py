"""Клиент API TurtleGuard (https://turtleguard.cloud/docs/api). Наружу — тот же вид, что у LuxHost: ответы приводим к его
полям, поэтому аренда, причина падения, продление, питание и покупка работают одинаково для обоих хостеров.

Платные запросы идемпотентны: повтор заказа с тем же idempotency_key и продления с тем же token денег не спишет.
"""
from __future__ import annotations

import asyncio
import secrets
import time

from .luxhost import Lux, LuxError, _exp, access, best_os, ips_of, money

STATUS = {'suspended': 'unpaid', 'error': 'failed'}
HINTS = {
    'auth.invalid_token': 'токен не подошёл, отозван или истёк',
    'auth.scope': 'токену не хватает прав — создайте новый с правом «Управление VPS»',
    'auth.email_not_confirmed': 'подтвердите почту аккаунта в кабинете TurtleGuard',
    'billing.insufficient_funds': 'на балансе TurtleGuard не хватает денег',
    'cloud.suspended': 'сервер приостановлен за неоплату — сначала продлите его',
    'cloud.abuse_stopped': 'хостер остановил сервер из-за жалобы — напишите в его поддержку',
    'cloud.vm_busy': 'сервер занят другой операцией, повторите через пару минут',
    'cloud.setting_up': 'сервер ещё настраивается после создания, повторите через 3 минуты',
    'cloud.no_capacity': 'в этой стране сейчас нет мест',
    'cloud.ip_pool_empty': 'в этой стране сейчас нет свободных адресов',
    'cloud.renew_duplicate': 'этот сервер продлевали только что — проверьте срок',
    'cloud.image_unavailable': 'эта система сейчас недоступна',
    'cloud.image_too_big': 'на диск этого тарифа система не помещается',
    'rate_limited': 'слишком частые запросы, попробуйте через минуту',
}
_places: dict = {}  # код страны → (страна, город): из открытого списка тарифов, на сутки
_places_at = [0.0]


def rows(d, *names) -> list[dict]:
    """Список из ответа: сам список или поле с одним из имён. Незнакомый ответ — ошибка, а не «серверов нет»."""
    if isinstance(d, dict):
        key = next((n for n in (*names, 'items', 'data') if n in d), None)
        if key is None:
            raise LuxError('TurtleGuard ответил непонятно: в ответе нет списка')
        d = d[key] or []
    if not isinstance(d, list):
        raise LuxError('TurtleGuard ответил непонятно: в ответе нет списка')
    return [x for x in d if isinstance(x, dict)]


def num(v) -> int | None:
    if isinstance(v, dict):
        v = v.get('price_monthly', v.get('price'))
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None


def norm(d: dict) -> dict:
    """Сервер TurtleGuard в полях LuxHost."""
    s = {**d, **d['vm']} if isinstance(d.get('vm'), dict) else d
    st = str(s.get('status') or '').lower()
    reg = s.get('region') or s.get('country_code') or s.get('country') or ''
    reg = str((reg.get('code') if isinstance(reg, dict) else reg) or '').lower()
    land, city = _places.get(reg, (reg.upper(), ''))
    ip = str(s.get('public_ipv4') or s.get('ip') or '')
    return {'_h': Turtle.PRE, 'id': str(s.get('id') or ''), 'name': s.get('display_name') or s.get('hostname') or '', 'hostname': s.get('hostname') or '',
            'status': STATUS.get(st, st), 'isRunning': True if st == 'running' else False if st in ('stopped', 'suspended') else None,
            'ipv4': [ip] if ip else [], 'credentials': {'host': ip.split('/')[0], 'username': 'root', 'port': '22', 'password': d.get('root_password') or s.get('root_password') or ''},
            'expiresAt': s.get('expires_at'), 'isAutoprolong': bool(s.get('auto_renew')),
            'price': {'price': num(s.get('price_monthly')) or 0, 'currency': str(s.get('currency') or ''), 'period': 1, 'unit': 'month'},
            'server': {'location': {'code': reg, 'country': land, 'city': city}}}


def products(d: dict, images: list[dict]) -> list[dict]:
    """Тарифы по странам. Цену или валюту не поняли — тариф не показываем: вслепую не покупаем."""
    osx = best_os([{'slug': x.get('os_key'), 'name': x.get('name')} for x in images if x.get('os_key') and x.get('is_active') is not False])
    out = []
    for c in rows(d, 'countries') if osx else []:
        code = str(c.get('code') or '')
        if not code or c.get('available') is not True or c.get('in_stock') is False:
            continue
        for p in rows(d, 'plans'):
            own = (p.get('country_prices') or {}).get(code) if isinstance(p.get('country_prices'), dict) else None
            price = num(p.get('price_monthly')) if own is None else num(own)
            cur = str((own.get('currency') if isinstance(own, dict) else '') or p.get('currency') or d.get('currency') or '')
            if not p.get('id') or not price or not cur or p.get('is_active') is False:
                continue
            g = lambda *k: next((p[x] for x in k if p.get(x)), None)  # noqa: E731, B023
            specs = [('CPU', g('cpu', 'cores', 'vcpu'), ''), ('RAM', g('ram_gb'), ' ГБ'), ('диск', g('disk_gb'), ' ГБ')]
            text = ' · '.join(f'{a} {v}{u}' for a, v, u in specs if v)
            if 'traffic_gb' in p:
                text += ' · трафик ' + ('без лимита' if p['traffic_gb'] is None else f'{p["traffic_gb"]} ГБ')
            out.append({'id': f'{p["id"]}:{code}', 'plan': p['id'], 'region': code, 'type': '', 'name': str(p.get('name') or 'VPS')[:80], 'os': osx,
                        'country': code if len(code) == 2 else '', 'place': ', '.join(x for x in (c.get('country'), c.get('city')) if x) or code.upper(),
                        'specs': text.strip(' ·'), 'term': 1, 'unit': 'month', 'price': price, 'currency': cur, 'price_text': money(price, cur)})
    return sorted(out, key=lambda x: (x['place'], x['price']))


class Turtle(Lux):
    PRE, NAME, CABINET, KEY = 'tg-', 'TurtleGuard', 'https://turtleguard.cloud/panel', 'turtle_key'
    BASE = 'https://turtleguard.cloud/api/v1'
    HUNG = 'reset'   # обычная перезагрузка идёт через систему, а зависшая система её не выполнит

    def why(self, status: int, data) -> str:
        e = data.get('error') if isinstance(data, dict) else None
        e = e if isinstance(e, dict) else {}
        code = str(e.get('code') or '')
        by = {401: HINTS['auth.invalid_token'], 402: HINTS['billing.insufficient_funds'], 404: 'сервера нет в TurtleGuard', 429: HINTS['rate_limited']}
        return HINTS.get(code) or by.get(status) or str(e.get('message') or '')[:200] or code

    async def balance(self) -> dict:
        d = await self._call('GET', '/billing/balance')
        if not isinstance(d.get('balance'), int):
            raise LuxError('TurtleGuard: не понял ответ о балансе')
        return {'minor': d['balance'], 'currency': d.get('currency') or '', 'text': money(d['balance'], d.get('currency'))}

    async def _plans(self) -> dict:
        d = await self._call('GET', '/cloud/plans')
        _places.update({str(c.get('code')).lower(): (c.get('country') or '', c.get('city') or '') for c in rows(d, 'countries') if c.get('code')})
        _places_at[0] = time.time()
        return d

    async def servers(self) -> list[dict]:
        if time.time() - _places_at[0] > 86400:
            _places_at[0] = time.time()
            try:
                await self._plans()
            except LuxError:   # без названий стран обойдёмся
                pass
        return [x for x in map(norm, rows(await self._call('GET', '/cloud/vms'), 'vms', 'servers')) if x['id']]

    async def server(self, sid: str) -> dict:
        x = norm(await self._call('GET', f'/cloud/vms/{sid}'))
        return {**x, 'id': x['id'] or sid}

    async def products(self) -> list[dict]:
        d, im = await asyncio.gather(self._plans(), self._call('GET', '/cloud/cloud-images'))
        return products(d, rows(im, 'images'))

    async def _paid(self, path: str, body: dict) -> dict:
        """Платный запрос: ответ потерялся — повторяем с тем же ключом, второй раз не спишется."""
        for i in range(3):
            try:
                return await self._call('POST', path, timeout=60, json=body)
            except LuxError as e:
                if not e.sent or i == 2:
                    raise
            await asyncio.sleep(self.PAUSE)

    PAUSE = 4

    async def renew(self, sid: str) -> dict:
        was = await self.server(sid)
        try:
            r = await self._paid(f'/cloud/vms/{sid}/renew', {'token': 'bn-' + secrets.token_hex(12)})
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
            raise LuxError('TurtleGuard не подтвердил продление. Проверьте срок и баланс в кабинете, прежде чем повторять') from None
        return {**was, 'expiresAt': r.get('expires_at') or ''}

    async def set_autorenew(self, sid: str, value: bool) -> bool:
        await self._call('PATCH', f'/cloud/vms/{sid}/auto-renew', json={'on': bool(value)})
        return bool(value)

    async def power(self, sid: str, what: str) -> dict:
        do = {'restart': 'reboot', 'start': 'start', 'stop': 'shutdown', 'reset': 'reset'}[what]
        return await self._call('POST', f'/cloud/vms/{sid}/{do}', timeout=130)

    async def rename(self, sid: str, name: str) -> dict:
        return await self._call('PATCH', f'/cloud/vms/{sid}/profile', json={'name': name[:64]})

    async def cpu(self, sid: str) -> float | None:
        return None   # в документации не сказано, доли это или проценты, — не показываем

    async def reinstall(self, sid: str) -> dict:
        o = best_os([{'slug': x.get('os_key'), 'name': x.get('name')} for x in rows(await self._call('GET', '/cloud/cloud-images'), 'images') if x.get('is_active') is not False])
        if not o:
            raise LuxError('TurtleGuard не предлагает ни Ubuntu, ни Debian')
        return await self._call('POST', f'/cloud/vms/{sid}/reinstall', timeout=130, json={'os_key': o['slug'], 'root_password': new_password()})

    async def set_password(self, sid: str) -> dict:
        s, pw = await self.server(sid), new_password()
        if not ips_of(s):
            raise LuxError('TurtleGuard: у сервера пока нет IP')
        try:
            await self._call('POST', f'/cloud/vms/{sid}/password', timeout=130, json={'password': pw})
        except LuxError as e:
            if not e.sent:
                raise
            if ((await self.server(sid)).get('credentials') or {}).get('password') != pw:
                raise LuxError('TurtleGuard не подтвердил смену пароля — попробуйте ещё раз') from None
        return access({**s, 'credentials': {**s['credentials'], 'password': pw}})

    async def buy(self, p: dict, name: str, auto: bool) -> dict:
        r = await self._paid('/cloud/vms', {'plan_id': p['plan'], 'region': p['region'], 'os_key': p['os']['slug'], 'hostname': name,
                                            'root_password': new_password(), 'idempotency_key': name})
        return {'id': str(r.get('vm_id') or '')}

    async def settle(self, sid: str, auto: bool, tries: int = 40, pause: float = 15) -> bool:
        """Автопродление нового сервера: при заказе его не задать, а пока сервер создаётся, он занят."""
        for i in range(tries):
            await asyncio.sleep(pause)
            try:
                return await self.set_autorenew(sid, auto) == bool(auto)
            except LuxError:
                continue
        return False


def new_password() -> str:
    return 'Bn7-' + secrets.token_hex(12)
