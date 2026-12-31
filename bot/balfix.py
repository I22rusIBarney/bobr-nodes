"""Починка балансировщиков, которые уже стоят в панели: маршруты шаблона и связь по тегу.

Что ломалось: в шаблоне-образце стоит domainStrategy IPIfNonMatch, а последнее правило забирает весь трафик. Xray смотрит IP
сайта, только если не подошло ни одно правило, — то есть никогда: российские сайты вне .ru шли через VPN. Сервисов проверки IP
в правилах не было совсем. Каждый новый балансировщик — копия образца, поэтому ошибка расходилась по всем странам.

Чиним набором «Россия напрямую» (routing.merge). Свои правила шаблона, которые набор иначе потерял бы (реклама, сайт только
через VPN), переезжают в списки группы «Свои сайты»: там их видно и можно поменять."""
from __future__ import annotations

import copy

from . import engine, routing as rt
from .engine import StepError
from .hosttpl import PROXY

SELF = ('ipify.org', 'ifconfig.me')      # по ним видно, знает ли шаблон о сервисах проверки IP


def _sides(tj: dict) -> list[tuple[str, dict]]:
    """Правила клиента по порядку: (direct | block | proxy, правило). Служебные (по входу) пропускаем."""
    kind = {o.get('tag'): o.get('protocol') for o in tj.get('outbounds') or [] if isinstance(o, dict)}
    out = []
    for r in (tj.get('routing') or {}).get('rules') or []:
        if not isinstance(r, dict) or r.get('inboundTag'):
            continue
        p = kind.get(r.get('outboundTag'))
        to = 'proxy' if r.get('balancerTag') or p in PROXY else {'freedom': 'direct', 'blackhole': 'block'}.get(p)
        if to:
            out.append((to, r))
    return out


NARROW = ('port', 'sourcePort', 'protocol', 'source', 'sourceIP', 'user', 'attrs', 'process')


def _list(r: dict, key: str) -> list[str]:
    v = r.get(key) or []
    return [str(x) for x in (v if isinstance(v, list) else [v])]


def _narrow(r: dict) -> bool:
    return any(r.get(k) for k in NARROW) or r.get('network') in ('tcp', 'udp')


def route_problems(tj: dict) -> list[str]:
    """Почему российские сайты или проверки IP уходят через VPN; [] — маршруты в порядке."""
    sides = _sides(tj)
    out = []
    every = any(not (r.get('domain') or r.get('ip') or _narrow(r)) for _, r in sides)
    if not any(to == 'direct' and 'geoip:ru' in _list(r, 'ip') for to, r in sides):
        out.append('российские IP не идут напрямую')
    elif every and str((tj.get('routing') or {}).get('domainStrategy') or 'AsIs').lower() != 'ipondemand':
        out.append('российские сайты вне .ru идут через VPN')
    ok = {s: False for s in SELF}
    for s in SELF:
        for to, r in sides:
            if not _narrow(r) and any(rt._hit(x, s, lambda _n: None) for x in _list(r, 'domain')):
                ok[s] = to == 'direct'
                break
    if not all(ok.values()):
        out.append('сервисы проверки IP видят адрес ноды')
    return out


def carry(c: dict, tj: dict) -> dict:
    """Настройка набора и собственные правила шаблона, которых в наборе нет. Уже решённое в группе не меняем."""
    out = {**c, **{k: list(c[k]) for k in rt.LISTS}}
    mine = {x for k in rt.LISTS for x in out[k]}
    known = {x for s in rt.steps(rt.cfg({})) for k in ('domain', 'ip') for x in s.get(k) or []}
    checks = set(rt.BASE['ipcheck'])
    before: list[str] = []
    for to, r in _sides(tj):
        items = [] if _narrow(r) else _list(r, 'domain')
        for raw in items:
            try:
                x = rt.clean_site(raw)
            except ValueError:
                continue
            if x in mine or x in checks:
                continue
            kind, _, host = x.partition(':')
            if to != 'block':
                if kind == 'geosite':
                    if to == 'proxy' or x in known:
                        continue             # через VPN и так идёт всё, чего нет в наборе
                elif kind in ('domain', 'full'):
                    if any(rt._hit(b, host, lambda _n: None) for b in before):
                        continue             # выше стояло другое правило — это не работало
                    w = rt.where(out, host)
                    if w['to'] == to or w['own'] or (to == 'direct' and w['why'] != 'остальные сайты'):
                        continue
                    if to == 'proxy' and any(rt._hit(i, host, lambda _n: None) for i in checks):
                        continue
            if len(out[to]) < rt.MAX_OWN:
                out[to].append(x)
                mine.add(x)
        before += items
    return out


def heal(tj: dict) -> dict:
    """Шаблон нового балансировщика: ошибку образца не копируем."""
    if not route_problems(tj):
        return tj
    try:
        return rt.merge(tj, carry(rt.cfg({}), tj))
    except StepError:
        return tj


def _hits(prefix: str, selector) -> bool:
    return any(prefix.startswith(str(s)) for s in selector or [])


def link(tj: dict, tag: str, inside: list[dict]) -> tuple[dict | None, list[str], str]:
    """Связь «тег хоста → группа → балансировщик»: (исправленный шаблон | None, что было не так, почему сам не могу)."""
    inj = [e for e in tj['remnawave']['injectHosts'] if isinstance(e, dict)]
    bals = [b for b in (tj.get('routing') or {}).get('balancers') or [] if isinstance(b, dict)]
    if not bals:
        return None, [], 'в шаблоне нет самого балансировщика'
    if engine.balancer_broken(tj):
        if len({str(e.get('selector')) for e in inj}) > 1:
            return None, [], 'две разные группы хостов с одним именем — разведите их в шаблоне вручную'
        return engine.make_balancer_template(tj, tag), ['группа хостов подключена дважды'], ''
    out, why = copy.deepcopy(tj), []
    if len(inj) == 1:
        e = inj[0]
        if e.get('useHostRemarkAsTag') or e.get('useHostTagAsTag'):
            return None, [], ''
        pre = e.get('tagPrefix')
        obs = [tj[k] for k in ('burstObservatory', 'observatory') if isinstance(tj.get(k), dict)]
        if not pre or not any(_hits(pre, b.get('selector')) for b in bals):
            out, why = engine.make_balancer_template(tj, tag), ['балансировщик не видит хосты с этим тегом']
        elif any('subjectSelector' in o and not _hits(pre, o['subjectSelector']) for o in obs):
            out, why = engine.make_balancer_template(tj, tag), ['доступность нод не проверяется']
        if e.get('selectFrom') == 'NOT_HIDDEN' and any(h.get('isHidden') for h in inside):
            out['remnawave']['injectHosts'][0]['selectFrom'] = 'ALL'
            why.append('скрытые хосты в балансировщик не попадали')
    return (out if why else None), why, ''


def look(templates: list[dict], hosts: list[dict], sellers=()) -> tuple[list[dict], list[str]]:
    """Что починить: [{uuid, name, tag, why, json — новый шаблон | None, route}] и что требует человека."""
    todo, notes = [], []
    xray = [t for t in templates if t.get('templateType') == 'XRAY_JSON' and isinstance(t.get('templateJson'), dict)]
    on = [h for h in hosts if not h.get('isDisabled')]
    for t in xray:
        tj, tag = t['templateJson'], engine.balancer_tag_of(t['templateJson'])
        if not tag or t['uuid'] in sellers:
            continue
        name = t.get('name') or tag
        inside = [h for h in on if tag in (h.get('tags') or []) and h.get('xrayJsonTemplateUuid') != t['uuid']]
        shown = [h for h in on if h.get('xrayJsonTemplateUuid') == t['uuid'] and not h.get('isHidden')]
        new, why, cant = link(tj, tag, inside)
        if cant:
            notes.append(f'«{name}»: {cant}')
        bad = route_problems(tj)
        if bad:
            try:
                rt.merge(new or tj, rt.cfg({}))
            except StepError as e:
                notes.append(f'«{name}»: {e}')
                bad = []
        if why or bad:
            todo.append({'uuid': t['uuid'], 'name': name, 'tag': tag, 'why': why + bad, 'json': new, 'route': bool(bad)})
        if shown and not inside and len(tj['remnawave']['injectHosts']) == 1:
            notes.append(f'«{shown[0].get("remark") or name}»: нет ни одного включённого хоста с тегом {tag}')
    for u, by in engine.host_reach(hosts, xray).items():
        h = next(x for x in hosts if x['uuid'] == u)
        if by == [] and h.get('tags') and any(engine.balancer_tag_of(t['templateJson']) in h['tags'] for t in xray):
            notes.append(f'«{h.get("remark") or h.get("address")}» скрыт, а видимого балансировщика с его тегом нет')
    return todo, notes


def settings(c: dict, todo: list[dict], templates: list[dict]) -> dict:
    """Настройка роутинга группы после починки: шаблоны отмечены, их собственные правила — в списках."""
    by = {t['uuid']: t for t in templates}
    out = {**c, 'tpls': [u for u in c['tpls'] if u in by]}
    for t in todo:
        if t['route']:
            out = carry(out, by[t['uuid']]['templateJson'])
            out['tpls'] = list(dict.fromkeys([*out['tpls'], t['uuid']]))
    return out


def apply(panel, c: dict, orig: dict, log, sellers=()) -> dict:
    """Починить всё найденное. Возвращает новую настройку роутинга группы. orig — как в routing.apply."""
    tpls = panel.templates()
    todo, _ = look(tpls, panel.call('GET', '/api/hosts'), sellers)
    new = settings(c, todo, tpls)
    for t in todo:
        if t['json']:
            panel.call('PATCH', '/api/subscription-templates', {'uuid': t['uuid'], 'templateJson': t['json']})
            log(f'шаблон «{t["name"]}»: хосты с тегом {t["tag"]} снова в балансировщике')
    if any(t['route'] for t in todo):
        rt.apply(panel, new, orig, log)
    for k, name in (('block', 'Заблокировать'), ('proxy', 'Через VPN'), ('direct', 'Напрямую')):
        add = [x for x in new[k] if x not in c[k]]
        if add:
            log(f'правила шаблонов перенёс в «Свои сайты» → «{name}»: {", ".join(add)}')
    return new
