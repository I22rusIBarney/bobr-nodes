"""Запасные ноды: стоят готовыми, но клиентам не видны — их хосты выключены. Ноду группы заблокировали из России —
запасная встаёт рядом с ней (те же теги балансировщика и сквады). Ожила или заменена — запасная возвращается в резерв.
Хосты заблокированной ноды не трогаем: по ним мониторинг видит, что она ожила, и чинит её как обычно.

Состояние — store `spare:{pid}`: {nodes: {uuid: {name, was: {хост: как было}, checked, ok, told}},
swaps: [{for, name, addr, spare, at, squads: [[сквад, inbound]], ok_at}]}. Менять — только под engine.PANEL_LOCK.
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import time

from . import engine
from .engine import StepError

log = logging.getLogger(__name__)
CALM = 3600             # нода проходит проверки столько — запасную можно убирать
RETRY = 3600            # не нашлось живой запасной — пробуем снова не раньше
DAILY = 24 * 3600       # запасная, которой никто не пользуется, тоже могла попасть в бан
DOWN = ('down', 'repairing', 'gave_up', 'confirm')
FIELDS = ('isDisabled', 'isHidden', 'tags')


def load(store, pid: int) -> dict:
    try:
        st = json.loads(store.get(f'spare:{pid}') or '{}') or {}
    except ValueError:
        st = {}
    return {'nodes': st.get('nodes') or {}, 'swaps': st.get('swaps') or [], 'tried': st.get('tried') or {}}


def save(store, pid: int, st: dict) -> None:
    store.set(f'spare:{pid}', json.dumps(st, ensure_ascii=False) if st['nodes'] or st['swaps'] else '')


def idle(store, pid: int) -> set[str]:
    """Ноды, которые сейчас в резерве: людей на них нет, и это нормально."""
    st = load(store, pid)
    return set(st['nodes']) - {s['spare'] for s in st['swaps']}


def _ib(h: dict) -> str:
    return str((h.get('inbound') or {}).get('configProfileInboundUuid') or '')


def _snap(h: dict) -> dict:
    return {'isDisabled': bool(h.get('isDisabled')), 'isHidden': bool(h.get('isHidden')), 'tags': list(h.get('tags') or [])}


def owned(panel, store, pid: int) -> tuple[list[dict], dict[str, list[tuple[dict, bool]]], list[dict]]:
    """(ноды, {uuid ноды: [(хост, прямой ли)]} — только хосты одной этой ноды, шаблоны). Выключенные хосты тоже считаем."""
    from . import services as svc
    from .monitor import Monitor, resolve_all
    from .viaexit import is_chain
    nodes, hosts, tpls = panel.call('GET', '/api/nodes'), panel.call('GET', '/api/hosts'), panel.templates()
    inj = {t['uuid'] for t in tpls if isinstance(t.get('templateJson'), dict) and not is_chain(t['templateJson'])
           and (t['templateJson'].get('remnawave') or {}).get('injectHosts')}
    dns = resolve_all({n['address'] for n in nodes} | {h.get('address') or '' for h in hosts})
    by, _ = Monitor.assign(nodes, [{**h, 'isDisabled': False} for h in hosts], dns, svc.bot_jobs_by_ip(store, pid), inj)
    real, count = {h['uuid']: h for h in hosts}, {}
    for rows in by.values():
        for h, _d in rows:
            count[h['uuid']] = count.get(h['uuid'], 0) + 1
    addr = {n['address']: n['uuid'] for n in nodes}
    return nodes, {addr[a]: [(real[h['uuid']], d) for h, d in rows if count[h['uuid']] == 1] for a, rows in by.items()}, tpls


def why_not(store, pid: int, uuid: str) -> str:
    """Почему ноду нельзя держать в запасе; '' — можно."""
    for x in store.relays():
        if x['pid'] == pid and uuid in (x.get('node_uuid'), (x.get('made') or {}).get('node')):
            return 'это часть моста через Россию'
    if any(s['for'] == uuid for s in load(store, pid)['swaps']):
        return 'её сейчас подменяет запасная'
    return ''


def mark(panel, store, pid: int, uuid: str, logf) -> None:
    """Убрать ноду в запас: её хосты выключаются, как были — запоминаем."""
    st = load(store, pid)
    if uuid in st['nodes']:
        return
    why = why_not(store, pid, uuid)
    nodes, own, _ = owned(panel, store, pid)
    n = next((x for x in nodes if x['uuid'] == uuid), None)
    if not n:
        raise StepError('ноды нет в панели')
    hosts = [h for h, _d in own.get(uuid) or []]
    if not why and store.mon(f'{pid}:{n["address"]}').get('status') in DOWN:
        why = 'она сейчас недоступна из России'
    if not why and not hosts:
        why = 'у неё нет своих хостов'
    used = {h for x in store.upstreams(pid) for h in ((x.get('via') or {}).get('hosts') or [])}
    if not why and used & {h['uuid'] for h in hosts}:
        why = 'через неё выходят серверы продавца'
    others = [u for u, hs in own.items() if u != uuid and u not in st['nodes'] and any(not h.get('isDisabled') for h, _d in hs)]
    if not why and not others:
        why = 'других рабочих нод в группе нет'
    if why:
        raise StepError(f'«{n.get("name")}» в запас нельзя: {why}')
    st['nodes'][uuid] = {'name': n.get('name') or n['address'], 'was': {h['uuid']: _snap(h) for h in hosts}}
    save(store, pid, st)       # сначала запомнить: если панель оборвётся на полпути, вернуть всё равно можно
    for h in hosts:
        if not h.get('isDisabled'):
            panel.call('PATCH', '/api/hosts', {'uuid': h['uuid'], 'isDisabled': True})
    logf(f'«{n.get("name")}» — в запасе, хостов выключено: {len(hosts)}')


def _put(panel, have: dict[str, dict], was: dict[str, dict], **over) -> None:
    for hu, w in was.items():
        h = have.get(hu)
        want = {**w, **over}
        if h and _snap(h) != want:
            panel.call('PATCH', '/api/hosts', {'uuid': hu, **want})


def unmark(panel, store, pid: int, uuid: str, logf) -> None:
    """Вернуть ноду в обычные: хосты — как были до запаса."""
    st = load(store, pid)
    x = st['nodes'].get(uuid)
    if not x:
        return
    if not any(s['spare'] == uuid for s in st['swaps']):    # уже работает вместо другой — просто остаётся в строю
        _put(panel, {h['uuid']: h for h in panel.call('GET', '/api/hosts')}, x['was'])
    st['nodes'].pop(uuid)
    st['swaps'] = [s for s in st['swaps'] if s['spare'] != uuid]
    save(store, pid, st)
    logf(f'«{x["name"]}» снова обычная нода')


def swap_in(panel, store, pid: int, uuid: str, spare: str, now: float, logf) -> list[str]:
    """Поставить запасную spare рядом с заблокированной нодой uuid. Вернуть замечания для человека."""
    st = load(store, pid)
    x = st['nodes'].get(spare)
    if not x or any(s['spare'] == spare or s['for'] == uuid for s in st['swaps']):
        raise StepError('запасная уже занята')
    nodes, own, tpls = owned(panel, store, pid)
    n = next((k for k in nodes if k['uuid'] == uuid), None)
    if not n:
        raise StepError('ноды нет в панели')
    mine = [h for h, d in own.get(uuid) or [] if not h.get('isDisabled')]
    direct = [h for h, d in own.get(uuid) or [] if d and not h.get('isDisabled')] or mine
    if not mine:
        raise StepError('у заблокированной ноды нет включённых хостов')
    hosts = {h['uuid']: h for h in panel.call('GET', '/api/hosts')}
    use = {u: w for u, w in x['was'].items() if u in hosts and not w['isDisabled']} or {u: w for u, w in x['was'].items() if u in hosts}
    if not use:
        raise StepError('у запасной не осталось хостов')
    tags = list(dict.fromkeys(t for h in direct for t in h.get('tags') or []))
    hidden = all(h.get('isHidden') for h in direct)
    rec = {'for': uuid, 'name': n.get('name') or n['address'], 'addr': n['address'], 'spare': spare, 'at': int(now), 'squads': []}
    st['swaps'].append(rec)
    save(store, pid, st)
    blocked, need = {_ib(h) for h in mine} - {''}, {_ib(hosts[u]) for u in use} - {''}
    for sq in panel.call('GET', '/api/internal-squads')['internalSquads']:
        ids = [i['uuid'] for i in sq.get('inbounds') or []]
        miss = sorted(need - set(ids))
        if blocked & set(ids) and miss:
            rec['squads'] += [[sq['uuid'], ib] for ib in miss]
            save(store, pid, st)
            panel.call('PATCH', '/api/internal-squads', {'uuid': sq['uuid'], 'inbounds': ids + miss})
            logf(f'сквад «{sq.get("name", "")}»: добавлен вход запасной ноды')
    for u, w in use.items():
        panel.call('PATCH', '/api/hosts', {'uuid': u, 'isDisabled': False, 'isHidden': hidden, 'tags': list(dict.fromkeys([*w['tags'], *tags]))})
    try:
        panel.place_hosts(list(use), {'after': direct[0]['uuid']}, logf)
    except StepError as e:     # порядок — не главное
        logf(f'порядок хостов не поменялся: {e}')
    text = json.dumps([t.get('templateJson') for t in tpls])
    return ['балансировщик выбирает хосты поимённо — добавьте в него хосты запасной сами'] if any(h['uuid'] in text for h in mine) else []


def swap_out(panel, store, pid: int, uuid: str, logf) -> dict | None:
    """Нода uuid снова в строю (или заменена) — запасную обратно в резерв. Вернуть запись подмены."""
    st = load(store, pid)
    rec = next((s for s in st['swaps'] if s['for'] == uuid), None)
    if not rec:
        return None
    x = st['nodes'].get(rec['spare'])
    if x:
        _put(panel, {h['uuid']: h for h in panel.call('GET', '/api/hosts')}, x['was'], isDisabled=True)
    for sq, ib in rec['squads']:
        try:
            cur = panel.call('GET', f'/api/internal-squads/{sq}')
            ids = [i['uuid'] for i in cur.get('inbounds') or []]
            if ib in ids:
                panel.call('PATCH', '/api/internal-squads', {'uuid': sq, 'inbounds': [i for i in ids if i != ib]})
        except StepError as e:
            logf(f'сквад: {e}')
    st['swaps'] = [s for s in st['swaps'] if s is not rec]
    save(store, pid, st)
    return rec


class Spares:
    """Решает по состоянию мониторинга, когда ставить и убирать запасные; вызывается после каждой проверки группы."""

    def __init__(self, store, say, ip_check, ip_of):
        self.store, self.say, self.ip_check, self.ip_of = store, say, ip_check, ip_of
        self.busy: set[int] = set()

    async def tick(self, prof: dict, panel, nodes: list[dict], now: float | None = None) -> None:
        pid = prof['id']
        if pid in self.busy or not (st := load(self.store, pid))['nodes']:
            return
        self.busy.add(pid)
        try:
            await self._tick(prof, panel, {n['uuid']: n for n in nodes if n.get('uuid')}, st, now or time.time())
        finally:
            self.busy.discard(pid)

    async def _locked(self, fn, *a):
        lines: list[str] = []

        def run():
            with engine.PANEL_LOCK:
                return fn(*a, lines.append)
        try:
            return await asyncio.to_thread(run)
        finally:
            for t in lines:
                log.info('spare: %s', t)

    def _patch(self, pid: int, uuid: str, **kw) -> None:
        with engine.PANEL_LOCK:
            st = load(self.store, pid)
            if uuid in st['nodes']:
                st['nodes'][uuid].update(kw)
                save(self.store, pid, st)

    async def _tick(self, prof: dict, panel, by: dict, st: dict, now: float) -> None:
        pid, g = prof['id'], html.escape(prof.get('name', ''))
        nm = lambda u: html.escape((st['nodes'].get(u) or {}).get('name') or '')  # noqa: E731
        mon = {v.get('uuid'): v for v in self.store.mon_all(f'{pid}:').values() if v.get('kind', 'node') == 'node'}
        # 1. вернуть в резерв
        back, freed = [], set()
        for s in st['swaps']:
            m = mon.get(s['for']) or {}
            if s['for'] not in by and m.get('status') != 'replaced':
                if s['spare'] in by:   # ноду убрали руками — запасная остаётся работать вместо неё
                    await self._locked(self._adopt, pid, s['spare'])
                    await self.say(prof, f'🔁 <b>{nm(s["spare"])}</b> · {g}\nноды «{html.escape(s["name"])}» больше нет, поэтому запасная осталась работать вместо неё. Она теперь обычная нода.')
                continue
            if s['for'] in by and m.get('status') != 'replaced' and (m.get('status') != 'ok' or not m.get('data')):
                if s.get('ok_at'):
                    await self._locked(self._ok_at, pid, s['for'], 0)
                continue
            if not s.get('ok_at') and m.get('status') != 'replaced':
                await self._locked(self._ok_at, pid, s['for'], now)
                continue
            if m.get('status') == 'replaced' or now - s['ok_at'] >= CALM:
                back.append(s)
        for s in back:
            await self._locked(swap_out, panel, self.store, pid, s['for'])
            freed.add(s['spare'])
            await self.say(prof, f'↩️ <b>{nm(s["spare"])}</b> · {g}\nснова в резерве: «{html.escape(s["name"])}» '
                                 + ('заменена новой нодой.' if (mon.get(s['for']) or {}).get('status') == 'replaced' else 'час работает без сбоев.'))
        for s in st['swaps']:          # запасная подменяла другую запасную, а та ушла в резерв
            if s['for'] in freed and s not in back:
                await self._locked(swap_out, panel, self.store, pid, s['for'])
        # 2. поставить вместо заблокированной
        st = load(self.store, pid)
        covered = {s['for'] for s in st['swaps']}
        free = [u for u in st['nodes'] if u not in {s['spare'] for s in st['swaps']} and u in by
                and by[u].get('isConnected') and not by[u].get('isDisabled')]
        for u, m in mon.items():
            if m.get('status') not in DOWN or u not in by or u in covered or u in free or now - st['tried'].get(u, 0) < RETRY:
                continue
            cc = by[u].get('countryCode')
            for cand in sorted(free, key=lambda x: by[x].get('countryCode') != cc):
                if not await self.alive(prof, by[cand], now):
                    continue
                try:
                    notes = await self._locked(swap_in, panel, self.store, pid, u, cand, now)
                except StepError as e:
                    log.info('spare %s: %s', pid, e)
                    await self.say(prof, f'⚠️ <b>{nm(cand)}</b> · {g}\nне получилось поставить запасную вместо «{html.escape(m.get("name") or "")}»: {html.escape(str(e))}')
                    await self._locked(self._undo, panel, pid, u)
                    break
                free.remove(cand)
                far = by[cand].get('countryCode') != cc
                await self.say(prof, f'🛟 <b>{nm(cand)}</b> · {g}\nзапасная встала рядом с заблокированной «{html.escape(m.get("name") or by[u]["address"])}».'
                               + (' Страна другая: своей запасной не было.' if far else '') + ' Клиенты увидят её, когда приложение обновит подписку. '
                               'Когда нода оживёт, уберу запасную сам.' + ''.join(f'\n⚠️ {html.escape(x)}' for x in notes))
                break
            else:
                await self._locked(self._tried, pid, u, now)
                if free:
                    log.info('spare %s: ни одна запасная не открывается из России', pid)
        # 3. раз в сутки проверить, что резерв жив
        for u in free:
            x = load(self.store, pid)['nodes'].get(u) or {}
            if now - x.get('checked', 0) >= DAILY:
                await self.alive(prof, by[u], now)

    async def alive(self, prof: dict, n: dict, now: float) -> bool:
        """Открывается ли запасная из России; перестала — сказать один раз."""
        pid, u = prof['id'], n['uuid']
        try:
            ip = await asyncio.to_thread(self.ip_of, prof, n)
            r = await self.ip_check(ip, tries=2) if ip else None
        except Exception:  # noqa: BLE001 — проверка сорвалась: ничего не утверждаем
            log.exception('spare check')
            r = None
        ok = None if r is None else not r['blocked']
        x = load(self.store, pid)['nodes'].get(u) or {}
        if ok is False and not x.get('told'):
            await self.say(prof, f'🟠 <b>{html.escape(x.get("name") or "")}</b> · {html.escape(prof.get("name", ""))}\nзапасная нода не открывается из России. '
                                 'Подменить другую она не сможет — смените ей IP или поставьте новую.')
        self._patch(pid, u, checked=int(now), ok=ok, told=ok is False or bool(ok is None and x.get('told')))
        return bool(ok)

    # правки состояния — под тем же замком, что и правки панели
    def _adopt(self, pid: int, spare: str, _log) -> None:
        st = load(self.store, pid)
        st['nodes'].pop(spare, None)
        st['swaps'] = [s for s in st['swaps'] if s['spare'] != spare]
        save(self.store, pid, st)

    def _ok_at(self, pid: int, uuid: str, at: float, _log) -> None:
        st = load(self.store, pid)
        for s in st['swaps']:
            if s['for'] == uuid:
                s['ok_at'] = int(at)
        save(self.store, pid, st)

    def _tried(self, pid: int, uuid: str, now: float, _log) -> None:
        st = load(self.store, pid)
        st['tried'] = {k: v for k, v in st['tried'].items() if now - v < RETRY} | {uuid: int(now)}
        save(self.store, pid, st)

    def _undo(self, panel, pid: int, uuid: str, logf) -> None:
        """Панель оборвалась на середине: вернуть, как было, и попробовать позже."""
        try:
            swap_out(panel, self.store, pid, uuid, logf)
        finally:
            self._tried(pid, uuid, time.time(), logf)


def view(store, pid: int, nodes: list[dict]) -> dict:
    st = load(store, pid)
    inuse = {s['spare']: s for s in st['swaps']}
    out = []
    for n in nodes:
        x = st['nodes'].get(n['uuid'])
        s = inuse.get(n['uuid'])
        out.append({'uuid': n['uuid'], 'name': n.get('name') or n['address'], 'cc': n.get('countryCode') or '', 'on': bool(x),
                    'up': bool(n.get('isConnected')) and not n.get('isDisabled'), 'for': s['name'] if s else '', 'at': s['at'] if s else None,
                    'ok': (x or {}).get('ok'), 'checked': (x or {}).get('checked'), 'why': '' if x else why_not(store, pid, n['uuid'])})
    return {'nodes': out}
