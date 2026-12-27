"""Страж подписок: ищет в панели Remnawave тех, кто раздаёт или перепродаёт подписку.

Раз в час по каждой группе, где страж включён, бот скачивает из панели пользователей и их HWID-устройства и
смотрит на признаки:
- устройство — сервер или скрипт (3x-ui, xray, curl, python…), а не приложение на телефоне или компьютере;
- устройство без платформы и модели;
- подписку забирали с IP хостинга (свои ноды не в счёт: подписка могла обновиться через наш же VPN);
- трафик за вчера выше порога группы, в разы выше обычного для этого пользователя или в разы выше, чем у других
  с таким же числом устройств;
- то же устройство или IP, что у отключённого в панели пользователя (обход бана), то же устройство у другого;
- подключения на нодах (Remnawave 2.7+). Число IP само по себе ничего не значит: телефон меняет IP от вышки к вышке,
  оператор выпускает одно устройство с нескольких адресов, дома — Wi-Fi. Считаем СЕТИ (операторов), из которых
  подписчик подключён ОДНОВРЕМЕННО: одно устройство не бывает в двух сетях сразу. Сетей одновременно больше лимита
  устройств и так в нескольких проверках за сутки — подпиской пользуются сверх лимита; один и тот же IP хостинга
  в нескольких проверках — сервер-посредник;
- история запросов подписки: забирали запрещённым клиентом (правило ответа заблокировало) или сервером;
  ссылку за сутки забирали из очень многих разных сетей — ссылкой делятся (слабый признак);
- смена устройств: за неделю разных HWID намного больше лимита — старые удаляют, новые добавляют (перепродажа);
- трафик идёт почти круглые сутки — сервер-посредник или раздача;
- ферма пробных периодов: на одном устройстве или компьютере несколько аккаунтов, и большинство уже истекли;
- торренты (срабатывания Torrent Blocker);
- устройство или компьютер отключённого подписчика из другой группы того же владельца.
Главное правило: в пределах купленного лимита клиент распоряжается устройствами как хочет — сколько их, какие они, в каких
городах и как быстро добавлены, не признак. Смотрим на выход за лимит: активных IP (сетей) одновременно больше, чем
устройств в подписке.

- сканер: подписку забирают день за днём, а VPN не пользуются — так собирают адреса нод; госсети (см. guardx);
- повторные нарушения за месяц. Давний клиент без нарушений получает запас, новый — проверяется строже.

Каждый признак даёт баллы. От WARN — сообщение тем, кто ведёт группу, с кнопками «перевыпустить подписку»,
«отключить», «всё в порядке». Автодействие (по настройке группы) — только для критичных признаков, только
если они повторились в следующей проверке и панель отдала все данные; давних клиентов без нарушений бот сам не наказывает.
Тот же набор признаков второй раз не присылаем; «всё в порядке» — белый список, но критичное новое всё равно придёт.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import html
import ipaddress
import json
import logging
import re
import secrets
import time

from . import cards, guardx as gx, usage

log = logging.getLogger(__name__)

EVERY = 3600              # как часто проверять группу
WARN, CRIT = 50, 100      # баллы: от WARN — сообщить, от CRIT — критично
TOKEN_TTL = 14 * 86400    # сколько живут кнопки в сообщениях
REMIND = 7 * 86400        # тот же набор признаков — не чаще раза в неделю
HISTORY_DAYS = 9          # сколько дней храним отметки трафика
IP_LOOKUPS = 150          # новых IP на разбор сети за один проход (RIPEstat не любит частых запросов)
IP_BUDGET = 60            # секунд на разбор новых IP за проход: не успели — узнаем в следующий
ALERTS_EACH = 5           # столько самых серьёзных — отдельными сообщениями, остальных — одной сводкой
PAGE = 500
MAX_USERS = 50_000
CONN_ACTIVE = 3600        # IP подключения считается живым, если был виден не раньше часа назад
CONN_NOW = 180            # «одновременно»: IP видели не раньше чем за 3 минуты до самого свежего в этой проверке
CONC_CHECKS = 3           # в стольких проверках за сутки должна повториться аномалия, чтобы считать её устойчивой
CONN_WAIT = 45            # сколько ждать ответа ноды о подключениях
SUBS_KEEP = 15            # запросов подписки на пользователя — для карточки
BLOCKED = {'BLOCK', 'STATUS_CODE_404', 'STATUS_CODE_451', 'SOCKET_DROP'}
HW_DAYS = 30              # сколько помним устройства подписчика (смена устройств)
SUBIP_KEEP = 48 * 3600    # сколько помним IP, с которых забирали подписку
HOURLY_KEEP = 27 * 3600   # почасовой трафик: последние сутки с запасом
ACTIVE_HOUR = 50 * 2**20  # час «с трафиком» — от 50 МБ
SUBS_PAGES = 20           # страниц истории запросов подписки за проход (по 500)
AI_DAY = 60               # разборов нейросетью в уведомлениях на группу в сутки (по кнопке — без ограничения)
NIGHT_MAX = 30            # подписчиков в ночном разборе группы (самые подозрительные за сутки)
NIGHT_KEEP = 14           # сколько ночных итогов помним для раздела
AI_TTL = 24 * 3600        # разбор с тем же набором признаков — из кэша
RULES = 6                 # версия правил: выводы и «нарушения» по прежним правилам не в счёт
PEER_MIN = 10 * 2**30     # меньше в сутки — не аномалия, сколько бы ни было у других
PEER_X = 5                # во столько раз больше, чем у подписчиков с тем же числом устройств
DEV_DAY = 3 * 2**30       # час-полтора видео в HD: столько на каждое устройство в сутки — обычная жизнь, а не раздача
PEER_GROUP = 10           # столько похожих подписчиков нужно для сравнения
OVER = {'nets-limit', 'ips-limit', 'ips-many', 'churn', 'subnets'}   # признаки выхода за лимит устройств

SERVER_UA = re.compile(r'3x-?ui|x-ui|xray|v2ray-?core|sing-?box-?server|marzban|remnawave|curl|wget|python|aiohttp|httpx|'
                       r'go-http|okhttp|node-fetch|axios|java/|postman|insomnia|libwww|scrapy|headless', re.I)
CLIENT_UA = re.compile(r'happ|incy|uxway|v2raytun|v2rayng|hiddify|streisand|shadowrocket|stash|clash|mihomo|flclash|karing|'
                       r'nekobox|nekoray|singbox|sfa|sfi|sfm|foxray|v2box|throne|koala|prizrak|ssclash', re.I)
# модели, которые есть у тысяч людей: по ним «то же устройство» не определить
GENERIC_MODEL = re.compile(r'^(iphone|ipad|ipod|sm-|samsung|galaxy|pixel|redmi|xiaomi|mi |poco|huawei|honor|oneplus|oppo|vivo|realme|'
                           r'motorola|moto |nokia|sony|xperia|tecno|infinix|itel|zte|nothing|asus|lenovo|google|apple|'
                           r'macbook|imac|mac ?mini|mac ?pro|mac ?studio|system product name|to be filled|o\.e\.m|virtual|vmware|'
                           r'kvm|standard pc)', re.I)
GENERIC_WORD = re.compile(r'(mac|pc|computer|desktop|laptop|windows|linux|ubuntu|android|unknown|default|user|admin|home)'
                          r'(-pc)?', re.I)  # имя целиком из общего слова
ARCH = re.compile(r'[_ ](x86_64|amd64|x64|x86|i[3-6]86|arm64|aarch64|armv\d\w*)$', re.I)
OS_NAME = re.compile(r'(windows|win\d|mac ?os|macos|os ?x|darwin|linux|ubuntu|debian|fedora|arch|android|ios|ipados)(\b|\d|_|-)', re.I)
SHARED_MAX = 5            # HWID или имя ПК больше чем у стольких аккаунтов — не уникальные (клиент шлёт одинаковое)
DESKTOP = re.compile(r'windows|win32|win64|mac ?os|macos|darwin|linux', re.I)


def pc_name(d: dict) -> str:
    """Имя компьютера, если оно похоже на уникальное (DESKTOP-7F3K2LQ, VASYA-PC); у телефонов и типовых моделей — ''."""
    m = ARCH.sub('', (d.get('model') or '').strip())  # Happ на Windows: DESKTOP-FR15BBH_x86_64 — архитектура не часть имени
    # в имени компьютера не бывает пробелов (Windows их запрещает), а «Windows 10 amd64», «Mac OS X aarch64» —
    # это система, которую присылают некоторые клиенты вместо имени
    if (len(m) < 5 or ' ' in m or OS_NAME.match(m) or GENERIC_MODEL.match(m) or GENERIC_WORD.fullmatch(m)
            or re.fullmatch(r'[\w ]+\d+,\d+', m)):  # MacBookPro18,1 — модель, а не имя
        return ''
    if DESKTOP.search(d.get('platform') or '') or re.match(r'(desktop|laptop|win)-[a-z0-9]{5,}$', m, re.I):
        return m.lower()
    return ''


HOSTING = re.compile(r'hetzner|\bovh|digitalocean|amazon|\baws\b|google|microsoft|azure|oracle|linode|akamai|vultr|choopa|'
                     r'contabo|leaseweb|m247|aeza|timeweb|selectel|beget|vdsina|firstbyte|stark|hostinger|hostkey|serverius|'
                     r'scaleway|ionos|netcup|kamatera|g-?core|datacamp|cdn77|psychz|hivelocity|quadranet|'
                     r'colocrossing|buyvm|frantech|pq hosting|alibaba|tencent|huawei cloud|hosting|datacent|data cent|'
                     r'\bcloud|\bvps|server|dedicated|colo', re.I)

# сети WARP и iCloud Private Relay: оттуда ходят обычные люди со «скрытием IP» — не хостинг клиента
RELAY_NET = re.compile(r'cloudflare|akamai|fastly', re.I)
NAMES_DEF = r'^(bobr_\d+|\d+_\d+)'   # подписки бота продаж; test, bridge_…, statistics и прочие системные — не проверяем


def hosting(h: str) -> bool:
    return bool(h) and bool(HOSTING.search(h)) and not RELAY_NET.search(h)


# адреса, с которых Cloudflare приходит на сервер: узнаём и без справки о владельце IP
CF_NET = gx.Nets(('173.245.48.0/20', '103.21.244.0/22', '103.22.200.0/22', '103.31.4.0/22', '141.101.64.0/18', '108.162.192.0/18',
                  '190.93.240.0/20', '188.114.96.0/20', '197.234.240.0/22', '198.41.128.0/17', '162.158.0.0/15', '104.16.0.0/13',
                  '104.24.0.0/14', '172.64.0.0/13', '131.0.72.0/22', '2400:cb00::/32', '2606:4700::/32', '2803:f800::/32',
                  '2405:b500::/32', '2405:8100::/32', '2a06:98c0::/29', '2c0f:f248::/32'))
LEVELS = {'warn': '🟡', 'crit': '🔴'}
ACTIONS = {'off': 'только сообщать', 'limit': 'переводить в ограниченный сквад',
           'revoke': 'перевыпускать подписку', 'disable': 'отключать пользователя'}


# ───────── настройки группы ─────────
def cfg(prof: dict) -> dict:
    g = prof.get('guard') or {}
    return {'on': bool(g.get('on')),
            # автодействие при критичных признаках: off | revoke | disable
            'auto': g.get('auto') if g.get('auto') in ACTIONS else 'off',
            'day_gb': int(g.get('day_gb', 50)),       # трафик за сутки выше — подозрительно (0 — не смотреть)
            'spike': int(g.get('spike', 5)),          # во сколько раз выше обычного (0 — не смотреть)
            'burst': int(g.get('burst', 4)),          # столько новых устройств за сутки (0 — не смотреть)
            'hour_gb': int(g.get('hour_gb', 40)),     # расход быстрее, ГБ в час (0 — не смотреть); только подписки без лимита
            'scout': bool(g.get('scout', True)),      # искать сканеры и госсети
            'nets': str(g.get('nets') or ''),         # свои сети: IP, подсети и слова из названий — не признак
            'squad': str(g.get('squad') or ''),       # ограниченный сквад для автодействия limit
            'mute': [x for x in g.get('mute') or [] if x in gx.SIGNS],   # признаки, которые не учитывать
            'ai': bool(g.get('ai')),
            'night': bool(g.get('night')),            # итог дня от нейросети в полночь (ключ администратора)
            # какие подписки проверять ('' — все); прежний шаблон по умолчанию (с $) — на новый
            'names': NAMES_DEF if g.get('names') in (None, NAMES_DEF + '$') or not isinstance(g.get('names'), str) else g['names'],                  # разбор нейросетью в сообщениях (ключ администратора)
            'tz': int(g.get('tz', (prof.get('auto') or {}).get('tz', 0)))}


def clean(raw: dict, prof: dict) -> dict:
    g = cfg(prof)
    if 'on' in raw:
        g['on'] = bool(raw['on'])
    if 'ai' in raw:
        g['ai'] = bool(raw['ai'])
    if 'night' in raw:
        g['night'] = bool(raw['night'])
    if 'names' in raw:
        v = str(raw['names'] or '').strip()
        if len(v) > 200:
            raise ValueError('Шаблон имён: не длиннее 200 символов')
        try:
            re.compile(v, re.I)
        except re.error as e:
            raise ValueError(f'Шаблон имён — не регулярное выражение: {e}') from None
        g['names'] = v
    if 'scout' in raw:
        g['scout'] = bool(raw['scout'])
    if 'nets' in raw:
        g['nets'] = gx.clean_nets(raw['nets'])
    if 'mute' in raw:
        if not isinstance(raw['mute'], list) or any(x not in gx.SIGNS for x in raw['mute']):
            raise ValueError('Неизвестный признак')
        g['mute'] = list(dict.fromkeys(raw['mute']))
    if 'squad' in raw:
        g['squad'] = str(raw['squad'] or '')
        if g['squad'] and not re.fullmatch(r'[\w-]{8,64}', g['squad']):
            raise ValueError('Выберите сквад из списка')
        if not g['squad'] and g['auto'] == 'limit':
            g['auto'] = 'off'
    if 'auto' in raw:
        if raw['auto'] not in ACTIONS:
            raise ValueError('Автодействие: только сообщать, ограничивать, перевыпускать или отключать')
        if raw['auto'] == 'limit' and not g['squad']:
            raise ValueError('Сначала выберите ограниченный сквад')
        g['auto'] = raw['auto']
    for k, lo, hi, what in (('day_gb', 0, 10_000, 'Трафик за сутки: от 0 до 10 000 ГБ'), ('hour_gb', 0, 1000, 'Трафик в час: от 0 до 1000 ГБ'), ('spike', 0, 100, 'Всплеск: от 0 до 100 раз'),
                            ('burst', 0, 100, 'Новых устройств за сутки: от 0 до 100')):
        if k in raw:
            v = raw[k]
            if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
                raise ValueError(what)
            g[k] = v
    if 'tz' in raw:
        v = raw['tz']
        if not isinstance(v, int) or isinstance(v, bool) or not -14 * 60 <= v <= 14 * 60:
            raise ValueError('Часовой пояс: смещение в минутах')
        g['tz'] = v
    return g


# ───────── данные панели ─────────
def _first(d: dict, *keys, default=None):
    for k in keys:
        v = d.get(k)
        if v not in (None, ''):
            return v
    return default


def _ts(v) -> float | None:
    if not v:
        return None
    try:
        return dt.datetime.fromisoformat(str(v).replace('Z', '+00:00')).timestamp()
    except ValueError:
        return None


def handle_of(desc) -> str:
    """@имя в Telegram из описания пользователя (бот продаж пишет «@alchern1999 | Алексей Чернышков»)."""
    m = re.search(r'@([A-Za-z][A-Za-z0-9_]{3,31})\b', str(desc or ''))
    return '@' + m.group(1) if m else ''


def norm_user(u: dict) -> dict | None:
    key = str(_first(u, 'uuid', 'id', default='') or '')
    if not key:
        return None
    tr = u.get('userTraffic') if isinstance(u.get('userTraffic'), dict) else {}
    used = _first(tr, 'lifetimeUsedTrafficBytes', 'usedTrafficBytes', default=None)
    node = _first(tr, 'lastConnectedNodeUuid', 'lastConnectedNodeId', default=None) or _first(u, 'lastConnectedNodeUuid', 'lastConnectedNodeId', default='')
    last = u.get('lastConnectedNode')
    if used is None:
        used = _first(u, 'lifetimeUsedTrafficBytes', 'usedTrafficBytes', default=0)
    ids = {str(x) for x in (u.get('uuid'), u.get('id')) if x not in (None, '')}
    return {'key': key, 'ids': ids, 'name': str(u.get('username') or key)[:64], 'status': str(u.get('status') or '').upper(),
            'tg': u.get('telegramId'), 'limit': u.get('hwidDeviceLimit'), 'used': int(float(used or 0)),
            'expire': _ts(u.get('expireAt')), 'created': _ts(u.get('createdAt')),
            # за текущий период, когда был в сети, через какую ноду, когда забирал подписку — для раздела «Клиенты»
            'spent': int(float(_first(tr, 'usedTrafficBytes', default=_first(u, 'usedTrafficBytes', default=0)) or 0)),
            'online': _ts(_first(tr, 'onlineAt', default=u.get('onlineAt'))), 'opened': _ts(u.get('subLastOpenedAt')),
            'node': str(node or (_first(last, 'uuid', 'nodeUuid', default='') if isinstance(last, dict) else '')),
            'handle': handle_of(u.get('description')), 'cap': int(float(u.get('trafficLimitBytes') or 0))}


def norm_device(d: dict) -> dict | None:
    hwid = str(d.get('hwid') or '')
    owner = str(_first(d, 'userUuid', 'userId', default='') or '')
    if not hwid or not owner:
        return None
    return {'hwid': hwid[:80], 'owner': owner, 'platform': str(d.get('platform') or '')[:40],
            'os': str(d.get('osVersion') or '')[:40], 'model': str(d.get('deviceModel') or '')[:60],
            'ua': str(d.get('userAgent') or '')[:120], 'ip': str(_first(d, 'ip', 'requestIp', 'lastIp', 'ipAddress', default='') or ''),
            'created': _ts(d.get('createdAt'))}


def pages(call, path: str, field: str, limit: int = MAX_USERS) -> list[dict]:
    """Весь список по страницам: GET path?start=…&size=…; ответ {field: [...], total} или просто [...]."""
    out, start = [], 0
    sep = '&' if '?' in path else '?'
    while start < limit:
        page = call('GET', f'{path}{sep}start={start}&size={PAGE}')
        items = page.get(field) if isinstance(page, dict) else page
        if not items:
            break
        out += items
        total = page.get('total') if isinstance(page, dict) else None
        start += len(items)
        if len(items) < PAGE or (isinstance(total, int) and start >= total):
            break
    return out


def norm_sub(r: dict) -> dict | None:
    """Запрос подписки из истории панели: кто, когда, с какого IP, каким клиентом и что ответило правило."""
    owner = str(_first(r, 'userId', 'userUuid', default='') or '')
    if not owner:
        return None
    return {'owner': owner, 'at': _ts(_first(r, 'requestAt', 'createdAt')) or 0, 'ip': str(r.get('requestIp') or ''),
            'ua': str(r.get('userAgent') or '')[:120], 'type': str(r.get('srrResponseType') or ''),
            'rule': str(r.get('srrRuleName') or '')[:60]}


def sub_history(call, since: float) -> list[dict]:
    """Запросы подписки не старше since: по страницам, свежие сначала (панель может отдавать и старые сначала)."""
    first = call('GET', '/api/subscription-request-history?start=0&size=500')
    rows = first.get('records') if isinstance(first, dict) else first
    total = first.get('total') if isinstance(first, dict) else None
    recs = [x for x in (norm_sub(r) for r in rows or [] if isinstance(r, dict)) if x]
    if len(recs) < 2 or not isinstance(total, int) or total <= 500:
        return [r for r in recs if r['at'] >= since]
    asc = recs[0]['at'] < recs[-1]['at']
    out, step = [r for r in recs if r['at'] >= since], 500
    starts = range(total - step, -1, -step) if asc else range(step, total, step)
    if asc:
        out = []  # первая страница — самые старые: идём с конца
    for n, start in enumerate(starts):
        if n >= SUBS_PAGES:
            break
        page = call('GET', f'/api/subscription-request-history?start={max(start, 0)}&size={step}')
        rows = page.get('records') if isinstance(page, dict) else page
        part = [x for x in (norm_sub(r) for r in rows or [] if isinstance(r, dict)) if x]
        if not part:
            break
        out += [r for r in part if r['at'] >= since]
        if min(r['at'] for r in part) < since:
            break
    return out


def torrent_reports(call) -> list[dict]:
    """Срабатывания Torrent Blocker за последнее время: [{owner, at}] (owner — id, uuid или «name:имя»)."""
    page = call('GET', '/api/node-plugins/torrent-blocker?start=0&size=500') or {}
    out = []
    for x in page.get('records') or []:
        u = x.get('user') if isinstance(x.get('user'), dict) else {}
        owner = str(_first(u, 'id', 'uuid', default='') or _first(x, 'userId', 'userUuid', default='') or '')
        if not owner and u.get('username'):
            owner = 'name:' + str(u['username'])
        if owner:
            out.append({'owner': owner, 'at': _ts(x.get('createdAt')) or 0})
    return out


def _job(panel, start: str, result: str, wait: float = CONN_WAIT, sleep=time.sleep):
    """Фоновая задача панели: POST start → jobId, потом GET result/{jobId}, пока не isCompleted. None — не дождались."""
    job = panel.call('POST', start)
    jid = (job or {}).get('jobId') if isinstance(job, dict) else None
    if not jid:
        return None
    t0 = time.monotonic()
    while True:
        r = panel.call('GET', f'{result}/{jid}')
        if isinstance(r, dict) and (r.get('isCompleted') or r.get('isFailed')):
            return None if r.get('isFailed') else r.get('result')
        if time.monotonic() - t0 > wait:
            return None
        sleep(2)


# пути «IP подключений на ноде»: панель 3.x и 2.7+
CONN_API = [('/api/connections/by-node/{uuid}', '/api/connections/by-node'),
            ('/api/ip-control/fetch-users-ips/{uuid}', '/api/ip-control/fetch-users-ips/result')]


def node_connections(panel, node: dict, api: list | None = None, sleep=time.sleep) -> list[dict]:
    """IP пользователей на ноде: [{owner, ip, last, node}]. Без поддержки в панели — StepError наружу."""
    from . import engine
    err = None
    for start, result in (api or CONN_API):
        try:
            res = _job(panel, start.format(uuid=node['uuid']), result, sleep=sleep)
        except engine.StepError as e:
            err = e
            if 'HTTP 404' in str(e) or 'HTTP 400' in str(e):
                continue  # другой версии путь — пробуем следующий
            raise
        out = []
        for u in (res or {}).get('users') or []:
            owner = str(_first(u, 'userId', 'userUuid', 'uuid', default='') or '')
            for x in u.get('ips') or []:
                ip, last = (x.get('ip'), _ts(x.get('lastSeen'))) if isinstance(x, dict) else (x, None)
                if owner and ip:
                    out.append({'owner': owner, 'ip': str(ip), 'last': last, 'node': str(node.get('name') or '')[:40]})
        return out
    raise err or ValueError('панель не отдаёт IP подключений')


def config_addresses(cfg) -> set[str]:
    """Адреса всех серверов конфига Xray (у «Авто» их несколько): vnext, servers и новая запись без списков."""
    from .viaexit import PROXY
    out = set()
    for o in (cfg or {}).get('outbounds') or [] if isinstance(cfg, dict) else []:
        st = o.get('settings') if isinstance(o, dict) and o.get('protocol') in PROXY else None
        if isinstance(st, dict):
            out |= {str(x.get('address') or '') for x in [st, *(st.get('vnext') or []), *(st.get('servers') or [])] if isinstance(x, dict)}
    return out - {''}


def via_exits(panel, nodes: list[dict], sold: dict) -> dict:
    """«Трафик считает ваш сервер»: клиент приходит на нашу ноду через сервер продавца, и нода видит IP продавца, а не клиента.
    {'nodes': [ноды-выходы], 'ips': [адреса серверов продавца]}; sold — хосты и шаблоны из подписок продавцов (Guard.sold)."""
    from . import engine
    from .viaexit import is_copy
    hosts = [h for h in panel.call('GET', '/api/hosts') if isinstance(h, dict)]
    exits = [h for h in hosts if is_copy(h) and not h.get('isDisabled')] if sold['via'] else []
    sellers = {str(h.get('address') or '') for h in hosts if h.get('uuid') in sold['hosts']}

    def tpl(u):
        try:
            return config_addresses((panel.call('GET', f'/api/subscription-templates/{u}') or {}).get('templateJson'))
        except Exception:  # noqa: BLE001 — шаблон удалили: адрес самого хоста уже есть
            return set()
    for got in engine.in_parallel([lambda u=u: tpl(u) for u in sorted(sold['tpls'])[:80]]):
        sellers |= got
    at = engine.resolve_many({str(x.get('address') or '') for x in [*exits, *nodes]} | sellers)
    out = set()
    for h in exits:
        ib = (h.get('inbound') or {}).get('configProfileInboundUuid')
        run = [n for n in nodes if ib and ib in engine.active_inbounds(n)]
        here = at.get(str(h.get('address') or '')) or set()
        # один профиль бывает у нескольких нод — берём ту, куда ведёт адрес; за CDN или мостом адрес чужой — тогда все
        out |= {str(n.get('name') or '')[:40] for n in ([n for n in run if here & (at.get(str(n.get('address') or '')) or set())] or run)}
    return {'nodes': sorted(out), 'ips': sorted({ip for a in sellers for ip in at.get(a) or ()})}


def seller_ips(data: dict, ipinfo: dict) -> set[str]:
    """IP серверов продавца: адреса из его подписки, а на нодах-выходах — любой хостинг (выходит продавец часто с другого адреса)."""
    via = data.get('via') or {}
    exits, known = set(via.get('nodes') or ()), set(via.get('ips') or ())
    seen: dict[str, set] = {}
    for c in data.get('conn') or []:
        seen.setdefault(c['ip'], set()).add(c['node'])
    return known | {ip for ip, on in seen.items() if exits and on <= exits and hosting(holder(ipinfo, ip))}


def seller_nets(ips, ipinfo: dict) -> set[str]:
    """Сети хостеров, где стоят серверы продавцов: подписку, обновлённую через продавца, забирает его хостинг, а не чужой сервер."""
    return {net_of(ipinfo, ip) for ip in ips if hosting(holder(ipinfo, ip))} - {'?'}


def collect(panel, extra_own: set | None = None, conns: bool = True, stage=lambda s: None, sold: dict | None = None) -> dict:
    """Пользователи, устройства, IP подключений, история запросов подписки и адреса своих нод из панели (в потоке)."""
    from concurrent.futures import ThreadPoolExecutor
    stage('Скачиваю подписчиков и устройства из панели')
    users = [x for x in (norm_user(u) for u in pages(panel.call, '/api/users', 'users')) if x]
    devices, dev_err = [], ''
    try:
        devices = [x for x in (norm_device(d) for d in pages(panel.call, '/api/hwid/devices', 'devices')) if x]
    except Exception as e:  # noqa: BLE001 — старая панель без списка устройств: смотрим только трафик
        dev_err = str(e)[:200]
    subs, subs_err = [], ''
    try:
        subs = sub_history(panel.call, time.time() - 26 * 3600)
    except Exception as e:  # noqa: BLE001
        subs_err = str(e)[:200]
    torrents = []
    try:
        torrents = torrent_reports(panel.call)
    except Exception:  # noqa: BLE001 — плагина нет или он выключен
        pass
    own, mine, nodes = set(extra_own or ()), set(), []
    try:
        from . import engine
        nodes = [n for n in panel.call('GET', '/api/nodes') if isinstance(n, dict)]
        addrs = {str(n.get('address') or '') for n in nodes}
        mine |= {a for a in addrs if re.fullmatch(r'[\d.]+', a)}
        for ips in engine.resolve_many([a for a in addrs if a and not re.fullmatch(r'[\d.]+', a)]).values():
            mine |= set(ips)
    except Exception:  # noqa: BLE001 — без адресов нод просто не отличим «обновил через наш VPN»
        pass
    own |= mine
    via = {}
    if sold and sold['hosts'] and conns:
        try:
            via = via_exits(panel, nodes, sold)
        except Exception as e:  # noqa: BLE001 — не узнали выходы: IP продавца останутся обычными подключениями
            log.info('guard via exits: %s', e)
    conn, conn_err = [], ''
    stage('Спрашиваю ноды, кто с каких IP подключён')
    live = [n for n in nodes if n.get('uuid') and n.get('isConnected') and not n.get('isDisabled')]
    if conns and live:
        errs = []

        def one(n):
            try:
                return node_connections(panel, n)
            except Exception as e:  # noqa: BLE001
                errs.append(str(e)[:160])
                return []
        with ThreadPoolExecutor(max_workers=min(6, len(live))) as ex:
            for part in ex.map(one, live):
                conn += part
        if errs and not conn:
            conn_err = errs[0]
    return {'users': users, 'devices': devices, 'dev_err': dev_err, 'own': own, 'nodes': mine, 'conn': conn, 'conn_err': conn_err,
            'subs': subs, 'subs_err': subs_err, 'torrents': torrents, 'via': via}


# ───────── трафик ─────────
def day_of(now: float, tz: int) -> str:
    return (dt.datetime.fromtimestamp(now, dt.timezone.utc) + dt.timedelta(minutes=tz)).strftime('%Y-%m-%d')


def remember_traffic(hist: dict, users: list[dict], now: float, tz: int) -> dict:
    """Отметка «сколько всего потрачено» на начало каждого дня: {ключ: {дата: байт}} за HISTORY_DAYS дней."""
    today = day_of(now, tz)
    keep = {day_of(now - i * 86400, tz) for i in range(HISTORY_DAYS)}
    out = {}
    for u in users:
        h = {d: v for d, v in (hist.get(u['key']) or {}).items() if d in keep}
        h.setdefault(today, u['used'])
        out[u['key']] = h
    return out


def traffic(h: dict, now: float, tz: int) -> tuple[int | None, float | None]:
    """(трафик за вчера, обычный трафик в сутки за неделю до этого) по отметкам начала дней; None — данных мало."""
    d = [day_of(now - i * 86400, tz) for i in range(HISTORY_DAYS)]
    if d[0] not in h or d[1] not in h:
        return None, None
    y = h[d[0]] - h[d[1]]
    if y < 0:  # счётчик сбросили
        return None, None
    old = [i for i in range(2, HISTORY_DAYS) if d[i] in h]
    if not old:
        return y, None
    span = max(old)
    base = (h[d[1]] - h[d[span]]) / (span - 1) if span > 1 else None
    return y, (base if base is not None and base >= 0 else None)


def daily(h: dict, now: float, tz: int) -> float | None:
    """Средний трафик в сутки за полные дни наблюдения (от двух дней); None — данных мало или счётчик сбросили."""
    d = [day_of(now - i * 86400, tz) for i in range(HISTORY_DAYS)]
    old = [i for i in range(2, HISTORY_DAYS) if d[i] in h]
    if d[0] not in h or not old or h[d[0]] < h[d[max(old)]]:
        return None
    return (h[d[0]] - h[d[max(old)]]) / max(old)


def _bucket(n: int) -> int:
    """Подписчики с похожим числом устройств: 1, 2–3, 4–6, 7–12, 13–25, больше."""
    return next((i for i, top in enumerate((1, 3, 6, 12, 25)) if n <= top), 5)


def _mid(xs: list[float]) -> float:
    xs = sorted(xs)
    return (xs[(len(xs) - 1) // 2] + xs[len(xs) // 2]) / 2


def peers(ix: dict, hist: dict, now: float, tz: int) -> dict:
    """Обычный трафик в сутки у тех, кто пользуется VPN: по числу устройств и на одно устройство."""
    by: dict[int, list] = {}
    for k, u in ix['users'].items():
        avg = daily(hist.get(k) or {}, now, tz) if u['status'] == 'ACTIVE' else None
        if avg is not None and avg >= ACTIVE_HOUR:
            n = max(len(ix['dev'].get(k, [])), 1)
            by.setdefault(_bucket(n), []).append((avg, n))
    every = [x for xs in by.values() for x in xs]
    return {'by': {b: _mid([a for a, _ in xs]) for b, xs in by.items() if len(xs) >= PEER_GROUP},
            'top': {b: sorted(a for a, _ in xs)[int(len(xs) * .9) - 1] for b, xs in by.items() if len(xs) >= PEER_GROUP},
            'one': _mid([a / n for a, n in every]) if len(every) >= 2 * PEER_GROUP else None}


def norm_for(pr: dict, devices: int) -> float | None:
    """Сколько в сутки обычно расходуют с таким числом устройств; None — сравнивать не с кем."""
    n = max(devices, 1)
    return pr['by'].get(_bucket(n)) or (pr['one'] * n if pr.get('one') else None)


def much_for(pr: dict, devices: int, limit: int = 0) -> float | None:
    """С какого расхода в сутки это много для стольких устройств. Середина группы — не предел: половина честных клиентов выше неё.
    Поэтому берём самое большое: пять середин, расход девяти из десяти похожих и запас на каждое устройство. Запас считаем и на
    купленные места, но не больше чем вдвое против подключённых: приложения не всегда сообщают об устройстве."""
    norm, n = norm_for(pr, devices), max(devices, 1)
    return max(PEER_X * norm, (pr.get('top') or {}).get(_bucket(n)) or 0, DEV_DAY * max(n, min(limit, 2 * n)), PEER_MIN) if norm else None


def remember_off(mem: dict, ix: dict, now: float) -> dict:
    """Когда бот увидел подписчика отключённым и вышел ли к тому дню срок: {ключ: [когда | None, срок вышел]}.
    None — был отключён ещё до начала наблюдения."""
    first = not mem
    out = {}
    for k in ix['banned']:
        exp = ix['users'][k].get('expire')
        out[k] = mem.get(k) or [None if first else now, bool(exp and exp < now)]
    return out or {'': [None, False]}     # не пусто: следующая проверка — уже не первая


def addresses(ips: list[str]) -> int:
    """Сколько разных адресов: соседние (одна /24 или /64 — так выпускает оператор) — за один, IPv4 и IPv6 одного
    устройства не складываем."""
    v4 = {ip.rsplit('.', 1)[0] for ip in ips if ':' not in ip}
    v6 = set()
    for ip in ips:
        if ':' in ip:
            try:
                v6.add(int(ipaddress.ip_address(ip)) >> 64)
            except ValueError:
                continue
    return max(len(v4), len(v6))


def fold(x: float) -> str:
    """2,0 → «2 раза», 4,3 → «4,3 раза», 12 → «12 раз»."""
    v = f'{x:.0f}' if x >= 10 or abs(x - round(x)) < .05 else f'{x:.1f}'.replace('.', ',')
    n = int(v) if v.isdigit() else 2
    return f'{v} раз' + ('а' if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else '')


def shorten(t: str, n: int) -> str:
    """Не длиннее n: режем по концу предложения, а нет его — по слову с многоточием. Обрывать на полуслове нельзя."""
    t = (t or '').strip()
    if len(t) <= n:
        return t
    cut = t[:n]
    end = max(cut.rfind(x) for x in ('. ', '! ', '? '))
    return cut[:end + 1] if end >= n // 2 else cut[:n - 1].rsplit(' ', 1)[0].rstrip(' ,;:—-') + '…'


def gb(b: float) -> str:
    return f'{b / 2**30:.1f} ГБ'


# ───────── разбор ─────────
def index(data: dict, names: str | None = None) -> dict:
    """Кто есть кто: пользователи, их устройства, IP подключений и запросы подписки — по ключу пользователя."""
    rx = re.compile(names, re.I) if names else None
    users = {u['key']: u for u in data['users']  # служебные (мосты, test, statistics…) — не проверяем и не связываем
             if not u['name'].startswith('bridge_') and (rx is None or rx.search(u['name']))}
    alias = {i: u['key'] for u in users.values() for i in u['ids']}
    alias.update({'name:' + u['name']: u['key'] for u in users.values()})
    own, sellers = data.get('own') or set(), set(data.get('sellers') or ())
    ix = {'users': users, 'dev': {}, 'conn': {}, 'subs': {}, 'hwid': {}, 'pc': {}, 'ip': {}, 'own': own, 'sellers': sellers, 'seller_nets': set(data.get('seller_nets') or ()), 'torrent': {},
          'banned': {k for k, u in users.items() if u['status'] == 'DISABLED'}}
    for d in data.get('devices') or []:
        k = alias.get(d['owner'])
        if k:
            ix['dev'].setdefault(k, []).append(d)
            ix['hwid'].setdefault(d['hwid'], set()).add(k)
            if pc_name(d):
                ix['pc'].setdefault(pc_name(d), {}).setdefault(k, set()).add(d['hwid'])
            if d['ip'] and d['ip'] not in own:
                ix['ip'].setdefault(d['ip'], set()).add(k)
    for c in data.get('conn') or []:
        k = alias.get(c['owner'])
        if k and c['ip'] not in own:
            cur = ix['conn'].setdefault(k, {}).setdefault(c['ip'], {'ip': c['ip'], 'last': c['last'], 'nodes': []})
            if c['last'] and (cur['last'] or 0) < c['last']:
                cur['last'] = c['last']
            if c['node'] and c['node'] not in cur['nodes']:
                cur['nodes'].append(c['node'])
            if c['ip'] not in sellers:      # через сервер продавца ходят многие: общий IP — не связь
                ix['ip'].setdefault(c['ip'], set()).add(k)
    seen_at = [c['last'] for c in data.get('conn') or [] if c.get('last')]
    ix['conn_at'] = max(seen_at) if seen_at else None
    ix['common_hw'] = {h for h, ks in ix['hwid'].items() if len(ks) > SHARED_MAX}
    ix['common_pc'] = {n for n, ks in ix['pc'].items() if len(ks) > SHARED_MAX}
    for t in data.get('torrents') or []:
        k = alias.get(t['owner'])
        if k:
            ix['torrent'].setdefault(k, []).append(t['at'])
    for r in sorted(data.get('subs') or [], key=lambda r: -r['at']):
        k = alias.get(r['owner'])
        if k:
            ix['subs'].setdefault(k, []).append(r)
    return ix


def holder(ipinfo: dict, ip: str) -> str:
    return str((ipinfo.get(ip) or {}).get('holder') or '')


def relay(ipinfo: dict, ip: str) -> bool:
    """CDN, WARP, iCloud Private Relay: за таким IP — множество разных людей, а самого клиента не видно."""
    return bool(RELAY_NET.search(holder(ipinfo, ip))) or ip in CF_NET


def same_ip(ix: dict, ip: str, ipinfo: dict) -> set[str]:
    """У кого ещё этот IP — если он вообще говорит о связи. Свои ноды, серверы продавцов, CDN, хостинги (чужой VPN) и адреса,
    за которыми сразу много подписчиков (оператор), связью не считаем."""
    who = ix['ip'].get(ip) or set()
    if len(who) > SHARED_MAX or ip in ix['own'] or ip in ix['sellers'] or relay(ipinfo, ip) or hosting(holder(ipinfo, ip)):
        return set()
    return set() if net_of(ipinfo, ip) in ix['seller_nets'] else who


def net_of(ipinfo: dict, ip: str) -> str:
    """Сеть IP — оператор (ASN). Неизвестные — в одну кучу «?»: лучше недосчитать сеть, чем обвинить зря."""
    i = ipinfo.get(ip) or {}
    return str(i.get('asn') or i.get('holder') or '?')


def concurrent(ix: dict, k: str) -> list[dict]:
    """IP, с которых подписчик подключён прямо сейчас: видны в пределах CONN_NOW от самого свежего IP этой проверки."""
    ref = ix.get('conn_at')
    return [c for c in (ix['conn'].get(k) or {}).values() if not c['last'] or not ref or ref - c['last'] <= CONN_NOW]


def direct(ix: dict, k: str, ipinfo: dict) -> list[dict]:
    """Одновременные подключения, по которым видно сеть клиента: без CDN и WARP и без серверов продавца."""
    return [c for c in concurrent(ix, k) if c['ip'] not in ix['sellers'] and not relay(ipinfo, c['ip'])]


def remember_conc(mem: dict, ix: dict, ipinfo: dict, now: float) -> dict:
    """По проверкам за сутки: {ключ: [[когда, сетей одновременно, адресов одновременно, [IP хостингов]], …]} — только где есть что помнить."""
    out = {}
    for k in ix['users']:
        cur = [e for e in (mem.get(k) or []) if e[0] >= now - 25 * 3600 and e[0] < now]
        conc = direct(ix, k, ipinfo)
        nets = len({net_of(ipinfo, c['ip']) for c in conc})
        hosts = sorted(c['ip'] for c in conc if hosting(holder(ipinfo, c['ip'])))[:3]
        n = addresses([c['ip'] for c in conc])
        if nets >= 2 or n >= 2 or hosts:
            cur.append([now, nets, n, hosts])
        if cur:
            out[k] = cur[-30:]
    return out


def live_ips(ix: dict, k: str, now: float) -> list[dict]:
    """IP подключений пользователя, видимые за последний час (без времени — считаем живыми)."""
    return [c for c in (ix['conn'].get(k) or {}).values() if not c['last'] or now - c['last'] < CONN_ACTIVE]


def was_banned(hw: dict, banned: set) -> dict:
    """Какие устройства за месяц были у отключённых: {hwid: {ключи отключённых}}."""
    out: dict[str, set] = {}
    for k in banned:
        for h in hw.get(k) or {}:
            out.setdefault(h, set()).add(k)
    return out


def judge(ix: dict, k: str, conf: dict, hist: dict, ipinfo: dict, now: float, ex: dict | None = None) -> dict:
    """Признаки одного пользователя: {key, name, score, level, crit, reasons, devices, ips, …}; level '' — чисто."""
    u, banned, own = ix['users'][k], ix['banned'], ix['own']
    ex = ex if ex is not None else {}
    reasons: list[dict] = []

    def add(code, w, text, crit=False, dev=None, ip=None):
        r = {'code': code, 'w': w, 'text': text, 'crit': crit}
        if dev:
            r['dev'] = dev_brief(dev, ipinfo)
        if ip:
            r['ip'] = ip
            r['net'] = holder(ipinfo, ip)
        reasons.append(r)

    devs = ix['dev'].get(k, [])
    for d in devs:
        ident = ' '.join(x for x in (d['ua'], d['hwid'], d['platform'], d['model']) if x)
        if SERVER_UA.search(ident) and not CLIENT_UA.search(d['ua'] or ''):
            add('server:' + d['hwid'], CRIT, f'устройство похоже на сервер или скрипт: {d["ua"] or d["hwid"][:40]}', True, d)
        elif not (d['platform'] or d['model'] or d['os']) and not CLIENT_UA.search(d['ua']):
            add('bare:' + d['hwid'], 20, f'устройство без платформы и модели ({d["ua"] or "без User-Agent"})', dev=d)
    hosted = sorted({d['ip'] for d in devs if d['ip'] and d['ip'] not in own and hosting(holder(ipinfo, d['ip']))})
    for ip in hosted[:3]:
        d = next((d for d in devs if d['ip'] == ip), None)
        app = bool(d and CLIENT_UA.search(d['ua']) and (d['platform'] or d['model']))  # обычное приложение на устройстве
        if app and (ip in ix['sellers'] or net_of(ipinfo, ip) in ix['seller_nets']):
            continue        # обновил подписку, пока был подключён к серверу продавца
        add('host:' + ip, 15 if app else 60, f'подписку забирали с IP хостинга {ip} ({holder(ipinfo, ip)[:40]})'
            + (' — обычное приложение; скорее всего, был включён другой VPN' if app else ''), ip=ip, dev=d)
    if conf['burst'] and not u.get('limit'):   # лимит куплен — добавлять устройства можно хоть все сразу
        fresh_d = [d for d in devs if d['created'] and now - d['created'] < 86400]
        if len(fresh_d) >= conf['burst']:
            add('burst', 30, f'{len(fresh_d)} новых устройств за сутки')
    # то же устройство: совпадает HWID — его выдаёт приложение (Happ, Incy…) на конкретном устройстве, по модели
    # («iPhone 15») не сравниваем. Общий HWID — подписки двух аккаунтов в одном приложении на одном устройстве:
    # один аккаунт рядом — бывает (две подписки у одного человека), два и больше — повод посмотреть
    twins, twin_dev = set(), None
    if 'ban_was' not in ex:
        ex['ban_was'] = was_banned(ex.get('hw') or {}, banned)
    ban_was, off = ex['ban_was'], ex.get('off') or {}

    def ban_note(o: str) -> tuple[bool, str]:
        """(срок вышел раньше отключения — это не бан, пояснение)."""
        b = ix['users'][o]
        when, late = off.get(o) or [None, bool(b.get('expire') and b['expire'] < now)]
        if late:
            return True, ' (срок его подписки тоже вышел — возможно, это не бан)'
        if when and u.get('created') and u['created'] > when:
            return False, ' — этот аккаунт создан уже после отключения'
        return False, ''
    for d in devs:
        if d['hwid'] in ix['common_hw']:
            continue  # такой HWID у многих — клиент присылает не уникальный: связью не считаем
        for o in ix['hwid'].get(d['hwid'], set()) - {k}:
            if o in banned:
                soft, note = ban_note(o)
                add('ban-hwid:' + o, 60 if soft else CRIT, f'то же устройство (HWID), что у отключённого {ix["users"][o]["name"]}{note}', not soft, d)
            else:
                twins.add(o)
                twin_dev = twin_dev or d
    for d in devs:      # устройство раньше было у отключённого, потом его оттуда убрали
        for o in sorted((ban_was.get(d['hwid']) or set()) - {k} - ix['hwid'].get(d['hwid'], set()))[:2] if d['hwid'] not in ix['common_hw'] else ():
            soft, note = ban_note(o)
            add('ban-was:' + o, 40 if soft else 75, f'это устройство раньше было у отключённого {ix["users"][o]["name"]}{note}', dev=d)
    if twins:
        names = ', '.join(ix['users'][o]['name'] for o in sorted(twins)[:3]) + (f' и ещё {len(twins) - 3}' if len(twins) > 3 else '')
        add('twin:' + ','.join(sorted(twins)[:5]), 10 if len(twins) == 1 else 20,
            f'то же устройство (HWID) у других аккаунтов: {names}', dev=twin_dev)
    # ферма пробных периодов: соседи по устройству или компьютеру, и большинство уже истекли
    pcs = {o for d in devs if pc_name(d) and pc_name(d) not in ix['common_pc'] for o in (ix['pc'].get(pc_name(d)) or {})} - {k} - banned
    near = twins | pcs
    gone = [o for o in near if ix['users'][o]['status'] in ('EXPIRED', 'LIMITED') or (ix['users'][o].get('expire') or now) < now]
    if len(near) >= 2 and len(gone) >= 2:
        add('farm', 40, f'на этом устройстве или компьютере ещё {len(near)} аккаунтов, из них истекли {len(gone)} — '
                        f'похоже на сбор пробных периодов')
    # устройство или компьютер отключённого в другой группе того же владельца
    xb = ex.get('ban') or {}
    for d in devs:
        if d['hwid'] in (xb.get('hw') or {}):
            add('xban-hw', CRIT, 'устройство (HWID) было у отключённого подписчика в другой вашей группе', True, d)
        if pc_name(d) and pc_name(d) in (xb.get('pc') or {}):
            add('xban-pc', 50, f'компьютер «{d["model"]}» был у отключённого подписчика в другой вашей группе', dev=d)
    # тот же компьютер под другим HWID (другое приложение или переустановка): уникальное имя ПК вроде DESKTOP-7F3K2LQ
    for d in devs:
        name = pc_name(d)
        if not name or name in ix['common_pc']:
            continue
        same = [o for o, hw in sorted((ix['pc'].get(name) or {}).items()) if o != k and d['hwid'] not in hw]
        for o in [o for o in same if o in banned][:2]:
            add('ban-pc:' + o, 50, f'компьютер «{d["model"]}» — с тем же именем, что у отключённого {ix["users"][o]["name"]}', dev=d)
        rest = [o for o in same if o not in banned]
        if rest:  # одной строкой и одними баллами, сколько бы их ни было
            names = ', '.join(ix['users'][o]['name'] for o in rest[:3]) + (f' и ещё {len(rest) - 3}' if len(rest) > 3 else '')
            add('pc:' + name, 10, f'компьютер «{d["model"]}» — с тем же именем есть у {names}', dev=d)
    mine_ips = {d['ip'] for d in devs if d['ip']} | set(ix['conn'].get(k) or {})
    for ip in sorted(mine_ips - own):
        for o in sorted((same_ip(ix, ip, ipinfo) & banned) - {k})[:2]:
            add('ban-ip:' + o, 20, f'тот же IP {ip}, что у отключённого {ix["users"][o]["name"]}', ip=ip,
                dev=next((d for d in devs if d['ip'] == ip), None))
    # подключения на нодах. Число IP — не признак (вышки, CGNAT, Wi-Fi). Признак — из скольких СЕТЕЙ подключён
    # одновременно: одно устройство не бывает в двух сетях сразу (в трёх — тем более), и повторяется ли это
    lim = int(u.get('limit') or 0) or max(len(devs), 3)
    ips = direct(ix, k, ipinfo)
    nets = len({net_of(ipinfo, c['ip']) for c in ips})
    addrs = addresses([c['ip'] for c in ips])
    past = [e for e in ((ex.get('conc') or {}).get(k) or []) if now - 86400 <= e[0] <= now]
    pts = sorted(p for p in ((ex.get('hourly') or {}).get(k) or []) if p[0] >= now - 25 * 3600)
    day_used = pts[-1][1] - pts[0][1] if len(pts) > 1 and pts[-1][0] - pts[0][0] >= 20 * 3600 else None
    if nets > lim and day_used is not None and day_used < gx.QUIET_BYTES:
        add('nets-limit', 15, f'одновременно подключён из {nets} разных сетей при лимите {lim} устройств, но за сутки всего '
                              f'{day_used / 2**20:.0f} МБ — на раздачу не похоже')
    elif nets > lim:
        times = max(sum(1 for e in past if e[1] > lim), 1)
        if times >= CONC_CHECKS:
            add('nets-limit!', 80, f'одновременно подключён из {nets} разных сетей при лимите {lim} устройств — так уже в '
                                   f'{times} проверках за сутки: подпиской пользуются сверх лимита')
        else:
            add('nets-limit', 30, f'одновременно подключён из {nets} разных сетей при лимите {lim} устройств '
                                  f'(пока в {times} из {CONC_CHECKS} проверок — наблюдаю)')
    elif addrs > lim:      # сети те же, но активных адресов больше, чем устройств в подписке
        times = max(sum(1 for e in past if e[2] > lim), 1)
        if day_used is not None and day_used < gx.QUIET_BYTES:
            add('ips-limit', 15, f'одновременно {addrs} активных IP при лимите {lim} устройств, но за сутки всего '
                                 f'{day_used / 2**20:.0f} МБ — на раздачу не похоже')
        elif times >= CONC_CHECKS:
            add('ips-limit!', 80 if addrs >= lim + 2 else 50, f'одновременно {addrs} активных IP при лимите {lim} устройств — так уже в '
                                                              f'{times} проверках за сутки: подпиской пользуются сверх лимита')
        else:
            add('ips-limit', 30, f'одновременно {addrs} активных IP при лимите {lim} устройств '
                                 f'(пока в {times} из {CONC_CHECKS} проверок — наблюдаю)')
    if addrs > 3 * max(lim, len(devs)) + 2:  # настолько больше лимита случайно не бывает
        add('ips-many', 40, f'активных IP в разы больше лимита: {addrs} при {lim} устройствах')
    for c in sorted((c for c in ips if hosting(holder(ipinfo, c['ip']))), key=lambda c: c['ip'])[:3]:
        times = max(sum(1 for e in past if c['ip'] in (e[3] if len(e) > 3 else [])), 1)
        tail = f', ноды: {", ".join(c["nodes"])}' if c['nodes'] else ''
        if times >= CONC_CHECKS:
            add('conn-host!:' + c['ip'], 70, f'подключение к ноде с IP хостинга {c["ip"]} ({holder(ipinfo, c["ip"])[:40]}) держится: '
                                             f'{times} проверок за сутки — сервер-посредник' + tail, ip=c['ip'])
        else:
            add('conn-host:' + c['ip'], 15, f'подключение к ноде с IP хостинга {c["ip"]} ({holder(ipinfo, c["ip"])[:40]}) — '
                                            f'разово так бывает при втором VPN; наблюдаю' + tail, ip=c['ip'])
    # запросы подписки: запрещённый клиент или сервер
    for r in (ix['subs'].get(k) or [])[:50]:
        if now - r['at'] > 3 * 86400:
            break
        if SERVER_UA.search(r['ua']) and not CLIENT_UA.search(r['ua']):
            add('sub-server:' + r['ua'][:30], CRIT, f'подписку запрашивал сервер или скрипт: {r["ua"]}', True)
        elif r['type'] in BLOCKED:
            add('sub-block:' + r['ua'][:30], 40, f'подписку пытались забрать запрещённым клиентом: {r["ua"] or "без User-Agent"}'
                + (f' (правило «{r["rule"]}»)' if r['rule'] else ''))
    week = [h for h, (_f, last) in ((ex.get('hw') or {}).get(k) or {}).items() if last >= now - 7 * 86400]
    if len(week) >= lim * 2 and len(week) >= lim + 4:
        add('churn', 50, f'за 7 дней {len(week)} разных устройств при лимите {lim}: старые удаляют, новые добавляют — '
                         f'похоже на перепродажу')
    elif len(week) >= lim + 3:
        add('churn', 25, f'за 7 дней {len(week)} разных устройств при лимите {lim}')
    subips = [ip for ip, t in ((ex.get('subip') or {}).get(k) or {}).items() if t >= now - 86400]
    subnets = len({net_of(ipinfo, ip) for ip in subips if ip not in ix['sellers']} - ix['seller_nets'])  # не IP, а сети: у телефона IP меняется сам
    if subnets > 3 * max(lim, len(devs)) + 2:
        add('subnets', 25, f'за сутки ссылку подписки забирали из {subnets} разных сетей при лимите {lim} устройств — '
                           f'похоже, ссылкой делятся')
    hours = active_hours((ex.get('hourly') or {}).get(k), now)
    # у двух-трёх телефонов разных людей часы с трафиком складываются в круглые сутки сами: признак — только если он ещё и ровный, как у сервера
    if len(devs) <= 3 and hours is not None and hours['active'] >= 22 and hours['total'] >= 5 * 2**30 and (len(devs) <= 1 or steady(hours['hours'])):
        add('flat', 30, f'трафик идёт почти круглые сутки{" и ровно, без пауз" if len(devs) > 1 else ""}: {hours["active"]} ч из 24, {gb(hours["total"])} — '
                        f'так чаще качает сервер, чем человек')
    tor = [t for t in ix['torrent'].get(k, []) if t >= now - 7 * 86400]
    if len(tor) >= 3:
        add('torrent', 20, f'торренты: {len(tor)} срабатываний Torrent Blocker за неделю')
    if conf.get('hour_gb') and not u.get('cap'):   # с лимитом трафика человек расходует своё
        n, top = gx.fast_hours(pts, now, conf['hour_gb'])
        if n:
            add('rate', 50 if n >= 3 else 20, f'расход до {top:.0f} ГБ в час — быстрее порога {conf["hour_gb"]} ГБ/ч, часов за сутки: {n}')
    # сканер и госсети
    if conf.get('scout', True):
        seen_ips = {ip for ip, t in ((ex.get('subip') or {}).get(k) or {}).items() if t >= now - 2 * 86400} | mine_ips
        gov = sorted(seen_ips & set(ex.get('gov') or ()))
        h = hist.get(k) or {}
        spent = u['used'] - h[min(h)] if len(h) >= 5 and u['used'] >= h[min(h)] else None
        sc = gx.scout(u, (ex.get('fetch') or {}).get(k) or {}, spent, bool(ix['conn'].get(k)),
                      [r['ua'] for r in (ix['subs'].get(k) or [])], gov, now)
        if sc:
            add('scout!' if sc['strong'] else 'scout', 80 if sc['strong'] else 20, sc['text'], ip=gov[0] if gov else None)
        if gov and not (sc and sc['strong']):
            add('gov', 20, f'IP из госсети: {gov[0]} — так бывает и у клиента на работе', ip=gov[0])
    y, base = traffic(hist.get(k) or {}, now, conf['tz'])
    # трафик при прочих равных: против тех, у кого столько же устройств
    if 'peers' not in ex:
        ex['peers'] = peers(ix, hist, now, conf['tz'])
    avg, norm = daily(hist.get(k) or {}, now, conf['tz']), norm_for(ex['peers'], len(devs))
    much = much_for(ex['peers'], len(devs), int(u.get('limit') or 0))
    if avg is not None and much and avg >= much:
        add('peer', 75 if avg >= 2 * much else 50, f'в среднем {gb(avg)} в сутки: для такого числа устройств ({len(devs)}) много — уже от {gb(much)}. '
                                                   f'Половина похожих клиентов тратит меньше {gb(norm)}')
    if y is not None:
        if conf['day_gb'] and y > conf['day_gb'] * 2**30:
            usual_here = bool(norm and y <= 2 * norm)
            add('day', 10 if usual_here else 40, f'за вчера {gb(y)} — больше порога {conf["day_gb"]} ГБ'
                + (', но для такого числа устройств это обычно' if usual_here else ''))
        if conf['spike'] and base and base > 2**30 and y > 5 * 2**30 and y > conf['spike'] * base:
            # вдесятеро больше своего и сверх порога — сам по себе повод сообщить
            add('spike', 50 if y >= 10 * base and conf['day_gb'] and y > conf['day_gb'] * 2**30 else 30, f'за вчера {gb(y)} — в {fold(y / base)} больше обычного ({gb(base)} в сутки)')
    uniq = {}
    for r in reasons:  # одна и та же причина — один раз
        uniq.setdefault(r['code'], r)
    for code in (ex.get('soft') or {}).get(k) or ():      # объём посчитан за сервером продавца: он завышен, судить по нему нельзя
        if code in uniq:
            uniq[code] = {**uniq[code], 'w': 0, 'text': uniq[code]['text'] + usage.SOFT}
    mute = set(conf.get('mute') or ())
    reasons = sorted((r for r in uniq.values() if r['crit'] or gx.sign_of(r['code']) not in mute), key=lambda r: -r['w'])
    # «много за вчера», «выше обычного», «больше других» — об одних и тех же гигабайтах: в счёт идёт только самый сильный
    top = next((r for r in reasons if r['code'] in usage.VOLUME and r['w']), None)
    reasons = [{**r, 'w': 0, 'same': True} if r['code'] in usage.VOLUME and r['w'] and r is not top else r for r in reasons]
    score = sum(r['w'] for r in reasons)
    crit = any(r['crit'] for r in reasons)
    strikes = (ex.get('strike') or {}).get(k) or {}
    before = len([d for d in strikes if d != day_of(now, conf['tz'])])
    if before >= 2 and score >= 30:
        reasons.append({'code': 'repeat', 'w': 20, 'text': 'за последний месяц уже попадался, и не один день', 'crit': False})
        score += 20
    level_of = gx.trust(u, hist.get(k), strikes, now)
    warn = WARN + 25 if level_of == 'trusted' else WARN - 10 if level_of == 'new' else WARN   # критичное видно при любом доверии
    level = 'crit' if crit or score >= CRIT else 'warn' if score >= warn else ''
    return {'key': k, 'name': u['name'], 'tg': u['tg'], 'handle': u.get('handle', ''), 'status': u['status'], 'score': score,
            'crit': crit, 'level': level, 'dev_list': [dev_brief(d, ipinfo) for d in devs][:12],
            'reasons': reasons, 'devices': len(devs), 'ips': len(ips), 'addrs': addrs, 'nets': nets, 'daily': avg, 'norm': norm, 'much': much,
            'over': any(gx.sign_of(r['code']) in OVER for r in reasons), 'sub_nets': subnets,
            'nets_checks': sum(1 for e in past if e[1] > lim), 'limit': u['limit'], 'yesterday': y, 'usual': base,
            'week_devices': len(week), 'sub_ips': len(subips), 'active_hours': hours['active'] if hours else None,
            'torrents': len(tor), 'trust': level_of, 'strikes': len(strikes)}


def seller_volume(found: list[dict], ix: dict, seen: dict, exits, month) -> dict:
    """У кого объём трафика — это в основном ноды-выходы для серверов продавца: {ключ: [признаки, которым нельзя верить]}.
    Нода качает с запасом, клиент обрывает — лишнее уже посчитано. seen — кого видели за продавцом; month(ids) — расход по дням."""
    out: dict[str, list] = {}
    for f in found:
        codes = [r['code'] for r in f['reasons'] if r['code'] in usage.VOLUME]
        if not codes or f['key'] not in seen or not exits or len(out) >= 40:
            continue
        try:
            m = month(ix['users'][f['key']]['ids'])
        except Exception as e:  # noqa: BLE001 — панель не ответила: он ходит через продавца, лучше не обвинять зря
            log.info('guard seller volume: %s', e)
            m = None
        bad = [c for c in codes if m is None or usage.share(m, exits, usage.VOLUME[c]) >= .5]
        if bad:
            out[f['key']] = bad
    return out


def analyze(data: dict, conf: dict, hist: dict, ipinfo: dict, now: float, ix: dict | None = None, ex: dict | None = None) -> list[dict]:
    """Подозрительные пользователи (от WARN или с критичным признаком), по убыванию баллов. Отключённые — не в счёт.
    ipinfo — {ip: {'holder': …}} (что успели узнать); hist — отметки трафика (remember_traffic)."""
    ix, ex = ix or index(data, conf.get('names')), dict(ex or {})
    ex['peers'] = peers(ix, hist, now, conf['tz'])
    out = [f for f in (judge(ix, k, conf, hist, ipinfo, now, ex) for k in ix['users'] if k not in ix['banned']) if f['level']]
    return sorted(out, key=lambda x: -x['score'])


def signature(f: dict) -> str:
    # другой IP хостинга (выход чужого VPN меняется каждый день) — тот же самый признак
    codes = {'host' if r['code'].startswith('host:') else r['code'] for r in f['reasons']}
    return hashlib.sha1('|'.join(sorted(codes)).encode()).hexdigest()[:12]


def fresh(found: list[dict], seen: dict, ok: set[str], now: float) -> list[dict]:
    """О ком писать: новый набор признаков, или прошла неделя; из «всё в порядке» — только с новым критичным признаком."""
    out = []
    for f in found:
        s = seen.get(f['key']) or {}
        sig = signature(f)
        if f['key'] in ok:
            known = set(s.get('codes') or [])
            if not any(r['crit'] and r['code'] not in known for r in f['reasons']):
                continue
        elif s.get('sig') == sig and now - s.get('ts', 0) < REMIND:
            continue
        out.append(f)
    return out


def dev_brief(d: dict, ipinfo: dict | None = None) -> dict:
    """Устройство для сообщения: что это, каким клиентом, откуда."""
    sysname = ' '.join(x for x in (d['platform'], d['os']) if x)
    return {'hwid': d['hwid'], 'what': ' · '.join(x for x in (d['model'], sysname) if x) or 'платформа неизвестна',
            'platform': d['platform'], 'ua': d['ua'], 'ip': d['ip'], 'net': holder(ipinfo or {}, d['ip']) if d['ip'] else '',
            'server': bool(SERVER_UA.search(' '.join((d['ua'], d['hwid']))) and not CLIENT_UA.search(d['ua'])),
            'created': d.get('created')}


_COPY = re.compile(r'\b(?:\d{1,3}\.){3}\d{1,3}\b|\b(?:bobr_\d+|\d+_\d+)\w*', re.I)


def copyable(text_: str) -> str:
    """HTML-текст, где IP и имена подписок — <code> (в Telegram копируются по нажатию)."""
    return _COPY.sub(lambda m: f'<code>{m.group(0)}</code>', html.escape(text_))


def dev_line(b: dict) -> str:
    e = html.escape
    icon = '🖥' if DESKTOP.search(b['platform'] or '') else '🤖' if b['server'] else '📱'
    out = f'{icon} <b>{e(b["what"])}</b>' + (f' · {e(b["ua"][:60])}' if b['ua'] else ' · без User-Agent')
    if b['ip']:
        out += f'\n     IP <code>{e(b["ip"])}</code>' + (f' ({e(b["net"][:40])})' if b['net'] else '')
    out += f'\n     HWID <code>{e(b["hwid"])}</code>'
    return out


def text(prof: dict, f: dict, done: str = '', ai: dict | None = None, show: int = 6) -> str:
    """Сообщение о подозрительном: имя и @ копируются нажатием, у признаков — какое устройство и откуда, ниже — все устройства."""
    e = html.escape
    who = f'<code>{e(f["name"])}</code>' + (f' · <code>{e(f["handle"])}</code>' if f.get('handle') else '')
    lines = [f'{LEVELS[f["level"]]} <b>Подозрительная подписка</b> · {e(prof["name"])}', who,
             f'Устройств: {f["devices"]}' + (f' из {f["limit"]}' if f.get('limit') else '')
             + (f' · сейчас подключён из {f["nets"]} сет{"и" if f["nets"] == 1 else "ей"} ({f["ips"]} IP)' if f.get('ips') else '')
             + (' · давний клиент без нарушений' if f.get('trust') == 'trusted' else ' · новый клиент' if f.get('trust') == 'new' else ''), '']
    shown = set()
    for r in f['reasons'][:8]:
        lines.append(('🔴 ' if r.get('crit') else '• ') + copyable(r['text']))
        if r.get('dev') and r['dev']['hwid'] in shown:
            lines.append(f'   ↳ то же устройство: {html.escape(r["dev"]["what"])}')
        elif r.get('dev'):
            lines.append('   ' + dev_line(r['dev']).replace('\n', '\n   '))
            shown.add(r['dev']['hwid'])
    rest = [b for b in f.get('dev_list') or [] if b['hwid'] not in shown]
    if rest:
        lines += ['', '<b>Устройства:</b>'] + [dev_line(b) for b in rest[:show]]
        if len(rest) > show:
            lines.append(f'… и ещё {len(rest) - show}' if show else f'{len(rest)} — в карточке подписчика')
    if ai:
        lines += ['', ai_line(ai)]
    if done:
        lines += ['', done]
    out = '\n'.join(lines)
    if len(out) > 3900 and rest and show:   # не влезло — меньше устройств, а вывод нейросети оставляем целиком
        return text(prof, f, done, ai, show - 1)
    if len(out) > 3900:  # Telegram: не больше 4096 — срезаем по строкам, чтобы не порвать разметку
        keep, n = [], 0
        for line in lines:
            if n + len(line) > 3800:
                keep.append('…')
                break
            keep.append(line)
            n += len(line) + 1
        out = '\n'.join(keep)
    return out


# подтверждение действия: подпись, что будет, цвет
CONFIRM = {'l': ('🐢 Да, ограничить', 'Клиент перейдёт в ограниченный сквад. Вернуть можно в его карточке.', 'primary'),
           'r': ('🔄 Да, перевыпустить', 'Старая ссылка и ключи перестанут работать у всех, кому клиент их дал. Новую ссылку ему нужно передать.', 'danger'),
           'd': ('⛔ Да, отключить', 'Клиент потеряет доступ, пока вы не включите его в панели.', 'danger'),
           'o': ('✅ Да, всё в порядке', 'Дальше бот напишет об этом клиенте, только если появится что-то критичное.', 'success')}
ADVISE = {'none': 'Страж: похоже, всё в порядке', 'watch': 'Страж советует наблюдать', 'message': 'Страж советует написать клиенту',
          'revoke': 'Страж советует перевыпустить', 'disable': 'Страж советует отключить'}


def brief(prof: dict, f: dict, done: str = '', ai: dict | None = None) -> str:
    """Первый экран сообщения Стража: совет, кто это и до трёх признаков. Всё остальное — text() на обороте."""
    e = html.escape
    head = 'Страж принял меры' if done else ADVISE.get((ai or {}).get('action') or '', 'Страж · нужна проверка')
    who = f'<code>{e(f["name"])}</code>' + (f' · <code>{e(f["handle"])}</code>' if f.get('handle') else '')
    facts = [f'{f["devices"]}' + (f' из {f["limit"]}' if f.get('limit') else '') + ' устр.']
    if f.get('ips'):
        facts.append(f'{f["nets"]} {cards.plural(f["nets"], "сеть", "сети", "сетей")} сейчас')
    if f.get('trust') in ('trusted', 'new'):
        facts.append('давний клиент' if f['trust'] == 'trusted' else 'новый клиент')
    lines = [f'🧐 <b>{head}</b>', who, e(prof['name']) + ' · ' + ' · '.join(facts), '']
    if done:
        lines += [done, '']
    top = sorted(f['reasons'], key=lambda r: not r.get('crit'))
    lines += [('🔴 ' if r.get('crit') else '• ') + copyable(r['text'] if len(r['text']) <= 120 else r['text'].split(' — ')[0]) for r in top[:3]]
    if len(top) > 3:
        lines.append(f'… и ещё {len(top) - 3} — в «Подробнее»')
    if ai:
        lines += ['', f'🤖 Оценка ИИ: {e(VERDICTS[ai["verdict"]])}, уверенность {ai["confidence"]}%'] + ([f'<i>{e(shorten(ai["summary"], 260))}</i>'] if ai.get('summary') else [])
    return '\n'.join(lines)


# ───────── итог дня ─────────
NIGHT_SYSTEM = """Ты — аналитик VPN-сервиса (панель Remnawave). Раз в сутки тебе дают обезличенные сводки по подписчикам,
которых бот-страж за день счёл подозрительными (у каждого id вида S1, S2…). Твоя задача — разобрать каждого и сказать
владельцу, с кем действительно надо что-то делать, а где ложная тревога.

Главное правило сервиса: в пределах купленного лимита устройств клиент распоряжается подпиской как угодно. Сколько у него
устройств (хоть 47 из 50), насколько они разные, какие приложения, в каких городах, как быстро добавлены, чьи они —
НЕ признак раздачи и НЕ повод писать клиенту. Никогда не делай вывод «раздаёт» из числа или разнообразия устройств, пока
devices не больше device_limit. Общее устройство с другим действующим аккаунтом — обычно вторая подписка того же человека.

На что смотреть, по важности:
1. Активных IP одновременно больше лимита устройств: active_addresses_right_now и networks_right_now против device_limit.
   Адреса уже посчитаны без соседних адресов одного оператора. Разово это бывает (переключение Wi-Fi и мобильной сети);
   важно, повторяется ли: checks_last_24h_with_more_networks_than_limit и checks_last_24h_with_more_addresses_than_limit.
2. Устройство, которое было у ОТКЛЮЧЁННОГО аккаунта (linked_accounts со status DISABLED). Истёкший (EXPIRED) — не
   нарушение. Разбери связь: совпало само устройство — сильный факт, имя компьютера — средний, только IP — слабый
   (адрес оператора общий у многих). this_account_created_after_ban = true — похоже на обход бана. expired_before_disable
   = true — аккаунт, вероятно, отключили после окончания срока, это не бан. Оба аккаунта давно существуют
   параллельно — может быть один владелец: предложи проверить, за что отключили первый.
3. Аномальный трафик при прочих равных: average_gb_per_day против typical_gb_per_day_for_same_device_count (обычный расход
   у подписчиков с таким же числом устройств) и против его собственных прошлых дней. typical — середина
   группы, а не предел: половина честных клиентов выше неё. Много — только от too_much_gb_per_day_from.
   hours_with_traffic_last_24h 22–24 при двух и более устройствах — норма: телефоны разных людей вместе закрывают сутки.
   Большой трафик сам по себе не раздача: назови аномалию, во сколько раз больше, и что проверить.
4. Устройство-сервер (3x-ui, xray, curl), постоянное подключение с хостинга, сбор пробных периодов.
Обычное приложение, забравшее подписку с IP хостинга, — чаще всего человек с включённым вторым VPN.
net.seller = true — владелец сам пускает клиентов через серверы продавца: это не сеть клиента и НЕ признак посредника.
Не выдумывай фактов, которых нет в сводке.

Ответ — строго JSON на русском:
{"summary": "3–5 предложений: что за день видно в целом, на кого обратить внимание в первую очередь",
 "users": [{"id": "S1",
            "verdict": "honest"|"family"|"sharing"|"traffic"|"reselling"|"relay"|"evasion"|"unclear",
            "confidence": 0-100,
            "action": "none"|"watch"|"message"|"revoke"|"disable",
            "why": "1–2 предложения: главные факты за вывод и, если есть, против"}]}
Разбери всех из списка, по одному элементу на каждый id."""

NIGHT_ACT = {'revoke', 'disable', 'message'}


def night_clean(raw: dict, ids: dict) -> dict:
    """Ответ нейросети → {summary, users: [{key, verdict, confidence, action, why}]}; чужие id отбрасываем."""
    raw = raw if isinstance(raw, dict) else {}
    users, seen = [], set()
    for x in raw.get('users') or []:
        if not isinstance(x, dict) or x.get('id') not in ids or x['id'] in seen:
            continue
        seen.add(x['id'])
        a = ai_clean({**x, 'summary': x.get('why')})
        users.append({'key': ids[x['id']], 'verdict': a['verdict'], 'confidence': a['confidence'], 'action': a['action'],
                      'why': shorten(a['summary'], 400)})
    return {'summary': str(raw.get('summary') or '')[:1500], 'users': users}


def night_text(prof: dict, rep_: dict) -> str:
    """Итог дня для Telegram: кого проверить и что сделать, кого наблюдать, где ложная тревога."""
    e = html.escape
    day = '.'.join(reversed(rep_['day'].split('-')[1:]))
    who = lambda u: f'<code>{e(u["name"])}</code>' + (f' · <code>{e(u["handle"])}</code>' if u.get('handle') else '')  # noqa: E731
    act = [u for u in rep_['users'] if u['action'] in NIGHT_ACT]
    watch = [u for u in rep_['users'] if u['action'] == 'watch']
    calm = [u for u in rep_['users'] if u['action'] == 'none']
    lines = [f'🌙 <b>Итог дня стража</b> · {e(prof["name"])} · {day}', '', e(rep_['summary']) if rep_['summary'] else '']
    if act:
        lines += ['', f'<b>Действовать ({len(act)}):</b>']
        for u in act[:12]:
            lines.append(f'{"🔴" if u["action"] == "disable" else "🟠"} {who(u)} — {e(VERDICTS[u["verdict"]])} ({u["confidence"]}%), '
                         f'совет: {e(AI_ACTIONS[u["action"]])}\n   <i>{e(u["why"])}</i>')
    if watch:
        lines += ['', f'<b>Понаблюдать ({len(watch)}):</b>']
        lines += [f'🟡 {who(u)} — {e(VERDICTS[u["verdict"]])}: <i>{e(shorten(u["why"], 220))}</i>' for u in watch[:10]]
    if calm:
        lines += ['', f'<b>Похоже, ложная тревога ({len(calm)}):</b> ' + ', '.join(f'<code>{e(u["name"])}</code>' for u in calm[:15])
                  + (f' и ещё {len(calm) - 15}' if len(calm) > 15 else '')]
    if not rep_['users']:
        lines += ['', 'За сутки подозрительных не было.']
    lines += ['', 'Карточки и кнопки — в разделе «Страж» панели управления. Нейросеть может ошибаться: решение за вами.']
    out, n = [], 0
    for line in lines:
        if n + len(line) > 3800:
            out.append('…')
            break
        out.append(line)
        n += len(line) + 1
    return '\n'.join(out)


# ───────── память между проверками ─────────
def remember_devices(hw: dict, ix: dict, now: float) -> dict:
    """Какие HWID были у подписчика за HW_DAYS: {ключ: {hwid: [впервые, последний раз]}}."""
    out = {}
    for k in ix['users']:
        cur = {h: list(v) for h, v in (hw.get(k) or {}).items() if v[1] >= now - HW_DAYS * 86400}
        for d in ix['dev'].get(k, []):
            first = (cur.get(d['hwid']) or [d['created'] or now])[0]
            cur[d['hwid']] = [first, now]
        if cur:
            out[k] = cur
    return out


def remember_subips(mem: dict, ix: dict, now: float) -> dict:
    """С каких IP забирали подписку: {ключ: {ip: когда последний раз}} за SUBIP_KEEP."""
    out = {}
    for k in ix['users']:
        cur = {ip: t for ip, t in (mem.get(k) or {}).items() if t >= now - SUBIP_KEEP}
        for r in ix['subs'].get(k) or []:
            if r['ip'] and r['ip'] not in ix['own'] and r['at'] >= now - SUBIP_KEEP:
                cur[r['ip']] = max(cur.get(r['ip'], 0), r['at'])
        if cur:
            out[k] = cur
    return out


def remember_hourly(mem: dict, users: list[dict], now: float) -> dict:
    """Счётчик трафика каждый проход: {ключ: [[время, байт], …]} за сутки. Без изменений — только последняя отметка."""
    out = {}
    for u in users:
        pts = [p for p in (mem.get(u['key']) or []) if p[0] >= now - HOURLY_KEEP and p[1] <= u['used']] + [[now, u['used']]]
        out[u['key']] = pts[-30:] if len({p[1] for p in pts}) > 1 else pts[-1:]
    return out


def steady(hours: list[int]) -> bool:
    """Ровный расход: почти в каждом часе не меньше трети среднего. У людей есть ночь и вечерние пики, у сервера — нет."""
    avg = sum(hours) / len(hours) if hours else 0
    return avg > 0 and sum(1 for x in hours if x >= avg / 3) >= len(hours) - 2


def active_hours(pts: list | None, now: float) -> dict | None:
    """Сколько из последних 24 часов шёл трафик (от ACTIVE_HOUR) и сколько всего; None — отметок за сутки мало."""
    pts = sorted(p for p in (pts or []) if p[0] >= now - 25 * 3600)
    pairs = [(a, b) for a, b in zip(pts, pts[1:]) if 0 < b[0] - a[0] <= 2 * 3600 and b[1] >= a[1]]
    if len(pairs) < 20:
        return None
    by_hour: dict[int, int] = {}
    for a, b in pairs:
        by_hour[int(b[0] // 3600)] = by_hour.get(int(b[0] // 3600), 0) + b[1] - a[1]
    last = int(now // 3600)
    hours = [by_hour.get(h, 0) for h in range(last - 23, last + 1)]
    return {'active': sum(1 for x in hours if x >= ACTIVE_HOUR), 'total': sum(hours), 'hours': hours}


def tenant(prof: dict, admins=()) -> str:
    """Чьи это группы: общий чёрный список — только между группами одного владельца."""
    made = str(prof.get('created_by') or '')
    owner = str(prof.get('owner_tg_id') or prof.get('owner') or '')
    if owner:
        return 'owner:' + owner.lower()
    if made and made not in {str(a) for a in admins}:
        return 'user:' + made
    return 'admin'


def remember_bans(ban: dict, ix: dict, pid: int, now: float) -> dict:
    """Чёрный список владельца: HWID и имена ПК отключённых подписчиков из всех его групп ({hw|pc: {что: [группа, когда]}})."""
    out = {kind: {x: v for x, v in (ban.get(kind) or {}).items() if v[0] != pid} for kind in ('hw', 'pc')}
    for k in ix['banned']:
        for d in ix['dev'].get(k, []):
            if d['hwid'] not in ix.get('common_hw', ()):
                out['hw'][d['hwid']] = [pid, now]
            if pc_name(d) and pc_name(d) not in ix.get('common_pc', ()):
                out['pc'][pc_name(d)] = [pid, now]
    for kind in ('hw', 'pc'):  # не больше 20 000 записей: старые уходят
        if len(out[kind]) > 20000:
            out[kind] = dict(sorted(out[kind].items(), key=lambda x: -x[1][1])[:20000])
    return out


def others(ban: dict, pid: int) -> dict:
    """Записи чёрного списка из других групп."""
    return {kind: {x: v for x, v in (ban.get(kind) or {}).items() if v[0] != pid} for kind in ('hw', 'pc')}


# ───────── разбор нейросетью ─────────
AI_SYSTEM = """Ты помогаешь владельцу VPN-сервиса (панель Remnawave) понять, честный ли подписчик или он раздаёт либо
перепродаёт подписку. Тебе дают обезличенную сводку по одному подписчику: признаки, которые нашёл бот (с баллами),
устройства (HWID: платформа, модель, клиент, сеть, хостинг ли), IP подключений к нодам за последний час (сеть, хостинг ли,
к каким нодам), последние запросы подписки (клиент, ответ правила), трафик по дням и связи с другими аккаунтами.

Главное правило сервиса: в пределах купленного лимита устройств клиент распоряжается подпиской как угодно. Сколько у него
устройств (хоть 47 из 50), насколько они разные, какие приложения, в каких городах, как быстро добавлены, чьи они —
НЕ признак раздачи и НЕ повод писать клиенту. Никогда не делай вывод «раздаёт» из числа или разнообразия устройств, пока
devices не больше device_limit. Общее устройство с другим действующим аккаунтом — обычно вторая подписка того же человека.

На что смотреть, по важности:
1. Активных IP одновременно больше лимита устройств: active_addresses_right_now и networks_right_now против device_limit.
   Адреса уже посчитаны без соседних адресов одного оператора. Разово это бывает (переключение Wi-Fi и мобильной сети);
   важно, повторяется ли: checks_last_24h_with_more_networks_than_limit и checks_last_24h_with_more_addresses_than_limit.
2. Устройство, которое было у ОТКЛЮЧЁННОГО аккаунта (linked_accounts со status DISABLED). Истёкший (EXPIRED) — не
   нарушение. Разбери связь: совпало само устройство — сильный факт, имя компьютера — средний, только IP — слабый
   (адрес оператора общий у многих). this_account_created_after_ban = true — похоже на обход бана. expired_before_disable
   = true — аккаунт, вероятно, отключили после окончания срока, это не бан. Оба аккаунта давно существуют
   параллельно — может быть один владелец: предложи проверить, за что отключили первый.
3. Аномальный трафик при прочих равных: average_gb_per_day против typical_gb_per_day_for_same_device_count (обычный расход
   у подписчиков с таким же числом устройств) и против его собственных прошлых дней. typical — середина
   группы, а не предел: половина честных клиентов выше неё. Много — только от too_much_gb_per_day_from.
   hours_with_traffic_last_24h 22–24 при двух и более устройствах — норма: телефоны разных людей вместе закрывают сутки.
   Большой трафик сам по себе не раздача: назови аномалию, во сколько раз больше, и что проверить.
4. Устройство-сервер (3x-ui, xray, curl), постоянное подключение с хостинга, сбор пробных периодов.
Обычное приложение, забравшее подписку с IP хостинга, — чаще всего человек с включённым вторым VPN.
net.seller = true — владелец сам пускает клиентов через серверы продавца: это не сеть клиента и НЕ признак посредника.

Какой вывод выбрать: honest или family — лимит не превышен и других фактов нет; sharing — только выход за лимит;
traffic — аномальный трафик без других фактов; evasion — устройство отключённого; reselling или relay — сервер,
хостинг, перепродажа.
Не выдумывай фактов, которых нет в сводке. Мало данных — так и скажи (verdict "unclear").

Ответ — строго JSON на русском:
{"verdict": "honest"|"family"|"sharing"|"traffic"|"reselling"|"relay"|"evasion"|"unclear",
 "confidence": 0-100,
 "summary": "2–3 коротких предложения, до 350 знаков: сначала что именно подозрительно (или что ничего), потом почему. Не перечисляй всё, что в порядке",
 "evidence": ["до 5 фактов из сводки, на которых основан вывод"],
 "doubts": ["до 3 фактов, которые говорят в пользу клиента или против вывода"],
 "action": "none"|"watch"|"message"|"revoke"|"disable",
 "check": ["до 3 вещей, которые админу стоит проверить руками"]}"""

VERDICTS = {'honest': 'честный клиент', 'family': 'семья или друзья', 'sharing': 'пользуется сверх лимита', 'traffic': 'аномальный трафик',
            'reselling': 'перепродаёт подписку', 'relay': 'сервер-посредник', 'evasion': 'обход бана', 'unclear': 'неясно'}
AI_ACTIONS = {'none': 'ничего не делать', 'watch': 'понаблюдать', 'message': 'написать клиенту',
              'revoke': 'перевыпустить подписку', 'disable': 'отключить'}


def _mask(ip: str) -> str:
    """IP без хвоста: сети нейросети хватает, сам адрес ей не нужен."""
    parts = ip.split('.')
    return '.'.join(parts[:2] + ['x', 'x']) if len(parts) == 4 else ip[:9] + '…'


_IPV4 = re.compile(r'\b(\d{1,3})\.(\d{1,3})\.\d{1,3}\.\d{1,3}\b')


def _scrub(text: str, secrets_: list[str]) -> str:
    """Текст признака без имён, HWID и полных IP."""
    for x in sorted({x for x in secrets_ if x and len(x) >= 3}, key=len, reverse=True):
        text = text.replace(x, '«скрыто»')
    return _IPV4.sub(lambda m: f'{m.group(1)}.{m.group(2)}.x.x', text)


def ai_input(card: dict, now: float) -> str:
    """Сводка карточки без имени, TG ID, HWID и полных IP."""
    hide = [card['name'], str(card.get('tg') or ''), card.get('handle') or '', (card.get('handle') or '').lstrip('@')] + [x['name'] for x in card['links']] + [d['hwid'] for d in card['device_list']]
    hide += [d['hwid'][:40] for d in card['device_list']] + [d['model'] for d in card['device_list'] if pc_name(d)]
    days = lambda t: None if not t else round((now - t) / 86400, 1)  # noqa: E731
    net = lambda x: {k: x[k] for k in ('holder', 'hosting', 'own', 'seller') if k in x} if x else None  # noqa: E731
    out = {
        'score': card['score'], 'level': card['level'] or 'clean', 'status': card['status'],
        'device_limit': card['limit'], 'devices': card['devices'], 'ips_right_now': card['ips'], 'networks_right_now': card.get('nets'),
        'active_addresses_right_now': card.get('addrs'),
        'checks_last_24h_with_more_networks_than_limit': card.get('nets_checks'),
        'checks_last_24h_with_more_addresses_than_limit': sum(1 for e in card.get('conc_history') or [] if card['limit'] and e['ips'] > card['limit']),
        'average_gb_per_day': None if card.get('daily') is None else round(card['daily'] / 2**30, 1),
        'typical_gb_per_day_for_same_device_count': None if not card.get('norm') else round(card['norm'] / 2**30, 1),
        'too_much_gb_per_day_from': None if not card.get('much') else round(card['much'] / 2**30, 1),
        'reasons': [{'text': _scrub(r['text'], hide), 'points': r['w'], 'critical': r['crit']} for r in card['reasons']],
        'device_list': [{'platform': d['platform'], 'os': d['os'], 'model': 'уникальное имя ПК' if pc_name(d) else d['model'],
                         'server_like': d['server'], 'client': _scrub(d['ua'], hide), 'added_days_ago': days(d['created']), 'ip': _mask(d['ip']) if d['ip'] else None,
                         'net': net(d.get('net'))} for d in card['device_list'][:20]],
        'connections': [{'ip': _mask(c['ip']), 'net': net(c.get('net')), 'nodes': c['nodes'], 'live': c['live'],
                         'seen_hours_ago': None if not c['last'] else round((now - c['last']) / 3600, 1)} for c in card['conn_list'][:30]],
        'subscription_requests': [{'client': _scrub(r['ua'], hide), 'answer': r['type'], 'rule': r['rule'], 'blocked': r['blocked'],
                                   'hours_ago': round((now - r['at']) / 3600, 1) if r['at'] else None, 'net': net(r.get('net'))}
                                  for r in card['subs'][:10]],
        'traffic_gb_by_day': {t['day']: round(t['bytes'] / 2**30, 2) for t in card['traffic']},
        'distinct_devices_last_7_days': card.get('week_devices'),
        'subscription_fetch_ips_last_24h': len(card.get('sub_ips') or []),
        'hours_with_traffic_last_24h': card.get('active_hours'),
        'torrent_blocks_last_7_days': card.get('torrents'),
        'policy': 'в пределах лимита устройств клиент распоряжается подпиской как угодно',
        'linked_accounts': [{'status': x['status'], 'shared': ['device' if v == 'устройство' else 'pc_name' if v.startswith('имя ПК') else 'ip'
                                                               for v in x['via']],
                             **({'disabled_days_ago': days(x.get('off_at')), 'expired_before_disable': x.get('off_expired'),
                                 'this_account_created_after_ban': x.get('newer')} if x['status'] == 'DISABLED' else {})}
                            for x in card['links'][:10]],
    }
    if card.get('conn_err'):
        out['note'] = 'ноды не отдали IP подключений'
    return json.dumps(out, ensure_ascii=False)


def ai_clean(raw: dict) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    lst = lambda k, n: [str(x)[:300] for x in (raw.get(k) or []) if x][:n]  # noqa: E731
    try:
        conf = max(0, min(100, int(raw.get('confidence') or 0)))
    except (TypeError, ValueError):
        conf = 0
    return {'verdict': raw.get('verdict') if raw.get('verdict') in VERDICTS else 'unclear', 'confidence': conf,
            'summary': shorten(str(raw.get('summary') or ''), 1000), 'evidence': lst('evidence', 5), 'doubts': lst('doubts', 3),
            'action': raw.get('action') if raw.get('action') in AI_ACTIONS else 'watch', 'check': lst('check', 3)}


def settle(a: dict, card: dict, field: str = 'summary') -> dict:
    """Лимит не превышен — вывод «раздаёт» не принимаем, что бы ни решила нейросеть."""
    if a['verdict'] != 'sharing' or card.get('over') or (card.get('limit') and card['devices'] > card['limit']):
        return a
    return {**a, 'verdict': 'unclear', 'action': 'none' if a['action'] in ('none', 'message', 'watch') else 'watch',
            field: 'Лимит устройств не превышен, поэтому это не раздача. ' + str(a.get(field) or '')}


def wrong(a: dict, f: dict | None = None) -> bool:
    """Нейросеть считает, что с клиентом что-то не так: такой вывод или совет действовать. Один только «аномальный трафик» с советом
    «понаблюдать» — не повод писать, если расход не в разы выше, чем у похожих подписчиков (признак peer)."""
    if f and a['verdict'] == 'traffic' and a['action'] in ('none', 'watch') and not f.get('over') and not any(r['code'] == 'peer' for r in f['reasons']):
        return False
    return a['verdict'] not in ('honest', 'family', 'unclear') or a['action'] in ('message', 'revoke', 'disable')


def ai_line(a: dict) -> str:
    """Одна-две строки разбора для сообщения в Telegram (HTML)."""
    e = html.escape
    return (f'🤖 <b>Нейросеть:</b> {e(VERDICTS[a["verdict"]])} ({a["confidence"]}%) — совет: {e(AI_ACTIONS[a["action"]])}'
            + (f'\n<i>{e(shorten(a["summary"], 900))}</i>' if a.get('summary') else ''))


def snapshot(data: dict, now: float) -> dict:
    """Последний срез панели для карточек: только то, что нужно, и без множеств (JSON)."""
    subs = {}
    for r in sorted(data.get('subs') or [], key=lambda r: -r['at']):
        lst = subs.setdefault(r['owner'], [])
        if len(lst) < SUBS_KEEP:
            lst.append(r)
    return {'at': now, 'users': [{**{k: v for k, v in u.items() if k != 'ids'}, 'ids': sorted(u['ids'])} for u in data['users']],
            'devices': data.get('devices') or [], 'conn': data.get('conn') or [], 'subs': [r for v in subs.values() for r in v],
            'own': sorted(data.get('own') or ()), 'sellers': sorted(data.get('sellers') or ()), 'seller_nets': sorted(data.get('seller_nets') or ()), 'via': data.get('via') or {}, 'conn_err': data.get('conn_err', ''), 'dev_err': data.get('dev_err', ''),
            'torrents': [t for t in data.get('torrents') or [] if t['at'] >= now - 7 * 86400]}


def unsnap(snap: dict) -> dict:
    return {**snap, 'users': [{**u, 'ids': set(u.get('ids') or [u['key']])} for u in snap.get('users') or []],
            'own': set(snap.get('own') or ())}


def facts(d: dict, places: list[dict] = ()) -> dict:
    """«Коротко» в карточке: что говорит за клиента, а что против — по тем же данным, без баллов."""
    out, lim = [], d.get('limit') or 0
    add = lambda tone, text_: out.append({'tone': tone, 'text': text_})  # noqa: E731
    if lim:
        add('bad' if d['devices'] > lim else 'ok', f'Устройств {d["devices"]} из {lim}' + (' — больше лимита' if d['devices'] > lim else ' — в пределах лимита'))
    if d.get('conn_err'):
        add('', 'Ноды не отдали IP подключений: сколько людей подключено сейчас, неизвестно')
    elif d.get('ips') and lim:
        over = max(d.get('addrs') or 0, d.get('nets') or 0) > lim
        add('warn' if over else 'ok', f'Сейчас подключён из {d["nets"]} сет{"и" if d["nets"] % 10 == 1 and d["nets"] % 100 != 11 else "ей"}'
            + (f' при лимите {lim}. Разово так бывает: телефон переключился с Wi-Fi на мобильную сеть' if over else ' — не больше, чем устройств по лимиту'))
    if lim and d.get('conc_history'):
        n = d.get('nets_checks') or 0
        add('bad' if n >= CONC_CHECKS else 'warn' if n else 'ok', f'Проверок за сутки, где сетей было больше лимита: {n} из {len(d["conc_history"])}'
            if n else 'За сутки ни разу не выходил за лимит')
    serv = [x for x in d['device_list'] if x['server']]
    if serv:
        add('bad', f'Среди устройств есть похожие на сервер: {len(serv)}')
    sold = [c for c in d['conn_list'] if c['net'].get('seller')]
    host = sorted({c['net']['holder'] for c in d['conn_list'] if c['net']['hosting'] and not c['net']['own'] and not c['net']['relay'] and c not in sold})
    if sold:
        add('', f'Через серверы продавца: {len(sold)} IP. Это не адреса клиента — откуда он сам, там не видно')
    if host:
        add('warn', 'Подключался с хостинга: ' + ', '.join(host[:3]) + '. Это сервер-посредник или второй VPN у клиента')
    elif len(d['conn_list']) > len(sold):
        add('ok', 'Подключается из обычных сетей, не с хостинга')
    banned = [x['name'] for x in d['links'] if x['status'] == 'DISABLED' and any(v == 'устройство' or v.startswith('имя ПК') for v in x['via'])]
    if banned:
        add('bad', 'То же устройство было у отключённого аккаунта: ' + ', '.join(banned[:3]))
    if d.get('daily') and d.get('much'):
        big, n = d['daily'] >= d['much'], d['devices']
        add('warn' if big else 'ok', f'В среднем {gb(d["daily"])} в сутки' + (f' — для {n} устройств много, уже от {gb(d["much"])}' if big
                                                                          else f'. Много для {n} устройств — от {gb(d["much"])}' if n > 1 else f'. Много для одного устройства — от {gb(d["much"])}'))
    st = (d.get('month') or {}).get('story') or {}
    if st.get('tone') == 'warn':
        add('warn', f'{st["title"]}. {st["text"]}')
    if d.get('torrents'):
        add('warn' if d['torrents'] >= 3 else '', f'Торренты за неделю: {d["torrents"]}')
    now_in = [p['city'] or p['country'] for p in places if p.get('live')]
    if now_in:
        add('warn' if lim and len(now_in) > lim else '', 'Сейчас: ' + ', '.join(now_in[:5]) + (f' и ещё {len(now_in) - 5}' if len(now_in) > 5 else ''))
    if d.get('trust') == 'trusted':
        add('ok', 'Давний клиент без нарушений')
    tones, red = {x['tone'] for x in out}, any(r.get('crit') for r in d.get('reasons') or [])
    head = ('bad', 'Есть серьёзные признаки — смотрите красное') if 'bad' in tones or red else \
        ('warn', 'Несколько признаков сразу — посмотрите внимательно') if d.get('level') == 'crit' else \
        ('warn', 'Есть на что посмотреть, но явного нарушения нет') if 'warn' in tones else ('ok', 'На нарушителя не похож')
    if serv:
        todo = 'Перевыпустите подписку: ссылка на сервере перестанет работать. Клиенту отправьте новую.'
    elif banned:
        todo = 'Посмотрите, за что отключили тот аккаунт. Если за раздачу — отключайте и этот.'
    elif 'bad' in tones:
        todo = 'Напишите клиенту, что лимит устройств превышен. Не поможет — перевыпустите подписку.'
    elif red:
        todo = 'Прочитайте критичный признак ниже: решение зависит от него.'
    elif 'warn' in tones or d.get('level') == 'crit':
        todo = st['todo'] if st.get('tone') == 'warn' and st.get('kind') != 'spike' and st.get('todo') else 'Пока ничего не отключайте. Если повторится, бот напишет сам.'
    else:
        todo = 'Ничего делать не нужно.' + ('' if d.get('ok') or not d.get('level') else ' Чтобы бот больше не писал об этом, нажмите «Всё в порядке».')
    order = {'bad': 0, 'warn': 1, 'ok': 2, '': 3}
    return {'tone': head[0], 'title': head[1], 'todo': todo, 'items': sorted(out, key=lambda x: order[x['tone']])}


def places(d: dict, find, past: list[dict] = ()) -> tuple[list[dict], dict, int]:
    """Города карточки: точки карты с адресами, {ip: место} и сколько адресов на карту не попало. past — история адресов (если включена).
    Свои ноды и WARP / iCloud Private Relay не показываем: это место сервера, а не человека."""
    ips: dict[str, dict] = {}

    def put(ip, kind, net=None, last=None, live=False, nodes=()):
        if not ip:
            return
        x = ips.setdefault(ip, {'ip': ip, 'kinds': [], 'holder': '', 'hide': False, 'last': 0, 'live': False, 'nodes': []})
        if kind not in x['kinds']:
            x['kinds'].append(kind)
        if net:
            x['holder'], x['hide'] = net['holder'] or x['holder'], x['hide'] or net['own'] or net['relay'] or net.get('seller', False)
        x['last'], x['live'] = max(x['last'], last or 0), x['live'] or live
        x['nodes'] += [n for n in nodes if n not in x['nodes']]
    for c in d['conn_list']:
        put(c['ip'], 'подключение', c['net'], c['last'], c['live'], c['nodes'])
    for v in d['device_list']:
        put(v['ip'], 'устройство ' + (v['model'] or v['platform'] or v['hwid'][:8]), v.get('net'))
    for s in d['sub_ips']:
        put(s['ip'], 'забирали ссылку', s['net'], s['at'])
    for p in past:
        put(p['ip'], 'раньше', None, p['last'], False, p['nodes'])
    pts, where, lost = {}, {}, 0
    for ip, x in ips.items():
        g = find(ip)
        if g:
            where[ip] = {'cc': g['cc'], 'text': ', '.join(v for v in (g['city'], g['country']) if v)}
        if not g or x.pop('hide'):
            lost += 1
            continue
        q = pts.setdefault(g['id'], {**g, 'n': 0, 'live': False, 'ips': []})
        q['n'], q['live'] = q['n'] + 1, q['live'] or x['live']
        q['ips'].append(x)
    for q in pts.values():
        q['ips'].sort(key=lambda x: (not x['live'], -x['last']))
    return sorted(pts.values(), key=lambda q: (not q['live'], -q['n'], q['city'])), where, lost


def _http_text(url: str) -> str:
    import httpx
    r = httpx.get(url, timeout=20, follow_redirects=True)
    r.raise_for_status()
    return r.text


# ───────── страж ─────────
class Guard:
    def __init__(self, store, notify, ipinfo=None, gemini=None, fetch=None):
        self.store, self.notify = store, notify
        self._ipinfo = ipinfo  # для тестов: функция ip → {'holder': …}
        self._gemini = gemini  # для тестов: своя нейросеть
        self._at: dict[int, float] = {}
        self._lock = asyncio.Lock()
        self.running: dict[int, dict] = {}   # идущие проверки: {pid: {started, stage}}
        self.nightly: set[int] = set()       # идущие итоги дня по кнопке
        self._tasks: set = set()
        self._gov: tuple | None = None       # (когда, госсети) — разобранный список
        self._fetch = fetch or (_http_text if ipinfo is None else lambda url: '')
        self.clients = None                  # раздел «Клиенты»: пропавшие (задаёт автопилот)
        self.app_link = None                # путь в приложении → ссылка для кнопки (задаёт автопилот)
        self.panel_button = None             # кнопка «Панель управления» (задаёт автопилот)

    def get(self, key: str, default):
        try:
            v = json.loads(self.store.get(key) or 'null')
        except ValueError:
            v = None
        return v if isinstance(v, type(default)) else default

    def put(self, key: str, v) -> None:
        self.store.set(key, json.dumps(v, ensure_ascii=False))

    @staticmethod
    def panel(prof: dict):
        from . import engine
        return engine.Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers'))

    def lookup(self, ips: list[str], budget: float = IP_BUDGET) -> dict:
        """Сеть IP (держатель ASN): из кэша, новые — параллельно, не больше IP_LOOKUPS и budget секунд за проход
        (что не успели — останется в кэше к следующей проверке)."""
        if self._ipinfo is not None:
            return {ip: self._ipinfo(ip) or {} for ip in ips}
        from concurrent.futures import ThreadPoolExecutor, wait
        from . import banlab
        out, new = {}, []
        for ip in ips:
            hit = banlab.cached_info(self.store, ip, fetch=False)
            if hit:
                out[ip] = hit
            elif len(new) < IP_LOOKUPS:
                new.append(ip)
        if new:
            ex = ThreadPoolExecutor(max_workers=8, thread_name_prefix='guard-ip')
            futs = {ex.submit(banlab.cached_info, self.store, ip): ip for ip in new}
            done, _ = wait(futs, timeout=budget)
            ex.shutdown(wait=False, cancel_futures=True)
            for f in done:
                try:
                    hit = f.result()
                except Exception:  # noqa: BLE001
                    hit = None
                if hit:
                    out[futs[f]] = hit
        return out

    async def tick(self, profiles: list[dict], now: float | None = None) -> None:
        now = now if now is not None else time.time()
        if self._lock.locked():
            return
        async with self._lock:
            for prof in profiles:
                if not cfg(prof)['on'] or now - self._at.get(prof['id'], 0) < EVERY - 60 or prof['id'] in self.running:
                    continue
                self._at[prof['id']] = now
                await self.run(prof, now)
            for prof in profiles:
                await self.night_due(prof, now)

    async def night_due(self, prof: dict, now: float) -> None:
        """Итог дня — один раз после полуночи по времени группы; включили днём — первый итог в ближайшую полночь."""
        conf = cfg(prof)
        if not (conf['on'] and conf['night']):
            return
        key, today = f'guard:night_day:{prof["id"]}', day_of(now, conf['tz'])
        done = self.store.get(key)
        if done == today:
            return
        self.store.set(key, today)
        if not done:
            return  # только что включили: ночь ещё не наступила
        try:
            await self.night(prof, now)
        except Exception as e:  # noqa: BLE001
            log.info('guard night %s: %s', prof.get('id'), e)
            await self.notify.emit('security.guard', f'🌙 Итог дня стража · {html.escape(prof["name"])}: '
                                                                     f'нейросеть не ответила — {html.escape(str(e)[:200])}', prof)

    async def run(self, prof: dict, now: float | None = None) -> None:
        """Проверка группы с отметкой «идёт» (её видно в разделе) и записью ошибки в итог."""
        pid, now = prof['id'], now if now is not None else time.time()
        self.running[pid] = {'started': now, 'stage': 'Начинаю'}
        try:
            await self.check(prof, now)
        except Exception as e:  # noqa: BLE001 — одна группа не должна мешать остальным
            log.info('guard %s: %s', pid, e)
            last = self.get(f'guard:last:{pid}', {})
            self.put(f'guard:last:{pid}', {**last, 'at': now, 'error': str(e)[:300]})
        finally:
            self.running.pop(pid, None)

    def start(self, prof: dict) -> dict:
        """«Проверить сейчас»: в фоне, сразу возвращает состояние; уже идёт — вторую не запускаем."""
        pid = prof['id']
        if pid not in self.running:
            self.running[pid] = {'started': time.time(), 'stage': 'Начинаю'}
            t = asyncio.create_task(self.run(prof))
            self._tasks.add(t)
            t.add_done_callback(self._tasks.discard)
        return dict(self.running.get(pid) or {})

    def start_night(self, prof: dict) -> None:
        """«Итог дня сейчас»: в фоне; ошибка — сообщением в Telegram."""
        pid = prof['id']
        if pid in self.nightly:
            return
        self.nightly.add(pid)

        async def go():
            try:
                await self.night(prof)
            except Exception as e:  # noqa: BLE001
                await self.notify.emit('security.guard', f'🌙 Итог дня стража · {html.escape(prof["name"])}: '
                                                         f'не получилось — {html.escape(str(e)[:200])}', prof)
            finally:
                self.nightly.discard(pid)
        t = asyncio.create_task(go())
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    def stage(self, pid: int, text_: str) -> None:
        if pid in self.running:
            self.running[pid]['stage'] = text_

    def own_ips(self, prof: dict) -> set[str]:
        """Свои серверы группы, через которые идут пользователи: входы мостов и проброса (их IP — не «хостинг клиента»)."""
        try:
            own = {str(r.get('ip')) for r in self.store.relays() if r.get('ip')}
            me = self.ban_key(prof)
            for p in self.store.profiles():      # ноды других групп того же владельца: клиент мог идти и через них
                if p['id'] != prof['id'] and self.ban_key(p) == me:
                    own |= set(self.get(f'guard:nodes:{p["id"]}', []))
            return own
        except Exception:  # noqa: BLE001
            return set()

    def sold(self, pid: int) -> dict:
        """Что в панели от продавцов: хосты, шаблоны с их серверами и идёт ли хоть одна подписка через свою ноду."""
        from .viaexit import hosts_of
        ups = self.store.upstreams(pid)
        links = [ln for s in ups for ln in s.get('links') or []]
        return {'hosts': {ln['host'] for ln in links if ln.get('host')}, 'tpls': {ln['tpl'] for ln in links if ln.get('tpl')}, 'via': any(hosts_of(s) for s in ups)}

    def ban_key(self, prof: dict) -> str:
        return 'guard:ban:' + tenant(prof, getattr(self.notify, 'admins', ()) or ())

    def memory(self, prof: dict, ix: dict, data: dict, now: float, info: dict | None = None) -> dict:
        """Обновить память между проверками (устройства, IP подписки, почасовой трафик, чёрный список) и отдать её разбору."""
        pid = prof['id']
        if self.get(f'guard:rules:{pid}', {}).get('v') != RULES:     # «нарушения», записанные по прежним правилам, забываем
            self.put(f'guard:strike:{pid}', {})
            self.put(f'guard:conc:{pid}', {})      # раньше там был счёт IP, а не адресов
            self.put(f'guard:rules:{pid}', {'v': RULES})
        hw = remember_devices(self.get(f'guard:hw:{pid}', {}), ix, now)
        subip = remember_subips(self.get(f'guard:subip:{pid}', {}), ix, now)
        hourly = remember_hourly(self.get(f'guard:hourly:{pid}', {}), data['users'], now)
        ban = remember_bans(self.get(self.ban_key(prof), {}), ix, pid, now)
        conc = remember_conc(self.get(f'guard:conc:{pid}', {}), ix, info or {}, now)
        tz = cfg(prof)['tz']
        fetch = gx.remember_fetch(self.get(f'guard:fetch:{pid}', {}), ix, now, lambda t: day_of(t, tz))
        self.put(f'guard:fetch:{pid}', fetch)
        off = remember_off(self.get(f'guard:off:{pid}', {}), ix, now)
        self.put(f'guard:off:{pid}', off)
        for key, val in ((f'guard:hw:{pid}', hw), (f'guard:subip:{pid}', subip), (f'guard:hourly:{pid}', hourly), (self.ban_key(prof), ban),
                         (f'guard:conc:{pid}', conc)):
            self.put(key, val)
        return {'hw': hw, 'subip': subip, 'hourly': hourly, 'ban': others(ban, pid), 'conc': conc, 'fetch': fetch, 'off': off,
                'strike': self.get(f'guard:strike:{pid}', {}), 'gov': self.gov_hits(ix, subip)}

    def recall(self, prof: dict) -> dict:
        """Память для карточки — только чтение."""
        pid = prof['id']
        return {'hw': self.get(f'guard:hw:{pid}', {}), 'subip': self.get(f'guard:subip:{pid}', {}),
                'hourly': self.get(f'guard:hourly:{pid}', {}), 'ban': others(self.get(self.ban_key(prof), {}), pid),
                'conc': self.get(f'guard:conc:{pid}', {}), 'fetch': self.get(f'guard:fetch:{pid}', {}),
                'strike': self.get(f'guard:strike:{pid}', {}), 'off': self.get(f'guard:off:{pid}', {}), 'soft': self.get(f'guard:soft:{pid}', {})}

    # ───────── сети: свои и государственные ─────────
    def gov_nets(self, now: float | None = None) -> gx.Nets:
        """Список госсетей (общий для всех групп): раз в сутки обновляем, не вышло — живём со старым."""
        now = now or time.time()
        if self._gov is not None and now - self._gov[0] < 3600:
            return self._gov[1]
        box = self.get('guard:gov', {})
        if now - box.get('at', 0) >= gx.GOV_EVERY and now - box.get('tried', 0) >= 2 * 3600:
            try:
                box = {'at': now, 'nets': gx.gov_list(self._fetch(gx.GOV_URL))}
            except Exception as e:  # noqa: BLE001 — без свежего списка страж работает дальше
                log.info('guard gov list: %s', e)
                box = {**box, 'tried': now}
            self.put('guard:gov', box)
        self._gov = (now, gx.Nets(box.get('nets') or ()))
        return self._gov[1]

    def gov_hits(self, ix: dict, subip: dict, keys=None) -> list[str]:
        nets = self.gov_nets()
        if not nets:
            return []
        ks = keys if keys is not None else ix['users']
        ips = {ip for k in ks for ip in (subip.get(k) or {})} | {ip for k in ks for ip in (ix['conn'].get(k) or {})} \
            | {d['ip'] for k in ks for d in ix['dev'].get(k, []) if d['ip']}
        return sorted(ip for ip in ips - set(ix['own']) - ix['sellers'] if ip in nets)

    def crunch(self, prof: dict, data: dict, now: float) -> tuple[list[dict], dict, set]:
        """Тяжёлая часть проверки (в потоке, чтобы не задерживать бота): трафик, сети IP, разбор, срез для карточек."""
        conf, pid = cfg(prof), prof['id']
        if data.get('nodes'):
            self.put(f'guard:nodes:{pid}', sorted(data['nodes']))
        hist = remember_traffic(self.get(f'guard:traf:{pid}', {}), data['users'], now, conf['tz'])
        self.put(f'guard:traf:{pid}', hist)
        mine, words = gx.split_nets(conf['nets'])
        if mine:
            data['own'] = set(data['own']) | {x['ip'] for part in ('devices', 'conn', 'subs') for x in data.get(part) or [] if x['ip'] and x['ip'] in mine}
        ix = index(data, conf['names'])
        conn_ips = {c['ip'] for k in ix['conn'] for c in live_ips(ix, k, now)}
        dev_ips = {d['ip'] for d in data['devices'] if d['ip'] and d['ip'] not in data['own']}
        self.stage(pid, 'Узнаю, чьи сети у IP')
        sub_ips = {r['ip'] for rs in ix['subs'].values() for r in rs if r['ip'] and r['ip'] not in data['own'] and r['at'] >= now - 86400}
        known = set((data.get('via') or {}).get('ips') or ())
        info = self.lookup(sorted(known) + sorted((conn_ips | dev_ips) - known) + sorted(sub_ips - conn_ips - dev_ips - known))  # сначала важные: запас запросов не бесконечен
        named = {ip for ip, i in info.items() if words and any(w in str(i.get('holder') or '').lower() for w in words)}
        if named:      # сеть названа своей по имени — узнали это только сейчас
            data['own'] = set(data['own']) | named
        data['sellers'] = seller_ips(data, info)
        data['seller_nets'] = seller_nets(data['sellers'], info)
        if named or data['sellers']:
            ix = index(data, conf['names'])
        self.put(f'guard:sellers:{pid}', sorted(data['sellers']))      # карта подключений их тоже не показывает
        self.stage(pid, 'Разбираю признаки')
        ex = self.memory(prof, ix, data, now, info)
        found = analyze(data, conf, hist, info, now, ix, ex)
        via = {k: t for k, t in self.get(f'guard:sold:{pid}', {}).items() if t >= now - 8 * 86400}
        via.update({k: now for k, c in ix['conn'].items() if ix['sellers'] & set(c)})
        self.put(f'guard:sold:{pid}', via)
        call = self.panel(prof).call
        ex['soft'] = seller_volume(found, ix, via, (data.get('via') or {}).get('nodes') or (), lambda ids: usage.fetch(call, ids, now))
        self.put(f'guard:soft:{pid}', ex['soft'])
        if ex['soft']:
            found = analyze(data, conf, hist, info, now, ix, ex)
        self.put(f'guard:strike:{pid}', gx.remember_strikes(ex['strike'], found, now, lambda t: day_of(t, conf['tz'])))
        self.put(f'guard:snap:{pid}', snapshot(data, now))  # до сообщений: разбор нейросетью берёт карточку из среза
        return found, ix, conn_ips

    async def check(self, prof: dict, now: float, data: dict | None = None) -> list[dict]:
        conf, pid = cfg(prof), prof['id']
        if data is None:
            data = await asyncio.to_thread(collect, self.panel(prof), self.own_ips(prof), True, lambda t: self.stage(pid, t), self.sold(pid))
        found, ix, conn_ips = await asyncio.to_thread(self.crunch, prof, data, now)
        if self.clients is not None:
            try:
                await self.clients.after_check(prof, ix, self.get(f'guard:traf:{pid}', {}), await asyncio.to_thread(self.cached, sorted(conn_ips)), now)
            except Exception:  # noqa: BLE001 — раздел «Клиенты» не мешает Стражу
                log.exception('clients %s', pid)
        seen = self.get(f'guard:seen:{pid}', {})
        ok = set(self.get(f'guard:ok:{pid}', []))
        acted = {'limit': 0, 'revoke': 0, 'disable': 0}
        todo = fresh(found, seen, ok, now)
        # автодействие: признак повторился в следующей проверке, данные полные, клиент не из давних и чистых
        whole = not (data.get('dev_err') or data.get('conn_err') or data.get('subs_err'))
        pend, punish = self.get(f'guard:pend:{pid}', {}), {}
        done_before = {k: v for k, v in self.get(f'guard:acted:{pid}', {}).items() if now - v.get('at', 0) < REMIND}
        nxt = {}
        for f in found:
            codes = [r['code'] for r in f['reasons'] if r['crit']]
            if not codes or conf['auto'] == 'off' or f['key'] in ok or f['trust'] == 'trusted' \
                    or set(codes) <= set((done_before.get(f['key']) or {}).get('codes') or []):
                continue
            if whole and gx.confirmed(pend.get(f['key']), codes, now):
                punish[f['key']] = codes
            else:
                nxt[f['key']] = {'at': now, 'codes': codes} if whole or f['key'] not in pend else pend[f['key']]
        self.put(f'guard:pend:{pid}', nxt)
        todo += [f for f in found if f['key'] in punish and f not in todo]
        if todo:
            self.stage(pid, f'Отправляю сообщения: {len(todo)}')
        # сначала разбор, потом сообщение: нейросеть считает клиента нормальным — не пишем, он виден в разделе
        said = await self.ai_many(prof, [f['key'] for f in todo], now) if conf['ai'] and todo else {}
        rest, i = [], -1
        for f in todo:
            a = said.get(f['key'])
            seen[f['key']] = {'sig': signature(f), 'ts': now, 'codes': [r['code'] for r in f['reasons']],
                              **({'ai': a['verdict'], 'sure': a['confidence']} if a else {})}
            # критичный признак — факт (сервер, устройство отключённого), о нём пишем всегда
            if a and not wrong(a, f) and not f['crit'] and f['key'] not in punish:
                seen[f['key']]['calm'] = True
                continue
            i += 1
            done = ''
            if f['key'] in punish:
                done = await self.act(prof, f['key'], conf['auto'])
                if not done.startswith('❌'):
                    acted[conf['auto']] += 1
                    done_before[f['key']] = {'at': now, 'codes': punish[f['key']]}
                    self.put(f'guard:acted:{pid}', done_before)
            elif f['key'] in nxt and f['crit']:
                done = '⏳ Если признак повторится в следующей проверке, бот сделает сам: ' + ACTIONS[conf['auto']]
            if i < ALERTS_EACH or f['key'] in punish:
                await self.alert(prof, f, done, a)
            else:
                rest.append(f)
        if rest:  # первая проверка большой панели — не заваливать сообщениями
            await self.digest(prof, rest)
        if whole:
            await self.release(prof, {f['key'] for f in found}, now)
        live = {f['key'] for f in found}
        seen = {k: v for k, v in seen.items() if k in live or now - v.get('ts', 0) < REMIND}
        self.put(f'guard:seen:{pid}', seen)
        calm = {f['key'] for f in found if (seen.get(f['key']) or {}).get('calm') and not f['crit']}
        self.count(pid, now, conf['tz'], warn=sum(f['level'] == 'warn' for f in found if f['key'] not in calm),
                   crit=sum(f['level'] == 'crit' for f in found if f['key'] not in calm),
                   users=len(ix['users']), **acted)
        self.put(f'guard:last:{pid}', {'at': now, 'users': len(ix['users']), 'skipped': len(data['users']) - len(ix['users']),
                                       'devices': len(data['devices']),
                                       'ips': len(conn_ips), 'online': sum(1 for k in ix['conn'] if live_ips(ix, k, now)),
                                       'dev_err': data.get('dev_err', ''), 'conn_err': data.get('conn_err', ''),
                                       'subs_err': data.get('subs_err', ''), 'error': '',
                                       'found': [{k: f[k] for k in ('key', 'name', 'tg', 'handle', 'score', 'level', 'devices', 'ips', 'limit', 'trust')}
                                                 | {'reasons': [r['text'] for r in f['reasons']], 'ok': f['key'] in ok,
                                                    'calm': f['key'] in calm, 'ai': VERDICTS.get((seen.get(f['key']) or {}).get('ai'), ''),
                                                    'signs': sorted({gx.sign_of(r['code']) for r in f['reasons'] if not r['crit']})}
                                                 for f in found[:100]]})
        return found

    async def digest(self, prof: dict, rest: list[dict]) -> None:
        """Одно сообщение вместо пачки: остальные подозрительные списком, подробности — в разделе."""
        e = html.escape
        crit = sum(f['level'] == 'crit' for f in rest)
        lines = [f'🛡 <b>Страж: ещё {len(rest)} подозрительных</b> · {e(prof["name"])}' + (f' (критично: {crit})' if crit else ''), '']
        lines += [f'{LEVELS[f["level"]]} {e(f["name"])} — {e(f["reasons"][0]["text"][:120])}' for f in rest[:15]]
        if len(rest) > 15:
            lines.append(f'… и ещё {len(rest) - 15}')
        lines += ['', 'Подробности и кнопки — в разделе «Страж» панели управления.']
        mk = self.list_markup(prof['id']) or (self.panel_button() if callable(self.panel_button) else None)
        await self.notify.emit('security.guard', '\n'.join(lines)[:3900], prof, mk)

    def count(self, pid: int, now: float, tz: int, **vals) -> None:
        """Сводка по дням за 30 дней: сколько подозрительных (максимум за день) и сколько действий."""
        daily = self.get(f'guard:daily:{pid}', {})
        d = daily.setdefault(day_of(now, tz), {})
        for k, v in vals.items():
            d[k] = max(d.get(k, 0), v) if k in ('warn', 'crit', 'users') else d.get(k, 0) + v
        keep = sorted(daily)[-30:]
        self.put(f'guard:daily:{pid}', {k: daily[k] for k in keep})

    def detail(self, prof: dict, key: str, now: float | None = None) -> dict | None:
        """Карточка подписчика по последней проверке: признаки, устройства, IP подключений, запросы подписки,
        трафик по дням и связанные аккаунты (общие устройства и IP)."""
        now = now if now is not None else time.time()
        pid, conf = prof['id'], cfg(prof)
        snap = self.get(f'guard:snap:{pid}', {})
        if not snap:
            return None
        data = unsnap(snap)
        ix = index(data, conf['names'])
        if key not in ix['users']:
            return None
        ips = sorted({d['ip'] for d in ix['dev'].get(key, []) if d['ip']} | set(ix['conn'].get(key) or {}))
        info = self.cached(ips)
        hist = self.get(f'guard:traf:{pid}', {})
        ex = self.recall(prof)
        ex['gov'] = self.gov_hits(ix, ex['subip'], [key])
        at = snap.get('at') or now
        subips = sorted(((ip, t) for ip, t in (ex['subip'].get(key) or {}).items() if t >= at - 86400), key=lambda x: -x[1])
        info.update(self.cached([ip for ip, _ in subips if ip not in info]))
        f = judge(ix, key, conf, hist, info, at, ex)
        now_ips = {c['ip'] for c in concurrent(ix, key)}
        cur = {d['hwid'] for d in ix['dev'].get(key, [])}
        hours = active_hours(ex['hourly'].get(key), at)
        net = lambda ip: {'holder': holder(info, ip), 'hosting': hosting(holder(info, ip)) and ip not in ix['sellers'], 'own': ip in ix['own'], 'seller': ip in ix['sellers'],  # noqa: E731
                          'relay': relay(info, ip)}
        # откуда забирали подписку: тот же хостер, что у продавца, — это выход его сервера
        net_sub = lambda ip: {**(n := net(ip)), **({'seller': True, 'hosting': False} if n['hosting'] and net_of(info, ip) in ix['seller_nets'] else {})}  # noqa: E731
        links = {}
        for d in ix['dev'].get(key, []):
            for o in (ix['hwid'].get(d['hwid'], set()) - {key}) if d['hwid'] not in ix['common_hw'] else ():
                links.setdefault(o, set()).add('устройство')
            for o in (ix['pc'].get(pc_name(d)) or {}) if pc_name(d) and pc_name(d) not in ix['common_pc'] else ():
                if o != key:
                    links.setdefault(o, set()).add(f'имя ПК {d["model"]}')
        for ip in ips:
            for o in same_ip(ix, ip, info) - {key}:
                links.setdefault(o, set()).add(f'IP {ip}')
        h = hist.get(key) or {}
        days = sorted(h)
        traffic_days = [{'day': days[i], 'bytes': h[days[i + 1]] - h[days[i]]} for i in range(len(days) - 1) if h[days[i + 1]] >= h[days[i]]]
        u = ix['users'][key]

        def off_info(o: str) -> dict:
            b = ix['users'][o]
            if b['status'] != 'DISABLED':
                return {}
            when, late = ex['off'].get(o) or [None, bool(b.get('expire') and b['expire'] < at)]
            return {'off_at': when, 'off_expired': late,
                    'newer': bool(when and u.get('created') and u['created'] > when)}
        return {**{k: f[k] for k in ('key', 'name', 'tg', 'handle', 'status', 'score', 'level', 'devices', 'ips', 'nets', 'sub_nets', 'nets_checks',
                                      'limit', 'yesterday', 'usual', 'addrs', 'daily', 'norm', 'much', 'over')},
                'conc_history': [{'at': e[0], 'nets': e[1], 'ips': e[2]} for e in (ex['conc'].get(key) or []) if e[0] >= at - 86400],
                'reasons': [{'text': r['text'], 'w': r['w'], 'crit': r['crit'], **({'same': True} if r.get('same') else {})} for r in f['reasons']],
                'used': u['used'], 'at': snap.get('at'), 'ok': key in set(self.get(f'guard:ok:{pid}', [])),
                'device_list': [{**{k: d[k] for k in ('hwid', 'platform', 'os', 'model', 'ua', 'ip', 'created')},
                                 'server': bool(SERVER_UA.search(' '.join((d['ua'], d['hwid']))) and not CLIENT_UA.search(d['ua'])),
                                 **({'net': net_sub(d['ip'])} if d['ip'] else {})} for d in ix['dev'].get(key, [])],
                'conn_list': sorted(({**c, 'live': c['ip'] in now_ips, 'net': net(c['ip'])}
                                     for c in (ix['conn'].get(key) or {}).values()), key=lambda c: -(c['last'] or 0)),
                'subs': [{**r, 'blocked': r['type'] in BLOCKED, **({'net': net_sub(r['ip'])} if r['ip'] else {})}
                         for r in (ix['subs'].get(key) or [])[:SUBS_KEEP]],
                'traffic': traffic_days[-8:], 'ids': sorted(u['ids']), 'exits': (snap.get('via') or {}).get('nodes') or [] if key in self.get(f'guard:sold:{pid}', {}) else [],
                'today': {'day': days[-1], 'bytes': u['used'] - h[days[-1]]} if days and u['used'] >= h[days[-1]] else None,
                'steps': usage.steps(ex['hourly'].get(key), at), 'even': bool(hours and hours['total'] >= 5 * 2**30 and hours['active'] >= 22 and steady(hours['hours'])),
                'links': [{'key': o, 'name': ix['users'][o]['name'], 'status': ix['users'][o]['status'], 'via': sorted(v), **off_info(o)}
                          for o, v in sorted(links.items(), key=lambda x: (all(t.startswith('IP ') for t in x[1]), x[0])) if o in ix['users']][:20],
                'conn_err': snap.get('conn_err', ''), 'dev_err': snap.get('dev_err', ''),
                'trust': f['trust'], 'strikes': f['strikes'], 'limited': key in self.get(f'guard:limited:{pid}', {}), 'can_limit': bool(conf['squad']),
                'week_devices': f['week_devices'], 'active_hours': f['active_hours'], 'torrents': f['torrents'],
                'device_history': [{'hwid': h, 'first': v[0], 'last': v[1], 'current': h in cur}
                                   for h, v in sorted((ex['hw'].get(key) or {}).items(), key=lambda x: -x[1][1])][:40],
                'sub_ips': [{'ip': ip, 'at': t, 'net': net_sub(ip)} for ip, t in subips[:40]],
                'hourly': hours['hours'] if hours else None,
                'torrent_list': sorted((t for t in ix['torrent'].get(key, [])), reverse=True)[:20],
                'ai': self.ai_cached(pid, key)}

    def search(self, pid: int, q: str, limit: int = 20) -> list[dict]:
        snap = self.get(f'guard:snap:{pid}', {})
        q = q.strip().lower()
        names = self.store.profile(pid) if hasattr(self.store, 'profile') else None
        rx = re.compile(cfg(names or {})['names'], re.I) if cfg(names or {})['names'] else None
        out = [{'key': u['key'], 'name': u['name'], 'status': u['status'], 'tg': u['tg'], 'handle': u.get('handle', ''),
                'checked': rx is None or bool(rx.search(u['name']))} for u in snap.get('users') or []
               if q and (q in u['name'].lower() or q == str(u.get('tg') or '') or q == u['key'].lower())]
        return out[:limit]

    def cached(self, ips: list[str]) -> dict:
        """Сети IP только из кэша — для карточки, без походов в RIPEstat."""
        if self._ipinfo is not None:
            return {ip: self._ipinfo(ip) or {} for ip in ips}
        from . import banlab
        return {ip: hit for ip in ips if (hit := banlab.cached_info(self.store, ip, fetch=False))}

    # ── нейросеть ──
    def gemini(self):
        """Нейросеть администратора; None — ключа нет."""
        if self._gemini is not None:
            return self._gemini
        from . import ai
        return ai.client(self.store) if ai.main(self.store) else None

    def ai_cached(self, pid: int, key: str) -> dict | None:
        hit = self.get(f'guard:ai:{pid}:{key}', {})
        return hit if hit.get('rules') == RULES else None     # вывод по прежним правилам не показываем

    async def ai(self, prof: dict, key: str, now: float | None = None, force: bool = False) -> dict:
        """Разбор подписчика нейросетью по карточке последней проверки. Тот же набор признаков за сутки — из кэша.
        Нейросеть не видит имени, TG ID, HWID и полных IP. Ошибки — ValueError с понятным текстом."""
        now = now if now is not None else time.time()
        g = self.gemini()
        if g is None:
            raise ValueError('Нейросеть не подключена: задайте ключ в «Подключениях» → «Нейросети»')
        card = await asyncio.to_thread(self.detail, prof, key, now)
        if card is None:
            raise ValueError('Подписчик не найден в последней проверке — нажмите «Проверить сейчас»')
        sig = hashlib.sha1(json.dumps([sorted(r['text'] for r in card['reasons']), card['devices'], card['ips'], card['at']],
                                      ensure_ascii=False).encode()).hexdigest()[:12]
        hit = self.ai_cached(prof['id'], key)
        if hit and not force and hit.get('sig') == sig and now - hit.get('at', 0) < AI_TTL:
            return hit
        from . import scripts as sc
        try:
            raw = await g.ask(AI_SYSTEM, [{'role': 'user', 'text': ai_input(card, card.get('at') or now)}])
        except sc.ScriptError as e:
            raise ValueError(str(e)) from None
        out = {**settle(ai_clean(raw), card), 'sig': sig, 'at': now, 'rules': RULES}
        self.put(f'guard:ai:{prof["id"]}:{key}', out)
        return out

    def night_candidates(self, prof: dict, now: float) -> list[dict]:
        """Кого разбирать ночью: подозрительные последней проверки и все, о ком страж писал за сутки, — по баллам."""
        pid = prof['id']
        keys = {f['key'] for f in self.get(f'guard:last:{pid}', {}).get('found') or []}
        keys |= {k for k, v in self.get(f'guard:seen:{pid}', {}).items() if now - v.get('ts', 0) < 86400}
        cards = [c for c in (self.detail(prof, k, now) for k in keys) if c]
        # кто за день перестал быть подозрительным — разбирать нечего
        return sorted((c for c in cards if c['level'] or c['score'] >= 30), key=lambda c: -c['score'])[:NIGHT_MAX]

    async def night(self, prof: dict, now: float | None = None) -> dict:
        """Итог дня: одна просьба к нейросети по всем подозрительным группы; ответ — в Telegram и в раздел «Страж».
        Нейросеть не видит имён, TG ID, HWID и полных IP. Ошибки — ValueError."""
        now = now if now is not None else time.time()
        pid, conf = prof['id'], cfg(prof)
        g = self.gemini()
        if g is None:
            raise ValueError('Нейросеть не подключена: задайте ключ в «Подключениях» → «Нейросети»')
        cards = await asyncio.to_thread(self.night_candidates, prof, now)
        day = day_of(now - 3600, conf['tz'])  # в полночь подводим итог прошедших суток
        report = {'day': day, 'at': now, 'summary': '', 'users': []}
        if cards:
            ids = {f'S{i + 1}': c['key'] for i, c in enumerate(cards)}
            body = [{'id': f'S{i + 1}', **json.loads(ai_input(c, c.get('at') or now))} for i, c in enumerate(cards)]
            from . import scripts as sc
            try:
                raw = await g.ask(NIGHT_SYSTEM, [{'role': 'user', 'text': json.dumps(body, ensure_ascii=False)}])
            except sc.ScriptError as e:
                raise ValueError(str(e)) from None
            report.update(night_clean(raw, ids))
            by_key = {c['key']: c for c in cards}
            for u in report['users']:
                c = by_key[u['key']]
                u.update(settle(u, c, 'why'))
                u.update({'name': c['name'], 'handle': c.get('handle', ''), 'score': c['score'], 'level': c['level']})
                if not self.ai_cached(pid, u['key']) or self.ai_cached(pid, u['key']).get('at', 0) < now - AI_TTL:
                    self.put(f'guard:ai:{pid}:{u["key"]}', {'verdict': u['verdict'], 'confidence': u['confidence'], 'summary': u['why'],
                                                           'evidence': [], 'doubts': [], 'action': u['action'], 'check': [],
                                                           'sig': '', 'at': now, 'night': True, 'rules': RULES})
            order = {'disable': 0, 'revoke': 1, 'message': 2, 'watch': 3, 'none': 4}
            report['users'].sort(key=lambda u: (order.get(u['action'], 5), -u['confidence']))
        hist = [r for r in self.get(f'guard:nights:{pid}', []) if r.get('day') != day]
        self.put(f'guard:nights:{pid}', ([report] + hist)[:NIGHT_KEEP])
        mk = self.list_markup(prof['id']) or (self.panel_button() if callable(self.panel_button) else None)
        await self.notify.emit('security.guard_night', night_text(prof, report), prof, mk)
        return report

    async def ai_auto(self, prof: dict, key: str, now: float) -> dict | None:
        """Разбор для сообщения: не больше AI_DAY в сутки на группу; не вышло — сообщение уйдёт без него."""
        key_used, today = f'guard:ai_used:{prof["id"]}', day_of(now, 0)
        used = self.get(key_used, {}).get(today, 0)
        if used >= AI_DAY or self.gemini() is None:
            return None
        self.put(key_used, {today: used + 1})
        try:
            return await self.ai(prof, key, now)
        except Exception as e:  # noqa: BLE001
            log.info('guard ai %s %s: %s', prof.get('id'), key, e)
            return None

    async def ai_many(self, prof: dict, keys: list[str], now: float) -> dict[str, dict]:
        """Разборы для сообщений, по четыре разом. Кого разобрать не вышло — в ответе нет: о нём пишем как раньше."""
        gate = asyncio.Semaphore(4)

        async def one(k):
            async with gate:
                return k, await self.ai_auto(prof, k, now)
        self.stage(prof['id'], f'Нейросеть разбирает подозрительных: {len(keys)}')
        return {k: a for k, a in await asyncio.gather(*[one(k) for k in keys]) if a}

    # ── кнопки и действия ──
    def token(self, pid: int, f: dict, now: float) -> str:
        toks = {t: v for t, v in self.get(f'guard:tok:{pid}', {}).items() if now - v.get('ts', 0) < TOKEN_TTL}
        t = secrets.token_hex(4)
        toks[t] = {'key': f['key'], 'name': f['name'], 'ts': now}
        self.put(f'guard:tok:{pid}', toks)
        return t

    def find(self, pid: int, tok: str) -> dict | None:
        return self.get(f'guard:tok:{pid}', {}).get(tok)

    def markup(self, pid: int, tok: str):
        from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
        b = lambda label, a: InlineKeyboardButton(text=label, callback_data=f'gd:{a}:{pid}:{tok}')  # noqa: E731
        card = (self.find(pid, tok) or {}).get('card')
        return InlineKeyboardMarkup(inline_keyboard=[*self.open_row(pid, tok), [b('✅ Всё в порядке', 'o'), b('⚙️ Действия', 'a')],
                                                     *([[cards.flip(card, '📄 Подробнее')]] if card else [])])

    def actions_markup(self, pid: int, tok: str):
        """«Действия»: что можно сделать с подпиской. Каждое — ещё с одним подтверждением."""
        b = lambda label, a: cards.button(label, data=f'gd:{a}:{pid}:{tok}')  # noqa: E731
        soft = [b('🐢 Ограничить', 'l')] if cfg(self.store.profile(pid) or {})['squad'] else []
        return cards.rows(soft, [b('🔄 Перевыпустить', 'r'), b('⛔ Отключить', 'd')], [b('⬅️ Назад', 'b')])

    @staticmethod
    def confirm_markup(pid: int, tok: str, what: str):
        label, _, style = CONFIRM[what]
        return cards.rows([cards.button(label, data=f'gd:{what.upper()}:{pid}:{tok}', style=style)], [cards.button('⬅️ Отмена', data=f'gd:b:{pid}:{tok}')])

    def open_row(self, pid: int, tok: str = '') -> list:
        """Ряд с кнопкой, которая открывает приложение сразу на карточке подписчика (без tok — на разделе группы)."""
        from urllib.parse import quote

        from aiogram.types import InlineKeyboardButton, WebAppInfo
        key = (self.find(pid, tok) or {}).get('key') if tok else ''
        url = self.app_link(f'guard/{pid}' + (f'/{quote(key, safe="")}' if key else '')) if callable(self.app_link) else None
        return [[InlineKeyboardButton(text='🔎 Карточка клиента' if key else '🛡 Открыть «Страж»', web_app=WebAppInfo(url=url), style='primary' if key else None)]] if url else []

    def list_markup(self, pid: int, tok: str = ''):
        """Под сообщением о многих — кнопка в раздел группы, после действия (tok) — в карточку; адреса панели нет — без кнопки."""
        try:
            from aiogram.types import InlineKeyboardMarkup
            row = self.open_row(pid, tok)
        except ImportError:
            return None
        return InlineKeyboardMarkup(inline_keyboard=row) if row else None

    async def alert(self, prof: dict, f: dict, done: str = '', ai: dict | None = None) -> None:
        pid = prof['id']
        tok, card = self.token(pid, f, time.time()), cards.token()
        toks = self.get(f'guard:tok:{pid}', {})
        toks[tok]['card'] = card
        self.put(f'guard:tok:{pid}', toks)
        front, mk = brief(prof, f, done, ai), self.markup(pid, tok)
        cards.save(self.store, card, front, text(prof, f, done, ai), mk, pid=pid)
        await self.notify.emit('security.guard', front, prof, mk)

    async def act(self, prof: dict, key: str, what: str) -> str:
        """revoke | disable | limit | free | ok. Возвращает строку для пользователя."""
        pid = prof['id']
        if what in ('limit', 'free'):
            try:
                return await asyncio.to_thread(self._limit if what == 'limit' else self._free, prof, key)
            except Exception as e:  # noqa: BLE001
                return f'❌ Не получилось: {str(e)[:200]}'
        if what == 'ok':
            hit = next((f for f in self.get(f'guard:last:{pid}', {}).get('found') or [] if f['key'] == key), None)
            if hit and key not in self.get(f'guard:ok:{pid}', []):   # какие признаки чаще всего ошибаются
                fp = self.get(f'guard:fp:{pid}', {})
                for x in hit.get('signs') or []:
                    if x in gx.SIGNS:
                        fp[x] = fp.get(x, 0) + 1
                self.put(f'guard:fp:{pid}', fp)
            ok = self.get(f'guard:ok:{pid}', [])
            if key not in ok:
                self.put(f'guard:ok:{pid}', (ok + [key])[-2000:])
            return '✅ Отмечено: всё в порядке. Об этом пользователе бот напишет, только если появится что-то критичное'
        path = {'revoke': 'revoke', 'disable': 'disable'}.get(what)
        if not path:
            raise ValueError('Неизвестное действие')
        p = self.panel(prof)
        try:
            await asyncio.to_thread(p.call, 'POST', f'/api/users/{key}/actions/{path}', {} if path == 'revoke' else None)
        except Exception as e:  # noqa: BLE001
            return f'❌ Панель не выполнила: {str(e)[:200]}'
        return ('🔄 Подписка перевыпущена: старая ссылка и ключи больше не работают' if what == 'revoke'
                else '⛔ Пользователь отключён в панели')

    def _limit(self, prof: dict, key: str) -> str:
        """Перевести в ограниченный сквад: прежние сквады запоминаем, чтобы вернуть."""
        from .xbridge import _squad_ids, user_ref
        pid, squad = prof['id'], cfg(prof)['squad']
        if not squad:
            raise ValueError('не выбран ограниченный сквад — он задаётся в настройках стража')
        box = self.get(f'guard:limited:{pid}', {})
        if key in box:
            return '🐢 Уже ограничен'
        p = self.panel(prof)
        u = p.call('GET', f'/api/users/{key}')
        was = sorted(x for x in _squad_ids(u) if x)
        self.put(f'guard:limited:{pid}', {**box, key: {'was': was, 'to': squad, 'name': str(u.get('username') or key)[:64], 'at': int(time.time()), 'clean': 0}})
        try:
            p.call('PATCH', '/api/users', {**user_ref(u), 'activeInternalSquads': [squad]})
        except Exception:
            self.put(f'guard:limited:{pid}', box)
            raise
        return '🐢 Переведён в ограниченный сквад. Когда сутки не будет признаков, верну сам'

    def _free(self, prof: dict, key: str) -> str:
        from .xbridge import _squad_ids, user_ref
        pid = prof['id']
        box = self.get(f'guard:limited:{pid}', {})
        x = box.get(key)
        if not x:
            return 'Ограничений нет'
        p = self.panel(prof)
        try:
            u = p.call('GET', f'/api/users/{key}')
        except Exception as e:
            if 'HTTP 404' not in str(e):
                raise
            u = None         # подписчика удалили — возвращать нечего
        if u and _squad_ids(u) == {x['to']}:     # сквады меняли руками — не трогаем
            p.call('PATCH', '/api/users', {**user_ref(u), 'activeInternalSquads': x['was']})
        self.put(f'guard:limited:{pid}', {k: v for k, v in self.get(f'guard:limited:{pid}', {}).items() if k != key})
        return '✅ Ограничение снято, прежние сквады возвращены'

    async def release(self, prof: dict, bad: set[str], now: float) -> None:
        """Сутки без признаков — ограничение снимаем сами."""
        pid = prof['id']
        box = self.get(f'guard:limited:{pid}', {})
        if not box:
            return
        for k, x in box.items():
            x['clean'] = 0 if k in bad else x.get('clean', 0) + 1
        self.put(f'guard:limited:{pid}', box)
        for k, x in list(box.items()):
            if x['clean'] >= gx.RELEASE_CHECKS:
                msg = await self.act(prof, k, 'free')
                if not msg.startswith('❌'):
                    await self.notify.emit('security.guard', f'✅ <code>{html.escape(x["name"])}</code> · {html.escape(prof["name"])}\n'
                                                             'сутки без подозрительных признаков — ограничение снято.', prof)

    async def button(self, pid: int, tok: str, what: str) -> str:
        prof = self.store.profile(pid)  # из базы: настройки группы могли поменяться
        hit = self.find(pid, tok)
        if not prof or not hit:
            raise ValueError('Кнопка устарела — откройте группу в панели управления')
        return await self.act(prof, hit['key'], {'r': 'revoke', 'd': 'disable', 'o': 'ok', 'l': 'limit'}[what])
