"""Вход через браузер: только пользователи, подтверждение в Telegram, запасные коды, ограничение попыток, отзыв."""
import asyncio
import json

import pytest

from bot import weblogin as wl
from bot.access import Access
from bot.notify import Notifier
from bot.runner import Runner
from bot.store import Store
from tests.test_tenant_guard import ADMIN, init_data

ANN, BOB, PW = 501, 502, 'Kedr-les-2027'


class Bot:
    def __init__(self):
        self.sent, self.dead = [], False

    async def send_message(self, uid, text, reply_markup=None, **k):
        if self.dead:
            raise RuntimeError('заблокирован')
        self.sent.append((uid, text, reply_markup))

    def btn(self, i=0):
        return self.sent[-1][2].inline_keyboard[0][i].callback_data


def site(tmp_path, fn):
    from aiohttp import CookieJar
    from aiohttp.test_utils import TestClient, TestServer

    from bot.web import build_web
    store = Store(tmp_path / 'b.db')
    for u, n in ((ANN, 'ann'), (BOB, 'bob')):
        store.save_user({'tg_id': u, 'username': n, 'first_name': n.title()})
    acc, bot = Access(store, {ADMIN}), Bot()
    W = wl.WebLogin(store, acc, Notifier(store, bot, acc), 'https://n.example.com')

    async def go():
        app = build_web(store, Runner(store, None, tmp_path / 'logs'), '42:TEST', {ADMIN}, access=acc, data_dir=tmp_path, weblogin=W)
        c = TestClient(TestServer(app), cookie_jar=CookieJar(unsafe=True))
        await c.start_server()

        async def tg(uid, m, path, body=None):
            r = await c.request(m, path, json=body, headers={'X-Init-Data': init_data(uid)})
            return r.status, await r.json()

        async def br(m, path, body=None, cookie='', h=None):
            r = await c.request(m, path, json=body, headers={'X-Web': '1', 'User-Agent': 'Mozilla/5.0 (Windows NT 10.0) Chrome/140', **({'Cookie': 'bn_web=' + cookie} if cookie else {}), **(h or {})})
            return r.status, await r.json(), r.headers.get('Set-Cookie', '')
        try:
            await fn(store, W, bot, tg, br)
        finally:
            await c.close()
    asyncio.run(go())


ck = lambda s: s.split('bn_web=')[1].split(';')[0].strip('"')  # noqa: E731
on = {'login': 'Ann', 'password': PW, 'confirm': True}


def test_flow(tmp_path):
    async def fn(store, W, bot, tg, br):
        assert (await br('GET', '/api/state'))[0] == 401
        s, d = await tg(ANN, 'POST', '/api/web', {**on, 'password': 'short'})
        assert s == 400
        assert (await tg(ANN, 'POST', '/api/web', {**on, 'password': 'ann-ann-ann-1'}))[0] == 400
        s, d = await tg(ANN, 'POST', '/api/web', on)
        assert s == 200 and len(d['codes']) == 8 and d['login'] == 'ann'
        raw = store.get(f'web:{ANN}')
        assert PW not in raw and not any(c.replace('-', '') in raw for c in d['codes'])
        codes = d['codes']
        assert 'занят' in (await tg(BOB, 'POST', '/api/web', on))[1]['detail']
        # неверный пароль и незнакомый логин — один и тот же ответ
        a, b = (await br('POST', '/api/web/login', {'login': 'ann', 'password': 'x' * 12}))[1], (await br('POST', '/api/web/login', {'login': 'zzz', 'password': PW}))[1]
        assert a == b and not bot.sent
        s, d, c = await br('POST', '/api/web/login', {'login': 'ANN', 'password': PW})
        assert d['state'] == 'confirm' and d['sent'] and not c and bot.sent[-1][0] == ANN and 'Chrome, Windows' in bot.sent[-1][1]
        btn = bot.btn()
        assert d['id'] not in btn and btn.split(':')[2] not in json.dumps(d)
        assert (await br('GET', '/api/web/login/' + d['id']))[1] == {'state': 'wait'}
        assert W.answer(BOB, btn[5:], True).startswith('❌')                # чужую кнопку не нажать
        assert W.answer(ANN, btn[5:], True).startswith('✅')
        s, r, c = await br('GET', '/api/web/login/' + d['id'])
        assert r == {'state': 'ok'} and 'HttpOnly' in c and 'Secure' in c and 'SameSite=Lax' in c
        assert (await br('GET', '/api/web/login/' + d['id']))[1]['state'] == 'expired'   # второй раз тем же номером — нельзя
        cookie = ck(c)
        assert cookie.split('.')[1] not in store.get(f'web:{ANN}')
        s, st, _ = await br('GET', '/api/state', cookie=cookie)
        assert s == 200 and st['role'] == 'member' and st['me_id'] == ANN
        assert (await br('GET', '/api/state', cookie=cookie, h={'X-Web': '0'}))[0] == 403   # без своего заголовка cookie не действует
        assert (await br('GET', '/api/users', cookie=cookie))[0] == 403                     # права обычные
        for m, p in (('POST', '/api/web'), ('DELETE', '/api/web'), ('POST', '/api/web/codes'), ('POST', '/api/lux/key')):
            assert (await br(m, p, {'key': ''}, cookie=cookie))[0] == 403, p                # вход и ключи — только из Telegram
        assert (await br('GET', '/api/state', cookie=f'{BOB}.{cookie.split(".")[1]}'))[0] == 401
        assert (await br('GET', '/api/state', cookie=f'{ADMIN}.{cookie.split(".")[1]}'))[0] == 401
        # запасной код: один раз
        ok = await br('POST', '/api/web/login', {'login': 'ann', 'password': PW, 'code': codes[0].upper()})
        assert ok[1]['state'] == 'ok' and ck(ok[2])
        assert (await br('POST', '/api/web/login', {'login': 'ann', 'password': PW, 'code': codes[0]}))[0] == 400
        v = (await tg(ANN, 'GET', '/api/web'))[1]
        assert len(v['sessions']) == 2 and v['codes_left'] == 7 and 'hash' not in json.dumps(v)
        # выход, смена пароля, закрытие доступа
        assert (await br('POST', '/api/web/logout', {}, cookie=ck(ok[2])))[0] == 200
        assert (await br('GET', '/api/state', cookie=ck(ok[2])))[0] == 401 and (await br('GET', '/api/state', cookie=cookie))[0] == 200
        store.save_user({**store.user(ANN), 'blocked': True})
        assert (await br('GET', '/api/state', cookie=cookie))[0] == 401
        store.save_user({**store.user(ANN), 'blocked': False})
        assert (await br('GET', '/api/state', cookie=cookie))[0] == 200
        await tg(ANN, 'POST', '/api/web', {**on, 'password': PW + '!'})
        assert (await br('GET', '/api/state', cookie=cookie))[0] == 401
        log = (await tg(ADMIN, 'GET', '/api/audit'))[1]
        assert 'Вошёл через браузер' in json.dumps(log, ensure_ascii=False) and PW not in json.dumps(log)
    site(tmp_path, fn)


def test_denied_and_limits(tmp_path):
    async def fn(store, W, bot, tg, br):
        await tg(ANN, 'POST', '/api/web', on)
        d = (await br('POST', '/api/web/login', {'login': 'ann', 'password': PW}))[1]
        assert W.answer(ANN, bot.btn(1)[5:], False).startswith('⛔')
        assert (await br('GET', '/api/web/login/' + d['id']))[1]['state'] == 'denied'
        # уведомления отключены и спокойный режим — вопрос всё равно приходит
        await tg(ANN, 'POST', '/api/notify/prefs', {'types': {'security.web': 'off'}, 'calm': True})
        n = len(bot.sent)
        assert (await br('POST', '/api/web/login', {'login': 'ann', 'password': PW}))[1]['sent'] and len(bot.sent) == n + 1
        bot.dead = True
        assert (await br('POST', '/api/web/login', {'login': 'ann', 'password': PW}))[1]['sent'] is False
        for _ in range(2):
            await br('POST', '/api/web/login', {'login': 'ann', 'password': PW})
        assert 'много запросов' in (await br('POST', '/api/web/login', {'login': 'ann', 'password': PW}))[1]['detail']   # не заваливаем вопросами
        res = await asyncio.gather(*(br('POST', '/api/web/login', {'login': 'ann', 'password': f'bad{i}'}) for i in range(25)))
        assert sum('много попыток' in r[1]['detail'] for r in res) >= 10
    site(tmp_path, fn)


def test_admin_never(tmp_path):
    async def fn(store, W, bot, tg, br):
        assert (await tg(ADMIN, 'POST', '/api/web', on))[0] == 400
        await tg(ANN, 'POST', '/api/web', {**on, 'confirm': False})
        c = ck((await br('POST', '/api/web/login', {'login': 'ann', 'password': PW}))[2])      # без подтверждения — сразу, но с сообщением
        assert 'Вход через браузер' in bot.sent[-1][1] and (await br('GET', '/api/state', cookie=c))[0] == 200
        W.access.admins.add(ANN)                                                               # стал администратором — сайт закрылся
        assert (await br('GET', '/api/state', cookie=c))[0] == 401
        assert (await br('POST', '/api/web/login', {'login': 'ann', 'password': PW}))[0] == 400
        W.access.admins.discard(ANN)
        s, d = await tg(ADMIN, 'GET', '/api/web')
        assert d['admin'] and [p['tg_id'] for p in d['people']] == [ANN] and 'hash' not in json.dumps(d)
        assert (await tg(ANN, 'POST', '/api/web/allow', {'on': True}))[0] == 403
        assert (await tg(ADMIN, 'POST', '/api/web/allow', {'on': False}))[1]['allowed'] is False
        assert (await br('GET', '/api/state', cookie=c))[0] == 401 and (await br('POST', '/api/web/login', {'login': 'ann', 'password': PW}))[0] == 400
        await tg(ADMIN, 'POST', '/api/web/allow', {'on': True})
        assert (await br('GET', '/api/state', cookie=c))[0] == 401                             # прежние браузеры не оживают
        await tg(ADMIN, 'DELETE', f'/api/users/{ANN}')
        assert not store.get(f'web:{ANN}')
    site(tmp_path, fn)


@pytest.mark.parametrize('ua,name', [('Mozilla/5.0 (iPhone; CPU iPhone OS 18) Version/18 Safari/604', 'Safari, iPhone'), ('x Windows Chrome/1 YaBrowser/2', 'Яндекс Браузер, Windows'), ('', 'Браузер')])
def test_device(ua, name):
    assert wl.device(ua) == name


def test_page_without_telegram(tmp_path):
    from aiohttp.test_utils import TestClient, TestServer

    from bot.web import build_web
    store = Store(tmp_path / 'b.db')

    async def go():
        c = TestClient(TestServer(build_web(store, Runner(store, None, tmp_path), '42:TEST', {ADMIN}, access=Access(store, {ADMIN}), data_dir=tmp_path)))
        await c.start_server()
        a, b = await (await c.get('/app')).text(), await c.get('/')
        t = await b.text()
        assert 'telegram.org' in a and 'data-web' not in a and 'telegram.org' not in t and 'data-web="1"' in t and b.headers['X-Frame-Options'] == 'DENY'
        assert 'app-login.js?v=' in t and 'app-core.js' not in t                 # чужому — только экран входа, без кода панели
        store.save_user({'tg_id': ANN, 'username': 'ann', 'first_name': 'Ann'})
        W = wl.WebLogin(store, Access(store, {ADMIN}))
        await W.setup(ANN, 'ann', PW, False)
        key = (await W.login('ann', PW, '', '1.1.1.1', ''))['cookie']
        r = await c.get('/web', headers={'Cookie': 'bn_web=' + key})
        t = await r.text()
        assert 'app-core.js?v=' in t and 'data-web="1"' in t and 'telegram.org' not in t and r.headers['Cache-Control'] == 'no-store'
        for f in ('app-login.js', 'app-login.css', 'app-beaver.js', 'favicon.ico', 'app.webmanifest', 'app-icon-180.png', 'app-icon-192.png', 'app-icon-512.png', 'app-icon-mask.png', 'manrope-cyr.woff2', 'manrope-lat.woff2'):
            assert (await c.get('/static/' + f)).status == 200, f
        await c.close()
    asyncio.run(go())


def test_own_domain(tmp_path):
    """Сайт на своём адресе: только там, в корне; у бота остаётся только панель для Telegram."""
    from aiohttp.test_utils import TestClient, TestServer

    from bot.web import build_web
    store = Store(tmp_path / 'b.db')
    store.save_user({'tg_id': ANN, 'username': 'ann', 'first_name': 'Ann'})
    acc = Access(store, {ADMIN})
    W = wl.WebLogin(store, acc, None, 'https://ugly.example.com', 'my.example.com')

    async def go():
        c = TestClient(TestServer(build_web(store, Runner(store, None, tmp_path), '42:TEST', {ADMIN}, 'https://ugly.example.com', access=acc, data_dir=tmp_path, weblogin=W)))
        await c.start_server()

        async def get(path, host, **h):
            return await c.get(path, headers={'Host': host, **h}, allow_redirects=False)
        await W.setup(ANN, 'ann', PW, False)
        site, bot_ = 'my.example.com', 'ugly.example.com'
        r = await get('/', site)
        t = await r.text()
        assert r.status == 200 and 'app-login.js' in t and 'ugly' not in t and 'telegram.org' not in t and r.headers['X-Frame-Options'] == 'DENY'
        for p in ('/web', '/app'):
            assert (await get(p, site)).headers['Location'] == '/'
        for p in ('/', '/web'):
            assert (await get(p, bot_)).headers['Location'] == 'https://my.example.com'
        a = await (await get('/app', bot_)).text()
        assert 'telegram.org' in a and 'app-core.js' in a                        # бот в Telegram — как раньше
        assert (await (await get('/static/app.webmanifest', site)).json(content_type=None))['start_url'] == '/'
        post = lambda host: c.post('/api/web/login', json={'login': 'ann', 'password': PW}, headers={'Host': host, 'X-Web': '1'})  # noqa: E731
        assert (await post(bot_)).status == 401                                  # через прежний адрес не войти
        r = await post(site)
        assert r.status == 200
        key = 'bn_web=' + ck(r.headers['Set-Cookie'])
        assert 'app-core.js' in await (await get('/', site, Cookie=key)).text()
        assert (await get('/api/state', site, **{'X-Web': '1', 'Cookie': key})).status == 200
        assert (await get('/api/state', bot_, **{'X-Web': '1', 'Cookie': key})).status == 401
        assert (await get('/api/state', bot_, **{'X-Init-Data': init_data(ANN)})).status == 200
        assert W.view(ANN)['url'] == 'https://my.example.com' and wl.WebLogin(store, acc, None, 'https://ugly.example.com').view(ANN)['url'].endswith('/web')
        await c.close()
    asyncio.run(go())


def test_remember(tmp_path):
    """Без галочки — cookie до закрытия браузера и ключ на сутки; с галочкой — 30 дней. Просроченное стирается."""
    async def fn(store, W, bot, tg, br):
        import time
        await tg(ANN, 'POST', '/api/web', {**on, 'confirm': False})
        a = (await br('POST', '/api/web/login', {'login': 'ann', 'password': PW}))[2]
        b = (await br('POST', '/api/web/login', {'login': 'ann', 'password': PW, 'keep': True}))[2]
        assert 'Max-Age' not in a and 'Max-Age=2592000' in b
        await tg(ANN, 'POST', '/api/web', {**on, 'password': '', 'confirm': True})
        d = (await br('POST', '/api/web/login', {'login': 'ann', 'password': PW, 'keep': True}))[1]
        W.answer(ANN, bot.btn()[5:], True)
        assert 'Max-Age=2592000' in (await br('GET', '/api/web/login/' + d['id']))[2]          # выбор переживает подтверждение
        d = W.get(ANN)
        W.put(ANN, {**d, 'sess': [{**s, 'at': time.time() - 2 * 86400} for s in d['sess']]})
        assert (await br('GET', '/api/state', cookie=ck(a)))[0] == 401 and (await br('GET', '/api/state', cookie=ck(b)))[0] == 200
        W.swept = 0
        W.sweep()
        assert len(W.get(ANN)['sess']) == 2
    site(tmp_path, fn)


def test_privacy_page(tmp_path):
    """Страница открыта без входа, а сроки на ней — те же, что в коде."""
    from pathlib import Path

    from bot import activity
    text = (Path(__file__).parent.parent / 'web/privacy.html').read_text(encoding='utf-8')
    assert wl.TTL == 30 * 86400 and wl.SHORT == 86400 and max(activity.DAYS) == 30 and 'До 30 дней, а без галочки «Запомнить» до суток' in text
    src = (Path(__file__).parent.parent / 'bot/store.py').read_text(encoding='utf-8')
    assert 'FROM audit WHERE ts < ? OR id <= ?\', (time.time() - 365 * 86400' in src and 'FROM events WHERE ts < ? OR id <= ?\', (time.time() - 30 * 86400' in src

    async def fn(store, W, bot, tg, br):
        pass
    site(tmp_path, fn)
