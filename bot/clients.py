"""Клиенты: почему у человека не работает, кто тихо пропал и кого задела упавшая нода.

Данные — те же, что собирает Страж (пользователи, устройства, запросы подписки, трафик по дням), и мониторинг нод.
Здесь только чтение: бот ничего не меняет в панели и не пишет клиентам — готовый текст копирует и отправляет человек.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import html
import logging
import re
import time
import urllib.parse

from . import guard as gd

log = logging.getLogger(__name__)

DAY = 86400
USED_DAY = 20 * 2**20      # день «пользовался» — от 20 МБ (фоновое обновление подписки столько не тратит)
QUIET_DAY = 5 * 2**20      # меньше — VPN в этот день не пользовались
GAP_MIN, GAP_MAX = 2, 4    # пропал столько полных дней назад: раньше — рано тревожиться, позже — уже не новость
HABIT = 4                  # столько дней пользования до пропажи — это привычка, а не разовая проба
KEEP_LOST = 14 * DAY       # сколько держать пропавшего в списке
STALE_SUB = 3 * DAY        # подписку не обновляли дольше — в приложении могут быть старые ноды
ONLINE_NOW = 10 * 60
WAIT = 20 * 60             # через сколько смотреть, куда делись люди с упавшей ноды
IMPACT_EVERY = 6 * 3600    # об одной ноде — не чаще
SMALL = 3                  # меньше людей на ноде — отдельное сообщение ни к чему
TROUBLE = ('down', 'repairing', 'gave_up', 'ignored', 'confirm')


# ───────── приложения ─────────
def app_of(ua: str) -> tuple[str, tuple] | None:
    """«Happ/3.12.1/ios» → ('Happ', (3, 12, 1)); не разобрать — None."""
    m = re.match(r'\s*([A-Za-z][\w .\-]{0,30}?)[/ ]v?(\d+(?:\.\d+){1,3})', ua or '')
    return (m.group(1).strip(), tuple(int(x) for x in m.group(2).split('.'))) if m else None


def _family(platform: str) -> str:
    p = (platform or '').lower()
    return next((v for k, v in (('ipad', 'ios'), ('ios', 'ios'), ('iphone', 'ios'), ('android', 'android'), ('windows', 'windows'),
                                ('mac', 'macos'), ('darwin', 'macos'), ('linux', 'linux')) if k in p), '')


def device_name(d: dict) -> str:
    """«iPhone 15 (iOS 27.2)», «2602EPTC0G (Android 16)»; модели нет — только система."""
    model, sys = (d.get('model') or '').strip(), ' '.join(x for x in ((d.get('platform') or '').strip(), (d.get('os') or '').strip()) if x)
    return f'{model} ({sys})' if model and sys else model or sys or 'неизвестное устройство'


def versions(devices: list[dict]) -> dict:
    """Какие версии приложений у всех клиентов: {(приложение, система): [версии по возрастанию]}."""
    out: dict = {}
    for d in devices:
        a = app_of(d.get('ua') or '')
        if a:
            out.setdefault((a[0].lower(), _family(d.get('platform') or '')), []).append(a[1])
    return {k: sorted(v) for k, v in out.items()}


def outdated(d: dict, base: dict) -> str:
    """Приложение заметно старее, чем у остальных: «Happ 3.1, у большинства 4.3» или ''. Сравниваем с такой же системой."""
    a = app_of(d.get('ua') or '')
    vs = base.get((a[0].lower(), _family(d.get('platform') or ''))) if a else None
    if not vs or len(vs) < 10:
        return ''
    mid = vs[len(vs) // 2]
    if a[1][:2] >= mid[:2] or sum(1 for v in vs if v <= a[1]) > len(vs) * .15:
        return ''
    dot = lambda v: '.'.join(map(str, v[:3]))  # noqa: E731
    return f'{a[0]} {dot(a[1])}, у большинства {dot(mid)}'


# ───────── почему не работает ─────────
def _date(t: float, tz: int = 180) -> str:
    return (dt.datetime.fromtimestamp(t, dt.timezone.utc) + dt.timedelta(minutes=tz)).strftime('%d.%m.%Y')


def _ago(s: float) -> str:
    return f'{max(1, round(s / 60))} мин' if s < 5400 else f'{round(s / 3600)} ч' if s < 2 * DAY else f'{int(s // DAY)} дн.'


HELLO = 'Здравствуйте! '
REFRESH = ('Откройте приложение, обновите подписку (кнопка обновления рядом с её названием), выключите и снова включите VPN.')


def reasons(u: dict, devs: list[dict], subs: list[dict], trouble: dict, base: dict, now: float, tz: int = 180) -> list[dict]:
    """Что мешает клиенту, главное — первым: [{code, tone, title, text, reply}]. tone: bad — точно причина, warn — возможно,
    ok — мешать нечему. trouble — {uuid или имя ноды: что с ней}."""
    out: list[dict] = []

    def add(code, tone, title, text, reply=''):
        out.append({'code': code, 'tone': tone, 'title': title, 'text': text, 'reply': HELLO + reply if reply else ''})

    st, exp, cap, spent = u.get('status'), u.get('expire'), u.get('cap') or 0, u.get('spent') or 0
    online = u.get('online')
    if st == 'DISABLED':
        add('disabled', 'bad', 'Клиент отключён в панели', 'Подписка не работает, пока его не включат.',
            'Доступ к подписке сейчас приостановлен. Разберёмся и напишем вам.')
    if st == 'EXPIRED' or (exp and exp < now):
        add('expired', 'bad', 'Закончился срок', f'Подписка действовала до {_date(exp, tz)}.' if exp else 'Срок подписки вышел.',
            'Срок вашей подписки закончился' + (f' {_date(exp, tz)}' if exp else '') + '. Продлите её — VPN заработает сам, настраивать заново ничего не нужно.')
    if st == 'LIMITED' or (cap and spent >= cap):
        add('traffic', 'bad', 'Закончился трафик', f'Потрачено {gd.gb(spent)}' + (f' из {gd.gb(cap)}' if cap else '') + '.',
            'На вашей подписке закончился трафик' + (f': использовано {gd.gb(spent)} из {gd.gb(cap)}' if cap else '') + '. Можно докупить трафик или дождаться начала нового периода.')
    if out:
        return out   # остальное не важно, пока не решено это
    fresh = [r for r in subs if now - r['at'] < 3 * DAY]
    given = [r for r in fresh if r['type'] not in gd.BLOCKED]
    stop = [r for r in fresh if r['type'] in gd.BLOCKED]
    if stop and (not given or stop[0]['at'] > given[0]['at']):
        add('app', 'bad', 'Приложение не подходит', f'Панель отказала приложению «{stop[0]["ua"] or "без названия"}»'
            + (f' по правилу «{stop[0]["rule"]}»' if stop[0].get('rule') else '') + f' {_ago(now - stop[0]["at"])} назад.',
            'Ваше приложение не подходит для нашей подписки. Напишите, пожалуйста, какое у вас устройство (iPhone, Android, Windows или Mac), — подскажем, какое приложение поставить.')
    node = u.get('node') or ''
    now_on = bool(online and now - online < ONLINE_NOW)
    hit = trouble.get(node)
    if hit and not now_on:
        add('node', 'bad', f'Его нода не работает: {hit["name"]}', f'{hit["what"]}. Последний раз он был подключён через неё.',
            'На сервере, которым вы пользовались, сейчас неполадки, мы уже занимаемся. ' + REFRESH + ' Если не поможет, выберите в списке другую страну.')
    lim = int(u.get('limit') or 0)
    known = {d['hwid'] for d in devs}
    if lim and len(known) >= lim:
        add('devices', 'warn', f'Заняты все места: {len(known)} из {lim}', 'Уже добавленные устройства работают, а новое подписку не получит.',
            f'Подписка рассчитана на {lim} устр., и все места заняты. Если добавляете новое устройство, сначала удалите старое, которым не пользуетесь, и обновите подписку.')
    if not (u.get('used') or 0) and not online:
        add('never', 'warn', 'Ни разу не подключался', 'Подписку забирали, но VPN не включали.' if subs or u.get('opened') or devs else 'Подписку ещё не добавили в приложение.',
            'Похоже, подписка ещё не подключена. Откройте вашу ссылку на подписку на том устройстве, где нужен VPN, добавьте её в приложение и нажмите кнопку подключения. '
            'Если не получается, напишите, какое у вас устройство, — поможем по шагам.')
    opened = max([u.get('opened') or 0] + [r['at'] for r in given])
    if opened and now - opened > STALE_SUB and not now_on:
        add('stale', 'warn', 'Давно не обновлял подписку', f'Последний раз — {_ago(now - opened)} назад. С тех пор ноды могли поменяться.',
            'Скорее всего, в приложении остались старые серверы. ' + REFRESH)
    old = [(d, x) for d in devs if (x := outdated(d, base))]
    if old:
        rows = [f'{device_name(d)}: {x}' for d, x in old]
        names = list(dict.fromkeys(device_name(d) for d, _ in old))
        add('old', 'warn', 'Старое приложение' + (f' на устройствах: {len(old)}' if len(old) > 1 else ''), '\n'.join(rows[:6]) + (f'\nи ещё {len(rows) - 6}' if len(rows) > 6 else ''),
            f'У вас старая версия приложения: {", ".join(names[:4])}' + (' и другие' if len(names) > 4 else '') + '. Обновите его в App Store, Google Play или на сайте приложения, затем обновите в нём подписку.')
    if hit and now_on:
        add('node', 'warn', f'С его нодой неполадки: {hit["name"]}', f'{hit["what"]}, но он сейчас подключён.',
            'На вашем сервере сейчас неполадки. Выберите в приложении другую страну — должно стать лучше.')
    if now_on:
        out.insert(0, {'code': 'online', 'tone': 'ok', 'title': 'Сейчас подключён', 'text': f'Панель видела его {_ago(now - online)} назад. VPN у него включён, дело может быть в отдельном сайте или интернете.',
                       'reply': HELLO + 'Мы видим, что VPN у вас подключён. Напишите, пожалуйста, что именно не открывается, и вы сейчас через Wi-Fi или мобильный интернет (какой оператор)?'})
    if not out:
        add('clean', 'ok', 'Со стороны сервиса всё в порядке', 'Срок, трафик, места и нода в норме.' + (f' Последний раз был в сети {_ago(now - online)} назад.' if online else ''),
            'С вашей подпиской всё в порядке. ' + REFRESH + ' Если не поможет, напишите, какой у вас интернет: Wi-Fi или мобильный, и какой оператор.')
    order = {'bad': 0, 'ok': 1, 'warn': 2}
    return sorted(out, key=lambda r: order[r['tone']])


# ───────── тихо пропавшие ─────────
def gap_days(h: dict, used: int, now: float, tz: int) -> tuple[int, int] | None:
    """(сколько полных дней не пользуется, сколько дней пользовался до этого) по отметкам начала дней."""
    d = [gd.day_of(now - i * DAY, tz) for i in range(gd.HISTORY_DAYS)]
    if d[0] not in h:
        return None
    spent = [max(0, used - h[d[0]])] + [max(0, h[d[i - 1]] - h[d[i]]) if d[i - 1] in h and d[i] in h else None for i in range(1, len(d))]
    i = 0
    while i < len(spent) and spent[i] is not None and spent[i] < QUIET_DAY:
        i += 1
    return max(0, i - 1), sum(1 for x in spent[i:] if x is not None and x >= USED_DAY)   # сегодняшний день ещё не полный


def lost_now(ix: dict, hist: dict, now: float, tz: int) -> dict[str, dict]:
    """Кто пользовался каждый день и пропал 2–4 дня назад, хотя подписка оплачена и трафик есть."""
    out = {}
    for k, u in ix['users'].items():
        if u['status'] != 'ACTIVE' or not u.get('expire') or u['expire'] < now + DAY or (u.get('cap') and (u.get('spent') or 0) >= u['cap']):
            continue
        if u.get('online') and now - u['online'] < GAP_MIN * DAY:
            continue
        g = gap_days(hist.get(k) or {}, u['used'], now, tz)
        if g and GAP_MIN <= g[0] <= GAP_MAX and g[1] >= min(HABIT, gd.HISTORY_DAYS - 2 - g[0]):
            out[k] = {'gap': g[0], 'habit': g[1]}
    return out


def remember_way(mem: dict, ix: dict, info: dict, names: dict, now: float) -> dict:
    """Чем человек обычно пользуется: последняя нода, оператор и приложение — {ключ: [когда, нода, сеть, приложение]}."""
    out = {}
    for k, u in ix['users'].items():
        cur = list(mem.get(k) or [0, '', '', ''])
        conns = [c for c in (ix['conn'].get(k) or {}).values() if c['last'] and c['ip'] not in ix['sellers']]
        if conns:
            c = max(conns, key=lambda c: c['last'])
            cur = [int(c['last']), (c['nodes'] or [cur[1]])[-1], gd.holder(info, c['ip']) or cur[2], cur[3]]
        elif u.get('node') in names and (u.get('online') or 0) > cur[0]:
            cur[0], cur[1] = int(u['online']), names[u['node']]
        devs = ix['dev'].get(k) or []
        a = app_of(max(devs, key=lambda d: d['created'] or 0)['ua']) if devs else None
        cur[3] = a[0] if a else cur[3]
        if any(cur):
            out[k] = cur
    return out


WHAT = (('node', 1, 'нода'), ('net', 2, 'оператор'), ('app', 3, 'приложение'))


def common(keys: list[str], way: dict) -> dict | None:
    """Что объединяет пропавших: доля хотя бы половина из трёх и больше и вдвое выше, чем у остальных клиентов."""
    best = None
    for code, i, label in WHAT:
        mine = [way[k][i] for k in keys if k in way and way[k][i]]
        rest = [w[i] for k, w in way.items() if k not in keys and w[i]]
        if len(mine) < 3 or not rest:
            continue
        v = max(set(mine), key=lambda x: (mine.count(x), x))
        share, usual = mine.count(v) / len(mine), rest.count(v) / len(rest)
        if share >= .5 and mine.count(v) >= 3 and share >= 2 * usual and (best is None or share - usual > best['gain']):
            best = {'what': code, 'label': label, 'value': v, 'n': mine.count(v), 'of': len(mine), 'usual': round(usual * 100), 'gain': share - usual}
    return best


def common_text(c: dict) -> str:
    return f'{c["label"]} «{c["value"]}» — у {c["n"]} из {c["of"]}, хотя среди остальных это {c["usual"]}%'


def lost_text(prof: dict, new: list[dict], total: int, c: dict | None) -> str:
    e = html.escape
    out = [f'👋 <b>Перестали пользоваться</b> · {e(prof["name"])}',
           'Подписка оплачена, раньше включали каждый день, а теперь тишина. Возможно, у них что-то сломалось, и они молчат.', '']
    for x in new[:12]:
        way = ' · '.join(e(v) for v in (x['node'], x['net'][:30], x['app']) if v)
        out.append(f'• <code>{e(x["name"])}</code>' + (f' · <code>{e(x["handle"])}</code>' if x['handle'] else '') + f' — {x["gap"]} дн.' + (f' ({way})' if way else ''))
    if len(new) > 12:
        out.append(f'… и ещё {len(new) - 12}')
    if c:
        out += ['', f'🔎 <b>Общее:</b> {e(common_text(c))}. Начните с этого.']
    out += ['', (f'Всего таких сейчас: {total}. ' if total > len(new) else '') + 'Причина и готовый ответ — «Ещё» → «Клиенты».']
    return '\n'.join(out)


# ───────── раздел ─────────
class Clients:
    def __init__(self, store, notify, guard, button=None, wait: float = WAIT):
        self.store, self.notify, self.guard, self.button, self.wait = store, notify, guard, button, wait
        self._base: dict[int, tuple[float, dict]] = {}   # группа → (когда, {кто: (нода, был в сети)}) — до сбоя
        self._busy: set = set()
        self._tasks: set = set()

    def get(self, key, default):
        return self.guard.get(key, default)

    def _bg(self, coro) -> None:
        t = asyncio.create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    # ── что с нодами ──
    def nodes(self, prof: dict) -> list[dict]:
        from .pcache import CACHE
        hit = CACHE.peek(prof, 'nodes') if hasattr(CACHE, 'peek') else None
        return [n for n in hit or [] if isinstance(n, dict) and n.get('uuid')]

    def trouble(self, prof: dict, nodes: list[dict]) -> dict:
        """{uuid, id: {name, what}} — ноды, которые сейчас не работают."""
        off, out = self.get(f'ap:off:{prof["id"]}', {}), {}
        mon = {st.get('uuid'): st for st in self.store.mon_all(f'{prof["id"]}:').values() if st.get('kind', 'node') == 'node'}
        for n in nodes:
            st = mon.get(n['uuid']) or {}
            what = ('выключена в панели' if n.get('isDisabled') else 'нет связи с панелью' if n['uuid'] in off or not n.get('isConnected', True)
                    else 'не открывается из России' if st.get('status') in TROUBLE else '')
            if what:
                for i in (n['uuid'], n.get('id')):
                    if i not in (None, ''):
                        out[str(i)] = {'name': n.get('name') or '', 'what': what[0].upper() + what[1:]}
        return out

    # ── карточка ──
    def live(self, prof: dict, key: str) -> tuple[dict | None, list | None]:
        """Свежие данные клиента и его устройств прямо из панели; не вышло — None (возьмём последнюю проверку)."""
        p, q = self.guard.panel(prof), urllib.parse.quote(key, safe='')
        u = devs = None
        try:
            u = gd.norm_user(p.call('GET', f'/api/users/{q}'))
        except Exception as e:  # noqa: BLE001
            log.info('client live %s: %s', prof.get('id'), e)
        if u:
            try:
                r = p.call('GET', f'/api/hwid/devices/{q}')
                rows = r.get('devices') if isinstance(r, dict) else r
                devs = [x for x in (gd.norm_device({'userUuid': key, **d}) for d in rows or [] if isinstance(d, dict)) if x]
            except Exception as e:  # noqa: BLE001
                log.info('client devices %s: %s', prof.get('id'), e)
        return u, devs

    def why(self, prof: dict, key: str, now: float | None = None) -> dict | None:
        now, pid = now or time.time(), prof['id']
        snap = self.get(f'guard:snap:{pid}', {})
        su = next((x for x in snap.get('users') or [] if x['key'] == key), None)
        u, devs = self.live(prof, key)
        fresh = u is not None
        u = u or su
        if u is None:
            return None
        ids = {key} | set(u.get('ids') or [])
        if devs is None:
            devs = [d for d in snap.get('devices') or [] if d['owner'] in ids]
        subs = sorted((r for r in snap.get('subs') or [] if r['owner'] in ids), key=lambda r: -r['at'])
        nodes = self.nodes(prof)
        names = {str(i): n.get('name') or '' for n in nodes for i in (n['uuid'], n.get('id')) if i not in (None, '')}
        tz = gd.cfg(prof)['tz'] or 180
        rs = reasons(u, devs, subs, self.trouble(prof, nodes), versions(snap.get('devices') or []), now, tz)
        way = self.get(f'guard:way:{pid}', {}).get(key) or [0, '', '', '']
        return {'key': key, 'name': u['name'], 'handle': u.get('handle') or '', 'tg': u.get('tg'), 'status': u['status'], 'fresh': fresh,
                'at': int(now if fresh else snap.get('at') or now), 'reasons': rs, 'expire': u.get('expire'), 'spent': u.get('spent') or 0, 'cap': u.get('cap') or 0,
                'devices': len({d['hwid'] for d in devs}), 'limit': u.get('limit'), 'online': u.get('online'), 'node': names.get(str(u.get('node') or '')) or way[1],
                'net': way[2], 'opened': max([u.get('opened') or 0] + [r['at'] for r in subs if r['type'] not in gd.BLOCKED]) or None,
                'apps': sorted({(d['ua'] or '')[:40] for d in devs if d['ua']})[:6], 'card': su is not None}

    def find(self, prof: dict, q: str, limit: int = 20) -> list[dict]:
        """Имя, @ник или Telegram ID: по последней проверке Стража, а если её не было — точное имя прямо в панели."""
        q = q.strip()
        if len(q) < 2:
            return []
        low, users = q.lower(), self.get(f'guard:snap:{prof["id"]}', {}).get('users') or []
        hit = [u for u in users if low in u['name'].lower() or low.lstrip('@') in (u.get('handle') or '').lower() or q == str(u.get('tg') or '')]
        if not hit:
            p = self.guard.panel(prof)
            paths = [f'/api/users/by-username/{urllib.parse.quote(q.lstrip("@"), safe="")}'] + ([f'/api/users/by-telegram-id/{q}'] if q.isdigit() else [])
            for path in paths:
                try:
                    r = p.call('GET', path)
                except Exception:  # noqa: BLE001 — нет такого
                    continue
                hit += [x for x in (gd.norm_user(u) for u in (r if isinstance(r, list) else [r]) if isinstance(u, dict)) if x]
        return [{'key': u['key'], 'name': u['name'], 'handle': u.get('handle') or '', 'tg': u.get('tg'), 'status': u['status']} for u in hit[:limit]]

    # ── пропавшие ──
    async def after_check(self, prof: dict, ix: dict, hist: dict, info: dict, now: float) -> None:
        """После каждой проверки Стража: запомнить, чем пользуются, найти пропавших, раз в день — сообщить о новых."""
        pid, tz = prof['id'], gd.cfg(prof)['tz']
        names = {str(i): n.get('name') or '' for n in self.nodes(prof) for i in (n['uuid'], n.get('id')) if i not in (None, '')}
        way = remember_way(self.get(f'guard:way:{pid}', {}), ix, info, names, now)
        self.guard.put(f'guard:way:{pid}', way)
        old = self.get(f'clients:lost:{pid}', {})
        cur = lost_now(ix, hist, now, tz)
        out = {}
        for k in {*old, *cur}:
            u, x = ix['users'].get(k), old.get(k) or {}
            if u is None or u['status'] != 'ACTIVE' or (u.get('expire') or 0) < now or now - x.get('at', now) > KEEP_LOST:
                continue
            if x and u['used'] - x.get('used', u['used']) >= QUIET_DAY:
                continue             # снова пользуется
            out[k] = {'at': x.get('at') or now, 'gap0': x.get('gap0') or cur[k]['gap'], 'used': x.get('used', u['used']), 'told': x.get('told', False), 'hide': x.get('hide', False)}
        new = [k for k, x in out.items() if not x['told'] and not x['hide']]
        day = gd.day_of(now, tz or 180)
        if new and self.store.get(f'clients:told:{pid}') != day:
            rows = [self.row(k, out[k], ix['users'][k], way, now) for k in new]
            live = [k for k, x in out.items() if not x['hide']]
            for k in new:
                out[k]['told'] = True
            self.guard.put(f'clients:lost:{pid}', out)
            self.store.set(f'clients:told:{pid}', day)
            await self.notify.emit('client.lost', lost_text(prof, rows, len(live), common(live, way)), prof, self.button() if self.button else None)
            return
        self.guard.put(f'clients:lost:{pid}', out)

    @staticmethod
    def row(k: str, x: dict, u: dict, way: dict, now: float) -> dict:
        w = way.get(k) or [0, '', '', '']
        return {'key': k, 'name': u['name'], 'handle': u.get('handle') or '', 'gap': x['gap0'] + int((now - x['at']) // DAY), 'node': w[1], 'net': w[2], 'app': w[3],
                'expire': u.get('expire')}

    def view(self, prof: dict, now: float | None = None) -> dict:
        now, pid = now or time.time(), prof['id']
        lost, way = self.get(f'clients:lost:{pid}', {}), self.get(f'guard:way:{pid}', {})
        users = {u['key']: u for u in self.get(f'guard:snap:{pid}', {}).get('users') or []}
        live = [k for k, x in lost.items() if not x['hide'] and k in users]
        c = common(live, way)
        return {'on': gd.cfg(prof)['on'], 'lost': sorted((self.row(k, lost[k], users[k], way, now) for k in live), key=lambda r: r['gap']),
                'common': common_text(c) if c else '', 'days': len({d for h in list(self.get(f'guard:traf:{pid}', {}).values())[:200] for d in h}),
                'need': HABIT + GAP_MIN + 1, 'impact': self.get(f'clients:impact:{pid}', [])[:5]}

    def hide(self, pid: int, key: str) -> None:
        lost = self.get(f'clients:lost:{pid}', {})
        if key in lost:
            lost[key]['hide'] = True
            self.guard.put(f'clients:lost:{pid}', lost)

    # ── кого задела авария ──
    def people(self, prof: dict) -> dict:
        """Кто через какую ноду был в сети последним: {ключ: (нода, когда, имя, @)}."""
        us = [x for x in (gd.norm_user(u) for u in gd.pages(self.guard.panel(prof).call, '/api/users', 'users')) if x]
        return {u['key']: (str(u.get('node') or ''), u.get('online') or 0, u['name'], u.get('handle') or '') for u in us
                if u.get('node') and not u['name'].startswith('bridge_')}

    def mark(self, prof: dict, now: float | None = None) -> None:
        """Нода только что перестала отвечать: запомнить, кто где был, пока люди не разошлись."""
        now = now or time.time()
        if now - self._base.get(prof['id'], (0,))[0] < 600 or ('m', prof['id']) in self._busy:
            return
        self._busy.add(('m', prof['id']))

        async def go():
            try:
                self._base[prof['id']] = (now, await asyncio.to_thread(self.people, prof))
            except Exception as e:  # noqa: BLE001 — это лишь дополнение к сообщению о ноде
                log.info('impact mark %s: %s', prof.get('id'), e)
            finally:
                self._busy.discard(('m', prof['id']))
        self._bg(go())

    def follow(self, prof: dict, node: dict) -> None:
        """О ноде сообщили: через 20 минут посмотреть, куда делись её люди. node — {uuid, id, name}."""
        key = f'clients:hit:{prof["id"]}:{node["uuid"]}'
        now = time.time()
        if now - float(self.store.get(key) or 0) < IMPACT_EVERY:
            return
        self.store.set(key, str(now))
        self._bg(self._follow(prof, node, now))

    async def _follow(self, prof: dict, node: dict, began: float) -> None:
        try:
            at, was = self._base.get(prof['id'], (0, {}))
            if began - at > 3600:
                at, was = began, await asyncio.to_thread(self.people, prof)
            await asyncio.sleep(self.wait)
            res = impact(node, at, was, await asyncio.to_thread(self.people, prof))
            if not res or res['total'] < SMALL:
                return
            res.update(name=node.get('name') or '', at=int(began))
            pid = prof['id']
            self.guard.put(f'clients:impact:{pid}', ([res] + self.get(f'clients:impact:{pid}', []))[:20])
            await self.notify.emit('node.impact', impact_text(prof, res), prof, self.button() if self.button else None,
                                   about=[{'key': f'{pid}:{res["name"]}', 'name': res['name'], 'group': prof.get('name', ''),
                                           'line': f'задело {res["total"]} чел.: на другие ноды перешли {res["moved"]}, без VPN {res["gone"]}'}])
        except Exception as e:  # noqa: BLE001
            log.info('impact %s: %s', prof.get('id'), e)


def impact(node: dict, at: float, was: dict, cur: dict) -> dict | None:
    """Что стало с людьми упавшей ноды: перешли на другую, остались на ней (кому-то она открывается) или пропали."""
    ids = {str(x) for x in (node.get('uuid'), node.get('id')) if x not in (None, '')}
    hit = {k: v for k, v in was.items() if v[0] in ids and at - v[1] < 20 * 60}
    if not hit:
        return None
    moved, stay, gone = [], [], []
    for k, v in hit.items():
        c = cur.get(k)
        # в сети уже после сбоя: отметка новее той, что была
        seen = bool(c and c[1] > max(v[1], at) + 5 * 60)
        (gone if not seen else stay if c[0] in ids else moved).append({'key': k, 'name': v[2], 'handle': v[3]})
    return {'total': len(hit), 'moved': len(moved), 'stay': len(stay), 'gone': len(gone), 'who': gone[:50]}


IMPACT_REPLY = ('Здравствуйте! На одном из серверов сейчас неполадки, мы уже занимаемся. Откройте приложение, обновите подписку, выключите и снова '
                'включите VPN. Если не поможет, выберите другую страну.')


def impact_text(prof: dict, r: dict) -> str:
    e = html.escape
    out = [f'👥 <b>{e(r["name"])}</b> · {e(prof["name"])}', f'Когда нода пропала, через неё сидели {r["total"]} чел. Прошло 20 минут:',
           f'• перешли на другие ноды: {r["moved"]}'] + ([f'• всё ещё работают через неё: {r["stay"]}'] if r['stay'] else []) + [f'• без VPN: {r["gone"]}']
    if r['gone']:
        out += ['', 'Кто без VPN: ' + ', '.join(f'<code>{e(x["handle"] or x["name"])}</code>' for x in r['who'][:20]) + (f' и ещё {r["gone"] - 20}' if r['gone'] > 20 else ''),
                'Часть могла просто выключить VPN сама.', '', 'Текст для них:', f'<code>{e(IMPACT_REPLY)}</code>']
    return '\n'.join(out)
