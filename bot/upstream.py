"""Подписка продавца → хосты панели группы.

Бот сам забирает подписку продавца, как приложение Happ на вашем устройстве: тот же User-Agent и ваш HWID —
продавец видит вас как своего клиента (устройство и трафик). Серверы из подписки — Xray JSON-конфиги: каждый выбранный
становится Xray JSON-шаблоном хоста в вашей панели (новый хост или уже существующий). По расписанию бот перечитывает
подписку и обновляет шаблоны и адреса привязанных хостов — продавец сменил сервер после бана, у ваших клиентов
новый адрес приходит при следующем обновлении их подписки.

Если продавец отдаёт ссылки (vless://, trojan://…), а не Xray JSON, бот сначала пробует JSON-вариант той же подписки,
затем собирает конфиг из ссылки сам. Зашифрованные для Happ ссылки (happ://crypt…) прочитать нельзя."""
from __future__ import annotations

import base64
import copy
import ipaddress
import json
import re
import socket
import time
import urllib.parse

from .engine import FP, StepError
from .names_en import key as names_key
from .names_en import to_en

UA_DEFAULT = 'Happ/6.4.0'
EVERY_DEFAULT, EVERY_MIN, EVERY_MAX = 60, 10, 1440  # минут между обновлениями
MAX_BODY = 4 * 1024 * 1024
MAX_ITEMS = 200
KEEP = ('remnawave',)  # служебные настройки панели в шаблоне — переносим из старого
PROXY = ('vless', 'vmess', 'trojan', 'shadowsocks', 'hysteria', 'hysteria2', 'wireguard', 'socks', 'http')
HWID_RE = re.compile(r'[A-Za-z0-9._:-]{4,128}')


# ─────────────────────────────── запрос подписки ──

def clean_hwid(v) -> str:
    v = str(v or '').strip()
    if not HWID_RE.fullmatch(v):
        raise ValueError('HWID: 4–128 символов — латиница, цифры, точка, двоеточие, дефис или подчёркивание')
    return v


def clean_url(v) -> str:
    v = str(v or '').strip()
    u = urllib.parse.urlsplit(v)
    if u.scheme not in ('http', 'https') or not u.hostname or any(c in v for c in ' \n\t"\'\\'):
        raise ValueError('Нужна ссылка подписки вида https://sub.example.com/AbC123')
    return v


def mask_url(v: str) -> str:
    """Ссылка подписки — это доступ к ней: в интерфейсе показываем хост и конец пути."""
    u = urllib.parse.urlsplit(v or '')
    tail = (u.path or '').rstrip('/').rsplit('/', 1)[-1]
    return f'{u.scheme}://{u.hostname}/…{tail[-4:]}' if u.hostname else ''


def headers(src: dict) -> dict:
    """Заголовки, как у Happ: User-Agent и HWID устройства (+ ОС и модель, если заданы). По ним панель продавца
    узнаёт вас как своё устройство и считает трафик и лимит устройств."""
    h = {'User-Agent': src.get('ua') or UA_DEFAULT, 'Accept': '*/*', 'x-hwid': src['hwid']}
    for k, hk in (('os', 'x-device-os'), ('os_ver', 'x-ver-os'), ('model', 'x-device-model')):
        if src.get(k):
            h[hk] = str(src[k])[:64]
    return h


def _public_host(host: str) -> bool:
    try:
        addrs = {a[4][0] for a in socket.getaddrinfo(host, None)}
    except (OSError, UnicodeError):
        return False
    return bool(addrs) and all(ipaddress.ip_address(a.split('%')[0]).is_global for a in addrs)


def _get(url: str, hdrs: dict, public_only: bool) -> tuple[int, bytes, dict]:
    import httpx
    if public_only and not _public_host(urllib.parse.urlsplit(url).hostname or ''):
        raise StepError('адрес подписки — не публичный сервер')
    for attempt in range(GET_TRIES):  # продавец иногда отвечает через раз — сбой связи пробуем ещё раз, прежде чем звать это ошибкой
        try:
            with httpx.Client(follow_redirects=True, max_redirects=3, timeout=25) as c:
                with c.stream('GET', url, headers=hdrs) as r:
                    if public_only and r.url.host and not _public_host(r.url.host):
                        raise StepError('подписка перенаправила на не публичный адрес')
                    body = b''
                    for chunk in r.iter_bytes():
                        body += chunk
                        if len(body) > MAX_BODY:
                            raise StepError('подписка больше 4 МБ — это не похоже на подписку')
                    return r.status_code, body, {k.lower(): v for k, v in r.headers.items()}
        except (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError) as e:
            if attempt + 1 < GET_TRIES:
                time.sleep(GET_PAUSE)
                continue
            raise StepError(_net_error(e)) from None
        except httpx.HTTPError as e:
            raise StepError(f'подписка недоступна: {e}') from None
    raise StepError('подписка недоступна')


GET_TRIES, GET_PAUSE = 2, 3


def _net_error(e: Exception) -> str:
    """Сбой связи с продавцом — по-русски и с числом попыток (вместо «timed out»)."""
    import httpx
    tries = f' (попыток: {GET_TRIES})' if GET_TRIES > 1 else ''
    if isinstance(e, httpx.TimeoutException):
        return f'сервер подписки не ответил вовремя{tries} — у продавца сбой или он недоступен с вашего сервера'
    if isinstance(e, httpx.ConnectError):
        return f'не удалось подключиться к серверу подписки{tries}: {e}'
    return f'сервер подписки оборвал соединение{tries}'


def userinfo(h: dict) -> dict:
    """subscription-userinfo: upload, download, total (байты), expire (unix) + название и интервал продавца."""
    out = {}
    for part in (h.get('subscription-userinfo') or '').split(';'):
        k, _, v = part.strip().partition('=')
        if k in ('upload', 'download', 'total', 'expire') and v.strip().isdigit():
            out[k] = int(v.strip())
    title = h.get('profile-title') or ''
    if title.startswith('base64:'):
        try:
            title = base64.b64decode(title[7:] + '==').decode('utf-8', 'replace')
        except ValueError:
            title = ''
    if title:
        out['title'] = title[:80]
    iv = (h.get('profile-update-interval') or '').strip()
    if iv.isdigit():
        out['interval_h'] = int(iv)
    return out


def _b64(s: str) -> str:
    s = s.strip().replace('-', '+').replace('_', '/')
    return base64.b64decode(s + '=' * (-len(s) % 4)).decode('utf-8', 'replace')


def parse_body(raw: bytes) -> tuple[str, list]:
    """('json', [конфиг…]) или ('links', [ссылка…]). StepError — пусто, зашифровано или не подписка."""
    text = raw.decode('utf-8-sig', 'replace').strip()
    if not text:
        raise StepError('подписка пустая')
    if text[0] in '[{':
        try:
            data = json.loads(text)
        except ValueError:
            raise StepError('подписка похожа на JSON, но не читается') from None
        cfgs = data if isinstance(data, list) else [data]
        cfgs = [c for c in cfgs if isinstance(c, dict) and isinstance(c.get('outbounds'), list)]
        if not cfgs:
            raise StepError('в JSON подписки нет Xray-конфигов (outbounds)')
        return 'json', cfgs
    lines = text.splitlines()
    if not any('://' in x for x in lines):
        try:
            lines = _b64(text).splitlines()
        except ValueError:
            raise StepError('подписка не в Xray JSON и не в виде ссылок') from None
    links = [x.strip() for x in lines if '://' in x]
    if any(x.startswith('happ://') for x in links):
        raise StepError('продавец шифрует подписку для Happ (happ://crypt…) — её может прочитать только само приложение. '
                        'Попросите у продавца ссылку без шифрования')
    if not links:
        raise StepError('в подписке нет серверов')
    return 'links', links


def fetch(src: dict, public_only: bool = False) -> dict:
    """Подписка как у Happ: {'configs', 'info', 'kind'}. Ссылки вместо JSON — пробуем JSON-вариант подписки
    (Remnawave отдаёт его по …/v2ray-json и …/json), иначе собираем конфиги из ссылок."""
    hdrs = headers(src)
    code, body, h = _get(src['url'], hdrs, public_only)
    if code in (401, 403, 404):
        raise StepError(f'продавец не отдал подписку (код {code}) — ссылка неверна, подписка отключена или превышен лимит устройств')
    if code >= 400:
        raise StepError(f'сервер подписки ответил кодом {code}')
    kind, items = parse_body(body)
    info = userinfo(h)
    if kind == 'links' and '?' not in src['url']:
        for suffix in ('/v2ray-json', '/json'):
            try:
                c2, b2, h2 = _get(src['url'].rstrip('/') + suffix, hdrs, public_only)
                if c2 == 200:
                    k2, it2 = parse_body(b2)
                    if k2 == 'json':
                        return {'kind': 'json', 'configs': it2, 'info': info or userinfo(h2)}
            except StepError:
                continue
    if kind == 'json':
        return {'kind': 'json', 'configs': items, 'info': info}
    cfgs, skipped = [], []
    for link in items[:MAX_ITEMS]:
        try:
            cfgs.append(link_config(link))
        except (ValueError, KeyError, IndexError) as e:
            skipped.append(f'{link.split("://", 1)[0]}: {e}')
    if not cfgs:
        raise StepError('ни одну ссылку из подписки не удалось превратить в Xray-конфиг' + (f' ({skipped[0]})' if skipped else ''))
    return {'kind': 'links', 'configs': cfgs, 'info': info, 'skipped': skipped}


# ─────────────────────────────── ссылка → Xray JSON ──

def _stream(q: dict, default_security: str = 'none') -> dict:
    g = lambda k, d='': (q.get(k) or [d])[0]  # noqa: E731
    net = {'tcp': 'raw', 'raw': 'raw', 'splithttp': 'xhttp'}.get(g('type', 'tcp'), g('type', 'tcp'))
    sec = g('security', default_security) or 'none'
    st: dict = {'network': net, 'security': sec}
    if sec == 'tls':
        tls = {'serverName': g('sni') or g('peer'), 'fingerprint': g('fp') or FP}
        if g('alpn'):
            tls['alpn'] = urllib.parse.unquote(g('alpn')).split(',')
        if g('allowInsecure') in ('1', 'true'):
            tls['allowInsecure'] = True
        st['tlsSettings'] = {k: v for k, v in tls.items() if v}
    elif sec == 'reality':
        st['realitySettings'] = {k: v for k, v in {'serverName': g('sni'), 'fingerprint': g('fp') or FP, 'publicKey': g('pbk'),
                                                   'shortId': g('sid'), 'spiderX': g('spx')}.items() if v}
        if not st['realitySettings'].get('publicKey'):
            raise ValueError('REALITY без publicKey')
    path, host = urllib.parse.unquote(g('path')), g('host')
    if net == 'ws':
        st['wsSettings'] = {k: v for k, v in {'path': path or '/', 'host': host}.items() if v}
    elif net == 'grpc':
        st['grpcSettings'] = {'serviceName': urllib.parse.unquote(g('serviceName')), 'multiMode': g('mode') == 'multi'}
    elif net == 'xhttp':
        xs = {k: v for k, v in {'path': path or '/', 'host': host, 'mode': g('mode') or 'auto'}.items() if v}
        if g('extra'):
            try:
                xs['extra'] = json.loads(urllib.parse.unquote(g('extra')))
            except ValueError:
                pass
        st['xhttpSettings'] = xs
    elif net == 'httpupgrade':
        st['httpupgradeSettings'] = {k: v for k, v in {'path': path or '/', 'host': host}.items() if v}
    elif net not in ('raw',):
        raise ValueError(f'транспорт {net} не поддерживается')
    return st


def _wrap(outbound: dict, remark: str) -> dict:
    """Конфиг клиента вокруг одного outbound — как простой Xray JSON у Happ."""
    return {
        'remarks': remark,
        'log': {'loglevel': 'warning'},
        'inbounds': [{'tag': 'socks', 'port': 10808, 'listen': '127.0.0.1', 'protocol': 'socks', 'settings': {'udp': True},
                      'sniffing': {'enabled': True, 'destOverride': ['http', 'tls', 'quic'], 'routeOnly': True}},
                     {'tag': 'http', 'port': 10809, 'listen': '127.0.0.1', 'protocol': 'http'}],
        'outbounds': [{**outbound, 'tag': 'proxy'}, {'tag': 'direct', 'protocol': 'freedom'}, {'tag': 'block', 'protocol': 'blackhole'}],
        'routing': {'domainStrategy': 'IPIfNonMatch', 'rules': [{'type': 'field', 'ip': ['geoip:private'], 'outboundTag': 'direct'}]},
    }


def link_config(link: str) -> dict:
    """vless:// trojan:// ss:// vmess:// → Xray JSON-конфиг. ValueError — формат не поддерживается."""
    scheme = link.split('://', 1)[0].lower()
    if scheme == 'vmess':
        v = json.loads(_b64(link[8:].split('#', 1)[0]))
        q = {'type': [v.get('net') or 'tcp'], 'security': [v.get('tls') or 'none'], 'sni': [v.get('sni') or ''],
             'fp': [v.get('fp') or ''], 'alpn': [v.get('alpn') or ''], 'path': [v.get('path') or ''], 'host': [v.get('host') or ''],
             'serviceName': [v.get('path') or '']}
        ob = {'protocol': 'vmess', 'settings': {'vnext': [{'address': v['add'], 'port': int(v['port']),
                                                           'users': [{'id': v['id'], 'alterId': int(v.get('aid') or 0),
                                                                      'security': v.get('scy') or 'auto'}]}]},
              'streamSettings': _stream(q)}
        return _wrap(ob, v.get('ps') or v['add'])
    u = urllib.parse.urlsplit(link)
    remark = urllib.parse.unquote(u.fragment) or u.hostname or ''
    q = urllib.parse.parse_qs(u.query)
    if scheme == 'vless':
        user = {'id': urllib.parse.unquote(u.username or ''), 'encryption': (q.get('encryption') or ['none'])[0]}
        if (q.get('flow') or [''])[0]:
            user['flow'] = q['flow'][0]
        ob = {'protocol': 'vless', 'settings': {'vnext': [{'address': u.hostname, 'port': u.port, 'users': [user]}]},
              'streamSettings': _stream(q)}
    elif scheme == 'trojan':
        ob = {'protocol': 'trojan', 'settings': {'servers': [{'address': u.hostname, 'port': u.port,
                                                              'password': urllib.parse.unquote(u.username or '')}]},
              'streamSettings': _stream(q, 'tls')}
    elif scheme == 'ss':
        if '@' not in u.netloc:  # ss://base64(method:pass@host:port)#имя
            full = _b64(urllib.parse.unquote(link[5:].split('#', 1)[0].split('?', 1)[0]))
            cred, _, hp = full.rpartition('@')
            u = urllib.parse.urlsplit('ss://x@' + hp)
        elif u.password is not None or ':' in urllib.parse.unquote(u.username or ''):  # ss://method:pass@host:port
            cred = urllib.parse.unquote(u.username or '') + (':' + urllib.parse.unquote(u.password) if u.password else '')
        else:  # ss://base64(method:pass)@host:port
            cred = _b64(urllib.parse.unquote(u.username or ''))
        method, _, password = cred.partition(':')
        ob = {'protocol': 'shadowsocks', 'settings': {'servers': [{'address': u.hostname, 'port': u.port, 'method': method,
                                                                   'password': password}]},
              'streamSettings': {'network': 'raw', 'security': 'none'}}
    else:
        raise ValueError(f'{scheme}:// не поддерживается (Xray JSON, vless, vmess, trojan, ss)')
    if not u.hostname or not u.port:
        raise ValueError('нет адреса или порта')
    return _wrap(ob, remark)


# ─────────────────────────────── серверы подписки ──

def main_of(cfg) -> dict | None:
    """Главный сервер конфига: первый прокси-outbound — {tag, protocol, address, port, sni}."""
    for o in (cfg or {}).get('outbounds') or []:
        if not isinstance(o, dict) or o.get('protocol') not in PROXY:
            continue
        stt = o.get('settings') or {}
        srv = ((stt.get('vnext') or stt.get('servers') or [{}]) or [{}])[0] or {}
        rs = o.get('streamSettings') or {}
        sni = (rs.get('realitySettings') or {}).get('serverName') or (rs.get('tlsSettings') or {}).get('serverName') or ''
        return {'tag': o.get('tag') or '', 'protocol': o.get('protocol'), 'address': srv.get('address') or '',
                'port': srv.get('port'), 'sni': sni}
    return None


def norm(s) -> str:
    return ' '.join(str(s or '').split()).casefold()


def placeholder(m: dict | None) -> bool:
    """Заглушка вместо сервера (подписка истекла, лимит устройств): адреса нет или он локальный."""
    a = (m or {}).get('address') or ''
    if not a or a in ('localhost',) or not (m or {}).get('port'):
        return True
    try:
        ip = ipaddress.ip_address(a)
        return ip.is_loopback or ip.is_unspecified or ip.is_private or ip.is_link_local
    except ValueError:
        return False


def items_of(configs: list[dict]) -> list[dict]:
    """Серверы подписки: {key, remark, main, config, stub}. Ключ — название сервера у продавца (оно обычно не меняется,
    когда меняется адрес); одинаковые названия различаем номером."""
    out, seen = [], {}
    for i, c in enumerate(configs[:MAX_ITEMS]):
        m = main_of(c)
        remark = str(c.get('remarks') or c.get('remark') or (m or {}).get('address') or f'сервер {i + 1}')[:100]
        k = norm(remark)
        seen[k] = seen.get(k, 0) + 1
        key = k if seen[k] == 1 else f'{k} #{seen[k]}'
        out.append({'key': key, 'remark': remark, 'main': m, 'config': c, 'stub': placeholder(m)})
    return out


HEAD_RE = re.compile(r'[⬇↓▼🔽]|[-—–=_•·*]{3,}')
MAX_AUTO = 30                      # столько новых серверов за одно чтение: продавец мог прислать мусор
GONE_HIDE = 24 * 3600              # сервера нет у продавца столько — хост, добавленный автоматически, выключаем


def is_head(it: dict) -> bool:
    """Строка-заголовок («⬇️ Обходы белых списков ⬇️») или другая запись без сервера."""
    return bool(it['stub'] or HEAD_RE.search(it['remark']))


def sections(items: list[dict]) -> list[dict]:
    """Разделы подписки: [{key — заголовок, name, keys — серверы до следующего заголовка}]; первый — вся подписка."""
    out = [{'key': '', 'name': 'Вся подписка', 'keys': [it['key'] for it in items if not is_head(it)]}]
    cur = None
    for it in items:
        if is_head(it):
            cur = {'key': it['key'], 'name': it['remark'], 'keys': []}
            out.append(cur)
        elif cur:
            cur['keys'].append(it['key'])
    return [s for s in out if s['keys']]


def auto_picks(src: dict, items: list[dict], remarks: set[str], en: bool = False) -> tuple[list[dict], str]:
    """Новые серверы из выбранного раздела — что добавить и под каким именем. Второе — что не так с разделом."""
    au = src.get('auto') or {}
    if not au.get('on'):
        return [], ''
    sec = next((s for s in sections(items) if s['key'] == (au.get('section') or '')), None)
    if not sec:
        return [], f'раздела «{au.get("name") or au.get("section")}» больше нет в подписке — новые серверы не добавляю, выберите раздел заново'
    have = {ln['key'] for ln in src.get('links') or []} | set(src.get('ignored') or [])
    out, taken, n = [], set(remarks), 0
    names = {it['key']: it['remark'] for it in items}
    for k in sec['keys']:
        if k in have:
            continue
        name = ''
        if au.get('title'):
            while not name or name in taken:
                n += 1
                name = f'{au["title"]} {n}'
            taken.add(name)
        elif en:
            name = ((src.get('prefix') or '') + to_en(names[k]))[:100]
        out.append({'key': k, 'host': '', 'name': name, **({'inbound': au['inbound']} if own_inbound(au.get('inbound')) else {})})
    return out[:MAX_AUTO], ''


def view(it: dict) -> dict:
    m = it.get('main') or {}
    r = (it['config'].get('routing') or {})
    return {'key': it['key'], 'remark': it['remark'], 'en': to_en(it['remark']), 'stub': it['stub'],
            'main': {k: m.get(k) for k in ('protocol', 'address', 'port', 'sni')} if m else None,
            'outbounds': len(it['config'].get('outbounds') or []), 'rules': len(r.get('rules') or [])}


# ─────────────────────────────── панель ──

def tpl_name(sid: int, remark: str, taken: set[str]) -> str:
    """Имя шаблона в панели: латиница и цифры (панель строга к именам), уникальное."""
    slug = re.sub(r'[^A-Za-z0-9]+', '-', to_en(remark)).strip('-')[:28]   # «Германия» → Up7-Germany, не просто Up7
    base = f'Up{sid}' + (f'-{slug}' if slug else '')
    name, n = base, 1
    while name in taken:
        n += 1
        name = f'{base}-{n}'
    taken.add(name)
    return name


def template_json(cfg: dict, old: dict | None) -> dict:
    """Конфиг продавца — в шаблон как есть: без «remnawave» панель добавила бы свой второй «proxy» (см. hosttpl.verbatim)."""
    from .hosttpl import verbatim
    from .viaexit import is_chain
    if is_chain(old):  # сервер шёл через вашу ноду, а теперь напрямую: её подстановку не переносим
        old = {k: v for k, v in old.items() if k != 'remnawave'}
    return verbatim(cfg, old)


def suggest(items: list[dict], hosts: list[dict], tpls: dict[str, dict]) -> dict[str, str]:
    """Какие серверы подписки уже есть в панели: хост с Xray JSON-шаблоном, у которого тот же главный сервер
    (адрес и порт) или то же название. Только однозначные совпадения."""
    cand = []
    for h in hosts:
        t = tpls.get(h.get('xrayJsonTemplateUuid') or '')
        if t and t.get('templateType') == 'XRAY_JSON':
            cand.append((h, main_of(t.get('templateJson')) or {}))
    out, used = {}, set()
    for it in items:
        m = it.get('main') or {}
        for same in (lambda h, c: m.get('address') and c.get('address') == m.get('address') and c.get('port') == m.get('port'),
                     lambda h, c: norm(h.get('remark')) == it['key']):
            hit = [h['uuid'] for h, c in cand if same(h, c) and h['uuid'] not in used]
            if len(hit) == 1:
                out[it['key']] = hit[0]
                used.add(hit[0])
                break
            if len(hit) > 1:
                break
    return out


def ensure_squads(panel, inbound_uuid: str, squads: list[str], log) -> None:
    for sq in squads:
        cur = panel.call('GET', f'/api/internal-squads/{sq}')
        ids = [i['uuid'] for i in cur.get('inbounds', [])]
        if inbound_uuid not in ids:
            panel.call('PATCH', '/api/internal-squads', {'uuid': sq, 'inbounds': ids + [inbound_uuid]})
            log(f'панель: inbound добавлен в сквад «{cur.get("name", sq)}»')


def own_inbound(v) -> dict | None:
    """Профиль и inbound, выбранные для сервера или автодобавления; None — как у подписки."""
    v = v if isinstance(v, dict) else {}
    a, b = str(v.get('profile') or '')[:64], str(v.get('inbound') or '')[:64]
    return {'profile': a, 'inbound': b} if a and b else None


def default_squads(panel, src: dict, picks: list[dict], log) -> None:
    """Сквады подписки получают её inbound — только если на него и правда встают новые хосты. Свой профиль, выбранный для сервера, в сквады
    не добавляем: кому его видеть, решили в панели."""
    ib = (src.get('inbound') or {}).get('inbound')
    if ib and src.get('squads') and any(not pk.get('host') and (pk.get('inbound') or {}).get('inbound', ib) == ib for pk in picks):
        ensure_squads(panel, ib, src['squads'], log)


def link_items(panel, src: dict, picks: list[dict], items: list[dict], log) -> tuple[list[dict], list[str]]:
    """Выбранные серверы → хосты. picks: [{key, host: uuid существующего хоста | ''}]; '' — новый хост
    на inbound источника. Возвращает новые записи src['links'] ([{key, remark, host, tpl, created}]) и ошибки по серверам:
    ошибка одного сервера не теряет уже созданные хосты остальных."""
    out, errors = [], []
    hosts = {h['uuid']: h for h in panel.call('GET', '/api/hosts')}
    tpls = {t['uuid']: t for t in panel.templates()}  # панель отдаёт шаблоны по одному — читаем один раз на все серверы
    ctx = {'hosts': hosts, 'tpls': tpls, 'taken': {t['name'] for t in tpls.values()}, 'used_tpl': {}}
    for h in hosts.values():
        if h.get('xrayJsonTemplateUuid'):
            ctx['used_tpl'].setdefault(h['xrayJsonTemplateUuid'], []).append(h['uuid'])
    for pk in picks:
        try:
            out += _link(panel, src, [pk], items, log, ctx)
        except StepError as e:
            errors.append(str(e))
            log(f'⚠️ {e}')
    return out, errors


def _link(panel, src: dict, picks: list[dict], items: list[dict], log, ctx: dict) -> list[dict]:
    by_key = {it['key']: it for it in items}
    hosts, tpls, taken, used_tpl = ctx['hosts'], ctx['tpls'], ctx['taken'], ctx['used_tpl']
    out = []
    for pk in picks:
        it = by_key.get(pk.get('key'))
        if not it:
            raise StepError(f'«{pk.get("key")}» больше нет в подписке — обновите список')
        if it['stub']:
            raise StepError(f'«{it["remark"]}» — заглушка без сервера (подписка истекла или устройство не принято)')
        m = it['main'] or {}
        hu = pk.get('host') or ''
        if hu:
            h = hosts.get(hu)
            if not h:
                raise StepError(f'«{it["remark"]}»: выбранного хоста больше нет в панели')
            tu = h.get('xrayJsonTemplateUuid') or ''
            t = tpls.get(tu)
            if t and t.get('templateType') == 'XRAY_JSON' and len(used_tpl.get(tu, [])) == 1:
                panel.call('PATCH', '/api/subscription-templates', {'uuid': tu, 'templateJson': template_json(it['config'], t.get('templateJson'))})
                log(f'«{h.get("remark", "")}» ← {it["remark"]}: шаблон «{t["name"]}» обновлён')
            else:  # у хоста нет своего шаблона (или он общий) — заводим хосту свой
                name = tpl_name(src['id'], it['remark'], taken)
                t = panel.call('POST', '/api/subscription-templates', {'name': name, 'templateType': 'XRAY_JSON'})
                panel.call('PATCH', '/api/subscription-templates', {'uuid': t['uuid'], 'templateJson': template_json(it['config'], None)})
                panel.call('PATCH', '/api/hosts', {'uuid': hu, 'xrayJsonTemplateUuid': t['uuid']})
                tu = t['uuid']
                log(f'«{h.get("remark", "")}» ← {it["remark"]}: свой шаблон «{name}»')
            patch = {}
            if m.get('address') and (h.get('address'), h.get('port')) != (m['address'], m.get('port')):
                patch.update(address=m['address'], port=int(m.get('port') or 443))
            if pk.get('name') and pk['name'] != h.get('remark'):
                patch['remark'] = pk['name'][:100]
                log(f'«{h.get("remark", "")}» переименован в «{patch["remark"]}»')
            if patch:
                panel.call('PATCH', '/api/hosts', {'uuid': hu, **patch})
            out.append({'key': it['key'], 'remark': it['remark'], 'host': hu, 'tpl': tu, 'created': False})
            continue
        ib = pk.get('inbound') or src.get('inbound') or {}
        if not ib.get('profile') or not ib.get('inbound'):
            raise StepError('для новых хостов выберите профиль')
        name = tpl_name(src['id'], it['remark'], taken)
        t = panel.call('POST', '/api/subscription-templates', {'name': name, 'templateType': 'XRAY_JSON'})
        panel.call('PATCH', '/api/subscription-templates', {'uuid': t['uuid'], 'templateJson': template_json(it['config'], None)})
        body = {'inbound': {'configProfileUuid': ib['profile'], 'configProfileInboundUuid': ib['inbound']},
                'remark': pk.get('name') or (src.get('prefix') or '') + it['remark'], 'address': m.get('address'), 'port': int(m.get('port') or 443),
                'xrayJsonTemplateUuid': t['uuid']}
        body['remark'] = body['remark'][:100]
        created = panel.call('POST', '/api/hosts', body)
        if created.get('xrayJsonTemplateUuid') != t['uuid']:
            panel.call('PATCH', '/api/hosts', {'uuid': created['uuid'], 'xrayJsonTemplateUuid': t['uuid']})  # панель не привязала шаблон
        log(f'панель: хост «{body["remark"]}» создан (шаблон «{name}»)')
        out.append({'key': it['key'], 'remark': it['remark'], 'host': created['uuid'], 'tpl': t['uuid'], 'created': True})
    return out


def rename_hosts(panel, src: dict, names: list[dict], log) -> list[str]:
    """Переименовать хосты подписки в панели: [{host, name}]. Только хосты, которые обновляются из этой подписки;
    при обновлениях бот названия не трогает — какое дали, такое и останется."""
    mine = {ln['host'] for ln in src.get('links') or []}
    hosts = {h['uuid']: h for h in panel.call('GET', '/api/hosts')}
    done = []
    for x in names:
        hu, name = x.get('host'), (x.get('name') or '').strip()[:100]
        if hu not in mine:
            raise StepError('этот хост не из подписки')
        h = hosts.get(hu)
        if not h:
            raise StepError('хоста больше нет в панели')
        if not name or name == h.get('remark'):
            continue
        panel.call('PATCH', '/api/hosts', {'uuid': hu, 'remark': name})
        log(f'«{h.get("remark", "")}» → «{name}»')
        done.append(name)
    return done


def sync(panel, src: dict, items: list[dict], log, shape=None) -> dict:
    """Перенести свежую подписку в привязанные хосты: содержимое шаблона и адрес хоста. Пропавший у продавца сервер
    хост не трогает — о нём только сообщаем. shape — наложить свой роутинг на конфиг продавца (routing.shape). Сервер переименовали, но адрес тот же — узнаём по адресу."""
    by_key = {it['key']: it for it in items}
    linked = {ln['key'] for ln in src.get('links') or []}
    hosts = {h['uuid']: h for h in panel.call('GET', '/api/hosts')}
    tpls = {t['uuid']: t for t in panel.templates()}
    res = {'via': [], 'via_skip': [], 'via_bad': [], 'via_off': [], 'via_used': [], 'via_error': '',
           'updated': [], 'updated_hosts': [], 'same': 0, 'missing': [], 'stub': [], 'gone': [], 'gone_keys': [],
           'renamed': [], 'hidden': [], 'returned': []}
    from . import viaexit
    exit_ = []
    if viaexit.hosts_of(src):  # трафик считают ваши ноды: они — последнее звено за сервером продавца
        try:
            got = viaexit.ensure(panel, src, log)
            exit_ = list(got['copies'].values())
            res['via_bad'], res['via_off'] = list(got['bad'].values()), got['off']
            res['via_used'] = list(got['copies'])
        except viaexit.NoExit as e:  # без выхода клиенты остались бы без серверов — пускаем напрямую и сообщаем
            res['via_error'], res['via_off'] = str(e), e.off
            log(f'через ваш сервер не получилось: {e} — серверы продавца работают напрямую')
    raw = dict(src.get('via_raw') or {})  # конфиги продавца без цепочки: понадобятся, если выход пропадёт, а продавец не ответит
    links = []
    for ln in src.get('links') or []:
        h, t = hosts.get(ln['host']), tpls.get(ln['tpl'])
        if not h or not t:
            res['gone'].append(ln['remark'])
            res['gone_keys'].append(ln['key'])
            log(f'«{ln["remark"]}»: хоста или шаблона больше нет в панели — больше не обновляю')
            continue
        it = by_key.get(ln['key'])
        if not it:  # переименовали: тот же адрес и порт у сервера, который ещё ни к чему не привязан
            m0 = main_of(t.get('templateJson')) or {}
            same = [x for x in items if x['key'] not in linked and (x['main'] or {}).get('address') == m0.get('address')
                    and (x['main'] or {}).get('port') == m0.get('port') and m0.get('address')]
            if len(same) == 1:
                it = same[0]
                res['renamed'].append(f'{ln["remark"]} → {it["remark"]}')
                ln = {**ln, 'key': it['key'], 'remark': it['remark']}
                linked.add(it['key'])
        if not it:
            res['missing'].append(ln['remark'])
            if ln.get('auto'):  # добавлен автоматически — и убираем из подписки клиентов сами, когда продавец его снял
                ln = {**ln, 'gone_at': ln.get('gone_at') or time.time()}
                if time.time() - ln['gone_at'] > GONE_HIDE and not ln.get('off') and not h.get('isDisabled'):
                    panel.call('PATCH', '/api/hosts', {'uuid': h['uuid'], 'isDisabled': True})
                    ln['off'] = True
                    res['hidden'].append(h.get('remark') or ln['remark'])
                    log(f'«{h.get("remark", "")}»: продавец убрал сервер больше суток назад — хост выключен')
            links.append(ln)
            continue
        if ln.get('gone_at') and not it['stub']:
            if ln.get('off') and h.get('isDisabled'):
                panel.call('PATCH', '/api/hosts', {'uuid': h['uuid'], 'isDisabled': False})
                res['returned'].append(h.get('remark') or it['remark'])
                log(f'«{h.get("remark", "")}»: сервер снова есть у продавца — хост включён')
            ln = {k: v for k, v in ln.items() if k not in ('gone_at', 'off')}
        if it['stub']:  # продавец отдал заглушку — рабочий конфиг не затираем
            res['stub'].append(it['remark'])
            links.append(ln)
            continue
        conf = shape(it['config']) if shape else it['config']
        new = template_json(conf, t.get('templateJson'))
        if exit_:
            try:
                new = viaexit.chain(conf, exit_)
                res['via'].append(h['uuid'])
                raw[t['uuid']] = conf
            except StepError as e:
                res['via_skip'].append(f'{h.get("remark") or it["remark"]} ({e})')
                log(f'«{h.get("remark", "")}»: через ваш сервер не пустить — {e}')
        changed = False
        if h.get('xrayJsonTemplateUuid') != t['uuid']:  # шаблон у хоста сбросили (перенос хостов, правка в панели) — вернуть
            panel.call('PATCH', '/api/hosts', {'uuid': h['uuid'], 'xrayJsonTemplateUuid': t['uuid']})
            log(f'«{h.get("remark", "")}»: шаблон «{t.get("name", "")}» снова привязан к хосту')
            changed = True
        if new != t.get('templateJson'):
            panel.call('PATCH', '/api/subscription-templates', {'uuid': t['uuid'], 'templateJson': new})
            changed = True
        m = it['main'] or {}
        if m.get('address') and (h.get('address'), h.get('port')) != (m['address'], m.get('port')):
            panel.call('PATCH', '/api/hosts', {'uuid': h['uuid'], 'address': m['address'], 'port': int(m.get('port') or 443)})
            log(f'«{h.get("remark", "")}»: адрес {h.get("address")}:{h.get("port")} → {m["address"]}:{m.get("port")}')
            changed = True
        if changed:
            res['updated'].append(h.get('remark') or it['remark'])
            res['updated_hosts'].append(h['uuid'])
            log(f'«{h.get("remark", "")}» ← {it["remark"]}: обновлён')
        else:
            res['same'] += 1
        links.append(ln)
    if exit_:
        viaexit.rechain(panel, raw, exit_, log)
        viaexit.cleanup(panel, src['id'], log, exit_)
    elif 'via' in src:  # выключили или не вышло: скрытые копии больше не нужны
        viaexit.unchain(panel, raw, log)
        viaexit.cleanup(panel, src['id'], log)
        raw = {}
    res['via_raw'] = {k: v for k, v in raw.items() if k in tpls}
    res['links'] = links
    fresh = [it for it in items if it['key'] not in linked and it['key'] not in set(src.get('ignored') or []) and not it['stub']]
    res['new'], res['new_keys'] = [it['remark'] for it in fresh], [it['key'] for it in fresh]
    return res


def viaexit_cleanup(panel, src: dict, log) -> None:
    if 'via' in src:
        from . import viaexit
        viaexit.cleanup(panel, src['id'], log)


def unlink(panel, src: dict, log, drop: bool) -> int:
    """Источник удалён: drop — убрать хосты и шаблоны, которые бот создал для него (привязанные к вашим хостам — оставить)."""
    if src.get('via_raw'):  # серверы продавца шли через вашу ноду: оставшимся хостам — прямые конфиги
        from . import viaexit
        viaexit.unchain(panel, src['via_raw'], log)
    if not drop:
        if 'via' in src:
            viaexit_cleanup(panel, src, log)
        return 0
    n = 0
    hosts = {h['uuid'] for h in panel.call('GET', '/api/hosts')}
    for ln in src.get('links') or []:
        if not ln.get('created'):
            continue
        if ln['host'] in hosts:
            panel.call('DELETE', f'/api/hosts/{ln["host"]}')
            n += 1
        try:
            panel.call('DELETE', f'/api/subscription-templates/{ln["tpl"]}')
        except StepError as e:
            log(f'шаблон «{ln["remark"]}»: {e}')
        log(f'«{ln["remark"]}»: хост и шаблон убраны')
    viaexit_cleanup(panel, src, log)
    return n


def detach(panel, links: list[dict], log) -> dict:
    """Отвязать серверы и убрать их из подписок клиентов: созданный ботом хост удаляем вместе с шаблоном, ваш — выключаем."""
    hosts = {h['uuid']: h for h in panel.call('GET', '/api/hosts')}
    out = {'removed': [], 'disabled': []}
    for ln in links:
        h = hosts.get(ln['host'])
        if not h:
            continue
        name = h.get('remark') or ln.get('remark') or ''
        if not ln.get('created'):
            if not h.get('isDisabled'):
                panel.call('PATCH', '/api/hosts', {'uuid': h['uuid'], 'isDisabled': True})
            out['disabled'].append(name)
            log(f'«{name}»: хост выключен')
            continue
        _drop_host(panel, hosts, h, name, ln.get('tpl') or '', log)
        out['removed'].append(name)
    return out


def _drop_host(panel, hosts: dict, h: dict, name: str, tpl: str, log) -> None:
    """Удалить хост и его шаблон; шаблон, который нужен ещё какому-то хосту, остаётся."""
    panel.call('DELETE', f'/api/hosts/{h["uuid"]}')
    hosts.pop(h['uuid'], None)
    if tpl and not any(o.get('xrayJsonTemplateUuid') == tpl for o in hosts.values()):
        try:
            panel.call('DELETE', f'/api/subscription-templates/{tpl}')
        except StepError as e:
            log(f'шаблон «{name}»: {e}')
    log(f'«{name}»: хост убран из панели')


def leftovers(panel, linked_hosts: set[str]) -> list[dict]:
    """Хосты, которые остались после отвязки: шаблон заведён ботом для подписки продавца (Up<номер>…), но ни одна
    подписка хост больше не обновляет. Содержимое шаблонов не нужно — хватает списка с именами."""
    ours = {t['uuid'] for t in panel.call('GET', '/api/subscription-templates')['templates']
            if t.get('templateType') == 'XRAY_JSON' and re.fullmatch(r'Up\d+(-.*)?', t.get('name') or '')}
    return [{'uuid': h['uuid'], 'name': h.get('remark') or '', 'address': h.get('address') or '', 'off': bool(h.get('isDisabled')),
             'tpl': h['xrayJsonTemplateUuid']} for h in panel.call('GET', '/api/hosts')
            if h.get('xrayJsonTemplateUuid') in ours and h['uuid'] not in linked_hosts]


def drop_leftovers(panel, linked_hosts: set[str], uuids: list[str], log) -> list[str]:
    """Убрать выбранные из оставшихся. Список сверяем заново: хост могли тем временем снова привязать."""
    left = {x['uuid']: x for x in leftovers(panel, linked_hosts)}
    hosts = {h['uuid']: h for h in panel.call('GET', '/api/hosts')}
    done = []
    for u in uuids:
        x = left.get(u)
        if x and u in hosts:
            _drop_host(panel, hosts, hosts[u], x['name'], x['tpl'], log)
            done.append(x['name'])
    return done


def clean_every(v) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ValueError('Как часто обновлять: число минут') from None
    if n == 0:  # только когда хост перестал открываться из России (по чекерам), без расписания
        return 0
    if not EVERY_MIN <= n <= EVERY_MAX:
        raise ValueError(f'Как часто обновлять: от {EVERY_MIN} минут до {EVERY_MAX // 60} часов')
    return n


def due(src: dict, now: float | None = None) -> bool:
    if src.get('paused'):
        return False
    every = int(src['every']) if src.get('every') is not None else EVERY_DEFAULT
    if every == 0:
        return False
    return (now or time.time()) - float(src.get('last_try') or 0) >= every * 60


# ─────────────────────────────── обновление по расписанию ──

DOWN_COOLDOWN = 10 * 60  # хост не открывается из России — перечитываем подписку не чаще раза в 10 минут


def linked(src: dict, host_uuid: str) -> dict | None:
    return next((ln for ln in src.get('links') or [] if ln.get('host') == host_uuid), None)


class Upstreams:
    """Фоновое обновление подписок продавцов: раз в минуту смотрим, чья пора, и переносим свежую подписку в хосты."""

    def __init__(self, store, notify, admins=()):
        import asyncio
        self.store, self.notify, self.admins = store, notify, set(admins)
        self.locks: dict[int, asyncio.Lock] = {}
        self.via_seen: dict[int, float] = {}

    async def run(self) -> None:
        import asyncio
        import logging
        await asyncio.sleep(30)
        while True:
            for src in self.store.upstreams():
                if due(src) or await self.via_changed(src):
                    try:
                        await self.refresh(src['id'])
                    except Exception:  # noqa: BLE001 — одна подписка не останавливает остальные
                        logging.getLogger(__name__).exception('upstream %s', src['id'])
            await asyncio.sleep(60)

    async def via_changed(self, src: dict, now: float | None = None) -> bool:
        """Раз в 5 минут — тот ли ещё выход у цепочки: ноду могли удалить или сменить ей порт, и ждать расписания нельзя."""
        import asyncio
        from . import viaexit
        now = now or time.time()
        if not viaexit.hosts_of(src) or now - self.via_seen.get(src['id'], 0) < 300:
            return False
        self.via_seen[src['id']] = now
        prof = self.store.profile(int(src['pid']))
        try:
            return bool(prof) and await asyncio.to_thread(lambda: viaexit.drift(self.panel(prof), src))
        except StepError:
            return False

    def source_of(self, pid: int, host_uuid: str) -> dict | None:
        """Подписка, из которой обновляется этот хост."""
        return next((x for x in self.store.upstreams(pid) if not x.get('paused') and linked(x, host_uuid)), None)

    async def on_host_down(self, prof: dict, host_uuid: str, now: float | None = None) -> str:
        """Чекеры в России не открывают хост продавца — сразу перечитать подписку (не чаще раза в 10 минут).
        Продавец уже сменил сервер — хост обновится; нет — один раз сообщаем и ждём следующей проверки."""
        import html
        src = self.source_of(prof['id'], host_uuid)
        if not src:
            return ''
        now = now or time.time()
        if now - float(src.get('last_try') or 0) < DOWN_COOLDOWN:
            return 'wait'
        ln = linked(src, host_uuid)
        res = await self.refresh(src['id'])
        src = self.store.upstream(src['id']) or src
        said = set(src.get('down_said') or [])
        name = html.escape(ln.get('remark') or '')
        head = f'🧾 Подписка <b>{html.escape(src.get("name") or mask_url(src["url"]))}</b> · {html.escape(prof["name"])}'
        if res.get('ok') and host_uuid in (res.get('updated_hosts') or []):
            if host_uuid in said:
                said.discard(host_uuid)
                src['down_said'] = sorted(said)
                self.store.save_upstream(src)
            return 'updated'
        if host_uuid not in said:
            said.add(host_uuid)
            src['down_said'] = sorted(said)
            self.store.save_upstream(src)
            why = f'подписку прочитать не удалось: {html.escape(res.get("error") or "")}' if not res.get('ok') \
                else 'у продавца пока прежний сервер'
            await self.notify.emit('upstream.problem', f'{head}\n🔴 «{name}» не открывается из России. Перечитал подписку продавца — {why}. '
                                   'Буду перечитывать каждые 10 минут, пока сервер не заработает.', prof)
        return 'same'

    def on_host_up(self, prof: dict, host_uuid: str) -> None:
        src = self.source_of(prof['id'], host_uuid)
        if src and host_uuid in (src.get('down_said') or []):
            src['down_said'] = [x for x in src['down_said'] if x != host_uuid]
            self.store.save_upstream(src)

    def panel(self, prof: dict):
        from . import engine
        return engine.Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers'))

    def public_only(self, prof: dict) -> bool:
        from . import services as svc
        return svc.tenant_group(self.store, prof, self.admins)

    def save_result(self, base: dict, src: dict) -> None:
        """Записать итог обновления поверх нынешней записи: пока подписка читалась (до минуты), её могли переименовать,
        поставить на паузу, привязать новые серверы или отвязать старые."""
        cur = self.store.upstream(src['id'])
        if not cur:
            return
        out = {**cur, **{k: v for k, v in src.items() if k != 'links' and base.get(k) != v}}
        if src.get('links') != base.get('links'):
            was, new = {ln['host'] for ln in base.get('links') or []}, {ln['host']: ln for ln in src.get('links') or []}
            out['links'] = [new.get(ln['host']) if ln['host'] in was else ln for ln in cur.get('links') or []
                            if ln['host'] in new or ln['host'] not in was]
        self.store.save_upstream(out)

    async def add_new(self, prof: dict, src: dict, items: list[dict], lines: list[str]) -> tuple[list[str], str]:
        """Новые серверы из выбранного раздела → хосты. Привязки пишем в базу сразу: сорвётся дальше обновление —
        созданные хосты не потеряются и второй раз не появятся. Дополняет src['links']."""
        import asyncio
        from . import engine

        now = (self.store.upstream(src['id']) or src).get('links') or []   # пока читалась подписка, серверы могли добавить руками

        def run():
            with engine.PANEL_LOCK:
                pl = self.panel(prof)
                picks, err = auto_picks({**src, 'links': [*(src.get('links') or []), *now]}, items, {h.get('remark') for h in pl.call('GET', '/api/hosts')},
                                        self.store.get(names_key(src.get('created_by'))) == '1')
                if not picks:
                    return [], [], err
                default_squads(pl, src, picks, lines.append)
                new, errors = link_items(pl, src, picks, items, lines.append)
                named = {pk['key']: pk['name'] for pk in picks}
                return [{**ln, 'auto': True} for ln in new], [named.get(ln['key']) or (src.get('prefix') or '') + ln['remark'] for ln in new], '; '.join(errors)
        new, names, err = await asyncio.to_thread(run)
        if new:
            cur = self.store.upstream(src['id'])
            if cur:
                cur['links'] = [*(cur.get('links') or []), *new]
                self.store.save_upstream(cur)
            src['links'] = [*(src.get('links') or []), *new]
        return names, err

    async def refresh(self, sid: int, by_user: bool = False) -> dict:
        """Забрать подписку и обновить привязанные хосты. Итог: {ok, error | updated, same, missing, new, …, log}."""
        import asyncio
        import html
        from . import engine
        from . import routing
        from .pcache import CACHE
        lock = self.locks.setdefault(int(sid), asyncio.Lock())
        async with lock:
            src = self.store.upstream(sid)
            prof = self.store.profile(int(src['pid'])) if src else None
            if not src or not prof:
                return {'ok': False, 'error': 'подписки или группы больше нет', 'log': []}
            now = time.time()
            src['last_try'] = now
            self.store.save_upstream(src)
            base = copy.deepcopy(src)
            lines: list[str] = []
            added, auto_err = [], ''
            head = f'🧾 Подписка <b>{html.escape(src.get("name") or mask_url(src["url"]))}</b> · {html.escape(prof["name"])}'
            try:
                data = await asyncio.to_thread(fetch, src, self.public_only(prof))
                items = items_of(data['configs'])
                if items and all(it['stub'] for it in items):
                    raise StepError('продавец отдал только заглушки без серверов — подписка истекла или устройство (HWID) не принято')

                if (src.get('auto') or {}).get('on'):
                    added, auto_err = await self.add_new(prof, src, items, lines)
                    base = copy.deepcopy(src)

                def run():
                    with engine.PANEL_LOCK:
                        return sync(self.panel(prof), src, items, lines.append, routing.shape(prof, lines.append))
                res = await asyncio.to_thread(run)
            except StepError as e:
                err = str(e)
                said = src.get('error')
                src.update(error=err, log=lines[-30:])
                if 'via' in src:
                    from . import viaexit

                    def fix():
                        with engine.PANEL_LOCK:
                            return viaexit.rescue(self.panel(prof), src, lines.append)
                    try:
                        why, off = await asyncio.to_thread(fix)
                        if why or not viaexit.hosts_of(src):
                            src['via_state'] = {'via': [], 'via_skip': [], 'via_bad': [], 'via_error': why, 'off': off, 'used': []}
                            src['via_raw'] = {}
                            CACHE.drop(prof['id'])
                        if why and why != src.get('said_via'):
                            src['said_via'] = why
                            await self.notify.emit('upstream.problem', f'{head}\n🔀 серверы продавца снова напрямую, трафик не считается — {html.escape(why)}', prof)
                    except StepError as e2:
                        lines.append(f'панель: {e2}')
                self.save_result(base, src)
                if said != err and not by_user:
                    await self.notify.emit('upstream.problem', f'{head}\n⚠️ {html.escape(err)}\nХосты не тронуты — у клиентов прежние серверы.', prof)
                return {'ok': False, 'error': err, 'log': lines}
            was_err = bool(src.get('error'))
            src.update(links=res['links'], error='', last_ok=now, info=data['info'], count=len(items),
                       kind=data['kind'], skipped=data.get('skipped') or [], log=lines[-30:],
                       last={k: res[k] for k in ('updated', 'same', 'missing', 'stub', 'gone', 'renamed', 'new', 'new_keys')},
                       via_state={k: res.get(k) for k in ('via', 'via_skip', 'via_bad', 'via_error')} | {'off': res.get('via_off') or [], 'used': res.get('via_used') or []},
                       **({'via_raw': res['via_raw']} if 'via' in src else {}))
            msgs = []
            if (src.get('auto') or {}).get('on') and res.get('gone_keys'):  # хост удалили в панели — сам его заново не добавляю
                src['ignored'] = list(dict.fromkeys([*(src.get('ignored') or []), *res['gone_keys']]))[-500:]
            if was_err and not by_user:
                msgs.append('✅ подписка снова читается')
            if res['updated'] and not by_user:
                await self.notify.emit('upstream.update', f'{head}\n🔄 обновлены хосты: {html.escape(", ".join(res["updated"]))}', prof)
            bad = '; '.join(filter(None, [
                f'трафик не считается, серверы работают напрямую — {res["via_error"]}' if res.get('via_error') else '',
                'без учёта, напрямую: ' + ', '.join(res['via_skip']) if res.get('via_skip') else '',
                'не используются выходы: ' + '; '.join(res['via_bad']) if res.get('via_bad') else '']))
            if bad and bad != src.get('said_via'):
                msgs.append(f'🔀 учёт трафика через ваши серверы: {bad}')
            src['said_via'] = bad
            if added:
                msgs.append('➕ добавлены новые серверы продавца: ' + ', '.join(added))
            if auto_err and auto_err != src.get('said_auto'):
                msgs.append('⚠️ автодобавление: ' + auto_err)
            src['said_auto'] = auto_err
            if res.get('hidden'):
                msgs.append('🙈 продавец убрал серверы больше суток назад — хосты выключены: ' + ', '.join(res['hidden']))
            if res.get('returned'):
                msgs.append('✅ серверы вернулись к продавцу — хосты включены: ' + ', '.join(res['returned']))
            for key, text in (('missing', '❓ у продавца пропали серверы (хосты оставлены как есть): '),
                              ('new', '🆕 у продавца новые серверы — добавить их можно на странице подписки: '),
                              ('gone', '🗑 хосты убраны из панели — больше не обновляю: ')):
                cur = sorted(res[key])
                if cur and cur != sorted(src.get('said_' + key) or []):
                    msgs.append(text + ', '.join(cur))
                src['said_' + key] = cur
            self.save_result(base, src)
            if msgs and not by_user:
                await self.notify.emit('upstream.problem', head + '\n' + '\n'.join(html.escape(m) for m in msgs), prof)
            if res['updated'] or res['gone'] or added or res.get('hidden') or res.get('returned'):
                CACHE.drop(prof['id'])
            return {'ok': True, 'added': added, 'auto_error': auto_err, **{k: res[k] for k in ('updated', 'updated_hosts', 'same', 'missing', 'stub', 'gone', 'renamed', 'new')}, 'log': lines}
