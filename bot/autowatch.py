"""Какие хосты проверять из России без просьбы и видит ли их пользователь, чья подписка стоит на чекерах.

Хост попадает в проверку, если его включили в разделе «Хосты» (или он без ноды). Новый хост после установки ноды
терялся дважды: проверка у него выключена, а его сквада может не быть у пользователя чекеров — тогда в подписке его нет.
Здесь оба шага: выбор хостов по умолчанию и недостающие сквады. Что выключили руками — не трогаем."""
from __future__ import annotations

import hashlib
import json
import re
import time
from urllib.parse import urlsplit

from . import engine
from .engine import StepError
from .xbridge import _squad_ids, user_ref

EVERY = 3600      # без изменений в хостах сквады пользователя чекеров перечитываем не чаще
PROBE = 'Bobr Test'   # сквады проб балансировщика: они только для выбранного клиента


def _ib(h: dict) -> str:
    return str((h.get('inbound') or {}).get('configProfileInboundUuid') or '')


def restricted(h: dict) -> bool:
    """Хост открыт не всем сквадам — у чекеров его может не быть намеренно."""
    who = h.get('internalSquads')
    return isinstance(who, dict) and who.get('mode') == 'ALLOW_ONLY' or bool(h.get('excludedInternalSquads'))


def pick(hosts: list[dict], templates: list[dict], injectors: set[str], skipped) -> set[str]:
    """UUID хостов, которые проверяем сами: включены и доходят до клиентов. skipped(название) — балансировщики из «Не проверять»."""
    reach = engine.host_reach(hosts, templates)
    out = set()
    for h in hosts:
        if not h.get('address') or h.get('isDisabled') or restricted(h):
            continue
        if h.get('isHidden') and reach.get(h['uuid']) == []:   # скрыт и не входит ни в один балансировщик: клиенты его не получают
            continue
        if h.get('xrayJsonTemplateUuid') in injectors and skipped(h.get('remark')):
            continue
        out.add(h['uuid'])
    return out


def short_of(url: str) -> str:
    """Короткий код пользователя из ссылки подписки."""
    parts = [x for x in urlsplit(url or '').path.split('/') if x]
    return parts[-1] if parts and re.fullmatch(r'[A-Za-z0-9_-]{4,64}', parts[-1]) else ''


def choose(need: set[str], squads: list[dict], have: set[str]) -> tuple[list[dict], set[str]]:
    """Каких сквадов не хватает, чтобы видеть входы need: берём те, что закрывают больше, лишнего — поменьше.
    Второе — входы, которых нет ни в одном скваде: их не видят и клиенты."""
    ids = {s['uuid']: {i['uuid'] if isinstance(i, dict) else i for i in s.get('inbounds') or []} for s in squads}
    left = need - set().union(*(ids.get(u, set()) for u in have), set())
    free = [s for s in squads if s['uuid'] not in have and not str(s.get('name') or '').startswith(PROBE)]
    add = []
    while left and free:
        best = max(free, key=lambda s: (len(ids[s['uuid']] & left), -len(ids[s['uuid']])))
        if not ids[best['uuid']] & left:
            break
        add.append(best)
        left = left - ids[best['uuid']]
        free.remove(best)
    return add, left


def cover(store, prof: dict, panel, hosts: list[dict], watched: set[str], force: bool = False, now: float | None = None) -> dict:
    """Добавить пользователю чекеров сквады, без которых он не видит проверяемые хосты.
    {'added': [названия]} — добавили сейчас; {} — не нужно или ещё рано."""
    now = now or time.time()
    need = {_ib(h) for h in hosts if h['uuid'] in watched and not restricted(h)} - {''}
    key, sig = f'mon_cover:{prof["id"]}', hashlib.sha256(json.dumps([sorted(need), prof.get('mon_sub')]).encode()).hexdigest()[:16]
    try:
        last = json.loads(store.get(key) or '{}')
    except ValueError:
        last = {}
    if not need or not force and last.get('sig') == sig and now - float(last.get('at') or 0) < EVERY:
        return {}
    rec = {'sig': sig, 'at': int(now), 'err': ''}
    short = short_of(prof.get('mon_sub') or '')
    try:
        if not short:
            raise StepError('по ссылке подписки не понять, чей это пользователь')
        u = panel.call('GET', f'/api/users/by-short-uuid/{short}')
        squads = panel.call('GET', '/api/internal-squads')['internalSquads']
        have = {x for x in _squad_ids(u) if x}
        add, left = choose(need, squads, have)
        if add:
            panel.call('PATCH', '/api/users', {**user_ref(u), 'activeInternalSquads': sorted(have | {s['uuid'] for s in add})})
        rec['lost'] = len(left)
        store.set(key, json.dumps(rec))
        return {'added': [s['name'] for s in add], 'user': str(u.get('username') or '')} if add else {}
    except StepError as e:
        store.set(key, json.dumps({**rec, 'err': 'в панели нет пользователя с такой подпиской' if '404' in str(e) else str(e)[:200]}))
        return {}
