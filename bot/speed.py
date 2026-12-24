"""Настоящая скорость нод из России: чекер качает через каждую ноду файл на 10 МБ.

Проверка «открывается ли» не видит замедления: нода отвечает, а видео не идёт. xray-checker и так держит на каждую ноду
свой вход внутри контейнера, а curl в его образе есть, — на сервер ничего не ставим. Замеры три раза в день, вечером тоже, по
одной ноде за раз. Перед ними чекер качает файл напрямую с российского зеркала: слабый канал самого чекера — не вина нод."""
from __future__ import annotations

import datetime as dt
import html
import json
import logging
import re
import statistics
import time

from . import checker as ck
from . import engine

log = logging.getLogger(__name__)

SIZE = 10_000_000
SECONDS = 12                 # дольше не качаем: и так ясно, что медленно
URLS = (f'https://speed.cloudflare.com/__down?bytes={SIZE}', 'http://cachefly.cachefly.net/10mb.test')
BASE_URL = 'https://mirror.yandex.ru/ubuntu/ls-lR.gz'
HOURS = (10, 16, 21)         # по Москве; 21 — вечерний пик
LATE = 2                     # проспали час (бот был выключен) — догоняем не позже
MAX_NODES = 60               # на один чекер за раз
KEEP = 45                    # замеров на ноду (две недели)
SLOW = 5.0                   # Мбит/с: меньше — видео в HD уже не идёт
DROP = .35                   # или меньше такой доли обычного…
DROP_BELOW = 30.0            # …если это ещё и заметно человеку
BASE_MIN = 10.0              # канал самого чекера слабее — его замерам не верим
NEED = 4                     # замеров для «обычно»


def slot(now: float) -> str | None:
    """Какой замер пора сделать: «2026-12-24T21» или None."""
    t = dt.datetime.fromtimestamp(now, dt.timezone.utc) + dt.timedelta(hours=3)
    h = next((h for h in reversed(HOURS) if h <= t.hour < h + LATE), None)
    return None if h is None else f'{t:%Y-%m-%d}T{h:02d}'


def command(ports: list[int]) -> str:
    """Одна команда на чекере: сначала его собственный канал, потом ноды по очереди. Порты — только числа."""
    curl = (f"docker exec bnodes-checker curl -s -o /dev/null -m {SECONDS} "
            "-w '%{http_code} %{size_download} %{time_starttransfer} %{time_total}'")
    out = [f'echo "B 0 $({curl} -r 0-{SIZE - 1} {BASE_URL})"']
    for p in ports:
        p = int(p)
        one = f"{curl} --socks5-hostname 127.0.0.1:{p}"
        # не ответил первый сайт (000, 403, 429) — пробуем второй
        out.append(f'''r=$({one} '{URLS[0]}'); case "$r" in 200*) ;; *) r=$({one} '{URLS[1]}');; esac; echo "R {p} $r"''')
    return '; '.join(out)


def parse(text: str) -> tuple[float | None, dict[int, dict]]:
    """(канал чекера, {порт: {mbit, cut}}). cut — ответ начался, но оборвался почти сразу: так режут соединения."""
    base, out = None, {}
    for kind, port, code, size, first, total in re.findall(r'^([BR]) (\d+) (\d{3}) (\d+) ([\d.,]+) ([\d.,]+)\s*$', text, re.M):
        size, t = int(size), float(total.replace(',', '.')) - float(first.replace(',', '.'))
        if code not in ('200', '206') or size == 0:
            continue
        mbit = round(size * 8 / 1e6 / max(t, .05), 1)
        if kind == 'B':
            base = mbit
        else:
            out[int(port)] = {'mbit': mbit, 'cut': size < 100_000}
    return base, out


def usual(hist: list) -> float | None:
    vals = [h[1] for h in hist]
    return round(statistics.median(vals), 1) if len(vals) >= NEED else None


def is_slow(mbit: float, norm: float | None) -> bool:
    return mbit < SLOW or bool(norm and mbit < DROP * norm and mbit < DROP_BELOW)


def merge(mem: dict, got: dict[str, list[dict]], now: float) -> tuple[dict, list[str], list[str]]:
    """Замеры нод ({uuid: [{mbit, cut}] со всех чекеров}) → память, кто стал медленным (второй раз подряд), кто ожил.
    Лучший из чекеров — скорость ноды: одному оператору может мешать своё."""
    out, slow, back = {k: v for k, v in mem.items()}, [], []
    for u, xs in got.items():
        if not xs:
            continue
        best = max(xs, key=lambda x: x['mbit'])
        x = dict(out.get(u) or {})
        hist = x.get('h') or []
        # медленные замеры не должны стать «обычными»
        norm = usual([h for h in hist if not h[2]]) if any(not h[2] for h in hist) else None
        bad = is_slow(best['mbit'], norm)
        x['run'] = int(x.get('run') or 0) + 1 if bad else 0
        x.update(h=(hist + [[int(now), best['mbit'], int(bad)]])[-KEEP:], cut=best['cut'], usual=norm, worst=min(y['mbit'] for y in xs))
        if x['run'] >= 2 and not x.get('told'):
            x['told'] = int(now)
            slow.append(u)
        elif not bad and x.get('told'):
            x.pop('told')
            back.append(u)
        out[u] = x
    return out, slow, back


def view(mem: dict) -> dict:
    """Для карточки ноды: {uuid: {mbit, at, usual, slow, cut, hist}}."""
    return {u: {'mbit': x['h'][-1][1], 'at': x['h'][-1][0], 'usual': x.get('usual'), 'slow': bool(x['h'][-1][2]), 'cut': bool(x.get('cut')),
                'hist': [[a, b] for a, b, _ in x['h'][-21:]]} for u, x in mem.items() if x.get('h')}


def text(prof: dict, names: dict, mem: dict, slow: list[str], back: list[str], measured: int) -> str:
    e, out = html.escape, []

    def line(u):
        x = mem[u]
        return f'• <b>{e(names.get(u, ""))}</b> — {x["h"][-1][1]:g} Мбит/с' + (f', обычно {x["usual"]:g}' if x.get('usual') else '') + (', соединение обрывается' if x.get('cut') else '')
    ice = [u for u in slow if mem[u].get('ice')]
    if slow:
        out += [f'🐢 <b>Медленно из России</b> · {e(prof["name"])}', *(line(u) for u in slow[:15]), '']
        out.append('Медленно сразу у большинства нод: похоже, дело в канале или в операторе чекеров, а не в нодах.' if measured >= 3 and len(slow) * 2 > measured else
                   'Ноды открываются, но видео через них будет тормозить. Так уже два замера подряд. Проверьте загрузку сервера; если он свободен, '
                   'ноду могут замедлять по дороге — помогает другой протокол или порт.')
        if ice:
            out += ['', '🧊 До России доходят только первые 14–24 КБ, дальше данные пропадают: ' + ', '.join(e(names.get(u, '')) for u in ice) +
                    '. Режут сеть хостера, протокол и порт не помогут — нужен сервер у другого хостера.']
    if back:
        out += ([''] if out else []) + [f'🐇 <b>Скорость вернулась</b> · {e(prof["name"])}', *(line(u) for u in back[:15])]
    return '\n'.join(out)


class Speed:
    def __init__(self, monitor):
        self.m, self.running, self.at, self.note = monitor, False, 0, ''

    @property
    def store(self):
        return self.m.store

    def load(self, pid: int) -> dict:
        try:
            v = json.loads(self.store.get(f'speed:{pid}') or '{}')
        except ValueError:
            v = {}
        return v if isinstance(v, dict) else {}

    def groups(self) -> list[dict]:
        from . import billing
        from .monitor import settings_of
        stop = billing.paused_profiles(self.store)
        return [p for p in self.store.profiles() if p.get('mon_sub') and p['id'] not in stop and settings_of(p)['mon_speed']]

    def due(self, now: float) -> bool:
        """Пора ли по расписанию. Отмечаем сразу: упал замер — следующий по расписанию, а не по кругу."""
        s = slot(now)
        if not s or self.running or self.store.get('speed:slot') == s or not self.groups():
            return False
        self.store.set('speed:slot', s)
        return True

    def ask(self, cid: int, ports: list[int]) -> tuple[float | None, dict[int, dict]]:
        ch, (path, _, kh) = self.store.checker(cid), self.m.keyfiles()
        r = ck.remote(ch, path, kh)
        _rc, out = r.run(command(ports), 60 + (len(ports) + 1) * (2 * SECONDS + 3))
        return parse(engine.strip_ansi(out).replace('\r', ''))

    async def run(self, only: int | None = None, now: float | None = None) -> None:
        """Замерить все ноды групп (или одной): каждый чекер — свои, чекеры одновременно, ноды на чекере по очереди."""
        import asyncio
        if self.running:
            return
        self.running, now = True, now or time.time()
        try:
            profs = [p for p in self.groups() if only is None or p['id'] == only]
            plan: dict[int, dict[int, tuple[int, str]]] = {}
            names: dict[tuple, str] = {}
            for p in profs:
                for st in self.store.mon_all(f'{p["id"]}:').values():
                    if st.get('kind', 'node') != 'node' or st.get('status') not in (None, 'ok') or st.get('disabled') or not st.get('uuid'):
                        continue
                    names[(p['id'], st['uuid'])] = st.get('name') or ''
                    for cid, port in (st.get('ports') or {}).items():
                        if len(plan.setdefault(int(cid), {})) < MAX_NODES:
                            plan[int(cid)][int(port)] = (p['id'], st['uuid'])
            got: dict[int, dict[str, list]] = {}

            async def one(cid, ports):
                try:
                    base, res = await asyncio.to_thread(self.ask, cid, list(ports))
                except Exception as e:  # noqa: BLE001 — один чекер не ответил, остальные измерят
                    log.info('speed checker %s: %s', cid, e)
                    return
                if base is not None and base < BASE_MIN:
                    log.info('speed checker %s: свой канал %s Мбит/с — замеры не в счёт', cid, base)
                    return
                for port, x in res.items():
                    pid, uuid = ports[port]
                    got.setdefault(pid, {}).setdefault(uuid, []).append(x)
            await asyncio.gather(*[one(c, ps) for c, ps in plan.items() if ps])
            for p in profs:
                mine = got.get(p['id']) or {}
                if not mine:
                    continue
                known = {u for pid, u in names if pid == p['id']}
                mem, slow, back = merge({u: x for u, x in self.load(p['id']).items() if u in known or now - x['h'][-1][0] < 7 * 86400}, mine, now)
                self.store.set(f'speed:{p["id"]}', json.dumps(mem))
                for u in [u for u in slow if mem[u].get('cut')][:5]:   # обрывается сразу — не заморозка ли это сети хостера
                    addr = next((st.get('addr') for st in self.store.mon_all(f'{p["id"]}:').values() if st.get('uuid') == u), '')
                    r = await self.m.cut_node(p, u, addr) if addr else None
                    mem[u]['ice'] = bool(r and r['state'] == 'frozen')
                if slow or back:
                    label = {u: n for (pid, u), n in names.items() if pid == p['id']}
                    await self.m.notify.emit('node.slow', text(p, label, mem, slow, back, len(mine)), p, tg=not p.get('mon_quiet'))
            self.at = int(now)
            self.note = '' if got or not profs else ('чекеры не ответили или их канал слишком слабый' if plan else 'чекеры ещё не нашли нод: подождите пять минут после обновления')
        finally:
            self.running = False
