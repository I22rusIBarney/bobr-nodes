"""Подписка глазами клиента: раз в час бот скачивает подписку мониторинга так, как это делают приложения, и смотрит,
не сломалось ли что-то после правок в панели: серверов стало меньше, вместо конфигов пришли ссылки, конфиг не соберётся.

Состояние группы — store `look:{pid}`: {hwid, on, at, res: {клиент: {...}}}. Решения — чистая функция judge.
"""
from __future__ import annotations

import html
import json
import secrets
import time

from . import upstream as ups
from .engine import StepError

EVERY, AGAIN = 3600, 15 * 60      # обычная проверка и повторная, если что-то не так
CLIENTS = {'happ': ('Happ', 'Happ/6.4.0'), 'incy': ('Incy', 'INCY/3.0'), 'uxway': ('UxWay', 'UxWay/1.0'), 'mihomo': ('Mihomo', 'mihomo/1.19.0')}
KINDS = {'json': 'конфиги Xray', 'links': 'ссылки', 'mihomo': 'конфиг Mihomo'}
DROP_MIN, DROP_SHARE = 2, .3      # «серверов стало меньше» — хотя бы на два и на 30 %


# ─────────────────────────────── конфиг соберётся? ──

def broken(cfg: dict) -> str:
    """Почему Xray не примет такой конфиг или человек останется без интернета; '' — всё в порядке."""
    outs = [o for o in cfg.get('outbounds') or [] if isinstance(o, dict)]
    tags = [o['tag'] for o in outs if o.get('tag')]
    dup = next((t for t in tags if tags.count(t) > 1), None)
    if dup:
        return f'два выхода с одним именем «{dup}»'
    if not any(o.get('protocol') in ups.PROXY for o in outs):
        return 'нет ни одного сервера'
    known = set(tags) | {(cfg.get('api') or {}).get('tag')}
    for o in outs:
        so = ((o.get('streamSettings') or {}).get('sockopt') or {}).get('dialerProxy')
        if so and so not in known:
            return f'цепочка ведёт в «{so}», а такого выхода нет'
    r = cfg.get('routing') or {}
    bals = {b.get('tag'): b for b in r.get('balancers') or [] if isinstance(b, dict)}
    for t, b in bals.items():
        if not any(x.startswith(s) for s in b.get('selector') or [] for x in tags):
            return f'в балансировщике «{t}» нет серверов'
        if b.get('fallbackTag') and b['fallbackTag'] not in known:
            return f'запасной выход балансировщика «{t}» — «{b["fallbackTag"]}», а его нет'
    for x in r.get('rules') or []:
        if not isinstance(x, dict):
            continue
        if x.get('balancerTag') and x['balancerTag'] not in bals:
            return f'правило ведёт в балансировщик «{x["balancerTag"]}», а его нет'
        if x.get('outboundTag') and not x.get('balancerTag') and x['outboundTag'] not in known:
            return f'правило ведёт в «{x["outboundTag"]}», а такого выхода нет'
    return ''


def broken_mihomo(d: dict) -> str:
    names = [p.get('name') for p in d.get('proxies') or [] if isinstance(p, dict)]
    groups = [g for g in d.get('proxy-groups') or [] if isinstance(g, dict)]
    all_ = [*names, *(g.get('name') for g in groups)]
    dup = next((t for t in all_ if all_.count(t) > 1), None)
    if dup:
        return f'два сервера или группы с именем «{dup}»'
    known = set(all_) | {'DIRECT', 'REJECT', 'REJECT-DROP', 'PASS', 'COMPATIBLE', 'GLOBAL'}
    for g in groups:
        miss = next((x for x in g.get('proxies') or [] if x not in known), None)
        if miss:
            return f'в группе «{g.get("name")}» указан «{miss}», а его нет'
        if not (g.get('proxies') or g.get('use') or g.get('include-all') or g.get('include-all-proxies') or g.get('include-all-providers')):
            return f'группа «{g.get("name")}» пустая'
    for r in d.get('rules') or []:
        p = str(r).split(',')
        if len(p) < 2 or '(' in str(r) or p[0] == 'SUB-RULE':
            continue
        to = p[1] if p[0] == 'MATCH' else p[2] if len(p) > 2 else ''
        if to and to.strip() not in known:
            return f'правило ведёт в «{to.strip()}», а такой группы нет'
    return ''


# ─────────────────────────────── одна проверка ──

def read(raw: bytes) -> dict:
    """Ответ панели → {kind, n, names, bad: [[сервер, что не так]]}. StepError — серверов нет."""
    head = raw[:300].lstrip().lower()
    if head.startswith((b'<!doctype', b'<html')):
        raise StepError('вместо подписки пришла веб-страница')
    if head[:1] not in (b'{', b'[') and (b'\nproxies:' in raw or raw.startswith(b'proxies:')):
        import yaml
        try:
            d = yaml.safe_load(raw.decode('utf-8-sig', 'replace'))
        except yaml.YAMLError:
            raise StepError('конфиг Mihomo не читается: ошибка в YAML') from None
        ps = [p for p in (d or {}).get('proxies') or [] if isinstance(p, dict)]
        real = [p for p in ps if not ups.placeholder({'address': p.get('server'), 'port': p.get('port')})]
        if not real and not (d or {}).get('proxy-providers'):
            raise StepError(stub(ps[0].get('name') if ps else ''))
        why = broken_mihomo(d)
        return {'kind': 'mihomo', 'n': len(real), 'names': [str(p.get('name') or '')[:80] for p in real], 'bad': [['', why]] if why else []}
    kind, items = ups.parse_body(raw)
    names, bad, first = [], [], ''
    for i, x in enumerate(items):
        if kind == 'json':
            name, m = str(x.get('remarks') or f'сервер {i + 1}')[:80], ups.main_of(x)
            if m and ups.placeholder(m):
                first = first or name
                continue
            why = broken(x)
        else:
            try:
                c = ups.link_config(x)
                name, why = str(c.get('remarks') or '')[:80], ''
                if ups.placeholder(ups.main_of(c)):
                    first = first or name
                    continue
            except (ValueError, KeyError, IndexError, TypeError):   # протокол, который бот не разбирает, — не поломка
                name, why = x.rsplit('#', 1)[-1][:80], ''
        names.append(name)
        if why:
            bad.append([name, why])
    if not names:
        raise StepError(stub(first))
    return {'kind': kind, 'n': len(names), 'names': names, 'bad': bad[:20]}


def stub(name) -> str:
    return 'вместо серверов — заглушка' + (f' «{name}»' if name else '')


def fetch(url: str, client: str, hwid: str = '', public_only: bool = False) -> dict:
    """Одна проверка: результат read или {err}. need — похоже, панель отдаёт подписку только устройствам с HWID."""
    h = {'User-Agent': CLIENTS[client][1], 'Accept': '*/*'}
    if hwid:
        h.update({'x-hwid': hwid, 'x-device-os': 'iOS', 'x-ver-os': '18', 'x-device-model': 'Bobr Nodes'})
    try:
        code, raw, hd = ups._get(url, h, public_only)
        if code >= 400:
            raise StepError(f'панель ответила кодом {code}')
        return read(raw)
    except StepError as e:
        out = {'err': str(e)}
        if not hwid and ('кодом 4' in out['err'] or 'заглушка' in out['err'] or 'оборвал' in out['err']):
            out['need'] = True
        return out


# ─────────────────────────────── что изменилось ──

def judge(st: dict, cur: dict, now: float) -> tuple[dict, str]:
    """(новое состояние клиента, сообщение или ''). Сообщение — только когда то же самое увидели дважды подряд.
    Клиент, которому подписку ни разу не отдали, — не поломка: так настроены правила ответов."""
    st = dict(st)
    base = st.get('base')
    if cur.get('err'):
        why = cur['err']
        key = 'err' if base else ''
    elif cur['bad']:
        name, what = cur['bad'][0]
        more = len(cur['bad']) - 1
        why = (f'«{name}»: ' if name else '') + what + (f' (и ещё таких: {more})' if more else '')
        key = 'bad'
    elif base and base['kind'] != cur['kind']:
        why = f'раньше приходили {KINDS[base["kind"]]}, теперь — {KINDS[cur["kind"]]}'
        key = 'kind:' + cur['kind']
    elif base and base['n'] - cur['n'] >= DROP_MIN and base['n'] - cur['n'] >= DROP_SHARE * base['n']:
        left = set(cur['names'])
        lost = [x for x in base['names'] if x not in left]
        why = f'серверов было {base["n"]}, стало {cur["n"]}' + (': нет ' + ', '.join(lost[:5]) + (' и других' if len(lost) > 5 else '') if lost else '')
        key = 'drop'
    else:
        why = key = ''
    out = {k: v for k, v in cur.items() if k != 'names'} | {'at': int(now), 'why': why, 'base': base, 'told': st.get('told', '')}
    if not key:
        msg = 'снова в порядке' if st.get('told') in ('err', 'bad') and not cur.get('err') else ''
        if not cur.get('err'):
            out.update(base={'kind': cur['kind'], 'n': cur['n'], 'names': cur['names']}, told='')
        return out | {'key': '', 'seen': 0}, msg
    seen = st.get('seen', 0) + 1 if st.get('key') == key else 1
    out.update(key=key, seen=seen)
    if seen < 2 or st.get('told') == key:
        return out, ''
    out['told'] = key
    if key == 'drop' or key.startswith('kind'):       # сказали один раз — дальше это новая норма
        out.update(base={'kind': cur['kind'], 'n': cur['n'], 'names': cur['names']}, told='', key='', seen=0)
    return out, why


class Looker:
    def __init__(self, store, notify, admins=()):
        self.store, self.notify, self.admins = store, notify, admins

    def state(self, pid: int) -> dict:
        try:
            return json.loads(self.store.get(f'look:{pid}') or '{}') or {}
        except ValueError:
            return {}

    def due(self, prof: dict, now: float) -> bool:
        st = self.state(prof['id'])
        if not prof.get('mon_sub') or st.get('off'):
            return False
        worry = any(r.get('key') and r.get('seen', 0) < 2 for r in (st.get('res') or {}).values())
        return now - st.get('at', 0) >= (AGAIN if worry else EVERY) - 60

    def tune(self, pid: int, hwid=None, off=None) -> dict:
        st = self.state(pid)
        if hwid is not None and bool(hwid) != bool(st.get('hwid')):
            st['hwid'] = 'bobr-' + secrets.token_hex(8) if hwid else ''
            st['res'] = {}
        if off is not None:
            st['off'] = bool(off)
        self.store.set(f'look:{pid}', json.dumps(st, ensure_ascii=False))
        return st

    def look(self, prof: dict, now: float | None = None) -> list[tuple[str, str]]:
        """Проверить всеми приложениями и записать; вернуть [(приложение, что сказать)]."""
        from . import services as svc
        now = now or time.time()
        st, url = self.state(prof['id']), prof['mon_sub']
        public = svc.tenant_group(self.store, prof, self.admins)
        got = {c: fetch(url, c, st.get('hwid') or '', public) for c in CLIENTS}
        fresh = self.state(prof['id'])             # пока качали, могли переключить HWID или заменить подписку
        if fresh.get('hwid') != st.get('hwid') or (self.store.profile(prof['id']) or {}).get('mon_sub') != url:
            return []
        src = ups.mask_url(url)
        old = fresh.get('res') or {} if fresh.get('src') == src else {}
        res, say = {}, []
        for c, cur in got.items():
            res[c], msg = judge(old.get(c) or {}, cur, now)
            if msg:
                say.append((CLIENTS[c][0], msg))
        self.store.set(f'look:{prof["id"]}', json.dumps({**fresh, 'src': src, 'at': int(now), 'res': res}, ensure_ascii=False))
        return say

    async def tick(self, prof: dict, now: float, markup=None) -> None:
        import asyncio
        if not self.due(prof, now):
            return
        say = await asyncio.to_thread(self.look, prof, now)
        from . import aihelp
        snap, key = aihelp.snapshot(prof), f'look_snap:{prof["id"]}'
        if not say:
            # всё в порядке — запоминаем, какими были хосты и ноды: сломается — будет с чем сравнить
            if snap and not any(r.get('key') for r in (self.state(prof['id']).get('res') or {}).values()):
                self.store.set(key, json.dumps(snap, ensure_ascii=False))
            return
        same: dict[str, list[str]] = {}
        for app, msg in say:
            same.setdefault(msg, []).append(app)
        good = all(m == 'снова в порядке' for m in same)
        lines = [f'<b>{", ".join(a)}</b>: {html.escape(m)}' for m, a in same.items()]
        a = None
        if not good:
            try:
                old = json.loads(self.store.get(key) or 'null')
            except ValueError:
                old = None
            a = await aihelp.explain_sub(self.store, prof, [f'{", ".join(x)}: {m}' for m, x in same.items()], old, snap)
        st = self.state(prof['id'])
        if st.get('ai') or a:
            self.store.set(f'look:{prof["id"]}', json.dumps({**st, 'ai': a}, ensure_ascii=False))
        if a:
            lines.append('\n🧠 ' + ('' if a['sure'] else 'Похоже: ') + html.escape(a['cause']) + ''.join(f'\n• {html.escape(x)}' for x in a['fix']))
        tail = '' if good else '\n\nТак подписку видит клиент (проверено дважды). Если это ваша правка — всё в порядке, повторять не буду.'
        await self.notify.emit('sub.look', f'{"✅" if good else "📱"} <b>Подписка глазами клиента</b> · {html.escape(prof.get("name", ""))}\n'
                               + '\n'.join(lines) + tail, prof, markup)

    def view(self, prof: dict) -> dict:
        st = self.state(prof['id'])
        ok = bool(prof.get('mon_sub'))
        res = st.get('res') or {} if ok and st.get('src') == ups.mask_url(prof['mon_sub']) else {}
        rows = [{'id': c, 'name': n, 'kind': KINDS.get(r.get('kind') or '', ''), 'type': r.get('kind') or '', 'n': r.get('n'), 'err': r.get('err') or '',
                 'why': r.get('why') or '', 'need': bool(r.get('need')), 'never': bool(r.get('err') and not r.get('base'))}
                for c, (n, _) in CLIENTS.items() for r in [res.get(c) or {}] if r]
        return {'sub': ok, 'off': bool(st.get('off')), 'hwid': bool(st.get('hwid')), 'at': st.get('at') if res else None, 'rows': rows,
                'ai': st.get('ai') if any(r['why'] or r['err'] and not r['never'] for r in rows) else None}
