"""Чистка Cloudflare: лишние A-записи доменов нод.

Когда у одного имени несколько A-записей, DNS отдаёт их по очереди — клиент то попадает на сервер ноды, то на
старый или чужой адрес, и нода «то работает, то нет» по домену, хотя по IP работает всегда. Бот знает, на какой IP
должен смотреть домен каждой своей ноды (из задач покупки и смены IP), — по этому и решает, что лишнее.

Правила (только A-записи; CNAME и AAAA не трогаем):
- домен ноды бота (и его cdn-двойник): оставляем запись на IP ноды, остальные удаляем; если записи на IP ноды нет —
  направляем домен на него;
- другое имя с несколькими записями: удаляем записи на адреса, которые не принадлежат нодам/мостам группы и не
  отвечают (443 и 22). Если не понятно, какая лишняя, — только показываем;
- имя, которого нет в панели (ни у нод, ни у хостов, ни в исходящих и маршрутах профилей): «не используется».
  Запись бота на свой сервер, на его прежний адрес или на мёртвый адрес удаляем, остальное — только предлагаем;
- одиночная запись бота на мёртвый адрес, которого нет среди нод, — «осиротевшая»: предлагаем, но не отмечаем.
Watch делает то же сам несколько раз в сутки: убирает только «не используется» и только со второго раза подряд.
В группе пользователя (tenant) трогаем только записи, созданные ботом.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time

from . import engine

BOT_MARK = 'nv-deploy'
EVERY = 6 * 3600      # как часто сверяем сами
SURE_AFTER = 5 * 3600  # запись лишняя, если и столько времени назад она уже была лишней
LOG_LEN = 60
log_ = logging.getLogger(__name__)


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


def probe_targets(zones: dict[str, list[dict]], exp: dict[str, str], live: set[str], used: set[str] | None = None) -> set[str]:
    """Адреса, про которые надо спросить «отвечает ли» (не наши и не по доменам нод)."""
    out = set()
    for recs in zones.values():
        by = _group(recs)
        for name, rs in by.items():
            if name in exp and (used is None or name in used):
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
         bot_only: bool = False, used: set[str] | None = None, known: dict[str, str] | None = None,
         named: set[str] | None = None) -> list[dict]:
    """used — имена, которые нужны панели и боту (None — панель не прочитать, «не используется» не ищем);
    known — IP → чей это сервер (в том числе прежние адреса); named — домены, которые бот когда-либо давал нодам.
    zones — id зоны → её A-записи. Возвращает список пунктов: что удалить/поправить и почему."""
    items = []
    for zid, recs in zones.items():
        for name, rs in sorted(_group(recs).items()):
            it = (_unused(name, zid, rs, exp, live, alive, bot_only, known or {}, named or set())
                  if used is not None and name not in used else None) or _one(name, zid, rs, exp, live, alive, bot_only)
            if it:
                items.append(it)
    order = {'fix': 0, 'unused': 1, 'dupe': 2, 'stale': 3, 'unclear': 4}
    items.sort(key=lambda x: (order[x['kind']], x['name']))
    return items


def _view(r: dict) -> dict:
    return {'id': r['id'], 'ip': r['content'], 'bot': _bot(r), 'proxied': bool(r.get('proxied'))}


def _unused(name: str, zid: str, rs: list[dict], exp: dict[str, str], live: set[str], alive: dict[str, bool], bot_only: bool,
            known: dict[str, str], named: set[str]) -> dict | None:
    """Имени нет в панели. auto — можно убрать без вопроса: все записи создал бот, и каждая — на наш сервер, на мёртвый
    адрес или у имени, которое бот сам давал ноде. Запись не бота на нашем сервере может быть вашим сайтом: только покажем."""
    base = name[len(engine.CDN_PREFIX):] if name.startswith(engine.CDN_PREFIX) else name
    if (m := re.fullmatch(r'([^.]+)-\d+(\..+)', name)) and m[1] + m[2] in exp:
        return None   # домен дополнительного входа живой ноды: он в её сертификате, без записи сертификат не продлится
    ours = [r for r in rs if r['content'] in live or r['content'] in known]
    auto = all(_bot(r) and (r in ours or base in named or alive.get(r['content']) is False) for r in rs)
    if not auto and (bot_only or len(ours) != len(rs)):
        return None
    ips = sorted({r['content'] for r in rs})
    where = ', '.join(f'{ip} ({known[ip]})' if known.get(ip) else ip for ip in ips)
    why = f'ведёт на {where}' + ('' if auto else '. Создана не ботом — возможно, это ваш сайт')
    return {'name': name, 'zone': zid, 'kind': 'unused', 'keep': [], 'drop': [_view(r) for r in rs], 'why': why,
            'default': auto, 'auto': auto}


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
            if name.startswith(engine.CDN_PREFIX) and not good[0].get('proxied') and _bot(good[0]):
                return item('fix', [], [_view(good[0])], 'вход через CDN остался без облака Cloudflare — клиенты через него не подключатся', True,
                            set=ip, proxied=True, cloud=True)
            return twins_only()
        if not all(drop_ok(r) for r in bad):
            return item('unclear', [r['content'] for r in rs], [],
                        f'должен смотреть на {ip}, но есть записи, созданные не ботом, — поправьте их сами', False)
        if good:
            return item('dupe', [ip], tw + [_view(r) for r in bad], f'домен ноды: сервер {ip}, остальные записи лишние', True)
        return item('fix', [], tw + [_view(r) for r in bad], f'домен ноды смотрит не туда — направить на {ip}', True,
                    set=ip, proxied=name.startswith(engine.CDN_PREFIX) or any(r.get('proxied') for r in rs))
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
        if it['kind'] == 'unused' and it['name'].startswith(engine.CDN_PREFIX):
            cf.xhttp_rules(it['name'], engine.XHTTP_PORT, log, add=False)
    return done


# ───────────────────────── что ещё используется ─────────────────────────

def config_names(cfg) -> set[str]:
    """Имена из профиля Xray, без которых сломается сама нода: исходящие, маршруты, DNS и цель REALITY.
    Сертификаты и serverNames не считаем: старые имена остаются там навсегда, а подключаются клиенты по хостам."""
    cfg = cfg if isinstance(cfg, dict) else {}
    aims = [(((i.get('streamSettings') or {}).get('realitySettings') or {}).get(k)) for i in cfg.get('inbounds') or []
            if isinstance(i, dict) for k in ('target', 'dest')]
    return engine.names_in(cfg.get('outbounds'), cfg.get('routing'), cfg.get('dns'), aims)


def panel_names(prof: dict) -> set[str]:
    """Имена, которые нужны панели группы. Не прочиталась — StepError: тогда ничего не удаляем."""
    pl = engine.Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers'))
    nodes, hosts = pl.call('GET', '/api/nodes'), pl.call('GET', '/api/hosts')
    active = {((n.get('configProfile') or {}).get('activeConfigProfileUuid')) for n in nodes}
    out = engine.names_in([n.get('address') for n in nodes],
                          [[h.get(k) for k in h if k not in ('remark', 'serverDescription')] for h in hosts])
    for p in pl.call('GET', '/api/config-profiles')['configProfiles']:
        if p.get('uuid') in active:
            out |= config_names(p.get('config'))
    try:
        out |= engine.names_in(pl.call('GET', '/api/subscription-templates'))
    except engine.StepError as e:
        if '404' not in str(e):
            raise
    return out


def bot_names(store, env: dict) -> set[str]:
    """Имена, которые нужны самому боту: его адрес, адреса панелей, мосты, идущие и недавно упавшие установки."""
    now = time.time()
    jobs = [j['data'] for j in store.active_jobs()]
    jobs += [j['data'] for j in store.jobs(200) if j['status'] not in ('done', 'cancelled') and now - (j.get('created_at') or 0) < 3 * 86400]
    out = engine.names_in([env.get(k) for k in ('DOMAIN', 'PUBLIC_URL', 'WEB_DOMAIN')], [p.get('panel_url') for p in store.profiles()],
                          store.relays(), [[d.get(k) for k in ('domain', 'domains')] for d in jobs])
    return out | {engine.CDN_PREFIX + (d.get('domain') or '').lower() for d in jobs if d.get('domain')}


def same_account(store, prof: dict) -> list[dict]:
    """Группы с тем же токеном Cloudflare: у них общие зоны, и имя может быть нужно соседней группе."""
    from .runner import cf_token_of
    tok = cf_token_of(store, prof)
    return [p for p in store.profiles() if p['id'] == prof['id'] or tok and cf_token_of(store, p) == tok]


def collect(store, prof: dict, env: dict, tenant: bool) -> dict:
    """Всё, что нужно для решения: зоны с записями, какие имена используются, чьи адреса. Блокирующая.
    blocked — группа, чью панель не удалось прочитать: «не используется» в этот раз не ищем."""
    from . import services as svc
    cf, exp, live, names, blocked = svc.cf_for(store, prof), {}, set(), set(), ''
    known: dict[str, str] = {}
    named: set[str] = set()
    domains: set[str] = set()
    group = same_account(store, prof)
    for p in group:
        jobs = [j['data'] for j in store.done_jobs(p['id'])]
        mine = p['id'] == prof['id']
        for d in jobs:
            dom = (d.get('domain') or '').lower()
            if dom and not engine.is_ip(dom):
                named.add(dom)
                if mine:
                    domains.add(dom)
            for k in ('ip', 'old_ip', 'new_ip'):
                if d.get(k) and engine.is_ip(str(d[k])):
                    known.setdefault(str(d[k]), dom)
        try:
            pl = engine.Panel(p['panel_url'], p['panel_token'], p.get('panel_cookie', ''), p.get('panel_headers'))
            nodes = pl.call('GET', '/api/nodes')
            names |= panel_names(p)
        except (engine.StepError, KeyError) as e:
            if mine:
                raise engine.StepError(f'панель не отвечает: {e}') from None
            blocked = p.get('name') or 'другой группы'
            continue
        bj = svc.bot_jobs_by_ip(store, p['id'])
        e2, l2 = expected_map(nodes, bj, {n['uuid']: store.entry_ips(p['id'], n['uuid']) for n in nodes if n.get('uuid')})
        live |= l2 | {d['ip'] for d in bj.values() if d.get('ip') and engine.is_ip(d['ip'])}
        for n in nodes:
            a = (n.get('address') or '').lower()
            if e2.get(a) or engine.is_ip(a):
                known[e2.get(a) or a] = n.get('name') or a
        if mine:
            exp = e2
            domains |= {a for n in nodes if (a := (n.get('address') or '').lower()) and not engine.is_ip(a)}
    names |= bot_names(store, env)
    live |= {r['ip'] for r in store.relays() if r.get('ip')}  # мосты любых групп — живые серверы
    if not domains:
        raise engine.StepError('у нод группы нет доменов — чистить нечего')
    zids = set()
    for d in sorted(domains):
        try:
            zids.add(cf.zone_for(d))
        except engine.StepError:
            continue
    if not zids:
        raise engine.StepError('ни одного домена нод нет в аккаунте Cloudflare группы')
    zname = {v: k for k, v in cf.zones.items()}
    return {'cf': cf, 'zones': {z: cf.zone_a_records(z) for z in sorted(zids)}, 'names': sorted(zname.get(z, z) for z in zids),
            'exp': exp, 'live': live, 'used': None if blocked else names, 'known': known, 'named': named, 'blocked': blocked,
            'bot_only': tenant}


async def look(store, prof: dict, env: dict, tenant: bool) -> tuple[dict, list[dict]]:
    c = await asyncio.to_thread(collect, store, prof, env, tenant)
    alive = await probe(probe_targets(c['zones'], c['exp'], c['live'], c['used']))
    keep = set(load(store, prof['id'])['keep'])
    items = [x for x in plan(c['zones'], c['exp'], c['live'], alive, tenant, c['used'], c['known'], c['named'])
             if not (x['kind'] == 'unused' and x['name'] in keep)]
    return c, items


# ───────────────────────── слежение ─────────────────────────

def load(store, pid: int) -> dict:
    """{on, keep: [имена, которые вернули руками], seen: {имя: когда впервые лишнее}, log: [{at, name, ip, proxied}], at, note}"""
    try:
        s = json.loads(store.get(f'cfwatch:{pid}') or '{}') or {}
    except ValueError:
        s = {}
    prof = store.profile(pid) or {}
    return {'on': not prof.get('created_by'), 'keep': [], 'seen': {}, 'log': [], 'at': 0, 'note': '', **s}


def save(store, pid: int, **kw) -> dict:
    s = {**load(store, pid), **kw}
    s['log'] = s['log'][:LOG_LEN]
    store.set(f'cfwatch:{pid}', json.dumps(s, ensure_ascii=False))
    return s


def gone_rows(items: list[dict], names: set[str], by: str) -> list[dict]:
    """Что удалили — чтобы можно было вернуть."""
    return [{'at': int(time.time()), 'name': x['name'], 'ip': d['ip'], 'proxied': d['proxied'], 'by': by}
            for x in items if x['name'] in names and x['kind'] not in ('unclear', 'fix') for d in x['drop']]


def restore(store, prof: dict, name: str, log) -> dict:
    """Вернуть удалённую запись и больше это имя не трогать."""
    from . import services as svc
    s = load(store, prof['id'])
    row = next((x for x in s['log'] if x['name'] == name and not x.get('back')), None)
    if not row:
        raise ValueError('Такой записи в истории нет')
    cf = svc.cf_for(store, prof)
    if any(r['type'] in ('A', 'CNAME') for r in cf.records(name)):
        raise ValueError(f'У {name} уже есть запись в Cloudflare — её не меняю')
    cf.upsert_a(name, row['ip'], log, proxied=bool(row.get('proxied')))
    return save(store, prof['id'], keep=sorted({*s['keep'], name}),
                log=[{**x, 'back': True} if x is row else x for x in s['log']])


class Watch:
    """Сам убирает записи бота, которые больше никому не нужны. Сообщает, что убрал; вернуть можно одной кнопкой."""

    def __init__(self, store, notify, admins, env: dict):
        self.store, self.notify, self.admins, self.env = store, notify, admins, env

    async def one(self, prof: dict) -> list[dict]:
        from . import services as svc
        pid = prof['id']
        s = load(self.store, pid)
        if not s['on'] or any(j['profile_id'] == pid for j in self.store.active_jobs()):
            return []
        now = int(time.time())
        try:
            c, items = await look(self.store, prof, self.env, svc.tenant_group(self.store, prof, self.admins))
        except engine.StepError as e:
            save(self.store, pid, note=str(e)[:200])
            return []
        if c['blocked']:
            save(self.store, pid, note=f'не отвечает панель «{c["blocked"]}» с тем же Cloudflare — пока ничего не удаляю')
            return []
        auto = {x['name'] for x in items if x['kind'] == 'unused' and x.get('auto')}
        seen = {n: s['seen'].get(n) or now for n in auto}
        sure = {n for n in auto if now - seen[n] >= SURE_AFTER}
        rows: list[dict] = []
        note = ''
        for n in sorted(sure):   # по одному: сбой на одном имени не теряет запись о том, что уже удалено
            try:
                await asyncio.to_thread(apply, c['cf'], items, {n}, lambda t: None)
            except engine.StepError as e:
                note = str(e)[:200]
                continue
            rows += gone_rows(items, {n}, 'bot')
            seen.pop(n, None)
        clouds = [x['name'] for x in items if x.get('cloud')]
        for n in clouds:   # облако с cdn-имени снял сам бот при смене IP (до 4.4.3) — возвращаем без ожидания
            try:
                await asyncio.to_thread(apply, c['cf'], items, {n}, lambda t: None)
            except engine.StepError as e:
                note = str(e)[:200]
                clouds = [x for x in clouds if x != n]
        if clouds:
            await self.notify.emit('node.dns', '☁️ <b>Вернул облако Cloudflare</b>\n\n' + '\n'.join('• ' + n for n in clouds)
                                   + '\n\nБез него вход через CDN не работал.', prof)
        fresh = load(self.store, pid)   # пока ходили в Cloudflare, настройку могли поменять
        save(self.store, pid, seen=seen, at=now, note=note, log=rows + fresh['log'])
        if rows:
            import html
            await self.notify.emit('node.dns', '🧹 <b>Убрал лишние записи в Cloudflare</b>\n\n'
                                   + '\n'.join(f'• {html.escape(x["name"])} → {x["ip"]}' for x in rows[:15])
                                   + (f'\n…и ещё {len(rows) - 15}' if len(rows) > 15 else '')
                                   + '\n\nВ панели эти имена никто не использует. Вернуть можно в настройках группы → Cloudflare.', prof)
        return rows

    async def run(self) -> None:
        await asyncio.sleep(600)
        while True:
            for p in self.store.profiles():
                try:
                    if self.store.get('cfwatch:%s' % p['id']) or p.get('cf_token') or self.store.get('cf_token'):
                        await self.one(p)
                except Exception:  # noqa: BLE001 — одна группа не должна останавливать остальные
                    log_.exception('cf watch %s', p.get('id'))
            await asyncio.sleep(EVERY)
