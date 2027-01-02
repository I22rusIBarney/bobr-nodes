"""Веб-админка (Telegram Mini App): страница /app и JSON API /api/*.
Доступ — только из Telegram: подпись initData проверяется токеном бота. Администраторы (ADMIN_IDS) видят всё;
приглашённые пользователи — только свои группы, их задачи и мониторинг, без настроек бота (см. bot/access.py)."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import ipaddress
import json
import logging
import os
import re
import secrets
import shlex
import socket
import time
from pathlib import Path
from urllib.parse import parse_qsl, unquote

import httpx
from aiohttp import web

from . import agent as agent_mod, ai, aihelp, audit, engine, forms, hosters, names_en, naming, notify, xbridge as xb, plugins, relay as rl, scripts as sc, searchrank, services as svc, squadview, upgrade as up
from .pcache import CACHE as PC
from .pcache import HOT as PC_HOT
from .access import INVITE_PREFIX, Access, uname
from .bcloud import BcloudError, BcloudUnavailable
from .runner import SERVICE_KINDS, Runner, bcloud_from, buyer_of, buys_again, stages_for
from .store import ACTIVE, Store

HERE = Path(__file__).resolve().parent.parent / 'web'
STATIC = {'app.css': 'text/css', 'app-signal.css': 'text/css', 'app-signal.js': 'application/javascript', 'app-core.js': 'application/javascript', 'app-more.js': 'application/javascript', 'app-extra.js': 'application/javascript', 'app-group.js': 'application/javascript', 'app-admin.js': 'application/javascript', 'app-relay.js': 'application/javascript', 'app-load.js': 'application/javascript', 'app-online.js': 'application/javascript', 'app-hosts.js': 'application/javascript', 'app-protect.js': 'application/javascript', 'app-hubs.js': 'application/javascript', 'app-osup.js': 'application/javascript', 'app-filters.js': 'application/javascript', 'app-emoji.js': 'application/javascript', 'app-tools.js': 'application/javascript', 'app-buy.js': 'application/javascript', 'app-map.js': 'application/javascript', 'app-diag.js': 'application/javascript', 'app-stats.js': 'application/javascript', 'app-agent.js': 'application/javascript', 'app-guard.js': 'application/javascript', 'app-clients.js': 'application/javascript', 'app-decide.js': 'application/javascript', 'app-users.js': 'application/javascript', 'app-routing.js': 'application/javascript', 'app-look.js': 'application/javascript', 'app-lux.js': 'application/javascript', 'app-web.js': 'application/javascript', 'app-find.js': 'application/javascript', 'app.js': 'application/javascript',  # новый интерфейс
          'geist.woff2': 'font/woff2', 'geist-mono.woff2': 'font/woff2',  # Geist (SIL OFL 1.1, web/static/geist-OFL.txt)
          'golos.woff2': 'font/woff2', 'unbounded.woff2': 'font/woff2',  # вид «Сигнал» (SIL OFL 1.1, golos-OFL.txt и unbounded-OFL.txt)
          'fx.js': 'application/javascript', 'intro.js': 'application/javascript',
          'favicon.ico': 'image/x-icon', 'app.webmanifest': 'application/manifest+json',  # ярлык на рабочем столе
          **{f'app-icon-{k}.png': 'image/png' for k in ('32', '180', '192', '512', 'mask')},
          'app-login.css': 'text/css', 'app-login.js': 'application/javascript', 'app-beaver.js': 'application/javascript', 'app-jokes.js': 'application/javascript',  # экран входа /web
          'manrope-cyr.woff2': 'font/woff2', 'manrope-lat.woff2': 'font/woff2',  # Manrope (SIL OFL 1.1, manrope-OFL.txt)
          'world-map.json': 'application/json',  # карта мира (Natural Earth, общественное достояние; tools/build_world_map.py)
          # подробная карта: MapLibre GL 6.11.2 (BSD-3, web/static/maplibre-LICENSE.txt); улицы — OpenFreeMap, данные OpenStreetMap
          **{f'maplibre-gl{k}.mjs': 'application/javascript' for k in ('', '-shared', '-worker')}, 'maplibre-gl.css': 'text/css',
          'ru-map.json': 'application/json',  # карта округов России (Natural Earth, общественное достояние; tools/build_ru_map.py)
          'flags2.woff2': 'font/woff2',  # круглые флаги стран (circle-flags, MIT, web/static/flags-LICENSE.txt)
          **{f'hero-{k}.webp': 'image/webp' for k in (f'{s}-{t}' for s in ('spring', 'summer', 'autumn', 'winter') for t in ('day', 'night'))}}
# картинка на главной: по сезону и времени суток (auto), одна из восьми или без картинки
# правки группы, которые не трогают ноды, хосты, профили и шаблоны панели: кэш остаётся, экраны открываются сразу
NOT_PANEL = re.compile(r'/api/profiles/\d+/(auto|os|monitor|econ|speed|clients/.*|guard(/.*)?|mihomo(/.*)?|hosts/watch|check|config-check|routing/where)$')
THEME_UIS = ('signal',)  # вид панели один — «Сигнал»; прежний обычный выключен
THEME_MODES = ('auto', 'light', 'dark')  # тема нового интерфейса: как в Telegram, светлая, тёмная
THEME_HEROES = ('auto', 'none', *(f'{s}-{t}' for s in ('spring', 'summer', 'autumn', 'winter') for t in ('day', 'night')))
# оформление, как в bcloud: фон и сезонные эффекты (auto — по календарю)
THEME_BGS = ('none', 'aurora', 'night', 'ocean', 'sunset', 'forest', 'image')
THEME_EFFECTS = ('auto', 'none', 'snow', 'newyear', 'halloween', 'leaves', 'hearts', 'flowers', 'summer', 'confetti')
IMG_TYPES = {b'\xff\xd8\xff': ('jpg', 'image/jpeg'), b'\x89PNG\r\n\x1a\n': ('png', 'image/png'), b'RIFF': ('webp', 'image/webp')}
BG_MAX = 4 * 1024 * 1024
GLASS_MAX = 80  # прозрачность списков, %: дальше текст на ярком фоне читается плохо


def validate_init_data(init_data: str, bot_token: str, max_age_s: int = 86400, now: float | None = None) -> dict | None:
    """Пользователь из initData или None, если подпись неверна или устарела (как в Bobr Cloud)."""
    if not init_data:
        return None
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    got = pairs.pop('hash', None)
    if not got:
        return None
    check = '\n'.join(f'{k}={v}' for k, v in sorted(pairs.items()))
    secret = hmac.new(b'WebAppData', bot_token.encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(hmac.new(secret, check.encode(), hashlib.sha256).hexdigest(), got):
        return None
    try:
        if (now if now is not None else time.time()) - int(pairs.get('auth_date', '0')) > max_age_s:
            return None
        return json.loads(pairs['user'])
    except (KeyError, ValueError):
        return None


class ApiError(Exception):
    def __init__(self, text: str, status: int = 400):
        super().__init__(text)
        self.status = status


def hint(v: str) -> str:
    return f'••••{v[-4:]}' if v else ''


# заголовки безопасности: страница открывается только внутри Telegram, скрипты — свои и telegram.org
SEC_HEADERS = {
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    'Permissions-Policy': 'camera=(), microphone=(), geolocation=(), payment=()',
    'Strict-Transport-Security': 'max-age=31536000',
    'Content-Security-Policy': ("default-src 'self'; script-src 'self' 'unsafe-inline' https://telegram.org; "
                                "style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; connect-src 'self' https://tiles.openfreemap.org; "
                                "object-src 'none'; base-uri 'none'; form-action 'none'; "
                                "frame-ancestors https://web.telegram.org https://*.telegram.org"),
}
FAIL_LIMIT, FAIL_WINDOW = 20, 600   # 20 запросов без доступа за 10 минут с одного IP — пауза

# только для администраторов: настройки и подключения бота, «Мои скрипты» (кроме списка утверждённых),
# пользователи и приглашения
ADMIN_ONLY = [
    (r'.*', r'/api/settings'),
    (r'.*', r'/api/check/(bcloud|cloudflare|ai/.+)'),
    (r'.*', r'/api/agent(/.*)?'),
    (r'.*', r'/api/ai/.+'),
    (r'POST', r'/api/jobs/\d+/explain'),  # нейросеть — на ключе администратора
    (r'POST', r'/api/profiles/\d+/where'),
    (r'.*', r'/api/profiles/\d+/config-check'),
    (r'POST|PUT|DELETE', r'/api/scripts(/.*)?'),
    (r'GET', r'/api/scripts/.+'),
    (r'.*', r'/api/(users|invites)(/.*)?'),
    (r'.*', r'/api/host'),
    (r'.*', r'/api/avatar-live(/.*)?'),
    (r'.*', r'/api/emoji(/.*)?'),
    (r'.*', r'/api/shop-bot(/.*)?'),
    (r'POST', r'/api/selfupdate'),
    (r'.*', r'/api/selfupdate/.+'),
    (r'.*', r'/api/migrate(/.*)?'),
    (r'GET', r'/api/reports'),
    (r'.*', r'/api/reports/\d+/resolve'),
    (r'.*', r'/api/billing/settings'),
    (r'.*', r'/api/users/\d+/access'),
    (r'.*', r'/api/backup(/.*)?'),
    (r'.*', r'/api/audit'),
    (r'POST', r'/api/web/allow'),
    (r'POST', r'/api/stats/ask'),  # нейросеть — на ключе администратора
    (r'POST', r'/api/stats/export'),  # все группы и ответ нейросети
    (r'POST', r'/api/profiles/\d+/guard/users/[^/]+/ai'),
    (r'POST', r'/api/profiles/\d+/guard/night'),
]


# то, что из браузера не меняют: сам вход и ключи хостеров, с которых списываются деньги, — только из Telegram
TG_ONLY = re.compile(r'^(POST|PUT|DELETE) /api/(web|web/(codes|allow)|lux/(key|share))$')

# подписка на паузе: только состояние, оплата, кошелёк, аватарка и оформление
PAUSED_OK = re.compile(r'^(GET /api/state|GET /api/billing|POST /api/billing/(pay|autorenew)|GET /api/wallet|POST /api/wallet/topup'
                       r'|GET /api/avatar/\d+|GET /api/theme.*)$')


async def read_body(request, limit: int) -> bytes:
    """Тело запроса целиком, но не больше limit + 1 байт (лишний байт — чтобы заметить превышение).
    content.read(n) отдаёт только то, что уже пришло по сети, — большой файл так обрезался бы."""
    buf = bytearray()
    while len(buf) <= limit:
        chunk = await request.content.read(limit + 1 - len(buf))
        if not chunk:
            break
        buf += chunk
    return bytes(buf)


def admin_only(method: str, path: str) -> bool:
    return any(re.fullmatch(m, method) and re.fullmatch(pt, path) for m, pt in ADMIN_ONLY)


def bc_ui(store, tg_id=None):
    """Клиент Bobr Cloud для ответов админке: недоступный Bobr Cloud ждём недолго, чтобы страница не висела."""
    b = bcloud_from(store, tg_id)
    b.RETRY_FOR = 8
    return b


def client_ip(request) -> str:
    # бот доступен только через свой Caddy или Caddy bcloud (порт не опубликован) — им можно верить
    xff = request.headers.get('X-Forwarded-For', '')
    return (xff.split(',')[0].strip() if xff else '') or (request.remote or '?')


def build_web(store: Store, runner: Runner, bot_token: str, admins: set[int], public_url: str = '',
              bot_username: str = '', security=None, data_dir: str | Path = 'data', monitor=None,
              access: Access | None = None, autopilot=None, hostload=None, mover=None, feedback=None,
              billing=None, backups=None, upstreams=None, tbhooks=None, activity=None, weblogin=None) -> web.Application:
    media = Path(data_dir) / 'media'
    access = access or Access(store, admins)
    NT = notify.Notifier(store, None, access, admins)  # веб: только лента и настройки, без отправки
    from . import weblogin as wl
    WL = weblogin or wl.WebLogin(store, access, getattr(autopilot, 'notify', None), public_url)
    fails: dict[str, list[float]] = {}

    @web.middleware
    async def headers(request: web.Request, handler):
        try:
            resp = await handler(request)
        except web.HTTPException as e:
            resp = e
        for k, v in SEC_HEADERS.items():
            resp.headers.setdefault(k, v)
        if isinstance(resp, web.HTTPException) and resp.status >= 300:
            raise resp
        # ответы API сжимаем: Caddy перед ботом этого не делает, а JSON списков — десятки килобайт
        if (type(resp) is web.Response and resp.status == 200 and resp.body is not None and len(resp.body) > 1024
                and 'gzip' in request.headers.get('Accept-Encoding', '') and 'Content-Encoding' not in resp.headers
                and (resp.content_type or '').startswith(('application/json', 'text/'))):
            resp.enable_compression(web.ContentCoding.gzip)
        return resp

    @web.middleware
    async def guard(request: web.Request, handler):
        if not request.path.startswith('/api/'):
            return await handler(request)
        browser = request.headers.get('X-Web') == '1' and not request.headers.get('X-Init-Data')   # свой заголовок чужой сайт поставить не может
        if browser and not WL.here(request.host):
            return web.json_response({'detail': 'Сайт переехал: ' + WL.url, 'login': True}, status=401)
        if browser and re.fullmatch(r'/api/web/(login(/[\w-]{1,64})?|logout)', request.path):
            try:
                return await handler(request)
            except (ApiError, wl.WebError) as e:
                return web.json_response({'detail': str(e)}, status=getattr(e, 'status', 400))
        if browser:
            got = WL.who(request.cookies.get(wl.COOKIE, ''))
            role = access.role(got[0]['id']) if got else None
            if role not in ('member', 'paused'):
                return web.json_response({'detail': 'Войдите в панель', 'login': True}, status=401)
            user, request['web'] = got
            if TG_ONLY.match(f'{request.method} {request.path}'):
                return web.json_response({'detail': 'Это меняется только в Telegram — откройте панель из бота'}, status=403)
        else:
            user = validate_init_data(request.headers.get('X-Init-Data', ''), bot_token)
            role = access.role(int(user.get('id', 0))) if user else None
        if not role:
            ip, now = client_ip(request), time.time()
            recent = [t for t in fails.get(ip, []) if t > now - FAIL_WINDOW]
            if len(recent) >= FAIL_LIMIT:
                fails[ip] = recent
                return web.json_response({'detail': 'Слишком много запросов без доступа — подождите 10 минут.'}, status=429)
            fails[ip] = recent + [now]
            if len(fails) > 5000:  # не копим память на сканерах
                for k in [k for k, v in fails.items() if not v or v[-1] < now - FAIL_WINDOW]:
                    fails.pop(k, None)
            return web.json_response({'detail': 'Нет доступа. Откройте панель из Telegram-бота.'}, status=403)
        request['user'], request['role'] = user, role
        if role == 'paused' and not PAUSED_OK.match(f'{request.method} {request.path}'):
            return web.json_response({'detail': 'Доступ на паузе — продлите подписку.', 'paused': True}, status=402)
        if role == 'member':
            access.touch(user)
            if admin_only(request.method, request.path):
                return web.json_response({'detail': 'Это доступно только администратору бота.'}, status=403)
        if request.method != 'GET':  # что-то меняем в группе — её кэш панели больше не верен
            m = re.match(r'/api/profiles/(\d+)(/|$)', request.path)
            if m and not NOT_PANEL.match(request.path):
                PC.drop(int(m.group(1)))
        else:
            m = None
        try:
            resp = await handler(request)
            if m and not NOT_PANEL.match(request.path) and (changed := store.profile(int(m.group(1)))):
                PC.drop(changed['id'])          # то, что успели скачать во время правки, — тоже старое
                PC.warm(changed, force=True)    # следующий экран не будет ждать панель
            if request.method != 'GET' and getattr(resp, 'status', 200) < 400 and audit.match(request.method, request.path):
                raw = await request.read() if request.content_type == 'application/json' else b''  # тело уже прочитано — из кэша
                audit.from_request(store, int(user.get('id', 0)), request.method, request.path, audit.body_of(raw), audit.who_of(user))
            return resp
        except ApiError as e:
            return web.json_response({'detail': str(e)}, status=e.status)
        except (ValueError, BcloudError, engine.StepError, sc.ScriptError) as e:
            return web.json_response({'detail': str(e)}, status=400)
        except web.HTTPException:
            raise
        except Exception as e:  # noqa: BLE001 — показываем причину, а не «сервер не смог»
            logging.getLogger(__name__).exception('api %s', request.path)
            if role == 'admin':  # администратору — где именно сломалось; пользователю — без внутренностей
                return web.json_response({'detail': f'Ошибка бота: {type(e).__name__}: {e}'[:300]}, status=500)
            return web.json_response({'detail': 'Что-то пошло не так на стороне бота. Попробуйте ещё раз через минуту — '
                                                'если повторится, напишите администратору.'}, status=500)

    app = web.Application(middlewares=[headers, guard], client_max_size=256 * 1024)
    r = web.RouteTableDef()
    J = web.json_response

    async def body(request) -> dict:
        try:
            data = await request.json()
        except ValueError:
            raise ApiError('пустой или неверный запрос') from None
        if not isinstance(data, dict):
            raise ApiError('неверный запрос')
        return data

    def is_admin(request) -> bool:
        return request.get('role') == 'admin'

    def uid_of(request) -> int:
        return int(request['user'].get('id', 0))

    def can(request, p: dict | None) -> bool:
        return bool(p) and (is_admin(request) or access.can(p, uid_of(request), uname(request['user'])))

    def my_profiles(request) -> list[dict]:
        return store.profiles() if is_admin(request) else access.profiles_for(uid_of(request), uname(request['user']))

    def profile_or_404(pid, request) -> dict:
        try:
            p = store.profile(int(pid))
        except (TypeError, ValueError):
            p = None
        if not p or not can(request, p):  # чужая группа для пользователя — как несуществующая
            raise ApiError('Профиль не найден', 404)
        return p

    # ── страницы ──
    def own_site(request) -> bool:
        """Запрос пришёл на отдельный адрес сайта: там сайт — в корне, а панели для Telegram нет."""
        return bool(WL.domain) and WL.here(request.host)

    @r.get('/')
    async def root(request):
        if own_site(request):
            return await app_page(request)
        raise web.HTTPFound(WL.url if WL.domain else '/web')   # адрес открыли в браузере: из Telegram приходят сразу на /app

    @r.get('/admin')
    async def admin_page(request):  # прежний адрес панели (кнопки в старых сообщениях бота) — в приложение
        raise web.HTTPFound('/app')

    # файлы нового интерфейса: в app.html — с версией (по содержимому), такие кешируются навсегда и отдаются сжатыми;
    # после обновления бота версия другая — телефон заберёт новые файлы, а не покажет старые
    gz_cache: dict[str, tuple[float, bytes]] = {}

    _ver: list = []

    def app_version() -> str:
        """Сборка веб-приложения: файлы app* и история версий бота. Меняется только с обновлением — считаем один раз."""
        if not _ver:
            import hashlib
            h = hashlib.sha256()
            for f in sorted((HERE / 'static').glob('app*')) + [Path(__file__).parent / 'changelog.json']:
                h.update(f.read_bytes())
            _ver.append(h.hexdigest()[:12])
        return _ver[0]

    @r.get('/app')
    @r.get('/web')
    async def app_page(request):
        site = own_site(request)
        if site and request.path != '/':
            raise web.HTTPFound('/')
        if WL.domain and not site and request.path == '/web':
            raise web.HTTPFound(WL.url)
        ver, site = app_version(), site or request.path == '/web'
        got = WL.who(request.cookies.get(wl.COOKIE, '')) if site else None
        guest = site and not (got and access.role(got[0]['id']) in ('member', 'paused'))   # ещё не вошёл — только экран входа
        html_ = (HERE / ('login.html' if guest else 'app.html')).read_text(encoding='utf-8')
        if site:   # обычный браузер: без скрипта Telegram — там, где Telegram закрыт, страница ждала бы его
            html_ = re.sub(r'<script src="https://telegram.org[^>]*></script>\n', '', html_).replace('<html lang="ru">', '<html lang="ru" data-web="1">', 1)
        html_ = re.sub(r'(/static/app[\w.-]*\.(?:js|css))"', lambda m: f'{m.group(1)}?v={ver}"', html_)
        html_ = html_.replace('</head>', f'<meta name="app-ver" content="{ver}">\n</head>', 1)  # сверка с /api/state: бот обновился — перезагрузить
        return web.Response(text=html_, content_type='text/html', headers={'Cache-Control': 'no-store', 'X-Frame-Options': 'DENY'} if site else {'Cache-Control': 'no-cache'})

    @r.get('/privacy')
    async def privacy(_):
        """Какие данные хранит сайт — открыта всем, без входа."""
        text = re.sub(r'(/static/app[\w.-]*\.css)"', lambda m: f'{m.group(1)}?v={app_version()}"', (HERE / 'privacy.html').read_text(encoding='utf-8'))
        return web.Response(text=text, content_type='text/html', headers={'Cache-Control': 'no-cache', 'X-Frame-Options': 'DENY'})

    # ── вход через браузер (weblogin.py) ──
    def web_in(res: dict):
        cookie, keep = res.pop('cookie', ''), res.pop('keep', False)
        out = J(res)
        if cookie:
            out.set_cookie(wl.COOKIE, cookie, max_age=wl.TTL if keep else None, path='/', httponly=True, secure=True, samesite='Lax')
        return out

    @r.post('/api/web/login')
    async def web_login(request):
        """{login, password, code?} → {state: ok | confirm, id}."""
        b = await body(request)
        return web_in(await WL.login(b.get('login'), str(b.get('password') or '')[:512], b.get('code'), client_ip(request), request.headers.get('User-Agent', '')[:300], b.get('keep') is True))

    @r.get('/api/web/login/{id}')
    async def web_login_wait(request):
        """Ответили ли в Telegram: {state: wait | ok | denied | expired}."""
        return web_in(WL.poll(request.match_info['id']))

    @r.post('/api/web/logout')
    async def web_logout(request):
        if got := WL.who(request.cookies.get(wl.COOKIE, '')):
            WL.drop(got[0]['id'], got[1][:12])
        out = J({'ok': True})
        out.del_cookie(wl.COOKIE, path='/')
        return out

    @r.get('/api/web')
    async def web_view(request):
        if is_admin(request):
            return J({'admin': True, 'allowed': WL.allowed, 'url': WL.url, 'people': WL.people()})
        return J(WL.view(uid_of(request), request.get('web') or ''))

    @r.post('/api/web')
    async def web_setup(request):
        b = await body(request)
        return J(await WL.setup(uid_of(request), b.get('login'), str(b.get('password') or ''), b.get('confirm') is not False))

    @r.delete('/api/web')
    async def web_off(request):
        WL.off(uid_of(request))
        return J(WL.view(uid_of(request)))

    @r.post('/api/web/codes')
    async def web_codes(request):
        return J(WL.new_codes(uid_of(request)))

    @r.post('/api/web/drop')
    async def web_drop(request):
        """{id} — закрыть один браузер, без id — все."""
        WL.drop(uid_of(request), str((await body(request)).get('id') or ''))
        return J(WL.view(uid_of(request), request.get('web') or ''))

    @r.post('/api/web/allow')
    async def web_allow(request):
        WL.allow(bool((await body(request)).get('on')))
        return J({'admin': True, 'allowed': WL.allowed, 'url': WL.url, 'people': WL.people()})

    @r.get('/static/{name}')
    async def static(request):
        name = request.match_info['name']
        if name not in STATIC:
            raise web.HTTPNotFound()
        if name == 'app.webmanifest' and own_site(request):   # на своём адресе сайт — в корне
            text = (HERE / 'static' / name).read_text(encoding='utf-8').replace('"/web"', '"/"')
            return web.Response(text=text, content_type=STATIC[name], headers={'Cache-Control': 'no-cache'})
        cache = ('public, max-age=31536000, immutable' if name.endswith(('.woff2', '.woff'))  # шрифты не меняются
                 else 'public, max-age=604800' if name.endswith(('.webp', '.png')) else 'no-cache')
        path = HERE / 'static' / name
        lib = name.startswith('maplibre')      # большая и меняется только вместе с версией в адресе
        if lib or request.query.get('v') and name.startswith('app') and STATIC[name].startswith(('text/', 'application/javascript')):
            import gzip
            mt = path.stat().st_mtime
            hit = gz_cache.get(name)
            if not hit or hit[0] != mt:
                hit = gz_cache[name] = (mt, gzip.compress(path.read_bytes(), 9))
            hdr = {'Content-Type': STATIC[name], 'Cache-Control': 'public, max-age=604800' if lib else 'public, max-age=31536000, immutable', 'Vary': 'Accept-Encoding'}
            if 'gzip' in request.headers.get('Accept-Encoding', ''):
                return web.Response(body=hit[1], headers={**hdr, 'Content-Encoding': 'gzip'})
            return web.Response(body=path.read_bytes(), headers=hdr)
        return web.FileResponse(path, headers={'Content-Type': STATIC[name], 'Cache-Control': cache})

    @r.get('/health')
    async def health(_):
        return J({'ok': True})

    def bg_file() -> Path | None:
        return next((f for f in (media / f'bg.{e}' for e, _ in IMG_TYPES.values()) if f.exists()), None)

    @r.get('/media/bg')
    async def media_bg(_):  # картинка фона; без авторизации, как и статика: её грузит CSS
        f = bg_file()
        if not f:
            raise web.HTTPNotFound()
        ctype = next(t for e, t in IMG_TYPES.values() if f.suffix == '.' + e)
        return web.FileResponse(f, headers={'Content-Type': ctype, 'Cache-Control': 'public, max-age=86400'})

    # оформление у каждого своё (администраторы и пользователи); кто ещё не менял — общее, как было до разделения
    BG_NAME = re.compile(r'bg-\d+-[A-Za-z0-9]{12}\.(jpg|png|webp)')

    @r.get('/media/bg/{name}')
    async def media_bg_user(request):  # своя картинка фона пользователя; имя случайное, его не угадать
        name = request.match_info['name']
        f = media / name
        if not BG_NAME.fullmatch(name) or not f.exists():
            raise web.HTTPNotFound()
        ctype = next(t for e, t in IMG_TYPES.values() if f.suffix == '.' + e)
        return web.FileResponse(f, headers={'Content-Type': ctype, 'Cache-Control': 'public, max-age=31536000, immutable'})

    # ── живая аватарка бота ──
    @r.get('/media/avatar/{kind}')
    async def media_avatar(request):   # ролик и так виден всем в Telegram
        f = pilot().avatar.file(request.match_info['kind']) if request.match_info['kind'] in ('ok', 'alert') else None
        if not f or not f.exists():
            raise web.HTTPNotFound()
        return web.FileResponse(f, headers={'Content-Type': 'video/mp4', 'Cache-Control': 'public, max-age=31536000, immutable'})

    @r.get('/media/emoji/{pack}/{file}')
    async def media_emoji(request):
        """Картинка из набора: WebP, ?png — PNG, ?s — уменьшенная; ?dl — скачать файлом (Telegram просит для этого особые заголовки)."""
        from . import emoji_pack as ep
        kit = ep.KITS.get(request.match_info['pack'])
        f = kit.file(request.match_info['file'], 'png' in request.query, 's' in request.query) if kit else None
        if not f or not f.exists():
            raise web.HTTPNotFound()
        dl = {'Content-Disposition': f'attachment; filename="{kit.name}-{f.name}"', 'Access-Control-Allow-Origin': 'https://web.telegram.org'} if 'dl' in request.query else {}
        return web.FileResponse(f, headers={'Content-Type': 'image/' + f.suffix[1:], 'Cache-Control': 'public, max-age=604800', **dl})

    def emoji_of(request):
        pk = pilot().emojis.get(request.match_info['pack'])
        if not pk:
            raise ApiError('Такого набора нет', 404)
        return pk

    @r.get('/api/emoji')
    async def emoji_view(_):
        return J({'packs': [pk.view() for pk in pilot().emojis.values()]})

    @r.get('/api/emoji/{pack}')
    async def emoji_catalog(request):
        return J(emoji_of(request).view(full=True))

    @r.post('/api/emoji/{pack}')
    async def emoji_do(request):
        """Набор эмодзи: {on} — показывать в сообщениях, {do: upload|fresh|check|sync|export} — загрузить недостающее, создать заново,
        пробное сообщение, сверить ID с Telegram, прислать JSON с ID в чат."""
        from aiogram.exceptions import TelegramAPIError
        b, pk, uid, note = await body(request), emoji_of(request), uid_of(request), ''
        do = b.get('do')
        if do and pk.run['running']:
            raise ApiError('Набор сейчас загружается', 409)
        if do in ('check', 'export') and not pk.ids():
            raise ApiError('Сначала загрузите набор')
        if do in ('upload', 'fresh'):
            pk.run = {'running': True, 'done': len(pk.ids()), 'error': ''}
            pilot()._bg_task(pk.upload(uid, fresh=do == 'fresh'))
        elif do:
            try:
                if do == 'check':
                    await pk.check(uid)
                    note = 'Пробное сообщение отправлено' + (f' — в чат с @{pk.shop()[1]}' if pk.via() == 'shop' else '')
                elif do == 'sync':
                    note = (await pk.sync())['message']
                elif do == 'export' and not pk.kit.stickers:
                    from aiogram.types import BufferedInputFile
                    data = json.dumps(pk.export(), ensure_ascii=False, indent=2).encode()
                    await pilot().bot.send_document(uid, BufferedInputFile(data, f'{pk.kit.name}-emoji-ids.json'), caption=f'📤 {pk.kit.name}: ключи и Custom Emoji ID', parse_mode='HTML')
                    note = 'Файл пришёл в чат с ботом'
                else:
                    raise ApiError('Не знаю такого действия')
            except ValueError as e:
                raise ApiError(str(e)) from None
            except TelegramAPIError as e:
                from .emoji_pack import why
                raise ApiError(why(e)) from None
        elif isinstance(b.get('on'), bool) and pk.kit.send:
            pk.put(on=b['on'])
        return J({**pk.view(), 'message': note})

    @r.get('/api/avatar-live')
    async def avatar_live(_):
        return J(pilot().avatar.view())

    @r.put('/api/avatar-live/{kind}')
    async def avatar_live_put(request):
        from . import avatar as av
        kind = request.match_info['kind']
        if kind not in av.KINDS:
            raise ApiError('Неизвестный ролик', 404)
        try:
            pilot().avatar.upload(kind, await read_body(request, av.MAX))
        except ValueError as e:
            raise ApiError(str(e)) from None
        return J(pilot().avatar.view())

    @r.post('/api/avatar-live')
    async def avatar_live_save(request):
        """on — включить; frame {kind: секунда}; show — поставить ролик сейчас (для проверки)."""
        from . import avatar as av
        a, b = pilot().avatar, await body(request)
        try:
            for k, v in (b.get('frame') or {}).items():
                a.frame(k, float(v))
        except (TypeError, ValueError) as e:
            raise ApiError(str(e)) from None
        if 'on' in b:
            if b['on'] is True and not all(a.file(k).exists() for k in av.KINDS):
                raise ApiError('Сначала загрузите оба ролика')
            a.put(on=b['on'] is True, until=0)
        if b.get('show') in av.KINDS:
            if not a.file(b['show']).exists():
                raise ApiError('Сначала загрузите ролик')
            try:
                await a.show(b['show'])
            except Exception as e:  # noqa: BLE001
                raise ApiError(f'Telegram не принял: {str(e)[:200]}') from None
        elif b.get('on') is True:
            pilot()._bg_task(a.tick())
        return J(a.view())

    # ── бот продаж: аватарки по временам года ──
    @r.get('/media/shop/{name}')
    async def media_shop(request):   # имя случайное, его не угадать
        from . import shopbot
        f = pilot().shop.dir() / request.match_info['name']
        if not shopbot.NAME.fullmatch(request.match_info['name']) or not f.exists():
            raise web.HTTPNotFound()
        return web.FileResponse(f, headers={'Content-Type': 'image/jpeg' if f.suffix == '.jpg' else 'video/mp4', 'Cache-Control': 'public, max-age=31536000, immutable'})

    @r.get('/api/shop-bot')
    async def shop_bot(_):
        return J(pilot().shop.view())

    @r.put('/api/shop-bot/{slot}')
    async def shop_bot_put(request):
        from . import shopbot
        try:
            pilot().shop.upload(request.match_info['slot'], await read_body(request, shopbot.MAX))
        except ValueError as e:
            raise ApiError(str(e)) from None
        pilot()._bg_task(pilot().shop.tick())
        return J(pilot().shop.view())

    @r.post('/api/shop-bot')
    async def shop_bot_save(request):
        """token — подключить; forget — забыть; on, ny_on, ny [с, по], tz — настройки; show, remove — картинка сезона."""
        from . import shopbot
        from .autopilot import tz_of
        s, b = pilot().shop, await body(request)
        try:
            if b.get('token'):
                await s.connect(str(b['token']))
            if b.get('forget') is True:
                s.forget()
            kw = {k: b[k] is True for k in ('on', 'ny_on') if k in b}
            if 'ny' in b:
                kw['ny'] = [shopbot.day(x) for x in (b['ny'] if isinstance(b['ny'], list) and len(b['ny']) == 2 else [None, None])]
            if 'tz' in b:
                kw['tz'] = tz_of(b['tz'])
            if kw.get('on') and not (store.get('shop_bot_token') and any(s.file(k) for k in shopbot.SLOTS)):
                raise ValueError('Сначала подключите бота и загрузите хотя бы одну картинку')
            if kw:
                s.put(**kw, until=0)
            if b.get('remove'):
                s.remove(str(b['remove']))
            if b.get('show'):
                await s.show(str(b['show']))
        except ValueError as e:
            raise ApiError(str(e)) from None
        except Exception as e:  # noqa: BLE001 — ответ Telegram, токен из него уже вырезан
            raise ApiError(f'Telegram не принял: {str(e)[:200]}') from None
        if not b.get('show'):
            pilot()._bg_task(s.tick())
        return J(s.view())

    # оформление: общее (theme:global, задаёт администратор) и личное (theme:{uid} — только то, что пользователь менял сам);
    # личное главнее общего. Старые общие ключи theme_bg и т.п. — самый нижний слой.
    def theme_json(key: str) -> dict:
        try:
            v = json.loads(store.get(key) or 'null')
        except ValueError:
            v = None
        return v if isinstance(v, dict) else {}

    def theme_raw(uid: int) -> dict:
        legacy = {'bg': store.get('theme_bg'), 'effect': store.get('theme_effect'), 'glass': store.get('theme_glass'),
                  'image': store.get('theme_bg_image')}
        return {**{k: v for k, v in legacy.items() if v}, **theme_json('theme:global'), **theme_json(f'theme:{uid}')}

    def theme(uid: int = 0, t: dict | None = None) -> dict:
        t = theme_raw(uid) if t is None else t
        bg, effect = t.get('bg') or 'none', t.get('effect') or 'none'  # эффекты — только если выбрали сами
        try:
            glass = max(0, min(GLASS_MAX, int(t.get('glass') or 0)))
        except (TypeError, ValueError):
            glass = 0
        return {'bg': bg if bg in THEME_BGS else 'none', 'effect': effect if effect in THEME_EFFECTS else 'none',
                'image': t.get('image') or '', 'glass': glass, 'hero': t.get('hero') if t.get('hero') in THEME_HEROES else 'auto',
                'ui': 'signal',
                'mode': t.get('mode') if t.get('mode') in THEME_MODES else None}  # None — не выбрана: устройство решает само

    def theme_own_put(uid: int, ch: dict) -> dict:
        own = theme_json(f'theme:{uid}')
        own.update(ch)
        store.set(f'theme:{uid}', json.dumps(own))
        return theme(uid)

    def theme_global_put(ch: dict) -> None:
        """Общее оформление: записать и снять у всех пользователей их личные значения этих же настроек —
        чтобы изменение дошло до каждого сразу; дальше любой может снова поменять у себя."""
        g = theme_json('theme:global')
        g.update(ch)
        store.set('theme:global', json.dumps(g))
        for row in store._q("SELECT key FROM settings WHERE key LIKE 'theme:%' AND key != 'theme:global'"):
            own = theme_json(row['key'])
            if any(k in own for k in ch):
                store.set(row['key'], json.dumps({k: v for k, v in own.items() if k not in ch}))

    def theme_global_view() -> dict:
        """Общее оформление для экрана администратора; set — какие настройки заданы (остальные — по умолчанию)."""
        g = theme_json('theme:global')
        return {**theme(t=g), 'set': sorted(g)}

    def own_bg(image: str) -> Path | None:
        """Файл своей картинки пользователя (общая старая /media/bg и картинка общего оформления — не его, их не удаляем)."""
        name = image.split('?')[0].rsplit('/', 1)[-1]
        if image and image == theme_json('theme:global').get('image'):
            return None
        return media / name if image.startswith('/media/bg/') and BG_NAME.fullmatch(name) else None

    @r.post('/api/theme')
    async def theme_save(request):
        """Своё оформление; scope=all (только администратор) — общее для всех пользователей."""
        uid = uid_of(request)
        data = await body(request)
        everyone = data.get('scope') == 'all'
        if everyone and not is_admin(request):
            raise ApiError('Оформление для всех меняет только администратор', 403)
        t, ch = theme(uid), {}
        if 'bg' in data:
            if data['bg'] not in THEME_BGS or (data['bg'] == 'image' and not t['image']):
                raise ApiError('Такого фона нет')
            ch['bg'] = data['bg']
            if everyone and data['bg'] == 'image':
                ch['image'] = t['image']  # своя картинка администратора становится общей
        if 'effect' in data:
            if data['effect'] not in THEME_EFFECTS:
                raise ApiError('Такого эффекта нет')
            ch['effect'] = data['effect']
        if 'hero' in data:
            if data['hero'] not in THEME_HEROES:
                raise ApiError('Такой картинки нет')
            ch['hero'] = data['hero']
        if 'ui' in data:
            if data['ui'] not in THEME_UIS:
                raise ApiError('Такого интерфейса нет')
            ch['ui'] = data['ui']
        if 'mode' in data:
            if data['mode'] not in THEME_MODES:
                raise ApiError('Такой темы нет')
            ch['mode'] = data['mode']
        if 'glass' in data:
            g = data['glass']
            if not isinstance(g, int) or isinstance(g, bool) or not 0 <= g <= GLASS_MAX:
                raise ApiError(f'Прозрачность — от 0 до {GLASS_MAX}%')
            ch['glass'] = g
        if everyone:
            if ch:
                theme_global_put(ch)
            return J({**theme(uid), 'global': theme_global_view()})
        return J(theme_own_put(uid, ch))

    @r.put('/api/theme/background')
    async def theme_bg_upload(request):
        uid = uid_of(request)
        data = await read_body(request, BG_MAX)
        if not data:
            raise ApiError('Файл пустой.')
        if len(data) > BG_MAX:
            raise ApiError('Картинка больше 4 МБ. Уменьшите её и загрузите снова.')
        kind = next((v for sig, v in IMG_TYPES.items() if data.startswith(sig) and (sig != b'RIFF' or data[8:12] == b'WEBP')), None)
        if not kind:
            raise ApiError('Подойдут JPG, PNG или WebP.')
        media.mkdir(parents=True, exist_ok=True)
        old = own_bg(theme_json(f'theme:{uid}').get('image') or '')
        name = f'bg-{uid}-{secrets.token_hex(6)}.{kind[0]}'
        (media / name).write_bytes(data)
        if old:
            old.unlink(missing_ok=True)
        return J(theme_own_put(uid, {'bg': 'image', 'image': f'/media/bg/{name}'}))

    @r.delete('/api/theme/background')
    async def theme_bg_delete(request):
        uid = uid_of(request)
        t = theme(uid)
        old = own_bg(theme_json(f'theme:{uid}').get('image') or '')
        if old:
            old.unlink(missing_ok=True)
        return J(theme_own_put(uid, {'image': '', **({'bg': 'none'} if t['bg'] == 'image' else {})}))

    # ── состояние и настройки ──
    def settings_view() -> dict:
        out = {}
        for k, (label, help_, secret, _) in forms.SETTINGS.items():
            v = store.get(k, 'Astra' if k == 'own_site_only' else '')      # donor.OWN_ONLY
            out[k] = {'label': label, 'help': help_, 'secret': secret, 'set': bool(v),
                      'value': '' if secret else v, 'hint': hint(v) if secret else ''}
        return out

    def lux_me(request) -> str:
        """Чьим хостером (LuxHost, TurtleGuard) пользуется тот, кто спрашивает: '' — администратора, иначе id пользователя. Ключи не смешиваются."""
        return '' if is_admin(request) else str(uid_of(request))

    def lux_shared(who: str, h) -> bool:
        """Пользователь сам разрешил администратору работать со своим счётом у этого хостера. Без разрешения — никогда."""
        return bool(who) and who.isdigit() and hosters.shared(store, who, h) and access.member(int(who)) is not None

    def lux_mine(request, p: dict, sid='') -> bool:
        """Можно ли управлять серверами хостера в этой группе: свой аккаунт или владелец дал администратору доступ."""
        who = svc.lux_who(store, p, admins)
        return who == lux_me(request) or is_admin(request) and any(lux_shared(who, h) for h in ([hosters.split(sid)[0]] if sid else hosters.ALL))

    def lux_acct(request, pid, h) -> str:
        """Чей счёт у хостера h: без pid — свой; с pid — того, кто ведёт группу, если он разрешил."""
        if not pid:
            return lux_me(request)
        p = profile_or_404(pid, request)
        if not lux_mine(request, p, h.PRE):
            raise ApiError(f'Владелец группы не открывал вам доступ к своему счёту {h.NAME}', 403)
        return svc.lux_who(store, p, admins)

    async def lux_tell(request, who: str, text: str) -> None:
        """Администратор потратил деньги пользователя или поменял списания — хозяин счёта узнаёт сразу."""
        if who and who != lux_me(request) and autopilot is not None:
            await autopilot.notify.emit('money.shared', text, to=[int(who)])

    def lux_client(who: str, sid='lux-'):
        """(клиент хостера, id сервера у него) по id сервера из интерфейса."""
        return hosters.client(store, who, sid)

    def lux_view(request, h: str = 'lux') -> dict:
        k = hosters.key(store, lux_me(request), hosters.by_code(h))
        return {'set': bool(k), 'hint': hint(k) if k else '', 'who': lux_me(request), 'shared': hosters.shared(store, lux_me(request), hosters.by_code(h))}

    def profile_summary(p: dict, jobs: list[dict]) -> dict:
        mine = [j for j in jobs if j['profile_id'] == p['id']]
        return {'id': p['id'], 'name': p['name'], 'panel_url': p['panel_url'], 'base_domain': p.get('base_domain', ''),
                'created_by': p.get('created_by'), 'owner_tg_id': p.get('owner_tg_id'),
                'traffic_control': p.get('traffic_control', True), 'owner_label': p.get('owner_label', ''),
                'name_pattern': p.get('name_pattern') or naming.DEFAULT_PATTERN,
                'script': ((store.script(p['script_id']) or {}).get('recipe') or {}).get('title') if p.get('script_id') else '',
                'script_id': p.get('script_id'),
                'script_profile': ((((store.script(p['script_id']) or {}).get('recipe') or {}).get('profile') or {}).get('mode')
                                   if p.get('script_id') else None),
                'panel_profile_uuid': p.get('panel_profile_uuid') or '',
                'servers': sum(1 for j in mine if j['status'] == 'done' and j['data'].get('kind') not in SERVICE_KINDS),
                'active': sum(1 for j in mine if j['status'] in ACTIVE),
                'failed': sum(1 for j in mine if j['status'] == 'failed')}

    def issues(request=None) -> list[str]:
        from .handlers import ready_issues
        if request is None or is_admin(request):
            return ready_issues(store)
        return ready_issues(store, my_profiles(request), 'member')

    def group_kind(request, p: dict) -> str:
        """mine — группа пользователя (создал сам), shared — завёл администратор; у администратора: own / user."""
        if is_admin(request):
            return 'user' if p.get('created_by') else 'own'
        return 'mine' if str(p.get('created_by') or '') == str(uid_of(request)) else 'shared'

    def lux_group(request, p: dict) -> dict:
        """Хостеры владельца группы, которые он открыл администратору: {lux_client: {who, label, h: [lux, tg]}}."""
        who = svc.lux_who(store, p, admins) if is_admin(request) else ''
        on = [h.PRE.rstrip('-') for h in hosters.ALL if lux_shared(who, h)]
        return {'lux_client': {'who': who, 'label': user_label(who), 'h': on}} if on else {}

    def user_label(tg_id) -> str:
        u = store.user(int(tg_id)) if str(tg_id or '').isdigit() else None
        if not u:
            return str(tg_id or '')
        return '@' + u['username'] if u.get('username') else (u.get('first_name') or str(u['tg_id']))

    @r.get('/api/state')
    async def state(request):
        if request['role'] == 'paused':  # только экран «Продлить»
            from . import billing as bm
            u = store.user(uid_of(request)) or {}
            return J({'role': 'paused', 'profiles': [], 'issues': [], 'settings': {}, 'jobs': {'active': 0, 'done': 0, 'failed': 0},
                      'billing': bm.view(store, u), 'theme': theme(uid_of(request)), 'me': request['user'].get('first_name', ''),
                      'me_id': uid_of(request), 'tour_done': True, 'notif_unread': 0, 'bot_username': bot_username})
        ps = my_profiles(request)
        ids = {p['id'] for p in ps}
        jobs = [j for j in store.jobs(1000) if j['profile_id'] in ids]
        admin = is_admin(request)
        return J({'settings': settings_view() if admin else {}, 'role': request['role'], 'lux': lux_view(request), 'turtle': lux_view(request, 'tg'),
                  'profiles': [{**profile_summary(p, jobs), 'kind': group_kind(request, p), **lux_group(request, p),
                                'created_by_label': user_label(p['created_by']) if admin and p.get('created_by') else ''}
                               for p in ps],
                  'issues': issues(request), 'bot_username': bot_username,
                  'security': security.info() if security and admin else None, 'theme': theme(uid_of(request)),
                  'theme_global': theme_global_view() if admin else None,
                  'users': sum(1 for u in store.users() if not u.get('blocked')) if admin else None,
                  'host': ({'level': hostload.verdict()[0], 'cpu': hostload.now.get('cpu'), 'mem': hostload.now.get('mem')}
                           if admin and hostload else None),
                  'jobs': {'active': sum(1 for j in jobs if j['status'] in ACTIVE),
                           'done': sum(1 for j in jobs if j['status'] == 'done'),
                           'failed': sum(1 for j in jobs if j['status'] == 'failed')},
                  'notif_unread': NT.unread(uid_of(request)), 'bg': sorted(notify.background(store, uid_of(request))),
                  'tour_done': bool(store.get(f'tour_done:{uid_of(request)}')), 'hosts_en': store.get(names_en.key(uid_of(request))) == '1', 'search': searchrank.weights(store, uid_of(request)),
                  'billing': billing_state(request),
                  'reports_open': len(store.reports(status='open', limit=1000)) if admin else None,
                  'backup': backup_state() if admin else None,
                  'me': request['user'].get('first_name', ''), 'me_id': uid_of(request), 'app_ver': app_version()})

    @r.post('/api/names')
    async def names_set(request):
        """{en} — названия новых хостов по-английски во всех группах этого человека."""
        on = bool((await body(request)).get('en'))
        store.set(names_en.key(uid_of(request)), '1' if on else '')
        return J({'ok': True, 'hosts_en': on})

    @r.post('/api/settings')
    async def save_settings(request):
        values = (await body(request)).get('values') or {}
        errors, clean = [], {}
        for k, v in values.items():
            if k not in forms.SETTINGS:
                continue
            label, _, secret, check = forms.SETTINGS[k]
            v = str(v or '').strip()
            if secret and not v:
                continue  # пусто — оставить текущий
            if not v:
                clean[k] = ''
                continue
            try:
                clean[k] = str(check(v, None))
            except ValueError as e:
                errors.append(f'{label}: {e}')
        if errors:
            raise ApiError('; '.join(errors))
        if clean.get('github_token'):  # сразу проверить: неверный токен GitHub отвечает 401 на всё
            if (await github_limit(clean['github_token']))[0] == 401:
                raise ApiError('Токен GitHub: GitHub его не принял — проверьте, что скопировали целиком и он не истёк')
        for k, v in clean.items():
            store.set(k, v)
        if 'github_token' in clean:
            from . import ghapi
            ghapi.load(store)
        return J({'ok': True, 'settings': settings_view(), 'issues': issues(request)})

    async def github_limit(token: str | None = None) -> tuple[int, dict]:
        """(HTTP-код, лимит запросов {limit, remaining}) для токена (None — текущий из настроек)."""
        import httpx

        from . import ghapi
        h = ghapi.headers()
        if token is not None:
            h['Authorization'] = f'Bearer {token}'
        try:
            async with httpx.AsyncClient(timeout=15, headers=h) as c:
                r = await c.get('https://api.github.com/rate_limit')
            core = (r.json().get('resources') or {}).get('core') or {} if r.status_code == 200 else {}
            return r.status_code, core
        except (httpx.HTTPError, ValueError):
            return 0, {}

    @r.post('/api/check/bcloud')
    async def check_bcloud(_):
        try:
            bal = await bc_ui(store).balance()
            return J({'ok': True, 'message': f'Подключено. Баланс: {bal / 100:,.0f} ₽'.replace(',', ' ')})
        except BcloudError as e:
            return J({'ok': False, 'message': str(e)})

    @r.post('/api/lux/key')
    async def lux_key_save(request):
        """Свой ключ хостера у пользователя: {key, h: lux | tg}; пусто — отключить. Ключ администратора — в «Подключениях»."""
        from . import luxhost as lx
        b = await body(request)
        who, key, h = lux_me(request), str(b.get('key') or '').strip(), hosters.by_code(b.get('h'))
        if not who:
            raise ApiError('Ключ администратора задаётся в «Подключениях»')
        if key:
            if not re.fullmatch(r'[\w.-]{8,200}', key, re.A):
                raise ApiError(f'Это не похоже на ключ {h.NAME} — скопируйте его в кабинете целиком')
            try:
                await h(key).balance()
            except lx.LuxError as e:
                raise ApiError(f'Ключ не сохранён. {e}') from None
        store.set(f'{h.KEY}:{who}', key)
        if not key:
            store.set(hosters.share_key(h, who), '')
        if autopilot is not None:
            autopilot.lux_forget()
        return J({'ok': True, 'lux': lux_view(request), 'turtle': lux_view(request, 'tg')})

    @r.post('/api/lux/share')
    async def lux_share(request):
        """{h, on} — пользователь открывает или закрывает администратору свой счёт у хостера."""
        b, who = await body(request), lux_me(request)
        h, on = hosters.by_code(b.get('h')), b.get('on') is True
        if not who:
            raise ApiError('Доступ открывает сам пользователь: у администратора счёт и так свой')
        if on and not hosters.key(store, who, h):
            raise ApiError(f'Сначала подключите {h.NAME}')
        store.set(hosters.share_key(h, who), '1' if on else '')
        if autopilot is not None:
            name = html.escape(user_label(who))
            await autopilot.notify.emit('money.shared', f'🤝 <b>{name}</b> ' + (f'открыл вам свой счёт {h.NAME}. Ноды в его группах можно ставить с его баланса: «Добавить ноды» → его группа.' if on
                                        else f'закрыл доступ к своему счёту {h.NAME}. Ноды продолжают работать.'), to=sorted(admins))
        return J({'ok': True, 'lux': lux_view(request), 'turtle': lux_view(request, 'tg')})

    @r.get('/api/users/hosters')
    async def users_hosters(_):
        """Кто из пользователей подключил своих хостеров: {rows: [{tg_id, label, h, name, shared, asked, balance, days, error, pid}]}.
        Баланс — только у тех, кто открыл доступ."""
        async def one(u, h):
            who = str(u['tg_id'])
            pids = [p['id'] for p in store.profiles() if svc.lux_who(store, p, admins) == who]
            out = {'tg_id': u['tg_id'], 'label': user_label(who), 'h': h.PRE.rstrip('-'), 'name': h.NAME, 'shared': lux_shared(who, h), 'pid': pids[0] if pids else None,
                   'asked': time.time() - float(store.get(f'luxask:{who}') or 0) < 86400, 'balance': '', 'days': None, 'error': ''}
            if out['shared'] and autopilot is not None:
                x = next(iter(await autopilot.lux_money(who, [h])), None) or {}
                out.update(balance=x.get('balance') or '', error=x.get('error') or '', days=(x.get('forecast') or {}).get('days'))
            return out
        us = [u for u in store.users() if not u.get('blocked')]
        return J({'rows': list(await asyncio.gather(*(one(u, h) for u in us for h in hosters.mine(store, str(u['tg_id'])))))})

    @r.post('/api/users/{tg}/hosters/ask')
    async def users_hosters_ask(request):
        """Попросить пользователя открыть счёт у хостеров. Не чаще раза в сутки."""
        u = user_or_404(request.match_info['tg'])
        who = str(u['tg_id'])
        hs = [h for h in hosters.mine(store, who) if not hosters.shared(store, who, h)]
        if not hs or autopilot is None:
            raise ApiError('Просить не о чем: хостеры не подключены или доступ уже открыт')
        if time.time() - float(store.get(f'luxask:{who}') or 0) < 86400:
            raise ApiError('Сегодня уже просили — подождите ответа')
        names = ' и '.join(h.NAME for h in hs)
        path = 'settings/' + ('turtle' if hs[0].PRE == 'tg-' else 'luxhost')
        link = autopilot.app_link(path)
        from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
        sent = await autopilot.notify.emit('money.shared', f'🤝 <b>Администратор просит доступ к вашему счёту {names}</b>\n'
                                           'Если разрешите, он сможет покупать и продлевать серверы для ваших групп с вашего баланса и управлять ими. О каждой трате бот вам напишет.\n\n'
                                           f'Решать вам. Включить и выключить доступ: «Настройки» → {names}.', to=[int(who)],
                                           markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='Открыть настройки', web_app=WebAppInfo(url=link))]]) if link else None)
        store.set(f'luxask:{who}', str(int(time.time())))
        return J({'ok': True, 'sent': bool(sent)})

    @r.post('/api/check/{h:luxhost|turtle}')
    async def check_lux(request):
        from . import luxhost as lx
        pre = 'tg-' if request.match_info['h'] == 'turtle' else 'lux-'
        try:
            c, _ = lux_client(lux_me(request), pre)
            bal, srv = await c.balance(), await c.servers()
            text = f'Подключено. Баланс: {bal["text"]}, серверов: {len(srv)}'
            if srv and autopilot is not None:  # какие ноды узнали — чтобы несовпадение было видно сразу
                autopilot.lux_forget()
                res = await asyncio.gather(*(asyncio.wait_for(autopilot.lux_rent(p), 20) for p in my_profiles(request) if svc.lux_who(store, p, admins) == lux_me(request)), return_exceptions=True)
                hit = {x['id']: x for r_ in res if not isinstance(r_, BaseException) for x in r_['servers'] if x['id'].startswith(pre)}
                rest = [v['ip'] or v['name'] or 'без IP' for v in map(lx.view, srv) if v['id'] not in hit]
                text += f'. С нодами: {len(hit)}'
                if rest:
                    text += '. Не совпали ни с одной нодой: ' + ', '.join(rest[:8]) + ('…' if len(rest) > 8 else '')
            return J({'ok': True, 'message': text})
        except lx.LuxError as e:
            return J({'ok': False, 'message': str(e)})

    @r.post('/api/check/cloudflare')
    async def check_cf(_):
        try:
            st = await asyncio.to_thread(lambda: engine.Cloudflare(store.get('cf_token')).verify())
            return J({'ok': st == 'active', 'message': 'Токен активен' if st == 'active' else f'Статус токена: {st}'})
        except engine.StepError as e:
            return J({'ok': False, 'message': str(e)})

    # ── профили ──
    def profile_view(p: dict, request=None) -> dict:
        out = {k: ('' if k in forms.SECRET_FIELDS else p.get(k, '')) for k in forms.PFIELDS}
        if request is not None:
            kind = group_kind(request, p)
            # пользователь в группе, которую завёл администратор, не меняет клиента bcloud и Cloudflare
            out.update({'kind': kind, 'locked': ['owner', 'cf_token'] if kind == 'shared' else (['owner'] if kind == 'mine' else []),
                        'can_delete': kind != 'shared',
                        'shared_cf': kind == 'shared' and not p.get('cf_token')})
        out.update({'id': p['id'], 'traffic_control': p.get('traffic_control', True), 'owner_label': p.get('owner_label', ''),
                    'script_id': p.get('script_id'), 'panel_profile_uuid': p.get('panel_profile_uuid', ''),
                    'panel_inbounds': p.get('panel_inbounds') or [],
                    'hints': {k: hint(str(p.get(k) or '')) for k in forms.SECRET_FIELDS}})
        return out

    @r.get('/api/fields')
    async def fields(_):
        return J({'profile': {k: {'label': lbl, 'help': h, 'secret': s} for k, (lbl, h, s, _) in forms.PFIELDS.items()},
                  'required': forms.REQUIRED})

    @r.get('/api/profiles/{pid}')
    async def get_profile(request):
        return J(profile_view(profile_or_404(request.match_info['pid'], request), request))

    @r.post('/api/profiles')
    async def create_profile(request):
        data = member_data(request, await body(request), None)
        prof = forms.clean_profile(data)
        if not is_admin(request):
            prof['owner'] = str(uid_of(request))
        await no_internal_panel(request, prof, None)
        prof = await with_script(await with_owner(prof), data)
        if not is_admin(request):
            prof['created_by'] = uid_of(request)
            if not prof.get('cf_token'):
                raise ApiError('Токен Cloudflare группы: укажите свой — домены нод создаются в вашем аккаунте Cloudflare')
        prof['id'] = store.save_profile(prof)
        return J({'id': prof['id'], 'check': await panel_check(prof)})

    @r.put('/api/profiles/{pid}')
    async def update_profile(request):
        cur = profile_or_404(request.match_info['pid'], request)
        data = member_data(request, await body(request), cur)
        prof = forms.clean_profile(data, cur)
        if not is_admin(request) and group_kind(request, cur) == 'mine':
            prof['owner'] = str(uid_of(request))
        await no_internal_panel(request, prof, cur)
        prof = await with_script(await with_owner(prof, cur), data)
        if cur.get('created_by'):
            prof['created_by'] = cur['created_by']
            if not prof.get('cf_token'):
                raise ApiError('Токен Cloudflare группы: у группы пользователя нужен свой токен')
        # Bobr Cloud мог отвечать долго: мониторинг, страж и автопилот группы за это время могли поменять — пишем только своё
        prof = {**(store.profile(cur['id']) or cur), **{k: v for k, v in prof.items() if k not in cur or cur[k] != v}, 'id': cur['id']}
        store.save_profile(prof)
        return J({'id': prof['id'], 'check': await panel_check(prof)})

    async def no_internal_panel(request, prof: dict, cur: dict | None) -> None:
        if is_admin(request) or cur and prof.get('panel_url') == cur.get('panel_url'):
            return
        if await asyncio.to_thread(svc.internal_host, prof.get('panel_url') or ''):
            raise ApiError('Адрес панели ведёт во внутреннюю сеть — укажите её публичный адрес')

    def member_data(request, data: dict, cur: dict | None) -> dict:
        """Что пользователь может менять в группе: клиент Bobr Cloud — всегда он сам (покупки только с его баланса);
        в группе, которую завёл администратор, — без клиента и токена Cloudflare."""
        if is_admin(request):
            return data
        data = {**data}
        data.pop('owner', None)  # клиента bcloud ставим сами после проверки формы
        if cur is not None and str(cur.get('created_by') or '') != str(uid_of(request)):
            data.pop('cf_token', None)
            # группа администратора: её токен панели на новый адрес не отправляем — новый адрес, новые ключи
            from urllib.parse import urlsplit

            def origin(u) -> tuple:
                p_ = urlsplit(str(u or '').strip())
                return p_.scheme.lower(), p_.netloc.lower()
            new_url = str(data.get('panel_url') or '').strip()
            if new_url and origin(new_url) != origin(cur.get('panel_url')):
                if not str(data.get('panel_token') or '').strip():
                    raise ApiError('Новый адрес панели — укажите и её API-токен: прежний токен на другой адрес не отправляем')
                if cur.get('panel_cookie') and not str(data.get('panel_cookie') or '').strip():
                    raise ApiError('Новый адрес панели — укажите и cookie-защиту новой панели (или «-», если её нет)')
        return data

    async def with_owner(prof: dict, cur: dict | None = None) -> dict:
        """Владелец группы в Bobr Cloud: по ID или @username находим клиента и запоминаем его ID и подпись."""
        owner = prof.get('owner') or ''
        if not owner:
            prof['owner_tg_id'], prof['owner_label'] = '', ''
            return prof
        if cur and owner == cur.get('owner') and cur.get('owner_tg_id'):
            return prof
        try:
            u = await bc_ui(store).resolve(owner)
        except BcloudError as e:
            raise ApiError(f'Клиент Bobr Cloud: {e}') from None
        if u.get('banned'):
            raise ApiError('Клиент Bobr Cloud заблокирован')
        prof['owner_tg_id'] = str(u['tg_id'])
        name = u.get('first_name') or ''
        prof['owner_label'] = (f'@{u["username"]}' if u.get('username') else name or str(u['tg_id']))
        return prof

    def pick_script(p: dict, b: dict) -> tuple[object, int | None]:
        """Установщик этой установки: (что передать в задачу, какой скрипт выйдет). 'group' — как в группе,
        None — встроенный, id — утверждённый скрипт; чужой скрипт группе — только со своим профилем в файле
        (профиль и inbound'ы панели задаются в настройках группы под её скрипт)."""
        sid = b.get('script_id', 'group')
        if sid == 'group':
            return 'group', p.get('script_id')
        if sid == 'xenc':  # «только XHTTP + VLESS Encryption» — встроенный, без установщика Nuvrion
            return 'xenc', None
        if sid == 'hy2':  # «только Hysteria2 + Salamander» — встроенный, без установщика Nuvrion
            return 'hy2', None
        if sid in (None, '', 0, 'builtin'):
            return None, None
        try:
            s = store.script(int(sid))
        except (TypeError, ValueError):
            s = None
        if not s or s.get('status') != 'approved' or not s.get('recipe'):
            raise ApiError('Скрипт установки: выберите утверждённый скрипт из «Моих скриптов»')
        mode = ((s['recipe'].get('profile') or {}).get('mode'))
        if s['id'] != p.get('script_id') and mode and mode != 'file':
            raise ApiError('Этот скрипт ставит ноду в профиль, заданный в настройках группы, — выберите его там')
        return s['id'], s['id']

    async def with_script(prof: dict, data: dict) -> dict:
        """Скрипт установки группы: встроенный Nuvrion (пусто) или утверждённый из «Моих скриптов»;
        для скриптов без своего профиля — профиль и inbound'ы панели."""
        if 'script_id' in data:
            sid = data.get('script_id')
            if sid in (None, '', 0):
                prof['script_id'] = None
            else:
                s = store.script(int(sid))
                if not s or s.get('status') != 'approved':
                    raise ApiError('Скрипт установки: выберите утверждённый скрипт из «Моих скриптов»')
                prof['script_id'] = s['id']
        if 'panel_profile_uuid' in data:
            prof['panel_profile_uuid'] = str(data.get('panel_profile_uuid') or '')
        if 'panel_inbounds' in data:
            inb = data.get('panel_inbounds') or []
            if not isinstance(inb, list) or not all(isinstance(x, str) for x in inb):
                raise ApiError('inbound: список UUID')
            prof['panel_inbounds'] = inb
        return prof

    @r.delete('/api/profiles/{pid}')
    async def delete_profile(request):
        p = profile_or_404(request.match_info['pid'], request)
        if group_kind(request, p) == 'shared':
            raise ApiError('Эту группу завёл администратор — удалить её может только он')
        if any(x['pid'] == p['id'] for x in store.relays()):
            raise ApiError('У группы есть входы через Россию — сначала уберите их на страницах нод')
        if any(j['profile_id'] == p['id'] for j in store.active_jobs()):
            raise ApiError('У группы есть задачи в работе — дождитесь их')
        store.delete_profile(p['id'])
        for x in store.upstreams(p['id']):  # подписки продавцов этой группы — без группы обновлять нечего
            store.delete_upstream(x['id'])
        if activity is not None:
            await asyncio.to_thread(activity.book.wipe, p['id'])
        store.set(f'tbhook:{p["id"]}', '')   # вебхук Torrent Blocker группы
        for k in ('look', 'ab', 'routing:orig', 'spare'):
            store.set(f'{k}:{p["id"]}', '')
        for key in store.mon_all(f'{p["id"]}:'):
            store.set_mon(key, None)
        if p.get('mon_sub') and monitor is not None:  # подписку группы — убрать с чекеров
            monitor.resync()
        return J({'ok': True})

    async def panel_check(p: dict) -> dict:
        try:
            info = await asyncio.to_thread(lambda: engine.Panel(p['panel_url'], p['panel_token'], p.get('panel_cookie', '')).check())
            return {'ok': True, 'message': f'Панель отвечает: {info}'}
        except engine.StepError as e:
            return {'ok': False, 'message': str(e)}
        except Exception as e:  # noqa: BLE001 — проверка не должна ронять сохранение
            return {'ok': False, 'message': f'{type(e).__name__}: {e}'}

    @r.post('/api/profiles/{pid}/check')
    async def check_profile(request):
        return J(await panel_check(profile_or_404(request.match_info['pid'], request)))

    @r.get('/api/profiles/{pid}/panel')
    async def panel_meta(request):
        """Сквады и Xray-шаблоны панели группы — для выбора при установке."""
        p = profile_or_404(request.match_info['pid'], request)
        try:
            snap, stale = await PC.snap(p, 'squads', 'templates', 'profiles', 'hosts', fresh=bool(request.query.get('fresh')))
            meta = await asyncio.to_thread(snap.meta)
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None
        default = [x for x in re.split(r'[\s,]+', p.get('squads') or '') if x]
        return J({**meta, 'default_squads': default, 'stale': stale})

    @r.post('/api/profiles/{pid}/balancer')
    async def panel_make_balancer(request):
        """Балансировщик из выбранных хостов: они становятся скрытыми с тегом, появляется хост-балансировщик."""
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        uuids = [str(x) for x in (b.get('hosts') or []) if x]
        if len(uuids) < 2:
            raise ApiError('Выберите хотя бы два хоста')
        lines: list[str] = []

        def run():
            with engine.PANEL_LOCK:
                return panel_of(p).make_balancer(uuids, str(b.get('tag') or ''), str(b.get('remark') or ''),
                                                 str(b.get('template') or '') or None, lines.append)
        try:
            res = await asyncio.to_thread(run)
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}' + (f'. Успело выполниться: {"; ".join(lines[-5:])}' if lines else '')) from None
        PC.drop(p['id'])
        msg = (f'Балансировщик {res["tag"]} создан' if res['created'] else f'Хосты добавлены в балансировщик {res["tag"]}') + \
            f': скрыто хостов {res["hidden"]} из {res["hosts"]}'
        return J({'ok': True, 'message': msg, 'log': lines, **res})

    @r.get('/api/profiles/{pid}/balancer/check')
    async def balancer_check(request):
        """Проверка балансировщиков по живой панели: что починит бот (советы) и что нужно сделать руками."""
        from . import advisor
        p = profile_or_404(request.match_info['pid'], request)

        def run():
            pl = panel_of(p)
            pl.call('GET', '/api/hosts')          # панель недоступна — сказать об этом, а не «всё в порядке»
            todo, notes = balancer_todo(p, pl)
            recs = [advisor.balancer_rec(todo, bool(sh.mode_of(p))), advisor.join_rec(join_todo(p, pl)[0]), advisor.fallback_rec(fallback_todo(p, pl))]
            return {'recs': advisor.sort_recs(recs), 'notes': notes[:20]}
        try:
            return J(await asyncio.to_thread(run))
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None

    @r.get('/api/profiles/{pid}/baltest')
    async def baltest_get(request):
        """Проба запасного пути: страны с балансировщиком и проба, которая идёт."""
        from . import baltest
        p = profile_or_404(request.match_info['pid'], request)
        try:
            return J(await asyncio.to_thread(baltest.view, store, p['id'], panel_of(p)))
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None

    @r.post('/api/profiles/{pid}/baltest')
    async def baltest_set(request):
        """{tag, key} — включить пробу для одного клиента; {off: 1} — убрать."""
        from . import baltest
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        key = str(b.get('key') or '')
        if not b.get('off') and not re.fullmatch(r'[\w-]{1,64}', key):
            raise ApiError('Выберите клиента')

        def run():
            with engine.PANEL_LOCK:
                pl, say = panel_of(p), logging.getLogger(__name__).info
                if b.get('off'):
                    baltest.stop(store, p['id'], pl, say)
                else:
                    baltest.start(store, p['id'], pl, str(b.get('tag') or '').upper(), key, say)
                return baltest.view(store, p['id'], pl)
        try:
            return J(await asyncio.to_thread(run))
        except engine.StepError as e:
            raise ApiError(f'Не получилось: {e}') from None
        finally:
            PC.drop(p['id'])

    def parse_extras(b: dict) -> dict:
        """{'psiphon': {region, domains}, 'warp': {domains}} из запроса; StepError — если что-то не так."""
        out = {}
        ps, wp = b.get('psiphon'), b.get('warp')
        if isinstance(ps, dict) and ps.get('enabled'):
            out['psiphon'] = {'region': engine.psiphon_regions(str(ps.get('region') or '')),
                              'domains': engine.psiphon_rules(ps.get('domains') or '')}
        if isinstance(wp, dict) and wp.get('enabled'):
            out['warp'] = {'domains': engine.warp_rules(wp.get('domains') or '')}
        xh = b.get('xhttp')
        if isinstance(xh, dict) and xh.get('enabled'):
            out['xhttp'] = {'port': engine.XHTTP_PORT, 'mode': engine.xhttp_mode(xh.get('mode')), 'enc': bool(xh.get('enc'))}
        hy = b.get('hy2')
        if isinstance(hy, dict) and hy.get('enabled'):
            out['hy2'] = {'port': engine.HY2_PORT, 'hop': bool(hy.get('hop'))}
        return out

    # ── ноды панели: дополнения на уже работающих нодах ──
    def panel_of(p: dict) -> engine.Panel:
        return engine.Panel(p['panel_url'], p['panel_token'], p.get('panel_cookie', ''))

    def bot_jobs_by_ip(pid: int) -> dict[str, dict]:
        return svc.bot_jobs_by_ip(store, pid)

    def no_foreign_bot_key(request, b: dict, p: dict | None, ip: str) -> None:
        """Пользователь не может направить ключ бота на чужой сервер: ключ лежит на нодах всех групп."""
        if is_admin(request) or str(b.get('key') or '') != 'bot':
            return
        if p is None or ip not in svc.bot_key_ips(store, p['id']):
            raise ApiError('Ключ бота подходит только для серверов, которые бот сам купил или поставил в ваших группах. Укажите пароль или свой ключ.')

    def ssh_bad(pid: int, uuid: str) -> bool:
        """Последний плановый заход бота на ноду сервер отверг: пароль или ключ не подошёл."""
        from .luxhost import BAD_LOGIN
        return bool(autopilot is not None and BAD_LOGIN.search(str(autopilot.get(f'ap:load:{pid}:{uuid}').get('error') or '')))

    def ssh_closed(pid: int, uuid: str) -> bool:
        """В последний плановый заход порт SSH не ответил."""
        from .sshaccess import NO_PORT
        return bool(autopilot is not None and NO_PORT.search(str(autopilot.get(f'ap:load:{pid}:{uuid}').get('error') or '')))

    def ssh_view(pid: int, uuid: str, ip: str, why: str = '') -> dict:
        from . import sshaccess
        saved = runner.ssh_of(pid, uuid)
        if saved:
            if saved.get('from') == 'bcloud':
                return {**sshaccess.view(saved), 'source': 'bcloud', 'summary': f'root, пароль из Bobr Cloud (сервер #{saved.get("server_id")})'}
            if saved.get('from') == 'luxhost':
                return {**sshaccess.view(saved), 'source': 'luxhost', 'hoster': saved.get('hoster') or 'LuxHost',
                        'summary': f'{saved.get("user")}, пароль из {saved.get("hoster") or "LuxHost"}'}
            return {**sshaccess.view(saved), 'source': 'saved', 'summary': sshaccess.describe(saved)}
        if bot_jobs_by_ip(pid).get(ip):  # нода куплена ботом: root-пароль известен из задачи покупки
            return {**sshaccess.view({'user': 'root', 'password': 'x'}), 'source': 'bot', 'summary': 'root, пароль из покупки'}
        old = svc.ssh_from_history(store, pid, ip)
        if old:
            return {**sshaccess.view(old), 'source': 'history', 'summary': sshaccess.describe(old) + ' — с тех пор, когда сервер был мостом или нодой бота'}
        return {**sshaccess.view({}), 'source': '', 'summary': 'не указан', 'why': why}

    def node_ssh(pid: int, uuid: str, ip: str) -> dict:
        return svc.node_ssh(store, runner, pid, uuid, ip)

    bc_srv_cache: dict[int, tuple[float, list]] = {}  # аккаунт Bobr Cloud → его серверы (на минуту)
    bc_ssh_seen: dict[tuple, tuple[float, str]] = {}  # (группа, нода) → (когда искали, почему не нашли)

    async def ssh_auto(p: dict, n: dict, ip: str = '', force: bool = False) -> tuple[dict, str]:
        """Доступ к ноде; нет его — пароль root её сервера из Bobr Cloud (сохраняется у ноды).
        Сервер ищем по номеру в Bobr Cloud (он не меняется при смене IP), затем по IP.
        (доступ, почему не нашёлся) — причину показываем на странице ноды."""
        ssh = node_ssh(p['id'], n['uuid'], n['address'])
        if ssh:
            return ssh, ''
        try:  # сервер в LuxHost или TurtleGuard: пароль — оттуда
            from . import luxhost as lx
            x = await asyncio.wait_for(lux_row(p, ip or (n['address'] if engine.is_ip(n['address']) else await asyncio.to_thread(resolve, n['address']))), 10)
            if x:
                c, raw = lux_client(svc.lux_who(store, p, admins), x['id'])
                a = lx.access(await c.server(raw))
                ssh = {'user': a['user'], 'port': a['port'], 'password': a['password'], 'key': '', 'from': 'luxhost', 'hoster': c.NAME}
                store.set(f'node_ssh:{p["id"]}:{n["uuid"]}', json.dumps(ssh))
                return ssh, ''
        except (asyncio.TimeoutError, lx.LuxError):
            pass
        if not (store.get('bcloud_url') and store.get('bcloud_token')):
            return {}, 'Bobr Cloud не подключён — доступ взять неоткуда'
        key = (p['id'], n['uuid'])
        seen = bc_ssh_seen.get(key)
        if seen and not force and time.time() - seen[0] < 300:
            return {}, seen[1]
        bd = bot_jobs_by_ip(p['id']).get(n['address']) or {}
        if not ip:
            ip = bd.get('ip') or (n['address'] if engine.is_ip(n['address']) else await asyncio.to_thread(resolve, n['address']))
        ids = await asyncio.to_thread(svc.node_server_ids, store, p['id'], n['uuid'], {n['address'], ip})
        accounts = [bd.get('buyer'), buyer_of(store, p)]
        if not svc.tenant_group(store, p, admins) and store.get('bcloud_tg_id'):
            accounts.append(int(store.get('bcloud_tg_id')))   # группа администратора: и его общий аккаунт
        tried, errs = 0, []
        for acc in dict.fromkeys(int(a) for a in accounts if a):
            try:
                c = bc_srv_cache.get(acc)
                if c and time.time() - c[0] < 60:
                    srvs = c[1]
                else:
                    srvs = await asyncio.wait_for(bcloud_from(store, acc).servers(), 10)
                    bc_srv_cache[acc] = (time.time(), srvs)
            except Exception as e:  # noqa: BLE001 — Bobr Cloud не ответил: страница ноды всё равно открывается
                errs.append(f'аккаунт {acc}: {e or "не ответил"}')
                continue
            tried += len(srvs)
            srv = next((x for i in ids for x in srvs if int(x['id']) == i), None) or \
                (next((x for x in srvs if x.get('ip') == ip), None) if ip else None)
            if srv and srv.get('root_password'):
                ssh = {'user': 'root', 'port': 22, 'password': srv['root_password'], 'key': '', 'from': 'bcloud',
                       'server_id': int(srv['id'])}
                store.set(f'node_ssh:{p["id"]}:{n["uuid"]}', json.dumps(ssh))
                store.set(f'node_srv:{p["id"]}:{n["uuid"]}', str(int(srv['id'])))
                bc_ssh_seen.pop(key, None)
                logging.getLogger(__name__).info('ssh for %s taken from Bobr Cloud server #%s', n['name'], srv['id'])
                return ssh, ''
            if srv:
                errs.append(f'сервер #{srv["id"]} есть, но Bobr Cloud не отдал его пароль')
        if errs:
            why = '; '.join(errs)
        elif ids:
            why = f'серверов #{", #".join(map(str, ids))} больше нет в Bobr Cloud' + (f', сервера с IP {ip} тоже' if ip else '')
        else:
            why = (f'в Bobr Cloud нет сервера с IP {ip} (просмотрено {tried}), а номер сервера бот не знает — ноду ставили не через бота'
                   if ip else f'не узнал IP ноды ({n["address"]} не резолвится)')
        bc_ssh_seen[key] = (time.time(), why)
        return {}, why

    if autopilot is not None:
        autopilot.find_ssh = ssh_auto

    async def cached(p: dict, *what: str, stale_ok: bool = True) -> tuple[list, bool]:
        """Данные панели из кэша (см. pcache): [данные по каждому what], устарело ли хоть что-то."""
        try:
            res = await asyncio.gather(*(PC.get(p, w, stale_ok) for w in what))
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None
        return [d for d, _ in res], any(st for _, st in res)

    @r.get('/api/profiles/{pid}/nodes')
    async def panel_nodes(request):
        """Список нод группы — из кэша, если он свежий; устаревший тоже отдаём сразу (stale: true), а свежий
        тем временем уже запрошен — веб-апп перезапросит с fresh=1. Повторные открытия не ходят в панель."""
        p = profile_or_404(request.match_info['pid'], request)
        res = await panel_nodes_load(p, stale_ok=not request.query.get('fresh'))
        PC.warm(p)      # шаблоны, профили, сквады — заранее: «Роутинг», «Перенос» и установка откроются сразу
        return J(res)

    async def panel_nodes_load(p: dict, stale_ok: bool = True) -> dict:
        ((nodes, profiles), stale), versions = await asyncio.gather(
            cached(p, 'nodes', 'profiles', stale_ok=stale_ok), node_versions(p))
        profiles = {x['uuid']: x for x in profiles['configProfiles']}
        bot = bot_jobs_by_ip(p['id'])
        busy = {j['data'].get('node_uuid'): j['id'] for j in store.active_jobs() if j['profile_id'] == p['id']}
        # мосты: нода выхода (node_uuid) ↔ нода входа в панели (made.node) — показываем рядом и с общей историей
        entry_of, entries = {}, {}
        for x in store.relays():
            ent = (x.get('made') or {}).get('node') if x['pid'] == p['id'] else None
            if ent and x.get('node_uuid'):
                entry_of[ent] = x['node_uuid']
                entries.setdefault(x['node_uuid'], []).append(ent)
        out = []
        for n in nodes:
            pr = profiles.get((n.get('configProfile') or {}).get('activeConfigProfileUuid')) or {}
            out.append({'version': up.node_version(n), 'xray': up.xray_version(n),
                        'load': autopilot.load_of(p['id'], n['uuid']) if autopilot else {},
                        'has_ssh': bool(runner.ssh_of(p['id'], n['uuid']) or n['address'] in bot), 'busy': n['uuid'] in busy, 'busy_job': busy.get(n['uuid']),
                        'rebooting': bool(autopilot and n['uuid'] in autopilot.osup.reboots),
                        'uuid': n['uuid'], 'name': n['name'], 'address': n['address'], 'connected': bool(n.get('isConnected')),
                        'disabled': bool(n.get('isDisabled')), 'country': n.get('countryCode') or '',
                        'online': n.get('usersOnline'),
                        'profile': pr.get('name', ''), 'features': sorted(engine.features_of(pr.get('config'))),
                        'bot': n['address'] in bot, 'domain': (bot.get(n['address']) or {}).get('domain', ''),
                        'bridge_exit': entry_of.get(n['uuid']), 'bridge_entries': entries.get(n['uuid'], [])})
        from . import online
        return {'nodes': out, 'bot_key': runner.bot_key()[1], 'versions': versions, 'stale': stale,
                'usual': online.brief(autopilot.get(f'ap:gonl:{p["id"]}'), p) if autopilot else None}

    async def node_versions(p: dict) -> dict:
        """Версия панели и последняя подходящая к ней версия ноды (Docker Hub) — цель обновления по умолчанию."""
        tags, pv = await asyncio.gather(asyncio.to_thread(up.hub_tags),
                                        asyncio.to_thread(lambda: up.panel_version(panel_of(p))))
        return {'panel': pv, 'latest': tags[0] if tags else '', 'target': up.pick_target(tags, pv)}

    _xmap_task: list = []

    @r.get('/api/profiles/{pid}/panel-release')
    async def panel_release(request):
        """Версия панели группы и последняя вышедшая; ?report=1 — разбор: что изменится с этой версии, совместимость
        с ботом и сторонними интеграциями по API, обновлять ли ноды."""
        from . import panelwatch as pw
        p = profile_or_404(request.match_info['pid'], request)
        try:
            cur = await asyncio.to_thread(up.panel_version, panel_of(p))
        except engine.StepError:
            cur = ''
        out = {'current': cur, 'latest': '', 'behind': False}
        try:
            rels = await asyncio.to_thread(pw.releases)
        except Exception:  # noqa: BLE001 — GitHub недоступен: покажем только текущую версию
            return J({**out, 'error': 'GitHub не ответил — новые версии проверю позже'})
        if rels:
            out.update(latest=rels[0]['tag'], url=rels[0]['url'],
                       behind=bool(pw.semver(cur) and pw.semver(rels[0]['tag']) > pw.semver(cur)))
        if out['behind'] and request.query.get('report'):
            got = await pw.report(store, rels, cur, [cur])
            if got:
                out.update(rel=got[0], report=got[1])
        return J(out)

    @r.get('/api/xray/versions')
    async def xray_versions(request):
        """Релизы Xray-core (GitHub XTLS) для выбора своей версии на ноде, с версиями ноды, в которые каждый вшит,
        и рекомендацией: Xray из версии ноды, подходящей к панели группы (pid)."""
        nmap = up.node_xray_cached()
        if nmap is None and (not _xmap_task or _xmap_task[0].done()):
            # первый раз — 40 Dockerfile с GitHub, ~15 с: считаем в фоне (и когда API GitHub лежит), страница спросит ещё раз
            _xmap_task[:] = [asyncio.get_running_loop().create_task(asyncio.to_thread(up.node_xray_map))]
        try:
            rel = await asyncio.to_thread(up.xray_releases)
        except (OSError, ValueError) as e:
            if not nmap:
                raise ApiError(f'GitHub не ответил: {e}') from None
            # API GitHub недоступен — хотя бы версии, вшитые в ноды (из их Dockerfile)
            rel = [{'tag': x, 'pre': False, 'date': ''} for x in sorted(set(nmap.values()), key=lambda v: up.semver(v.lstrip('v')) or (0, 0, 0), reverse=True)]
        nmap = nmap or {}
        by_x: dict[str, list[str]] = {}
        for tag, x in sorted(nmap.items(), key=lambda kv: up.semver(kv[0]) or (0, 0, 0), reverse=True):
            by_x.setdefault(x, []).append(tag)
        out = {'releases': [{**x, 'nodes': by_x.get(x['tag'], [])} for x in rel], 'mapping': bool(nmap)}
        if nmap and str(request.query.get('pid') or '').isdigit():
            p = profile_or_404(request.query['pid'], request)
            try:
                v = await node_versions(p)
            except engine.StepError:
                v = {}
            out.update(panel=v.get('panel', ''), node_target=v.get('target', ''), recommended=nmap.get(v.get('target', ''), ''))
        return J(out)

    @r.get('/api/profiles/{pid}/online')
    async def group_online(request):
        """Онлайн группы: сейчас, обычно в этот день и час, графики, средний по дням недели."""
        from . import online
        p = profile_or_404(request.match_info['pid'], request)
        try:
            (nodes,), _ = await cached(p, 'nodes')
        except ApiError:      # панель молчит — остальное из своей истории
            nodes = []
        return J(online.view(pilot().get(f'ap:gonl:{p["id"]}'), p, None, nodes, pilot().get(f'ap:onl:{p["id"]}')))

    @r.get('/api/profiles/{pid}/nodes/{uuid}/load')
    async def node_load(request):
        """Динамика и разбор нагрузки ноды: сутки, неделя, когда упирается и при каком онлайне. ?tz= — минуты от UTC."""
        p, uuid = profile_or_404(request.match_info['pid'], request), request.match_info['uuid']
        try:
            tz = max(-14 * 60, min(14 * 60, int(request.query.get('tz') or 0)))
        except ValueError:
            tz = 0
        from . import memcause
        from .autopilot import auto_cfg
        ap_ = pilot()
        res = {**ap_.load_report(p['id'], uuid, tz), 'mem_restart': auto_cfg(p)['mem_restart']}
        rows = []
        try:
            (nodes, profiles), _ = await cached(p, 'nodes', 'profiles')
        except ApiError:
            nodes, profiles = [], {'configProfiles': []}
        cfgs = {x['uuid']: x for x in profiles['configProfiles']}
        for n in nodes:
            if n.get('isDisabled') or not n.get('isConnected'):
                continue
            pr, on = cfgs.get((n.get('configProfile') or {}).get('activeConfigProfileUuid')) or {}, set(engine.active_inbounds(n))
            ld = ap_.load_of(p['id'], n['uuid'])
            x = (ld.get('parts') or {}).get('xray')
            rows.append({'name': n['name'], 'me': n['uuid'] == uuid, 'online': n.get('usersOnline'), 'up': ld.get('xray_up'), 'xray': bool(x), 'mem': ld.get('mem'), 'total': ld.get('mem_total'),
                         'proto': memcause.protocols(pr.get('config'), {i.get('tag') for i in pr.get('inbounds') or [] if i.get('uuid') in on}),
                         'used': x or (ld['mem_total'] * ld['mem'] / 100 if ld.get('mem_total') and ld.get('mem') is not None else None)})
        res['others'] = memcause.compare(rows)
        return J(res)

    @r.post('/api/profiles/{pid}/nodes/{uuid}/restart')
    async def node_restart(request):
        """{what: xray | server} — перезапустить Xray через панель (секунды) или перезагрузить сервер (1–2 минуты)."""
        p, what = profile_or_404(request.match_info['pid'], request), (await body(request)).get('what')
        if what not in ('xray', 'server'):
            raise ApiError('Что перезапустить: Xray или сервер')
        n = await asyncio.to_thread(node_of, p, request.match_info['uuid'])
        ou = pilot().osup
        if what == 'xray':
            if n.get('isDisabled'):
                raise ApiError('Нода выключена в панели — перезапускать нечего')
            if ou.busy(p['id'], n['uuid']):
                raise ApiError('По ноде уже идёт задача — дождитесь её')
            try:
                await asyncio.to_thread(panel_of(p).call, 'POST', f'/api/nodes/{n["uuid"]}/actions/restart', {'forceRestart': True})
            except engine.StepError as e:
                raise ApiError(f'Не получилось: {e}') from None
            PC.drop(p['id'])
            return J({'ok': True, 'message': 'Xray перезапускается, клиенты вернутся за несколько секунд'})
        bd = bot_jobs_by_ip(p['id']).get(n['address']) or {}
        ip = bd.get('ip') or (n['address'] if engine.is_ip(n['address']) else await asyncio.to_thread(resolve, n['address']))
        ssh, _ = await ssh_auto(p, n, ip or '')
        power = None
        try:
            row = await lux_row(p, ip) if lux_mine(request, p) else None
            row = row if row and lux_mine(request, p, row['id']) else None
        except Exception:  # noqa: BLE001 — хостер не ответил: остаётся SSH
            row = None
        if row:
            async def power():
                await lux_do(request, row['id'], lambda c, i: c.power(i, 'restart'))
                pilot().put(f'ap:luxfix:{hosters.split(row["id"])[1]}', {'at': time.time()})     # автоматика второй раз не дёргает
        try:
            await ou.reboot_now(p, {'uuid': n['uuid'], 'name': n.get('name') or n['address'], 'ip': ip or n['address'], 'ssh': ssh}, power)
        except ValueError as e:
            raise ApiError(str(e)) from None
        PC.drop(p['id'])
        return J({'ok': True, 'message': 'Сервер перезагружается, обычно 1–2 минуты. Напишу в Telegram, когда нода вернётся'})

    @r.post('/api/profiles/{pid}/nodes/{uuid}/xray')
    async def node_xray(request):
        """Своя версия Xray на ноде ({version: v26.10.31 | image}) — задача с проверкой и откатом."""
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        try:
            ver = up.check_xray(b.get('version'))
        except ValueError as e:
            raise ApiError(str(e)) from None
        n = await asyncio.to_thread(node_of, p, request.match_info['uuid'])
        if any(j['data'].get('node_uuid') == n['uuid'] for j in store.active_jobs() if j['profile_id'] == p['id']):
            raise ApiError('По ноде уже идёт задача — дождитесь её')
        tag = 'latest'
        if b.get('node'):   # заодно и сама нода — до версии, подходящей панели
            try:
                tag = (await node_versions(p))['target']
            except engine.StepError as e:
                raise ApiError(f'Не узнал версию ноды: {e}') from None
        try:
            return J({'id': await svc.start_upgrade(store, runner, p, n, tag, uid_of(request), xray=ver, with_node=bool(b.get('node')))})
        except ValueError as e:
            raise ApiError(str(e)) from None

    @r.post('/api/profiles/{pid}/nodes/upgrade')
    async def nodes_upgrade(request):
        """Обновить ноды (выбранные или все) до версии tag: задача на каждую, с проверкой и откатом."""
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        try:
            tag = up.check_tag(b.get('tag') or 'latest')
        except ValueError as e:
            raise ApiError(str(e)) from None
        try:
            nodes = await asyncio.to_thread(lambda: panel_of(p).call('GET', '/api/nodes'))
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None
        want = None if b.get('all') else {u for u in (b.get('uuids') or []) if isinstance(u, str)}
        if want is not None and not want:
            raise ApiError('Выберите ноды')
        busy = {j['data'].get('node_uuid') for j in store.active_jobs() if j['profile_id'] == p['id']}
        ids, skipped = [], []
        for n in nodes:
            if want is not None and n['uuid'] not in want:
                continue
            if n.get('isDisabled'):
                skipped.append({'name': n['name'], 'why': 'выключена в панели'})
                continue
            if n['uuid'] in busy:
                skipped.append({'name': n['name'], 'why': 'по ноде уже идёт задача'})
                continue
            try:
                ids.append(await svc.start_upgrade(store, runner, p, n, tag, uid_of(request)))
            except ValueError as e:
                skipped.append({'name': n['name'], 'why': str(e)})
        return J({'ids': ids, 'skipped': skipped})

    @r.get('/api/profiles/{pid}/nodes/{uuid}')
    async def panel_node(request):
        p = profile_or_404(request.match_info['pid'], request)
        uuid = request.match_info['uuid']

        pl = panel_of(p)
        # ноды, профили и хосты — из кэша (одновременно, если надо идти в панель)
        (nodes, profiles, all_hosts), stale = await cached(p, 'nodes', 'profiles', 'hosts',
                                                           stale_ok=not request.query.get('fresh'))
        n = next((x for x in nodes if x['uuid'] == uuid), None)
        if not n and stale:  # нода могла появиться недавно — кэш старый, смотрим в панели
            (nodes, profiles, all_hosts), stale = await cached(p, 'nodes', 'profiles', 'hosts', stale_ok=False)
            n = next((x for x in nodes if x['uuid'] == uuid), None)
        if not n:
            raise ApiError('Ноды нет в панели', 404)
        pr = next((x for x in profiles['configProfiles']
                   if x['uuid'] == (n.get('configProfile') or {}).get('activeConfigProfileUuid')), {}) or {}
        bd = bot_jobs_by_ip(p['id']).get(n['address']) or {}

        def own_hosts():
            ip = bd.get('ip') or (n['address'] if engine.is_ip(n['address']) else resolve(n['address']))
            dom = bd.get('domain') or ('' if engine.is_ip(n['address']) else n['address'])
            ips = ({ip} if ip else set()) | set(store.entry_ips(p['id'], uuid))
            return pl.node_hosts(n, {dom} if dom else set(), ips, all_hosts), ip, dom

        async def bcloud_info():
            if not bd.get('server_id'):
                return None
            bc = {'server_id': bd['server_id'], 'price_kop': None}
            try:  # цена смены IP — подсказка, страницу дольше 5 с не держим
                srv = await asyncio.wait_for(bc_ui(store, bd.get('buyer') or buyer_of(store, p)).server(int(bd['server_id'])), 5)
                bc['price_kop'] = srv.get('change_ip_price_kop')
            except BcloudError as e:
                bc['error'] = str(e)
            except asyncio.TimeoutError:
                pass
            return bc

        ip0 = bd.get('ip') or (n['address'] if engine.is_ip(n['address']) else '')
        try:  # хосты ноды (DNS), Bobr Cloud и сеть ноды (RIPEstat) — одновременно
            (hosts, ip, dom), bc, net, (_, ssh_why) = await asyncio.gather(asyncio.to_thread(own_hosts), bcloud_info(),
                                                                            node_net(p['id'], n['address'], ip0),
                                                                            ssh_auto(p, n, ip0, bool(request.query.get('fresh'))))
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None
        return J({'uuid': n['uuid'], 'name': n['name'], 'address': n['address'], 'connected': bool(n.get('isConnected')),
                  'profile': pr.get('name', ''), 'features': sorted(engine.features_of(pr.get('config'))),
                  'xhttp_mode': engine.xhttp_mode_now(pr, hosts, dom),
                  'inbound_port': next((i.get('port') for i in pr.get('inbounds', [])
                                        if i['uuid'] in engine.active_inbounds(n)), None),
                  'country': n.get('countryCode') or '', 'online': n.get('usersOnline'),
                  'hosts': [{'uuid': h['uuid'], 'remark': h.get('remark', ''), 'address': h.get('address', ''),
                             'port': h.get('port'), 'final_mask': bool(h.get('finalMask')), 'hidden': bool(h.get('isHidden')),
                             'tags': h.get('tags') or []}
                            for h in hosts],
                  'entries': store.entry_ips(p['id'], uuid),
                  'ip': ip, 'domain': dom, 'address_is_ip': engine.is_ip(n['address']), 'bcloud': bc,
                  'ssh': {**ssh_view(p['id'], uuid, n['address'], ssh_why), 'bad': ssh_bad(p['id'], uuid), 'closed': ssh_closed(p['id'], uuid)}, 'bot_key': runner.bot_key()[1],
                  'relays': [relay_view(x) for x in store.relays() if x['pid'] == p['id'] and x['node_uuid'] == uuid],
                  'version': up.node_version(n), 'xray': up.xray_version(n),
                  'relay_port': rl.target_port_of(hosts),
                  'load': autopilot.load_of(p['id'], uuid, hist=True) if autopilot else {},
                  'load_on': load_watched(p), 'disabled': bool(n.get('isDisabled')),
                  'busy': any(j['data'].get('node_uuid') == uuid for j in store.active_jobs() if j['profile_id'] == p['id']),
                  'net': net if ip0 or not ip else await node_net(p['id'], n['address'], ip),
                  'stale': stale})

    def squad_hosts(p: dict, pl, uuid: str) -> list[dict]:
        n = next((x for x in pl.call('GET', '/api/nodes') if x['uuid'] == uuid), None)
        if not n:
            raise ApiError('Ноды нет в панели', 404)
        bd = bot_jobs_by_ip(p['id']).get(n['address']) or {}
        by_ip = engine.is_ip(n['address'])
        ips = {bd.get('ip') or (n['address'] if by_ip else resolve(n['address']))} | set(store.entry_ips(p['id'], uuid))
        return pl.node_hosts(n, {bd.get('domain') or ('' if by_ip else n['address'])} - {''}, ips - {'', None})

    @r.get('/api/profiles/{pid}/nodes/{uuid}/squads')
    async def node_squads(request):
        """Какие сквады видят ноду."""
        p, uuid = profile_or_404(request.match_info['pid'], request), request.match_info['uuid']

        def run():
            pl = panel_of(p)
            return squadview.view(pl, squad_hosts(p, pl, uuid))
        try:
            return J(await asyncio.to_thread(run))
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None

    @r.post('/api/profiles/{pid}/nodes/{uuid}/squads')
    async def node_squads_set(request):
        """{squads: [uuid]} — ноду видят ровно эти сквады."""
        p, uuid = profile_or_404(request.match_info['pid'], request), request.match_info['uuid']
        want = [str(x)[:64] for x in (await body(request)).get('squads') or []][:500]
        if any(j['data'].get('node_uuid') == uuid for j in store.active_jobs() if j['profile_id'] == p['id']):
            raise ApiError('По ноде уже идёт задача — дождитесь её')

        def run():
            with engine.PANEL_LOCK:
                pl = panel_of(p)
                mine = squad_hosts(p, pl, uuid)
                res = squadview.choose(pl, mine, want, lambda t: None)
                return {**squadview.view(pl, squad_hosts(p, pl, uuid)), **res}
        try:
            return J(await asyncio.to_thread(run))
        except engine.StepError as e:
            raise ApiError(f'Не получилось: {e}') from None
        finally:
            PC.drop(p['id'])

    async def node_net(pid: int, addr: str, ip: str) -> dict:
        """Сеть ноды: ASN и владелец (RIPEstat, кэш на 30 дней), /24, хостер (подписан вручную) и последняя проверка соседей."""
        from . import banlab
        info = None
        if ip:  # RIPEstat отвечает не мгновенно: страницу не держим, ответ всё равно ляжет в кэш
            try:
                info = await asyncio.wait_for(asyncio.to_thread(banlab.cached_info, store, ip), 2)
            except asyncio.TimeoutError:
                info = None
        return {**{k: (info or {}).get(k, '') for k in ('asn', 'holder', 'prefix')}, 'net24': banlab.net24(ip or ''),
                'hoster': store.get(f'hoster:{pid}:{addr}'), 'hoster_url': store.get(f'hosterurl:{pid}:{addr}') or '', 'neigh': neigh_view(pid, addr, json.loads(store.get(f'neigh:{ip}') or 'null')) if ip else None}

    def neigh_view(pid: int, addr: str, v: dict | None) -> dict | None:
        """Проверка соседей говорит о блокировке ноды, только если нода закрыта из России сейчас и проверяли уже во время этой
        блокировки. Иначе (нода работает, лежал сам сервер) это просто сведения о подсети: hit = False."""
        if not v:
            return None
        from .monitor import TROUBLE
        st = store.mon_all(f'{pid}:').get(f'{pid}:{addr}') or {}
        hit = st.get('status') in TROUBLE and st.get('cause') != 'down' and v.get('ts', 0) >= float(st.get('since') or 0) - 3600
        return {**v, 'hit': hit}

    def node_of(p: dict, uuid: str) -> dict:
        n = next((x for x in PC.peek(p, 'nodes') or [] if x['uuid'] == uuid), None)
        if not n:
            n = next((x for x in panel_of(p).call('GET', '/api/nodes') if x['uuid'] == uuid), None)
        if not n:
            raise ApiError('Ноды нет в панели', 404)
        return n

    @r.post('/api/profiles/{pid}/nodes/{uuid}/hoster')
    async def panel_node_hoster(request):
        """Подпись хостера ноды для статистики блокировок (пусто — по владельцу сети)."""
        p = profile_or_404(request.match_info['pid'], request)
        n = await asyncio.to_thread(node_of, p, request.match_info['uuid'])
        b = await body(request)
        out = {}
        if 'hoster' in b:
            out['hoster'] = re.sub(r'\s+', ' ', str(b.get('hoster') or '')).strip()[:60]
            store.set(f'hoster:{p["id"]}:{n["address"]}', out['hoster'])
        if 'url' in b:  # кабинет хостера: оттуда переустанавливают систему сервера (нода не из Bobr Cloud)
            out['url'] = hoster_url(b.get('url'))
            store.set(f'hosterurl:{p["id"]}:{n["address"]}', out['url'])
        return J(out)

    def hoster_url(v) -> str:
        v = str(v or '').strip()
        if not v:
            return ''
        if not re.match(r'^https?://', v):
            v = 'https://' + v
        from urllib.parse import urlsplit
        u = urlsplit(v)
        if u.scheme != 'https' or not u.hostname or '.' not in u.hostname or len(v) > 300:
            raise ApiError('Ссылка на кабинет хостера: адрес сайта, например https://my.aeza.net')
        return v

    def decoy_target(request, p, uuid):
        """(узел панели, Remote, домен, ip) для работы с приманкой ноды по SSH."""
        from . import sshaccess
        n = node_of(p, uuid)
        bd = bot_jobs_by_ip(p['id']).get(n['address']) or {}
        dom = bd.get('domain') or ('' if engine.is_ip(n['address']) else n['address'])
        ip = bd.get('ip') or (n['address'] if engine.is_ip(n['address']) else resolve(n['address']))
        ssh = node_ssh(p['id'], uuid, n['address'])
        if not ssh:
            why = (bc_ssh_seen.get((p['id'], uuid)) or (0, ''))[1]
            raise ApiError('Нужен доступ по SSH к ноде — укажите его ниже на этой странице' + (f' (из Bobr Cloud не взял: {why})' if why else ''))
        if not dom:
            raise ApiError('У ноды нет домена — без него нет сертификата и страницы. Поставьте ноду заново с доменом: кнопка «Поставить заново» в этом разделе')
        if not ip:
            raise ApiError('Не знаю IP ноды')
        rr = engine.Remote({'ip': ip, **sshaccess.to_node(ssh, runner.bot_key()[0]), 'known_hosts': runner.known_hosts()}, None)
        return n, rr, dom, ip

    async def mask_of_node(p, uuid) -> dict | None:
        """Нода установщика «XHTTP + VLESS Encryption»: под какой сайт она спрятана (из профиля панели); None — другая."""
        from . import xenc
        try:
            (nodes, profiles), _ = await cached(p, 'nodes', 'profiles')
        except ApiError:
            return None
        cp = ((next((n for n in nodes if n['uuid'] == uuid), None) or {}).get('configProfile') or {}).get('activeConfigProfileUuid')
        return xenc.mask_now(next((x for x in profiles['configProfiles'] if x['uuid'] == cp), None)) if cp else None

    def decoy_save(pid, uuid, info):
        """Что стоит на ноде — для страницы ноды и советника."""
        old = decoy_info(pid, uuid) or {}
        if old.get('why') and old.get('donor') == info.get('donor') and not info.get('why'):   # «Проверить» причину выбора не знает
            info = {**info, 'why': old['why']}
        info = {**info, 'ts': int(time.time())}
        store.set(f'decoyinfo:{pid}:{uuid}', json.dumps(info, ensure_ascii=False))
        if info.get('mode') in ('masq', 'static'):
            store.set(f'decoy:{pid}:{uuid}', 'have')
        elif info.get('mode') == 'installer':
            store.set(f'decoy:{pid}:{uuid}', 'none')
        advice_cache.pop(pid, None)

    def decoy_info(pid, uuid):
        try:
            return json.loads(store.get(f'decoyinfo:{pid}:{uuid}') or 'null')
        except ValueError:
            return None

    # ── отдельный IP для выхода ноды ──
    exit_ip_busy: set = set()

    async def exit_ip_run(request, fn):
        """SSH к ноде и fn(remote, main_ip, занятые входами адреса) → состояние; сохраняем для страницы ноды."""
        p = profile_or_404(request.match_info['pid'], request)
        uuid = request.match_info['uuid']
        key = (p['id'], uuid)
        if key in exit_ip_busy:
            raise ApiError('Уже настраиваю выход этой ноды — подождите', 409)
        if any(j['data'].get('node_uuid') == uuid for j in store.active_jobs() if j['profile_id'] == p['id']):
            raise ApiError('По ноде идёт задача — дождитесь её окончания')
        exit_ip_busy.add(key)
        try:
            n = await asyncio.to_thread(node_of, p, uuid)
            await ssh_auto(p, n)

            def work():
                from . import sshaccess
                a = n['address']
                bd = svc.bot_jobs_by_ip(store, p['id']).get(a) or {}
                ip = bd.get('ip') or (a if engine.is_ip(a) else resolve(a))
                ssh = node_ssh(p['id'], uuid, a)
                if not ssh:
                    raise ApiError('Нужен доступ по SSH к ноде — укажите его на этой странице')
                if not ip:
                    raise ApiError('Не знаю IP ноды')
                hosts = {h.get('address') for h in panel_of(p).call('GET', '/api/hosts')}
                used = set(store.entry_ips(p['id'], uuid)) | {h for h in hosts if h and engine.is_ip(h)}
                rr = engine.Remote({'ip': ip, **sshaccess.to_node(ssh, runner.bot_key()[0]), 'known_hosts': runner.known_hosts()}, None)
                return fn(rr, ip, used)
            try:
                info = await asyncio.wait_for(asyncio.to_thread(work), 420)
            except engine.StepError as e:
                raise ApiError(str(e)) from None
            except (asyncio.TimeoutError, OSError):
                raise ApiError('Нода не ответила по SSH') from None
        finally:
            exit_ip_busy.discard(key)
        store.set(f'exitip:{p["id"]}:{uuid}', json.dumps({**info, 'at': int(time.time())}))
        return info

    @r.get('/api/profiles/{pid}/nodes/{uuid}/exit-ip')
    async def node_exit_ip(request):
        """Какой IP видят сайты: последнее известное, {?check=1} — спросить ноду."""
        from . import exitip
        p = profile_or_404(request.match_info['pid'], request)
        if request.query.get('check'):
            return J({'info': await exit_ip_run(request, lambda rr, _ip, _used: exitip.status(rr))})
        try:
            return J({'info': json.loads(store.get(f'exitip:{p["id"]}:{request.match_info["uuid"]}') or 'null')})
        except ValueError:
            return J({'info': None})

    @r.post('/api/profiles/{pid}/nodes/{uuid}/exit-ip')
    async def node_exit_ip_set(request):
        """{on, ip — адрес для выхода, пусто — найти второй на сервере}"""
        from . import exitip
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        ip, lines = str(b.get('ip') or '').strip(), []
        if ip and not engine.public_v4(ip):
            raise ApiError('Нужен публичный IPv4')
        if ip and not is_admin(request) and svc.tenant_group(store, p, admins):
            whose = svc.foreign_server(store, p['id'], ip)
            if whose:
                raise ApiError(f'{ip} — {whose}, а не этот сервер. Проверьте адрес у хостера')
        info = await exit_ip_run(request, (lambda rr, main, used: exitip.turn_on(rr, main, ip, used, lines.append)) if b.get('on')
                                 else lambda rr, _m, _u: exitip.turn_off(rr, lines.append))
        return J({'ok': True, 'info': info, 'log': lines})

    async def own_only_of(p, uuid) -> str:
        """Хостер ноды запрещает чужие сайты — его имя, иначе ''."""
        from . import donor as dn

        def look():
            try:
                n = node_of(p, uuid)
            except (ApiError, engine.StepError):
                return ''
            ip = (bot_jobs_by_ip(p['id']).get(n['address']) or {}).get('ip') or (n['address'] if engine.is_ip(n['address']) else resolve(n['address']))
            return dn.own_only(ip or '')
        return await asyncio.to_thread(look)

    @r.get('/api/profiles/{pid}/nodes/{uuid}/decoy')
    async def panel_node_decoy_get(request):
        """Что сейчас стоит на ноде как страница-приманка и ход идущей установки ({?check=1} — спросить ноду)."""
        from . import decoy
        p = profile_or_404(request.match_info['pid'], request)
        uuid = request.match_info['uuid']
        run = decoy_runs.get((p['id'], uuid))
        now = await mask_of_node(p, uuid)
        info = decoy_info(p['id'], uuid)   # после ожидания: смена сайта могла закончиться, пока читали панель
        if now:   # что стоит, видно по профилю; работает ли — по последней проверке именно этого сайта
            info = {**now, **({k: info[k] for k in ('up', 'ts') if k in info} if info and info.get('mode') == 'reality' and info.get('donor') == now['donor'] else {})}
        err = ''
        if request.query.get('check') and not (run and run['running']):
            try:
                await ssh_auto(p, await asyncio.to_thread(node_of, p, uuid))
                _, rr, _, _ = await asyncio.to_thread(decoy_target, request, p, uuid)
                if now:
                    from . import xenc
                    _, out = await asyncio.wait_for(asyncio.to_thread(rr.run, xenc.seen_cmd(now['donor']), 25), 40)
                    info = {**now, 'up': 'MASK_OK' in out}
                else:
                    _, out = await asyncio.wait_for(asyncio.to_thread(rr.run, decoy.status_cmd(), 25), 40)
                    info = decoy.parse_status(out)
                await asyncio.to_thread(decoy_save, p['id'], uuid, info)
                info = decoy_info(p['id'], uuid)
            except ApiError as e:
                err = str(e)
            except (engine.StepError, asyncio.TimeoutError, OSError) as e:
                err = f'SSH: {e or "нода не ответила"}'
        return J({'info': info, 'reality': bool(now), 'own_only': await own_only_of(p, uuid), 'run': run and {k: v for k, v in run.items() if k != 'diag'}, 'error': err})

    @r.post('/api/profiles/{pid}/nodes/{uuid}/decoy')
    async def panel_node_decoy(request):
        """Своя страница-приманка ноды ({undo: true} — вернуть сайт установщика). Только для нод установщика Nuvrion.
        Идёт в фоне: ход и итог — в GET того же адреса."""
        from . import decoy
        p = profile_or_404(request.match_info['pid'], request)
        uuid = request.match_info['uuid']
        b = await body(request)
        key = (p['id'], uuid)
        if (decoy_runs.get(key) or {}).get('running'):
            raise ApiError('Приманка на этой ноде уже ставится — дождитесь окончания')
        if any(j['data'].get('node_uuid') == uuid for j in store.active_jobs() if j['profile_id'] == p['id']):
            raise ApiError('По ноде идёт задача — дождитесь её окончания')
        donor = str(b.get('donor') or '').strip().lower()
        if donor and not b.get('undo'):
            try:
                donor = xb.clean_sni(donor)
            except ValueError as e:
                raise ApiError(f'Донор: {e}') from None
        await ssh_auto(p, await asyncio.to_thread(node_of, p, uuid))
        n, rr, dom, ip = await asyncio.to_thread(decoy_target, request, p, uuid)
        undo = bool(b.get('undo'))
        masq = b.get('mode', 'masq') != 'static'
        now = await mask_of_node(p, uuid)
        from . import donor as dn
        if not undo and masq and (who := await asyncio.to_thread(dn.own_only, ip)):
            raise ApiError(f'Чужой сайт здесь ставить нельзя ({who}): сервер могут заблокировать. Выберите свой сайт')
        if now and undo:
            raise ApiError('У этой ноды нет сайта установщика — подберите другой сайт или поставьте свой')
        run = {'running': True, 'log': [], 'ok': None, 'message': '', 'undo': undo, 'mode': ('reality' if masq else 'reality_own') if now else 'masq' if masq else 'static',
               'started': int(time.time())}
        decoy_runs[key] = run
        who = audit.who_of(request['user'])
        uid = uid_of(request)

        def work():
            if undo:
                run['log'].append('возвращаю сайт установщика…')
                _, out = rr.run(decoy.rollback_cmd(), 120)
                if 'DECOY_BACK' in out:
                    return {'mode': 'installer', 'up': True}, 'Вернул сайт установщика'
                return None, 'Нечего возвращать: своей страницы на ноде не было'
            run['log'].append('подключаюсь к ноде…')
            if now:
                from . import xenc
                try:
                    info = xenc.change_mask(panel_of(p), uuid, rr, {'ip': ip, 'domain': dom}, p, run['log'].append, 'auto' if masq else 'own', donor)
                finally:
                    PC.drop(p['id'])
                return info, run['log'][-1]
            info = decoy.install(rr, dom, run['log'].append, masq=masq, donor=donor, ip=ip, detail=run)
            return info, (run['log'][-1] if run['log'] else '')

        async def bg():
            try:
                info, msg = await asyncio.to_thread(work)
            except engine.StepError as e:
                info, msg = None, str(e) if now else f'SSH: {e}'
            except Exception as e:  # noqa: BLE001 — итог должен дойти до страницы
                info, msg = None, f'Ошибка: {e}'
            if info:
                await asyncio.to_thread(decoy_save, p['id'], uuid, info)
            elif run.get('diag') and access.is_admin(uid):
                run['log'].append('разбираю, почему не вышло…')
                run['log'] += await aihelp.explain_decoy(store, p, run['log'], run['diag'])
            run.update(running=False, ok=bool(info), message=msg.lstrip('⚠️ ') if not info else msg, finished=int(time.time()))
            audit.log(store, uid, 'node.decoy', f'{n["name"]}: ' + ('вернул сайт установщика' if undo else
                      'страница-приманка: ' + ('прокси на донора' if (info or {}).get('mode') == 'masq' else 'свой сайт')
                      if info and not now else f'сайт для маскировки: {info["donor"]}' if info else 'приманка не поставилась'), who=who)
        decoy_tasks.add(t := asyncio.get_running_loop().create_task(bg()))
        t.add_done_callback(decoy_tasks.discard)
        return J({'ok': True, 'run': run})

    def flow_nodes(pid: int) -> dict:
        try:
            return json.loads(store.get(f'flow:{pid}') or '{}')
        except ValueError:
            return {}

    async def flow_remote(p, n):
        from . import sshaccess
        await ssh_auto(p, n)
        ssh = node_ssh(p['id'], n['uuid'], n['address'])
        ip = (bot_jobs_by_ip(p['id']).get(n['address']) or {}).get('ip') or n['address']
        if not ssh:
            raise ApiError('Нужен доступ по SSH к ноде — укажите его на странице ноды')
        return engine.Remote({'ip': ip, **sshaccess.to_node(ssh, runner.bot_key()[0]), 'known_hosts': runner.known_hosts()}, None)

    @r.post('/api/profiles/{pid}/nodes/{uuid}/flow')
    async def node_flow(request):
        """Учёт характера трафика на ноде: {on}. Отвечает, когда служба на ноде уже работает."""
        from . import flow
        p = profile_or_404(request.match_info['pid'], request)
        n = await asyncio.to_thread(node_of, p, request.match_info['uuid'])
        on = (await body(request)).get('on') is True
        rr = await flow_remote(p, n)
        try:
            _, out = await asyncio.wait_for(asyncio.to_thread(rr.run, flow.install_cmd() if on else flow.remove_cmd(), 60), 80)
        except (engine.StepError, asyncio.TimeoutError, OSError) as e:
            raise ApiError(f'SSH: {e or "нода не ответила"}') from None
        why = flow.installed(out) if on else '' if 'FLOW_GONE' in out else 'нода не подтвердила, что учёт убран'
        if why:
            raise ApiError(why[0].upper() + why[1:])
        m = flow_nodes(p['id'])
        m.pop(n['uuid'], None)
        if on:
            m[n['uuid']] = {'name': n['name'], 'at': int(time.time())}
        store.set(f'flow:{p["id"]}', json.dumps(m, ensure_ascii=False))
        flow_seen.clear()
        return J({'ok': True, 'nodes': m})

    flow_seen: dict = {}

    @r.get('/api/profiles/{pid}/guard/users/{key}/flow')
    async def guard_flow(request):
        """Чем был занят клиент последние сутки: числа со всех нод, где включён учёт. Адресов сайтов в ответе нет — их нет и на нодах."""
        from . import flow
        p = profile_or_404(request.match_info['pid'], request)
        d = await asyncio.to_thread(guard_of().detail, p, request.match_info['key'])
        if d is None:
            raise ApiError('Подписчик не найден в последней проверке — нажмите «Проверить сейчас»', 404)
        on, key = flow_nodes(p['id']), (p['id'], d['key'])
        (nodes,), _ = await cached(p, 'nodes')
        live = {n['uuid']: n for n in nodes}
        pick = [{'uuid': u, 'name': n['name'], 'exit': n['name'][:40] in d['exits']} for u, n in live.items() if u not in on and not n.get('isDisabled')]
        hit = flow_seen.get(key)
        if hit and time.time() - hit[0] < 60:
            return J({**hit[1], 'pick': pick})
        errs, parts = [], []

        async def one(u):
            n = live.get(u)
            if n is None:
                return
            try:
                rr = await flow_remote(p, n)
                _, out = await asyncio.wait_for(asyncio.to_thread(rr.run, flow.show_cmd([*d['ids'], d['name']]), 25), 40)
                got = flow.parse(out)
                if got is None or not got['on']:
                    errs.append(f'{n["name"]}: учёт на ноде не работает — выключите и включите снова')
                if got:
                    parts.append(got)
            except (ApiError, engine.StepError, asyncio.TimeoutError, OSError) as e:
                errs.append(f'{n["name"]}: {e or "не ответила"}')
        await asyncio.gather(*(one(u) for u in list(on)[:20]))
        rows = flow.merge(parts)
        out = {'nodes': [{'uuid': u, 'name': live[u]['name']} for u in on if u in live], 'rows': rows, 'since': min((x['since'] for x in parts if x['since']), default=0),
               'errors': errs, 'story': flow.story(rows, d['steps'])}
        if len(flow_seen) > 300:
            flow_seen.clear()
        flow_seen[key] = (time.time(), out)
        return J({**out, 'pick': pick})

    @r.post('/api/profiles/{pid}/nodes/{uuid}/neighbors')
    async def panel_node_neighbors(request):
        """Соседи ноды по /24: открываются ли из России те, что живы из-за рубежа. Отвечает, режут подсеть или только ноду."""
        from . import banlab
        p = profile_or_404(request.match_info['pid'], request)
        n = await asyncio.to_thread(node_of, p, request.match_info['uuid'])
        bd = bot_jobs_by_ip(p['id']).get(n['address']) or {}
        ip = bd.get('ip') or (n['address'] if engine.is_ip(n['address']) else await asyncio.to_thread(resolve, n['address']))
        if not banlab.is_public(ip or ''):
            raise ApiError('Не узнал публичный IPv4 ноды')
        if monitor is None:
            raise ApiError('Мониторинг выключен — проверять из России нечем')
        v = await monitor.probe_neighbors(ip)
        if v is None:
            raise ApiError('Нет работающего чекера в России — поставьте его в «Мониторинге»')
        store.set(f'neigh:{ip}', json.dumps(v, ensure_ascii=False))
        v = neigh_view(p['id'], n['address'], v)
        return J({**v, 'text': (banlab.NEIGH_TEXT if v['hit'] else banlab.NEIGH_CALM)[v['kind']]})

    @r.get('/api/profiles/{pid}/nodes/{uuid}/diagnose')
    async def panel_node_diagnose(request):
        """Почему нода недоступна: панель, Bobr Cloud, DNS, порт и TLS с сервера бота, SSH, чекеры в России → диагноз и что делать."""
        return J(await diagnose_load(profile_or_404(request.match_info['pid'], request), request.match_info['uuid']))

    async def diagnose_load(p: dict, uuid: str) -> dict:
        from . import diagnose as dg
        (nodes, hosts, profiles), _ = await cached(p, 'nodes', 'hosts', 'profiles', stale_ok=False)
        n = next((x for x in nodes if x['uuid'] == uuid), None)
        if not n:
            raise ApiError('Ноды нет в панели', 404)
        bd = bot_jobs_by_ip(p['id']).get(n['address']) or {}
        names = {n['address'], bd.get('domain'), bd.get('ip')} - {None, ''}
        pr = next((x for x in (profiles or {}).get('configProfiles', [])
                   if x['uuid'] == (n.get('configProfile') or {}).get('activeConfigProfileUuid')), None)
        port, udp = dg.node_port(hosts, names, pr)
        mon_st = next((st for st in store.mon_all(f'{p["id"]}:').values() if st.get('uuid') == uuid and st.get('kind', 'node') == 'node'), None)
        ssh = runner.ssh_of(p['id'], uuid) or {}
        cks = [{'id': c['id'], 'region': c.get('region') or ''} for c in store.checkers()]
        if monitor is not None:
            from .monitor import guess_region
            cks = [{'id': c['id'], 'region': c.get('region') or guess_region(c.get('name', ''))} for c in store.checkers()]

        async def bc_status():
            try:
                return (await bc_ui(store, bd.get('buyer') or buyer_of(store, p)).server(int(bd['server_id']))).get('status')
            except (BcloudError, ValueError, KeyError):
                return None
        facts = await dg.collect(n, bd, mon_st, cks, port, int(ssh.get('port') or 22), bc_status() if bd.get('server_id') else None,
                                public_only=svc.tenant_group(store, p, admins), udp=udp)  # адреса нод в группе пользователя задаёт он — во внутреннюю сеть не стучимся
        facts['xhttp'] = engine.xhttp_mode_now(pr, hosts, facts.get('domain') or '')  # есть ли уже вход через Cloudflare CDN
        busy = next((j for j in store.active_jobs() if j['profile_id'] == p['id'] and j['data'].get('node_uuid') == uuid), None)
        facts['busy'] = (busy['data'].get('spec') or 'задача') if busy else ''
        dom = facts.get('domain')
        if dom and facts.get('ip') and facts.get('dns') is not None and facts['ip'] not in facts['dns'] and not busy:
            def recorded():   # в Cloudflare уже верный адрес — значит, просто ещё не разошлось
                try:
                    recs = [r for r in svc.cf_for(store, p).records(dom) if r['type'] == 'A']
                    return bool(recs) and all(r['content'] == facts['ip'] for r in recs)
                except engine.StepError:
                    return False
            facts['dns_set'] = await asyncio.to_thread(recorded)
        every = int(monitor.every) if monitor is not None else 300
        return {'facts': facts, 'verdict': dg.verdict(facts, every=every), 'at': int(time.time()), 'bot_bought': bool(bd.get('server_id'))}

    cut_busy: set[str] = set()

    @r.post('/api/profiles/{pid}/nodes/{uuid}/cut')
    async def panel_node_cut(request):
        """Не замораживают ли соединение с сервером ноды после первых 16 КБ: раздача на минуту и закачка чекерами."""
        from . import cut16
        p, uuid = profile_or_404(request.match_info['pid'], request), request.match_info['uuid']
        (nodes,), _ = await cached(p, 'nodes', stale_ok=True)
        n = next((x for x in nodes if x['uuid'] == uuid), None)
        if not n:
            raise ApiError('Ноды нет в панели', 404)
        if monitor is None or not any(c.get('status') == 'running' for c in store.checkers()):
            raise ApiError('Нужен работающий чекер в России')
        if uuid in cut_busy:
            raise ApiError('Уже проверяю — подождите минуту')
        cut_busy.add(uuid)
        try:
            why: list[str] = []
            res = await monitor.cut_node(p, uuid, n['address'], why=why)
        finally:
            cut_busy.discard(uuid)
        if not res:
            raise ApiError('Проверить не вышло: ' + (why[-1] if why else 'чекеры не ответили — попробуйте ещё раз'))
        return J({**res, 'text': cut16.words(res)})

    @r.post('/api/profiles/{pid}/nodes/{uuid}/fix-dns')
    async def panel_node_fix_dns(request):
        """Домен ноды указывает не на её сервер: вернуть A-запись на IP сервера (бесплатно). Если IP сервера уже сменили
        в Bobr Cloud — задача «новый IP из Bobr Cloud» (DNS, SSH, панель), чтобы не направить домен на старый адрес."""
        p = profile_or_404(request.match_info['pid'], request)
        uuid = request.match_info['uuid']
        (nodes,), _ = await cached(p, 'nodes', stale_ok=False)
        n = next((x for x in nodes if x['uuid'] == uuid), None)
        if not n:
            raise ApiError('Ноды нет в панели', 404)
        if any(j['data'].get('node_uuid') == uuid for j in store.active_jobs() if j['profile_id'] == p['id']):
            raise ApiError('По ноде идёт задача — дождитесь её окончания')
        bd = bot_jobs_by_ip(p['id']).get(n['address']) or {}
        dom, ip = bd.get('domain'), bd.get('ip')
        if not dom or not ip:
            raise ApiError('Домен и сервер ноды боту неизвестны — нода куплена не через бота. Поправьте A-запись в Cloudflare сами.')
        if bd.get('server_id'):
            try:
                cur = (await bc_ui(store, bd.get('buyer') or buyer_of(store, p)).server(int(bd['server_id']), sync=True)).get('ip')
            except BcloudError as e:
                raise ApiError(f'Bobr Cloud: {e}') from None
            if cur and cur != ip:  # IP сменили в Bobr Cloud мимо бота — обновим всё задачей смены IP
                ssh = node_ssh(p['id'], uuid, n['address'])
                if not ssh:
                    raise ApiError('IP сервера сменился в Bobr Cloud, а доступа по SSH нет — укажите его на странице ноды')
                data = {'kind': 'reip', 'mode': 'sync', 'node_uuid': uuid, 'name': n['name'], 'ip': ip, 'old_ip': ip, 'new_ip': '',
                        'domain': dom, 'domains': [dom], 'flag': '🔁', 'loc_name': n['name'], 'spec': 'смена IP', 'ssh': ssh,
                        'server_id': bd['server_id'], 'buyer': bd.get('buyer'), 'deploy_job': bd.get('_job')}
                jid = store.add_job('reip-' + uuid[:8], p['id'], uid_of(request), data)
                await runner.render(jid, force=True)
                runner.start(jid)
                return J({'ok': True, 'id': jid, 'message': f'IP сервера сменился в Bobr Cloud на {cur} — обновляю DNS и панель задачей'})
        tenant = svc.tenant_group(store, p, admins)

        def run():
            cf = svc.cf_for(store, p)
            if tenant and any(r.get('comment') != 'nv-deploy' for r in cf.records(dom)):
                raise ApiError(f'У {dom} есть записи, созданные не ботом, — их бот в группе пользователя не меняет')
            lines: list[str] = []
            cf.upsert_a(dom, ip, lines.append)
            return lines
        try:
            lines = await asyncio.to_thread(run)
        except engine.StepError as e:
            raise ApiError(f'Cloudflare: {e}') from None
        PC.drop(p['id'])
        return J({'ok': True, 'message': f'{dom} снова указывает на {ip}. DNS обновится за минуту-две.', 'log': lines})

    async def cf_clean_plan(p: dict) -> tuple[dict, list[dict]]:
        """Скан A-записей в зонах доменов нод группы: ненужные имена, дубли, записи не на тот IP, осиротевшие записи бота."""
        from . import cfclean
        try:
            return await cfclean.look(store, p, dict(os.environ), svc.tenant_group(store, p, admins))
        except engine.StepError as e:
            raise ApiError(f'Cloudflare: {e}') from None

    def cf_watch_view(p: dict) -> dict:
        from . import cfclean
        s = cfclean.load(store, p['id'])
        return {'on': s['on'], 'at': s['at'], 'note': s['note'], 'waiting': len(s['seen']), 'log': s['log'][:30], 'keep': s['keep']}

    @r.get('/api/profiles/{pid}/cf-watch')
    async def cf_watch_get(request):
        return J(cf_watch_view(profile_or_404(request.match_info['pid'], request)))

    @r.post('/api/profiles/{pid}/cf-watch')
    async def cf_watch_set(request):
        """on — следить самому; restore — вернуть удалённую запись."""
        from . import cfclean
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        if isinstance(b.get('on'), bool):
            cfclean.save(store, p['id'], on=b['on'])
        if b.get('restore'):
            try:
                await asyncio.to_thread(cfclean.restore, store, p, str(b['restore']).lower(), lambda t: None)
            except ValueError as e:
                raise ApiError(str(e)) from None
            except engine.StepError as e:
                raise ApiError(f'Cloudflare: {e}') from None
        return J({'ok': True, **cf_watch_view(p)})

    @r.get('/api/profiles/{pid}/cf-clean')
    async def cf_clean_get(request):
        p = profile_or_404(request.match_info['pid'], request)
        c, items = await cf_clean_plan(p)
        return J({'items': items, 'zones': c['names'], 'blocked': c['blocked']})

    @r.post('/api/profiles/{pid}/cf-clean')
    async def cf_clean_apply(request):
        """Выполнить выбранные пункты. План строится заново: удаляется только то, что бот и сейчас считает лишним."""
        from . import cfclean
        p = profile_or_404(request.match_info['pid'], request)
        names = {str(x).lower() for x in ((await body(request)).get('names') or [])}
        if not names:
            raise ApiError('Ничего не выбрано')
        c, items = await cf_clean_plan(p)
        lines: list[str] = []
        res = {'deleted': 0, 'fixed': 0}
        for n in sorted(names):
            try:
                r1 = await asyncio.to_thread(cfclean.apply, c['cf'], items, {n}, lines.append)
            except engine.StepError as e:
                raise ApiError(f'Cloudflare: {e}. Удалено записей до ошибки: {res["deleted"]}') from None
            res = {k: res[k] + r1[k] for k in res}
            rows = cfclean.gone_rows(items, {n}, 'you')
            if rows:
                cfclean.save(store, p['id'], log=rows + cfclean.load(store, p['id'])['log'])
        PC.drop(p['id'])
        skipped = len(names - {x['name'] for x in items if x['kind'] != 'unclear'})
        msg = f'Удалено записей: {res["deleted"]}, исправлено доменов: {res["fixed"]}' + (f'. Уже не требуют чистки: {skipped}' if skipped else '')
        return J({'ok': True, 'message': msg + '. DNS обновится за минуту-две.', 'log': lines})

    def load_watched(p: dict) -> bool:
        from . import autopilot as ap
        return ap.auto_cfg(p)['load']

    @r.delete('/api/profiles/{pid}/nodes/{uuid}')
    async def panel_node_delete(request):
        """Убрать ноду из панели: саму ноду, её хосты и A-запись домена. Сервер в Bobr Cloud не трогаем."""
        p = profile_or_404(request.match_info['pid'], request)
        uuid = request.match_info['uuid']
        if any(j['data'].get('node_uuid') == uuid for j in store.active_jobs() if j['profile_id'] == p['id']):
            raise ApiError('По ноде идёт задача — дождитесь её окончания')
        if any(x['pid'] == p['id'] and x['node_uuid'] == uuid for x in store.relays()):
            raise ApiError('У ноды есть входы через Россию — сначала уберите их, чтобы бот снял проброс с российского сервера')
        entry_of = next((x for x in store.relays() if x.get('pid') == p['id'] and (x.get('made') or {}).get('node') == uuid), None)
        if entry_of:
            raise ApiError(f'Это нода входа моста к «{entry_of.get("node_name") or "ноде"}» — уберите мост на странице той ноды, '
                           'тогда бот снимет и вход, и его хосты')
        lines: list[str] = []

        def run():
            _pl, n, _hosts, ip, dom = node_ctx(p, uuid)
            return n, engine.remove_node({**p, 'cf_token': svc.cf_token_of(store, p)}, ip or n['address'], dom, lines.append, uuid, (), store.entry_ips(p['id'], uuid))
        try:
            n, removed = await asyncio.to_thread(run)
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None
        if not any(x['address'] == n['address'] and x['uuid'] != uuid for x in PC.peek(p, 'nodes') or []):   # на том же адресе другой ноды нет
            svc.free_own(store, svc.own_node_jobs(store, p['id'], addrs={n['address']}, uuid=uuid))
            svc.node_gone(store, p['id'], {n['address']}, uuid)
        logging.getLogger(__name__).info('node %s removed from panel of profile %s by %s: %s', uuid, p['id'], uid_of(request), removed)
        return J({'ok': True, 'removed': removed, 'log': lines,
                  'message': f'Нода «{n["name"]}» убрана: хостов {removed["hosts"]}, DNS-записей {removed["dns"]}'})

    # ── вход через Россию: проброс со своего сервера в России на эту ноду ──
    relay_locks: dict[str, asyncio.Lock] = {}

    def relay_view(x: dict) -> dict:
        from . import sshaccess
        return {'id': x['id'], 'ip': x['ip'], 'address': x.get('address') or x['ip'], 'listen': x['listen'],
                'source': x.get('source', 'ssh'), 'server_id': x.get('server_id'), 'bought': bool(x.get('bought')),
                'stage': x.get('stage', ''), 'stages': relay_stages(x), 'mode': x.get('mode', 'haproxy'), 'sni': x.get('sni', ''),
                'hop': x.get('hop') or 'vless', 'hop_port': ((x.get('made') or {}).get('ss') or {}).get('port'),
                'domain': x.get('domain', ''), 'exit_egames': bool(x.get('exit_egames')),
                'flag': x.get('flag', ''), 'spec': x.get('spec', ''), 'price_kop': x.get('price_kop'),
                'target': x['target'], 'target_port': x['target_port'], 'remark': x.get('remark', ''),
                'status': x.get('status', 'new'), 'error': x.get('error', ''), 'bad': x.get('bad') or [],
                'hosts': len(x.get('hosts') or []), 'ssh': sshaccess.view(x.get('ssh')),
                'access': sshaccess.describe(x.get('ssh')), 'log': x.get('log') or []}

    def relay_stages(x: dict) -> list[dict]:
        out = []
        if x.get('bought'):
            out += [{'code': 'buy', 'title': 'Покупка сервера в Bobr Cloud'}, {'code': 'wait', 'title': 'Сервер создаётся'}]
        out.append({'code': 'ssh', 'title': 'Вход по SSH'})
        if x.get('convert'):
            out.append({'code': 'convert', 'title': 'Остановка ноды на сервере'})
        if x.get('mode') == 'egames':
            out.append({'code': 'exit', 'title': 'Выход: на связи или ставлю ноду как в eGames'})
            out += [{'code': 'node', 'title': 'Вход: нода как в eGames (домен, сертификат, заглушка)'},
                    {'code': 'panel', 'title': 'Профиль моста, Shadowsocks до выхода, хост'}, {'code': 'check', 'title': 'Вход на связи и проверен'}]
        elif x.get('mode') == 'vision':
            out += [{'code': 'node', 'title': 'Встроенный скрипт: домен, сертификат, Vision TLS'},
                    {'code': 'panel', 'title': 'Профиль моста, выход и хост в панели'}, {'code': 'check', 'title': 'Вход на связи и проверен'}]
        elif x.get('mode') == 'xray':
            out += [{'code': 'node', 'title': 'Нода на входе (Docker)'}, {'code': 'panel', 'title': 'Профиль REALITY, выход и хост в панели'},
                    {'code': 'check', 'title': 'Нода входа на связи'}]
        else:
            out += [{'code': 'haproxy', 'title': 'HAProxy и порт входа'}, {'code': 'hosts', 'title': 'Хосты в панели'}]
        return out

    def relay_or_404(rid, request) -> dict:
        try:
            x = store.relay(int(rid))
        except (TypeError, ValueError):
            x = None
        if not x or not can(request, store.profile(x['pid'])):
            raise ApiError('Вход не найден', 404)
        return x

    def relay_remote(acc: dict) -> engine.Remote:
        """Вход по SSH на сервер моста. Ключ бота в группе пользователя — только к серверам, которые бот там купил."""
        from . import sshaccess
        ssh = svc.guard_bot_key(store, store.profile(acc['pid']), acc.get('ssh') or {}, acc['ip'], runner.admins) \
            if acc.get('pid') else acc.get('ssh')
        return engine.Remote({'ip': acc['ip'], **sshaccess.to_node(ssh, runner.bot_key()[0]),
                              'known_hosts': runner.known_hosts()}, None)

    def node_ctx(p: dict, uuid: str):
        pl = panel_of(p)
        n = next((x for x in pl.call('GET', '/api/nodes') if x['uuid'] == uuid), None)
        if not n:
            raise ApiError('Ноды нет в панели', 404)
        bd = bot_jobs_by_ip(p['id']).get(n['address']) or {}
        ip = bd.get('ip') or (n['address'] if engine.is_ip(n['address']) else resolve(n['address']))
        dom = bd.get('domain') or ('' if engine.is_ip(n['address']) else n['address'])
        # без дополнительных входов: эти хосты копируют мосты и входы через Россию — копия входа на копию не нужна
        return pl, n, pl.node_hosts(n, {dom} if dom else set(), {ip} if ip else set()), ip, dom

    async def relay_sync(ip: str, log, closed: list[int] = ()) -> dict:
        """Конфиг HAProxy на сервере — по всем его входам; входов нет — проброс с сервера убираем."""
        mine = [x for x in store.relays() if x['ip'] == ip and x.get('mode') not in xb.ROUTED]
        if not mine:
            return {'bad': []}
        return await asyncio.to_thread(rl.apply, relay_remote(mine[-1]), mine, log, closed)

    async def relay_hosts(x: dict, p: dict, log) -> list[str]:
        def run():
            pl, n, hosts, _ip, _dom = node_ctx(p, x['node_uuid'])
            return rl.clone_hosts(pl, hosts, x.get('address') or x['ip'], x['listen'], x['target_port'], x['remark'], log)
        return await asyncio.to_thread(run)

    def check_listen(v, ssh_port: int) -> int:
        try:
            port = int(v or 443)
        except (TypeError, ValueError):
            raise ApiError('Порт входа: число от 1 до 65535') from None
        if not 1 <= port <= 65535:
            raise ApiError('Порт входа: число от 1 до 65535')
        if port == int(ssh_port or 22):
            raise ApiError('Этот порт занят SSH сервера — выберите другой')
        return port

    @r.post('/api/profiles/{pid}/nodes/{uuid}/relays')
    async def relay_create(request):
        """Новый вход (мост): HAProxy на другом сервере пробрасывает порт на ноду, в панели — копии её хостов.
        Сервер: свой по SSH (source=ssh), уже купленный в Bobr Cloud (source=server, server_id) или новый —
        бот купит его сам (source=buy, location, idx) и поставит проброс, когда сервер создастся."""
        from . import sshaccess
        p = profile_or_404(request.match_info['pid'], request)
        uuid, b = request.match_info['uuid'], await body(request)
        source = b.get('source') or 'ssh'
        if source not in ('ssh', 'server', 'buy'):
            raise ApiError('Откуда сервер: свой, купленный или новый')
        mode = b.get('mode') or 'haproxy'
        if mode not in ('haproxy', *xb.ROUTED):
            raise ApiError('Вид моста: проброс, роутинг REALITY, Vision TLS или eGames')
        try:
            pl, n, hosts, nip, dom = await asyncio.to_thread(node_ctx, p, uuid)
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None
        target = dom or n['address'] or nip
        if not target:
            raise ApiError('Не знаю адрес ноды')
        try:
            tport = int(b.get('target_port') or rl.target_port_of(hosts))
        except (TypeError, ValueError):
            raise ApiError('Порт ноды: число') from None
        extra: dict = {'source': source}
        stale = None
        if source == 'ssh':
            ip = str(b.get('ip') or '').strip()
            if not engine.is_ip(ip) or ':' in ip:
                raise ApiError('IP сервера: адрес IPv4, например 203.0.113.10')
            no_foreign_bot_key(request, b, p, ip)
        elif source == 'server':
            try:
                sid = int(b.get('server_id'))
            except (TypeError, ValueError):
                raise ApiError('Выберите сервер') from None
            srv = next((x for x in await svc.own_servers(store, p) if int(x['id']) == sid), None)
            if not srv:
                raise ApiError('Этого сервера нет у покупателя группы в Bobr Cloud')
            if srv['used'] and not srv.get('relay'):
                nd = srv.get('node')
                if not nd or not b.get('convert'):
                    raise ApiError('На этом сервере стоит нода — подтвердите, что её нужно убрать и сделать сервер мостом')
                nprof = store.profile(int(nd['pid']))
                if not nprof or not can(request, nprof):
                    raise ApiError('Нода на этом сервере — из чужой группы')
                if {nd.get('domain'), nd.get('ip')} & {dom, nip, n['address']} - {None, ''}:
                    raise ApiError('Это сервер самой ноды — мостом к себе он быть не может')
                if any(j['status'] in ACTIVE and j['data'].get('server_id') == sid for j in store.active_jobs()):
                    raise ApiError('По ноде на этом сервере идёт задача — дождитесь её')
                extra['convert'] = {**nd, 'node_pid': nprof['id']}
            if srv.get('status') != 'active' or not srv.get('ip'):
                raise ApiError('Сервер ещё не готов в Bobr Cloud — подождите, пока он станет активным')
            ip = srv['ip']
            extra.update(server_id=sid, loc=srv.get('location') or '', flag=srv.get('flag') or '')
            st = srv.get('stale')  # систему переустанавливали — от прежней ноды остались хосты в панели и A-запись
            if st and store.profile(int(st['pid'])) and can(request, store.profile(int(st['pid']))):
                stale = st
            if srv.get('root_password') and not any(str(b.get(k) or '').strip() for k in ('password', 'key_text')):
                b = {**b, 'user': 'root', 'port': 22, 'password': srv['root_password'], 'key': b.get('key') or ''}
        else:
            cat = await svc.load_catalog(store, p)
            loc = str(b.get('location') or '')
            L = next((x for x in cat['locations'] if x['code'] == loc), None)
            if not L:
                raise ApiError('Этой локации сейчас нет в Bobr Cloud')
            if b.get('idx') is None and isinstance(b.get('custom'), dict):  # своя конфигурация из конструктора
                try:
                    o = await svc.custom_offer(store, p, cat, loc, b['custom'])
                except ValueError as e:
                    raise ApiError(str(e)) from None
                except BcloudError as e:
                    raise ApiError(f'Bobr Cloud: {e}') from None
            else:
                o = next((x for x in L['offers'] if x['idx'] == b.get('idx')), None)
            if not o:
                raise ApiError('Выберите тариф')
            ip = ''
            pw = secrets.token_urlsafe(18)
            b = {**b, 'user': 'root', 'port': 22, 'password': pw, 'key': ''}
            extra.update(loc=loc, flag=L['flag'], bought=True, price_kop=o['price_kop'], spec=svc.spec_text(o),
                         buy={'location': loc, 'os': cat['os_code'], 'idx': o['idx'],
                              **({'spec': {k: o[k] for k in ('cpu', 'ram', 'disk')}} if o['idx'] is None else {})})
        others = [x for x in store.relays() if ip and x['ip'] == ip]
        if any(not can(request, store.profile(x['pid'])) for x in others):
            raise ApiError('Этот сервер уже используют для входа в другой группе')
        try:
            acc = sshaccess.clean(b, others[-1].get('ssh') if others else None, runner.keydir)
        except ValueError as e:
            raise ApiError(str(e)) from None
        listen = check_listen(b.get('listen'), acc.get('port'))
        if any(int(x['listen']) == listen for x in others):
            raise ApiError(f'Порт {listen} на этом сервере уже занят другим входом — выберите другой')
        address = naming.norm_domain(str(b.get('address') or '')) or ip
        if address and address != ip and not (engine.is_ip(address) or naming.valid_domain(address)):
            raise ApiError('Адрес для клиентов: IP или домен сервера входа')
        if mode == 'vision':
            if not (p.get('outgoing_ips') and p.get('email')):
                raise ApiError('Встроенному скрипту нужны IP панели и e-mail для сертификата — заполните их в настройках группы')
            extra.update(mode='vision', sni='', node_port=int(p.get('node_port') or 2222), country=(extra.get('loc') or '')[:2].upper())
        if mode == 'egames':
            if not p.get('email'):
                raise ApiError("Сертификату Let's Encrypt нужен e-mail — укажите его в настройках группы")
            try:
                fm = engine.final_mask(b.get('final_mask_json') or None) if b.get('final_mask', True) else False
            except engine.StepError as e:
                raise ApiError(str(e)) from None
            extra.update(mode='egames', hop='ss', sni='', node_port=int(p.get('node_port') or 2222), final_mask=fm,
                         country=(extra.get('loc') or '')[:2].upper(), exit_egames=bool(b.get('exit_egames')))
            if extra['exit_egames']:
                if not dom:
                    raise ApiError('У ноды-выхода в панели адрес — IP, а ноде eGames нужен домен: задайте его на странице ноды')
                if not node_ssh(p['id'], uuid, n['address']):
                    raise ApiError('Чтобы переустановить выход, нужен доступ по SSH к нему — укажите его на странице ноды')
        if mode == 'xray':
            try:
                extra.update(mode='xray', sni=xb.clean_sni(b['sni']) if b.get('sni') else '', sni_auto=not b.get('sni'),
                             node_port=int(p.get('node_port') or 2222),
                             country=(extra.get('loc') or '')[:2].upper())
            except ValueError as e:
                raise ApiError(str(e)) from None
        if mode in xb.ROUTED:
            if others:
                raise ApiError('На этом сервере уже есть вход: ' + ', '.join(o.get('remark') or o.get('node_name') or '' for o in others)[:80]
                           + '. Откройте его страницу и нажмите «Переделать как в eGames» (или уберите его) — мосту с роутингом нужен сервер целиком')
            if acc.get('user') != 'root' and not acc.get('sudo_password'):
                raise ApiError('Серверному роутингу нужен root или пользователь с sudo — бот ставит Docker')
        elif any(o.get('mode') in xb.ROUTED for o in others):
            raise ApiError('На этом сервере стоит мост с серверным роутингом — проброс туда не добавить')
        remark = str(b.get('remark') or '').strip()[:90] or (f'🇷🇺 {n["name"]}' if source == 'ssh' and mode == 'haproxy' else svc.bridge_remark(n))
        if not str(b.get('remark') or '').strip() and store.get(names_en.key(uid_of(request))) == '1':
            remark = to_en(remark)
        x = {'pid': p['id'], 'node_uuid': uuid, 'node_name': n['name'], 'ip': ip, 'address': address, 'listen': listen,
             'target': target, 'target_port': tport, 'remark': remark, 'ssh': acc, 'status': 'new', 'hosts': [],
             'created_by': uid_of(request), 'created_at': int(time.time()), **extra}
        if stale:
            await svc.drop_stale(store, stale, lambda t: None)
        if source != 'buy':
            x['id'] = store.save_relay({**x, 'status': 'installing', 'stage': 'convert' if extra.get('convert') else 'ssh', 'log': []})
            if b.get('background'):
                relay_start(x, p, wait=source == 'server')
                return J({'id': x['id'], 'ok': True, 'pending': True, 'message': 'Ставлю — ход на странице входа'})
            return J(await relay_run(x, p, ip))
        # новый сервер: покупка сейчас (деньги и ошибки Bobr Cloud — сразу в ответе), проброс — когда сервер создастся
        bc = bcloud_from(store, buyer_of(store, p))
        # ключ покупки: ответ потерялся — повтор той же покупки вернёт уже купленный сервер, а не купит второй
        rkey, sig = f'relay_buy:{p["id"]}:{uuid}', json.dumps(x['buy'], sort_keys=True)
        old = json.loads(store.get(rkey) or '{}')
        ref = old['ref'] if old.get('sig') == sig and time.time() - old.get('at', 0) < 86400 else f'relay{p["id"]}-{secrets.token_hex(6)}'
        store.set(rkey, json.dumps({'ref': ref, 'sig': sig, 'at': int(time.time())}))
        try:
            srv = await bc.buy(x['buy']['location'], x['buy']['os'], x['buy']['idx'], '1m', acc['password'], spec=x['buy'].get('spec'), ref=ref)
        except BcloudUnavailable as e:
            raise ApiError(f'{e}. Сервер мог купиться, а ответ — потеряться: нажмите «Купить» ещё раз с тем же тарифом, '
                           'бот возьмёт уже купленный, а не купит второй') from None
        except BcloudError as e:
            store.set(rkey, '')
            raise ApiError(f'Bobr Cloud: {e}') from None
        store.set(rkey, '')
        x.update(server_id=int(srv['id']), status='buying', stage='wait', buying_since=int(time.time()),
                 log=[time.strftime('%H:%M:%S ') + f'куплен сервер #{srv["id"]} в Bobr Cloud: {x["flag"]} {x["spec"]}, {x["price_kop"] // 100} ₽/мес',
                      time.strftime('%H:%M:%S ') + 'жду, пока Bobr Cloud создаст сервер и выдаст IP'])
        x['id'] = store.save_relay(x)
        relay_bg(x['id'])
        bridge_kick()
        return J({'id': x['id'], 'ok': True, 'pending': True,
                  'message': f'Купил сервер {x["flag"]} {x["spec"]} за {x["price_kop"] // 100} ₽/мес — поставлю проброс, '
                             'когда Bobr Cloud его создаст (обычно 1–3 минуты)'})

    async def relay_convert(x: dict, acc: dict, log) -> None:
        """Сервер с нодой → мост: остановить ноду на сервере, убрать её из панели и DNS, отметить задачу удалённой."""
        from .runner import cf_token_of
        nd = x['convert']
        nprof = store.profile(int(nd['node_pid']))
        r = relay_remote({'ip': x['ip'], 'ssh': acc, 'pid': x['pid']})
        log(f'останавливаю ноду {nd.get("domain") or x["ip"]} на сервере')
        await asyncio.to_thread(rl.convert, r, nd.get('domain') or '', log)
        if nprof:
            pconf = {**nprof, 'cf_token': cf_token_of(store, nprof)}
            try:
                await asyncio.to_thread(engine.remove_node, pconf, x['ip'], nd.get('domain') or '', log,
                                        nd.get('node_uuid') or '', svc.bridge_entries(store, nprof['id']),
                                        store.entry_ips(nprof['id'], nd.get('node_uuid') or ''))
            except engine.StepError as e:
                log(f'панель: {e} — уберите ноду из панели вручную')
            PC.drop(nprof['id'])
        store.patch_job_data(int(nd['job']), removed=True, removed_at=int(time.time()), bridge=True)
        x['convert'] = {**nd, 'done': int(time.time())}

    relay_tasks: dict[int, asyncio.Task] = {}

    def relay_bg(rid: int) -> None:
        if rid not in relay_tasks or relay_tasks[rid].done():
            relay_tasks[rid] = asyncio.get_running_loop().create_task(relay_wait_server(rid))

    async def relay_wait_server(rid: int) -> None:
        """Купленный под мост сервер: дождаться IP в Bobr Cloud (до 20 минут), потом поставить проброс."""
        end = time.time() + 20 * 60
        while True:
            x = store.relay(rid)
            if not x or x.get('status') != 'buying':
                return
            p = store.profile(x['pid'])
            if not p:
                return
            try:
                srv = await bcloud_from(store, buyer_of(store, p)).server(int(x['server_id']))
            except BcloudError as e:
                srv = {'status': 'unknown', 'error': str(e)}
            if srv.get('status') == 'active' and srv.get('ip'):
                engine.forget_host(runner.known_hosts(), srv['ip'])
                ssh = {**x['ssh'], 'password': srv.get('root_password') or x['ssh'].get('password', '')}
                x.update(ip=srv['ip'], address=x.get('address') or srv['ip'], ssh=ssh, status='installing', stage='ssh')
                store.save_relay(x)
                relay_say(rid, f'сервер создан, IP {srv["ip"]}')
                try:
                    await relay_run(store.relay(rid), p, srv['ip'], wait=True)  # SSH на свежем сервере поднимается не сразу
                except Exception as e:  # noqa: BLE001
                    relay_say(rid, f'ошибка: {e}', status='failed', error=str(e)[:300])
                return
            if srv.get('status') in ('deleted', 'failed', 'error') or time.time() > end:
                why = (f'Bobr Cloud не создал сервер (статус {srv.get("status")})' if time.time() <= end
                       else 'сервер слишком долго создаётся — проверьте его в Bobr Cloud')
                relay_say(rid, why, status='failed', error=why)
                return
            await asyncio.sleep(15)

    async def relay_resume(_app) -> None:
        for x in store.relays():  # бот перезапустился посреди покупки или установки входа — продолжаем
            if x.get('status') == 'buying':
                relay_bg(x['id'])
            elif x.get('status') == 'installing' and x.get('ip') and store.profile(x['pid']):
                relay_say(x['id'], 'бот перезапустился — продолжаю установку')
                relay_start(store.relay(x['id']), store.profile(x['pid']), wait=x.get('source') in ('server', 'buy'))
    app.on_startup.append(relay_resume)

    # отметки мостов в кабинете Bobr Cloud: после изменений входов и раз в 15 минут (на случай ручных правок)
    bridge_state = {'task': None}

    async def bridge_sync(delay: float) -> None:
        await asyncio.sleep(delay)
        bridge_state['task'] = None
        try:
            await svc.sync_bridge_marks(store)
        except Exception:  # noqa: BLE001 — отметки не должны мешать мостам
            logging.getLogger(__name__).exception('bridge marks sync failed')

    def bridge_kick(delay: float = 10) -> None:
        if not bridge_state['task']:
            bridge_state['task'] = asyncio.get_running_loop().create_task(bridge_sync(delay))

    async def bridge_loop(_app) -> None:
        async def loop():
            while True:
                bridge_kick(60)
                await asyncio.sleep(15 * 60)
        _app['bridge_loop'] = asyncio.get_running_loop().create_task(loop())
    app.on_startup.append(bridge_loop)

    def relay_say(rid: int, line: str | None = None, stage: str | None = None, **fields) -> None:
        """Ход установки входа — в его запись: этап и строка журнала (страница входа показывает их сразу)."""
        rec = store.relay(rid)
        if not rec:
            return
        if stage:
            rec['stage'] = stage
        if line:
            rec['log'] = ((rec.get('log') or []) + [time.strftime('%H:%M:%S ') + line])[-40:]
        rec.update(fields)
        store.save_relay(rec)
        if 'status' in fields:
            bridge_kick()

    async def relay_run(x: dict, p: dict, ip: str, closed: list[int] = (), wait: bool = False) -> dict:
        """Применить проброс на сервере и, если хостов ещё нет, создать их. Итог — в записи входа.
        wait — сервер свежий: сначала дождаться SSH."""
        lines: list[str] = []

        def say(t: str) -> None:
            lines.append(t)
            relay_say(x['id'], t)
        lock = relay_locks.setdefault(ip, asyncio.Lock())
        async with lock:
            for o in store.relays():  # доступ по SSH — общий у всех входов одного сервера
                if o['ip'] == ip and o['id'] != x['id'] and o.get('ssh') != x['ssh']:
                    store.save_relay({**o, 'ssh': x['ssh']})
            x['log'] = (store.relay(x['id']) or {}).get('log') or []
            if x.get('mode') in xb.ROUTED and not x.get('country'):  # свой сервер: страна входа — по IP
                from . import banlab
                x['country'] = await asyncio.to_thread(banlab.country_of, store, ip)
            store.save_relay({**x, 'status': 'installing', 'error': '', 'stage': 'ssh'})
            if x.get('server_id') and (x.get('ssh') or {}).get('user', 'root') == 'root':
                pw = await bcloud_password(p, ip, x['server_id'])
                if pw and pw != x['ssh'].get('password'):
                    x['ssh'] = {**x['ssh'], 'password': pw}
                    store.save_relay({**store.relay(x['id']), 'ssh': x['ssh']})
                    say('пароль root взят из Bobr Cloud (сервер переустанавливали — он новый)')
            try:
                if wait:
                    say('жду, пока на сервере поднимется SSH')
                    await asyncio.to_thread(engine.wait_ssh, relay_remote({'ip': ip, 'ssh': x['ssh'], 'pid': x['pid']}), say)
                if x.get('convert') and not x['convert'].get('done'):
                    relay_say(x['id'], stage='convert')
                    await relay_convert(x, x['ssh'], say)
                    store.save_relay({**store.relay(x['id']), 'convert': x['convert']})
                if x.get('mode') == 'egames':
                    res = await eg_run(x, p, say)
                elif x.get('mode') == 'vision':
                    res = await vision_run(x, p, say)
                elif x.get('mode') == 'xray':
                    res = await xray_run(x, p, say)
                else:
                    relay_say(x['id'], 'ставлю HAProxy и открываю порт (если HAProxy ещё нет — apt, до минуты)', stage='haproxy')
                    res = await relay_sync(ip, say, closed)
                    if not x.get('hosts'):
                        relay_say(x['id'], stage='hosts')
                        x['hosts'] = await relay_hosts(x, p, say)
            except Exception as e:  # noqa: BLE001 — любая ошибка: показать, где именно, а не голое 'uuid'
                if not isinstance(e, (engine.StepError, ApiError, OSError)):
                    import traceback
                    logging.getLogger(__name__).exception('relay %s', x['id'])
                    fr = traceback.extract_tb(e.__traceback__)[-1]
                    e = engine.StepError(f'{type(e).__name__}: {e} ({Path(fr.filename).name}:{fr.lineno}, {fr.name})')
                say(f'ошибка: {e}')
                cur = store.relay(x['id']) or {}
                x.update(status='failed', error=str(e)[:300], log=cur.get('log') or [], stage=cur.get('stage') or x.get('stage'))
                if x.get('mode') in xb.ROUTED and cur.get('made'):
                    x['made'] = cur['made']
                store.save_relay(x)
                return {'id': x['id'], 'ok': False, 'message': str(e), 'log': lines}
            say('готово' if not res['bad'] else ('мост стоит, но ' + '; '.join(res['bad'])) if x.get('mode') in xb.ROUTED
                else 'проброс стоит, но нода с сервера не открывается')
            x.update(status='ok' if not res['bad'] else 'warn', error='', bad=res['bad'], stage='done', log=store.relay(x['id'])['log'])
            store.save_relay(x)
        msg = (f'Готово: клиенты подключаются к {x.get("address") or ip}:{x["listen"]}, трафик идёт на {x["target"]}:{x["target_port"]}'
               if not res['bad'] else f'Мост стоит, но: {"; ".join(res["bad"])}' if x.get('mode') in xb.ROUTED
               else f'Проброс стоит, но с сервера входа не открывается {", ".join(res["bad"])} — проверьте ноду')
        return {'id': x['id'], 'ok': not res['bad'], 'message': msg, 'log': lines}

    def no_foreign_sni(ip: str) -> None:
        from . import donor as dn
        if (who := dn.own_only(ip)):
            raise engine.StepError(f'мост такого вида прячется под чужой сайт, а здесь это запрещено ({who}): сервер могут заблокировать. '
                                   'Выберите вид моста со своим доменом')

    async def xray_run(x: dict, p: dict, say) -> dict:
        """Серверный роутинг: нода Remnawave на входе (Docker), профиль с REALITY и выходом в панели, проверка связи."""
        def ctx():
            pl, n, hosts, _nip, _dom = node_ctx(p, x['node_uuid'])
            return pl, n, hosts
        pl, n, hosts = await asyncio.to_thread(ctx)
        await asyncio.to_thread(no_foreign_sni, x['ip'])
        relay_say(x['id'], stage='node')
        secret = await asyncio.to_thread(pl.secret_key)
        image = await asyncio.to_thread(up.node_image, pl)
        await asyncio.to_thread(xb.install, relay_remote(x), secret, int(x.get('node_port') or 2222), int(x['listen']),
                                xb.env_panel_ips(p), say, image)
        if x.get('sni_auto'):  # SNI не задали — ищем один раз, при первой установке моста
            sni = await asyncio.to_thread(xb.find_sni, relay_remote(x), x['ip'], say, pl)
            if not sni:
                raise engine.StepError(xb.NO_SNI)
            x['sni_auto'] = False
            x['sni'] = sni
            store.save_relay({**store.relay(x['id']), 'sni': x['sni'], 'sni_auto': False})
        relay_say(x['id'], 'панель: профиль моста, служебный пользователь выхода, нода входа, хост, сквады', stage='panel')

        def setup():
            with engine.PANEL_LOCK:
                return xb.setup_panel(pl, x, n, hosts, say)
        made = await asyncio.to_thread(setup)
        x['reality'] = made.pop('reality')
        x['sni'] = made.pop('sni', None) or x['sni']  # SNI могли поменять в панели руками — показываем настоящий
        x['made'], x['hosts'] = made, made['hosts']
        store.save_relay({**store.relay(x['id']), 'made': made, 'hosts': made['hosts'], 'reality': x['reality'], 'sni': x['sni']})
        PC.drop(p['id'])
        relay_say(x['id'], 'жду, пока нода входа выйдет на связь с панелью', stage='check')
        ok = await asyncio.to_thread(xb.wait_connected, pl, made['node']) if made.get('node') else False
        bad = [] if ok else ['нода входа не вышла на связь с панелью за 2,5 минуты — проверьте, что порт API ноды '
                             f'{x.get("node_port") or 2222} открыт для панели']
        if ok:
            say('нода входа на связи с панелью')
        return {'bad': bad}

    async def relay_domain(x: dict, p: dict, say) -> None:
        """Имя входа — на домене группы (или зоне домена ноды-выхода), как у новых нод."""
        if x.get('domain'):
            return
        base = p.get('base_domain') or ''
        if not base:
            try:
                zones = await asyncio.to_thread(lambda: svc.cf_for(store, p).zone_names())
            except engine.StepError:
                zones = []
            hit = [z for z in zones if x['target'] == z or x['target'].endswith('.' + z)]
            base = max(hit, key=len) if hit else ''
        if not base:
            raise engine.StepError('не знаю, на каком домене назвать вход: задайте «домен для имён нод» в настройках группы')
        x['domain'] = (await svc.auto_domains(store, p, (x.get('loc') or x.get('country') or 'br').lower()[:2], 1, base=base))[0]
        x['address'] = x['domain']
        store.save_relay({**store.relay(x['id']), 'domain': x['domain'], 'address': x['domain']})
        say(f'имя входа: {x["domain"]}')

    async def bcloud_password(p: dict, ip: str = '', server_id=None) -> str:
        """Текущий пароль root сервера из Bobr Cloud (после переустановки он новый). Нет сервера или связи — ''."""
        try:
            srvs = await svc.own_servers(store, p)
        except Exception:  # noqa: BLE001 — Bobr Cloud не ответил: работаем с тем, что есть
            return ''
        srv = next((s for s in srvs if (server_id and int(s['id']) == int(server_id)) or (ip and s.get('ip') == ip)), None)
        return (srv or {}).get('root_password') or ''

    async def eg_site_check(r: engine.Remote, domain: str, say, tries: int = 6, port: int = 443) -> bool:
        from . import egames as egm
        for _ in range(tries):
            _, o = await asyncio.to_thread(r.run, egm.check_cmd(domain, port), 40)
            if 'EG_SITE_OK' in o:
                say(f'заглушка {domain} открывается через REALITY ✓')
                return True
            await asyncio.sleep(15)
        return False

    async def eg_exit(x: dict, p: dict, say) -> None:
        """Выход (нода моста) — на чистый сервер как в eGames: сервер, профиль, хост, сквады."""
        from . import egames as egm
        from . import sshaccess
        pl, n, _hosts, nip, dom = await asyncio.to_thread(node_ctx, p, x['node_uuid'])
        if not dom or not nip:
            raise engine.StepError('у ноды-выхода нет домена или IP — не знаю, на что выпускать сертификат')
        ssh = node_ssh(p['id'], x['node_uuid'], n['address'])
        pw = await bcloud_password(p, nip)
        if pw and (not ssh or ((ssh.get('user') or 'root') == 'root' and ssh.get('password') != pw)):
            ssh = {'user': 'root', 'port': int((ssh or {}).get('port') or 22), 'password': pw, 'key': (ssh or {}).get('key', ''),
                   'key_file': (ssh or {}).get('key_file', ''), 'sudo_password': ''}
            store.set(f'node_ssh:{p["id"]}:{x["node_uuid"]}', json.dumps(ssh))
            say('выход: пароль root взят из Bobr Cloud (сервер переустанавливали — он новый)')
        if not ssh:
            raise engine.StepError('нет доступа по SSH к ноде-выходу — укажите его на её странице')
        r = engine.Remote({'ip': nip, **sshaccess.to_node(ssh, runner.bot_key()[0]), 'known_hosts': runner.known_hosts()}, None)
        cf = svc.cf_for(store, p)
        await asyncio.to_thread(cf.upsert_a, dom, nip, say)
        await asyncio.to_thread(engine.wait_dns, dom, nip, say, 600, 15, cf)
        secret = await asyncio.to_thread(pl.secret_key)
        try:
            image = await asyncio.to_thread(up.node_image, pl)  # версия ноды — под ветку панели, не :latest
            await asyncio.to_thread(egm.install, r, dom, p['email'], secret, int(p.get('node_port') or 2222), xb.env_panel_ips(p), say,
                                    [xb.SS_PORT], 443, image)
        except engine.StepError as e:  # «выход:» — страница моста по этой метке спросит пароль именно выхода
            raise engine.StepError(f'выход {dom}: {e}') from None

        def setup():
            with engine.PANEL_LOCK:
                return egm.setup_exit(pl, n, nip, dom, int(p.get('node_port') or 2222), x.get('exit_reality'), say, _hosts)
        made = await asyncio.to_thread(setup)
        store.save_relay({**store.relay(x['id']), 'exit_reality': made['reality']})
        x['exit_reality'] = made['reality']
        PC.drop(p['id'])
        say('жду, пока выход выйдет на связь с панелью')
        if not await asyncio.to_thread(xb.wait_connected, pl, x['node_uuid'], 240):
            raise engine.StepError('выход не вышел на связь с панелью за 4 минуты — откройте его в панели')
        if not await eg_site_check(r, dom, say):
            say('выход на связи, но заглушка через REALITY пока не открылась — проверьте ноду в панели')
        say('выход готов')

    async def eg_run(x: dict, p: dict, say) -> dict:
        """Мост «как в eGames»: (выход — нода eGames), вход — нода eGames с REALITY «под себя» на своём домене,
        до выхода — Shadowsocks на отдельный inbound, российские сайты — со входа напрямую."""
        from . import egames as egm
        _pl0, n0, _h0, _nip0, _dom0 = await asyncio.to_thread(node_ctx, p, x['node_uuid'])
        down = not n0.get('isConnected')
        if down or (x.get('exit_egames') and not x.get('exit_done')):
            if down:  # выход не на связи (сервер переустановили начисто) — ставим его сами, без отдельной кнопки
                say(f'выход {n0["name"]} не на связи с панелью — ставлю на него ноду как в eGames')
                x['exit_egames'] = True
                store.save_relay({**store.relay(x['id']), 'exit_egames': True})
            relay_say(x['id'], 'выход: ставлю ноду как в eGames', stage='exit')
            await eg_exit(x, p, say)
            x['exit_done'] = True
            store.save_relay({**store.relay(x['id']), 'exit_done': True})
        else:
            say(f'выход {n0["name"]} на связи с панелью — его не трогаю')
        await relay_domain(x, p, say)
        relay_say(x['id'], stage='node')

        def ctx():
            pl, n, hosts, _nip, _dom = node_ctx(p, x['node_uuid'])
            return pl, n, hosts
        pl, n, hosts = await asyncio.to_thread(ctx)
        cf = svc.cf_for(store, p)
        await asyncio.to_thread(cf.upsert_a, x['domain'], x['ip'], say)
        await asyncio.to_thread(engine.wait_dns, x['domain'], x['ip'], say, 600, 15, cf)
        secret = await asyncio.to_thread(pl.secret_key)
        r = relay_remote(x)
        image = await asyncio.to_thread(up.node_image, pl)
        await asyncio.to_thread(egm.install, r, x['domain'], p['email'], secret, int(x.get('node_port') or 2222),
                                xb.env_panel_ips(p), say, (), int(x.get('listen') or 443), image)
        relay_say(x['id'], 'панель: профиль моста, Shadowsocks до выхода, служебный пользователь, нода входа, хост', stage='panel')

        def setup():
            with engine.PANEL_LOCK:
                return xb.setup_panel(pl, {**x, 'sni': x['domain'], 'hop': x.get('hop') or 'ss'}, n, hosts, say)
        made = await asyncio.to_thread(setup)
        x['reality'] = made.pop('reality')
        made.pop('sni', None)
        x.update(made=made, hosts=made['hosts'], sni=x['domain'], hop=x.get('hop') or 'ss')
        store.save_relay({**store.relay(x['id']), 'made': made, 'hosts': made['hosts'], 'reality': x['reality'],
                          'sni': x['domain'], 'hop': x['hop']})
        PC.drop(p['id'])
        relay_say(x['id'], 'жду, пока вход выйдет на связь с панелью', stage='check')
        ok = await asyncio.to_thread(xb.wait_connected, pl, made['node'], 240) if made.get('node') else False
        bad = [] if ok else ['нода входа не вышла на связь с панелью за 4 минуты — откройте её в панели']
        if ok:
            say('вход на связи с панелью')
            if not await eg_site_check(r, x['domain'], say, port=int(x.get('listen') or 443)):
                bad.append('вход на связи, но заглушка через REALITY не открылась — посмотрите ноду входа')
            ss = made.get('ss') or {}
            if ss.get('address') and ss.get('port'):
                o = ''
                for _ in range(6):  # выход перезапускает Xray с новым inbound — даём ему до минуты
                    _, o = await asyncio.to_thread(r.run, f"timeout 6 bash -c 'echo > /dev/tcp/$0/$1' {shlex.quote(str(ss['address']))} {int(ss['port'])} "
                                                          '&& echo SS_OPEN || echo SS_CLOSED', 30)
                    if 'SS_OPEN' in o:
                        break
                    await asyncio.sleep(10)
                if 'SS_OPEN' in o:
                    say(f'порт Shadowsocks {ss["port"]} на выходе открыт со входа ✓')
                else:
                    bad.append(f'со входа не открывается порт {ss["port"]} на выходе ({ss["address"]}) — нода-выход не запущена или порт закрыт; '
                               'если сервер выхода чистый — «Переустановить выход как в eGames»')
        return {'bad': bad}

    async def vision_run(x: dict, p: dict, say) -> dict:
        """Вход на встроенном скрипте бота: домен в Cloudflare, VLESS TCP TLS Vision с сертификатом, затем профиль
        моста (этот же inbound + выход на ноду) и нода входа в панели."""
        from . import sshaccess
        from .runner import cf_token_of

        def ctx():
            pl, n, hosts, _nip, _dom = node_ctx(p, x['node_uuid'])
            return pl, n, hosts
        pl, n, hosts = await asyncio.to_thread(ctx)
        await relay_domain(x, p, say)
        relay_say(x['id'], stage='node')
        r = relay_remote(x)
        _, out = await asyncio.to_thread(r.run, xb.vision_prep_cmd(), 120)
        secret = await asyncio.to_thread(pl.secret_key)
        node = {'name': x.get('remark') or x['domain'], 'ip': x['ip'], 'domain': x['domain'], 'country': x.get('country') or '',
                **sshaccess.to_node(x['ssh'], runner.bot_key()[0]), 'known_hosts': runner.known_hosts(),
                'traffic_control': p.get('traffic_control', True)}
        pconf = {**p, 'cf_token': cf_token_of(store, p), 'ssh_pubkey': runner.pubkeys(p), 'skip_panel': True, 'secret_key': secret}
        say('ставлю вход встроенным скриптом: DNS, сертификат, VLESS TCP TLS Vision (5–10 минут)')
        logdir = Path(data_dir) / 'logs'
        logdir.mkdir(parents=True, exist_ok=True)
        with open(logdir / f'relay-{x["id"]}.log', 'a', encoding='utf-8') as lf:
            await asyncio.to_thread(engine.deploy, node, pconf, lf, say, lambda st: None)
        base_cfg = await asyncio.to_thread(xb.vision_base, r, x['domain'])
        relay_say(x['id'], 'панель: профиль моста на Vision, служебный пользователь выхода, нода входа, хост', stage='panel')

        def setup():
            with engine.PANEL_LOCK:
                return xb.setup_panel(pl, {**x, 'base_cfg': base_cfg}, n, hosts, say)
        made = await asyncio.to_thread(setup)
        made.pop('reality', None)
        made.pop('sni', None)
        x['made'], x['hosts'], x['sni'] = made, made['hosts'], x['domain']
        store.save_relay({**store.relay(x['id']), 'made': made, 'hosts': made['hosts'], 'sni': x['domain']})
        PC.drop(p['id'])
        relay_say(x['id'], 'жду, пока вход выйдет на связь с панелью и пройдёт проверку скрипта', stage='check')
        ok = await asyncio.to_thread(xb.wait_connected, pl, made['node'], 240) if made.get('node') else False
        bad = [] if ok else ['нода входа не вышла на связь с панелью за 4 минуты — откройте её в панели']
        if ok:
            say('вход на связи с панелью')
            for _ in range(6):
                _, o = await asyncio.to_thread(r.run, 'bash /opt/remnanode/installer.sh --check >/dev/null 2>&1; echo rc=$?', 300)
                if 'rc=0' in o:
                    say('проверка встроенного скрипта пройдена ✓')
                    break
                await asyncio.sleep(20)
            else:
                bad.append('вход на связи, но проверка встроенного скрипта не прошла — посмотрите ноду входа')
        return {'bad': bad}

    async def xray_remove(x: dict, p: dict | None, log) -> None:
        """Убрать мост с роутингом: панель (хосты, нода, профиль, сквады, служебный пользователь) и контейнер на входе."""
        if p and x.get('made'):
            in_use = any(o['id'] != x['id'] and o.get('mode') in xb.ROUTED and o.get('node_uuid') == x['node_uuid']
                         and o.get('pid') == x['pid'] for o in store.relays())

            def td():
                with engine.PANEL_LOCK:
                    xb.teardown_panel(panel_of(p), x['made'], in_use, log, xb.entry_names(x))
            await asyncio.to_thread(td)
            PC.drop(p['id'])
        if x.get('ip') and x.get('mode') == 'egames':
            _, out = await asyncio.to_thread(relay_remote(x).run, xb.stop_cmd(), 120)
            log('нода на входе остановлена' if 'XB_STOPPED' in out else 'сервер входа: ' + engine.strip_ansi(out).strip()[-160:])
            if p and x.get('domain'):
                try:
                    await asyncio.to_thread(svc.cf_for(store, p).delete_a, x['domain'], x['ip'], log)
                except engine.StepError as e:
                    log(f'Cloudflare: {e}')
        elif x.get('ip') and x.get('mode') == 'vision':
            await asyncio.to_thread(rl.convert, relay_remote(x), x.get('domain') or '', log)
            if p and x.get('domain'):
                from .runner import cf_token_of
                tok = cf_token_of(store, p)
                if tok:
                    try:
                        await asyncio.to_thread(engine.Cloudflare(tok).delete_a, x['domain'], x['ip'], log)
                    except engine.StepError as e:
                        log(f'Cloudflare: {e}')
        elif x.get('ip'):
            _, out = await asyncio.to_thread(relay_remote(x).run, xb.stop_cmd(), 120)
            log('нода на входе остановлена' if 'XB_STOPPED' in out else 'сервер входа: ' + engine.strip_ansi(out).strip()[-160:])

    def relay_start(x: dict, p: dict, wait: bool = False) -> None:
        """Установка в фоне — страница входа показывает этапы и журнал."""
        async def go():
            try:
                await relay_run(x, p, x['ip'], wait=wait)
            except Exception as e:  # noqa: BLE001
                logging.getLogger(__name__).exception('relay %s', x['id'])
                relay_say(x['id'], f'ошибка: {e}', status='failed', error=str(e)[:300])
        relay_tasks[x['id']] = asyncio.get_running_loop().create_task(go())

    @r.post('/api/relays/{rid}/apply')
    async def relay_apply(request):
        """Повторить установку (можно с новым доступом по SSH)."""
        from . import sshaccess
        x = relay_or_404(request.match_info['rid'], request)
        b = await body(request)
        if any(str(b.get(k) or '').strip() for k in ('user', 'port', 'password', 'key', 'key_text', 'sudo_password')):
            try:
                x['ssh'] = sshaccess.clean(b, x.get('ssh'), runner.keydir)
            except ValueError as e:
                raise ApiError(str(e)) from None
            if x['ssh'].get('key') == 'bot':
                no_foreign_bot_key(request, {'key': 'bot'}, store.profile(x['pid']), x['ip'])
        if b.get('background'):
            store.save_relay({**x, 'status': 'installing', 'stage': 'ssh', 'error': '',
                              'log': [time.strftime('%H:%M:%S ') + 'переустановка']})
            relay_start(x, store.profile(x['pid']))
            return J({'id': x['id'], 'ok': True, 'pending': True, 'message': 'Ставлю — ход на этой странице'})
        return J(await relay_run(x, store.profile(x['pid']), x['ip']))

    @r.post('/api/relays/{rid}/exit-egames')
    async def relay_exit_egames(request):
        """Переустановить и выход моста нодой как в eGames (сервер выхода чистый), затем повторить установку входа."""
        x = relay_or_404(request.match_info['rid'], request)
        if x.get('mode') != 'egames':
            raise ApiError('Сначала переделайте мост «как в eGames»')
        p = store.profile(x['pid'])
        _pl, n, _h, _nip, dom = await asyncio.to_thread(node_ctx, p, x['node_uuid'])
        if not dom:
            raise ApiError('У ноды-выхода в панели адрес — IP, а ноде eGames нужен домен: задайте его на странице ноды')
        if not p.get('email'):
            raise ApiError("Сертификату Let's Encrypt нужен e-mail — укажите его в настройках группы")
        x.update(exit_egames=True, status='installing', stage='ssh', error='',
                 log=(x.get('log') or [])[-20:] + [time.strftime('%H:%M:%S ') + 'переустановка выхода и входа'])
        x.pop('exit_done', None)
        store.save_relay(x)
        relay_start(x, p)
        return J({'id': x['id'], 'ok': True, 'pending': True, 'message': 'Ставлю выход, потом вход — ход на этой странице'})

    @r.post('/api/relays/{rid}/ssh-retry')
    async def relay_ssh_retry(request):
        """Новый пароль SSH сервера входа: проверить вход и, если пускает, продолжить установку."""
        from . import sshaccess
        x = relay_or_404(request.match_info['rid'], request)
        b = await body(request)
        if not str(b.get('password') or '').strip():
            raise ApiError('Введите пароль')
        try:
            new = sshaccess.clean({'user': b.get('user'), 'port': b.get('port'), 'password': b['password']}, x.get('ssh'), runner.keydir)
        except ValueError as e:
            raise ApiError(str(e)) from None
        if b.get('forget'):
            engine.forget_host(runner.known_hosts(), x['ip'], int(new.get('port') or 22))

        def check():
            rc, out = relay_remote({'ip': x['ip'], 'ssh': new, 'pid': x['pid']}).run('id -u', 25)
            return rc == 0
        try:
            if not await asyncio.to_thread(check):
                return J({'ok': False, 'message': 'Вход есть, но команды не выполняются — нужен root'})
        except engine.StepError as e:
            return J({'ok': False, 'message': f'SSH: {e}'})
        x['ssh'] = new
        for o in store.relays():  # доступ общий у всех входов сервера
            if o['ip'] == x['ip'] and o['id'] != x['id']:
                store.save_relay({**o, 'ssh': new})
        store.save_relay({**x, 'status': 'installing', 'stage': 'ssh', 'error': '',
                          'log': (x.get('log') or [])[-20:] + [time.strftime('%H:%M:%S ') + 'новый пароль SSH принят — продолжаю']})
        relay_start(x, store.profile(x['pid']))
        return J({'ok': True, 'pending': True, 'message': 'Пароль подошёл — продолжаю установку'})

    @r.post('/api/relays/{rid}/check')
    async def relay_check(request):
        """Где рвётся мост: вход → нода (с сервера входа), бот → вход (из-за рубежа), чекеры в России → вход и → нода.
        Везде — TCP и TLS-рукопожатие с SNI домена ноды, как у клиента."""
        import ssl
        from . import checker as ck
        x = relay_or_404(request.match_info['rid'], request)
        if not x.get('ip'):
            raise ApiError('Сервер входа ещё создаётся')
        sni = x['target'] if not engine.is_ip(x['target']) else ''
        esni = x.get('sni') if x.get('mode') in xb.ROUTED else sni   # что видит ТСПУ у входа: SNI самого входа
        items_entry = [('node', x['target'], int(x['target_port']), sni)]
        items_ru = [('entry', x['ip'], int(x['listen']), esni), ('node', x['target'], int(x['target_port']), sni)]
        out: dict = {'sni': sni, 'entry_sni': esni, 'mode': x.get('mode', 'haproxy'), 'entry': x.get('address') or x['ip'], 'listen': x['listen'], 'target': x['target'],
                     'target_port': x['target_port'], 'from_entry': None, 'from_bot': None, 'checkers': []}

        async def from_entry():
            try:
                _, o = await asyncio.to_thread(relay_remote(x).run, rl.probe_cmd(items_entry), 60)
                out['from_entry'] = rl.parse_probe(o).get('node') or {'error': 'нет ответа проверки'}
            except engine.StepError as e:
                out['from_entry'] = {'error': str(e)[:200]}

        async def from_bot():
            ctx = ssl.create_default_context()
            try:
                _, w = await asyncio.wait_for(asyncio.open_connection(x['ip'], int(x['listen']), ssl=ctx,
                                                                      server_hostname=esni or None), 12)
                w.close()
                out['from_bot'] = {'tcp': 'ok', 'tls': 'ok'}
            except ssl.SSLCertVerificationError:
                out['from_bot'] = {'tcp': 'ok', 'tls': 'cert'}
            except (asyncio.TimeoutError, TimeoutError):
                out['from_bot'] = {'tcp': '?', 'tls': 'stall'}
            except (OSError, ssl.SSLError) as e:
                out['from_bot'] = {'tcp': 'fail' if isinstance(e, ConnectionRefusedError) else '?', 'tls': 'fail', 'error': str(e)[:120]}

        async def from_checker(ch):
            row = {'id': ch['id'], 'name': ch.get('name', ''), 'region': ch.get('region', '')}
            try:
                path, _, kh = mon().keyfiles()
                _, o = await asyncio.to_thread(ck.remote(ch, path, kh).run, rl.probe_cmd(items_ru), 60)
                row.update(rl.parse_probe(o))
            except (engine.StepError, OSError) as e:
                row['error'] = str(e)[:160]
            out['checkers'].append(row)

        cks = [ch for ch in store.checkers() if ch.get('status') == 'running'] if monitor is not None else []
        await asyncio.gather(from_entry(), from_bot(), *[from_checker(ch) for ch in cks])
        out['checkers'].sort(key=lambda r: r['id'])
        out['verdict'] = rl.verdict(out)
        return J(out)

    @r.post('/api/relays/{rid}/to-xray')
    async def relay_to_xray(request):
        """Откатить проброс (HAProxy и копии хостов) и поставить на тот же сервер мост с серверным роутингом."""
        x = relay_or_404(request.match_info['rid'], request)
        b = await body(request)
        target = b.get('mode') or 'xray'
        if target not in xb.ROUTED or x.get('mode') == target:
            raise ApiError('Мост уже такого вида')
        p = store.profile(x['pid'])
        sni = ''
        if target == 'xray':
            try:
                sni = xb.clean_sni(b['sni']) if b.get('sni') else ''
                x['sni_auto'] = not b.get('sni')
                await asyncio.to_thread(no_foreign_sni, x['ip'])
            except (ValueError, engine.StepError) as e:
                raise ApiError(str(e)) from None
        elif target == 'egames' and not p.get('email'):
            raise ApiError("Сертификату Let's Encrypt нужен e-mail — укажите его в настройках группы")
        elif target == 'vision' and not (p.get('outgoing_ips') and p.get('email')):
            raise ApiError('Встроенному скрипту нужны IP панели и e-mail для сертификата — заполните их в настройках группы')
        if any(o['id'] != x['id'] and o['ip'] == x['ip'] for o in store.relays()):
            raise ApiError('На этом сервере есть и другие входы — уберите их сначала: серверному роутингу нужен сервер целиком')
        lines: list[str] = []
        if x.get('mode') in xb.ROUTED and x.get('made') and p:  # прежний мост с роутингом — убрать из панели
            try:
                await asyncio.to_thread(xb.teardown_panel, panel_of(p), x['made'], True, lines.append, xb.entry_names(x))
            except engine.StepError as e:
                raise ApiError(f'Панель: {e}') from None
            x.pop('made', None)
            x.pop('reality', None)
        elif x.get('hosts') and p:
            try:
                await asyncio.to_thread(rl.delete_hosts, panel_of(p), x['hosts'], lines.append)
            except engine.StepError as e:
                raise ApiError(f'Панель: {e}') from None
        stamp = time.strftime('%H:%M:%S ')
        if target == 'egames':
            x['hop'] = 'ss'
            x['exit_egames'] = bool(b.get('exit_egames'))
            x.pop('exit_done', None)
            if x['exit_egames']:
                _pl, _n, _h, _nip, _dom = await asyncio.to_thread(node_ctx, p, x['node_uuid'])
                if not _dom:
                    raise ApiError('У ноды-выхода в панели адрес — IP, а ноде eGames нужен домен: задайте его на странице ноды')
                if not node_ssh(p['id'], x['node_uuid'], _n['address']):
                    raise ApiError('Чтобы переустановить выход, нужен доступ по SSH к нему — укажите его на странице ноды')
        x.update(mode=target, sni=sni, node_port=int(p.get('node_port') or 2222), hosts=[], status='installing', stage='ssh',
                 error='', bad=[], country=(x.get('loc') or '')[:2].upper(),
                 remark=x['remark'].replace('🇷🇺 ', '') if x.get('remark', '').startswith('🇷🇺') else x.get('remark', ''),
                 log=[stamp + 'прежний мост убран из панели, на сервере он снимется при установке'] + [stamp + t for t in lines])
        store.save_relay(x)
        relay_start(x, p)
        return J({'id': x['id'], 'ok': True, 'pending': True, 'message': 'Переделываю мост — ход на его странице'})

    @r.post('/api/relays/{rid}/hop')
    async def relay_hop(request):
        """Как вход ходит на выход: VLESS через inbound клиентов выхода или отдельный Shadowsocks (как в eGames).
        Меняется только панель — сервер входа не переустанавливается."""
        x = relay_or_404(request.match_info['rid'], request)
        b = await body(request)
        hop = b.get('hop')
        if hop not in ('ss', 'vless'):
            raise ApiError('Связь: ss или vless')
        if x.get('mode') not in xb.ROUTED or not x.get('made') or x.get('status') not in ('ok', 'warn'):
            raise ApiError('Связь с выходом меняется у готового моста с роутингом')
        if (x.get('hop') or 'vless') == hop:
            raise ApiError('Мост уже так связан с выходом')
        p = store.profile(x['pid'])
        lines: list[str] = []

        def run():
            pl, n, hosts, _nip, _dom = node_ctx(p, x['node_uuid'])
            base = xb.vision_base(relay_remote(x), x['domain']) if x['mode'] == 'vision' else None
            with engine.PANEL_LOCK:
                if hop == 'vless' and (x['made'] or {}).get('ss'):
                    xb.remove_ss_exit(pl, x['made']['ss'], lines.append)
                return xb.setup_panel(pl, {**x, 'hop': hop, **({'base_cfg': base} if base else {})}, n, hosts, lines.append)
        try:
            made = await asyncio.to_thread(run)
        except engine.StepError as e:
            raise ApiError(f'Не получилось: {e}') from None
        made.pop('reality', None)
        made.pop('sni', None)
        stamp = time.strftime('%H:%M:%S ')
        x.update(hop=hop, made=made, hosts=made['hosts'], log=(x.get('log') or [])[-20:] + [stamp + t for t in lines])
        store.save_relay(x)
        PC.drop(p['id'])
        return J({'ok': True, 'log': lines, 'message': 'Готово: вход ходит на выход по ' +
                  ('Shadowsocks, российские сайты — напрямую' if hop == 'ss' else 'VLESS через inbound клиентов выхода') +
                  '. Подписку клиентам обновлять не нужно.'})

    @r.post('/api/relays/{rid}/forget-hostkey')
    async def relay_forget(request):
        x = relay_or_404(request.match_info['rid'], request)
        engine.forget_host(runner.known_hosts(), x['ip'], int((x.get('ssh') or {}).get('port') or 22))
        if x.get('exit_egames') and not x.get('exit_done'):  # выход тоже переустанавливают — и его ключ
            for hh in {x['target'], resolve(x['target']) if not engine.is_ip(x['target']) else ''} - {''}:
                engine.forget_host(runner.known_hosts(), hh)
        return J({'ok': True, 'message': 'Ключ забыт — при следующем входе бот запомнит новый'})

    @r.delete('/api/relays/{rid}')
    async def relay_delete(request):
        """Убрать вход: с сервера (остальные входы сервера остаются) и его хосты из панели.
        force — если до сервера не достучаться, убрать хотя бы из бота и панели."""
        x = relay_or_404(request.match_info['rid'], request)
        force = request.query.get('force') == '1'
        p = store.profile(x['pid'])
        lines: list[str] = []
        drop_server = request.query.get('server') == '1' and x.get('server_id') and p
        if not x.get('ip'):  # сервер под мост ещё создаётся — проброса нигде нет
            store.delete_relay(x['id'])
            bridge_kick()
            if drop_server:
                try:
                    await bcloud_from(store, buyer_of(store, p)).delete(int(x['server_id']))
                    lines.append('сервер удалён в Bobr Cloud')
                except BcloudError as e:
                    lines.append(f'Bobr Cloud: {e}')
            return J({'ok': True, 'message': 'Вход убран', 'log': lines})
        lock = relay_locks.setdefault(x['ip'], asyncio.Lock())
        if x.get('mode') in xb.ROUTED:
            async with lock:
                store.delete_relay(x['id'])
                bridge_kick()
                try:
                    await xray_remove(x, p, lines.append)
                except (engine.StepError, OSError) as e:
                    if not force:
                        store.save_relay(x)
                        return J({'ok': False, 'ssh_error': True, 'message': f'Сервер: {e}', 'detail': f'Сервер: {e}'}, status=400)
                    lines.append(f'сервер: {e} — убираю только из бота и панели')
                    if p and x.get('made'):
                        try:
                            await asyncio.to_thread(xb.teardown_panel, panel_of(p), x['made'], False, lines.append, xb.entry_names(x))
                        except engine.StepError as e2:
                            lines.append(f'панель: {e2}')
                if drop_server:
                    try:
                        await bcloud_from(store, buyer_of(store, p)).delete(int(x['server_id']))
                        lines.append('сервер удалён в Bobr Cloud')
                    except BcloudError as e:
                        lines.append(f'Bobr Cloud: {e} — удалите сервер сами')
            return J({'ok': True, 'message': 'Мост убран' + (' и сервер удалён' if any('удалён в Bobr' in t for t in lines) else ''), 'log': lines})
        async with lock:
            store.delete_relay(x['id'])
            bridge_kick()
            rest = [o for o in store.relays() if o['ip'] == x['ip']]
            try:
                if rest:
                    await relay_sync(x['ip'], lines.append, closed=[] if any(o['listen'] == x['listen'] for o in rest) else [x['listen']])
                else:
                    await asyncio.to_thread(rl.remove, relay_remote(x), [x['listen']], lines.append)
            except engine.StepError as e:
                if not force:
                    store.save_relay(x)  # вернуть: на сервере проброс ещё стоит
                    return J({'ok': False, 'ssh_error': True, 'message': f'Сервер: {e}', 'detail': f'Сервер: {e}'}, status=400)
                lines.append(f'сервер: {e} — убираю только из бота и панели')
            if p and x.get('hosts'):
                try:
                    await asyncio.to_thread(rl.delete_hosts, panel_of(p), x['hosts'], lines.append)
                except engine.StepError as e:
                    lines.append(f'панель: {e}')
            if drop_server and not rest:  # на сервере больше нет входов — удалить и его, чтобы не платить
                try:
                    await bcloud_from(store, buyer_of(store, p)).delete(int(x['server_id']))
                    lines.append('сервер удалён в Bobr Cloud')
                except BcloudError as e:
                    lines.append(f'Bobr Cloud: {e} — удалите сервер сами')
        return J({'ok': True, 'message': 'Вход убран' + (' и сервер удалён' if any('удалён' in t for t in lines) else ''), 'log': lines})

    bot_ip_seen: dict = {}

    def bot_ip() -> str:
        """Адрес, с которого бот ходит на серверы (раз в час); не узнал — ''."""
        if time.time() - bot_ip_seen.get('at', 0) > 3600:
            v = ''
            try:
                v = httpx.get('https://api.ipify.org', timeout=6).text.strip()
            except httpx.HTTPError:
                pass
            bot_ip_seen.update(at=time.time(), ip=v if engine.is_ip(v) else '')
        return bot_ip_seen['ip']

    def ssh_hint(err: str) -> str:
        """«Connection refused»: пароль тут ни при чём — сервер не дал боту даже начать вход."""
        if 'Connection refused' not in err:
            return ''
        me = bot_ip()
        return ('Пароль здесь ни при чём: сервер сразу закрыл соединение. Если с вашего компьютера вход на этот порт работает, значит, на сервере '
                f'заблокирован адрес бота{" " + me if me else ""} — чаще всего это fail2ban. '
                + (f'Зайдите на сервер и выполните: fail2ban-client unban {me}; fail2ban-client set sshd addignoreip {me}. ' if me else '')
                + 'Такая блокировка обычно временная: возможно, хватит повторить задачу. Не поможет — проверьте порт SSH и фаервол')

    async def ssh_check(ip: str, acc: dict) -> dict:
        """Войти на сервер с этим доступом и проверить права root: {ok, message}."""
        from . import sshaccess
        node = {'ip': ip, **sshaccess.to_node(acc, runner.bot_key()[0]), 'known_hosts': runner.known_hosts()}

        def check():
            rr = engine.Remote(node, None)
            rc, out = rr.run('id -u', 25)
            return rc == 0 and out.strip().splitlines()[-1:] == ['0'], out
        try:
            good, _out = await asyncio.to_thread(check)
            return {'ok': good, 'message': ('Вход по SSH работает, права root ' + ('через sudo' if acc['user'] != 'root' else 'есть'))
                    if good else 'Вход есть, но прав root нет — укажите пользователя root или пароль sudo'}
        except engine.StepError as e:
            why = await asyncio.to_thread(ssh_hint, str(e))
            return {'ok': False, 'message': f'SSH: {e}' + (f'. {why}' if why else '')}
        except Exception as e:  # noqa: BLE001
            return {'ok': False, 'message': f'SSH: {type(e).__name__}: {e}'}

    @r.post('/api/profiles/{pid}/nodes/{uuid}/ssh')
    async def panel_node_ssh(request):
        """Сохранить доступ по SSH (пароль, свой ключ или ключ бота, можно вместе; не-root — через sudo) и проверить вход."""
        from . import sshaccess
        p = profile_or_404(request.match_info['pid'], request)
        uuid, b = request.match_info['uuid'], await body(request)
        cur = runner.ssh_of(p['id'], uuid)
        if not cur:      # пароль известен из покупки или прежней установки: сменили только порт — вводить его заново не нужно
            n = await asyncio.to_thread(node_of, p, uuid)
            cur = node_ssh(p['id'], uuid, n['address'])
            if cur and not b.get('password'):      # этот пароль — только на сам сервер ноды
                b['ip'] = (bot_jobs_by_ip(p['id']).get(n['address']) or {}).get('ip') or n['address']
        try:
            new = sshaccess.clean(b, cur, runner.keydir)
        except ValueError as e:
            raise ApiError(str(e)) from None
        ip = str(b.get('ip') or '')
        if new.get('key') == 'bot':
            no_foreign_bot_key(request, {'key': 'bot'}, p, (bot_jobs_by_ip(p['id']).get(ip) or {}).get('ip') or ip)
        result = await ssh_check(ip, new) if ip else {'ok': True, 'message': 'Сохранено'}
        store.set(f'node_ssh:{p["id"]}:{uuid}', json.dumps(new))
        if result['ok'] and autopilot is not None:
            lk = f'ap:load:{p["id"]}:{uuid}'
            autopilot.put(lk, {k: v for k, v in autopilot.get(lk).items() if k not in ('error', 'error_at')})
        return J(result)

    def resolve(host: str) -> str:
        try:
            return socket.getaddrinfo(host, None, socket.AF_INET)[0][4][0]
        except (OSError, UnicodeError, IndexError):
            return ''

    @r.post('/api/profiles/{pid}/nodes/{uuid}/ip')
    async def panel_node_ip(request):
        """Перепривязка IP: mode bcloud — сменить в Bobr Cloud (платно, с баланса владельца), sync — взять уже сменённый
        из Bobr Cloud, manual — новый IP вручную. Дальше задача: Cloudflare, SSH, адрес в панели."""
        p = profile_or_404(request.match_info['pid'], request)
        uuid, b = request.match_info['uuid'], await body(request)
        mode = b.get('mode')
        if mode not in ('bcloud', 'sync', 'manual'):
            raise ApiError('Неизвестный способ')
        return J({'id': await reip_start(p, uuid, mode, str(b.get('ip') or ''), int(request['user']['id']))})

    async def reip_start(p: dict, uuid: str, mode: str, new_ip: str, uid: int, then_job: int | None = None) -> int:
        """Задача смены IP ноды; then_job — задача, которую повторить, когда нода переедет."""
        try:  # список нод — прямо из панели, не из кэша
            nodes = await asyncio.to_thread(lambda: panel_of(p).call('GET', '/api/nodes'))
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None
        n = next((x for x in nodes if x['uuid'] == uuid), None)
        if not n:
            raise ApiError('Ноды нет в панели', 404)
        bd = bot_jobs_by_ip(p['id']).get(n['address']) or {}
        old = bd.get('ip') or (n['address'] if engine.is_ip(n['address']) else await asyncio.to_thread(resolve, n['address']))
        if not old:
            raise ApiError('Не знаю текущий IP ноды')
        new = ''
        if mode == 'manual':
            new = new_ip.strip()
            if not engine.is_ip(new) or ':' in new:
                raise ApiError('Новый IP: адрес IPv4, например 203.0.113.10')
            if new == old:
                raise ApiError('Это текущий IP ноды')
            if svc.tenant_group(store, p, admins):  # адрес задаёт пользователь: во внутреннюю сеть и на чужие серверы бота — нет
                from .diagnose import _public
                if not _public(new):
                    raise ApiError('Новый IP: нужен публичный адрес сервера')
                whose = svc.foreign_server(store, p['id'], new)
                if whose:  # ключ бота лежит на этом сервере — заходить туда из группы пользователя нельзя
                    raise ApiError(f'{new} — {whose}, а не сервер этой ноды. Проверьте адрес у хостера')
        elif not bd.get('server_id'):
            raise ApiError('Нода куплена не через бота — укажите новый IP вручную')
        ssh = node_ssh(p['id'], uuid, n['address'])
        if not ssh:
            raise ApiError('Укажите доступ по SSH к ноде — после смены IP бот проверяет вход')
        if any(j['status'] in ACTIVE and j['data'].get('kind') == 'reip' and j['data'].get('node_uuid') == uuid
               for j in store.jobs(200)):
            raise ApiError('Смена IP этой ноды уже идёт')
        doms = [bd['domain']] if bd.get('domain') else []
        if not engine.is_ip(n['address']) and n['address'] not in doms:
            doms.append(n['address'])
        data = {'kind': 'reip', 'mode': mode, 'node_uuid': uuid, 'name': n['name'], 'ip': old, 'old_ip': old, 'new_ip': new,
                'domain': (doms[0] if doms else n['name']), 'domains': doms, 'flag': '🔁', 'loc_name': n['name'],
                'spec': 'смена IP', 'ssh': ssh, 'server_id': bd.get('server_id'), 'buyer': bd.get('buyer'),
                'deploy_job': bd.get('_job'), **({'then_job': then_job} if then_job else {})}
        jid = store.add_job('reip-' + uuid[:8], p['id'], uid, data)
        await runner.render(jid, force=True)
        runner.start(jid)
        return jid

    @r.post('/api/profiles/{pid}/nodes/{uuid}/address-domain')
    async def panel_node_address(request):
        """Адрес ноды в панели: IP → домен (тогда при смене IP хватит A-записи)."""
        p = profile_or_404(request.match_info['pid'], request)
        uuid = request.match_info['uuid']

        def run():
            pl = panel_of(p)
            n = next((x for x in pl.call('GET', '/api/nodes') if x['uuid'] == uuid), None)
            if not n:
                raise ApiError('Ноды нет в панели', 404)
            dom = (bot_jobs_by_ip(p['id']).get(n['address']) or {}).get('domain')
            if not dom:
                raise ApiError('Домен ноды боту неизвестен')
            if resolve(dom) != n['address'] and engine.is_ip(n['address']):
                raise ApiError(f'{dom} сейчас указывает не на {n["address"]} — сначала исправьте DNS')
            pl.call('PATCH', '/api/nodes', {'uuid': uuid, 'address': dom})
            return dom
        dom = await asyncio.to_thread(run)
        return J({'ok': True, 'message': f'Адрес ноды в панели — {dom}'})

    @r.post('/api/profiles/{pid}/nodes/{uuid}/forget-hostkey')
    async def panel_node_forget(request):
        """Забыть ключ SSH сервера — после переустановки системы на ноде."""
        p = profile_or_404(request.match_info['pid'], request)
        ip = str((await body(request)).get('ip') or '').strip().lower()
        # адрес ноды в панели бывает и доменом (swe.example.com) — бот входит по нему, ключ записан под ним и под IP
        if not (re.fullmatch(r'[0-9a-f:.]{3,45}', ip) or re.fullmatch(r'(?=.{4,253}$)([a-z0-9-]{1,63}\.)+[a-z]{2,63}', ip)):
            raise ApiError('Неверный адрес')
        if not is_admin(request):  # пользователь забывает ключи только серверов своей группы
            uuid = request.match_info['uuid']
            nodes = await asyncio.to_thread(lambda: panel_of(p).call('GET', '/api/nodes'))
            n = next((x for x in nodes if x['uuid'] == uuid), None)
            known = {(bot_jobs_by_ip(p['id']).get(n['address']) or {}).get('ip'), n['address']} if n else set()
            if n and not engine.is_ip(n['address']):
                known.add(await asyncio.to_thread(resolve, n['address']))
            if ip not in known:
                raise ApiError('Это не адрес этой ноды')
        hosts = {ip}
        if not engine.is_ip(ip):
            try:
                hosts.add(await asyncio.to_thread(resolve, ip))
            except Exception:  # noqa: BLE001 — домен не резолвится: забудем хотя бы по имени
                pass
        for hh in hosts - {'', None}:
            engine.forget_host(runner.known_hosts(), hh)
        return J({'ok': True, 'message': 'Ключ забыт — при следующем входе бот запомнит новый'})

    @r.post('/api/profiles/{pid}/nodes/{uuid}/rollback')
    async def panel_node_rollback(request):
        """Убрать дополнения: нода и её хосты — обратно в исходный профиль (Psiphon/WARP на ноде остаются, но не нужны)."""
        p = profile_or_404(request.match_info['pid'], request)
        uuid = request.match_info['uuid']
        try:  # список нод — прямо из панели, не из кэша
            nodes = await asyncio.to_thread(lambda: panel_of(p).call('GET', '/api/nodes'))
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None
        n = next((x for x in nodes if x['uuid'] == uuid), None)
        if not n:
            raise ApiError('Ноды нет в панели', 404)
        bd = bot_jobs_by_ip(p['id']).get(n['address']) or {}
        data = {'kind': 'node', 'rollback': True, 'node_uuid': uuid, 'name': n['name'], 'ip': bd.get('ip') or n['address'],
                'domain': bd.get('domain') or n['name'], 'domains': [bd['domain']] if bd.get('domain') else [],
                'flag': '↩️', 'loc_name': n['name'], 'spec': 'убрать дополнения'}
        jid = store.add_job('node-' + uuid[:8], p['id'], int(request['user']['id']), data)
        await runner.render(jid, force=True)
        runner.start(jid)
        return J({'id': jid})

    def parse_entries(p: dict, b: dict, main_ip: str = '', allow_ips: bool = True, admin: bool = False) -> dict | None:
        """Несколько входов: {'auto': все IPv4 сервера, 'ips': адреса от хостера}. None — не нужно."""
        e = b.get('entries')
        if not e:
            return None
        if not isinstance(e, dict):
            raise ApiError('Несколько входов: неверный формат')
        raw = e.get('ips') or []
        ips = [x for x in (re.split(r'[\s,;]+', raw) if isinstance(raw, str) else raw) if isinstance(x, str) and x.strip()]
        ips = list(dict.fromkeys(x.strip() for x in ips))
        if ips and not allow_ips:
            raise ApiError('Дополнительные IP указывают только при установке на один сервер — здесь бот найдёт их сам')
        bad = [x for x in ips if not engine.public_v4(x)]
        if bad:
            raise ApiError('Дополнительные IP: нужны публичные IPv4 — ' + ', '.join(bad[:3]))
        if main_ip and main_ip in ips:
            raise ApiError(f'{main_ip} — основной IP сервера, его указывать не нужно')
        if len(ips) > 8:
            raise ApiError('Не больше 8 дополнительных IP')
        if not admin and svc.tenant_group(store, p, admins):  # ключ бота не должен попасть на чужие серверы
            for x in ips:
                whose = svc.foreign_server(store, p['id'], x)
                if whose:
                    raise ApiError(f'{x} — {whose}, а не этот сервер. Проверьте адрес у хостера')
        auto = bool(e.get('auto', True))
        if not auto and not ips:
            raise ApiError('Несколько входов: включите поиск IP на сервере или укажите адреса')
        own_sni = bool(e.get('own_sni'))
        from .runner import cf_token_of
        if own_sni and not cf_token_of(store, p):
            raise ApiError('Свои домены входов: нужен токен Cloudflare — общий в «Подключениях» или у группы')
        return {'auto': auto, 'ips': ips, **({'own_sni': True} if own_sni else {})}

    def parse_apply(p: dict, b: dict) -> tuple[dict, object, object, bool]:
        """Дополнения, порт и Final Mask из запроса; ApiError — если что-то не так или менять нечего."""
        try:
            extras = parse_extras(b)
            port = b.get('port')
            port = '' if port in (None, '') else (engine.public_port(port, int(p.get('node_port') or 2222)) or 443)
            fm = b.get('final_mask')
            fm = None if fm is None else (engine.final_mask(b.get('final_mask_json') or None) if fm else False)
        except engine.StepError as e:
            raise ApiError(str(e)) from None
        stealth = bool(b.get('stealth'))
        if stealth:  # уникальные настройки: порт, отпечаток и маску нода выберет сама
            port, fm = '', None
        if not extras and port == '' and fm is None and not stealth and not b.get('entries'):
            raise ApiError('Нечего менять')
        return extras, port, fm, stealth

    async def entries_for(p: dict, n: dict, b: dict, ent: dict) -> dict:
        """Входы для готовой ноды: как завернуть хосты в балансировщик (keep — хосты уже с тегами)."""
        mode = str(b.get('entries', {}).get('host_mode') or 'keep')
        if mode == 'keep':
            return {**ent, 'host': None}
        if mode not in ('normal', 'balancer'):
            raise ApiError('Несколько входов: выберите общий тег или балансировщик страны')
        cc = str(n.get('countryCode') or '').lower()
        cc = cc if re.fullmatch(r'[a-z]{2}', cc) and cc != 'xx' else ''
        e = b['entries']
        try:
            host = svc.host_options(cc or 'nodes', mode, e.get('tags'), str(e.get('balancer_tag') or ''),
                                    str(e.get('balancer_remark') or ''), e.get('balancer_template'))
        except ValueError as x:
            raise ApiError(str(x)) from None
        if host.get('mode') == 'balancer':
            loc = {'code': cc, 'name': svc.country_name({'code': cc}, 'en') or cc.upper(),
                   'flag': ''.join(chr(0x1F1E6 + ord(c) - 97) for c in cc)}
            lang = 'en' if e.get('remark_lang') == 'en' else 'ru'
            if lang == 'ru':
                try:  # русское название и флаг — как у локаций Bobr Cloud
                    L = next((x for x in (await svc.load_catalog(store, p)).get('locations', []) if x['code'] == cc), None)
                    loc.update({k: L[k] for k in ('name', 'flag') if L and L.get(k)})
                except Exception:  # noqa: BLE001 — Bobr Cloud не подключён: название по коду страны
                    pass
            host['balancer']['remark'] = svc.render_remark(host['balancer']['remark'], loc, '', '', 1, lang)
        return {**ent, 'host': host}

    async def node_apply(p: dict, n: dict, parsed, uid: int, entries: dict | None = None) -> int:
        """Задача «дополнения на ноде» для ноды n из панели; ApiError — почему нельзя."""
        extras, port, fm, stealth = parsed
        ssh = node_ssh(p['id'], n['uuid'], n['address'])
        if (extras or port != '' or stealth or entries) and not ssh:
            raise ApiError('нет доступа по SSH — без него Psiphon, WARP, XHTTP, порт и входы не поставить')
        bd = bot_jobs_by_ip(p['id']).get(n['address']) or {}
        data = {'kind': 'node', 'node_uuid': n['uuid'], 'name': n['name'], 'ip': bd.get('ip') or n['address'],
                'domain': bd.get('domain') or n['name'], 'domains': [bd['domain']] if bd.get('domain') else [],
                'flag': '🛠', 'loc_name': n['name'], 'spec': 'дополнения на ноде', 'ssh': ssh,
                'psiphon': extras.get('psiphon'), 'warp': extras.get('warp'), 'xhttp': extras.get('xhttp'), 'hy2': extras.get('hy2'),
                'port': port, 'final_mask': fm, **({'stealth': True, 'spec': 'уникальные настройки'} if stealth else {}),
                **({'entries': entries, 'spec': 'несколько входов'} if entries else {})}
        jid = store.add_job('node-' + n['uuid'][:8], p['id'], uid, data)
        await runner.render(jid, force=True)
        runner.start(jid)
        return jid

    @r.post('/api/profiles/{pid}/nodes/{uuid}/apply')
    async def panel_node_apply(request):
        """Задача «дополнения на ноде»: Psiphon/WARP (с переводом ноды в вариант профиля), порт, Final Mask."""
        p = profile_or_404(request.match_info['pid'], request)
        uuid, b = request.match_info['uuid'], await body(request)
        parsed = parse_apply(p, b)
        try:  # список нод — прямо из панели, не из кэша: применяем к ноде, какая она сейчас
            nodes = await asyncio.to_thread(lambda: panel_of(p).call('GET', '/api/nodes'))
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None
        n = next((x for x in nodes if x['uuid'] == uuid), None)
        if not n:
            raise ApiError('Ноды нет в панели', 404)
        entries = None
        if b.get('entries'):
            bd = bot_jobs_by_ip(p['id']).get(n['address']) or {}
            main = bd.get('ip') or (n['address'] if engine.is_ip(n['address']) else '')
            entries = await entries_for(p, n, b, parse_entries(p, b, main, True, is_admin(request)))
        try:
            return J({'id': await node_apply(p, n, parsed, uid_of(request), entries)})
        except ApiError as e:
            raise ApiError(str(e)[:1].upper() + str(e)[1:]) from None

    @r.post('/api/profiles/{pid}/nodes/apply-many')
    async def panel_nodes_apply(request):
        """То же сразу на нескольких нодах: задача на каждую; кого нельзя — в skipped с причиной."""
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        want = {u for u in (b.get('uuids') or []) if isinstance(u, str)}
        if not want:
            raise ApiError('Выберите ноды')
        if b.get('entries'):
            raise ApiError('Несколько входов включают на странице ноды — по одной')
        parsed = parse_apply(p, b)
        try:
            nodes = await asyncio.to_thread(lambda: panel_of(p).call('GET', '/api/nodes'))
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None
        busy = {j['data'].get('node_uuid') for j in store.active_jobs() if j['profile_id'] == p['id']}
        ids, skipped = [], []
        for n in nodes:
            if n['uuid'] not in want:
                continue
            if n['uuid'] in busy:
                skipped.append({'name': n['name'], 'why': 'по ноде уже идёт задача'})
                continue
            try:
                ids.append(await node_apply(p, n, parsed, uid_of(request)))
            except ApiError as e:
                skipped.append({'name': n['name'], 'why': str(e)})
        return J({'ids': ids, 'skipped': skipped})

    # ── перенос хостов между панелями ──
    @r.post('/api/hosts/export')
    async def hosts_export(request):
        """Набор хостов (с профилями и Xray JSON-шаблонами) из панели группы pid."""
        b = await body(request)
        p = profile_or_404(b.get('pid', 0), request)
        uuids = [u for u in (b.get('hosts') or []) if isinstance(u, str)]
        if not 1 <= len(uuids) <= 200:
            raise ApiError('Выберите хосты')
        try:
            return J(await asyncio.to_thread(engine.export_hosts, panel_of(p), uuids))
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None

    @r.post('/api/hosts/import')
    async def hosts_import(request):
        """Создать хосты в панели группы pid: из другой группы (from_pid + hosts), из набора JSON (bundle)
        или просто шаблон Xray JSON (template_name + template_json)."""
        b = await body(request)
        p = profile_or_404(b.get('pid', 0), request)
        squads = [x for x in (b.get('squads') or []) if isinstance(x, str)]
        mode = 'update' if b.get('template_mode') == 'update' else 'copy'
        lines: list[str] = []

        def run():
            if b.get('from_pid'):
                src = profile_or_404(b['from_pid'], request)
                uuids = [u for u in (b.get('hosts') or []) if isinstance(u, str)]
                if not uuids:
                    raise ApiError('Выберите хосты')
                bundle = engine.export_hosts(panel_of(src), uuids)
            elif b.get('template_json'):
                bundle = engine.template_bundle(str(b.get('template_name') or ''), b['template_json'])
            else:
                bundle = engine.check_bundle(b.get('bundle'))
            with engine.PANEL_LOCK:
                return engine.import_bundle(panel_of(p), bundle, squads, mode, lines.append)
        try:
            res = await asyncio.to_thread(run)
        except (engine.StepError, ApiError) as e:  # итог — на странице: что не так и что уже успели сделать
            PC.drop(p['id'])
            return J({'ok': False, 'error': str(e), 'log': lines})
        PC.drop(p['id'])
        PC.warm(p, force=True)
        return J({'ok': True, **res, 'log': lines})

    # ── новый роутинг хостов: присланные Xray JSON → в шаблоны выбранных хостов ──
    tpl_stage: dict[str, dict] = {}  # загруженные файлы до применения: id → {uid, at, name, json}; живут час

    @r.put('/api/hosts/templates/files')
    async def host_tpl_upload(request):
        """Один файл (JSON или zip с JSON) — сырым телом, имя в X-File-Name. Ответ: что внутри и к какому хосту подходит."""
        from . import hosttpl as ht
        p = profile_or_404(request.query.get('pid', 0), request)
        data = await read_body(request, ht.MAX_FILE)
        name = unquote(request.headers.get('X-File-Name', '') or 'config.json')[:200]
        try:
            files = ht.read_files(name, data)
        except engine.StepError as e:
            raise ApiError(str(e)) from None
        files.sort(key=lambda f: ht.sort_key(f['name']))
        try:
            hosts = await asyncio.to_thread(lambda: panel_of(p).call('GET', '/api/hosts'))
            tpls = {t['uuid']: t for t in await asyncio.to_thread(lambda: panel_of(p).templates())}
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None
        now, uid = time.time(), uid_of(request)
        for k in [k for k, v in tpl_stage.items() if now - v['at'] > 3600]:
            tpl_stage.pop(k, None)
        out = []
        for f, host in zip(files, ht.suggest(files, hosts, tpls)):
            fid = secrets.token_hex(8)
            tpl_stage[fid] = {'uid': uid, 'pid': p['id'], 'at': now, 'name': f['name'], 'json': f['json']}
            out.append({'id': fid, 'name': f['name'], 'suggest': host, **ht.summary(f['json'])})
        return J({'files': out})

    def tpl_backup_key(pid: int) -> str:
        return f'hosttpl:undo:{pid}'

    @r.post('/api/hosts/templates/apply')
    async def host_tpl_apply(request):
        """pairs: [{host, file}] — содержимое загруженных файлов в шаблоны этих хостов. Старое — в резерв для отката."""
        from . import hosttpl as ht
        b = await body(request)
        p = profile_or_404(b.get('pid', 0), request)
        uid, pairs = uid_of(request), []
        for x in b.get('pairs') or []:
            f = tpl_stage.get(str((x or {}).get('file') or ''))
            if not f or f['uid'] != uid or f['pid'] != p['id']:
                raise ApiError('Загруженные файлы устарели — загрузите их снова')
            pairs.append((str(x.get('host') or ''), f['name'], f['json']))
        if not 1 <= len(pairs) <= ht.MAX_FILES:
            raise ApiError('Выберите хост хотя бы для одного файла')
        lines: list[str] = []

        def run():
            with engine.PANEL_LOCK:
                return ht.apply(panel_of(p), pairs, lines.append)
        try:
            res, backup = await asyncio.to_thread(run)
        except engine.StepError as e:
            return J({'ok': False, 'error': str(e), 'log': lines})
        if backup:
            orig = rt_orig(p['id'])     # под набором роутинга теперь другие исходные правила
            for x in backup:
                orig.pop(x['uuid'], None)
            store.set(f'routing:orig:{p["id"]}', json.dumps(orig))
            store.set(tpl_backup_key(p['id']), json.dumps({'at': time.time(), 'who': audit.who_of(request['user']), 'items': backup}))
        for x in b.get('pairs') or []:
            tpl_stage.pop(str(x.get('file')), None)
        PC.drop(p['id'])
        return J({'ok': True, **res, 'log': lines, 'undo': bool(backup)})

    @r.get('/api/hosts/templates/undo')
    async def host_tpl_undo_info(request):
        p = profile_or_404(request.query.get('pid', 0), request)
        try:
            u = json.loads(store.get(tpl_backup_key(p['id'])) or 'null')
        except ValueError:
            u = None
        return J({'undo': {'at': u['at'], 'who': u.get('who', ''), 'templates': [x['name'] for x in u['items']]} if u else None})

    @r.post('/api/hosts/templates/undo')
    async def host_tpl_undo(request):
        """Вернуть шаблоны, какими они были до последнего обновления роутинга."""
        from . import hosttpl as ht
        b = await body(request)
        p = profile_or_404(b.get('pid', 0), request)
        try:
            u = json.loads(store.get(tpl_backup_key(p['id'])) or 'null')
        except ValueError:
            u = None
        if not u:
            raise ApiError('Возвращать нечего: обновлений роутинга ещё не было')
        lines: list[str] = []

        def run():
            with engine.PANEL_LOCK:
                return ht.restore(panel_of(p), u['items'], lines.append)
        try:
            n = await asyncio.to_thread(run)
        except engine.StepError as e:
            return J({'ok': False, 'error': str(e), 'log': lines})
        store.set(tpl_backup_key(p['id']), '')
        PC.drop(p['id'])
        return J({'ok': True, 'restored': n, 'log': lines})

    # ── набор «Россия напрямую»: правила клиентов и нод ──
    from . import routing as rt, shield as sh
    rt_busy: set = set()

    def rt_orig(pid: int) -> dict:
        try:
            return json.loads(store.get(f'routing:orig:{pid}') or '{}') or {}
        except ValueError:
            return {}

    def rt_seller_tpls(pid: int) -> set:
        return {ln.get('tpl') for x in store.upstreams(pid) for ln in x.get('links') or []}

    @r.get('/api/profiles/{pid}/routing')
    async def rt_get(request):
        p = profile_or_404(request.match_info['pid'], request)

        def look(pl):
            return rt.templates(pl, rt_seller_tpls(p['id'])), [{k: v for k, v in x.items() if k != 'config'} for x in sh.scan(pl)]
        try:
            snap, stale = await PC.snap(p, 'hosts', 'templates', 'nodes', 'profiles', fresh=bool(request.query.get('fresh')))
            tpls, profs = await asyncio.to_thread(look, snap)
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None
        return J({**rt.cfg(p), 'stale': stale, 'templates': tpls, 'seller_hosts': len(rt_seller_tpls(p['id'])), 'mihomo_links': len(mh_links(p['id'])),
                  'shield': sh.mode_of(p), 'profiles': profs, 'base': {'ru': len(rt.BASE['ru']), 'ipcheck': len(rt.BASE['ipcheck']), 'apple': len(rt.BASE['apple'])}})

    @r.post('/api/profiles/{pid}/routing')
    async def rt_set(request):
        """Настройки набора: {tpls, sellers, mihomo, apple, direct, proxy, block}. Применяется сразу ко всему выбранному."""
        p = profile_or_404(request.match_info['pid'], request)
        try:
            c = rt.clean(await body(request), p.get('routing') or {})
        except ValueError as e:
            raise ApiError(str(e)) from None
        was = rt.cfg(p)
        if set(c['tpls']) & rt_seller_tpls(p['id']):
            raise ApiError('Шаблоны продавцов обновляет их подписка — для них есть отдельный переключатель')
        if p['id'] in rt_busy:
            raise ApiError('Роутинг уже применяется — подождите', 409)
        rt_busy.add(p['id'])
        lines: list[str] = []
        orig = rt_orig(p['id'])

        def run():
            with engine.PANEL_LOCK:
                pl = panel_of(p)
                try:
                    res = rt.apply(pl, c, orig, lines.append)
                finally:        # часть могла записаться — исходные правила не теряем
                    store.set(f'routing:orig:{p["id"]}', json.dumps(orig))
                mode = sh.mode_of(p)
                if mode and c['proxy'] != was['proxy']:
                    sh.apply(pl, mode, c['proxy'], lines.append)
                return res
        try:
            try:
                res = await asyncio.to_thread(run)
            except engine.StepError as e:
                raise ApiError(f'Не применил: {e}') from None
            store.save_profile({**store.profile(p['id']), 'routing': {**c, 'tpls': [u for u in c['tpls'] if u not in res['gone']]}})
        finally:
            rt_busy.discard(p['id'])
        PC.drop(p['id'])
        sellers = 0
        if (c['sellers'] or was['sellers']) and upstreams is not None and c != was:
            for x in store.upstreams(p['id']):
                if x.get('links'):
                    sellers += 1
                    ups_bg(ups_run().refresh(x['id'], by_user=True))
        return J({'ok': True, **res, 'sellers_refresh': sellers, 'log': lines})

    @r.post('/api/profiles/{pid}/routing/where')
    async def rt_where(request):
        """Куда пойдёт сайт с этим набором. Списки geosite и страну IP узнаём, если можем; не можем — так и говорим."""
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        try:
            c = rt.clean({k: b[k] for k in (*rt.LISTS, 'apple') if k in b}, p.get('routing') or {})
            site = rt.clean_site(str(b.get('site') or '')[:300])
        except ValueError as e:
            raise ApiError(str(e)) from None

        def look():
            host = '' if rt._ip(site) else site.split(':', 1)[1]
            ips = sorted(engine.resolve_many([host]).get(host, set()))[:4] if host else []
            geo = getattr(activity, 'geo', None)

            def country(ip):
                g = geo.find(ip) if geo is not None else None
                return g['cc'] if g else None
            return {**rt.where(c, site, geosets.get, ips, country), 'site': host or site, 'ips': ips}
        from . import geosets
        try:
            return J(await asyncio.to_thread(look))
        except ValueError as e:
            raise ApiError(str(e)) from None

    # ── подписка глазами клиента и сравнение настроек ──
    look_busy: set = set()

    @r.get('/api/profiles/{pid}/look')
    async def look_get(request):
        from .sublook import Looker
        p = profile_or_404(request.match_info['pid'], request)
        return J(Looker(store, None, admins).view(p))

    @r.post('/api/profiles/{pid}/look')
    async def look_set(request):
        """{hwid?, off?} — настройки; {run: 1} — проверить сейчас (без сообщений)."""
        from .sublook import Looker
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        lk = Looker(store, None, admins)
        if 'hwid' in b or 'off' in b:
            lk.tune(p['id'], b.get('hwid'), b.get('off'))
        if b.get('run'):
            if not p.get('mon_sub'):
                raise ApiError('Сначала сохраните подписку для проверки')
            if p['id'] in look_busy:
                raise ApiError('Уже проверяю — подождите')
            look_busy.add(p['id'])
            try:
                await asyncio.to_thread(lk.look, p)
            finally:
                look_busy.discard(p['id'])
        return J(lk.view(p))

    @r.get('/api/profiles/{pid}/spares')
    async def spares_get(request):
        from . import spare
        p = profile_or_404(request.match_info['pid'], request)
        (nodes,), _ = await cached(p, 'nodes')
        return J({**spare.view(store, p['id'], nodes), 'sub': bool(p.get('mon_sub'))})

    @r.post('/api/profiles/{pid}/spares')
    async def spares_set(request):
        """{uuid, on} — убрать ноду в запас или вернуть в обычные."""
        from . import spare
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        if b.get('on') and not p.get('mon_sub'):
            raise ApiError('Сначала включите проверку из России: без неё бот не узнает о блокировке')
        lines: list[str] = []

        def run():
            with engine.PANEL_LOCK:
                (spare.mark if b.get('on') else spare.unmark)(panel_of(p), store, p['id'], str(b.get('uuid') or ''), lines.append)
        try:
            await asyncio.to_thread(run)
        except engine.StepError as e:
            raise ApiError(f'Не получилось: {e}') from None
        finally:
            PC.drop(p['id'])
        (nodes,), _ = await cached(p, 'nodes')
        return J({**spare.view(store, p['id'], nodes), 'sub': bool(p.get('mon_sub')), 'log': lines})

    def ab_view(p: dict, nodes: list) -> dict:
        from . import abtest
        t = abtest.load(store, p['id'])
        rows = [{'addr': n['address'], 'name': n.get('name') or n['address'], 'cc': n.get('countryCode') or ''} for n in nodes if n.get('address')]
        return {'test': {**t, 'res': abtest.result(store, p['id'], t, time.time())} if t else None, 'nodes': rows, 'sub': bool(p.get('mon_sub'))}

    @r.get('/api/profiles/{pid}/compare')
    async def ab_get(request):
        p = profile_or_404(request.match_info['pid'], request)
        (nodes,), _ = await cached(p, 'nodes')
        return J(ab_view(p, nodes))

    @r.post('/api/profiles/{pid}/compare')
    async def ab_set(request):
        """{a: {name, addrs}, b: {…}, days} — начать; {stop: 1} — убрать."""
        from . import abtest
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        (nodes,), _ = await cached(p, 'nodes')
        if b.get('stop'):
            abtest.save(store, p['id'], None)
        else:
            if not p.get('mon_sub'):
                raise ApiError('Сначала включите проверку из России: без неё блокировок не видно')
            try:
                abtest.save(store, p['id'], abtest.clean(b, {n['address'] for n in nodes if n.get('address')}, time.time()))
            except ValueError as e:
                raise ApiError(str(e)) from None
        return J(ab_view(p, nodes))

    @r.post('/api/profiles/{pid}/shield')
    async def shield_set(request):
        """Российские сайты на нодах: {mode: '' | block | warp}. Правка профиля перезапускает Xray на его нодах."""
        p = profile_or_404(request.match_info['pid'], request)
        mode = str((await body(request)).get('mode') or '')
        if mode not in sh.MODES:
            raise ApiError('Неизвестный режим')
        lines: list[str] = []

        def run():
            with engine.PANEL_LOCK:
                return sh.apply(panel_of(p), mode, rt.cfg(p)['proxy'], lines.append)
        try:
            done = await asyncio.to_thread(run)
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}' + (f'. Уже изменены: {"; ".join(lines)}' if lines else '')) from None
        store.save_profile({**store.profile(p['id']), 'shield': {'mode': mode}})
        PC.drop(p['id'])
        return J({'ok': True, 'mode': mode, 'profiles': done, 'log': lines})

    # ── подписки продавцов: серверы из чужой подписки (как Happ, с вашим HWID) → хосты панели, обновление по расписанию ──
    from . import upstream as ups
    from .names_en import to_en

    ups_busy: set = set()        # что сейчас делается с подписками: повторное нажатие не запускает то же самое второй раз
    ups_tasks: set = set()

    def ups_bg(coro) -> None:
        t = asyncio.get_running_loop().create_task(coro)
        ups_tasks.add(t)
        t.add_done_callback(ups_tasks.discard)

    def ups_hold(key, msg: str):
        if key in ups_busy:
            raise ApiError(msg, 409)
        ups_busy.add(key)

    def ups_run():
        if upstreams is None:
            raise ApiError('Подписки продавцов выключены', 404)
        return upstreams

    def ups_view(x: dict) -> dict:
        keep = ('name', 'hwid', 'ua', 'os', 'os_ver', 'model', 'every', 'paused', 'squads', 'inbound', 'prefix', 'last_try',
                'last_ok', 'error', 'info', 'count', 'last', 'kind', 'skipped', 'ignored', 'log', 'via', 'via_state', 'auto')
        return {'id': x['id'], 'pid': x['pid'], 'url': ups.mask_url(x['url']), **{k: x.get(k) for k in keep},
                'links': [{k: ln.get(k) for k in ('key', 'remark', 'host', 'created')} for ln in x.get('links') or []]}

    def ups_or_404(sid, request) -> tuple[dict, dict]:
        try:
            x = store.upstream(int(sid))
        except (TypeError, ValueError):
            x = None
        if not x:
            raise ApiError('Подписки нет', 404)
        return x, profile_or_404(x['pid'], request)

    def ups_conn(b: dict, base: dict | None = None) -> dict:
        """Ссылка и как представляться продавцу (Happ: User-Agent, HWID, ОС, модель) — из запроса, проверенные."""
        base = dict(base or {})
        try:
            if b.get('url') or 'url' not in base:
                base['url'] = ups.clean_url(b.get('url'))
            if b.get('hwid') is not None or 'hwid' not in base:
                base['hwid'] = ups.clean_hwid(b.get('hwid'))
        except ValueError as e:
            raise ApiError(str(e)) from None
        for k, n in (('ua', 60), ('os', 30), ('os_ver', 30), ('model', 60)):
            if k in b:
                v = re.sub(r'[\x00-\x1f]', '', str(b.get(k) or '')).strip()[:n]
                base[k] = v
        base['ua'] = base.get('ua') or ups.UA_DEFAULT
        return base

    async def ups_fetch(conn: dict, p: dict) -> tuple[dict, list[dict]]:
        try:
            data = await asyncio.to_thread(ups.fetch, conn, svc.tenant_group(store, p, admins))
        except engine.StepError as e:
            raise ApiError(f'Подписка: {e}') from None
        return data, ups.items_of(data['configs'])

    async def ups_preview(conn: dict, p: dict, src: dict | None = None) -> dict:
        data, items = await ups_fetch(conn, p)
        try:
            def panel_side():
                pl = panel_of(p)
                return pl.call('GET', '/api/hosts'), {t['uuid']: t for t in pl.templates()}
            hosts, tpls = await asyncio.to_thread(panel_side)
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None
        sug = ups.suggest(items, hosts, tpls)
        linked = {ln['key']: ln['host'] for ln in (src or {}).get('links') or []}
        # inbound для новых хостов: как у ваших хостов с Xray JSON-шаблоном (чаще всего встречающийся)
        cnt: dict = {}
        for h in hosts:
            if h.get('xrayJsonTemplateUuid') and h.get('inbound'):
                k = (h['inbound'].get('configProfileUuid'), h['inbound'].get('configProfileInboundUuid'))
                cnt[k] = cnt.get(k, 0) + 1
        best = max(cnt, key=cnt.get) if cnt else None
        return {'items': [{**ups.view(it), 'suggest': sug.get(it['key']), 'linked': linked.get(it['key'])} for it in items],
                'info': data['info'], 'kind': data['kind'], 'skipped': data.get('skipped') or [],
                'inbound': {'profile': best[0], 'inbound': best[1]} if best else None}

    @r.get('/api/profiles/{pid}/upstreams')
    async def ups_list(request):
        p = profile_or_404(request.match_info['pid'], request)
        return J({'upstreams': [ups_view(x) for x in store.upstreams(p['id'])], 'ua': ups.UA_DEFAULT,
                  'every': ups.EVERY_DEFAULT, 'every_min': ups.EVERY_MIN})

    @r.post('/api/upstreams/preview')
    async def ups_preview_new(request):
        """Новая подписка: что в ней, какие серверы уже есть в панели, какой inbound взять для новых хостов."""
        b = await body(request)
        p = profile_or_404(b.get('pid', 0), request)
        return J(await ups_preview(ups_conn(b), p))

    @r.get('/api/upstreams/{sid}/items')
    async def ups_items(request):
        """Серверы уже подключённой подписки — добавить ещё или посмотреть, что изменилось."""
        x, p = ups_or_404(request.match_info['sid'], request)
        return J(await ups_preview(x, p, x))

    def ups_picks(b: dict) -> list[dict]:
        picks = [{'key': str(pk.get('key') or '')[:200], 'host': str(pk.get('host') or '')[:64],
                  'name': str(pk.get('name') or '').strip()[:100],
                  **({'inbound': ib} if not pk.get('host') and (ib := ups.own_inbound(pk.get('inbound'))) else {})}
                 for pk in (b.get('picks') or []) if isinstance(pk, dict) and pk.get('key')]
        if len({pk['key'] for pk in picks}) != len(picks):
            raise ApiError('Один сервер выбран дважды')
        hosts = [pk['host'] for pk in picks if pk['host']]
        if len(set(hosts)) != len(hosts):
            raise ApiError('Один хост выбран для двух серверов — у каждого сервера свой хост')
        return picks

    async def ups_attach(x: dict, p: dict, picks: list[dict]) -> dict:
        _data, items = await ups_fetch(x, p)
        lines: list[str] = []
        taken = {ln['host'] for ln in x.get('links') or []}
        if any(pk['host'] in taken for pk in picks if pk['host']):
            raise ApiError('Этот хост уже обновляется из подписки')

        def run():
            with engine.PANEL_LOCK:
                pl = panel_of(p)
                ups.default_squads(pl, x, picks, lines.append)
                return ups.link_items(pl, x, picks, items, lines.append)
        try:
            new, errors = await asyncio.to_thread(run)
        except engine.StepError as e:
            return {'ok': False, 'error': str(e), 'log': lines}
        cur = store.upstream(x['id'])
        if not cur:  # подписку отключили, пока добавлялись хосты
            return {'ok': False, 'error': 'Подписку отключили, пока добавлялись серверы', 'log': lines}
        keys = {ln['key'] for ln in new}
        if not ups.own_inbound(cur.get('inbound')):   # до сих пор были только привязки к готовым хостам
            cur['inbound'] = next((pk['inbound'] for pk in picks if pk.get('inbound') and pk['key'] in keys), cur.get('inbound'))
        cur['links'] = [ln for ln in cur.get('links') or [] if ln['key'] not in keys] + new
        cur['ignored'] = [k for k in cur.get('ignored') or [] if k not in keys]
        last = cur.get('last') or {}
        if last.get('new_keys'):                  # добавленные больше не «новые у продавца»
            pairs = [(n, k) for n, k in zip(last.get('new') or [], last['new_keys']) if k not in keys]
            last['new'], last['new_keys'] = [n for n, _ in pairs], [k for _, k in pairs]
        store.save_upstream(cur)
        PC.drop(p['id'])
        from . import routing as rt
        if new and (cur.get('via') or rt.cfg(p)['sellers']):  # новые серверы — тоже через вашу ноду
            ups_bg(ups_run().refresh(cur['id'], by_user=True))
        return {'ok': not errors, 'added': len(new), 'errors': errors, 'log': lines, 'upstream': ups_view(cur)}

    @r.post('/api/upstreams')
    async def ups_create(request):
        """Подключить подписку: что брать (picks), куда (inbound и сквады для новых хостов), как часто обновлять."""
        b = await body(request)
        p = profile_or_404(b.get('pid', 0), request)
        conn = ups_conn(b)
        picks = ups_picks(b)
        if not picks:
            raise ApiError('Выберите хотя бы один сервер')
        try:
            every = ups.clean_every(b['every'] if b.get('every') is not None else ups.EVERY_DEFAULT)
        except ValueError as e:
            raise ApiError(str(e)) from None
        ib = b.get('inbound') or {}
        inbound = {'profile': str(ib.get('profile') or '')[:64], 'inbound': str(ib.get('inbound') or '')[:64]}
        if any(not pk['host'] and not pk.get('inbound') for pk in picks) and not (inbound['profile'] and inbound['inbound']):
            raise ApiError('Для новых хостов выберите профиль')
        squads = [str(s)[:64] for s in (b.get('squads') or []) if s][:20]
        mine = store.upstreams(p['id'])
        if any(s.get('url') == conn['url'] and s.get('hwid') == conn['hwid'] for s in mine):
            raise ApiError('Эта подписка уже подключена в группе — откройте её и нажмите «Добавить серверы»', 409)
        if len(mine) >= 20:
            raise ApiError('В группе уже 20 подписок продавцов')
        key = ('new', p['id'], conn['url'], conn['hwid'])
        ups_hold(key, 'Эта подписка уже подключается — подождите, повторно нажимать не нужно')
        try:
            return J(await ups_create_do(request, p, conn, picks, every, inbound, squads, b))
        finally:
            ups_busy.discard(key)

    async def ups_create_do(request, p, conn, picks, every, inbound, squads, b) -> dict:
        x = {**conn, 'pid': p['id'], 'name': str(b.get('name') or '')[:60].strip(), 'every': every, 'inbound': inbound,
             'squads': squads, 'prefix': str(b.get('prefix') or '')[:20], 'links': [], 'created_by': uid_of(request),
             'created_at': int(time.time()), 'last_try': time.time(),
             'ignored': [str(k)[:200] for k in (b.get('ignored') or [])][:500]}
        x['id'] = store.save_upstream(x)
        res = await ups_attach(x, p, picks)
        if not (store.upstream(x['id']) or {}).get('links'):  # ни один хост не появился — подписку не оставляем
            store.delete_upstream(x['id'])
            res['upstream'] = None
        else:  # первая сверка (итог, трафик, «последнее обновление») — в фоне: ответ не ждёт ещё одного чтения подписки
            ups_bg(ups_run().refresh(x['id'], by_user=True))
            res['upstream'] = ups_view(store.upstream(x['id']))
        return res

    @r.post('/api/upstreams/{sid}/link')
    async def ups_link(request):
        """Добавить к подписке ещё серверы (или привязать их к существующим хостам)."""
        x, p = ups_or_404(request.match_info['sid'], request)
        picks = ups_picks(await body(request))
        if not picks:
            raise ApiError('Выберите хотя бы один сервер')
        ups_hold(('link', x['id']), 'Серверы уже добавляются — подождите, повторно нажимать не нужно')
        try:
            return J(await ups_attach(x, p, picks))
        finally:
            ups_busy.discard(('link', x['id']))

    @r.patch('/api/upstreams/{sid}')
    async def ups_edit(request):
        """Настройки: название, частота, пауза, представление продавцу, что не предлагать, какие серверы отвязать."""
        x, p = ups_or_404(request.match_info['sid'], request)
        b = await body(request)
        if any(k in b for k in ('url', 'hwid', 'ua', 'os', 'os_ver', 'model')):
            x.update(ups_conn(b, x))
        if 'every' in b:
            try:
                x['every'] = ups.clean_every(b['every'])
            except ValueError as e:
                raise ApiError(str(e)) from None
        if 'name' in b:
            x['name'] = str(b.get('name') or '')[:60].strip()
        if 'paused' in b:
            x['paused'] = bool(b['paused'])
        if 'ignored' in b:
            x['ignored'] = [str(k)[:200] for k in (b.get('ignored') or [])][:500]
        done = None
        if b.get('unlink'):  # перестать обновлять хост из подписки; drop — ещё и убрать его из подписок клиентов
            drop = {str(k) for k in b['unlink']}
            if b.get('drop'):
                gone = [ln for ln in x.get('links') or [] if ln['key'] in drop]

                def run():
                    with engine.PANEL_LOCK:
                        return ups.detach(panel_of(p), gone, lines.append)
                lines: list[str] = []
                try:
                    done = await asyncio.to_thread(run)
                except engine.StepError as e:
                    raise ApiError(f'Панель: {e}') from None
                finally:
                    PC.drop(p['id'])
                x = store.upstream(x['id']) or x   # пока панель отвечала, подписка могла обновиться
            if b.get('drop') or (x.get('auto') or {}).get('on'):  # отвязали сами — автодобавление не вернёт
                x['ignored'] = list(dict.fromkeys([*(x.get('ignored') or []), *drop]))[-500:]
            x['links'] = [ln for ln in x.get('links') or [] if ln['key'] not in drop]
        store.save_upstream(x)
        return J({'ok': True, 'upstream': ups_view(x), **(done or {})})

    def ups_linked() -> set[str]:
        return {ln['host'] for s in store.upstreams() for ln in s.get('links') or []}

    @r.get('/api/profiles/{pid}/upstreams/left')
    async def ups_left(request):
        """Хосты продавцов, которые остались в панели после отвязки: их никто не обновляет, но клиенты их видят."""
        p = profile_or_404(request.match_info['pid'], request)
        try:
            left = await asyncio.to_thread(lambda: ups.leftovers(panel_of(p), ups_linked()))
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None
        return J({'hosts': [{k: v for k, v in x.items() if k != 'tpl'} for x in left]})

    @r.post('/api/profiles/{pid}/upstreams/left')
    async def ups_left_drop(request):
        p = profile_or_404(request.match_info['pid'], request)
        want = [str(u)[:64] for u in (await body(request)).get('hosts') or []][:500]
        if not want:
            raise ApiError('Выберите хотя бы один хост')
        lines: list[str] = []

        def run():
            with engine.PANEL_LOCK:
                return ups.drop_leftovers(panel_of(p), ups_linked(), want, lines.append)
        try:
            done = await asyncio.to_thread(run)
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None
        finally:
            PC.drop(p['id'])
        return J({'ok': True, 'removed': done, 'log': lines})

    @r.get('/api/upstreams/{sid}/names-en')
    async def ups_names_en(request):
        """Что получится, если назвать хосты подписки по-английски (ничего не меняет)."""
        return await ups_rename_do(request, {'en': True, 'dry': True})

    @r.post('/api/upstreams/{sid}/rename')
    async def ups_rename(request):
        """Переименовать хосты подписки: names [{host, name}] или en — все хосты подписки по-английски."""
        b = await body(request)
        return await ups_rename_do(request, {**b, 'dry': False})

    async def ups_rename_do(request, b: dict):
        x, p = ups_or_404(request.match_info['sid'], request)
        mine = {ln['host'] for ln in x.get('links') or []}
        lines: list[str] = []

        def run():
            with engine.PANEL_LOCK:
                pl = panel_of(p)
                if b.get('en'):
                    hosts = [h for h in pl.call('GET', '/api/hosts') if h['uuid'] in mine]
                    names = [{'host': h['uuid'], 'old': h.get('remark') or '', 'name': to_en(h.get('remark') or '')} for h in hosts]
                    names = [n for n in names if n['name'] and n['name'] != n['old']]
                else:
                    names = [{'host': str(n.get('host') or '')[:64], 'name': str(n.get('name') or '')[:100]}
                             for n in (b.get('names') or []) if isinstance(n, dict)]
                if b.get('dry'):
                    return names, []
                return names, ups.rename_hosts(pl, x, names, lines.append)
        try:
            names, done = await asyncio.to_thread(run)
        except engine.StepError as e:
            raise ApiError(str(e)) from None
        if not b.get('dry'):
            PC.drop(p['id'])
        return J({'ok': True, 'names': names, 'renamed': done, 'log': lines})

    @r.post('/api/upstreams/{sid}/refresh')
    async def ups_refresh(request):
        x, _p = ups_or_404(request.match_info['sid'], request)
        res = await ups_run().refresh(x['id'], by_user=True)
        return J({**res, 'upstream': ups_view(store.upstream(x['id']) or x)})

    @r.get('/api/upstreams/{sid}/sections')
    async def ups_sections(request):
        """Разделы подписки продавца — откуда добавлять новые серверы самому."""
        x, p = ups_or_404(request.match_info['sid'], request)
        _data, items = await ups_fetch(x, p)
        by = {it['key']: it['remark'] for it in items}
        have = {ln['key'] for ln in x.get('links') or []}
        ib = x.get('inbound') or {}
        return J({'auto': x.get('auto') or {}, 'ready': bool(ib.get('profile') and ib.get('inbound')),
                  'sections': [{'key': s['key'], 'name': s['name'], 'servers': [by[k] for k in s['keys']],
                                'new': sum(1 for k in s['keys'] if k not in have)} for s in ups.sections(items)]})

    @r.post('/api/upstreams/{sid}/auto')
    async def ups_auto(request):
        """Автодобавление: {on, section — ключ заголовка ('' — вся подписка), title — «Белый список» → «Белый список 1»…,
        rename — назвать так и уже добавленные}."""
        x, p = ups_or_404(request.match_info['sid'], request)
        b = await body(request)
        ups_hold(('auto', x['id']), 'Уже сохраняю — подождите')
        lines: list[str] = []
        try:
            title = re.sub(r'[\x00-\x1f]', '', str(b.get('title') or '')).strip()[:60]
            au = {}
            if b.get('on'):
                ib = x.get('inbound') or {}
                own = ups.own_inbound(b.get('inbound'))
                if not own and not (ib.get('profile') and ib.get('inbound')):
                    raise ApiError('Выберите профиль для новых серверов')
                _data, items = await ups_fetch(x, p)
                sec = next((s for s in ups.sections(items) if s['key'] == str(b.get('section') or '')), None)
                if not sec:
                    raise ApiError('Такого раздела в подписке нет — обновите список')
                au = {'on': True, 'section': sec['key'], 'name': sec['name'], 'title': title, **({'inbound': own} if own else {})}
                if title and b.get('rename'):
                    order = {k: i for i, k in enumerate(sec['keys'])}
                    mine = sorted((ln for ln in x.get('links') or [] if ln['key'] in order), key=lambda ln: order[ln['key']])

                    def rename():
                        with engine.PANEL_LOCK:
                            pl = panel_of(p)
                            own = {ln['host'] for ln in mine}
                            taken = {h.get('remark') for h in pl.call('GET', '/api/hosts') if h['uuid'] not in own}
                            names, n = [], 0
                            for ln in mine:
                                n += 1
                                while f'{title} {n}' in taken:
                                    n += 1
                                names.append({'host': ln['host'], 'name': f'{title} {n}'})
                            return ups.rename_hosts(pl, x, names, lines.append)
                    try:
                        await asyncio.to_thread(rename)
                    except engine.StepError as e:
                        raise ApiError(f'Панель: {e}') from None
            cur = store.upstream(x['id'])
            if not cur:
                raise ApiError('Подписки нет', 404)
            cur['auto'] = au
            store.save_upstream(cur)
            res = await ups_run().refresh(x['id'], by_user=True) if au else {'ok': True}
        finally:
            ups_busy.discard(('auto', x['id']))
        PC.drop(p['id'])
        return J({**res, 'log': lines + (res.get('log') or []), 'upstream': ups_view(store.upstream(x['id']) or cur)})

    @r.get('/api/upstreams/{sid}/via')
    async def ups_via_list(request):
        """Через какой свой сервер можно пустить серверы продавца, чтобы ваша нода считала трафик каждого клиента."""
        from . import viaexit
        x, p = ups_or_404(request.match_info['sid'], request)
        try:
            return J({'exits': await asyncio.to_thread(viaexit.exits, panel_of(p), x), 'hosts': viaexit.hosts_of(x)})
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None

    @r.post('/api/upstreams/{sid}/via')
    async def ups_via_set(request):
        """hosts — UUID хостов ваших нод ([] — снова напрямую); squads — добавить ноду в сквады, где её не хватает."""
        from . import viaexit
        x, p = ups_or_404(request.match_info['sid'], request)
        b = await body(request)
        hosts = [str(h)[:64] for h in b.get('hosts') or [] if h]
        hosts = list(dict.fromkeys(hosts))
        if len(hosts) > viaexit.MAX_EXITS:
            raise ApiError(f'Не больше {viaexit.MAX_EXITS} серверов сразу')
        names, lines = {}, []
        ups_hold(('via', x['id']), 'Уже переключаю — подождите')
        try:
            if hosts:
                def prepare() -> dict:
                    pl = panel_of(p)
                    known = {e['uuid']: e for e in viaexit.exits(pl, x)}
                    if any(h not in known for h in hosts):
                        raise engine.StepError('этого сервера нет в панели')
                    pick = [known[h] for h in hosts]
                    for e in pick:
                        if e['why']:
                            raise engine.StepError(f'«{e["name"]}» не подходит: {e["why"]}')
                    lack = sorted({s for e in pick for s in e['squads']})
                    if lack:
                        if not b.get('squads'):
                            raise engine.StepError('серверов нет в сквадах: ' + ', '.join(lack))
                        with engine.PANEL_LOCK:
                            viaexit.add_squads(pl, {**x, 'via': {'hosts': hosts}}, lines.append)
                    return {e['uuid']: e['name'] for e in pick}
                try:
                    names = await asyncio.to_thread(prepare)
                except engine.StepError as e:
                    raise ApiError(str(e)) from None
            cur = store.upstream(x['id'])
            if not cur:
                raise ApiError('Подписки нет', 404)
            cur['via'] = {'hosts': hosts, 'names': names} if hosts else {}
            store.save_upstream(cur)
            res = await ups_run().refresh(x['id'], by_user=True)
        finally:
            ups_busy.discard(('via', x['id']))
        PC.drop(p['id'])
        now = store.upstream(x['id']) or cur
        check, url = '', p.get('mon_sub') or ''
        if (now.get('via_state') or {}).get('via') and url:  # что на самом деле получит клиент — по подписке мониторинга
            names = {h.get('remark') for h in await asyncio.to_thread(lambda: panel_of(p).call('GET', '/api/hosts'))
                     if h['uuid'] in now['via_state']['via']}
            check = await asyncio.to_thread(viaexit.check_client, url, names, svc.tenant_group(store, p, admins))
            if check == 'bad':
                now['via'] = {}
                store.save_upstream(now)
                await ups_run().refresh(x['id'], by_user=True)
                raise ApiError('Панель собрала цепочку неправильно, поэтому я вернул всё как было. Скорее всего, Remnawave нужно обновить')
        return J({**res, 'check': check, 'log': lines + (res.get('log') or []), 'state': now.get('via_state') or {}, 'upstream': ups_view(now)})

    @r.delete('/api/upstreams/{sid}')
    async def ups_delete(request):
        """Отключить подписку. drop=1 — убрать и хосты с шаблонами, которые бот создал для неё (ваши хосты остаются).
        Подписка пропадает сразу; хосты из панели убираются в фоне — панель бывает занята другой работой минутами."""
        x, p = ups_or_404(request.match_info['sid'], request)
        drop = request.query.get('drop') == '1'
        store.delete_upstream(x['id'])
        n = sum(1 for ln in x.get('links') or [] if ln.get('created')) if drop else 0
        if n or x.get('via_raw') or 'via' in x:
            ups_bg(ups_drop_hosts(x, p, drop))
        return J({'ok': True, 'removed': n, 'background': bool(n)})

    async def ups_drop_hosts(x: dict, p: dict, drop: bool) -> None:
        import html
        lines: list[str] = []

        def run():
            with engine.PANEL_LOCK:
                return ups.unlink(panel_of(p), x, lines.append, drop)
        try:
            await asyncio.to_thread(run)
        except Exception as e:  # noqa: BLE001 — сообщить и не уронить бота
            logging.getLogger(__name__).exception('upstream %s: drop hosts', x['id'])
            if upstreams is not None:
                await upstreams.notify.emit('upstream.problem', f'🧾 Подписка <b>{html.escape(x.get("name") or ups.mask_url(x["url"]))}</b> · '
                                            f'{html.escape(p["name"])}\n⚠️ Подписка отключена, но созданные для неё хосты убрать из панели '
                                            f'не получилось: {html.escape(str(e))}. Удалите их в панели вручную.', p)
        finally:
            PC.drop(p['id'])

    # ── развёртывание ──
    @r.get('/api/catalog')
    async def catalog(request):
        p = profile_or_404(request.query.get('pid', 0), request)
        cat = await svc.load_catalog(store, p)
        try:
            bal = await bc_ui(store, buyer_of(store, p)).balance()
        except BcloudError:
            bal = None
        return J({'locations': cat['locations'], 'periods': cat['periods'], 'os_label': cat['os_label'], 'balance_kop': bal,
                  'buyer': p.get('owner_label') or 'ваш аккаунт', 'configurator': cat.get('configurator')})

    @r.get('/api/quote')
    async def custom_quote(request):
        """Цена своей конфигурации (конструктор) для покупателя группы."""
        q = request.query
        p = profile_or_404(q.get('pid', 0), request)
        cat = await svc.load_catalog(store, p)
        try:
            o = await svc.custom_offer(store, p, cat, str(q.get('location', '')),
                                       {k: q.get(k) for k in ('cpu', 'ram', 'disk')})
        except ValueError as e:
            raise ApiError(str(e)) from None
        return J(o)

    @r.get('/api/profiles/{pid}/servers')
    async def own_servers(request):
        """Уже купленные серверы покупателя группы в Bobr Cloud — для установки нод без новой покупки."""
        p = profile_or_404(request.match_info['pid'], request)
        servers = [{k: v for k, v in x.items() if k != 'root_password'} for x in await free_gone(await svc.own_servers(store, p))]
        rb = await rebuild_target(p, request.query.get('rebuild') or '') if request.query.get('rebuild') else None
        for x in servers:  # нода заново на своём же сервере: он занят прежней нодой, но выбрать его можно
            if rb and rb.get('server_id') == int(x['id']) and x.get('status') == 'active':
                x.update(ready=True, why='', used=False, rebuild=True)
        return J({'servers': servers, 'buyer': p.get('owner_label') or 'ваш аккаунт'})

    async def free_gone(servers: list[dict]) -> list[dict]:
        """Сервер числится нодой по задаче бота, а самой ноды в панели нет (установка заново не встала, ноду убрали
        руками) — сервер снова можно занять. Панель смотрим по кэшу; не ответила — оставляем как есть."""
        panels: dict[int, list | None] = {}

        async def in_panel(nd: dict) -> bool | None:
            pid = int(nd['pid'])
            if pid not in panels:
                prof = store.profile(pid)
                try:
                    panels[pid] = (await cached(prof, 'nodes', stale_ok=False))[0][0] if prof else None
                except ApiError:
                    panels[pid] = None
            if panels[pid] is None:
                return None
            return any((nd.get('node_uuid') and n['uuid'] == nd['node_uuid']) or n['address'] in {nd.get('domain'), nd.get('ip')} - {''}
                       for n in panels[pid])
        for x in servers:
            if x.get('stale'):  # систему переустановили: говорим только о тех нодах, которые и правда ещё в панели
                every = [x['stale'], *(x['stale'].get('others') or [])]
                x['stale']['left'] = [nd.get('domain') or nd.get('ip') for nd in every if await in_panel(nd) is not False]
            nd = x.get('node')
            if not x.get('used') or x.get('relay') or not nd or x.get('status') != 'active':
                continue
            if (store.job(int(nd['job'])) or {}).get('status') != 'done':
                continue  # установка ещё идёт — ноды в панели пока и не должно быть
            if await in_panel(nd) is not False:
                continue
            os_ok = any(str(x.get('os') or '').lower().startswith(o) for o in svc.OS_OK)
            x.update(used=False, ready=os_ok, why='' if os_ok else 'нужна Ubuntu или Debian', node=None,
                     gone=nd.get('domain') or nd.get('ip') or '')
        return servers

    def lux_bot_made(s: dict) -> bool:
        """Сервер куплен через бота: имя даёт он сам. Чужие машины пользователя администратору не показываем и не трогаем."""
        return any(str(s.get(k) or '').startswith('bnodes-') for k in ('name', 'hostname'))

    def lux_job_mine(request, j: dict) -> bool:
        """Сервер задачи — в своём аккаунте хостера или в том, который владелец открыл администратору."""
        d = j['data']
        by, sid = d.get('lux_by') or '', (d.get('rebuild') or {}).get('lux') or d.get('lux')
        return by == lux_me(request) or is_admin(request) and lux_shared(by, hosters.split(sid)[0])

    def lux_ref(sid: str) -> str:
        """Как сервер записан в задаче: у LuxHost — без приставки, как в старых задачах."""
        return sid.removeprefix('lux-')

    async def lux_row(p: dict, ip: str) -> dict | None:
        """Сервер LuxHost или TurtleGuard ноды этой группы по IP; None — не там или хостер не подключён."""
        if autopilot is None or not ip or not hosters.mine(store, svc.lux_who(store, p, admins)):
            return None
        return next((x for x in (await autopilot.lux_rent(p))['servers'] if ip in x['ips']), None)

    async def rebuild_target(p: dict, uuid: str) -> dict:
        """Сервер Bobr Cloud, на котором стоит нода, — чтобы поставить её заново (с доменом).
        {server_id, name, location, ip, os} или {why}."""
        try:
            n = await asyncio.to_thread(node_of, p, uuid)
        except ApiError as e:
            return {'why': str(e)}
        await ssh_auto(p, n)
        bd = bot_jobs_by_ip(p['id']).get(n['address']) or {}
        ip = bd.get('ip') or (n['address'] if engine.is_ip(n['address']) else await asyncio.to_thread(resolve, n['address']))
        ids = await asyncio.to_thread(svc.node_server_ids, store, p['id'], uuid, {n['address'], ip})
        try:
            srvs = await svc.own_servers(store, p)
        except Exception as e:  # noqa: BLE001
            if not await lux_row(p, ip):  # сервер LuxHost: Bobr Cloud для него не нужен
                return {'why': f'Bobr Cloud: {e}'}
            srvs = []
        srv = next((x for i in ids for x in srvs if int(x['id']) == i), None) or next((x for x in srvs if ip and x.get('ip') == ip), None)
        if not srv:  # сервер у другого хостера (или ставили не через бота): заново — по SSH, как «свой сервер»
            if not ip or not engine.is_ip(ip):
                return {'why': 'не узнал IP ноды — укажите его в мастере как «свой сервер»'}
            return {'own': True, 'ip': ip, 'address': n['address'], 'node': n['name'],
                    'country': (n.get('countryCode') or '').lower(), 'has_ssh': bool(node_ssh(p['id'], uuid, n['address'])),
                    'hoster': store.get(f'hoster:{p["id"]}:{n["address"]}') or '',
                    'hoster_url': store.get(f'hosterurl:{p["id"]}:{n["address"]}') or ''}
        if srv.get('status') != 'active':
            return {'why': f'сервер в Bobr Cloud сейчас {srv.get("status")}'}
        return {'server_id': int(srv['id']), 'name': srv.get('name') or '', 'location': srv.get('location'), 'ip': srv.get('ip'),
                'os': srv.get('os_label') or srv.get('os') or '', 'node': n['name'], 'address': n['address']}

    async def rebuild_free(p: dict, uuid: str) -> set[str]:
        """Имя ноды, которую ставят заново на её же сервере: оно занято её прежней задачей, но для неё самой свободно."""
        if not uuid:
            return set()
        try:
            n = await asyncio.to_thread(node_of, p, uuid)
        except ApiError:
            return set()
        bd = bot_jobs_by_ip(p['id']).get(n['address']) or {}
        return {naming.norm_domain(x) for x in (n['address'], bd.get('domain')) if x and not engine.is_ip(x)}

    def rebuild_uuid(b: dict) -> str:
        rb = b.get('rebuild')
        return str((rb.get('uuid') if isinstance(rb, dict) else rb) or '')

    @r.get('/api/profiles/{pid}/nodes/{uuid}/rebuild')
    async def node_rebuild_get(request):
        """Можно ли поставить ноду заново на её же сервере (например, с доменом вместо голого IP)."""
        p = profile_or_404(request.match_info['pid'], request)
        t = await rebuild_target(p, request.match_info['uuid'])
        if t.get('own') and lux_mine(request, p) and (x := await lux_row(p, t['ip'])) and lux_mine(request, p, x['id']):
            t['lux'], t['lux_name'] = x['id'], x['hoster']
        return J(t)

    @r.get('/api/profiles/{pid}/zones')
    async def zones(request):
        """Домены Cloudflare для выбора: зоны аккаунта (токен группы или общий) + домен группы для автоимён."""
        p = profile_or_404(request.match_info['pid'], request)
        base = p.get('base_domain') or ''
        try:
            names = await asyncio.to_thread(lambda: svc.cf_for(store, p).zone_names())
            err = ''
        except engine.StepError as e:
            names, err = [], str(e)
            if '403' in err or 'uthentication' in err or 'permission' in err.lower():
                err = 'Токену Cloudflare не хватает права Zone → Read, чтобы показать список доменов. Добавьте его — или введите домен в настройках группы.'
        if base and base not in names:
            names = [base, *names]
        return J({'zones': names, 'default': base or (names[0] if names else ''), 'error': err})

    @r.post('/api/domains/auto')
    async def domains_auto(request):
        b = await body(request)
        p = profile_or_404(b.get('pid', 0), request)
        n = int(b.get('count') or 0)
        if not 1 <= n <= 50:
            raise ApiError('Количество: от 1 до 50')
        exclude = {naming.norm_domain(x) for x in (b.get('exclude') or []) if isinstance(x, str)}
        ips = [str(x).strip() for x in (b.get('ips') or []) if isinstance(x, str)][:n]
        found = await existing_names(p, ips, exclude) if ips else {}
        reuse = [found[ip] for ip in ips if found.get(ip)]
        auto = await svc.auto_domains(store, p, str(b.get('location', '')), n - len(reuse), b.get('base') or None,
                                      exclude | set(reuse)) if n > len(reuse) else []
        it = iter(auto)
        doms = [found.get(ip) or next(it) for ip in ips] + list(it)
        return J({'domains': doms[:n], 'existing': {found[ip]: ip for ip in ips if found.get(ip)}})

    async def existing_names(p: dict, ips: list[str], exclude: set[str]) -> dict[str, str]:
        """У сервера уже есть имя в Cloudflare (запись A на его IP) — ставим ноду на него, а не заводим новое.
        Имена, занятые другими нодами бота, и уже выбранные — пропускаем. {ip: имя}."""
        try:
            cf = svc.cf_for(store, p)
        except engine.StepError:
            return {}
        used = store.used_domains()
        tenant = svc.tenant_group(store, p, admins)  # в группе пользователя бот переписывает только свои записи

        def look():
            try:
                zones = cf.zone_names()
            except engine.StepError:
                zones = [p['domain']] if p.get('domain') else []
            out = {}
            for ip in ips:
                if not engine.is_ip(ip):
                    continue
                for name in cf.names_for_ip(ip, zones, bot_only=tenant):
                    name = naming.norm_domain(name)
                    if name in zones or name in exclude or name in out.values() or name.startswith(engine.CDN_PREFIX):
                        continue  # сам домен зоны (сайт) и уже выбранные не берём
                    if name in used and (bot_jobs_by_ip(p['id']).get(name) or {}).get('ip') != ip:
                        continue
                    out[ip] = name
                    break
            return out
        try:
            return await asyncio.wait_for(asyncio.to_thread(look), 20)
        except (asyncio.TimeoutError, engine.StepError):
            return {}

    @r.post('/api/domains/check')
    async def domains_check(request):
        b = await body(request)
        p = profile_or_404(b.get('pid', 0), request)
        warns: list[str] = []
        targets = b.get('targets') if isinstance(b.get('targets'), dict) else None  # имя → IP сервера, если он уже известен
        free = await rebuild_free(p, rebuild_uuid(b))  # нода заново на своём сервере — её имя ей же и можно
        doms = await svc.check_domains(store, p, b.get('domains') or '', int(b.get('count') or 0), warns, targets,
                                       **({'free': free} if free else {}))
        try:  # имя ноды в панели уже занято — новая получит суффикс, предупреждаем заранее
            nodes = (await cached(p, 'nodes'))[0][0]
            taken = {n.get('name') for n in nodes}
            for dm in doms:
                nm = naming.node_name(dm)[:30]
                if nm in taken and not any(n.get('address') in (dm, (targets or {}).get(dm)) for n in nodes if n.get('name') == nm):
                    warns.append(f'в панели уже есть нода «{nm}» — новая будет «{engine.free_node_name(nm, taken)}»')
        except ApiError:
            pass
        return J({'domains': doms, 'warnings': warns})

    ipcheck_cache: dict[str, tuple[float, dict]] = {}

    def hoster_key(pid: int, name) -> str:
        return f'ownhoster:{pid}:' + re.sub(r'[^a-zа-я0-9]', '', str(name or '').lower())[:40]

    @r.get('/api/profiles/{pid}/ownsite')
    async def ownsite(request):
        """Мастер, свой сервер: можно ли у его хостера прятаться за чужой сайт. {must: хостер из списка запрещающих или '',
        said: прошлый ответ для этого сервера или хостера — '1' нельзя, '0' можно, '' не спрашивали}."""
        from . import donor as dn
        p = profile_or_404(request.match_info['pid'], request)
        ip, hoster = str(request.query.get('ip') or '').strip(), str(request.query.get('hoster') or '').strip()[:60]
        must, said = dn.in_list(store, hoster), ''
        if engine.is_ip(ip) and ':' not in ip:
            who = '' if must else await asyncio.to_thread(dn.own_only_rule(store), ip)
            must = must or (who if who not in ('', dn.UNKNOWN, dn.SAID) else '')
            said = store.get(f'ownsite:{ip}') or ''
        return J({'must': must, 'said': said or (store.get(hoster_key(p['id'], hoster)) or '' if hoster else '')})

    @r.post('/api/ipcheck')
    async def ipcheck(request):
        """Открывается ли IP из России — для выбора установщика в мастере (чекеры мониторинга, кэш на 10 минут).
        {'blocked': true|false|null}: null — проверить нечем (нет чекеров) или сервер не отвечает и из-за рубежа."""
        from . import banlab
        b = await body(request)
        profile_or_404(b.get('pid', 0), request)
        ip = str(b.get('ip') or '').strip()
        if not engine.is_ip(ip) or ':' in ip or not banlab.is_public(ip):
            raise ApiError('Нужен публичный IPv4')
        past = svc.ip_history(store, [x['id'] for x in my_profiles(request)], ip)   # своё у каждого — в общий кэш не кладём
        for x in past['bad']:
            x['how'] = banlab.HOW_TEXT.get(x['how'], '')
        try:
            ssh_port = int(b.get('port') or 22)
        except (TypeError, ValueError):
            ssh_port = 22
        c = ipcheck_cache.get(ip)
        if c and time.time() - c[0] < 600:
            return J({**c[1], 'past': past})
        if runner.ip_check is None:
            return J({'blocked': None, 'why': 'проверка из России выключена', 'past': past})
        why: list[str] = []
        try:
            res = await asyncio.wait_for(runner.ip_check(ip, tries=2, wait=3, **({'ports': (ssh_port,)} if ssh_port != 22 else {}), why=why), 90)
        except (asyncio.TimeoutError, Exception):  # noqa: BLE001 — подсказка, не обязательная
            res = None
        out = {'blocked': None if res is None else bool(res.get('blocked')), 'part': bool(res and res.get('bad') and res.get('good')),
               'bad': len((res or {}).get('bad') or []), 'total': (res or {}).get('checkers') or 0,
               'why': '' if res is not None else 'чекеры в России не ответили'}
        if res is None:   # не вышло — не запоминаем: «Проверить снова» должно проверять, а не повторять прежний ответ
            if 'none' in why:
                out['why'] = 'нет работающего чекера в России'
            if 'dead' in why:
                out.update(dead=True, why='сервер пока не отвечает даже из-за рубежа')
            return J({**out, 'past': past})
        ipcheck_cache[ip] = (time.time(), out)
        return J({**out, 'past': past})

    def own_installer_extras(script: str, extras: dict, b: dict) -> None:
        """Что нельзя добавить к нодам «только XHTTP» и «только Hysteria2»: то, что в них уже есть."""
        if b.get('stealth'):
            raise ApiError('Уникальные настройки есть только у встроенного установщика')
        if script == 'xenc' and extras.get('xhttp'):
            raise ApiError('XHTTP у этого установщика уже есть: напрямую и через CDN')
        if script == 'hy2' and extras.get('hy2') and not extras['hy2'].get('hop'):
            extras.pop('hy2')   # сам протокол и так ставится

    def entries_ok(b: dict, entries: dict | None, other_installer: bool) -> None:
        """Несколько входов — только встроенным установщиком и только в балансировщик: клиенту нужен один пункт."""
        if not entries:
            return
        if other_installer:
            raise ApiError('Несколько входов ставятся только встроенным установщиком — выбран другой скрипт')
        if (b.get('host_mode') or 'simple') not in ('normal', 'balancer'):
            raise ApiError('Несколько входов: выберите в «Хостах в панели» общий тег или балансировщик страны — '
                           'тогда приложение само выберет рабочий вход')

    async def places_of(p: dict, order, doms_of: dict[str, list[str]]) -> dict:
        """Выбранное место новых хостов в списке панели; {} — не выбрано, в конец."""
        if not isinstance(order, list) or not order:
            return {}
        try:  # уже существующие хосты — чтобы не ставить «после» несуществующего
            hosts = await asyncio.to_thread(panel_of(p).call, 'GET', '/api/hosts')
        except engine.StepError as e:
            raise ApiError(f'Панель: {e} — не получилось проверить порядок хостов') from None
        return svc.host_places(order, doms_of, {x['uuid'] for x in hosts})

    @r.post('/api/deploy/own')
    async def deploy_own(request):
        """Нода на своём сервере (куплен у другого хостера): IP и доступ по SSH, страна, хостер. Покупки нет —
        дальше всё как у обычной установки: DNS, установщик, панель, проверка из России."""
        from . import sshaccess
        b = await body(request)
        p = profile_or_404(b.get('pid', 0), request)
        lux_sid, rb_in = '', b.get('rebuild') if isinstance(b.get('rebuild'), dict) else {}
        acct = svc.lux_who(store, p, admins) if rb_in.get('uuid') else ''  # чей счёт у хостера
        if rb_in.get('uuid') and lux_mine(request, p):  # нода заново: её сервер в LuxHost находим сами
            t0 = await rebuild_target(p, str(rb_in['uuid']))
            x = await lux_row(p, t0.get('ip') or '') if t0.get('own') else None
            lux_sid = x['id'] if x and lux_mine(request, p, x['id']) else ''
        if rb_in.get('mode') == 'lux':
            if not lux_sid:
                raise ApiError('Сервер этой ноды у хостера не нашёлся — выберите другой способ')
            b = {**b, 'lux_id': lux_sid}
        elif rb_in.get('uuid'):
            b.pop('lux_id', None)
        if b.get('lux_id'):   # сервер LuxHost: доступ берём у него сами, в браузер пароль не попадает
            from . import luxhost as lx
            if not hosters.known(b['lux_id']) or not re.fullmatch(r'[\w-]{1,64}', hosters.split(b['lux_id'])[1]):
                raise ApiError('Непонятный сервер хостера')
            if not rb_in.get('uuid'):
                acct = lux_acct(request, p['id'] if b.get('lux_client') else 0, hosters.split(b['lux_id'])[0])
            try:
                hc, lid = lux_client(acct, b['lux_id'])
                got = await hc.server(lid)
                if acct != lux_me(request) and not rb_in.get('uuid') and not lux_bot_made(got):
                    raise ApiError('Этот сервер пользователь купил сам, на нём могут быть его данные. Ставить ноду можно на серверы, купленные через бота')
                b = {**{k: v for k, v in b.items() if k not in ('key', 'key_text', 'sudo_password', 'use_saved')},
                     **lx.access(got), 'hoster': hc.NAME}
                lux_sid = hc.PRE + lid
                if not rb_in.get('uuid') and (node := (await ips_used(request, jobs=False)).get(b['ip'])):
                    raise ApiError(f'На этом сервере уже стоит нода «{node}». Чтобы поставить её заново, откройте её страницу')
            except lx.LuxError as e:
                raise ApiError(str(e), 502) from None
        ip = str(b.get('ip') or '').strip()
        if not engine.is_ip(ip) or ':' in ip:
            raise ApiError('IP сервера: адрес IPv4, например 203.0.113.10')
        from . import banlab
        if not banlab.is_public(ip):
            raise ApiError('Это внутренний адрес — нужен публичный IPv4 сервера')
        rebuild, saved_acc, left_jobs = None, None, []
        if isinstance(b.get('rebuild'), dict) and b['rebuild'].get('uuid'):  # нода заново на этом же сервере
            t = await rebuild_target(p, str(b['rebuild']['uuid']))
            if not t.get('own'):
                raise ApiError(t.get('why') or 'Это сервер Bobr Cloud — ставьте заново через «Уже купленные»')
            rebuild = {'uuid': str(b['rebuild']['uuid']), 'ip': t['ip'] if engine.is_ip(t['address']) else '',
                       'own': True, 'fresh': b['rebuild'].get('mode') == 'fresh', 'from': t['node'],
                       **({'lux': lux_ref(lux_sid)} if lux_sid else {}), **({'reinstall': True} if b['rebuild'].get('mode') == 'lux' else {})}
            if b.get('use_saved'):  # доступ, с которым бот уже заходил на эту ноду
                saved = node_ssh(p['id'], rebuild['uuid'], t['address'])
                if not saved:
                    raise ApiError('Сохранённого доступа к ноде нет — укажите пароль или ключ')
                saved_acc = saved
                b = {k: v for k, v in b.items() if k not in ('user', 'port', 'key', 'password', 'key_text', 'sudo_password')}
        if not rebuild and ip in {d.get('ip') for d in bot_jobs_by_ip(p['id']).values()}:   # ставили сюда раньше — стоит ли она ещё
            was = svc.own_node_jobs(store, p['id'], ip)
            if not was:
                raise ApiError('Это сервер из Bobr Cloud — выберите его в «Уже купленные»')
            try:
                nodes = await asyncio.to_thread(lambda: panel_of(p).call('GET', '/api/nodes'))
            except engine.StepError as e:
                raise ApiError(f'На этом IP бот уже ставил ноду, а проверить, есть ли она в панели, не вышло: {e}') from None
            known, ids = {ip} | {j['data'].get('domain') for j in was}, {j['data'].get('node_uuid') for j in was}
            live = next((n for n in nodes if n['address'] in known or n['uuid'] in ids), None)
            if live:
                raise ApiError(f'На этом сервере уже стоит нода «{live["name"]}». Удалите её из панели или поставьте заново на её странице')
            if any(svc.own_node_jobs(store, x['id'], ip) for x in store.profiles() if x['id'] != p['id']):   # уборка остановила бы и её
                raise ApiError('На этом сервере стоит нода другой группы бота — установка её остановит. Сначала удалите ту ноду')
            left_jobs = was   # ноду из панели убрали: запись снимем, когда создадим задачу, а остатки на сервере уберёт установка
            rebuild = {'uuid': '', 'ip': '', 'own': True, 'left': True}
        if any(j['status'] in ACTIVE and j['data'].get('ip') == ip for j in store.active_jobs()):
            raise ApiError('По этому IP уже идёт установка')
        cc = str(b.get('country') or '').strip().lower()
        if not re.fullmatch(r'[a-z]{2}', cc):
            raise ApiError('Страна: двухбуквенный код, например DE')
        hoster = re.sub(r'\s+', ' ', str(b.get('hoster') or '')).strip()[:60]
        no_foreign_bot_key(request, b, p, ip)
        try:
            acc = sshaccess.clean(b, saved_acc, runner.keydir)  # port здесь — SSH-порт; порт для клиентов — port_client
            extras = parse_extras(b)
            mask = engine.final_mask(b.get('final_mask_json') or None) if b.get('final_mask') else None
            port = engine.public_port(b.get('port_client'), int(p.get('node_port') or 2222))
        except (ValueError, engine.StepError) as e:
            raise ApiError(str(e)) from None
        if not (acc.get('password') or acc.get('key')):
            raise ApiError('Укажите пароль или ключ для входа по SSH')
        script, script_eff = pick_script(p, b)
        if (extras.get('xhttp') or extras.get('hy2')) and script_eff:
            raise ApiError('Запасной XHTTP и Hysteria2 ставятся только встроенным установщиком — выбран свой скрипт')
        entries = parse_entries(p, b, ip, True, is_admin(request))
        entries_ok(b, entries, script_eff or script in ('xenc', 'hy2'))
        xenc_note = {}
        if script in ('xenc', 'hy2'):
            own_installer_extras(script, extras, b)
            script, xenc_note = None, {'installer': script}
        squads = b.get('squads')
        if squads is not None and (not isinstance(squads, list) or not squads or not all(isinstance(x, str) for x in squads)):
            raise ApiError('Выберите хотя бы один сквад — без него пользователи не увидят новую ноду')
        cat = {'locations': []}
        try:  # русское название и флаг — как у локаций Bobr Cloud, если такая страна там есть
            cat = await svc.load_catalog(store, p)
        except Exception:  # noqa: BLE001 — Bobr Cloud не подключён или не ответил: название — по коду страны
            pass
        L = next((x for x in cat.get('locations', []) if x['code'] == cc), None)
        loc = {'code': cc, 'name': (L or {}).get('name') or svc.country_name({'code': cc}, 'en') or cc.upper(),
               'flag': (L or {}).get('flag') or ''.join(chr(0x1F1E6 + ord(c) - 97) for c in cc)}
        try:
            dom = str(b.get('domain') or '').strip()
            free = await rebuild_free(p, rebuild['uuid']) if rebuild else set()
            free |= {naming.norm_domain(j['data']['domain']) for j in left_jobs if j['data'].get('domain')}   # её имя тоже свободно
            doms = await svc.check_domains(store, p, [dom], 1, **({'free': free} if free else {})) if dom else await svc.auto_domains(store, p, cc, 1)
            host = svc.host_options(cc, b.get('host_mode') or 'simple', b.get('tags'), str(b.get('balancer_tag') or ''),
                                    str(b.get('balancer_remark') or ''), b.get('balancer_template'))
        except ValueError as e:
            raise ApiError(str(e)) from None
        host.update({'stealth': True} if b.get('stealth') else {'final_mask': mask, 'port': port})
        if host.get('balancer'):
            host['balancer']['join'] = b.get('join_country') is not False
        if entries:
            host['entries'] = entries
        places = await places_of(p, b.get('host_order'), {cc: doms})
        svc.free_own(store, left_jobs)
        if b.get('own_site') in (True, False):   # ответ в мастере: можно ли здесь прятаться за чужой сайт
            store.set(f'ownsite:{ip}', '1' if b['own_site'] else '0')
            if hoster:
                store.set(hoster_key(p['id'], hoster), '1' if b['own_site'] else '0')
        if hoster:  # для статистики блокировок — сразу подписан
            store.set(f'hoster:{p["id"]}:{doms[0]}', hoster)
        ids = await svc.create_jobs(store, runner, int(request['user']['id']), p['id'], {**cat, 'locations': [loc]}, cc, None, '1m', doms,
                                    squads, str(b.get('remark') or '')[:100], host, 'en' if b.get('remark_lang') == 'en' else 'ru',
                                    places=places, extras=extras, own={'ip': ip, 'ssh': acc, 'loc': loc, 'hoster': hoster}, script_id=script,
                                    note={**xenc_note, **({'rebuild': rebuild} if rebuild else {}), **({'lux': lux_ref(lux_sid), 'lux_by': acct} if lux_sid else {})} or None)
        return J({'ids': ids, 'domain': doms[0]})

    @r.post('/api/deploy')
    async def deploy(request):
        """Одна или несколько локаций: items = [{location, idx, domains}], либо старый вид location/idx/domains."""
        b = await body(request)
        p = profile_or_404(b.get('pid', 0), request)
        items = b.get('items') or [{'location': b.get('location'), 'idx': b.get('idx'), 'domains': b.get('domains') or []}]
        if not isinstance(items, list) or not items:
            raise ApiError('Не выбрано ни одной локации')
        try:
            extras = parse_extras(b)
            mask = engine.final_mask(b.get('final_mask_json') or None) if b.get('final_mask') else None
            port = engine.public_port(b.get('port'), int(p.get('node_port') or 2222))
        except engine.StepError as e:
            raise ApiError(str(e)) from None
        script, script_eff = pick_script(p, b)
        if (extras.get('xhttp') or extras.get('hy2')) and script_eff:
            raise ApiError('Запасной XHTTP и Hysteria2 ставятся только встроенным установщиком — выбран свой скрипт')
        entries = parse_entries(p, b, '', False, is_admin(request))
        entries_ok(b, entries, script_eff or script in ('xenc', 'hy2'))
        xenc_note = {}
        if script in ('xenc', 'hy2'):
            own_installer_extras(script, extras, b)
            script, xenc_note = None, {'installer': script}
        if extras.get('xhttp') and port == engine.XHTTP_PORT and not b.get('stealth'):
            raise ApiError(f'Порт {engine.XHTTP_PORT} занят запасным XHTTP — выберите другой порт для клиентов')
        period = str(b.get('period') or '1m')
        all_domains = [d for it in items for d in (it.get('domains') or [])]
        if not 1 <= len(all_domains) <= 50:
            raise ApiError('Нужно от 1 до 50 доменов')
        free = await rebuild_free(p, rebuild_uuid(b))  # нода заново на своём сервере — её имя ей же и можно
        checked = await svc.check_domains(store, p, all_domains, len(all_domains), **({'free': free} if free else {}))
        cat = await svc.load_catalog(store, p)
        plan, total, pos = [], 0, 0  # plan: (локация, idx, домены, своя конфигурация, свои серверы)
        own, taken = None, set()
        rebuild = None
        if b.get('rebuild'):  # нода заново на своём сервере: прежняя уйдёт с сервера и из панели
            rb = b['rebuild'] if isinstance(b['rebuild'], dict) else {'uuid': str(b['rebuild'])}
            t = await rebuild_target(p, str(rb.get('uuid') or ''))
            if not t.get('server_id'):
                raise ApiError(t.get('why') or 'Сервер ноды не найден')
            if len(all_domains) != 1:
                raise ApiError('Ноду заново ставят с одним доменом')
            rebuild = {**t, 'uuid': str(rb['uuid']), 'reinstall': bool(rb.get('reinstall'))}
        for it in items:
            n = len(it.get('domains') or [])
            if not n:
                continue
            loc = str(it.get('location') or '')
            doms = checked[pos:pos + n]
            pos += n
            if it.get('servers') is not None:  # уже купленные серверы: покупки нет
                if own is None:
                    own = {x['id']: x for x in await free_gone(await svc.own_servers(store, p))}
                ids = [int(x) for x in it['servers'] if str(x).isdigit()]
                if len(ids) != n or len(set(ids)) != n:
                    raise ApiError(f'Серверов выбрано {len(ids)}, доменов {n} — нужно поровну')
                for sid in ids:
                    x = own.get(sid)
                    if not x or sid in taken:
                        raise ApiError(f'Сервера #{sid} нет в Bobr Cloud у покупателя группы')
                    if rebuild and rebuild['server_id'] == sid and x.get('status') == 'active':
                        x = own[sid] = {**x, 'ready': True, 'why': ''}
                    if not x['ready']:
                        raise ApiError(f'Сервер {x["name"] or x["ip"]}: {x["why"]}')
                    if x['location'] != loc:
                        raise ApiError(f'Сервер {x["name"] or x["ip"]} — в другой локации')
                    taken.add(sid)
                plan.append((loc, None, doms, None, [own[sid] for sid in ids]))
                continue
            custom = None
            try:
                if it.get('spec') is not None:
                    custom = await svc.custom_offer(store, p, cat, loc, it['spec'])
                    q = svc.quote(cat, loc, None, period, n, custom)
                    idx = None
                else:
                    idx = int(it.get('idx'))
                    q = svc.quote(cat, loc, idx, period, n)
            except (TypeError, ValueError) as e:
                raise ApiError(str(e) or 'не выбрана конфигурация') from None
            except BcloudError as e:
                raise ApiError(f'Bobr Cloud: {e}') from None
            plan.append((loc, idx, doms, custom, None))
            total += q['total_kop']
        q = {'total_kop': total}
        bal = await bc_ui(store, buyer_of(store, p)).balance() if total else 0
        if bal < q['total_kop']:
            who = p.get('owner_label') or 'вашего аккаунта'
            raise ApiError(f'Не хватает денег: на балансе {who} {bal / 100:.0f} ₽, нужно {q["total_kop"] / 100:.0f} ₽')
        squads = b.get('squads')
        if squads is not None and (not isinstance(squads, list) or not all(isinstance(x, str) for x in squads)):
            raise ApiError('сквады: список UUID')
        if squads is not None and not squads:  # выбрали «ни одного» — нода не попадёт к пользователям
            raise ApiError('Выберите хотя бы один сквад — без него пользователи не увидят новые ноды')
        mode = b.get('host_mode') or 'simple'
        multi = len(plan) > 1
        btags = b.get('balancer_tags') if isinstance(b.get('balancer_tags'), dict) else {}  # свой тег балансировщика у каждой страны
        try:
            hosts = [svc.host_options(loc, mode, b.get('tags'),
                                      str(btags.get(loc) or ('' if multi else b.get('balancer_tag') or '')),  # нет своего — код страны
                                      str(b.get('balancer_remark') or ''), b.get('balancer_template'))
                     for loc, *_ in plan]
        except ValueError as e:
            raise ApiError(str(e)) from None
        doms_of: dict[str, list[str]] = {}
        for loc, _, doms, *_ in plan:
            doms_of.setdefault(loc, []).extend(doms)
        places = await places_of(p, b.get('host_order'), doms_of)
        for host in hosts:
            if host.get('balancer'):
                host['balancer']['join'] = b.get('join_country') is not False
        for host in hosts:  # уникальные настройки: порт, отпечаток и маску каждая нода выберет сама при установке
            host.update({'stealth': True} if b.get('stealth') else {'final_mask': mask, 'port': port})
            if entries:
                host['entries'] = entries
        # между проверкой имён и этой строкой был запрос в Bobr Cloud: тот же запрос, отправленный дважды, купил бы второй сервер
        if set(checked) & (store.used_domains() - set(free or ())):
            raise ApiError('Установка этих нод уже запущена — ход в «Задачах»', 409)
        near, stok = None, str(b.get('scale_tok') or '')
        if stok and autopilot is not None and autopilot.scale_owner(stok) == p['id']:      # докупка из «Решений»
            near = {'autoscale': True, 'scale_for': autopilot.get(f'ap:scaleask:{stok}').get('uuid')}
        ids = []
        for (loc, idx, doms, custom, servers), host in zip(plan, hosts):
            note = {'rebuild': {'uuid': rebuild['uuid'], 'ip': rebuild['ip'] if engine.is_ip(rebuild['address']) else '',
                                'reinstall': rebuild['reinstall'], 'from': rebuild['node']}} \
                if rebuild and servers and int(servers[0]['id']) == rebuild['server_id'] else None
            note = {**(note or {}), **xenc_note, **(near or {})} or None
            ids += await svc.create_jobs(store, runner, int(request['user']['id']), p['id'], cat, loc, idx, period, doms,
                                         squads, str(b.get('remark') or '')[:100], host,
                                         'en' if b.get('remark_lang') == 'en' else 'ru', places, extras, custom, servers, note=note,
                                         script_id=script)
        if near and ids:
            autopilot.scale_done(stok, uid_of(request), audit.who_of(request['user']), ', '.join(checked))
        return J({'ids': ids})

    # ── мои скрипты ──
    sdir = Path(runner.logdir).parent / 'scripts'
    sdir.mkdir(parents=True, exist_ok=True)

    def script_or_404(sid) -> dict:
        s = store.script(int(sid))
        if not s:
            raise ApiError('Скрипт не найден', 404)
        return s

    def gemini():
        return ai.client(store)

    def script_summary(s: dict) -> dict:
        used = [p['name'] for p in store.profiles() if p.get('script_id') == s['id']]
        return {'id': s['id'], 'title': (s.get('recipe') or {}).get('title') or s['path'], 'path': s['path'],
                'repo': f'{s["owner"]}/{s["repo"]}', 'sha': s['sha'][:12], 'status': s.get('status', 'draft'),
                'has_recipe': bool(s.get('recipe')), 'used_by': used,
                'profile_mode': ((s.get('recipe') or {}).get('profile') or {}).get('mode')}

    def script_view(s: dict) -> dict:
        out = {**script_summary(s), 'url': s.get('url'), 'sha_full': s['sha'], 'sha256': s['sha256'], 'size': s['size'],
               'analysis': s.get('analysis'), 'recipe': s.get('recipe'),
               'describe': sc.describe(s['recipe']) if s.get('recipe') else None,
               'chat': [m for m in s.get('chat', []) if not m.get('hidden')],
               'github': f'https://github.com/{s["owner"]}/{s["repo"]}/blob/{s["sha"]}/{s["path"]}'}
        return out

    @r.get('/api/scripts')
    async def scripts_list(request):
        """Пользователям — только утверждённые скрипты: их можно выбрать в своей группе."""
        ss = store.scripts() if is_admin(request) else [x for x in store.scripts() if x.get('status') == 'approved']
        out = [script_summary(x) for x in ss]
        if not is_admin(request):
            mine = {p['name'] for p in my_profiles(request)}
            for x in out:
                x['used_by'] = [n for n in x['used_by'] if n in mine]
        return J({'scripts': out, 'gemini': bool(ai.main(store)) if is_admin(request) else None})

    @r.post('/api/scripts/resolve')
    async def scripts_resolve(request):
        b = await body(request)
        return J(await sc.resolve(str(b.get('url') or '')))

    @r.post('/api/scripts')
    async def scripts_add(request):
        b = await body(request)
        res = await sc.resolve(str(b.get('url') or ''))
        path = b.get('path') or res['path']
        if not path:
            return J({'choose': res['candidates'], 'sha': res['sha']})
        if res['candidates'] and path not in {c['path'] for c in res['candidates']}:
            raise ApiError('такого файла нет в репозитории')
        f = await sc.fetch(res['owner'], res['repo'], res['sha'], path)
        s = {'url': str(b.get('url')), 'owner': res['owner'], 'repo': res['repo'], 'ref': res['ref'], 'sha': res['sha'],
             'path': path, 'sha256': f['sha256'], 'size': f['size'], 'status': 'draft', 'chat': [], 'analysis': None,
             'recipe': None, 'created_at': time.time()}
        s['id'] = store.save_script(s)
        (sdir / f'{s["id"]}.sh').write_text(f['text'], encoding='utf-8')
        (sdir / f'{s["id"]}.readme').write_text(f['readme'], encoding='utf-8')
        return J({'id': s['id']})

    def merge_answer(s: dict, raw: dict) -> dict:
        a = sc.apply_answer(raw)
        s['analysis'] = {k: a[k] for k in ('summary', 'recommendations', 'risks', 'questions', 'recipe_error')}
        if a['recipe']:
            if a['recipe'] != s.get('recipe'):
                s['status'] = 'draft'  # новый рецепт снова нужно утвердить
            s['recipe'] = a['recipe']
        show = a['summary']
        if a['questions']:
            show += '\n\nВопросы:\n' + '\n'.join(f'• {q}' for q in a['questions'])
        if a['recipe_error']:
            show += f'\n\n⚠️ Рецепт не прошёл проверку: {a["recipe_error"]}'
        s['chat'].append({'role': 'model', 'text': json.dumps(raw, ensure_ascii=False), 'show': show, 'ts': time.time()})
        return s

    def turns(s: dict) -> list[dict]:
        return [{'role': m['role'], 'text': m['text']} for m in s['chat']]

    @r.post('/api/scripts/{sid}/analyze')
    async def scripts_analyze(request):
        s = script_or_404(request.match_info['sid'])
        text = (sdir / f'{s["id"]}.sh').read_text(encoding='utf-8')
        readme = (sdir / f'{s["id"]}.readme').read_text(encoding='utf-8') if (sdir / f'{s["id"]}.readme').exists() else ''
        s['chat'] = [{'role': 'user', 'text': sc.first_turn(s, text, readme), 'hidden': True, 'ts': time.time()}]
        g = gemini()
        raw = await g.ask(sc.SYSTEM, turns(s))
        s['model'] = g.model
        store.save_script(merge_answer(s, raw))
        return J(script_view(s))

    @r.post('/api/scripts/{sid}/chat')
    async def scripts_chat(request):
        s = script_or_404(request.match_info['sid'])
        text = str((await body(request)).get('text') or '').strip()[:4000]
        if not text:
            raise ApiError('пустое сообщение')
        if not s['chat']:
            raise ApiError('сначала нажмите «Разобрать»')
        s['chat'].append({'role': 'user', 'text': text, 'ts': time.time()})
        cur = json.dumps(s.get('recipe'), ensure_ascii=False) if s.get('recipe') else 'нет'
        g = gemini()
        try:
            raw = await g.ask(sc.SYSTEM, turns(s)[:-1] + [{'role': 'user', 'text': (
                f'{text}\n\n(Текущий рецепт после ручных правок администратора: {cur}. '
                'Ответь тем же JSON целиком: summary, recommendations, risks, questions, recipe.)')}])
        except sc.ScriptError:
            s['chat'].pop()
            raise
        store.save_script(merge_answer(s, raw))
        return J(script_view(s))

    @r.get('/api/scripts/{sid}')
    async def scripts_get(request):
        return J(script_view(script_or_404(request.match_info['sid'])))

    @r.put('/api/scripts/{sid}/recipe')
    async def scripts_recipe(request):
        s = script_or_404(request.match_info['sid'])
        rec = (await body(request)).get('recipe')
        if isinstance(rec, str):
            try:
                rec = json.loads(rec)
            except ValueError as e:
                raise ApiError(f'рецепт: неверный JSON ({e})') from None
        s['recipe'] = sc.clean_recipe(rec)
        s['status'] = 'draft'
        store.save_script(s)
        return J(script_view(s))

    @r.post('/api/scripts/{sid}/approve')
    async def scripts_approve(request):
        s = script_or_404(request.match_info['sid'])
        if not s.get('recipe'):
            raise ApiError('сначала получите рецепт')
        s['status'], s['approved_at'] = 'approved', time.time()
        store.save_script(s)
        return J(script_view(s))

    @r.delete('/api/scripts/{sid}')
    async def scripts_delete(request):
        s = script_or_404(request.match_info['sid'])
        used = [p['name'] for p in store.profiles() if p.get('script_id') == s['id']]
        if used:
            raise ApiError('Скрипт выбран в группах: ' + ', '.join(used))
        store.delete_script(s['id'])
        for ext in ('sh', 'readme'):
            (sdir / f'{s["id"]}.{ext}').unlink(missing_ok=True)
        return J({'ok': True})

    @r.post('/api/check/github')
    async def check_github(_):
        code, core = await github_limit()
        if code == 200:
            return J({'ok': True, 'message': f'Лимит {core.get("limit")} запросов в час, осталось {core.get("remaining")}'
                      + ('' if store.get('github_token') else ' — без токена')})
        return J({'ok': False, 'message': 'GitHub не принял токен' if code == 401 else f'API GitHub не отвечает (код {code or "нет связи"})'})

    @r.post('/api/check/ai/{name}')
    async def check_ai(request):
        """Маленький настоящий запрос: так видно и неверный ключ, и пустой баланс, и недоступную модель."""
        name = request.match_info['name']
        if name not in ai.PROVIDERS:
            raise ApiError('Нет такой нейросети', 404)
        try:
            g = ai.client(store, name, 'agent')
            if name == 'gemini':
                ms = await g.models()
                model = g.model or sc.Gemini.pick(ms)
                return J({'ok': model in ms, 'message': f'Ключ работает. Модель: {model}' if model in ms else f'Модели {model} нет среди доступных'})
            store.set(f'ai_models:{name}', '')
            await g.ask('Проверка связи. Ответь строго JSON: {"ok": true}', [{'role': 'user', 'text': 'Ответь JSON {"ok": true}'}])
            return J({'ok': True, 'message': f'Ключ работает. Модель: {g.model}'})
        except sc.ScriptError as e:
            return J({'ok': False, 'message': str(e)})

    @r.get('/api/ai/{name}/models')
    async def ai_models(request):
        name = request.match_info['name']
        if name not in ai.PROVIDERS:
            raise ApiError('Нет такой нейросети', 404)
        return J(await ai.choices(store, name))

    # ── помощник ──
    class AgentSrc:
        """Данные для инструментов помощника — те же, что видит администратор в панели; только чтение."""
        nodes = staticmethod(lambda p: panel_nodes_load(p))
        diagnose = staticmethod(lambda p, uuid: diagnose_load(p, uuid))
        rent = staticmethod(lambda p: rent_load(p))
        load = staticmethod(lambda pid, uuid: autopilot.load_of(pid, uuid, hist=True) if autopilot else {})
        log_path = staticmethod(lambda jid: runner.log_path(jid))

        @staticmethod
        async def ssh(p: dict, n: dict) -> dict:
            from . import sshaccess
            acc, _ = await ssh_auto(p, n)
            ip = (bot_jobs_by_ip(p['id']).get(n['address']) or {}).get('ip') or n['address']
            return {'ip': ip, **sshaccess.to_node(acc, runner.bot_key()[0]), 'known_hosts': runner.known_hosts()} if acc else {}

    helper = agent_mod.Agent(store, AgentSrc)

    @r.get('/api/agent')
    async def agent_view(request):
        return J(helper.view(uid_of(request)))

    @r.post('/api/agent')
    async def agent_ask(request):
        b = await body(request)
        tz = b.get('tz') if isinstance(b.get('tz'), int) and -840 <= b['tz'] <= 840 else 180
        helper.ask(uid_of(request), store.profiles(), str(b.get('text') or ''), tz, bool(b.get('second')))
        return J(helper.view(uid_of(request)))

    @r.post('/api/agent/stop')
    async def agent_stop(request):
        helper.stop(uid_of(request))
        await asyncio.sleep(0)
        return J(helper.view(uid_of(request)))

    @r.delete('/api/agent')
    async def agent_clear(request):
        helper.clear(uid_of(request))
        return J(helper.view(uid_of(request)))

    # ── задачи ──
    # на сервере осталось чужое (прежняя нода, nginx, занятый порт): простой повтор не поможет — нужна чистая система
    LEFTOVER = re.compile(r'уже установлен nginx|сторонней конфигурации|address already in use|порт 443 (так и не освободился|всё ещё занят)'
                          r'|nginx не удалился|already installed|is already in use|уже существует; (данные|его содержимое) не перезапис'
                          r'|требуется разбор прежней|разбор предыдущей установки|порт (80|443) уже занят|правила (NAT|nftables) DNAT'
                          r'|уже есть (Nuvrion Traffic Control|контейнер ноды)|не управляемая установка', re.I)

    def retry_kind(j: dict) -> str:
        """Что предложить у упавшей задачи: wipe — почистить сервер (мешает старое), reinstall — чистить уже пробовали, нужна
        новая система (бот умеет у Bobr Cloud и хостеров с ключом), retry — просто повторить (сеть, apt, DNS — пройдёт само)."""
        d = j['data']
        if j['status'] != 'failed' or d.get('kind') in SERVICE_KINDS or not d.get('ip'):
            return 'retry'
        swept = bool((d.get('rebuild') or {}).get('swept'))
        old = ('reinstall' if d.get('server_id') or d.get('lux') or (d.get('rebuild') or {}).get('lux') else 'retry') if swept else 'wipe'
        tail = ''
        path = runner.log_path(j['id'])
        if path.exists():
            with open(path, 'rb') as f:
                f.seek(max(0, path.stat().st_size - 6000))
                tail = engine.strip_ansi(f.read().decode('utf-8', 'replace'))
        last = tail.rsplit('===== ', 1)[-1]  # только последний запуск задачи
        return old if LEFTOVER.search(last) or LEFTOVER.search(j['error'] or '') or (d.get('ai') or {}).get('retry') == 'clean' else 'retry'

    SSH_FAIL = re.compile(r'SSH|ssh|Permission denied|войти|пароль|ключ|Connection (refused|timed out|reset)|No route to host|timed out|Host key|хост-ключ', re.I)

    def job_view(j: dict, full: bool = False) -> dict:
        d = j['data']
        out = {'id': j['id'], 'domain': d['domain'], 'status': j['status'], 'stage': j['stage'], 'error': j['error'],
               'flag': d.get('flag', ''), 'loc_name': d.get('loc_name', ''), 'spec': d.get('spec', ''),
               'ip': d.get('ip'), 'created_at': j['created_at'], 'updated_at': j['updated_at'],
               'profile': (store.profile(j['profile_id']) or {}).get('name', ''), 'profile_id': j['profile_id']}
        if full:
            out['stages'] = [{'code': c, 'label': lbl} for c, lbl in stages_for(d)]
            out['last'] = runner.last.get(j['id'], '')
            out['can_stop'] = runner.can_stop(j)
            out['password'] = d.get('password', '') if j['status'] == 'done' else ''
            out['server_id'] = d.get('server_id')
            out['location'] = d.get('location')
            out['pre_note'] = d.get('pre_note') or ''
            out['ru_check'], out['ru_note'] = d.get('ru_check') or '', d.get('ru_note') or ''
            out['create_failed'] = bool(d.get('create_failed')) and j['status'] == 'failed'
            out['report'] = d.get('report') if j['status'] == 'failed' else None
            out['ai'] = d.get('ai') if j['status'] == 'failed' else None
            out['ai_ready'] = bool(ai.main(store))
            out['report_to_admin'] = bool(d.get('report_to_admin'))
            out['survey'] = d.get('survey') or ''
            out['retry_kind'] = retry_kind(j) if j['status'] == 'failed' else ''
            out['can_reinstall'] = j['status'] == 'failed' and bool(d.get('server_id')) and d.get('kind') not in SERVICE_KINDS
            out['ip_blocked'] = j['status'] == 'failed' and 'уже заблокирован в России' in (j['error'] or '') and bool(d.get('ip'))
            rb = d.get('rebuild') or {}
            out['lux'] = bool(rb.get('lux') or d.get('lux'))
            out['lux_by'] = d.get('lux_by') or ''
            out['lux_name'] = hosters.split(rb.get('lux') or d.get('lux'))[0].NAME if out['lux'] else ''
            if out['lux'] and j['status'] == 'failed':
                out['can_reinstall'] = True
            if rb.get('own') and j['status'] == 'failed':  # свой сервер: переустановка системы — в кабинете хостера
                out['hoster_url'] = store.get(f'hosterurl:{j["profile_id"]}:{rb.get("ip") or d.get("ip")}') or ''
            if j['status'] == 'failed' and SSH_FAIL.search(j['error'] or ''):  # упала на входе — окно нового доступа
                acc = (runner.ssh_of(j['profile_id'], d['node_uuid']) if d.get('node_uuid') else {}) or d.get('ssh') or {}
                at = ((d.get('new_ip') or d.get('old_ip')) if d.get('kind') == 'reip' else d.get('ip')) or ''
                if at and not engine.is_ip(at):   # нода, поставленная не ботом, записана по домену
                    at = resolve(at)
                out['access'] = {'ip': at, 'why': ssh_hint(j['error'] or ''),
                                 'user': acc.get('user') or 'root', 'port': acc.get('port') or 22, 'key': acc.get('key') or '',
                                 'node': bool(d.get('node_uuid'))}
            path = runner.log_path(j['id'])
            if path.exists():
                with open(path, 'rb') as f:
                    f.seek(max(0, path.stat().st_size - 24000))
                    out['log'] = engine.strip_ansi(f.read().decode('utf-8', 'replace')).replace('\r', '')
            else:
                out['log'] = ''
        return out

    def job_or_404(jid, request) -> dict:
        try:
            j = store.job(int(jid))
        except (TypeError, ValueError):
            j = None
        if not j or not (is_admin(request) or can(request, store.profile(j['profile_id']))):
            raise ApiError('Задача не найдена', 404)
        return j

    @r.get('/api/jobs')
    async def jobs(request):
        pid = request.query.get('pid')
        if is_admin(request):
            js = store.jobs(500 if pid else 60)
        else:
            ids = {p['id'] for p in my_profiles(request)}
            js = [j for j in store.jobs(1000) if j['profile_id'] in ids][:500 if pid else 60]
        if pid:
            js = [j for j in js if str(j['profile_id']) == pid]
        over = await asyncio.to_thread(store.cached, 'settled', lambda: svc.settled(store.jobs(500, include_hidden=True))) if any(j['status'] == 'failed' for j in js) else {}
        return J({'jobs': [{**job_view(j), **({'over': over[j['id']]} if j['id'] in over else {})} for j in js]})

    @r.get('/api/jobs/{jid}')
    async def job(request):
        j = job_or_404(request.match_info['jid'], request)
        out = await asyncio.to_thread(job_view, j, True)
        return J({**out, 'lux_mine': out['lux'] and lux_job_mine(request, j)})   # внутри бывают DNS и сеть

    @r.post('/api/jobs/{jid}/explain')
    async def job_explain(request):
        """Разобрать упавшую задачу нейросетью (на ключе администратора)."""
        j = job_or_404(request.match_info['jid'], request)
        return J({'ai': await aihelp.explain_job(store, j['id'], runner.log_path(j['id']))})

    @r.post('/api/profiles/{pid}/where')
    async def where_buy(request):
        """Куда лучше поставить ноду — совет нейросети; {uuid} — вместо какой ноды."""
        p = profile_or_404(request.match_info['pid'], request)
        b, old = await body(request), None
        found = monitor.find_node(p['id'], str(b['uuid'])) if b.get('uuid') and monitor is not None else None
        if found:
            st = found[2]
            bd = bot_jobs_by_ip(p['id']).get(st['addr']) or {}
            old = {'country': bd.get('loc_name') or st.get('country'), 'spec': bd.get('spec'), 'closed': monitor.how_of(p, st),
                   'neighbors': monitor.neigh_of(p, st), 'online': st.get('online_users')}
        return J(await aihelp.where(store, p, await svc.load_catalog(store, p), old))

    @r.get('/api/profiles/{pid}/config-check')
    async def config_check_get(request):
        p = profile_or_404(request.match_info['pid'], request)
        (cps,), _ = await cached(p, 'profiles')
        return J({'profiles': aihelp.config_view(store, p, cps['configProfiles']), 'ready': bool(ai.main(store))})

    @r.post('/api/profiles/{pid}/config-check')
    async def config_check(request):
        """{uuid} — проверить конфиг профиля Xray нейросетью. Ключи, пароли и пользователи вырезаются."""
        p = profile_or_404(request.match_info['pid'], request)
        uuid = str((await body(request)).get('uuid') or '')
        (cps,), _ = await cached(p, 'profiles', stale_ok=False)
        cp = next((x for x in cps['configProfiles'] if x['uuid'] == uuid), None)
        if not cp:
            raise ApiError('Профиля нет в панели', 404)
        await aihelp.check_config(store, p, cp)
        return J({'profiles': aihelp.config_view(store, p, cps['configProfiles']), 'ready': True})

    @r.post('/api/jobs/{jid}/retry')
    async def retry(request):
        j = job_or_404(request.match_info['jid'], request)
        if j['status'] != 'failed':
            raise ApiError('Повторить можно только задачу с ошибкой')
        try:  # без тела — обычный повтор (так зовут старые клиенты и кнопка в Telegram)
            b = await body(request) if request.can_read_body else {}
        except ApiError:
            b = {}
        d, msg = j['data'], ''
        if b.get('force') and d.get('ip'):  # IP заблокирован в России, а ставить всё равно (например, ради CDN)
            store.patch_job_data(j['id'], ip_checked=d['ip'], ip_blocked=True)
            msg = 'Ставлю, хотя IP заблокирован в России'
        elif b.get('wipe'):  # пользователь сам выбрал «почистить сервер и повторить»
            if d.get('kind') in SERVICE_KINDS or not d.get('ip'):
                raise ApiError('Почистить можно только сервер, на который ставится нода')
            rb = d.get('rebuild') or {'uuid': '', 'ip': ''}
            store.patch_job_data(j['id'], ai=None, rebuild={k: v for k, v in rb.items() if k not in ('reinstall_at', 'old_pw', 'fresh', 'left', 'reinstall')}
                                 | {'wiped': False, 'done': False, 'swept': True})
            msg = 'Бот уберёт с сервера прежнюю ноду и поставит новую'
        elif b.get('reinstall'):  # пользователь сам выбрал «переустановить систему и повторить»
            rb = d.get('rebuild') or {'uuid': '', 'ip': ''}
            lux = rb.get('lux') or d.get('lux')
            if lux and not lux_job_mine(request, j):
                raise ApiError('Сервер — в чужом аккаунте хостера: переустановить его может только тот, чей ключ', 403)
            if lux:
                rb = {**rb, 'lux': lux, 'own': True}
            elif not d.get('server_id') or d.get('kind') in SERVICE_KINDS:
                raise ApiError('Переустановить систему можно только у сервера из Bobr Cloud, LuxHost или TurtleGuard')
            store.patch_job_data(j['id'], rebuild={k: v for k, v in rb.items() if k not in ('reinstall_at', 'old_pw', 'fresh')}
                                 | {'reinstall': True, 'wiped': False, 'done': False})
            msg = (hosters.split(lux)[0].NAME if lux else 'Bobr Cloud') + ' переустановит систему (3–10 минут), потом бот поставит ноду начисто'
        else:
            msg = 'Повторяю с места остановки — сервер не трогаю'
        store.update_job(j['id'], status='queued', error='')
        runner.start(j['id'])
        return J({'ok': True, 'rebuy': buys_again(d), 'message': msg})

    @r.post('/api/jobs/{jid}/stop')
    async def job_stop(request):
        """Остановить установку ноды: текущая команда прерывается, дальше — «Повторить» или скрыть."""
        j = job_or_404(request.match_info['jid'], request)
        if not runner.can_stop(j):
            raise ApiError('Остановить можно только установку ноды, пока бот работает на сервере')
        ok = await runner.stop(j['id'])
        return J({'ok': True, 'stopped': ok, 'message': 'Сервер остаётся у вас. «Повторить» продолжит установку' if ok else 'Закончу текущий шаг и остановлюсь'})

    @r.post('/api/jobs/{jid}/access')
    async def job_access(request):
        """Задача упала на входе по SSH: новый IP, порт, пользователь, пароль или ключ. Бот проверяет вход и повторяет задачу.
        Нода сменила IP — сначала задача смены IP (DNS, адрес в панели), а за ней — эта."""
        from . import sshaccess
        j = job_or_404(request.match_info['jid'], request)
        if j['status'] != 'failed':
            raise ApiError('Новый доступ можно указать только у задачи с ошибкой')
        p = store.profile(j['profile_id'])
        d, b = j['data'], await body(request)
        uuid = d.get('node_uuid') or ''
        cur = (runner.ssh_of(p['id'], uuid) if uuid else {}) or d.get('ssh') or ({'user': 'root', 'password': d['password']} if d.get('password') else {})
        try:
            acc = sshaccess.clean(b, cur, runner.keydir)
        except ValueError as e:
            raise ApiError(str(e)) from None
        old_ip = (d.get('new_ip') or d.get('old_ip')) if d.get('kind') == 'reip' else d.get('ip')  # куда задача заходит по SSH
        ip = str(b.get('ip') or '').strip() or old_ip or ''
        if old_ip and not engine.is_ip(old_ip):   # в задаче — домен ноды: тот же сервер по IP — это не переезд
            here = await asyncio.to_thread(resolve, old_ip)
            ip = here if ip == old_ip else ip
            old_ip = here or old_ip
        if not engine.is_ip(ip) or ':' in ip:
            raise ApiError('IP сервера: адрес IPv4, например 203.0.113.10')
        if svc.tenant_group(store, p, admins) and ip != old_ip:  # адрес задаёт пользователь: во внутреннюю сеть и на чужие серверы бота — нет
            from .diagnose import _public
            if not _public(ip) or svc.foreign_server(store, p['id'], ip):
                raise ApiError('Этот IP указать нельзя')
        no_foreign_bot_key(request, {'key': acc.get('key')}, p, ip)
        if (d.get('rebuild') or {}).get('fresh') and not (d.get('rebuild') or {}).get('wiped'):
            engine.forget_host(runner.known_hosts(), ip)  # систему переустановили у хостера — у сервера новый ключ SSH
        res = await ssh_check(ip, acc)
        if not res['ok']:
            return J(res)
        if uuid:
            store.set(f'node_ssh:{p["id"]}:{uuid}', json.dumps(acc))
        else:
            store.patch_job_data(j['id'], ssh=acc, own=True) if d.get('own') else store.patch_job_data(j['id'], password=acc['password'] or d.get('password', ''))
        if ip != old_ip and uuid and d.get('kind') != 'reip':  # нода переехала на другой IP: сначала перепривязка, потом повтор
            rid = await reip_start(p, uuid, 'manual', ip, int(uid_of(request)), then_job=j['id'])
            return J({**res, 'reip': rid, 'message': res['message'] + f'. Сначала бот перепривяжет ноду на {ip} (задача #{rid}), потом повторит эту'})
        if ip != old_ip:
            store.patch_job_data(j['id'], **({'new_ip': ip} if d.get('kind') == 'reip' else {'ip': ip}))
        store.update_job(j['id'], status='queued', error='')
        runner.start(j['id'])
        return J({**res, 'message': res['message'] + '. Повторяю задачу'})

    @r.post('/api/jobs/{jid}/hide')
    async def hide(request):
        j = job_or_404(request.match_info['jid'], request)
        if j['status'] in ACTIVE:
            raise ApiError('Задача ещё в работе')
        store.update_job(j['id'], hidden=1)
        return J({'ok': True})

    # ── мониторинг доступности из России ──
    def mon():
        if monitor is None:
            raise ApiError('Мониторинг выключен', 404)
        return monitor

    def checker_or_404(cid, request, manage: bool = True) -> dict:
        """Чекеры общие для всех: опросы видят все, а менять и удалять может тот, кто добавил, и администратор."""
        try:
            ch = store.checker(int(cid))
        except (TypeError, ValueError):
            ch = None
        if not ch:
            raise ApiError('Чекер не найден', 404)
        if manage and not is_admin(request) and str(ch.get('created_by') or '') != str(uid_of(request)):
            raise ApiError('Этот чекер добавил другой пользователь — менять его может он или администратор', 403)
        return ch

    @r.get('/api/monitor')
    async def monitor_view(request):
        v = mon().view()
        ids = {p['id'] for p in my_profiles(request)}
        v['groups'] = [g for g in v['groups'] if g['id'] in ids]
        for g in v['groups']:
            g['sub_hint'] = hint((store.profile(g['id']) or {}).get('mon_sub') or '')
        me, admin = str(uid_of(request)), is_admin(request)
        cks = []
        for c in v['checkers']:
            raw = store.checker(c['id']) or {}
            mine = admin or str(raw.get('created_by') or '') == me
            c.update(mine=mine, by=user_label(raw['created_by']) if raw.get('created_by') else ('администратор' if not admin else ''))
            if not mine:  # чужой чекер: только имя и как он проверяет — без адреса, доступа и журнала
                c = {k: c.get(k) for k in ('id', 'name', 'region', 'status', 'polled_at', 'poll_error', 'proxies', 'online', 'mine', 'by')}
                c['poll_error'] = 'не отвечает' if c.get('poll_error') else ''
            cks.append(c)
        v['checkers'] = cks
        from .monitor import REGIONS
        v['regions'] = REGIONS
        v['bot_key'] = runner.bot_key()[1]
        v['scripts'] = [{'id': x['id'], 'title': x.get('title') or x.get('path')} for x in store.scripts() if x.get('status') == 'approved']
        return J(v)

    def sub_why(p: dict) -> dict:
        """Почему у группы нет проверок: {text, by: [[чекер, причина]]}; {} — помех не видно."""
        from . import billing
        if not p.get('mon_sub') or monitor is None:
            return {}
        if p['id'] in billing.paused_profiles(store):
            return {'text': 'У владельца группы закончилась подписка на бота, поэтому бот её не проверяет.', 'by': []}
        mine = [c for c in store.checkers() if any(pid == p['id'] for pid, _ in monitor.subs(c))]
        run = [c for c in mine if c.get('status') == 'running']
        if not run:
            return {'text': 'Нет ни одного работающего чекера для этой группы.', 'by': []}
        if e := store.get(f'mon_err:{p["id"]}'):
            return {'text': f'Панель группы не отвечает: {e}', 'by': []}
        by = monitor.why_of(p['id']).get('by') or {}
        rows = [[c.get('name') or 'Чекер', 'чекер не отвечает' if c.get('poll_error') else (by.get(str(c['id'])) or {}).get('text') or ''] for c in run]
        return {'text': '', 'by': [x for x in rows if x[1]]}

    @r.get('/api/profiles/{pid}/hosts/{uuid}/why')
    async def host_why(request):
        """Почему хост ещё ни разу не проверен: берём подписку чекеров и смотрим, есть ли он в ней."""
        from . import autowatch, subfeed
        p = profile_or_404(request.match_info['pid'], request)
        (hosts,), _ = await cached(p, 'hosts')
        x = next((h for h in hosts if h['uuid'] == request.match_info['uuid']), None)
        if not x:
            raise ApiError('Хост не найден', 404)
        if not p.get('mon_sub'):
            return J({'text': 'У группы не указана подписка для проверки.'})
        w = sub_why(p)
        if w.get('text'):
            return J({'text': w['text']})
        try:
            cfgs = await asyncio.to_thread(subfeed.load, p['mon_sub'], svc.tenant_group(store, p, admins))
        except engine.StepError as e:
            return J({'text': f'Чекерам нечего проверять: {e}.'})
        if not subfeed.has(cfgs, x):
            panel = engine.Panel(p['panel_url'], p['panel_token'], p.get('panel_cookie', ''))
            try:
                got = await asyncio.to_thread(autowatch.cover, store, p, panel, hosts, {x['uuid']}, True)
                squads = (await asyncio.to_thread(panel.call, 'GET', '/api/internal-squads'))['internalSquads']
            except engine.StepError as e:
                return J({'text': f'В подписке чекеров этого хоста нет, а панель не ответила: {e}'})
            if got.get('added'):
                mon().resync_now()
                return J({'text': f'Пользователь чекеров не видел этот хост. Добавил ему сквад «{got["added"][0]}», результат будет через несколько минут.'})
            ib = autowatch._ib(x)
            if ib and not any(ib in {i['uuid'] if isinstance(i, dict) else i for i in s.get('inbounds') or []} for s in squads):
                return J({'text': 'Вход этого хоста не отмечен ни в одном скваде. Его не получают ни чекеры, ни клиенты. Отметьте его в скваде в панели.'})
            err = json.loads(store.get(f'mon_cover:{p["id"]}') or '{}').get('err') or ''
            return J({'text': 'В подписке пользователя чекеров этого хоста нет' + (f', а проверить его сквады не вышло: {err}.' if err else
                      '. Сквады у него подходящие — проверьте в панели, не ограничен ли хост и активен ли пользователь.')})
        by = [f'{a}: {b}' for a, b in w.get('by') or []]
        return J({'text': 'В подписке чекеров хост есть. ' + ('; '.join(by) + '.' if by else 'Первый результат обычно приходит за 5–10 минут.')})

    @r.get('/api/profiles/{pid}/hosts/watch')
    async def hosts_watch(request):
        """Хосты группы для раздела «Хосты»: какие проверяются отдельно и как они проходят из России."""
        from .monitor import watched_hosts
        p = profile_or_404(request.match_info['pid'], request)
        (hosts,), _ = await cached(p, 'hosts')
        kinds = json.loads(store.get(f'host_kinds:{p["id"]}') or '{}')
        watch = watched_hosts(p)
        on_auto = p.get('mon_auto') is not False
        auto = set(json.loads(store.get(f'host_auto:{p["id"]}') or '[]')) if on_auto else set()
        reach = {}
        if any(h.get('isHidden') for h in hosts):  # скрытые: через какие балансировщики они попадают в подписку
            try:
                reach = engine.host_reach(hosts, (await PC.get(p, 'templates', max_age=PC_HOT))[0])
            except engine.StepError:
                reach = {}
        mon_st = store.mon_all(f'{p["id"]}:host:')
        from . import hosthist
        hist, owners, now = json.loads(store.get(f'host_hist:{p["id"]}') or '{}'), json.loads(store.get(f'host_nodes:{p["id"]}') or '{}'), time.time()
        keep = ('status', 'data', 'fail', 'up', 'total', 'by', 'checked_at', 'since')
        out = []
        for h in hosts:
            kind = kinds.get(h['uuid'], '')
            st = mon_st.get(f'{p["id"]}:host:{h["uuid"]}')
            out.append({'uuid': h['uuid'], 'remark': h.get('remark') or '', 'address': h.get('address') or '', 'port': h.get('port'),
                        'kind': kind, 'hidden': bool(h.get('isHidden')), 'tags': h.get('tags') or [],
                        **({'reach': reach[h['uuid']]} if h['uuid'] in reach else {}),
                        'watched': kind != 'disabled' and watch.get(h['uuid'], kind == 'loose' or h['uuid'] in auto),
                        'node': owners.get(h['uuid'], ''), 'hist': hosthist.view(hist.get(h['uuid']), now, (st or {}).get('by') or {}),
                        'mon': {k: st.get(k) for k in keep} if st else None})
        cov = json.loads(store.get(f'mon_cover:{p["id"]}') or '{}') if on_auto and p.get('mon_sub') else {}
        return J({'hosts': out, 'auto': on_auto, 'why': sub_why(p), 'cover_err': cov.get('err') or '', 'enabled': bool(p.get('mon_sub')), 'known': bool(kinds), 'checkers': {str(c['id']): c.get('name') or 'Чекер' for c in store.checkers()}})

    @r.post('/api/profiles/{pid}/hosts/watch')
    async def hosts_watch_set(request):
        """Проверять ли хосты отдельно: {uuid, on} или сразу несколько {uuids: [...], on}.
        Выключенный пропадает из мониторинга при следующем опросе."""
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        uuids = b.get('uuids') if isinstance(b.get('uuids'), list) else [b.get('uuid')]
        uuids = [str(u or '') for u in uuids][:2000]
        if not uuids or not all(re.fullmatch(r'[0-9a-fA-F-]{8,64}', u) for u in uuids):
            raise ApiError('Хост не указан')
        p = store.profile(p['id'])
        p['mon_hosts'] = {**(p.get('mon_hosts') or {}), **{u: bool(b.get('on')) for u in uuids}}
        if len(p['mon_hosts']) > 2000:
            raise ApiError('Слишком много хостов')
        store.save_profile(p)
        return J({'ok': True})

    @r.post('/api/checkers')
    async def checker_add(request):
        b = await body(request)
        name = str(b.get('name') or '').strip()[:40] or 'Чекер'
        ip = str(b.get('ip') or '').strip()
        if not engine.is_ip(ip) or ':' in ip:
            raise ApiError('IP сервера: адрес IPv4, например 203.0.113.10')
        if any(x['ip'] == ip for x in store.checkers()):
            raise ApiError('Чекер с этим IP уже есть')
        no_foreign_bot_key(request, b, None, ip)  # свой чекер пользователь ставит по паролю или своему ключу
        from . import sshaccess
        try:
            acc = sshaccess.clean(b, None, runner.keydir)
        except ValueError as e:
            raise ApiError(str(e)) from None
        cid = store.save_checker({'name': name, 'ip': ip, **acc, 'status': 'new', 'created_at': int(time.time()),
                                  **({} if is_admin(request) else {'created_by': uid_of(request)})})
        mon().install(cid)
        return J({'id': cid})

    @r.post('/api/checkers/{cid}')
    async def checker_edit(request):
        """Название, федеральный округ и ссылка на хостера (панель или сайт, где арендован сервер чекера)."""
        from .monitor import REGIONS
        ch = checker_or_404(request.match_info['cid'], request)
        b = await body(request)
        patch = {}
        if 'name' in b:
            name = ' '.join(str(b['name'] or '').split())[:40]
            if not name:
                raise ApiError('Название не может быть пустым')
            patch['name'] = name
        if 'region' in b:
            if b['region'] not in ('', None, *REGIONS):
                raise ApiError('Неизвестный регион')
            patch['region'] = b['region'] or ''
        if 'hoster_url' in b:
            url = str(b['hoster_url'] or '').strip()[:300]
            if url and not re.match(r'^https?://', url, re.I):
                url = 'https://' + url
            if url and not re.fullmatch(r'https://[^\s/$.?#][^\s]*', url, re.I):
                raise ApiError('Ссылка на хостера: адрес сайта с https://, например https://cloud.example.com')
            patch['hoster_url'] = url
        store.patch_checker(ch['id'], **patch)
        return J({'ok': True})

    @r.post('/api/checkers/{cid}/install')
    async def checker_install(request):
        ch = checker_or_404(request.match_info['cid'], request)
        if ch.get('status') == 'installing':
            raise ApiError('Установка уже идёт')
        from . import sshaccess
        b = await body(request)
        if not is_admin(request) and str(b.get('key') or '') == 'bot' and ch.get('key') != 'bot':
            # на ключ бота чекер переводит сам бот после установки по паролю; пользователь — нет
            raise ApiError('Ключ бота подходит только для серверов, которые бот сам купил или поставил в ваших группах. '
                           'Укажите пароль или свой ключ.')
        if any(str(b.get(k) or '').strip() for k in ('user', 'port', 'password', 'key', 'key_text', 'sudo_password')):
            try:  # новый доступ: пустые поля — оставить сохранённое
                store.patch_checker(ch['id'], **sshaccess.clean(b, ch, runner.keydir))
            except ValueError as e:
                raise ApiError(str(e)) from None
        mon().install(ch['id'])
        return J({'ok': True})

    @r.post('/api/checkers/{cid}/forget-hostkey')
    async def checker_forget(request):
        """Забыть ключ сервера чекера — после переустановки или если облако отдало IP новому серверу."""
        ch = checker_or_404(request.match_info['cid'], request)
        engine.forget_host(runner.known_hosts(), ch['ip'], int(ch.get('port') or 22))
        return J({'ok': True, 'message': 'Ключ забыт — при следующем входе бот запомнит новый'})

    @r.delete('/api/checkers/{cid}')
    async def checker_delete(request):
        ch = checker_or_404(request.match_info['cid'], request)
        store.delete_checker(ch['id'])
        if ch.get('api_password'):  # остановить чекер на сервере — по возможности, не дожидаясь
            path, _, kh = mon().keyfiles()
            asyncio.get_running_loop().run_in_executor(None, lambda: ck_stop(ch, path, kh))
        return J({'ok': True})

    def ck_stop(ch, path, kh):
        from . import checker as ck
        try:
            ck.remote(ch, path, kh).run(f'cd {ck.DIR} 2>/dev/null && docker compose down >/dev/null 2>&1; true', 120)
        except Exception:  # noqa: BLE001
            pass

    @r.post('/api/profiles/{pid}/monitor')
    async def monitor_settings(request):
        from . import monitor as M
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        try:
            cfg = M.clean_settings(b, p, store.scripts())
        except ValueError as e:
            raise ApiError(str(e)) from None
        changed = (cfg['mon_sub'] or '') != (p.get('mon_sub') or '')
        store.save_profile({**p, **cfg})
        if changed:
            mon().resync()
        return J({'ok': True, 'resync': changed})

    @r.post('/api/profiles/{pid}/monitor/make-sub')
    async def monitor_make_sub(request):
        """Завести в панели группы пользователя для проверки из России и подключить его подписку к чекерам."""
        from . import checker as ck, subfeed
        p = profile_or_404(request.match_info['pid'], request)
        if p.get('mon_sub'):
            raise ApiError('Подписка для проверки уже указана')
        panel = engine.Panel(p['panel_url'], p['panel_token'], p.get('panel_cookie', ''))
        try:
            u, new = await asyncio.to_thread(subfeed.make_user, panel)
        except engine.StepError as e:
            raise ApiError(f'Не вышло завести пользователя: {e}') from None
        name = u.get('username') or subfeed.USER
        try:
            url = ck.check_sub_url(u.get('subscriptionUrl') or '')
        except ValueError:
            url = ''
        if not url:
            raise ApiError(f'Пользователь {name} в панели есть, но ссылку подписки панель не отдала. Скопируйте её в панели и вставьте сюда')
        p = store.profile(p['id'])
        store.save_profile({**p, 'mon_sub': url})
        mon().resync()
        warn = ''
        try:
            await asyncio.to_thread(subfeed.load, url, svc.tenant_group(store, p, admins))
        except engine.StepError as e:
            warn = f'Но подписка пока не читается: {e}.'
        if not any(c.get('status') == 'running' and any(pid == p['id'] for pid, _ in mon().subs(c)) for c in store.checkers()) \
                and not any(c.get('status') == 'idle' for c in store.checkers()):
            warn = warn or 'Но проверять некому: добавьте чекер в России.'
        return J({'ok': True, 'new': new, 'user': name, 'warn': warn})

    @r.post('/api/profiles/{pid}/monitor/notify')
    async def monitor_notify(request):
        """Уведомления мониторинга: всей группы (quiet) или одной ноды (addr + mute). Проверка и починка не меняются."""
        from . import monitor as M
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        cfg = M.settings_of(p)
        if 'quiet' in b:
            cfg['mon_quiet'] = bool(b['quiet'])
        if b.get('clear'):
            cfg['mon_mute'] = []
        if b.get('addr') is not None:
            addr = str(b['addr']).strip()[:253]
            if not addr:
                raise ApiError('Не указана нода')
            mute = [x for x in cfg['mon_mute'] if x != addr]
            if b.get('mute'):
                if len(mute) >= 500:
                    raise ApiError('Слишком много нод без уведомлений')
                mute.append(addr)
            cfg['mon_mute'] = mute
        store.save_profile({**p, 'mon_quiet': cfg['mon_quiet'], 'mon_mute': cfg['mon_mute']})
        return J({'quiet': cfg['mon_quiet'], 'mute': cfg['mon_mute']})

    def mon_target(src) -> tuple[str, int | None, str]:
        """Токен кнопки и, со страницы ноды, группа и UUID ноды — по ним бот находит именно эту ноду."""
        tok = str(src.get('tok') or '')[:32]
        uuid = str(src.get('uuid') or '')[:64]
        try:
            pid = int(src.get('pid')) if src.get('pid') not in (None, '') else None
        except (TypeError, ValueError):
            pid = None
        return tok, pid, uuid if pid is not None else ''

    @r.post('/api/monitor/action')
    async def monitor_action(request):
        b = await body(request)
        what = b.get('action')
        if what not in ('fix', 'replace', 'ignore', 'confirm'):
            raise ApiError('Неизвестное действие')
        tok, pid, uuid = mon_target(b)
        found = mon().resolve(tok, pid, uuid)
        if found and not can(request, found[0]):
            raise ApiError('Нода не найдена', 404)
        # новая нода: домен, тариф и сквады выбирает администратор — без них покупки нет
        choice = {'zone': str(b.get('zone') or '')[:100], 'idx': b.get('idx'), 'squads': b.get('squads'), 'spec': b.get('spec'), 'loc': str(b.get('loc') or '')[:40]} if what in ('replace', 'confirm') else None
        try:
            return J({'ok': True, 'message': await mon().action(tok, what, choice, pid, uuid)})
        except ValueError as e:
            raise ApiError(str(e)) from None

    @r.get('/api/monitor/replace-plan')
    async def monitor_replace_plan(request):
        """Окно «Сразу новая нода»: домен, тариф и цена — перед покупкой."""
        found = mon().resolve(*mon_target(request.query))
        if not found or not can(request, found[0]):
            raise ApiError('Нода уже в порядке или удалена', 404)
        return J(await mon().replace_plan(found[0], found[2]))

    @r.post('/api/monitor/check')
    async def monitor_check(_):
        m = mon()
        if m._lock.locked():
            raise ApiError('Проверка уже идёт')
        m._bg_task(m.tick(count=False))
        return J({'ok': True})

    @r.get('/api/host')
    async def host_view(_):
        """Нагрузка сервера бота: сейчас, за сутки и вывод — хватает ли VPS."""
        if hostload is None:
            raise ApiError('Замеры выключены', 404)
        if not hostload.now:
            await asyncio.to_thread(hostload.sample)
        return J({**hostload.view(), 'watch': autopilot.peer.view() if autopilot is not None else None})

    def ap_cfg(p: dict) -> dict:
        from . import autopilot as ap
        return ap.auto_cfg(p)

    # ── автопилот: автообновление, нагрузка, аренда, утренняя сводка ──
    def pilot():
        if autopilot is None:
            raise ApiError('Автопилот выключен', 404)
        return autopilot

    @r.get('/api/profiles/{pid}/auto')
    async def auto_get(request):
        from . import autopilot as ap, calm
        p = profile_or_404(request.match_info['pid'], request)
        st = pilot().get(f'ap:upd:{p["id"]}')
        try:
            nodes, _ = await PC.get(p, 'nodes')
        except Exception:  # noqa: BLE001 — панель не ответила: подсказка по онлайну просто не покажется
            nodes = []
        return J({**ap.auto_cfg(p), 'last': {k: st.get(k) for k in ('date', 'tag', 'done', 'failed', 'stopped', 'queue', 'reported')},
                  'os_last': pilot().osup.state(p['id']), 'weekdays': ap.WEEKDAYS, 'calm': calm.view(store, p),
                  'ssh': pilot().sshlock.view(p, nodes if isinstance(nodes, list) else []), 'online': pilot().online_peaks(p['id'], nodes if isinstance(nodes, list) else [])})

    @r.post('/api/profiles/{pid}/auto')
    async def auto_save(request):
        from . import autopilot as ap
        p = profile_or_404(request.match_info['pid'], request)
        try:
            a = ap.clean_auto(await body(request), p)
        except ValueError as e:
            raise ApiError(str(e)) from None
        was = ap.auto_cfg(p)
        store.save_profile({**p, 'auto': a})
        if (was['ssh_lock'], was['ssh_ips']) != (a['ssh_lock'], a['ssh_ips']):
            fresh = store.profile(p['id'])
            pilot()._bg_task(pilot().sshlock.safe(fresh, 'keep' if a['ssh_lock'] else 'open', force=True))
        return J({'ok': True, **a})

    @r.get('/api/profiles/{pid}/ssh')
    async def ssh_get(request):
        p = profile_or_404(request.match_info['pid'], request)
        nodes, _ = await PC.get(p, 'nodes')
        return J(pilot().sshlock.view(p, nodes))

    @r.post('/api/profiles/{pid}/ssh')
    async def ssh_do(request):
        """hour — пустить всех на час (одна нода или вся группа), retry — попробовать закрыть ещё раз."""
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        what = {'hour': 'hour', 'retry': 'keep'}.get(str(b.get('what')))
        if not what:
            raise ApiError('Неизвестное действие')
        lock = pilot().sshlock
        if p['id'] in lock.busy:
            raise ApiError('Уже выполняю — подождите минуту')
        if what == 'keep' and not ap_cfg(p)['ssh_lock']:
            raise ApiError('Сначала включите «Только для бота»')
        pilot()._bg_task(lock.safe(p, what, str(b.get('uuid') or ''), True))
        await asyncio.sleep(0)
        return J({'ok': True})

    @r.get('/api/profiles/{pid}/os')
    async def os_get(request):
        """Ход обновления серверов — страница спрашивает раз в несколько секунд; ?log=1 — и прошлые обновления."""
        p = profile_or_404(request.match_info['pid'], request)
        ou = pilot().osup
        return J({**ou.state(p['id']), **({'runs': ou.runs(p['id'])} if request.query.get('log') else {})})

    @r.post('/api/profiles/{pid}/os')
    async def os_now(request):
        """Серверы группы: {} — обновить все, {pick: [uuid]} — только эти, {reboot: [uuid]} — перезагрузить, {stop: true} — остановиться после текущего."""
        p, b, ou = profile_or_404(request.match_info['pid'], request), await body(request), pilot().osup
        if b.get('stop'):
            if not ou.stop(p['id']):
                raise ApiError('Обновление уже закончилось')
            return J(ou.state(p['id']))
        lists = {}
        for k in ('pick', 'reboot'):
            if k in b:
                if not isinstance(b[k], list) or not b[k] or not all(isinstance(u, str) for u in b[k]):
                    raise ApiError('Не выбран ни один сервер')
                lists[k] = b[k][:200]
        if not ou.start(p, only=lists.get('reboot'), pick=lists.get('pick')):
            raise ApiError('Обновление уже идёт')
        return J(ou.state(p['id']))

    @r.post('/api/profiles/{pid}/background')
    async def group_background(request):
        """Группа «в фоне» — только для того, кто переключил: без сообщений и без влияния на светофор."""
        p = profile_or_404(request.match_info['pid'], request)
        notify.set_background(store, uid_of(request), p['id'], (await body(request)).get('on') is True)
        if autopilot is not None:
            if is_admin(request):
                autopilot._bg_task(autopilot.avatar.recheck())
            autopilot._bg_task(autopilot.status.tick())
        return J({'ok': True, 'bg': sorted(notify.background(store, uid_of(request)))})

    # ── решения и «Минимум участия» ──
    def in_sight(request) -> list[dict]:
        """Группы человека без тех, что он держит «в фоне»."""
        back = notify.background(store, uid_of(request))
        return [p for p in my_profiles(request) if p['id'] not in back]

    @r.get('/api/decisions')
    async def decisions_get(request):
        return J({'items': await pilot().decisions.items(in_sight(request))})

    @r.post('/api/decisions')
    async def decisions_answer(request):
        b = await body(request)
        try:
            msg = await pilot().decisions.answer(str(b.get('key') or ''), b.get('yes') is True, my_profiles(request))
        except ValueError as e:
            raise ApiError(str(e)) from None
        return J({'ok': not msg.startswith('❌'), 'message': msg, 'items': await pilot().decisions.items(in_sight(request))})

    @r.post('/api/profiles/{pid}/calm')
    async def calm_save(request):
        from . import calm
        from .autopilot import summary_cfg
        p, uid = profile_or_404(request.match_info['pid'], request), uid_of(request)
        on = (await body(request)).get('on') is True
        store.save_profile(calm.turn(store, p, on, is_admin(request)))
        # сообщения — тому, кто включил: авария одним сообщением, остальное в сводке; выключили последнюю группу — как было
        if on or not any(store.get(f'calm:{x["id"]}') for x in my_profiles(request)):
            NT.save_prefs(uid, {'calm': on})
        if on:
            s = summary_cfg(store, uid)
            tz = NT.prefs(uid)['tz']
            store.set(f'summary:{uid}', json.dumps({**s, 'on': True, **({} if s['on'] or tz is None else {'tz': tz})}))
        return J({'ok': True, **calm.view(store, store.profile(p['id']))})

    # ── страж подписок: раздача и перепродажа подписок ──
    def guard_of():
        g = getattr(pilot(), 'guard', None)
        if g is None:
            raise ApiError('Страж подписок выключен', 404)
        return g

    def guard_view(p: dict, request=None) -> dict:
        from . import guard as gd
        last = guard_of().get(f'guard:last:{p["id"]}', {})
        admin = request is not None and is_admin(request)
        from . import guardx as gx
        fp = guard_of().get(f'guard:fp:{p["id"]}', {})
        box = guard_of().get(f'guard:limited:{p["id"]}', {})
        gov = guard_of().get('guard:gov', {})
        return {**gd.cfg(p), 'actions': gd.ACTIONS, 'last': last, 'signs': gx.SIGNS, 'fp': {k: n for k, n in fp.items() if n >= 3},
                'limited': [{'key': k, 'name': x['name'], 'at': x['at'], 'clean': x.get('clean', 0)} for k, x in box.items()],
                'gov': {'n': len(gov.get('nets') or []), 'at': gov.get('at')}, 'admin': admin,
                'ai_ready': admin and bool(ai.main(store)), 'running': guard_of().running.get(p['id']),
                'ext': {k: v for k, v in guard_of().get(f'guard:ext:{p["id"]}', {}).items() if k != 'hash'} or None,
                'nights': guard_of().get(f'guard:nights:{p["id"]}', [])[:7], 'night_running': p['id'] in guard_of().nightly}

    @r.get('/api/profiles/{pid}/guard')
    async def guard_get(request):
        return J(guard_view(profile_or_404(request.match_info['pid'], request), request))

    @r.post('/api/profiles/{pid}/guard')
    async def guard_save(request):
        from . import guard as gd
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        if not is_admin(request):
            b.pop('ai', None)  # нейросеть — на ключе администратора
            b.pop('night', None)
        try:
            g = gd.clean(b, p)
        except ValueError as e:
            raise ApiError(str(e)) from None
        store.save_profile({**p, 'guard': g})
        return J(guard_view(store.profile(p['id']), request))

    @r.get('/api/profiles/{pid}/guard/squads')
    async def guard_squads(request):
        p = profile_or_404(request.match_info['pid'], request)
        try:
            raw, _ = await PC.get(p, 'squads')
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None
        return J({'squads': [{'uuid': x['uuid'], 'name': x.get('name') or ''} for x in raw.get('internalSquads', [])]})

    # выводы стража для магазина: отдельный ключ, только чтение и только эта группа
    def shop_url() -> str:
        """Адрес для магазина: свой адрес сайта, если он есть, иначе адрес бота."""
        return WL.url if WL.domain else (public_url or '').rstrip('/')

    @r.post('/api/profiles/{pid}/guard/ext')
    async def guard_ext_new(request):
        p = profile_or_404(request.match_info['pid'], request)
        if not shop_url():
            raise ApiError('У бота не задан публичный адрес (PUBLIC_URL) — магазину не к чему подключаться')
        tok = f'bng_{p["id"]}_{secrets.token_urlsafe(32)}'
        guard_of().put(f'guard:ext:{p["id"]}', {'hash': hashlib.sha256(tok.encode()).hexdigest(), 'at': int(time.time()), 'used': 0})
        return J({'code': f'{shop_url()}#{tok}', 'url': shop_url()})     # код (адрес и ключ) виден один раз: храним только отпечаток

    @r.delete('/api/profiles/{pid}/guard/ext')
    async def guard_ext_del(request):
        p = profile_or_404(request.match_info['pid'], request)
        guard_of().put(f'guard:ext:{p["id"]}', {})
        return J({'ok': True})

    @r.get('/ext/guard')
    async def guard_ext(request):
        ip, now = client_ip(request), time.time()
        recent = [t for t in fails.get(ip, []) if t > now - FAIL_WINDOW]
        if len(recent) >= FAIL_LIMIT:
            return web.json_response({'detail': 'Слишком много запросов с неверным ключом — подождите 10 минут.'}, status=429)
        tok = request.headers.get('Authorization', '').removeprefix('Bearer ').strip()
        m = re.fullmatch(r'bng_(\d{1,9})_[\w-]{20,80}', tok)
        g = getattr(pilot(), 'guard', None)
        p = store.profile(int(m.group(1))) if m else None
        rec = g.get(f'guard:ext:{p["id"]}', {}) if g is not None and p else {}
        if not rec.get('hash') or not hmac.compare_digest(rec['hash'], hashlib.sha256(tok.encode()).hexdigest()):
            fails[ip] = recent + [now]
            return web.json_response({'detail': 'Неверный ключ. Создайте новый в разделе «Страж» группы.'}, status=401)
        if now - rec.get('used', 0) > 60:
            g.put(f'guard:ext:{p["id"]}', {**rec, 'used': int(now)})
        from . import guard as gd
        last = g.get(f'guard:last:{p["id"]}', {})
        box = g.get(f'guard:limited:{p["id"]}', {})
        return web.json_response({'group': p['name'], 'on': bool(gd.cfg(p).get('on')), 'at': int(last.get('at') or 0), 'error': last.get('error', ''), 'users': last.get('users'),
                                  'found': [{**{k: f.get(k) for k in ('key', 'name', 'tg', 'score', 'level', 'devices', 'ips', 'limit', 'reasons', 'ai')},
                                             'ok': bool(f.get('ok') or f.get('calm')), 'limited': f['key'] in box} for f in last.get('found') or []]})

    @r.post('/api/profiles/{pid}/guard/check')
    async def guard_check(request):
        p = profile_or_404(request.match_info['pid'], request)
        guard_of().start(p)  # в фоне: большая панель проверяется минуты, а запрос ждать столько не может
        return J(guard_view(p, request))

    @r.post('/api/profiles/{pid}/guard/geo')
    async def guard_geo(request):
        """Скачать базу городов для карты в карточке подписчика (в фоне)."""
        profile_or_404(request.match_info['pid'], request)
        if activity is None:
            raise ApiError('Карта на этом сервере недоступна')
        asyncio.get_running_loop().run_in_executor(None, lambda: activity.geo.ensure(force=not activity.geo.file.exists()))
        return J({'ok': True})

    @r.post('/api/profiles/{pid}/guard/night')
    async def guard_night(request):
        """Итог дня сейчас (администратор): в фоне — нейросеть думает до минуты; придёт в Telegram и появится в разделе."""
        p = profile_or_404(request.match_info['pid'], request)
        g = guard_of()
        if g.gemini() is None:
            raise ApiError('Нейросеть не подключена: задайте ключ в «Подключениях» → «Нейросети»')
        g.start_night(p)
        return J(guard_view(p, request))

    @r.get('/api/guard')
    async def guard_all(request):
        """Раздел «Страж»: все группы пользователя — включён ли, итог последней проверки и сводка по дням."""
        from . import guard as gd
        g = guard_of()
        out = []
        for p in my_profiles(request):
            last = g.get(f'guard:last:{p["id"]}', {})
            found = [f for f in last.get('found') or [] if not f.get('calm')]     # кого нейросеть сочла нормальным — не считаем
            out.append({'pid': p['id'], 'name': p['name'], **gd.cfg(p), 'at': last.get('at'), 'error': last.get('error', ''),
                        'users': last.get('users'), 'devices': last.get('devices'), 'ips': last.get('ips'), 'online': last.get('online'),
                        'crit': sum(f['level'] == 'crit' for f in found), 'warn': sum(f['level'] == 'warn' for f in found),
                        'conn_err': last.get('conn_err', ''), 'dev_err': last.get('dev_err', ''), 'running': g.running.get(p['id']),
                        'daily': g.get(f'guard:daily:{p["id"]}', {})})
        return J({'groups': out})

    @r.get('/api/profiles/{pid}/guard/users')
    async def guard_search(request):
        p = profile_or_404(request.match_info['pid'], request)
        return J({'users': await asyncio.to_thread(guard_of().search, p['id'], request.query.get('q', ''))})

    seen_history: dict = {}
    months: dict = {}       # (группа, клиент) → [когда, расход за месяц]: панель считает его секунды, карточка обновляется раз в минуту

    async def month_of(p: dict, d: dict) -> dict:
        """Расход за месяц из панели. Не успела за 4 секунды — карточка откроется без него, а он догрузится."""
        from . import usage
        k, now = (p['id'], d['key']), time.time()
        x = months.get(k)
        if x is None or (now - x['at'] > 300 and x['task'].done()):
            if len(months) > 200:
                for old in [q for q, v in months.items() if now - v['at'] > 300 and v['task'].done()]:
                    months.pop(old, None)
            x = months[k] = {'at': now, 'task': asyncio.create_task(asyncio.to_thread(usage.fetch, panel_of(p).call, d['ids'], now))}
        await asyncio.wait({x['task']}, timeout=4)
        if not x['task'].done():
            return {**usage.view(d, None), 'loading': True}
        if x['task'].exception():
            logging.getLogger(__name__).info('usage %s: %s', p['id'], x['task'].exception())
            x['at'] = min(x['at'], now - 240)     # сбой связи — через минуту спросим снова
        return usage.view(d, None if x['task'].exception() else x['task'].result())

    def guard_places(p: dict, d: dict, request) -> dict:
        """Карточка + города подключений и «Коротко». История адресов — если в группе включена карта пользователей."""
        from . import activity as act, guard as gd
        pts, where, lost, past, geo = [], {}, 0, [], {'state': 'off', 'error': ''}
        if activity is not None:
            if act.cfg(p)['on']:
                past = ((activity.history(p['id'], d['key']) or {}).get('ips') or [])[:200]
                who = (uid_of(request), p['id'], d['key'])
                if past and time.time() - seen_history.get(who, 0) > 3600:   # карточка обновляется сама — в журнал раз в час
                    seen_history[who] = time.time()
                    audit.log(store, who[0], 'activity.view', 'Смотрел историю IP подписчика', p['id'], d['name'], who=audit.who_of(request['user']))
            activity.geo.open()
            pts, where, lost = gd.places(d, activity.geo.find, past)
            geo = {'state': activity.geo.state, 'error': activity.geo.error}
        return {**d, 'places': pts, 'where': where, 'places_lost': lost, 'geo': geo, 'past': bool(past), 'facts': gd.facts(d, pts)}

    @r.get('/api/profiles/{pid}/guard/users/{key}')
    async def guard_user(request):
        p = profile_or_404(request.match_info['pid'], request)
        d = await asyncio.to_thread(guard_of().detail, p, request.match_info['key'])
        if d is None:
            raise ApiError('Подписчик не найден в последней проверке — нажмите «Проверить сейчас»', 404)
        d = {**d, 'month': await month_of(p, d)}
        d.pop('ids', None)
        return J(await asyncio.to_thread(guard_places, p, d, request))

    @r.post('/api/profiles/{pid}/guard/users/{key}/{what}')
    async def guard_act(request):
        p = profile_or_404(request.match_info['pid'], request)
        what, key = request.match_info['what'], request.match_info['key']
        if what not in ('revoke', 'disable', 'ok', 'ai', 'limit', 'free') or not re.fullmatch(r'[\w-]{1,64}', key):
            raise ApiError('Неизвестное действие')
        if what == 'ai':  # разбор нейросетью (только администратор — см. ADMIN_ONLY)
            try:
                return J(await guard_of().ai(p, key, force=bool((await body(request)).get('force'))))
            except ValueError as e:
                raise ApiError(str(e)) from None
        msg = await guard_of().act(p, key, what)
        if msg.startswith('❌'):
            raise ApiError(msg[2:], 502)
        return J({'ok': True, 'msg': msg})

    # ── окупаемость нод ──
    @r.get('/api/profiles/{pid}/econ')
    async def econ_get(request):
        from . import autopilot as ap
        from . import econ
        from .monitor import resolve_all
        p = profile_or_404(request.match_info['pid'], request)
        try:
            nodes, _ = await PC.get(p, "nodes")
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None
        nodes = [n for n in nodes if isinstance(n, dict)]
        err = ''
        try:
            srv = (await rent_load(p))['servers']
        except (ApiError, BcloudError) as e:
            srv, err = [], str(e)
        dns = await asyncio.to_thread(resolve_all, {str(n.get('address') or '') for n in nodes})
        own = econ.load(store, f'econ:own:{p["id"]}')
        users = json.loads(store.get(f'guard:snap:{p["id"]}') or '{}').get('users') or []
        clients = sum(1 for u in users if u['status'] == 'ACTIVE' and not u['name'].startswith('bridge_')) or None
        return J({**econ.view(nodes, econ.load(store, f'econ:{p["id"]}'), econ.match(nodes, srv, dns), own.get('cost') or {},
                              ap.auto_cfg(p)['online_max'], clients, float(own.get('income') or 0), time.time()), 'error': err})

    @r.post('/api/profiles/{pid}/econ')
    async def econ_save(request):
        """{uuid, cost} — своя цена ноды в месяц; {income} — сколько в среднем приносит клиент в месяц."""
        from . import econ
        p, b = profile_or_404(request.match_info['pid'], request), await body(request)
        own = econ.load(store, f'econ:own:{p["id"]}')
        try:
            if 'income' in b:
                own['income'] = econ.clean_cost(b['income']) or 0
            if b.get('uuid'):
                if not re.fullmatch(r'[\w-]{1,64}', str(b['uuid'])):
                    raise ValueError('Нода не найдена')
                cost, v = own.setdefault('cost', {}), econ.clean_cost(b.get('cost'))
                cost.pop(b['uuid'], None)
                if v is not None:
                    cost[b['uuid']] = v
        except ValueError as e:
            raise ApiError(str(e)) from None
        store.set(f'econ:own:{p["id"]}', json.dumps(own))
        return J({'ok': True})

    @r.post('/api/profiles/{pid}/speed')
    async def speed_now(request):
        """Замерить скорость нод группы сейчас: в фоне, несколько минут."""
        p, sp = profile_or_404(request.match_info['pid'], request), mon().speed
        if sp.running:
            raise ApiError('Замер уже идёт')
        if not any(x['id'] == p['id'] for x in sp.groups()):
            raise ApiError('Замер скорости выключен или у группы нет подписки для проверки')
        mon()._bg_task(sp.run(p['id']))
        return J({'ok': True})

    # ── клиенты: почему не работает и кто тихо пропал ──
    @r.get('/api/clients')
    async def clients_all(request):
        c = pilot().clients
        return J({'groups': [{'pid': p['id'], 'name': p['name'], **c.view(p)} for p in my_profiles(request)]})

    @r.get('/api/clients/find')
    async def clients_find(request):
        q, c = str(request.query.get('q') or '')[:64], pilot().clients
        got = await asyncio.gather(*[asyncio.to_thread(c.find, p, q) for p in my_profiles(request)], return_exceptions=True)
        return J({'users': [{**u, 'pid': p['id'], 'group': p['name']} for p, us in zip(my_profiles(request), got) if isinstance(us, list) for u in us][:30]})

    @r.get('/api/profiles/{pid}/clients/{key}')
    async def client_why(request):
        p, key = profile_or_404(request.match_info['pid'], request), request.match_info['key']
        if not re.fullmatch(r'[\w-]{1,64}', key):
            raise ApiError('Клиент не найден', 404)
        d = await asyncio.to_thread(pilot().clients.why, p, key)
        if d is None:
            raise ApiError('Клиент не найден: панель не ответила, а в последней проверке его нет', 404)
        return J(d)

    @r.post('/api/profiles/{pid}/clients/{key}/answer')
    async def client_answer(request):
        """Готовый ответ на вопрос клиента. Нейросеть — на ключе администратора, остальным — заготовка по причине."""
        from . import question
        p, key = profile_or_404(request.match_info['pid'], request), request.match_info['key']
        q = str((await body(request)).get('question') or '').strip()
        if not re.fullmatch(r'[\w-]{1,64}', key) or not q:
            raise ApiError('Вставьте вопрос клиента')
        d = await question.draft(store, pilot().clients, p, key, q, use_ai=is_admin(request))
        if d is None:
            raise ApiError('Клиент не найден: панель не ответила, а в последней проверке его нет', 404)
        return J({k: d[k] for k in ('answer', 'note', 'who')})

    @r.post('/api/profiles/{pid}/clients/{key}/hide')
    async def client_hide(request):
        p = profile_or_404(request.match_info['pid'], request)
        pilot().clients.hide(p['id'], request.match_info['key'])
        return J({'ok': True})

    # ── откуда подключаются пользователи: карта по городам и история IP ──
    act_tasks: set = set()

    def act_of(request):
        if activity is None:
            raise ApiError('Карта пользователей выключена', 404)
        return activity, profile_or_404(request.match_info['pid'], request)

    def act_hours(request) -> int:
        from . import activity as act
        h = request.query.get('hours', '')
        return int(h) if h.isdigit() and int(h) in act.WINDOWS else act.WINDOWS[0]

    def act_poll(p: dict) -> None:
        act_tasks.add(t := asyncio.get_running_loop().create_task(activity.poll(p)))
        t.add_done_callback(act_tasks.discard)

    async def act_view(a, p: dict, hours: int) -> dict:
        from . import activity as act
        c, st = act.cfg(p), a.state.get(p['id']) or {}
        out = {**c, 'day_options': act.DAYS, 'hours': hours, 'at': st.get('at'), 'busy': bool(st.get('busy')), 'error': st.get('error', ''),
               'geo': {'state': a.geo.state, 'error': a.geo.error}, 'points': [], 'people': 0, 'unknown': 0}
        if c['on']:
            await asyncio.to_thread(a.geo.open)
            out.update(await asyncio.to_thread(a.places, p['id'], hours))
            out['geo']['state'] = a.geo.state
        return out

    @r.get('/api/profiles/{pid}/activity')
    async def act_get(request):
        a, p = act_of(request)
        return J(await act_view(a, p, act_hours(request)))

    @r.post('/api/profiles/{pid}/activity')
    async def act_set(request):
        """{on, days} — включить и сколько хранить; {wipe} — стереть собранное; {now} — опросить ноды сейчас."""
        from . import activity as act
        a, p = act_of(request)
        b = await body(request)
        if 'on' in b or 'days' in b:
            c = act.cfg(p)
            if 'days' in b:
                if b['days'] not in act.DAYS:
                    raise ApiError('Хранить можно: ' + ', '.join(map(str, act.DAYS)) + ' дней')
                c['days'] = b['days']
            c['on'] = bool(b.get('on', c['on']))
            store.save_profile({**p, 'activity': c})
            p = store.profile(p['id'])
        if b.get('wipe') or not act.cfg(p)['on']:
            await asyncio.to_thread(a.book.wipe, p['id'])
            a._names.pop(p['id'], None)     # имена заберём заново при следующем опросе
        if act.cfg(p)['on'] and (b.get('on') or b.get('now')):
            asyncio.get_running_loop().run_in_executor(None, a.geo.ensure)
            act_poll(p)
            await asyncio.sleep(0)
        return J(await act_view(a, p, act_hours(request)))

    @r.get('/api/profiles/{pid}/activity/place')
    async def act_place(request):
        a, p = act_of(request)
        ids = set(request.query.getall('id', [])[:200])
        return J({'users': await asyncio.to_thread(a.at_place, p['id'], ids, act_hours(request))})

    @r.get('/api/profiles/{pid}/activity/search')
    async def act_search(request):
        a, p = act_of(request)
        return J({'users': await asyncio.to_thread(a.search, p['id'], request.query.get('q', '')[:64])})

    @r.get('/api/profiles/{pid}/activity/users/{key}')
    async def act_user(request):
        """История IP одного подписчика. Просмотр — в журнал: это личные данные клиента."""
        a, p = act_of(request)
        d = await asyncio.to_thread(a.history, p['id'], request.match_info['key'])
        if d is None:
            raise ApiError('Подключений этого подписчика за время хранения нет', 404)
        audit.log(store, uid_of(request), 'activity.view', 'Смотрел историю IP подписчика', p['id'], d['name'], who=audit.who_of(request['user']))
        return J({**d, 'days': (p.get('activity') or {}).get('days')})

    # ── плагины нод: Torrent Blocker, Ingress / Egress Filter (одна запись плагина на группу) ──
    def plug_mem(pid: int) -> dict:
        """Какие записи списков добавлены пресетами — чтобы обновлять и убирать их, не трогая ручные."""
        try:
            m = json.loads(store.get(f'plug:{pid}') or '{}')
        except ValueError:
            m = {}
        return {'ingress': m.get('ingress') or {}, 'egress': m.get('egress') or {}, 'at': m.get('at') or {}}

    def plug_view(p: dict, st: dict) -> dict:
        mem = plug_mem(p['id'])
        cfg = st['config']
        tb, ig, eg = cfg['torrentBlocker'], cfg['ingressFilter'], cfg['egressFilter']
        preset_ips = {x for v in mem['ingress'].values() for x in v}
        eg_preset_ips = {x for k, v in mem['egress'].items() if k != 'mail' for x in v}
        eg_preset_ports = set(mem['egress'].get('mail') or [])
        return {'exists': bool(st['uuid']), 'name': st['name'], 'bound': st['bound'], 'total': st['total'],
                'foreign': st['foreign'], 'others': st['others'],
                'torrent': {'on': plugins.is_on(tb), 'duration': int(tb.get('blockDuration') or 3600),
                            'ignore_ips': (tb.get('ignoreLists') or {}).get('ip') or []},
                'ingress': {'on': plugins.is_on(ig), 'count': len(ig.get('blockedIps') or []),
                            'manual': [x for x in ig.get('blockedIps') or [] if x not in preset_ips],
                            'presets': [{'id': k, 'title': v['title'], 'sub': v['sub'], 'on': k in mem['ingress'],
                                         'count': len(mem['ingress'].get(k) or []), 'at': mem['at'].get(k)} for k, v in plugins.INGRESS_PRESETS.items()]},
                'egress': {'on': plugins.is_on(eg),
                           'manual_ips': [x for x in eg.get('blockedIps') or [] if x not in eg_preset_ips],
                           'manual_ports': [x for x in eg.get('blockedPorts') or [] if x not in eg_preset_ports],
                           'presets': [{'id': k, 'title': v['title'], 'sub': v['sub'], 'on': k in mem['egress']}
                                       for k, v in plugins.EGRESS_PRESETS.items()]}}

    async def plug_run(p: dict, fn):
        try:
            return await asyncio.to_thread(fn, panel_of(p))
        except engine.StepError as e:
            msg = str(e)
            if '404' in msg and 'node-plugins' in msg:
                raise ApiError('Панель не знает про плагины нод — обновите Remnawave до 2.2 или новее') from None
            raise ApiError(f'Панель: {msg}') from None
        except plugins.PluginError as e:
            raise ApiError(str(e)) from None

    @r.get('/api/profiles/{pid}/plugins')
    async def plug_get(request):
        p = profile_or_404(request.match_info['pid'], request)
        return J(plug_view(p, await plug_run(p, plugins.state)))

    @r.post('/api/profiles/{pid}/plugins')
    async def plug_save(request):
        """Изменения по секциям: torrent {on, duration, ignore_ips}, ingress {on, manual}, egress {on, manual_ips,
        manual_ports}; bind — заодно перепривязать ноды с чужим плагином. Сохраняется и привязывается ко всем нодам."""
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        mem = plug_mem(p['id'])

        def run(pl):
            cfg = plugins.state(pl)['config']
            tb, ig, eg = cfg['torrentBlocker'], cfg['ingressFilter'], cfg['egressFilter']
            t, i, e = b.get('torrent') or {}, b.get('ingress') or {}, b.get('egress') or {}
            if 'on' in t:
                tb['enabled'] = bool(t['on'])
            if 'duration' in t:
                d = int(t['duration'] or 0)
                if not 60 <= d <= 30 * 86400:
                    raise ValueError('Время бана: от 1 минуты до 30 дней')
                tb['blockDuration'] = d
            if 'ignore_ips' in t:
                raw, was = t['ignore_ips'], tb['ignoreLists']['ip'] or []
                got = raw.split() if isinstance(raw, str) else [str(x) for x in raw or []]
                kept = [x for x in was if x in got]            # старые подсети оставляем как есть: убрать можно по одной
                tb['ignoreLists']['ip'] = kept + [x for x in plugins.plain_ips([x for x in got if x not in kept]) if x not in kept]
            if 'on' in i:
                ig['enabled'] = bool(i['on'])
            if 'manual' in i:  # ручные записи заменяем, пресетные оставляем как есть
                pre = {x for v in mem['ingress'].values() for x in v}
                for x in plugins.look_ips(' '.join(set(plugins.clean_ips(i['manual'])) - set(ig['blockedIps'])), {}, own=svc.own_ips(store)):
                    if x['what'] == 'own':   # чекер, вход моста или панель: закроем — перестанем видеть ноды
                        raise ValueError(f'«{x["ip"]}» закрывать нельзя: внутри ваш сервер {x["by"]}, без него бот не проверит ноды')
                ig['blockedIps'] = [x for x in ig['blockedIps'] if x in pre] + \
                    [x for x in plugins.clean_ips(i['manual']) if x not in pre]
            if 'on' in e:
                eg['enabled'] = bool(e['on'])
            if 'manual_ips' in e:
                pre = {x for k, v in mem['egress'].items() if k != 'mail' for x in v}
                eg['blockedIps'] = [x for x in eg['blockedIps'] if x in pre] + \
                    [x for x in plugins.clean_ips(e['manual_ips'], v6=True) if x not in pre]
            if 'manual_ports' in e:
                pre = set(mem['egress'].get('mail') or [])
                eg['blockedPorts'] = sorted({x for x in eg['blockedPorts'] if x in pre} | set(plugins.clean_ports(e['manual_ports'])))
            if ig['enabled'] and not ig['blockedIps']:
                raise ValueError('Список входящих пуст — добавьте пресет или адреса, иначе включать нечего')
            return plugins.save(pl, cfg, take_foreign=bool(b.get('bind')))
        try:
            st = await plug_run(p, run)
        except ValueError as e:
            raise ApiError(str(e)) from None
        return J(plug_view(p, st))

    @r.post('/api/profiles/{pid}/plugins/preset')
    async def plug_preset(request):
        """Пресет списка: kind ingress|egress, id, on. Включение пресета входящих скачивает свежий список
        (повторное — обновляет его), выключение убирает только его записи."""
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        kind, pid_, on = b.get('kind'), str(b.get('id') or ''), bool(b.get('on'))
        presets = plugins.INGRESS_PRESETS if kind == 'ingress' else plugins.EGRESS_PRESETS if kind == 'egress' else None
        if presets is None or pid_ not in presets:
            raise ApiError('Нет такого пресета')
        mem = plug_mem(p['id'])
        fresh = await asyncio.to_thread(lambda: plugins.fetch_preset(pid_, keep=svc.own_ips(store))) if kind == 'ingress' and on else None

        def run(pl):
            st = plugins.apply_preset(pl, mem, kind, pid_, on, fresh)
            if kind == 'ingress' and on:
                mem['at'][pid_] = int(time.time())
            store.set(f'plug:{p["id"]}', json.dumps(mem))
            return st
        try:
            st = await plug_run(p, run)
        except plugins.PluginError as e:
            raise ApiError(str(e)) from None
        return J(plug_view(p, st))

    # ── вебхук Torrent Blocker: срабатывания из панели → в VPN-бот пользователя (формат xray-torrent-blocker) ──
    from . import tbhook

    @r.get('/api/profiles/{pid}/torrent-hook')
    async def tbh_get(request):
        p = profile_or_404(request.match_info['pid'], request)
        return J(tbhook.view(tbhook.load(store, p['id'])))

    @r.post('/api/profiles/{pid}/torrent-hook')
    async def tbh_save(request):
        """url (пусто — оставить прежний), header «Имя: значение» (пусто — без заголовка), who, paused; off — убрать вебхук."""
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        cfg = tbhook.load(store, p['id'])
        if b.get('off'):
            store.set(tbhook.key(p['id']), '')
            return J(tbhook.view({}))
        try:
            if (b.get('url') or '').strip():
                url = tbhook.clean_url(b['url'])
                if url != cfg.get('url'):          # новый адрес — с чистого листа: старые срабатывания не шлём
                    cfg = {k: v for k, v in cfg.items() if k in ('header', 'who', 'srv')}
                    cfg['url'] = url
            if 'header' in b:
                hd = tbhook.clean_header(b.get('header') or '')
                if hd:
                    cfg['header'] = list(hd)
                else:
                    cfg.pop('header', None)
        except ValueError as e:
            raise ApiError(str(e)) from None
        if not cfg.get('url'):
            raise ApiError('Вставьте адрес вебхука вашего бота')
        if 'who' in b:
            if b['who'] not in tbhook.WHO:
                raise ApiError('Неизвестный вариант')
            cfg['who'] = b['who']
        if 'srv' in b:
            if b['srv'] not in tbhook.SRV:
                raise ApiError('Неизвестный вариант')
            cfg['srv'] = b['srv']
        if 'paused' in b:
            cfg['paused'] = bool(b['paused'])
        store.set(tbhook.key(p['id']), json.dumps(cfg))
        if tbhooks is not None and not cfg.get('paused') and cfg.get('cursor') is None:
            asyncio.create_task(tbhooks.tick(p['id']))   # сразу запомнить, с какого срабатывания начинать
        return J(tbhook.view(cfg))

    @r.post('/api/profiles/{pid}/torrent-hook/test')
    async def tbh_test(request):
        """Проверочный вебхук. Без пользователя — несуществующий bobr-nodes-test (клиентам бот ничего не напишет).
        С user — настоящее «срабатывание» на этого клиента: имя в панели или Telegram ID (имя ищем в панели)."""
        p = profile_or_404(request.match_info['pid'], request)
        cfg = tbhook.load(store, p['id'])
        if not cfg.get('url'):
            raise ApiError('Сначала сохраните адрес вебхука')
        who = str((await body(request)).get('user') or '').strip()[:100]
        mode = cfg.get('who') or 'username'
        if who.isdigit() and mode != 'tgid':
            try:
                u = await asyncio.to_thread(tbhook.panel_user_by_tg, tbhook_panel(p), who)
            except engine.StepError as e:
                raise ApiError(f'Панель: {e}') from None
            if not u:
                raise ApiError(f'В панели не нашёл клиента с Telegram ID {who}. Введите его имя в панели (например 1_{who})')
            who = (tbhook.rid_of(u) or u['username']) if mode in ('rid', 'email') else u['username']
        elif who and mode == 'tgid':
            who = tbhook.tg_id(who)
        elif who and mode in ('rid', 'email'):   # ввели имя клиента в панели — ему нужен числовой номер
            try:
                u = await asyncio.to_thread(tbhook.panel_user_by_name, tbhook_panel(p), who)
            except engine.StepError as e:
                raise ApiError(f'Панель: {e}') from None
            if not u:
                raise ApiError(f'В панели нет клиента с именем {who}')
            who = tbhook.rid_of(u) or who
        srv = cfg.get('srv') or 'name'
        nodes = await asyncio.to_thread(tbhook.node_map, tbhook_panel(p))
        sample = next(iter(nodes.values()), {'name': 'Hy2', 'countryCode': 'DE', 'address': 'node.example.com'})   # настоящая нода панели — видно, как название будет выглядеть
        body_ = {'username': who or 'bobr-nodes-test', 'ip': '46.61.242.213', 'server': tbhook.server_label(sample, srv) or 'test', 'action': 'block',
                 'duration': 60,
                 'timestamp': tbhook._rfc3339(None)}
        try:
            await asyncio.to_thread(tbhook.send, cfg, body_, svc.tenant_group(store, p, admins))
        except engine.StepError as e:
            msg = str(e)
            if not who and any(f'ответил {c}' in msg for c in (400, 404, 422)) and 'проверьте' not in msg:
                return J({'ok': True, 'note': f'Бот получил запрос ({msg}) — тестового пользователя у него нет, это нормально.'})
            return J({'ok': False, 'error': msg})
        return J({'ok': True, 'note': f'Бот принял срабатывание для {who}: он должен написать клиенту.' if who else 'Бот принял запрос.'})

    @r.post('/api/profiles/{pid}/torrent-hook/replay')
    async def tbh_replay(request):
        """Разослать прошлые срабатывания через вебхук (проверка работы); dry — только сколько их и скольким клиентам."""
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        if tbhooks is None:
            raise ApiError('Вебхуки Torrent Blocker не запущены')
        try:
            res = await tbhooks.replay(p['id'], int(b.get('limit') or 20), bool(b.get('dry')))
        except (engine.StepError, ValueError) as e:
            raise ApiError(str(e)) from None
        return J(res)

    def tbhook_panel(p):
        return engine.Panel(p['panel_url'], p['panel_token'], p.get('panel_cookie', ''), p.get('panel_headers'))

    @r.get('/api/profiles/{pid}/plugins/stats')
    async def plug_stats(request):
        p = profile_or_404(request.match_info['pid'], request)
        try:
            freed = json.loads(store.get(f'tbfree:{p["id"]}') or '{}')
        except ValueError:
            freed = {}

        def run(pl):
            cfg = plugins.state(pl)['config']['torrentBlocker']
            return plugins.stats(pl, int(cfg.get('blockDuration') or 3600), freed)
        d = await plug_run(p, run)
        keys = await asyncio.to_thread(guard_keys, p)      # у кого есть карточка в «Страже»
        for e in d['events']:
            e['key'] = next((keys[k] for k in (*e.pop('ids'), 'name:' + e['user']) if k in keys), '')
        return J({**d, 'time': int(time.time())})

    def guard_keys(p: dict) -> dict:
        from . import guard
        try:
            snap = guard_of().get(f'guard:snap:{p["id"]}', {})
            users = guard.unsnap(snap)['users'] if snap else []
        except Exception:  # noqa: BLE001 — Страж выключен или ещё не проверял: просто без ссылок
            return {}
        return {i: u['key'] for u in users for i in (*u['ids'], 'name:' + u['name'])}

    @r.post('/api/profiles/{pid}/plugins/look')
    async def plug_look(request):
        """Проверить введённые адреса до сохранения: {kind: ingress|egress|torrent, text, manual}. Панель не спрашиваем."""
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        kind, manual = b.get('kind'), [str(x) for x in (b.get('manual') or [])[:5000]] if isinstance(b.get('manual'), list) else []
        if kind not in ('ingress', 'egress', 'torrent'):
            raise ApiError('Неизвестный список')
        have = {'': manual}
        if kind != 'torrent':
            pre = plugins.INGRESS_PRESETS if kind == 'ingress' else plugins.EGRESS_PRESETS
            have.update({pre[k]['title']: v for k, v in plug_mem(p['id'])[kind].items() if k in pre and k != 'mail'})
        return J({'rows': await asyncio.to_thread(plugins.look_ips, str(b.get('text') or '')[:20000], have, kind != 'ingress', kind != 'torrent',
                                                  svc.own_ips(store) if kind == 'ingress' else ())})

    @r.post('/api/profiles/{pid}/plugins/unblock')
    async def plug_unblock(request):
        p = profile_or_404(request.match_info['pid'], request)
        ip = str((await body(request)).get('ip') or '').strip()
        try:
            ipaddress.ip_address(ip)
        except ValueError:
            raise ApiError('Нужен IP-адрес, например 203.0.113.10') from None
        await plug_run(p, lambda pl: plugins.unblock(pl, ip))
        now = time.time()
        try:
            freed = {k: v for k, v in json.loads(store.get(f'tbfree:{p["id"]}') or '{}').items() if now - v < 31 * 86400}
        except ValueError:
            freed = {}
        store.set(f'tbfree:{p["id"]}', json.dumps({**freed, ip: int(now)}))
        return J({'ok': True, 'message': f'{ip} разблокирован на всех нодах'})

    # ── уборка: оплаченные серверы без нод и давно мёртвые ноды ──
    @r.get('/api/profiles/{pid}/cleanup')
    async def cleanup_get(request):
        p = profile_or_404(request.match_info['pid'], request)
        try:
            return J(await pilot().cleanup(p))
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None
        except BcloudError as e:
            raise ApiError(f'Bobr Cloud: {e}') from None

    @r.post('/api/profiles/{pid}/cleanup/servers/{sid}')
    async def cleanup_server(request):
        """Удалить сервер в Bobr Cloud вместе с его нодой, хостами и A-записью."""
        p = profile_or_404(request.match_info['pid'], request)
        lines: list[str] = []
        try:
            res = await pilot().delete_server(p, int(request.match_info['sid']), lines.append)
        except BcloudError as e:
            raise ApiError(f'Bobr Cloud: {e}') from None
        logging.getLogger(__name__).info('server %s of profile %s deleted by %s', request.match_info['sid'], p['id'], uid_of(request))
        return J({'ok': True, 'message': 'Сервер удалён' + (f', из панели убрано нод: {res["nodes"]}' if res.get('nodes') else ''), 'log': lines})

    # ── автообновление самого бота (ставит таймер bnodes на сервере, здесь — включение и час) ──
    @r.get('/api/selfupdate')
    async def selfupdate_get(request):
        from . import selfupdate as su
        c = su.cfg(store)
        try:
            req = json.loads(store.get('self_update_req') or '{}')
        except ValueError:
            req = {}
        return J({**c, 'version': su.version(data_dir or 'data'), 'window': su.WINDOW, 'changelog': su.changelog(), 'busy': len(store.active_jobs()),
                  'request': req, 'pending': bool(store.get('self_update_pending'))})

    @r.get('/api/selfupdate/check')
    async def selfupdate_check(request):
        from . import selfupdate as su
        return J(await su.check_remote(data_dir or 'data', force=bool(request.query.get('force'))))

    @r.post('/api/selfupdate/now')
    async def selfupdate_now(request):
        """Обновить сейчас: сервер запустит обновление в течение минуты; бот перезапустится на ~10 секунд."""
        from . import selfupdate as su
        rem = await su.check_remote(data_dir or 'data', force=True)
        if rem['state'] == 'latest':
            raise ApiError('У вас уже последняя версия')
        # тесты ещё идут — можно и так: обновление на сервере дождётся их (до 10 минут) и отменится, если они упадут
        if rem['state'] not in ('ready', 'testing'):
            raise ApiError({'failed': 'Новая версия не прошла тесты — обновление недоступно'}.get(rem['state'], 'GitHub не ответил — попробуйте позже'))
        jobs = store.active_jobs()
        try:
            b = await body(request) if request.can_read_body else {}
        except ApiError:
            b = {}
        if b.get('force') and any(j['status'] == 'buying' for j in jobs):
            raise ApiError('Сейчас покупается сервер — подождите минуту и нажмите ещё раз')
        store.set('self_update_force', '1' if b.get('force') else '')
        su.request_now(store, data_dir or 'data', rem['sha'])
        busy = 0 if b.get('force') else len(jobs)
        msg = ('Как только новая версия пройдёт тесты на GitHub (обычно 2–3 минуты), бот обновится сам' if rem['state'] == 'testing'
               else 'Обновление начнётся в течение минуты')
        return J({'ok': True, 'message': msg + (f' — после того как закончатся задачи ({busy})' if busy else '')})

    @r.post('/api/selfupdate/night')
    async def selfupdate_night(request):
        from . import selfupdate as su
        rem = await su.check_remote(data_dir or 'data')
        c = su.request_night(store, rem.get('sha', ''))
        return J({'ok': True, 'message': f'Обновлюсь ночью в {c["hour"]:02d}:00'})

    @r.post('/api/selfupdate')
    async def selfupdate_save(request):
        from . import selfupdate as su
        try:
            c = su.clean(await body(request), su.cfg(store))
        except (TypeError, ValueError) as e:
            raise ApiError(str(e) or 'Неверные данные') from None
        store.set(su.KEY, json.dumps(c))
        return J({**c, 'version': su.version(data_dir or 'data'), 'window': su.WINDOW, 'changelog': su.changelog()})

    # ── центр уведомлений: лента (колокольчик) и настройки каждого пользователя ──
    @r.get('/api/notify/feed')
    async def notify_feed(request):
        q = request.query
        before = int(q['before']) if str(q.get('before', '')).isdigit() else None
        return J(NT.feed(uid_of(request), q.get('cat', ''), before, q=str(q.get('q') or '')[:100]))

    @r.post('/api/notify/read')
    async def notify_read(request):
        NT.mark_read(uid_of(request))
        return J({'ok': True, 'unread': 0})

    def notify_view(request) -> dict:
        admin = is_admin(request)
        cat = [{'type': t, 'cat': d[0], 'title': d[1], 'default': d[2], 'crit': d[3]}
               for t, d in notify.TYPES.items() if (admin or not d[4]) and t not in notify.MUST]
        return {**NT.prefs(uid_of(request)), 'pin': bool(autopilot is not None and autopilot.status.get(uid_of(request)).get('pin')), 'catalog': cat,
                'categories': [{'id': k, 'title': v} for k, v in notify.CATEGORIES.items() if any(x['cat'] == k for x in cat)]}

    @r.get('/api/notify/prefs')
    async def notify_prefs(request):
        tz = request.query.get('tz')
        if tz not in (None, '') and NT.prefs(uid_of(request))['tz'] is None:  # пояс узнаём при первом открытии
            try:
                NT.save_prefs(uid_of(request), {'tz': int(tz)})
            except ValueError:
                pass
        return J(notify_view(request))

    @r.post('/api/notify/prefs')
    async def notify_prefs_save(request):
        try:
            b = await body(request)
            NT.save_prefs(uid_of(request), b)
        except (TypeError, ValueError, KeyError) as e:
            raise ApiError(str(e) or 'Неверные настройки') from None
        if 'pin' in b:
            try:
                await pilot().status.turn(uid_of(request), b['pin'] is True)
            except ApiError:
                raise
            except Exception as e:  # noqa: BLE001
                raise ApiError(f'Telegram не принял: {str(e)[:200]}') from None
        return J(notify_view(request))

    # ── обучение: показано ли пользователю (на любом устройстве) ──
    @r.post('/api/search/pick')
    async def search_pick(request):
        """Что выбрали в поиске: частое показываем первым."""
        k = (await body(request)).get('k')
        if not isinstance(k, str) or not 0 < len(k) <= 160:
            raise ApiError('неверный запрос')
        return J({'search': searchrank.pick(store, uid_of(request), k)})

    @r.post('/api/tour')
    async def tour_save(request):
        done = bool((await body(request)).get('done', True))
        store.set(f'tour_done:{uid_of(request)}', '1' if done else '')
        return J({'ok': True, 'tour_done': done})

    # ── переезд бота на новый VPS (только администратор) ──
    def mover_or_404():
        if mover is None:
            raise ApiError('Переезд недоступен', 404)
        return mover

    def move_target(b: dict) -> dict:
        from . import sshaccess
        ip = str(b.get('ip') or '').strip()
        if not engine.is_ip(ip) or ':' in ip:
            raise ApiError('IP нового сервера: IPv4, например 203.0.113.10')
        try:
            acc = sshaccess.clean({'user': 'root', 'port': b.get('port') or 22, 'password': b.get('password') or '',
                                   'key': 'own' if str(b.get('key_text') or '').strip() else '', 'key_text': b.get('key_text') or ''},
                                  None, runner.keydir)
        except ValueError as e:
            raise ApiError(str(e)) from None
        return {'ip': ip, 'port': acc['port'], 'password': acc['password'], 'key_file': acc['key_file']}

    @r.get('/api/migrate')
    async def migrate_get(request):
        return J(mover_or_404().view())

    @r.post('/api/migrate/check')
    async def migrate_check(request):
        m = mover_or_404()
        if m.running():
            raise ApiError('Переезд уже идёт')
        t = move_target(await body(request))
        from .migrate import MigrateError
        try:
            await asyncio.to_thread(m.check, t)
        except (engine.StepError, MigrateError) as e:
            m.put(status='idle', error=str(e))
            raise ApiError(f'Сервер: {e}') from None
        return J(m.view())

    @r.post('/api/migrate/start')
    async def migrate_start(request):
        """Переезд целиком. Пароль сервера — только в памяти процесса, в базу не попадает."""
        m = mover_or_404()
        b = await body(request)
        t = move_target(b)
        bc = str(b.get('bcloud_url') or '').strip().rstrip('/')
        from .migrate import MigrateError, internal_bcloud
        if internal_bcloud(store.get('bcloud_url')):
            if not re.fullmatch(r'https://[a-z0-9.-]+\.[a-z]{2,}(/.*)?', bc):
                raise ApiError('Сейчас бот ходит в Bobr Cloud внутри этого сервера. Укажите публичный адрес Bobr Cloud, '
                               'например https://cloud.example.com — с нового сервера бот будет ходить туда')
            from .bcloud import Bcloud
            try:
                b2 = Bcloud(bc, store.get('bcloud_token'), int(store.get('bcloud_tg_id') or 0))
                b2.RETRY_FOR = 5
                await b2.balance()
            except BcloudError as e:
                raise ApiError(f'Bobr Cloud по адресу {bc} не ответил: {e}') from None
        else:
            bc = ''
        if store.active_jobs():
            raise ApiError('Идут задачи бота — дождитесь, пока они закончатся')
        try:
            m.start(t, bool(b.get('dns', True)), bc or None)
        except MigrateError as e:
            raise ApiError(str(e)) from None
        logging.getLogger(__name__).warning('migration to %s started by %s', t['ip'], uid_of(request))
        return J(m.view())

    # ── аватарки из Telegram: свою — всем, чужие — администратору ──
    @r.get('/api/avatar/{tg}')
    async def avatar_get(request):
        from . import avatars
        try:
            tg = int(request.match_info['tg'])
        except ValueError:
            raise ApiError('Нет такого пользователя', 404) from None
        if tg != uid_of(request) and not is_admin(request):
            raise ApiError('Нет доступа', 403)
        a = await avatars.avatar(bot_token, tg)
        if not a:
            return web.Response(status=404)
        return web.Response(body=a[0], content_type=a[1], headers={'Cache-Control': 'private, max-age=3600'})

    # ── отзывы и ошибки ──
    def fb():
        if feedback is None:
            raise ApiError('Отзывы выключены', 404)
        return feedback

    def report_view(r: dict, full: bool = False) -> dict:
        d = r['data']
        out = {'id': r['id'], 'ts': r['ts'], 'updated': r['updated'], 'uid': r['uid'], 'who': user_label(r['uid']) if not access.is_admin(r['uid']) else 'администратор',
               'kind': r['kind'], 'status': r['status'], 'rating': r['rating'], 'text': r['text'], 'job_id': r['job_id'],
               'group': d.get('group', ''), 'domain': d.get('domain') or ', '.join(d.get('domains') or []), 'error': d.get('error', ''),
               'stage': d.get('stage', ''), 'what': d.get('kind', ''), 'count': d.get('count', 1), 'replies': d.get('replies') or []}
        if full:
            out['log'] = d.get('log', '')
            out['ai'] = d.get('ai')
        return out

    def my_report(request, rid: int) -> dict:
        r = store.report(rid)
        if not r or (int(r['uid']) != uid_of(request) and not is_admin(request)):
            raise ApiError('Отчёт не найден', 404)
        return r

    @r.get('/api/reports')
    async def reports_list(request):
        q = request.query
        st = q.get('status', '') if q.get('status') in ('open', 'done') else ''
        kind = q.get('kind', '') if q.get('kind') in ('auto', 'survey', 'user') else ''
        rows = [x for x in store.reports(st, kind, 200) if not (x['kind'] == 'survey' and x['rating'] == 1 and not kind)]
        return J({'stats': fb().stats(), 'reports': [report_view(x) for x in rows]})

    @r.get('/api/my/reports')
    async def my_reports(request):
        return J({'reports': [report_view(x) for x in store.reports(uid=uid_of(request), limit=50) if x['kind'] != 'survey' or x['rating'] == -1]})

    @r.get('/api/reports/{rid}')
    async def report_get(request):
        return J(report_view(my_report(request, int(request.match_info['rid'])), full=is_admin(request)))

    @r.post('/api/reports')
    async def report_new(request):
        b = await body(request)
        pid = b.get('pid')
        if pid is not None:
            pid = profile_or_404(pid, request)['id']
        try:
            rid = await fb().manual(uid_of(request), str(b.get('text') or ''), pid)
        except ValueError as e:
            raise ApiError(str(e)) from None
        return J({'ok': True, 'id': rid, 'message': 'Отправлено администратору — писать ему отдельно не нужно'})

    @r.post('/api/reports/{rid}/comment')
    async def report_comment(request):
        r = my_report(request, int(request.match_info['rid']))
        msg = await fb().comment(uid_of(request), r['id'], str((await body(request)).get('text') or ''))
        return J({'ok': True, 'message': msg})

    @r.post('/api/reports/{rid}/resolve')
    async def report_resolve(request):
        b = await body(request)
        try:
            r = await fb().resolve(int(request.match_info['rid']), str(b.get('reply') or ''), bool(b.get('done', True)))
        except ValueError as e:
            raise ApiError(str(e)) from None
        return J(report_view(r, full=True))

    # ── подписка: пользователь платит за BobrNet с баланса Bobr Cloud ──
    def bill():
        if billing is None:
            raise ApiError('Подписка недоступна', 404)
        return billing

    @r.get('/api/billing')
    async def billing_get(request):
        from . import billing as bm
        u = store.user(uid_of(request))
        if not u:
            raise ApiError('Подписка — только у приглашённых пользователей', 404)
        try:
            bal = await bc_ui(store, uid_of(request)).balance()
        except BcloudError:
            bal = None
        return J({**bm.view(store, u), 'balance_kop': bal})

    @r.post('/api/billing/pay')
    async def billing_pay(request):
        from . import billing as bm
        from .bcloud import NoMoney
        try:
            u = await bill().renew(uid_of(request), 'manual')
        except NoMoney as e:
            raise ApiError(f'Не хватает денег: {e}. Пополните баланс и нажмите ещё раз.', 402) from None
        except (BcloudError, ValueError) as e:
            raise ApiError(str(e)) from None
        return J({**bm.view(store, u), 'message': f'Продлено до {bill().date(u["access_until"])}'})

    @r.post('/api/billing/autorenew')
    async def billing_autorenew(request):
        from . import billing as bm
        try:
            u = bm.set_access(store, uid_of(request), autorenew=bool((await body(request)).get('value')))
        except ValueError as e:
            raise ApiError(str(e)) from None
        return J(bm.view(store, u))

    @r.get('/api/billing/settings')
    async def billing_settings(request):
        from . import billing as bm
        return J({**bm.cfg(store), 'stats': bill().stats()})

    @r.post('/api/billing/settings')
    async def billing_settings_save(request):
        from . import billing as bm
        try:
            c = bm.clean(await body(request), bm.cfg(store))
        except ValueError as e:
            raise ApiError(str(e)) from None
        store.set(bm.KEY, json.dumps(c))
        return J({**c, 'stats': bill().stats()})

    # ───────── резервные копии ─────────
    def backup_state():
        from . import backup as bk
        c = bk.cfg(store)
        return {'on': c['on'], 'key_saved': c['key_saved'], 'error': c['last_error'], 'last_at': c['last_at']}

    def backups_():
        if backups is None:
            raise ApiError('Резервные копии недоступны', 503)
        return backups

    @r.get('/api/backup')
    async def backup_get(_):
        return J(backups_().view())

    @r.post('/api/backup')
    async def backup_save(request):
        from . import backup as bk
        b = await body(request)
        bk.save_cfg(store, {k: b[k] for k in ('on', 'hour', 'tz', 'keep', 'key_saved') if k in b})
        return J(backups_().view())

    @r.post('/api/backup/now')
    async def backup_now(request):
        from . import backup as bk
        try:
            res = await backups_().run(to=[uid_of(request)])
        except bk.BackupError as e:
            raise ApiError(str(e)) from None
        return J({**backups_().view(), 'result': res})

    @r.get('/api/backup/key')
    async def backup_key(request):
        from . import backup as bk
        audit.log(store, uid_of(request), 'backup.key', 'Посмотрел пароль резервных копий', who=audit.who_of(request['user']))
        return J({'key': bk.key_of(store)})

    @r.post('/api/backup/key')
    async def backup_key_new(request):
        """Новый пароль: прежние копии открываются только прежним паролем."""
        from . import backup as bk
        store.set(bk.SECRET, bk.new_key())
        bk.save_cfg(store, {'key_saved': False})
        return J({'key': bk.key_of(store), **backups_().view()})

    # ───────── журнал действий ─────────
    @r.get('/api/audit')
    async def audit_list(request):
        q = request.query
        def num(k):
            v = q.get(k, '')
            return int(v) if v.lstrip('-').isdigit() else None
        rows = store.audit(uid=num('uid'), pid=num('pid'), q=(q.get('q') or '')[:60], before=num('before'), limit=60)
        people = {}
        for u in store.users():
            people[u['tg_id']] = u.get('first_name') or (u.get('username') and '@' + u['username']) or str(u['tg_id'])
        return J({'items': audit.view(store, rows), 'more': len(rows) == 60, 'people': [
            {'id': k, 'name': v} for k, v in sorted(people.items(), key=lambda x: x[1].lower())]})

    @r.post('/api/users/{tg}/access')
    async def user_access(request):
        """Администратор: срок доступа (+дни или дата), скидка, бесплатно навсегда."""
        from . import billing as bm
        b = await body(request)
        kw = {}
        if 'add_days' in b:
            kw['add_days'] = int(b['add_days'] or 0)
        if 'until' in b:
            kw['until'] = int(b['until']) if b['until'] else None
        if 'discount' in b:
            kw['discount'] = int(b['discount'] or 0)
        if 'free' in b:
            kw['free'] = bool(b['free'])
        try:
            u = bm.set_access(store, int(request.match_info['tg']), **kw)
        except (TypeError, ValueError) as e:
            raise ApiError(str(e) or 'Неверные данные') from None
        return J(user_view(u))

    # ── кошелёк: баланс своего аккаунта Bobr Cloud и пополнение ──
    def wallet_tg(request) -> int:
        """Чей баланс: у администратора — аккаунт из «Bobr Cloud», у пользователя — его собственный."""
        tg = int(store.get('bcloud_tg_id') or 0) if is_admin(request) else uid_of(request)
        if not tg or not (store.get('bcloud_url') and store.get('bcloud_token')):
            raise ApiError('Bobr Cloud не подключён — задайте адрес, токен и аккаунт в «Bobr Cloud»')
        return tg

    @r.get('/api/wallet')
    async def wallet(request):
        try:
            o = await bc_ui(store, wallet_tg(request)).topup_options()
        except BcloudError as e:
            raise ApiError(str(e)) from None
        if o.get('astra') and not str(o.get('url') or '').startswith('https://t.me/'):
            o['url'] = 'https://t.me/astravpsbot'
        return J({**o, 'account': 'счёт у Astra' if o.get('astra') else 'аккаунт из настроек' if is_admin(request) else 'ваш аккаунт'})

    @r.post('/api/wallet/topup')
    async def wallet_topup(request):
        b = await body(request)
        try:
            amount = int(b.get('amount_rub') or 0)
        except (TypeError, ValueError):
            raise ApiError('Сумма — целое число рублей') from None
        mid = b.get('method_id')
        if mid is not None and (not isinstance(mid, int) or isinstance(mid, bool)):
            raise ApiError('Неверный способ оплаты')
        prov = b.get('provider') if isinstance(b.get('provider'), str) else None
        try:
            r = await bc_ui(store, wallet_tg(request)).topup(amount, prov, mid)
        except BcloudError as e:
            raise ApiError(str(e).replace('Bobr Cloud 400: ', '')) from None
        if r.get('url') and not str(r['url']).startswith('https://'):
            raise ApiError('Bobr Cloud вернул странную ссылку на оплату')
        return J(r)

    @r.get('/api/profiles/{pid}/rent')
    async def rent_get(request):
        p = profile_or_404(request.match_info['pid'], request)
        own = svc.lux_who(store, p, admins) == lux_me(request)
        return J(await rent_load(p, own or (lambda sid: lux_mine(request, p, sid))))

    async def rent_load(p: dict, mine=True) -> dict:
        lux = await pilot().lux_rent(p)
        try:
            r = await pilot().rent(p)
        except BcloudError as e:
            if not lux['servers'] and not hosters.mine(store, svc.lux_who(store, p, admins)):
                raise ApiError(str(e)) from None
            r = {'servers': [], 'balance_kop': 0, 'buyer': '', 'forecast': None}
        risky = {x['id']: x['why'] for x in pilot().rent_risks(r)}
        for x in r['servers']:
            x['risk'] = risky.get(x['id'], '')
        who = svc.lux_who(store, p, admins)
        for x in lux['servers']:  # счёт пользователя открыт — серверами можно управлять, но видно, чей он
            ok = mine is True or callable(mine) and mine(x['id'])
            r['servers'].append({**x, 'mine': ok, **({'by': user_label(who)} if ok and callable(mine) and who else {})})
        r['lux_error'] = lux['error']
        return r

    async def rent_server(request) -> tuple[dict, int]:
        p = profile_or_404(request.match_info['pid'], request)
        sid = int(request.match_info['sid'])
        if not any(int(d.get('server_id') or 0) == sid for d in bot_jobs_by_ip(p['id']).values()):
            raise ApiError('Сервер не из этой группы', 404)
        return p, sid

    lux_busy: set = set()
    lux_wait = 8  # секунд между проверками нового пароля

    async def lux_server(request) -> str | None:
        """id сервера LuxHost или TurtleGuard из адреса запроса, если он на ноде этой группы; None — это сервер Bobr Cloud."""
        sid = request.match_info['sid']
        if not hosters.known(sid):
            return None
        p = profile_or_404(request.match_info['pid'], request)
        if not lux_mine(request, p, sid):
            raise ApiError('Этот сервер — в чужом аккаунте хостера: им управляет тот, чей ключ', 403)
        r = await pilot().lux_rent(p)
        if sid not in {x['id'] for x in r['servers']}:
            if r['error']:
                raise ApiError(r['error'], 502)
            raise ApiError('Сервер не из этой группы', 404)
        return sid

    def lux_pid(request) -> str:
        """Чей счёт у группы из адреса запроса (доступ уже проверен)."""
        return svc.lux_who(store, profile_or_404(request.match_info['pid'], request), admins)

    async def lux_do(request, sid: str, fn):
        """Платное и переключатели хостера, fn(клиент, id у хостера), — по одному на сервер: второе нажатие не должно списать деньги ещё раз."""
        from . import luxhost as lx
        if sid in lux_busy:
            raise ApiError('Уже выполняю — подождите')
        lux_busy.add(sid)
        try:
            return await fn(*lux_client(lux_pid(request), sid))
        except lx.LuxError as e:
            raise ApiError(str(e), 502) from None
        finally:
            lux_busy.discard(sid)
            pilot().lux_forget()

    @r.post('/api/profiles/{pid}/rent/{sid}/renew')
    async def rent_renew(request):
        if lid := await lux_server(request):
            s = await lux_do(request, lid, lambda c, i: c.renew(i))
            till = str(s.get('expiresAt') or '')[:10]
            h = hosters.split(lid)[0]
            await lux_tell(request, lux_pid(request), f'💳 <b>Администратор продлил сервер с вашего баланса {h.NAME}</b>\n{html.escape(str(s.get("name") or lid))}' + (f', оплачен до {till}' if till else ''))
            return J({'ok': True, 'message': 'Продлено' + (f' до {till}' if till else '')})
        p, sid = await rent_server(request)
        try:
            await bcloud_from(store, buyer_of(store, p)).renew(sid)
        except BcloudError as e:
            raise ApiError(str(e)) from None
        return J({'ok': True, 'message': 'Продлено на 30 дней'})

    # ── LuxHost: свои серверы и покупка — каждый по своему ключу и со своего баланса ──
    lux_tasks: set = set()

    def lux_buys() -> dict:
        try:
            return json.loads(store.get('lux:buys') or '{}')
        except ValueError:
            return {}

    def lux_buy_put(tok: str, **kw) -> None:
        box = {k: v for k, v in lux_buys().items() if time.time() - v.get('at', 0) < 7 * 86400}
        box[tok] = {**box.get(tok, {}), **kw}
        store.set('lux:buys', json.dumps(box, ensure_ascii=False))

    async def ips_used(request, jobs: bool = True) -> dict[str, str]:
        """IP → нода, которая на нём стоит: по адресу в панели (домен — через DNS) и, если jobs, по задачам бота."""
        from .monitor import resolve_all
        used, names = {}, {}
        for p in my_profiles(request):
            for a, d in bot_jobs_by_ip(p['id']).items() if jobs else ():
                used[d.get('ip') or a] = d.get('name') or a
            try:
                nodes, _ = await asyncio.wait_for(PC.get(p, 'nodes'), 10)
            except (asyncio.TimeoutError, engine.StepError):
                nodes = PC.peek(p, 'nodes') or []
            names.update({n['address']: n.get('name') or n['address'] for n in nodes if n.get('address')})
        dns = await asyncio.to_thread(resolve_all, set(names))
        for a, name in names.items():
            for ip in {a} | set(dns.get(a) or ()):
                used.setdefault(ip, name)
        return used

    @r.get('/api/lux')
    async def lux_all(request):
        """?h=lux|tg — тарифы и уже купленные серверы хостера (без доступов); busy — на сервере уже стоит нода."""
        from . import luxhost as lx
        try:
            who = lux_acct(request, request.query.get('pid'), hosters.by_code(request.query.get('h')))
            c, _ = lux_client(who, hosters.by_code(request.query.get('h')).PRE)
            prods, srv, bal = await asyncio.gather(c.products(), c.servers(), c.balance())
        except lx.LuxError as e:
            raise ApiError(str(e), 502) from None
        used = await ips_used(request)
        rows = [lx.view(s) for s in srv if who == lux_me(request) or lux_bot_made(s)]
        for x in rows:
            x['busy'] = next((used[ip] for ip in x['ips'] if ip in used), '')
        return J({'products': prods, 'servers': rows, 'balance': bal})

    @r.get('/api/lux/money')
    async def lux_money(request):
        """Баланс и прогноз по своим хостерам (LuxHost, TurtleGuard); fresh=1 — спросить у них заново, после пополнения."""
        if request.query.get('fresh'):
            pilot().lux_forget()
        if pid := request.query.get('pid'):  # счёт владельца группы — только открытые им хостеры
            who = svc.lux_who(store, profile_or_404(pid, request), admins)
            on = [h for h in hosters.ALL if who == lux_me(request) or is_admin(request) and lux_shared(who, h)]
            return J({'rows': await pilot().lux_money(who, on)})
        return J({'rows': await pilot().lux_money(lux_me(request))})

    @r.post('/api/lux/buy')
    async def lux_buy(request):
        """{h, id, term, unit, price, currency, auto} — купить один сервер. Цена — та, что видел человек: изменилась — не покупаем.
        Покупка идёт в фоне: хостер отвечает до двух минут, а телефон за это время может заснуть."""
        from . import luxhost as lx
        b = await body(request)
        me = lux_acct(request, b.get('pid'), hosters.by_code(b.get('h')))
        busy = 'buy:' + me
        if busy in lux_busy or any(v.get('by', '') == me and v.get('state') in ('sent', 'unsure') and time.time() - v.get('at', 0) < 15 * 60 for v in lux_buys().values()):
            raise ApiError('Предыдущая покупка ещё не завершилась — дождитесь её')
        lux_busy.add(busy)
        try:
            c, _ = lux_client(me, hosters.by_code(b.get('h')).PRE)
            p = next((x for x in await c.products() if (x['id'], x['term'], x['unit']) == (str(b.get('id')), b.get('term'), b.get('unit'))), None)
            if not p:
                raise ApiError(f'Такого тарифа в {c.NAME} больше нет — обновите список')
            if (p['price'], p['currency']) != (b.get('price'), b.get('currency')):
                raise ApiError(f'Цена изменилась: теперь {p["price_text"]}. Обновите список и подтвердите заново')
            bal = await c.balance()
            if bal['currency'] == p['currency'] and bal['minor'] < p['price']:
                raise ApiError(f'На балансе {c.NAME} {bal["text"]}, нужно {p["price_text"]}')
            tok = secrets.token_hex(4)
            lux_buy_put(tok, by=me, state='sent', at=time.time(), name='bnodes-' + tok, h=c.PRE, title=f'{p["name"]} · {p["place"]}', price=p['price_text'])
        except lx.LuxError as e:
            lux_busy.discard(busy)
            raise ApiError(str(e), 502) from None
        except BaseException:
            lux_busy.discard(busy)
            raise
        audit.log(store, uid_of(request), 'lux.buy', f'Купил сервер {c.NAME}: {p["name"]}, {p["place"]}, {p["price_text"]}' + (f' — с баланса {user_label(me)}' if me != lux_me(request) else ''), who=audit.who_of(request['user']))
        await lux_tell(request, me, f'💳 <b>Администратор купил сервер на ваш баланс {c.NAME}</b>\n{html.escape(p["name"])}, {html.escape(p["place"])} — {p["price_text"]}'
                       + (', дальше продлевается сам' if b.get('auto') else '') + '.\n\nЗакрыть доступ к счёту можно в «Настройках» → ' + c.NAME + '.')

        async def go():
            try:
                s = await c.buy(p, 'bnodes-' + tok, bool(b.get('auto')))
                lux_buy_put(tok, state='ok', sid=str(s.get('id') or ''))
                lux_busy.discard(busy)
                if s.get('id'):
                    await c.settle(str(s['id']), bool(b.get('auto')))
                    pilot().lux_forget()
            except lx.LuxError as e:
                lux_buy_put(tok, state='unsure' if e.sent else 'failed', error=str(e))
            except Exception as e:  # noqa: BLE001 — ответ пришёл, но непонятный: деньги могли списаться
                if (lux_buys().get(tok) or {}).get('state') != 'ok':
                    lux_buy_put(tok, state='unsure', error=str(e)[:200])
            finally:
                lux_busy.discard(busy)
        t = asyncio.create_task(go())
        lux_tasks.add(t)
        t.add_done_callback(lux_tasks.discard)
        return J({'ok': True, 'tok': tok})

    @r.get('/api/lux/buy/{tok}')
    async def lux_buy_state(request):
        """Как покупка: {state: wait | ready | failed, server, note}. Ответ хостера потерялся — ищем сервер по имени."""
        from . import luxhost as lx
        x = lux_buys().get(request.match_info['tok'])
        if not x or x.get('by', '') != lux_me(request) and not (is_admin(request) and lux_shared(x.get('by', ''), hosters.split(x.get('h') or 'lux-')[0])):
            raise ApiError('Покупка не найдена', 404)
        c, _ = lux_client(x.get('by', ''), x.get('h') or 'lux-')
        if x['state'] == 'failed':
            return J({'state': 'failed', 'note': x.get('error') or f'{c.NAME} отказал в покупке'})
        try:
            srv = await c.servers()
        except lx.LuxError as e:
            return J({'state': 'wait', 'note': str(e)})
        s = next((s for s in srv if (x.get('sid') and str(s['id']) == x['sid']) or x['name'] in (s.get('name'), s.get('hostname'))), None)
        old = time.time() - x['at'] > 15 * 60
        if not s:
            if x['state'] != 'ok' and old:
                lux_buy_put(request.match_info['tok'], state='failed', error=f'{c.NAME} не создал сервер. Проверьте баланс и заказы в кабинете')
            return J({'state': 'wait', 'note': f'{c.NAME} создаёт сервер' if not old else f'Сервер всё ещё не появился — проверьте заказ в кабинете {c.NAME}'})
        if x['state'] != 'ok':
            lux_buy_put(request.match_info['tok'], state='ok', sid=str(s['id']))
        if c.PRE == 'tg-' and s.get('status') == 'failed':
            note = f'{c.NAME} не смог создать сервер. Деньги должны вернуться на баланс — проверьте в кабинете'
            lux_buy_put(request.match_info['tok'], state='failed', error=note)
            return J({'state': 'failed', 'note': note})
        try:
            if c.PRE == 'tg-':   # в списке пароля нет, он — в карточке сервера
                s = await c.server(str(s['id']))
            lx.access(s)
            ready = (s.get('status') or 'active').lower() in ('active', 'running') and s.get('isRunning') is not False
        except lx.LuxError:
            ready = False
        return J({'state': 'ready' if ready else 'wait', 'server': lx.view(s), 'note': '' if ready else f'Сервер создан, жду, пока {c.NAME} его запустит'})

    @r.get('/api/profiles/{pid}/rent/{sid}/state')
    async def lux_state(request):
        """Свежее состояние сервера у хостера: включён ли, статус и загрузка процессора — без SSH."""
        from . import luxhost as lx
        lid = await lux_server(request)
        if not lid:
            raise ApiError('Только для серверов LuxHost и TurtleGuard')
        c, raw = lux_client(lux_pid(request), lid)
        s, cpu = await asyncio.gather(c.server(raw), c.cpu(raw), return_exceptions=True)
        if isinstance(s, BaseException):
            raise ApiError(str(s) if isinstance(s, lx.LuxError) else f'{c.NAME} ответил непонятно', 502)
        v = lx.view(s)
        return J({k: v[k] for k in ('state', 'state_text', 'name', 'status', 'days_left')} | {'cpu': None if isinstance(cpu, BaseException) else cpu})

    @r.post('/api/profiles/{pid}/rent/{sid}/power')
    async def lux_power(request):
        lid, what = await lux_server(request), (await body(request)).get('do')
        if not lid or what not in ('restart', 'start', 'stop'):
            raise ApiError('Можно перезапустить, включить или выключить сервер LuxHost или TurtleGuard')
        await lux_do(request, lid, lambda c, i: c.power(i, what))
        pilot().put(f'ap:luxfix:{hosters.split(lid)[1]}', {'stopped': True} if what == 'stop' else {'at': time.time()})  # выключили сами — бот не включит
        return J({'ok': True, 'message': {'restart': 'Сервер перезапускается, обычно 1–2 минуты', 'start': 'Сервер включается', 'stop': 'Сервер выключается'}[what]})

    @r.post('/api/profiles/{pid}/rent/{sid}/rename')
    async def lux_rename(request):
        lid, name = await lux_server(request), re.sub(r'\s+', ' ', str((await body(request)).get('name') or '')).strip()[:60]
        if not lid or not name:
            raise ApiError('Укажите имя сервера')
        await lux_do(request, lid, lambda c, i: c.rename(i, name))
        return J({'ok': True, 'name': name})

    @r.post('/api/profiles/{pid}/rent/{sid}/password')
    async def lux_password(request):
        """{uuid, change} — вернуть боту вход на ноду. Меняем пароль, только если сервер отвечает, но не пускает ни с
        сохранённым доступом, ни с паролем от хостера, и человек подтвердил: {ok, state: works | found | down | bad | changed, message}."""
        from . import luxhost as lx
        lid, b = await lux_server(request), await body(request)
        if not lid:
            raise ApiError('Только для серверов LuxHost и TurtleGuard')
        p = profile_or_404(request.match_info['pid'], request)
        n = await asyncio.to_thread(node_of, p, str(b.get('uuid') or ''))
        row = next(x for x in (await pilot().lux_rent(p))['servers'] if x['id'] == lid)
        if n['address'] not in row['addrs']:
            raise ApiError('Эта нода стоит на другом сервере')
        ip, cur = row['ip'], node_ssh(p['id'], n['uuid'], n['address']) or {}

        def keep(acc: dict) -> dict:
            store.set(f'node_ssh:{p["id"]}:{n["uuid"]}', json.dumps(
                {'user': acc['user'], 'port': acc['port'], 'password': acc['password'], 'key': '', 'key_file': '', 'sudo_password': ''}))
            lk = f'ap:load:{p["id"]}:{n["uuid"]}'
            pilot().put(lk, {k: v for k, v in pilot().get(lk).items() if k not in ('error', 'error_at')})
            return acc

        def down(m: str):
            return J({'ok': False, 'state': 'down', 'message': f'Дело не в пароле: {m}. Проверьте, включён ли сервер, или перезапустите его'})
        if cur:
            res = await ssh_check(ip, cur)
            if res['ok']:
                keep_err = f'ap:load:{p["id"]}:{n["uuid"]}'
                pilot().put(keep_err, {k: v for k, v in pilot().get(keep_err).items() if k not in ('error', 'error_at')})
                return J({'ok': True, 'state': 'works', 'message': 'Вход работает, пароль менять не нужно'})
            if not lx.BAD_LOGIN.search(res['message']):
                return down(res['message'])
        try:
            c, raw = lux_client(lux_pid(request), lid)
            srv = await c.server(raw)   # TurtleGuard пароля может и не знать: тогда сразу к смене
            acc = {**lx.access(srv), 'key': ''} if c.PRE == 'lux-' or srv['credentials']['password'] else {}
            if acc and cur.get('port'):      # порт меняют на самом сервере, хостер о нём не знает
                acc['port'] = cur['port']
        except lx.LuxError as e:
            raise ApiError(str(e), 502) from None
        if not acc and not cur:   # войти нечем — смотрим, отвечает ли сервер вообще
            res = await ssh_check(ip, {'user': 'root', 'port': 22, 'password': 'x', 'key': ''})
            if not lx.BAD_LOGIN.search(res['message']):
                return down(res['message'])
        if acc and (acc['password'] != cur.get('password') or acc['user'] != cur.get('user')):
            res = await ssh_check(ip, acc)
            if res['ok']:
                keep(acc)
                return J({'ok': True, 'state': 'found', 'message': f'Подошёл пароль из {c.NAME} — сохранил его, менять не пришлось'})
            if not lx.BAD_LOGIN.search(res['message']):
                return down(res['message'])
        if not b.get('change'):
            return J({'ok': False, 'state': 'bad', 'message': f'Сервер отвечает, но не принимает ни сохранённый пароль, ни пароль из {c.NAME}'})
        acc = keep({**await lux_do(request, lid, lambda c, i: c.set_password(i)), 'key': '', **({'port': cur['port']} if cur.get('port') else {})})  # сохраняем сразу: пароль уже новый
        for i in range(5):  # хостер применяет пароль не мгновенно
            await asyncio.sleep(0 if i == 0 else lux_wait)
            res = await ssh_check(ip, acc)
            if res['ok']:
                return J({'ok': True, 'state': 'changed', 'message': 'Пароль root сменён, бот снова заходит на сервер'})
        return J({'ok': False, 'state': 'changed', 'message': f'Пароль сменён и сохранён, но вход пока не проходит ({res["message"]}). Подождите пару минут или перезапустите сервер'})

    @r.post('/api/profiles/{pid}/rent/{sid}/autorenew')
    async def rent_auto(request):
        if lid := await lux_server(request):
            v = bool((await body(request)).get('value'))
            await lux_do(request, lid, lambda c, i: c.set_autorenew(i, v))
            h = hosters.split(lid)[0]
            await lux_tell(request, lux_pid(request), f'💳 <b>Администратор {"включил" if v else "выключил"} автопродление сервера {h.NAME}</b>\n'
                           + ('Продления будут списываться с вашего баланса сами.' if v else 'Сервер не продлится сам, продлите его до конца срока.'))
            return J({'ok': True, 'auto_renew': v})
        p, sid = await rent_server(request)
        v = bool((await body(request)).get('value'))
        try:
            await bcloud_from(store, buyer_of(store, p)).set_autorenew(sid, v)
        except BcloudError as e:
            raise ApiError(str(e)) from None
        return J({'ok': True, 'auto_renew': v})

    # ── докупка при нагрузке: предложения ждут подтверждения администратора ──
    _ipinfo_bg: set = set()
    _ipinfo_tasks: set = set()

    async def block_stats(ps: list[dict], days: int) -> tuple[dict, list[dict]]:
        """Статистика блокировок по группам ps; сеть нод, которой ещё нет в кэше, бот узнаёт в фоне."""
        from . import banlab
        res, blocks, missing = await asyncio.to_thread(banlab.collect, store, ps, days)  # вся история — не в цикле событий
        todo = [ip for ip in dict.fromkeys(missing) if ip not in _ipinfo_bg][:50]
        if todo:
            _ipinfo_bg.update(todo)

            async def fill():
                try:
                    for ip in todo:
                        await asyncio.to_thread(banlab.cached_info, store, ip)
                finally:
                    _ipinfo_bg.difference_update(todo)
            _ipinfo_tasks.add(t := asyncio.get_running_loop().create_task(fill()))
            t.add_done_callback(_ipinfo_tasks.discard)
        return res, blocks

    def stats_days(request, default: int = 90) -> int:
        try:
            return max(7, min(365, int(request.query.get('days') or default)))
        except ValueError:
            return default

    @r.get('/api/stats/blocks')
    async def stats_blocks(request):
        """Где и как поставленные ноды блокируют реже: по локациям, конфигурациям, хостерам, сетям и настройкам
        за days дней, пачки блокировок и проверки соседей, плюс советы для покупки."""
        from . import blockstats as bs
        res, blocks = await block_stats(my_profiles(request), stats_days(request))
        keep = ('pid', 'name', 'start', 'end', 'cause', 'fix', 'flag', 'loc_name', 'hoster', 'holder', 'asn', 'net24', 'port',
                'stealth', 'users', 'neigh', 'how', 'lost', 'usual', 'online', 'why', 'group')
        last = sorted(blocks, key=lambda b: -b['start'])
        res['recent'] = [{k: b.get(k) for k in keep} for b in last if b.get('cause') not in bs.OUTAGE][:40]
        res['outages'] = [{k: b.get(k) for k in keep if k not in ('neigh', 'how')} for b in last if b.get('cause') in bs.OUTAGE and b['cause'] != 'disabled'][:40]
        res['advice'] = {r['key']: a for r in res['locations'] if (a := bs.advice(res, r['key']))}
        res['ai'] = json.loads(store.get('banlab_ai') or 'null')
        res['ai_ready'] = bool(ai.main(store))
        return J(res)

    @r.post('/api/stats/ask')
    async def stats_ask(request):
        """Нейросеть разбирает статистику блокировок: что связано с банами и что делать. Последний ответ сохраняется."""
        from . import banlab
        b = await body(request)
        days = max(7, min(365, int(b['days']))) if str(b.get('days') or '').isdigit() else 90
        try:
            out = await banlab.ai_report(store, gemini(), store.profiles(), days, str(b.get('question') or ''))
        except sc.ScriptError as e:
            raise ApiError(str(e)) from None
        return J(out)

    @r.post('/api/stats/export')
    async def stats_export(request):
        """Статистика блокировок и разбор нейросети одним JSON-файлом — бот присылает его в личку нажавшему."""
        import httpx
        from . import banlab
        b = await body(request)
        days = max(7, min(365, int(b['days']))) if str(b.get('days') or '').isdigit() else 90
        data = await asyncio.to_thread(banlab.export, store, store.profiles(), days)
        raw = json.dumps(data, ensure_ascii=False, indent=1, default=str).encode()
        name = time.strftime('blocks-%Y%m%d-%H%M.json')
        caption = (f'📊 Статистика блокировок за {engine.days_ru(days)}: {data["stats"].get("total", 0)} блокировок, '
                   f'{len(data["blocks"])} записей' + (', с последним разбором нейросети' if data['ai']['last_answer'] else ''))
        try:
            async with httpx.AsyncClient(timeout=60) as c:
                r_ = await c.post(f'https://api.telegram.org/bot{bot_token}/sendDocument',
                                  data={'chat_id': str(uid_of(request)), 'caption': caption},
                                  files={'document': (name, raw, 'application/json')})
            ok = r_.json().get('ok')
        except (httpx.HTTPError, ValueError):
            ok = False
        if not ok:
            raise ApiError('Telegram не принял файл — откройте личку с ботом (/start) и попробуйте ещё раз', 502)
        audit.log(store, uid_of(request), 'stats.export', f'Выгрузил статистику блокировок за {engine.days_ru(days)}', who=audit.who_of(request['user']))
        return J({'ok': True, 'file': name, 'bytes': len(raw)})

    # ── советник: что поменять, чтобы реже блокировали, — одной кнопкой ──
    advice_runs: dict[int, dict] = {}
    decoy_runs: dict[tuple, dict] = {}     # (профиль, нода) → ход установки приманки
    decoy_tasks: set = set()
    advice_cache: dict[int, tuple[float, list]] = {}
    advice_tasks: set = set()

    def node_remote(p: dict, n: dict) -> engine.Remote | None:
        """SSH к ноде из панели (доступ — сохранённый у ноды), None — доступа нет."""
        from . import sshaccess
        ssh = node_ssh(p['id'], n['uuid'], n['address'])
        if not ssh:
            return None
        bd = bot_jobs_by_ip(p['id']).get(n['address']) or {}
        ip = bd.get('ip') or (n['address'] if engine.is_ip(n['address']) else resolve(n['address']))
        return engine.Remote({'ip': ip, **sshaccess.to_node(ssh, runner.bot_key()[0]), 'known_hosts': runner.known_hosts()}, None)

    async def wait_job(jid: int, timeout: float = 2700) -> dict:
        """Дождаться, пока задача выйдет из очереди и работы: её запись в конце."""
        from .store import ACTIVE
        end = time.time() + timeout
        while time.time() < end:
            j = store.job(jid) or {}
            if j.get('status') not in ACTIVE:
                return j
            await asyncio.sleep(5)
        return store.job(jid) or {}

    def bridge_resetup(x: dict, p: dict, log) -> dict:
        """Пересобрать профиль моста в панели (сервер входа не трогаем): выход — как сейчас лучше всего."""
        pl, n, hosts, _nip, _dom = node_ctx(p, x['node_uuid'])
        base = xb.vision_base(relay_remote(x), x['domain']) if x['mode'] == 'vision' else None
        hop = 'vless' if xb.is_ru(x) else (x.get('hop') or 'vless')
        with engine.PANEL_LOCK:
            if hop == 'vless' and (x['made'] or {}).get('ss'):
                xb.remove_ss_exit(pl, x['made']['ss'], log)
            made = xb.setup_panel(pl, {**x, 'hop': hop, **({'base_cfg': base} if base else {})}, n, hosts, log)
        made.pop('reality', None)
        made.pop('sni', None)
        x.update(hop=hop, made=made, hosts=made['hosts'])
        store.save_relay(x)
        PC.drop(p['id'])
        return made

    def provider_names(p: dict, pl, nodes: list[dict]) -> None:
        """Провайдер, указанный у ноды в панели, → чей это сервер (правило «только свой сайт»)."""
        from . import provider
        if not any(n.get('providerUuid') for n in nodes):
            return
        try:
            names = {x['uuid']: x['name'] for x in provider.providers(pl)}
        except Exception as e:  # noqa: BLE001
            logging.getLogger(__name__).info('provider names %s: %s', p['id'], e)
            return
        bots = bot_jobs_by_ip(p['id'])
        for n in nodes:
            ip = (bots.get(n['address']) or {}).get('ip') or (n['address'] if engine.is_ip(n['address']) else resolve(n['address']))
            name = names.get(n.get('providerUuid')) or ''
            if ip and (store.get(f'hosterip:{ip}') or '') != name:
                store.set(f'hosterip:{ip}', name)

    def join_todo(p: dict, pl) -> tuple[list[dict], list[dict]]:
        """Ноды страны, у которой есть балансировщик, а они — ещё отдельными хостами."""
        from . import joinbal, spare
        try:
            todo, hosts = joinbal.look(pl, bot_jobs_by_ip(p['id']), skip=set(spare.load(store, p['id'])['nodes']))
        except Exception as e:  # noqa: BLE001 — остальные советы важнее
            logging.getLogger(__name__).info('join %s: %s', p['id'], e)
            return [], []
        return [t for t in todo if t['nodes'] or t['left']], hosts

    def fallback_todo(p: dict, pl) -> list[dict]:
        """Шаблоны балансировщиков без запасного пути, которые кто-то получает: ими пользуется включённый видимый хост."""
        try:
            used = {h.get('xrayJsonTemplateUuid') for h in pl.call('GET', '/api/hosts') if not h.get('isHidden') and not h.get('isDisabled')}
            return [{'uuid': t['uuid'], 'name': t.get('name') or '', 'json': new} for t in pl.templates()
                    if t.get('templateType') == 'XRAY_JSON' and t['uuid'] in used and (new := engine.with_fallback(t.get('templateJson')))]
        except Exception as e:  # noqa: BLE001 — остальные советы важнее
            logging.getLogger(__name__).info('fallback %s: %s', p['id'], e)
            return []

    def balancer_todo(p: dict, pl) -> tuple[list[dict], list[str]]:
        """Балансировщики, у которых сломаны маршруты или связь с хостами по тегу, и что бот сам не починит."""
        from . import balfix
        try:
            return balfix.look(pl.templates(), pl.call('GET', '/api/hosts'), rt_seller_tpls(p['id']))
        except Exception as e:  # noqa: BLE001 — остальные советы важнее
            logging.getLogger(__name__).info('balancer %s: %s', p['id'], e)
            return [], []

    def balancer_fix(pid: int, pl, say) -> None:
        """Починить балансировщики группы; под PANEL_LOCK. Настройка роутинга группы меняется вместе с шаблонами."""
        from . import balfix
        p = store.profile(pid)
        was, orig = rt.cfg(p), rt_orig(pid)
        try:
            c = balfix.apply(pl, was, orig, say, rt_seller_tpls(pid))
        finally:        # часть могла записаться — исходные правила не теряем
            store.set(f'routing:orig:{pid}', json.dumps(orig))
        store.save_profile({**store.profile(pid), 'routing': c})
        if (mode := sh.mode_of(p)) and c['proxy'] != was['proxy']:
            sh.apply(pl, mode, c['proxy'], say)

    def provider_todo(p: dict, pl, nodes: list[dict]) -> dict:
        from . import provider
        if all('providerUuid' not in n or n['providerUuid'] for n in nodes):
            return {}
        try:
            return provider.plan(nodes, provider.sources(store, p['id'], nodes, bot_jobs_by_ip(p['id']), resolve=resolve), provider.providers(pl))
        except Exception as e:  # noqa: BLE001 — старая панель или у токена нет права: остальные советы важнее
            logging.getLogger(__name__).info('provider %s: %s', p['id'], e)
            return {}

    async def advice_scan(p: dict) -> list[dict]:
        """Рекомендации группы: мосты из России, отпечатки хостов, страницы-приманки, Xray на нодах."""
        from . import advisor, banlab
        pl = panel_of(p)

        def panel_data():
            return (pl.call('GET', '/api/nodes'), pl.call('GET', '/api/hosts'),
                    pl.call('GET', '/api/config-profiles')['configProfiles'])
        try:
            nodes, hosts, profs = await asyncio.to_thread(panel_data)
        except engine.StepError as e:
            raise ApiError(f'Панель: {e}') from None
        byu, profiles = {n['uuid']: n for n in nodes}, {x['uuid']: x for x in profs}
        bots = bot_jobs_by_ip(p['id'])
        mine = [n for n in nodes if n['address'] in bots]
        ssh_ok = {n['uuid'] for n in nodes if node_ssh(p['id'], n['uuid'], n['address'])}
        relays = [x for x in store.relays() if x['pid'] == p['id']]
        for x in relays:  # страна входа — по IP, если бот её не знает (свой сервер, а не купленный)
            if x.get('mode') in xb.ROUTED and not x.get('country') and x.get('ip'):
                cc = await asyncio.to_thread(banlab.country_of, store, x['ip'])
                if cc:
                    x['country'] = cc
                    store.save_relay({**(store.relay(x['id']) or x), 'country': cc})
        recs = advisor.bridge_recs(relays, byu, profiles, ssh_ok)

        def my_hosts():
            out = set()
            for n in mine:
                bd = bots[n['address']]
                dom, ip = bd.get('domain'), bd.get('ip')
                out |= {h['uuid'] for h in pl.node_hosts(n, {dom} if dom else set(), {ip} if ip else set(), hosts=hosts)}
            return out
        hy2 = {i['uuid'] for pr in profs for i in pr.get('inbounds', []) if str(i.get('tag', '')).startswith(engine.HY2_PREFIX)}
        recs.append(advisor.fp_rec(hosts, await asyncio.to_thread(my_hosts), hy2))

        async def probe(n):  # своя страница уже стоит? установщик Nuvrion? (ответ запоминается)
            key = f'decoy:{p["id"]}:{n["uuid"]}'
            if store.get(key) in ('have', 'other'):
                return None
            if engine.is_ip(n['address']) and not (bot_jobs_by_ip(p['id']).get(n['address']) or {}).get('domain'):
                return None  # без домена страницу не поставить — такую ноду ставят заново (страница ноды)
            await ssh_auto(p, n)
            rr = await asyncio.to_thread(node_remote, p, n)
            if rr is None:
                return None
            try:
                _, out = await asyncio.wait_for(asyncio.to_thread(
                    rr.run, 'test -f /var/www/decoy/.bobr-decoy && echo HAVE; test -f /opt/remnanode/.nuvrion-managed && echo NUV; true', 25), 40)
            except (engine.StepError, asyncio.TimeoutError, OSError):
                return None
            state = 'have' if 'HAVE' in out else 'none' if 'NUV' in out else 'other'
            if state != 'none':
                store.set(key, state)
            return n if state == 'none' else None
        sem = asyncio.Semaphore(6)

        async def limited(n):
            async with sem:
                return await probe(n)
        cand = [n for n in mine if n['uuid'] in ssh_ok and not bots[n['address']].get('script_id')]
        found = [n for n in await asyncio.gather(*(limited(n) for n in cand)) if n]
        await asyncio.to_thread(provider_names, p, pl, nodes)      # до советов о чужих сайтах: чей сервер, решает и провайдер в панели
        recs.append(advisor.decoy_rec([{'uuid': n['uuid'], 'name': n['name'], 'own': await own_only_of(p, n['uuid'])} for n in found]))
        async def foreign(n):  # хостер запрещает чужие сайты, а нода показывает чужой
            from . import decoy, xenc
            async with sem:
                if not (who := await own_only_of(p, n['uuid'])):
                    return None
                now = xenc.mask_now(profiles.get((n.get('configProfile') or {}).get('activeConfigProfileUuid')))
                if now:
                    return None if now['own'] or not now['donor'] else {'uuid': n['uuid'], 'name': n['name'], 'donor': now['donor'], 'reality': True, 'own': who}
                info = decoy_info(p['id'], n['uuid'])
                if info is None:      # установка не записала, что поставила, — спрашиваем ноду один раз
                    rr = await asyncio.to_thread(node_remote, p, n)
                    try:
                        info = decoy.parse_status((await asyncio.wait_for(asyncio.to_thread(rr.run, decoy.status_cmd(), 25), 40))[1])
                        await asyncio.to_thread(decoy_save, p['id'], n['uuid'], info)
                    except (engine.StepError, asyncio.TimeoutError, OSError, AttributeError):
                        return None
                return {'uuid': n['uuid'], 'name': n['name'], 'donor': info['donor'], 'reality': False, 'own': who} if info.get('mode') == 'masq' else None
        recs.append(advisor.foreign_rec([x for x in await asyncio.gather(*(foreign(n) for n in nodes if n['uuid'] in ssh_ok)) if x]))
        todo = await asyncio.to_thread(provider_todo, p, pl, nodes)
        recs.append(advisor.provider_rec(todo, {n['uuid']: n['name'] for n in nodes}))
        jt, _ = await asyncio.to_thread(join_todo, p, pl)
        recs.append(advisor.join_rec(jt))
        recs.append(advisor.balancer_rec((await asyncio.to_thread(balancer_todo, p, pl))[0], bool(sh.mode_of(p))))
        recs.append(advisor.fallback_rec(await asyncio.to_thread(fallback_todo, p, pl)))
        old = [n for n in mine if n['uuid'] in ssh_ok and advisor.xray_old(up.xray_version(n))]
        target = ''
        if old:
            try:
                target = advisor.xray_target(await asyncio.to_thread(up.xray_releases))
            except (OSError, ValueError):
                target = ''
        recs.append(advisor.xray_rec([{'uuid': n['uuid'], 'name': n['name']} for n in old], target))
        return advisor.sort_recs(recs)

    async def advice_apply(p: dict, ids: list[str], uid: int) -> None:
        """Выполнить рекомендации по порядку; ход — в advice_runs[pid]['log']."""
        from . import decoy
        st = advice_runs[p['id']]

        def say(t: str) -> None:
            st['log'] = (st['log'] + [time.strftime('%H:%M:%S ') + t])[-300:]
        try:
            recs = [r for r in await advice_scan(p) if r['id'] in ids]
            failed = 0
            if not recs:
                say('нечего применять — всё уже сделано')
            for r in recs:
                if r['blocked']:
                    say(f'пропускаю «{r["title"]}»: {r["blocked"]}')
                    continue
                st['step'] = r['title']
                say(f'▶ {r["title"]}')
                bad = 0   # на скольких нодах не вышло: «сделано» ставим, только когда получилось везде
                pl = panel_of(p)
                nodes = {n['uuid']: n for n in await asyncio.to_thread(lambda: pl.call('GET', '/api/nodes'))}
                if r['kind'] == 'fp':
                    for hu in r['hosts']:
                        await asyncio.to_thread(pl.call, 'PATCH', '/api/hosts', {'uuid': hu, 'fingerprint': engine.FP})
                    say(f'отпечаток {engine.FP} на {len(r["hosts"])} хостах')
                elif r['kind'] == 'join':
                    from . import joinbal

                    def join_all():
                        with engine.PANEL_LOCK:
                            todo, hosts = join_todo(p, pl)
                            for t in (x for x in todo if x['nodes']):       # после каждой страны порядок хостов другой — читаем заново
                                fresh, hosts = joinbal.look(pl, bot_jobs_by_ip(p['id']), only=t['tag'])
                                joinbal.apply(pl, [x for x in fresh if x['nodes'] and set(x['nodes']) <= set(t['nodes'])], hosts, say)
                    try:
                        await asyncio.to_thread(join_all)
                    except engine.StepError as e:
                        bad += 1
                        say(f'панель: {e}')
                    PC.drop(p['id'])
                elif r['kind'] == 'balancer':
                    def balancers_all():
                        with engine.PANEL_LOCK:
                            balancer_fix(p['id'], pl, say)
                    if p['id'] in rt_busy:
                        bad += 1
                        say('роутинг уже применяется — повторите через минуту')
                    else:
                        rt_busy.add(p['id'])
                        try:
                            await asyncio.to_thread(balancers_all)
                        except engine.StepError as e:
                            bad += 1
                            say(f'панель: {e}')
                        finally:
                            rt_busy.discard(p['id'])
                    PC.drop(p['id'])
                elif r['kind'] == 'fallback':
                    def fallback_all():
                        with engine.PANEL_LOCK:
                            for t in fallback_todo(p, pl):     # читаем заново: шаблон могли поправить руками
                                pl.call('PATCH', '/api/subscription-templates', {'uuid': t['uuid'], 'templateJson': t['json']})
                                say(f'панель: у «{t["name"]}» теперь есть запасной путь')
                    try:
                        await asyncio.to_thread(fallback_all)
                    except engine.StepError as e:
                        bad += 1
                        say(f'панель: {e}')
                    PC.drop(p['id'])
                elif r['kind'] == 'provider':
                    from . import provider
                    todo = await asyncio.to_thread(provider_todo, p, pl, list(nodes.values()))
                    try:
                        await asyncio.to_thread(provider.apply, pl, todo, say, {u: n['name'] for u, n in nodes.items()})
                    except engine.StepError as e:
                        bad += 1
                        say(f'панель: {e}')
                elif r['kind'] == 'foreign':
                    from . import xenc
                    bots = bot_jobs_by_ip(p['id'])
                    for nu in r['nodes']:
                        n = nodes.get(nu)
                        rr = n and await asyncio.to_thread(node_remote, p, n)
                        bd = bots.get((n or {}).get('address')) or {}
                        dom = bd.get('domain') or ('' if not n or engine.is_ip(n['address']) else n['address'])
                        if not rr or not dom:
                            bad += 1
                            say(f'{(n or {}).get("name", nu)}: ' + ('нет доступа по SSH' if not rr else 'у ноды нет домена, свой сайт поставить не на что') + ' — пропускаю')
                            continue

                        def tell(t, nm=n['name']):
                            say(f'{nm}: {t}')
                        try:
                            if nu in r['reality']:
                                ok = await asyncio.to_thread(xenc.change_mask, pl, nu, rr, {'ip': rr.n['ip'], 'domain': dom}, p, tell, 'own')
                                PC.drop(p['id'])
                            else:
                                ok = await asyncio.to_thread(decoy.install, rr, dom, tell, False, '', rr.n['ip'])
                        except engine.StepError as e:
                            ok = None
                            tell(str(e))
                        if ok:
                            await asyncio.to_thread(decoy_save, p['id'], nu, ok)
                        else:
                            bad += 1
                elif r['kind'] == 'decoy':
                    bots = bot_jobs_by_ip(p['id'])
                    for nu in r['nodes']:
                        n = nodes.get(nu)
                        if n:
                            await ssh_auto(p, n)
                        rr = n and await asyncio.to_thread(node_remote, p, n)
                        if not rr:
                            bad += 1
                            say(f'{(n or {}).get("name", nu)}: нет доступа по SSH — пропускаю')
                            continue
                        dom = (bots.get(n['address']) or {}).get('domain') or n['address']
                        nip = (bots.get(n['address']) or {}).get('ip') or rr.n['ip']
                        det: dict = {}
                        try:
                            ok = await asyncio.to_thread(decoy.install, rr, dom, lambda t, nm=n['name']: say(f'{nm}: {t}'), True, '', nip, det)
                        except engine.StepError as e:
                            ok = None
                            say(f'{n["name"]}: SSH: {e}')
                        if ok:
                            await asyncio.to_thread(decoy_save, p['id'], nu, ok)
                        else:
                            bad += 1
                            if det.get('diag'):
                                st['diag'] = (st.get('diag', '') + f'\n\n##### {n["name"]}\n{det["diag"]}')[-90000:]
                                if access.is_admin(uid):   # нейросеть — на ключе администратора
                                    st['step'] = 'разбираю, почему не вышло'
                                    for t in await aihelp.explain_decoy(store, p, st['log'], det['diag']):
                                        say(f'{n["name"]}: {t}')
                elif r['kind'] == 'xray':
                    for nu in r['nodes']:
                        n = nodes.get(nu)
                        if not n or any(j['data'].get('node_uuid') == nu for j in store.active_jobs() if j['profile_id'] == p['id']):
                            say(f'{(n or {}).get("name", nu)}: по ноде идёт задача — пропускаю')
                            bad += 1
                            continue
                        try:
                            jid = await svc.start_upgrade(store, runner, p, n, 'latest', uid, xray=r['target'])
                        except ValueError as e:
                            say(f'{n["name"]}: {e}')
                            bad += 1
                            continue
                        say(f'{n["name"]}: ставлю Xray {r["target"]} (задача #{jid})')
                        j = await wait_job(jid)
                        say(f'{n["name"]}: ' + ('готово' if j.get('status') == 'done' else f'не вышло — {j.get("error") or j.get("status")}, оставлена прежняя версия'))
                        bad += j.get('status') != 'done'
                elif r['kind'] == 'bridge':
                    x = store.relay(r['rid'])
                    if not x:
                        failed += 1
                        continue
                    if r['need_exit']:
                        n = nodes.get(r['exit'])
                        try:
                            jid = await node_apply(p, n, ({'xhttp': {'port': engine.XHTTP_PORT, 'mode': 'direct', 'enc': False}}, '', None, False), uid)
                        except ApiError as e:
                            say(f'выход «{n["name"]}»: {e} — мост не трогаю')
                            failed += 1
                            continue
                        say(f'выход «{n["name"]}»: включаю запасной XHTTP (задача #{jid})')
                        j = await wait_job(jid)
                        if j.get('status') != 'done':
                            say(f'выход «{n["name"]}»: не вышло — {j.get("error") or j.get("status")}; мост не трогаю')
                            failed += 1
                            continue
                    lines: list[str] = []
                    try:
                        await asyncio.to_thread(bridge_resetup, x, p, lines.append)
                        say(f'мост «{x.get("remark") or x["ip"]}»: профиль пересобран — ' + (lines[-1] if lines else 'готово'))
                    except (engine.StepError, ApiError) as e:
                        say(f'мост «{x.get("remark") or x["ip"]}»: {e}')
                        bad += 1
                if bad:
                    failed += 1
                else:
                    st['done'].append(r['id'])
            if recs:
                say('⚠️ сделано не всё — причина выше' if failed else 'всё применено')
        except Exception as e:  # noqa: BLE001 — показать в карточке, а не потерять в логах
            logging.getLogger(__name__).exception('advice %s', p['id'])
            say(f'ошибка: {e}')
        finally:
            st.update(running=False, step='', finished=int(time.time()))
            advice_cache.pop(p['id'], None)

    @r.get('/api/profiles/{pid}/advice')
    async def advice_get(request):
        """Рекомендации группы (кэш 10 минут, ?force=1 — заново) и ход последнего применения."""
        p = profile_or_404(request.match_info['pid'], request)
        run = advice_runs.get(p['id'])
        hit = advice_cache.get(p['id'])
        if (run or {}).get('running'):
            recs = hit[1] if hit else []
        elif hit and time.time() - hit[0] < 600 and not request.query.get('force'):
            recs = hit[1]
        else:
            recs = await advice_scan(p)
            advice_cache[p['id']] = (time.time(), recs)
        return J({'recs': recs, 'run': run and {k: v for k, v in run.items() if k != 'diag'}})

    async def send_log(request, name: str, head: str, log_: list[str], diag: str) -> dict:
        """Журнал файлом — в чат с ботом: переслать на разбор. Пароли, ключи и токены вырезаны."""
        from aiogram.types import BufferedInputFile
        from . import agent, selfupdate as su
        if not log_ and not diag:
            raise ApiError('Журнала нет: бот перезапускался. Повторите действие — он появится')
        text = f'{head}\nBobrNet {su.current()}\n\n' + '\n'.join(log_) + (f'\n\n{diag.strip()}' if diag else '') + '\n'
        for x in sorted(await asyncio.to_thread(agent.secret_values, store), key=len, reverse=True):
            text = text.replace(x, '[секрет]')
        try:
            await pilot().bot.send_document(uid_of(request), BufferedInputFile(text.encode(), name), caption='Журнал для разбора. Пароли и ключи вырезаны.')
        except Exception as e:  # noqa: BLE001
            raise ApiError(f'Telegram не принял файл: {str(e)[:150]}') from None
        return {'ok': True}

    @r.post('/api/profiles/{pid}/advice/log')
    async def advice_log(request):
        p = profile_or_404(request.match_info['pid'], request)
        run = advice_runs.get(p['id']) or {}
        return J(await send_log(request, f'bobr-advice-{p["id"]}.txt', f'Рекомендации, группа «{p["name"]}»', run.get('log') or [], run.get('diag') or ''))

    @r.post('/api/profiles/{pid}/nodes/{uuid}/decoy/log')
    async def decoy_log(request):
        p, uuid = profile_or_404(request.match_info['pid'], request), request.match_info['uuid']
        run = decoy_runs.get((p['id'], uuid)) or {}
        return J(await send_log(request, f'bobr-decoy-{uuid[:8]}.txt', f'Страница-приманка, группа «{p["name"]}»', run.get('log') or [], run.get('diag') or ''))

    @r.post('/api/profiles/{pid}/advice/apply')
    async def advice_post(request):
        """Применить рекомендации ({ids: [...]}, пусто — все) по порядку в фоне."""
        p = profile_or_404(request.match_info['pid'], request)
        if (advice_runs.get(p['id']) or {}).get('running'):
            raise ApiError('Уже применяю — дождитесь окончания')
        b = await body(request)
        ids = [i for i in (b.get('ids') or []) if isinstance(i, str)]
        if not ids:
            hit = advice_cache.get(p['id'])
            ids = [x['id'] for x in (hit[1] if hit else await advice_scan(p)) if not x['blocked']]
        if not ids:
            raise ApiError('Нечего применять')
        advice_runs[p['id']] = {'running': True, 'log': [], 'done': [], 'step': '', 'ids': ids, 'started': int(time.time())}
        audit.log(store, uid_of(request), 'advice.apply', 'Применил рекомендации: ' + ', '.join(ids), who=audit.who_of(request['user']))
        t = asyncio.get_running_loop().create_task(advice_apply(p, ids, uid_of(request)))
        advice_tasks.add(t)
        t.add_done_callback(advice_tasks.discard)
        return J({'ok': True, 'run': advice_runs[p['id']]})

    @r.get('/api/stats/costs')
    async def stats_costs(request):
        """Разовые траты бота за days дней (покупки, замены, докупка, смены IP); аренду интерфейс считает по «Аренде»."""
        from . import blockstats as bs
        try:
            days = max(1, min(365, int(request.query.get('days') or 30)))
        except ValueError:
            days = 30
        from . import banlab
        ps = [p['id'] for p in my_profiles(request)]
        since = time.time() - days * 86400
        # хостер заблокированной ноды: подписанный вручную или владелец сети — из истории блокировок (там снимок на момент бана)
        banned = {(b['pid'], b['addr']): b.get('hoster') or b.get('holder') for b in store.blocks(since - 30 * 86400, ps)}

        def hoster_of(j):
            d, pid = j['data'], j['profile_id']
            addr = d.get('replaces') or d.get('domain') or ''
            who = store.get(f'hoster:{pid}:{addr}') if addr else ''
            who = who or banned.get((pid, addr))
            if not who and d.get('precheck_kop') and d.get('ip'):  # новый сервер с заблокированным IP
                who = (banlab.cached_info(store, d['ip'], fetch=False) or {}).get('holder')
            return who or ''
        return J({'days': days, **bs.costs(store.jobs_since(ps, since), hoster_of)})

    @r.get('/api/scale/pending')
    async def scale_pending(request):
        out = []
        for a in pilot().scale_pending():
            p = store.profile(int(a['pid']))
            if p and can(request, p):
                out.append({'tok': a['tok'], 'pid': p['id'], 'group': p['name'], 'name': a.get('name') or a['addr'], 'addr': a['addr'],
                            'label': a.get('label', ''), 'price_kop': a.get('price'), 'at': int(a.get('at') or 0)})
        return J({'pending': out})

    def scale_ask_or_404(request, tok: str) -> None:
        pid = pilot().scale_owner(tok)
        if not pid or not can(request, store.profile(pid)):
            raise ApiError('Предложение устарело или недоступно', 404)

    @r.get('/api/scale/plan')
    async def scale_plan(request):
        tok = str(request.query.get('tok') or '')
        scale_ask_or_404(request, tok)
        try:
            return J(await pilot().scale_plan_view(tok))
        except (ValueError, BcloudError) as e:
            raise ApiError(str(e)) from None

    @r.post('/api/scale/confirm')
    async def scale_confirm(request):
        b = await body(request)
        tok = str(b.get('tok') or '')
        scale_ask_or_404(request, tok)
        try:
            msg = await pilot().scale_confirm(tok, uid_of(request), audit.who_of(request['user']),
                                              {'zone': b.get('zone'), 'idx': b.get('idx'), 'squads': b.get('squads'), 'spec': b.get('spec')})
        except ValueError as e:
            raise ApiError(str(e)) from None
        return J({'ok': not msg.startswith(('Не ', 'Предложение', 'Выбранного', 'Группы')), 'message': msg})

    @r.get('/api/summary')
    async def summary_get(request):
        from . import autopilot as ap
        return J(ap.summary_cfg(store, uid_of(request)))

    @r.post('/api/summary')
    async def summary_save(request):
        from . import autopilot as ap
        b, cur = await body(request), ap.summary_cfg(store, uid_of(request))
        try:
            if 'on' in b:
                cur['on'] = bool(b['on'])
            if 'hour' in b:
                if not isinstance(b['hour'], int) or isinstance(b['hour'], bool) or not 0 <= b['hour'] <= 23:
                    raise ValueError('Час: от 0 до 23')
                cur['hour'] = b['hour']
            if 'tz' in b:
                cur['tz'] = ap.tz_of(b['tz'])
        except ValueError as e:
            raise ApiError(str(e)) from None
        store.set(f'summary:{uid_of(request)}', json.dumps(cur))
        return J(cur)

    @r.post('/api/summary/now')
    async def summary_now(request):
        await pilot().send(uid_of(request), *await pilot().brief(uid_of(request)))
        return J({'ok': True, 'message': 'Сводка отправлена в чат с ботом'})

    # ── пользователи и приглашения (только администратор) ──
    def invite_view(inv: dict) -> dict:
        return {'id': inv['id'], 'note': inv.get('note', ''), 'max_uses': inv.get('max_uses', 1),
                'used': [{'tg_id': u, 'label': user_label(u)} for u in inv.get('used_by', [])],
                'created_at': inv.get('created_at'), 'expires_at': inv.get('expires_at') or 0, 'access_days': inv.get('access_days'),
                'state': access.invite_state(inv),
                'link': f'https://t.me/{bot_username}?start={INVITE_PREFIX}{inv["token"]}' if bot_username else
                        f'/start {INVITE_PREFIX}{inv["token"]}'}

    def billing_state(request) -> dict | None:
        """Подписка для шапки и настроек: у пользователя — своя, у администратора — включён ли платный режим."""
        from . import billing as bm
        if is_admin(request):
            return {'admin': True, **bm.cfg(store)}
        u = store.user(uid_of(request))
        return bm.view(store, u) if u else None

    def user_view(u: dict) -> dict:
        from . import billing as bm
        ps = [p for p in store.profiles() if access.owns(p, u['tg_id'], u.get('username', ''))]
        return {'tg_id': u['tg_id'], 'username': u.get('username', ''), 'first_name': u.get('first_name', ''),
                'billing': bm.view(store, u),
                'label': user_label(u['tg_id']), 'blocked': bool(u.get('blocked')), 'created_at': u.get('created_at'),
                'note': u.get('note', ''),
                'groups': [{'id': p['id'], 'name': p['name'], 'mine': str(p.get('created_by') or '') == str(u['tg_id'])} for p in ps],
                'checkers': sum(1 for c in store.checkers() if str(c.get('created_by') or '') == str(u['tg_id']))}

    @r.get('/api/users')
    async def users_list(_):
        return J({'users': [user_view(u) for u in store.users()],
                  'invites': [invite_view(i) for i in store.invites()]})

    @r.post('/api/invites')
    async def invite_create(request):
        b = await body(request)
        try:
            inv = access.create_invite(uid_of(request), str(b.get('note') or ''), int(b.get('uses') or 1), int(b.get('days') or 0),
                                       int(b['access_days']) if b.get('access_days') else None)
        except (TypeError, ValueError) as e:
            raise ApiError(str(e) or 'неверные значения') from None
        return J(invite_view(inv))

    @r.delete('/api/invites/{iid}')
    async def invite_revoke(request):
        inv = store.invite(int(request.match_info['iid']))
        if not inv:
            raise ApiError('Приглашение не найдено', 404)
        if inv.get('used_by'):  # по нему уже вошли — оставляем в истории, только закрываем
            inv['revoked'] = True
            store.save_invite(inv)
        else:
            store.delete_invite(inv['id'])
        return J({'ok': True})

    def user_or_404(tg) -> dict:
        u = store.user(int(tg)) if str(tg).isdigit() else None
        if not u:
            raise ApiError('Пользователь не найден', 404)
        return u

    @r.post('/api/users/{tg}/block')
    async def user_block(request):
        u = user_or_404(request.match_info['tg'])
        u['blocked'] = bool((await body(request)).get('blocked'))
        store.save_user(u)
        return J(user_view(u))

    @r.delete('/api/users/{tg}')
    async def user_delete(request):
        """Удалить доступ. Группы, которые пользователь создал, остаются — их видит администратор."""
        u = user_or_404(request.match_info['tg'])
        store.delete_user(u['tg_id'])
        for h in hosters.ALL:
            store.set(hosters.share_key(h, u['tg_id']), '')
            store.set(f'{h.KEY}:{u["tg_id"]}', '')  # чужой ключ без хозяина не храним
        WL.off(u['tg_id'])
        return J({'ok': True})

    # ── подписка для mihomo: Xray JSON панели (с нодами за балансировщиками и хостами продавцов) → конфиг mihomo ──
    mh_cache: dict[str, tuple[float, bytes, dict]] = {}

    def mh_links(pid: int) -> list[dict]:
        try:
            return json.loads(store.get(f'mihomo:{pid}') or '[]')
        except ValueError:
            return []

    def mh_url(tok: str, request) -> str:
        return (WL.url if own_site(request) else (public_url or '').rstrip('/')) + f'/mh/{tok}'   # на сайте адрес бота не показываем

    @r.get('/api/profiles/{pid}/mihomo')
    async def mihomo_list(request):
        p = profile_or_404(request.match_info['pid'], request)
        return J({'links': [{'token': x['token'], 'name': x.get('name', ''), 'url': mh_url(x['token'], request),
                             'sub': x['url'][:40] + '…'} for x in mh_links(p['id'])]})

    @r.post('/api/profiles/{pid}/mihomo')
    async def mihomo_add(request):
        """Ссылка подписки для mihomo: по ней бот отдаёт конфиг mihomo, собранный из подписки пользователя панели."""
        from . import checker as ck
        p = profile_or_404(request.match_info['pid'], request)
        b = await body(request)
        try:
            url = ck.check_sub_url(str(b.get('url') or ''))
        except ValueError as e:
            raise ApiError(str(e)) from None
        if not url:
            raise ApiError('Вставьте ссылку подписки пользователя из панели')
        if not public_url:
            raise ApiError('У бота не задан публичный адрес (PUBLIC_URL) — ссылку для mihomo не на чем выдать')
        links = mh_links(p['id'])
        tok = secrets.token_urlsafe(18)
        links.append({'token': tok, 'url': url, 'name': re.sub(r'\s+', ' ', str(b.get('name') or '')).strip()[:40]})
        store.set(f'mihomo:{p["id"]}', json.dumps(links[-50:]))
        store.set(f'mihomotok:{tok}', str(p['id']))
        return J({'token': tok, 'url': mh_url(tok, request)})

    @r.delete('/api/profiles/{pid}/mihomo/{tok}')
    async def mihomo_del(request):
        p = profile_or_404(request.match_info['pid'], request)
        tok = request.match_info['tok']
        store.set(f'mihomo:{p["id"]}', json.dumps([x for x in mh_links(p['id']) if x['token'] != tok]))
        store.set(f'mihomotok:{tok}', '')
        mh_cache.pop(tok, None)
        return J({'ok': True})

    @r.get('/mh/{tok}')
    async def mihomo_sub(request):
        """Публичная ссылка для mihomo-клиента (SSClash, Clash Verge, FlClash). Без входа: знает только тот, кому её дали."""
        from . import mihomo as mh
        from . import upstream as ups
        tok = request.match_info['tok']
        pid = store.get(f'mihomotok:{tok}') or ''
        link = next((x for x in mh_links(int(pid)) if x['token'] == tok), None) if pid.isdigit() else None
        if not link:
            raise web.HTTPNotFound()
        c = mh_cache.get(tok)
        if c and time.time() - c[0] < 60:
            return web.Response(body=c[1], headers=c[2], content_type='text/yaml', charset='utf-8')
        hwid = request.headers.get('x-hwid') or f'bobr-mihomo-{tok[:10]}'

        public_only = svc.tenant_group(store, store.profile(int(pid)), admins)  # ссылку задал пользователь — только наружу

        def get(ua: str) -> tuple[int, bytes, dict]:
            return ups._get(link['url'], {'User-Agent': ua, 'Accept': '*/*', 'x-hwid': hwid}, public_only)
        try:
            (c1, yml, h1), (c2, js, h2) = await asyncio.gather(asyncio.to_thread(get, request.headers.get('User-Agent') or 'mihomo/1.19'),
                                                             asyncio.to_thread(get, ups.UA_DEFAULT))
        except engine.StepError as e:
            return web.Response(status=502, text=f'# панель не отдала подписку: {e}\n')
        if c1 >= 400 and c2 >= 400:
            return web.Response(status=502, text=f'# панель ответила {c1}/{c2}\n')
        # хватает одного ответа: нет YAML (панель не собрала mihomo-подписку) — конфиг строим из Xray JSON, и наоборот
        kind, configs = '', []
        if c2 < 400:
            try:
                kind, configs = ups.parse_body(js)
            except Exception:  # noqa: BLE001
                kind, configs = '', []
        if c1 >= 400:
            yml, h1 = b'', h2
        if c1 >= 400 and kind != 'json':
            return web.Response(status=502, text=f'# панель ответила {c1}/{c2}, серверов для mihomo не нашлось\n')
        text = yml.decode('utf-8', 'replace')
        try:
            import yaml as _yaml
            doc = _yaml.safe_load(text)
        except Exception:  # noqa: BLE001
            doc = None
        if not isinstance(doc, dict) or not ({'proxies', 'proxy-groups', 'rules'} & set(doc)):
            text = ''  # панель отдала не YAML mihomo (нет шаблона Mihomo) — соберём конфиг сами
        from . import monitor as mon
        out, skipped = mh.merge(text, configs if kind == 'json' else [], mon.settings_of(store.profile(int(pid)))['mon_skip'], rt.cfg(store.profile(int(pid))))
        if skipped:
            out = '# не перенесено в mihomo: ' + '; '.join(skipped)[:900] + '\n' + out
        hdrs = {k: v for k, v in h1.items() if k.lower() in ('subscription-userinfo', 'profile-update-interval', 'profile-title')}
        hdrs.setdefault('profile-update-interval', '1')
        body_ = out.encode()
        mh_cache[tok] = (time.time(), body_, hdrs)
        return web.Response(body=body_, headers=hdrs, content_type='text/yaml', charset='utf-8')

    app.add_routes(r)
    return app
