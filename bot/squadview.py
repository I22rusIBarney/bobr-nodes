"""Кому видны хосты: сквад даёт доступ к inbound, а у самого хоста есть ещё своё ограничение — «кроме этих сквадов» или
«только эти» (Remnawave 3.x: internalSquads, раньше — список excludedInternalSquads). Inbound обычно общий для многих нод,
поэтому «личную» ноду отличает только ограничение хоста. Здесь — как его прочитать, поменять и не расширить круг тех,
кто видит ноду, когда бот переводит её в другой профиль."""
from __future__ import annotations

from . import engine

EXCEPT, ONLY = 'EXCLUDE', 'ALLOW_ONLY'


def ib_of(h: dict) -> str:
    return (h.get('inbound') or {}).get('configProfileInboundUuid') or ''


def rule(h: dict) -> tuple[str, set[str]]:
    x = h.get('internalSquads')
    if isinstance(x, dict):
        return (ONLY if x.get('mode') == ONLY else EXCEPT), set(x.get('squads') or [])
    return EXCEPT, set(h.get('excludedInternalSquads') or [])


def can_limit(h: dict) -> bool:
    """Умеет ли панель ограничивать хост по сквадам."""
    return isinstance(h.get('internalSquads'), dict) or isinstance(h.get('excludedInternalSquads'), list)


def allows(h: dict, sq: str) -> bool:
    mode, squads = rule(h)
    return (sq in squads) == (mode == ONLY)


def sees(h: dict, sq: str, inbounds) -> bool:
    return ib_of(h) in inbounds and allows(h, sq)


def fields(h: dict, mode: str, squads: set[str]) -> dict | None:
    """Поля запроса к панели; None — эта панель так не умеет."""
    if isinstance(h.get('internalSquads'), dict):
        return {'internalSquads': {'mode': mode, 'squads': sorted(squads)}}
    if isinstance(h.get('excludedInternalSquads'), list) and mode == EXCEPT:
        return {'excludedInternalSquads': sorted(squads)}
    return None


def copy_fields(h: dict) -> dict:
    """Ограничение хоста — для его копии (дополнительный вход, запасной XHTTP); без ограничения — пусто."""
    mode, squads = rule(h)
    return (fields(h, mode, squads) or {}) if squads else {}


def set_rule(panel, h: dict, mode: str, squads: set[str]) -> bool:
    f = fields(h, mode, squads)
    if f is None or (mode, set(squads)) == rule(h):
        return False
    panel.call('PATCH', '/api/hosts', {'uuid': h['uuid'], **f})
    h.update(f)
    return True


def hide_from(panel, h: dict, sq: str) -> bool:
    mode, squads = rule(h)
    if mode == ONLY:
        return bool(squads - {sq}) and set_rule(panel, h, ONLY, squads - {sq})
    return set_rule(panel, h, EXCEPT, squads | {sq})


def squad_list(panel) -> list[dict]:
    return [{'uuid': s['uuid'], 'name': s.get('name') or '', 'ids': [i['uuid'] for i in s.get('inbounds') or []],
             'members': (s.get('info') or {}).get('membersCount')} for s in panel.call('GET', '/api/internal-squads')['internalSquads']]


def give(panel, sq: dict, add: list[str], hosts: list[dict], mine: set[str], log) -> None:
    """Добавить скваду inbound'ы. Чужие хосты на этих inbound'ах, которых сквад раньше не видел, для него закрываем —
    доступ нужен к одной ноде, а не ко всем соседкам по профилю."""
    now = set(sq['ids']) | set(add)
    for h in hosts:
        if h['uuid'] not in mine and sees(h, sq['uuid'], now) and not sees(h, sq['uuid'], sq['ids']):
            hide_from(panel, h, sq['uuid'])
    panel.call('PATCH', '/api/internal-squads', {'uuid': sq['uuid'], 'inbounds': sq['ids'] + add})
    sq['ids'] = sq['ids'] + add


def carry(panel, mine: list[dict], umap: dict[str, str], extra: list[str], log, vname: str, grant: bool = True) -> None:
    """Нода с хостами mine переезжает с inbound'ов на новые (umap: старый → новый). Видеть её должны ровно те же сквады:
    новый inbound получают только те, кто видел хотя бы один её хост; кому новый inbound уже доступен, а нода видна не была, —
    для тех её хосты закрываются. grant=False — сквадам ничего не добавлять."""
    ids = {h['uuid'] for h in mine}
    hosts = panel.call('GET', '/api/hosts')
    fresh = {h['uuid']: h for h in hosts}
    mine = [fresh.get(h['uuid'], h) for h in mine]
    targets, skipped = set(umap.values()), []
    for sq in squad_list(panel):
        had = list(sq['ids'])
        saw = {h['uuid'] for h in mine if sees(h, sq['uuid'], had)}
        if grant:
            add = [umap[u] for u in had if u in umap and umap[u] not in had]
            if add or any(u in umap or u in targets for u in had):
                add += [u for u in extra if u not in had and u not in add]
            if add and mine and not saw:
                skipped.append(sq['name'])
            elif add:
                give(panel, sq, add, hosts, ids, log)
                log(f'панель: inbound «{vname}» добавлен в сквад «{sq["name"]}»')
        for h in mine:
            if h['uuid'] not in saw and umap.get(ib_of(h), ib_of(h)) in sq['ids'] and allows(h, sq['uuid']):
                hide_from(panel, h, sq['uuid'])
    if skipped:
        log('панель: этим сквадам нода не была видна, их не трогаю: ' + ', '.join(f'«{s}»' for s in skipped))


def like_main(panel, before: set[str], mine: list[dict], inbounds: set[str], addrs: set[str], log) -> None:
    """Хосты, которые появились у ноды вместе с дополнением, видны тем же сквадам, что и её основной хост."""
    src = next((h for h in mine if copy_fields(h)), None)
    if not src or len({str(rule(h)[0]) + ','.join(sorted(rule(h)[1])) for h in mine}) > 1:
        return
    mode, squads = rule(src)
    n = sum(set_rule(panel, h, mode, squads) for h in panel.call('GET', '/api/hosts')
            if h['uuid'] not in before and ib_of(h) in inbounds and h.get('address') in addrs)
    if n:
        log(f'панель: новые хосты ({n}) видны тем же сквадам, что и нода')


def view(panel, mine: list[dict]) -> dict:
    out = []
    for sq in squad_list(panel):
        n = sum(sees(h, sq['uuid'], sq['ids']) for h in mine)
        out.append({'uuid': sq['uuid'], 'name': sq['name'], 'members': sq['members'], 'on': n > 0, 'part': 0 < n < len(mine),
                    'inbound': bool({ib_of(h) for h in mine} <= set(sq['ids']))})
    return {'squads': out, 'hosts': [h.get('remark') or h.get('address') or '' for h in mine],
            'can': bool(mine) and all(can_limit(h) for h in mine)}


def choose(panel, mine: list[dict], want: list[str], log) -> dict:
    """Ноду видят ровно выбранные сквады. Остальным нодам и сквадам ничего не меняем."""
    squads = squad_list(panel)
    known, pick = {s['uuid'] for s in squads}, set(want)
    if not mine:
        raise engine.StepError('у ноды нет хостов — показывать сквадам нечего')
    if not pick:
        raise engine.StepError('выберите хотя бы один сквад')
    if pick - known:
        raise engine.StepError('такого сквада уже нет — обновите страницу')
    if not all(can_limit(h) for h in mine):
        raise engine.StepError('эта версия панели не умеет ограничивать хосты по сквадам — обновите Remnawave')
    hosts = panel.call('GET', '/api/hosts')
    ids = {h['uuid'] for h in mine}
    for h in (x for x in hosts if x['uuid'] in ids):  # сначала закрыть, потом давать доступ
        if pick == known:
            set_rule(panel, h, EXCEPT, set())
        elif isinstance(h.get('internalSquads'), dict):
            set_rule(panel, h, ONLY, pick)
        else:
            set_rule(panel, h, EXCEPT, known - pick)
    need = list(dict.fromkeys(ib_of(h) for h in mine if ib_of(h)))
    gave = []
    for sq in squads:
        add = [u for u in need if u not in sq['ids']] if sq['uuid'] in pick else []
        if add:
            give(panel, sq, add, hosts, ids, log)
            gave.append(sq['name'])
    return {'gave': gave}
