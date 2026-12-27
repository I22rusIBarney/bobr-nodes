"""Провайдер ноды в панели («Учёт и биллинг»). Хостера бот знает по покупке, подписи или владельцу сети; какого провайдера
выбрать — смотрит сначала на то, что человек сам поставил у таких же нод, потом по названию. Поставленное руками не меняет."""
from __future__ import annotations

import re
from collections import Counter

BC = 'Bobr Cloud'
URL = '/api/infra-billing/providers'


def norm(v) -> str:
    v = re.sub(r'\b(as\d*|llc|ltd|inc|gmbh|ooo|limited|networks?|hosting|ооо)\b', ' ', str(v or '').lower())
    return re.sub(r'[^a-zа-яё0-9]', '', v)


def alike(name: str, names) -> bool:
    a = norm(name)
    return any(a and (a == b or min(len(a), len(b)) >= 4 and (a in b or b in a)) for b in map(norm, names))


def source(store, pid: int, addr: str, bd: dict | None, ip: str = '', fetch: bool = True) -> dict:
    """Чей сервер: {'key' — чем похож на другие ноды, 'names' — как может называться провайдер, 'make' — под каким именем завести, 'url'}."""
    from .banlab import cached_info
    bd = bd or {}
    if bd.get('server_id') and not bd.get('own'):
        return {'key': 'bc', 'names': [BC, 'Astra VPS', 'Astra'], 'make': BC, 'url': store.get('bcloud_url') or ''}
    label = store.get(f'hoster:{pid}:{addr}') or bd.get('hoster') or ''
    info = cached_info(store, ip, fetch) or {} if ip else {}
    if label:
        return {'key': 'h:' + norm(label), 'names': [label], 'make': label[:30], 'url': store.get(f'hosterurl:{pid}:{addr}') or ''}
    holder = info.get('holder') or ''
    return {'key': f'as:{info["asn"]}' if info.get('asn') else '', 'names': [holder] if holder else [], 'make': '', 'url': ''}    # по имени сети провайдера не заводим: оно часто чужое


def plan(nodes: list[dict], src: dict[str, dict], providers: list[dict]) -> dict[str, dict]:
    """Ноды без провайдера → что поставить: {uuid ноды: {'uuid': провайдер или '', 'name', 'url'}}; '' — такого в панели ещё нет."""
    by, seen = {p['uuid']: p for p in providers}, {}
    for n in nodes:
        if n.get('providerUuid') in by and (src.get(n['uuid']) or {}).get('key'):
            seen.setdefault(src[n['uuid']]['key'], Counter())[n['providerUuid']] += 1
    out = {}
    for n in nodes:
        s = src.get(n['uuid'])
        if not s or 'providerUuid' not in n or n['providerUuid']:      # поля нет — старая панель
            continue
        same = seen.get(s['key'])
        hit = by[same.most_common(1)[0][0]] if same else next((p for want in s['names'] for p in providers if alike(p['name'], [want])), None)
        if hit:
            out[n['uuid']] = {'uuid': hit['uuid'], 'name': hit['name'], 'url': ''}
        elif len(s['make']) >= 2:
            out[n['uuid']] = {'uuid': '', 'name': s['make'], 'url': s['url']}
    return out


def sources(store, pid: int, nodes: list[dict], bots: dict, fetch: bool = True, resolve=None) -> dict[str, dict]:
    from . import engine
    out = {}
    for n in nodes:
        bd = bots.get(n['address']) or {}
        ip = bd.get('ip') or (n['address'] if engine.is_ip(n['address']) else resolve(n['address']) if resolve else '')
        out[n['uuid']] = source(store, pid, n['address'], bd, ip or '', fetch)
    return out


def providers(panel) -> list[dict]:
    r = panel.call('GET', URL)
    return [p for p in (r.get('providers') if isinstance(r, dict) else r) or [] if isinstance(p, dict) and p.get('uuid')]


def apply(panel, todo: dict[str, dict], say=lambda t: None, names: dict | None = None) -> int:
    """Поставить провайдеров по плану; недостающих завести."""
    made: dict[str, str] = {}
    for uuid, t in todo.items():
        pu = t['uuid'] or made.get(norm(t['name']))
        if not pu:
            body = {'name': t['name'], **({'loginUrl': t['url']} if re.match(r'https?://[^\s]+$', t['url'] or '') else {})}
            pu = made[norm(t['name'])] = panel.call('POST', URL, body)['uuid']
            say(f'панель: завёл провайдера «{t["name"]}»')
        panel.call('PATCH', '/api/nodes', {'uuid': uuid, 'providerUuid': pu})
        say((f'{names[uuid]}: ' if names and uuid in names else 'панель: ') + f'провайдер ноды — {t["name"]}')
    return len(todo)
