"""Вебхук срабатываний Torrent Blocker в ваш VPN-бот.

Torrent Blocker плагина нод Remnawave пишет срабатывания в панель. Боты, которые умеют предупреждать клиентов,
обычно ждут вебхук отдельного xray-torrent-blocker (kutovoys): POST с JSON
{"username","ip","server","action","duration","timestamp"}. Бот раз в полминуты читает новые срабатывания
из панели и отправляет каждое на адрес вашего бота в этом формате — в панели и на нодах ничего настраивать не нужно.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import urllib.parse
from datetime import datetime, timezone

from .engine import StepError

EVERY = 30          # секунд между проверками панели
PAGE = 50           # срабатываний за один запрос
SRV = ('name', 'flag', 'full')
WHO = ('username', 'email', 'tgid', 'rid')   # что передать как username: имя в панели, email из Xray, Telegram ID или числовой номер клиента в панели
log = logging.getLogger(__name__)


def key(pid: int) -> str:
    return f'tbhook:{pid}'


def load(store, pid: int) -> dict:
    try:
        return json.loads(store.get(key(pid)) or '{}') or {}
    except ValueError:
        return {}


def clean_url(v: str) -> str:
    v = (v or '').strip()
    u = urllib.parse.urlsplit(v)
    if u.scheme not in ('http', 'https') or not u.hostname or len(v) > 1000:
        raise ValueError('Адрес вебхука — ссылка вида https://bot.example.com/api/webhook/…')
    return v


def clean_header(v: str) -> tuple[str, str] | None:
    """«Authorization: Bearer xxx» → (имя, значение); пусто — без заголовка."""
    v = (v or '').strip()
    if not v:
        return None
    name, sep, val = v.partition(':')
    name, val = name.strip(), val.strip()
    if not sep or not name or not val or not all(c.isalnum() or c in '-_' for c in name) or len(v) > 500:
        raise ValueError('Заголовок — в виде «Authorization: Bearer токен»')
    return name, val


def mask(url: str) -> str:
    """В адресе вебхука обычно секрет: показываем хост и последние символы."""
    u = urllib.parse.urlsplit(url or '')
    return f'{u.scheme}://{u.hostname}/…{url[-4:]}' if u.hostname else ''


def view(cfg: dict) -> dict:
    return {'on': bool(cfg.get('url')) and not cfg.get('paused'), 'set': bool(cfg.get('url')), 'url': mask(cfg.get('url', '')),
            'header': (cfg.get('header') or [''])[0], 'who': cfg.get('who') or 'username', 'srv': cfg.get('srv') or 'name', 'paused': bool(cfg.get('paused')),
            'sent': cfg.get('sent', 0), 'last_ok': cfg.get('last_ok'), 'last_err': cfg.get('last_err', ''),
            'err_at': cfg.get('err_at'), 'replay': cfg.get('replay')}


def _rfc3339(v) -> str:
    if isinstance(v, str) and v:
        try:
            return datetime.fromisoformat(v.replace('Z', '+00:00')).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        except ValueError:
            pass
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def tg_id(name: str, tg=None) -> str:
    """Telegram ID клиента: поле панели, иначе число после «_» в имени вида «1_304403447», иначе имя как есть."""
    if tg:
        return str(tg)
    m = re.fullmatch(r'(?:.*_)?(\d{5,})', name or '')
    return m.group(1) if m else (name or '')


def rid_of(user: dict, email: str = '') -> str:
    """Числовой номер клиента в панели Remnawave (tId/id; он же email клиента в Xray) — боты вроде bobrgo ждут именно его."""
    for v in ((user or {}).get('tId'), (user or {}).get('id'), email):
        if str(v or '').isdigit():
            return str(v)
    return ''


def server_label(node: dict, srv: str = 'name', nodes: dict | None = None) -> str:
    """Как назвать сервер клиенту: «DE-1», «🇩🇪 DE-1» или «🇩🇪 DE-1 (de1.example.com)». Страну и адрес берём из отчёта, иначе из списка нод панели."""
    from . import services as svc
    node = {**((nodes or {}).get(node.get('uuid')) or {}), **{k: v for k, v in node.items() if v}}
    name = str(node.get('name') or '')
    if srv == 'name':
        return name
    flag = svc.flag_of(node.get('countryCode') or '')
    out = f'{flag} {name}'.strip()
    addr = str(node.get('address') or '')
    if srv == 'full' and addr and addr not in name:
        out += f' ({addr})'
    return out


def payload(rec: dict, who: str = 'username', srv: str = 'name', nodes: dict | None = None) -> dict:
    """Срабатывание из панели → вебхук как у xray-torrent-blocker. duration — в минутах, как там."""
    rep = rec.get('report') or {}
    act, xr = rep.get('actionReport') or {}, rep.get('xrayReport') or {}
    name = (rec.get('user') or {}).get('username') or ''
    if who == 'email' and xr.get('email'):
        name = xr['email']
    elif who == 'rid':
        name = rid_of(rec.get('user') or {}) or name   # нет номера в отчёте — дальше его спросит панель по имени
    elif who == 'tgid':
        name = tg_id(name, (rec.get('user') or {}).get('telegramId'))
    return {'username': str(name), 'ip': str(act.get('ip') or ''), 'server': server_label(rec.get('node') or {}, srv, nodes),
            'action': 'block', 'duration': max(1, round(int(act.get('blockDuration') or 0) / 60)),
            'timestamp': _rfc3339(act.get('processedAt') or rec.get('createdAt'))}


def fresh(records: list[dict], cursor: int | None) -> list[dict]:
    """Новые срабатывания по возрастанию id. Курсора ещё нет (только что включили) — старые не шлём."""
    recs = sorted((r for r in records if isinstance(r, dict) and isinstance(r.get('id'), int)), key=lambda r: r['id'])
    if cursor is None:
        return []
    return [r for r in recs if r['id'] > cursor]


def top_id(records: list[dict]) -> int:
    return max((r['id'] for r in records if isinstance(r, dict) and isinstance(r.get('id'), int)), default=0)


def send(cfg: dict, body: dict, public_only: bool) -> None:
    import httpx

    from .upstream import _public_host
    url = cfg['url']
    if public_only and not _public_host(urllib.parse.urlsplit(url).hostname or ''):
        raise StepError('адрес вебхука — не публичный сервер')
    hdrs = {'Content-Type': 'application/json'}
    if cfg.get('header'):
        hdrs[cfg['header'][0]] = cfg['header'][1]
    try:
        r = httpx.post(url, content=json.dumps(body, ensure_ascii=False).encode(), headers=hdrs, timeout=15, follow_redirects=False)
    except httpx.HTTPError as e:
        raise StepError(f'бот не отвечает: {e}') from None
    if not 200 <= r.status_code < 300:
        why = ' '.join((r.text or '').split())[:200]  # что именно не понравилось боту (400/422 обычно объясняют поле)
        raise StepError(f'бот ответил {r.status_code}' + (f': {why}' if why else '')
                        + (' — проверьте адрес и секрет' if r.status_code in (401, 403, 404) else ''))


def _users(r) -> list:
    if isinstance(r, dict):
        r = r.get('response', r)
        r = r if isinstance(r, list) else r.get('users', [r])
    return [u for u in (r or []) if isinstance(u, dict) and u.get('username')]


def panel_user_by_tg(panel, tg: str) -> dict:
    """Клиент панели по Telegram ID ({} — не нашли). Адрес зависит от версии панели: пробуем оба,
    а если ни одного нет — перебираем список клиентов и ищем telegramId."""
    for path in (f'/api/users/tg/{tg}', f'/api/users/by-telegram-id/{tg}'):
        try:
            found = _users(panel.call('GET', path))
        except StepError:
            continue
        if found:
            return found[0]
        return {}
    size, start = 250, 0
    for _ in range(40):
        r = panel.call('GET', f'/api/users?size={size}&start={start}') or {}
        us = _users(r)
        for u in us:
            if str(u.get('telegramId') or '') == str(tg):
                return u
        if len(us) < size:
            return {}
        start += size
    return {}


def panel_user_by_name(panel, name: str) -> dict:
    """Клиент панели по имени ({} — не нашли)."""
    try:
        found = _users(panel.call('GET', '/api/users/by-username/' + urllib.parse.quote(name, safe='')))
    except StepError:
        return {}
    return found[0] if found else {}


def node_map(panel) -> dict:
    """uuid → нода панели (страна и адрес для названия сервера)."""
    try:
        nodes = panel.call('GET', '/api/nodes')
    except StepError:
        return {}
    return {n['uuid']: n for n in (nodes if isinstance(nodes, list) else []) if isinstance(n, dict) and n.get('uuid')}


def reports(panel, size: int = PAGE) -> list[dict]:
    r = panel.call('GET', f'/api/node-plugins/torrent-blocker?start=0&size={size}') or {}
    return r.get('records') or []


class TorrentHooks:
    """Раз в полминуты: по каждой группе с вебхуком — новые срабатывания из панели → POST в бот пользователя."""

    def __init__(self, store, notify, admins=()):
        self.store, self.notify, self.admins = store, notify, set(admins)
        self.locks: dict[int, asyncio.Lock] = {}
        self.rids: dict[tuple[int, str], str] = {}   # имя клиента в панели → числовой номер (не спрашивать панель каждый раз)

    def panel(self, prof: dict):
        from . import engine
        return engine.Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers'))

    def public_only(self, prof: dict) -> bool:
        from . import services as svc
        return svc.tenant_group(self.store, prof, self.admins)

    async def run(self) -> None:
        await asyncio.sleep(20)
        while True:
            for prof in self.store.profiles():
                cfg = load(self.store, prof['id'])
                if cfg.get('url') and not cfg.get('paused'):
                    try:
                        await self.tick(prof['id'])
                    except Exception:  # noqa: BLE001 — одна группа не останавливает остальные
                        log.exception('torrent hook %s', prof['id'])
            await asyncio.sleep(EVERY)

    async def tick(self, pid: int) -> dict:
        lock = self.locks.setdefault(pid, asyncio.Lock())
        async with lock:
            prof = self.store.profile(pid)
            cfg = load(self.store, pid)
            if not prof or not cfg.get('url'):
                return {'sent': 0}
            try:
                recs = await asyncio.to_thread(reports, self.panel(prof))
            except StepError as e:
                return await self._fail(prof, cfg, f'панель: {e}')
            if cfg.get('cursor') is not None and recs and top_id(recs) < cfg['cursor']:
                cfg['cursor'] = None          # срабатывания в панели очистили и нумерация пошла заново
            new = fresh(recs, cfg.get('cursor'))
            if cfg.get('cursor') is None:
                cfg['cursor'] = top_id(recs)
                self._save(pid, cfg)
                return {'sent': 0}
            sent, pub = 0, self.public_only(prof)
            panel = self.panel(prof)
            srv = cfg.get('srv') or 'name'
            nodes = await asyncio.to_thread(node_map, panel) if new and srv != 'name' else None
            for rec in new:
                try:
                    body = payload(rec, cfg.get('who') or 'username', srv, nodes)
                    if cfg.get('who') == 'rid' and not body['username'].isdigit() and body['username']:
                        r = await self._rid(panel, pid, body['username'])   # в отчёте нет номера — спросим панель по имени
                        body['username'] = r if r.isdigit() else (rid_of({}, ((rec.get('report') or {}).get('xrayReport') or {}).get('email')) or r)
                    await asyncio.to_thread(send, cfg, body, pub)
                except StepError as e:
                    # не прошло — курсор стоит на последнем отправленном, повторим со следующей проверкой
                    return await self._fail(prof, cfg, str(e), sent)
                cfg['cursor'], sent = rec['id'], sent + 1
            if sent or cfg.get('last_err'):
                cfg.update(sent=cfg.get('sent', 0) + sent, last_ok=time.time() if sent else cfg.get('last_ok'))
                was_bad = bool(cfg.get('last_err'))
                cfg['last_err'], cfg['said'] = '', ''
                self._save(pid, cfg)
                if was_bad:
                    await self.notify.emit('torrent.hook', f'✅ Вебхук Torrent Blocker группы «{prof.get("name", "")}» снова доходит до бота.', prof, tg=False)
            return {'sent': sent}

    async def replay(self, pid: int, limit: int = 20, dry: bool = False) -> dict:
        """Разовая отправка прошлых срабатываний (самые свежие, по возрастанию): проверить, что вебхук и бот работают.
        dry — только посчитать. Курсор обычной отправки не трогаем. Итог кладём в настройки, чтобы он был виден на странице."""
        limit = max(1, min(int(limit or 20), 200))
        lock = self.locks.setdefault(pid, asyncio.Lock())
        async with lock:
            prof = self.store.profile(pid)
            cfg = load(self.store, pid)
            if not prof or not cfg.get('url'):
                raise StepError('Сначала сохраните адрес вебхука')
            panel = self.panel(prof)
            recs = await asyncio.to_thread(reports, panel, limit)
            recs = sorted((r for r in recs if isinstance(r, dict) and isinstance(r.get('id'), int)), key=lambda r: r['id'])[-limit:]
            who, srv = cfg.get('who') or 'username', cfg.get('srv') or 'name'
            nodes = await asyncio.to_thread(node_map, panel) if srv != 'name' else None
            names = {payload(r, who)['username'] for r in recs}
            if dry:
                return {'records': len(recs), 'clients': len(names)}
            sent, errs, pub = 0, [], self.public_only(prof)
            for rec in recs:
                body = payload(rec, who, srv, nodes)
                try:
                    if who == 'rid' and body['username'] and not body['username'].isdigit():
                        r = await self._rid(panel, pid, body['username'])
                        body['username'] = r if r.isdigit() else (rid_of({}, ((rec.get('report') or {}).get('xrayReport') or {}).get('email')) or r)
                    await asyncio.to_thread(send, cfg, body, pub)
                    sent += 1
                except StepError as e:
                    errs.append(f'{body["username"]}: {e}')
                await asyncio.sleep(0.3)          # не заваливаем бот
            res = {'at': time.time(), 'records': len(recs), 'clients': len(names), 'sent': sent, 'failed': len(errs), 'errors': errs[:5]}
            cur = load(self.store, pid)
            if cur.get('url') == cfg.get('url'):
                cur['replay'] = res
                self.store.set(key(pid), json.dumps(cur))
            return res

    async def _rid(self, panel, pid: int, name: str) -> str:
        """Числовой номер клиента по имени в панели (любого вида: 1_304403447, BOBR_1002442774). Не нашли — имя как есть."""
        k = (pid, name)
        if k not in self.rids:
            u = await asyncio.to_thread(panel_user_by_name, panel, name)
            r = rid_of(u)
            if not r:
                return name
            self.rids[k] = r
        return self.rids[k]

    async def _fail(self, prof: dict, cfg: dict, err: str, sent: int = 0) -> dict:
        cfg.update(last_err=err, err_at=time.time(), sent=cfg.get('sent', 0) + sent)
        say = cfg.get('said') != err
        cfg['said'] = err
        self._save(prof['id'], cfg)
        if say:
            await self.notify.emit('torrent.hook', f'⚠️ Вебхук Torrent Blocker группы «{prof.get("name", "")}» не доходит до вашего бота: {err}. '
                                   'Бот повторит отправку сам.', prof)
        return {'sent': sent, 'error': err}

    def _save(self, pid: int, cfg: dict) -> None:
        cur = load(self.store, pid)          # пока шла отправка, настройки могли поменять — их не затираем
        if not cur.get('url') or cur['url'] != cfg.get('url'):
            return                            # вебхук выключили или сменили адрес — это уже другая настройка
        for k in ('header', 'who', 'srv', 'paused'):
            if k in cur:
                cfg[k] = cur[k]
            else:
                cfg.pop(k, None)
        self.store.set(key(pid), json.dumps(cfg))
