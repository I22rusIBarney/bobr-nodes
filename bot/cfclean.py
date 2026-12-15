"""Чистка Cloudflare: лишние A-записи доменов нод.

Когда у одного имени несколько A-записей, DNS отдаёт их по очереди — клиент то попадает на сервер ноды, то на
старый или чужой адрес, и нода «то работает, то нет» по домену, хотя по IP работает всегда. Бот знает, на какой IP
должен смотреть домен каждой своей ноды (из задач покупки и смены IP), — по этому и решает, что лишнее.

Правила (только A-записи; CNAME и AAAA не трогаем):
- домен ноды бота (и его cdn-двойник): оставляем запись на IP ноды, остальные удаляем; если записи на IP ноды нет —
  направляем домен на него;
- другое имя с несколькими записями: удаляем записи на адреса, которые не принадлежат нодам/мостам группы и не
  отвечают (443 и 22). Если не понятно, какая лишняя, — только показываем;
- одиночная запись бота на мёртвый адрес, которого нет среди нод, — «осиротевшая»: предлагаем, но не отмечаем.
В группе пользователя (tenant) трогаем только записи, созданные ботом.
"""
from __future__ import annotations

import asyncio

from . import engine

BOT_MARK = 'nv-deploy'


def _bot(r: dict) -> bool:
    return r.get('comment') == BOT_MARK


def expected_map(nodes: list[dict], bot_jobs: dict[str, dict], entry_ips: dict[str, list[str]]) -> tuple[dict[str, str], set[str]]:
    """({имя → IP, куда оно должно смотреть}, {IP, которые точно живые адреса группы}).
    nodes — ноды панели; bot_jobs — svc.bot_jobs_by_ip; entry_ips — uuid ноды → доп. IPv4 входов."""
    exp: dict[str, str] = {}
    live: set[str] = set()
    for n in nodes:
        addr = (n.get('address') or '').strip().lower()
        if not addr:
            continue
        live |= set(entry_ips.get(n.get('uuid') or '') or [])
        if engine.is_ip(addr):
            live.add(addr)
            continue
        bd = bot_jobs.get(addr) or {}
        ip = bd.get('ip')
        if ip and engine.is_ip(ip):
            exp[addr] = ip
            exp[engine.CDN_PREFIX + addr] = ip
            live.add(ip)
    return exp, live


def probe_targets(zones: dict[str, list[dict]], exp: dict[str, str], live: set[str]) -> set[str]:
    """Адреса, про которые надо спросить «отвечает ли» (не наши и не по доменам нод)."""
    out = set()
    for recs in zones.values():
        by = _group(recs)
        for name, rs in by.items():
            if name in exp:
                continue
            if len(rs) > 1 or _bot(rs[0]):
                out |= {r['content'] for r in rs if r['content'] not in live}
    return out


def _group(recs: list[dict]) -> dict[str, list[dict]]:
    by: dict[str, list[dict]] = {}
    for r in recs:
        if r.get('type') == 'A':
            by.setdefault(r['name'].lower(), []).append(r)
    return by


def plan(zones: dict[str, list[dict]], exp: dict[str, str], live: set[str], alive: dict[str, bool],
         bot_only: bool = False) -> list[dict]:
    """zones — id зоны → её A-записи. Возвращает список пунктов: что удалить/поправить и почему."""
    items = []
    for zid, recs in zones.items():
        for name, rs in sorted(_group(recs).items()):
            it = _one(name, zid, rs, exp, live, alive, bot_only)
            if it:
                items.append(it)
    order = {'fix': 0, 'dupe': 1, 'stale': 2, 'unclear': 3}
    items.sort(key=lambda x: (order[x['kind']], x['name']))
    return items


def _view(r: dict) -> dict:
    return {'id': r['id'], 'ip': r['content'], 'bot': _bot(r), 'proxied': bool(r.get('proxied'))}


def _one(name: str, zid: str, rs: list[dict], exp: dict[str, str], live: set[str], alive: dict[str, bool],
         bot_only: bool) -> dict | None:
    def drop_ok(r):
        return _bot(r) or not bot_only

    seen, twins = set(), []
    for r in rs:  # одинаковые записи (тот же IP дважды) — лишние сами по себе
        if r['content'] in seen and drop_ok(r):
            twins.append(r)
        seen.add(r['content'])
    rs = [r for r in rs if r not in twins]
    tw = [_view(r) for r in twins]

    def item(kind, keep, drop, why, default, **kw):
        return {'name': name, 'zone': zid, 'kind': kind, 'keep': keep, 'drop': drop, 'why': why, 'default': default, **kw}

    def twins_only():
        return item('dupe', [rs[0]['content']], tw, f'одна и та же запись на {rs[0]["content"]} несколько раз', True) if tw else None

    if name in exp:
        ip = exp[name]
        good = [r for r in rs if r['content'] == ip]
        bad = [r for r in rs if r['content'] != ip]
        if not bad:
            return twins_only()
        if not all(drop_ok(r) for r in bad):
            return item('unclear', [r['content'] for r in rs], [],
                        f'должен смотреть на {ip}, но есть записи, созданные не ботом, — поправьте их сами', False)
        if good:
            return item('dupe', [ip], tw + [_view(r) for r in bad], f'домен ноды: сервер {ip}, остальные записи лишние', True)
        return item('fix', [], tw + [_view(r) for r in bad], f'домен ноды смотрит не туда — направить на {ip}', True,
                    set=ip, proxied=any(r.get('proxied') for r in rs))
    if len(rs) > 1:
        dead = [r for r in rs if r['content'] not in live and alive.get(r['content']) is False]
        drop = [r for r in dead if drop_ok(r)]
        if drop and len(drop) < len(rs):
            return item('dupe', [r['content'] for r in rs if r not in drop], tw + [_view(r) for r in drop],
                        'дубли: ' + ', '.join(r['content'] for r in drop) + ' не отвечают и не принадлежат нодам группы', True)
        ours = [r for r in rs if r['content'] in live]
        why = ('все адреса — серверы группы' if len(ours) == len(rs) else
               'все адреса не отвечают' if len(dead) == len(rs) else
               'есть записи, созданные не ботом' if dead else
               'несколько адресов отвечают — не понятно, какой лишний')
        it = item('unclear', [r['content'] for r in rs], [], f'дубли ({why}) — решите сами', False)
        return it
    r = rs[0]
    if _bot(r) and r['content'] not in live and alive.get(r['content']) is False:
        return item('stale', [], tw + [_view(r)], f'запись бота на {r["content"]}: такой ноды в группе нет, адрес не отвечает', False)
    return twins_only()


async def probe(ips: set[str], timeout: float = 4) -> dict[str, bool]:
    from .diagnose import tcp_open

    async def one(ip):
        return ip, any(await asyncio.gather(tcp_open(ip, 443, timeout), tcp_open(ip, 22, timeout)))
    return dict(await asyncio.gather(*(one(ip) for ip in ips))) if ips else {}


def apply(cf: 'engine.Cloudflare', items: list[dict], names: set[str], log) -> dict:
    """Выполнить выбранные пункты (по имени). unclear не выполняется никогда."""
    done = {'deleted': 0, 'fixed': 0}
    for it in items:
        if it['name'] not in names or it['kind'] == 'unclear':
            continue
        if it['kind'] == 'fix':
            cf.upsert_a(it['name'], it['set'], log, proxied=bool(it.get('proxied')))
            done['fixed'] += 1
            continue
        for d in it['drop']:
            cf.delete_record(it['zone'], d['id'])
            log(f'{it["name"]}: удалена A-запись {d["ip"]}')
            done['deleted'] += 1
    return done
