"""Проба запасного пути балансировщика страны (fallbackTag) на одном клиенте, не трогая рабочие шаблоны и хосты.
Без fallbackTag Xray при random не смотрит на проверку доступности: упавшая нода так и получает свою долю соединений.
Запасной путь — первая нода страны, а не block (ложный отказ проверки оставил бы клиента без сети) и не direct (мимо VPN).

Проба — копии шаблона страны и видимые хосты с ними, открытые только сквадом «Bobr Test …» (internalSquads ALLOW_ONLY), где один
выбранный клиент. Сквад после пробы остаётся пустым: удаление сквада в Remnawave перезапускает все ноды его профиля."""
from __future__ import annotations

import copy
import json
import re
import time

from . import engine
from .engine import StepError
from .xbridge import _squad_ids, user_ref

KINDS = {'main': 'проба', 'dead': 'проба: одна нода упала', 'probe': 'проба: проверка недоступна'}
NOWHERE = '192.0.2.1'            # адрес из документации: там никого нет


def load(store, pid) -> dict:
    return json.loads(store.get(f'baltest:{pid}') or '{}')


def save(store, pid, rec) -> None:
    store.set(f'baltest:{pid}', json.dumps(rec, ensure_ascii=False))


def _ib(h: dict) -> str:
    return str((h.get('inbound') or {}).get('configProfileInboundUuid') or '')


def variant(tj: dict, kind: str) -> dict:
    """Копия шаблона страны с запасным путём. dead — в списке есть нода, которой не существует; probe — контрольный адрес не отвечает."""
    t = copy.deepcopy(tj)
    inj = (t.get('remnawave') or {}).get('injectHosts') or []
    tag, pre = engine.balancer_tag_of(t), inj[0].get('tagPrefix') if inj and isinstance(inj[0], dict) else ''
    seen = t.get('burstObservatory') or t.get('observatory')
    if not tag or len(inj) != 1 or not pre:
        raise StepError('шаблон балансировщика устроен необычно — пробу для него бот не соберёт')
    if not isinstance(seen, dict) or not seen.get('subjectSelector'):
        raise StepError('в шаблоне балансировщика нет проверки доступности — запасной путь без неё не работает')
    # тот же отбор, но не вид «^SE$»: иначе бот принял бы пробу за настоящий балансировщик страны
    inj[0]['selector']['pattern'] = f'^(?:{tag})$'
    mine = [b for b in (t.get('routing') or {}).get('balancers') or [] if any(pre.startswith(s) for s in b.get('selector') or [])]
    if not mine:
        raise StepError('в шаблоне нет балансировщика по этой стране')
    for b in mine:
        b['fallbackTag'] = pre                                  # первая нода страны
    if kind == 'dead':
        t.setdefault('outbounds', []).append({'tag': f'{pre}-dead', 'protocol': 'freedom', 'settings': {'redirect': f'{NOWHERE}:9'}})
    if kind == 'probe':
        if 'burstObservatory' in t:
            t['burstObservatory'].setdefault('pingConfig', {})['destination'] = f'http://{NOWHERE}/generate_204'
        else:
            t['observatory']['probeUrl'] = f'http://{NOWHERE}/generate_204'
    return t


def countries(templates: list[dict], hosts: list[dict]) -> list[dict]:
    """Балансировщики панели: [{tag, label, uuid, nodes, has}]; nodes — сколько разных адресов внутри, has — запасной путь уже есть."""
    out = []
    for t in templates:
        tag = engine.balancer_tag_of(t.get('templateJson')) if t.get('templateType') == 'XRAY_JSON' else None
        bal = tag and next((h for h in hosts if h.get('xrayJsonTemplateUuid') == t['uuid'] and not h.get('isHidden') and not h.get('isDisabled')), None)
        if not bal:
            continue
        inside = [h for h in hosts if tag in (h.get('tags') or []) and not h.get('isDisabled') and h['uuid'] != bal['uuid']]
        out.append({'tag': tag, 'label': re.sub(r'\s+\d+$', '', (bal.get('remark') or tag).strip()), 'uuid': bal['uuid'], 'template': t['uuid'],
                    'nodes': len({h.get('address') for h in inside}),
                    'has': any(b.get('fallbackTag') for b in ((t['templateJson'].get('routing') or {}).get('balancers') or []))})
    return out


def view(store, pid, panel) -> dict:
    hosts = panel.call('GET', '/api/hosts')
    return {'test': load(store, pid) or None, 'can': any(isinstance(h.get('internalSquads'), dict) for h in hosts),
            'countries': sorted(countries(panel.templates(), hosts), key=lambda c: (c['nodes'] < 2, c['nodes'], c['label']))}


def start(store, pid, panel, tag: str, key: str, log) -> dict:
    if load(store, pid):
        raise StepError('проба уже идёт — сначала уберите её')
    hosts, tpls = panel.call('GET', '/api/hosts'), panel.templates()
    if not any(isinstance(h.get('internalSquads'), dict) for h in hosts):
        raise StepError('эта версия панели не умеет показывать хост только одному скваду — обновите Remnawave')
    c = next((x for x in countries(tpls, hosts) if x['tag'] == tag), None)
    if not c:
        raise StepError('балансировщика этой страны в панели нет')
    if c['nodes'] < 2:
        raise StepError(f'в «{c["label"]}» пока одна нода. Сначала «Рекомендации» → «Собрать в балансировщик страны»')
    tj = next(t['templateJson'] for t in tpls if t['uuid'] == c['template'])
    body = {k: variant(tj, k) for k in KINDS}                    # не собралось — ещё ничего не создано
    bal = next(h for h in hosts if h['uuid'] == c['uuid'])
    u = panel.call('GET', f'/api/users/{key}')
    have = {x for x in _squad_ids(u) if x}
    squads = panel.call('GET', '/api/internal-squads')['internalSquads']
    ids = {s['uuid']: {i['uuid'] if isinstance(i, dict) else i for i in s.get('inbounds') or []} for s in squads}
    sees = set().union(*(ids.get(s, set()) for s in have))
    if str(u.get('status') or '').upper() != 'ACTIVE':
        raise StepError('подписка этого клиента не активна')
    if _ib(bal) not in sees or len({h.get('address') for h in hosts if tag in (h.get('tags') or []) and not h.get('isDisabled') and _ib(h) in sees}) < 2:
        raise StepError(f'этому клиенту открыты не все ноды «{c["label"]}» — выберите другого')
    rec = {'tag': tag, 'label': c['label'], 'key': key, 'name': str(u.get('username') or key)[:64], 'at': int(time.time()), 'hosts': [], 'templates': [], 'squad': ''}
    save(store, pid, rec)
    try:
        # сквад для пробы — прежний, если вход тот же: менять входы сквада нельзя, это перезапускает ноды
        base = f'Bobr Test {tag}'[:26]
        same = [s for s in squads if s['name'] == base or re.fullmatch(re.escape(base) + r' \d+', s['name'])]
        sq = next((s['uuid'] for s in same if ids[s['uuid']] == {_ib(bal)}), None)
        if not sq:
            sq = panel.call('POST', '/api/internal-squads', {'name': base + (f' {len(same) + 1}' if same else ''), 'inbounds': [_ib(bal)]})['uuid']
        rec['squad'] = sq
        save(store, pid, rec)
        keep = {k: bal[k] for k in ('address', 'port', 'sni', 'host', 'path', 'alpn', 'fingerprint', 'securityLayer') if bal.get(k) not in (None, '')}
        for kind, text in KINDS.items():
            name = f'Test_{tag.lower()}_{kind}'
            tpl = next((t for t in tpls if t.get('name') == name), None) or panel.call('POST', '/api/subscription-templates', {'name': name, 'templateType': 'XRAY_JSON'})
            rec['templates'].append(tpl['uuid'])
            save(store, pid, rec)
            panel.call('PATCH', '/api/subscription-templates', {'uuid': tpl['uuid'], 'templateJson': body[kind]})
            # сначала выключенный: включаем, когда панель подтвердила, что его видит только наш сквад
            h = panel.call('POST', '/api/hosts', {**keep, 'inbound': bal['inbound'], 'remark': f'{c["label"]} · {text}'[:100], 'isDisabled': True,
                                                  'xrayJsonTemplateUuid': tpl['uuid'], 'internalSquads': {'mode': 'ALLOW_ONLY', 'squads': [sq]}})
            rec['hosts'].append(h['uuid'])
            save(store, pid, rec)
            who = h.get('internalSquads') or {}
            if who.get('mode') != 'ALLOW_ONLY' or list(who.get('squads') or []) != [sq]:
                raise StepError('панель не ограничила видимость хоста')
        for hu in rec['hosts']:
            panel.call('PATCH', '/api/hosts', {'uuid': hu, 'isDisabled': False})
        panel.call('PATCH', '/api/users', {**user_ref(u), 'activeInternalSquads': sorted(have | {sq})})
    except Exception:
        try:
            stop(store, pid, panel, log)
        except Exception as e:  # noqa: BLE001 — запись о пробе остаётся, «Убрать» доделает
            log(f'убрать начатое не вышло: {e}')
        raise
    log(f'проба «{c["label"]}» видна только {rec["name"]}')
    return rec


def stop(store, pid, panel, log) -> None:
    """Убрать хосты и шаблоны пробы, клиента — из её сквада. Что уже удалили руками — пропускаем."""
    rec = load(store, pid)
    if not rec:
        return

    def gone(path):
        try:
            panel.call('DELETE', path)
        except StepError as e:
            if '404' not in str(e):
                raise
    live = {h['uuid'] for h in panel.call('GET', '/api/hosts')}
    for hu in rec['hosts']:
        if hu in live:
            gone(f'/api/hosts/{hu}')
    if rec['squad']:
        try:
            u = panel.call('GET', f'/api/users/{rec["key"]}')
        except StepError as e:
            if '404' not in str(e):
                raise
            u = None                                              # клиента удалили
        have = {x for x in _squad_ids(u or {}) if x}
        if rec['squad'] in have and len(have) > 1:                # единственный сквад не снимаем: клиент остался бы без доступа
            panel.call('PATCH', '/api/users', {**user_ref(u), 'activeInternalSquads': sorted(have - {rec['squad']})})
    there = {t['uuid'] for t in panel.call('GET', '/api/subscription-templates')['templates']}
    for tu in rec['templates']:
        if tu in there:
            gone(f'/api/subscription-templates/{tu}')
    save(store, pid, {})
    log('проба убрана')
