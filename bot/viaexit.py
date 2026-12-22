"""Свой сервер за сервером продавца: клиент → продавец → наша нода → интернет.

Продавец видит только своё подключение, а трафик каждого клиента считает наша нода: последним звеном клиент входит на неё
со своим ключом из панели. Цепочку строит приложение клиента (Xray, sockopt.dialerProxy) — на серверах ничего не меняется.

В панели для этого нужны:
- скрытые копии хостов наших нод, которые подключаются не напрямую, а через outbound ENTRY;
- в шаблоне сервера продавца — remnawave.injectHosts с этими копиями: панель ставит их первыми outbound'ами с тегами
  EXIT, EXIT-2, … и подставляет ключ того клиента, который забирает подписку.

Какая из нод жива, раз в минуту проверяет само приложение (observatory): из живых берётся самая быстрая, не отвечает ни
одна — клиент выходит в интернет прямо с сервера продавца, чтобы не остаться без связи."""
from __future__ import annotations

import copy
import json
import re

from .engine import StepError, is_ip

EXIT, ENTRY, LOOP = 'bn-exit', 'bn-entry', 'bn-entry-in'
FAST, ANY, LAST, LAST_IN = 'bn-fast', 'bn-any', 'bn-last', 'bn-last-in'   # балансировщики выходов и переход между ними
PROBE = 'https://www.gstatic.com/generate_204'
MAX_EXITS = 8
PROXY = ('vless', 'vmess', 'trojan', 'shadowsocks', 'hysteria', 'hysteria2', 'wireguard', 'socks', 'http')
NETS = ('raw', 'tcp', 'ws', 'grpc', 'xhttp', 'splithttp', 'httpupgrade')
# поля хоста, которые определяют подключение. Без finalMask: фрагментация нужна от своего провайдера, а его видит вход продавца
FIELDS = ('address', 'port', 'path', 'sni', 'host', 'alpn', 'fingerprint', 'securityLayer', 'xhttpExtraParams', 'muxParams',
          'overrideSniFromAddress', 'keepSniBlank', 'pinnedPeerCertSha256', 'verifyPeerCertByName', 'vlessRouteId', 'mapper')
OTHER_FORMATS = ['XRAY_BASE64', 'MIHOMO', 'STASH', 'CLASH', 'SINGBOX']


class NoExit(StepError):
    """Свой сервер выходом быть не может (в отличие от сбоя связи с панелью) — серверы продавца надо пустить напрямую.
    off — выбранные хосты, которых нет или они выключены: вернутся — цепочку можно будет собрать снова."""

    def __init__(self, text: str, off=()):
        super().__init__(text)
        self.off = list(off)


def is_copy(h: dict) -> bool:
    """Скрытая копия-выход: своя запись бота, а не ещё один вход ноды."""
    return any(str(t).startswith('BN_VIA_') for t in h.get('tags') or [])


# ───────── конфиг клиента ─────────
def is_exit(tag) -> bool:
    return bool(re.fullmatch(EXIT + r'(-\d+)?', str(tag or '')))


def is_chain(tj) -> bool:
    inj = ((tj or {}).get('remnawave') or {}).get('injectHosts') if isinstance((tj or {}).get('remnawave'), dict) else None
    return any(isinstance(e, dict) and e.get('tagPrefix') == EXIT for e in inj or [])


def chain(cfg: dict, copies: list[str]) -> dict:
    """Конфиг продавца → цепочка через наши ноды: всё, что шло в прокси продавца, идёт в живой EXIT, а EXIT подключается
    через прокси продавца. Правила «напрямую» и «заблокировать», DNS и остальное остаются как у продавца. StepError — такой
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
    if len(set(tags)) != len(tags) or any(t.startswith('bn-') and not t.startswith('bn-out-') for t in tags):
        raise StepError('у серверов в конфиге продавца повторяются теги')
    routing = out.get('routing') if isinstance(out.get('routing'), dict) else {}
    rules = [r for r in routing.get('rules') or [] if isinstance(r, dict)]
    balancers = [b for b in routing.get('balancers') or [] if isinstance(b, dict)]
    ptags = {o['tag'] for o in proxies}
    used = [r['balancerTag'] for r in rules if r.get('balancerTag')]
    for b in balancers:  # пустой или слишком общий выбор захватил бы и нашу ноду — получилось бы кольцо
        if any(t.startswith(str(s)) for t in (EXIT, ENTRY, LAST) for s in b.get('selector') or []):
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
    many = len(copies) > 1
    target = FAST if many else ANY
    for r in rules:
        if r.get('balancerTag') or r.get('outboundTag') in ptags:
            r.pop('outboundTag', None)
            r['balancerTag'] = target
    # нет данных проверки (приложение только запустилось) — ANY считает выходы живыми; не отвечает ни один — ENTRY, то есть
    # сервер продавца напрямую. FAST без данных пуст и передаёт выбор ANY через loopback
    balancers.append({'tag': ANY, 'selector': [EXIT], 'strategy': {'type': 'random'}, 'fallbackTag': ENTRY})
    head = []
    if many:
        balancers.append({'tag': FAST, 'selector': [EXIT], 'strategy': {'type': 'leastPing'}, 'fallbackTag': LAST})
        outs.append({'tag': LAST, 'protocol': 'loopback', 'settings': {'inboundTag': LAST_IN}})
        head.append({'type': 'field', 'inboundTag': [LAST_IN], 'balancerTag': ANY})
    if used:
        head.append({'type': 'field', 'inboundTag': [LOOP], 'balancerTag': entry})
    # остальное: у продавца оно шло в первый outbound
    last = rules[-1] if rules else {}
    covers = str(last.get('port') or '0-65535') in ('0-65535', '1-65535') and set(last) <= {'port', 'type', 'network', 'balancerTag', 'outboundTag', 'ruleTag', 'domainMatcher'} \
        and set(str(last.get('network') or '').split(',')) >= {'tcp', 'udp'}
    if not covers:
        rules.append({'type': 'field', 'network': 'tcp,udp', **({'outboundTag': outs[0]['tag']} if direct_first else {'balancerTag': target})})
        if routing.get('domainStrategy') == 'IPIfNonMatch':
            routing['domainStrategy'] = 'IPOnDemand'  # иначе до правил по IP дело бы не дошло
    watch = next((out[k] for k in ('observatory', 'burstObservatory') if isinstance(out.get(k), dict)), None)
    if watch is not None:  # два измерителя сразу Xray не нужны: дополняем тот, что у продавца
        watch['subjectSelector'] = [*(watch.get('subjectSelector') or []), EXIT]
    else:
        out['observatory'] = {'subjectSelector': [EXIT], 'probeUrl': PROBE, 'probeInterval': '60s', 'enableConcurrency': True}
    out['outbounds'] = outs
    out['routing'] = {**routing, 'rules': head + rules, 'balancers': balancers}
    out['remnawave'] = {'addVirtualHostAsOutbound': False, 'injectHosts': [
        {'selector': {'type': 'uuids', 'values': list(copies)}, 'tagPrefix': EXIT, 'selectFrom': 'HIDDEN'}]}
    return out


# ───────── панель ─────────
def tag_of(sid: int) -> str:
    return f'BN_VIA_{int(sid)}'


def src_tag(host_uuid: str) -> str:
    """Чья это копия: тег панели — до 36 знаков из A-Z, 0-9, _ и :."""
    return 'BNS_' + re.sub(r'[^A-Z0-9]', '', str(host_uuid).upper())[:32]


def hosts_of(src: dict) -> list[str]:
    """Хосты своих нод, выбранные выходами."""
    via = src.get('via') or {}
    return list(via.get('hosts') or ([via['host']] if via.get('host') else []))


def _copies(hosts, sid: int) -> list[dict]:
    return [h for h in hosts if tag_of(sid) in (h.get('tags') or [])]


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
            'remark': ('↪ ' + (h.get('remark') or ''))[:40], 'tags': [tag_of(sid), src_tag(h['uuid'])], 'isHidden': True, 'isDisabled': False,
            'sockoptParams': sock, 'excludeFromSubscriptionTypes': OTHER_FORMATS}


def _same(cur, want) -> bool:
    if isinstance(want, list):
        return sorted(map(str, cur or [])) == sorted(map(str, want))
    if isinstance(want, dict):
        return isinstance(cur, dict) and all(cur.get(k) == v for k, v in want.items())
    return cur == want


def ensure(panel, src: dict, log) -> dict:
    """Скрытые копии выбранных хостов — есть и совпадают с оригиналами: {'copies': {хост: копия}, 'bad': {хост: причина},
    'off': [хост, которого нет или он выключен]}.
    NoExit — не годится ни один и цепочку строить нельзя, остальные StepError — сбой связи с панелью."""
    hosts = {h['uuid']: h for h in panel.call('GET', '/api/hosts')}
    ibs = _inbounds(panel.call('GET', '/api/config-profiles')['configProfiles'])
    mine = {ln['host'] for ln in src.get('links') or []}
    host_ibs = {_ib(x) for x in hosts.values() if x['uuid'] in mine} - {''}
    names = (src.get('via') or {}).get('names') or {}
    have = {t: h for h in _copies(hosts.values(), src['id']) for t in h.get('tags') or [] if t.startswith('BNS_')}
    out: dict = {'copies': {}, 'bad': {}, 'off': [hu for hu in hosts_of(src) if hu not in hosts or hosts[hu].get('isDisabled')]}
    for hu in hosts_of(src):
        h = hosts.get(hu)
        why = why_not(h, ibs) if h else 'больше нет в панели'
        if not why:
            lack = missing_squads(panel, _ib(h), host_ibs)
            why = 'нет в сквадах: ' + ', '.join(s['name'] for s in lack) if lack else ''
        if not why:
            want = body_of(src['id'], h, (ibs[_ib(h)].get('streamSettings') or {}).get('network') in ('xhttp', 'splithttp'))
            cur = have.get(src_tag(hu))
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
            out['copies'][hu] = cur['uuid']
        else:
            out['bad'][hu] = f'«{(h or {}).get("remark") or names.get(hu) or "ваш сервер"}»: {why}'
            log(f'выход {out["bad"][hu]}')
    if not out['copies']:
        raise NoExit('; '.join(out['bad'].values()) or 'не выбран ни один ваш сервер', out['off'])
    return out


def cleanup(panel, sid: int, log, keep=()) -> None:
    """Убрать скрытые копии, кроме keep, если на них больше не ссылается ни один шаблон."""
    cur = [h for h in _copies(panel.call('GET', '/api/hosts'), sid) if h['uuid'] not in set(keep)]
    if not cur:
        return
    text = json.dumps([t.get('templateJson') for t in panel.templates()])
    for h in cur:
        if h['uuid'] not in text:
            panel.call('DELETE', f'/api/hosts/{h["uuid"]}')
            log(f'панель: скрытый выход «{h.get("remark", "")}» убран')


def drift(panel, src: dict) -> bool:
    """Выход убрали, выключили, изменили (новый порт, SNI, адрес) или вернули, а у клиентов ещё прежняя цепочка."""
    hosts = {h['uuid']: h for h in panel.call('GET', '/api/hosts')}
    have = {t: h for h in _copies(hosts.values(), src['id']) for t in h.get('tags') or [] if t.startswith('BNS_')}
    st = src.get('via_state') or {}
    for hu in hosts_of(src):
        h, cur = hosts.get(hu), have.get(src_tag(hu))
        alive = bool(h) and not h.get('isDisabled')
        if not cur:
            if alive and hu in (st.get('off') or []) or hu in (st.get('used') or []) or 'used' not in st:
                return True
            continue
        if not alive:
            return True
        want = body_of(src['id'], h, bool((cur.get('sockoptParams') or {}).get('penetrate')))
        if any(not _same(cur.get(k), v) for k, v in want.items()):
            return True
    return False


def unchain(panel, raw: dict, log) -> None:
    """Вернуть прямые конфиги продавца туда, где осталась цепочка: raw — {шаблон: последний конфиг продавца}."""
    from .upstream import template_json
    for t in panel.templates():
        if t['uuid'] in raw and is_chain(t.get('templateJson')):
            panel.call('PATCH', '/api/subscription-templates', {'uuid': t['uuid'], 'templateJson': template_json(raw[t['uuid']], None)})
            log(f'шаблон «{t.get("name", "")}»: снова напрямую')


def rechain(panel, raw: dict, copies: list[str], log) -> None:
    """Состав выходов сменился — обновить цепочки, до которых не дошла очередь по свежей подписке продавца."""
    for t in panel.templates():
        if t['uuid'] in raw and is_chain(t.get('templateJson')):
            new = chain(raw[t['uuid']], copies)
            if new != t['templateJson']:
                panel.call('PATCH', '/api/subscription-templates', {'uuid': t['uuid'], 'templateJson': new})
                log(f'шаблон «{t.get("name", "")}»: выходы обновлены')


def rescue(panel, src: dict, log) -> tuple[str, list[str]]:
    """Подписка продавца не прочиталась, а цепочка уже не нужна или сломана: чиним её по сохранённым конфигам. Итог —
    почему напрямую ('' — цепочка цела) и каких выходов не было."""
    why, off = '', []
    if hosts_of(src):
        try:
            got = ensure(panel, src, log)
            rechain(panel, src.get('via_raw') or {}, list(got['copies'].values()), log)
            cleanup(panel, src['id'], log, got['copies'].values())
            return '', []
        except NoExit as e:
            why, off = str(e), e.off
    unchain(panel, src.get('via_raw') or {}, log)
    cleanup(panel, src['id'], log)
    return why, off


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
        ex = [o for t, o in obs.items() if is_exit(t)]
        if not ex or any(((o.get('streamSettings') or {}).get('sockopt') or {}).get('dialerProxy') != ENTRY for o in ex):
            return 'bad'
        seen = 'ok'
    return seen


def add_squads(panel, src: dict, log) -> None:
    """Добавить inbound'ы своих серверов в сквады, где есть серверы продавца (по согласию человека)."""
    from .upstream import ensure_squads
    hosts = {h['uuid']: h for h in panel.call('GET', '/api/hosts')}
    mine = {ln['host'] for ln in src.get('links') or []}
    host_ibs = {_ib(x) for x in hosts.values() if x['uuid'] in mine} - {''}
    for ib in dict.fromkeys(_ib(hosts[hu]) for hu in hosts_of(src) if hu in hosts):
        ensure_squads(panel, ib, [s['uuid'] for s in missing_squads(panel, ib, host_ibs)], log)
