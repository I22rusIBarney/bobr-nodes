"""Хранилище: настройки, профили панелей, задачи развёртывания. SQLite, один файл data/bot.db."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS profiles (id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS scripts (id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS checkers (id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS mon (key TEXT PRIMARY KEY, data TEXT NOT NULL);  -- состояние нод в мониторинге
CREATE TABLE IF NOT EXISTS relays (id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT NOT NULL);  -- входы через Россию (проброс)
CREATE TABLE IF NOT EXISTS upstreams (id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT NOT NULL);  -- подписки продавцов → хосты
CREATE TABLE IF NOT EXISTS users (tg_id INTEGER PRIMARY KEY, data TEXT NOT NULL);  -- приглашённые пользователи
CREATE TABLE IF NOT EXISTS invites (id INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT UNIQUE NOT NULL, data TEXT NOT NULL);
-- лента уведомлений (колокольчик): кому — список tg id в виде ",1,2,"
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, type TEXT NOT NULL,
    pid INTEGER, text TEXT NOT NULL, rcpt TEXT NOT NULL);
-- отзывы и ошибки: kind auto (задача упала) | survey (ответ на опрос) | user (сообщил сам); status open | done
CREATE TABLE IF NOT EXISTS reports (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, updated REAL NOT NULL,
    uid INTEGER NOT NULL, pid INTEGER, job_id INTEGER, kind TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
    rating INTEGER, text TEXT NOT NULL DEFAULT '', data TEXT NOT NULL DEFAULT '{}');
-- журнал действий: кто (uid; 0 — сам бот), что (action — код, label — для людей), где (pid), подробности
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, uid INTEGER NOT NULL,
    action TEXT NOT NULL, label TEXT NOT NULL, pid INTEGER, detail TEXT NOT NULL DEFAULT '', who TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS audit_uid ON audit(uid, id);
-- блокировки и падения нод: когда началось и кончилось, где стояла нода (location), как поставлена (config),
-- когда установлена (born), что это было (cause: ru_block, ru_partial, down…) и что помогло (fix) — для статистики по локациям
CREATE TABLE IF NOT EXISTS blocks (id INTEGER PRIMARY KEY AUTOINCREMENT, pid INTEGER NOT NULL, addr TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '', loc_name TEXT NOT NULL DEFAULT '', flag TEXT NOT NULL DEFAULT '',
    config TEXT NOT NULL DEFAULT '', born REAL, start REAL NOT NULL, end REAL, cause TEXT NOT NULL DEFAULT '', fix TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS blocks_open ON blocks(pid, addr, end);
CREATE INDEX IF NOT EXISTS blocks_start ON blocks(start);
-- за какими нодами и когда следил мониторинг: без этого частоту блокировок нод, поставленных не ботом, не посчитать
CREATE TABLE IF NOT EXISTS watch (pid INTEGER NOT NULL, addr TEXT NOT NULL, ip TEXT NOT NULL DEFAULT '', country TEXT NOT NULL DEFAULT '',
    start REAL NOT NULL, last REAL NOT NULL, PRIMARY KEY (pid, addr, start));
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch TEXT NOT NULL,
    profile_id INTEGER NOT NULL,
    chat_id INTEGER NOT NULL,
    msg_id INTEGER,
    status TEXT NOT NULL,          -- queued | buying | provisioning | deploying | done | failed
    stage TEXT NOT NULL DEFAULT '', -- buy | ip | dns | ssh | install | panel | check
    error TEXT NOT NULL DEFAULT '',
    hidden INTEGER NOT NULL DEFAULT 0,
    data TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
-- выборки «задачи группы с таким статусом» и «задачи в работе» — без просмотра всей истории
CREATE INDEX IF NOT EXISTS jobs_pid_status ON jobs(profile_id, status);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
"""

ACTIVE = ('queued', 'buying', 'provisioning', 'deploying')


class Store:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        # версия таблицы задач: растёт при каждой записи — по ней сбрасываются кеши, собранные из задач
        self.jobs_ver = 0
        self._cache: dict = {}
        with self.lock:
            self.db.executescript(SCHEMA)
            self.db.execute('PRAGMA journal_mode=WAL')
            have = {r[1] for r in self.db.execute('PRAGMA table_info(blocks)')}
            for col, typ in self.BLOCK_SNAP.items():  # снимок ноды в момент блокировки — колонки добавлены позже
                if col not in have:
                    self.db.execute(f"ALTER TABLE blocks ADD COLUMN {col} {typ}")

    def _q(self, sql, args=()):
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    # ── настройки ──
    def get(self, key: str, default: str = '') -> str:
        rows = self._q('SELECT value FROM settings WHERE key=?', (key,))
        return rows[0]['value'] if rows else default

    def set(self, key: str, value: str) -> None:
        self._q('INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                (key, value))

    def unset(self, key: str) -> None:
        self._q('DELETE FROM settings WHERE key=?', (key,))

    # ── несколько входов: дополнительные IPv4 ноды панели (по хосту на каждый) ──
    def entry_ips(self, pid: int, uuid: str) -> list[str]:
        if not uuid:
            return []
        try:
            v = json.loads(self.get(f'entries:{int(pid)}:{uuid}') or '[]')
        except ValueError:
            return []
        return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []

    def set_entry_ips(self, pid: int, uuid: str, ips: list[str]) -> None:
        if uuid:
            self.set(f'entries:{int(pid)}:{uuid}', json.dumps(list(dict.fromkeys(ips))))

    # ── профили ──
    def profiles(self) -> list[dict]:
        return [{**json.loads(r['data']), 'id': r['id']} for r in self._q('SELECT * FROM profiles ORDER BY id')]

    def profile(self, pid: int) -> dict | None:
        rows = self._q('SELECT * FROM profiles WHERE id=?', (pid,))
        return {**json.loads(rows[0]['data']), 'id': rows[0]['id']} if rows else None

    def save_profile(self, data: dict) -> int:
        body = json.dumps({k: v for k, v in data.items() if k != 'id'}, ensure_ascii=False)
        if data.get('id'):
            self._q('UPDATE profiles SET data=? WHERE id=?', (body, data['id']))
            return data['id']
        with self.lock:
            return self.db.execute('INSERT INTO profiles(data) VALUES(?)', (body,)).lastrowid

    def delete_profile(self, pid: int) -> None:
        self._q('DELETE FROM profiles WHERE id=?', (pid,))
        self.set(f'guard:ext:{pid}', '{}')   # номер может достаться другой группе — старый ключ магазина её видеть не должен

    # ── мои скрипты ──
    def scripts(self) -> list[dict]:
        return [{**json.loads(r['data']), 'id': r['id']} for r in self._q('SELECT * FROM scripts ORDER BY id')]

    def script(self, sid: int) -> dict | None:
        rows = self._q('SELECT * FROM scripts WHERE id=?', (sid,))
        return {**json.loads(rows[0]['data']), 'id': rows[0]['id']} if rows else None

    def save_script(self, data: dict) -> int:
        body = json.dumps({k: v for k, v in data.items() if k != 'id'}, ensure_ascii=False)
        if data.get('id'):
            self._q('UPDATE scripts SET data=? WHERE id=?', (body, data['id']))
            return data['id']
        with self.lock:
            return self.db.execute('INSERT INTO scripts(data) VALUES(?)', (body,)).lastrowid

    def delete_script(self, sid: int) -> None:
        self._q('DELETE FROM scripts WHERE id=?', (sid,))

    # ── чекеры доступности (xray-checker на серверах в России) ──
    def checkers(self) -> list[dict]:
        return [{**json.loads(r['data']), 'id': r['id']} for r in self._q('SELECT * FROM checkers ORDER BY id')]

    def checker(self, cid: int) -> dict | None:
        rows = self._q('SELECT * FROM checkers WHERE id=?', (cid,))
        return {**json.loads(rows[0]['data']), 'id': rows[0]['id']} if rows else None

    def save_checker(self, data: dict) -> int:
        body = json.dumps({k: v for k, v in data.items() if k != 'id'}, ensure_ascii=False)
        if data.get('id'):
            self._q('UPDATE checkers SET data=? WHERE id=?', (body, data['id']))
            return data['id']
        with self.lock:
            return self.db.execute('INSERT INTO checkers(data) VALUES(?)', (body,)).lastrowid

    def patch_checker(self, cid: int, **values) -> dict:
        with self.lock:
            row = self.db.execute('SELECT data FROM checkers WHERE id=?', (cid,)).fetchone()
            if not row:
                return {}
            data = {**json.loads(row['data']), **values}
            self.db.execute('UPDATE checkers SET data=? WHERE id=?', (json.dumps(data, ensure_ascii=False), cid))
        return {**data, 'id': cid}

    def delete_checker(self, cid: int) -> None:
        self._q('DELETE FROM checkers WHERE id=?', (cid,))

    # ── входы через Россию: проброс порта со своего сервера в России на иностранную ноду ──
    def relays(self) -> list[dict]:
        return [{**json.loads(r['data']), 'id': r['id']} for r in self._q('SELECT * FROM relays ORDER BY id')]

    def relay(self, rid: int) -> dict | None:
        rows = self._q('SELECT * FROM relays WHERE id=?', (int(rid),))
        return {**json.loads(rows[0]['data']), 'id': rows[0]['id']} if rows else None

    def save_relay(self, data: dict) -> int:
        body = json.dumps({k: v for k, v in data.items() if k != 'id'}, ensure_ascii=False)
        if data.get('id'):  # с тем же id — и после удаления (вход возвращаем, если сервер не ответил)
            self._q('INSERT INTO relays(id, data) VALUES(?, ?) ON CONFLICT(id) DO UPDATE SET data=excluded.data',
                    (data['id'], body))
            return data['id']
        with self.lock:
            return self.db.execute('INSERT INTO relays(data) VALUES(?)', (body,)).lastrowid

    def delete_relay(self, rid: int) -> None:
        self._q('DELETE FROM relays WHERE id=?', (int(rid),))

    # ── подписки продавцов: сервера из чужой подписки → хосты панели группы, с обновлением по расписанию ──
    def upstreams(self, pid: int | None = None) -> list[dict]:
        out = [{**json.loads(r['data']), 'id': r['id']} for r in self._q('SELECT * FROM upstreams ORDER BY id')]
        return out if pid is None else [x for x in out if x.get('pid') == pid]

    def upstream(self, sid: int) -> dict | None:
        rows = self._q('SELECT * FROM upstreams WHERE id=?', (int(sid),))
        return {**json.loads(rows[0]['data']), 'id': rows[0]['id']} if rows else None

    def save_upstream(self, data: dict) -> int:
        body = json.dumps({k: v for k, v in data.items() if k != 'id'}, ensure_ascii=False)
        if data.get('id'):  # только обновить: подписку, которую уже отключили, долгое обновление не возвращает
            self._q('UPDATE upstreams SET data=? WHERE id=?', (body, data['id']))
            return data['id']
        with self.lock:
            return self.db.execute('INSERT INTO upstreams(data) VALUES(?)', (body,)).lastrowid

    def delete_upstream(self, sid: int) -> None:
        self._q('DELETE FROM upstreams WHERE id=?', (int(sid),))

    # ── приглашённые пользователи и приглашения ──
    def users(self) -> list[dict]:
        return [{**json.loads(r['data']), 'tg_id': r['tg_id']} for r in self._q('SELECT * FROM users ORDER BY tg_id')]

    def user(self, tg_id: int) -> dict | None:
        rows = self._q('SELECT * FROM users WHERE tg_id=?', (int(tg_id),))
        return {**json.loads(rows[0]['data']), 'tg_id': rows[0]['tg_id']} if rows else None

    def save_user(self, data: dict) -> None:
        body = json.dumps({k: v for k, v in data.items() if k != 'tg_id'}, ensure_ascii=False)
        self._q('INSERT INTO users(tg_id, data) VALUES(?, ?) ON CONFLICT(tg_id) DO UPDATE SET data=excluded.data',
                (int(data['tg_id']), body))

    def delete_user(self, tg_id: int) -> None:
        self._q('DELETE FROM users WHERE tg_id=?', (int(tg_id),))

    def invites(self) -> list[dict]:
        return [{**json.loads(r['data']), 'id': r['id'], 'token': r['token']} for r in self._q('SELECT * FROM invites ORDER BY id DESC')]

    def invite(self, iid: int | None = None, token: str | None = None) -> dict | None:
        rows = (self._q('SELECT * FROM invites WHERE id=?', (int(iid),)) if iid is not None
                else self._q('SELECT * FROM invites WHERE token=?', (token or '',)))
        return {**json.loads(rows[0]['data']), 'id': rows[0]['id'], 'token': rows[0]['token']} if rows else None

    def add_invite(self, token: str, data: dict) -> int:
        with self.lock:
            return self.db.execute('INSERT INTO invites(token, data) VALUES(?, ?)',
                                   (token, json.dumps(data, ensure_ascii=False))).lastrowid

    def save_invite(self, data: dict) -> None:
        body = json.dumps({k: v for k, v in data.items() if k not in ('id', 'token')}, ensure_ascii=False)
        self._q('UPDATE invites SET data=? WHERE id=?', (body, int(data['id'])))

    def delete_invite(self, iid: int) -> None:
        self._q('DELETE FROM invites WHERE id=?', (int(iid),))

    # ── состояние мониторинга: ключ «группа:нода» ──
    def mon(self, key: str) -> dict:
        rows = self._q('SELECT data FROM mon WHERE key=?', (key,))
        return json.loads(rows[0]['data']) if rows else {}

    def mon_all(self, prefix: str = '') -> dict[str, dict]:
        return {r['key']: json.loads(r['data']) for r in self._q('SELECT * FROM mon WHERE key LIKE ?', (prefix + '%',))}

    def set_mon(self, key: str, data: dict | None) -> None:
        if data is None:
            self._q('DELETE FROM mon WHERE key=?', (key,))
        else:
            self._q('INSERT INTO mon(key, data) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET data=excluded.data',
                    (key, json.dumps(data, ensure_ascii=False)))

    # ── задачи ──
    def add_job(self, batch: str, profile_id: int, chat_id: int, data: dict) -> int:
        now = time.time()
        with self.lock:
            self.jobs_ver += 1
            return self.db.execute(
                'INSERT INTO jobs(batch, profile_id, chat_id, status, data, created_at, updated_at) VALUES(?,?,?,?,?,?,?)',
                (batch, profile_id, chat_id, 'queued', json.dumps(data, ensure_ascii=False), now, now)).lastrowid

    def job(self, jid: int) -> dict | None:
        rows = self._q('SELECT * FROM jobs WHERE id=?', (jid,))
        return self._job(rows[0]) if rows else None

    @staticmethod
    def _job(r) -> dict:
        d = dict(r)
        d['data'] = json.loads(d['data'])
        return d

    def update_job(self, jid: int, **fields) -> None:
        if 'data' in fields:
            fields['data'] = json.dumps(fields['data'], ensure_ascii=False)
        fields['updated_at'] = time.time()
        cols = ', '.join(f'{k}=?' for k in fields)
        self.jobs_ver += 1
        self._q(f'UPDATE jobs SET {cols} WHERE id=?', (*fields.values(), jid))

    def patch_job_data(self, jid: int, **values) -> dict:
        with self.lock:
            self.jobs_ver += 1
            row = self.db.execute('SELECT data FROM jobs WHERE id=?', (jid,)).fetchone()
            data = {**json.loads(row['data']), **values}
            self.db.execute('UPDATE jobs SET data=?, updated_at=? WHERE id=?',
                            (json.dumps(data, ensure_ascii=False), time.time(), jid))
        return data

    def note_job(self, jid: int, **values) -> None:
        """Дописать в данные задачи пометку, не сдвигая время её последнего изменения."""
        with self.lock:
            self.jobs_ver += 1
            row = self.db.execute('SELECT data FROM jobs WHERE id=?', (jid,)).fetchone()
            if row:
                self.db.execute('UPDATE jobs SET data=? WHERE id=?', (json.dumps({**json.loads(row['data']), **values}, ensure_ascii=False), jid))

    def jobs(self, limit: int = 20, include_hidden: bool = False) -> list[dict]:
        where = '' if include_hidden else 'WHERE hidden=0'
        return [self._job(r) for r in self._q(f'SELECT * FROM jobs {where} ORDER BY id DESC LIMIT ?', (limit,))]

    def jobs_since(self, pids: list[int], since: float) -> list[dict]:
        if not pids:
            return []
        return [self._job(r) for r in self._q(f'SELECT * FROM jobs WHERE created_at >= ? AND profile_id IN ({",".join("?" * len(pids))}) ORDER BY id',
                                              (since, *pids))]

    def active_jobs(self) -> list[dict]:
        marks = ','.join('?' * len(ACTIVE))
        return [self._job(r) for r in self._q(f'SELECT * FROM jobs WHERE status IN ({marks}) ORDER BY id', ACTIVE)]

    def cached(self, key, build):
        """Значение, собранное из задач, — пересобирается только после изменения задач (jobs_ver)."""
        hit = self._cache.get(key)
        if hit and hit[0] == self.jobs_ver:
            return hit[1]
        ver = self.jobs_ver
        val = build()
        self._cache[key] = (ver, val)
        return val

    def done_jobs(self, pid: int) -> list[dict]:
        return [self._job(r) for r in self._q("SELECT * FROM jobs WHERE profile_id=? AND status='done' ORDER BY id", (pid,))]

    def used_domains(self) -> set[str]:
        return set(self.cached('used_domains', self._used_domains))  # копия: вызывающие дополняют множество

    def _used_domains(self) -> set[str]:
        out = set()
        for r in self._q("SELECT data FROM jobs WHERE status != 'failed' OR json_extract(data, '$.server_id') IS NOT NULL"):
            data = json.loads(r['data'])
            if data.get('removed') or data.get('node_gone'):  # сервер удалён или ноду убрали, A-запись снята — имя снова свободно
                continue
            if data.get('kind') in ('node', 'reip', 'upgrade'):  # задачи по готовой ноде: домен считается по её покупке
                continue
            d = data.get('domain')
            if d:
                out.add(d.lower())
        return out

    # ── лента уведомлений ──
    # ── история блокировок ──
    # снимок ноды: IP, сеть (ASN, владелец, /24), хостер, порт и отпечаток хоста, уникальные настройки, онлайн,
    # итог проверки соседей по /24 (neigh: subnet | single | mixed | unknown) и что именно
    # не проходит из России (how: ip | port | tls | flow, см. banlab.HOW_TEXT)
    BLOCK_SNAP = {'ip': "TEXT NOT NULL DEFAULT ''", 'asn': "TEXT NOT NULL DEFAULT ''", 'holder': "TEXT NOT NULL DEFAULT ''",
                  'net24': "TEXT NOT NULL DEFAULT ''", 'hoster': "TEXT NOT NULL DEFAULT ''", 'port': 'INTEGER',
                  'fp': "TEXT NOT NULL DEFAULT ''", 'stealth': 'INTEGER', 'users': 'INTEGER', 'neigh': "TEXT NOT NULL DEFAULT ''", 'hy2': 'INTEGER',
                  'how': "TEXT NOT NULL DEFAULT ''",
                  # онлайн за первые сутки: обычный для этих часов и тот, что был; why — почему лёг сервер (rent | off | host)
                  'usual': 'INTEGER', 'online': 'INTEGER', 'why': "TEXT NOT NULL DEFAULT ''"}
    BLOCK_COLS = ('name', 'location', 'loc_name', 'flag', 'config', 'born', 'cause', *BLOCK_SNAP)

    def block_open(self, pid: int, addr: str, start: float | None = None, **kw) -> None:
        """Начало блокировки; уже открытую не дублируем — только уточняем причину."""
        kw = {k: v for k, v in kw.items() if k in self.BLOCK_COLS and v is not None}
        with self.lock:
            row = self.db.execute('SELECT id FROM blocks WHERE pid=? AND addr=? AND end IS NULL', (pid, addr)).fetchone()
            if row:
                if kw.get('cause'):
                    self.db.execute('UPDATE blocks SET cause=? WHERE id=?', (kw['cause'], row[0]))
                return
            cols = ['pid', 'addr', 'start', *kw]
            self.db.execute(f'INSERT INTO blocks({",".join(cols)}) VALUES({",".join("?" * len(cols))})',
                            (pid, addr, start or time.time(), *kw.values()))

    def block_cause(self, pid: int, addr: str, cause: str) -> None:
        """Уточнить причину открытой записи: началось как блокировка, а сервер лежит. Уже найденную поломку не меняем."""
        from .blockstats import OUTAGE
        with self.lock:
            self.db.execute(f'UPDATE blocks SET cause=? WHERE pid=? AND addr=? AND end IS NULL AND cause NOT IN ({",".join("?" * len(OUTAGE))})',
                            (cause, pid, addr, *OUTAGE))

    def block_update(self, pid: int, addr: str, **kw) -> None:
        """Дописать снимок в открытую (или последнюю) блокировку ноды."""
        kw = {k: v for k, v in kw.items() if k in self.BLOCK_SNAP and v is not None}
        if not kw:
            return
        with self.lock:
            row = self.db.execute('SELECT id FROM blocks WHERE pid=? AND addr=? ORDER BY start DESC LIMIT 1', (pid, addr)).fetchone()
            if row:
                self.db.execute(f'UPDATE blocks SET {",".join(k + "=?" for k in kw)} WHERE id=?', (*kw.values(), row[0]))

    def block_close(self, pid: int, addr: str, fix: str = '', end: float | None = None) -> None:
        with self.lock:
            self.db.execute('UPDATE blocks SET end=?, fix=? WHERE pid=? AND addr=? AND end IS NULL', (end or time.time(), fix, pid, addr))

    def blocks(self, since: float, pids: list[int] | None = None) -> list[dict]:
        sql, args = 'SELECT * FROM blocks WHERE (start >= ? OR end IS NULL OR end >= ?)', [since, since]
        if pids is not None:
            sql += f' AND pid IN ({",".join("?" * len(pids)) or "NULL"})'
            args += pids
        with self.lock:
            cur = self.db.execute(sql + ' ORDER BY start', args)
            names = [d[0] for d in cur.description]
            return [dict(zip(names, r)) for r in cur.fetchall()]

    WATCH_GAP = 2 * 3600  # перерыв в проверках длиннее — новый период наблюдения

    def watch(self, pid: int, rows: list[tuple[str, str, str]], now: float) -> None:
        """Отметить проверенные ноды группы: rows — (адрес, IP, страна)."""
        with self.lock:
            last = {r[0]: (r[1], r[2]) for r in self.db.execute('SELECT addr, start, MAX(last) FROM watch WHERE pid=? GROUP BY addr', (pid,))}
            for addr, ip, country in rows:
                start, seen = last.get(addr, (None, 0))
                if start is not None and now - seen <= self.WATCH_GAP:
                    self.db.execute('UPDATE watch SET last=?, ip=CASE WHEN ?!=\'\' THEN ? ELSE ip END, country=? WHERE pid=? AND addr=? AND start=?',
                                    (now, ip, ip, country, pid, addr, start))
                else:
                    self.db.execute('INSERT OR REPLACE INTO watch(pid, addr, ip, country, start, last) VALUES(?,?,?,?,?,?)',
                                    (pid, addr, ip, country, now, now))

    def watched(self, pid: int, since: float) -> list[dict]:
        return [dict(r) for r in self._q('SELECT * FROM watch WHERE pid=? AND last>=? ORDER BY start', (pid, since))]

    def add_event(self, type_: str, pid: int | None, text: str, rcpt: list[int], ts: float | None = None) -> int:
        to = ',' + ','.join(str(int(x)) for x in rcpt) + ','
        with self.lock:
            eid = self.db.execute('INSERT INTO events(ts, type, pid, text, rcpt) VALUES(?,?,?,?,?)',
                                  (ts or time.time(), type_, pid, text, to)).lastrowid
            if eid % 200 == 0:  # храним 30 дней, не больше 5000 записей
                self.db.execute('DELETE FROM events WHERE ts < ? OR id <= ?', (time.time() - 30 * 86400, eid - 5000))
            return eid

    def events_for(self, uid: int, types: list[str] | None = None, before: int | None = None, limit: int = 50,
                   q: str = '') -> list[dict]:
        sql, args = 'SELECT id, ts, type, pid, text FROM events WHERE rcpt LIKE ?', [f'%,{int(uid)},%']
        if q:  # события одной ноды: её имя или домен в тексте
            sql += " AND text LIKE ? ESCAPE '\\'"
            args.append('%' + q.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%')
        if types:
            sql += f' AND type IN ({",".join("?" * len(types))})'
            args += types
        if before:
            sql += ' AND id < ?'
            args.append(int(before))
        return [dict(r) for r in self._q(sql + ' ORDER BY id DESC LIMIT ?', (*args, int(limit)))]

    def unread_events(self, uid: int, after: int) -> int:
        return self._q('SELECT COUNT(*) n FROM events WHERE rcpt LIKE ? AND id > ?', (f'%,{int(uid)},%', int(after)))[0]['n']

    # ── журнал действий ──
    def add_audit(self, uid: int, action: str, label: str, pid: int | None = None, detail: str = '',
                  ts: float | None = None, who: str = '') -> int:
        with self.lock:
            aid = self.db.execute('INSERT INTO audit(ts, uid, action, label, pid, detail, who) VALUES(?,?,?,?,?,?,?)',
                                  (ts or time.time(), int(uid or 0), action, label, pid, detail[:600], who[:64])).lastrowid
            if aid % 500 == 0:  # храним год, не больше 50 000 записей
                self.db.execute('DELETE FROM audit WHERE ts < ? OR id <= ?', (time.time() - 365 * 86400, aid - 50000))
            return aid

    def audit(self, uid: int | None = None, pid: int | None = None, q: str = '', before: int | None = None,
              limit: int = 50) -> list[dict]:
        sql, args = 'SELECT id, ts, uid, action, label, pid, detail, who FROM audit WHERE 1=1', []
        if uid is not None:
            sql += ' AND uid = ?'
            args.append(int(uid))
        if pid is not None:
            sql += ' AND pid = ?'
            args.append(int(pid))
        if q:
            sql += ' AND (label LIKE ? OR detail LIKE ?)'
            args += [f'%{q}%', f'%{q}%']
        if before:
            sql += ' AND id < ?'
            args.append(int(before))
        return [dict(r) for r in self._q(sql + ' ORDER BY id DESC LIMIT ?', (*args, int(limit)))]

    # ── отзывы и ошибки ──
    @staticmethod
    def _report(r) -> dict:
        d = dict(r)
        d['data'] = json.loads(d['data'] or '{}')
        return d

    def add_report(self, uid: int, kind: str, pid: int | None = None, job_id: int | None = None, text: str = '',
                   rating: int | None = None, data: dict | None = None, status: str = 'open') -> int:
        now = time.time()
        with self.lock:
            return self.db.execute(
                'INSERT INTO reports(ts, updated, uid, pid, job_id, kind, status, rating, text, data) VALUES(?,?,?,?,?,?,?,?,?,?)',
                (now, now, int(uid), pid, job_id, kind, status, rating, text, json.dumps(data or {}, ensure_ascii=False))).lastrowid

    def report(self, rid: int) -> dict | None:
        rows = self._q('SELECT * FROM reports WHERE id=?', (int(rid),))
        return self._report(rows[0]) if rows else None

    def report_for_job(self, job_id: int, kind: str = 'auto') -> dict | None:
        rows = self._q('SELECT * FROM reports WHERE job_id=? AND kind=? ORDER BY id DESC LIMIT 1', (int(job_id), kind))
        return self._report(rows[0]) if rows else None

    def update_report(self, rid: int, **fields) -> None:
        if 'data' in fields:
            fields['data'] = json.dumps(fields['data'], ensure_ascii=False)
        fields['updated'] = time.time()
        cols = ', '.join(f'{k}=?' for k in fields)
        self._q(f'UPDATE reports SET {cols} WHERE id=?', (*fields.values(), int(rid)))

    def reports(self, status: str = '', kind: str = '', limit: int = 100, uid: int | None = None) -> list[dict]:
        sql, args = 'SELECT * FROM reports WHERE 1=1', []
        for col, v in (('status', status), ('kind', kind)):
            if v:
                sql += f' AND {col}=?'
                args.append(v)
        if uid is not None:
            sql += ' AND uid=?'
            args.append(int(uid))
        return [self._report(r) for r in self._q(sql + ' ORDER BY id DESC LIMIT ?', (*args, int(limit)))]

