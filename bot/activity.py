"""Откуда подключаются пользователи: карта по городам и история IP.

IP берём у панели (она спрашивает свои ноды) раз в EVERY по группам, где это включено. Город определяется на сервере
бота по скачанной базе DB-IP City Lite — адреса клиентов никуда не отправляются.

IP клиентов — личные данные, поэтому: по умолчанию выключено; хранится столько дней, сколько выбрано, потом стирается;
лежит отдельным файлом activity.db — в резервные копии (они уходят в Telegram) и в переезд бота он не попадает;
кто из администраторов смотрел историю человека — в журнале действий."""
from __future__ import annotations

import asyncio
import gzip
import ipaddress
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
import unicodedata
from pathlib import Path

log = logging.getLogger(__name__)

EVERY = 600                      # опрос нод группы
NAMES_EVERY = 3600               # имена пользователей из панели
DAYS, DAYS_DEF = (1, 3, 7, 14, 30), 7
WINDOWS = (1, 24, 168)           # часов: «сейчас», сутки, неделя
MAX_ROWS = 300_000               # на все группы: старое стираем раньше срока, если записей больше
GEO_URL = 'https://download.db-ip.com/free/dbip-city-lite-{}.mmdb.gz'
GEO_MAX = 400 * 2**20            # больше база не бывает: защита от мусора вместо файла
GEO_FREE = 700 * 2**20           # столько места нужно на диске, чтобы скачать и распаковать
GEO_AGE = 45 * 86400             # старше — обновить (выходит раз в месяц)
_TR = [('shch', 'щ'), ('yy', 'ый'), ('zh', 'ж'), ('kh', 'х'), ('ts', 'ц'), ('ch', 'ч'), ('sh', 'ш'), ('yu', 'ю'), ('ya', 'я'), ('yo', 'ё'),
       ('ye', 'е'), *zip('abvgdeziyklmnoprstufhcjwxq', 'абвгдезиыклмнопрстуфхкйвкк')]


def cfg(prof: dict) -> dict:
    a = prof.get('activity') or {}
    return {'on': bool(a.get('on')), 'days': a.get('days') if a.get('days') in DAYS else DAYS_DEF}


def public(ip: str) -> str:
    """Публичный адрес в обычном виде; '' — внутренний или не адрес."""
    try:
        a = ipaddress.ip_address(str(ip).strip())
    except ValueError:
        return ''
    a = getattr(a, 'ipv4_mapped', None) or a
    return str(a) if a.is_global else ''


# ───────── где это ─────────
def _norm(s: str) -> str:
    return re.sub(r'[^a-z0-9]', '', unicodedata.normalize('NFKD', s or '').encode('ascii', 'ignore').decode().lower())


def ru_city(name: str, cc: str, names: dict) -> str:
    """Русское название города: из словаря, российские — ещё и обратной транслитерацией; остальные — как в базе."""
    name = re.sub(r'\s*\(.*\)\s*$', '', name or '').strip()   # «Moscow (Tsentralnyy administrativnyy okrug)»
    got = names.get(f'{cc}:{_norm(name)}')
    if got or cc != 'RU' or not re.fullmatch(r"[A-Za-z' .’-]+", name):
        return got or name
    out, s = '', name.lower().replace("'", 'ь').replace('’', 'ь')
    while s:
        for a, b in _TR:
            if s.startswith(a):
                out, s = out + b, s[len(a):]
                break
        else:
            out, s = out + s[0], s[1:]
    return re.sub(r'(^|[ -])([а-яё])', lambda m: m[1] + m[2].upper(), out)


class Geo:
    """База DB-IP City Lite на диске: скачивается сама, обновляется раз в месяц."""

    def __init__(self, folder: str | Path):
        self.dir, self.reader, self.state, self.error = Path(folder), None, 'none', ''
        self.names = json.loads((Path(__file__).parent / 'cities_ru.json').read_text(encoding='utf-8'))
        self._lock, self._tried = threading.Lock(), 0.0

    @property
    def file(self) -> Path:
        return self.dir / 'city.mmdb'

    def open(self) -> bool:
        if self.reader is None and self.file.exists():
            import maxminddb
            try:
                self.reader, self.state = maxminddb.open_database(str(self.file), maxminddb.MODE_MMAP), 'ok'
            except Exception as e:  # noqa: BLE001 — файл побился: скачаем заново
                log.warning('geo: %s', e)
                self.file.unlink(missing_ok=True)
        return self.reader is not None

    def stale(self, now: float) -> bool:
        return not self.file.exists() or now - self.file.stat().st_mtime > GEO_AGE

    def ensure(self, now: float | None = None, force: bool = False) -> None:
        """Скачать или обновить базу (в потоке). Не вышло — повтор не раньше чем через час."""
        now = now or time.time()
        if not force and (not self.stale(now) or now - self._tried < 3600) or not self._lock.acquire(blocking=False):
            return
        self._tried = now
        tmp = self.dir / 'city.part'
        try:
            if self.reader is None:
                self.state = 'loading'
            self.dir.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(self.dir).free < GEO_FREE:
                raise OSError('мало места на диске бота: нужно 700 МБ')
            self.fetch(tmp, now)
            import maxminddb
            with maxminddb.open_database(str(tmp), maxminddb.MODE_MMAP) as r:
                r.get('8.8.8.8')
            os.replace(tmp, self.file)
            self.reader = None      # старую закроет сборщик мусора: её ещё могут читать
            self.open()
            self.error = ''
        except Exception as e:  # noqa: BLE001
            self.error = str(e)[:200] or type(e).__name__
            self.state = 'ok' if self.reader else 'error'
            log.warning('geo download: %s', self.error)
        finally:
            tmp.unlink(missing_ok=True)
            self._lock.release()

    def fetch(self, tmp: Path, now: float) -> None:
        import httpx
        months = [time.strftime('%Y-%m', time.gmtime(now)), time.strftime('%Y-%m', time.gmtime(now - 32 * 86400))]   # новая выходит не сразу
        gz = tmp.with_suffix('.gz')
        try:
            for m in months:
                with httpx.stream('GET', GEO_URL.format(m), timeout=60, follow_redirects=True) as r:
                    if r.status_code != 200:
                        continue
                    n = 0
                    with open(gz, 'wb') as f:
                        for part in r.iter_bytes(1 << 20):
                            n += len(part)
                            if n > GEO_MAX:
                                raise OSError('файл базы подозрительно большой')
                            f.write(part)
                n = 0
                with gzip.open(gz, 'rb') as a, open(tmp, 'wb') as b:
                    while part := a.read(1 << 20):
                        n += len(part)
                        if n > GEO_MAX:
                            raise OSError('файл базы подозрительно большой')
                        b.write(part)
                return
            raise OSError('сайт db-ip.com не отдал базу городов')
        finally:
            gz.unlink(missing_ok=True)

    def find(self, ip: str) -> dict | None:
        """{id, city, country, cc, lat, lon} или None."""
        if not self.open():
            return None
        try:
            x = self.reader.get(ip)
        except (ValueError, OSError):
            return None
        loc = (x or {}).get('location') or {}
        if not isinstance(loc.get('latitude'), (int, float)) or not isinstance(loc.get('longitude'), (int, float)):
            return None
        c = x.get('country') or {}
        cc, cn = c.get('iso_code') or '', c.get('names') or {}
        city = ru_city(((x.get('city') or {}).get('names') or {}).get('en') or '', cc, self.names)
        return {'id': f'{cc}:{city}', 'city': city, 'country': cn.get('ru') or cn.get('en') or cc, 'cc': cc,
                'lat': round(loc['latitude'], 2), 'lon': round(loc['longitude'], 2)}


# ───────── записи ─────────
class Book:
    """Кто, с какого IP и на какой ноде: первый и последний раз."""

    def __init__(self, path: str | Path):
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock, self.db:
            self.db.execute('PRAGMA journal_mode=WAL')
            self.db.execute('PRAGMA secure_delete=ON')          # стёртое не должно оставаться в файле
            self.db.execute('CREATE TABLE IF NOT EXISTS seen(pid INTEGER, user TEXT, ip TEXT, node TEXT, first INTEGER, last INTEGER, '
                            'PRIMARY KEY(pid, user, ip, node)) WITHOUT ROWID')
            self.db.execute('CREATE INDEX IF NOT EXISTS seen_last ON seen(pid, last)')
            self.db.execute('CREATE TABLE IF NOT EXISTS names(pid INTEGER, user TEXT, key TEXT, name TEXT, PRIMARY KEY(pid, user)) WITHOUT ROWID')
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def q(self, sql: str, args=()) -> list[tuple]:
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def add(self, pid: int, rows: list[tuple[str, str, str, int]]) -> None:
        with self.lock, self.db:
            self.db.executemany('INSERT INTO seen VALUES(?,?,?,?,?,?) ON CONFLICT(pid, user, ip, node) DO UPDATE SET '
                                'last=max(last, excluded.last)', [(pid, u, ip, n, t, t) for u, ip, n, t in rows])

    def set_names(self, pid: int, rows: list[tuple[str, str, str]]) -> None:
        with self.lock, self.db:
            self.db.execute('DELETE FROM names WHERE pid=?', (pid,))
            self.db.executemany('INSERT OR REPLACE INTO names VALUES(?,?,?,?)', [(pid, *r) for r in rows])

    def clean(self, keep: dict[int, int], now: float) -> None:
        """keep — {группа: дней}. Групп, которых нет (выключили, удалили), в файле не остаётся."""
        with self.lock, self.db:
            for (pid,) in self.db.execute('SELECT DISTINCT pid FROM seen UNION SELECT DISTINCT pid FROM names').fetchall():
                if pid not in keep:
                    self.db.execute('DELETE FROM seen WHERE pid=?', (pid,))
                    self.db.execute('DELETE FROM names WHERE pid=?', (pid,))
                else:
                    self.db.execute('DELETE FROM seen WHERE pid=? AND last<?', (pid, int(now - keep[pid] * 86400)))
            n = self.db.execute('SELECT count(*) FROM seen').fetchone()[0]
            if n > MAX_ROWS:
                edge = self.db.execute('SELECT last FROM seen ORDER BY last LIMIT 1 OFFSET ?', (n - MAX_ROWS,)).fetchone()[0]
                self.db.execute('DELETE FROM seen WHERE last<?', (edge,))

    def wipe(self, pid: int) -> None:
        with self.lock, self.db:
            self.db.execute('DELETE FROM seen WHERE pid=?', (pid,))
            self.db.execute('DELETE FROM names WHERE pid=?', (pid,))
        with self.lock:
            self.db.execute('PRAGMA wal_checkpoint(TRUNCATE)')      # и из журнала базы тоже


SEL = 'SELECT s.user, coalesce(n.key, s.user), coalesce(n.name, s.user), s.ip, s.node, s.first, s.last FROM seen s LEFT JOIN names n ON n.pid=s.pid AND n.user=s.user '


class Activity:
    def __init__(self, store, data_dir: str | Path, admins=()):
        self.store, self.admins = store, set(admins)
        self.book, self.geo = Book(Path(data_dir) / 'activity.db'), Geo(Path(data_dir) / 'geoip')
        self.state: dict[int, dict] = {}          # группа → {at, error, busy}
        self._names: dict[int, float] = {}

    def panel(self, prof: dict):
        from . import engine
        return engine.Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers'))

    async def run(self) -> None:
        await asyncio.sleep(45)
        while True:
            try:
                await self.tick()
            except Exception:  # noqa: BLE001
                log.exception('activity')
            await asyncio.sleep(60)

    async def tick(self, now: float | None = None) -> None:
        now = now or time.time()
        on = [p for p in self.store.profiles() if cfg(p)['on']]
        await asyncio.to_thread(self.book.clean, {p['id']: cfg(p)['days'] for p in on}, now)
        if on:
            asyncio.get_running_loop().run_in_executor(None, self.geo.ensure)      # скачивание не держит опрос
        for p in on:
            if now - (self.state.get(p['id']) or {}).get('at', 0) >= EVERY:
                await self.poll(p, now)

    async def poll(self, prof: dict, now: float | None = None) -> None:
        now, st = now or time.time(), self.state.setdefault(prof['id'], {})
        if st.get('busy'):
            return
        st['busy'] = True
        try:
            st['error'] = await asyncio.to_thread(self.collect, prof, now)
        except Exception as e:  # noqa: BLE001 — одна группа не мешает остальным
            st['error'] = str(e)[:200] or type(e).__name__
        finally:
            st.update(busy=False, at=now)

    def own(self, prof: dict, nodes: list[dict], panel) -> set[str]:
        """Свои серверы и серверы продавцов: подключение с них — это клиент за цепочкой, и адрес не его."""
        from . import engine
        names = {str(n.get('address') or '') for n in nodes}
        names |= {str(h.get('address') or '') for h in panel.call('GET', '/api/hosts')}
        names |= {str(r.get('ip') or '') for r in self.store.relays()}
        for u in {n['uuid'] for n in nodes if n.get('uuid')}:
            names |= set(self.store.entry_ips(prof['id'], u) or [])
        out = {public(x) for x in names} - {''}
        out |= set(json.loads(self.store.get(f'guard:sellers:{prof["id"]}') or '[]'))     # выходы продавцов, которые узнал Страж
        for ips in engine.resolve_many([x for x in names if x and not engine.is_ip(x) and re.fullmatch(r'[\w.-]+\.[A-Za-z][\w-]+', x)]).values():
            out |= set(ips)
        return out

    def collect(self, prof: dict, now: float) -> str:
        """Опросить ноды группы. '' или что не получилось."""
        from concurrent.futures import ThreadPoolExecutor
        from . import guard as gd
        pl, pid = self.panel(prof), prof['id']
        nodes = [n for n in pl.call('GET', '/api/nodes') if isinstance(n, dict)]
        live = [n for n in nodes if n.get('uuid') and n.get('isConnected') and not n.get('isDisabled')]
        if now - self._names.get(pid, 0) >= NAMES_EVERY:
            us = [x for x in (gd.norm_user(u) for u in gd.pages(pl.call, '/api/users', 'users')) if x]
            self.book.set_names(pid, [(i, u['key'], u['name']) for u in us for i in u['ids']])
            self._names[pid] = now
        own, errs, rows = self.own(prof, nodes, pl), [], []

        def one(n):
            try:
                return gd.node_connections(pl, n)
            except Exception as e:  # noqa: BLE001
                errs.append(f'{n.get("name") or n["uuid"]}: {str(e)[:120]}')
                return []
        with ThreadPoolExecutor(max_workers=3) as ex:
            for part in ex.map(one, live):
                for c in part:
                    ip, t = public(c['ip']), int(min(c['last'] or now, now))
                    if ip and ip not in own and now - t < 86400:
                        rows.append((c['owner'], ip, c['node'], t))
        if cfg(self.store.profile(pid) or {})['on']:       # выключили, пока шёл опрос, — ничего не пишем
            self.book.add(pid, rows)
        return f'не ответили ноды: {len(errs)} из {len(live)} — {errs[0]}' if errs else ''

    # ── что показать ──
    def rows(self, pid: int, hours: int, now: float) -> list[tuple]:
        return self.book.q(SEL + 'WHERE s.pid=? AND s.last>=?', (pid, int(now - hours * 3600)))

    def places(self, pid: int, hours: int, now: float | None = None) -> dict:
        """Точки карты: город → сколько людей. Каждый человек считается в городе один раз."""
        now, cache, pts, people, lost = now or time.time(), {}, {}, set(), set()
        for _u, key, _n, ip, _node, _f, _l in self.rows(pid, hours, now):
            people.add(key)
            g = cache[ip] if ip in cache else cache.setdefault(ip, self.geo.find(ip))
            if g:
                pts.setdefault(g['id'], {**g, 'who': set()})['who'].add(key)
            else:
                lost.add(key)
        out = sorted(({**{k: v for k, v in p.items() if k != 'who'}, 'n': len(p['who'])} for p in pts.values()), key=lambda p: (-p['n'], p['city']))
        return {'points': out, 'people': len(people), 'unknown': len(lost - {k for p in pts.values() for k in p['who']})}

    def at_place(self, pid: int, ids: set[str], hours: int, now: float | None = None, limit: int = 300) -> list[dict]:
        """Кто подключался из этих городов."""
        now, out, cache = now or time.time(), {}, {}
        for _u, key, name, ip, _node, _f, last in self.rows(pid, hours, now):
            g = cache[ip] if ip in cache else cache.setdefault(ip, self.geo.find(ip))
            if g and g['id'] in ids:
                x = out.setdefault(key, {'key': key, 'name': name, 'city': g['city'], 'last': 0, 'ips': set()})
                x['ips'].add(ip)
                if last > x['last']:
                    x.update(last=last, city=g['city'])
        return [{**x, 'ips': len(x['ips'])} for x in sorted(out.values(), key=lambda x: -x['last'])[:limit]]

    def history(self, pid: int, key: str) -> dict | None:
        rows = self.book.q(SEL + 'WHERE s.pid=? AND coalesce(n.key, s.user)=? ORDER BY s.last DESC LIMIT 1000', (pid, key))
        if not rows:
            return None
        ips: dict[str, dict] = {}
        for _u, _k, _n, ip, node, first, last in rows:
            x = ips.setdefault(ip, {'ip': ip, 'nodes': [], 'first': first, 'last': last})
            x['first'], x['last'] = min(x['first'], first), max(x['last'], last)
            if node and node not in x['nodes']:
                x['nodes'].append(node)
        for x in ips.values():
            g = self.geo.find(x['ip'])
            x.update(city=g['city'], country=g['country'], cc=g['cc']) if g else x.update(city='', country='', cc='')
        return {'key': key, 'name': rows[0][2], 'ips': sorted(ips.values(), key=lambda x: -x['last'])}

    def search(self, pid: int, q: str, limit: int = 20) -> list[dict]:
        """По имени (часть) или IP (начало)."""
        q = q.strip()
        if len(q) < 2:
            return []
        esc = re.sub(r'([\\%_])', r'\\\1', q)
        rows = self.book.q('SELECT coalesce(n.key, s.user), coalesce(n.name, s.user), max(s.last), count(DISTINCT s.ip) FROM seen s '
                           "LEFT JOIN names n ON n.pid=s.pid AND n.user=s.user WHERE s.pid=? AND (coalesce(n.name, s.user) LIKE ? ESCAPE '\\' "
                           "OR s.ip LIKE ? ESCAPE '\\') GROUP BY 1, 2 ORDER BY 3 DESC LIMIT ?", (pid, f'%{esc}%', esc + '%', limit))
        return [{'key': k, 'name': n, 'last': t, 'ips': c} for k, n, t, c in rows]
