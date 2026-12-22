"""Свой сервер за сервером продавца: клиент → продавец → наша нода → интернет.

Продавец видит только своё подключение, а трафик каждого клиента считает наша нода: последним звеном клиент входит на неё
со своим ключом из панели. Цепочку строит приложение клиента (Xray, sockopt.dialerProxy) — на серверах ничего не меняется.

В панели для этого нужны:
- скрытая копия хоста нашей ноды, которая подключается не напрямую, а через outbound ENTRY;
- в шаблоне сервера продавца — remnawave.injectHosts с этой копией: панель ставит её первым outbound с тегом EXIT
  и подставляет ключ того клиента, который забирает подписку."""
from __future__ import annotations

import copy
import json

from .engine import StepError, is_ip

EXIT, ENTRY, LOOP = 'bn-exit', 'bn-entry', 'bn-entry-in'
PROXY = ('vless', 'vmess', 'trojan', 'shadowsocks', 'hysteria', 'hysteria2', 'wireguard', 'socks', 'http')
NETS = ('raw', 'tcp', 'ws', 'grpc', 'xhttp', 'splithttp', 'httpupgrade')
# поля хоста, которые определяют подключение. Без finalMask: фрагментация нужна от своего провайдера, а его видит вход продавца
FIELDS = ('address', 'port', 'path', 'sni', 'host', 'alpn', 'fingerprint', 'securityLayer', 'xhttpExtraParams', 'muxParams',
          'overrideSniFromAddress', 'keepSniBlank', 'pinnedPeerCertSha256', 'verifyPeerCertByName', 'vlessRouteId', 'mapper')
OTHER_FORMATS = ['XRAY_BASE64', 'MIHOMO', 'STASH', 'CLASH', 'SINGBOX']


class NoExit(StepError):
    """Свой сервер выходом быть не может (в отличие от сбоя связи с панелью) — серверы продавца надо пустить напрямую."""


def is_copy(h: dict) -> bool:
    """Скрытая копия-выход: своя запись бота, а не ещё один вход ноды."""
    return any(str(t).startswith('BN_VIA_') for t in h.get('tags') or [])


# ───────── конфиг клиента ─────────
def is_chain(tj) -> bool:
    inj = ((tj or {}).get('remnawave') or {}).get('injectHosts') if isinstance((tj or {}).get('remnawave'), dict) else None
    return any(isinstance(e, dict) and e.get('tagPrefix') == EXIT for e in inj or [])


def chain(cfg: dict, copy_uuid: str) -> dict:
    """Конфиг продавца → цепочка через нашу ноду: всё, что шло в прокси продавца, идёт в EXIT, а EXIT подключается через
    прокси продавца. Правила «напрямую» и «заблокировать», DNS и остальное остаются как у продавца. StepError — такой
    конфиг в цепочку не превратить (сервер остаётся как был)."""
    out = copy.deepcopy(cfg)
    outs = [o for o in out.get('outbounds') or [] if isinstance(o, dict)]
    proxies = [o for o in outs if o.get('protocol') in PROXY]
    if not proxies:
        raise StepError('в конфиге нет сервера')
    if any(o.get('protocol') == 'loopback' for o in outs):
        raise StepError('у продавца своя сложная цепочка (loopback)')
    for i, o in enumerate(outs, 1):
        o.setdefault('tag', f'bn-out-{i}')
    tags = [o['tag'] for o in outs]
    if len(set(tags)) != len(tags) or {EXIT, ENTRY} & set(tags):
        raise StepError('у серверов в конфиге продавца повторяются теги')
    routing = out.get('routing') if isinstance(out.get('routing'), dict) else {}
    rules = [r for r in routing.get('rules') or [] if isinstance(r, dict)]
    balancers = [b for b in routing.get('balancers') or [] if isinstance(b, dict)]
    ptags = {o['tag'] for o in proxies}
    used = [r['balancerTag'] for r in rules if r.get('balancerTag')]
    for b in balancers:  # пустой или слишком общий выбор захватил бы и нашу ноду — получилось бы кольцо
        if any(EXIT.startswith(str(s)) or ENTRY.startswith(str(s)) for s in b.get('selector') or []):
            raise StepError('балансировщик продавца выбирает серверы слишком широко')
    direct_first = outs[0].get('protocol') not in PROXY
    if used:   # серверов несколько: вход выбирает балансировщик продавца. dialerProxy умеет только outbound — отсюда loopback
        entry = used[-1]
        if entry not in {b.get('tag') for b in balancers}:
            raise StepError('правило продавца ведёт в балансировщик, которого нет')
        outs.append({'tag': ENTRY, 'protocol': 'loopback', 'settings': {'inboundTag': LOOP}})
    else:
        old = proxies[0]['tag']
        proxies[0]['tag'] = ENTRY
        for o in outs:
            so = (o.get('streamSettings') or {}).get('sockopt') or {}
            if so.get('dialerProxy') == old:
                so['dialerProxy'] = ENTRY
            if (o.get('proxySettings') or {}).get('tag') == old:
                o['proxySettings']['tag'] = ENTRY
    for r in rules:
        if r.get('balancerTag') or r.get('outboundTag') in ptags:
            r.pop('balancerTag', None)
            r['outboundTag'] = EXIT
    if used:
        rules.insert(0, {'type': 'field', 'inboundTag': [LOOP], 'balancerTag': entry})
    if direct_first:  # у продавца «по умолчанию» — не прокси, а у нас первым встанет EXIT: сохраняем прежнее поведение
        rules.append({'type': 'field', 'network': 'tcp,udp', 'outboundTag': outs[0]['tag']})
        if routing.get('domainStrategy') == 'IPIfNonMatch':
            routing['domainStrategy'] = 'IPOnDemand'  # иначе до правил по IP дело бы не дошло
    out['outbounds'] = outs
    if rules or routing:
        out['routing'] = {**routing, 'rules': rules}
    out['remnawave'] = {'addVirtualHostAsOutbound': False, 'injectHosts': [
        {'selector': {'type': 'uuids', 'values': [copy_uuid]}, 'tagPrefix': EXIT, 'selectFrom': 'HIDDEN'}]}
    return out


# ───────── панель ─────────
def tag_of(sid: int) -> str:
    return f'BN_VIA_{int(sid)}'


def _inbounds(profiles: list[dict]) -> dict[str, dict]:
    """UUID inbound → его конфиг Xray."""
    out = {}
    for p in profiles:
        raw = {i.get('tag'): i for i in (p.get('config') or {}).get('inbounds') or [] if isinstance(i, dict)}
        for i in p.get('inbounds') or []:
            if i.get('tag') in raw:
                out[i['uuid']] = raw[i['tag']]
    return out


def _ib(h: dict) -> str:
    return str((h.get('inbound') or {}).get('configProfileInboundUuid') or '')


def why_not(h: dict, inbounds: dict[str, dict]) -> str:
    """Почему хост не может быть выходом; '' — может."""
    if h.get('isDisabled'):
        return 'хост выключен'
    if h.get('xrayJsonTemplateUuid'):
        return 'это балансировщик или свой конфиг, а не сервер'
    a = str(h.get('address') or '')
    if not a or ',' in a or a == 'localhost' or is_ip(a) and a.startswith(('127.', '0.')) or int(h.get('port') or 0) < 2:
        return 'нет настоящего адреса'
    raw = inbounds.get(_ib(h))
    if not raw:
        return 'не найден inbound в профиле'
    if raw.get('protocol') not in ('vless', 'trojan'):
        return f'протокол {raw.get("protocol")} в цепочке не поддерживается'
    st = raw.get('streamSettings') or {}
    if (st.get('network') or 'tcp') not in NETS:
        return f'транспорт {st.get("network")} в цепочке не поддерживается'
    if (h.get('sockoptParams') or {}).get('dialerProxy'):
        return 'уже подключается через другой сервер'
    return ''


def missing_squads(panel, exit_ib: str, host_ibs: set[str]) -> list[dict]:
    """Сквады, где серверы продавца есть, а нашего выхода нет: их клиенты получили бы конфиг без последнего звена."""
    out = []
    for sq in panel.call('GET', '/api/internal-squads')['internalSquads']:
        ids = {i['uuid'] for i in sq.get('inbounds') or []}
        if ids & host_ibs and exit_ib not in ids:
            out.append({'uuid': sq['uuid'], 'name': sq.get('name') or ''})
    return out


def exits(panel, src: dict) -> list[dict]:
    """Хосты панели для выбора: что подходит, а что нет и почему; каких сквадов не хватает."""
    hosts = panel.call('GET', '/api/hosts')
    ibs = _inbounds(panel.call('GET', '/api/config-profiles')['configProfiles'])
    mine = {ln['host'] for ln in src.get('links') or []}
    host_ibs = {_ib(h) for h in hosts if h['uuid'] in mine} - {''}
    squads: dict[str, list] = {}
    out = []
    for h in hosts:
        if h['uuid'] in mine or is_copy(h):
            continue
        why = why_not(h, ibs)
        if not why and _ib(h) not in squads:
            squads[_ib(h)] = missing_squads(panel, _ib(h), host_ibs)
        out.append({'uuid': h['uuid'], 'name': h.get('remark') or '', 'address': f'{h.get("address")}:{h.get("port")}', 'why': why,
                    'squads': [] if why else [s['name'] for s in squads[_ib(h)]]})
    return sorted(out, key=lambda x: (bool(x['why']), x['name']))


def body_of(sid: int, h: dict, xhttp: bool) -> dict:
    """Скрытая копия хоста. Теги оригинала не переносим: по ним копию подхватил бы балансировщик группы."""
    b = {k: copy.deepcopy(h[k]) for k in FIELDS if h.get(k) is not None}
    if isinstance(b.get('mapper'), dict) and isinstance(b['mapper'].get('xrayJson'), list):  # правки тега и цепочки нам мешают
        b['mapper']['xrayJson'] = [o for o in b['mapper']['xrayJson'] if not (isinstance(o, dict) and str(o.get('to') or '').startswith(
            ('tag', 'streamSettings.sockopt.dialerProxy', 'proxySettings')))]
    sock = {**(h.get('sockoptParams') or {}), 'dialerProxy': ENTRY, **({'penetrate': True} if xhttp else {})}
    return {**b, 'inbound': {k: h['inbound'][k] for k in ('configProfileUuid', 'configProfileInboundUuid')},
            'remark': ('↪ ' + (h.get('remark') or ''))[:40], 'tags': [tag_of(sid)], 'isHidden': True, 'isDisabled': False,
            'sockoptParams': sock, 'excludeFromSubscriptionTypes': OTHER_FORMATS}


def _same(cur, want) -> bool:
    if isinstance(want, list):
        return sorted(map(str, cur or [])) == sorted(map(str, want))
    if isinstance(want, dict):
        return isinstance(cur, dict) and all(cur.get(k) == v for k, v in want.items())
    return cur == want


def ensure(panel, src: dict, log) -> str:
    """Скрытая копия выбранного хоста — есть и совпадает с оригиналом. Возвращает её UUID; NoExit — цепочку строить нельзя,
    остальные StepError — сбой связи с панелью."""
    hosts = {h['uuid']: h for h in panel.call('GET', '/api/hosts')}
    h = hosts.get((src.get('via') or {}).get('host') or '')
    if not h:
        raise NoExit('хоста вашего сервера больше нет в панели')
    ibs = _inbounds(panel.call('GET', '/api/config-profiles')['configProfiles'])
    why = why_not(h, ibs)
    if why:
        raise NoExit(f'«{h.get("remark", "")}»: {why}')
    mine = {ln['host'] for ln in src.get('links') or []}
    lack = missing_squads(panel, _ib(h), {_ib(x) for x in hosts.values() if x['uuid'] in mine} - {''})
    if lack:
        raise NoExit('вашего сервера нет в сквадах: ' + ', '.join(s['name'] for s in lack))
    want = body_of(src['id'], h, (ibs[_ib(h)].get('streamSettings') or {}).get('network') in ('xhttp', 'splithttp'))
    cur = next((x for x in hosts.values() if tag_of(src['id']) in (x.get('tags') or [])), None)
    if cur is None:
        cur = panel.call('POST', '/api/hosts', want)
        log(f'панель: скрытый выход «{want["remark"]}» создан')
    elif any(not _same(cur.get(k), v) for k, v in want.items()):
        cur = panel.call('PATCH', '/api/hosts', {'uuid': cur['uuid'], **want}) or cur
        log(f'панель: скрытый выход «{want["remark"]}» обновлён')
    if (cur.get('sockoptParams') or {}).get('dialerProxy') != ENTRY:
        # панель не сохранила цепочку: такая копия подключалась бы напрямую, мимо продавца
        panel.call('DELETE', f'/api/hosts/{cur["uuid"]}')
        raise NoExit('панель не поддерживает цепочки у хостов — обновите Remnawave')
    return cur['uuid']


def cleanup(panel, sid: int, log) -> bool:
    """Убрать скрытую копию, если на неё больше не ссылается ни один шаблон."""
    cur = [h for h in panel.call('GET', '/api/hosts') if tag_of(sid) in (h.get('tags') or [])]
    if not cur:
        return True
    text = json.dumps([t.get('templateJson') for t in panel.templates()])
    for h in cur:
        if h['uuid'] in text:
            return False
        panel.call('DELETE', f'/api/hosts/{h["uuid"]}')
        log(f'панель: скрытый выход «{h.get("remark", "")}» убран')
    return True


def drift(panel, src: dict) -> bool:
    """Выход убрали, выключили или изменили (новый порт, SNI, адрес), а у клиентов ещё прежняя цепочка."""
    hosts = panel.call('GET', '/api/hosts')
    h = next((x for x in hosts if x['uuid'] == src['via']['host']), None)
    cur = next((x for x in hosts if tag_of(src['id']) in (x.get('tags') or [])), None)
    if not h or h.get('isDisabled') or not cur:
        return not (src.get('via_state') or {}).get('via_error')  # уже вернули напрямую — повторять незачем
    want = body_of(src['id'], h, bool((cur.get('sockoptParams') or {}).get('penetrate')))
    return any(not _same(cur.get(k), v) for k, v in want.items())


def unchain(panel, raw: dict, log) -> None:
    """Вернуть прямые конфиги продавца туда, где осталась цепочка: raw — {шаблон: последний конфиг продавца}."""
    from .upstream import template_json
    for t in panel.templates():
        if t['uuid'] in raw and is_chain(t.get('templateJson')):
            panel.call('PATCH', '/api/subscription-templates', {'uuid': t['uuid'], 'templateJson': template_json(raw[t['uuid']], None)})
            log(f'шаблон «{t.get("name", "")}»: снова напрямую')


def rescue(panel, src: dict, log) -> str:
    """Подписка продавца не прочиталась, а цепочка уже не нужна или сломана: чиним её по сохранённым конфигам. Итог — причина."""
    why = ''
    if (src.get('via') or {}).get('host'):
        try:
            ensure(panel, src, log)
            return ''
        except NoExit as e:
            why = str(e)
    unchain(panel, src.get('via_raw') or {}, log)
    cleanup(panel, src['id'], log)
    return why


def check_client(url: str, remarks: set[str], public_only: bool) -> str:
    """Что на самом деле отдаёт панель клиенту: ok — цепочка собрана, bad — нет, '' — понять нельзя (подписка мониторинга
    не читается, отдаёт не Xray JSON или в ней нет этих серверов)."""
    from . import upstream as ups
    try:
        code, raw, _h = ups._get(url, {'User-Agent': ups.UA_DEFAULT, 'Accept': '*/*'}, public_only)
        kind, configs = ups.parse_body(raw) if code < 400 else ('', [])
    except Exception:  # noqa: BLE001 — проверка дополнительная
        return ''
    seen = ''
    for c in configs if kind == 'json' else []:
        obs = {o.get('tag'): o for o in c.get('outbounds') or [] if isinstance(o, dict)}
        if c.get('remarks') not in remarks or ENTRY not in obs:
            continue
        sock = ((obs.get(EXIT) or {}).get('streamSettings') or {}).get('sockopt') or {}
        if sock.get('dialerProxy') != ENTRY or (c['outbounds'][0] or {}).get('tag') != EXIT:
            return 'bad'
        seen = 'ok'
    return seen


def add_squads(panel, src: dict, log) -> None:
    """Добавить inbound нашего сервера в сквады, где есть серверы продавца (по согласию человека)."""
    hosts = {h['uuid']: h for h in panel.call('GET', '/api/hosts')}
    h = hosts.get(src['via']['host'])
    if not h:
        raise StepError('хоста вашего сервера больше нет в панели')
    mine = {ln['host'] for ln in src.get('links') or []}
    from .upstream import ensure_squads
    lack = missing_squads(panel, _ib(h), {_ib(x) for x in hosts.values() if x['uuid'] in mine} - {''})
    ensure_squads(panel, _ib(h), [s['uuid'] for s in lack], log)
