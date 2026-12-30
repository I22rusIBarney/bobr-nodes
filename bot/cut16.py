"""Проверка на «заморозку после 16 КБ»: сервер открывается и отвечает на пинг, а данные из России доходят только первые
14–24 КБ, дальше пакеты пропадают молча. Приложение пишет «подключено», сайты не грузятся.

На сервере на полторы минуты поднимаем раздачу случайных 100 КБ по секретному пути на случайном порту — без VPN, маскировки
и TLS, поэтому протокол и настройки ноды тут ни при чём. Файл качает бот (из-за рубежа — убедиться, что раздача работает),
потом чекеры из России. Дошло всё у бота и застряло у чекеров — режут сеть хостера.
"""
from __future__ import annotations

import base64
import logging
import re
import secrets
import time

log = logging.getLogger(__name__)

SIZE = 102_400
LIVE = 100               # столько секунд живёт раздача
WAIT = 15                # столько ждёт чекер
FROZEN_MAX = 65_000      # застряло раньше — заморозка; дальше — просто медленно

SERVER = r'''
import http.server, os, socketserver, subprocess, sys, threading, time
port, path, live = int(sys.argv[1]), "/" + sys.argv[2], int(sys.argv[3])
data = os.urandom(%d)
class H(http.server.BaseHTTPRequestHandler):
    timeout = 30
    def do_GET(s):
        if s.path != path: s.send_error(404); return
        s.send_response(200); s.send_header("Content-Length", str(len(data))); s.end_headers(); s.wfile.write(data)
    def log_message(s, *a): pass
class S(socketserver.ThreadingMixIn, http.server.HTTPServer): daemon_threads = True
rule = ["-p", "tcp", "--dport", str(port), "-m", "comment", "--comment", "bnodes-cut", "-j", "ACCEPT"]
def fw(op):
    try: subprocess.run(["iptables", "-w", "5", op, "INPUT", *rule], stdout=-3, stderr=-3, timeout=10)
    except Exception: pass
srv = S(("0.0.0.0", port), H)
if os.fork(): os._exit(0)
os.setsid()
n = os.open(os.devnull, os.O_RDWR)
for i in (0, 1, 2): os.dup2(n, i)
fw("-I")
threading.Timer(live, srv.shutdown).start()
try: srv.serve_forever()
finally: fw("-D")
''' % SIZE


def start_cmd(port: int, path: str) -> str:
    b = base64.b64encode(SERVER.encode()).decode()
    return ('command -v python3 >/dev/null || { echo CUT_NOPY; exit 0; }; '
            f'echo {b} | base64 -d > /tmp/.bnodes-cut.py && python3 -I /tmp/.bnodes-cut.py {int(port)} {path} {LIVE} && echo CUT_UP; rm -f /tmp/.bnodes-cut.py')


def get_cmd(url: str) -> str:
    c = f"curl -s -o /dev/null -m {WAIT} -w 'CUT %{{http_code}} %{{size_download}} %{{time_total}}' {url}"
    return f'if command -v curl >/dev/null; then {c}; else docker exec bnodes-checker {c}; fi; true'


def verdict(out: str) -> dict | None:
    """Ответ одного чекера: {kb, state}: ok — дошло всё, frozen — застряло в начале, none — не открылось вовсе; None — ответа нет."""
    m = re.search(r'CUT (\d{3}) (\d+) ([\d.,]+)', out or '')
    if not m:
        return None
    size, t = int(m[2]), float(m[3].replace(',', '.'))
    if size >= SIZE:
        return {'kb': SIZE // 1024, 'state': 'ok'}
    if m[1] != '200':
        return {'kb': 0, 'state': 'none'}
    return {'kb': round(size / 1024), 'state': 'frozen' if size < FROZEN_MAX and t >= WAIT - 1 else 'slow'}


def check(run, ip: str, checkers: list, fetch, sleep=time.sleep, why: list | None = None) -> dict | None:
    """run — команда на сервере; checkers — [(имя, команда на чекере)]; fetch(url) → сколько байт дошло до самого бота.
    {'state': frozen|part|ok, 'kb', 'bad': [имена], 'good': [имена]} или None — проверить не вышло."""
    if not re.fullmatch(r'\d{1,3}(\.\d{1,3}){3}', ip) or not checkers:
        return None
    why = why if why is not None else []
    port, path = 20000 + secrets.randbelow(30000), secrets.token_hex(12)
    up = run(start_cmd(port, path), 60)
    if 'CUT_UP' not in up:
        why.append('на сервере нет Python — проверочную раздачу не запустить' if 'CUT_NOPY' in up else 'проверочная раздача на сервере не запустилась')
        return None
    sleep(1)
    url = f'http://{ip}:{port}/{path}'
    if fetch(url) != SIZE:       # закрыто файрволом хостера или раздача не поднялась — вывода нет
        why.append('хостер закрывает лишние порты: проверочный порт не открылся даже из-за рубежа')
        return None
    end, res = time.monotonic() + LIVE - 25, {}
    for name, ask in checkers:
        for _ in range(2):       # заморозку подтверждаем вторым разом: мог моргнуть канал
            if time.monotonic() > end:
                break
            try:
                v = verdict(ask(get_cmd(url), WAIT + 25))
            except Exception as e:  # noqa: BLE001 — один чекер не ответил, спросим другого
                log.info('cut16 %s: %s', name, e)
                break
            if v:
                res[name] = v
            if not v or v['state'] == 'ok':
                break
    bad = [n for n, v in res.items() if v['state'] == 'frozen']
    good = [n for n, v in res.items() if v['state'] in ('ok', 'slow')]
    if not bad and not good:
        if not res:
            why.append('чекеры в России не ответили')
            return None
        # из-за рубежа раздача открылась, а из России не открылся ни один адрес: закрыт весь IP
        return {'state': 'closed', 'kb': 0, 'bad': sorted(res), 'good': [], 'at': int(time.time())}
    return {'state': 'frozen' if bad and not good else 'part' if bad else 'ok', 'kb': max((res[n]['kb'] for n in bad), default=0), 'bad': bad, 'good': good, 'at': int(time.time())}


def fetch(url: str) -> int:
    import httpx
    try:
        with httpx.Client(timeout=15, trust_env=False) as c:
            return len(c.get(url).content)
    except httpx.HTTPError:
        return 0


def words(r: dict) -> str:
    if r['state'] == 'ok':
        return 'Данные из России доходят целиком: заморозки нет.'
    if r['state'] == 'closed':
        return 'Сервер работает, но из России его адрес закрыт целиком: не открылся даже новый порт без VPN. Поможет смена IP, а до неё — вход через CDN.'
    if r['state'] == 'part':
        return f'Часть операторов замораживает соединение после {r["kb"]} КБ: {", ".join(r["bad"])}. У остальных всё доходит: {", ".join(r["good"])}.'
    return f'Из России доходят только первые {r["kb"]} КБ, дальше тишина. Режут сеть хостера, а не протокол: маскировка и другой порт не помогут, нужен сервер у другого хостера.'
