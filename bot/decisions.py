"""Решения: одна очередь вопросов, на которые бот не отвечает сам.

Сюда попадает только то, что стоит денег, касается клиента или может что-то сломать: платный шаг починки, докупка ноды,
продление сервера, перезагрузка серверов, подозрительный клиент. У вопроса есть цена, риск и ответ «да» или «нет».
Починка, нагрузка и Страж свои вопросы хранят сами — здесь они только показаны; продление и перезагрузка лежат в dec:items.
"""
from __future__ import annotations

import asyncio
import hashlib
import html
import json
import logging
import time

from .bcloud import BcloudError
from .services import bcloud_from, buyer_of

log = logging.getLogger(__name__)
KEEP = 14 * 86400


def rub(kop) -> str:
    return f'{round((kop or 0) / 100)} ₽'


def tok(key: str) -> str:
    return hashlib.sha1(key.encode()).hexdigest()[:8]


class Decisions:
    def __init__(self, pilot):
        self.p, self.store, self.monitor = pilot, pilot.store, None   # monitor задаётся в main
        self.busy: set[str] = set()

    # ── свои вопросы ──
    def mem(self) -> dict:
        try:
            m = json.loads(self.store.get('dec:items') or '{}')
        except ValueError:
            m = {}
        now = time.time()
        return {k: x for k, x in m.items() if now < x.get('exp', 0)}

    def put(self, key: str, x: dict | None) -> None:
        m = self.mem()
        m.pop(key, None)
        if x:
            m[key] = x
        self.store.set('dec:items', json.dumps(m, ensure_ascii=False))

    async def ask(self, prof: dict, key: str, x: dict, icon: str = '❓') -> None:
        """Новый вопрос: в очередь и сразу в Telegram с кнопками."""
        from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
        x = {'pid': prof['id'], 'at': int(time.time()), 'exp': time.time() + KEEP, **x}
        self.put(key, x)
        e = html.escape
        text = f'{icon} <b>{e(x["title"])}</b> · {e(prof["name"])}\n{e(x["what"])}' + (f'\n\nЦена: {e(x["price"])}' if x.get('price') else '') + (f'\nРиск: {e(x["risk"])}' if x.get('risk') else '')
        t = tok(key)
        mk = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=x['yes'], callback_data=f'dc:y:{t}'), InlineKeyboardButton(text=x['no'], callback_data=f'dc:n:{t}')]])
        await self.p.notify.emit('system.decision', text, prof, mk, ask=True)

    async def ask_rent(self, prof: dict, s: dict) -> None:
        from .engine import days_ru
        name, left = s['domain'] or s['name'] or s['ip'], max(0, int(s['days_left']))
        await self.ask(prof, f'rent:{s["id"]}', {
            'kind': 'rent', 'sid': s['id'], 'till': s['expires_at'], 'exp': time.time() + max(0.2, s['days_left']) * 86400,
            'title': f'Продлить {name}?', 'what': f'Аренда кончится через {days_ru(left)}, автопродление выключено. Не продлить — сервер удалят вместе с нодой.',
            'price': f'{rub(s["price_kop"])} за 30 дней с баланса Bobr Cloud', 'risk': '', 'yes': f'Продлить за {rub(s["price_kop"])}', 'no': 'Не продлевать'}, '💳')

    async def ask_reboot(self, prof: dict, rows: list[dict]) -> None:
        names = ', '.join(x['name'] for x in rows[:10]) + (f' и ещё {len(rows) - 10}' if len(rows) > 10 else '')
        await self.ask(prof, f'reboot:{prof["id"]}', {
            'kind': 'reboot', 'uuids': [x['uuid'] for x in rows], 'title': 'Перезагрузить серверы?' if len(rows) > 1 else f'Перезагрузить {rows[0]["name"]}?',
            'what': f'Поставлено новое ядро, оно заработает только после перезагрузки: {names}.', 'price': '',
            'risk': 'каждая нода пропадёт на минуту-две, по одной; не вернулась — на остальных остановлюсь', 'yes': 'Перезагрузить', 'no': 'Не сейчас'}, '🔄')

    # ── вся очередь ──
    async def items(self, profs: list[dict]) -> list[dict]:
        names, out = {p['id']: p['name'] for p in profs}, []
        for k, x in self.mem().items():
            if x['pid'] in names:
                out.append({'key': k, 'can': True, **{f: x.get(f, '') for f in ('kind', 'pid', 'at', 'title', 'what', 'price', 'risk', 'yes', 'no')}})
        for p in profs:
            for st in self.store.mon_all(f'{p["id"]}:').values():
                if st.get('status') not in ('confirm', 'gave_up') or not st.get('tok') or st.get('kind', 'node') != 'node':
                    continue
                step, name = st.get('step') if st['status'] == 'confirm' else '', st.get('name') or st.get('addr') or ''
                base = {'key': f'mon:{st["tok"]}', 'pid': p['id'], 'uuid': st.get('uuid') or '', 'at': int(st.get('since') or 0), 'no': 'Не трогать'}
                if step == 'reip':
                    out.append({**base, 'kind': 'reip', 'can': True, 'title': f'Сменить IP у {name}?', 'what': 'Из России нода не открывается, ' + (f'сделано: {did} — не помогло.' if (did := self.monitor.tried(st) if self.monitor else '') else 'бесплатные шаги тут не помогут.'),
                                'price': 'платно, с баланса Bobr Cloud', 'risk': 'адрес, DNS и панель бот обновит сам; клиенты этой ноды переподключатся', 'yes': 'Сменить IP'})
                elif step == 'replace':
                    out.append({**base, 'kind': 'replace', 'can': False, 'title': f'Купить новую ноду вместо {name}?', 'what': 'Из России нода не открывается, ' + (f'сделано: {did} — не помогло.' if (did := self.monitor.tried(st) if self.monitor else '') else 'остальные шаги тут не помогут.'),
                                'price': 'по тарифу, который выберете', 'risk': '', 'yes': 'Выбрать и купить'})
                elif st.get('dead'):
                    out.append({**base, 'kind': 'node', 'can': False, 'title': f'{name}: сервер не отвечает', 'what': 'Не отвечает нигде: ни панели, ни по SSH. Проверьте у хостера, не кончилась ли оплата. '
                                'Нужна замена — её можно купить на странице ноды.', 'price': '', 'risk': '', 'yes': 'Открыть ноду'})
                else:
                    out.append({**base, 'kind': 'node', 'can': False, 'title': f'{name}: починить не получилось', 'what': 'Из России нода не открывается, все разрешённые шаги испробованы.',
                                'price': '', 'risk': '', 'yes': 'Открыть ноду'})
            last = self.p.guard.get(f'guard:last:{p["id"]}', {})
            told = {v.get('key') for v in self.p.guard.get(f'guard:tok:{p["id"]}', {}).values() if time.time() - v.get('ts', 0) < KEEP}
            ok = set(self.p.guard.get(f'guard:ok:{p["id"]}', []))
            for f in last.get('found') or []:
                if f['key'] in told and f['key'] not in ok and not f.get('calm'):
                    out.append({'key': f'guard:{p["id"]}:{f["key"]}', 'kind': 'guard', 'can': False, 'pid': p['id'], 'user': f['key'], 'at': int(last.get('at') or 0),
                                'title': f'Клиент {f.get("handle") or f["name"]}: похоже на нарушение', 'what': '; '.join((f.get('reasons') or [])[:3]) + (f'. Нейросеть: {f["ai"]}' if f.get('ai') else ''),
                                'price': '', 'risk': 'можно зря обидеть нормального клиента', 'yes': 'Разобраться', 'no': 'Всё в порядке'})
        for a in self.p.scale_pending():
            if a['pid'] in names:
                out.append({'key': f'scale:{a["tok"]}', 'kind': 'scale', 'can': False, 'pid': a['pid'], 'tok': a['tok'], 'at': int(a.get('at') or 0), 'title': f'Докупить ноду рядом с {a.get("name") or a["addr"]}?',
                            'what': 'Нода перегружена, вторая в той же стране разделит нагрузку.', 'price': f'{a.get("label", "")}, {rub(a.get("price"))} в месяц', 'risk': '', 'yes': 'Выбрать и докупить', 'no': 'Не нужно'})
        return sorted(({**x, 'group': names[x['pid']]} for x in out), key=lambda x: (x['kind'] == 'guard', -x['at']))

    async def answer(self, key: str, yes: bool, profs: list[dict]) -> str:
        """Ответ на вопрос. ValueError — вопрос устарел или решается только в панели."""
        x = next((i for i in await self.items(profs) if i['key'] == key), None)
        if not x:
            raise ValueError('Вопрос уже решён или устарел')
        if yes and not x['can']:
            raise ValueError('Тут нужно выбрать подробности — откройте «Решения» в панели')
        if key in self.busy:
            raise ValueError('Уже выполняю')
        self.busy.add(key)
        try:
            return await self._do(x, key, yes, next(p for p in profs if p['id'] == x['pid']))
        finally:
            self.busy.discard(key)

    async def _do(self, x: dict, key: str, yes: bool, prof: dict) -> str:
        kind, rest = key.split(':', 1)
        if kind == 'mon':
            return await self.monitor.action(rest, 'confirm' if yes else 'ignore')
        if kind == 'guard':
            return await self.p.guard.act(prof, rest.split(':', 1)[1], 'ok')
        if kind == 'scale':
            self.p.scale_refuse(rest)
            return 'Не докупаю. Неделю не буду предлагать, о перегрузке напишу как обычно'
        m = self.mem()[key]
        self.put(key, None)          # сначала убрать: двойное нажатие не продлит дважды
        if kind == 'rent':
            k = f'ap:rent:{m["sid"]}'
            if not yes:
                self.p.put(k, {**self.p.get(k), 'no': m['till']})
                return 'Не продлеваю. Больше не спрошу'
            bc = bcloud_from(self.store, buyer_of(self.store, prof))
            bc.RETRY_FOR = 8
            try:
                now = next((s for s in await bc.servers() if int(s['id']) == int(m['sid'])), None)
                if now is None or now.get('expires_at') != m['till']:
                    return 'Сервер уже продлён или удалён'
                await bc.renew(m['sid'])
            except BcloudError as e:
                if getattr(e, 'sent', False):     # запрос мог дойти — второй раз не предлагаем
                    return 'Bobr Cloud не ответил, продлился ли сервер. Проверьте срок в «Аренде»'
                self.put(key, m)
                return f'❌ Не продлил: {e}'
            return 'Продлил на 30 дней'
        if not yes:
            return 'Хорошо, напомню после следующего обновления'
        if not self.p.osup.start(prof, only=m['uuids']):
            self.put(key, m)
            return 'Сейчас идёт обновление серверов — ответьте, когда закончится'
        return 'Перезагружаю по одному. Итог напишу'
