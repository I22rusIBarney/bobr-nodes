"""Вход в панель через обычный браузер — для пользователей, не для администраторов.

Включает и настраивает человек сам, только из Telegram: придумывает логин и пароль. При входе с нового браузера бот
спрашивает в Telegram «это вы?» (можно отключить); на случай, если Telegram недоступен, есть одноразовые запасные коды.
Администратор через сайт не входит никогда: за его доступом — root на всех серверах.

Хранится у пользователя в web:{id}: хеш пароля (scrypt), хеши запасных кодов и хеши ключей браузеров — сами пароль, коды
и ключи нигде не лежат. Роль проверяется на каждом запросе: закрыли доступ в боте — закрылся и сайт.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import json
import re
import secrets
import time

COOKIE = 'bn_web'
TTL = 30 * 86400          # «Запомнить» — браузер помним 30 дней
SHORT = 86400             # без «Запомнить» cookie живёт до закрытия браузера, а ключ — не дольше суток
WAIT = 5 * 60             # столько ждём ответа в Telegram
MAX_SESS, CODES = 10, 8
WINDOW, BY_IP, BY_LOGIN, ASKS = 900, 15, 30, 5   # за 15 минут: ошибок с одного IP, ошибок на один логин, вопросов в Telegram
LOGIN = re.compile(r'[a-z0-9][a-z0-9_.-]{2,31}', re.A)
_slow = asyncio.Semaphore(4)   # scrypt тяжёлый: перебором не должны занять весь процессор


class WebError(ValueError):
    pass


def _scrypt(pw: str, salt: bytes) -> str:
    return hashlib.scrypt(pw.encode()[:512], salt=salt, n=2 ** 14, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=32).hex()


def _sha(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


def norm_code(v) -> str:
    return re.sub(r'[^a-z0-9]', '', str(v or '').lower())


def device(ua: str) -> str:
    """«Chrome, Windows» из User-Agent."""
    ua = ua or ''
    b = next((n for k, n in (('YaBrowser', 'Яндекс Браузер'), ('Edg', 'Edge'), ('OPR/', 'Opera'), ('Firefox', 'Firefox'), ('FxiOS', 'Firefox'),
                             ('CriOS', 'Chrome'), ('Chrome', 'Chrome'), ('Safari', 'Safari')) if k in ua), 'Браузер')
    o = next((n for k, n in (('iPhone', 'iPhone'), ('iPad', 'iPad'), ('Android', 'Android'), ('Windows', 'Windows'), ('Mac OS', 'Mac'), ('Linux', 'Linux')) if k in ua), '')
    return f'{b}, {o}' if o else b


class WebLogin:
    def __init__(self, store, access, notifier=None, public_url: str = '', web_domain: str = ''):
        self.store, self.access, self.notifier = store, access, notifier
        self.domain = web_domain.strip().lower()     # отдельный адрес сайта (bnodes web …); пусто — сайт на адресе бота, /web
        self.url = f'https://{self.domain}' if self.domain else public_url.rstrip('/') + '/web'
        self.pending: dict[str, dict] = {}       # вход ждёт ответа в Telegram
        self.bad: dict[str, list[float]] = {}    # ошибки и вопросы: ключ → когда
        self.swept = 0.0

    # ── хранение ──
    def get(self, uid) -> dict:
        try:
            return json.loads(self.store.get(f'web:{uid}') or '{}')
        except ValueError:
            return {}

    def put(self, uid, d: dict) -> None:
        self.store.set(f'web:{uid}', json.dumps(d, ensure_ascii=False) if d else '')

    def here(self, host: str) -> bool:
        """Открыт ли сайт на этом адресе: если у него свой домен, то только там."""
        return not self.domain or host.rsplit(':', 1)[0].lower() == self.domain

    @property
    def allowed(self) -> bool:
        return self.store.get('web_login') != '0'

    def allow(self, on: bool) -> None:
        self.store.set('web_login', '1' if on else '0')
        if not on:
            self.pending.clear()
            for u in self.store.users():
                if d := self.get(u['tg_id']):
                    self.put(u['tg_id'], {**d, 'sess': []})

    def live(self, d: dict, now: float | None = None) -> list[dict]:
        now = now or time.time()
        return [s for s in d.get('sess') or [] if s['at'] > now - s.get('ttl', TTL)]

    def sweep(self) -> None:
        """Раз в сутки стираем закончившиеся входы: IP и браузер дольше срока не храним."""
        now = time.time()
        if now - self.swept < 86400:
            return
        self.swept = now
        for u in self.store.users():
            d = self.get(u['tg_id'])
            if d.get('sess') and len(live := self.live(d, now)) != len(d['sess']):
                self.put(u['tg_id'], {**d, 'sess': live})

    def view(self, uid, cur: str = '') -> dict:
        d = self.get(uid)
        return {'allowed': self.allowed, 'on': bool(d.get('hash')), 'login': d.get('login') or '', 'confirm': d.get('confirm', True),
                'url': self.url, 'codes_left': len(d.get('codes') or []),
                'sessions': [{'id': s['h'][:12], 'name': s['name'], 'ip': s['ip'], 'at': s['at'], 'seen': s['seen'], 'cur': s['h'] == cur}
                             for s in sorted(self.live(d), key=lambda s: -s['seen'])]}

    def people(self) -> list[dict]:
        """Кто включил вход через браузер — администратору."""
        out = []
        for u in self.store.users():
            d = self.get(u['tg_id'])
            if d.get('hash'):
                live = self.live(d)
                out.append({'tg_id': u['tg_id'], 'first_name': u.get('first_name') or '', 'username': u.get('username') or '', 'confirm': d.get('confirm', True),
                            'devices': len(live), 'seen': max((s['seen'] for s in live), default=0)})
        return out

    # ── настройка из Telegram ──
    async def setup(self, uid: int, login: str, password: str, confirm: bool) -> dict:
        """Включить или поменять. Пустой пароль — оставить прежний. Новый пароль закрывает все браузеры."""
        if self.access.is_admin(uid):
            raise WebError('Администратор входит только через Telegram')
        if not self.allowed:
            raise WebError('Администратор выключил вход через браузер')
        login = str(login or '').strip().lower()
        if not LOGIN.fullmatch(login):
            raise WebError('Логин: от 3 до 32 символов — латинские буквы, цифры, точка, дефис или подчёркивание')
        d = self.get(uid)
        if not password and not d.get('hash'):
            raise WebError('Придумайте пароль')
        new = {}
        if password:
            if len(password) < 10 or len(password) > 200:
                raise WebError('Пароль: от 10 символов')
            if login in password.lower() or len(set(password)) < 5:
                raise WebError('Пароль слишком простой: он не должен содержать логин или состоять из пары повторяющихся символов')
            salt = secrets.token_bytes(16)
            async with _slow:
                new = {'salt': salt.hex(), 'hash': await asyncio.to_thread(_scrypt, password, salt), 'sess': []}
        if any(self.get(u['tg_id']).get('login') == login for u in self.store.users() if int(u['tg_id']) != int(uid)):
            raise WebError('Этот логин занят, придумайте другой')
        d = {**self.get(uid), 'login': login, 'confirm': bool(confirm), **new}
        out = {}
        if not d.get('codes') and not d.get('had'):
            out['codes'], d = self._codes(d)
        self.put(uid, d)
        if new:
            self.pending = {k: x for k, x in self.pending.items() if x['uid'] != int(uid)}
        return {**self.view(uid), **out}

    @staticmethod
    def _codes(d: dict) -> tuple[list[str], dict]:
        abc = 'abcdefghjkmnpqrstuvwxyz23456789'
        codes = [''.join(secrets.choice(abc) for _ in range(10)) for _ in range(CODES)]
        return [f'{c[:5]}-{c[5:]}' for c in codes], {**d, 'codes': [_sha(c) for c in codes], 'had': True}

    def new_codes(self, uid: int) -> dict:
        d = self.get(uid)
        if not d.get('hash'):
            raise WebError('Сначала включите вход через браузер')
        codes, d = self._codes(d)
        self.put(uid, d)
        return {**self.view(uid), 'codes': codes}

    def off(self, uid: int) -> None:
        self.put(uid, {})
        self.pending = {k: x for k, x in self.pending.items() if x['uid'] != int(uid)}

    def drop(self, uid: int, sid: str = '') -> None:
        """Закрыть один браузер или все."""
        d = self.get(uid)
        if d:
            self.put(uid, {**d, 'sess': [s for s in d.get('sess') or [] if sid and s['h'][:12] != sid]})

    # ── ограничение попыток ──
    def _hits(self, key: str) -> int:
        now = time.time()
        rows = [t for t in self.bad.get(key, []) if t > now - WINDOW]
        self.bad[key] = rows
        return len(rows)

    def _hit(self, *keys: str) -> None:
        now = time.time()
        if len(self.bad) > 5000:
            self.bad = {k: v for k, v in self.bad.items() if v and v[-1] > now - WINDOW}
        for k in keys:
            self.bad.setdefault(k, []).append(now)

    # ── вход ──
    def _open(self, uid: int, ua: str, ip: str, keep: bool) -> str:
        now, raw = time.time(), secrets.token_urlsafe(32)
        d = self.get(uid)
        sess = sorted(self.live(d), key=lambda s: s['seen'])[-(MAX_SESS - 1):]
        self.put(uid, {**d, 'sess': [*sess, {'h': _sha(raw), 'at': now, 'seen': now, 'name': device(ua), 'ip': ip, 'ttl': TTL if keep else SHORT}]})
        from . import audit
        audit.log(self.store, uid, 'web.login', f'Вошёл через браузер: {device(ua)}, {ip}', who=audit.who_of(self.store.user(uid) or {}))
        return f'{uid}.{raw}'

    async def login(self, login: str, password: str, code: str, ip: str, ua: str, keep: bool = False) -> dict:
        """{state: ok, cookie, keep} | {state: confirm, id, sent}. keep — помнить браузер 30 дней."""
        self.sweep()
        login = str(login or '').strip().lower()[:64]
        if not self.allowed:
            raise WebError('Вход через браузер выключен администратором')
        ki, kl = 'ip:' + ip, 'login:' + _sha(login)[:16]
        if self._hits(ki) >= BY_IP or self._hits(kl) >= BY_LOGIN:
            raise WebError('Слишком много попыток. Подождите 15 минут или откройте панель из Telegram')
        self._hit(ki, kl)   # считаем заранее: одновременные попытки тоже в счёт
        u = next((u for u in self.store.users() if login and self.get(u['tg_id']).get('login') == login), None)
        d = self.get(u['tg_id']) if u else {}
        salt = bytes.fromhex(d['salt']) if d.get('hash') else b'0' * 16
        async with _slow:   # и для несуществующего логина: по времени ответа не узнать, есть ли он
            got = await asyncio.to_thread(_scrypt, str(password or ''), salt)
        uid = int(u['tg_id']) if u else 0
        if not d.get('hash') or not hmac.compare_digest(got, d['hash']) or self.access.role(uid) not in ('member', 'paused'):
            raise WebError('Неверный логин или пароль')
        d = self.get(uid)
        if d.get('hash') is None or not hmac.compare_digest(got, d['hash']):   # пароль сменили, пока считали
            raise WebError('Неверный логин или пароль')
        if norm_code(code):
            h = _sha(norm_code(code))
            if h not in (d.get('codes') or []):
                raise WebError('Запасной код не подошёл или уже использован')
            self.put(uid, {**d, 'codes': [c for c in d['codes'] if c != h]})
        elif d.get('confirm', True):
            res = await self._ask(uid, ip, ua, keep)
            self._forgive(ki, kl)
            return res
        self._forgive(ki, kl)
        cookie = self._open(uid, ua, ip, keep)
        await self._tell(uid, f'🔐 <b>Вход через браузер</b>\n{html.escape(device(ua))} · {html.escape(ip)}'
                              + ('\nПо запасному коду.' if norm_code(code) else '') + '\nНе вы? Закройте браузеры и смените пароль: «Настройки → Вход через браузер».')
        return {'state': 'ok', 'cookie': cookie, 'keep': keep}

    def _forgive(self, *keys: str) -> None:
        for k in keys:
            if self.bad.get(k):
                self.bad[k].pop()

    async def _ask(self, uid: int, ip: str, ua: str, keep: bool) -> dict:
        if self._hits(f'ask:{uid}') >= ASKS:
            raise WebError('Слишком много запросов на вход. Подождите 15 минут или войдите по запасному коду')
        self._hit(f'ask:{uid}')
        now = time.time()
        self.pending = {k: x for k, x in self.pending.items() if x['at'] > now - WAIT}
        pid, btn = secrets.token_urlsafe(24), secrets.token_hex(6)   # на кнопке — другой номер: по нему браузер не войдёт
        self.pending[pid] = {'uid': uid, 'ip': ip, 'ua': ua, 'at': now, 'state': 'wait', 'btn': btn, 'keep': keep}
        from aiogram.types import InlineKeyboardButton as B
        from aiogram.types import InlineKeyboardMarkup
        mk = InlineKeyboardMarkup(inline_keyboard=[[B(text='✅ Да, это я', callback_data=f'wl:y:{btn}'), B(text='⛔ Не я', callback_data=f'wl:n:{btn}')]])
        sent = await self._tell(uid, f'🔐 <b>Вход в панель через браузер. Это вы?</b>\n{html.escape(device(ua))} · {html.escape(ip)}\n\n'
                                     'Кто-то ввёл ваш логин и пароль. Если вы сейчас не входите — нажмите «Не я».', mk)
        return {'state': 'confirm', 'id': pid, 'sent': sent}

    async def _tell(self, uid: int, text: str, markup=None) -> bool:
        if self.notifier is None:
            return False
        return bool(await self.notifier.emit('security.web', text, to=[uid], markup=markup, ask=markup is not None))

    def answer(self, uid: int, btn: str, yes: bool) -> str:
        """Нажали кнопку в Telegram."""
        x = next((x for x in self.pending.values() if x['btn'] == btn and x['uid'] == int(uid)), None)
        if not x or x['at'] < time.time() - WAIT or x['state'] != 'wait':
            return '❌ Запрос устарел. Войдите на сайте ещё раз'
        x['state'] = 'ok' if yes else 'no'
        return '✅ Вход разрешён, вернитесь в браузер' if yes else ('⛔ Вход отклонён. Пароль знает кто-то ещё — смените его: «Настройки → Вход через браузер»')

    def poll(self, pid: str) -> dict:
        x = self.pending.get(pid)
        if not x or x['at'] < time.time() - WAIT:
            self.pending.pop(pid, None)
            return {'state': 'expired'}
        if x['state'] == 'wait':
            return {'state': 'wait'}
        self.pending.pop(pid, None)
        if x['state'] == 'no' or not self.allowed or self.access.role(x['uid']) not in ('member', 'paused') or not self.get(x['uid']).get('hash'):
            return {'state': 'denied'}
        return {'state': 'ok', 'cookie': self._open(x['uid'], x['ua'], x['ip'], x['keep']), 'keep': x['keep']}

    # ── каждый запрос ──
    def who(self, cookie: str) -> tuple[dict, str] | None:
        """(пользователь, хеш ключа) по cookie браузера; None — входа нет."""
        self.sweep()
        uid, _, raw = (cookie or '').partition('.')
        if not raw or not re.fullmatch(r'\d{1,20}', uid, re.A) or not self.allowed or self.access.is_admin(int(uid)):
            return None
        d, h, now = self.get(uid), _sha(raw), time.time()
        s = next((s for s in self.live(d, now) if hmac.compare_digest(s['h'], h)), None)
        u = self.store.user(int(uid)) if s and d.get('hash') else None
        if not u:
            return None
        if now - s['seen'] > 3600:
            s['seen'] = now
            self.put(uid, d)
        return {'id': int(uid), 'username': u.get('username') or '', 'first_name': u.get('first_name') or ''}, h
