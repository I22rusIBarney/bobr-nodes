"""Балансировщик страны и ноды, которые стояли до него: их видимые хосты — внутрь, скрытые и с теми же тегами, имена по номерам.
Клиент видит один пункт «Sweden», внутри — Sweden 1, Sweden 2. Не трогаем: хосты, скрытые руками, запасные ноды, Hysteria2 и
запасной XHTTP (у установщика они отдельные пункты) и ноды, чьи клиенты после скрытия остались бы без страны: им не открыт балансировщик."""
from __future__ import annotations

import re
from collections import Counter

from . import engine
from .viaexit import is_copy

COMMON = ('NORMAL', 'AUTO')       # общие теги: такой балансировщик — по всем странам, а не страны


def cc_of(n: dict) -> str:
    cc = (n.get('countryCode') or '').upper()
    return cc if re.fullmatch('[A-Z]{2}', cc) and cc != 'XX' else ''


def ib(h: dict) -> str:
    return str((h.get('inbound') or {}).get('configProfileInboundUuid') or '')


def tail(remark: str) -> str:
    """Чем хост отличается от других хостов той же ноды: через Cloudflare, дополнительный вход."""
    m = re.search(r'(☁️?|· ?\d+)\s*$', remark or '')
    return ' ' + ('☁️' if m[1].startswith('☁') else m[1]) if m else ''


def plan(nodes: list[dict], hosts: list[dict], tags: dict[str, str], squads: list[dict], hosts_of, *, only: str = '', new: str = '', near: bool = False, skip=()) -> list[dict]:
    """Что сделать: [{tag, cc, label, bal, nodes: [имена], patch: [{uuid, …}], order: [uuid] | None, left: [(нода, почему)]}].
    tags — шаблон → тег балансировщика; hosts_of(нода) — её хосты; only — только этот тег; new — нода, которую только что поставили;
    near — место для неё не выбирали: её хосты — к остальным хостам страны, а не в конец списка."""
    hosts = sorted(hosts, key=lambda h: h.get('viewPosition') or 0)
    owner: dict[str, dict] = {}
    for n in nodes:
        for h in hosts_of(n):
            owner.setdefault(h['uuid'], n)
    sees = lambda h: {s['uuid'] for s in squads if ib(h) in {i['uuid'] if isinstance(i, dict) else i for i in s.get('inbounds') or []}}  # noqa: E731
    used = {t.upper() for t in tags.values()}
    out = []
    for bal in hosts:
        tag = (tags.get(bal.get('xrayJsonTemplateUuid')) or '').upper()
        if not tag or tag in COMMON or bal.get('isHidden') or bal.get('isDisabled') or (only and tag != only.upper()):
            continue
        inside = [h for h in hosts if tag in (h.get('tags') or []) and h['uuid'] in owner and not h.get('xrayJsonTemplateUuid')]
        ccs = {cc_of(owner[h['uuid']]) for h in inside}
        if len(ccs) != 1 or not (cc := ccs.pop()):       # не балансировщик одной страны
            continue
        common = set.intersection(*({str(t) for t in h.get('tags') or []} for h in inside))
        put = [t for t in inside[0].get('tags') or [] if t in common]
        have, left, come = {owner[h['uuid']]['uuid'] for h in inside}, [], []
        for n in nodes:
            if cc_of(n) != cc or n['uuid'] in have or n['uuid'] in skip or n.get('isDisabled'):
                continue
            ibt = {x.get('uuid'): str(x.get('tag') or '') for x in (n.get('configProfile') or {}).get('activeInbounds') or [] if isinstance(x, dict)}
            mine = [h for h in hosts if owner.get(h['uuid']) is n and not (h.get('isDisabled') or h.get('xrayJsonTemplateUuid') or is_copy(h))
                    # скрыт, но с тегом балансировщика — работает внутри общего («Авто»), а не выключен руками
                    and (not h.get('isHidden') or used & {str(t).upper() for t in h.get('tags') or []})
                    and not (ibt.get(ib(h), '').startswith(engine.HY2_PREFIX) or ibt.get(ib(h), '').startswith(engine.XHTTP_PREFIX) and '-XENC-' not in ibt.get(ib(h), ''))]
            if not mine:
                continue
            lost = set().union(*map(sees, mine)) - sees(bal)
            if lost:
                left.append((n['name'], 'сквады ' + ', '.join(s['name'] for s in squads if s['uuid'] in lost) + ' не видят балансировщик'))
            else:
                come.append((n, mine))
        if not come and not left and not (new and new in have):
            continue
        label = re.sub(r'\s+\d+$', '', (bal.get('remark') or tag).strip())
        num = re.compile(re.escape(label) + r'\s+(\d+)\b')
        joined = {h['uuid'] for _, m in come for h in m}
        # номера: добавляем стоявшие раньше — нумеруем всех заново по возрасту (хосты скрытые, клиенты номеров не видят);
        # просто новая нода — следующий свободный, если её номер занят. Имена, которые дали руками («PL fast»), не трогаем
        groups = [(n, [h for h in inside if owner[h['uuid']] is n]) for n in nodes if n['uuid'] in have]
        nums = lambda hs: {int(m[1]) for h in hs if (m := num.match(h.get('remark') or ''))}  # noqa: E731
        taken = nums(h for h in inside if owner[h['uuid']]['uuid'] != new)
        clash = {n['uuid'] for n, m in groups if n['uuid'] == new and nums(m) & taken}       # номер уже у другой ноды страны
        again = [(n, m) for n, m in groups if (come or n['uuid'] in clash) and (n['uuid'] == new or all(num.match(h.get('remark') or '') for h in m))]
        redo = {n['uuid'] for n, _ in again}
        busy = {int(m[1]) for h in inside if owner[h['uuid']]['uuid'] not in redo and (m := num.match(h.get('remark') or ''))}
        patch, k = [], 0
        for n, mine in sorted(come + again, key=lambda x: (x[0].get('createdAt') or '', x[0].get('viewPosition') or 0)):
            k = next(i for i in range(1, 1000) if i not in busy)
            busy.add(k)
            seen: Counter = Counter()
            for h in mine:
                t = tail(h.get('remark'))
                seen[t] += 1
                name = f'{label} {k}{t}' + (f' · {seen[t]}' if seen[t] > 1 else '')
                ch = {**({'remark': name[:100]} if name != h.get('remark') else {}),
                      **({'isHidden': True, 'tags': list(dict.fromkeys([*(h.get('tags') or []), *put]))[:10]} if h['uuid'] in joined else {})}
                if ch:
                    patch.append({'uuid': h['uuid'], **ch})
        was = ids = [h['uuid'] for h in hosts]
        if joined:       # балансировщик — на место первого из хостов, которые он заменил
            at = next(i for i, u in enumerate(ids) if u in joined)
            if ids.index(bal['uuid']) > at:
                ids = [u for u in ids if u != bal['uuid']]
                ids = ids[:at] + [bal['uuid']] + ids[at:]
        fresh = {h['uuid'] for h in inside if owner[h['uuid']]['uuid'] == new}
        if near and fresh:
            rest = [u for u in ids if u not in fresh]
            at = max(i for i, u in enumerate(rest) if u == bal['uuid'] or u in joined or u in {h['uuid'] for h in inside})
            ids = rest[:at + 1] + [u for u in ids if u in fresh] + rest[at + 1:]
        order = ids if ids != was else None
        if patch or order:
            out.append({'tag': tag, 'cc': cc, 'label': label, 'bal': bal['uuid'], 'nodes': [n['name'] for n, _ in come], 'patch': patch, 'order': order, 'left': left})
        elif left:
            out.append({'tag': tag, 'cc': cc, 'label': label, 'bal': bal['uuid'], 'nodes': [], 'patch': [], 'order': None, 'left': left})
    return out


def look(panel, bots: dict | None = None, *, only: str = '', new: str = '', near: bool = False, skip=()) -> tuple[list[dict], list[dict]]:
    """План по живой панели и её хосты. bots — {адрес: данные установки}: домен и IP ноды, если в панели записан другой."""
    nodes, hosts = panel.call('GET', '/api/nodes'), panel.call('GET', '/api/hosts')
    tags = {t['uuid']: tag for t in panel.templates() if t.get('templateType') == 'XRAY_JSON' and (tag := engine.balancer_tag_of(t.get('templateJson')))}
    raw = panel.call('GET', '/api/internal-squads')
    squads = (raw.get('internalSquads') if isinstance(raw, dict) else raw) or []

    # ноды, поставленные без бота: адрес хоста — часто другой домен, чем у ноды в панели. Узнаём по IP этого домена и по
    # входу, который включён только на одной ноде: чужим такой хост быть не может
    at = engine.resolve_many({n['address'] for n in nodes if n.get('address')})
    on = Counter(u for n in nodes for u in set(engine.active_inbounds(n)))
    alone = {n['uuid']: {u for u in engine.active_inbounds(n) if on[u] == 1} for n in nodes}

    def hosts_of(n):
        d = (bots or {}).get(n.get('address')) or {}
        mine = panel.node_hosts(n, {d['domain']} if d.get('domain') else set(), ({d['ip']} if d.get('ip') else set()) | at.get(n.get('address'), set()), hosts=hosts)
        got = {h['uuid'] for h in mine}
        return mine + [h for h in hosts if ib(h) in alone[n['uuid']] and h['uuid'] not in got and not h.get('nodes')]
    return plan(nodes, hosts, tags, squads, hosts_of, only=only, new=new, near=near, skip=skip), hosts


def apply(panel, todo: list[dict], hosts: list[dict], log) -> int:
    n, by = 0, {h['uuid']: h for h in hosts}
    for t in todo:
        # сначала — скрыть и пометить: балансировщик страны уже виден, клиенты без неё не останутся
        for p in t['patch']:
            panel.call('PATCH', '/api/hosts', p)
            was = by[p['uuid']].get('remark') or ''
            log(f'панель: хост «{was}»' + (f' → «{p["remark"]}»' if p.get('remark') else '') + (f', скрытый, теги {", ".join(p["tags"])}' if 'tags' in p else ''))
            n += 1
        if t['order']:
            pos = sorted(h.get('viewPosition', i) for i, h in enumerate(hosts))
            if len(set(pos)) < len(pos):
                pos = list(range(1, len(hosts) + 1))
            ch = [{'uuid': u, 'viewPosition': p} for u, p in zip(t['order'], pos) if by[u].get('viewPosition') != p]
            if ch:
                panel.call('POST', '/api/hosts/actions/reorder', {'hosts': ch})
        if t['nodes']:
            log(f'панель: в балансировщике «{t["label"]}» теперь и {", ".join(t["nodes"])}')
        for name, why in t['left']:
            log(f'⚠️ «{name}» оставлена отдельным хостом: {why}. Откройте этим сквадам новую ноду и повторите в «Рекомендациях»')
    return n
