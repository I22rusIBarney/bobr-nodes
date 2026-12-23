"""Роутинг клиентов набором «Россия напрямую»: российские сайты и сервисы проверки IP — мимо VPN, остальное — через ноду.

Зачем: российский сервис, увидевший зарубежный IP ноды, — частая причина её блокировки. Набор накладывается на Xray
JSON-шаблоны: меняются только правила и DNS, серверы, балансировщики и цепочки остаются. На конфиги продавцов он ложится
при каждом обновлении их подписки. Прежние правила шаблона бот помнит — выключение возвращает их.

Настройки группы (prof['routing']): {tpls: [uuid шаблонов], sellers: bool, mihomo: bool, direct/proxy/block: [домены, IP],
apple: bool}."""
from __future__ import annotations

import copy
import ipaddress
import json
import re
from pathlib import Path

from .engine import StepError
from .hosttpl import PROXY

BASE = json.loads((Path(__file__).parent / 'routing_ru.json').read_text(encoding='utf-8'))
LISTS = ('direct', 'proxy', 'block')
MAX_OWN = 300
FAKE = '198.18.0.0/15'
WHERE = {'direct': 'напрямую', 'proxy': 'через VPN', 'block': 'заблокирован'}


def cfg(prof: dict) -> dict:
    r = prof.get('routing') or {}
    return {'tpls': list(r.get('tpls') or []), 'sellers': bool(r.get('sellers')), 'mihomo': bool(r.get('mihomo')),
            'apple': bool(r.get('apple', True)), **{k: list(r.get(k) or []) for k in LISTS}}


def active(prof: dict) -> bool:
    c = cfg(prof)
    return bool(c['tpls'] or c['sellers'] or c['mihomo'])


def clean_site(x: str) -> str:
    """Что ввёл человек → запись правила: «https://Сайт.рф/путь» → domain:xn--…, IP и подсеть — как есть."""
    s = str(x).strip().lower()
    m = re.fullmatch(r'(geosite|geoip):([a-z0-9_!@-]+)', s)
    if m:
        return s
    kind = 'domain'
    if s.startswith(('domain:', 'full:', 'keyword:')):
        kind, s = s.split(':', 1)
    s = re.sub(r'^[a-z][a-z0-9+.-]*://', '', s)
    try:
        return str(ipaddress.ip_network(s, strict=False)).removesuffix('/32').removesuffix('/128')
    except ValueError:
        pass
    if kind == 'keyword':
        if not re.fullmatch(r'[a-z0-9.-]{3,60}', s):
            raise ValueError(f'«{x}»: слово — от 3 латинских букв или цифр')
        return 'keyword:' + s
    s = re.split(r'[/?#:]', s)[0].removeprefix('*.').strip('.')
    if kind == 'domain':
        s = s.removeprefix('www.')
    try:
        s = s.encode('idna').decode()
    except UnicodeError:
        raise ValueError(f'«{x}» — не похоже на сайт') from None
    if not re.fullmatch(r'(?:[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9])?\.)*[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?', s):
        raise ValueError(f'«{x}» — не похоже на сайт')
    return f'{kind}:{s}'


def clean(raw: dict, cur: dict) -> dict:
    out = cfg({'routing': cur})
    for k in LISTS:
        if k in raw:
            v = raw[k]
            items = [x for x in (re.split(r'[\s,;]+', v) if isinstance(v, str) else v or []) if str(x).strip()]
            out[k] = list(dict.fromkeys(clean_site(x) for x in items))
            if len(out[k]) > MAX_OWN:
                raise ValueError(f'Своих сайтов в списке — не больше {MAX_OWN}')
    seen: dict = {}
    for k in LISTS:
        for x in out[k]:
            if x in seen:
                raise ValueError(f'«{x}» сразу в двух списках: «{WHERE[seen[x]]}» и «{WHERE[k]}» — оставьте в одном')
            seen[x] = k
    if 'tpls' in raw:
        out['tpls'] = list(dict.fromkeys(str(x)[:64] for x in raw['tpls'] or []))[:200]
    for k in ('sellers', 'mihomo', 'apple'):
        if k in raw:
            out[k] = bool(raw[k])
    return out


def _ip(x: str) -> bool:
    return x.startswith('geoip:') or not re.match(r'(geosite|domain|full|keyword|regexp):', x)


def steps(c: dict) -> list[dict]:
    """Правила набора по порядку: {to, domain | ip | …, own — из своих списков}."""
    out: list[dict] = [{'to': 'block', 'protocol': ['bittorrent']}]

    def add(to, items, own=False, **kw):
        for key, part in (('domain', [x for x in items if not _ip(x)]), ('ip', [x for x in items if _ip(x)])):
            if part:
                out.append({'to': to, key: part, **({'own': True} if own else {}), **kw})
    for k in ('block', 'proxy', 'direct'):
        add(k, c[k], own=True)
    # HTTP/3 выключаем: в нём приложение часто не видит имя сайта, и правила по именам не срабатывают (так Claude уходил
    # напрямую). Браузеры и приложения сами переходят на обычный HTTPS
    out.append({'to': 'block', 'network': 'udp', 'port': '443'})
    # нейросети — всегда через ноду и выше российских правил: по имени сайта, чтобы ошибка в IP (подмена DNS роутером,
    # неточная база стран) не увела их напрямую. Рядом — сайт, которым проверяют IP для Claude: он показывает, что видит Claude
    add('proxy', [*BASE['ai'], *BASE['ai_check']])
    add('proxy', BASE['proxy'])
    if c.get('apple', True):
        add('direct', BASE['apple'])
    add('direct', ['geosite:private', *BASE['ru'], *BASE['ipcheck']])
    out.append({'to': 'direct', 'network': 'udp', 'port': '19302'})
    add('proxy', BASE['proxy_ip'])
    # подменные адреса (fake-ip роутера или приложения) входят в geoip:private — без этого зарубежные сайты шли бы напрямую
    out.append({'to': 'proxy', 'ip': [FAKE], 'fake': True})
    add('direct', BASE['direct_ip'])
    out.append({'to': 'proxy', 'network': 'tcp,udp'})
    return out


def _tag(outs: list[dict], proto: str, want: str) -> str:
    """Тег выхода «напрямую» или «заблокировать»: свой у конфига, без фрагментации, иначе добавляем."""
    own = [o for o in outs if o.get('protocol') == proto and o.get('tag')
           and not (o.get('settings') or {}).get('fragment') and not ((o.get('streamSettings') or {}).get('sockopt') or {}).get('dialerProxy')
           and not (o.get('settings') or {}).get('redirect')]
    hit = next((o for o in own if o['tag'].lower() == want), None) or (own[0] if own else None)
    if hit:
        return hit['tag']
    taken = {o.get('tag') for o in outs}
    tag = want if want not in taken else f'bn-{want}'
    outs.append({'tag': tag, 'protocol': proto})
    return tag


def merge(tj: dict, c: dict) -> dict:
    """Конфиг с правилами и DNS набора. Серверы, балансировщики, служебные правила — как были. StepError — непонятно,
    куда этот конфиг шлёт трафик VPN."""
    out = copy.deepcopy(tj)
    outs = [o for o in out.get('outbounds') or [] if isinstance(o, dict)]
    old = out.get('routing') if isinstance(out.get('routing'), dict) else {}
    rules = [r for r in old.get('rules') or [] if isinstance(r, dict)]
    balancers = {b.get('tag') for b in old.get('balancers') or [] if isinstance(b, dict)}
    dns_out = {o.get('tag') for o in outs if o.get('protocol') == 'dns'}
    keep = [r for r in rules if r.get('inboundTag') or r.get('outboundTag') in dns_out]   # api, перехват DNS, переходы цепочек
    body = [r for r in rules if r not in keep]
    used = [r['balancerTag'] for r in body if r.get('balancerTag') in balancers]
    mine = [o['tag'] for o in outs if o.get('protocol') in PROXY and o.get('tag')]
    inj = ((out.get('remnawave') or {}).get('injectHosts') or []) if isinstance(out.get('remnawave'), dict) else []
    if used:
        proxy = {'balancerTag': used[-1]}
    elif mine:
        to = [r['outboundTag'] for r in body if r.get('outboundTag') in mine]
        proxy = {'outboundTag': to[-1] if to else mine[0]}
    elif balancers and inj:
        proxy = {'balancerTag': next(b['tag'] for b in old['balancers'] if b.get('tag'))}
    elif inj and isinstance(inj[0], dict) and inj[0].get('tagPrefix'):
        proxy = {'outboundTag': inj[0]['tagPrefix']}
    elif inj:
        raise StepError('не понял, под каким именем панель добавляет сюда серверы')
    else:
        proxy = {'outboundTag': 'proxy'}                     # обычный шаблон: сервер добавит панель
    to = {'direct': {'outboundTag': _tag(outs, 'freedom', 'direct')}, 'block': {'outboundTag': _tag(outs, 'blackhole', 'block')}, 'proxy': proxy}
    new = [{'type': 'field', **{k: v for k, v in s.items() if k not in ('to', 'own', 'fake')}, **to[s['to']]} for s in steps(c)]
    out['outbounds'] = outs
    out['routing'] = {**old, 'domainStrategy': 'IPOnDemand', 'rules': keep + new}
    out['routing'].pop('domainMatcher', None)
    b, was = BASE['dns'], out.get('dns') if isinstance(out.get('dns'), dict) else {}
    out['dns'] = {**{k: was[k] for k in ('hosts', 'tag') if k in was}, 'queryStrategy': b['strategy'],
                  'servers': [{'address': b['ru'], 'domains': [*[x for x in c['direct'] if not _ip(x)], *b['domains']], 'skipFallback': True}, *b['other']]}
    for i in out.get('inbounds') or []:   # без распознавания имени сайта правила по доменам не сработают
        if isinstance(i, dict) and i.get('protocol') in ('socks', 'http', 'mixed', 'tun') and not (i.get('sniffing') or {}).get('enabled'):
            i['sniffing'] = {'enabled': True, 'destOverride': ['http', 'tls', 'quic']}
    return out


def unmerge(cur: dict, orig: dict) -> dict:
    """Вернуть прежние правила и DNS, не трогая серверы: их могли сменить после наложения набора."""
    out = copy.deepcopy(cur)
    for k in ('routing', 'dns'):
        if k in orig:
            out[k] = copy.deepcopy(orig[k])
        else:
            out.pop(k, None)
    return out


def shape(prof: dict, log=None):
    """Для подписок продавцов: функция «конфиг продавца → он же с набором» или None, если наложение выключено."""
    c = cfg(prof)
    if not c['sellers']:
        return None

    def f(tj: dict) -> dict:
        try:
            return merge(tj, c)
        except StepError as e:
            if log:
                log(f'роутинг: «{tj.get("remarks") or "?"}» — {e}, правила оставил как у продавца')
            return tj
    return f


def templates(panel, sellers: set[str]) -> list[dict]:
    """Шаблоны панели для выбора: сколько хостов на каждом и можно ли наложить набор. sellers — их ведут подписки."""
    hosts: dict = {}
    for h in panel.call('GET', '/api/hosts'):
        if h.get('xrayJsonTemplateUuid'):
            hosts.setdefault(h['xrayJsonTemplateUuid'], []).append(h.get('remark') or h.get('address') or '')
    out = []
    for t in panel.templates():
        if t.get('templateType') != 'XRAY_JSON' or t['uuid'] in sellers:
            continue
        why = ''
        try:
            if not isinstance(t.get('templateJson'), dict):
                raise StepError('шаблон пустой')
            merge(t['templateJson'], cfg({}))
        except StepError as e:
            why = str(e)
        out.append({'uuid': t['uuid'], 'name': t.get('name') or '', 'hosts': hosts.get(t['uuid'], []), 'why': why})
    return sorted(out, key=lambda x: (bool(x['why']), -len(x['hosts']), x['name']))


def apply(panel, c: dict, orig: dict, log) -> dict:
    """Привести шаблоны к настройке: на выбранные наложить набор, с остальных снять. orig — {шаблон: {routing, dns}} до
    наложения, меняется на месте. Сначала всё считаем, потом пишем."""
    tpls = {t['uuid']: t for t in panel.templates() if t.get('templateType') == 'XRAY_JSON' and isinstance(t.get('templateJson'), dict)}
    plan, res = [], {'on': 0, 'off': 0, 'same': 0, 'gone': [u for u in c['tpls'] if u not in tpls]}
    for u in c['tpls']:
        if u in tpls:
            t = tpls[u]
            try:
                plan.append((t, merge(t['templateJson'], c), 'on'))
            except StepError as e:
                raise StepError(f'шаблон «{t.get("name", "")}»: {e}') from None
    for u, o in orig.items():
        if u in tpls and u not in c['tpls']:
            plan.append((tpls[u], unmerge(tpls[u]['templateJson'], o), 'off'))
    for t, new, what in plan:
        if what == 'on':
            orig.setdefault(t['uuid'], {k: copy.deepcopy(t['templateJson'][k]) for k in ('routing', 'dns') if k in t['templateJson']})
        if new == t['templateJson']:
            res['same'] += 1
        else:
            panel.call('PATCH', '/api/subscription-templates', {'uuid': t['uuid'], 'templateJson': new})
            res[what] += 1
            log(f'шаблон «{t.get("name", "")}»: ' + ('набор наложен' if what == 'on' else 'прежние правила возвращены'))
        if what == 'off':
            orig.pop(t['uuid'], None)
    for u in [u for u in orig if u not in tpls]:
        orig.pop(u)
    return res


# ───────── куда пойдёт сайт ─────────
def _hit(item: str, host: str, sets) -> bool | None:
    kind, _, v = item.partition(':')
    if kind == 'domain':
        return host == v or host.endswith('.' + v)
    if kind == 'full':
        return host == v
    if kind == 'keyword':
        return v in host
    if kind == 'regexp':
        return bool(re.search(v, host))
    if kind == 'geosite':
        s = sets(v)
        return None if s is None else any(_hit(x, host, lambda _n: None) for x in s)
    return False


def where(c: dict, site: str, sets=lambda name: None, ips=(), country=lambda ip: None) -> dict:
    """Куда пойдёт сайт: {to, why, own, sure}. sets — список доменов geosite (None — не знаем), country — страна IP."""
    s = clean_site(site)
    if s.startswith(('geosite:', 'geoip:', 'keyword:')):
        raise ValueError('Введите адрес сайта, например sberbank.ru')
    host = '' if _ip(s) else s.split(':', 1)[1]
    addrs = [ipaddress.ip_network(x, strict=False) for x in ([s] if _ip(s) else ips)]
    sure = True
    for r in steps(c):
        if r.get('protocol') or r.get('port'):
            continue
        for x in r.get('domain') or []:
            hit = host and _hit(x, host, sets)
            if hit:
                return {'to': r['to'], 'why': x, 'own': bool(r.get('own')), 'sure': sure}
            if hit is None:
                sure = False
        for x in r.get('ip') or []:
            for a in addrs:
                if x == 'geoip:private':
                    ok = a.is_private
                elif x.startswith('geoip:'):
                    cc = country(str(a.network_address)) if x != 'geoip:telegram' else ''
                    if cc is None:
                        sure = False
                    ok = bool(cc) and cc.lower() == x[6:]
                else:
                    n = ipaddress.ip_network(x, strict=False)
                    ok = n.version == a.version and a.subnet_of(n)
                if ok:
                    return {'to': r['to'], 'why': f'{x} (сервер {a.network_address})', 'own': bool(r.get('own')), 'sure': sure}
        if not (r.get('domain') or r.get('ip')):
            return {'to': r['to'], 'why': 'остальные сайты', 'own': False, 'sure': sure}
    return {'to': 'proxy', 'why': 'остальные сайты', 'own': False, 'sure': sure}


def mihomo_rules(c: dict, target: str) -> list[str]:
    """Те же правила для mihomo; target — группа выбора сервера."""
    to, out = {'direct': 'DIRECT', 'proxy': target, 'block': 'REJECT'}, []
    names = {'domain': 'DOMAIN-SUFFIX', 'full': 'DOMAIN', 'keyword': 'DOMAIN-KEYWORD', 'geosite': 'GEOSITE'}
    for s in steps(c):
        if s.get('protocol') or s.get('port') or s.get('fake'):   # mihomo сам знает имя за своим подменным адресом
            continue
        for x in s.get('domain') or []:
            k, _, v = x.partition(':')
            if k in names:
                out.append(f'{names[k]},{v},{to[s["to"]]}')
        for x in s.get('ip') or []:
            if x.startswith('geoip:'):
                out.append(f'GEOIP,{x[6:].upper() if len(x) == 8 else x[6:]},{to[s["to"]]}')
            else:
                n = ipaddress.ip_network(x, strict=False)
                out.append(f'{"IP-CIDR6" if n.version == 6 else "IP-CIDR"},{n},{to[s["to"]]}')
    return out
