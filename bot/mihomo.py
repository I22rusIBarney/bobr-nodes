"""Подписка для mihomo (Clash Meta): Xray JSON-подписка панели → конфиг mihomo.

Шаблон XRAY_JSON с балансировщиком (remnawave.injectHosts) понимают только клиенты на Xray. Ноды за балансировщиком
скрыты, а хосты продавцов живут только в своих Xray JSON-шаблонах — mihomo-клиенты их не видят. Бот берёт у панели
обе подписки пользователя: YAML для mihomo (ваш шаблон Mihomo с правилами и видимыми хостами) и Xray JSON (там
всё, включая скрытые ноды балансировщиков с ключом этого пользователя). Из Xray JSON:
- конфиг с одним сервером — прокси mihomo с тем же названием (заменяет «пустышку» хоста с шаблоном);
- балансировщик — группа url-test с тем же названием, в ней серверы балансировщика.
Остальное — как в YAML панели: правила, DNS, группы шаблона (ссылки на хост по названию остаются верными)."""
from __future__ import annotations

import yaml

from .viaexit import ENTRY, is_exit

PROXY = ('vless', 'vmess', 'trojan', 'shadowsocks', 'hysteria', 'hysteria2', 'wireguard', 'socks', 'http')
TEST_URL = 'https://www.gstatic.com/generate_204'


def _first(lst):
    return lst[0] if isinstance(lst, list) and lst else {}


def _server(ob: dict) -> tuple[str, int, dict]:
    """(адрес, порт, пользователь) из outbound в старом (vnext/servers) или новом плоском формате."""
    s = ob.get('settings') or {}
    node = _first(s.get('vnext')) or _first(s.get('servers')) or s
    user = _first(node.get('users')) or node
    return str(node.get('address') or ''), int(node.get('port') or 0), user


def _transport(st: dict, p: dict) -> None:
    net = {'raw': 'tcp', 'tcp': 'tcp', 'splithttp': 'xhttp'}.get(st.get('network') or 'tcp', st.get('network') or 'tcp')
    if net == 'ws':
        ws = st.get('wsSettings') or {}
        host = ws.get('host') or (ws.get('headers') or {}).get('Host')
        p['network'], p['ws-opts'] = 'ws', {'path': ws.get('path') or '/', **({'headers': {'Host': host}} if host else {})}
    elif net == 'grpc':
        p['network'], p['grpc-opts'] = 'grpc', {'grpc-service-name': (st.get('grpcSettings') or {}).get('serviceName') or ''}
    elif net == 'xhttp':
        x = st.get('xhttpSettings') or st.get('splithttpSettings') or {}
        p['network'] = 'xhttp'
        p['xhttp-opts'] = {k: v for k, v in (('path', x.get('path') or '/'), ('host', x.get('host')), ('mode', x.get('mode'))) if v}
    elif net == 'httpupgrade':
        h = st.get('httpupgradeSettings') or {}
        p['network'], p['ws-opts'] = 'ws', {'path': h.get('path') or '/', 'v2ray-http-upgrade': True,
                                             **({'headers': {'Host': h['host']}} if h.get('host') else {})}
    elif net != 'tcp':
        raise ValueError(f'транспорт {net} mihomo не поддерживает')


def _security(st: dict, p: dict) -> None:
    sec = st.get('security') or 'none'
    if sec == 'tls':
        t = st.get('tlsSettings') or {}
        p['tls'] = True
        if t.get('serverName'):
            p['servername' if p['type'] == 'vless' else 'sni'] = t['serverName']
        if t.get('alpn'):
            p['alpn'] = list(t['alpn'])
        if t.get('fingerprint'):
            p['client-fingerprint'] = t['fingerprint']
        if t.get('allowInsecure'):
            p['skip-cert-verify'] = True
    elif sec == 'reality':
        r = st.get('realitySettings') or {}
        p['tls'] = True
        p['servername'] = r.get('serverName') or ''
        p['client-fingerprint'] = r.get('fingerprint') or 'chrome'
        p['reality-opts'] = {'public-key': r.get('publicKey') or r.get('password') or '', 'short-id': r.get('shortId') or ''}


def outbound_to_proxy(ob: dict, name: str) -> dict:
    """Outbound Xray → прокси mihomo. ValueError — mihomo так не умеет (тогда сервер пропускается)."""
    proto = ob.get('protocol')
    st = ob.get('streamSettings') or {}
    server, port, user = _server(ob)
    if not server or not port:
        raise ValueError('нет адреса или порта')
    if proto == 'vless':
        p = {'name': name, 'type': 'vless', 'server': server, 'port': port, 'uuid': user.get('id'), 'udp': True}
        if user.get('flow'):
            p['flow'] = user['flow']
        enc = user.get('encryption')
        if enc and enc != 'none':
            p['encryption'] = enc
        _transport(st, p)
        _security(st, p)
    elif proto == 'trojan':
        p = {'name': name, 'type': 'trojan', 'server': server, 'port': port, 'password': user.get('password'), 'udp': True}
        _transport(st, p)
        _security(st, p)
    elif proto == 'vmess':
        p = {'name': name, 'type': 'vmess', 'server': server, 'port': port, 'uuid': user.get('id'), 'alterId': 0,
             'cipher': user.get('security') or 'auto', 'udp': True}
        _transport(st, p)
        _security(st, p)
    elif proto == 'shadowsocks':
        p = {'name': name, 'type': 'ss', 'server': server, 'port': port, 'cipher': user.get('method'),
             'password': user.get('password'), 'udp': True}
    elif proto in ('hysteria', 'hysteria2'):
        t = st.get('tlsSettings') or {}
        p = {'name': name, 'type': 'hysteria2', 'server': server, 'port': port,
             'password': (st.get('hysteriaSettings') or {}).get('auth') or user.get('password') or ''}
        if t.get('serverName'):
            p['sni'] = t['serverName']
        if t.get('allowInsecure'):
            p['skip-cert-verify'] = True
        udp = ((st.get('finalmask') or {}).get('udp')) or []
        sal = next((m for m in udp if isinstance(m, dict) and m.get('type') == 'salamander'), None)
        if sal:
            p['obfs'], p['obfs-password'] = 'salamander', (sal.get('settings') or {}).get('password') or ''
    else:
        raise ValueError(f'протокол {proto} не поддерживается')
    return p


def _balancer(cfg: dict) -> dict | None:
    bs = ((cfg.get('routing') or {}).get('balancers')) or []
    return bs[0] if bs else None


def _skipped(name, skip: str) -> bool:
    """Имя совпало с любым словом из списка «общий автовыбор» (как у проверки нод)."""
    n = str(name or '').lower()
    return bool(n) and any(w.strip().lower() in n for w in (skip or '').split(',') if w.strip())


def _drop(proxies: list, groups: list, skip: str) -> tuple[list, list]:
    """Убрать из конфига общий автовыбор пользователя (по имени) и все ссылки на него; пустые группы — тоже."""
    gone = {x.get('name') for x in proxies + groups if _skipped(x.get('name'), skip)}
    if not gone:
        return proxies, groups
    proxies = [p for p in proxies if p.get('name') not in gone]
    groups = [g for g in groups if g.get('name') not in gone]
    while True:
        for g in groups:
            if isinstance(g.get('proxies'), list):
                g['proxies'] = [n for n in g['proxies'] if n not in gone]
        empty = {g['name'] for g in groups if 'proxies' in g and not g['proxies']
                 and not (g.get('include-all') or g.get('include-all-proxies') or g.get('use') or g.get('filter'))}
        if not empty:
            return proxies, groups
        gone |= empty
        groups = [g for g in groups if g.get('name') not in empty]


def merge(base_yaml: str, xray_configs: list[dict], skip: str = '', rset: dict | None = None) -> tuple[str, list[str]]:
    """YAML mihomo от панели + серверы из Xray JSON-подписки. (YAML, что пропущено).
    skip — слова из имён общего автовыбора пользователя: такие группы в конфиг не попадают.
    Группы-балансировщики стран скрыты (hidden): внутри них выбирается сервер с наименьшим пингом."""
    base = yaml.safe_load(base_yaml or '') or {}
    if not isinstance(base, dict):
        base = {}
    proxies = list(base.get('proxies') or [])
    groups = list(base.get('proxy-groups') or [])
    names = {p.get('name') for p in proxies} | {g.get('name') for g in groups}
    skipped: list[str] = []
    added_top: list[str] = []
    chained = False
    for cfg in xray_configs or []:
        if not isinstance(cfg, dict):
            continue
        remark = str(cfg.get('remarks') or '').strip()
        obs = [o for o in cfg.get('outbounds') or [] if o.get('protocol') in PROXY]
        if not remark or not obs or _skipped(remark, skip):
            continue
        bal = _balancer(cfg)
        ends = [o for o in obs if is_exit(o.get('tag'))]
        if ends:  # цепочка «сервер продавца → ваша нода»: выходы подключаются через вход, не отвечает ни один — вход напрямую
            entry = f'{remark} · вход'
            loop = not any(o.get('tag') == ENTRY for o in obs)   # вход выбирает балансировщик продавца
            try:
                outs = [{**outbound_to_proxy(o, f'{remark} · выход {i}'), 'dialer-proxy': entry} for i, o in enumerate(ends, 1)]
                src = [o for o in obs if o not in ends and (loop or o.get('tag') == ENTRY)]
                ins = [outbound_to_proxy(o, f'{entry} {i}' if loop else entry) for i, o in enumerate(src, 1)]
                if not ins:
                    raise ValueError('нет входа')
            except (ValueError, TypeError) as e:
                skipped.append(f'{remark}: {e}')
                continue
            proxies = [p for p in proxies if p.get('name') != remark] + ins + outs
            test = {'url': TEST_URL, 'interval': 60, 'hidden': True}
            if loop:
                groups.append({'name': entry, 'type': 'url-test', **test, 'tolerance': 150, 'proxies': [p['name'] for p in ins]})
            grp = {'name': remark, 'type': 'fallback', **test, 'proxies': [*(p['name'] for p in outs), entry]}
            groups = [g for g in groups if g.get('name') != remark] + [grp]
            if remark not in names:
                added_top.append(remark)
            chained = True
            names |= {remark, entry, *(p['name'] for p in ins + outs)}
            continue
        if len(obs) == 1 and not bal:
            try:
                px = outbound_to_proxy(obs[0], remark)
            except (ValueError, TypeError) as e:
                skipped.append(f'{remark}: {e}')
                continue
            old = next((i for i, p in enumerate(proxies) if p.get('name') == remark), None)
            if old is None:
                proxies.append(px)
                names.add(remark)
                added_top.append(remark)
            elif (proxies[old].get('server'), proxies[old].get('port')) != (px['server'], px['port']):
                proxies[old] = px  # хост с Xray JSON-шаблоном: в YAML панели — «пустышка» с адресом хоста
            continue
        members = []
        for i, ob in enumerate(obs, 1):
            mname = f'{remark} · {ob.get("tag") or i}'
            while mname in names or mname in members:
                mname += "'"
            try:
                proxies.append(outbound_to_proxy(ob, mname))
            except (ValueError, TypeError) as e:
                skipped.append(f'{remark} / {ob.get("tag") or i}: {e}')
                continue
            members.append(mname)
        if not members:
            continue
        proxies = [p for p in proxies if p.get('name') != remark]  # хост-балансировщик в YAML панели — один сервер
        strat = ((bal or {}).get('strategy') or {}).get('type')
        grp = {'name': remark, 'type': 'fallback' if strat == 'fallback' else 'url-test', 'url': TEST_URL,
               'interval': 300, **({} if strat == 'fallback' else {'tolerance': 150}), 'hidden': True, 'proxies': members}
        gi = next((i for i, g in enumerate(groups) if g.get('name') == remark), None)
        if gi is None:
            groups.append(grp)
            if remark not in names:
                added_top.append(remark)
        else:
            groups[gi] = grp
        names.add(remark)
    if added_top:  # новые страны — в первую группу ручного выбора, рядом с остальными серверами
        sel = next((g for g in groups if g.get('type') == 'select' and g.get('name') not in added_top), None)
        if sel is not None:
            sel['proxies'] = list(sel.get('proxies') or []) + [n for n in added_top if n not in (sel.get('proxies') or [])]
        elif not groups or chained and not any(not g.get('hidden') for g in groups):
            groups.insert(0, {'name': 'PROXY', 'type': 'select', 'proxies': added_top})
    proxies, groups = _drop(proxies, groups, skip)
    base['proxies'] = proxies
    base['proxy-groups'] = groups
    if 'rules' not in base:
        base['rules'] = ['MATCH,' + (groups[0]['name'] if groups else 'DIRECT')]
    if rset and rset.get('mihomo'):  # набор «Россия напрямую» — перед правилами шаблона
        from .routing import mihomo_rules
        sel = next((g['name'] for g in groups if g.get('type') == 'select' and not g.get('hidden')), None) or (groups[0]['name'] if groups else '')
        if sel:
            base['rules'] = list(dict.fromkeys([*mihomo_rules(rset, sel), *(base.get('rules') or [])]))
    return yaml.safe_dump(base, allow_unicode=True, sort_keys=False, width=1000), skipped
