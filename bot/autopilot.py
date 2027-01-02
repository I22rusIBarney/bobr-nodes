"""Автопилот: то, что бот делает сам по расписанию.

- автообновление нод группы: в выбранный час (каждый день или раз в неделю) — по одной ноде, с проверкой и откатом;
  после первого отката очередь останавливается (скорее всего, версия не подходит к панели); итог — одним сообщением;
- нагрузка нод: раз в 15 минут по SSH — процессор, память, диск, трафик; держится высокой ~45 минут — сообщение
  с советом (тариф помощнее или ещё одна нода в той же стране), спала — сообщение;
- аренда: раз в 6 часов — срок серверов группы в Bobr Cloud и баланс; кончается через 3 дня без автопродления или
  денег не хватит — сообщение; по настройке группы бот сам включает автопродление серверам;
- утренняя сводка: в выбранный час каждому, кто её включил, — по его группам.

Время — по часовому поясу человека, который настраивал (браузер сообщает смещение).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import html
import json
import logging
import re
import secrets
import time

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from . import cards, engine, memcause, online, plugins, services as svc, sshaccess, upgrade as up
from .bcloud import BcloudError
from .notify import Notifier
from .pcache import CACHE
from .runner import bcloud_from, buyer_of
from .store import ACTIVE, Store

log = logging.getLogger(__name__)

LOAD_EVERY = 15 * 60
PANEL_EVERY = 3 * 60         # нагрузка из панели (Remnawave 2.2+ отдаёт её сама) — без SSH и чаще
RENT_EVERY = 6 * 3600
DEAD_DAYS = 7                 # нода без связи дольше — в отчёт об уборке
CLEAN_GRACE = 6 * 3600       # свежую покупку не считаем лишней: установка могла ещё идти
CLEAN_REMIND = 7 * 86400     # тот же список — напоминаем раз в неделю
CLEAN_CONFIRM = 24 * 3600    # ноды на сервере не видно столько подряд — тогда он «лишний» (сбой панели/DNS не в счёт)
NODE_DOWN = 5 * 60            # нода без связи с панелью дольше — пишем
PANEL_DOWN = 5 * 60           # панель молчит дольше — пишем
PRESET_EVERY = 24 * 3600     # списки сканеров в фильтре входящих (плагин ноды)
HIGH = {'cpu': 85, 'mem': 90, 'disk': 90}
HIGH_CYCLES = 3              # подряд высоких замеров до сообщения (~45 минут)
REALERT = 12 * 3600
RENT_DAYS = 3
LUX_FIX_EVERY = 6 * 3600     # сам перезапускает сервер LuxHost не чаще
SCALE_COOLDOWN = 24 * 3600   # одна докупка на перегруженную ноду в сутки
SCALE_SETTLE = 3 * 86400     # новой ноде в той же стране столько даём забрать людей: подписки в приложениях обновляются не сразу
SCALE_NO = 7 * 86400         # ответили «не нужно» — столько не предлагаем докупить рядом с этой нодой
FILL_WARN, FILL_OK = 0.9, 0.75  # онлайн от 90% предела — «заполняется»; ниже 75% — «снова свободно»
FILL_CYCLES = 5              # подряд замеров из панели (~15 минут), чтобы не дёргаться от пиков
WEEKDAYS = ['пн', 'вт', 'ср', 'чт', 'пт', 'сб', 'вс']
MARK = 'BNODES_LOAD'

LOAD_CMD = (f': {MARK}; a=$(head -1 /proc/stat); sleep 1; b=$(head -1 /proc/stat); echo "CPU1 $a"; echo "CPU2 $b"; '
            "free -b | awk '/^Mem:/{print \"MEM\",$2,$7}'; df -P / | awk 'NR==2{print \"DISK\",$5,$2,$4}'; "
            "awk 'NR>2{gsub(\":\",\" \"); print \"NET\",$1,$2,$10}' /proc/net/dev; echo \"NPROC $(nproc)\"; " + memcause.CMD)


async def port_open(ip: str, port: int, wait: float = 6) -> bool:
    """Отвечает ли порт сервера с машины бота (две попытки)."""
    for _ in range(2):
        try:
            _, w = await asyncio.wait_for(asyncio.open_connection(ip, port), wait)
            w.close()
            return True
        except (OSError, asyncio.TimeoutError):
            pass
    return False


# ───────── настройки ─────────
def auto_cfg(prof: dict) -> dict:
    a = prof.get('auto') or {}
    return {'update': bool(a.get('update')), 'hour': int(a.get('hour', 4)), 'weekday': a.get('weekday'),
            'tz': int(a.get('tz', 0)), 'load': a.get('load', True) is not False, 'renew': a.get('renew'),
            # прогноз баланса: предупредить, если денег хватит меньше чем на столько дней (0 — не предупреждать)
            'bal_days': int(a.get('bal_days', 7)),
            # автомасштабирование: off | ask | auto, сколько нод бот может держать докупленными сам,
            # и сколько рублей должно остаться на балансе после покупки
            # «докупить сам» больше не покупает без подтверждения — это то же, что «спросить»
            'scale': 'ask' if a.get('scale') == 'auto' else a.get('scale') if a.get('scale') in ('off', 'ask') else 'off',
            'scale_max': int(a.get('scale_max', 2)), 'scale_floor': int(a.get('scale_floor', 500)),
            # заполнение по онлайну: сколько пользователей одновременно нода тянет (0 — не следить)
            'online_max': int(a.get('online_max', 0)),
            # писать, если онлайн группы отличается от обычного на столько процентов (0 — не следить)
            'online_dev': online.sens({'auto': a}),
            # LuxHost: перезапустить сам, если сервер не отвечает, и включить, если выключен
            'lux_restart': bool(a.get('lux_restart')),
            # перезапускать Xray, когда он занял всю память: ночью или сразу, если она вот-вот кончится
            'mem_restart': bool(a.get('mem_restart')),
            # пакеты самих серверов: раз в неделю, по одному; перезагрузка под новое ядро — отдельным разрешением
            'os': bool(a.get('os')), 'os_day': int(a.get('os_day', 1)), 'os_hour': int(a.get('os_hour', 4)), 'os_reboot': bool(a.get('os_reboot')),
            # SSH на нодах — только для бота; ssh_ips — кого ещё пускать
            'ssh_lock': bool(a.get('ssh_lock')), 'ssh_ips': list(a.get('ssh_ips') or [])}


def clean_auto(raw: dict, cur: dict) -> dict:
    a = auto_cfg(cur)
    if 'update' in raw:
        a['update'] = bool(raw['update'])
    if 'hour' in raw:
        h = raw['hour']
        if not isinstance(h, int) or isinstance(h, bool) or not 0 <= h <= 23:
            raise ValueError('Час: от 0 до 23')
        a['hour'] = h
    if 'weekday' in raw:
        w = raw['weekday']
        if w is not None and (not isinstance(w, int) or isinstance(w, bool) or not 0 <= w <= 6):
            raise ValueError('День недели: 0 (пн) … 6 (вс) или каждый день')
        a['weekday'] = w
    if 'tz' in raw:
        a['tz'] = tz_of(raw['tz'])
    if 'load' in raw:
        a['load'] = bool(raw['load'])
    for k in ('os', 'os_reboot', 'ssh_lock'):
        if k in raw:
            a[k] = bool(raw[k])
    if 'ssh_ips' in raw:
        from .sshlock import clean_ips
        a['ssh_ips'] = clean_ips(raw['ssh_ips'])
    if 'mem_restart' in raw:
        a['mem_restart'] = bool(raw['mem_restart'])
    if 'lux_restart' in raw:
        a['lux_restart'] = bool(raw['lux_restart'])
    if 'renew' in raw:
        a['renew'] = None if raw['renew'] is None else bool(raw['renew'])
    for k, lo, hi, what in (('bal_days', 0, 60, 'Предупреждать за: 0–60 дней'), ('scale_max', 1, 20, 'Лимит нод: от 1 до 20'),
                            ('scale_floor', 0, 1_000_000, 'Порог баланса: от 0 ₽'),
                            ('os_day', 0, 6, 'День недели: 0 (пн) … 6 (вс)'), ('os_hour', 0, 23, 'Час: от 0 до 23'),
                            ('online_max', 0, 100_000, 'Онлайн на ноду: от 0 до 100 000')):
        if k in raw:
            v = raw[k]
            if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
                raise ValueError(what)
            a[k] = v
    if 'online_dev' in raw:
        if isinstance(raw['online_dev'], bool) or raw['online_dev'] not in online.SENS:
            raise ValueError('Отклонение онлайна: не следить, 25, 35 или 50%')
        a['online_dev'] = raw['online_dev']
    if 'scale' in raw:
        if raw['scale'] not in ('off', 'ask', 'auto'):
            raise ValueError('Автомасштабирование: выкл. или предлагать докупить')
        a['scale'] = 'ask' if raw['scale'] == 'auto' else raw['scale']
    return a


def tz_of(v) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or not -14 * 60 <= v <= 14 * 60:
        raise ValueError('Часовой пояс: смещение в минутах')
    return v


def about(prof: dict, name: str, line: str, new: bool = False, end: bool = False) -> dict:
    """О какой ноде сообщение — чтобы события одной аварии собрались вместе (см. duty)."""
    return {'key': f'{prof["id"]}:{name}', 'name': name, 'group': prof.get('name', ''), 'line': line, 'src': 'panel', 'new': new, 'end': end}


def summary_cfg(store: Store, uid: int) -> dict:
    try:
        s = json.loads(store.get(f'summary:{uid}') or '{}')
    except ValueError:
        s = {}
    return {'on': bool(s.get('on')), 'hour': int(s.get('hour', 9)), 'tz': int(s.get('tz', 0))}


def local_now(tz: int, now: float | None = None) -> dt.datetime:
    return dt.datetime.fromtimestamp(now if now is not None else time.time(), dt.timezone.utc) + dt.timedelta(minutes=tz)


def due(hour: int, tz: int, last_date: str, weekday=None, now: float | None = None) -> str | None:
    """Пора ли запускать: местный час наступил, сегодня ещё не запускали, и день недели подходит. Вернёт дату."""
    t = local_now(tz, now)
    if t.hour != hour or (weekday is not None and t.weekday() != weekday):
        return None
    d = t.strftime('%Y-%m-%d')
    return None if d == last_date else d


# ───────── нагрузка ─────────
def parse_load(out: str, prev: dict | None, now: float) -> dict:
    cpu1 = re.search(r'CPU1 cpu\s+([\d\s]+)', out)
    cpu2 = re.search(r'CPU2 cpu\s+([\d\s]+)', out)
    res: dict = {'at': now}
    if cpu1 and cpu2:
        a, b = [list(map(int, m.group(1).split())) for m in (cpu1, cpu2)]
        tot = sum(b) - sum(a)
        idle = (b[3] + (b[4] if len(b) > 4 else 0)) - (a[3] + (a[4] if len(a) > 4 else 0))
        res['cpu'] = round(100 * (1 - idle / tot)) if tot > 0 else 0
    m = re.search(r'MEM (\d+) (\d+)', out)
    if m and int(m.group(1)):
        res['mem'] = round(100 * (1 - int(m.group(2)) / int(m.group(1))))
        res['mem_total'] = int(m.group(1))
    m = re.search(r'DISK (\d+)%(?: (\d+) (\d+))?', out)
    if m:
        res['disk'] = int(m.group(1))
        if m.group(2):
            res['disk_total'], res['disk_free'] = int(m.group(2)) * 1024, int(m.group(3)) * 1024
    rx = tx = 0
    for name, r, t in re.findall(r'NET (\S+) (\d+) (\d+)', out):
        if name != 'lo' and not name.startswith(('docker', 'veth', 'br-')):
            rx, tx = rx + int(r), tx + int(t)
    res['rx_total'], res['tx_total'] = rx, tx
    if prev and prev.get('at') and now > prev['at'] and rx >= prev.get('rx_total', 0) and tx >= prev.get('tx_total', 0):
        secs = now - prev['at']
        res['rx'] = round((rx - prev['rx_total']) * 8 / secs / 1e6, 1)
        res['tx'] = round((tx - prev['tx_total']) * 8 / secs / 1e6, 1)
    res.update(memcause.parse(out, res.get('mem_total'), res.get('mem')))      # кто держит память
    m = re.search(r'NPROC (\d+)', out)
    if m:
        res['cores'] = int(m.group(1))
    return res


HIST_KEEP = 24 * 3600


def load_hist(prev: list | None, s: dict, now: float, keep: int = 200) -> list[dict]:
    """История замеров ноды за сутки для графика: процессор, память, трафик."""
    pts = [x for x in (prev or []) if isinstance(x, dict) and x.get('t', 0) > now - HIST_KEEP]
    pt = {'t': int(now), **{k: s.get(k) for k in ('cpu', 'mem', 'rx', 'tx')}}
    if s.get('online') is not None:
        pt['online'] = s['online']
    pts.append(pt)
    return pts[-keep:]


DROP_DAYS = 7                 # с чем сравниваем онлайн: те же часы за столько прошлых дней
DROP_MIN = 10                 # обычный онлайн меньше — случайные колебания, не смотрим
DROP_FOR = 45 * 60            # сколько онлайн должен держаться низким
DROP_TO, DROP_BACK = 0.35, 0.6   # упал до такой доли обычного / восстановился


def online_hours(prev: list | None, online: int, now: float) -> list[list]:
    """Онлайн по часам: [[номер часа, сумма, замеров], …] за DROP_DAYS дней и сегодня."""
    h = int(now // 3600)
    out = [list(x) for x in prev or [] if isinstance(x, list) and len(x) == 3 and x[0] >= h - 24 * (DROP_DAYS + 1)]
    if out and out[-1][0] == h:
        out[-1][1] += online
        out[-1][2] += 1
    else:
        out.append([h, online, 1])
    return out


def usual_online(hours: list, now: float) -> float | None:
    """Обычный онлайн в это время суток — середина по прошлым дням. Меньше двух дней данных — None."""
    h, got = int(now // 3600), {x[0]: x[1] / x[2] for x in hours if x[2]}
    vals = sorted(got[h - 24 * d] for d in range(1, DROP_DAYS + 1) if h - 24 * d in got)
    if len(vals) < 2:
        return None
    m = len(vals) // 2
    return vals[m] if len(vals) % 2 else (vals[m - 1] + vals[m]) / 2


def panel_sample(n: dict) -> dict | None:
    """Нагрузка ноды из ответа панели: system.stats (память, средняя загрузка, трафик интерфейса).
    Процессор — средняя загрузка за минуту на ядро, в процентах (точнее панель не отдаёт). Нет данных — None."""
    sysd = n.get('system') if isinstance(n.get('system'), dict) else {}
    info, st = sysd.get('info') or {}, sysd.get('stats') or {}
    out: dict = {}
    if isinstance(n.get('usersOnline'), int):
        out['online'] = n['usersOnline']
    if not st:
        return out or None
    la, cpus = st.get('loadAvg') or [], info.get('cpus') or 0
    if la and isinstance(la[0], (int, float)) and cpus:
        out['cpu'] = min(100, round(100 * la[0] / cpus))
    used, free = st.get('memoryUsed'), st.get('memoryFree')
    total = info.get('memoryTotal') or ((used or 0) + (free or 0))
    if isinstance(used, (int, float)) and total:
        out['mem'], out['mem_total'] = min(100, round(100 * used / total)), int(total)
    iface = st.get('interface') or {}
    if isinstance(iface.get('rxBytesPerSec'), (int, float)):
        out['rx'] = round(iface['rxBytesPerSec'] * 8 / 1e6, 1)
        out['tx'] = round((iface.get('txBytesPerSec') or 0) * 8 / 1e6, 1)
    if cpus:
        out['cores'] = cpus
    if isinstance(n.get('xrayUptime'), (int, float)) and n['xrayUptime'] > 0:
        out['xray_up'] = int(n['xrayUptime'])
    return out or None


def hot(sample: dict) -> list[str]:
    """Что упирается: ['cpu', 'mem', 'disk']."""
    return [k for k, lim in HIGH.items() if (sample.get(k) or 0) >= lim]


def iso_ts(v) -> float:
    try:
        return dt.datetime.fromisoformat(str(v).replace('Z', '+00:00')).timestamp()
    except ValueError:
        return 0.0


def load_text(s: dict) -> str:
    parts = []
    if s.get('cpu') is not None:
        parts.append(f'процессор {s["cpu"]}%')
    if s.get('mem') is not None:
        parts.append(f'память {s["mem"]}%')
    if s.get('disk') is not None:
        parts.append(f'диск {s["disk"]}%')
    if s.get('rx') is not None:
        parts.append(f'трафик ↓{s["rx"]:g} ↑{s["tx"]:g} Мбит/с')
    return ', '.join(parts)


LOAD_HEAD = {'cpu': 'Процессор загружен', 'mem': 'Память занята', 'disk': 'Диск заполнен'}
LOAD_SHORT = {'cpu': 'CPU', 'mem': 'память', 'disk': 'диск'}
ADVICE = {'cpu': 'не хватает процессора', 'mem': 'не хватает памяти', 'disk': 'кончается место на диске'}


def forecast(servers: list[dict], balance_kop: int, horizon: int = 120) -> dict:
    """На сколько хватит баланса: продления по датам (раз в 30 дней) всех серверов с автопродлением,
    пока очередное продление не окажется дороже остатка. days — через сколько дней не хватит (None — хватит
    на horizon дней), need_kop — сколько нужно на то продление, server — какой сервер не продлится первым."""
    monthly = sum(x['price_kop'] for x in servers if x.get('auto_renew') is not False)
    events = []
    for x in servers:
        if x.get('auto_renew') is False or x.get('days_left') is None or not x.get('price_kop'):
            continue
        d = max(0.0, float(x['days_left']))
        while d <= horizon:
            events.append((d, int(x['price_kop']), x.get('domain') or x.get('name') or ''))
            d += max(1, x.get('every') or 30)
    bal = int(balance_kop)
    for d, price, name in sorted(events):
        if bal < price:
            return {'days': int(d), 'need_kop': price - bal, 'server': name, 'monthly_kop': monthly, 'balance_kop': int(balance_kop)}
        bal -= price
    return {'days': None, 'need_kop': 0, 'server': '', 'monthly_kop': monthly, 'balance_kop': int(balance_kop)}


PERIOD = {'day': 1, 'week': 7, 'month': 30, 'year': 365}


def account_forecast(servers: list[dict], bal: dict) -> dict:
    """Прогноз по аккаунту хостера целиком — вместе с серверами без нод: деньги у них общие. servers — luxhost.view.
    topup — сколько положить, чтобы хватило на продления ближайших 30 дней. Серверы в другой валюте или с почасовой
    оплатой посчитать нельзя: их число — в skipped. Давно просроченные (больше недели) уже не продлятся."""
    from .luxhost import money
    mine, skipped, manual = [], 0, 0
    for x in servers:
        n, _, unit = str(x.get('period') or '1 month').partition(' ')
        if x['days_left'] is None or x['days_left'] < -7:
            continue
        if not x['auto_renew']:
            manual += 1
        elif not x['price'] or unit not in PERIOD or not n.isdigit() or bal['currency'] and x['currency'] and x['currency'] != bal['currency']:
            skipped += 1
        else:
            mine.append({'price_kop': x['price'], 'days_left': x['days_left'], 'auto_renew': True, 'every': max(1, int(n)) * PERIOD[unit],
                         'name': x.get('name') or x.get('ip') or '', 'id': x['id']})
    f = forecast(mine, bal['minor'])
    month = 0
    for x in mine:
        d = max(0.0, x['days_left'])
        while d <= 30:
            month += x['price_kop']
            d += x['every']
    cur, topup = bal['currency'] or next((x['currency'] for x in servers if x['currency']), ''), max(0, month - bal['minor'])
    return {'days': f['days'], 'server': f['server'], 'ids': [x['id'] for x in mine if x['name'] == f['server']] if f['server'] else [],
            'short_text': money(f['need_kop'], cur) if f['need_kop'] else '', 'month': month, 'month_text': money(month, cur),
            'topup': topup, 'topup_text': money(topup, cur) if topup else '', 'renewing': len(mine), 'manual': manual, 'skipped': skipped}


MONTHS = ('января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря')


def brief_text(d: dict) -> tuple[str, str]:
    """Короткая сводка: главная авария, онлайн, связь. Второе — нода, о которой речь (для кнопки)."""
    e, gs = html.escape, d['groups']
    bad: list[tuple[str, str, str]] = []      # (строка, что с ней, нода)
    for g in gs:
        if g.get('err'):
            bad.append((f'🔌 Панель <b>{e(g["name"])}</b>', 'Не отвечает — что с её нодами, не знаю.', ''))
    for g in gs:
        down = {x['ref'] for x in g.get('down') or []}
        bad += [(f'🔴 <b>{e(x["name"])}</b> · {e(g["name"])}', 'Нет связи с панелью.', x['ref']) for x in g.get('down') or []]
        bad += [(f'🔴 <b>{e(x["name"])}</b> · {e(g["name"])}', 'Недоступна из России' + (', чиню.' if x['fix'] else '.'), x['ref']) for x in g.get('ru') or [] if x['ref'] not in down]
    out = [f'{"😱" if bad else "☕"} <b>Сводка · {d["date"].day} {MONTHS[d["date"].month - 1]}</b>']
    out += [f'{a}\n{b}' for a, b, _ in bad[:2]]
    if len(bad) > 2:
        out.append(f'И ещё {len(bad) - 2} — кнопка «За сутки».')
    rent = sorted((r for g in gs for r in g.get('rent') or []), key=lambda r: r[1])
    if rent:
        name, days = rent[0]
        out.append(f'💳 Аренда <b>{e(name)}</b> — ' + (f'осталось {engine.days_ru(days)}' if days else 'кончается сегодня') + (f', и ещё {len(rent) - 1}' if len(rent) > 1 else ''))
    # две группы на одной панели — те же ноды и те же люди: в итог один раз
    ok = list({g.get('panel') or i: g for i, g in reversed([*enumerate(gs)]) if not g.get('err')}.values())
    if ok:
        part = '' if not any(g.get('err') for g in gs) else ' · не считая панелей без ответа'
        online = sum(g['online'] for g in ok)
        diff = online - sum(g['was'] for g in ok) if all(g['was'] is not None for g in ok) else None
        out.append(f'👥 Онлайн <b>{cards.num(online)}</b>' + ('' if diff is None else ' · как вчера' if not diff else f' · {"+" if diff > 0 else "−"}{abs(diff)} за сутки') + part
                   + f'\n🗄️ Связь с панелью · <b>{sum(g["conn"] for g in ok)} из {sum(g["on"] for g in ok)}</b>')
        if not bad and not rent:
            out.append('✅ Всё в порядке')
    if d.get('back'):
        names = d['back']
        out.append('🌙 Без групп в фоне: ' + ', '.join(e(x) for x in names[:3]) + (f' и ещё {len(names) - 3}' if len(names) > 3 else ''))
    return '\n\n'.join(out), next((r for _, _, r in bad if r), '')


class Autopilot:
    def __init__(self, store: Store, runner, bot, access, public_url: str = '', every: float = 60):
        self.store, self.runner, self.bot, self.access = store, runner, bot, access
        self.public_url = public_url
        self.every = every
        self._load_at = 0.0
        self._pload_at = 0.0
        self._rent_at = 0.0
        self._lux: dict = {}                 # ключ → (когда, серверы, баланс) — на минуту
        self._shield_at = 0.0
        self._look_at = 0.0
        self._looking = False
        self._preset_at = 0.0
        self._bg: set[asyncio.Task] = set()
        self._lock = asyncio.Lock()
        self.hostload = None  # нагрузка сервера бота (задаётся в main)
        self.find_ssh = None  # доступ к ноде из аккаунта хостера (задаётся в build_web)
        self._ssh_seen: dict = {}            # (группа, нода) → когда искали доступ у хостера
        self.notify = Notifier(store, bot, access)
        from .guard import Guard
        self.guard = Guard(store, self.notify)  # страж подписок: раздача и перепродажа (сам решает, кого пора проверить)
        self.guard.panel_button = self.button
        self.guard.app_link = self.app_link
        from .osup import OsUpdates
        self.osup = OsUpdates(self)          # пакеты самих серверов
        from .peerwatch import PeerWatch
        from .sshlock import SshLock
        self.sshlock = SshLock(self)         # вход по SSH на ноды — только для бота
        from .decisions import Decisions
        self.decisions = Decisions(self)     # очередь вопросов: деньги, клиенты, рискованное
        from .avatar import Avatar
        self.avatar = Avatar(self)           # живая аватарка: всё работает или авария
        from .shopbot import ShopBot
        self.shop = ShopBot(self)            # аватарки бота продаж по временам года
        from .status import Status
        from .emoji_pack import NET, packs
        self.emojis = packs(store, bot, lambda: (store.get('shop_bot_token') or '', self.shop.get().get('username') or ''))      # фирменные эмодзи: набор бота подставляется при отправке, остальные только хранятся в Telegram
        self.emoji = self.emojis[NET.id]
        if self.runner is not None:
            self.runner.app_link = self.app_link
        self.status = Status(self)           # кнопка меню и закреплённое сообщение — каждому своё
        self.peer = PeerWatch(store, self.notify, public_url)   # Bobr Cloud сторожит нас, мы — его
        from .clients import Clients
        self.clients = self.guard.clients = Clients(store, self.notify, self.guard, self.button)   # почему не работает, пропавшие, кого задела авария
        self.feedback = None  # опросы после установки (задаётся в main)
        self.data_dir = None  # папка данных: версия бота (задаётся в main)
        self.billing = None   # подписка пользователей (задаётся в main)
        self.backup = None    # ежедневная резервная копия (задаётся в main)
        self._bill_at = 0.0

    # ── служебное ──
    def profiles(self) -> list[dict]:
        """Группы, которыми бот занимается: без групп пользователей, чья подписка на паузе."""
        from . import billing
        stop = billing.paused_profiles(self.store)
        return [p for p in self.store.profiles() if p['id'] not in stop]

    def get(self, key: str) -> dict:
        try:
            v = json.loads(self.store.get(key) or '{}')
        except ValueError:
            v = {}
        return v if isinstance(v, dict) else {}

    def put(self, key: str, v: dict) -> None:
        self.store.set(key, json.dumps(v, ensure_ascii=False))

    def panel(self, prof: dict) -> engine.Panel:
        return engine.Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers'))

    def app_link(self, path: str) -> str | None:
        """Ссылка, которая открывает приложение сразу на нужном экране: путь — как после # в адресе."""
        from urllib.parse import quote
        return f'{self.public_url.rstrip("/")}/app?go={quote(path, safe="")}' if self.public_url.startswith('https://') else None

    def button(self):
        if not self.public_url.startswith('https://'):
            return None
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
            text='⚙️ Панель управления', web_app=WebAppInfo(url=self.public_url.rstrip('/') + '/app'))]])

    def pay_button(self, name: str, url: str):
        panel = self.button()
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f'💳 Пополнить {name}', url=url)], *(panel.inline_keyboard if panel else [])])

    async def say(self, prof: dict, text: str, markup=None, type_: str = 'node.load', **kw) -> None:
        """Событие группы — в ленту и в Telegram по настройкам получателей (см. notify)."""
        await self.notify.emit(type_, text, prof, markup, **kw)

    async def send(self, uid: int, text: str, markup=None) -> None:
        try:
            await self.bot.send_message(uid, text, parse_mode='HTML', reply_markup=markup, disable_web_page_preview=True)
        except Exception as e:  # noqa: BLE001
            log.info('autopilot notify %s: %s', uid, e)

    def _bg_task(self, coro) -> None:
        t = asyncio.create_task(coro)
        self._bg.add(t)
        t.add_done_callback(self._bg.discard)

    # ── цикл ──
    async def run(self) -> None:
        await asyncio.sleep(45)
        while True:
            try:
                await self.tick()
            except Exception:  # noqa: BLE001 — автопилот не должен ронять бота
                log.exception('autopilot tick')
            await asyncio.sleep(self.every)

    async def tick(self, now: float | None = None) -> None:
        now = now if now is not None else time.time()
        async with self._lock:
            for prof in self.profiles():
                try:
                    await self.drive_update(prof, now)
                    self.drive_os(prof, now)
                except Exception:  # noqa: BLE001
                    log.exception('autopilot update %s', prof.get('id'))
            await self.summaries(now)
            await self.host_alert(now)
            if self.billing is not None and now - self._bill_at >= 3600:
                self._bill_at = now
                try:
                    await self.billing.tick(now)
                except Exception:  # noqa: BLE001
                    log.exception('billing')
            if self.backup is not None:
                try:
                    await self.backup.tick(now)
                except Exception:  # noqa: BLE001
                    log.exception('backup')
            if self.feedback is not None:
                try:
                    await self.feedback.surveys(now)
                except Exception:  # noqa: BLE001
                    log.exception('surveys')
        self._bg_task(self.peer.tick(now))
        self._bg_task(self.avatar.tick(now))
        self._bg_task(self.status.tick(now))
        self._bg_task(self.shop.tick(now))
        self._bg_task(self.sshlock.tick(now))
        if now - self._pload_at >= PANEL_EVERY:
            self._pload_at = now
            self._bg_task(self.panel_load())
        if now - self._load_at >= LOAD_EVERY:
            self._load_at = now
            self._bg_task(self.check_load())
        if now - self._look_at >= 5 * 60:
            self._look_at = now
            self._bg_task(self.client_checks(now))
        if now - self._shield_at >= 3600:
            self._shield_at = now
            self._bg_task(self.keep_shield())
        if now - self._rent_at >= RENT_EVERY:
            self._rent_at = now
            self._bg_task(self.check_rent())
            self._bg_task(self.check_new_version())
            self._bg_task(self.report_cleanup())
            self._bg_task(self.check_panel_release())
        if not self.guard._lock.locked():
            self.guard.notify = self.notify
            self._bg_task(self.guard.tick(self.profiles(), now))
        if now - self._preset_at >= PRESET_EVERY:
            self._preset_at = now
            self._bg_task(self.refresh_presets())

    # ───────── автообновление ─────────
    async def drive_update(self, prof: dict, now: float) -> None:
        cfg, key = auto_cfg(prof), f'ap:upd:{prof["id"]}'
        st = self.get(key)
        if st.get('job'):
            j = self.store.job(int(st['job']))
            if j and j['status'] in ACTIVE:
                return
            (st.setdefault('done', []) if j and j['status'] == 'done' else st.setdefault('failed', [])).append(
                {'name': (j or {}).get('data', {}).get('name', '?'), 'result': (j or {}).get('data', {}).get('result')
                 or (j or {}).get('error', '')[:160]})
            st['job'] = None
            if j and j['status'] == 'failed':
                st['stopped'] = st.get('queue') or []
                st['queue'] = []  # после отката не продолжаем: скорее всего, версия не подходит к панели
            self.put(key, st)
        if st.get('queue'):
            uuid = st['queue'].pop(0)
            self.put(key, st)
            try:
                nodes = await asyncio.to_thread(lambda: self.panel(prof).call('GET', '/api/nodes'))
                n = next((x for x in nodes if x['uuid'] == uuid), None)
                if n:
                    st['job'] = await svc.start_upgrade(self.store, self.runner, prof, n, st['tag'], 0)
            except (engine.StepError, ValueError) as e:
                st.setdefault('failed', []).append({'name': uuid[:8], 'result': str(e)[:160]})
            self.put(key, st)
            return
        if st.get('started') and not st.get('reported'):
            st['reported'] = True
            self.put(key, st)
            await self.report_update(prof, st)
            return
        if not cfg['update']:
            return
        date = due(cfg['hour'], cfg['tz'], st.get('date', ''), cfg['weekday'], now)
        if not date:
            return
        st = {'date': date}
        self.put(key, st)
        try:
            pl = self.panel(prof)
            nodes, tags, pv = await asyncio.gather(asyncio.to_thread(pl.call, 'GET', '/api/nodes'),
                                                   asyncio.to_thread(up.hub_tags), asyncio.to_thread(up.panel_version, pl))
        except engine.StepError as e:
            log.info('autopilot update %s: %s', prof['id'], e)
            return
        tag = up.pick_target(tags, pv)
        if tag == 'latest':  # без списка версий не знаем, что устарело — ночью наугад не обновляем
            return
        old = [n['uuid'] for n in nodes if not n.get('isDisabled') and n.get('isConnected')
               and up.semver(up.node_version(n)) and up.semver(up.node_version(n)) < up.semver(tag)]
        if old:
            st.update(tag=tag, queue=old, done=[], failed=[], started=now, reported=False)
            self.put(key, st)

    def drive_os(self, prof: dict, now: float) -> None:
        """Обновление системы серверов — раз в неделю в свой час."""
        c = auto_cfg(prof)
        date = c['os'] and due(c['os_hour'], c['tz'], self.get(f'ap:os:{prof["id"]}').get('date', ''), c['os_day'], now)
        if date:
            self.osup.start(prof, date)

    async def report_update(self, prof: dict, st: dict) -> None:
        done, failed = st.get('done') or [], st.get('failed') or []
        lines = [f'✈️ <b>Автообновление</b> · {html.escape(prof["name"])} → {html.escape(st.get("tag", ""))}']
        if done:
            lines.append(f'Обновлено: {len(done)} — ' + ', '.join(html.escape(x['name']) for x in done[:15]))
        for x in failed:
            lines.append(f'❌ {html.escape(x["name"])}: {html.escape(x["result"] or "")}')
        if st.get('stopped'):
            lines.append(f'Остальные ({len(st["stopped"])}) не трогал: после отката новая версия, похоже, не подходит. '
                         'Проверьте версию панели и обновите вручную.')
        await self.say(prof, '\n'.join(lines), type_='task.autoupdate')

    # ───────── нагрузка ─────────
    async def check_load(self) -> None:
        sem = asyncio.Semaphore(4)
        tasks = []
        for prof in self.profiles():
            if not auto_cfg(prof)['load']:
                continue
            try:
                nodes = await asyncio.to_thread(lambda p=prof: self.panel(p).call('GET', '/api/nodes'))
            except engine.StepError:
                continue
            for a in self.scale_pending():       # уже спросили, а рядом появилась новая нода или место — вопрос снимаем
                hit = next((n for n in nodes if a['pid'] == prof['id'] and n['uuid'] == a['uuid']), None)
                if hit and self.relief(prof, hit, nodes):
                    self.scale_drop(prof['id'], hit['uuid'])
            for n in nodes:
                if n.get('isDisabled'):
                    continue
                ssh = svc.node_ssh(self.store, self.runner, prof['id'], n['uuid'], n['address']) or await self.hoster_ssh(prof, n)
                if ssh:
                    tasks.append(self.sample(prof, n, ssh, sem, nodes))
        await asyncio.gather(*tasks)

    async def hoster_ssh(self, prof: dict, n: dict) -> dict:
        """Доступа к ноде нет — взять пароль у хостера (Bobr Cloud, LuxHost, TurtleGuard), не дожидаясь, пока кто-то откроет
        её страницу. Не нашёлся — спрашиваем снова через час. Нашёлся — он сохраняется у ноды."""
        key = (prof['id'], n['uuid'])
        if self.find_ssh is None or time.time() - self._ssh_seen.get(key, 0) < 3600:
            return {}
        self._ssh_seen[key] = time.time()
        try:
            return (await self.find_ssh(prof, n))[0] or {}
        except Exception as e:  # noqa: BLE001 — хостер не ответил: остальные ноды проверяем как обычно
            log.info('доступ к %s у хостера: %s', n.get('name'), e)
            return {}

    async def other_port(self, prof: dict, n: dict, ssh: dict, node: dict, nodes) -> str:
        """Порт SSH не отвечает — может быть, его сменили, как у других нод группы. Вошли с тем же доступом — запоминаем порт."""
        saved = [self.runner.ssh_of(prof['id'], x['uuid']) or {} for x in nodes if x['uuid'] != n['uuid']]
        ports = [int(x['port']) for x in saved if x.get('port')]
        for port in sorted(set(ports) - {node['ssh_port']}, key=lambda p: -ports.count(p))[:3]:
            try:
                _, out = await asyncio.to_thread(engine.Remote({**node, 'ssh_port': port}, None).run, LOAD_CMD, 40)
            except Exception:  # noqa: BLE001 — и этот не подошёл
                continue
            if MARK in out or 'CPU1' in out:
                self.store.set(f'node_ssh:{prof["id"]}:{n["uuid"]}', json.dumps({**ssh, 'port': port}))
                log.info('%s: порт SSH сменился на %s', n.get('name'), port)
                return out
        return ''

    async def sample(self, prof: dict, n: dict, ssh: dict, sem: asyncio.Semaphore, nodes: list[dict] = ()) -> None:
        key = f'ap:load:{prof["id"]}:{n["uuid"]}'
        prev = self.get(key)
        bd = svc.bot_jobs_by_ip(self.store, prof['id']).get(n['address']) or {}
        node = {'ip': bd.get('ip') or n['address'], **sshaccess.to_node(ssh, self.runner.bot_key()[0]),
                'known_hosts': self.runner.known_hosts()}
        async with sem:
            try:
                _, out = await asyncio.to_thread(engine.Remote(node, None).run, LOAD_CMD, 40)
            except Exception as e:  # noqa: BLE001 — нет входа: просто пропускаем замер
                out = await self.other_port(prof, n, ssh, node, nodes) if sshaccess.NO_PORT.search(str(e)) else ''
                if not out:
                    self.put(key, {**prev, 'error': str(e)[:160], 'error_at': time.time()})
                    return
        now = time.time()
        s = parse_load(engine.strip_ansi(out), prev, now)
        h = hot(s)
        s['high'] = (int(prev.get('high') or 0) + 1) if h else 0
        s['alerted'] = prev.get('alerted') or 0
        s['name'], s['country'] = n['name'], n.get('countryCode') or ''
        s['hist'] = load_hist(prev.get('hist'), s, now)
        if h and s['high'] >= HIGH_CYCLES and now - s['alerted'] >= REALERT:
            s['alerted'] = now
            rel = self.relief(prof, n, nodes)       # рядом уже есть куда уйти людям — покупку не предлагаем
            offer, note = (None, '') if rel else await self.scale_offer(prof, n, bd)
            text, markup = self.load_card(prof, n, s, h, offer, rel or note, (bd.get('flag') or '') + ' ' + (bd.get('loc_name') or ''))
            await self.say(prof, text, markup, type_='node.load', ask=bool(offer and self.public_url.startswith('https://')))
        elif not h and prev.get('alerted') and prev.get('high', 0) >= HIGH_CYCLES:
            s['alerted'] = 0
            self.scale_drop(prof['id'], n['uuid'])      # нагрузка спала — докупать уже незачем
            await self.say(prof, f'✅ <b>{html.escape(n["name"])}</b> · {html.escape(prof["name"])}\nнагрузка спала: {load_text(s)}.', type_='node.load')
        self.put(key, s)

    def relief(self, prof: dict, n: dict, nodes, now: float | None = None) -> str:
        """Есть ли в этой стране куда уйти людям с перегруженной ноды: новая нода, которая ещё набирает клиентов, идущая установка
        или свободный сосед. Готовый текст «Покупать не нужно…» (HTML) или '' — некуда."""
        from . import spare
        now, e, pid = now or time.time(), html.escape, prof['id']
        cc, mine = (n.get('countryCode') or '').lower(), int(n.get('usersOnline') or 0)
        if not re.fullmatch('[a-z]{2}', cc) or cc == 'xx':
            return ''
        busy = [j for j in self.store.active_jobs() if j['profile_id'] == pid and j['data'].get('kind') not in ('node', 'reip', 'upgrade')
                and str(j['data'].get('location') or '')[:2].lower() == cc]
        if busy:
            return f'Покупать не нужно: в этой стране уже ставится нода <b>{e(busy[0]["data"].get("domain") or "")}</b>.'
        off = set(spare.load(self.store, pid)['nodes'])       # запасные скрыты от клиентов: люди туда не пойдут
        born = {j['data'].get('node_uuid'): j['created_at'] for j in self.store.done_jobs(pid) if j['data'].get('kind') not in ('node', 'reip', 'upgrade')}
        fresh, room = [], []
        for x in nodes:
            if x['uuid'] == n['uuid'] or x['uuid'] in off or x.get('isDisabled') or not x.get('isConnected') or (x.get('countryCode') or '').lower() != cc:
                continue
            if self.store.mon(f'{pid}:{x.get("address")}').get('status') in ('down', 'repairing', 'gave_up', 'confirm'):
                continue
            has, age = int(x.get('usersOnline') or 0), now - (born.get(x['uuid']) or iso_ts(x.get('createdAt')) or 0)
            ld = self.get(f'ap:load:{pid}:{x["uuid"]}')
            if hot(ld):
                continue
            if age < SCALE_SETTLE and has < mine * 0.7:
                fresh.append((has, f'<b>{e(x["name"])}</b> ({"поставлена " + engine.days_ru(int(age // 86400)) + " назад" if age >= 86400 else "поставлена меньше суток назад"}, людей {has} против {mine})'))
            elif mine >= 10 and has <= mine * 0.8 and ld.get('mem') is not None and max(ld.get('mem') or 0, ld.get('cpu') or 0) <= 65:
                room.append((has, f'<b>{e(x["name"])}</b> (людей {has} против {mine}, память {ld["mem"]}%)'))
        fresh, room = ([t for _, t in sorted(z)[:2]] for z in (fresh, room))
        if not fresh and not room:
            return ''
        out = ['Покупать не нужно.']
        if fresh:
            out.append(f'Рядом новая нода: {", ".join(fresh)}. Люди перейдут, когда приложения обновят подписку, — подождите.')
        if room:
            out.append(f'{"Есть место и" if fresh else "В этой стране есть место"} на {", ".join(room)}. Чтобы люди шли туда, поднимите её хосты в подписке выше этой ноды.')
        return '\n'.join(out)

    def load_card(self, prof: dict, n: dict, s: dict, h: list[str], offer: dict | None, note: str = '', place: str = ''):
        """Сообщение о перегрузе: что занято и цена второй ноды, все замеры — на обороте."""
        e, top = html.escape, max(h, key=lambda k: s.get(k) or 0)
        head = f'🥵 <b>{LOAD_HEAD[top]} на {s[top]}%</b>'
        who = ' · '.join(x for x in (f'<b>{e(n["name"])}</b>', e(place.strip()), e(prof['name'])) if x)
        rest = [f'{LOAD_SHORT[k]} {s[k]}%' for k in LOAD_SHORT if k != top and s.get(k) is not None]
        lines = [head, who, ' · '.join([f'Около {s["high"] * LOAD_EVERY // 60} мин', *rest]), '']
        if offer:
            lines += [f'Ещё одна нода — <b>{offer["price"] // 100} ₽/мес.</b>', 'Покупка после подтверждения.']
        else:
            lines += [f'Ноде {" и ".join(ADVICE[k] for k in h)}: поможет тариф помощнее или ещё одна нода в этой стране.'] + ([note] if note else []) if not note.startswith('Покупать') else [note]
        back = [f'🖥️ <b>Нагрузка на {e(n["name"])}</b>', e(prof['name']), '']
        back += [f'{ic} {t} <b>{s[k]}%</b>' + (' — много' if k in h else '') for k, ic, t in (('mem', '🧠', 'Память'), ('cpu', '🧩', 'Процессор'), ('disk', '💿', 'Диск')) if s.get(k) is not None]
        if s.get('rx') is not None:
            back.append(f'↕️ Трафик: приходит <b>{s["rx"]:g}</b>, уходит <b>{s["tx"]:g}</b> Мбит/с')
        if offer:
            back += ['', f'Можно докупить: {e(offer["label"])}.', 'Домен, тариф и сквады выбираете в панели, без подтверждения бот ничего не покупает.']
        tok = cards.token()
        mk = cards.rows([cards.button('➕ Выбрать ноду', url=self.app_link('decisions'), style='primary')] if offer else [],
                        [cards.flip(tok, '🖥️ Нагрузка'), cards.button('🗄️ К ноде', url=self.app_link(f'node/{prof["id"]}~{n["uuid"]}'))])
        cards.save(self.store, tok, '\n'.join(lines), '\n'.join(back), mk, pid=prof['id'])
        return '\n'.join(lines), mk

    # ───────── автомасштабирование ─────────
    def scaled(self, pid: int) -> list[dict]:
        """Ноды, докупленные автомасштабированием и ещё живые (покупка идёт или нода стоит)."""
        return [j for j in self.store.jobs(5000, include_hidden=True)
                if j['profile_id'] == pid and j['data'].get('autoscale') and not j['data'].get('removed')
                and (j['status'] in ACTIVE or j['status'] == 'done')]

    async def plan_scale(self, prof: dict, n: dict, bd: dict) -> dict | str:
        """Что докупить для перегруженной ноды: та же локация и конфигурация. Строка — почему нельзя."""
        cfg = auto_cfg(prof)
        if not bd.get('location'):
            return 'нода куплена не через бота, её тариф неизвестен'
        if time.time() - float(self.store.get(f'ap:scaled:{prof["id"]}:{n["uuid"]}') or 0) < SCALE_COOLDOWN:
            return 'для этой ноды уже докупал за последние сутки — новой ноде нужно время, чтобы забрать нагрузку'
        if len(self.scaled(prof['id'])) >= cfg['scale_max']:
            return f'достигнут лимит: бот уже докупил {cfg["scale_max"]} нод(ы) — поднимите его в «Автоматизации»'
        cat = await svc.load_catalog(self.store, prof)
        loc = bd['location']
        L = next((x for x in cat['locations'] if x['code'] == loc), None)
        if not L or not L['offers']:
            return f'локации {bd.get("loc_name") or loc} сейчас нет в Bobr Cloud'
        idx, custom = None, None
        if bd.get('custom'):
            try:
                custom = await svc.custom_offer(self.store, prof, cat, loc, bd['custom'])
            except (ValueError, BcloudError):
                custom = None
        if custom is None:
            idx = bd['idx'] if any(o['idx'] == bd.get('idx') for o in L['offers']) else min(L['offers'], key=lambda o: o['price_kop'])['idx']
        q = svc.quote(cat, loc, idx, '1m', 1, custom)
        price = int(q['one_kop'])
        bal = await bcloud_from(self.store, buyer_of(self.store, prof)).balance()
        if bal - price < cfg['scale_floor'] * 100:
            return (f'на балансе {bal // 100} ₽, после покупки за {price // 100} ₽ останется меньше порога '
                    f'{cfg["scale_floor"]} ₽')
        return {'cat': cat, 'loc': loc, 'L': L, 'idx': idx, 'custom': custom, 'price': price,
                'label': f'{L["flag"]} {L["name"]}, {svc.spec_text(q["offer"])}'}

    async def do_scale(self, prof: dict, n: dict, bd: dict, plan: dict, by: int = 0, who: str = '',
                       zone: str = '', squads: list[str] | None = None) -> str:
        """Купить и поставить ноду по согласованному плану: домен и сквады выбрал администратор, хосты и дополнения — как у перегруженной."""
        if not squads:
            raise ValueError('не выбраны сквады новой ноды')
        doms = await svc.auto_domains(self.store, prof, plan['loc'], 1, base=zone or None)
        extras = {k: bd.get(k) for k in ('psiphon', 'warp', 'xhttp') if bd.get(k)}
        rc = self.notify.recipients(prof, 'money.scale')
        ids = await svc.create_jobs(self.store, self.runner, rc[0] if rc else 0, prof['id'], plan['cat'], plan['loc'],
                                    plan['idx'], '1m', doms, squads=squads, host=bd.get('host'), extras=extras,
                                    custom=plan['custom'], note={'autoscale': True, 'scale_for': n['uuid']})
        self.store.set(f'ap:scaled:{prof["id"]}:{n["uuid"]}', str(time.time()))
        from . import audit
        audit.log(self.store, by, 'scale', 'Докупил ноду (подтвердил в панели)',
                  prof['id'], f'{doms[0]} — {plan["label"]}, {plan["price"] // 100} ₽/мес, рядом с {n["name"]}', who=who)
        text = (f'✈️ <b>Докупаю ноду</b> · {html.escape(prof["name"])}\n<code>{html.escape(doms[0])}</code> — '
                f'{html.escape(plan["label"])}, {plan["price"] // 100} ₽/мес, рядом с перегруженной '
                f'<b>{html.escape(n["name"])}</b>. Задача #{ids[0]}.')
        await self.notify.emit('money.scale', text, prof, self.button())
        return doms[0]

    async def scale_offer(self, prof: dict, n: dict, bd: dict) -> tuple[dict | None, str]:
        """Что предложить к сообщению о перегрузе: ({label, price}, '') или (None, почему не предлагаю)."""
        mode = auto_cfg(prof)['scale']
        if mode == 'off' or time.time() - float(self.store.get(f'ap:scaleno:{prof["id"]}:{n["uuid"]}') or 0) < SCALE_NO:
            return None, ''
        try:
            plan = await self.plan_scale(prof, n, bd)
        except (BcloudError, ValueError, engine.StepError) as e:
            plan = f'не получилось посчитать покупку: {e}'
        if isinstance(plan, str):
            return None, f'Автомасштабирование: не докупаю — {html.escape(plan)}.'
        # покупка — только после подтверждения администратора: домен, тариф и сквады выбирают в панели
        # по этой ноде уже есть вопрос — обновляем его, а не задаём второй такой же
        tok = next((a['tok'] for a in self.scale_pending() if (a['pid'], a['uuid']) == (prof['id'], n['uuid'])), '') or secrets.token_hex(4)
        self.put(f'ap:scaleask:{tok}', {'pid': prof['id'], 'uuid': n['uuid'], 'addr': n['address'], 'at': time.time(),
                                        'name': n.get('name') or n['address'], 'label': plan['label'], 'price': plan['price']})
        toks = [t for t in json.loads(self.store.get('ap:scaleasks') or '[]') if t != tok and self.get(f'ap:scaleask:{t}').get('at', 0) > time.time() - 86400]
        self.store.set('ap:scaleasks', json.dumps((toks + [tok])[-50:]))
        return {'label': plan['label'], 'price': plan['price']}, ''

    def scale_pending(self) -> list[dict]:
        """Предложения докупить ноду, которые ждут решения администратора (не старше суток): на ноду — одно, самое свежее."""
        out: dict[tuple, dict] = {}
        for t in json.loads(self.store.get('ap:scaleasks') or '[]'):
            a = self.get(f'ap:scaleask:{t}')
            if not a.get('pid') or time.time() - a.get('at', 0) > 86400:
                continue
            k = (a['pid'], a.get('uuid') or a['addr'])
            if float(self.store.get(f'ap:scaled:{a["pid"]}:{a.get("uuid")}') or 0) > a['at']:
                continue        # уже докупили по другому такому же вопросу
            if k not in out or out[k]['at'] <= a['at']:
                out[k] = {'tok': t, **a}
        return list(out.values())

    def scale_drop(self, pid: int, uuid: str) -> None:
        """Снять все вопросы о докупке рядом с этой нодой."""
        for t in json.loads(self.store.get('ap:scaleasks') or '[]'):
            a = self.get(f'ap:scaleask:{t}')
            if a.get('pid') == pid and a.get('uuid') == uuid:
                self.put(f'ap:scaleask:{t}', {})

    def scale_refuse(self, tok: str) -> None:
        """«Не нужно»: снять вопрос и неделю не предлагать."""
        a = self.get(f'ap:scaleask:{tok}')
        self.put(f'ap:scaleask:{tok}', {})
        if a.get('pid'):
            self.scale_drop(a['pid'], a.get('uuid'))
            self.store.set(f'ap:scaleno:{a["pid"]}:{a.get("uuid")}', str(time.time()))

    async def scale_plan_view(self, tok: str) -> dict:
        """Окно подтверждения: локация и тарифы, домены, сквады, цена — как у перегруженной ноды по умолчанию."""
        ask = self.get(f'ap:scaleask:{tok}')
        if not ask or time.time() - ask.get('at', 0) > 86400:
            raise ValueError('Предложение устарело — дождитесь нового сообщения о нагрузке')
        prof = self.store.profile(int(ask['pid']))
        if not prof:
            raise ValueError('Группы больше нет')
        bd = svc.bot_jobs_by_ip(self.store, prof['id']).get(ask['addr']) or {}
        cat = await svc.load_catalog(self.store, prof)
        L = next((x for x in cat['locations'] if x['code'] == bd.get('location')), None)
        try:
            zones = await asyncio.to_thread(lambda: svc.cf_for(self.store, prof).zone_names())
        except engine.StepError:
            zones = []
        base = prof.get('base_domain') or ''
        if base and base not in zones:
            zones = [base, *zones]
        try:
            raw = await asyncio.to_thread(lambda: self.panel(prof).call('GET', '/api/internal-squads'))
            squads = [{'uuid': x['uuid'], 'name': x['name']} for x in raw.get('internalSquads', [])]
        except engine.StepError:
            squads = []
        mine = bd.get('squads') if bd.get('squads') is not None else [x for x in re.split(r'[\s,]+', prof.get('squads') or '') if x]
        offers = sorted(({'idx': o['idx'], 'label': svc.spec_text(o), 'price_kop': o['price_kop']} for o in (L['offers'] if L else [])), key=lambda o: o['price_kop'])
        return {'pid': prof['id'], 'name': ask.get('name') or ask['addr'], 'loc': bd.get('location') or '', 'loc_name': L['name'] if L else '', 'flag': L['flag'] if L else '',
                'available': bool(L), 'zones': zones, 'zone': base or (zones[0] if zones else ''), 'offers': offers,
                'same': bd.get('idx') if any(o['idx'] == bd.get('idx') for o in offers) else None, **svc.conf_view(cat, bd),
                'like': svc.like_view(self.store, prof, bd), 'hot': hot(self.get(f'ap:load:{prof["id"]}:{ask["uuid"]}')), 'was': next((svc.spec_text(o) for o in (L['offers'] if L else []) if o['idx'] == bd.get('idx')), ''),
                'squads': squads, 'squads_default': [x for x in mine if any(s['uuid'] == x for s in squads)]}

    async def scale_confirm(self, tok: str, by: int = 0, who: str = '', choice: dict | None = None) -> str:
        """Подтверждение из панели: проверить всё заново (баланс, лимит могли измениться) и купить выбранное."""
        from .monitor import clean_choice
        choice = clean_choice(choice)  # ValueError — без домена и сквадов не покупаем
        ask = self.get(f'ap:scaleask:{tok}')
        if not ask or time.time() - ask.get('at', 0) > 24 * 3600:
            return 'Предложение устарело — дождитесь нового сообщения о нагрузке'
        self.put(f'ap:scaleask:{tok}', {})
        prof = self.store.profile(int(ask['pid']))
        if not prof:
            return 'Группы больше нет'
        bd = svc.bot_jobs_by_ip(self.store, prof['id']).get(ask['addr']) or {}
        n = {'uuid': ask['uuid'], 'address': ask['addr'], 'name': bd.get('domain') or ask['addr']}
        try:
            plan = await self.plan_scale(prof, n, bd)
            if isinstance(plan, str):
                return 'Не докупаю: ' + plan
            if choice.get('spec'):          # своя конфигурация из конструктора
                try:
                    o = await svc.custom_offer(self.store, prof, plan['cat'], plan['loc'], choice['spec'])
                except (BcloudError, ValueError):
                    self.put(f'ap:scaleask:{tok}', ask)
                    raise
                plan = {**plan, 'idx': None, 'custom': o, 'price': int(o['price_kop']), 'label': f'{plan["L"]["flag"]} {plan["L"]["name"]}, {svc.spec_text(o)}'}
            elif choice['idx'] is not None and choice['idx'] != plan['idx']:  # администратор выбрал другой тариф
                o = next((x for x in plan['L']['offers'] if x['idx'] == choice['idx']), None)
                if not o:
                    self.put(f'ap:scaleask:{tok}', ask)  # ничего не купили — предложение остаётся, можно выбрать снова
                    return 'Выбранного тарифа больше нет в этой локации — откройте выбор заново'
                plan = {**plan, 'idx': o['idx'], 'custom': None, 'price': int(svc.quote(plan['cat'], plan['loc'], o['idx'], '1m', 1)['one_kop']),
                        'label': f'{plan["L"]["flag"]} {plan["L"]["name"]}, {svc.spec_text(o)}'}
            if choice.get('spec') or choice['idx'] is not None:       # порог остатка — для выбранной цены, а не для предложенной
                left, floor = await bcloud_from(self.store, buyer_of(self.store, prof)).balance() - plan['price'], auto_cfg(prof)['scale_floor']
                if left < floor * 100:
                    self.put(f'ap:scaleask:{tok}', ask)
                    return f'Не докупаю: после покупки за {plan["price"] // 100} ₽ на балансе останется меньше порога {floor} ₽'
            return f'Покупаю {await self.do_scale(prof, n, bd, plan, by, who, choice["zone"], choice["squads"])} — прогресс в «Задачах»'
        except (BcloudError, ValueError, engine.StepError) as e:
            return f'Не получилось: {e}'

    def scale_done(self, tok: str, by: int = 0, who: str = '', what: str = '') -> str:
        """Ноду рядом с перегруженной купили в мастере: снять вопрос и не спрашивать снова. Возвращает uuid перегруженной."""
        a = self.get(f'ap:scaleask:{tok}')
        if not a.get('pid'):
            return ''
        self.scale_drop(a['pid'], a.get('uuid'))
        self.store.set(f'ap:scaled:{a["pid"]}:{a.get("uuid")}', str(time.time()))
        from . import audit
        audit.log(self.store, by, 'scale', 'Докупил ноду (подтвердил в панели)', a['pid'], f'{what}, рядом с {a.get("name") or a["addr"]}', who=who)
        return a.get('uuid') or ''

    def scale_owner(self, tok: str) -> int | None:
        ask = self.get(f'ap:scaleask:{tok}')
        return int(ask['pid']) if ask.get('pid') else None

    async def panel_load(self, now: float | None = None) -> None:
        """Нагрузка всех нод из панелей групп: один запрос на группу, история за сутки."""
        from . import econ
        for prof in self.profiles():
            t = now if now is not None else time.time()
            try:
                nodes = await asyncio.to_thread(lambda p=prof: self.panel(p).call('GET', '/api/nodes'))
            except (engine.StepError, OSError, ValueError) as e:
                await self.panel_down(prof, str(e), t)
                continue
            CACHE.put(prof, 'nodes', nodes)  # веб-апп откроет список нод без похода в панель
            await self.panel_up(prof, t)
            self.track_offline(prof, nodes, t)
            if self.runner is not None:
                try:
                    await asyncio.to_thread(self.runner.finish_old, prof, nodes)
                except Exception:  # noqa: BLE001 — удобства не должны мешать замерам
                    log.exception('finish old %s', prof.get('id'))
            await self.node_links(prof, nodes, t)
            await self.node_versions(prof, nodes)
            await self.panel_changes(prof)
            await self.plugin_guard(prof, nodes)
            self.put(f'econ:{prof["id"]}', econ.remember(self.get(f'econ:{prof["id"]}'), nodes, t))
            for n in nodes:
                smp = panel_sample(n) if isinstance(n, dict) and n.get('uuid') else None
                if not smp:
                    continue
                key = f'ap:pload:{prof["id"]}:{n["uuid"]}'
                prev = self.get(key)
                self.put(key, {**smp, 'at': t, 'hist': load_hist(prev.get('hist'), smp, t, keep=600)})
                if not n.get('isDisabled'):
                    self.load_hour(prof['id'], n['uuid'], smp, prev.get('hist'), t)
                    try:
                        await self.mem_guard(prof, n, t)
                    except Exception:  # noqa: BLE001
                        log.exception('mem guard %s', n.get('uuid'))
                if smp.get('online') is not None and not n.get('isDisabled'):
                    try:
                        await self.node_fill(prof, n, smp['online'], t)
                    except Exception:  # noqa: BLE001 — одна нода не должна остановить остальные
                        log.exception('node fill %s', n.get('uuid'))
            try:
                await self.online_drop(prof, nodes, t)
            except Exception:  # noqa: BLE001
                log.exception('online drop %s', prof.get('id'))
            try:
                await online.watch(self, prof, nodes, t, await self.unique_online(prof))
            except Exception:  # noqa: BLE001
                log.exception('group online %s', prof.get('id'))

    async def client_checks(self, now: float) -> None:
        """Подписка глазами клиента и итоги сравнений. Панель молчит — об этом уже есть своё сообщение."""
        from . import abtest, sublook
        if self._looking:
            return
        self._looking = True
        try:
            look = sublook.Looker(self.store, self.notify, self.access.admins if self.access is not None else ())
            for prof in self.profiles():
                try:
                    if not self.get(f'ap:pdown:{prof["id"]}'):
                        await look.tick(prof, now, self.button())
                    await abtest.tick(self.store, self.notify, prof, now, self.button())
                except Exception:  # noqa: BLE001 — одна группа не мешает остальным
                    log.exception('client checks %s', prof['id'])
        finally:
            self._looking = False

    async def keep_shield(self) -> None:
        """Появился новый профиль (поставили ноду, добавили дополнение) — и на нём закрываем российские сайты."""
        from . import routing, shield
        for prof in self.profiles():
            mode = shield.mode_of(prof)
            if not mode:
                continue

            def run(p=prof, m=mode):
                with engine.PANEL_LOCK:
                    return shield.apply(self.panel(p), m, routing.cfg(p)['proxy'], log.info, only_missing=True)
            try:
                if await asyncio.to_thread(run):
                    CACHE.drop(prof['id'])
            except (engine.StepError, OSError, ValueError) as e:
                log.info('shield %s: %s', prof['id'], e)

    # ───────── падение онлайна ─────────
    async def online_drop(self, prof: dict, nodes: list, now: float) -> None:
        """Людей на ноде втрое меньше обычного для этого часа уже 45 минут, а на остальных нодах группы — как всегда:
        возможно, её режут у части операторов, хотя проверки проходят. Только сообщение — сам бот ничего не меняет."""
        key = f'ap:onl:{prof["id"]}'
        st = self.get(key)
        rows, out = {}, {}
        for n in nodes:
            if not isinstance(n, dict) or not n.get('uuid') or not isinstance(n.get('usersOnline'), int):
                continue
            x = dict(st.get(n['uuid']) or {})
            if n.get('isDisabled') or not n.get('isConnected'):   # об этом — другие сообщения, а нули испортили бы «обычное»
                x.pop('low', None)
                out[n['uuid']] = x
                continue
            x['h'] = online_hours(x.get('h'), n['usersOnline'], now)
            out[n['uuid']] = x
            rows[n['uuid']] = (n, n['usersOnline'], usual_online(x['h'], now), x)
        known = {u: r for u, r in rows.items() if r[2] is not None}
        for u, (n, cur, usual, x) in known.items():
            if usual < DROP_MIN:
                x.pop('low', None)
                continue
            rest_now = sum(r[1] for k, r in known.items() if k != u)
            rest_usual = sum(r[2] for k, r in known.items() if k != u)
            calm = rest_usual >= DROP_MIN and rest_now >= 0.7 * rest_usual   # упало везде — дело не в ноде
            name, g = html.escape(n.get('name') or n.get('address') or ''), html.escape(prof.get('name', ''))
            if cur <= DROP_TO * usual and calm:
                x['low'] = x.get('low') or now
                if not x.get('told') and now - x['low'] >= DROP_FOR and not self.known_trouble(prof, n):
                    x['told'] = now
                    await self.say(prof, f'📉 <b>{name}</b> · {g}\nОнлайн {cur}, а обычно в это время около {round(usual)}. На остальных нодах группы людей '
                                         'как всегда. Возможно, ноду режут у части операторов, хотя проверки её видят. Проверьте её с мобильного '
                                         'интернета. Если вы сами убрали хосты или перевели людей — всё в порядке.', self.button(), type_='node.online')
            else:
                x.pop('low', None)
                if x.get('told') and cur >= DROP_BACK * usual:
                    x.pop('told')
                    await self.say(prof, f'📈 <b>{name}</b> · {g}\nонлайн вернулся: {cur} (обычно около {round(usual)}).', type_='node.online')
        self.put(key, out)

    async def unique_online(self, prof: dict) -> int | None:
        """Сколько людей онлайн по данным панели, каждый один раз. Токен без этого права или старая панель — None."""
        try:
            v = ((await asyncio.to_thread(self.panel(prof).call, 'GET', '/api/system/stats') or {}).get('onlineStats') or {}).get('onlineNow')
        except Exception:  # noqa: BLE001 — остаётся сумма по нодам
            return None
        return v if isinstance(v, int) and not isinstance(v, bool) else None

    def known_trouble(self, prof: dict, n: dict) -> bool:
        """О ноде уже сказали проверки из России или по ней идёт задача — ещё одно сообщение ни к чему."""
        from . import spare
        if n['uuid'] in spare.load(self.store, prof['id'])['nodes']:   # запасная: людей на ней то нет, то есть
            return True
        mon = self.store.mon(f'{prof["id"]}:{n.get("address")}')
        return mon.get('status') in ('down', 'repairing', 'gave_up', 'confirm') or any(j['data'].get('node_uuid') == n['uuid'] for j in self.store.active_jobs()
                                                  if j['profile_id'] == prof['id'])

    # ───────── заполнение по онлайну ─────────
    async def node_fill(self, prof: dict, n: dict, online: int, now: float) -> None:
        """Нода заполняется: онлайн держится от 90% предела группы ~15 минут — сообщение (и докупка, если включена)
        заранее, пока пользователи ещё не жалуются. Спал ниже 75% — «снова свободно»."""
        cap = auto_cfg(prof)['online_max']
        key = f'ap:fill:{prof["id"]}:{n["uuid"]}'
        st = self.get(key)
        if cap <= 0:
            if st:
                self.put(key, {})
            return
        ratio = online / cap
        st['high'] = int(st.get('high') or 0) + 1 if ratio >= FILL_WARN else 0
        name, g = html.escape(n.get('name') or n.get('address') or ''), html.escape(prof.get('name', ''))
        if st['high'] >= FILL_CYCLES and now - float(st.get('alerted') or 0) >= REALERT:
            st['alerted'], st['told'] = now, True
            self.put(key, st)
            bd = svc.bot_jobs_by_ip(self.store, prof['id']).get(n.get('address')) or {}
            rel = self.relief(prof, n, CACHE.peek(prof, 'nodes') or ())
            offer, note = (None, rel) if rel else await self.scale_offer(prof, n, bd)
            extra = f'\n\nЕщё одна нода — <b>{offer["price"] // 100} ₽/мес.</b> Покупка после подтверждения.' if offer else f'\n\n{note}' if note else ''
            markup = cards.rows([cards.button('➕ Выбрать ноду', url=self.app_link('decisions'), style='primary')]) if offer else None
            full = ratio >= 1
            await self.say(prof, f'👥 <b>{name}</b> · {g}\n'
                                 f'Онлайн {online} из {cap} ({round(ratio * 100)}%) — '
                                 + ('нода заполнена: новым пользователям может не хватать скорости.' if full else
                                    'нода заполняется, ещё немного — и пользователям станет тесно.')
                                 + (' Если нода тянет больше, поднимите предел в «Автоматизации».' if rel else
                                    ' Поставьте ещё одну ноду в этой стране или поднимите предел в «Автоматизации», если нода тянет больше.') + extra, markup or self.button(), type_='node.load', ask=bool(markup))
        elif st.get('told') and ratio < FILL_OK:
            st['told'], st['alerted'] = False, 0
            await self.say(prof, f'✅ <b>{name}</b> · {g}\nна ноде снова свободно: онлайн {online} из {cap}.', type_='node.load')
        st['online'] = online
        self.put(key, st)

    def online_peaks(self, pid: int, nodes: list[dict], now: float | None = None) -> list[dict]:
        """Онлайн всех нод группы сейчас и пик за сутки — подсказка, какой предел поставить; выключенные — в конце."""
        now = now or time.time()
        out = []
        for n in nodes:
            if not isinstance(n, dict) or not n.get('uuid'):
                continue
            hist = self.get(f'ap:pload:{pid}:{n["uuid"]}').get('hist') or []
            vals = [x['online'] for x in hist if isinstance(x.get('online'), int) and x.get('t', 0) > now - HIST_KEEP]
            cur = n.get('usersOnline')
            if isinstance(cur, int):
                vals.append(cur)
            out.append({'uuid': n['uuid'], 'name': n.get('name') or n.get('address') or '', 'country': n.get('countryCode') or '',
                        'now': cur if isinstance(cur, int) else None, 'peak': max(vals, default=0), 'off': bool(n.get('isDisabled'))})
        return sorted(out, key=lambda x: (x['off'], -x['peak'], x['name']))

    # ───────── сторож панели ─────────
    async def panel_down(self, prof: dict, err: str, now: float) -> None:
        """Панель не ответила. Молчит дольше PANEL_DOWN — одно сообщение, а не на каждый опрос."""
        key = f'ap:pdown:{prof["id"]}'
        st = self.get(key) or {'since': now}
        st['err'] = err[:300]
        if not st.get('told') and now - st['since'] >= PANEL_DOWN:
            st['told'] = True
            mins = int((now - st['since']) // 60)
            await self.say(prof, f'🔴 <b>Панель «{html.escape(prof.get("name", ""))}» не отвечает</b> уже {mins} мин\n\n'
                                 f'<code>{html.escape(err[:300])}</code>\n\n'
                                 'Пока панель недоступна, ноды работают, но бот не может их обслуживать. '
                                 'Напишу, когда она вернётся.', self.button(), type_='panel.down')
        self.put(key, st)

    async def panel_up(self, prof: dict, now: float) -> None:
        key = f'ap:pdown:{prof["id"]}'
        st = self.get(key)
        if not st:
            return
        self.put(key, {})
        if st.get('told'):
            mins = max(1, int((now - st['since']) // 60))
            await self.say(prof, f'👍 <b>Панель «{html.escape(prof.get("name", ""))}» снова отвечает</b> — не было связи ~{mins} мин.', type_='panel.up')

    # ───────── ноды без плагина ─────────
    async def plugin_guard(self, prof: dict, nodes: list) -> None:
        """Нода, добавленная в панель руками, остаётся без плагина группы (торренты, фильтры) — привязываем.
        Ноды с другим плагином не трогаем: это чьё-то решение."""
        plugin = plugins.group_plugin(nodes)
        free = [n['uuid'] for n in plugins.enabled_nodes(nodes) if not n.get('activePluginUuid')]
        if not plugin or not free:
            return
        try:
            await asyncio.to_thread(plugins.bind, self.panel(prof), plugin, free)
        except engine.StepError as e:
            log.info('plugin guard %s: %s', prof['id'], e)
            return
        log.info('plugin guard %s: bound %d node(s)', prof['id'], len(free))

    # ───────── давно недоступные ноды ─────────
    def track_offline(self, prof: dict, nodes: list, now: float) -> None:
        """С какого момента включённая нода без связи с панелью. Вернулась или пропала — забываем."""
        key = f'ap:off:{prof["id"]}'
        prev = self.get(key)
        cur = {}
        for n in plugins.enabled_nodes(nodes):
            if not n.get('isConnected'):
                cur[n['uuid']] = prev.get(n['uuid']) or now
                if n['uuid'] not in prev:
                    self.clients.mark(prof, now)     # пока люди не разошлись — запомнить, кто где был
        if cur != prev:
            self.put(key, cur)

    # ───────── связь нод с панелью ─────────
    async def node_links(self, prof: dict, nodes: list, now: float) -> None:
        """Нода без связи с панелью дольше NODE_DOWN — сообщение (все такие ноды группы одним сообщением);
        вернулась — ещё одно. Ноды, по которым идёт задача бота (обновление, смена IP), не трогаем."""
        key = f'ap:linktold:{prof["id"]}'
        told = self.get(key)  # uuid → {name, since}
        off = self.get(f'ap:off:{prof["id"]}')
        busy = {j['data'].get('node_uuid') for j in self.store.active_jobs() if j['profile_id'] == prof['id']}
        by_uuid = {n['uuid']: n for n in plugins.enabled_nodes(nodes)}
        down = [by_uuid[u] for u, since in off.items()
                if u in by_uuid and u not in told and u not in busy and now - since >= NODE_DOWN]
        back = [(u, x) for u, x in told.items() if u not in off]  # снова на связи, выключена или удалена
        if not down and not back:
            return
        for n in down:
            told[n['uuid']] = {'name': n.get('name', ''), 'since': off[n['uuid']]}
        for u, _ in back:
            told.pop(u, None)
        self.put(key, told)
        g = html.escape(prof.get('name', ''))
        for n in down:
            self.clients.follow(prof, n)
        if down:
            names = ', '.join(f'<b>{html.escape(n.get("name", ""))}</b>' for n in down[:15])
            more = f' и ещё {len(down) - 15}' if len(down) > 15 else ''
            head = '🔴 Нода потеряла связь с панелью' if len(down) == 1 else f'🔴 {len(down)} нод потеряли связь с панелью'
            notes = await self.lux_down(prof, down, len(by_uuid))
            await self.say(prof, f'{head} · {g}\n{names}{more}\n\n' + ''.join(f'{x}\n' for x in notes) + ('\n' if notes else '')
                                 + f'Больше {NODE_DOWN // 60} мин без связи' + ('' if len(notes) == len(down) else ': сервер выключен, завис или до него нет сети') +
                                 '. Пользователи этих нод, скорее всего, без VPN.', self.button(),
                           type_='node.down', about=[about(prof, n.get('name', ''), f'нет связи с панелью больше {NODE_DOWN // 60} мин', new=True) for n in down])
        if back:
            parts = []
            for u, x in back[:15]:
                state = 'снова на связи' if u in by_uuid and by_uuid[u].get('isConnected') else 'убрана или выключена'
                parts.append(f'<b>{html.escape(x.get("name", ""))}</b> — {state}, не было ~{max(1, int((now - x["since"]) // 60))} мин')
            await self.say(prof, f'🟢 Связь с панелью · {g}\n' + '\n'.join(parts), type_='node.up',
                           about=[about(prof, x.get('name', ''), 'снова на связи с панелью', end=True) for _, x in back])

    async def node_versions(self, prof: dict, nodes: list) -> None:
        """Сменилась версия ноды или Xray (обновили руками, ботом или в панели) — одним сообщением на группу."""
        key = f'ap:ver:{prof["id"]}'
        prev = self.get(key)
        cur, changes = {}, []
        for n in nodes:
            nv, xv = up.node_version(n), up.xray_version(n)
            if not nv and not xv:  # нода офлайн — панель версий не знает, прежние помним
                if n['uuid'] in prev:
                    cur[n['uuid']] = prev[n['uuid']]
                continue
            cur[n['uuid']] = [nv, xv]
            old = prev.get(n['uuid'])
            if old and old != [nv, xv]:
                what = [f'нода {old[0] or "?"} → {nv}' if old[0] != nv else '', f'Xray {old[1] or "?"} → {xv}' if old[1] != xv else '']
                changes.append(f'<b>{html.escape(n.get("name", ""))}</b>: ' + ', '.join(x for x in what if x))
        if cur != prev:
            self.put(key, cur)
        if changes:
            await self.say(prof, f'🆕 Новые версии · {html.escape(prof.get("name", ""))}\n' + '\n'.join(changes[:20]),
                           type_='node.version')

    # ───────── перезапуск и обновление панели ─────────
    async def panel_changes(self, prof: dict) -> None:
        """Версия панели сменилась — «панель обновилась»; аптайм стал меньше прежнего — «перезапустилась»."""
        key = f'ap:panel:{prof["id"]}'
        prev = self.get(key)
        pl = self.panel(prof)
        ver = await asyncio.to_thread(up.panel_version, pl)
        try:
            stats = await asyncio.to_thread(pl.call, 'GET', '/api/system/stats')
            uptime = float(stats.get('uptime')) if isinstance(stats, dict) and stats.get('uptime') is not None else None
        except (engine.StepError, TypeError, ValueError):
            uptime = None
        cur = {'ver': ver or prev.get('ver', ''), 'uptime': uptime, 'at': time.time()}
        self.put(key, cur)
        if not prev:
            return
        g = html.escape(prof.get('name', ''))
        if ver and prev.get('ver') and ver != prev['ver']:
            await self.say(prof, f'⬆️ <b>Панель «{g}» обновилась</b>: {html.escape(prev["ver"])} → {html.escape(ver)}.\n\n'
                                 'Ноды обновляйте под её ветку — «Обновление нод» в группе подскажет версию.', type_='panel.version')
        elif uptime is not None and prev.get('uptime') is not None and uptime + 60 < prev['uptime'] + (cur['at'] - prev.get('at', cur['at'])):
            await self.say(prof, f'🔄 <b>Панель «{g}» перезапустилась</b> — работает {max(1, int(uptime // 60))} мин.', type_='panel.restart')

    def load_hour(self, pid: int, uuid: str, smp: dict, hist: list | None, now: float) -> None:
        """Замер — в почасовую историю; диск (и всё, чего не дала панель) — из последнего замера по SSH."""
        from . import loadstat
        key, ssh = f'ap:hload:{pid}:{uuid}', self.get(f'ap:load:{pid}:{uuid}')
        fresh = {k: ssh.get(k) for k in ('cpu', 'mem', 'disk')} if now - (ssh.get('at') or 0) < 40 * 60 else {}
        hours = self.get(key).get('hours')
        self.put(key, {'hours': loadstat.add(loadstat.seed(hist) if hours is None else hours, {**fresh, **smp}, now)})

    def load_report(self, pid: int, uuid: str, tz: int) -> dict:
        from . import loadstat
        now = self.load_of(pid, uuid, hist=True)
        hist = now.pop('hist', None) or []
        res = {**loadstat.report(hist, self.get(f'ap:hload:{pid}:{uuid}').get('hours') or [], now, tz), 'cause': memcause.verdict(hist, now, now.get('at') or time.time())}
        if 'auto' in res['cause']['fix']:      # память копилась сама: «предел по людям» из такой истории — неправда
            res['notes']['mem'], res['levels']['mem'] = res['notes']['mem'][:1], []
        return res

    async def mem_guard(self, prof: dict, n: dict, now: float) -> None:
        """Память держится на пределе, и держит её Xray — перезапустить его: с 3 до 6 утра, а от 96% сразу. Не чаще раза в 12 часов.
        Не помогло — неделю не трогаем: значит, дело не в нём."""
        pid, u = prof['id'], n['uuid']
        key = f'ap:memfix:{pid}:{u}'
        st, s = self.get(key), self.load_of(pid, u, hist=True)
        mem, up, who = s.get('mem'), s.get('xray_up'), f'<b>{html.escape(n.get("name") or "")}</b> · {html.escape(prof["name"])}'
        if st.get('wait') and now - st['at'] >= 15 * 60:
            st.pop('wait')
            left = mem is not None and st['was'] - mem
            if mem is not None and left < 10:
                st['skip'] = now + 7 * 86400
                await self.say(prof, f'🧠 {who}\nперезапуск Xray память не освободил: было {st["was"]}%, стало {mem}%. Значит, дело не в нём, неделю больше не перезапускаю. '
                                     'Что её занимает — в карточке ноды, нажмите на нагрузку.', type_='node.load')
            elif mem is not None:
                await self.say(prof, f'🧠 {who}\nXray занял память, перезапустил его: было {st["was"]}%, стало {mem}%. Связь прервалась на несколько секунд.', type_='node.load')
            self.put(key, st)
            return
        c = auto_cfg(prof)
        if not c['mem_restart'] or st.get('wait') or mem is None or up is None or up < 6 * 3600 or not n.get('isConnected'):
            return
        last = [x['mem'] for x in (s.get('hist') or [])[-3:] if x.get('mem') is not None]
        parts, total = s.get('parts') or {}, s.get('mem_total')
        if len(last) < 3 or min(last) < HIGH['mem'] or now - (st.get('at') or 0) < 12 * 3600 or now < (st.get('skip') or 0):
            return
        if parts and total and parts.get('xray', 0) + parts.get('sock', 0) < .3 * total:       # держит не он
            return
        if not (min(last) >= 96 or 3 <= local_now(c['tz'], now).hour < 6) or self.osup.busy(pid, u):
            return
        await asyncio.to_thread(self.panel(prof).call, 'POST', f'/api/nodes/{u}/actions/restart', {'forceRestart': True})
        self.put(key, {'at': now, 'was': round(sum(last) / 3), 'wait': True})

    def load_of(self, pid: int, uuid: str, hist: bool = False) -> dict:
        """Нагрузка ноды: замер по SSH (точный процессор, диск, предупреждения) и/или из панели (чаще, без SSH).
        Текущие значения — из более свежего, история — из панели, если она есть."""
        s, p = self.get(f'ap:load:{pid}:{uuid}'), self.get(f'ap:pload:{pid}:{uuid}')
        if not s and not p:
            return {}
        out = {k: s.get(k) for k in ('cpu', 'mem', 'mem_total', 'disk', 'disk_total', 'disk_free', 'rx', 'tx', 'at', 'cores', 'parts', 'conns', 'xray_up')} | {'parts_at': s.get('at') if s.get('parts') else None, 'disk_at': s.get('at') if s.get('disk') is not None else None, 'hot': hot(s) if s else [], 'error': s.get('error')}
        if p and (not s or s.get('cpu') is None or (p.get('at') or 0) > (s.get('at') or 0)):
            out.update({k: p.get(k) for k in ('cpu', 'mem', 'mem_total', 'rx', 'tx', 'at', 'cores', 'xray_up') if p.get(k) is not None})
        ph = p.get('hist') or []
        out['source'] = 'panel' if len(ph) >= 2 or not s else 'ssh'
        if hist:
            out['hist'] = ph if out['source'] == 'panel' else (s.get('hist') or [])
        return out

    # ───────── аренда ─────────
    async def rent(self, prof: dict) -> dict:
        """Серверы группы в Bobr Cloud: срок, автопродление, цена; баланс покупателя."""
        bc = bcloud_from(self.store, buyer_of(self.store, prof))
        bc.RETRY_FOR = 8
        mine = {}
        for d in svc.bot_jobs_by_ip(self.store, prof['id']).values():
            if d.get('server_id'):
                mine[int(d['server_id'])] = d
        servers = [x for x in await bc.servers() if int(x['id']) in mine] if mine else []
        bal = await bc.balance()
        now = dt.datetime.now(dt.timezone.utc)
        out = []
        for x in servers:
            exp = None
            if x.get('expires_at'):
                try:
                    exp = dt.datetime.fromisoformat(x['expires_at'].replace('Z', '+00:00'))
                    if exp.tzinfo is None:
                        exp = exp.replace(tzinfo=dt.timezone.utc)
                except ValueError:
                    exp = None
            d = mine[int(x['id'])]
            out.append({'id': int(x['id']), 'name': x.get('name') or '', 'ip': x.get('ip') or '', 'domain': d.get('domain', ''),
                        'flag': x.get('flag') or d.get('flag', ''), 'price_kop': int(x.get('price_kop') or 0),
                        'auto_renew': x.get('auto_renew'), 'expires_at': x.get('expires_at'),
                        'days_left': round((exp - now).total_seconds() / 86400, 1) if exp else None})
        out.sort(key=lambda x: (x['days_left'] is None, x['days_left'] or 0))
        return {'servers': out, 'balance_kop': bal, 'buyer': prof.get('owner_label') or 'ваш аккаунт', 'forecast': forecast(out, bal)}

    async def lux_account(self, who: str, h) -> tuple[float, list[dict], dict | None]:
        """(когда, серверы, баланс) аккаунта хостера; минуту — из памяти. Баланс не ответил — None, серверы — LuxError."""
        from . import hosters
        now, key = time.time(), (h.PRE, hosters.key(self.store, who, h))
        hit = self._lux.get(key)
        if not hit or now - hit[0] > 60:
            c = h(key[1])
            srv, bal = await asyncio.gather(c.servers(), c.balance(), return_exceptions=True)
            if isinstance(srv, BaseException):
                raise srv
            self._lux = {k: v for k, v in self._lux.items() if now - v[0] < 60}
            hit = self._lux[key] = (now, srv, None if isinstance(bal, BaseException) else bal)
        return hit

    async def lux_money(self, who: str, only=None) -> list[dict]:
        """Баланс и прогноз по каждому подключённому хостеру: [{h, name, cabinet, balance, forecast} | {…, error}]."""
        from . import hosters, luxhost as lx

        async def one(h):
            out = {'h': h.PRE.rstrip('-'), 'name': h.NAME, 'cabinet': h.CABINET, 'balance': '', 'forecast': None, 'error': ''}
            try:
                _, srv, bal = await self.lux_account(who, h)
            except lx.LuxError as e:
                return {**out, 'error': str(e)}
            if not bal:
                return {**out, 'error': f'{h.NAME} не сообщил баланс'}
            return {**out, 'balance': bal['text'], 'forecast': account_forecast([lx.view(s) for s in srv], bal)}
        return list(await asyncio.gather(*(one(h) for h in hosters.mine(self.store, who) if only is None or h in only)))

    async def lux_rent(self, prof: dict) -> dict:
        """Серверы LuxHost и TurtleGuard, на которых стоят ноды группы: {servers, error}. Ключ — того, кто ведёт группу:
        в группах пользователей — их собственный."""
        from . import hosters, luxhost as lx
        from .monitor import resolve_all
        who = self.lux_who(prof)
        on = hosters.mine(self.store, who)
        if not on:
            return {'servers': [], 'error': ''}
        now = time.time()

        def load(h):
            return self.lux_account(who, h)
        try:
            nodes, _ = await CACHE.get(prof, 'nodes')
        except engine.StepError as e:
            return {'servers': [], 'error': str(e)}
        got, bad, out = await asyncio.gather(*map(load, on), return_exceptions=True), [], []
        dns = await asyncio.to_thread(resolve_all, {n.get('address') or '' for n in nodes}) if any(isinstance(x, tuple) for x in got) else {}
        for hit in got:   # один хостер молчит — серверы другого всё равно показываем
            if isinstance(hit, lx.LuxError):
                bad.append(str(hit))
            elif isinstance(hit, BaseException):
                raise hit
            else:
                out += lx.link(hit[1], nodes, dns, hit[2], now)
        for x in out:  # хостер известен точно — подписываем, если не подписан вручную
            for a in x['addrs']:
                for k, v in ((f'hoster:{prof["id"]}:{a}', x['hoster']), (f'hosterurl:{prof["id"]}:{a}', x['cabinet'])):
                    if not self.store.get(k):
                        self.store.set(k, v)
        return {'servers': sorted(out, key=lambda x: (x['days_left'] is None, x['days_left'] or 0)), 'error': '. '.join(bad)}

    async def rent_why(self, prof: dict, addr: str) -> str:
        """Почему лёг сервер ноды: rent — кончилась аренда, off — выключен у хостера, host — оплачен и включён, значит, сбой у хостера;
        '' — сервер не из Bobr Cloud и не из LuxHost."""
        self.lux_forget()
        x = next((x for x in (await self.lux_rent(prof))['servers'] if addr in x['addrs']), None)
        if x:
            return {'unpaid': 'rent', 'off': 'off', 'on': 'host'}.get(x['state'], '')
        d = svc.bot_jobs_by_ip(self.store, prof['id']).get(addr) or {}
        if not d.get('server_id'):
            return ''
        s = next((s for s in (await self.rent(prof))['servers'] if s['id'] == int(d['server_id'])), None)
        if s is None or s['days_left'] is not None and s['days_left'] <= 0:
            return 'rent'
        return 'host'

    async def lux_down(self, prof: dict, down: list, total: int) -> list[str]:
        """Почему нода пропала — по данным LuxHost, строкой на ноду. Разрешено в настройках группы — завис или выключен:
        перезапускаем, не чаще раза в LUX_FIX_EVERY. Пропали все ноды сразу — дело, скорее всего, в панели, серверы не трогаем."""
        from . import hosters, luxhost as lx
        self.lux_forget()
        try:
            rows = (await asyncio.wait_for(self.lux_rent(prof), 40))['servers']
        except asyncio.TimeoutError:
            return []
        out = []
        for n in down:
            x = next((x for x in rows if n.get('address') in x['addrs']), None)
            if not x:
                continue
            sid, kind = hosters.split(x['id'])[1], x['state']
            text = {'on': 'сервер включён, но по сети не отвечает', 'off': 'сервер выключен'}.get(kind, 'сервер ' + x['state_text'])
            ssh = svc.node_ssh(self.store, self.runner, prof['id'], n['uuid'], n['address']) or {}
            alive = kind == 'on' and await port_open(x['ip'], int(ssh.get('port') or 22))
            if alive:
                text = 'сервер включён и отвечает — не работает сама нода'
            elif kind in ('on', 'off') and auto_cfg(prof)['lux_restart'] and not (total > 1 and len(down) == total):
                k = f'ap:luxfix:{sid}'
                if self.get(k).get('stopped'):
                    text += ' (вы выключили его сами)'
                elif time.time() - float(self.get(k).get('at') or 0) > LUX_FIX_EVERY:
                    self.put(k, {'at': time.time()})
                    try:
                        c, _ = hosters.client(self.store, self.lux_who(prof), x['id'])
                        await c.power(sid, c.HUNG if kind == 'on' else 'start')
                        text += ' — ' + ('перезапускаю' if kind == 'on' else 'включаю') + ', обычно хватает пары минут'
                    except lx.LuxError as e:
                        text += f' — перезапустить не вышло: {html.escape(str(e))}'
                else:
                    text += ' — недавно уже перезапускал, больше сам не трогаю'
            elif kind in ('on', 'off'):
                text += ' — ' + ('перезапустить' if kind == 'on' else 'включить') + ' можно в карточке ноды'
            out.append(f'🖥 {html.escape(n.get("name", ""))}: {text}.')
        return out

    def lux_who(self, prof: dict) -> str:
        return svc.lux_who(self.store, prof, self.access.admins if self.access is not None else ())

    def lux_forget(self) -> None:
        self._lux = {}

    async def check_lux(self, prof: dict) -> None:
        """Скоро конец аренды в LuxHost: предупредить за 3 дня, за день и когда срок вышел."""
        for x in (await self.lux_rent(prof))['servers']:
            if not x['risk']:
                continue
            left = x['days_left']
            stage = 3 if left is None or left <= 0 else 2 if left <= 1 else 1
            k = f'ap:rent:{x["id"]}'
            st = self.get(k)
            if st.get('stage', 0) >= stage and st.get('exp') == x['expires_at']:
                continue
            self.put(k, {'stage': stage, 'exp': x['expires_at']})
            when = f'осталось {engine.days_ru(max(0, int(left)))}: ' if left is not None and left > 0 else ''
            await self.say(prof, f'💳 <b>{"Скоро конец аренды" if when else "Сервер отключают"}</b> · {x["hoster"]} · {html.escape(prof["name"])}\n'
                                 f'{html.escape(x["node"] or x["name"])} · <code>{x["ip"]}</code> — {when}{html.escape(x["risk"])}.\n\n'
                                 f'Продлить можно в «Аренде» группы, пополнить баланс — в кабинете {x["hoster"]}.', self.pay_button(x['hoster'], x['cabinet']), type_='money.rent')

    @staticmethod
    def rent_risks(r: dict) -> list[dict]:
        """Серверы, которые кончатся в ближайшие дни и сами не продлятся (выключено или не хватит денег)."""
        soon = [x for x in r['servers'] if x['days_left'] is not None and x['days_left'] <= RENT_DAYS]
        need = sum(x['price_kop'] for x in soon if x['auto_renew'] is not False)
        out = []
        for x in soon:
            if x['auto_renew'] is False:
                out.append({**x, 'why': 'автопродление выключено'})
            elif r['balance_kop'] < need:
                out.append({**x, 'why': f'на балансе {r["balance_kop"] // 100} ₽, на продление нужно {need // 100} ₽'})
        return out

    # ───────── списки сканеров в плагине нод ─────────
    async def refresh_presets(self) -> None:
        """Раз в сутки — свежие списки включённых пресетов входящих. Меняется список — плагин обновляется
        и рассылается нодам; не скачался — оставляем прежний и пробуем завтра."""
        lists: dict[str, list[str] | None] = {}
        for prof in self.profiles():
            key = f'plug:{prof["id"]}'
            mem = self.get(key)
            for pid, old in list((mem.get('ingress') or {}).items()):
                if pid not in plugins.INGRESS_PRESETS:
                    continue
                if pid not in lists:
                    try:
                        from .services import own_ips
                        lists[pid] = await asyncio.to_thread(lambda: plugins.fetch_preset(pid, keep=own_ips(self.store)))
                    except plugins.PluginError as e:
                        log.info('preset %s: %s', pid, e)
                        lists[pid] = None
                fresh = lists[pid]
                if not fresh or set(fresh) == set(old or []):
                    continue
                try:
                    await asyncio.to_thread(plugins.apply_preset, self.panel(prof), mem, 'ingress', pid, True, fresh)
                except (engine.StepError, plugins.PluginError) as e:
                    log.info('preset %s group %s: %s', pid, prof['id'], e)
                    continue
                self.put(key, mem)
                log.info('preset %s group %s: %d → %d', pid, prof['id'], len(old or []), len(fresh))

    # ───────── новая версия бота ─────────
    async def check_panel_release(self) -> dict | None:
        """Новый релиз панели Remnawave — разбор на русском: что поменялось, не сломает ли бота и интеграции, обновлять
        ли ноды. Администраторам — один раз на релиз (новее их панелей); владельцам своих групп — по их группе,
        от версии их панели. Без ключа нейросети — пункты изменений и проверка на «breaking»."""
        from . import panelwatch as pw
        try:
            rels = await asyncio.to_thread(pw.releases)
        except Exception as e:  # noqa: BLE001 — GitHub недоступен: проверим в следующий раз
            log.info('panel releases: %s', e)
            return None
        if not rels:
            return None
        latest = rels[0]['tag']
        ver_of: dict[int, str] = {}
        for prof in self.profiles():
            try:
                ver_of[prof['id']] = await asyncio.to_thread(up.panel_version, self.panel(prof))
            except Exception:  # noqa: BLE001
                ver_of[prof['id']] = ''
        member = lambda p: bool(self.access and p.get('created_by') and self.access.member(int(p['created_by'])))  # noqa: E731
        admin_vers = list(dict.fromkeys(v for p in self.profiles() if not member(p) and (v := ver_of.get(p['id']))))
        st = self.get(pw.KEY)
        out = None
        rel = pw.newer(rels, st.get('tag', ''), admin_vers)
        if rel:
            floor = max([v for v in admin_vers + [st.get('tag', '')] if pw.semver(v)], key=pw.semver, default='')
            got = await pw.report(self.store, rels, floor, admin_vers)
            if got:
                rel, out = got
                self.put(pw.KEY, {'tag': latest, 'at': int(time.time()), 'report': out, 'versions': admin_vers, 'url': rel['url']})
                await self.notify.emit('panel.release', pw.text(rel, out, admin_vers))
        elif not st.get('tag'):  # первый запуск — запомнить, о прошлых релизах не сообщать
            self.put(pw.KEY, {'tag': latest, 'at': int(time.time())})
        for prof in self.profiles():  # свои группы пользователей: у них свои панели и свои версии
            v = ver_of.get(prof['id'])
            key = f'ap:prel:{prof["id"]}'
            if not member(prof) or not pw.semver(v) or pw.semver(v) >= pw.semver(latest) or self.get(key).get('tag') == latest:
                continue
            got = await pw.report(self.store, rels, v, [v])
            if got:
                self.put(key, {'tag': latest, 'at': int(time.time())})
                await self.notify.emit('panel.release_group', pw.text(got[0], got[1], [v]).replace(
                    '📣 <b>Вышла панель Remnawave', f'📣 <b>{html.escape(prof.get("name", ""))}: вышла панель Remnawave', 1), prof)
        return out

    async def check_new_version(self) -> None:
        """Вышла версия, прошедшая тесты, — один раз сказать администраторам с кнопками «сейчас» и «ночью»."""
        if not self.data_dir:
            return
        from . import selfupdate as su
        rem = await su.check_remote(self.data_dir)
        mark = rem['sha'] or rem['version']  # без API GitHub коммита не знаем — помним по версии
        if rem['state'] != 'ready' or not mark or self.store.get('ap:newver') == mark:
            return
        self.store.set('ap:newver', mark)
        c = su.cfg(self.store)
        lines = [f'🆕 <b>Вышла версия {html.escape(rem["version"] or rem["sha"])}</b>' + (f' (у вас {html.escape(rem["current"])})' if rem['current'] else '')]
        for r in rem['changes'][:3]:
            lines.append(f'\n<b>{html.escape(r["version"])} — {html.escape(r["title"])}</b>')
            lines += [f'{su.KIND_MARK.get(i.get("kind"), "•")} {html.escape(i["text"])}' for i in r.get('items', [])[:5]]
        lines.append('\n' + (f'Обновлюсь сам ночью в {c["hour"]:02d}:00.' if c['on'] else 'Автообновление выключено.'))
        rows = [[InlineKeyboardButton(text='⬆️ Обновить сейчас', callback_data='upd:now')]]
        if not c['on']:
            rows[0].append(InlineKeyboardButton(text=f'🌙 Ночью в {c["hour"]:02d}:00', callback_data='upd:night'))
        await self.notify.emit('system.update_available', '\n'.join(lines), markup=InlineKeyboardMarkup(inline_keyboard=rows))

    # ───────── уборка: серверы без нод и давно мёртвые ноды ─────────
    def paid_servers(self, pid: int) -> dict[int, dict]:
        """Серверы Bobr Cloud, купленные ботом для группы и ещё не удалённые: server_id → сведения по всем его задачам.

        По одному серверу задач бывает несколько: неудачная установка, повтор на том же сервере, смена IP, обновление.
        Решает не одна (раньше — самая старая) задача, а все вместе:
        _status — 'done', если хоть одна установка на нём удалась; _jobs — все задачи; uuids/addrs — чем он был в панели."""
        now, out = time.time(), {}
        for j in self.store.jobs(5000, include_hidden=True):  # новые сначала
            d = j['data']
            if j['profile_id'] != pid or not d.get('server_id') or j['status'] not in ('done', 'failed'):
                continue
            sid = int(d['server_id'])
            x = out.get(sid)
            if x is None:
                x = out[sid] = {**d, '_job': None, '_jobs': [], '_status': 'failed', '_age': None,
                                '_bought': False, '_removed': False, 'uuids': [], 'addrs': []}
            x['_jobs'].append(j['id'])
            x['_removed'] = x['_removed'] or bool(d.get('removed'))
            if d.get('node_uuid') and d['node_uuid'] not in x['uuids']:
                x['uuids'].append(d['node_uuid'])
            for a in (d.get('ip'), d.get('domain'), d.get('new_ip'), *(d.get('domains') or [])):
                a = (a or '').strip().lower()
                if a and a not in x['addrs']:
                    x['addrs'].append(a)
            if j['status'] == 'done':
                x['_status'] = 'done'
            if d.get('kind') in svc.SERVICE_KINDS:  # работа по уже стоящей ноде — покупкой не считается
                continue
            if not x['_bought']:  # самая свежая покупка/установка: её данные и возраст
                x.update({k: v for k, v in d.items() if k not in ('uuids', 'addrs')})
                x['_bought'], x['_job'], x['_age'] = True, j['id'], now - (j.get('updated_at') or 0)
        return {sid: x for sid, x in out.items() if x['_bought'] and not x['_removed']}

    @staticmethod
    def _uuid_owner(paid: dict[int, dict], store: Store, pid: int) -> dict[str, int]:
        """Чья нода: UUID → сервер. Нода могла переехать на другой сервер — тогда она за тем, чья задача новее."""
        own: dict[str, tuple[int, int]] = {}
        for sid, d in paid.items():
            for u in d['uuids']:
                jid = max(d['_jobs'])
                if u not in own or jid > own[u][0]:
                    own[u] = (jid, sid)
        return {u: sid for u, (_, sid) in own.items()}

    def _match_node(self, sid: int, srv_ip: str, d: dict, rec: dict, by_uuid: dict, owner: dict,
                    linked: dict, by_addr: dict, resolved: dict) -> tuple[str, str]:
        """Какая нода панели стоит на этом сервере: (uuid, чем доказано) или ('', '').
        От надёжного к косвенному: запомненная связь → UUID из задач → связь, указанная руками →
        IP сервера (прямо или через A-запись домена ноды) → домен/IP из задач, если он не ведёт на другой сервер."""
        if rec.get('uuid') in by_uuid and owner.get(rec['uuid'], sid) == sid:
            return rec['uuid'], 'uuid'
        for u in d['uuids']:
            if u in by_uuid and owner.get(u) == sid:
                return u, 'uuid'
        for u, s in linked.items():
            if s == sid and u in by_uuid:
                return u, 'link'
        if srv_ip:
            if srv_ip in by_addr:
                return by_addr[srv_ip], 'ip'
            for host, ips in resolved.items():
                if srv_ip in ips and host in by_addr:
                    return by_addr[host], 'dns'
        for a in d['addrs']:
            if a in by_addr:
                ips = resolved.get(a)
                if engine.is_ip(a) or not ips or not srv_ip or srv_ip in ips:
                    return by_addr[a], 'addr'
        return '', ''

    async def cleanup(self, prof: dict, now: float | None = None) -> dict:
        """Что можно убрать: оплаченные серверы, на которых нет ноды панели (установка не удалась, ноду удалили руками),
        и включённые ноды без связи дольше DEAD_DAYS. Сами ничего не удаляем — только список.

        Связь «сервер ↔ нода» хранится в журнале ap:srv:{группа}: как только нода найдена (по UUID, IP, A-записи),
        её UUID запоминается, и дальше смена адреса или домена ноду не «теряет». Сервер попадает в список, только если
        ноды на нём не видно непрерывно CLEAN_CONFIRM — разовый сбой панели или DNS ничего не решает."""
        now = now if now is not None else time.time()
        pid = prof['id']
        nodes, _ = await CACHE.get(prof, 'nodes', stale_ok=False)
        by_uuid = {n['uuid']: n for n in nodes if n.get('uuid')}
        by_addr = {(n.get('address') or '').strip().lower(): n['uuid'] for n in nodes if n.get('uuid') and n.get('address')}
        busy = {j['data'].get('server_id') for j in self.store.active_jobs()}
        busy |= {r['server_id'] for r in self.store.relays() if r.get('server_id')}  # сервер стал мостом — он нужен
        busy = {str(b) for b in busy if b}
        paid = self.paid_servers(pid)
        servers = []
        if paid:
            from .monitor import resolve_all
            owner = self._uuid_owner(paid, self.store, pid)
            linked = {}
            for u in by_uuid:
                try:
                    if self.store.get(f'node_srv:{pid}:{u}'):
                        linked[u] = int(self.store.get(f'node_srv:{pid}:{u}'))
                except ValueError:
                    pass
            hosts = set(by_addr) | {a for d in paid.values() for a in d['addrs']}
            resolved = await asyncio.to_thread(resolve_all, hosts)
            bc = bcloud_from(self.store, buyer_of(self.store, prof))
            bc.RETRY_FOR = 8
            book_key = f'ap:srv:{pid}'
            book = self.get(book_key)
            alive = set()
            for x in await bc.servers():
                sid = int(x['id'])
                d = paid.get(sid)
                if not d or x.get('status') == 'deleted':
                    continue
                alive.add(str(sid))
                rec = book.get(str(sid)) or {}
                srv_ip = (x.get('ip') or '').strip()
                uuid, how = self._match_node(sid, srv_ip, d, rec, by_uuid, owner, linked, by_addr, resolved)
                if uuid:
                    book[str(sid)] = {'uuid': uuid, 'how': how, 'seen': int(now), 'ip': srv_ip}
                    continue
                if 'miss' not in rec:
                    rec = {**rec, 'miss': int(now)}
                book[str(sid)] = rec
                if (d['_age'] < CLEAN_GRACE or str(sid) in busy or now - rec['miss'] < CLEAN_CONFIRM):
                    continue
                if rec.get('seen'):
                    why = f'нода пропала из панели {dt.datetime.fromtimestamp(rec["seen"]).strftime("%d.%m")}'
                elif d['_status'] == 'failed':
                    why = 'установка не удалась'
                else:
                    why = 'ноды нет в панели'
                servers.append({'id': sid, 'name': d.get('domain') or x.get('name') or '', 'ip': srv_ip or d.get('ip', ''),
                                'flag': x.get('flag') or d.get('flag', ''), 'price_kop': int(x.get('price_kop') or 0),
                                'why': why, 'missing_since': rec['miss']})
            self.put(book_key, {k: v for k, v in book.items() if k in alive})
        off = self.get(f'ap:off:{pid}')
        by_srv_addr = {}
        for sid, d in paid.items():
            for a in (d.get('ip'), d.get('domain')):
                if a:
                    by_srv_addr[a] = sid
        dead = []
        for n in plugins.enabled_nodes(nodes):
            since = off.get(n['uuid'])
            if n.get('isConnected') or not since or now - since < DEAD_DAYS * 86400:
                continue
            dead.append({'uuid': n['uuid'], 'name': n.get('name', ''), 'address': n.get('address', ''),
                         'days': int((now - since) // 86400), 'server_id': by_srv_addr.get(n.get('address'))})
        return {'servers': servers, 'dead': dead, 'waste_kop': sum(x['price_kop'] for x in servers)}

    async def delete_server(self, prof: dict, sid: int, log_line=lambda t: None) -> dict:
        """Удалить сервер группы в Bobr Cloud, его ноду, хосты и A-запись — как при удалении в самом Bobr Cloud."""
        d = self.paid_servers(prof['id']).get(int(sid))
        if not d:
            raise ValueError('Это не сервер, купленный ботом для этой группы')
        bc = bcloud_from(self.store, d.get('buyer') or buyer_of(self.store, prof))
        bc.RETRY_FOR = 8
        await bc.delete(int(sid))
        res = {'nodes': 0, 'hosts': 0, 'dns': 0}
        if d.get('ip') or d.get('domain'):
            from .runner import cf_token_of
            try:
                res = await asyncio.to_thread(engine.remove_node, {**prof, 'cf_token': cf_token_of(self.store, prof)},
                                              d.get('ip', ''), d.get('domain', ''), log_line,
                                              d.get('node_uuid') or '', svc.bridge_entries(self.store, prof['id']),
                                              d.get('entry_ips') or self.store.entry_ips(prof['id'], d.get('node_uuid') or ''))
            except engine.StepError as e:  # панель недоступна — ноду уберёт сверка с Bobr Cloud
                log_line(f'панель: {e}')
        for jid in d['_jobs']:  # все задачи этого сервера — иначе старая «всплывёт» в уборке
            self.store.patch_job_data(jid, removed=True, removed_at=int(time.time()))
        self.store.update_job(d['_job'], hidden=1)
        book = self.get(f'ap:srv:{prof["id"]}')
        if book.pop(str(int(sid)), None) is not None:
            self.put(f'ap:srv:{prof["id"]}', book)
        CACHE.drop(prof['id'])
        return res

    async def report_cleanup(self, now: float | None = None) -> None:
        """Нашлось что убрать — пишем сразу; тот же список — не чаще раза в неделю."""
        now = now if now is not None else time.time()
        for prof in self.profiles():
            try:
                c = await self.cleanup(prof, now)
            except (engine.StepError, BcloudError) as e:
                log.info('cleanup %s: %s', prof['id'], e)
                continue
            key = f'ap:clean:{prof["id"]}'
            fp = sorted([f's{x["id"]}' for x in c['servers']] + [f'n{x["uuid"]}' for x in c['dead']])
            st = self.get(key)
            if not fp:
                if st:
                    self.put(key, {})
                continue
            if st.get('fp') == fp and now - st.get('at', 0) < CLEAN_REMIND:
                continue
            self.put(key, {'fp': fp, 'at': now})
            lines = [f'🧹 <b>Можно убрать · {html.escape(prof.get("name", ""))}</b>']
            if c['servers']:
                lines.append(f'\nОплачиваются, но нод в панели нет — {c["waste_kop"] // 100} ₽/мес впустую:')
                lines += [f'• {html.escape(x["flag"])} {html.escape(x["name"])} — {x["why"]}, {x["price_kop"] // 100} ₽/мес' for x in c['servers'][:10]]
            if c['dead']:
                lines.append(f'\nНоды без связи больше {DEAD_DAYS} дней:')
                lines += [f'• {html.escape(x["name"])} — {engine.days_ru(x["days"])}' for x in c['dead'][:10]]
            lines.append('\nУдалить можно в панели управления: группа → «Уборка».')
            await self.say(prof, '\n'.join(lines), self.button(), type_='money.cleanup')

    async def check_rent(self, now: float | None = None) -> None:
        by_buyer: dict[int, list[tuple[dict, dict]]] = {}
        for prof in self.profiles():
            try:
                await self.check_lux(prof)
            except Exception:  # noqa: BLE001 — LuxHost не должен мешать проверке Bobr Cloud
                log.exception('luxhost rent %s', prof['id'])
            try:
                r = await self.rent(prof)
            except BcloudError as e:
                log.info('autopilot rent %s: %s', prof['id'], e)
                continue
            by_buyer.setdefault(buyer_of(self.store, prof), []).append((prof, r))
            if auto_cfg(prof)['renew'] is True:
                bc = bcloud_from(self.store, buyer_of(self.store, prof))
                for x in r['servers']:
                    if x['auto_renew'] is False:
                        try:
                            await bc.set_autorenew(x['id'], True)
                            x['auto_renew'] = True
                        except BcloudError as e:
                            log.info('autorenew %s: %s', x['id'], e)
            for x in self.rent_risks(r):
                stage = 2 if x['days_left'] <= 1 else 1
                k = f'ap:rent:{x["id"]}'
                st = self.get(k)
                if st.get('stage', 0) >= stage and st.get('exp') == x['expires_at']:
                    continue
                self.put(k, {**({'no': st['no']} if st.get('no') == x['expires_at'] else {}), 'stage': stage, 'exp': x['expires_at']})
                if x['auto_renew'] is False:    # можно продлить кнопкой — это вопрос, а не просто сообщение
                    if st.get('no') != x['expires_at']:
                        await self.decisions.ask_rent(prof, x)
                    continue
                await self.say(prof, f'⏰ <b>Скоро конец аренды</b> · {html.escape(prof["name"])}\n'
                                     f'{x["flag"]} {html.escape(x["domain"] or x["name"])} · <code>{x["ip"]}</code> — '
                                     f'осталось {engine.days_ru(max(0, int(x["days_left"])))}: {html.escape(x["why"])}.\n\n'
                                     'Продлите в «Аренде» группы или пополните баланс Bobr Cloud.', self.button(), type_='money.rent')
        for buyer, items in by_buyer.items():
            await self.balance_warn(buyer, items, now)
        try:
            await self.lux_money_warn(now)
        except Exception:  # noqa: BLE001 — хостер не должен мешать остальным проверкам
            log.exception('hoster balance')

    async def lux_money_warn(self, now: float | None = None) -> None:
        """Денег на счёте LuxHost или TurtleGuard хватит меньше чем на bal_days — одно сообщение в день тому, чей это ключ.
        О серверах с нодами в последние дни уже пишет check_lux, второй раз не повторяем."""
        by: dict[str, list[dict]] = {}
        for prof in self.profiles():
            by.setdefault(self.lux_who(prof), []).append(prof)
        for who, profs in by.items():
            limit = max(auto_cfg(p)['bal_days'] for p in profs)
            if not limit:
                continue
            rows = await self.lux_money(who)
            low = [x for x in rows if x['forecast'] and x['forecast']['days'] is not None and x['forecast']['days'] <= limit]
            if not low:
                continue
            told = {x['id'] for p in profs for x in (await self.lux_rent(p))['servers'] if x['risk']}
            today = local_now(auto_cfg(profs[0])['tz'], now).strftime('%Y-%m-%d')
            for x in low:
                f, key = x['forecast'], f'ap:balwarn:{x["h"]}:{who}'
                if self.store.get(key) == today or f['days'] <= RENT_DAYS and set(f['ids']) & told:
                    continue
                self.store.set(key, today)
                # чужих денег не показываем: счёт администратора — только администраторам
                to = [int(who)] if who else [u for u in dict.fromkeys(u for p in profs for u in self.notify.recipients(p, 'money.balance')) if u in self.notify.admins]
                await self.notify.emit('money.balance',
                                       f'🔭 <b>Денег на {x["name"]} ' + (f'хватит на ~{engine.days_ru(f["days"])}' if f['days'] else 'не хватает на продление уже сейчас') + '</b>\n'
                                       f'На балансе {x["balance"]}. Первым не продлится {html.escape(f["server"])}: не хватит {f["short_text"]}.'
                                       + (f'\n\nПоложите {f["topup_text"]}, и хватит на продления ближайших 30 дней.' if f['topup_text'] else ''),
                                       profs[0], self.pay_button(x['name'], x['cabinet']), to=to)

    async def balance_warn(self, buyer: int, items: list[tuple[dict, dict]], now: float | None = None) -> None:
        """Прогноз по аккаунту Bobr Cloud целиком (все его группы): денег хватит меньше чем на bal_days —
        одно сообщение в день. Последние дни перед концом аренды уже покрывает «Скоро конец аренды»."""
        limit = max((auto_cfg(p)['bal_days'] for p, _ in items), default=0)
        if not limit:
            return
        servers = [x for _, r in items for x in r['servers']]
        f = forecast(servers, items[0][1]['balance_kop'])
        if f['days'] is None or f['days'] > limit or f['days'] <= RENT_DAYS:
            return
        today = local_now(auto_cfg(items[0][0])['tz'], now).strftime('%Y-%m-%d')
        key = f'ap:balwarn:{buyer}'
        if self.store.get(key) == today:
            return
        self.store.set(key, today)
        to = list(dict.fromkeys(u for p, _ in items for u in self.notify.recipients(p, 'money.balance')))
        groups = ', '.join(html.escape(p.get('name', '')) for p, _ in items)
        await self.notify.emit('money.balance',
                               f'🔭 <b>Денег на Bobr Cloud хватит на ~{engine.days_ru(f["days"])}</b> · {groups}\n'
                               f'На балансе {f["balance_kop"] // 100} ₽, продления — {f["monthly_kop"] // 100} ₽ в месяц. '
                               f'Первым не продлится {html.escape(f["server"])}: не хватит {f["need_kop"] // 100} ₽.\n\n'
                               'Пополните баланс — кошелёк в панели управления.', items[0][0], self.button(), to=to)

    # ───────── сервер бота ─────────
    def host_line(self) -> str:
        h = self.hostload
        if not h or not h.now:
            return ''
        n = h.now
        level, why = h.verdict()
        icon = {'ok': '🖥', 'warn': '⚠️', 'bad': '🔥'}[level]
        txt = (f'{icon} <b>Сервер бота</b> — процессор {n.get("cpu", "?")}%, память {n.get("mem", "?")}%, '
               f'диск {n.get("disk", "?")}%')
        return txt + (': ' + html.escape('; '.join(why)) if why else '')

    async def host_alert(self, now: float) -> None:
        """Сервер бота перегружен весь последний час — администраторам, не чаще раза в 12 часов."""
        if not self.hostload:
            return
        level, why = self.hostload.verdict()
        last = float(self.store.get('host_alerted') or 0)
        if level != 'bad' or now - last < REALERT:
            return
        self.store.set('host_alerted', str(now))
        await self.notify.emit('system.host', f'🥵 <b>Серверу бота не хватает ресурсов</b>\n{html.escape("; ".join(why))}.\n\n'
                                              'Возьмите VPS помощнее или перенесите соседей (например, Bobr Cloud) на другой сервер. '
                                              'Подробно — «Нагрузка» в панели управления.', markup=self.button())

    # ───────── утренняя сводка ─────────
    async def summaries(self, now: float) -> None:
        uids = sorted(self.access.admins) + [u['tg_id'] for u in self.store.users() if not u.get('blocked')]
        for uid in uids:
            cfg = summary_cfg(self.store, uid)
            if not cfg['on']:
                continue
            last = self.store.get(f'summary_last:{uid}')
            date = due(cfg['hour'], cfg['tz'], last, None, now)
            if not date:
                continue
            self.store.set(f'summary_last:{uid}', date)
            try:
                await self.send(uid, *await self.brief(uid, now))
            except Exception:  # noqa: BLE001
                log.exception('summary %s', uid)

    async def summary(self, uid: int, now: float | None = None) -> str:
        """Подробная сводка одним текстом."""
        return (await self.collect(uid, now))['full']

    async def brief(self, uid: int, now: float | None = None, inside: bool = False):
        """Короткая сводка: (текст, клавиатура). Подробная — на обороте, кнопкой «За сутки». inside — открыта из меню: с кнопкой «Назад»."""
        from .notify import chunks
        d = await self.collect(uid, now)
        home = [cards.button('🔙 Назад', data='m:main')] if inside else []
        if not d['groups']:
            if d.get('back'):
                d['full'] = '☕ <b>Сводка</b>\n\n🌙 Все ваши группы в фоне — в сводку они не входят. Вернуть можно в панели.'
            return d['full'], cards.rows(home) if inside else self.button()
        text, node = brief_text(d)
        back = chunks(d['full'], 3900)
        tok, asks = cards.token(), d['asks']
        mk = cards.rows([cards.button(f'❓ Разобрать {asks} {cards.plural(asks, "вопрос", "вопроса", "вопросов")}', data='m:asks:s' if inside else 'm:dec', style='primary') if asks else None],
                        [cards.button('🔎 К ноде' if node else '⚙️ Панель', url=self.app_link('node/' + node) if node else (self.app_link('overview') or None)),
                         cards.flip(tok, '📊 За сутки')], [cards.button('🔄 Обновить', data='m:sum')] if inside else [], home)
        extra = [[cards.button('🏠 Главное меню', data='m:main')]] if inside else []
        cards.save(self.store, tok, text, back[0] + ('\n\n… остальное — в панели' if len(back) > 1 else ''), mk, uid=uid, extra=extra)
        return text, mk

    async def collect(self, uid: int, now: float | None = None) -> dict:
        now = now if now is not None else time.time()
        cfg = summary_cfg(self.store, uid)
        profs = self.access.profiles_for(uid)
        head = f'☀️ <b>Сводка BobrNet</b> · {local_now(cfg["tz"], now).strftime("%d.%m")}'
        if not profs:
            return {'full': head + '\n\nГрупп пока нет.', 'groups': [], 'asks': 0}
        gs: list[dict] = []
        tags = await asyncio.to_thread(up.hub_tags)
        blocks = []
        day_ago = now - 86400
        jobs = [j for j in self.store.jobs(2000, include_hidden=True) if j['created_at'] >= day_ago]
        from .notify import background
        back = background(self.store, uid)
        for prof in [p for p in profs if p['id'] not in back]:
            lines = []
            try:
                pl = self.panel(prof)
                nodes, pv = await asyncio.gather(asyncio.to_thread(pl.call, 'GET', '/api/nodes'),
                                                 asyncio.to_thread(up.panel_version, pl))
            except engine.StepError as e:
                gs.append({'name': prof['name'], 'err': True})
                blocks.append(f'📂 <b>{html.escape(prof["name"])}</b> — панель не отвечает: {html.escape(str(e)[:120])}')
                continue
            on = [n for n in nodes if not n.get('isDisabled')]
            conn = [n for n in on if n.get('isConnected')]
            online = sum(int(n.get('usersOnline') or 0) for n in on)
            head_g = f'📂 <b>{html.escape(prof["name"])}</b> — нод {len(on)}, на связи {len(conn)}, онлайн {online}'
            if len(conn) < len(on):
                lines.append('🔌 нет связи: ' + ', '.join(html.escape(n['name']) for n in on if not n.get('isConnected'))[:300])
            bad = [st for st in self.store.mon_all(f'{prof["id"]}:').values() if st.get('status') in ('down', 'repairing', 'gave_up')]
            if bad:
                lines.append('🔴 недоступны из России: ' + ', '.join(
                    html.escape(st.get('name') or st.get('addr', '')) + (' (чиню)' if st['status'] == 'repairing' else '') for st in bad)[:300])
            g = {'name': prof['name'], 'panel': str(prof.get('panel_url') or '').rstrip('/').lower(), 'on': len(on), 'conn': len(conn), 'online': online, 'was': self.online_was(prof['id'], online, now), 'rent': [],
                 'down': [{'name': n['name'], 'ref': f'{prof["id"]}~{n["uuid"]}'} for n in on if not n.get('isConnected')],
                 'ru': [{'name': st.get('name') or st.get('addr', ''), 'fix': st['status'] == 'repairing',
                         'ref': f'{prof["id"]}~{st["uuid"]}' if st.get('uuid') else ''} for st in bad]}
            gs.append(g)
            mine = [j for j in jobs if j['profile_id'] == prof['id']]
            ups = [j for j in mine if j['data'].get('kind') == 'upgrade']
            if ups:
                ok_n = sum(1 for j in ups if j['status'] == 'done')
                lines.append(f'⬆️ обновлено за сутки: {ok_n}' + (f', откатов {len(ups) - ok_n}' if len(ups) > ok_n else ''))
            fixes = [j for j in mine if j['batch'].startswith('mon-') or j['data'].get('kind') == 'reip']
            if fixes:
                lines.append(f'🛠️ починок за сутки: {len(fixes)}')
            fails = [j for j in mine if j['status'] == 'failed' and j['data'].get('kind') != 'upgrade']
            if fails:
                lines.append(f'❌ задач с ошибкой: {len(fails)}')
            hotl = []
            for n in on:
                s = self.get(f'ap:load:{prof["id"]}:{n["uuid"]}')
                if s and hot(s) and s.get('high', 0) >= HIGH_CYCLES:
                    hotl.append(f'{html.escape(n["name"])} ({load_text({k: s.get(k) for k in hot(s)})})')
            if hotl:
                lines.append('🔥 нагрузка: ' + ', '.join(hotl)[:300])
            target = up.pick_target(tags, pv)
            if target != 'latest':
                old = [n for n in on if up.semver(up.node_version(n)) and up.semver(up.node_version(n)) < up.semver(target)]
                if old:
                    lines.append(f'🆕 устарели: {len(old)} {"нода" if len(old) == 1 else "ноды" if len(old) < 5 else "нод"} (есть {target})')
            try:
                risks = self.rent_risks(await self.rent(prof))
                if risks:
                    g['rent'] = [(x['domain'] or x['name'], max(0, int(x['days_left']))) for x in risks]
                    lines.append('💳 скоро конец аренды: ' + ', '.join(
                        f'{html.escape(x["domain"] or x["name"])} через {engine.days_ru(max(0, int(x["days_left"])))}' for x in risks)[:300])
            except BcloudError:
                pass
            blocks.append(head_g + ('\n' + '\n'.join('   ' + x for x in lines) if lines else '\n   ✅ всё в порядке'))
        if self.access.is_admin(uid) and self.host_line():
            blocks.append(self.host_line())
        if self.access.is_admin(uid):   # на ключе администратора и по его группам
            from . import aihelp
            top = await aihelp.summary_top(self.store, uid, '\n\n'.join(blocks), profs)
            if top:
                blocks.insert(0, top)
        # имена клиентов в нейросеть не уходят — эти разделы добавляем после её вывода
        if self.notify.prefs(uid)['calm']:   # что бот не стал присылать сразу
            from . import duty
            from .notify import TG, TYPES
            hold = [t for t, d in TYPES.items() if self.notify.prefs(uid)['types'][t] == TG and t != 'system.decision' and not t.startswith(('security.login', 'system.backup'))]
            did = duty.digest([r for r in self.store.events_for(uid, hold, limit=300) if r['ts'] >= day_ago and r['pid'] not in back], lambda t: TYPES[t][1])
            if did:
                blocks.append('✈️ <b>За сутки без вас</b>\n' + '\n'.join(did))
        asks = await self.decisions.items([p for p in profs if p['id'] not in background(self.store, uid)])
        if asks:
            blocks.insert(0, f'❓ <b>Ждут вашего решения: {len(asks)}</b>\n' + '\n'.join('• ' + html.escape(x['title']) for x in asks[:10]) + '\nОтветить: «Решения» в меню')
        return {'full': head + '\n\n' + '\n\n'.join(blocks), 'groups': gs, 'asks': len(asks), 'date': local_now(cfg['tz'], now),
                'back': [p['name'] for p in profs if p['id'] in back]}

    def online_was(self, pid: int, online: int, now: float) -> int | None:
        """Онлайн группы сутки назад (замер от 20 до 28 часов) и запись нынешнего. None — сравнить не с чем."""
        key = f'ap:online:{pid}'
        hist = [x for x in json.loads(self.store.get(key) or '[]') if now - x[0] < 28 * 3600]
        old = [x for x in hist if now - x[0] >= 20 * 3600]
        if not hist or now - hist[-1][0] >= 1800:
            self.store.set(key, json.dumps(hist + [[int(now), online]]))
        return min(old, key=lambda x: abs(now - x[0] - 86400))[1] if old else None
