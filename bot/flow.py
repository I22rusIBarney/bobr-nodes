"""«Характер трафика»: чем был занят клиент — без списка сайтов.

Xray на ноде и так пишет журнал подключений (до 10 МБ внутри контейнера). Служба на ноде раз в 10 секунд читает новые строки,
считает по каждому клиенту итоги за 10 минут и стирает прочитанное. На диске остаются только числа за сутки: сколько подключений и
разных адресов, доля самого частого, TCP или UDP, какие порты. Сами адреса живут в памяти службы до конца десятиминутки — и то
в виде отпечатков со случайной солью."""
from __future__ import annotations

import base64
import json
import re
import shlex

STEP = 600
SERVICE = 'bobr-flow'
PATH = f'/usr/local/lib/{SERVICE}.py'
FIELDS = ('n', 'udp', 'dns', 'web', 'uniq', 'top', 'ip', 'src')

# выполняется на ноде; только стандартная библиотека
SCRIPT = r'''
import calendar, collections, hashlib, json, os, re, subprocess, sys, time
STEP, KEEP, OUT = 600, 86400, '/var/lib/bobr-flow/sum.json'
LOGS = ('/var/log/xray/current', '/var/log/supervisor/xray.out.log')
LINE = re.compile(r'^(\d{4}/\d\d/\d\d \d\d:\d\d:\d\d)\S* from (?:(?:tcp|udp):)?(\S+):\d+ accepted (?:(tcp|udp):)?(\S+):(\d+)\b.*email: (\S+)')
SEEN = re.compile(r' from \S+ (accepted|rejected) |email: ')


def sh(*a):
    return subprocess.run(a, capture_output=True, text=True, timeout=20).stdout.strip()


def log_file():
    pid = sh('docker', 'inspect', '-f', '{{.State.Pid}}', 'remnanode')
    if not pid.isdigit() or pid == '0':
        return ''
    return next((p for p in ('/proc/%s/root%s' % (pid, x) for x in LOGS) if os.path.isfile(p)), '')


def load():
    try:
        with open(OUT) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(d):
    os.makedirs(os.path.dirname(OUT), mode=0o700, exist_ok=True)
    fd = os.open(OUT + '.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        json.dump(d, f, separators=(',', ':'))
    os.replace(OUT + '.new', OUT)


class Count:
    def __init__(self):
        self.n = self.udp = self.dns = self.web = self.ip = 0
        self.dst, self.src = collections.Counter(), set()

    def add(self, net, host, port, src, salt):
        self.n += 1
        if port == 53:
            self.dns += 1
            return
        self.udp += net == 'udp'
        self.web += port in (80, 443, 8080, 8443)
        self.ip += bool(re.match(r'^(\d+\.){3}\d+$|^\[', host))
        k = hashlib.blake2b(host.encode(), key=salt, digest_size=8).digest()
        if k in self.dst or len(self.dst) < 20000:
            self.dst[k] += 1
        if len(self.src) < 200:
            self.src.add(hashlib.blake2b(src.encode(), key=salt, digest_size=8).digest())

    def row(self):
        return [self.n, self.udp, self.dns, self.web, len(self.dst), max(self.dst.values(), default=0), self.ip, len(self.src)]


class Book:
    def __init__(self, done=None):
        self.done, self.live, self.salt = done or {}, {}, {}

    def line(self, s, now):
        """Посчитать строку. Вернуть True, если её можно оставить в журнале: в ней нет клиента."""
        m = LINE.match(s)
        if not m:
            return not SEEN.search(s)
        at = calendar.timegm(time.strptime(m.group(1), '%Y/%m/%d %H:%M:%S'))
        if not now - KEEP < at <= now + 60:
            at = now
        if not m.group(4).endswith('mux.cool'):
            t = int(at) // STEP * STEP
            self.live.setdefault(t, {}).setdefault(m.group(6), Count()).add(m.group(3) or 'tcp', m.group(4), int(m.group(5)), m.group(2), self.salt.setdefault(t, os.urandom(16)))
        return False

    def dump(self, now):
        for t, us in list(self.live.items()):
            old = self.done.setdefault(str(t), {})
            for u, c in us.items():
                if u not in old or old[u][0] <= c.n:       # службу перезапускали посреди десятиминутки — оставляем большее
                    old[u] = c.row()
            if t + STEP + 60 < now:
                del self.live[t], self.salt[t]         # десятиминутка кончилась: отпечатки адресов и соль забываем
        for t in [t for t in self.done if int(t) < now - KEEP]:
            del self.done[t]
        return self.done


def eat(path, pos, book, now, wipe):
    """Прочитать новое; wipe — стереть прочитанное, оставив строки без клиентов (ошибки Xray)."""
    with open(path, 'r+b') as f:
        size = f.seek(0, 2)
        f.seek(0 if wipe or pos > size else pos)
        start = f.tell()
        data = f.read()
        cut = data.rfind(b'\n') + 1
        keep, at = [], start
        for raw in data[:cut].splitlines(True):
            fresh = at >= pos or pos > size
            at += len(raw)
            s = raw.replace(b'\0', b'').decode('utf-8', 'replace')
            if (book.line(s, now) if fresh else not SEEN.search(s)):
                keep.append(raw.replace(b'\0', b''))
        if not wipe:
            return start + cut
        f.truncate(0)
    tail = b''.join(keep)[-200000:] + data[cut:]
    if tail:
        with open(path, 'ab') as f:
            f.write(tail)
    return len(tail) - len(data[cut:])


def serve():
    book, path, pos, wiped, saved = Book(load()), '', 0, 0, 0
    while True:
        now = time.time()
        try:
            if not path or not os.path.isfile(path):
                path, pos, wiped = log_file(), 0, 0
            if path:
                w = now - wiped >= 30
                pos = eat(path, pos, book, now, w)
                wiped = now if w else wiped
            if now - saved >= 60:
                save(book.dump(now))
                saved = now
        except Exception as e:
            print(type(e).__name__, flush=True)
            path = ''
        time.sleep(10)


def why_not():
    """Почему считать не выйдет, или ''. Из настроек Xray смотрим только раздел log."""
    if not log_file():
        return 'no_log'
    try:
        lg = json.loads(sh('docker', 'exec', 'remnanode', 'cli', '-D')).get('log')
    except Exception:
        return ''                                      # старая нода не умеет показать настройки — узнаем по делу
    return 'off' if not isinstance(lg, dict) or lg.get('loglevel') == 'none' or lg.get('access') == 'none' else ''


if __name__ == '__main__':
    if sys.argv[1:2] == ['--why']:
        print('FLOW_WHY ' + json.dumps({'why': why_not()}))
    elif sys.argv[1:2] == ['--show']:
        ids, d = set(sys.argv[2].split(',')), load()
        print('FLOW ' + json.dumps({'rows': [[int(t), us[u]] for t, us in sorted(d.items()) for u in us if u in ids],
                                    'since': min(map(int, d), default=0), 'on': sh('systemctl', 'is-active', 'bobr-flow') == 'active'}, separators=(',', ':')))
    else:
        serve()
'''

UNIT = f'''[Unit]
Description=Bobr Nodes: traffic character without addresses
After=docker.service
[Service]
ExecStart=/usr/bin/python3 -I {PATH}
Restart=always
RestartSec=20
Nice=10
MemoryMax=200M
CPUQuota=30%
[Install]
WantedBy=multi-user.target
'''

WHY = {'no_log': 'не нашёл на ноде журнал Xray: контейнер remnanode не запущен или версия ноды слишком старая',
       'off': 'в профиле ноды журнал Xray выключен. Чтобы считать, в панели Remnawave в разделе log профиля поставьте "loglevel": "warning" и уберите "access": "none" — Xray при этом перезапустится'}


def _file(path: str, text: str) -> str:
    return f'echo {base64.b64encode(text.encode()).decode()} | base64 -d > {path}'


def install_cmd() -> str:
    return (f'[ -x /usr/bin/python3 ] || {{ echo FLOW_NOPY; exit 0; }}; {_file(PATH, SCRIPT)}; W=$(/usr/bin/python3 -I {PATH} --why); echo "$W"; '
            f'case "$W" in *\'"why": ""\'*) ;; *) rm -f {PATH}; exit 0;; esac; '
            f'{_file(f"/etc/systemd/system/{SERVICE}.service", UNIT)}; systemctl daemon-reload; systemctl enable {SERVICE} >/dev/null 2>&1; '
            f'systemctl restart {SERVICE}; sleep 4; systemctl is-active --quiet {SERVICE} && echo FLOW_OK')


def remove_cmd() -> str:
    return (f'systemctl disable --now {SERVICE} >/dev/null 2>&1; rm -rf /etc/systemd/system/{SERVICE}.service {PATH} /var/lib/{SERVICE}; '
            f'systemctl daemon-reload; echo FLOW_GONE')


def show_cmd(ids) -> str:
    good = ','.join(sorted(i for i in map(str, ids) if re.fullmatch(r'[\w.@+-]{1,64}', i)))
    return f'[ -f {PATH} ] && /usr/bin/python3 -I {PATH} --show {shlex.quote(good)} || echo FLOW_NONE'


def installed(out: str) -> str:
    """'' — служба работает, иначе почему нет."""
    if 'FLOW_OK' in out:
        return ''
    if 'FLOW_NOPY' in out:
        return 'на сервере нет Python 3 — поставьте пакет python3'
    m = re.search(r'FLOW_WHY (\{.*\})', out)
    try:
        return WHY.get(json.loads(m.group(1))['why']) or 'служба не запустилась'
    except (AttributeError, ValueError, KeyError):
        return 'служба не запустилась'


def parse(out: str) -> dict | None:
    m = re.search(r'^FLOW (\{.*\})$', out, re.M)
    try:
        d = json.loads(m.group(1))
        return {'since': int(d['since']), 'on': bool(d['on']), 'rows': [{'t': int(t), **dict(zip(FIELDS, map(int, r)))} for t, r in d['rows']]}
    except (AttributeError, ValueError, KeyError, TypeError):
        return None


def merge(parts: list[dict]) -> list[dict]:
    """Десятиминутки с нескольких нод: числа складываем, самый частый адрес — наибольший."""
    by: dict[int, dict] = {}
    for p in parts:
        for r in p['rows']:
            x = by.setdefault(r['t'], {'t': r['t'], **dict.fromkeys(FIELDS, 0)})
            for f in FIELDS:
                x[f] = max(x[f], r[f]) if f in ('top', 'src') else x[f] + r[f]
    return [by[t] for t in sorted(by)]


KINDS = {'torrent': 'Похоже на торрент', 'loop': 'Похоже, приложение зациклилось', 'many': 'Похоже на много людей сразу', 'load': 'Мало подключений', 'usual': 'Обычное использование'}


def kind_of(r: dict) -> str:
    n = r['n'] - r['dns']
    if n >= 150 and r['uniq'] >= 80 and r['ip'] >= .7 * n and r['web'] <= .5 * n:
        return 'torrent'
    if n >= 300 and r['top'] >= .6 * n:
        return 'loop'
    if r['uniq'] >= 400:
        return 'many'
    return 'load' if n < 60 else 'usual'


SAY = {'torrent': 'сотни разных компьютеров по IP и необычные порты: так работает торрент',
       'loop': 'подряд сотни подключений к одному и тому же адресу: так ведёт себя зависшее приложение или загрузка, которая всё время обрывается',
       'many': 'за десять минут сотни разных адресов: так бывает, когда подпиской пользуется много людей сразу',
       'load': 'подключений мало: если трафика при этом много, это одна-две большие загрузки',
       'usual': 'ничего особенного: обычные сайты и приложения'}


def story(rows: list[dict], steps=()) -> dict | None:
    """Вывод словами: что было в самый тяжёлый промежуток и чего за сутки было больше всего. steps — расход между проверками (usage.steps)."""
    if not rows:
        return None
    ks = [(r, kind_of(r)) for r in rows]
    odd = {k: [r for r, x in ks if x == k] for k in ('torrent', 'loop', 'many')}
    top = max((s for s in steps if s.get('bytes')), key=lambda s: s['bytes'], default=None)
    peak = None
    if top and top['bytes'] >= 5 * 2**30:
        mine = [(r, k) for r, k in ks if r['t'] < top['to'] and r['t'] + STEP > top['from']]
        if mine:
            k = next((k for k in ('torrent', 'loop', 'many') if any(x == k for _, x in mine)), 'load' if all(x == 'load' for _, x in mine) else 'usual')
            peak = {'from': top['from'], 'to': top['to'], 'bytes': top['bytes'], 'kind': k, 'text': SAY[k]}
    k = max(odd, key=lambda k: len(odd[k]))
    if len(odd[k]) < 2 and not (peak and peak['kind'] in odd):       # одна странная десятиминутка — ещё не вывод
        k = 'usual'
    elif peak and peak['kind'] in odd:
        k = peak['kind']
    return {'kind': k, 'tone': 'ok' if k == 'usual' else 'warn', 'title': KINDS[k], 'text': SAY[k][0].upper() + SAY[k][1:] + '.', 'times': len(odd.get(k, ())), 'peak': peak}
