"""Нода не ходит на российские сайты: правило в профилях Xray на самих нодах.

Клиент без роутинга (обычные ссылки, чужое приложение) открывает через ноду банк или Госуслуги — и они видят её IP.
Правило в начале маршрутизации профиля такой трафик не пускает (block) или отдаёт в WARP, если он в профиле есть (warp).
Сервисы проверки IP не трогаем: по ним чекеры узнают, что нода жива. Мосты и ноды в России пропускаем: у них российский
трафик и должен выходить напрямую."""
from __future__ import annotations

import copy

from . import routing as rt
from .engine import WARP_TAG, StepError, warp_of

TAGS = ('bn-ru-pass', 'bn-ru-site', 'bn-ru-ip')
KEEP = 'bn-ru-ip:'      # + прежний domainStrategy профиля: снимая защиту, возвращаем его
MODES = {'': 'пускать', 'block': 'не пускать', 'warp': 'через WARP, где он есть'}


def mode_of(prof: dict) -> str:
    m = (prof.get('shield') or {}).get('mode') or ''
    return m if m in MODES else ''


def strip(config: dict) -> dict:
    out = copy.deepcopy(config)
    if isinstance(out.get('routing'), dict):
        rules = out['routing'].get('rules') or []
        was = next((r['ruleTag'][len(KEEP):] for r in rules if str(r.get('ruleTag') or '').startswith(KEEP)), None)
        if was:
            out['routing']['domainStrategy'] = was
        elif was == '':
            out['routing'].pop('domainStrategy', None)
        out['routing']['rules'] = [r for r in rules if not _ours(r)]
    return out


def _ours(r: dict) -> bool:
    return r.get('ruleTag') in TAGS or str(r.get('ruleTag') or '').startswith(KEEP)


def _place(config: dict) -> int:
    """Куда ставить правило: после служебных (API панели, переход на другую ноду), но до «весь вход → сразу в интернет» —
    иначе до защиты очередь не дойдёт."""
    rules = config['routing']['rules']
    entry = {i.get('tag') for i in config.get('inbounds') or [] if i.get('tag')}
    free = {o.get('tag') for o in config.get('outbounds') or [] if o.get('protocol') == 'freedom'}
    first = next((i for i, r in enumerate(rules) if r.get('outboundTag') in free and entry & set(_many(r.get('inboundTag')))), None)
    return first if first is not None else max([i + 1 for i, r in enumerate(rules) if r.get('inboundTag')] or [0])


def _many(v) -> list:
    return v if isinstance(v, list) else [v] if v else []


def _blind(config: dict) -> bool:
    """Xray не посмотрит IP сайта: российские сайты на .com и других зонах прошли бы мимо правила geoip:ru.
    IPIfNonMatch смотрит IP, только если не подошло ни одно правило, — «всё остальное → наружу» его выключает."""
    r = config.get('routing') or {}
    how = str(r.get('domainStrategy') or 'AsIs').lower()
    narrow = ('domain', 'ip', 'port', 'protocol', 'source', 'sourceIP', 'sourcePort', 'user', 'attrs')
    every = any(not any(x.get(k) for k in narrow) and x.get('network') not in ('tcp', 'udp') and
                (not x.get('inboundTag') or {i.get('tag') for i in config.get('inbounds') or []} & set(_many(x['inboundTag'])))
                for x in r.get('rules') or [])
    return how != 'ipondemand' and (how != 'ipifnonmatch' or every)


def leaks(config: dict) -> bool:
    """Правило стоит, но часть российских сайтов проходит: поставлено до версии 4.6.4."""
    rules = ((config or {}).get('routing') or {}).get('rules') or []
    at = next((i for i, r in enumerate(rules) if _ours(r)), None)
    return at is not None and (_blind(config) or _place(strip(config)) < at)


def put(config: dict, mode: str, own_pass=()) -> dict:
    """Профиль с правилом; mode '' — без него. own_pass — сайты, которые человек сам отправил через VPN."""
    out = strip(config)
    if not mode:
        return out
    outs = out.setdefault('outbounds', [])
    if mode == 'warp' and warp_of(out):
        to = WARP_TAG
    else:
        to = next((o['tag'] for o in outs if o.get('protocol') == 'blackhole' and o.get('tag')), '')
        if not to:
            to = 'BLOCK'
            outs.append({'tag': to, 'protocol': 'blackhole'})
    direct = next((o['tag'] for o in outs if o.get('protocol') == 'freedom' and o.get('tag') and o['tag'] != WARP_TAG), '')
    if not direct:
        raise StepError('в профиле нет прямого выхода')
    rules = out.setdefault('routing', {}).setdefault('rules', [])
    at, tag = _place(out), TAGS[2]
    if _blind(out):
        tag = KEEP + str(out['routing'].get('domainStrategy') or '')
        out['routing']['domainStrategy'] = 'IPOnDemand'
    passed = [x for x in dict.fromkeys([*own_pass, *rt.BASE['proxy']]) if not rt._ip(x)]
    rules[at:at] = [
        {'type': 'field', 'ruleTag': TAGS[0], 'domain': passed, 'outboundTag': direct},
        {'type': 'field', 'ruleTag': TAGS[1], 'domain': list(rt.BASE['ru']), 'outboundTag': to},
        {'type': 'field', 'ruleTag': tag, 'ip': ['geoip:ru'], 'outboundTag': to}]
    return out


def has(config: dict) -> str:
    """block | warp | '' — что сейчас стоит в профиле."""
    r = next((r for r in ((config or {}).get('routing') or {}).get('rules') or [] if r.get('ruleTag') == TAGS[1]), None)
    return '' if not r else 'warp' if r.get('outboundTag') == WARP_TAG else 'block'


def skip_why(p: dict, nodes: list[dict]) -> str:
    """Почему профиль не трогаем; '' — можно."""
    cfg = p.get('config') or {}
    if not nodes:
        return 'на нём нет нод'
    if any((n.get('countryCode') or '').upper() == 'RU' for n in nodes):
        return 'на нём есть нода в России'
    if str(p.get('name') or '').startswith('Bridge'):
        return 'это мост'
    free = {o.get('tag') for o in cfg.get('outbounds') or [] if o.get('protocol') == 'freedom'}
    if any(not _ours(r) and r.get('outboundTag') in free and
           ({'geoip:ru', 'geosite:category-ru'} & {*(r.get('ip') or []), *(r.get('domain') or [])}) for r in (cfg.get('routing') or {}).get('rules') or []):
        return 'в нём уже есть своё правило для российских сайтов'
    return ''


def scan(panel) -> list[dict]:
    """Профили панели: какие ноды на них, что стоит, трогаем ли."""
    by: dict = {}
    for n in panel.call('GET', '/api/nodes'):
        u = (n.get('configProfile') or {}).get('activeConfigProfileUuid')
        if u and not n.get('isDisabled'):
            by.setdefault(u, []).append(n)
    return [{'uuid': p['uuid'], 'name': p.get('name') or '', 'nodes': [n.get('name') or '' for n in by.get(p['uuid'], [])],
             'now': has(p.get('config')), 'leaks': leaks(p.get('config')), 'warp': warp_of(p.get('config')), 'why': skip_why(p, by.get(p['uuid'], [])), 'config': p.get('config') or {}}
            for p in panel.call('GET', '/api/config-profiles')['configProfiles']]


def apply(panel, mode: str, own_pass, log, only_missing: bool = False) -> list[str]:
    """Привести профили к настройке. only_missing — лишь те, где правила нет или оно пропускает (проверка по расписанию). Меняем только то, что отличается: правка профиля перезапускает Xray на его нодах."""
    done = []
    for p in scan(panel):
        want = '' if p['why'] else mode
        if not want and not p['now'] or only_missing and (p['now'] and not p['leaks'] or not want):
            continue
        new = put(p['config'], want, own_pass)
        if new == p['config']:
            continue
        panel.call('PATCH', '/api/config-profiles', {'uuid': p['uuid'], 'config': new})
        done.append(p['name'])
        log(f'профиль «{p["name"]}»: ' + (f'российские сайты — {MODES[has(new)]}' if want else 'правило убрано'))
    return done
