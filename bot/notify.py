"""Центр уведомлений: все события бота проходят здесь.

Каждое событие записывается в ленту (колокольчик в панели управления) для своих получателей, а в Telegram
уходит по настройкам каждого получателя: у события три режима — «в Telegram», «только в колокольчике», «выключено».
Тихие часы (по умолчанию 23:00–08:00): в Telegram доходит только критичное, остальное — в колокольчик.
Кому: события группы — тем, кто ведёт группу (Access.recipients), системные и безопасность — администраторам.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import logging
import re
import time

from .duty import NOW, is_ask

log = logging.getLogger(__name__)

TG, BELL, OFF = 'tg', 'bell', 'off'

CATEGORIES = {
    'nodes': 'Ноды', 'panels': 'Панели', 'clients': 'Клиенты', 'tasks': 'Задачи', 'money': 'Деньги', 'security': 'Безопасность', 'system': 'Бот',
}

# тип: (категория, название, режим по умолчанию, критичное — доходит и в тихие часы, только для администраторов)
TYPES: dict[str, tuple[str, str, str, bool, bool]] = {
    'node.down':        ('nodes', 'Нода потеряла связь с панелью', TG, True, False),
    'node.up':          ('nodes', 'Нода снова на связи с панелью', TG, False, False),
    'node.ru_down':     ('nodes', 'Нода недоступна из России', TG, True, False),
    'node.ru_up':       ('nodes', 'Нода снова доступна из России', TG, False, False),
    'node.checkers':    ('nodes', 'Новые хосты добавлены в проверку из России', BELL, False, False),
    'node.degraded':    ('nodes', 'Связь с нодой из России ухудшается', BELL, False, False),
    'node.repair':      ('nodes', 'Починка: шаги и итог', TG, False, False),
    'node.spare':       ('nodes', 'Запасная нода: встала вместо заблокированной или вернулась', TG, False, False),
    'node.load':        ('nodes', 'Нагрузка на ноде', TG, False, False),
    'node.online':      ('nodes', 'Онлайн на ноде резко упал', TG, False, False),
    'group.online':     ('nodes', 'Онлайн группы сильно отличается от обычного', TG, False, False),
    'node.version':     ('nodes', 'Новая версия ноды или Xray', BELL, False, False),
    'node.slow':        ('nodes', 'Нода из России открывается, но медленная', TG, False, False),
    'node.impact':      ('nodes', 'Кого задела авария: кто перешёл на другую ноду, а кто без VPN', TG, False, False),
    'node.dns':         ('nodes', 'Cloudflare: убрал записи, которыми никто не пользуется', TG, False, False),
    'client.lost':      ('clients', 'Клиенты, которые тихо перестали пользоваться', TG, False, False),
    'panel.down':       ('panels', 'Панель не отвечает', TG, True, False),
    'panel.up':         ('panels', 'Панель снова отвечает', TG, False, False),
    'panel.release':    ('panels', 'Новый релиз панели Remnawave: что поменялось', TG, False, True),
    'panel.release_group': ('panels', 'Вышла новая версия панели вашей группы', TG, False, False),
    'panel.restart':    ('panels', 'Панель перезапустилась', BELL, False, False),
    'panel.version':    ('panels', 'Панель обновилась', TG, False, False),
    'upstream.update':  ('panels', 'Подписка продавца: хосты обновлены', BELL, False, False),
    'sub.look':         ('panels', 'Подписка глазами клиента: сломалась или изменилась', TG, False, False),
    'torrent.hook':     ('panels', 'Вебхук Torrent Blocker в ваш бот не доходит или снова работает', TG, False, False),
    'upstream.problem': ('panels', 'Подписка продавца: ошибка, новые или пропавшие серверы', TG, False, False),
    'task.reboot':      ('tasks', 'Сервер ноды перезагружен по кнопке', TG, False, False),
    'task.osupdate':    ('tasks', 'Обновление системы на серверах нод', TG, False, False),
    'task.autoupdate':  ('tasks', 'Итог автообновления нод', TG, False, False),
    'task.removed':     ('tasks', 'Сервер удалён в Bobr Cloud', TG, False, False),
    'money.rent':       ('money', 'Скоро конец аренды', TG, True, False),
    'money.cleanup':    ('money', 'Можно убрать лишнее', TG, False, False),
    'money.balance':    ('money', 'Прогноз: деньги скоро кончатся', TG, False, False),
    'money.shared':     ('money', 'Доступ к счёту хостера: кто открыл, что купил администратор', TG, False, False),
    'money.scale':      ('money', 'Автомасштабирование: докупка нод', TG, False, False),
    'billing.notice':   ('money', 'Подписка BobrNet: напоминания и оплата', TG, True, False),
    'security.login':   ('security', 'Вход по SSH на сервер бота', TG, True, True),
    'security.brute':   ('security', 'Подбор паролей к серверу бота', TG, False, True),
    'security.guard':   ('security', 'Страж подписок: подозрительные пользователи', TG, False, False),
    'security.guard_night': ('security', 'Страж подписок: итог дня от нейросети', TG, False, False),
    'security.web':     ('security', 'Вход в панель через браузер', TG, True, False),
    'security.ssh':     ('security', 'SSH на нодах: закрыл для посторонних или не получилось', TG, False, False),
    'system.peer':      ('system', 'Bobr Cloud не отвечает или снова работает', TG, True, True),
    'system.decision':  ('system', 'Вопрос, на который нужен ваш ответ', TG, False, False),
    'system.host':      ('system', 'Серверу бота не хватает ресурсов', TG, False, True),
    'system.update':    ('system', 'Бот обновился', TG, False, True),
    'system.update_available': ('system', 'Вышла новая версия бота', TG, False, True),
    'system.backup':    ('system', 'Резервная копия базы (файл)', TG, False, True),
    'stats.compare':    ('nodes', 'Сравнение настроек: итог', TG, False, False),
    'stats.ai':         ('system', 'Нейросеть: еженедельный разбор блокировок', TG, False, True),
    'report.new':       ('system', 'Ошибки и отзывы пользователей', TG, False, True),
    'report.reply':     ('tasks', 'Ответ на ваш отчёт о проблеме', TG, False, False),
    'survey.ask':       ('tasks', 'Опрос: всё ли работает после установки', TG, False, False),
}
MODES = (TG, BELL, OFF)
QUIET_DEF = {'on': True, 'from': 23, 'to': 8}


def plain(text: str) -> str:
    """Текст для ленты: без HTML-разметки Telegram."""
    return html.unescape(re.sub(r'<[^>]+>', '', text)).strip()


def chunks(text: str, limit: int = 4096) -> list[str]:
    """Длинное сообщение — частями по строкам: больше 4096 знаков Telegram не принимает, и раньше оно терялось целиком."""
    if len(text) <= limit:
        return [text]
    out, cur = [], ''
    for line in text.split('\n'):
        if len(line) > limit:  # одна огромная строка: без разметки, чтобы не разрезать тег
            line = plain(line)[:limit - 1] + '…'
        if cur and len(cur) + 1 + len(line) > limit:
            out.append(cur)
            cur = line
        else:
            cur = f'{cur}\n{line}' if cur else line
    return out + [cur]


# о своих деньгах, отчётах и ответах пишем, даже если сообщение привязано к фоновой группе
# приходит всегда: без первого человек не войдёт, второе — о тратах с его счёта другим человеком
MUST = {'security.web', 'money.shared'}
PERSONAL = {'money.balance', 'survey.ask', 'report.reply', 'report.new'}


def background(store, uid) -> set[int]:
    """Группы «в фоне» у этого человека: в Telegram о них не пишем, на светофор они не влияют."""
    try:
        return {int(x) for x in json.loads(store.get(f'bg:{uid}') or '[]')}
    except (TypeError, ValueError):
        return set()


def set_background(store, uid, pid: int, on: bool) -> None:
    s = background(store, uid)
    store.set(f'bg:{uid}', json.dumps(sorted(s | {int(pid)} if on else s - {int(pid)})))


class Notifier:
    def __init__(self, store, bot, access=None, admins=None):
        self.store, self.bot, self.access = store, bot, access
        from .duty import Duty
        self.duty = Duty(store, bot)     # спокойный режим: авария — одним сообщением
        self.admins = set(admins if admins is not None else (access.admins if access is not None else ()))

    # ───────── настройки получателя ─────────
    def prefs(self, uid: int) -> dict:
        """Настройки пользователя с умолчаниями: режим каждого типа, тихие часы, часовой пояс."""
        try:
            raw = json.loads(self.store.get(f'notif:{uid}') or '{}')
        except ValueError:
            raw = {}
        modes = {t: (raw.get('types') or {}).get(t, d[2]) for t, d in TYPES.items()}
        modes = {t: m if m in MODES and t not in MUST else TYPES[t][2] for t, m in modes.items()}
        q = {**QUIET_DEF, **(raw.get('quiet') or {})}
        tz = raw.get('tz')
        if tz is None:  # пояс ещё не сохранён — из утренней сводки, если она настроена; иначе тихих часов нет
            try:
                tz = json.loads(self.store.get(f'summary:{uid}') or '{}').get('tz')
            except ValueError:
                tz = None
        return {'types': modes, 'quiet': {'on': bool(q['on']), 'from': int(q['from']) % 24, 'to': int(q['to']) % 24},
                'tz': None if tz is None else int(tz), 'calm': bool(raw.get('calm'))}

    def save_prefs(self, uid: int, patch: dict) -> dict:
        cur = self.prefs(uid)
        types = dict(cur['types'])
        for t, m in (patch.get('types') or {}).items():
            if t not in TYPES or m not in MODES:
                raise ValueError('Неизвестный тип или режим уведомления')
            types[t] = m
        for cat, m in (patch.get('categories') or {}).items():  # вся категория разом
            if cat not in CATEGORIES or m not in MODES:
                raise ValueError('Неизвестная категория или режим')
            types.update({t: m for t, d in TYPES.items() if d[0] == cat})
        q = {**cur['quiet'], **(patch.get('quiet') or {})}
        for k in ('from', 'to'):
            if not 0 <= int(q[k]) <= 23:
                raise ValueError('Час: от 0 до 23')
        tz = patch.get('tz', cur['tz'])
        tz = None if tz is None else int(tz)
        out = {'types': {t: m for t, m in types.items() if m != TYPES[t][2]},  # храним только отличия от умолчаний
               'quiet': {'on': bool(q['on']), 'from': int(q['from']), 'to': int(q['to'])}}
        if tz is not None:
            out['tz'] = tz
        if bool(patch.get('calm', cur['calm'])):
            out['calm'] = True
        self.store.set(f'notif:{uid}', json.dumps(out))
        return self.prefs(uid)

    @staticmethod
    def quiet_now(p: dict, now: float | None = None) -> bool:
        q = p['quiet']
        if not q['on'] or q['from'] == q['to'] or p['tz'] is None:  # пояс неизвестен — не угадываем ночь
            return False
        h = (dt.datetime.fromtimestamp(now if now is not None else time.time(), dt.timezone.utc)
             + dt.timedelta(minutes=p['tz'])).hour
        return q['from'] <= h < q['to'] if q['from'] < q['to'] else h >= q['from'] or h < q['to']

    # ───────── отправка ─────────
    def recipients(self, prof: dict | None, type_: str) -> list[int]:
        if TYPES[type_][4] or not prof:
            return sorted(self.admins)
        if self.access is not None:
            return self.access.recipients(prof)
        return sorted(self.admins)

    async def emit(self, type_: str, text: str, prof: dict | None = None, markup=None, to: list[int] | None = None,
                   tg: bool = True, now: float | None = None, document=None, silent: bool = False,
                   about: list[dict] | None = None, ask: bool = False, auto: bool = False) -> list[int]:
        """Записать событие в ленту и отправить в Telegram тем, у кого это включено. tg=False — только лента
        (например, нода заглушена в мониторинге). document — путь к файлу: уйдёт файлом с текстом в подписи.
        silent — без звука, зато и в тихие часы (резервная копия ночью). Возвращает, кому ушло сообщение.
        about — о каких нодах речь ({key, name, group, new, end}): в спокойном режиме авария собирается в одно
        сообщение (см. duty). ask — нужен ответ человека, auto — бот уже чинит сам."""
        if type_ not in TYPES:
            raise KeyError(type_)
        rcpt = list(dict.fromkeys(to if to is not None else self.recipients(prof, type_)))
        if not rcpt:
            return []
        prefs = {uid: self.prefs(uid) for uid in rcpt}
        feed = [uid for uid in rcpt if prefs[uid]['types'][type_] != OFF]
        if feed:
            self.store.add_event(type_, prof['id'] if prof else None, plain(text), feed, now)
        sent = []
        if not tg:
            return sent
        crit = TYPES[type_][3]
        for uid in feed:
            p = prefs[uid]
            if prof and type_ not in PERSONAL and prof.get('id') in background(self.store, uid):
                continue
            if p['calm'] and p['types'][type_] == TG and not silent and document is None:
                q = ask or is_ask(type_, markup)
                t = now if now is not None else time.time()
                night = self.quiet_now(p, now) and not crit
                if about and (not night or not any(x.get('new') for x in about)):
                    if await self.duty.add(uid, about, text, p['tz'], t, ask=q, auto=auto) and not q:
                        sent.append(uid)
                        continue
                if about and not q and not any(x.get('new') for x in about):
                    continue
                if not (q or crit or type_ in NOW):
                    continue            # подождёт утренней сводки, в колокольчике уже есть
            if p['types'][type_] != TG or (not crit and not silent and self.quiet_now(p, now)):
                continue
            try:
                if document is not None:
                    await self.bot.send_document(uid, self.file(document), caption=text[:1024], parse_mode='HTML',
                                                 reply_markup=markup, disable_notification=silent)
                else:
                    parts = chunks(text)
                    for i, part in enumerate(parts, 1):
                        await self.bot.send_message(uid, part, parse_mode='HTML', reply_markup=markup if i == len(parts) else None,
                                                    disable_web_page_preview=True, disable_notification=silent)
                sent.append(uid)
            except Exception as e:  # noqa: BLE001 — получатель мог не запускать бота или заблокировать его
                log.info('notify %s %s: %s', type_, uid, e)
        return sent

    @staticmethod
    def file(path):
        from aiogram.types import FSInputFile
        return FSInputFile(str(path))

    # ───────── лента ─────────
    def feed(self, uid: int, cat: str = '', before: int | None = None, limit: int = 50, q: str = '') -> dict:
        types = [t for t, d in TYPES.items() if d[0] == cat] if cat in CATEGORIES else None
        rows = self.store.events_for(uid, types, before, limit, q)
        read = int(self.store.get(f'notif_read:{uid}') or 0)
        return {'items': [{**r, 'cat': TYPES.get(r['type'], ('system',))[0], 'title': TYPES.get(r['type'], ('', ''))[1],
                           'crit': TYPES.get(r['type'], ('', '', '', False))[3], 'unread': r['id'] > read} for r in rows],
                'unread': self.store.unread_events(uid, read)}

    def mark_read(self, uid: int) -> None:
        last = self.store.events_for(uid, limit=1)
        if last:
            self.store.set(f'notif_read:{uid}', str(last[0]['id']))

    def unread(self, uid: int) -> int:
        return self.store.unread_events(uid, int(self.store.get(f'notif_read:{uid}') or 0))
