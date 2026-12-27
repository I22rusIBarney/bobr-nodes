"""Дежурный: одна авария — одно сообщение.

В спокойном режиме всё, что случилось с нодами (пропала, чиню, кого задело, вернулась), собирается в одно сообщение
Telegram, и оно обновляется на месте. Упала ещё одна нода — сообщение приходит заново, прежнее убирается.
Отдельно и сразу приходят только вопросы, на которые нужен ответ, и критичное, не связанное с нодами.
Остальное ждёт утренней сводки.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import html
import json
import logging
import re
import time

log = logging.getLogger(__name__)

JOIN = 15 * 60          # всё закончилось раньше этого срока — новая беда идёт в то же сообщение
MAX_AGE = 12 * 3600     # дольше одно сообщение не ведём
NODES, LINES = 8, 6

# вопросы и сбои, которые без человека не решатся, — сразу; эти типы — никогда не вопрос, даже с кнопками
NEVER = {'survey.ask', 'system.update_available', 'node.load', 'node.version'}
# сбой, о котором дежурный обязан сказать сразу, хотя он и не критичный для тихих часов
NOW = {'security.ssh', 'security.web', 'system.host', 'panel.release', 'money.balance', 'report.new', 'system.decision', 'torrent.hook'}


def first(text: str) -> str:
    """Суть события одной строкой: без заголовка с именем ноды и без разметки."""
    from .notify import plain
    rows = [x.strip() for x in plain(text).splitlines() if x.strip()]
    t = rows[1] if len(rows) > 1 else rows[0] if rows else ''
    t = re.sub(r'\s+', ' ', t)
    return t if len(t) <= 160 else t[:157].rstrip() + '…'


def is_ask(type_: str, markup) -> bool:
    """Ждёт ли сообщение ответа: на нём есть кнопка действия, а не просто «Открыть панель»."""
    if type_ in NEVER or markup is None:
        return False
    rows = getattr(markup, 'inline_keyboard', None) or []
    return any((getattr(b, 'callback_data', None) or 'cd:').partition(':')[0] != 'cd' for r in rows for b in r)    # cd: — оборот карточки, не вопрос


def clock(ts: float, tz: int | None, start: float) -> str:
    if tz is None:
        m = round((ts - start) / 60)
        return f'+{m} мин' if m else 'сразу'
    return (dt.datetime.fromtimestamp(ts, dt.timezone.utc) + dt.timedelta(minutes=tz)).strftime('%H:%M')


def span(sec: float) -> str:
    m = max(1, round(sec / 60))
    return f'{m} мин' if m < 60 else f'{m // 60} ч {m % 60} мин' if m % 60 else f'{m // 60} ч'


def render(box: dict, tz: int | None, now: float) -> str:
    e, items = html.escape, list(box['items'].values())
    bad = [x for x in items if not x.get('end')]
    if not bad:
        end = max(x['end'] for x in items)
        head = f'🟢 <b>{"Всё снова работает" if len(items) > 1 else e(items[0]["name"]) + " снова работает"}</b>\nДлилось {span(end - box["at"])}'
    elif len(items) == 1:
        head = f'🔴 <b>{e(items[0]["name"])}</b> · {e(items[0]["group"])}'
    else:
        head = f'🔴 <b>Не работают: {len(bad)} из {len(items)}</b>'
    out = [head]
    for x in sorted(items, key=lambda x: bool(x.get('end')))[:NODES]:
        rows = x['rows']
        skip = len(rows) - LINES
        rows = rows if skip <= 0 else [rows[0], *rows[-(LINES - 1):]]
        block = [f'{"🟢" if x.get("end") else "🔴"} <b>{e(x["name"])}</b>' + (f' — не было {span(x["end"] - x["at"])}' if x.get('end') else '')] if len(items) > 1 else []
        for i, (ts, t) in enumerate(rows):
            if i == 1 and skip > 0:
                block.append(f'… ещё {skip}')
            block.append(f'<i>{clock(ts, tz, box["at"])}</i>  {e(t)}')
        out.append('\n'.join(block))
    if len(items) > NODES:
        out.append(f'… и ещё {len(items) - NODES}')
    if bad:
        out.append('❗️ <b>Нужны вы</b> — вопрос отдельным сообщением.' if any(x.get('ask') for x in bad) else
                   'От вас ничего не нужно: занимаюсь сам, это сообщение обновляется.' if any(x.get('auto') for x in bad) else 'Слежу. Это сообщение обновляется.')
    return '\n\n'.join(out)[:4000]


class Duty:
    def __init__(self, store, bot):
        self.store, self.bot, self.locks = store, bot, {}

    def get(self, uid: int) -> dict:
        try:
            return json.loads(self.store.get(f'duty:{uid}') or '{}')
        except ValueError:
            return {}

    async def add(self, uid: int, what: list[dict], text: str, tz: int | None, now: float, ask: bool = False, auto: bool = False) -> bool:
        """what — [{key, name, group, end}]: о каких нодах событие; end — нода снова работает."""
        async with self.locks.setdefault(uid, asyncio.Lock()):
            box = self.get(uid)
            items = box.get('items') or {}
            alive = any(not x.get('end') for x in items.values())
            fits = box and now - box['at'] < MAX_AGE and (alive or now - box.get('upd', 0) < JOIN)
            if not fits:
                if all(w.get('end') for w in what) or not any(w.get('new') for w in what):
                    # о начале не писали (или сообщение уже закрыто) — новое ради конца не заводим
                    return False
                box, items = {'at': now, 'items': {}}, {}
            line, fresh = first(text), False
            for w in what:
                x = items.get(w['key'])
                if x is None or (x.get('end') and w.get('new')):
                    if not w.get('new'):
                        continue
                    fresh = True
                    x = items[w['key']] = {'name': w['name'], 'group': w['group'], 'at': now, 'rows': (x or {}).get('rows', [])}
                say = w.get('line') or line
                if not x['rows'] or x['rows'][-1][1] != say:
                    x['rows'] = [*x['rows'], [int(now), say]][-30:]
                # связь с панелью и доступность из России — разные беды: нода работает, когда кончились обе
                src = set(x.get('src') or [])
                src = src | {w.get('src', '')} if w.get('new') else src - {w.get('src', '')} if w.get('end') else src
                x['src'] = sorted(src)
                if w.get('end') and not src:
                    x['end'], x['ask'] = now, False
                else:
                    x['ask'] = ask or (x.get('ask', False) and not auto)
                    x['auto'] = auto or x.get('auto', False)
            box.update(items=items, upd=now)
            msg = render(box, tz, now)
            mid = box.get('mid')
            again = fresh and mid and now - box.get('sent', 0) > 60
            try:
                if mid and not again:
                    await self.bot.edit_message_text(msg, chat_id=uid, message_id=mid, parse_mode='HTML', disable_web_page_preview=True)
                else:
                    m = await self.bot.send_message(uid, msg, parse_mode='HTML', disable_web_page_preview=True)
                    box.update(mid=getattr(m, 'message_id', None), sent=now)
                    if again:
                        try:
                            await self.bot.delete_message(uid, mid)
                        except Exception:  # noqa: BLE001 — старое сообщение могли удалить
                            pass
            except Exception as ex:  # noqa: BLE001 — не вышло отредактировать: «не изменилось» или удалено
                if 'not modified' not in str(ex):
                    log.info('duty %s: %s', uid, ex)
                    box.pop('mid', None)      # следующее событие придёт новым сообщением
            self.store.set(f'duty:{uid}', json.dumps(box, ensure_ascii=False))
            return True


def digest(rows: list[dict], titles) -> list[str]:
    """Что было за сутки и не дошло до Telegram: по типам, самое частое — счётом. rows — события ленты, новые сверху."""
    by: dict[str, list[dict]] = {}
    for r in rows:
        by.setdefault(r['type'], []).append(r)
    out = []
    for t, xs in sorted(by.items(), key=lambda kv: -len(kv[1])):
        seen = list(dict.fromkeys(re.sub(r'\s+', ' ', ' — '.join([y.strip() for y in x['text'].splitlines() if y.strip()][:2])) for x in xs))
        out.append(f'• {html.escape(titles(t))}' + (f' ×{len(xs)}' if len(xs) > 1 else '') + f': {html.escape(seen[0][:140])}' + ('…' if len(seen[0]) > 140 else ''))
    return out[:10] + ([f'… и ещё {len(out) - 10}'] if len(out) > 10 else [])
