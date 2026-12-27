"""Главное меню в Telegram: что происходит с нодами и куда нажать.

Числа — из кэша панелей и мониторинга, поэтому меню открывается сразу; в панели идём только по кнопке «Обновить».
"""
from __future__ import annotations

import asyncio
import html
import time

from . import cards
from .avatar import DOWN
from .pcache import CACHE
from .status import RED

OLD = 20 * 60        # фоновый опрос панелей — раз в 15 минут: данные старше значит, что он не удался
WARM = 5 * 60        # старше — попросить свежие в фоне, ответа не ждём
AGAIN = 4            # «Обновить» чаще раза в столько секунд не ходит в панели
WAIT = 10            # сколько ждать панели по кнопке
_last: dict[int, float] = {}


num = cards.num


def groups_n(n: int) -> str:
    return f'{n} {cards.plural(n, "группа", "группы", "групп")}'


def nodes_n(n: int) -> str:
    return f'{num(n)} {cards.plural(n, "нода", "ноды", "нод")}'


def _addr(prof: dict) -> str:
    return str(prof.get('panel_url') or '').rstrip('/').lower() or f'#{prof["id"]}'


def once(profs: list[dict]) -> list[dict]:
    """По одной группе на панель: две группы на одной панели показали бы те же ноды и тех же людей дважды."""
    seen: dict[str, dict] = {}
    for p in profs:
        seen.setdefault(_addr(p), p)
    return list(seen.values())


def uniq(pilot, prof: dict, now: float) -> int | None:
    """Сколько разных людей онлайн — из последнего фонового замера. None — панель такого не отдаёт или замер старый."""
    last = (pilot.get(f'ap:gonl:{prof["id"]}').get('last') or []) if pilot is not None else []
    return last[-1][2] if last and len(last[-1]) > 2 and now - last[-1][0] < OLD else None


def count(store, pilot, profs: list[dict], now: float | None = None) -> dict:
    """Ноды и онлайн групп: on — включённые в панели, up — работают, down — нет, old — свежих данных нет.
    Работает — есть связь с панелью и мониторинг не считает недоступной из России. Выключенные вручную не в счёт."""
    now = now or time.time()
    r = {'on': 0, 'up': 0, 'down': [], 'old': 0, 'blind': 0, 'online': 0, 'people': 0}
    for p in once(profs):
        nodes, age = CACHE.peek(p, 'nodes'), CACHE.age(p, 'nodes')
        lost = bool(pilot is not None and pilot.get(f'ap:pdown:{p["id"]}').get('told'))
        if nodes is None:
            r['blind'] += 1
            r['people'] = None
            continue
        on = [n for n in nodes if isinstance(n, dict) and not n.get('isDisabled')]
        r['on'] += len(on)
        if lost or age > OLD:
            r['old'] += len(on)
            r['people'] = None
            continue
        mon = [st for st in store.mon_all(f'{p["id"]}:').values() if st.get('status') in DOWN and st.get('kind', 'node') == 'node']
        ids, addrs = {st.get('uuid') for st in mon}, {st.get('addr') for st in mon}
        bad = [n for n in on if not n.get('isConnected') or n.get('uuid') in ids or n.get('address') in addrs]
        r['down'] += [str(n.get('name') or '') for n in bad]
        r['up'] += len(on) - len(bad)
        r['online'] += sum(int(n.get('usersOnline') or 0) for n in on)
        u = uniq(pilot, p, now)
        r['people'] = None if u is None or r['people'] is None else r['people'] + u
    return r


def level(store, pilot, front: list[dict], c: dict) -> str:
    """Светофор — тот же, что у кнопки «Панель» и аватарки: ok, warn, crit; '' — судить не по чему."""
    trouble = set(pilot.avatar.trouble(front)) if pilot is not None else set()
    n = len(trouble | set(c['down']))
    if n >= RED:
        return 'crit'
    if n:
        return 'warn'
    return '' if c['old'] or c['blind'] or not c['on'] else 'ok'


VERDICT = {'ok': '✅ <b>Все системы работают штатно</b>', 'warn': '⚠️ <b>Требуется внимание</b>',
           'crit': '🚨 <b>Обнаружены критические проблемы</b>', '': '🕓 <b>Нет свежих данных — нажмите «Обновить»</b>'}


def text(store, pilot, uid: int, profs: list[dict], issues: list[str], jobs: int, now: float | None = None) -> str:
    from .notify import background
    head = '🦫 <b>BobrNet</b>\n' + ('<i>Ваша инфраструктура под контролем.</i>' if profs and not issues else '<i>Серверы и ноды Remnawave.</i>')
    out = [head]
    if issues:
        out.append('Чтобы начать, в панели управления: ' + ', '.join(html.escape(x) for x in issues) + '.')
    if profs:
        ids = background(store, uid)
        back, front = [p for p in profs if p['id'] in ids], [p for p in profs if p['id'] not in ids]
        c = count(store, pilot, profs, now)
        rows = []
        if c['on']:
            rows.append(f'📶 В сети — <b>{num(c["up"])}</b> из <b>{num(c["on"])}</b>')
        if c['down']:
            rows.append(f'📵 Недоступно — <b>{num(len(c["down"]))}</b>')
        if c['old']:
            rows.append(f'🕓 Нет свежих данных — <b>{num(c["old"])}</b>')
        if c['blind']:
            rows.append(f'🕓 Панель ещё не ответила — <b>{c["blind"]}</b>')
        rows.append(f'🗂️ Групп — <b>{len(profs)}</b>')
        if c['on'] > c['old']:
            rows.append(f'👥 Онлайн — <b>{num(c["online"])}</b>' + (f' · разных людей <b>{num(c["people"])}</b>' if c['people'] and c['people'] < c['online'] else ''))
        out += ['📊 <b>Состояние инфраструктуры</b>', '\n'.join(rows)]
        f = count(store, pilot, front, now) if back else c
        if back and front:      # из-за этого числа здесь больше, чем в «Сводке»: скажем прямо
            b = count(store, pilot, [p for p in back if _addr(p) not in {_addr(x) for x in front}], now)
            out.append(f'🌙 Из них в фоне — {groups_n(len(back))}: {nodes_n(b["on"])}, онлайн {num(b["online"])}' + (f', недоступно {len(b["down"])}' if b['down'] else '')
                       + '. В «Сводку» и статус ниже не входят')
        if jobs:
            out.append(f'⏳ Активных задач — <b>{jobs}</b>')
        lv = level(store, pilot, front or back, f if front else c)
        # в фоне что-то лежит — «все системы» было бы неправдой
        out.append('✅ <b>Основные группы работают штатно</b>' if lv == 'ok' and len(c['down']) > len(f['down']) else VERDICT[lv])
    elif jobs:
        out.append(f'⏳ Активных задач — <b>{jobs}</b>')
    return '\n\n'.join(out)


def keyboard(jobs: int, asks: int, admin_button=None):
    n = lambda t, k: f'{t} ({k})' if k else t  # noqa: E731
    b = cards.button
    return cards.rows([b('🚀 Развернуть ноды', data='m:deploy', style='primary')],
                      [b(n('📋 Задачи', jobs), data='m:jobs'), b('🗂️ Группы', data='m:groups')],
                      [b('📊 Сводка', data='m:sum'), b(n('❓ Решения', asks), data='m:asks', style='primary' if asks else None)],
                      [b('🔄 Обновить', data='m:refresh')], [admin_button])


async def asks(store, pilot, uid: int, profs: list[dict]) -> list[dict]:
    """Вопросы, которые ждут человека: по его группам, кроме тех, что в фоне."""
    if pilot is None:
        return []
    from .notify import background
    back = background(store, uid)
    return await pilot.decisions.items([p for p in profs if p['id'] not in back])


def warm(profs: list[dict]) -> None:
    """Давно не обновлялось — спросить панели в фоне. Меню этого не ждёт."""
    for p in once(profs):
        age = CACHE.age(p, 'nodes')
        if p.get('panel_url') and (age is None or age > WARM):
            CACHE.touch(p, 'nodes')


def too_soon(uid: int, now: float | None = None) -> bool:
    now = now or time.monotonic()
    if now - _last.get(uid, -AGAIN) < AGAIN:
        return True
    _last[uid] = now
    return False


async def refresh(profs: list[dict]) -> int:
    """Свежие ноды всех групп сразу. Возвращает, сколько панелей не ответили."""
    async def one(p):
        try:
            await asyncio.wait_for(CACHE.get(p, 'nodes', stale_ok=False, fresh_for=AGAIN), WAIT)
            return 0
        except Exception:  # noqa: BLE001 — панель молчит: остальные всё равно обновим
            return 1
    return sum(await asyncio.gather(*(one(p) for p in once(profs) if p.get('panel_url'))))


def banner(store, public_url: str):
    """Место под картинку 3:1 над меню. Адрес картинки — в настройке menu_banner (полный или путь на нашем сайте); пусто — картинки нет.
    Это предпросмотр ссылки, а не фото: сообщение остаётся текстом, и разделы по-прежнему открываются в нём же."""
    from aiogram.types import LinkPreviewOptions
    url = store.get('menu_banner') or ''
    if url.startswith('/') and public_url.startswith('https://'):
        url = public_url.rstrip('/') + url
    return LinkPreviewOptions(url=url, show_above_text=True, prefer_large_media=True) if url.startswith('https://') else None
