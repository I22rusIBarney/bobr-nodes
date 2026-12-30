"""Telegram-чат: меню с кнопкой веб-админки, быстрый мастер развёртывания, задачи и их ход.
Настройки и группы — в веб-админке (bot/web.py)."""
from __future__ import annotations

import asyncio
import html
import logging

from aiogram import BaseMiddleware, F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo

from . import cards, menu, services as svc
from .access import INVITE_PREFIX, Access, uname
from .bcloud import BcloudError
from .guard import CONFIRM
from .pcache import CACHE
from .runner import SERVICE_KINDS, STATUS_ICON, Runner, job_text
from .store import ACTIVE, Store

log = logging.getLogger(__name__)
router = Router()


# ───────────────────────── доступ ─────────────────────────

def invite_token(text: str | None) -> str:
    """Токен из «/start inv_…» — так Telegram передаёт ссылку-приглашение t.me/<бот>?start=inv_…"""
    parts = (text or '').split()
    if len(parts) == 2 and parts[0].split('@')[0] == '/start' and parts[1].startswith(INVITE_PREFIX):
        return parts[1][len(INVITE_PREFIX):][:64]
    return ''


class AdminOnly(BaseMiddleware):
    """Доступ к боту: администраторы (ADMIN_IDS) и приглашённые пользователи. Ссылка-приглашение открывает доступ.
    В обработчики передаются role ('admin' | 'member'), uid и username."""
    def __init__(self, admins: set[int], access: Access | None = None):
        self.admins, self.access = set(admins), access

    async def __call__(self, handler, event, data):
        user = data.get('event_from_user')
        uid = user.id if user else 0
        role = 'admin' if uid in self.admins else (self.access.role(uid) if self.access and uid else None)
        if role is None and self.access and isinstance(event, Message) and invite_token(event.text):
            good, text = self.access.redeem(invite_token(event.text), user)
            if not good:
                await event.answer('❌ ' + text)
                return None
            role = 'member'
            await event.answer('✅ ' + text + ' Группы, которые администратор завёл для вас, уже здесь; '
                               'свою панель можно добавить в «Панели управления».')
            bot = data.get('bot')
            who = html.escape(f'@{user.username}' if user.username else (user.full_name or str(uid)))
            for a in sorted(self.admins):
                try:
                    await bot.send_message(a, f'🎟️ По приглашению вошёл {who} (<code>{uid}</code>).', parse_mode='HTML')
                except Exception:  # noqa: BLE001 — сообщение админу не обязательно
                    pass
        if role is None:
            if isinstance(event, Message):
                await event.answer('Этот бот работает по приглашениям. Попросите ссылку у администратора.')
            elif isinstance(event, CallbackQuery):
                await event.answer('Нет доступа', show_alert=True)
            return None
        if role == 'member':
            self.access.touch(user)
        if role == 'paused':  # подписка на паузе: только оплата и пополнение
            if isinstance(event, CallbackQuery) and (event.data or '').startswith(('bill:', 'wl:')):
                data.update(role=role, uid=uid, username=uname(user) if user else '')
                return await handler(event, data)
            if isinstance(event, CallbackQuery):
                await event.answer('Доступ на паузе — продлите подписку', show_alert=True)
                return None
            billing = data.get('billing')
            text, markup = paywall(billing, uid) if billing is not None else ('Доступ на паузе.', None)
            await event.answer(text, reply_markup=markup, parse_mode='HTML')
            return None
        data.update(role=role, uid=uid, username=uname(user) if user else '')
        return await handler(event, data)


def paywall(billing, uid: int):
    """Экран паузы в Telegram: что случилось, сколько стоит, кнопки «Продлить» и «Пополнить»."""
    from . import billing as bm
    u = billing.store.user(int(uid)) or {}
    amount = bm.price_kop(bm.cfg(billing.store), u)
    text = (f'⏸ <b>Доступ к BobrNet на паузе</b>\n\nСрок закончился {bm.Billing.date(u.get("access_until") or 0)}. '
            'Ваши ноды работают, но бот ими сейчас не управляет. '
            f'Продлите за {amount // 100} ₽ — оплата с баланса Bobr Cloud, всё вернётся сразу.')
    return text, billing.pay_kb(amount)


def my_profiles(store: Store, access: Access | None, role: str, uid: int, username: str = '') -> list[dict]:
    if role == 'admin' or access is None:
        return store.profiles()
    return access.profiles_for(uid, username)


def my_profile(store: Store, access: Access | None, role: str, uid: int, username: str, pid) -> dict | None:
    p = store.profile(int(pid or 0))
    if not p or role == 'admin' or access is None:
        return p
    return p if access.can(p, uid, username) else None


def my_job(store: Store, access: Access | None, role: str, uid: int, username: str, jid: int) -> dict | None:
    j = store.job(jid)
    if not j or role == 'admin' or access is None:
        return j
    return j if my_profile(store, access, role, uid, username, j['profile_id']) else None


# ───────────────────────── помощники ─────────────────────────

def kb(*rows) -> InlineKeyboardMarkup:
    out = []
    for row in rows:
        if not row:
            continue
        line = []
        for item in row:
            if isinstance(item, InlineKeyboardButton):
                line.append(item)
            else:
                line.append(InlineKeyboardButton(text=item[0], callback_data=item[1]))
        out.append(line)
    return InlineKeyboardMarkup(inline_keyboard=out)


BACK = [('🔙 Назад', 'm:main')]
HOME = ('🏠 Главное меню', 'm:main')
CANCEL = ('❌ Отмена', 'm:cancel')


def nav(back: str) -> list:
    """Нижний ряд глубокого раздела: на шаг назад и сразу домой."""
    return [('🔙 Назад', back), HOME]


async def ack(c: CallbackQuery, text: str | None = None, alert: bool = False) -> None:
    """Погасить «часики» на кнопке. Уже погашены или нажатие слишком старое — не страшно."""
    try:
        await c.answer(text, show_alert=alert)
    except Exception:  # noqa: BLE001
        pass


class Once(BaseMiddleware):
    """Каждое нажатие: одно и то же дважды подряд не запускаем, мастер проверяем заново, «часики» не оставляем."""
    def __init__(self):
        self.busy: set[tuple] = set()

    async def __call__(self, handler, event, data):
        what = getattr(event, 'data', None) or ''
        key = (event.from_user.id, getattr(event.message, 'message_id', 0), what)
        if key in self.busy:
            return await ack(event, 'Уже выполняю…')
        if what.startswith('d:') and not what.startswith('d:p:') and data.get('state') is not None:
            w = await wizard(data['state'])
            if not w.get('pid'):       # бот перезапускался или мастер закрыт
                return await ack(event, 'Мастер устарел — откройте «Развернуть ноды» заново', True)
            if not my_profile(data['store'], data.get('access'), data.get('role', 'admin'), data.get('uid', 0), data.get('username', ''), w['pid']):
                await data['state'].clear()
                return await ack(event, 'Нет доступа к этой группе', True)
        self.busy.add(key)
        try:
            return await handler(event, data)
        except Exception:
            await ack(event, 'Не получилось. Попробуйте ещё раз или откройте /start', True)
            raise
        finally:
            self.busy.discard(key)


router.callback_query.middleware(Once())


def admin_button(public_url: str, text: str = '⚙️ Панель управления', path: str = '/app'):
    if not public_url.startswith('https://'):
        return None
    return InlineKeyboardButton(text=text, web_app=WebAppInfo(url=public_url.rstrip('/') + path))


def job_kb(job: dict, link=None, inside: bool = False) -> InlineKeyboardMarkup:
    """link(путь) — ссылка на экран приложения или None. inside — карточка открыта в меню: после кнопок остаёмся в нём."""
    m = ':m' if inside else ''
    ref = job['data'].get('node_uuid') if job['status'] == 'done' else ''
    top = [cards.button('🗄️ Открыть ноду', url=link(f'node/{job["profile_id"]}~{ref}') if ref and link else None, style='primary')]
    if not ref and link:   # идёт или упала (или ноды у задачи нет) — сразу на её экран: этапы, журнал, починка
        top = [cards.button('📂 Открыть задачу', url=link(f'task/{job["id"]}'), style='primary')]
    row = [('📄 Журнал', f'j:{job["id"]}:log')]
    if job['status'] == 'failed':
        row.append(('🔁 Повторить', f'j:{job["id"]}:retry{m}'))
    if job['status'] in ('done', 'failed'):
        row.append(('🙈 Скрыть', f'j:{job["id"]}:hide{m}'))
    rows = [[b for b in top if b], row]
    if job['status'] == 'failed' and job['data'].get('report') and job['data'].get('report_to_admin'):
        rows.append([('✍️ Добавить подробности', f'fb:c:{job["data"]["report"]}')])
    if inside:
        if job['status'] in ACTIVE:
            rows.append([('🔄 Обновить', f'j:{job["id"]}'), ('👁️ Следить', f'j:{job["id"]}:live')])
        rows.append(nav('m:jobs'))
    return kb(*rows)


def rub(kop: int) -> str:
    return f'{kop / 100:,.0f}'.replace(',', ' ') + ' ₽'


async def show(target: Message | CallbackQuery, text: str, markup: InlineKeyboardMarkup | None = None, note: str | None = None, alert: bool = False, preview=None) -> None:
    """В колбэке — правим текущее сообщение, на сообщение пользователя — отвечаем новым. note — всплывающий ответ на нажатие."""
    kw = {'reply_markup': markup, 'parse_mode': 'HTML', **({'link_preview_options': preview} if preview else {'disable_web_page_preview': True})}
    if isinstance(target, CallbackQuery):
        try:
            await target.message.edit_text(text, **kw)
        except Exception as e:  # noqa: BLE001
            if 'not modified' not in str(e):       # старое, удалённое или с файлом — присылаем новое
                try:
                    await target.message.answer(text, **kw)
                finally:
                    await ack(target, note, alert)
                return
        await ack(target, note, alert)
    else:
        await target.answer(text, **kw)


async def delete_quietly(m: Message) -> None:
    try:
        await m.delete()
    except Exception:
        pass


class Deploy(StatesGroup):
    count = State()
    domains = State()
    spec = State()


# ───────────────────────── меню ─────────────────────────

def ready_issues(store: Store, profiles: list[dict] | None = None, role: str = 'admin') -> list[str]:
    ps = store.profiles() if profiles is None else profiles
    out = []
    if not all(store.get(k) for k in ('bcloud_url', 'bcloud_token', 'bcloud_tg_id')):
        out.append('подключите Bobr Cloud' if role == 'admin' else 'администратор ещё не подключил Bobr Cloud')
    if role == 'admin' and not store.get('cf_token') and not any(p.get('cf_token') for p in ps):
        out.append('добавьте токен Cloudflare')
    if not ps:
        out.append('создайте группу')
    return out


async def home(target, store: Store, public_url: str, access, role: str, uid: int, username: str, autopilot=None, note: str | None = None, alert: bool = False) -> None:
    """Главное меню с тем, что известно сейчас."""
    ps = my_profiles(store, access, role, uid, username)
    ids = {p['id'] for p in ps}
    jobs = sum(1 for j in store.active_jobs() if j['profile_id'] in ids)
    try:
        asks = len(await menu.asks(store, autopilot, uid, ps))
    except Exception:  # noqa: BLE001 — меню важнее счётчика
        log.exception('asks')
        asks = 0
    menu.warm(menu.watched(store, uid, ps))
    await show(target, menu.text(store, autopilot, uid, ps, ready_issues(store, ps, role), jobs), menu.keyboard(jobs, asks, admin_button(public_url)),
               note, alert, menu.banner(store, public_url))


@router.message(CommandStart())
@router.message(Command('menu'))
async def start(m: Message, state: FSMContext, store: Store, public_url: str, access: Access | None = None,
                role: str = 'admin', uid: int = 0, username: str = '', autopilot=None):
    await forget(state, autopilot)
    if autopilot is not None and autopilot.status.get(uid).get('until'):
        autopilot.status.put(uid, until=0)      # человек вернулся — снова обновляем его кнопку
    await home(m, store, public_url, access, role, uid, username, autopilot)


@router.callback_query(F.data.in_({'m:main', 'm:cancel'}))
async def main_cb(c: CallbackQuery, state: FSMContext, store: Store, public_url: str, access: Access | None = None,
                  role: str = 'admin', uid: int = 0, username: str = '', autopilot=None):
    await forget(state, autopilot)
    await home(c, store, public_url, access, role, uid, username, autopilot, 'Отменено' if c.data == 'm:cancel' else None)


@router.callback_query(F.data == 'm:refresh')
async def refresh_cb(c: CallbackQuery, store: Store, public_url: str, access: Access | None = None,
                     role: str = 'admin', uid: int = 0, username: str = '', autopilot=None):
    if menu.too_soon(uid or c.from_user.id):
        return await ack(c, 'Только что обновлял')
    bad = await menu.refresh(menu.watched(store, uid or c.from_user.id, my_profiles(store, access, role, uid, username)))
    await home(c, store, public_url, access, role, uid, username, autopilot,
               f'Не ответили панели: {bad}. По ним — прежние данные' if bad else 'Обновлено')


async def forget(state: FSMContext, autopilot=None) -> None:
    """Забыть незаконченный диалог. Запущенные задачи это не трогает."""
    if str(await state.get_state() or '').startswith('Restore:'):
        from pathlib import Path
        (Path(_data_dir(autopilot)) / 'restore-upload.bnb').unlink(missing_ok=True)
    await state.clear()


@router.message(Command('summary'))
async def summary_cmd(m: Message, autopilot=None, uid: int = 0):
    if autopilot is None:
        return await m.answer('Сводка недоступна')
    wait = await m.answer('⏳ Собираю сводку…')
    try:
        text, mk = await autopilot.brief(uid or m.from_user.id, inside=True)
    finally:
        await delete_quietly(wait)
    await show(m, text, mk)


@router.callback_query(F.data == 'm:sum')
async def summary_cb(c: CallbackQuery, autopilot=None, uid: int = 0):
    if autopilot is None:
        return await ack(c, 'Сводка недоступна', True)
    await show(c, '⏳ <b>Собираю сводку…</b>\n\nСпрашиваю панели, это несколько секунд.', kb(BACK))
    try:
        text, mk = await autopilot.brief(uid or c.from_user.id, inside=True)
    except Exception:  # noqa: BLE001 — «Собираю…» не должно остаться навсегда
        log.exception('summary')
        text, mk = '❌ Сводку собрать не получилось. Попробуйте ещё раз.', kb([('🔁 Повторить', 'm:sum')], BACK)
    await show(c, text, mk)


@router.callback_query(F.data.regexp(r'^cd:[bf]:[0-9a-f]{10}$'))
async def card_flip(c: CallbackQuery, store: Store, access: Access | None = None, role: str = 'admin', uid: int = 0, username: str = ''):
    """Оборот карточки и обратно — в том же сообщении. Права проверяем при каждом нажатии: группу могли забрать."""
    _, what, tok = c.data.split(':')
    got = cards.side(store, tok, what == 'b')
    if not got:
        return await c.answer('Сообщение старое, подробностей уже нет. Всё есть в панели', show_alert=True)
    text, mk, card = got
    if card['uid'] is not None and card['uid'] != (uid or c.from_user.id) or card['pid'] is not None and not my_profile(store, access, role, uid, username, card['pid']):
        return await c.answer('Нет доступа', show_alert=True)
    if card['uid'] is None and card['pid'] is None and role != 'admin':
        return await c.answer('Нет доступа', show_alert=True)
    try:
        if c.message.text is None:       # файл с подписью: меняем подпись, файл остаётся
            await c.message.edit_caption(caption=text, reply_markup=mk, parse_mode='HTML')
        else:
            await c.message.edit_text(text, reply_markup=mk, parse_mode='HTML', disable_web_page_preview=True)
    except Exception as e:  # noqa: BLE001 — нажали дважды или сообщение слишком старое
        if 'not modified' not in str(e):
            return await c.answer('Не получилось изменить сообщение — откройте панель', show_alert=True)
    await c.answer()


@router.callback_query(F.data == 'm:groups')
async def groups_cb(c: CallbackQuery, store: Store, access: Access | None = None, autopilot=None, role: str = 'admin', uid: int = 0, username: str = ''):
    ps = my_profiles(store, access, role, uid, username)
    if not ps:
        return await show(c, '📂 <b>Группы</b>\n\nГрупп пока нет.', kb(BACK))
    await ack(c)      # панели могут отвечать несколько секунд

    async def nodes(p):
        try:
            return (await asyncio.wait_for(CACHE.get(p, 'nodes'), 12))[0]
        except Exception:  # noqa: BLE001 — панель молчит: остальные группы всё равно покажем
            return None
    got = await asyncio.gather(*(nodes(p) for p in ps[:12]))
    out, btns = ['📂 <b>Группы</b>'], []
    for p, ns in zip(ps, got):
        name = html.escape(p['name'])
        if ns is None:
            out.append(f'<b>{name}</b>\n🔌 Панель не отвечает')
        else:
            on = [n for n in ns if not n.get('isDisabled')]
            bad = [st.get('name') or st.get('addr') or '' for st in store.mon_all(f'{p["id"]}:').values() if st.get('status') in ('down', 'repairing', 'gave_up')]
            out.append(f'<b>{name}</b> · онлайн {menu.num(sum(int(n.get("usersOnline") or 0) for n in on))}\nНа связи {sum(1 for n in on if n.get("isConnected"))} из {len(on)}'
                       + (f'\n🔴 Из России недоступны: {html.escape(", ".join(bad[:4]))}' + (f' и ещё {len(bad) - 4}' if len(bad) > 4 else '') if bad else ''))
        btns.append(cards.button(f'📂 {p["name"]}'[:40], url=autopilot.app_link(f'group/{p["id"]}') if autopilot else None))
    if len(ps) > 12:
        out.append(f'И ещё {len(ps) - 12} — в панели.')
    btns = [b for b in btns if b]
    await show(c, '\n\n'.join(out), kb(*[btns[i:i + 2] for i in range(0, len(btns), 2)], [('🔄 Обновить', 'm:groups')], BACK))


@router.message(F.pinned_message)
async def pinned(m: Message):
    """Служебное «бот закрепил сообщение» в чате ни к чему."""
    if m.from_user and m.from_user.is_bot:
        await delete_quietly(m)


@router.message(Command('decisions'))
async def decisions_cmd(m: Message, store: Store, public_url: str = '', autopilot=None, access: Access | None = None, role: str = 'admin', uid: int = 0, username: str = ''):
    await show_ask(m, store, public_url, autopilot, access, role, uid or m.from_user.id, username)


@router.callback_query(F.data == 'm:dec')
async def decisions_cb(c: CallbackQuery, store: Store, public_url: str = '', autopilot=None, access: Access | None = None, role: str = 'admin', uid: int = 0, username: str = ''):
    """Кнопка под присланной сводкой: сводка остаётся, вопросы — отдельным сообщением."""
    await ack(c)
    await show_ask(c.message, store, public_url, autopilot, access, role, uid or c.from_user.id, username)


@router.callback_query(F.data.regexp(r'^(m:asks(:s)?|dq:[0-9a-f]{8})$'))
async def asks_cb(c: CallbackQuery, store: Store, public_url: str = '', autopilot=None, access: Access | None = None, role: str = 'admin', uid: int = 0, username: str = ''):
    await show_ask(c, store, public_url, autopilot, access, role, uid or c.from_user.id, username, c.data[3:] if c.data.startswith('dq:') else '', back='m:sum' if c.data == 'm:asks:s' else 'm:main')


async def show_ask(target, store: Store, public_url: str, autopilot, access: Access | None, role: str, uid: int, username: str, at: str = '',
                   note: str | None = None, alert: bool = False, back: str = 'm:main') -> None:
    """Вопросы по одному в одном сообщении; at — какой показать, note — ответ на прошлое нажатие."""
    if autopilot is None:
        return await show(target, 'Недоступно', kb(BACK), note, alert)
    from .decisions import tok
    end = nav(back) if back != 'm:main' else BACK
    rows = await menu.asks(store, autopilot, uid, my_profiles(store, access, role, uid, username))
    if not rows:
        return await show(target, '❓ <b>Решения</b>\n\n✅ Решать нечего. Всё остальное бот делает сам.', kb(end), note, alert)
    toks = [tok(x['key']) for x in rows]
    i = toks.index(at) if at in toks else 0
    x, t, e = rows[i], toks[i], html.escape
    more = '\n'.join(f'{n}: {e(x[k])}' for k, n in (('price', 'Цена'), ('risk', 'Риск')) if x.get(k))
    text = (f'❓ <b>Решения</b>' + (f' · {i + 1} из {len(rows)}' if len(rows) > 1 else '') + f'\n\n<b>{e(x["title"])}</b>\n📂 {e(x["group"])}\n\n{e(x["what"])}' + (f'\n\n{more}' if more else ''))
    yes = (x['yes'], f'dn:y:{t}') if x['can'] else admin_button(public_url, x['yes'] + ' в панели')
    turn = [('⬅️ Предыдущий', f'dq:{toks[i - 1]}'), ('➡️ Следующий', f'dq:{toks[(i + 1) % len(rows)]}')] if len(rows) > 1 else []
    await show(target, text, kb([yes] if yes else [], [(x['no'], f'dn:n:{t}')], turn, end), note, alert)


@router.callback_query(F.data.regexp(r'^dn:[yn]:[0-9a-f]{8}$'))
async def ask_answer(c: CallbackQuery, store: Store, public_url: str = '', autopilot=None, access: Access | None = None, role: str = 'admin', uid: int = 0, username: str = ''):
    """Ответ из раздела «Решения»: результат — всплывающим окном, в сообщении — следующий вопрос."""
    if autopilot is None:
        return await ack(c, 'Недоступно', True)
    msg = await answer_ask(c, store, autopilot, access, role, uid, username)
    await show_ask(c, store, public_url, autopilot, access, role, uid or c.from_user.id, username, c.data[5:], msg[:200], True)


async def answer_ask(c: CallbackQuery, store: Store, autopilot, access, role: str, uid: int, username: str) -> str:
    from .decisions import tok
    d, profs = autopilot.decisions, my_profiles(store, access, role, uid, username)
    key = next((x['key'] for x in await d.items(profs) if tok(x['key']) == c.data[5:]), '')
    try:
        return await d.answer(key, c.data[3] == 'y', profs)
    except ValueError as e:
        return str(e)


@router.callback_query(F.data.regexp(r'^dc:[yn]:[0-9a-f]{8}$'))
async def decision_button(c: CallbackQuery, store: Store, autopilot=None, access: Access | None = None, role: str = 'admin', uid: int = 0, username: str = ''):
    if autopilot is None:
        return await c.answer('Недоступно', show_alert=True)
    msg = await answer_ask(c, store, autopilot, access, role, uid, username)
    if not msg.startswith('❌'):
        try:
            await c.message.edit_reply_markup(reply_markup=None)
        except Exception:  # noqa: BLE001
            pass
    await c.answer(msg[:200], show_alert=True)


@router.callback_query(F.data.regexp(r'^wl:[yn]:[0-9a-f]{12}$'))
async def web_login_button(c: CallbackQuery, weblogin=None, uid: int = 0):
    """Ответ на «Вход в панель через браузер. Это вы?»."""
    if weblogin is None:
        return await c.answer('Недоступно', show_alert=True)
    msg = weblogin.answer(uid or c.from_user.id, c.data[5:], c.data[3] == 'y')
    try:
        await c.message.edit_reply_markup(reply_markup=None)
    except Exception:  # noqa: BLE001
        pass
    await c.answer(msg[:200], show_alert=True)


@router.message(Command('cancel'))
async def cancel(m: Message, state: FSMContext, store: Store, public_url: str, access: Access | None = None,
                 role: str = 'admin', uid: int = 0, username: str = '', autopilot=None):
    await forget(state, autopilot)
    await m.answer('❌ Отменено')
    await home(m, store, public_url, access, role, uid, username, autopilot)


# ───────────────────────── развёртывание ─────────────────────────

async def wizard(state: FSMContext) -> dict:
    return (await state.get_data()).get('w') or {}


@router.callback_query(F.data == 'm:deploy')
async def deploy_start(c: CallbackQuery, state: FSMContext, store: Store, public_url: str, access: Access | None = None,
                       role: str = 'admin', uid: int = 0, username: str = ''):
    await state.clear()
    ps = my_profiles(store, access, role, uid, username)
    issues = ready_issues(store, ps, role)
    if issues:
        adm = admin_button(public_url)
        return await show(c, 'Сначала в панели управления: ' + ', '.join(issues) + '.', kb([adm] if adm else None, BACK))
    if len(ps) == 1:
        return await deploy_profile(c, state, store, ps[0]['id'])
    await show(c, '<b>🪄 Куда ставим ноды?</b>\n\nВыберите группу:',
               kb(*[[(f'📂 {p["name"]}', f'd:p:{p["id"]}')] for p in ps], BACK))


@router.callback_query(F.data.startswith('d:p:'))
async def deploy_profile_cb(c: CallbackQuery, state: FSMContext, store: Store, access: Access | None = None,
                            role: str = 'admin', uid: int = 0, username: str = ''):
    if not my_profile(store, access, role, uid, username, c.data[4:]):
        return await c.answer('Группа не найдена', show_alert=True)
    await deploy_profile(c, state, store, int(c.data[4:]), len(my_profiles(store, access, role, uid, username)) > 1)


async def deploy_profile(c: CallbackQuery, state: FSMContext, store: Store, pid: int, many: bool = False):
    await ack(c)      # каталог Bobr Cloud грузится не мгновенно
    await state.set_state(None)
    try:
        cat = await svc.load_catalog(store, store.profile(pid))
    except BcloudError as e:
        return await show(c, f'❌ {html.escape(str(e))}', kb(BACK))
    await state.update_data(w={'pid': pid, 'cat': cat})
    btns = []
    for loc in cat['locations']:
        cheapest = min(o['price_kop'] for o in loc['offers'])
        btns.append([(f'{loc["flag"]} {loc["name"]} · от {rub(cheapest)}', f'd:l:{loc["code"]}')])
    p = store.profile(pid)
    await show(c, f'<b>🚀 {html.escape(p["name"])}</b>\n\nЛокация для новых серверов — или поставьте ноды на уже купленные:',
               kb(*btns, [('📦 Уже купленные серверы', 'd:own')], nav('m:deploy') if many else BACK))


@router.callback_query(F.data.startswith('d:l:'))
async def deploy_loc(c: CallbackQuery, state: FSMContext):
    await state.set_state(None)
    w = await wizard(state)
    if not w:
        return await c.answer('Мастер устарел — начните заново', show_alert=True)
    loc = next(x for x in w['cat']['locations'] if x['code'] == c.data[4:])
    w['loc'] = loc['code']
    await state.update_data(w=w)
    btns = [[(f'{svc.spec_text(o)} — {rub(o["price_kop"])}/мес', f'd:o:{o["idx"]}')] for o in loc['offers']]
    if w['cat'].get('configurator'):
        btns.append([('🛠 Своя конфигурация', 'd:cu')])
    await show(c, f'{loc["flag"]} <b>{html.escape(loc["name"])}</b>\n\nКонфигурация сервера:',
               kb(*btns, nav(f'd:p:{w["pid"]}')))


def spec_ranges(conf: dict) -> str:
    def one(k, label):
        r = conf[k]
        return f'{label} {r["min"]}–{r["max"]}' + (f' (шаг {r["step"]})' if r['step'] > 1 else '')
    return ', '.join((one('cpu', 'vCPU'), one('ram', 'память'), one('disk', 'диск')))


@router.callback_query(F.data == 'd:cu')
async def deploy_custom(c: CallbackQuery, state: FSMContext):
    w = await wizard(state)
    if not w.get('loc'):
        return await c.answer('Мастер устарел — начните заново', show_alert=True)
    await state.set_state(Deploy.spec)
    await show(c, '<b>🛠 Своя конфигурация</b>\n\nПришлите через пробел: vCPU, память (ГБ) и диск (ГБ), например <code>2 4 40</code>.\n'
               f'Можно: {spec_ranges(w["cat"]["configurator"])}.',
               kb([('🔙 Назад', f'd:l:{w["loc"]}'), CANCEL]))


@router.message(Deploy.spec)
async def deploy_custom_msg(m: Message, state: FSMContext, store: Store):
    w = await wizard(state)
    nums = (m.text or '').replace(',', ' ').split()
    try:
        if len(nums) != 3:
            raise ValueError('нужно три числа: vCPU, память и диск, например 2 4 40')
        offer = await svc.custom_offer(store, store.profile(w['pid']), w['cat'], w['loc'], dict(zip(('cpu', 'ram', 'disk'), nums)))
    except (ValueError, BcloudError) as e:
        return await m.answer(f'❌ {html.escape(str(e))}\nПришлите ещё раз.', parse_mode='HTML', reply_markup=kb([('🔙 Назад', f'd:l:{w["loc"]}'), CANCEL]))
    await state.set_state(None)
    w.update(idx=None, custom=offer)
    await state.update_data(w=w)
    await m.answer(f'🛠 {svc.spec_text(offer)} — <b>{rub(offer["price_kop"])}/мес</b>', parse_mode='HTML')
    await choose_period(m, state, w)


@router.callback_query(F.data.startswith('d:o:'))
async def deploy_offer(c: CallbackQuery, state: FSMContext):
    w = await wizard(state)
    w['idx'] = int(c.data[4:])
    w.pop('custom', None)
    await state.update_data(w=w)
    await choose_period(c, state, w)


async def choose_period(c, state: FSMContext, w: dict):
    periods = w['cat']['periods']
    if len(periods) <= 1:
        return await deploy_period(c, state, '1m')
    btns = [(svc.PERIOD_LABEL.get(p['code'], p['code']) + (f' −{p["pct"]}%' if p['pct'] else ''), f'd:t:{p["code"]}')
            for p in periods]
    await show(c, 'Срок аренды:', kb(btns, nav(f'd:l:{w["loc"]}')))


@router.callback_query(F.data == 'd:per')
async def deploy_periods(c: CallbackQuery, state: FSMContext):
    await choose_period(c, state, await wizard(state))


@router.callback_query(F.data.startswith('d:t:'))
async def deploy_period_cb(c: CallbackQuery, state: FSMContext):
    await state.set_state(None)
    await deploy_period(c, state, c.data[4:])


async def deploy_period(c: CallbackQuery, state: FSMContext, period: str):
    w = await wizard(state)
    w['period'] = period
    await state.update_data(w=w)
    await show(c, 'Сколько нод поставить?',
               kb([(str(n), f'd:c:{n}') for n in (1, 2, 3, 5, 10)], [('Другое число', 'd:c:?')],
                  nav('d:per' if len(w['cat']['periods']) > 1 else f'd:l:{w["loc"]}')))


@router.callback_query(F.data.startswith('d:c:'))
async def deploy_count_cb(c: CallbackQuery, state: FSMContext, store: Store):
    if c.data == 'd:c:?':
        w = await wizard(state)
        await state.set_state(Deploy.count)
        return await show(c, 'Сколько нод поставить? Пришлите число от 1 до 50.', kb([('🔙 Назад', f'd:t:{w["period"]}'), CANCEL]))
    await state.set_state(None)
    await deploy_count(c, state, store, int(c.data[4:]))


@router.message(Deploy.count)
async def deploy_count_msg(m: Message, state: FSMContext, store: Store):
    t = (m.text or '').strip()
    if not t.isdigit() or not 1 <= int(t) <= 50:
        return await m.answer('Нужно число от 1 до 50. Пришлите ещё раз.', reply_markup=kb([CANCEL]))
    await state.set_state(None)
    await deploy_count(m, state, store, int(t))


async def deploy_count(target, state: FSMContext, store: Store, n: int):
    from . import naming
    w = await wizard(state)
    w['count'] = n
    await state.update_data(w=w)
    p = store.profile(w['pid'])
    rows = []
    if p.get('base_domain'):
        sample = f'{naming.render(p.get("name_pattern") or naming.DEFAULT_PATTERN, naming.cc_of(w["loc"]), 1)}.{p["base_domain"]}'
        rows.append([(f'🤖 Автоматически ({sample}…)', 'd:dom:auto')])
    rows.append([('✏️ Ввести вручную', 'd:dom:manual')])
    hint = '' if p.get('base_domain') else '\n\nДля автоимён задайте «Домен для автоимён» в настройках группы (панель управления).'
    await show(target, f'Домены для {n} нод:{hint}', kb(*rows, nav(f'd:t:{w["period"]}')))


def back_step(w: dict) -> str:
    """Куда «Назад» с ввода доменов и проверки заказа: к выбору доменов."""
    return 'd:own:go' if w.get('own') else f'd:c:{w["count"]}'


@router.callback_query(F.data == 'd:dom:auto')
async def deploy_auto(c: CallbackQuery, state: FSMContext, store: Store):
    w = await wizard(state)
    await c.answer('Подбираю свободные имена…')
    try:
        if w.get('own'):  # серверы бывают в разных локациях — имена по локации каждого, в порядке выбора
            locs, by, taken = w['own_locs'], {}, set()
            for loc in dict.fromkeys(locs):
                names = await svc.auto_domains(store, store.profile(w['pid']), loc, locs.count(loc), exclude=taken)
                taken |= set(names)
                by[loc] = iter(names)
            w['domains'] = [next(by[loc]) for loc in locs]
        else:
            w['domains'] = await svc.auto_domains(store, store.profile(w['pid']), w['loc'], w['count'])
    except ValueError as e:
        return await show(c, f'❌ {html.escape(str(e))}', kb([('✏️ Ввести вручную', 'd:dom:manual')], nav(back_step(w))))
    await state.update_data(w=w)
    await confirm(c, state, store)


@router.callback_query(F.data == 'd:dom:manual')
async def deploy_manual(c: CallbackQuery, state: FSMContext):
    w = await wizard(state)
    await state.set_state(Deploy.domains)
    await show(c, f'Пришлите {w["count"]} домен(а/ов), по одному в строке. Зоны должны быть в Cloudflare.', kb([('🔙 Назад', back_step(w)), CANCEL]))


@router.message(Deploy.domains)
async def deploy_manual_msg(m: Message, state: FSMContext, store: Store):
    w = await wizard(state)
    try:
        w['domains'] = await svc.check_domains(store, store.profile(w['pid']), m.text or '', w['count'])
    except ValueError as e:
        return await m.answer('❌ ' + html.escape(str(e)) + '\nПришлите список ещё раз.', parse_mode='HTML', reply_markup=kb([('🔙 Назад', back_step(w)), CANCEL]))
    await state.update_data(w=w)
    await state.set_state(None)
    await confirm(m, state, store)


async def confirm(target, state: FSMContext, store: Store):
    from .runner import bcloud_from, buyer_of
    w = await wizard(state)
    if w.get('own'):
        return await own_confirm(target, w, store)
    p = store.profile(w['pid'])
    q = svc.quote(w['cat'], w['loc'], w['idx'], w['period'], w['count'], w.get('custom'))
    try:
        bal = await bcloud_from(store, buyer_of(store, p)).balance()
        bal_line = f'Баланс {html.escape(p.get("owner_label") or "Bobr Cloud")}: {rub(bal)}' + ('' if bal >= q['total_kop'] else ' — ⚠️ <b>не хватает</b>')
    except BcloudError as e:
        bal, bal_line = None, f'Баланс: ❓ {html.escape(str(e))}'
    loc, offer = q['loc'], q['offer']
    lines = ['<b>Проверьте заказ</b>', '',
             f'📂 {html.escape(p["name"])}' + (f' · для {html.escape(p["owner_label"])}' if p.get('owner_label') else ''),
             f'{loc["flag"]} {html.escape(loc["name"])} · {svc.spec_text(offer)}' + (' (своя)' if w.get('custom') else ''),
             f'💿 {html.escape(w["cat"]["os_label"])} · {svc.PERIOD_LABEL.get(w["period"], w["period"])}',
             f'🛡️ Traffic Control: {"да" if p.get("traffic_control", True) else "нет"}', '',
             *[f'• <code>{html.escape(d)}</code>' for d in w['domains']], '',
             f'Итого: {rub(q["one_kop"])} × {w["count"]} = <b>{rub(q["total_kop"])}</b>', bal_line]
    rows = [[('🚀 Купить и установить', 'd:go')]] if bal is None or bal >= q['total_kop'] else []
    await show(target, '\n'.join(lines), kb(*rows, [('🔙 Назад', back_step(w)), CANCEL]))


@router.callback_query(F.data == 'd:go')
async def deploy_go(c: CallbackQuery, state: FSMContext, store: Store, runner: Runner):
    w = await wizard(state)
    if not w.get('domains'):
        return await c.answer('Мастер устарел — начните заново', show_alert=True)
    await state.clear()
    await c.message.edit_text(f'🚀 Запускаю {len(w["domains"])} задач(и). Ход каждой — отдельным сообщением ниже, '
                              f'все задачи — в «📋 Задачи».', reply_markup=kb([('📋 Задачи', 'm:jobs'), HOME]))
    await ack(c)
    if w.get('own'):
        await own_create(c, store, runner, w)
        return
    await svc.create_jobs(store, runner, c.message.chat.id, w['pid'], w['cat'], w['loc'], w['idx'], w['period'],
                          w['domains'], custom=w.get('custom'))
    from . import audit
    audit.log(store, c.from_user.id, 'deploy', 'Запустил покупку и установку нод', w['pid'],
              f'из Telegram: {", ".join(w["domains"][:6])}', who=audit.who_of(c.from_user))


# ───────────────────────── уже купленные серверы ─────────────────────────

def srv_title(x: dict) -> str:
    return f'{x.get("flag") or ""} {x.get("name") or x.get("ip") or "#" + str(x["id"])}'.strip()


async def own_list(c: CallbackQuery, state: FSMContext, store: Store, refresh: bool = True):
    w = await wizard(state)
    p = store.profile(w.get('pid') or 0)
    if not p:
        return await c.answer('Мастер устарел — начните заново', show_alert=True)
    if refresh or 'own_list' not in w:
        try:
            servers = await svc.own_servers(store, p)
        except BcloudError as e:
            return await show(c, f'❌ {html.escape(str(e))}', kb(nav(f'd:p:{w["pid"]}')))
        w['own_list'] = [{k: v for k, v in x.items() if k != 'root_password'} for x in servers]
    w.update(own=True, sel=[x for x in w.get('sel', []) if any(y['id'] == x and y['ready'] for y in w['own_list'])])
    await state.update_data(w=w)
    ready = [x for x in w['own_list'] if x['ready']]
    busy = [x for x in w['own_list'] if not x['ready']]
    who = html.escape(p.get('owner_label') or 'ваш аккаунт')
    lines = [f'<b>📦 Уже купленные серверы</b> · {who}', '',
             'Серверы этого аккаунта в Bobr Cloud, где бы они ни были куплены. Нода ставится поверх системы — '
             'на сервере не должно быть своего сайта или Xray на портах 80 и 443.']
    if busy:
        lines += ['', 'Недоступны:', *[f'• {html.escape(srv_title(x))} — {html.escape(x["why"])}' for x in busy[:15]]]
    if not ready:
        lines += ['', 'Свободных серверов нет.']
    btns = [[(('✅ ' if x['id'] in w['sel'] else '▫️ ') + f'{srv_title(x)} · {x["ip"]} · {x["cpu"]}/{x["ram"]}/{x["disk"]}',
              f'd:os:{x["id"]}')] for x in ready[:40]]
    go = [(f'➡️ Дальше · {len(w["sel"])}', 'd:own:go')] if w['sel'] else []
    await show(c, '\n'.join(lines), kb(*btns, go, [('🔄 Обновить', 'd:own')], nav(f'd:p:{w["pid"]}')))


@router.callback_query(F.data == 'd:own')
async def own_start(c: CallbackQuery, state: FSMContext, store: Store):
    await state.set_state(None)
    await own_list(c, state, store)


@router.callback_query(F.data.regexp(r'^d:os:\d+$'))
async def own_toggle(c: CallbackQuery, state: FSMContext, store: Store):
    w = await wizard(state)
    if not w.get('own'):
        return await c.answer('Мастер устарел — начните заново', show_alert=True)
    sid = int(c.data[5:])
    w['sel'] = [x for x in w['sel'] if x != sid] if sid in w['sel'] else w['sel'] + [sid]
    await state.update_data(w=w)
    await own_list(c, state, store, refresh=False)


@router.callback_query(F.data == 'd:own:go')
async def own_go(c: CallbackQuery, state: FSMContext, store: Store):
    w = await wizard(state)
    if not w.get('own') or not w.get('sel'):
        return await c.answer('Выберите серверы', show_alert=True)
    await state.set_state(None)
    by_id = {x['id']: x for x in w['own_list']}
    w.update(count=len(w['sel']), own_locs=[by_id[x]['location'] for x in w['sel']], loc=by_id[w['sel'][0]]['location'])
    await state.update_data(w=w)
    p = store.profile(w['pid'])
    rows = []
    if p.get('base_domain'):
        rows.append([('🤖 Автоматически', 'd:dom:auto')])
    rows.append([('✏️ Ввести вручную', 'd:dom:manual')])
    order = '\n'.join(f'{i}. {html.escape(srv_title(by_id[x]))} · <code>{by_id[x]["ip"]}</code>' for i, x in enumerate(w['sel'], 1))
    await show(c, f'Домены для {len(w["sel"])} нод — по порядку серверов:\n\n{order}', kb(*rows, nav('d:own')))


async def own_confirm(target, w: dict, store: Store):
    p = store.profile(w['pid'])
    by_id = {x['id']: x for x in w['own_list']}
    lines = ['<b>Проверьте установку</b>', '',
             f'📂 {html.escape(p["name"])}' + (f' · серверы {html.escape(p["owner_label"])}' if p.get('owner_label') else ''),
             f'🛡️ Traffic Control: {"да" if p.get("traffic_control", True) else "нет"}', '',
             *[f'• {html.escape(srv_title(by_id[sid]))} ({by_id[sid]["ip"]}) → <code>{html.escape(d)}</code>'
               for sid, d in zip(w['sel'], w['domains'])],
             '', 'Покупки нет: ставим на уже оплаченные серверы.']
    await show(target, '\n'.join(lines), kb([('🚀 Установить', 'd:go')], [('🔙 Назад', back_step(w)), CANCEL]))


async def own_create(c: CallbackQuery, store: Store, runner: Runner, w: dict) -> None:
    """Задачи на выбранные серверы: свежие данные из Bobr Cloud, по локациям, домены — в порядке выбора."""
    p = store.profile(w['pid'])
    try:
        fresh = {x['id']: x for x in await svc.own_servers(store, p)}
    except BcloudError as e:
        await c.message.answer(f'❌ {html.escape(str(e))}', parse_mode='HTML')
        return
    groups: dict[str, tuple[list, list]] = {}
    for sid, dom in zip(w['sel'], w['domains']):
        x = fresh.get(sid)
        if not x or not x['ready']:
            await c.message.answer(f'❌ Сервер #{sid}: ' + html.escape(x['why'] if x else 'нет в Bobr Cloud') + ' — задачи не созданы',
                                   parse_mode='HTML')
            return
        g = groups.setdefault(x['location'], ([], []))
        g[0].append(x)
        g[1].append(dom)
    for loc, (servers, doms) in groups.items():
        await svc.create_jobs(store, runner, c.message.chat.id, w['pid'], w['cat'], loc, None, '1m', doms, servers=servers)


# ───────────────────────── мониторинг ─────────────────────────

@router.callback_query(F.data.regexp(r'^mon:[fric]:[0-9a-f]{8}$'))
async def monitor_button(c: CallbackQuery, store: Store, monitor=None, access: Access | None = None,
                         role: str = 'admin', uid: int = 0, username: str = ''):
    if monitor is None:
        return await c.answer('Мониторинг выключен', show_alert=True)
    found = monitor.find(c.data[6:])
    if found and not my_profile(store, access, role, uid, username, found[0]['id']):
        return await c.answer('Нет доступа', show_alert=True)
    what = {'f': 'fix', 'r': 'replace', 'i': 'ignore', 'c': 'confirm'}[c.data[4]]
    if what == 'replace':  # новую ноду покупаем только после выбора домена, тарифа и сквадов в панели
        return await c.answer('Откройте панель: в карточке ноды выберите домен, тариф и сквады новой ноды и подтвердите покупку.', show_alert=True)
    try:
        msg = await monitor.action(c.data[6:], what)
    except ValueError as e:
        msg = str(e)
    try:
        await c.message.edit_reply_markup(reply_markup=None)
    except Exception:  # noqa: BLE001
        pass
    await c.answer(msg, show_alert=True)


# ───────────────────────── отзывы и ошибки ─────────────────────────

class Feedback(StatesGroup):
    comment = State()


@router.callback_query(F.data.regexp(r'^fb:[yn]:\d+$'))
async def survey_answer(c: CallbackQuery, state: FSMContext, feedback=None, uid: int = 0):
    if feedback is None:
        return await c.answer('Отзывы выключены', show_alert=True)
    jid = int(c.data.split(':')[2])
    j = feedback.store.job(jid)
    if not j or int(j['chat_id']) != int(uid):
        return await c.answer('Это не ваш опрос', show_alert=True)
    msg, rid = await feedback.answer(uid, jid, c.data[3] == 'y')
    try:
        await c.message.edit_reply_markup(reply_markup=None)
    except Exception:  # noqa: BLE001
        pass
    if rid:
        await state.set_state(Feedback.comment)
        await state.update_data(rid=rid)
        await c.message.answer(f'📨 {msg}\n\nЧто не так? Опишите в паре слов одним сообщением — это сильно поможет. '
                               'Или нажмите «Пропустить».', reply_markup=kb([('Пропустить', 'fb:skip')]))
        return await c.answer()
    await c.answer(msg, show_alert=True)


@router.callback_query(F.data.regexp(r'^fb:c:\d+$'))
async def report_comment_start(c: CallbackQuery, state: FSMContext, feedback=None, uid: int = 0):
    if feedback is None:
        return await c.answer('Отзывы выключены', show_alert=True)
    rid = int(c.data.split(':')[2])
    r = feedback.store.report(rid)
    if not r or int(r['uid']) != int(uid):
        return await c.answer('Отчёт не найден', show_alert=True)
    await state.set_state(Feedback.comment)
    await state.update_data(rid=rid)
    await c.message.answer(f'✍️ Опишите одним сообщением, что вы делали и что видите — допишу к отчёту #{rid}.',
                           reply_markup=kb([('❌ Отмена', 'fb:skip')]))
    await c.answer()


@router.callback_query(F.data == 'fb:skip')
async def report_comment_skip(c: CallbackQuery, state: FSMContext):
    await state.clear()
    try:
        await c.message.edit_reply_markup(reply_markup=None)
    except Exception:  # noqa: BLE001
        pass
    await c.answer('Хорошо, отчёт уже у администратора')


@router.message(Feedback.comment, F.text)
async def report_comment_text(m: Message, state: FSMContext, feedback=None, uid: int = 0):
    rid = (await state.get_data()).get('rid')
    await state.clear()
    if feedback is None or not rid:
        return
    await m.answer('📨 ' + await feedback.comment(uid or m.from_user.id, int(rid), m.text or ''))


# ───────────────────────── подписка ─────────────────────────

@router.callback_query(F.data == 'bill:pay')
async def billing_pay(c: CallbackQuery, billing=None, uid: int = 0):
    from .bcloud import BcloudError, NoMoney
    if billing is None:
        return await c.answer('Оплата недоступна', show_alert=True)
    try:
        u = await billing.renew(uid, 'manual')
    except NoMoney as e:
        return await c.answer(f'Не хватает денег: {e}. Пополните баланс Bobr Cloud в панели управления (кошелёк) и нажмите ещё раз.',
                              show_alert=True)
    except (BcloudError, ValueError) as e:
        return await c.answer(f'Не получилось: {str(e)[:150]}', show_alert=True)
    try:
        await c.message.edit_reply_markup(reply_markup=None)
    except Exception:  # noqa: BLE001
        pass
    await c.message.answer(f'🪙 <b>Подписка продлена</b> до {billing.date(u["access_until"])}. Всё снова работает.', parse_mode='HTML')
    from . import audit
    audit.log(billing.store, uid, 'billing.pay', 'Продлил подписку', detail='из Telegram', who=audit.who_of(c.from_user))
    await c.answer()


# ───────────────────────── новая версия бота ─────────────────────────

@router.callback_query(F.data.in_({'upd:now', 'upd:night'}))
async def update_button(c: CallbackQuery, store: Store, role: str = 'admin', autopilot=None):
    import os

    from . import selfupdate as su
    if role != 'admin':
        return await c.answer('Это может только администратор', show_alert=True)
    data_dir = (autopilot.data_dir if autopilot is not None else None) or os.environ.get('DATA_DIR', 'data')
    rem = await su.check_remote(data_dir, force=True)
    if rem['state'] == 'latest':
        msg = 'Уже стоит последняя версия'
    elif rem['state'] not in ('ready', 'testing'):  # идут тесты — обновление на сервере их дождётся
        msg = 'Новая версия не прошла тесты — обновление недоступно' if rem['state'] == 'failed' else 'GitHub не ответил — попробуйте позже'
    elif c.data == 'upd:now':
        su.request_now(store, data_dir, rem['sha'])
        from . import audit
        audit.log(store, c.from_user.id, 'update', 'Обновил бота', detail=f'из Telegram, версия {rem.get("version") or rem["sha"]}',
                  who=audit.who_of(c.from_user))
        msg = ('Новая версия ещё проходит тесты на GitHub — обновлюсь, как только они пройдут (обычно 2–3 минуты), потом напишу, что нового'
               if rem['state'] == 'testing' else 'Обновляюсь — перезапуск через минуту, потом напишу, что нового')
    else:
        msg = f'Обновлюсь ночью в {su.request_night(store, rem["sha"])["hour"]:02d}:00'
    try:
        await c.message.edit_reply_markup(reply_markup=None)
    except Exception:  # noqa: BLE001
        pass
    await c.answer(msg, show_alert=True)


# ───────────────────────── восстановление из резервной копии ─────────────────────────

class Restore(StatesGroup):
    key = State()
    confirm = State()


def _data_dir(autopilot=None) -> str:
    import os
    return (autopilot.data_dir if autopilot is not None else None) or os.environ.get('DATA_DIR', 'data')


@router.message(F.document.file_name.endswith('.bnb'))
async def restore_file(m: Message, state: FSMContext, role: str = 'admin', autopilot=None):
    from pathlib import Path
    if role != 'admin':
        return await m.answer('Восстановить бота из копии может только администратор.')
    if (m.document.file_size or 0) > 20 * 1024 * 1024:
        return await m.answer('Файл больше 20 МБ — Telegram не даёт боту его скачать. Восстановите на сервере вручную.')
    path = Path(_data_dir(autopilot)) / 'restore-upload.bnb'
    await m.bot.download(m.document, destination=str(path))
    await state.set_state(Restore.key)
    await m.answer('💾 Это резервная копия BobrNet. Пришлите <b>пароль восстановления</b> — он в панели старого бота: '
                   'Настройки → «Резервные копии». Сообщение с паролем я сразу удалю.', parse_mode='HTML', reply_markup=kb([CANCEL]))


@router.message(Restore.key, F.text)
async def restore_key(m: Message, state: FSMContext, store: Store, autopilot=None):
    import asyncio
    from pathlib import Path

    from . import backup as bk
    key = m.text or ''
    try:
        await m.delete()
    except Exception:  # noqa: BLE001 — не смогли удалить — не страшно
        pass
    path = Path(_data_dir(autopilot)) / 'restore-upload.bnb'
    try:
        man = await asyncio.to_thread(lambda: bk.inspect(bk.decrypt(path.read_bytes(), key)))
    except bk.BadKey as e:
        return await m.answer(f'❌ {e}. Пришлите пароль ещё раз.', reply_markup=kb([CANCEL]))
    except (bk.BackupError, OSError) as e:
        await state.clear()
        return await m.answer(f'❌ {html.escape(str(e))}')
    await state.update_data(key=key)
    await state.set_state(Restore.confirm)
    busy = store.active_jobs()
    warn = f'\n\n⚠️ Сейчас идут задачи ({len(busy)}) — они прервутся.' if busy else ''
    await m.answer(f'✅ Пароль подошёл: {html.escape(bk.describe(man))}.\n\n'
                   'Восстановить? Бот заменит свои данные данными из копии и перезапустится (~10 секунд). '
                   'Нынешние данные этого сервера не удалятся — они останутся в папке <code>data/before-restore-…</code>.' + warn,
                   parse_mode='HTML', reply_markup=kb([('♻️ Восстановить', 'rs:go'), ('❌ Отмена', 'rs:no')]))


@router.callback_query(F.data.in_({'rs:go', 'rs:no'}))
async def restore_go(c: CallbackQuery, state: FSMContext, store: Store, role: str = 'admin', uid: int = 0, autopilot=None):
    import asyncio
    from pathlib import Path

    from . import audit
    from . import backup as bk
    from . import migrate
    key = (await state.get_data()).get('key')
    await state.clear()
    path = Path(_data_dir(autopilot)) / 'restore-upload.bnb'
    if c.data == 'rs:no' or role != 'admin' or not key:
        path.unlink(missing_ok=True)
        await c.message.edit_text('Восстановление отменено.', reply_markup=kb([HOME]))
        return await c.answer()
    try:
        man = await asyncio.to_thread(lambda: bk.stage(bk.decrypt(path.read_bytes(), key), _data_dir(autopilot)))
    except (bk.BackupError, OSError) as e:
        return await c.answer(f'Не получилось: {str(e)[:150]}', show_alert=True)
    path.unlink(missing_ok=True)
    audit.log(store, uid, 'backup.restore', 'Восстановил бота из резервной копии', detail=bk.describe(man), who=audit.who_of(c.from_user))
    await c.message.edit_text(f'♻️ Восстанавливаю: {html.escape(bk.describe(man))}. Перезапускаюсь — через ~10 секунд напишу, что готово.')
    await c.answer()
    stop = migrate.HOOKS.get('exit')
    if stop:
        asyncio.get_running_loop().call_later(2, stop, 0)  # docker сам запустит бота снова, а тот подставит копию


# ───────────────────────── автомасштабирование ─────────────────────────

@router.callback_query(F.data.regexp(r'^ap:s:[0-9a-f]{8}$'))
async def scale_button(c: CallbackQuery, store: Store, autopilot=None, access: Access | None = None,
                       role: str = 'admin', uid: int = 0, username: str = ''):
    if autopilot is None:
        return await c.answer('Автопилот выключен', show_alert=True)
    pid = autopilot.scale_owner(c.data[5:])
    if pid and not my_profile(store, access, role, uid, username, pid):
        return await c.answer('Нет доступа', show_alert=True)
    # старые сообщения с кнопкой «Докупить»: теперь покупка — только через окно подтверждения в панели
    msg = 'Откройте панель: на главной выберите домен, тариф и сквады новой ноды и подтвердите покупку.'
    try:
        await c.message.edit_reply_markup(reply_markup=None)
    except Exception:  # noqa: BLE001
        pass
    await c.answer(msg[:200], show_alert=True)


# ───────────────────────── страж подписок ─────────────────────────

@router.callback_query(F.data.regexp(r'^gd:[rdolabRDOL]:\d+:[0-9a-f]{8}$'))
async def guard_button(c: CallbackQuery, store: Store, guard=None, access: Access | None = None,
                       role: str = 'admin', uid: int = 0, username: str = ''):
    if guard is None:
        return await c.answer('Страж подписок выключен', show_alert=True)
    _, what, pid, tok = c.data.split(':')
    if not my_profile(store, access, role, uid, username, int(pid)):
        return await c.answer('Нет доступа', show_alert=True)
    if what in 'abrdol':       # сначала — выбор и подтверждение, в том же сообщении
        if not guard.find(int(pid), tok):
            return await c.answer('Кнопка устарела — откройте группу в панели управления', show_alert=True)
        mk = guard.markup(int(pid), tok) if what == 'b' else guard.actions_markup(int(pid), tok) if what == 'a' else guard.confirm_markup(int(pid), tok, what)
        try:
            await c.message.edit_reply_markup(reply_markup=mk)
        except Exception:  # noqa: BLE001 — нажали дважды
            pass
        return await c.answer(CONFIRM[what][1] if what in CONFIRM else None, show_alert=what in CONFIRM)
    try:
        msg = await guard.button(int(pid), tok, what.lower())
    except ValueError as e:
        msg = str(e)
    try:
        await c.message.edit_reply_markup(reply_markup=guard.list_markup(int(pid), tok))   # карточка остаётся под рукой
    except Exception:  # noqa: BLE001
        pass
    await c.answer(msg[:200], show_alert=True)


# ───────────────────────── задачи ─────────────────────────

@router.callback_query(F.data == 'm:jobs')
async def jobs(c: CallbackQuery, state: FSMContext, store: Store, access: Access | None = None,
               role: str = 'admin', uid: int = 0, username: str = ''):
    await state.clear()
    if role == 'admin' or access is None:
        js = store.jobs(15)
    else:
        ids = {p['id'] for p in my_profiles(store, access, role, uid, username)}
        js = [j for j in store.jobs(500) if j['profile_id'] in ids][:15]
    if not js:
        return await show(c, '<b>📋 Задачи</b>\n\nПока пусто.', kb(BACK))
    btns = [[(f'{STATUS_ICON.get(j["status"], "•")} #{j["id"]} {j["data"]["domain"]}', f'j:{j["id"]}')] for j in js]
    active = sum(1 for j in js if j['status'] in ACTIVE)
    await show(c, f'<b>📋 Задачи</b>\n\nПоследние {len(js)}' + (f', в работе: {active}' if active else ''),
               kb(*btns, [('🔄 Обновить', 'm:jobs')], BACK))


@router.callback_query(F.data.regexp(r'^j:\d+$'))
async def job_inside(c: CallbackQuery, store: Store, runner: Runner, access: Access | None = None,
                     role: str = 'admin', uid: int = 0, username: str = ''):
    """Карточка задачи прямо в меню. Сама не обновляется: иначе ход задачи затёр бы раздел, куда человек уже ушёл."""
    await job_card(c, store, runner, my_job(store, access, role, uid, username, int(c.data[2:])))


async def job_card(c: CallbackQuery, store: Store, runner: Runner, j: dict | None, note: str | None = None) -> None:
    if not j:
        return await ack(c, 'Задача не найдена', True)
    p = store.profile(j['profile_id']) or {}
    await show(c, job_text(j, p.get('name', ''), runner.last.get(j['id'], ''), bool(runner.link('overview'))), job_kb(j, runner.link, True), note)


@router.callback_query(F.data.regexp(r'^j:\d+:live$'))
async def job_view(c: CallbackQuery, store: Store, runner: Runner, access: Access | None = None,
                   role: str = 'admin', uid: int = 0, username: str = ''):
    j = my_job(store, access, role, uid, username, int(c.data.split(':')[1]))
    if not j:
        return await c.answer('Задача не найдена', show_alert=True)
    p = store.profile(j['profile_id']) or {}
    m = await c.message.answer(job_text(j, p.get('name', ''), runner.last.get(j['id'], ''), bool(runner.link('overview'))),
                               reply_markup=job_kb(j, runner.link), parse_mode='HTML')
    store.update_job(j['id'], msg_id=m.message_id, chat_id=m.chat.id)  # дальше обновляется это сообщение
    await c.answer()


@router.callback_query(F.data.regexp(r'^j:\d+:log$'))
async def job_log(c: CallbackQuery, store: Store, runner: Runner, access: Access | None = None,
                  role: str = 'admin', uid: int = 0, username: str = ''):
    jid = int(c.data.split(':')[1])
    if not my_job(store, access, role, uid, username, jid):
        return await c.answer('Задача не найдена', show_alert=True)
    path = runner.log_path(jid)
    if not path.exists() or path.stat().st_size == 0:
        return await c.answer('Журнала пока нет — установка ещё не начиналась', show_alert=True)
    await c.message.answer_document(FSInputFile(path, filename=f'job-{jid}.log'))
    await c.answer()


@router.callback_query(F.data.regexp(r'^j:\d+:retry(:m)?$'))
async def job_retry(c: CallbackQuery, store: Store, runner: Runner, access: Access | None = None,
                    role: str = 'admin', uid: int = 0, username: str = ''):
    jid = int(c.data.split(':')[1])
    j = my_job(store, access, role, uid, username, jid)
    if not j or j['status'] != 'failed':
        return await c.answer('Повторить можно только задачу с ошибкой', show_alert=True)
    store.update_job(jid, status='queued', error='')
    runner.start(jid)
    rebuy = not j['data'].get('server_id') and j['data'].get('kind') not in SERVICE_KINDS
    note = 'Запущено снова' + (' — будет новая покупка' if rebuy else '')
    if c.data.endswith(':m'):
        return await job_card(c, store, runner, store.job(jid), note)
    await c.answer(note)


@router.callback_query(F.data.regexp(r'^j:\d+:hide(:m)?$'))
async def job_hide(c: CallbackQuery, state: FSMContext, store: Store, access: Access | None = None,
                   role: str = 'admin', uid: int = 0, username: str = ''):
    jid = int(c.data.split(':')[1])
    if not my_job(store, access, role, uid, username, jid):
        return await c.answer('Задача не найдена', show_alert=True)
    store.update_job(jid, hidden=1)
    if c.data.endswith(':m'):
        return await jobs(c, state, store, access, role, uid, username)
    await delete_quietly(c.message)
    await c.answer('Скрыто из списка')


# ───────────────────────── вопрос клиента ─────────────────────────
# в самом конце: сюда доходит только обычный текст, который не забрал никто выше

class Question(StatesGroup):
    who = State()


async def answer_client(m: Message, store: Store, autopilot, hit: dict, text: str, public_url: str, role: str) -> None:
    from . import question as qs
    wait = await m.answer('Смотрю, что у клиента…')
    prof = store.profile(hit['pid'])
    r = await qs.draft(store, autopilot.clients, prof, hit['key'], text, use_ai=role == 'admin')   # нейросеть — на ключе администратора
    await delete_quietly(wait)
    if r is None:
        return await m.answer('Панель не ответила, а в последней проверке этого клиента нет. Попробуйте чуть позже.')
    b = admin_button(public_url, 'Открыть панель')
    await m.answer(qs.message(r, prof['name'] if len(store.profiles()) > 1 else ''), parse_mode='HTML', reply_markup=kb([b]) if b else None, disable_web_page_preview=True)


@router.message(Question.who, F.text, ~F.text.startswith('/'))
async def question_who(m: Message, state: FSMContext, store: Store, public_url: str = '', autopilot=None, access: Access | None = None, role: str = 'admin', uid: int = 0, username: str = ''):
    from . import question as qs
    q, data = m.text.strip()[:64], await state.get_data()
    hit, _ = await qs.locate(autopilot.clients, my_profiles(store, access, role, uid, username), '', [q])
    if not hit:
        return await m.answer('Такого не нашёл. Пришлите Telegram ID, @ник или точное имя подписки.', reply_markup=kb([CANCEL]))
    await state.clear()
    for x in hit[:2]:
        await answer_client(m, store, autopilot, x, data.get('text', ''), public_url, role)


@router.message(StateFilter(None), F.text, ~F.text.startswith('/'))
async def question_text(m: Message, state: FSMContext, store: Store, public_url: str = '', autopilot=None, access: Access | None = None, role: str = 'admin', uid: int = 0, username: str = ''):
    """Вставили или переслали вопрос клиента: найти, о ком речь, и подготовить ответ."""
    profs = my_profiles(store, access, role, uid, username)
    if autopilot is None or not profs:
        return
    from . import question as qs
    src = getattr(getattr(m, 'forward_origin', None), 'sender_user', None)   # переслали сообщение самого клиента
    ids = [str(src.id)] if src and not src.is_bot else []
    hit, by = await qs.locate(autopilot.clients, profs, m.text, ids)
    if hit:
        text = m.text if m.text.strip().lstrip('@') != by else ''
        for x in hit[:2]:
            await answer_client(m, store, autopilot, x, text, public_url, role)
        return
    await state.set_state(Question.who)
    await state.update_data(text=m.text[:3000])
    await m.answer('Похоже на вопрос клиента, но я не понял, от кого он. Пришлите Telegram ID, @ник или имя подписки.', reply_markup=kb([CANCEL]))


@router.callback_query()
async def stale_button(c: CallbackQuery):
    """Кнопка из старого сообщения, которой больше нет."""
    await ack(c, 'Эта кнопка устарела. Откройте меню: /start', True)
