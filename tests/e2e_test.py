"""Сквозной сценарий: настоящий aiogram (Telegram подменён), настоящий bcloud с тестовой Astra,
тестовые Cloudflare и панель на localhost, вместо SSH — имитация установщика с его настоящими вопросами.

Запуск: python tests/e2e_test.py  (нужны: путь к bcloud в BCLOUD_DIR, исходники установщика в NV_SRC)
"""
import asyncio
import datetime
import functools
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix='nvbot-'))
sys.path.insert(0, str(ROOT))
BCLOUD = os.environ.get('BCLOUD_DIR')
NV_SRC = os.environ.get('NV_SRC')
if not BCLOUD or not NV_SRC:
    sys.exit('нужны BCLOUD_DIR (репозиторий bcloud) и NV_SRC (src установщика Nuvrion)')

# ── bcloud в этом же процессе ──
os.environ.update(BOT_TOKEN='123:TEST', ASTRA_API_KEY='k', ADMIN_IDS='1', PUBLIC_URL='https://bc.test',
                  WEBHOOK_SECRET='sec', DATABASE_URL=f'sqlite+aiosqlite:///{TMP}/bc.db', SERVICE_TOKEN='svc-token')
sys.path.insert(1, BCLOUD)
from app import db as BD, services as BS  # noqa: E402
from app.web.server import build_app  # noqa: E402

import httpx  # noqa: E402
from aiogram import Bot, Dispatcher  # noqa: E402
from aiogram.fsm.storage.memory import MemoryStorage  # noqa: E402
from aiogram.types import CallbackQuery, Chat, Message, Update, User  # noqa: E402

from bot import balfix, bcloud as bcmod, engine, handlers  # noqa: E402
from bot.runner import Runner  # noqa: E402
from bot.store import Store  # noqa: E402
from tests import fakes  # noqa: E402

fails = 0


def job_text_of(j):
    from bot.runner import job_text
    return job_text(j)


def ok(cond, label):
    global fails
    print(('PASS ' if cond else 'FAIL ') + label, flush=True)
    if not cond:
        fails += 1


def make_key() -> str:
    """Настоящий по структуре SECRET_KEY: CA, сертификат ноды, ключ, JWT-ключ (проверяется установщиком через openssl)."""
    d = TMP / 'k'
    d.mkdir()
    sh = lambda *a: subprocess.run(a, cwd=d, check=True, capture_output=True)  # noqa: E731
    sh('openssl', 'ecparam', '-name', 'prime256v1', '-genkey', '-noout', '-out', 'ca.key')
    sh('openssl', 'req', '-x509', '-new', '-key', 'ca.key', '-subj', '/CN=ca', '-days', '3', '-out', 'ca.pem')
    sh('openssl', 'ecparam', '-name', 'prime256v1', '-genkey', '-noout', '-out', 'n0.key')
    sh('openssl', 'pkcs8', '-topk8', '-nocrypt', '-in', 'n0.key', '-out', 'n.key')
    sh('openssl', 'req', '-new', '-key', 'n.key', '-subj', '/CN=node', '-out', 'n.csr')
    sh('openssl', 'x509', '-req', '-in', 'n.csr', '-CA', 'ca.pem', '-CAkey', 'ca.key', '-CAcreateserial', '-days', '3', '-out', 'n.pem')
    sh('openssl', 'genrsa', '-out', 'j.key', '2048')
    sh('openssl', 'rsa', '-in', 'j.key', '-pubout', '-out', 'j.pub')
    import base64
    r = lambda f: (d / f).read_text()  # noqa: E731
    return base64.b64encode(json.dumps({'caCertPem': r('ca.pem'), 'nodeCertPem': r('n.pem'), 'nodeKeyPem': r('n.key'),
                                        'jwtPublicKey': r('j.pub')}).encode()).decode()


PRESETS = [{'idx': 0, 'cpu': 1, 'ram': 1, 'disk': 10, 'price_month_rub': {'de': 200, 'nl': 190}},
           {'idx': 1, 'cpu': 2, 'ram': 2, 'disk': 30, 'price_month_rub': {'de': 400, 'nl': 380}}]


CONF = {'cpu': {'min': 1, 'max': 16, 'step': 1}, 'ram': {'min': 1, 'max': 64, 'step': 1}, 'disk': {'min': 20, 'max': 500, 'step': 10}}


class FakeAstra:
    def __init__(s):
        s.n = 500
        s.made = {}
        s.conf = None  # конструктор у провайдера: включается в сценарии

    async def catalog(s):
        return {'locations': [{'code': 'de', 'name': 'Германия', 'available': True},
                              {'code': 'nl', 'name': 'Нидерланды', 'available': True}],
                'presets': PRESETS, 'os': ['ubuntu2204', 'debian12', 'win2022'], **({'configurator': s.conf} if s.conf else {})}

    async def quote(s, *, location, cpu, ram, disk, period='1m'):
        return {'ok': True, 'spec': {'cpu': cpu, 'ram': ram, 'disk': disk, 'port': '1gbps'}, 'price_rub': 60 * cpu + 40 * ram + disk}

    async def balance(s): return {'balance_rub': 9999}

    fail_next = 0

    async def create(s, **kw):
        s.n += 1
        s.made[s.n] = kw
        if s.fail_next:
            s.fail_next -= 1
            kw['fail'] = True
        p = PRESETS[kw['idx']] if kw.get('idx') is not None else kw
        return {'id': s.n, 'spec': {'cpu': p['cpu'], 'ram': p['ram'], 'disk': p['disk'], 'os': kw['os']},
                'charged_rub': 200, 'expires_in_days': 30}

    async def servers(s): return []

    async def delete(s, sid):
        s.made[sid]['deleted'] = True
        return {'ok': True}

    async def server(s, sid):
        if s.made[sid].get('fail'):  # провайдер не выдал сервер
            return {'id': sid, 'status': 'deleted'}
        return {'id': sid, 'status': 'active', 'ip': s.made[sid].get('ip') or f'198.51.100.{sid - 500}', 'root_password': s.made[sid]['password']}

    async def action(s, sid, a, body=None, **kw):  # kw: key (повтор без двойного списания) и прочее, что добавит bcloud
        if a == 'change-ip':
            s.made[sid]['ip'] = f'203.0.113.{sid - 500}'
        if a == 'rename':
            s.made[sid]['renamed'] = body['name']
        if a == 'renew':
            s.made[sid]['renewed'] = s.made[sid].get('renewed', 0) + 1
        return {'ok': True}

    async def close(s): pass


class Stub:
    configured = False
    enabled = False

    async def close(s): pass


async def bc_notify(uid, t): pass


ADMIN = User(id=1, is_bot=False, first_name='Админ')
CHAT = Chat(id=1, type='private')
UPD = [0]


def upd_msg(text, user=ADMIN):
    UPD[0] += 1
    chat = CHAT if user is ADMIN else Chat(id=user.id, type='private')
    return Update(update_id=UPD[0], message=Message(message_id=UPD[0], date=datetime.datetime.now(), chat=chat,
                                                    from_user=user, text=text))


def upd_cb(data, msg_id=1, user=ADMIN):
    UPD[0] += 1
    chat = CHAT if user is ADMIN else Chat(id=user.id, type='private')
    return Update(update_id=UPD[0], callback_query=CallbackQuery(
        id=str(UPD[0]), from_user=user, chat_instance='x', data=data,
        message=Message(message_id=msg_id, date=datetime.datetime.now(), chat=chat, from_user=user, text='…')))


async def main():
    secret = make_key()
    world = fakes.World(secret)
    # в панели уже есть ноды, поставленные вручную тем же установщиком: тег Vision-TLS занят
    world.profiles.append({'uuid': '55555555-5555-5555-5555-555555555555', 'name': 'Manual nodes',
                           'config': {'inbounds': [{'tag': 'Vision-TLS', 'port': 443, 'protocol': 'vless'}],
                                      'outbounds': [{'tag': 'DIRECT', 'protocol': 'freedom'}], 'routing': {'rules': []}},
                           'inbounds': [{'uuid': '66666666-6666-6666-6666-666666666666', 'tag': 'Vision-TLS'}]})
    srv = fakes.make_server(world)
    base = f'http://127.0.0.1:{srv.server_port}'
    engine.Cloudflare.API = base + '/client/v4'
    engine.doh_a = lambda d: [[r['content'] for r in world.records if r['name'] == d and r['type'] == 'A']] * 2
    behaviour = {}
    os.environ['NV_SRC'] = NV_SRC
    engine.Remote = fakes.make_fake_remote(engine, str(ROOT / 'tests' / 'mock_installer.sh'), behaviour)
    fakes_remote = engine.Remote
    from bot import upgrade as upmod
    upmod.hub_tags = lambda *a, **kw: ['2.3.1', '2.2.0', '1.9.9']  # Docker Hub в тесте не трогаем

    # bcloud
    await BD.init_db()
    astra = FakeAstra()
    bctx = BS.Ctx(astra=astra, yk=Stub(), nalog=Stub(), notify=bc_notify, alert_admin=lambda t: bc_notify(0, t))
    bapp = build_app(bctx)
    async with BD.session() as s:
        s.add(BD.User(tg_id=1, username='admin'))
        await s.commit()
        await BD.change_balance(s, 1, 100_000, 'admin_adjust')
    real_client = httpx.AsyncClient
    import types  # подменяем httpx только в клиенте bcloud: GitHub и Gemini ходят в свои тестовые сервера
    bcmod.httpx = types.SimpleNamespace(AsyncClient=lambda **kw: real_client(transport=httpx.ASGITransport(app=bapp), **kw),
                                        HTTPError=httpx.HTTPError)

    # бот
    store = Store(TMP / 'bot.db')
    store.set('bcloud_tg_id', '1')
    sess = fakes.fake_session()
    bot = Bot('42:TEST', session=sess)
    dp = Dispatcher(storage=MemoryStorage())
    from bot.access import Access
    access = Access(store, {1})
    mw = handlers.AdminOnly({1}, access)
    dp.message.outer_middleware(mw)
    dp.callback_query.outer_middleware(mw)
    dp.include_router(handlers.router)
    runner = Runner(store, bot, TMP / 'logs', deploy=functools.partial(engine.deploy, check_tries=1, check_every=0),
                    update_node=functools.partial(engine.update_node, check_tries=1, check_every=0),
                    upgrade_node=functools.partial(upmod.upgrade_node, check_tries=2, check_every=0),
                    poll_every=0.05, edit_every=0)
    dp['store'], dp['runner'], dp['public_url'] = store, runner, 'https://nodes.test'
    dp['access'] = access

    # веб-админка
    from aiohttp.test_utils import TestClient, TestServer
    from bot.web import build_web
    from bot.security import Watch
    watch = Watch(store, bot, {1}, TMP, every=0)
    from bot.monitor import Monitor
    monitor = Monitor(store, runner, bot, {1}, access=access)
    monitor.soon = lambda *a, **kw: None  # в тесте опросы — только вручную
    dp['monitor'] = monitor
    from bot.autopilot import Autopilot
    pilot = Autopilot(store, runner, bot, access, 'https://nodes.test')
    from bot.hostload import HostLoad
    hostl = HostLoad(TMP, store)
    pilot.hostload = hostl
    dp['autopilot'] = pilot
    wapp = build_web(store, runner, '42:TEST', {1}, 'https://nodes.test', 'nodes_bot', security=watch, data_dir=TMP, monitor=monitor,
                     access=access, autopilot=pilot, hostload=hostl)
    web = TestClient(TestServer(wapp))
    await web.start_server()

    def init_data(uid, username=None):
        import hashlib, hmac, time
        from urllib.parse import urlencode
        u = {'id': uid, 'first_name': 'Админ', **({'username': username} if username else {})}
        f = {'auth_date': str(int(time.time())), 'user': json.dumps(u), 'query_id': 'q'}
        chk = '\n'.join(f'{k}={v}' for k, v in sorted(f.items()))
        sec = hmac.new(b'WebAppData', b'42:TEST', hashlib.sha256).digest()
        return urlencode({**f, 'hash': hmac.new(sec, chk.encode(), hashlib.sha256).hexdigest()})
    H = {'X-Init-Data': init_data(1)}

    async def wapi(path, method='GET', body=None, headers=H):
        r = await web.request(method, '/api/' + path, json=body, headers=headers)
        return r.status, await r.json()

    # безопасность веб-админки: заголовки, ограничение запросов без доступа
    rr = await web.get('/admin')
    ok(rr.status == 200 and rr.headers.get('X-Content-Type-Options') == 'nosniff'
       and 'frame-ancestors https://web.telegram.org' in rr.headers.get('Content-Security-Policy', ''), 'заголовки безопасности на странице')
    bad_h = {'X-Init-Data': 'user=%7B%22id%22%3A1%7D&hash=00', 'X-Forwarded-For': '203.0.113.99'}
    codes = [(await web.get('/api/state', headers=bad_h)).status for _ in range(21)]
    ok(codes[:20] == [403] * 20 and codes[20] == 429, f'после 20 запросов без доступа — пауза для IP: {codes[-2:]}')
    st, _ = await wapi('state', headers={**H, 'X-Forwarded-For': '203.0.113.99'})
    ok(st == 200, 'админа с того же IP пауза не задевает')
    ok((await web.get('/api/state', headers={**bad_h, 'X-Forwarded-For': '198.51.100.77'})).status == 403, 'другие IP — как обычно')
    # события сервера: вход по SSH и блокировки fail2ban → сообщения админам
    st, js = await wapi('state')
    ok(js['security'] == {'hardened': None, 'bans_24h': 0, 'logins': []}, 'безопасность: сервер ещё не защищён')
    import time as _t
    (TMP / '.hardened').write_text(json.dumps({'ts': int(_t.time()), 'ssh_port': 22, 'password_login': False}))
    with open(TMP / 'host-events.jsonl', 'w') as f:
        f.write(json.dumps({'type': 'login', 'user': 'root', 'ip': '203.0.113.5', 'ts': _t.time()}) + '\n')
        f.write('мусор\n')
        for i in range(20):
            f.write(json.dumps({'type': 'ban', 'ip': f'192.0.2.{i}', 'jail': 'sshd', 'ts': _t.time()}) + '\n')
    n0 = len(sess.sent)
    await watch.tick()
    msgs = [m.text for name, m in sess.sent[n0:] if name == 'SendMessage']
    ok(len(msgs) == 2 and 'Вход по SSH' in msgs[0] and 'новый IP' in msgs[0] and '203.0.113.5' in msgs[0]
       and 'Подбор паролей' in msgs[1], f'админам: вход с нового IP и подбор паролей: {[m[:40] for m in msgs]}')
    ok((TMP / 'host-events.jsonl').read_text() == '', 'файл событий прочитан и очищен')
    with open(TMP / 'host-events.jsonl', 'w') as f:
        f.write(json.dumps({'type': 'login', 'user': 'root', 'ip': '203.0.113.5', 'ts': _t.time()}) + '\n')
    n0 = len(sess.sent)
    await watch.tick()
    msgs = [m.text for name, m in sess.sent[n0:] if name == 'SendMessage']
    ok(len(msgs) == 1 and 'новый IP' not in msgs[0], 'знакомый IP — без тревоги, повторной сводки об атаке нет')
    st, js = await wapi('state')
    ok(js['security']['hardened']['password_login'] is False and js['security']['bans_24h'] == 20
       and [x['new'] for x in js['security']['logins']] == [False, True], f'в админке: защита, блокировки, входы: {js["security"]}')

    async def say(text):
        n = len(sess.sent)
        await dp.feed_update(bot, upd_msg(text))
        return [m.text for name, m in sess.sent[n:] if name in ('SendMessage', 'EditMessageText')]

    async def tap(data):
        n = len(sess.sent)
        await dp.feed_update(bot, upd_cb(data))
        return [m.text for name, m in sess.sent[n:] if name in ('SendMessage', 'EditMessageText')]

    def last(out):
        return out[-1] if out else ''

    def buttons():
        for name, m in reversed(sess.sent):
            if name in ('SendMessage', 'EditMessageText'):
                return str(m.reply_markup)
        return ''

    # ── доступ
    n = len(sess.sent)
    UPD[0] += 1
    stranger = Update(update_id=UPD[0], message=Message(message_id=999, date=datetime.datetime.now(),
                      chat=Chat(id=7, type='private'), from_user=User(id=7, is_bot=False, first_name='X'), text='/start'))
    await dp.feed_update(bot, stranger)
    ok(any('по приглашениям' in m.text for _, m in sess.sent[n:]), 'чужой пользователь без приглашения не пускается в чат')
    ok((await wapi('state', headers={}))[0] == 403, 'админка без подписи Telegram — 403')
    ok((await wapi('state', headers={'X-Init-Data': init_data(7)}))[0] == 403, 'админка для не-админа — 403')
    bad = init_data(1)
    bad = bad[:-1] + ('0' if bad[-1] != '0' else '1')
    ok((await wapi('state', headers={'X-Init-Data': bad}))[0] == 403, 'подделанная подпись — 403')
    page = await web.get('/admin')
    ok(page.status == 200 and 'BobrNet' in await page.text(), 'страница админки отдаётся')
    ok((await web.get('/static/app.css')).status == 200 and (await web.get('/static/ui.css')).status == 404
       and (await web.get('/static/../main.py')).status == 404, 'статика только своя')
    ok((await web.get('/static/fx.js')).status == 200, 'модуль оформления отдаётся')
    st, js = await wapi('state')
    ok(js['theme'] == {'bg': 'none', 'effect': 'none', 'image': '', 'glass': 0, 'hero': 'auto', 'ui': 'signal', 'mode': None}, 'оформление по умолчанию: без фона, без эффектов, поля непрозрачные, картинка по сезону, классический интерфейс, тема — как на устройстве')
    ok((await wapi('theme', 'POST', {'ui': 'beta'}))[0] == 400 and (await wapi('theme', 'POST', {'ui': 'new'}))[0] == 400, 'вид один — «Сигнал»')
    app = await web.get('/app')
    ok(app.status == 200 and 'app-core.js' in await app.text(), 'страница нового интерфейса отдаётся')
    ok(all([(await web.get(f'/static/{f}')).status == 200 for f in ('app.css', 'app-core.js', 'app-more.js', 'app-extra.js', 'app-group.js', 'app-admin.js', 'app-relay.js', 'app-tools.js', 'app-buy.js', 'app-map.js', 'app-diag.js', 'app-stats.js', 'app-agent.js', 'app-signal.js', 'app-signal.css', 'golos.woff2', 'unbounded.woff2', 'app.js')]), 'файлы нового интерфейса отдаются')
    ok((await wapi('theme', 'POST', {'hero': 'x'}))[0] == 400 and (await wapi('theme', 'POST', {'hero': 'winter-night'}))[1]['hero'] == 'winter-night'
       and (await wapi('theme', 'POST', {'hero': 'auto'}))[1]['hero'] == 'auto', 'картинка на главной: своя из восьми или по сезону')
    rh = await web.get('/static/hero-summer-day.webp')
    ok(rh.status == 200 and rh.headers['Content-Type'] == 'image/webp', 'картинки главной отдаются')
    ok((await wapi('theme', 'POST', {'glass': 95}))[0] == 400 and (await wapi('theme', 'POST', {'glass': 35}))[1]['glass'] == 35, 'прозрачность полей: 0–80%')
    ok((await wapi('theme', 'POST', {'effect': 'rm -rf'}))[0] == 400 and (await wapi('theme', 'POST', {'bg': 'image'}))[0] == 400, 'чужой эффект и фон без картинки отклонены')
    st, js = await wapi('theme', 'POST', {'bg': 'night', 'effect': 'snow'})
    ok(st == 200 and js['bg'] == 'night' and js['effect'] == 'snow', 'фон и эффект сохраняются')
    r = await web.put('/api/theme/background', data=b'not an image', headers=H)
    ok(r.status == 400 and 'JPG, PNG' in (await r.json())['detail'], 'не картинка отклонена')
    png = b'\x89PNG\r\n\x1a\n' + b'\0' * 64
    r = await web.put('/api/theme/background', data=png, headers={**H, 'Content-Type': 'image/png'})
    js = await r.json()
    ok(r.status == 200 and js['bg'] == 'image' and js['image'].startswith('/media/bg/bg-1-'), 'своя картинка загружается и становится фоном')
    bg_url = js['image']
    rb = await web.get(bg_url)
    ok(rb.status == 200 and rb.headers['Content-Type'] == 'image/png' and await rb.read() == png, 'картинка фона отдаётся')
    ok((await web.get('/media/bg/../bot.db')).status == 404 and (await web.get('/media/bg/bg-1-x.png')).status == 404, 'отдаются только картинки фона')
    st, js = await wapi('theme/background', 'DELETE')
    ok(js['bg'] == 'none' and not js['image'] and (await web.get(bg_url)).status == 404, 'картинка удаляется, фон сбрасывается')
    await wapi('theme', 'POST', {'effect': 'auto'})

    # ── наборы эмодзи
    st, js = await wapi('emoji')
    ok(st == 200 and [(x['id'], x['ready'], x['total']) for x in js['packs']] == [('net', 0, 144), ('go', 0, 48), ('budni', 0, 36)] and 'items' not in js['packs'][0], 'наборы эмодзи видны, каталог сразу не отдаётся')
    st, js = await wapi('emoji/go')
    ok(st == 200 and len(js['items']) == 48 and (await wapi('emoji/нет'))[0] == 404, 'каталог набора')
    f = js['items'][0]['file']
    rb = await web.get(f'/media/emoji/go/{f}?png&dl')
    ok(rb.headers['Content-Type'] == 'image/png' and (await rb.read())[:4] == b'\x89PNG' and 'attachment' in rb.headers['Content-Disposition'], 'картинка скачивается')
    ok((await web.get(f'/media/emoji/net/{f}')).status == 404 and (await web.get('/media/emoji/go/set.json')).status == 404, 'чужой файл из набора не отдаётся')
    ok((await wapi('emoji/go', 'POST', {'do': 'export'}))[0] == 400, 'без загруженного набора выгружать нечего')

    out = await say('/start')
    ok('Чтобы начать' in last(out) and 'web_app' in buttons() and 'nodes.test/app' in buttons(), 'чат: меню с кнопкой панели, что настроить')
    out = await tap('m:deploy')
    ok('Сначала в панели управления' in last(out), 'развёртывание из чата недоступно, пока не настроено')

    # ── настройки через админку
    st, js = await wapi('state')
    ok(st == 200 and 'подключите Bobr Cloud' in js['issues'] and js['settings']['bcloud_tg_id']['value'] == '1', 'состояние: что не настроено')
    st, js = await wapi('settings', 'POST', {'values': {'bcloud_url': 'не адрес'}})
    ok(st == 400 and 'нужен адрес' in js['detail'], 'неверный адрес bcloud отклонён')
    st, js = await wapi('settings', 'POST', {'values': {'bcloud_url': 'http://bc.test', 'bcloud_token': 'svc-token', 'cf_token': 'cf-token-123456'}})
    ok(st == 200 and js['settings']['bcloud_token']['hint'] == '••••oken' and js['settings']['bcloud_token']['value'] == '', 'токены сохранены и не отдаются обратно')
    await wapi('settings', 'POST', {'values': {'bcloud_token': '', 'parallel': '2'}})
    ok(store.get('bcloud_token') == 'svc-token' and store.get('parallel') == '2', 'пустой секрет — оставить текущий')
    st, js = await wapi('check/bcloud', 'POST')
    ok(js['ok'] and '1 000 ₽' in js['message'], 'проверка bcloud: баланс')
    st, js = await wapi('check/cloudflare', 'POST')
    ok(js['ok'], 'проверка Cloudflare')

    # ── профиль через админку
    prof_in = {'name': 'Основная', 'panel_url': f'{base}/', 'panel_token': 'panel-token-123456',
               'panel_cookie': 'https://panel.example.com/auth/login?secretcookie=abc', 'outgoing_ips': '203.0.113.10, 203.0.113.11',
               'node_port': '', 'email': 'ops@example.com', 'base_domain': 'vpn.example.com', 'name_pattern': '{cc}{n}',
               'squads': '11111111-1111-1111-1111-111111111111', 'cf_token': '', 'traffic_control': True}
    st, js = await wapi('profiles', 'POST', prof_in)
    ok(st == 400 and 'vpn' in js['detail'], 'домен с «vpn» для автоимён запрещён')
    # панель за cookie-защитой, которая без cookie отдаёт HTML-заглушку или редирект
    for mode, word in (('html', 'Welcome to nginx'), ('redirect', 'перенаправление')):
        world.decoy = mode
        st, js = await wapi('profiles', 'POST', {**prof_in, 'base_domain': 'example.com', 'panel_cookie': ''})
        ok(st == 200 and not js['check']['ok'] and word in js['check']['message'] and 'Cookie-защита' in js['check']['message'],
           f'панель без cookie ({mode}) — понятная подсказка: {js.get("check", js)}')
        await wapi(f'profiles/{js["id"]}', 'DELETE')
    world.decoy = 'html'
    st, js = await wapi('profiles', 'POST', {**prof_in, 'base_domain': 'example.com',
                                             'panel_url': f'{base}/auth/login?secretcookie=abc', 'panel_cookie': ''})
    ok(st == 200 and js['check']['ok'] and store.profile(js['id'])['panel_url'] == base
       and store.profile(js['id'])['panel_cookie'] == 'secretcookie=abc', 'ссылка входа в поле адреса: адрес и cookie разобраны')
    await wapi(f'profiles/{js["id"]}', 'DELETE')
    st, js = await wapi('profiles', 'POST', {**prof_in, 'base_domain': 'example.com'})
    ok(st == 200 and js['check']['ok'], f'профиль создан, панель отвечает через cookie: {js}')
    pid = js['id']
    p = store.profile(pid)
    ok(p['panel_cookie'] == 'secretcookie=abc' and p['outgoing_ips'] == '203.0.113.10 203.0.113.11' and p['node_port'] == 2222,
       'cookie из ссылки входа, IP нормализованы, порт по умолчанию')
    st, js = await wapi(f'profiles/{pid}')
    ok(js['panel_token'] == '' and js['hints']['panel_token'] == '••••3456', 'токен панели не отдаётся в админку')
    st, js = await wapi(f'profiles/{pid}', 'PUT', {**prof_in, 'base_domain': 'example.com', 'panel_token': '', 'traffic_control': False})
    ok(st == 200 and store.profile(pid)['panel_token'] == 'panel-token-123456' and store.profile(pid)['traffic_control'] is False,
       'правка профиля: токен сохранён, Traffic Control выключен')
    await wapi(f'profiles/{pid}', 'PUT', {'traffic_control': True})
    st, js = await wapi('state')
    ok(js['issues'] == [], 'всё настроено')

    # занятый номер: de1 уже есть в DNS → автоимена начнутся с de2
    world.records.append({'id': 'x', 'type': 'A', 'name': 'de1.example.com', 'content': '192.0.2.1'})

    # ── развёртывание из админки: 2 ноды в Германии, автоимена
    st, cat = await wapi(f'catalog?pid={pid}')
    ok(st == 200 and cat['os_label'] and cat['balance_kop'] == 100_000 and cat['locations'][0]['offers'], 'каталог bcloud в админке')
    st, js = await wapi('domains/auto', 'POST', {'pid': pid, 'location': 'de', 'count': 2})
    ok(js['domains'] == ['de2.example.com', 'de3.example.com'], f'автоимена пропускают занятый de1: {js}')
    st, bad = await wapi('deploy', 'POST', {'pid': pid, 'location': 'de', 'idx': 0, 'period': '1m', 'domains': ['x.other.org']})
    ok(st == 400 and 'зона' in bad['detail'], 'деплой с чужим доменом отклонён')
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'location': 'de', 'idx': 0, 'period': '1m', 'domains': js['domains']})
    ok(st == 200 and len(js['ids']) == 2, 'задачи созданы из админки')
    await runner.wait_all()
    jobs = sorted(store.jobs(10), key=lambda j: j['id'])
    ok(len(jobs) == 2 and all(j['status'] == 'done' for j in jobs), f'обе ноды развёрнуты: {[(j["status"], j["error"]) for j in jobs]}')
    ok(all(j['chat_id'] == 1 and j['msg_id'] for j in jobs), 'ход задач из админки приходит в чат админа')
    ok({r['name'] for r in world.records if r['type'] == 'A' and r['content'].startswith('198.51')} == {'de2.example.com', 'de3.example.com'}
       and all(not r['proxied'] for r in world.records if r['name'] != 'de1.example.com'), 'A-записи созданы, без проксирования')
    ok({n['address'] for n in world.nodes} == {'de2.example.com', 'de3.example.com'}, 'ноды в панели — по домену, не по IP')
    ok({n['name'] for n in world.nodes} == {'de2', 'de3'} and all(n['countryCode'] == 'DE' for n in world.nodes),
       'ноды в панели: имена и страна')
    ok(len(world.hosts) == 2 and {h['address'] for h in world.hosts} == {'de2.example.com', 'de3.example.com'}, 'хосты созданы')
    nv = [x for x in world.profiles if x['name'] == 'NV Vision']
    ok(len(nv) == 1 and [i['tag'] for i in nv[0]['inbounds']] == ['Vision-NV'], 'один общий профиль «NV Vision» с тегом Vision-NV (Vision-TLS занят)')
    certs = nv[0]['config']['inbounds'][0]['streamSettings']['tlsSettings']['certificates'][0]
    ok(certs['certificateFile'] == '/etc/letsencrypt/nv-node/fullchain.pem' and 'de2' not in json.dumps(nv[0]['config']),
       'в общем профиле путь к сертификату через ссылку, без домена ноды')
    ok(world.squads['11111111-1111-1111-1111-111111111111']['inbounds'] == [{'uuid': nv[0]['inbounds'][0]['uuid']}],
       'общий inbound добавлен в сквад один раз')
    async with BD.session() as s_:
        bnames = sorted([(await s_.get(BD.Server, j['data']['server_id'])).name for j in jobs])
    ok(bnames == ['de2', 'de3'] and not any(m.get('renamed') for m in astra.made.values())
       and all(m['name'].startswith('🇩🇪 ') for m in astra.made.values()),
       f'в Bobr Cloud — имена нод, у провайдера — флаг и кто купил: {bnames}, {[m["name"] for m in astra.made.values()]}')
    ok(all(m['os'] == 'debian12' for m in astra.made.values()), 'выбрана Debian 12 (Ubuntu 24.04 в каталоге нет)')
    card = sess.messages[jobs[0]['msg_id']]
    ok('Все этапы пройдены' in card and 'Root-пароль' in card, 'карточка задачи в чате: итог и пароль')
    st, jv = await wapi(f'jobs/{jobs[0]["id"]}')
    ok(st == 200 and jv['status'] == 'done' and jv['password'] and 'ответ: Домен ноды' in jv['log'] and secret[:30] not in jv['log']
       and jv['password'] not in jv['log'], 'задача в админке: журнал без SECRET_KEY и пароля')
    st, jl = await wapi('jobs')
    ok(len(jl['jobs']) == 2, 'список задач в админке')
    async with BD.session() as s:
        bal = (await s.get(BD.User, 1)).balance_kop
    ok(bal < 100_000, 'покупки списаны с баланса в bcloud')

    # ── группа клиента: покупки от его имени и с его баланса
    st, js = await wapi('profiles', 'POST', {**prof_in, 'name': 'Клиент Вася', 'base_domain': 'example.com', 'owner': '@nobody_here'})
    ok(st == 400 and 'Клиент Bobr Cloud' in js['detail'], 'неизвестный клиент bcloud — понятная ошибка')
    async with BD.session() as s_:
        s_.add(BD.User(tg_id=77, username='Vasya_Client', first_name='Вася'))
        await s_.commit()
        await BD.change_balance(s_, 77, 30_000, 'admin_adjust')
    st, js = await wapi('profiles', 'POST', {**prof_in, 'name': 'Клиент Вася', 'base_domain': 'example.com', 'owner': 'vasya_client',
                                             'cf_token': 'cf-token-123456'})
    ok(st == 200, f'группа клиента создана по @username: {js}')
    gid = js['id']
    g = store.profile(gid)
    ok(g['owner_tg_id'] == '77' and g['owner_label'] == '@Vasya_Client', 'клиент найден в bcloud, запомнены ID и подпись')
    st, js = await wapi('state')
    gs = {x['id']: x for x in js['profiles']}
    ok(gs[pid]['servers'] == 2 and gs[gid]['servers'] == 0 and gs[gid]['owner_label'] == '@Vasya_Client', 'группы: серверов по группам и клиент')
    st, cat2 = await wapi(f'catalog?pid={gid}')
    ok(cat2['buyer'] == '@Vasya_Client' and cat2['balance_kop'] == 30_000, 'каталог группы: платит клиент, его баланс')
    st, dj = await wapi('domains/auto', 'POST', {'pid': gid, 'location': 'nl', 'count': 1})
    st, js = await wapi('deploy', 'POST', {'pid': gid, 'location': 'nl', 'idx': 1, 'period': '1m', 'domains': dj['domains']})
    ok(st == 400 and 'Не хватает денег' in js['detail'] and '@Vasya_Client' in js['detail'], 'не хватает денег клиента — понятная ошибка')
    st, js = await wapi('deploy', 'POST', {'pid': gid, 'location': 'nl', 'idx': 0, 'period': '1m', 'domains': dj['domains']})
    ok(st == 200, 'деплой в группу клиента')
    await runner.wait_all()
    cj = store.job(js['ids'][0])
    ok(cj['status'] == 'done' and cj['data']['buyer'] == 77, f'нода клиента развёрнута: {cj["error"]}')
    async with BD.session() as s_:
        csrv = await s_.get(BD.Server, cj['data']['server_id'])
        cbal = (await s_.get(BD.User, 77)).balance_kop
    ok(csrv.tg_id == 77 and cbal < 30_000, 'сервер в аккаунте клиента в bcloud, оплачен с его баланса')
    st, js = await wapi(f'jobs?pid={gid}')
    ok([x['id'] for x in js['jobs']] == [cj['id']], 'серверы группы отдельно от других групп')

    # ── приглашения: Вася входит по ссылке, видит только свою группу и покупает только со своего баланса
    VASYA = User(id=77, is_bot=False, first_name='Вася', username='Vasya_Client')
    HV = {'X-Init-Data': init_data(77, 'Vasya_Client')}

    async def vwapi(path, method='GET', body=None):
        return await wapi(path, method, body, headers=HV)

    def sent_to(n, chat):
        return [m.text for name, m in sess.sent[n:] if name in ('SendMessage', 'EditMessageText') and m.chat_id == chat]

    ok((await vwapi('state'))[0] == 403, 'до приглашения Вася — чужой')
    st, inv = await wapi('invites', 'POST', {'note': 'Вася', 'uses': 1, 'days': 7})
    ok(st == 200 and inv['link'].startswith('https://t.me/nodes_bot?start=inv_') and inv['state'] == 'active', f'приглашение: {inv}')
    token = inv['link'].split('start=')[1]
    n = len(sess.sent)
    await dp.feed_update(bot, upd_msg('/start ' + token, VASYA))
    ok(any('Доступ открыт' in t for t in sent_to(n, 77)) and any('По приглашению' in t for t in sent_to(n, 1)),
       f'Вася вошёл по ссылке, администратору сообщили: {[m.text[:40] for _, m in sess.sent[n:] if hasattr(m, "text")]}')
    ok(any('Групп — <b>1</b>' in t for t in sent_to(n, 77)), 'в меню Васи сразу его группа (завёл администратор)')

    # ── оформление для всех: задаёт администратор, личный выбор пользователя после этого снова возможен
    ok((await vwapi('theme', 'POST', {'mode': 'dark'}))[1]['mode'] == 'dark', 'тема — своя у каждого')
    ok((await vwapi('theme', 'POST', {'mode': 'light', 'scope': 'all'}))[0] == 403, 'тему для всех пользователь не меняет')
    st, js = await wapi('theme', 'POST', {'mode': 'light', 'scope': 'all'})
    ok(st == 200 and js['global']['mode'] == 'light', 'администратор задал тему и интерфейс для всех')
    vt = (await vwapi('state'))[1]['theme']
    ok(vt['mode'] == 'light' and (await vwapi('state'))[1].get('theme_global') is None,
       'у пользователя сразу общая тема; общих настроек он не видит')
    ok((await vwapi('theme', 'POST', {'mode': 'dark'}))[1]['mode'] == 'dark' and (await wapi('state'))[1]['theme_global']['mode'] == 'light',
       'после общей темы пользователь может снова выбрать свою')
    await wapi('theme', 'POST', {'mode': 'auto', 'scope': 'all'})
    n = len(sess.sent)
    await dp.feed_update(bot, upd_msg('/start ' + token, User(id=78, is_bot=False, first_name='Петя')))
    ok(any('уже использовано' in t for t in sent_to(n, 78)) and store.user(78) is None, 'одноразовое приглашение второй раз не работает')
    st, js = await wapi('users')
    ok(st == 200 and [u['tg_id'] for u in js['users']] == [77] and [g['id'] for g in js['users'][0]['groups']] == [gid]
       and js['invites'][0]['state'] == 'used', f'администратор видит Васю и его группу: {js}')
    st, js = await vwapi('state')
    ok(st == 200 and js['role'] == 'member' and [p['id'] for p in js['profiles']] == [gid] and js['profiles'][0]['kind'] == 'shared'
       and js['settings'] == {} and js['security'] is None, f'Вася видит только свою группу, без настроек бота: {js.get("profiles")}')
    ok((await vwapi(f'profiles/{pid}'))[0] == 404 and (await vwapi(f'catalog?pid={pid}'))[0] == 404
       and (await vwapi('deploy', 'POST', {'pid': pid, 'location': 'nl', 'idx': 0, 'period': '1m', 'domains': ['x1.example.com']}))[0] == 404,
       'чужая группа для пользователя — как несуществующая')
    st, js = await vwapi('jobs')
    aj = next(j for j in store.jobs(200) if j['profile_id'] == pid)
    ok({x['profile_id'] for x in js['jobs']} == {gid} and (await vwapi(f'jobs/{aj["id"]}'))[0] == 404
       and (await vwapi(f'jobs/{aj["id"]}/hide', 'POST'))[0] == 404, 'задачи — только своей группы')
    st, js = await vwapi('theme', 'POST', {'effect': 'snow', 'glass': 20})
    ok(st == 200 and js['effect'] == 'snow' and (await vwapi('state'))[1]['theme']['effect'] == 'snow'
       and (await wapi('state'))[1]['theme']['effect'] != 'snow', 'оформление у пользователя своё, у администратора не меняется')
    for path, method in (('settings', 'POST'), ('check/bcloud', 'POST'), ('check/cloudflare', 'POST'),
                         ('scripts', 'POST'), ('invites', 'POST'), ('users', 'GET'), ('agent', 'GET')):
        ok((await vwapi(path, method, {}))[0] == 403, f'только администратору: {method} {path}')
    st, js = await vwapi('scripts')
    ok(st == 200 and all(x['status'] == 'approved' for x in js['scripts']), 'пользователю — только утверждённые скрипты')
    st, pv = await vwapi(f'profiles/{gid}')
    ok(pv['locked'] == ['owner', 'cf_token'] and pv['can_delete'] is False and pv['shared_cf'] is False, f'в группе администратора клиент и Cloudflare заперты: {pv.get("locked")}')
    st, js = await vwapi(f'profiles/{gid}', 'PUT', {'name': 'Клиент Вася', 'owner': '1', 'cf_token': 'cf-other-999999'})
    g2 = store.profile(gid)
    ok(st == 200 and g2['owner_tg_id'] == '77' and g2['cf_token'] == 'cf-token-123456', 'сменить клиента bcloud и Cloudflare чужой группы нельзя')
    ok((await vwapi(f'profiles/{gid}', 'DELETE'))[0] == 400, 'группу, заведённую администратором, пользователь не удаляет')
    st, cv = await vwapi(f'catalog?pid={gid}')
    ok(st == 200 and cv['buyer'] == '@Vasya_Client', 'покупки в группе Васи — с его баланса')
    # своя группа пользователя: клиент bcloud — всегда он сам, Cloudflare — только свой
    own_in = {**prof_in, 'name': 'Своя', 'base_domain': 'example.com', 'owner': '1'}
    st, js = await vwapi('profiles', 'POST', {**own_in, 'cf_token': 'cf-token-123456'})
    ok(st == 400 and 'внутреннюю сеть' in js['detail'], 'адрес панели внутри сети бота пользователь указать не может')
    from bot import services as svc_mod
    svc_mod.internal_host = lambda url: False  # дальше — поддельная панель сценария на 127.0.0.1
    st, js = await vwapi('profiles', 'POST', {**own_in, 'cf_token': ''})
    ok(st == 400 and 'Cloudflare' in js['detail'], 'своя группа пользователя — только со своим токеном Cloudflare')
    st, js = await vwapi('profiles', 'POST', {**own_in, 'cf_token': 'cf-token-123456'})
    mid = js.get('id')
    mg = store.profile(mid) if mid else {}
    ok(st == 200 and mg.get('created_by') == 77 and mg.get('owner_tg_id') == '77', f'клиент bcloud своей группы — сам пользователь: {js}')
    from bot.runner import buyer_of, cf_token_of
    ok(cf_token_of(store, {'created_by': 77}) == '' and cf_token_of(store, {}) == store.get('cf_token')
       and buyer_of(store, {'created_by': 77}) == 77, 'общий Cloudflare и баланс администратора группам пользователей не достаются')
    ok(store.get('ssh_pubkey') in ('', '-') or store.get('ssh_pubkey') not in runner.pubkeys(mg), 'личный ключ администратора не кладётся на серверы пользователя')
    st, js = await wapi('state')
    ok({p['id']: p['kind'] for p in js['profiles']}.get(mid) == 'user', 'администратор видит группу пользователя с пометкой')
    st, js = await vwapi(f'profiles/{mid}', 'DELETE')
    ok(st == 200 and store.profile(mid) is None, 'свою группу пользователь удаляет')
    # чат: чужая группа и чужие задачи недоступны
    n = len(sess.sent)
    await dp.feed_update(bot, upd_cb(f'd:p:{pid}', user=VASYA))
    ok(any(name == 'AnswerCallbackQuery' and m.text == 'Группа не найдена' for name, m in sess.sent[n:]), 'чужая группа в мастере чата — нет')
    n = len(sess.sent)
    await dp.feed_update(bot, upd_cb(f'j:{aj["id"]}', user=VASYA))
    ok(any(name == 'AnswerCallbackQuery' and m.text == 'Задача не найдена' for name, m in sess.sent[n:]), 'чужая задача в чате — нет')
    # закрыть доступ и открыть снова
    st, js = await wapi('users/77/block', 'POST', {'blocked': True})
    ok(st == 200 and js['blocked'] and (await vwapi('state'))[0] == 403, 'закрытый пользователь — 403')
    await wapi('users/77/block', 'POST', {'blocked': False})
    ok((await vwapi('state'))[0] == 200, 'доступ открыт снова')

    # ── балансировщик: 2 ноды в Польше, шаблон копируется с базового (конфиг пользователя), хост-балансировщик один
    base_tpl = json.load(open(os.path.join(os.path.dirname(__file__), 'balancer_base.json')))
    world.templates.append({'uuid': '33333333-3333-3333-3333-333333333333', 'name': 'Balancer_pl', 'templateType': 'XRAY_JSON',
                            'templateJson': base_tpl, 'tags': []})
    world.templates.append({'uuid': '44444444-4444-4444-4444-444444444444', 'name': 'Default', 'templateType': 'XRAY_JSON',
                            'templateJson': {'outbounds': []}, 'tags': []})
    st, meta = await wapi(f'profiles/{pid}/panel?fresh=1')
    ok(st == 200 and {q['name'] for q in meta['squads']} == {'Default', 'Premium'}
       and meta['default_squads'] == ['11111111-1111-1111-1111-111111111111']
       and [t['balancer_tag'] for t in meta['templates']] == ['PL', None], f'панель: сквады и шаблоны с тегом балансировщика: {meta}')
    st, js = await wapi(f'profiles/{pid}/check', 'POST')
    ok(js['ok'], 'статус связи с панелью группы')
    async with BD.session() as s_:
        await BD.change_balance(s_, 1, 100_000, 'admin_adjust')
    st, dj = await wapi('domains/auto', 'POST', {'pid': pid, 'location': 'de', 'count': 2})
    hosts_before = len(world.hosts)
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'location': 'de', 'idx': 0, 'period': '1m', 'domains': dj['domains'],
                                           'squads': ['22222222-2222-2222-2222-222222222222'], 'remark': '{flag} Германия {n}',
                                           'host_mode': 'balancer', 'balancer_tag': 'de', 'tags': 'normal',
                                           'balancer_remark': '{flag} {country}', 'balancer_template': '33333333-3333-3333-3333-333333333333'})
    ok(st == 200, f'деплой с балансировщиком: {js}')
    await runner.wait_all()
    bj = [store.job(i) for i in js['ids']]
    ok(all(j['status'] == 'done' for j in bj), f'ноды за балансировщиком развёрнуты: {[j["error"] for j in bj]}')
    new_hosts = world.hosts[hosts_before:]
    node_hosts = [h for h in new_hosts if not h.get('xrayJsonTemplateUuid')]
    bal_hosts = [h for h in new_hosts if h.get('xrayJsonTemplateUuid')]
    ok(len(node_hosts) == 2 and all(h['isHidden'] and h['tags'] == ['DE', 'NORMAL'] for h in node_hosts),
       f'хосты нод скрытые, с тегами DE и NORMAL: {[(h["isHidden"], h["tags"]) for h in node_hosts]}')
    was = [h for h in world.hosts[:hosts_before] if h['address'].startswith('de') and 'DE' in (h.get('tags') or [])]
    ok(len(was) == 2 and all(h['isHidden'] for h in was) and sorted(h['remark'] for h in was + node_hosts) == [f'🇩🇪 Германия {i}' for i in (1, 2, 3, 4)],
       f'стоявшие раньше ноды страны — в том же балансировщике, номера подряд: {[(h["remark"], h.get("isHidden")) for h in was + node_hosts]}')
    detpl = next((t for t in world.templates if t['name'] == 'Balancer_de'), None)
    ok(detpl and detpl['templateJson']['remnawave']['injectHosts'][0]['selector']['pattern'] == '^DE$'
       and detpl['templateJson']['routing']['balancers'][0]['selector'] == ['de']
       and detpl['templateJson']['burstObservatory']['subjectSelector'] == ['de']
       and detpl['templateJson']['routing']['rules'][-1].get('balancerTag') == base_tpl['routing']['balancers'][0]['tag'], 'шаблон Balancer_de — копия базового с тегом DE')
    ok(not balfix.route_problems(detpl['templateJson']), f'маршруты образца в копии исправлены: {balfix.route_problems(detpl["templateJson"])}')
    ok(base_tpl == world.templates[0]['templateJson'], 'исходный шаблон не изменён')
    ok(len(bal_hosts) == 1 and bal_hosts[0]['xrayJsonTemplateUuid'] == detpl['uuid'] and not bal_hosts[0]['isHidden']
       and bal_hosts[0]['remark'] == '🇩🇪 Германия', f'один видимый хост-балансировщик: {[(h["remark"]) for h in bal_hosts]}')
    prem = world.squads['22222222-2222-2222-2222-222222222222']['inbounds']
    ok(len(prem) == 1 and len([x for x in world.profiles if x['name'].startswith('NV')]) == 1, 'общий inbound в выбранном скваде, новых профилей нет')
    # ещё одна нода в DE: шаблон и балансировщик переиспользуются
    st, dj = await wapi('domains/auto', 'POST', {'pid': pid, 'location': 'de', 'count': 1})
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'location': 'de', 'idx': 0, 'period': '1m', 'domains': dj['domains'],
                                           'host_mode': 'balancer', 'balancer_tag': 'DE'})
    await runner.wait_all()
    ok(store.job(js['ids'][0])['status'] == 'done' and sum(1 for t in world.templates if t['name'] == 'Balancer_de') == 1
       and sum(1 for h in world.hosts if h.get('xrayJsonTemplateUuid') == detpl['uuid']) == 1,
       'третья нода: шаблон и хост-балансировщик не дублируются')
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'location': 'de', 'idx': 0, 'period': '1m', 'domains': ['zz9.example.com'],
                                           'host_mode': 'balancer', 'balancer_tag': 'de-1'})
    ok(st == 400 and 'тег' in js['detail'], 'неверный тег балансировщика отклонён')

    # ── несколько локаций сразу: общий балансировщик NORMAL, домены из списка зон Cloudflare
    world.zones['example.net'] = 'z2'
    st, zs = await wapi(f'profiles/{pid}/zones')
    ok(zs['zones'][0] == 'example.com' and 'example.net' in zs['zones'] and zs['default'] == 'example.com' and not zs['error'],
       f'зоны Cloudflare для выбора: {zs}')
    st, d1 = await wapi('domains/auto', 'POST', {'pid': pid, 'location': 'de', 'count': 2, 'base': 'example.net'})
    st, d2 = await wapi('domains/auto', 'POST', {'pid': pid, 'location': 'nl', 'count': 1, 'base': 'example.net', 'exclude': d1['domains']})
    ok(d1['domains'] == ['de1.example.net', 'de2.example.net'] and d2['domains'] == ['nl1.example.net'], 'имена на выбранном домене')
    async with BD.session() as s_:
        await BD.change_balance(s_, 1, 100_000, 'admin_adjust')
    hb, tb = len(world.hosts), len(world.templates)
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'period': '1m', 'host_mode': 'normal', 'tags': 'NORMAL', 'remark': '{flag} {country} {n}',
                                           'items': [{'location': 'de', 'idx': 0, 'domains': d1['domains']},
                                                     {'location': 'nl', 'idx': 1, 'domains': d2['domains']}]})
    ok(st == 200 and len(js['ids']) == 3, f'деплой в две локации разом: {js}')
    await runner.wait_all()
    mj = [store.job(i) for i in js['ids']]
    ok(all(j['status'] == 'done' for j in mj) and sorted(j['data']['location'] for j in mj) == ['de', 'de', 'nl']
       and [j['data']['idx'] for j in mj if j['data']['location'] == 'nl'] == [1], f'все ноды готовы, у каждой своя локация и тариф: {[j["error"] for j in mj]}')
    nh = world.hosts[hb:]
    ok(len(nh) == 3 and all(not h['isHidden'] and h['tags'] == ['NORMAL'] and not h.get('xrayJsonTemplateUuid') for h in nh)
       and len(world.templates) == tb, 'режим NORMAL: хосты видимые с тегом NORMAL, шаблоны и балансировщики не создаются')
    ok({h['remark'] for h in nh} == {'🇩🇪 Германия 1', '🇩🇪 Германия 2', '🇳🇱 Нидерланды 1'}, f'названия хостов: {[h["remark"] for h in nh]}')
    # порядок хостов: список панели в мастере, новые — в выбранные места
    st, meta = await wapi(f'profiles/{pid}/panel?fresh=1')
    cur = sorted(world.hosts, key=lambda x: x['viewPosition'])
    ok([x['uuid'] for x in meta['hosts']] == [x['uuid'] for x in cur] and 'remark' in meta['hosts'][0],
       'мастер видит текущие хосты панели по порядку')
    # у хоста может быть обычный Xray-шаблон (не балансировщик) — это просто хост
    world.templates.append({'uuid': 'aaaaaaaa-0000-0000-0000-000000000001', 'name': 'Default JSON', 'templateType': 'XRAY_JSON',
                            'templateJson': {'outbounds': []}, 'tags': []})
    plain_h = next(h for h in world.hosts if not h.get('xrayJsonTemplateUuid'))
    plain_h['xrayJsonTemplateUuid'] = 'aaaaaaaa-0000-0000-0000-000000000001'
    st, meta2 = await wapi(f'profiles/{pid}/panel?fresh=1')
    ok(next(x for x in meta2['hosts'] if x['uuid'] == plain_h['uuid'])['balancer'] is False
       and any(x['balancer'] for x in meta2['hosts']), 'хост с обычным Xray-шаблоном — не балансировщик')
    first, others = meta['hosts'][0]['uuid'], [x['uuid'] for x in meta['hosts'][1:]]
    st, d1 = await wapi('domains/auto', 'POST', {'pid': pid, 'location': 'de', 'count': 2, 'base': 'example.net'})
    st, d2 = await wapi('domains/auto', 'POST', {'pid': pid, 'location': 'nl', 'count': 1, 'base': 'example.net', 'exclude': d1['domains']})
    async with BD.session() as s_:
        await BD.change_balance(s_, 1, 100_000, 'admin_adjust')
    r0 = world.reorders
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'period': '1m', 'host_mode': 'normal', 'tags': 'NORMAL',
                                           'host_order': ['#nl', first, '#de'] + others,
                                           'items': [{'location': 'de', 'idx': 0, 'domains': d1['domains']},
                                                     {'location': 'nl', 'idx': 1, 'domains': d2['domains']}]})
    ok(st == 200 and len(js['ids']) == 3, f'деплой с заданным порядком хостов: {js}')
    await runner.wait_all()
    order = [x['address'] for x in sorted(world.hosts, key=lambda x: x['viewPosition'])]
    want = d2['domains'] + [cur[0]['address']] + d1['domains'] + [x['address'] for x in cur[1:]]
    ok(order == want and world.reorders > r0, f'хосты встали на выбранные места: {order[:6]} …')
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'period': '1m', 'host_order': ['#de', 'no-such-host'],
                                           'items': [{'location': 'de', 'idx': 0, 'domains': ['zz1.example.net']}]})
    ok(st == 200, 'неизвестные хосты в порядке игнорируются')
    await runner.wait_all()
    ok(sorted(world.hosts, key=lambda x: x['viewPosition'])[0]['address'] == 'zz1.example.net', 'новый хост — в начало списка')

    # Psiphon вместе с нодой: vps-psiphon на ноде, общий профиль «NV Vision Psiphon» с выходом psiphon-out
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'period': '1m', 'psiphon': {'enabled': True, 'region': 'germany'},
                                           'items': [{'location': 'de', 'idx': 0, 'domains': ['ps1.example.net']}]})
    ok(st == 400 and 'двухбуквенный' in js['detail'], 'Psiphon: неверная страна выхода отклонена')
    async with BD.session() as s_:
        await BD.change_balance(s_, 1, 100_000, 'admin_adjust')
    n0 = len(fakes_remote.psiphon_calls)
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'period': '1m',
                                           'psiphon': {'enabled': True, 'region': 'de, nl', 'domains': 'google.com\ngeosite:youtube'},
                                           'items': [{'location': 'de', 'idx': 0, 'domains': ['ps1.example.net', 'ps2.example.net']}]})
    ok(st == 200 and len(js['ids']) == 2, f'деплой с Psiphon: {js}')
    await runner.wait_all()
    pj = [store.job(i) for i in js['ids']]
    ok(all(j['status'] == 'done' for j in pj), f'ноды с Psiphon готовы: {[j["error"] for j in pj]}')
    calls = fakes_remote.psiphon_calls[n0:]
    ok(len(calls) == 2 and all(a == ['--socks-port', '1080', '--no-http', '--region', 'DE,NL'] for _, a in calls),
       f'vps-psiphon поставлен с закреплённого коммита, без HTTP-прокси, со страной выхода: {calls}')
    psp = [x for x in world.profiles if x['name'] == 'NV Vision Psiphon']
    ok(len(psp) == 1 and [i['tag'] for i in psp[0]['inbounds']] == ['Vision-NV-PS'], 'один общий профиль для нод с Psiphon, свой тег inbound')
    cfg = psp[0]['config']
    out = next((o for o in cfg['outbounds'] if o['tag'] == 'psiphon-out'), None)
    ok(out == {'tag': 'psiphon-out', 'protocol': 'socks', 'settings': {'servers': [{'address': '172.17.0.1', 'port': 1080}]}},
       f'выход psiphon-out на SOCKS5 ноды: {out}')
    prule = cfg['routing']['rules'][-1]
    ok(prule == {'type': 'field', 'domain': ['domain:google.com', 'geosite:youtube'], 'network': 'tcp', 'outboundTag': 'psiphon-out'}
       and any(r.get('outboundTag') == 'BLOCK' and 'geoip:private' in r.get('ip', []) for r in cfg['routing']['rules'][:-1]),
       f'правило Psiphon — последним, после блокировок: {prule}')
    ok(all('Vision-NV' not in json.dumps(r) or 'Vision-NV-PS' in json.dumps(r) for r in cfg['routing']['rules']),
       'правила маршрутизации ссылаются на новый тег inbound')
    psn = [n for n in world.nodes if n['address'] in {j['data']['domain'] for j in pj}]
    ok(len(psn) == 2 and all(n['configProfile']['activeConfigProfileUuid'] == psp[0]['uuid'] for n in psn),
       'ноды с Psiphon — в профиле «NV Vision Psiphon»')
    st, jv = await wapi(f'jobs/{pj[0]["id"]}')
    ok(('extras', 'Дополнения: Psiphon') in [(x['code'], x['label']) for x in jv['stages']], 'этап Psiphon в карточке задачи')
    st, jv = await wapi(f'jobs/{mj[0]["id"]}')
    ok('extras' not in [x['code'] for x in jv['stages']], 'без дополнений — этапа нет')
    plog = (TMP / 'logs' / f'job-{pj[0]["id"]}.log').read_text()
    ok('Psiphon работает: SOCKS5 172.17.0.1:1080' in plog, 'журнал: Psiphon поднялся')
    st, meta = await wapi(f'profiles/{pid}/panel?fresh=1')
    ok(next(x for x in meta['profiles'] if x['name'] == 'NV Vision Psiphon')['psiphon'] is True
       and next(x for x in meta['profiles'] if x['name'] == 'NV Vision')['psiphon'] is False, 'мастер видит, в каком профиле есть psiphon-out')
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'period': '1m', 'psiphon': {'enabled': True},
                                           'items': [{'location': 'de', 'idx': 0, 'domains': ['ps3.example.net']}]})
    await runner.wait_all()
    ok(store.job(js['ids'][0])['status'] == 'done' and len([x for x in world.profiles if x['name'] == 'NV Vision Psiphon']) == 1,
       'следующая нода с Psiphon — в тот же профиль')

    # WARP + Psiphon + нестандартный порт + Final Mask при установке
    async with BD.session() as s_:
        await BD.change_balance(s_, 1, 100_000, 'admin_adjust')
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'period': '1m', 'port': '22', 'items': [{'location': 'de', 'idx': 0, 'domains': ['wp0.example.net']}]})
    ok(st == 400 and 'Порт' in js['detail'], 'порт 22 для клиентов отклонён')
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'period': '1m', 'final_mask': True, 'final_mask_json': '{oops',
                                           'items': [{'location': 'de', 'idx': 0, 'domains': ['wp0.example.net']}]})
    ok(st == 400 and 'Final Mask' in js['detail'], 'кривой JSON Final Mask отклонён')
    hb, w0, p0 = len(world.hosts), len(fakes_remote.warp_calls), len(fakes_remote.ports)
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'period': '1m', 'port': '8443', 'final_mask': True,
                                           'psiphon': {'enabled': True}, 'warp': {'enabled': True, 'domains': 'geosite:tiktok'},
                                           'items': [{'location': 'de', 'idx': 0, 'domains': ['wp1.example.net']}]})
    ok(st == 200, f'деплой с WARP, Psiphon, портом 8443 и Final Mask: {js}')
    await runner.wait_all()
    wj = store.job(js['ids'][0])
    ok(wj['status'] == 'done', f'нода готова: {wj["error"]}')
    ok(fakes_remote.warp_calls[w0:] == [wj['data']['ip']] and fakes_remote.ports[p0:] == [(wj['data']['ip'], 8443, 443)],
       f'на ноде поставлен vps-warp и переадресация 8443 → 443: {fakes_remote.ports[p0:]}')
    both = next((x for x in world.profiles if x['name'] == 'NV Vision Psiphon WARP'), None)
    ok(both and [i['tag'] for i in both['inbounds']] == ['Vision-NV-PS-WP'], 'профиль «NV Vision Psiphon WARP», тег Vision-NV-PS-WP')
    wo = next((o for o in both['config']['outbounds'] if o['tag'] == 'warp-out'), None) if both else None
    ok(wo == {'tag': 'warp-out', 'protocol': 'freedom', 'settings': {'domainStrategy': 'ForceIPv4v6'}, 'streamSettings': {'sockopt': {'mark': 255}}}
       and both['config']['routing']['rules'][-1] == {'type': 'field', 'domain': ['geosite:tiktok'], 'outboundTag': 'warp-out'}
       and both['config']['routing']['rules'][-2]['outboundTag'] == 'psiphon-out', f'выход warp-out с меткой 255 и правила обоих дополнений: {wo}')
    nh = world.hosts[hb:]
    ok(len(nh) == 1 and nh[0]['port'] == 8443 and nh[0]['finalMask'] == engine.FINAL_MASK and nh[0]['sni'] == 'wp1.example.net',
       f'хост: порт 8443 и Final Mask с фрагментацией ClientHello: {nh[0].get("port")}, {nh[0].get("finalMask")}')
    st, jv = await wapi(f'jobs/{wj["id"]}')
    ok(next(x['label'] for x in jv['stages'] if x['code'] == 'extras') == 'Дополнения: Psiphon, WARP, порт 8443', 'этап дополнений с подписью')

    # дополнения на уже работающих нодах панели
    st, nl = await wapi(f'profiles/{pid}/nodes')
    plain = next(n for n in nl['nodes'] if n['address'] == mj[0]['data']['domain'])
    ok(st == 200 and plain['bot'] and plain['profile'] == 'NV Vision' and plain['features'] == [] and nl['bot_key'].startswith('ssh-ed25519 '),
       f'список нод панели: профиль, дополнения, ключ бота: {plain}')
    ok(next(n for n in nl['nodes'] if n['address'] == wj['data']['domain'])['features'] == ['psiphon', 'warp'], 'у ноды с дополнениями они видны')
    ok(plain['country'] == 'DE' and plain['online'] == 3, f'флаг страны и онлайн в списке: {plain["country"]}, {plain["online"]}')
    st, nd = await wapi(f'profiles/{pid}/nodes/{plain["uuid"]}')
    ok(st == 200 and nd.get('online') == 3 and nd.get('inbound_port') is None,
       f'страница ноды открывается (activeInbounds в панели — объекты): {st} {str(nd)[:200]}')
    ok([x['address'] for x in nd['hosts']] == [mj[0]['data']['domain']] and nd['ssh']['source'] == 'bot',
       f'хосты ноды найдены по домену из задачи, доступ — пароль из покупки: {nd["hosts"]}, {nd["ssh"]}')
    st, dgn = await wapi(f'profiles/{pid}/nodes/{plain["uuid"]}/diagnose')
    ok(st == 200 and dgn['verdict']['code'] and dgn['facts']['domain'] == mj[0]['data']['domain'] and 'tcp' in dgn['facts'] and dgn['bot_bought'],
       f'диагностика ноды: факты и диагноз: {str(dgn)[:300]}')
    was = len(world.restarts)
    st, rs = await wapi(f'profiles/{pid}/nodes/{plain["uuid"]}/restart', 'POST', {'what': 'xray'})
    assert st == 200 and world.restarts[was:] == [plain['uuid']], rs          # кнопка «Перезагрузить» → «Только Xray»
    st, rs = await wapi(f'profiles/{pid}/nodes/{plain["uuid"]}/restart', 'POST', {'what': 'x'})
    assert st == 400, rs
    st, fx = await wapi(f'profiles/{pid}/nodes/{plain["uuid"]}/fix-dns', 'POST', {})
    ok(st == 200 and fx['ok'] and mj[0]['data']['domain'] in fx['message'], f'«Поправить DNS»: A-запись снова на сервер ноды: {fx}')
    others = [n['uuid'] for n in world.nodes if n['configProfile']['activeConfigProfileUuid'] == next(x['uuid'] for x in world.profiles if x['name'] == 'NV Vision') and n['uuid'] != plain['uuid']]
    w0, p0, hp0 = len(fakes_remote.warp_calls), len(fakes_remote.ports), len(world.host_patches)
    st, js = await wapi(f'profiles/{pid}/nodes/{plain["uuid"]}/apply', 'POST',
                        {'warp': {'enabled': True}, 'port': '9443', 'final_mask': True})
    ok(st == 200, f'дополнения на готовой ноде: {js}')
    await runner.wait_all()
    uj = store.job(js['id'])
    ok(uj['status'] == 'done', f'задача по ноде выполнена: {uj["error"]}')
    vw = next((x for x in world.profiles if x['name'] == 'NV Vision WARP'), None)
    pn = next(n for n in world.nodes if n['uuid'] == plain['uuid'])
    ok(vw and pn['configProfile'] == {'activeConfigProfileUuid': vw['uuid'], 'activeInbounds': [vw['inbounds'][0]['uuid']]}
       and vw['inbounds'][0]['tag'] == 'Vision-NV-WP' and engine.warp_of(vw['config']),
       'нода переведена в копию профиля «NV Vision WARP» с выходом warp-out')
    ok(all(n['configProfile']['activeConfigProfileUuid'] != vw['uuid'] for n in world.nodes if n['uuid'] in others) and others,
       'остальные ноды «NV Vision» не тронуты')
    hh = next(h for h in world.hosts if h['address'] == mj[0]['data']['domain'])
    ok(hh['inbound']['configProfileInboundUuid'] == vw['inbounds'][0]['uuid'] and hh['port'] == 9443 and hh['finalMask'] == engine.FINAL_MASK,
       f'хост ноды: на inbound копии, порт 9443, Final Mask: {hh["port"]}')
    ok(fakes_remote.warp_calls[w0:] == [mj[0]['data']['ip']] and fakes_remote.ports[p0:] == [(mj[0]['data']['ip'], 9443, 443)],
       'на ноду по SSH поставлен WARP и переадресация 9443 → 443')
    nv_in = next(x for x in world.profiles if x['name'] == 'NV Vision')['inbounds'][0]['uuid']
    sq_old = {u for u, x in world.squads.items() if any(i['uuid'] == nv_in for i in x['inbounds'])}
    sq_new = {u for u, x in world.squads.items() if any(i['uuid'] == vw['inbounds'][0]['uuid'] for i in x['inbounds'])}
    ok(sq_old and sq_new == sq_old, f'inbound копии добавлен в те же сквады: {sq_new} / {sq_old}')
    mv = [ok_ for u, ok_ in world.moves if u == plain['uuid']]
    ok(mv and all(mv) and plain['uuid'] in world.restarts,
       f'inbound копии в сквадах раньше смены профиля, нода перезапущена — пользователи на месте: {mv}, {world.restarts}')
    st, jv = await wapi(f'jobs/{uj["id"]}')
    ok([x['code'] for x in jv['stages']] == ['ssh', 'extras', 'panel', 'check'] and 'Root-пароль' not in job_text_of(uj),
       f'этапы задачи по ноде: {jv["stages"]}')
    # тот же узел ещё раз: WARP уже есть — только Final Mask убрать, без SSH
    st, js = await wapi(f'profiles/{pid}/nodes/{plain["uuid"]}/apply', 'POST', {'final_mask': False})
    await runner.wait_all()
    ok(store.job(js['id'])['status'] == 'done' and next(h for h in world.hosts if h['uuid'] == hh['uuid'])['finalMask'] is None
       and len(fakes_remote.warp_calls) == w0 + 1, 'Final Mask убран без входа по SSH')
    # запасной XHTTP: свой inbound на 2083, хост напрямую и через Cloudflare CDN (443 → 2083 по Origin Rule)
    dom = mj[0]['data']['domain']
    st, js = await wapi(f'profiles/{pid}/nodes/{plain["uuid"]}/apply', 'POST', {'xhttp': {'enabled': True}})
    await runner.wait_all()
    xj = store.job(js['id'])
    vx = next((x for x in world.profiles if x['name'] == 'NV Vision WARP XHTTP'), None)
    ok(xj['status'] == 'done' and vx and [i['tag'] for i in vx['inbounds']] == ['Vision-NV-WP-XH', 'XHTTP-Vision-NV-WP-XH'],
       f'XHTTP: нода в копии «NV Vision WARP XHTTP» с двумя inbound: {xj["error"]}')
    xin = vx['inbounds'][1]['uuid']
    pn = next(n for n in world.nodes if n['uuid'] == plain['uuid'])
    ok(set(pn['configProfile']['activeInbounds']) == {i['uuid'] for i in vx['inbounds']} and plain['uuid'] in world.restarts,
       'XHTTP: оба inbound активны на ноде, нода перезапущена')
    xh = {h['address']: h for h in world.hosts if h['inbound']['configProfileInboundUuid'] == xin}
    path = engine.xhttp_of(vx['config'])['path']
    ok(set(xh) == {dom, 'cdn-' + dom} and xh[dom]['port'] == 2083 and xh['cdn-' + dom]['port'] == 443
       and all(h['path'] == path and h['sni'] == a for a, h in xh.items()),
       f'XHTTP: хосты напрямую ({dom}:2083) и через CDN (cdn-{dom}:443): {[(a, h["port"]) for a, h in xh.items()]}')
    rec = [r for r in world.records if r['name'] == 'cdn-' + dom]
    rules = {ph: rs for (z, ph), rs in world.rulesets.items()}
    ok(len(rec) == 1 and rec[0]['proxied'] and rec[0]['content'] == mj[0]['data']['ip']
       and rules['http_request_origin'][0]['action_parameters'] == {'origin': {'port': 2083}}
       and f'"cdn-{dom}"' in rules['http_config_settings'][0]['expression'],
       'XHTTP: cdn-запись с оранжевым облаком, Origin Rule 443 → 2083 и SSL Full только для неё')
    ok(any(i['uuid'] == xin for x in world.squads.values() for i in x['inbounds']), 'XHTTP: inbound в сквадах')
    # «Убрать дополнения»: хосты XHTTP, cdn-запись и имя в правилах Cloudflare — тоже убираются
    st, js = await wapi(f'profiles/{pid}/nodes/{plain["uuid"]}/rollback', 'POST', {})
    await runner.wait_all()
    ok(store.job(js['id'])['status'] == 'done' and not [h for h in world.hosts if h['inbound']['configProfileInboundUuid'] == xin]
       and not [r for r in world.records if r['name'] == 'cdn-' + dom]
       and all(not rs for rs in world.rulesets.values()),
       f'XHTTP убран: хосты, cdn-запись и правила Cloudflare: {store.job(js["id"])["error"]}')
    # режимы XHTTP: только напрямую — без cdn-записи и правил; только через CDN — без прямого хоста
    for xmode, want in (('direct', {dom}), ('cdn', {'cdn-' + dom})):
        st, js = await wapi(f'profiles/{pid}/nodes/{plain["uuid"]}/apply', 'POST', {'xhttp': {'enabled': True, 'mode': xmode}})
        await runner.wait_all()
        xj = store.job(js['id'])
        pn = next(n for n in world.nodes if n['uuid'] == plain['uuid'])
        vx = next(x for x in world.profiles if x['uuid'] == pn['configProfile']['activeConfigProfileUuid'])
        xin = next(i['uuid'] for i in vx['inbounds'] if i['tag'].startswith(engine.XHTTP_PREFIX))
        got = {h['address'] for h in world.hosts if h['inbound']['configProfileInboundUuid'] == xin}
        cdn_rec = [r for r in world.records if r['name'] == 'cdn-' + dom]
        ok(xj['status'] == 'done' and got == want and bool(cdn_rec) == (xmode == 'cdn')
           and ('через CDN' if xmode == 'cdn' else 'напрямую') in job_text_of(xj),
           f'XHTTP {xmode}: хосты {got}, cdn-запись {bool(cdn_rec)}: {xj["error"]}')
        st, js = await wapi(f'profiles/{pid}/nodes/{plain["uuid"]}/rollback', 'POST', {})
        await runner.wait_all()
        ok(store.job(js['id'])['status'] == 'done' and not [r for r in world.records if r['name'] == 'cdn-' + dom], f'XHTTP {xmode}: убран')
    st, js = await wapi(f'profiles/{pid}/nodes/{plain["uuid"]}/apply', 'POST', {'xhttp': {'enabled': True, 'mode': 'sideways'}})
    ok(st == 400 and 'режим XHTTP' in js['detail'], 'неизвестный режим XHTTP отклонён')
    # чужая нода (не от бота): без доступа SSH дополнения не запускаются, с паролем — профиль-копия «Manual nodes Psiphon»
    man = next(x for x in world.profiles if x['name'] == 'Manual nodes')
    world.nodes.append({'uuid': '33333333-3333-3333-3333-333333333333', 'name': 'manual-1', 'address': '198.51.100.250',
                        'isConnected': True, 'port': 2222, 'countryCode': 'FI',
                        'configProfile': {'activeConfigProfileUuid': man['uuid'], 'activeInbounds': [man['inbounds'][0]['uuid']]}})
    world.hosts.append({'uuid': '44444444-4444-4444-4444-444444444444', 'remark': 'FI manual', 'address': '198.51.100.250', 'port': 443,
                        'inbound': {'configProfileUuid': man['uuid'], 'configProfileInboundUuid': man['inbounds'][0]['uuid']},
                        'xrayJsonTemplateUuid': None, 'isHidden': False, 'tags': [], 'viewPosition': 999})
    mu = '33333333-3333-3333-3333-333333333333'
    st, js = await wapi(f'profiles/{pid}/nodes/{mu}/apply', 'POST', {'psiphon': {'enabled': True}})
    ok(st == 400 and 'SSH' in js['detail'], 'без доступа по SSH дополнения на чужой ноде не запускаются')
    st, js = await wapi(f'profiles/{pid}/nodes/{mu}/ssh', 'POST', {'mode': 'password', 'user': 'root', 'port': 22, 'password': 'pw-123', 'ip': '198.51.100.250'})
    ok(st == 200 and js['ok'], f'доступ по SSH сохранён и проверен: {js}')
    st, js = await wapi(f'profiles/{pid}/nodes/{mu}/apply', 'POST', {'psiphon': {'enabled': True}})
    await runner.wait_all()
    mj2 = store.job(js['id'])
    mp = next((x for x in world.profiles if x['name'] == 'Manual nodes Psiphon'), None)
    ok(mj2['status'] == 'done' and mp and [i['tag'] for i in mp['inbounds']] == [man['inbounds'][0]['tag'] + '-PS']
       and engine.psiphon_of(mp['config']) and mj2['data']['ssh'].get('password') == 'pw-123',
       f'чужая нода: копия «Manual nodes Psiphon», вход по сохранённому паролю: {mj2["error"]}')
    ok(next(h for h in world.hosts if h['uuid'] == '44444444-4444-4444-4444-444444444444')['inbound']['configProfileUuid'] == mp['uuid'],
       'её хост найден по IP и переведён на копию профиля')

    # Xray не поднялся с профилем-копией — нода сама возвращается туда, где была (здесь — «Manual nodes Psiphon»)
    behaviour['xray-198.51.100.250'] = 'down'
    st, js = await wapi(f'profiles/{pid}/nodes/{mu}/apply', 'POST', {'warp': {'enabled': True}})
    await runner.wait_all()
    fj = store.job(js['id'])
    mnode = next(n for n in world.nodes if n['uuid'] == mu)
    ok(fj['status'] == 'failed' and 'возвращена в профиль «Manual nodes Psiphon»' in fj['error']
       and mnode['configProfile']['activeConfigProfileUuid'] == mp['uuid']
       and next(h for h in world.hosts if h['uuid'] == '44444444-4444-4444-4444-444444444444')['inbound']['configProfileUuid'] == mp['uuid'],
       f'Xray не поднялся — нода и хост вернулись в прежний профиль: {fj["error"][:160]}')
    ok('unknown geosite' in (TMP / 'logs' / f'job-{fj["id"]}.log').read_text(), 'ошибка Xray — в журнале задачи')
    behaviour.pop('xray-198.51.100.250')
    # «Убрать дополнения»: обратно в исходный профиль без SSH
    st, js = await wapi(f'profiles/{pid}/nodes/{mu}/rollback', 'POST', {})
    await runner.wait_all()
    ok(store.job(js['id'])['status'] == 'done'
       and next(n for n in world.nodes if n['uuid'] == mu)['configProfile']['activeConfigProfileUuid'] == man['uuid']
       and next(h for h in world.hosts if h['uuid'] == '44444444-4444-4444-4444-444444444444')['inbound']['configProfileUuid'] == man['uuid'],
       f'«Убрать дополнения»: нода и хост снова в «Manual nodes»: {store.job(js["id"])["error"]}')
    st, js = await wapi(f'profiles/{pid}/nodes/{mu}/rollback', 'POST', {})
    await runner.wait_all()
    ok(store.job(js['id'])['status'] == 'failed' and 'не профиль с дополнениями' in store.job(js['id'])['error'], 'повторно убирать нечего — понятная ошибка')

    # смена IP: нода, купленная ботом, — через bcloud (с баланса владельца), DNS и панель — сами
    from bot.runner import bcloud_from as _bcf
    tj = store.job(mj[1]['id'])
    dom, old = tj['data']['domain'], tj['data']['ip']
    tn = next(n for n in world.nodes if n['address'] == dom)
    st, nd = await wapi(f'profiles/{pid}/nodes/{tn["uuid"]}')
    ok(st == 200 and nd['ip'] == old and nd['domain'] == dom and not nd['address_is_ip'] and nd['bcloud']
       and nd['bcloud']['price_kop'] == 15000, f'страница ноды: IP, домен, смена IP в bcloud с ценой: {nd.get("bcloud")}')

    # вход через Россию: HAProxy на своём российском сервере, в панели — копии хостов ноды с российским адресом
    RU, RURL = '192.0.2.90', f'profiles/{pid}/nodes/{tn["uuid"]}/relays'
    ok(nd['relays'] == [] and nd['relay_port'] == 443, f'у ноды пока нет входов, порт хостов 443: {nd.get("relay_port")}')
    h0 = len(world.hosts)
    st, js = await wapi(RURL, 'POST', {'ip': 'не ip', 'password': 'x'})
    ok(st == 400 and 'IPv4' in js['detail'], 'вход: неверный IP отклонён')
    st, js = await wapi(RURL, 'POST', {'ip': RU, 'listen': '22', 'password': 'RuPassw0rd'})
    ok(st == 400 and 'SSH' in js['detail'] and not store.relays(), 'вход: порт SSH сервера занять нельзя')
    behaviour[f'relay-{RU}'] = 'busy'
    st, js = await wapi(RURL, 'POST', {'ip': RU, 'password': 'RuPassw0rd'})
    ok(st == 200 and not js['ok'] and 'занят' in js['message'] and store.relay(js['id'])['status'] == 'failed'
       and len(world.hosts) == h0, f'занятый порт на сервере — понятная ошибка, хостов нет: {js.get("message")}')
    behaviour.pop(f'relay-{RU}')
    st, js = await wapi(f'relays/{js["id"]}/apply', 'POST', {})
    rid = js['id']
    rx = store.relay(rid)
    ok(st == 200 and js['ok'] and rx['status'] == 'ok' and rx['target'] == dom and rx['target_port'] == 443 and rx['hosts'],
       f'вход поставлен повторно: {js.get("message")}')
    rh = [x for x in world.hosts if x['uuid'] in rx['hosts']]
    ok(rh and all(x['address'] == RU and x['port'] == 443 and x.get('sni') == dom and x['remark'].startswith('🇷🇺') for x in rh),
       f'хосты через Россию: российский адрес, SNI — домен ноды: {[(x["address"], x.get("sni")) for x in rh]}')
    cfg = fakes_remote.relay_cfg.get(RU, '')
    ok('bind 0.0.0.0:443' in cfg and f'server node {dom}:443 resolvers sys' in cfg, f'HAProxy: вход 443 на домен ноды: {cfg[-200:]}')
    st, js = await wapi(RURL, 'POST', {'ip': RU, 'listen': '443'})
    ok(st == 400 and 'уже занят' in js['detail'], 'второй вход на тот же порт сервера отклонён')
    st, js = await wapi(RURL, 'POST', {'ip': RU, 'listen': '8443', 'remark': '🇷🇺 Второй'})
    rid2 = js.get('id')
    cfg = fakes_remote.relay_cfg.get(RU, '')
    ok(st == 200 and js['ok'] and 'bind 0.0.0.0:8443' in cfg and 'bind 0.0.0.0:443' in cfg
       and store.relay(rid2)['ssh'] == store.relay(rid)['ssh'], 'второй вход на том же сервере: доступ по SSH общий, оба порта в конфиге')
    st, nd2 = await wapi(f'profiles/{pid}/nodes/{tn["uuid"]}')
    ok(len(nd2['relays']) == 2 and all(x['hosts'] for x in nd2['relays']) and 'RuPassw0rd' not in json.dumps(nd2),
       'на странице ноды — оба входа, без паролей')
    ok((await wapi(f'relays/{rid}', 'DELETE', headers=HV))[0] == 404, 'чужой вход пользователь не видит и не удаляет')
    hosts2 = store.relay(rid2)['hosts']
    st, js = await wapi(f'relays/{rid2}', 'DELETE')
    cfg = fakes_remote.relay_cfg.get(RU, '')
    ok(st == 200 and store.relay(rid2) is None and 'bind 0.0.0.0:8443' not in cfg and 'bind 0.0.0.0:443' in cfg
       and not any(x['uuid'] in hosts2 for x in world.hosts), 'второй вход убран: с сервера и из панели, первый остался')
    behaviour[f'relay-{RU}'] = 'down'
    st, js = await wapi(f'relays/{rid}', 'DELETE')
    ok(st == 400 and 'Сервер' in js['detail'] and store.relay(rid), 'сервер недоступен — вход не убран без подтверждения')
    st, js = await wapi(f'relays/{rid}?force=1', 'DELETE')
    ok(st == 200 and store.relay(rid) is None and len(world.hosts) == h0, 'убран только из бота и панели по подтверждению')
    behaviour.pop(f'relay-{RU}')

    # обновление нод: новый образ remnawave/node, проверка связи с панелью, откат при неудаче
    st, L = await wapi(f'profiles/{pid}/nodes')
    ok(st == 200 and L['versions']['target'] == '2.3.1' and L['versions']['latest'] == '2.3.1'
       and next(x for x in L['nodes'] if x['uuid'] == tn['uuid'])['has_ssh'], f'версии: цель обновления и доступ к ноде: {L.get("versions")}')
    UPURL = f'profiles/{pid}/nodes/upgrade'
    ok((await wapi(UPURL, 'POST', {'uuids': [tn['uuid']], 'tag': 'rm -rf /'}))[0] == 400
       and (await wapi(UPURL, 'POST', {'uuids': []}))[0] == 400, 'обновление: неверная версия и пустой выбор отклонены')
    st, js = await wapi(UPURL, 'POST', {'uuids': [tn['uuid']], 'tag': '2.3.1'})
    await runner.wait_all()
    uj = store.job(js['ids'][0])
    ok(st == 200 and uj['status'] == 'done' and uj['data']['kind'] == 'upgrade' and ('2.3.1' in fakes_remote.upgrades[-1])
       and not any(x[1] == 'rollback' for x in fakes_remote.upgrades), f'нода обновлена: {uj["error"]} {fakes_remote.upgrades}')
    behaviour[f'upgrade-{uj["data"]["ip"]}'] = 'broken'
    st, js = await wapi(UPURL, 'POST', {'uuids': [tn['uuid']], 'tag': '2.3.1'})
    await runner.wait_all()
    uj2 = store.job(js['ids'][0])
    ok(uj2['status'] == 'failed' and 'вернул прежнюю' in uj2['error'] and fakes_remote.upgrades[-1][1] == 'rollback',
       f'новая версия не поднялась — откат: {uj2["error"]}')
    behaviour.pop(f'upgrade-{uj["data"]["ip"]}')
    st, js = await wapi(UPURL, 'POST', {'all': True, 'tag': '2.3.1'})
    await runner.wait_all()
    ok(st == 200 and js['ids'] and len(js['ids']) + len(js['skipped']) == len(L['nodes'])
       and all(x['why'] for x in js['skipped']), f'«обновить все»: задачи и пропущенные с причиной: {js.get("skipped")}')
    ok((await wapi(UPURL, 'POST', {'all': True}, headers=HV))[0] == 404, 'чужие ноды пользователь не обновляет')
    bal0 = await _bcf(store, 1).balance()
    st, js = await wapi(f'profiles/{pid}/nodes/{tn["uuid"]}/ip', 'POST', {'mode': 'bcloud'})
    ok(st == 200, f'смена IP через bcloud запущена: {js}')
    await runner.wait_all()
    rjb = store.job(js['id'])
    new = rjb['data'].get('new_ip', '')
    ok(rjb['status'] == 'done' and new.startswith('203.0.113.'), f'новый IP получен из bcloud: {new} {rjb["error"]}')
    ok([r['content'] for r in world.records if r['name'] == dom and r['type'] == 'A'] == [new], 'A-запись домена → новый IP')
    ok(next(n for n in world.nodes if n['uuid'] == tn['uuid'])['address'] == dom, 'адрес ноды в панели — домен, менять не пришлось')
    ok(store.job(mj[1]['id'])['data']['ip'] == new, 'бот запомнил новый IP сервера')
    ok(await _bcf(store, 1).balance() == bal0 - 15000, 'смена IP списана с баланса владельца сервера')
    st, jv = await wapi(f'jobs/{rjb["id"]}')
    ok([x['code'] for x in jv['stages']] == ['ip', 'dns', 'ssh', 'panel', 'check'] and jv['stages'][0]['label'] == 'Смена IP в Bobr Cloud',
       'этапы смены IP')
    st, js = await wapi(f'profiles/{pid}/nodes/{tn["uuid"]}/ip', 'POST', {'mode': 'sync'})
    await runner.wait_all()
    ok(store.job(js['id'])['status'] == 'failed' and 'прежний IP' in store.job(js['id'])['error'], '«подтянуть», когда IP не менялся, — понятная ошибка')
    # чужая нода: новый IP вручную; адрес ноды и хост были по IP — переезжают на новый
    st, js = await wapi(f'profiles/{pid}/nodes/{mu}/ip', 'POST', {'mode': 'manual', 'ip': 'not-an-ip'})
    ok(st == 400, 'неверный IP отклонён')
    st, js = await wapi(f'profiles/{pid}/nodes/{mu}/ip', 'POST', {'mode': 'bcloud'})
    ok(st == 400 and 'вручную' in js['detail'], 'чужую ноду через bcloud не сменить')
    st, js = await wapi(f'profiles/{pid}/nodes/{mu}/ip', 'POST', {'mode': 'manual', 'ip': '198.51.100.251'})
    await runner.wait_all()
    ok(store.job(js['id'])['status'] == 'done' and next(n for n in world.nodes if n['uuid'] == mu)['address'] == '198.51.100.251'
       and next(h for h in world.hosts if h['uuid'] == '44444444-4444-4444-4444-444444444444')['address'] == '198.51.100.251',
       f'чужая нода: адрес и хост на новом IP: {store.job(js["id"])["error"]}')

    # сервер удалён в bcloud → нода и хосты из панели, A-запись из Cloudflare, сервер из списка бота; профиль остаётся
    btpl = {t['uuid'] for t in world.templates if engine.balancer_tag_of(t.get('templateJson'))}
    bal_hosts = {h['address']: h for h in world.hosts if h.get('xrayJsonTemplateUuid') in btpl}
    gone = next(j for j in sorted(store.jobs(500), key=lambda x: x['id'])
                if j['status'] == 'done' and j['data'].get('server_id') and j['data'].get('domain') in bal_hosts)
    gd = gone['data']
    gn = next(n for n in world.nodes if n['address'] in (gd['domain'], gd['ip']))
    profs0 = len(world.profiles)
    ok(await runner.sync_bcloud() == [], 'сверка с bcloud: пока ничего не удалено')
    async with BD.session() as s_:
        srow = await s_.get(BD.Server, int(gd['server_id']))
        srow.status = 'deleted'
        await s_.commit()
    n0 = len(sess.sent)
    ok(await runner.sync_bcloud() == [gone['id']], 'сверка с bcloud: удалённый сервер найден')
    ok(all(n['uuid'] != gn['uuid'] for n in world.nodes) and ('nodes', gn['uuid']) in world.deleted, 'нода удалена из панели')
    ok(not any(h['address'] == gd['domain'] and h.get('xrayJsonTemplateUuid') not in btpl for h in world.hosts), 'хосты ноды удалены')
    ok(bal_hosts[gd['domain']]['uuid'] in {h['uuid'] for h in world.hosts}, 'общий хост-балансировщик страны остался')
    ok(len(world.profiles) == profs0, 'профили не тронуты')
    ok(not [r for r in world.records if r['name'] == gd['domain'] and r['type'] == 'A'], 'A-запись домена удалена')
    gj = store.job(gone['id'])
    ok(gj['data'].get('removed') and gj['hidden'] and gone['id'] not in [j['id'] for j in store.jobs(500)], 'сервер убран из списка бота')
    ok(any('удалён в Bobr Cloud' in getattr(m, 'text', '') for name, m in sess.sent[n0:] if name == 'SendMessage'), 'админу пришло сообщение')
    ok(gd['domain'] not in store.used_domains(), 'домен снова свободен для новых нод')
    ok(await runner.sync_bcloud() == [], 'повторная сверка ничего не трогает')

    # перенос хостов: набор JSON с профилем и шаблоном, импорт в панель группы
    bh = next(h for h in world.hosts if h.get('xrayJsonTemplateUuid') in btpl)
    st, bundle = await wapi('hosts/export', 'POST', {'pid': pid, 'hosts': [bh['uuid']]})
    ok(st == 200 and bundle['kind'] == 'bobr-nodes/hosts' and len(bundle['hosts']) == 1 and len(bundle['templates']) == 1
       and bundle['hosts'][0]['template'] == bundle['templates'][0]['name'] and bundle['profiles'][0]['config'].get('inbounds')
       and 'uuid' not in bundle['hosts'][0] and 'nodes' not in bundle['hosts'][0], f'экспорт: хост, профиль, шаблон, без UUID: {str(bundle)[:200]}')
    h0, p0, t0 = len(world.hosts), len(world.profiles), len(world.templates)
    b2 = json.loads(json.dumps(bundle))
    b2['hosts'][0]['remark'] = 'Обход белых списков 5'
    b2['hosts'][0]['address'] = '188.72.110.51'
    b2['hosts'][0]['sni'] = '188.72.110.51'
    st, res = await wapi('hosts/import', 'POST', {'pid': pid, 'bundle': b2, 'squads': ['11111111-1111-1111-1111-111111111111']})
    nh = world.hosts[h0:]
    ok(st == 200 and res['ok'] and res['created'] == 1 and len(nh) == 1 and nh[0]['address'] == '188.72.110.51'
       and nh[0]['xrayJsonTemplateUuid'] == bh['xrayJsonTemplateUuid'] and nh[0]['tags'] == bh['tags']
       and len(world.profiles) == p0 and len(world.templates) == t0, f'импорт: новый хост на том же профиле и шаблоне: {res}')
    ok(any(i['uuid'] == nh[0]['inbound']['configProfileInboundUuid'] for i in world.squads['11111111-1111-1111-1111-111111111111']['inbounds']),
       'inbound хоста в выбранном скваде')
    st, res = await wapi('hosts/import', 'POST', {'pid': pid, 'bundle': b2})
    ok(res['created'] == 0 and res['updated'] == 1 and len(world.hosts) == h0 + 1, 'повторный импорт обновляет хост, а не дублирует')
    b3 = json.loads(json.dumps(b2))
    b3['profiles'][0]['config']['log'] = {'loglevel': 'debug'}
    b3['templates'][0]['templateJson'] = {**(b3['templates'][0]['templateJson'] or {}), 'routing': {'rules': [{'outboundTag': 'proxy'}]}}
    b3['hosts'][0]['remark'] = 'Обход 6'
    st, res = await wapi('hosts/import', 'POST', {'pid': pid, 'bundle': b3})
    newp = world.profiles[-1]
    ok(st == 200 and res['profiles'] == 1 and res['templates'] == 1 and len(world.profiles) == p0 + 1
       and newp['inbounds'][0]['tag'] != b3['hosts'][0]['inbound'] and newp['inbounds'][0]['tag'].startswith(b3['hosts'][0]['inbound']),
       f'другой конфиг профиля — копия с новым тегом, другой шаблон — копия: {res["log"]}')
    tname = bundle['templates'][0]['name']
    st, res = await wapi('hosts/import', 'POST', {'pid': pid, 'template_name': tname, 'template_mode': 'update',
                                                  'template_json': {'routing': {'rules': [{'outboundTag': 'direct'}]}}})
    ok(st == 200 and next(t for t in world.templates if t['name'] == tname)['templateJson'] == {'routing': {'rules': [{'outboundTag': 'direct'}]}},
       'присланный Xray JSON обновил шаблон по имени')

    # новый роутинг хостов: архив с конфигами → в шаблон выбранного хоста, с откатом
    import io as _io, zipfile as _zf
    h6 = next(h for h in world.hosts if h.get('remark') == 'Обход 6')
    t6 = next(t for t in world.templates if t['uuid'] == h6['xrayJsonTemplateUuid'])
    was = json.loads(json.dumps(t6['templateJson']))
    newcfg = {'outbounds': [{'tag': 'm1-main', 'protocol': 'vless', 'settings': {'vnext': [{'address': 'wrab.online', 'port': 9443}]}}],
              'routing': {'rules': [{'outboundTag': 'm1-main'}] * 3}}
    buf = _io.BytesIO()
    with _zf.ZipFile(buf, 'w') as z:
        z.writestr('mob/1 wrab.online.json', json.dumps(newcfg))
        z.writestr('__MACOSX/mob/._1 wrab.online.json', 'x')
    r = await web.put(f'/api/hosts/templates/files?pid={pid}', data=buf.getvalue(), headers={**H, 'X-File-Name': '3.zip'})
    up_ = await r.json()
    ok(r.status == 200 and [f['name'] for f in up_['files']] == ['1 wrab.online.json'] and up_['files'][0]['main']['tag'] == 'm1-main',
       f'архив с роутингом разобран: {up_}')
    st, res = await wapi('hosts/templates/apply', 'POST', {'pid': pid, 'pairs': [{'host': h6['uuid'], 'file': up_['files'][0]['id']}]})
    ok(st == 200 and res['ok'] and res['updated'] == 1 and t6['templateJson']['routing']['rules'] == newcfg['routing']['rules'],
       f'роутинг хоста обновлён в его шаблоне: {res}')
    st, res = await wapi('hosts/templates/apply', 'POST', {'pid': pid, 'pairs': [{'host': h6['uuid'], 'file': up_['files'][0]['id']}]})
    ok(st == 400 and 'устарели' in res['detail'], 'загруженный файл применяется один раз')
    st, res = await wapi('hosts/templates/undo', 'POST', {'pid': pid})
    ok(st == 200 and res['ok'] and t6['templateJson'] == was, 'прежний роутинг возвращается одной кнопкой')
    r = await web.put(f'/api/hosts/templates/files?pid={pid}', data=b'{oops', headers={**H, 'X-File-Name': 'a.json'})
    ok(r.status == 400 and 'не JSON' in (await r.json())['detail'], 'битый файл — понятная ошибка')
    st, res = await wapi('hosts/import', 'POST', {'pid': pid, 'bundle': {'hosts': []}})
    ok(st == 200 and res['ok'] is False and 'набор' in res['error'] and res['log'] == [], 'чужой JSON — понятная ошибка, ничего не сделано')
    bad = json.loads(json.dumps(b2))
    bad['templates'][0]['templateJson'] = None
    h1 = len(world.hosts)
    st, res = await wapi('hosts/import', 'POST', {'pid': pid, 'bundle': bad})
    ok(res['ok'] is False and res['log'] == [] and len(world.hosts) == h1, 'набор проверяется целиком до изменений в панели')
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'period': '1m', 'items': [
        {'location': 'de', 'idx': 0, 'domains': ['q1.example.net']}, {'location': 'nl', 'idx': 0, 'domains': ['q1.example.net']}]})
    ok(st == 400 and 'повторяются' in js['detail'], 'один домен в двух локациях отклонён')

    # ── «Мои скрипты»: сторонний скрипт с GitHub → разбор в Gemini → рецепт → установка
    from bot import scripts as SC
    SC.GH_API, SC.GH_RAW = base + '/gh-api', base + '/gh-raw'
    mock = open(os.path.join(os.path.dirname(__file__), 'mock_remnanode.sh'), 'rb').read()
    world.gh_files.update({'remnanode.sh': mock, 'remnawave.sh': b'#!/bin/bash\necho panel\n', 'README.md': b'# RemnaNode\n'})
    store.set('gemini_base', base + '/gemini')
    st, js = await wapi('scripts')
    ok(st == 200 and js['gemini'] is False, 'Мои скрипты: без ключа Gemini — подсказка')
    st, js = await wapi('settings', 'POST', {'values': {'gemini_key': 'gem-key-123456', 'gemini_proxy': 'ftp://x'}})
    ok(st == 400 and 'socks5' in js['detail'], 'неверный прокси Gemini отклонён')
    await wapi('settings', 'POST', {'values': {'gemini_key': 'gem-key-123456'}})
    st, js = await wapi('check/ai/gemini', 'POST')
    ok(js['ok'] and 'gemini-3.0-pro' in js['message'], f'проверка Gemini выбирает свежую pro-модель: {js}')
    st, js = await wapi('scripts', 'POST', {'url': 'https://github.com/acme/node-scripts'})
    ok(st == 200 and [c['path'] for c in js['choose']] == ['remnanode.sh', 'remnawave.sh'], f'репозиторий: выбор .sh-файла: {js}')
    st, js = await wapi('scripts', 'POST', {'url': 'https://github.com/acme/node-scripts', 'path': 'remnanode.sh'})
    sid = js['id']
    good = {'title': 'RemnaNode (acme)', 'args': ['@', 'install', '--force', '--secret-key={secret_key}', '--port={node_port}'],
            'prompts': [], 'done_when': 'remnanode\\s+\\|', 'success_codes': [0],
            'profile': {'mode': 'existing'},
            'post_commands': ['ufw allow from {panel_ip} to any port {node_port} proto tcp'], 'check_command': None}
    world.gemini_replies.append({'summary': 'Ставит RemnaNode в Docker. В конце бесконечно показывает логи.',
                                 'recommendations': ['Запускать с --force'], 'risks': ['Скрипт не закрывает порт API фаерволом'],
                                 'questions': ['Ставить Xray-core на хост (--xray)?'], 'recipe': good})
    st, sv = await wapi(f'scripts/{sid}/analyze', 'POST')
    ok(st == 200 and sv['status'] == 'draft' and sv['recipe']['args'][2] == '--force' and sv['analysis']['questions'],
       f'разбор: сводка, вопросы, рецепт-черновик: {sv.get("analysis")}')
    call = world.gemini_calls[-1]
    ok(call['model'] == 'gemini-3.0-pro' and 'SCRIPT' in call['body']['contents'][0]['parts'][0]['text']
       and 'MOCK_LOG' in call['body']['contents'][0]['parts'][0]['text'], 'в Gemini ушёл текст скрипта на закреплённом коммите')
    ok(sv['describe']['run'].endswith('--secret-key=‹SECRET_KEY› --port={node_port}'), 'в описании рецепта ключ скрыт')
    world.gemini_replies.append({'summary': 'Добавил --xray.', 'recommendations': [], 'risks': [], 'questions': [],
                                 'recipe': {**good, 'args': good['args'] + ['--xray']}})
    st, sv = await wapi(f'scripts/{sid}/chat', 'POST', {'text': 'Да, Xray-core ставь'})
    ok(sv['recipe']['args'][-1] == '--xray' and [m['role'] for m in sv['chat']] == ['model', 'user', 'model'],
       'переписка: рецепт обновлён по ответу')
    world.gemini_replies.append({'summary': 'x', 'recipe': {**good, 'args': ['install;rm', '-rf', '/']}})
    st, bad = await wapi(f'scripts/{sid}/chat', 'POST', {'text': 'попробуй иначе'})
    ok(bad['analysis']['recipe_error'] and 'install;rm' in bad['analysis']['recipe_error'] and bad['recipe']['args'][-1] == '--xray',
       'опасный рецепт от Gemini не принят, остаётся прежний')
    st, js = await wapi(f'scripts/{sid}/recipe', 'PUT', {'recipe': {**good, 'args': ['$(reboot)']}})
    ok(st == 400 and 'символы оболочки' in js['detail'], 'ручная правка с символами оболочки отклонена')
    st, js = await wapi('profiles', 'POST', {**prof_in, 'name': 'Reality', 'base_domain': 'example.com', 'script_id': sid})
    ok(st == 400 and 'утверждённый' in js['detail'], 'неутверждённый скрипт выбрать в группе нельзя')
    st, sv = await wapi(f'scripts/{sid}/approve', 'POST')
    ok(sv['status'] == 'approved', 'скрипт утверждён')
    world.profiles.append({'uuid': '77777777-7777-7777-7777-777777777777', 'name': 'Reality', 'config': {},
                           'inbounds': [{'uuid': '88888888-8888-8888-8888-888888888888', 'tag': 'VLESS_REALITY', 'port': 8443,
                                         'type': 'vless', 'security': 'reality'},
                                        {'uuid': '99999999-9999-9999-9999-999999999999', 'tag': 'XHTTP', 'port': 9443}]})
    st, js = await wapi('profiles', 'POST', {**prof_in, 'name': 'Reality', 'base_domain': 'example.com', 'script_id': sid,
                                             'panel_profile_uuid': '77777777-7777-7777-7777-777777777777',
                                             'panel_inbounds': ['88888888-8888-8888-8888-888888888888']})
    ok(st == 200, f'группа со своим скриптом и профилем панели: {js}')
    rid = js['id']
    st, meta = await wapi(f'profiles/{rid}/panel?fresh=1')
    ok(any(x['name'] == 'Reality' and x['inbounds'][0]['port'] == 8443 for x in meta['profiles']), 'профили панели с inbound для выбора')
    behaviour['tmp'] = str(TMP)
    async with BD.session() as s_:
        await BD.change_balance(s_, 1, 100_000, 'admin_adjust')
    st, dj = await wapi('domains/auto', 'POST', {'pid': rid, 'location': 'nl', 'count': 1})
    hb = len(world.hosts)
    st, js = await wapi('deploy', 'POST', {'pid': rid, 'period': '1m', 'items': [{'location': 'nl', 'idx': 0, 'domains': dj['domains']}]})
    await runner.wait_all()
    rj = store.job(js['ids'][0])
    ok(rj['status'] == 'done', f'нода поставлена своим скриптом: {rj["error"]}')
    got = open(os.path.join(str(TMP), f'mock-{rj["data"]["ip"]}.txt')).read()
    ok(f'key={secret}' in got and 'port=2222' in got and 'xray=yes' in got, 'скрипт получил SECRET_KEY, порт и --xray по рецепту')
    ok(fakes_remote.post and fakes_remote.post[-1] == (rj['data']['ip'], 'ufw allow from 203.0.113.10 to any port 2222 proto tcp'),
       f'команда после установки выполнена: {fakes_remote.post[-1:]}')
    node = next(n for n in world.nodes if n['address'] == rj['data']['domain'])
    h = world.hosts[hb:]
    ok(node['configProfile'] == {'activeConfigProfileUuid': '77777777-7777-7777-7777-777777777777',
                                 'activeInbounds': ['88888888-8888-8888-8888-888888888888']}
       and len(h) == 1 and h[0]['port'] == 8443 and h[0]['securityLayer'] == 'DEFAULT' and 'sni' not in h[0],
       f'нода в профиле Reality, хост на порт inbound с его настройками безопасности: {h}')
    jlog = (TMP / 'logs' / f'job-{rj["id"]}.log').read_text()
    ok('done_when' in jlog and secret[:30] not in jlog.replace(got, ''), 'бесконечные логи прерваны по done_when; ключ не в журнале бота')
    behaviour[f'198.51.100.{max(astra.made) - 500 + 1}'] = 'unknown'
    st, dj = await wapi('domains/auto', 'POST', {'pid': rid, 'location': 'nl', 'count': 1})
    world.nodes[:] = [n for n in world.nodes]  # без изменений
    st, js = await wapi('deploy', 'POST', {'pid': rid, 'period': '1m', 'items': [{'location': 'nl', 'idx': 0, 'domains': dj['domains']}]})
    await runner.wait_all()
    uj = store.job(js['ids'][0])
    ok(uj['status'] == 'failed' and 'remove old data' in uj['error'] and 'Мои скрипты' in uj['error'],
       f'вопрос не из рецепта (удаление данных) — остановка: {uj["error"][:120]}')
    st, js = await wapi(f'scripts/{sid}', 'DELETE')
    ok(st == 400 and 'Reality' in js['detail'], 'скрипт, выбранный в группе, удалить нельзя')

    # ── ручные домены: чужая зона и успешная попытка с ошибкой установщика
    await tap('m:deploy')
    out = await tap(f'd:p:{pid}')
    await tap('d:l:nl')
    out = await tap('d:o:0')
    await tap('d:t:1m') if 'Срок' in last(out) else None
    await tap('d:c:1')
    await tap('d:dom:manual')
    out = await say('node.other.org')
    ok('зона' in last(out) and '❌' in last(out), 'домен вне зон Cloudflare отклонён')
    out = await say('de2.example.com')
    ok('уже есть в задачах' in last(out), 'занятый домен отклонён')
    await say('nl7.example.com')
    nxt = f"198.51.100.{max(astra.made) - 500 + 1}"
    behaviour[nxt] = 'unknown'
    await tap('d:go')
    await runner.wait_all()
    j = store.jobs(1)[0]
    ok(j['status'] == 'failed' and 'неизвестный вопрос' in j['error'] and j['stage'] == 'install',
       f'незнакомый вопрос установщика останавливает задачу: {j["error"][:80]}')
    ok('Повторить' in buttons(), 'у упавшей задачи есть кнопка «Повторить»')
    bought = len(astra.made)
    behaviour[nxt] = 'ok'
    await tap(f'j:{j["id"]}:retry')
    await runner.wait_all()
    j = store.job(j['id'])
    ok(j['status'] == 'done' and len(astra.made) == bought, 'повтор доустановил ноду без новой покупки')
    ok(world.nodes[-1]['countryCode'] == 'NL', 'ещё одна нода в панели')

    # ── перезапуск бота посреди задачи: продолжение
    # без ключа покупки: так покупали до bcloud с API 2 — итог покупки неизвестен (ключ прошлой задачи вернул бы её сервер)
    jid = store.add_job('b', pid, 1, {**j['data'], 'domain': 'nl8.example.com', 'name': 'nl8', 'server_id': None,
                                      'ip': None, 'password': 'Aa1aaaaaaaaaaaaaaaaa', 'buy_ref': None, 'node_uuid': None})
    store.update_job(jid, status='buying')  # «упали» во время покупки
    runner2 = Runner(store, bot, TMP / 'logs', deploy=functools.partial(engine.deploy, check_tries=1, check_every=0),
                    update_node=functools.partial(engine.update_node, check_tries=1, check_every=0),
                     poll_every=0.05, edit_every=0)
    await runner2.resume_all()
    await runner2.wait_all()
    jb = store.job(jid)
    ok(jb['status'] == 'failed' and 'перезапустился во время покупки' in jb['error'],
       'неизвестный итог покупки после перезапуска — не покупаем вслепую второй раз')
    async with BD.session() as s_:
        await BD.change_balance(s_, 1, 100_000, 'admin_adjust')
    st, js = await wapi(f'jobs/{jid}/retry', 'POST')
    ok(st == 200 and js['rebuy'] is True, 'повтор из админки предупреждает о новой покупке')
    await runner.wait_all()
    ok(store.job(jid)['status'] == 'done', f'после повтора из админки нода готова: {store.job(jid)["error"]}')
    st, js = await wapi(f'jobs/{jid}/hide', 'POST')
    st, jl = await wapi('jobs')
    ok(jid not in [x['id'] for x in jl['jobs']], 'скрытая задача пропала из списка')

    # ── конструктор: своя конфигурация вместо готового тарифа
    async with BD.session() as s_:
        await BD.change_balance(s_, 1, 100_000, 'admin_adjust')
    st, cat = await wapi(f'catalog?pid={pid}')
    ok(st == 200 and cat['configurator'] is None, 'без конструктора у провайдера — его нет и в мастере')
    astra.conf = CONF
    bctx._catalog = None
    st, cat = await wapi(f'catalog?pid={pid}')
    ok(cat['configurator'] and cat['configurator']['disk']['step'] == 10, 'конструктор: диапазоны из bcloud')
    st, q = await wapi(f'quote?pid={pid}&location=de&cpu=3&ram=6&disk=50')
    ok(st == 200 and q['price_kop'] > 0 and q['cpu'] == 3 and 'cost_rub' not in q, f'конструктор: цена от bcloud: {q}')
    st, q = await wapi(f'quote?pid={pid}&location=de&cpu=3&ram=6&disk=55')
    ok(st == 400 and 'шаг 10' in q['detail'], f'конструктор: значение вне шага отклонено: {q}')
    st, dj = await wapi('domains/auto', 'POST', {'pid': pid, 'location': 'de', 'count': 1})
    made0 = set(astra.made)
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'period': '1m', 'items': [{'location': 'de', 'spec': {'cpu': 3, 'ram': 6, 'disk': 50},
                                                                              'domains': dj['domains']}]})
    ok(st == 200, f'деплой своей конфигурации: {js}')
    await runner.wait_all()
    cj = store.job(js['ids'][0])
    new = [astra.made[k] for k in set(astra.made) - made0]
    ok(cj['status'] == 'done' and len(new) == 1 and (new[0]['cpu'], new[0]['ram'], new[0]['disk']) == (3, 6, 50) and new[0].get('idx') is None
       and cj['data']['spec'] == '3 vCPU · 6 ГБ · 50 ГБ', f'куплен сервер своей конфигурации и нода поставлена: {cj["error"]}')
    # из чата: «Своя конфигурация» → три числа → срок → количество → домены
    await tap(f'd:p:{pid}')
    await tap('d:l:de')
    ok("'d:cu'" in buttons(), 'чат: в тарифах есть «Своя конфигурация»')
    await tap('d:cu')
    out = await say('3 6 55')
    ok('шаг 10' in last(out), 'чат: значение вне шага — подсказка')
    out = await say('2 4 40')
    await tap('d:t:1m') if 'Срок' in last(out) else None
    await tap('d:c:1')
    out = await tap('d:dom:auto')
    ok('2 vCPU · 4 ГБ · 40 ГБ (своя)' in last(out), f'чат: в заказе своя конфигурация: {last(out)[:200]}')
    made0 = set(astra.made)
    await tap('d:go')
    await runner.wait_all()
    new = [astra.made[k] for k in set(astra.made) - made0]
    ok(len(new) == 1 and (new[0]['cpu'], new[0]['ram'], new[0]['disk']) == (2, 4, 40) and store.jobs(1)[0]['status'] == 'done',
       f'чат: куплен сервер своей конфигурации: {store.jobs(1)[0]["error"]}')
    astra.conf = None
    bctx._catalog = None

    # ── уже купленные серверы: куплены в самом bcloud, а не через BobrNet
    own = []
    for loc in ('nl', 'de'):
        x = await BS.buy_server(bctx, 1, 0, loc, 'debian12', 'Own1Passw0rdX' + loc)
        await BS.refresh_server(bctx, x.astra_id)
        own.append(x.id)
    win = await BS.buy_server(bctx, 1, 0, 'nl', 'debian12', 'Own1Passw0rdW')
    await BS.refresh_server(bctx, win.astra_id)
    async with BD.session() as s_:  # переустановлен на Windows в кабинете bcloud
        (await s_.get(BD.Server, win.id)).os = 'win2022'
        await s_.commit()
    async with BD.session() as s_:
        bal0 = (await s_.get(BD.User, 1)).balance_kop
    made0 = set(astra.made)
    st, ol = await wapi(f'profiles/{pid}/servers')
    sv = {x['id']: x for x in ol['servers']}
    ok(st == 200 and all(sv[i]['ready'] for i in own) and all('root_password' not in x for x in ol['servers']),
       f'список серверов из bcloud: свободные готовы, пароли наружу не отдаются: {[(x["id"], x["why"]) for x in ol["servers"]]}')
    ok(sv[win.id]['why'] == 'нужна Ubuntu или Debian' and any(x['used'] and not x['ready'] for x in ol['servers']),
       'серверы с нодами и с Windows отмечены как недоступные')
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'items': [{'location': 'nl', 'servers': [win.id], 'domains': ['nl50.example.com']}]})
    ok(st == 400 and 'Ubuntu или Debian' in js['detail'], 'сервер с Windows не берётся')
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'items': [{'location': 'de', 'servers': [own[0]], 'domains': ['nl50.example.com']}]})
    ok(st == 400 and 'другой локации' in js['detail'], 'сервер из другой локации не берётся')
    st, dj = await wapi('domains/auto', 'POST', {'pid': pid, 'location': 'nl', 'count': 1})
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'items': [{'location': 'nl', 'servers': [own[0]], 'domains': dj['domains']}]})
    ok(st == 200, f'деплой на уже купленный сервер: {js}')
    await runner.wait_all()
    oj = store.job(js['ids'][0])
    async with BD.session() as s_:
        bal1 = (await s_.get(BD.User, 1)).balance_kop
        osrv = await s_.get(BD.Server, own[0])
    ok(oj['status'] == 'done' and oj['data']['server_id'] == own[0] and oj['data']['ip'] == osrv.ip
       and oj['data']['password'] == 'Own1Passw0rdXnl' and set(astra.made) == made0 and bal1 == bal0,
       f'нода на своём сервере: без покупки, IP и пароль из bcloud: {oj["error"]}')
    going = job_text_of({**oj, 'status': 'deploying'})
    ok('Покупка' not in going and 'Сервер из Bobr Cloud' in going, 'в карточке задачи нет этапа покупки')
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'items': [{'location': 'nl', 'servers': [own[0]], 'domains': ['nl51.example.com']}]})
    ok(st == 400 and 'уже нода' in js['detail'], 'сервер с нодой повторно не берётся')
    # из чата: «Уже купленные серверы» → выбрать → домены → установить
    await tap(f'd:p:{pid}')
    out = await tap('d:own')
    ok('Уже купленные' in last(out) and f"'d:os:{own[1]}'" in buttons() and f"'d:os:{own[0]}'" not in buttons(),
       'чат: свободные серверы списком, занятый нодой — нет')
    await tap(f'd:os:{own[1]}')
    ok("'d:own:go'" in buttons(), 'чат: после выбора — «Дальше»')
    await tap('d:own:go')
    out = await tap('d:dom:auto')
    ok('Покупки нет' in last(out) and 'de' in last(out), f'чат: подтверждение без покупки: {last(out)[:200]}')
    await tap('d:go')
    await runner.wait_all()
    cj = store.jobs(1)[0]
    ok(cj['status'] == 'done' and cj['data']['server_id'] == own[1] and set(astra.made) == made0,
       f'чат: нода на своём сервере без покупки: {cj["error"]}')

    # ── мониторинг доступности из России: чекеры, голосование, починка по шагам, замена ноды
    from bot import checker as CK
    blocked, dead_checker = set(), set()

    def checker_results(ip):  # что видит xray-checker на сервере ip: ноды подписки каждой группы с мониторингом
        if ip in dead_checker:
            return None
        env = fakes_remote.files.get((ip, CK.DIR + '/.env'), '')
        out = []
        for p_ in store.profiles():
            if p_.get('mon_sub') and f'#{CK.sub_name(p_["id"])}' in env:
                for h in world.hosts:  # как в подписке: по выходу на хост, адрес и порт хоста
                    a = h['address']
                    out.append({'subName': CK.sub_name(p_['id']), 'server': a, 'port': h['port'], 'name': h['remark'],
                                'online': (a, ip) not in blocked and a not in blocked, 'latencyMs': 80, 'lastCheck': 1})
        return out
    behaviour['checker'] = checker_results
    st, js = await wapi('checkers', 'POST', {'name': 'Москва', 'ip': 'не ip', 'password': 'x'})
    ok(st == 400 and 'IPv4' in js['detail'], 'чекер: неверный IP отклонён')
    cids = []
    for i, nm in enumerate(('Москва МТС', 'СПб Билайн', 'Казань Ростелеком')):
        st, js = await wapi('checkers', 'POST', {'name': nm, 'ip': f'192.0.2.{50 + i}', 'password': 'RootPassw0rd'})
        ok(st == 200, f'чекер {nm} добавлен: {js}')
        cids.append(js['id'])
    await asyncio.gather(*list(monitor._bg))
    chs = store.checkers()
    ok(all(c['status'] == 'idle' and c['key'] == 'bot' and not c['password'] and c['api_password'] for c in chs),
       f'чекеры поставлены: вход по ключу бота, пароль root не хранится, без подписок — ждут: {[(c["status"], c.get("error")) for c in chs]}')
    st, mv = await wapi('monitor')
    ok(st == 200 and len(mv['checkers']) == 3 and all('api_password' not in c and 'password' not in c and c['access'] == 'root, ключ бота'
                                                       for c in mv['checkers']),
       'админка: чекеры без паролей')
    st, js = await wapi(f'profiles/{pid}/monitor', 'POST', {'mon_sub': 'https://sub.example.com/x#y'})
    ok(st == 400 and 'без пробелов' in js['detail'], 'ссылка подписки с # отклонена')
    st, js = await wapi(f'profiles/{pid}/monitor', 'POST', {'mon_sub': 'https://sub.example.com/AbC123', 'mon_mode': 'auto',
                                                             'mon_steps': ['mask', 'replace'], 'mon_old': 'delete', 'mon_max_buys': 1, 'mon_port': '8443',
                                                             # нового 9-ядерного тарифа нет в локации — берётся следующий вариант
                                                             'mon_buy': [{'type': 'preset', 'cpu': 9, 'ram': 9, 'disk': 90},
                                                                         {'type': 'preset', 'cpu': 2, 'ram': 2, 'disk': 30}, {'type': 'same'}]})
    ok(st == 200 and js['resync'], f'мониторинг группы включён: {js}')
    await asyncio.gather(*list(monitor._bg))
    env = fakes_remote.files.get(('192.0.2.50', CK.DIR + '/.env'), '')
    ok(len({c.get('subs_mark') for c in store.checkers()}) == 1, 'на всех чекерах один и тот же набор подписок')
    # чекер, на который подписки не дошли (сохранили, пока он ставился), — бот дописывает сам при опросе
    store.patch_checker(cids[2], status='idle', subs_mark='old')
    fakes_remote.files.pop(('192.0.2.52', CK.DIR + '/.env'), None)
    await monitor.tick()
    ok(store.checker(cids[2])['status'] == 'running' and f'#bnodes-g{pid}' in fakes_remote.files.get(('192.0.2.52', CK.DIR + '/.env'), ''),
       'чекер без подписок исправлен при опросе')
    for k in list(store.mon_all(f'{pid}:')):
        store.set_mon(k, None)
    ok(f'https://sub.example.com/AbC123#bnodes-g{pid}' in env and 'METRICS_PROTECTED="true"' in env
       and all(c['status'] == 'running' for c in store.checkers()), 'подписка группы записана на чекеры с пометкой группы, чекеры работают')
    st, mv = await wapi('monitor')
    ok(all('mon_sub' not in g for g in mv['groups']) and next(g for g in mv['groups'] if g['id'] == pid)['sub_hint'] == '••••C123',
       'ссылка подписки в админку не отдаётся')

    # одна нода — недоступна у двух чекеров из трёх; ещё одна — только у одного (не тревога)
    bj = __import__('bot.services', fromlist=['x']).bot_jobs_by_ip(store, pid)
    victim = next(n for n in world.nodes if n['address'] in bj and bj[n['address']].get('location') == 'de')
    other = next(n for n in world.nodes if n['address'] in bj and n['address'] != victim['address'])
    vd = bj[victim['address']]
    blocked |= {(victim['address'], '192.0.2.50'), (victim['address'], '192.0.2.51'), (other['address'], '192.0.2.52')}
    async with BD.session() as s_:
        await BD.change_balance(s_, 1, 100_000, 'admin_adjust')
    n0 = len(sess.sent)
    await monitor.tick()
    await monitor.tick()
    vkey = f'{pid}:{victim["address"]}'
    ok(store.mon(vkey)['status'] == 'ok' and store.mon(vkey)['fails'] == 2 and store.mon(f'{pid}:{other["address"]}')['fails'] == 0,
       f'две проверки подряд — ещё не тревога; 1 из 3 чекеров — не считается: {store.mon(vkey)}')
    await monitor.tick()
    await runner.wait_all()
    msgs = [m.text for name, m in sess.sent[n0:] if name == 'SendMessage']
    stv = store.mon(vkey)
    ok(any('🔴' in m and 'у 2 из 3' in m for m in msgs) and stv['status'] == 'repairing' and stv['step'] == 'mask',
       f'третья проверка — тревога и первый шаг: Final Mask и порт: {stv.get("status")}, {[m[:60] for m in msgs]}')
    mj = store.job(stv['job'])
    ok(mj['status'] == 'done' and mj['data']['port'] == 8443 and mj['data']['final_mask'],
       f'шаг Final Mask + порт 8443 выполнен задачей по ноде: {mj["error"]}')
    await monitor.tick()  # задача шага завершилась — ждём
    await monitor.tick()
    ok(store.mon(vkey)['status'] == 'repairing' and store.mon(vkey)['step'] == 'mask', 'после шага ждём две проверки')
    made0 = set(astra.made)
    n_ask = len(sess.sent)
    await monitor.tick()  # не помогло — следующий шаг: новая нода, но покупка — только после подтверждения
    stv = store.mon(vkey)
    ok(stv['status'] == 'confirm' and stv['step'] == 'replace' and not stv.get('job') and set(astra.made) == made0
       and any('🟠' in m.text for name, m in sess.sent[n_ask:] if name == 'SendMessage'),
       f'режим «чинить сам»: перед покупкой новой ноды бот остановился и спросил: {stv}')
    st, plan = await wapi('monitor/replace-plan?tok=' + stv['tok'])
    ok(st == 200 and plan['step'] == 'replace' and plan['squads'] and plan['zones'], f'окно подтверждения: домены, тарифы и сквады панели: {plan}')
    st, js = await wapi('monitor/action', 'POST', {'tok': stv['tok'], 'action': 'confirm', 'zone': plan['zones'][0], 'idx': 1, 'squads': []})
    ok(st == 400 and 'сквад' in js['detail'] and set(astra.made) == made0, 'без сквада покупка не подтверждается')
    chosen = [plan['squads'][0]['uuid']]
    st, js = await wapi('monitor/action', 'POST', {'tok': stv['tok'], 'action': 'confirm', 'zone': plan['zones'][0], 'idx': 1, 'squads': chosen})
    stv = store.mon(vkey)
    ok(st == 200 and stv['step'] == 'replace' and stv['status'] == 'repairing', f'подтверждено — покупаю: {js}')
    await runner.wait_all()
    nj = store.job(stv['job'])
    ok(nj['status'] == 'done' and nj['data']['location'] == vd['location'] and nj['data']['replaces'] == victim['address']
       and len(set(astra.made) - made0) == 1 and astra.made[max(astra.made)]['idx'] == 1 and nj['data']['squads'] == chosen
       and nj['data']['domain'].endswith('.' + plan['zones'][0]),
       f'куплена и поставлена новая нода в той же локации — выбранными тарифом, доменом и сквадом: {nj["error"]}')
    n1 = len(sess.sent)
    await monitor.tick()
    msgs = [m.text for name, m in sess.sent[n1:] if name == 'SendMessage']
    async with BD.session() as s_:
        old_srv = await s_.get(BD.Server, int(vd['server_id']))
    ok(store.mon(vkey)['status'] == 'replaced' and not any(n['address'] == victim['address'] for n in world.nodes)
       and old_srv.status == 'deleted' and any('✅' in m and nj['data']['domain'] in m for m in msgs),
       f'старая нода убрана из панели, сервер удалён в bcloud: {[m[:80] for m in msgs]}')
    ok(store.mon(f'{pid}:{nj["data"]["domain"]}').get('status') == 'ok', 'новая нода сама попала в мониторинг и доступна')

    # режим «предлагать»: кнопки, лимит покупок, восстановление само
    await wapi(f'profiles/{pid}/monitor', 'POST', {'mon_mode': 'ask'})
    blocked.add(other['address'])
    n2 = len(sess.sent)
    for _ in range(3):
        await monitor.tick()
    okey = f'{pid}:{other["address"]}'
    alert = [m for name, m in sess.sent[n2:] if name == 'SendMessage' and '🔴' in m.text]
    ok(alert and 'mon:f:' in str(alert[0].reply_markup) and store.mon(okey)['status'] == 'down', 'режим «предлагать»: сообщение с кнопками')
    tok = store.mon(okey)['tok']
    st, js = await wapi('monitor/action', 'POST', {'tok': tok, 'action': 'replace'})
    ok(st == 400 and 'домен' in js['detail'], '«Сразу новая нода» без выбора домена и сквадов — не покупает')
    await tap(f'mon:r:{tok}')
    ok(store.mon(okey)['status'] == 'down', 'старая кнопка «Сразу новая нода» в чате ничего не покупает')
    st, js = await wapi('monitor/action', 'POST', {'tok': tok, 'action': 'replace', 'zone': plan['zones'][0], 'squads': chosen})
    msgs = [m.text for name, m in sess.sent[n2:] if name == 'SendMessage']
    ok(any('лимит покупок' in m for m in msgs) and store.mon(okey)['status'] == 'gave_up',
       f'лимит покупок за сутки соблюдается: {js}')
    await tap(f'mon:i:{tok}')
    ok(store.mon(okey)['status'] == 'ignored', 'кнопка «Не трогать» в чате')
    blocked.discard(other['address'])
    n3 = len(sess.sent)
    await monitor.tick()
    ok(store.mon(okey)['status'] == 'ignored', 'одна удачная проверка — ещё не «снова доступна»')
    await monitor.tick()
    ok(store.mon(okey)['status'] == 'ok' and any('🟢' in m.text for name, m in sess.sent[n3:] if name == 'SendMessage'),
       'нода ожила — сообщение и обычное состояние')
    # новая нода после установки: проверка из России на чекерах — итог в задаче
    oj = next((j for j in store.jobs(500) if j['data'].get('domain') == other['address'] and j['status'] == 'done'), None)
    if oj:
        monitor.ru_first = monitor.ru_every = 0
        monitor.expect(oj['id'])
        await asyncio.gather(*list(monitor._bg))
        st, ojv = await wapi(f'jobs/{oj["id"]}')
        ok(ojv['ru_check'] == 'ok' and 'проходит у' in ojv['ru_note'], f'новая нода проверена из России: {ojv.get("ru_check")} {ojv.get("ru_note")}')
    else:
        ok(False, 'задача ноды для проверки из России не найдена')

    # уведомления: выключены у ноды — проверка идёт, сообщений нет; у всей группы — так же
    oaddr = store.mon(okey)['addr']
    st, js = await wapi(f'profiles/{pid}/monitor/notify', 'POST', {'addr': oaddr, 'mute': True})
    ok(st == 200 and oaddr in js['mute'], 'уведомления ноды выключены')
    blocked.add(other['address'])
    n4 = len(sess.sent)
    for _ in range(3):
        await monitor.tick()
    blocked.discard(other['address'])
    for _ in range(2):  # «снова доступна» — после двух удачных проверок подряд
        await monitor.tick()
    ok(not any(('🔴' in m.text or '🟢' in m.text) and other['name'] in m.text for name, m in sess.sent[n4:] if name == 'SendMessage')
       and store.mon(okey)['status'] == 'ok', 'нода без уведомлений: упала и ожила молча')
    st, js = await wapi(f'profiles/{pid}/monitor/notify', 'POST', {'clear': True})
    ok(js['mute'] == [], 'уведомления всех нод включаются разом')
    st, js = await wapi(f'profiles/{pid}/monitor/notify', 'POST', {'quiet': True})
    mg = next(g for g in (await wapi('monitor'))[1]['groups'] if g['id'] == pid)
    ok(st == 200 and js['quiet'] and mg['mon_quiet'] and mg['mon_mute'] == [], 'уведомления группы выключены и видны в мониторинге')
    blocked.add(other['address'])
    n4 = len(sess.sent)
    for _ in range(3):
        await monitor.tick()
    blocked.discard(other['address'])
    for _ in range(2):  # «снова доступна» — после двух удачных проверок подряд
        await monitor.tick()
    ok(not any('🔴' in m.text or '🟢' in m.text for name, m in sess.sent[n4:] if name == 'SendMessage'), 'группа без уведомлений: молчит')
    await wapi(f'profiles/{pid}/monitor/notify', 'POST', {'quiet': False})
    # чекер, у которого не проходит ничего, не голосует (лежит его сеть)
    blocked |= {(h['address'], '192.0.2.52') for h in world.hosts} | {(other['address'], '192.0.2.51')}
    for _ in range(3):
        await monitor.tick()
    ok(store.mon(okey)['status'] == 'ok' and store.mon(okey)['data'] == 2, 'чекер без единой удачной проверки не считается')
    dead_checker.add('192.0.2.50')
    await monitor.tick()
    ok(store.checker(cids[0]).get('poll_error'), 'неответивший чекер помечен')
    st, js = await wapi(f'checkers/{cids[0]}', 'DELETE')
    ok(st == 200 and len(store.checkers()) == 2, 'чекер удалён')

    # чекеры общие: пользователь видит их без адресов и доступа, чужой не удалит
    st, mv = await vwapi('monitor')
    ok(st == 200 and {g['id'] for g in mv['groups']} <= {gid} and mv['checkers']
       and all(not c['mine'] and 'ip' not in c and 'log' not in c and 'ssh' not in c for c in mv['checkers']),
       f'пользователь видит общие чекеры без адресов и доступа и только свои группы: {mv["checkers"][:1]}')
    ok((await vwapi(f'checkers/{cids[1]}', 'DELETE'))[0] == 403 and len(store.checkers()) == 2, 'чужой чекер пользователь не удаляет')

    # ── автопилот: массовые действия, нагрузка, аренда, автообновление, утренняя сводка
    st, L = await wapi(f'profiles/{pid}/nodes')
    two = [x['uuid'] for x in L['nodes'] if x['has_ssh'] and not x['disabled']][:2]
    st, js = await wapi(f'profiles/{pid}/nodes/apply-many', 'POST', {'uuids': two, 'final_mask': True})
    await runner.wait_all()
    ok(st == 200 and len(js['ids']) == len(two) == 2 and all(store.job(i)['status'] == 'done' for i in js['ids']),
       f'Final Mask сразу на двух нодах: {js}')
    ok((await wapi(f'profiles/{pid}/nodes/apply-many', 'POST', {'uuids': two}))[0] == 400, 'массово: нечего менять — отказ')

    behaviour['load'] = 'high'
    n0 = len(sess.sent)
    for _ in range(3):
        await pilot.check_load()
    hotmsg = [m.text for name, m in sess.sent[n0:] if name == 'SendMessage' and '🥵' in m.text]
    ok(fakes_remote.load_calls and hotmsg and '95%' in hotmsg[0] and ('ещё одна нода' in hotmsg[0] or 'Ещё одна нода' in hotmsg[0]), f'высокая нагрузка ~45 минут — совет: {hotmsg[:1]}')
    st, L = await wapi(f'profiles/{pid}/nodes')
    ok(any(x['load'].get('hot') == ['cpu'] for x in L['nodes']), 'нагрузка видна в списке нод')
    behaviour['load'] = 'low'
    n0 = len(sess.sent)
    await pilot.check_load()
    ok(any('нагрузка спала' in m.text for name, m in sess.sent[n0:] if name == 'SendMessage'), 'нагрузка спала — сообщение')
    hn = next(x for x in L['nodes'] if x['load'].get('hot') == ['cpu'])
    # нагрузка из панели (Remnawave 2.2+): чаще и без SSH
    pn = next(n for n in world.nodes if n['uuid'] == hn['uuid'])
    pn['system'] = {'info': {'cpus': 2, 'memoryTotal': 4_000}, 'stats': {'memoryUsed': 1_000, 'memoryFree': 3_000, 'loadAvg': [0.5, 0.4, 0.3],
                                                                        'interface': {'rxBytesPerSec': 1_250_000, 'txBytesPerSec': 625_000}}}
    import time as _t0
    await pilot.panel_load(_t0.time() - 200)
    await pilot.panel_load()
    st, pd_ = await wapi(f'profiles/{pid}/nodes/{hn["uuid"]}')
    ok(st == 200 and pd_['load']['source'] == 'panel' and len(pd_['load']['hist']) == 2 and pd_['load']['cpu'] == 25
       and pd_['load']['rx'] == 10.0 and pd_['load']['hot'] == [], f'нагрузка из панели: {pd_["load"].get("source")}, {pd_["load"].get("cpu")}')
    del pn['system']
    store.set(f'ap:pload:{pid}:{hn["uuid"]}', '{}')
    st, nd = await wapi(f'profiles/{pid}/nodes/{hn["uuid"]}')
    ok(st == 200 and len(nd['load'].get('hist') or []) >= 4 and nd['load_on'] and 'hist' not in hn['load']
       and nd['load']['hist'][-1].get('cpu') is not None, f'история нагрузки ноды для графика: {nd.get("load", {}).get("hist", [])[-1:]}')

    st, rent = await wapi(f'profiles/{pid}/rent')
    ok(st == 200 and rent['servers'] and all(x['expires_at'] and x['auto_renew'] is not None for x in rent['servers']),
       f'аренда: серверы группы со сроком и автопродлением: {rent.get("servers", [])[:1]}')
    rs = rent['servers'][0]
    async with BD.session() as s_:
        await BD.change_balance(s_, 1, 100_000, 'admin_adjust')
    st, js = await wapi(f'profiles/{pid}/rent/{rs["id"]}/renew', 'POST', {})
    st2, rent2 = await wapi(f'profiles/{pid}/rent')
    ok(st == 200 and next(x for x in rent2['servers'] if x['id'] == rs['id'])['expires_at'] > rs['expires_at'], f'продление из бота: {js}')
    st, js = await wapi(f'profiles/{pid}/rent/{rs["id"]}/autorenew', 'POST', {'value': False})
    st2, rent2 = await wapi(f'profiles/{pid}/rent')
    ok(st == 200 and next(x for x in rent2['servers'] if x['id'] == rs['id'])['auto_renew'] is False, 'автопродление выключено из бота')
    ok((await wapi(f'profiles/{pid}/rent/999999/renew', 'POST', {}))[0] == 404, 'чужой сервер не продлить')
    st, js = await wapi(f'profiles/{pid}/auto', 'POST', {'renew': True, 'tz': 0})
    await pilot.check_rent()
    st2, rent2 = await wapi(f'profiles/{pid}/rent')
    ok(st == 200 and js['renew'] is True and all(x['auto_renew'] for x in rent2['servers']), 'автопилот сам включил автопродление серверам группы')

    import time as _tm
    hour = _tm.gmtime().tm_hour
    pilot._load_at = pilot._rent_at = _tm.time()  # замеры и аренду здесь не ждём — они проверены выше
    target = next(x for x in world.nodes if x['uuid'] == two[0])
    target['versions'] = {'node': '2.2.0', 'xray': '25.9.11'}  # как в Remnawave 2.2+
    tv = next(x for x in (await wapi(f'profiles/{pid}/nodes'))[1]['nodes'] if x['uuid'] == two[0])
    ok(tv['version'] == '2.2.0' and tv['xray'] == '25.9.11', f'версия ноды из versions (Remnawave 2.2+): {tv["version"]}')
    st, js = await wapi(f'profiles/{pid}/auto', 'POST', {'update': True, 'hour': hour, 'weekday': None, 'tz': 0})
    ok(st == 200 and js['update'] and js['hour'] == hour, 'автообновление включено')
    n0, u0 = len(sess.sent), len(fakes_remote.upgrades)
    for _ in range(3):
        await pilot.tick()
        await runner.wait_all()
    rep_ = [m.text for name, m in sess.sent[n0:] if name == 'SendMessage' and 'Автообновление' in m.text]
    ok(len(fakes_remote.upgrades) > u0 and fakes_remote.upgrades[-1][1] == '2.3.1' and rep_ and 'Обновлено: 1' in rep_[0],
       f'автообновление по расписанию: устаревшая нода обновлена, итог одним сообщением: {rep_[:1]}')
    ok(not any(name in ('SendMessage', 'EditMessageText') and 'обновление ноды до' in (getattr(m, 'text', '') or '')
               for name, m in sess.sent[n0:]), 'ночью ход задач в чат не пишется')
    await pilot.tick()
    ok(len([m for name, m in sess.sent[n0:] if name == 'SendMessage' and 'Автообновление' in m.text]) == 1, 'сегодня второй раз не запускается')

    st, js = await wapi('summary', 'POST', {'on': True, 'hour': hour, 'tz': 0})
    n0 = len(sess.sent)
    await pilot.tick()
    sm = [m for name, m in sess.sent[n0:] if name == 'SendMessage' and '<b>Сводка ·' in m.text]
    ok(st == 200 and js['on'] and sm and sm[0].chat_id == 1 and 'Онлайн' in sm[0].text and 'Связь с панелью' in sm[0].text and 'Основная' in await pilot.summary(1),
       f'утренняя сводка в назначенный час: {sm[0].text[:300] if sm else ""}')
    n0 = len(sess.sent)
    await pilot.tick()
    ok(not any('<b>Сводка ·' in m.text for name, m in sess.sent[n0:] if name == 'SendMessage'), 'сводка — раз в день')
    st, js = await wapi('summary/now', 'POST', {}, headers=HV)
    ok(st == 200 and any(m.chat_id == 77 and 'Сводка' in m.text and 'Основная' not in m.text
                         for name, m in sess.sent[-3:] if name == 'SendMessage'), 'сводка пользователю — только по его группам')

    # нагрузка сервера бота: администратору — в панели и в сводке, пользователю — нет
    st, hv = await wapi('host')
    ok(st == 200 and hv['now'].get('cores') and hv['level'] in ('ok', 'warn', 'bad') and 'mem' in hv['now'],
       f'нагрузка сервера бота: {dict(list(hv.get("now", {}).items())[:6])}')
    ok((await wapi('state'))[1]['host']['level'] == hv['level'] and (await wapi('state', headers=HV))[1]['host'] is None
       and (await wapi('host', headers=HV))[0] == 403, 'нагрузка сервера — только администратору')
    ok('Сервер бота' in await pilot.summary(1) and 'Сервер бота' not in await pilot.summary(77), 'строка о сервере бота — в сводке администратора')

    # Bobr Cloud не создал сервер: бот сам покупает второй раз; две неудачи — предложить другую конфигурацию
    runner.rebuy_wait = 0
    async with BD.session() as s_:
        bal0 = (await s_.get(BD.User, 1)).balance_kop
    st, dj = await wapi('domains/auto', 'POST', {'pid': pid, 'location': 'nl', 'count': 2})
    astra.fail_next, made0 = 1, len(astra.made)
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'location': 'nl', 'idx': 0, 'period': '1m', 'domains': dj['domains'][:1]})
    await runner.wait_all()
    rj = store.job(js['ids'][0])
    ok(rj['status'] == 'done' and len(astra.made) == made0 + 2 and rj['data'].get('create_tries') == 1,
       f'первая покупка не создалась — бот сам купил ещё раз и поставил ноду: {rj["status"]} {rj["error"]}')
    astra.fail_next, made0 = 2, len(astra.made)
    st, js = await wapi('deploy', 'POST', {'pid': pid, 'location': 'nl', 'idx': 0, 'period': '1m', 'domains': dj['domains'][1:2]})
    await runner.wait_all()
    fj = store.job(js['ids'][0])
    st, fv = await wapi(f'jobs/{fj["id"]}')
    ok(fj['status'] == 'failed' and 'дважды' in fj['error'] and len(astra.made) == made0 + 2 and fv['create_failed'] and fv['location'] == 'nl',
       f'две неудачи — ошибка с советом сменить конфигурацию или локацию: {fj["error"][:120]}')
    async with BD.session() as s_:
        bal1 = (await s_.get(BD.User, 1)).balance_kop
        paid = (await s_.get(BD.Server, rj['data']['server_id'])).period_paid_kop
    ok(bal0 - bal1 == paid > 0, f'за несозданные серверы деньги вернулись: списано только за удачный ({(bal0 - bal1) / 100:.0f} из {paid / 100:.0f} ₽)')

    # кошелёк: баланс своего аккаунта Bobr Cloud и пополнение
    st, wv = await wapi('wallet')
    ok(st == 200 and wv['balance_kop'] >= 0 and wv['providers'] == [] and wv['min_rub'] > 0, f'кошелёк: баланс и пределы: {wv}')
    st, js = await wapi('wallet/topup', 'POST', {'amount_rub': 500})
    ok(st == 400 and 'недоступна' in js.get('detail', ''), f'пополнение без платёжки — понятный отказ: {js}')

    class FakeYK:
        configured = True; enabled = True; calls = []
        async def create_payment(s, **kw):  # id платежа у провайдера уникален — как у ЮKassa
            s.calls.append(kw); n = len(s.calls)
            return {'id': f'yk-{n}', 'confirmation': {'confirmation_url': f'https://yoomoney.test/pay/{n}'}}
        async def close(s): pass
    bctx.yk = FakeYK()
    st, js = await wapi('wallet/topup', 'POST', {'amount_rub': 700})
    ok(st == 200 and js['url'].startswith('https://') and FakeYK.calls[-1]['metadata']['tg_id'] == 1, f'пополнение администратора — на аккаунт из настроек: {js}')
    st, js = await wapi('wallet/topup', 'POST', {'amount_rub': 300}, headers=HV)
    ok(st == 200 and FakeYK.calls[-1]['metadata']['tg_id'] == 77, f'пользователь пополняет только свой баланс: {st} {js}')
    ok((await wapi('wallet/topup', 'POST', {'amount_rub': 'x'}))[0] == 400 and (await wapi('wallet/topup', 'POST', {'amount_rub': 500, 'method_id': '1'}))[0] == 400,
       'кривая сумма или способ — отказ')
    st, wv = await wapi('wallet', headers=HV)
    ok(st == 200 and [x['code'] for x in wv['providers']] == ['yookassa'] and wv['account'] == 'ваш аккаунт', 'кошелёк пользователя — его аккаунт')

    # удалить ноду из панели: нода, её хосты и DNS; со входами через Россию — отказ
    st, L = await wapi(f'profiles/{pid}/nodes')
    relayed = {x['node_uuid'] for x in store.relays() if x['pid'] == pid}
    dv = next((x for x in L['nodes'] if x['uuid'] not in relayed and not x['busy']), None)
    if relayed:
        ok((await wapi(f'profiles/{pid}/nodes/{next(iter(relayed))}', 'DELETE'))[0] == 400, 'ноду со входом через Россию не удаляем')
    st, js = await wapi(f'profiles/{pid}/nodes/{dv["uuid"]}', 'DELETE')
    ok(st == 200 and js['ok'] and ('nodes', dv['uuid']) in world.deleted and all(n['uuid'] != dv['uuid'] for n in world.nodes),
       f'нода убрана из панели: {js.get("message")}')
    ok((await wapi(f'profiles/{pid}/nodes/{dv["uuid"]}', 'DELETE'))[0] == 404, 'второй раз — нода не найдена')

    out = await tap('m:jobs')
    ok('Задачи' in last(out), 'список задач')
    await tap(f'j:{jobs[0]["id"]}:log')
    ok(sess.sent[-2][0] == 'SendDocument', 'журнал отправляется файлом')

    await web.close()
    srv.shutdown()
    print(f'FAILS: {fails}')
    return fails


if __name__ == '__main__':
    sys.exit(1 if asyncio.run(main()) else 0)
