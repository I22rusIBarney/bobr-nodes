"""Мониторинг доступности нод из России и починка.

Цикл (раз в ~5 минут): опросить все чекеры → по каждой группе с подпиской сопоставить проверки с нодами панели →
нода «недоступна», если её не пропускает большинство исправных чекеров. После FAILS_TO_ALERT таких циклов подряд —
сообщение и, по настройке группы, починка по шагам: Final Mask и свой порт → переустановка другим скриптом →
запасной XHTTP через CDN → смена IP в Bobr Cloud (платно) → новая нода в той же локации. После каждого шага ждём RECOVER_CYCLES
циклов: нода ожила — готово, нет — следующий шаг.

Состояние ноды хранится по ключу «группа:адрес ноды» (домен не меняется при смене IP и переустановке)."""
from __future__ import annotations

import asyncio
import json
import re
import hashlib
import html
import logging
import secrets
import statistics
import time

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from . import autowatch, checker as ck, hosthist
from . import engine
from . import services as svc
from . import sshaccess, subfeed
from .bcloud import BcloudError
from .diagnose import REGION_NAMES
from .notify import Notifier
from .pcache import CACHE
from .runner import cf_token_of
from .spare import Spares
from .store import ACTIVE, Store
from .viaexit import is_chain, is_copy

log = logging.getLogger(__name__)

STEPS = ['mask', 'script', 'xhttp', 'reip', 'replace']  # порядок по умолчанию: платная смена IP — перед покупкой
STEP_LABEL = {'mask': 'Final Mask и свой порт', 'script': 'переустановка другим скриптом',
              'xhttp': 'запасной XHTTP через CDN', 'reip': 'смена IP в Bobr Cloud', 'replace': 'новая нода в той же локации'}
MODES = {'watch': 'только показывать', 'notify': 'сообщать', 'ask': 'сообщать и предлагать починку', 'auto': 'чинить сам, платное — после подтверждения'}
PAID = ('reip', 'replace')  # платные шаги: бот готовит их, но выполняет только после подтверждения администратора
OLD = {'panel': 'убрать из панели, сервер оставить', 'delete': 'убрать из панели и удалить в Bobr Cloud', 'keep': 'ничего не трогать'}
PRECHECK = {'stop': 'остановить установку и сообщить', 'reip': 'сменить IP один раз (платно) и проверить снова', 'off': 'не проверять'}
BUY_LAST = {'cheapest': 'самый дешёвый тариф в локации', 'none': 'не покупать — сообщить'}
SKIP_DEFAULT = 'АВТО-ВЫБОР, АВТОВЫБОР, AUTO-SELECT, NORMAL'  # общий балансировщик: его ноды проверяются и так
DEFAULTS = {'mon_buy': [{'type': 'same'}], 'mon_buy_last': 'cheapest', 'mon_skip': SKIP_DEFAULT,
            'mon_sub': '', 'mon_mode': 'ask', 'mon_steps': list(STEPS), 'mon_script': None, 'mon_port': 8443,
            'mon_old': 'panel', 'mon_max_buys': 2, 'mon_quiet': False, 'mon_mute': [], 'mon_precheck': 'stop', 'mon_ai': True, 'mon_speed': True, 'mon_auto': True}
FAILS_TO_ALERT = 3
ALIVE_CHECKS = 4  # сервер снова на связи с панелью: столько проверок ждём, прежде чем винить блокировку (чекеры ещё показывают старый замер)
OK_GAP = 270  # две удачные проверки с таким перерывом — разные замеры чекеров (они обновляются раз в 5 минут)
UP_TO_CLEAR = 2  # столько проверок подряд нода проходит — тогда «снова доступна» (одна удачная — ещё не возврат)
TROUBLE = ('down', 'repairing', 'gave_up', 'ignored', 'confirm')
FLAP_WINDOW = 24 * 3600
FLAP_ALERTS = 3  # столько пропаданий за FLAP_WINDOW — нода «мигает»: дальше о ней только в ленте, пока не успокоится
DEGRADE_HIST = 288  # задержек на ноду для «обычной» (сутки при опросе раз в 5 минут)
DEGRADE_RUN = 6  # ухудшение держится столько проверок подряд (полчаса) — разовые всплески не в счёт
DEGRADE_EVERY = 24 * 3600
RECOVER_CYCLES = 2


def settings_of(prof: dict) -> dict:
    out = {k: prof[k] if prof.get(k) is not None else v for k, v in DEFAULTS.items()}
    out['mon_steps'] = list(dict.fromkeys(x for x in (out['mon_steps'] or []) if x in STEPS))  # порядок — как задан
    out['mon_buy'] = list(out['mon_buy'] or [])
    out['mon_quiet'] = bool(out['mon_quiet'])
    out['mon_mute'] = [str(x) for x in (out['mon_mute'] or []) if x][:500]
    return out


def watched_hosts(prof: dict) -> dict[str, bool]:
    """Выбор администратора: UUID хоста → проверять ли его отдельно (нет в словаре — по умолчанию)."""
    return {str(k): bool(v) for k, v in (prof.get('mon_hosts') or {}).items()}


def host_kinds(hosts: list[dict], loose: set[str], injectors: set[str]) -> dict[str, str]:
    """Хост → loose (без ноды), node (вход ноды), balancer (шаблон собирает хосты), disabled."""
    return {h['uuid']: 'disabled' if h.get('isDisabled') else 'balancer' if h.get('xrayJsonTemplateUuid') in injectors
            else 'loose' if h['uuid'] in loose else 'node' for h in hosts}


def clean_settings(raw: dict, cur: dict, scripts: list[dict]) -> dict:
    """Настройки мониторинга группы из админки → проверенные значения (ValueError с понятным текстом)."""
    out = settings_of(cur)
    if 'mon_sub' in raw and raw['mon_sub'] is not None:
        v = str(raw['mon_sub']).strip()
        if v or not cur.get('mon_sub'):  # пусто — оставить текущую (поле секретное); «-» — убрать
            out['mon_sub'] = ck.check_sub_url(v)
    if raw.get('mon_mode') is not None:
        if raw['mon_mode'] not in MODES:
            raise ValueError('режим мониторинга: watch, notify, ask или auto')
        out['mon_mode'] = raw['mon_mode']
    if raw.get('mon_steps') is not None:
        steps = raw['mon_steps']
        if not isinstance(steps, list) or any(x not in STEPS for x in steps) or len(set(steps)) != len(steps):
            raise ValueError('шаги починки: ' + ', '.join(STEPS) + ', каждый не больше раза')
        out['mon_steps'] = list(steps)  # включённые шаги в заданном порядке
    if raw.get('mon_buy') is not None:
        out['mon_buy'] = clean_buy(raw['mon_buy'])
    if raw.get('mon_ai') is not None:
        out['mon_ai'] = bool(raw['mon_ai'])
    if raw.get('mon_speed') is not None:
        out['mon_speed'] = bool(raw['mon_speed'])
    if raw.get('mon_auto') is not None:
        out['mon_auto'] = bool(raw['mon_auto'])
    if raw.get('mon_quiet') is not None:
        out['mon_quiet'] = bool(raw['mon_quiet'])
    if raw.get('mon_skip') is not None:
        out['mon_skip'] = ', '.join(w.strip() for w in str(raw['mon_skip']).split(',') if w.strip())[:300]
    if raw.get('mon_buy_last') is not None:
        if raw['mon_buy_last'] not in BUY_LAST:
            raise ValueError('если ни одна конфигурация не подошла: cheapest или none')
        out['mon_buy_last'] = raw['mon_buy_last']
    if 'mon_script' in raw:
        sid = raw['mon_script']
        if sid not in (None, '', 0):
            sc = next((x for x in scripts if x['id'] == int(sid)), None)
            if not sc or sc.get('status') != 'approved':
                raise ValueError('скрипт для переустановки: только утверждённый из «Моих скриптов»')
            out['mon_script'] = int(sid)
        else:
            out['mon_script'] = None
    if raw.get('mon_port') is not None:
        try:
            out['mon_port'] = engine.public_port(raw['mon_port'], int(cur.get('node_port') or 2222)) or 443
        except engine.StepError as e:
            raise ValueError(str(e)) from None
    if raw.get('mon_precheck') is not None:
        if raw['mon_precheck'] not in PRECHECK:
            raise ValueError('новый IP заблокирован: stop, reip или off')
        out['mon_precheck'] = raw['mon_precheck']
    if raw.get('mon_old') is not None:
        if raw['mon_old'] not in OLD:
            raise ValueError('старый сервер: panel, delete или keep')
        out['mon_old'] = raw['mon_old']
    if raw.get('mon_max_buys') is not None:
        try:
            n = int(raw['mon_max_buys'])
        except (TypeError, ValueError):
            n = -1
        if not 0 <= n <= 20:
            raise ValueError('покупок в сутки: от 0 до 20')
        out['mon_max_buys'] = n
    return out


def clean_buy(raw) -> list[dict]:
    """Конфигурации новой ноды по приоритету: same — как у старой, preset — готовый тариф с такими vCPU/памятью/диском,
    custom — своя конфигурация (конструктор Bobr Cloud)."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= 8:
        raise ValueError('конфигурации новой ноды: от 1 до 8 вариантов')
    out = []
    for c in raw:
        t = (c or {}).get('type') if isinstance(c, dict) else None
        if t == 'same':
            item = {'type': 'same'}
        elif t in ('preset', 'custom'):
            try:
                item = {'type': t, **{k: int(c[k]) for k in ('cpu', 'ram', 'disk')}}
            except (KeyError, TypeError, ValueError):
                raise ValueError('конфигурация: vCPU, память и диск числами') from None
            if not (1 <= item['cpu'] <= 256 and 1 <= item['ram'] <= 2048 and 5 <= item['disk'] <= 20000):
                raise ValueError('конфигурация: странные значения vCPU, памяти или диска')
        else:
            raise ValueError('конфигурация: same, preset или custom')
        if item not in out:
            out.append(item)
    return out


def spec_label(c: dict) -> str:
    if c['type'] == 'same':
        return 'как у старой ноды'
    return f'{c["cpu"]} vCPU · {c["ram"]} ГБ · {c["disk"]} ГБ' + (' (своя)' if c['type'] == 'custom' else '')


def kb(*rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d) for t, d in r] for r in rows if r])


class Monitor:
    def __init__(self, store: Store, runner, bot, admins: set[int], every: float = ck.INTERVAL, access=None):
        self.store, self.runner, self.bot, self.admins = store, runner, bot, admins
        from .speed import Speed
        self.speed = Speed(self)   # настоящая скорость нод через чекеры
        self.clients = None   # кого задела авария (задаётся в main)
        self.public_url = ''  # для кнопки «Выбрать и подтвердить» (ставит main.py)
        self.access = access  # кому писать о группе: её пользователю и/или администраторам
        self.upstreams = None  # подписки продавцов: их хост не открывается — перечитать подписку (ставит main.py)
        self.notify = Notifier(store, bot, access, admins)
        self.every = every
        self.covered = False
        self._empty: dict[tuple, int] = {}
        self._tried: dict[tuple, float] = {}
        self.results: dict[int, list[dict] | None] = {}  # последний опрос каждого чекера
        self.polled_at = 0.0
        self._lock = asyncio.Lock()
        self._bg: set[asyncio.Task] = set()
        self.spares = Spares(store, lambda prof, text: self.say(prof, text, type_='node.spare'), lambda ip, **k: self.ip_check(ip, **k), self.ip_of)
        self.advise_steps = None   # порядок бесплатных шагов от нейросети (aihelp.orderer); ставит main
        self.rent_why = None   # (группа, адрес ноды) → почему лёг сервер: rent | off | host | ''; ставит main
        self.ru_first, self.ru_every = 75.0, 60.0  # проверка новой ноды: первый опрос и дальше

    # ───────── чекеры ─────────

    def subs(self, ch: dict | None = None) -> list[tuple[int, str]]:
        """Подписки групп для чекера. Чекер пользователя стоит на его сервере, и .env с подписками он может прочитать —
        поэтому туда только подписки его групп; чекеры администратора проверяют все группы."""
        ps = [p for p in self.store.profiles() if p.get('mon_sub')]
        owner = int((ch or {}).get('created_by') or 0)
        if owner and self.access is not None:
            ps = [p for p in ps if self.access.owns(p, owner)]
        elif owner:
            ps = [p for p in ps if str(p.get('created_by') or '') == str(owner)]
        fed = (ch or {}).get('fed') or {}      # группы, чью подписку этот чекер сам не открывает: берёт файл от бота
        return [(p['id'], ck.feed_url(p['id']) if str(p['id']) in fed else p['mon_sub']) for p in ps]

    # ───────── подписка не доходит до чекера ─────────
    FEED_EVERY = 600        # подписку, которую передаём сами, обновляем не чаще
    FEED_RETRY = 3600       # не разобрались — смотрим ещё раз
    FEED_BACK = 86400       # раз в сутки проверяем, не открылась ли ссылка с чекера

    def why_of(self, pid: int) -> dict:
        try:
            return json.loads(self.store.get(f'mon_why:{pid}') or '{}')
        except ValueError:
            return {}

    async def heal_subs(self, results: dict, now_: bool = False) -> bool:
        """Чекер работает, а у группы на нём нет ни одного сервера: выяснить причину; не открывается ссылка — передать подписку
        файлом. True — набор на чекерах поменялся, нужно применить."""
        changed, t = False, time.time()
        for ch in self.store.checkers():
            if ch.get('status') != 'running' or not ch.get('api_password'):
                continue
            res = results.get(ch['id'])
            for pid, url in self.subs(ch):
                key = (ch['id'], pid)
                if any(p.get('subName') == ck.sub_name(pid) for p in res or []):
                    self._empty.pop(key, None)
                    continue
                n = self._empty[key] = self._empty.get(key, 0) + 1
                if (n < 2 or t - self._tried.get(key, 0) < self.FEED_RETRY) and not (now_ and t - self._tried.get(key, 0) > 120):
                    continue        # чекер только что запустился — первый раз не считаем
                self._tried[key] = t
                path, _, kh = self.keyfiles()
                prof = self.store.profile(pid)
                if not prof:
                    continue
                try:
                    changed |= await asyncio.to_thread(self._heal_one, ch, prof, path, kh)
                except Exception:  # noqa: BLE001
                    log.exception('heal sub %s on checker %s', pid, ch['id'])
        return changed

    def _tenant(self, prof: dict) -> bool:
        return svc.tenant_group(self.store, prof, self.admins)

    def _why(self, pid: int, ch: dict, text: str, ok: bool = False) -> None:
        w = self.why_of(pid)
        by = {k: v for k, v in (w.get('by') or {}).items() if self.store.checker(int(k))}
        by[str(ch['id'])] = {'name': ch.get('name') or 'Чекер', 'text': text, 'ok': ok}
        self.store.set(f'mon_why:{pid}', json.dumps({'at': int(time.time()), 'by': by}, ensure_ascii=False))

    def _heal_one(self, ch: dict, prof: dict, path: str, kh: str) -> bool:
        pid = prof['id']
        if str(pid) in (ch.get('fed') or {}):
            self._why(pid, ch, 'подписку передал сам, но чекер не взял из неё ни одного сервера')
            fed = {**ch['fed'], str(pid): {**ch['fed'][str(pid)], 'put': 0, 'mark': ''}}     # файла может не быть — положить заново
            self.store.patch_checker(ch['id'], fed=fed)
            return False
        try:
            subfeed.load(prof['mon_sub'], self._tenant(prof))
        except engine.StepError as e:      # не открылась и у бота — дело в самой ссылке или пользователе
            self._why(pid, ch, str(e))
            return False
        try:
            bad = subfeed.probe(ck.remote(ch, path, kh), prof['mon_sub'])
        except engine.StepError as e:
            self._why(pid, ch, f'не вышло зайти на чекер: {e}')
            return False
        if not bad:
            self._why(pid, ch, 'подписка с чекера открывается, но он ещё не перечитал её — перезапускаю его')
            self.store.patch_checker(ch['id'], subs_mark='')
            return True
        self._why(pid, ch, bad + ' — передаю её чекеру сам', ok=True)
        fresh = self.store.checker(ch['id']) or ch
        self.store.patch_checker(ch['id'], fed={**(fresh.get('fed') or {}), str(pid): {'at': int(time.time())}})
        return True

    def feed_files(self, ch: dict) -> dict[int, str]:
        """Подписки, которые передаём этому чекеру файлом. Не скачалась — остаётся прежний файл."""
        out = {}
        for pid, url in self.subs(ch):
            prof = self.store.profile(pid)
            if not url.startswith('file://') or not prof:
                continue
            try:
                out[pid] = subfeed.text(subfeed.load(prof['mon_sub'], self._tenant(prof)), ck.sub_name(pid))
            except engine.StepError as e:
                self._why(pid, ch, str(e))
        return out

    def _refresh_feeds(self, ch: dict, path: str, kh: str) -> bool:
        """Обновить файлы на чекере (он сам перечитает их за 5 минут); ссылка снова открывается с чекера — вернуть её."""
        t, fed, back = time.time(), dict(ch.get('fed') or {}), False
        live = {str(pid) for pid, _ in self.subs(ch)}
        todo = [k for k, v in fed.items() if k in live and t - float(v.get('put') or 0) >= self.FEED_EVERY]
        r = ck.remote(ch, path, kh) if todo else None
        for k in todo:
            prof = self.store.profile(int(k))
            if t - float(fed[k].get('at') or 0) >= self.FEED_BACK:
                fed[k]['at'] = int(t)
                if not subfeed.probe(r, prof['mon_sub']):
                    fed.pop(k)
                    back = True
                    self._why(int(k), ch, '', ok=True)
                    continue
            try:
                body = subfeed.text(subfeed.load(prof['mon_sub'], self._tenant(prof)), ck.sub_name(int(k)))
            except engine.StepError as e:
                self._why(int(k), ch, str(e))
                continue
            mark = hashlib.sha256(body.encode()).hexdigest()[:16]
            if mark != fed[k].get('mark'):
                ck.put_file(r, int(k), body)
            fed[k].update(put=int(t), mark=mark)
        if todo or set(fed) - live:
            self.store.patch_checker(ch['id'], fed={k: v for k, v in fed.items() if k in live})
        return back

    def keyfiles(self) -> tuple[str, str, str]:
        path, pub = self.runner.bot_key()
        return path, pub, self.runner.known_hosts()

    def _bg_task(self, coro) -> asyncio.Task:
        t = asyncio.create_task(coro)
        self._bg.add(t)
        t.add_done_callback(self._bg.discard)
        return t

    def install(self, cid: int) -> asyncio.Task:
        """Поставить или обновить чекер в фоне; ход — в поле log чекера."""
        return self._bg_task(self._install(cid))

    async def _install(self, cid: int) -> None:
        ch = self.store.checker(cid)
        if not ch:
            return
        lines: list[str] = []

        def say(t: str) -> None:
            lines.append(t)
            self.store.patch_checker(cid, log=lines[-30:])

        ch = self.store.patch_checker(cid, status='installing', error='', log=[], fed={}) and self.store.checker(cid)   # на новой системе файлов подписок нет
        path, pub, kh = self.keyfiles()
        subs = self.subs(ch)
        try:
            fields = await asyncio.to_thread(ck.install, ch, subs, path, pub, kh, say, _Sink())
            self.store.patch_checker(cid, **fields, status='running' if subs else 'idle', error='', subs_mark=ck.subs_mark(subs),
                                     installed_at=int(time.time()))
        except Exception as e:  # noqa: BLE001 — любая ошибка установки видна в админке, а не теряется в фоне
            say(f'❌ {e}')
            self.store.patch_checker(cid, status='failed', error=str(e)[:300])
            return
        await self._resync()  # подписки поменяли, пока ставился чекер, — дописать сразу
        self.soon()

    def resync_now(self) -> None:
        """Пусть чекеры перечитают подписки сейчас."""
        self._bg_task(self._resync(force=True))

    def resync(self) -> asyncio.Task:
        """Подписки групп изменились — записать их на все установленные чекеры."""
        return self._bg_task(self._resync())

    async def _resync(self, force: bool = False) -> bool:
        """Записать текущие подписки на установленные чекеры, где записан другой набор. True — что-то записали."""
        path, _, kh = self.keyfiles()
        done = False
        for ch in self.store.checkers():
            if ch.get('status') not in ('running', 'idle') or not ch.get('api_password'):
                continue
            subs = self.subs(ch)
            mark = ck.subs_mark(subs)
            if not force and ch.get('subs_mark') == mark:
                continue
            try:
                files = await asyncio.to_thread(self.feed_files, ch) if ch.get('fed') else {}
                st = await asyncio.to_thread(lambda: ck.apply_subs(ch, subs, path, kh, lambda t: None, files=files))
                self.store.patch_checker(ch['id'], status=st, error='', subs_mark=mark)
                done = True
            except (engine.StepError, OSError) as e:
                self.store.patch_checker(ch['id'], error=f'не удалось обновить подписки: {e}')
        if done:
            self.soon()
        return done

    # ───────── новая нода: доступна ли из России ─────────
    RU_WAIT = 15 * 60

    def expect(self, jid: int) -> None:
        """После установки: если у группы есть мониторинг и чекеры — проверить новую ноду и дописать итог в задачу."""
        job = self.store.job(jid)
        prof = self.store.profile(job['profile_id']) if job else None
        if not job or not prof or not prof.get('mon_sub') or not any(
                c.get('status') in ('running', 'idle') for c in self.store.checkers()):
            return
        self.store.patch_job_data(jid, ru_check='wait', ru_note='')
        self._bg_task(self._expect(jid, prof['id'], job['data'].get('domain') or ''))

    async def _expect(self, jid: int, pid: int, addr: str) -> None:
        await self.runner.render(jid, force=True)
        try:
            await self.cover_now(self.store.profile(pid))
        except Exception:  # noqa: BLE001 — не вышло сейчас, повторит обычная проверка
            log.exception('ru check cover')
        try:
            await self._resync(force=True)  # чекеры сразу перечитают подписку с новой нодой и проверят её
        except Exception:  # noqa: BLE001
            log.exception('ru check resync')
        end = time.time() + self.RU_WAIT
        await asyncio.sleep(self.ru_first)
        while time.time() < end:
            try:
                await self.tick(count=False)
            except Exception:  # noqa: BLE001
                log.exception('ru check tick')
            st = self.store.mon(f'{pid}:{addr}') or {}
            if st.get('data'):
                down = st['fail'] * 2 > st['data']
                note = (f'не проходит у {st["fail"]} из {st["data"]} чекеров — мониторинг продолжит следить' if down
                        else f'проходит у {st["data"] - st["fail"]} из {st["data"]} чекеров')
                self.store.patch_job_data(jid, ru_check='bad' if down else 'ok', ru_note=note)
                return await self.runner.render(jid, force=True)
            await asyncio.sleep(self.ru_every)
        self.store.patch_job_data(jid, ru_check='none', ru_note='чекеры не успели проверить — итог будет в мониторинге')
        await self.runner.render(jid, force=True)

    def soon(self, delay: float = 60) -> None:
        """Опрос вскоре — после установки чекера или смены подписок: xray-checker успеет пройти первую проверку."""
        if getattr(self, '_soon', None) and not self._soon.done():
            return

        async def later():
            await asyncio.sleep(delay)
            try:
                await self.tick(count=False)
            except Exception:  # noqa: BLE001
                log.exception('monitor tick')
        self._soon = asyncio.create_task(later())  # не в _bg: установку чекера не ждём вместе с опросом

    async def poll_all(self) -> dict[int, list[dict] | None]:
        path, _, kh = self.keyfiles()
        out: dict[int, list[dict] | None] = {}

        async def one(ch):
            try:
                res = await asyncio.to_thread(ck.poll, ch, path, kh)
                out[ch['id']] = res
                self.store.patch_checker(ch['id'], polled_at=int(time.time()), poll_error='', proxies=len(res),
                                         online=sum(1 for p in res if p.get('online')))
            except (engine.StepError, OSError) as e:
                out[ch['id']] = None
                self.store.patch_checker(ch['id'], poll_error=str(e)[:200], polled_at=int(time.time()))
        await asyncio.gather(*[one(ch) for ch in self.store.checkers() if ch.get('status') == 'running'])
        self.results, self.polled_at = out, time.time()
        return out

    @staticmethod
    def healthy(res: list[dict] | None) -> bool:
        """Чекер исправен: ответил, и если проверок много — хоть одна прошла (иначе лежит сеть самого чекера).
        Ещё не проверенные (lastCheck пуст — чекер только запустился) не считаются."""
        if res is None:
            return False
        done = [p for p in res if p.get('lastCheck')]
        return bool(done) and (len(done) < 3 or any(p.get('online') for p in done))

    # ───────── цикл ─────────
    def recover(self) -> None:
        """Установка чекера, прерванная перезапуском бота, сама не продолжится — иначе он навсегда «ставится»."""
        for ch in self.store.checkers():
            if ch.get('status') == 'installing':
                self.store.patch_checker(ch['id'], status='failed',
                                         error='установка прервалась: бот перезапустился — нажмите «Переустановить»')

    async def run(self) -> None:
        self.recover()
        await asyncio.sleep(30)  # после запуска бота — первый опрос почти сразу, дальше по расписанию
        while True:
            try:
                await self.tick()
                if self.speed.due(time.time()):     # сразу после опроса: входы чекера точно те же
                    self._bg_task(self.speed.run())
            except Exception:  # noqa: BLE001 — мониторинг не должен ронять бота
                log.exception('monitor tick')
            await asyncio.sleep(self.every)

    async def tick(self, count: bool = True) -> None:
        """Опрос чекеров и разбор групп. count=False — внеочередной (ставится нода, нажали «Проверить»): чекеры обновляют
        проверки раз в пять минут, и второй взгляд на тот же результат — не вторая неудача подряд."""
        async with self._lock:
            await self._resync()  # чекер, на котором не тот набор подписок, — поправить до опроса
            results = await self.poll_all()
            for ch in self.store.checkers():
                if ch.get('fed') and ch.get('status') == 'running':
                    path, _, kh = self.keyfiles()
                    try:
                        await asyncio.to_thread(self._refresh_feeds, ch, path, kh)
                    except (engine.StepError, OSError) as e:
                        log.info('feed checker %s: %s', ch['id'], e)
            if await self.heal_subs(results, now_=not count):
                self._bg_task(self._resync())
            from . import billing
            stop = billing.paused_profiles(self.store)  # подписка владельца на паузе — группу не проверяем и не чиним
            for prof in self.store.profiles():
                if prof.get('mon_sub') and prof['id'] not in stop:
                    try:
                        await self.check_group(prof, results, count=count)
                        if self.store.get(f'mon_err:{prof["id"]}'):
                            self.store.set(f'mon_err:{prof["id"]}', '')
                    except engine.StepError as e:  # панель группы недоступна — в следующий раз
                        self.store.set(f'mon_err:{prof["id"]}', str(e)[:200])
                        log.info('monitor group %s: %s', prof['id'], e)
                    except Exception:  # noqa: BLE001 — странный ответ одной панели не оставляет без проверки остальные группы
                        log.exception('monitor group %s', prof['id'])
            if self.covered:   # у пользователя чекеров новые сквады — пусть перечитают подписку сейчас, а не через 5 минут
                self.covered = False
                self._bg_task(self._resync(force=True))
        self.ai_watch()

    async def cover(self, prof: dict, panel, hosts: list[dict], watched: set[str], force: bool = False) -> bool:
        """Пользователь чекеров видит все проверяемые хосты: недостающие сквады добавляем ему сами. True — добавили."""
        got = await asyncio.to_thread(autowatch.cover, self.store, prof, panel, hosts, watched, force)
        if not got.get('added'):
            return False
        names = ', '.join(f'«{html.escape(x)}»' for x in got['added'])
        await self.notify.emit('node.checkers', f'📡 <b>{html.escape(prof["name"])}</b>\nпользователь чекеров {html.escape(got["user"])} не видел новые хосты — '
                               f'добавил ему сквады: {names}. Хосты проверяются из России.', prof, to=self.recipients(prof))
        return True

    async def cover_now(self, prof: dict) -> None:
        """Сразу после установки ноды: её хосты — в проверку, сквад — пользователю чекеров, до того как чекеры перечитают подписку."""
        cfg = settings_of(prof)
        if not cfg['mon_auto']:
            return
        panel = engine.Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''))
        hosts, tpls = await asyncio.to_thread(lambda: (panel.call('GET', '/api/hosts'), panel.templates()))
        inj = {t['uuid'] for t in tpls if isinstance(t.get('templateJson'), dict) and not is_chain(t['templateJson'])
               and (t['templateJson'].get('remnawave') or {}).get('injectHosts')}
        auto = autowatch.pick(hosts, tpls, inj, lambda name: self.skip_group(name, cfg['mon_skip']))
        off = {u for u, on in watched_hosts(prof).items() if not on}
        await self.cover(prof, panel, hosts, auto - off, force=True)

    AI_EVERY = 7 * 86400

    def ai_watch(self, now: float | None = None) -> asyncio.Task | None:
        """Раз в неделю нейросеть разбирает блокировки (если нейросеть подключена и с прошлого разбора их было хотя бы 3)
        и присылает администраторам итог. Неудачную попытку повторяем не чаще раза в сутки."""
        from . import ai
        from .blockstats import OUTAGE
        now = now or time.time()
        if not ai.main(self.store) or self.store.get('banlab_auto') == 'off' or getattr(self, '_ai_task', None) and not self._ai_task.done():
            return None
        last = int((json.loads(self.store.get('banlab_ai') or 'null') or {}).get('ts') or 0)
        tried = int(self.store.get('banlab_ai_try') or 0)
        if now - last < self.AI_EVERY or now - tried < 86400:
            return None
        if sum(1 for b in self.store.blocks(last) if b['start'] >= last and b.get('cause') not in (*OUTAGE, 'ru_partial')) < 3:
            return None
        self.store.set('banlab_ai_try', str(int(now)))
        self._ai_task = self._bg_task(self._ai_report())
        return self._ai_task

    async def _ai_report(self) -> None:
        from . import ai, banlab
        from . import scripts as sc
        try:
            r = await banlab.ai_report(self.store, ai.client(self.store), self.store.profiles())
        except sc.ScriptError as e:
            log.info('banlab ai: %s', e)
            return
        await self.notify.emit('stats.ai', banlab.ai_text(r))

    @staticmethod
    def skip_group(group: str, skip: str) -> bool:
        """Группа подписки, которую не проверяем (общий балансировщик): совпадение с любым словом из настройки."""
        g = (group or '').lower()
        return bool(g) and any(w.strip().lower() in g for w in (skip or '').split(',') if w.strip())

    @staticmethod
    def assign(nodes: list[dict], hosts: list[dict], dns: dict[str, set[str]], bj: dict,
               injectors: set[str]) -> tuple[dict[str, list[tuple[dict, bool]]], list[dict]]:
        """Хосты панели → ноды. Порядок правил: «Ноды» хоста (явная привязка) → inbound хоста активен на ноде
        (если на нескольких — та, на чей IP указывает адрес) → адрес хоста — это нода или указывает на её IP.
        Возвращает: адрес ноды → [(хост, прямой ли вход)] и хосты без нод (свой профиль, xray.json и сервер не в панели).
        Прямой вход — адрес хоста ведёт на саму ноду; иначе это CDN или посредник.
        Хосты-балансировщики (шаблон с injectHosts) ни к кому не относятся: их хосты проверяются по отдельности."""
        def ips(a: str) -> set[str]:
            return {a} if engine.is_ip(a) else set(dns.get(a) or ())
        by_uuid = {n['uuid']: n for n in nodes}
        alias, node_ips = {}, {}
        for n in nodes:
            al = {n['address']}
            d = bj.get(n['address'])
            if d:
                al |= {d.get('ip') or '', d.get('domain') or ''} - {''}
            alias[n['address']] = al
            node_ips[n['address']] = set().union(*(ips(a) for a in al))
        by_inbound: dict[str, list[dict]] = {}
        for n in nodes:
            for i in engine.active_inbounds(n):
                by_inbound.setdefault(i, []).append(n)

        def points_to(h: dict, n: dict) -> bool:
            a = h.get('address') or ''
            return a in alias[n['address']] or bool(ips(a) & node_ips[n['address']])

        out: dict[str, list[tuple[dict, bool]]] = {n['address']: [] for n in nodes}
        loose, owner_of = [], {}
        for h in hosts:
            a = h.get('address') or ''
            if not a or h.get('isDisabled') or is_copy(h) or h.get('xrayJsonTemplateUuid') in injectors:
                continue
            pinned = [by_uuid[x] for x in (h.get('nodes') or []) if isinstance(x, str) and x in by_uuid] + \
                [by_uuid[x['uuid']] for x in (h.get('nodes') or []) if isinstance(x, dict) and x.get('uuid') in by_uuid]
            if pinned:
                owners = pinned
            else:
                cand = by_inbound.get(str(((h.get('inbound') or {}).get('configProfileInboundUuid')) or ''), [])
                if len(cand) > 1:
                    cand = [n for n in cand if points_to(h, n)] or []
                owners = cand or [n for n in nodes if points_to(h, n)][:1]
            if not owners:
                loose.append(h)
            owner_of.setdefault(a, owners)
            for n in owners:
                out[n['address']].append((h, points_to(h, n) and not a.startswith(engine.CDN_PREFIX)))
        # хост ноды, чей IP в бане и чей DNS уже смотрит в Cloudflare: к ноде его не привязать ни по IP, ни по inbound,
        # но у него есть двойник через CDN (alice.x → cdn-alice.x) — значит, это вход той же ноды, а не свой сервер
        still = []
        for h in loose:
            twin = owner_of.get(engine.CDN_PREFIX + (h.get('address') or ''))
            if twin and not engine.is_ip(h.get('address') or ''):
                for n in twin:
                    out[n['address']].append((h, points_to(h, n)))
            else:
                still.append(h)
        return out, still

    @staticmethod
    def _norm(s) -> str:
        return ' '.join(str(s or '').split()).casefold()

    def votes(self, prof: dict, results: dict, nodes: list[dict], hosts: list[dict] | None = None,
              dns: dict[str, set[str]] | None = None, injectors: set[str] | None = None,
              chains: set[str] | None = None, auto: set[str] | None = None,
              reach: dict | None = None) -> dict[str, dict]:
        """Ключ → состояние по чекерам. Нода: голосуют её видимые прямые входы, нет их — видимые через CDN, нет и таких —
        все скрытые, которые клиентам подставляет балансировщик (reach — host_reach): он сам берёт живой, поэтому
        хватит одного. Нода «не проходит» у чекера, если не прошёл ни один. Хост без ноды (свой xray.json): его проверки —
        по названию хоста (группа или имя в подписке) или адресу; «не проходит», если не прошла ни одна.
        Группы общего балансировщика (настройка «не проверять») пропускаются."""
        sub = ck.sub_name(prof['id'])
        skip = settings_of(prof)['mon_skip']
        bj = svc.bot_jobs_by_ip(self.store, prof['id'])
        mine_raw = {cid: [p for p in res if p.get('subName') == sub] for cid, res in results.items() if self.healthy(res)}
        mine_all = {cid: [p for p in ps if not self.skip_group(p.get('groupName'), skip)] for cid, ps in mine_raw.items()}
        assigned, loose = self.assign(nodes, hosts or [], dns or {}, bj, injectors or set())
        # какие хосты проверять отдельно: без нод — всегда, остальные — auto (группа проверяет все) или включённые вручную
        watch = watched_hosts(prof)
        loose_ids = {h['uuid'] for h in loose}
        loose = [h for h in hosts or [] if h.get('address') and not h.get('isDisabled')
                 and watch.get(h['uuid'], h['uuid'] in loose_ids or h['uuid'] in (auto or ()))]

        # проверка цепочки видна чекеру как подключение к нашей ноде, но идёт через продавца — о ноде она не говорит ничего
        via = {self._norm(h.get('remark')) for h in hosts or [] if h.get('xrayJsonTemplateUuid') in (chains or set())}

        def by_addr(hs: list[dict], ps: list[dict]) -> list[dict]:
            keys = {(h.get('address'), int(h.get('port') or 0)) for h in hs}
            addrs = {h.get('address') for h in hs}
            return [p for p in ps if (p.get('server'), int(p.get('port') or 0)) in keys
                    or (p.get('server') in addrs and not p.get('port'))]

        def tally(pick, src=None) -> dict:
            data = fail = 0
            up = total = 0
            ports = {}  # чекер → вход чекера на эту ноду: через него меряем скорость
            by = {}  # чекер → [прошло выходов, всего, лучшая задержка мс] — для карты на странице ноды
            for cid, ps in (src or mine_all).items():
                got = [p for p in pick(ps) if p.get('lastCheck')]
                if not got:
                    continue
                data += 1
                ok_n = sum(1 for p in got if p.get('online'))
                fail += 0 if ok_n else 1
                port = next((p['proxyPort'] for p in got if p.get('online') and isinstance(p.get('proxyPort'), int)), None)
                if port:
                    ports[str(cid)] = port
                ms = [int(p['latencyMs']) for p in got if p.get('online') and isinstance(p.get('latencyMs'), (int, float)) and p['latencyMs'] > 0]
                by[str(cid)] = [ok_n, len(got), min(ms) if ms else None]
                if len(got) > total:
                    up, total = ok_n, len(got)
            return {'data': data, 'fail': fail, 'up': up, 'total': total, 'by': by, 'ports': ports}

        out = {}
        for pos, n in enumerate(nodes):
            hs = assigned[n['address']]
            direct = [h for h, d in hs if d]
            indirect = [h for h, d in hs if not d]

            def pick(ps, direct=direct, indirect=indirect):
                if via:
                    ps = [p for p in ps if self._norm(p.get('groupName')) not in via and self._norm(p.get('name')) not in via]
                # скрытый хост администратор убрал сам (обычно IP в бане, клиенты ходят через CDN) — по нему ноду
                # не судим, пока у неё есть видимые входы
                inside = [h for h in [*direct, *indirect] if h.get('isHidden') and (reach or {}).get(h.get('uuid'))]
                for hs_ in ([h for h in direct if not h.get('isHidden')], [h for h in indirect if not h.get('isHidden')],
                            inside, direct, indirect):
                    got = by_addr(hs_, ps)
                    if got:
                        return got
                return []
            cdn = tally(lambda ps, hs_=indirect: by_addr(hs_, ps)) if indirect else {'data': 0, 'fail': 0}
            dir_ = tally(lambda ps, hs_=direct: by_addr(hs_, ps)) if direct else {'data': 0, 'fail': 0}
            out[n['address']] = {'kind': 'node', **tally(pick), 'cdn_ok': cdn['fail'] * 2 <= cdn['data'] if cdn['data'] else None,
                                 'direct_ok': dir_['fail'] * 2 <= dir_['data'] if dir_['data'] else None, 'uuid': n['uuid'], 'name': n.get('name') or n['address'],
                                 'connected': bool(n.get('isConnected')), 'disabled': bool(n.get('isDisabled')), 'country': n.get('countryCode') or '', 'pos': pos,
                                 'online_users': n.get('usersOnline'),
                                 'hosts': [h.get('address') for h in direct if h.get('address') != n['address']],
                                 'cdn_hosts': sorted({h.get('address') for h in indirect})}
        for i, h in enumerate(loose):
            name = self._norm(h.get('remark'))

            def pick(ps, h=h, name=name):
                return [p for p in ps if name and (self._norm(p.get('groupName')) == name or self._norm(p.get('name')) == name)] \
                    or by_addr([h], ps)
            # включённый вручную хост проверяем и в группах «не проверять» (балансировщик — тоже хост)
            out['host:' + h['uuid']] = {'kind': 'host', **tally(pick, mine_raw if h['uuid'] in watch else None), 'uuid': h['uuid'], 'name': h.get('remark') or h['address'],
                                        'connected': True, 'country': '', 'pos': 10000 + i, 'hosts': [], 'cdn_hosts': [],
                                        'address': h.get('address'), 'nodeless': h['uuid'] in loose_ids,
                                        'hidden': bool(h.get('isHidden')), 'auto': h['uuid'] not in watch and h['uuid'] not in loose_ids}
        return out

    async def check_group(self, prof: dict, results: dict, count: bool = True) -> None:
        panel = engine.Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''))
        nodes, hosts = await asyncio.gather(asyncio.to_thread(panel.call, 'GET', '/api/nodes'),
                                            asyncio.to_thread(panel.call, 'GET', '/api/hosts'))
        CACHE.put(prof, 'nodes', nodes)  # веб-апп возьмёт их отсюда, а не из панели
        CACHE.put(prof, 'hosts', hosts)
        try:
            tpls = await asyncio.to_thread(panel.templates)
        except engine.StepError:
            tpls = []
        # цепочка «сервер продавца → своя нода» — не балансировщик: это сервер продавца, его и проверяем
        chains = {t['uuid'] for t in tpls if is_chain(t.get('templateJson'))}
        injectors = {t['uuid'] for t in tpls if isinstance(t.get('templateJson'), dict) and t['uuid'] not in chains
                     and ((t['templateJson'].get('remnawave') or {}).get('injectHosts'))}
        dns = await asyncio.to_thread(resolve_all, {n['address'] for n in nodes} | {h.get('address') or '' for h in hosts})
        cfg = settings_of(prof)
        owned, loose = self.assign(nodes, hosts, dns, svc.bot_jobs_by_ip(self.store, prof['id']), injectors)
        auto = autowatch.pick(hosts, tpls, injectors, lambda name: self.skip_group(name, cfg['mon_skip'])) if cfg['mon_auto'] else set()
        auto -= {h['uuid'] for n in nodes if n.get('isDisabled') for h, _ in owned.get(n['address']) or []}   # ноду выключили сами
        if json.loads(self.store.get(f'host_auto:{prof["id"]}') or '[]') != sorted(auto):
            self.store.set(f'host_auto:{prof["id"]}', json.dumps(sorted(auto)))
        votes = self.votes(prof, results, nodes, hosts, dns, injectors, chains, auto, engine.host_reach(hosts, tpls))
        if cfg['mon_auto'] and await self.cover(prof, panel, hosts, {v['uuid'] for v in votes.values() if v['kind'] == 'host'}):
            self.covered = True
        # в базе, а не в кэше панели: кэш сбрасывается при любой правке в панели, и раздел «Хосты» терял разбор
        kinds = host_kinds(hosts, {h['uuid'] for h in loose}, injectors)
        if json.loads(self.store.get(f'host_kinds:{prof["id"]}') or '{}') != kinds:
            self.store.set(f'host_kinds:{prof["id"]}', json.dumps(kinds))
        # чей это вход — для перехода к ноде со страницы хоста
        owners = {h['uuid']: n['uuid'] for n in nodes for h, _ in owned.get(n['address']) or []}
        if json.loads(self.store.get(f'host_nodes:{prof["id"]}') or '{}') != owners:
            self.store.set(f'host_nodes:{prof["id"]}', json.dumps(owners))
        now = time.time()
        if count:
            hist = json.loads(self.store.get(f'host_hist:{prof["id"]}') or '{}')
            mine = {v['uuid']: v for v in votes.values() if v['kind'] == 'host'}
            for u, v in mine.items():
                hosthist.add(hist, u, v, now)
            live = {h['uuid'] for h in hosts}
            self.store.set(f'host_hist:{prof["id"]}', json.dumps({u: x for u, x in hist.items() if u in live}, separators=(',', ':')))
        # для статистики: за какими нодами следим (выключенные и те, о ком чекеры молчат, — не наблюдение)
        self.store.watch(prof['id'], [(v.get('address') or a, ip, v.get('country') or '') for a, v in votes.items()
                                      if v['kind'] == 'node' and v['data'] > 0 and not v.get('disabled')
                                      for ip in [(v.get('address') or a) if engine.is_ip(v.get('address') or a)
                                                 else next(iter(sorted(dns.get(v.get('address') or a) or ())), '')]], now)
        seen = set()
        for addr, v in votes.items():
            key = f'{prof["id"]}:{addr}'
            seen.add(key)
            st = self.store.mon(key) or {'status': 'ok', 'fails': 0}
            st.update(uuid=v['uuid'], name=v['name'], addr=v.get('address') or addr, data=v['data'], fail=v['fail'], pos=v['pos'],
                      hosts=v['hosts'], cdn_hosts=v['cdn_hosts'], cdn_ok=v.get('cdn_ok'), direct_ok=v.get('direct_ok'), kind=v['kind'], up=v['up'], total=v['total'],
                      online_users=v.get('online_users'), connected=v['connected'], country=v['country'], checked_at=int(now),
                      by=v.get('by') or {}, ports=v.get('ports') or {}, nodeless=v.get('nodeless', False), hidden=v.get('hidden', False), auto=v.get('auto', False))
            if v.get('disabled') and st.get('status') != 'repairing' and not st.get('job'):
                self.switched_off(prof, st)   # выключили в панели сами — это не блокировка и не сбой
                self.store.set_mon(key, st)
                continue
            if v['kind'] == 'node':
                st['en'] = int(now)
                st.pop('disabled', None)
            down = v['data'] > 0 and v['fail'] * 2 > v['data']
            if v['data'] and down:
                st.pop('ok_at', None)
            elif v['data'] and st.get('status') in TROUBLE and not st.get('ok_at'):
                st['ok_at'] = int(now)
            # ожила и держится: внеочередной опрос тоже видит это, если с первой удачи чекеры успели замерить заново
            back = v['data'] > 0 and not down and st.get('status') in TROUBLE and now - st['ok_at'] >= OK_GAP
            if not count and v['data'] and not back:  # внеочередной опрос: свежие цифры показываем, решения — по расписанию
                self.store.set_mon(key, st)
                continue
            if v['data'] == 0:  # ни один исправный чекер ноду не видит — нет данных, ничего не решаем
                self.store.set_mon(key, st)
                continue
            if v['kind'] == 'host' and self.upstreams is not None:  # хост из подписки продавца: не открывается — сразу перечитать её
                try:
                    if down:
                        await self.upstreams.on_host_down(prof, v['uuid'])
                    else:
                        self.upstreams.on_host_up(prof, v['uuid'])
                except Exception:  # noqa: BLE001 — продавец не должен ломать мониторинг
                    log.exception('upstream on_host_down')
            if not down:
                if st.get('status') in TROUBLE:
                    st['oks'] = int(st.get('oks') or 0) + 1
                    if st['oks'] < UP_TO_CLEAR and not back:  # одна удачная проверка после блокировки — ещё не возврат
                        self.store.set_mon(key, st)
                        continue
                    await self.recovered(prof, st)
                for k in ('ok_at', 'dead', 'alive', 'parent', 'tried', 'reip_self'):
                    st.pop(k, None)
                st['once'] = True
                st.update(status='ok', fails=0, oks=0, step=None, job=None, job_done=False, steps_done=[])
                if st.get('kind', 'node') == 'node':
                    await self.degradation(prof, st, cfg, now)
                    self.track_partial(prof, st, now)
                self.store.set_mon(key, st)
                continue
            st['fails'], st['oks'] = int(st.get('fails') or 0) + 1, 0
            if st['fails'] == 1:
                st.update(off=0, seen=0, full=0, con=0, onl=None)
                if self.clients is not None and v['kind'] == 'node':
                    self.clients.mark(prof, now)   # кто где был, пока люди не разошлись
            if v['kind'] == 'node' and not st.get('job') and st.get('cause') == 'down' and not v['connected'] and not st.get('dead') \
                    and st.get('status') == 'confirm' and st.get('step') == 'replace' and not self.tried(st):
                st.update(dead=True, status='gave_up', step=None)   # до этой версии бот в таком случае зря предлагал замену
            if st.get('dead') and not v['connected']:
                st.pop('alive', None)
            elif st.get('dead'):   # сервер ожил: чекеры ещё показывают время, когда он лежал, — чинить по этим данным нельзя
                st['alive'] = int(st.get('alive') or 0) + 1
                if st['alive'] == 1 and cfg['mon_mode'] != 'watch':
                    await self.say(prof, f'🟡 {self.head(prof, st)}\nсервер снова на связи с панелью. Жду свежих проверок из России, пока ничего не чиню.',
                                   st=st, type_='node.ru_down', quiet=self.flap_quiet(st), line='сервер снова на связи с панелью, жду свежих проверок из России')
                if st['alive'] >= ALIVE_CHECKS:   # свежие замеры есть, а из России по-прежнему закрыт — вот теперь это блокировка
                    for k in ('dead', 'cause', 'settled', 'alive'):
                        st.pop(k, None)
                    st.update(status='ok', fails=FAILS_TO_ALERT, steps_done=[])
            if st.get('parent') and (self.store.mon(st['parent']) or {}).get('status') not in TROUBLE:
                st.pop('parent')                    # нода ожила, а хост нет — теперь это его собственная беда
                st.update(status='ok', fails=1)
            # видит ли ноду панель, пока её не видят чекеры; во время починки не считаем — бот сам перезапускает ноду
            if v['kind'] == 'node' and not st.get('job'):
                st['seen'], st['off'] = int(st.get('seen') or 0) + 1, int(st.get('off') or 0) + (not v['connected'])
                if 'full' in st:
                    st['full'] = int(st['full'] or 0) + (v['fail'] == v['data'])
                st['con'] = int(st.get('con') or 0) + 1 if v['connected'] else 0      # сколько проверок подряд панель ноду видит
                self.note_online(prof, st, now)
                if st.get('status') in TROUBLE:
                    self.settle(prof, st)
            if v['kind'] == 'node' and st.get('status', 'ok') == 'ok' and self.returning(st):
                self.store.set_mon(key, st)     # ждём свежих замеров
                continue
            if st.get('status', 'ok') == 'ok' and st['fails'] >= FAILS_TO_ALERT:
                downs = [t for t in st.get('downs') or [] if now - t < FLAP_WINDOW] + [int(now)]
                flap = len(downs) >= FLAP_ALERTS
                st.update(status='down', since=int(now), steps_done=[], downs=downs, flap=flap,
                          tok=st.get('tok') if flap and st.get('tok') else secrets.token_hex(4))
                for k in ('settled', 'dead', 'cause', 'tried'):
                    st.pop(k, None)
                if v['kind'] == 'host' and (par := self.parent_down(prof, v, nodes, dns)):
                    st['parent'] = par
                    self.store.set_mon(key, st)
                    continue
                st.pop('part_open', None)   # была частичной — та же запись станет полной
                self.store.set_mon(key, st)
                await self.alert(prof, st, cfg)
                if self.clients is not None and v['kind'] == 'node' and cfg['mon_mode'] != 'watch' and not self.muted(prof, st):
                    self.clients.follow(prof, next(n for n in nodes if n['uuid'] == v['uuid']))
                if st.get('kind', 'node') == 'node':
                    self.track_block(prof, self.store.mon(key) or st)
                if cfg['mon_mode'] == 'auto' and st.get('kind', 'node') == 'node' and not (self.store.mon(key) or {}).get('dead'):
                    st = self.store.mon(key)
                    await self.start_repair(prof, st)
                continue
            if st.get('status') == 'confirm' and st.get('step') == 'reip' \
                    and not (svc.bot_jobs_by_ip(self.store, prof['id']).get(addr) or {}).get('server_id'):
                await self.next_step(prof, st)   # прежняя версия спросила о смене IP у чужого хостера — такого шага нет
                continue
            if st.get('status') == 'repairing':
                await self.drive(prof, st)
                continue
            self.store.set_mon(key, st)
        for key, st in self.store.mon_all(f'{prof["id"]}:').items():  # ноды, которых больше нет в панели
            if key not in seen and st.get('status') == 'repairing':  # переустановка: нода вернётся под тем же адресом
                job = self.store.job(int(st['job'])) if st.get('job') else None
                if job and job['status'] == 'failed':
                    await self.drive(prof, st)
                continue
            if key not in seen and not (st.get('status') == 'repairing' or
                                        st.get('status') == 'replaced' and now - (st.get('checked_at') or 0) < 86400):
                self.store.set_mon(key, None)
                self.store.block_close(prof['id'], st.get('addr') or key.split(':', 1)[1], 'removed')
        if count:
            self._bg_task(self.spares.tick(prof, panel, nodes))

    def ip_of(self, prof: dict, n: dict) -> str:
        """IP ноды: из задач бота, из панели или по DNS."""
        a = n.get('address') or ''
        ip = (svc.bot_jobs_by_ip(self.store, prof['id']).get(a) or {}).get('ip') or ''
        return ip or (a if engine.is_ip(a) else next(iter(sorted(engine.resolve_many([a]).get(a) or ())), ''))

    # ───────── сообщения ─────────
    def recipients(self, prof: dict) -> list[int]:
        return self.access.recipients(prof) if self.access is not None else sorted(self.admins)

    @staticmethod
    def muted(prof: dict, st: dict | None = None) -> bool:
        """Уведомления выключены для всей группы или для этой ноды (мониторинг и починка работают, сообщений нет)."""
        cfg = settings_of(prof)
        return cfg['mon_quiet'] or bool(st and (st.get('addr') or '') in cfg['mon_mute'])

    async def say(self, prof: dict, text: str, markup=None, st: dict | None = None, type_: str = 'node.repair',
                  quiet: bool = False, ask: bool = False, line: str = '') -> None:
        """Событие — в ленту всегда, в Telegram — если нода или группа не заглушена в мониторинге
        и получатель не выключил этот тип в центре уведомлений. quiet — только в ленту (нода «мигает»)."""
        muted = self.muted(self.store.profile(prof['id']) or prof, st)
        about = [{'key': f'{prof["id"]}:{st.get("name") or st.get("addr")}', 'name': st.get('name') or st.get('addr') or '', 'group': prof['name'],
                  'src': 'ru', 'line': line, 'new': type_ == 'node.ru_down', 'end': type_ == 'node.ru_up'}] if st and type_ != 'node.degraded' else None
        await self.notify.emit(type_, text, prof, markup, to=self.recipients(prof), tg=not muted and not quiet, about=about, ask=ask,
                               auto=bool(st) and (st.get('status') == 'repairing' or type_ == 'node.ru_down' and not st.get('dead') and settings_of(prof)['mon_mode'] == 'auto'))

    @staticmethod
    def flap_quiet(st: dict) -> bool:
        """Пропадания и возвращения «мигающей» ноды — только в ленту; в Telegram ушло одно, с пометкой.
        Скрытый хост администратор убрал сам — о нём тоже только в ленте."""
        recent = [t for t in st.get('downs') or [] if time.time() - t < FLAP_WINDOW]
        if st.get('kind') == 'host' and st.get('auto') and not st.get('once'):   # бот сам взял хост в проверку, а он и не открывался — не новость
            return True
        return len(recent) > FLAP_ALERTS or (st.get('kind') == 'host' and bool(st.get('hidden')))

    @staticmethod
    def flap_note(st: dict) -> str:
        n = len(st.get('downs') or [])
        if n != FLAP_ALERTS:
            return ''
        return (f'\n\n〰️ Нода «мигает»: {n}-й раз за сутки. Дальше о её пропаданиях и возвращениях — только в ленте '
                f'(колокольчик), пока не успокоится.')

    def head(self, prof: dict, st: dict) -> str:
        """Подпись ноды в сообщениях: имя, адрес и группа — у нод разных групп имена часто совпадают (de1, de1…)."""
        name, addr = st.get('name') or st['addr'], st.get('addr') or ''
        where = f' <code>{html.escape(addr)}</code>' if addr and addr != name else ''
        return f'<b>{html.escape(name)}</b>{where} · {html.escape(prof["name"])}'

    @staticmethod
    def who(prof: dict, st: dict) -> str:
        """То же простым текстом — для ответов на кнопки."""
        name, addr = st.get('name') or st.get('addr') or '', st.get('addr') or ''
        return f'{name}' + (f' ({addr})' if addr and addr != name else '') + f' в группе «{prof["name"]}»'

    async def alert(self, prof: dict, st: dict, cfg: dict) -> None:
        if cfg['mon_mode'] == 'watch':
            return
        why = f'не проходит проверку у {st["fail"]} из {st["data"]} чекеров в России уже {st["fails"] * self.every // 60} мин'
        why += '' if st.get('connected') else '; с панелью тоже нет связи'
        text = f'🔴 {self.head(prof, st)}\n{why}.'
        if st.get('kind', 'node') == 'node':  # что случилось — полный диагноз, как на странице ноды
            text += await self.diagnose_into(prof, st)
        if st.get('kind') == 'host' and self.upstreams is not None and self.upstreams.source_of(prof['id'], st.get('uuid') or ''):
            return  # сервер из подписки продавца — о нём сообщает сама подписка, когда перечитает её
        quiet = self.flap_quiet(st)
        if st.get('cause') == 'down' and st.get('kind', 'node') == 'node':   # это не блокировка, чинить нечем — одно сообщение и ничего не предлагаем
            return await self.dead(prof, st, cfg, quiet)
        if st.get('kind') == 'host':  # хост, который проверяется отдельно: починить его бот не может — только сообщает
            if st.get('total'):
                text += f'\nИз {st["total"]} выходов хоста не прошёл ни один.'
            text += ('\n\nЭто хост без ноды (свой xray.json) — бот его не чинит.' if st.get('nodeless', True) else
                     '\n\nЭто отдельно проверяемый хост ноды — сам хост бот не чинит; ноду чинит по её собственной проверке.')
            return await self.say(prof, text + self.flap_note(st), kb([('🙈 Не напоминать', f'mon:i:{st["tok"]}')]),
                                  st=st, type_='node.ru_down', quiet=quiet)
        text_end = self.flap_note(st)
        steps = [STEP_LABEL[s] for s in cfg['mon_steps']]
        if cfg['mon_mode'] == 'auto':
            text += '\n\nЧиню по шагам: ' + (', '.join(steps) if steps else 'шагов не выбрано') + '.'
            if any(s in PAID for s in cfg['mon_steps']):
                text += ' Перед платными шагами спрошу вас.'
            return await self.say(prof, text + text_end, st=st, type_='node.ru_down', quiet=quiet)
        if cfg['mon_mode'] == 'ask':
            text += '\n\nШаги починки: ' + (', '.join(steps) if steps else 'не выбраны') + '.'
            if any(s in PAID for s in cfg['mon_steps']):
                text += '\nПлатные шаги (смена IP, новая нода) — только после вашего подтверждения.'
            rows = [[InlineKeyboardButton(text='🛠 Починить', callback_data=f'mon:f:{st["tok"]}')]] if steps else []
            if 'replace' in cfg['mon_steps'] and self.public_url.startswith('https://'):
                from aiogram.types import WebAppInfo  # домен, тариф и сквады новой ноды выбирают в панели
                rows.append([InlineKeyboardButton(text='🆕 Сразу новая нода — выбрать', web_app=WebAppInfo(url=self.public_url.rstrip('/') + '/app'))])
            rows.append([InlineKeyboardButton(text='🙈 Не трогать', callback_data=f'mon:i:{st["tok"]}')])
            return await self.say(prof, text + text_end, InlineKeyboardMarkup(inline_keyboard=rows), st=st,
                                  type_='node.ru_down', quiet=quiet)
        await self.say(prof, text + text_end, st=st, type_='node.ru_down', quiet=quiet)

    async def dead(self, prof: dict, st: dict, cfg: dict, quiet: bool = False) -> None:
        """Сервер не отвечает нигде. Маскировка, переустановка и смена IP не помогут, а покупать замену рано: чаще всего кончилась
        оплата. Говорим, что проверить; оживёт — мониторинг заметит сам."""
        st.update(dead=True, status='gave_up', step=None, job=None, steps_done=[])
        self.store.set_mon(f'{prof["id"]}:{st["addr"]}', st)
        try:
            why = await asyncio.wait_for(self.rent_why(prof, st['addr']), 40) if self.rent_why else ''
        except Exception as e:  # noqa: BLE001 — справка, тревогу не задерживаем
            log.info('rent why %s: %s', st['addr'], e)
            why = ''
        who = self.store.get(f'hoster:{prof["id"]}:{st["addr"]}') or ''
        at = f'у хостера {who}' if who else 'у хостера'
        do = {'rent': 'Кончилась аренда — продлите сервер.', 'off': f'Сервер выключен {at} — включите его.',
              'host': f'Аренда оплачена, сервер включён — похоже на сбой {at}. Подождите или напишите в поддержку.'}.get(
                  why, f'Проверьте {at}: не кончилась ли оплата и включён ли сервер.')
        rows = []
        if self.public_url.startswith('https://'):
            from aiogram.types import WebAppInfo
            rows = [[InlineKeyboardButton(text='⚙️ Открыть панель', web_app=WebAppInfo(url=self.public_url.rstrip('/') + '/app'))]]
        await self.say(prof, f'🔌 {self.head(prof, st)}\nсервер не отвечает нигде: ни панели, ни по SSH, ни чекерам. Это не блокировка из России, поэтому я ничего не чинил.\n\n'
                             f'{html.escape(do)}\nЗаработает — замечу сам.' + self.flap_note(st),
                       InlineKeyboardMarkup(inline_keyboard=rows) if rows else None, st=st, type_='node.ru_down', quiet=quiet,
                       line=f'сервер не отвечает нигде — это не блокировка, чинить нечем. {do}')

    @staticmethod
    def tried(st: dict) -> str:
        """Какие бесплатные шаги действительно сделаны (не пропущены)."""
        return ', '.join(STEP_LABEL[x] for x in st.get('steps_done') or [] if x in (st.get('tried') or []) and x not in PAID)

    @staticmethod
    def returning(m: dict) -> bool:
        """Сервер только что лежал и вернулся на связь с панелью: неудачи у чекеров накоплены, пока он был выключен."""
        return bool(m.get('fails') and m.get('off') and m.get('connected') and int(m.get('con') or 0) < FAILS_TO_ALERT)

    def parent_down(self, prof: dict, v: dict, nodes: list[dict], dns: dict) -> str:
        """Хост стоит на том же сервере, что и упавшая нода: об одной беде — одно сообщение. Возвращает ключ ноды."""
        def ips(a: str) -> set[str]:
            return {a} if engine.is_ip(a) else set(dns.get(a) or ())
        mine, a = ips(v.get('address') or ''), v.get('address')
        for n in nodes:
            key = f'{prof["id"]}:{n["address"]}'
            m = self.store.mon(key) or {}
            if (n['address'] == a or mine & ips(n['address'])) and (m.get('status') in TROUBLE or self.returning(m)):
                return key
        return ''

    async def facts(self, prof: dict, st: dict) -> dict:
        """Факты для диагноза — те же, что на странице ноды: панель, DNS, порт, TLS и SSH с сервера бота (из-за рубежа),
        сервер в Bobr Cloud, итоги чекеров в России."""
        from . import diagnose as dg
        from .runner import bcloud_from, buyer_of
        bd = svc.bot_jobs_by_ip(self.store, prof['id']).get(st['addr']) or {}
        names = {st['addr'], bd.get('domain'), bd.get('ip')} - {None, ''}
        hosts = CACHE.peek(prof, 'hosts')
        pn = next((n for n in CACHE.peek(prof, 'nodes') or [] if n['uuid'] == st.get('uuid')), None)
        profs = (CACHE.peek(prof, 'profiles') or {}).get('configProfiles') or []
        pr = next((x for x in profs if pn and x['uuid'] == (pn.get('configProfile') or {}).get('activeConfigProfileUuid')), None)
        port, udp = dg.node_port(hosts, names, pr)
        ssh = (self.runner.ssh_of(prof['id'], st['uuid']) or {}) if self.runner else {}
        cks = [{'id': c['id'], 'region': c.get('region') or guess_region(c.get('name', ''))} for c in self.store.checkers()]

        async def bc_status():
            try:
                b = bcloud_from(self.store, bd.get('buyer') or buyer_of(self.store, prof))
                b.RETRY_FOR = 8  # недоступный Bobr Cloud не задерживает тревогу
                return (await b.server(int(bd['server_id']))).get('status')
            except (BcloudError, ValueError, KeyError, OSError):
                return None
        return await dg.collect({'address': st['addr'], 'connected': st.get('connected')}, bd, st, cks, port,
                                int(ssh.get('port') or 22), bc_status() if bd.get('server_id') else None,
                                public_only=svc.tenant_group(self.store, prof, self.admins), udp=udp)

    @staticmethod
    def cause_of(f: dict, connected) -> str:
        """down — сервер не отвечает нигде (панель не видит, порт и SSH закрыты и с сервера бота); block — из-за рубежа
        нода открывается и панель её видит, значит, режут только из России; '' — однозначно сказать нельзя."""
        if (f.get('tcp') or f.get('udp')) and connected:  # у Hysteria2 порт UDP — по TCP не проверить, хватает панели
            return 'block'
        if (f.get('tcp') is False or f.get('udp')) and f.get('ssh') is False and not connected:  # три признака сразу — иначе не решаем за администратора
            return 'down'
        return ''

    @staticmethod
    def offline(st: dict) -> bool:
        """Больше половины проверок ноду не видели ни чекеры, ни панель: лежит сервер, а не блокировка из России."""
        return int(st.get('off') or 0) * 2 > int(st.get('seen') or 0)

    def switched_off(self, prof: dict, st: dict) -> None:
        """Ноду выключили в панели: открытую запись закрываем временем, когда её последний раз видели включённой. Не видели (запись
        сделана до этой версии) — была ли там блокировка, неизвестно: в частоту не берём."""
        if st.get('status') in TROUBLE or st.get('part_open'):
            if not st.get('en'):
                self.store.block_cause(prof['id'], st['addr'], 'disabled')
            self.store.block_close(prof['id'], st['addr'], 'disabled', end=st.get('en') or None)
        for k in ('ok_at', 'part_open', 'since', 'diag', 'cause', 'dead', 'alive', 'tried'):
            st.pop(k, None)
        st.update(status='ok', fails=0, oks=0, step=None, job=None, job_done=False, steps_done=[], part=0, disabled=True)

    def settle(self, prof: dict, st: dict) -> None:
        """Уточнить, что это: сбой сервера (ноду не видит и панель), полная блокировка (не открывается у всех чекеров) или частичная."""
        if self.offline(st):
            cause = 'offline'
        elif 'full' in st:
            cause = 'ru_block' if st['full'] * 2 > int(st.get('seen') or 0) else 'ru_partial'
        else:   # началось до этой версии — счётчика нет
            return
        if st.get('settled') != cause:
            st['settled'] = cause
            self.store.block_cause(prof['id'], st['addr'], cause)
            if cause == 'offline':
                self._bg_task(self._outage_why(prof, st['addr']))

    async def _outage_why(self, prof: dict, addr: str) -> None:
        """Сервер лёг: кончилась аренда, выключен у хостера или сбой у него — по данным Bobr Cloud и LuxHost."""
        try:
            why = await asyncio.wait_for(self.rent_why(prof, addr), 60) if self.rent_why else ''
        except Exception as e:  # noqa: BLE001 — справка, мониторинг не роняет
            log.info('rent why %s: %s', addr, e)
            return
        if why:
            self.store.block_update(prof['id'], addr, why=why)

    def note_online(self, prof: dict, st: dict, now: float) -> None:
        """Первые сутки проблемы — сравниваем онлайн ноды с обычным для этих часов (его копит автопилот). Дальше «обычное» уже
        испорчено самой проблемой. st['onl'] = [с какого момента, сумма обычного, сумма текущего, замеров]."""
        from .autopilot import usual_online
        cur = st.get('online_users')
        x = st.get('onl') or [now, 0, 0, 0]
        if not isinstance(cur, int) or not st.get('connected') or now - x[0] > 86400:
            return
        try:
            hours = (json.loads(self.store.get(f'ap:onl:{prof["id"]}') or '{}').get(st.get('uuid')) or {}).get('h') or []
        except (ValueError, AttributeError):
            return
        usual = usual_online(hours, now)
        if usual is None:
            return
        st['onl'] = x = [x[0], x[1] + usual, x[2] + cur, x[3] + 1]
        if st.get('status') in TROUBLE or st.get('part_open'):
            self.store.block_update(prof['id'], st['addr'], usual=round(x[1] / x[3]), online=round(x[2] / x[3]))

    def track_partial(self, prof: dict, st: dict, now: float) -> None:
        """Не открывается только у части чекеров полчаса и дольше — в историю как частичная блокировка."""
        part = int(st.get('part') or 0)
        if part == 1:
            st['onl'] = None
        if part:
            self.note_online(prof, st, now)
        if part >= DEGRADE_RUN and st.get('connected') and not st.get('part_open'):
            st['part_open'] = True
            self.track_block(prof, {**st, 'since': int(now - part * self.every)}, 'ru_partial')
        elif not part and st.pop('part_open', None):
            self.store.block_close(prof['id'], st['addr'])

    def track_block(self, prof: dict, st: dict, cause: str = '') -> None:
        """Запись в историю блокировок: где стоит нода, как поставлена, когда установлена — для статистики по локациям."""
        bd = svc.bot_jobs_by_ip(self.store, prof['id']).get(st['addr']) or {}
        job = self.store.job(int(bd['_job'])) if bd.get('_job') else None
        names = {st['addr'], bd.get('domain'), bd.get('ip')} - {None, ''}
        mine = sorted((h for h in CACHE.peek(prof, 'hosts') or [] if h.get('address') in names), key=lambda h: bool(h.get('isHidden')))
        h = mine[0] if mine else {}
        from .blockstats import OUTAGE
        cause = cause or st.get('diag') or st.get('cause') or ''
        if cause not in OUTAGE and cause != 'ru_partial' and self.offline(st):
            cause = 'offline'
        self.store.block_open(prof['id'], st['addr'], start=st.get('since'), name=st.get('name') or '',
                              location=bd.get('location') or (st.get('country') or '').lower(), loc_name=bd.get('loc_name') or '',
                              flag=bd.get('flag') or '', config=svc.config_label(self.store, bd) if bd else '',
                              born=job['created_at'] if job else None, cause=cause,
                              hoster=self.store.get(f'hoster:{prof["id"]}:{st["addr"]}'), port=int(h['port']) if h.get('port') else None,
                              fp=h.get('fingerprint') or '', stealth=int(bool((bd.get('host') or {}).get('stealth'))) if bd else None,
                              users=st.get('online_users'), hy2=self.has_hy2(prof, st, bd))
        if cause in OUTAGE:
            self._bg_task(self._outage_why(prof, st['addr']))
        sni = h.get('sni') or (st['addr'] if not engine.is_ip(st['addr']) else '')
        udp = self.has_hy2(prof, st, bd) and not h.get('port')
        self._bg_task(self._investigate_safe(prof, st['addr'], bd.get('ip') or '', 0 if udp else int(h.get('port') or 443), sni,
                                            cause in OUTAGE))

    @staticmethod
    def has_hy2(prof: dict, st: dict, bd: dict) -> int | None:
        """Есть ли у ноды Hysteria2: по профилю из кэша панели, иначе — по задаче установки; None — неизвестно."""
        pn = next((n for n in CACHE.peek(prof, 'nodes') or [] if n['uuid'] == st.get('uuid')), None)
        profs = (CACHE.peek(prof, 'profiles') or {}).get('configProfiles') or []
        pr = next((x for x in profs if pn and x['uuid'] == (pn.get('configProfile') or {}).get('activeConfigProfileUuid')), None)
        if pr:
            return int('hy2' in engine.features_of(pr.get('config')))
        return int(bool(bd.get('hy2'))) if bd else None

    async def _investigate_safe(self, prof: dict, addr: str, ip: str, port: int = 443, sni: str = '',
                                outage: bool = False) -> None:
        try:
            await self.investigate(prof, addr, ip, port, sni, outage)
        except Exception:  # noqa: BLE001 — разбор вспомогательный, мониторинг не роняет
            log.exception('banlab investigate %s', addr)

    async def investigate(self, prof: dict, addr: str, ip: str = '', port: int = 443, sni: str = '', outage: bool = False) -> dict | None:
        """Разбор блокировки в фоне: чья сеть у IP, что именно не проходит из России и что с соседями по /24 — в историю
        блокировок."""
        from . import banlab
        from . import diagnose as dg
        if not ip:
            ip = addr if engine.is_ip(addr) else next(iter(await asyncio.to_thread(dg.resolve_all, addr)), '')
        if not banlab.is_public(ip):
            return None
        info = await asyncio.to_thread(banlab.cached_info, self.store, ip) or {}
        self.store.block_update(prof['id'], addr, ip=ip, net24=banlab.net24(ip), asn=info.get('asn'), holder=info.get('holder'))
        if outage:   # сервер лежит: что режут из России и открываются ли соседи — вопрос не о нём
            return None
        how = await self.probe_how(ip, port, sni)
        if how in ('flow', 'tls'):   # открывается, но не работает: не морозят ли саму сеть хостера
            uuid = (self.store.mon_all(f'{prof["id"]}:').get(f'{prof["id"]}:{addr}') or {}).get('uuid') or ''
            r = await self.cut_node(prof, uuid, addr, ip) if uuid else None
            if r and r['state'] == 'frozen':
                how = 'freeze'
        if how:
            self.store.block_update(prof['id'], addr, how=how)
        v = await self.probe_neighbors(ip)
        if v:
            self.store.block_update(prof['id'], addr, neigh=v['kind'])
        return v

    async def probe_how(self, ip: str, port: int = 443, sni: str = '') -> str:
        """Что именно не проходит из России до ноды: весь IP, порт, TLS или сам VPN (banlab.HOW_TEXT). '' — сказать нельзя:
        нет чекеров или из-за рубежа нода тоже закрыта."""
        from . import banlab
        from . import diagnose as dg
        cks = [c for c in self.store.checkers() if c.get('status') == 'running']
        if not cks or not banlab.is_public(ip):
            return ''
        ports = list(dict.fromkeys([p for p in (port,) if p] + list(banlab.PROBE_PORTS)))
        abroad = await banlab.alive_abroad([ip], dg.tcp_open, ports=ports)
        alive = abroad.get(ip) or []
        if not alive or port and port not in alive:
            return ''
        path, _, kh = self.keyfiles()
        cmd, hows = banlab.how_cmd(ip, alive, port, sni), []
        for ch in cks:
            try:
                _, out = await asyncio.to_thread(lambda: ck.remote(ch, path, kh).run(cmd, 60))
            except (engine.StepError, OSError):
                continue
            hows.append(banlab.how_of(engine.strip_ansi(out), port))
            if len([h for h in hows if h]) >= 3:
                break
        return banlab.how_vote(hows)

    async def probe_neighbors(self, ip: str) -> dict | None:
        """Соседи ноды по /24: живые из-за рубежа (с сервера бота) — открываются ли из России (с первого ответившего чекера).
        None — нет работающих чекеров."""
        from . import banlab
        from . import diagnose as dg
        cks = [c for c in self.store.checkers() if c.get('status') == 'running']
        if not cks or not banlab.is_public(ip):
            return None
        abroad = await banlab.alive_abroad(banlab.neighbors(ip), dg.tcp_open)
        if len(abroad) < 2:
            return banlab.verdict(abroad, {})
        path, _, kh = self.keyfiles()
        cmd = banlab.ru_probe_cmd(abroad)
        for ch in cks:
            try:
                _, out = await asyncio.to_thread(lambda: ck.remote(ch, path, kh).run(cmd, 60))
            except (engine.StepError, OSError):
                continue
            ru = banlab.parse_probe(engine.strip_ansi(out))
            if ru:
                return {**banlab.verdict(abroad, ru), 'checker': ch.get('name') or ch.get('ip')}
        return None

    def neigh_of(self, prof: dict, st: dict) -> str:
        """Итог проверки соседей для текущей блокировки ноды: subnet | single | mixed | unknown | ''."""
        rows = [b for b in self.store.blocks(float(st.get('since') or 0) - 3600, [prof['id']]) if b['addr'] == st.get('addr') and not b.get('end')]
        return (rows[-1].get('neigh') or '') if rows else ''

    def how_of(self, prof: dict, st: dict) -> str:
        """Что именно не проходит из России у текущей блокировки ноды (banlab.HOW_TEXT) или ''."""
        rows = [b for b in self.store.blocks(float(st.get('since') or 0) - 3600, [prof['id']]) if b['addr'] == st.get('addr') and not b.get('end')]
        return (rows[-1].get('how') or '') if rows else ''

    async def ip_check(self, ip: str, tries: int = 6, wait: float = 10, ports: tuple = (), why: list | None = None) -> dict | None:
        """Открывается ли IP из России: порты, живые с сервера бота, проверяют все работающие чекеры сразу — у разных
        операторов бывает по-разному. {'blocked': bool, 'ports': [...], 'bad': [имена], 'good': [имена]} или None — сказать нельзя (нет чекеров или из-за рубежа порты закрыты)."""
        from . import banlab
        from . import diagnose as dg
        cks = [c for c in self.store.checkers() if c.get('status') == 'running']
        if not cks or not banlab.is_public(ip):
            if why is not None:
                why.append('none')
            return None
        abroad = {}
        for i in range(tries):  # новый сервер принимает SSH не сразу
            abroad = await banlab.alive_abroad([ip], dg.tcp_open, tuple(dict.fromkeys((*ports, *banlab.PROBE_PORTS))), keep=1)
            if abroad:
                break
            if i + 1 < tries:
                await asyncio.sleep(wait)
        if not abroad:
            if why is not None:
                why.append('dead')
            return None
        path, _, kh = self.keyfiles()
        cmd = banlab.ru_probe_cmd(abroad)

        def ask(ch: dict) -> bool | None:
            try:
                return banlab.parse_probe(engine.strip_ansi(ck.remote(ch, path, kh).run(cmd, 60)[1])).get(ip)
            except (engine.StepError, OSError):
                return None
        votes = await asyncio.gather(*(asyncio.to_thread(ask, ch) for ch in cks[:8]))
        names = {v: [c.get('name') or c['ip'] for c, got in zip(cks, votes) if got is v] for v in (True, False)}
        if not names[True] and not names[False]:
            return None
        return {'blocked': not names[True], 'ports': abroad[ip], 'checkers': len(names[True]) + len(names[False]),
                'good': names[True], 'bad': names[False]}

    async def cut_check(self, node: dict, why: list | None = None) -> dict | None:
        """Замораживают ли соединение с сервером после первых 16 КБ (см. cut16). node — ip и вход по SSH; None — не проверить."""
        from . import banlab, cut16
        cks = [c for c in self.store.checkers() if c.get('status') == 'running'][:3]
        if not cks or not banlab.is_public(node.get('ip') or ''):
            return None
        path, _, kh = self.keyfiles()
        out = lambda r: (lambda cmd, t: engine.strip_ansi(r.run(cmd, t)[1]).replace('\r', ''))  # noqa: E731
        try:
            return await asyncio.to_thread(cut16.check, out(engine.Remote(node, None)), node['ip'],
                                           [(c.get('name') or c['ip'], out(ck.remote(c, path, kh))) for c in cks], cut16.fetch, why=why)
        except (engine.StepError, OSError) as e:
            log.info('cut16 %s: %s', node.get('ip'), e)
            if why is not None:
                why.append(f'на сервер не войти: {e}')
            return None

    async def cut_node(self, prof: dict, uuid: str, addr: str, ip: str = '', why: list | None = None) -> dict | None:
        """То же для ноды панели; итог запоминается для её карточки."""
        from . import sshaccess
        ip = ip or (svc.bot_jobs_by_ip(self.store, prof['id']).get(addr) or {}).get('ip') or (
            addr if engine.is_ip(addr) else next(iter(sorted((await asyncio.to_thread(engine.resolve_many, [addr])).get(addr) or ())), ''))
        ssh = svc.node_ssh(self.store, self.runner, prof['id'], uuid, addr) if ip else None
        if not ssh:
            if why is not None:
                why.append('нет доступа по SSH — задайте его на странице ноды')
            return None
        kw = {} if why is None else {'why': why}
        r = await self.cut_check({'ip': ip, **sshaccess.to_node(ssh, self.runner.bot_key()[0]), 'known_hosts': self.runner.known_hosts()}, **kw)
        if r:
            self.store.set(f'cut:{prof["id"]}:{uuid}', json.dumps({**r, 'ip': ip}, ensure_ascii=False))
        return r

    async def degradation(self, prof: dict, st: dict, cfg: dict, now: float) -> None:
        """Нода ещё проходит, но хуже обычного — и держится так полчаса (DEGRADE_RUN проверок подряд): каждая задержка
        из России за это время больше обычной за сутки вдвое и хотя бы на 300 мс, или часть чекеров не проходит.
        Разовые всплески не в счёт. Сообщаем не чаще раза в сутки — до полной блокировки."""
        ms = sorted(r[2] for r in (st.get('by') or {}).values() if r and r[2])
        hist = (st.get('lat') or [])[-(DEGRADE_HIST - 1):] + ([ms[len(ms) // 2]] if ms else [])
        st['lat'] = hist
        st['part'] = int(st.get('part') or 0) + 1 if st.get('fail') else 0
        why = ''
        # прямой вход закрыт, но балансировщик ведёт клиентов через CDN: не авария, говорим один раз
        only_cdn = st.get('direct_ok') is False and bool(st.get('cdn_ok'))
        st['only_cdn'] = int(st.get('only_cdn') or 0) + 1 if only_cdn else 0
        if not only_cdn:
            st.pop('cdn_said', None)
        elif st['only_cdn'] >= DEGRADE_RUN and not st.get('cdn_said') and cfg['mon_mode'] != 'watch':
            st['cdn_said'] = True
            await self.say(prof, f'☁️ {self.head(prof, st)}\nпрямой вход из России не открывается, клиенты идут через Cloudflare. Нода работает, срочно делать ничего не нужно. '
                                 'Новый IP вернёт прямой вход, он обычно быстрее.', st=st, type_='node.degraded')
        if len(hist) >= 15 + DEGRADE_RUN:
            base, last = statistics.median(hist[:-DEGRADE_RUN]), hist[-DEGRADE_RUN:]
            if min(last) > max(base * 2, base + 300):
                why = f'задержка из России {int(statistics.median(last))} мс вместо обычных {int(base)} мс'
        if st['part'] >= DEGRADE_RUN:
            bad = [REGION_NAMES.get(r, r) for r in self.bad_regions(st)]
            why = (why + '; ' if why else '') + f'не проходит у {st["fail"]} из {st["data"]} чекеров' + (f' ({", ".join(bad)})' if bad else '')
        if not why or st.get('degr_at') and now - float(st['degr_at']) < DEGRADE_EVERY or cfg['mon_mode'] == 'watch':
            return
        st['degr_at'] = int(now)
        await self.say(prof, f'🟡 {self.head(prof, st)}\nсвязь ухудшается: {html.escape(why)}. Полной блокировки пока нет — '
                             'если станет хуже, бот сообщит и предложит починку. Подробности — «Диагностика» на странице ноды.',
                       st=st, type_='node.degraded')

    def bad_regions(self, st: dict) -> list[str]:
        regs = {str(c['id']): c.get('region') or guess_region(c.get('name', '')) for c in self.store.checkers()}
        per: dict[str, list[bool]] = {}
        for cid, r in (st.get('by') or {}).items():
            if regs.get(cid):
                per.setdefault(regs[cid], []).append(bool(r and r[0]))
        return sorted(k for k, v in per.items() if not any(v))

    async def cause(self, prof: dict, st: dict) -> str:
        return self.cause_of(await self.facts(prof, st), st.get('connected'))

    async def diagnose_into(self, prof: dict, st: dict) -> str:
        """Диагноз для тревоги: сохраняет причину (cause) в состоянии ноды и возвращает строки для сообщения."""
        from . import diagnose as dg
        try:
            f = await self.facts(prof, st)
        except Exception as e:  # noqa: BLE001 — диагноз не должен мешать самой тревоге
            log.warning('диагноз %s: %s', st['addr'], e)
            return ''
        cause, v = self.cause_of(f, st.get('connected')), dg.verdict(f, every=int(self.every))
        st.update(cause=cause, diag=v['code'])
        self.store.set_mon(f'{prof["id"]}:{st["addr"]}', st)
        out = f'\n\n🩺 <b>{html.escape(v["title"])}</b>\n{html.escape(v["text"])}'
        if cause == 'down':
            out += '\nШаги с маскировкой пропускаю — проверьте сервер у хостера.'
        if v['code'] not in ('ru_block', 'ru_partial', 'ok', 'no_ru') and v['fixes']:  # для блокировки план — шаги починки ниже
            out += '\nЧто сделать: ' + '; '.join(x['label'] + (' (платно)' if x['paid'] else '') for x in v['fixes']) + ' — на странице ноды в панели.'
        return out

    async def ask_confirm(self, prof: dict, st: dict, step: str) -> None:
        """Платный шаг готов, но без администратора бот его не делает: сообщение с кнопками."""
        from aiogram.types import WebAppInfo
        rows = []
        if step == 'reip':
            rows.append([InlineKeyboardButton(text='🔁 Сменить IP (платно)', callback_data=f'mon:c:{st["tok"]}')])
        if self.public_url.startswith('https://'):
            rows.append([InlineKeyboardButton(text='🧾 Выбрать и подтвердить' if step == 'replace' else '⚙️ Открыть панель',
                                              web_app=WebAppInfo(url=self.public_url.rstrip('/') + '/app'))])
        rows.append([InlineKeyboardButton(text='🙈 Не трогать', callback_data=f'mon:i:{st["tok"]}')])
        what = ('купить новую ноду в той же локации. Выберите в панели домен, тариф и сквады — покупка только после вашего подтверждения'
                if step == 'replace' else 'сменить IP в Bobr Cloud (платно). Подтвердите — и бот сменит адрес, DNS и панель сам')
        did = self.tried(st)
        await self.say(prof, f'🟠 {self.head(prof, st)}\n' + (f'сделал бесплатные шаги: {did} — не помогло' if did else 'бесплатные шаги тут не помогут, я их не делал') + f'. Дальше — {what}.',
                       InlineKeyboardMarkup(inline_keyboard=rows), st=st, ask=True)

    async def recovered(self, prof: dict, st: dict) -> None:
        if st.get('parent'):   # хост пропадал вместе с нодой — о нём отдельно не писали
            return
        done = st.get('steps_done') or []
        self.store.block_close(prof['id'], st['addr'], done[-1] if done and st.get('status') == 'repairing' else '')
        if settings_of(prof)['mon_mode'] == 'watch':
            return
        how = f' после шага «{STEP_LABEL[done[-1]]}»' if done and st.get('status') == 'repairing' else ''
        await self.say(prof, f'🟢 {self.head(prof, st)}\nснова доступна из России{how}.', st=st, type_='node.ru_up',
                       quiet=self.flap_quiet(st) and not how)  # итог починки — всегда в Telegram

    # ───────── починка ─────────
    def find(self, tok: str) -> tuple[dict, str, dict] | None:
        if not tok:
            return None
        for key, st in self.store.mon_all().items():
            if st.get('tok') == tok:
                prof = self.store.profile(int(key.split(':', 1)[0]))
                if prof:
                    return prof, key, st
        return None

    def find_node(self, pid, uuid: str) -> tuple[dict, str, dict] | None:
        """Состояние ноды по группе и UUID в панели — однозначно, в отличие от имени или адреса."""
        try:
            prof = self.store.profile(int(pid))
        except (TypeError, ValueError):
            return None
        if not prof or not uuid:
            return None
        for key, st in self.store.mon_all(f'{prof["id"]}:').items():
            if st.get('uuid') == uuid and st.get('kind', 'node') == 'node':
                return prof, key, st
        return None

    def resolve(self, tok: str, pid=None, uuid: str = '') -> tuple[dict, str, dict] | None:
        """Какую ноду имеют в виду. Со страницы ноды приходят группа и UUID: им верим больше, чем токену — токен мог
        устареть (страница из кэша) или относиться к ноде с тем же именем в другой группе."""
        found = self.find(tok)
        if pid is not None and uuid:
            if found and (found[0]['id'] != int(pid) or found[2].get('uuid') != uuid):
                found = None
            found = found or self.find_node(pid, uuid)
        return found

    async def action(self, tok: str, what: str, choice: dict | None = None, pid=None, uuid: str = '') -> str:
        """Кнопка из сообщения или админки: fix — чинить по шагам, replace — сразу новая нода, ignore — не трогать.
        choice — для replace из панели: домен для имени (zone) и тариф (idx; None — как у старой ноды).
        pid и uuid — со страницы ноды: какая именно нода (см. resolve)."""
        found = self.resolve(tok, pid, uuid)
        if not found:
            return 'Мониторинг этой ноды пока не видит (она удалена или ещё не проверялась)' if uuid \
                else 'Нода уже в порядке или удалена'
        prof, key, st = found
        if st.get('status') not in ('down', 'gave_up', 'ignored', 'repairing', 'confirm'):
            seen = f' (проходит у {st.get("data", 0) - st.get("fail", 0)} из {st["data"]} чекеров)' if st.get('data') else ''
            return f'{self.who(prof, st)}: по проверке из России сейчас доступна{seen} — чинить нечего'
        if what == 'ignore':
            st['status'] = 'ignored'
            self.store.set_mon(key, st)
            return 'Не трогаю, пока нода не оживёт'
        if st.get('kind') == 'host':
            return 'Хост без ноды бот не чинит — только сообщает'
        if st.get('status') == 'repairing':
            return 'Починка уже идёт'
        if what in ('replace', 'confirm'):
            step = 'replace' if what == 'replace' else st.get('step')
            if what == 'confirm' and (st.get('status') != 'confirm' or step not in PAID):
                return 'Подтверждать нечего — бот не ждёт решения по этой ноде'
            if step == 'replace':
                choice = clean_choice(choice)  # ValueError — не выбран домен или сквад
                st['choice'] = choice
            st['ok_step'] = step  # согласовано администратором — следующий запуск шага его выполнит
            if what == 'replace':
                st['steps_done'] = [x for x in STEPS if x != 'replace']
            self.store.set_mon(key, st)
            return await self.start_repair(prof, st, only_replace=what == 'replace')
        if st.get('status') == 'confirm':
            return f'Бот ждёт вашего решения: «{STEP_LABEL[st["step"]]}» — подтвердите его или выберите «Не трогать»'
        if st.get('dead') or st.get('cause') == 'down':   # «Починить»: вдруг с тех пор что-то изменилось
            st['cause'] = await self.cause(prof, st)
            if st['cause'] == 'down':
                st.update(dead=True, status='gave_up')
                self.store.set_mon(key, st)
                return 'Сервер не отвечает нигде: ни панели, ни по SSH. Чинить нечем — проверьте оплату и питание у хостера'
            st.pop('dead', None)
        st['steps_done'] = []
        self.store.set_mon(key, st)
        return await self.start_repair(prof, st)

    async def start_repair(self, prof: dict, st: dict, only_replace: bool = False) -> str:
        st.update(status='repairing', step=None, job=None, job_done=False)
        st.pop('ai_order', None)
        self.store.set_mon(f'{prof["id"]}:{st["addr"]}', st)
        if not only_replace:
            await self.plan_steps(prof, st)
        return await self.next_step(prof, st, only_replace=only_replace)

    async def plan_steps(self, prof: dict, st: dict) -> None:
        """С какого бесплатного шага начать — советует нейросеть. Набор шагов и то, что платное идёт последним и с подтверждением, не меняются."""
        cfg = settings_of(prof)
        free = [x for x in cfg['mon_steps'] if x not in PAID and x not in (st.get('steps_done') or [])]
        if self.advise_steps is None or not cfg['mon_ai'] or st.get('cause') == 'down' or len(free) < 2:
            return
        x = st.get('onl') or [0, 0, 0, 0]
        facts = {'how': self.how_of(prof, st), 'neighbors': self.neigh_of(prof, st), 'country': st.get('country') or '', 'has_domain': not engine.is_ip(st.get('addr') or ''),
                 'hoster': self.store.get(f'hoster:{prof["id"]}:{st["addr"]}') or '', 'checkers': f'не открывается у {st.get("fail") or 0} из {st.get("data") or 0}',
                 'online_usual': round(x[1] / x[3]) if x[3] else None}
        a = await self.advise_steps(prof, facts, free)
        if not a:
            return
        st['ai_order'] = a['order']
        self.store.set_mon(f'{prof["id"]}:{st["addr"]}', st)
        if a['order'] != free:
            await self.say(prof, f'🧠 {self.head(prof, st)}\nпорядок починки: {", ".join(STEP_LABEL[x] for x in a["order"])}. {html.escape(a["why"])}', st=st)

    async def next_step(self, prof: dict, st: dict, only_replace: bool = False) -> str:
        cfg = settings_of(prof)
        key = f'{prof["id"]}:{st["addr"]}'
        done = st.get('steps_done') or []
        plan = ['replace'] if only_replace else [x for x in cfg['mon_steps'] if x not in done]
        if st.get('ai_order') and not only_replace:
            at = {x: i for i, x in enumerate(st['ai_order'])}
            plan = sorted((x for x in plan if x not in PAID), key=lambda x: at.get(x, 99)) + [x for x in plan if x in PAID]
        if st.get('cause') == 'down':  # сервер не отвечает нигде: маскировка, XHTTP, переустановка и смена IP не помогут
            plan = [x for x in plan if x == 'replace']
        elif self.how_of(prof, st) == 'freeze':
            # данные застревают после 16 КБ и без VPN: дело в сети хостера, на этом сервере ничего не поможет
            cut = [x for x in plan if x != 'replace']
            plan = [x for x in plan if x == 'replace']
            if cut and not st.get('cut_said'):
                st['cut_said'] = True
                await self.say(prof, f'🥶 {self.head(prof, st)}\nсервер отвечает, но из России доходят только первые 14–24 КБ: режут сеть хостера. '
                                     f'Пропускаю: {", ".join(STEP_LABEL[x] for x in cut)}. Нужен сервер у другого хостера.', st=st)
        elif self.neigh_of(prof, st) == 'subnet':
            # режут всю /24: маскировка и переустановка на том же IP не помогут, новый IP у того же хостера — скорее
            # всего из той же подсети. Остаются вход через CDN и новая нода (лучше в другой локации)
            cut = [x for x in plan if x in ('mask', 'script', 'reip')]
            plan = [x for x in plan if x not in cut]
            if cut and not st.get('subnet_said'):
                st['subnet_said'] = True
                await self.say(prof, f'🧭 {self.head(prof, st)}\nсоседей по подсети /24 из России тоже не открыть — похоже на бан подсети хостера. '
                                     f'Пропускаю: {", ".join(STEP_LABEL[x] for x in cut)}.', st=st)
        elif self.how_of(prof, st) == 'ip':
            # закрыт весь адрес: другой порт, маскировка и переустановка на том же IP ничего не дадут
            cut = [x for x in plan if x in ('mask', 'script')]
            plan = [x for x in plan if x not in cut]
            if cut and not st.get('ip_said'):
                st['ip_said'] = True
                await self.say(prof, f'🧭 {self.head(prof, st)}\nиз России закрыт весь IP, а не порт. Пропускаю: '
                                     f'{", ".join(STEP_LABEL[x] for x in cut)}.', st=st)
        for step in plan:
            if step == 'reip' and not (svc.bot_jobs_by_ip(self.store, prof['id']).get(st['addr']) or {}).get('server_id'):
                # сервер не из Bobr Cloud: сменить ему IP бот не может, спрашивать согласие не на что
                done.append(step)
                st.update(steps_done=done, reip_self=True)
                st.pop('ok_step', None)
                who = self.store.get(f'hoster:{prof["id"]}:{st["addr"]}') or ''
                await self.say(prof, f'🌐 {self.head(prof, st)}\nсмену IP пропускаю: сервер не из Bobr Cloud' + (f', его хостер — {html.escape(who)}' if who else '') +
                                     '. Сменить адрес можно у хостера, потом укажите его на странице ноды, DNS и панель обновлю сам.', st=st)
                continue
            if step in PAID and st.get('ok_step') != step:
                st.update(status='confirm', step=step, job=None, job_done=False, steps_done=done)
                st.pop('choice', None)
                self.store.set_mon(key, st)
                await self.ask_confirm(prof, st, step)
                return f'Нужно ваше решение: {STEP_LABEL[step]}'
            st.pop('ok_step', None)
            done.append(step)
            st['steps_done'] = done
            try:
                jid, note = await self.run_step(prof, st, step, cfg)
            except (ValueError, engine.StepError, BcloudError) as e:
                await self.say(prof, f'⚠️ {self.head(prof, st)}\nшаг «{STEP_LABEL[step]}» пропущен: {html.escape(str(e))}', st=st)
                continue
            st.update(step=step, job=jid, job_done=False, fails=0, tried=[*(st.get('tried') or []), step])
            self.store.set_mon(key, st)
            await self.say(prof, f'🧯 {self.head(prof, st)}\nшаг «{STEP_LABEL[step]}»: {html.escape(note)}', st=st)
            return f'Шаг: {STEP_LABEL[step]}'
        st.update(status='gave_up', step=None, job=None)
        self.store.set_mon(key, st)
        await self.say(prof, f'❌ {self.head(prof, st)}\n' + (f'сделал: {self.tried(st)}' if self.tried(st) else 'подходящих шагов починки не нашлось') + ' — нода всё ещё недоступна. Посмотрите её сами.', st=st, ask=True)
        return 'Шагов больше нет'

    async def drive(self, prof: dict, st: dict) -> None:
        """Нода в починке и всё ещё недоступна: ждём задачу шага, потом RECOVER_CYCLES циклов, потом следующий шаг."""
        key = f'{prof["id"]}:{st["addr"]}'
        job = self.store.job(int(st['job'])) if st.get('job') else None
        if job and job['status'] in ACTIVE:
            st['fails'] = 0
            self.store.set_mon(key, st)
            return
        if job and not st.get('job_done'):
            st.update(job_done=True, fails=0)
            if job['status'] == 'failed':
                self.store.set_mon(key, st)
                await self.say(prof, f'⚠️ {self.head(prof, st)}\nшаг «{STEP_LABEL[st["step"]]}» не удался: {html.escape(job["error"][:200])}', st=st)
                await self.next_step(prof, st)
                return
            if st['step'] == 'replace':
                await self.finish_replace(prof, st, job)
                return
            self.store.set_mon(key, st)
            return
        if int(st.get('fails') or 0) >= RECOVER_CYCLES:
            await self.next_step(prof, st)
        else:
            self.store.set_mon(key, st)

    # ── шаги ──
    def chat(self, prof: dict) -> int:
        r = self.recipients(prof)
        return r[0] if r else 0

    async def run_step(self, prof: dict, st: dict, step: str, cfg: dict) -> tuple[int, str]:
        pid = prof['id']
        bd = svc.bot_jobs_by_ip(self.store, pid).get(st['addr']) or {}
        if any(j['status'] in ACTIVE and j['profile_id'] == pid and (j['data'].get('node_uuid') == st['uuid']
               or j['data'].get('domain') == st['addr']) for j in self.store.active_jobs()):
            raise ValueError('по этой ноде уже идёт задача')
        ip = bd.get('ip') or (st['addr'] if engine.is_ip(st['addr']) else '')
        if step == 'replace':
            return await self.replace(prof, st, bd, cfg)
        if step == 'script':
            return await self.reinstall(prof, st, bd, cfg)
        ssh = svc.node_ssh(self.store, self.runner, pid, st['uuid'], st['addr'])
        if not ssh:
            raise ValueError('нет доступа по SSH к ноде (задайте его на странице ноды)')
        doms = [bd['domain']] if bd.get('domain') else ([] if engine.is_ip(st['addr']) else [st['addr']])
        base = {'node_uuid': st['uuid'], 'name': st['name'], 'domain': doms[0] if doms else st['name'], 'domains': doms,
                'loc_name': st['name'], 'ssh': ssh, 'monitor': True}
        if step == 'reip':
            if not bd.get('server_id'):
                raise ValueError('нода куплена не через бота — сменить IP в Bobr Cloud нельзя')
            if not ip:
                raise ValueError('не знаю текущий IP ноды')
            data = {**base, 'kind': 'reip', 'mode': 'bcloud', 'ip': ip, 'old_ip': ip, 'new_ip': '', 'flag': '🔁',
                    'spec': 'смена IP', 'server_id': bd['server_id'], 'buyer': bd.get('buyer'), 'deploy_job': bd.get('_job')}
            note = 'меняю IP в Bobr Cloud'
        elif step == 'mask':
            port = cfg['mon_port']
            data = {**base, 'kind': 'node', 'ip': ip or st['addr'], 'flag': '🛠', 'spec': 'починка: Final Mask и порт',
                    'port': port if port != 443 else '', 'final_mask': engine.final_mask(None)}
            note = 'Final Mask на хостах' + (f', порт {port}' if port != 443 else '')
        elif step == 'xhttp':
            if prof.get('script_id'):
                raise ValueError('группа ставит ноды своим скриптом — запасной XHTTP только у встроенного установщика')
            if not (cf_token_of(self.store, prof)):
                raise ValueError('нет токена Cloudflare')
            if not doms:
                raise ValueError('у ноды нет домена')
            have = [a for a in st.get('cdn_hosts') or [] if a.startswith(engine.CDN_PREFIX)]
            if have and st.get('cdn_ok'):
                raise ValueError(f'вход через CDN у ноды уже есть ({have[0]}) и из России открывается — ставить нечего, клиенты могут идти через него')
            data = {**base, 'kind': 'node', 'ip': ip or st['addr'], 'flag': '🛠', 'spec': 'починка: XHTTP через CDN',
                    'xhttp': {'port': engine.XHTTP_PORT, 'mode': 'cdn', 'keep': True}, 'port': ''}
            note = 'вход через Cloudflare CDN уже есть, но из России не открывается — проверяю и поправляю его' if have and st.get('cdn_ok') is False \
                else 'вход через Cloudflare CDN уже есть — проверяю его настройки' if have else 'ставлю запасной вход через Cloudflare CDN'
        else:
            raise ValueError('неизвестный шаг')
        jid = self.store.add_job('mon-' + st['uuid'][:8], pid, self.chat(prof), data)
        await self.runner.render(jid, force=True)
        self.runner.start(jid)
        return jid, note

    async def bcloud_server(self, prof: dict, bd: dict, ip: str) -> dict | None:
        """Сервер ноды в Bobr Cloud у покупателя группы: по задаче бота или по IP."""
        try:
            servers = {x['id']: x for x in await svc.own_servers(self.store, prof)}
        except BcloudError:
            return None
        if bd.get('server_id') and int(bd['server_id']) in servers:
            return servers[int(bd['server_id'])]
        return next((x for x in servers.values() if ip and x.get('ip') == ip), None)

    async def reinstall(self, prof: dict, st: dict, bd: dict, cfg: dict) -> tuple[int, str]:
        """Переустановка на том же сервере другим скриптом: нода и хосты — из панели, затем установка с тем же доменом."""
        ip = bd.get('ip') or (st['addr'] if engine.is_ip(st['addr']) else '')
        dom = bd.get('domain') or ('' if engine.is_ip(st['addr']) else st['addr'])
        if not dom:
            raise ValueError('у ноды нет домена — переустановке он нужен для сертификата')
        sid = cfg['mon_script']
        if (sid or None) == (prof.get('script_id') or None):
            raise ValueError('скрипт для переустановки совпадает со скриптом группы — выберите другой в настройках мониторинга')
        if sid:
            sc = self.store.script(int(sid))
            if not sc or sc.get('status') != 'approved':
                raise ValueError('скрипт для переустановки удалён или не утверждён')
        srv = await self.bcloud_server(prof, bd, ip)
        if not srv or srv.get('status') != 'active':
            raise ValueError('сервера ноды нет в Bobr Cloud у покупателя группы — переустановить не на что')
        pconf = {**prof, 'cf_token': cf_token_of(self.store, prof)}
        await asyncio.to_thread(engine.remove_node, pconf, srv['ip'], dom, lambda t: None, st.get('uuid') or '', (),
                                self.store.entry_ips(prof['id'], st.get('uuid') or ''))
        if bd.get('_job'):
            self.store.patch_job_data(int(bd['_job']), removed=True, removed_at=int(time.time()))
        engine.forget_host(self.runner.known_hosts(), srv['ip'])
        cat = {'locations': [], 'os_code': srv.get('os') or 'debian12'}
        ids = await svc.create_jobs(self.store, self.runner, self.chat(prof), prof['id'], cat, srv['location'], None, '1m', [dom],
                                    squads=bd.get('squads'), host=bd.get('host'), servers=[srv], script_id=sid,
                                    extras={k: bd.get(k) for k in ('psiphon', 'warp') if bd.get(k)},
                                    note={'monitor': True})
        title = (self.store.script(int(sid)) or {}).get('title') if sid else 'Nuvrion Vision'
        return ids[0], f'переустанавливаю на том же сервере скриптом «{title}»'

    def buys_today(self, pid: int) -> list[float]:
        import json
        try:
            ts = json.loads(self.store.get(f'mon_buys:{pid}') or '[]')
        except ValueError:
            ts = []
        return [t for t in ts if t > time.time() - 86400]

    async def replace(self, prof: dict, st: dict, bd: dict, cfg: dict) -> tuple[int, str]:
        import json
        buys = self.buys_today(prof['id'])
        if len(buys) >= cfg['mon_max_buys']:
            raise ValueError(f'лимит покупок за сутки исчерпан ({cfg["mon_max_buys"]}) — поменяйте его в настройках мониторинга')
        cat = await svc.load_catalog(self.store, prof)
        choice = st.pop('choice', None) or {}
        loc = choice.get('loc') or bd.get('location') or (st.get('country') or '').lower()  # другую локацию выбирают в окне покупки
        L = next((x for x in cat['locations'] if x['code'] == loc), None)
        if not L:
            raise ValueError(f'локации «{loc or "?"}» сейчас нет в Bobr Cloud')
        if loc != (bd.get('location') or ''):
            bd = {**bd, 'idx': None, 'custom': None}  # «как у старой» — только в её локации
        if choice.get('spec'):                  # своя конфигурация из окна покупки
            custom = await svc.custom_offer(self.store, prof, cat, loc, choice['spec'])
            idx, why = None, svc.spec_text(custom)
        elif isinstance(choice.get('idx'), int):  # тариф выбрали в панели
            o = next((x for x in L['offers'] if x['idx'] == choice['idx']), None)
            if not o:
                raise ValueError('выбранного тарифа больше нет в этой локации — откройте выбор заново')
            idx, custom, why = o['idx'], None, svc.spec_text(o)
        else:
            idx, custom, why = await self.pick_offer(prof, cat, L, bd, cfg)
        zone = choice.get('zone')
        squads = choice.get('squads')
        if not zone or not squads:  # домен и сквады выбирает администратор в окне подтверждения
            raise ValueError('покупка не подтверждена: не выбраны домен и сквады новой ноды')
        doms = await svc.auto_domains(self.store, prof, loc, 1, base=zone)
        extras = {k: bd.get(k) for k in ('psiphon', 'warp', 'xhttp', 'hy2') if bd.get(k)}
        ids = await svc.create_jobs(self.store, self.runner, self.chat(prof), prof['id'], cat, loc, idx, '1m', doms,
                                    squads=squads, host=bd.get('host'), extras=extras, custom=custom,
                                    note={'monitor': True, 'replaces': st['addr'], **({'installer': bd['installer']} if bd.get('installer') else {})})
        self.store.set(f'mon_buys:{prof["id"]}', json.dumps(buys + [time.time()]))
        return ids[0], f'покупаю новую ноду {doms[0]} в {L["flag"]} {L["name"]}, {why}'

    def replace_alts(self, prof: dict, st: dict, cat: dict, loc: str) -> tuple[list[dict], str, str]:
        """Куда ещё можно поставить замену: локации Bobr Cloud с частотой блокировок за 90 дней (по всем группам).
        Совет — лучшая из них, если здесь режут подсеть или блокируют заметно чаще."""
        from . import banlab
        from . import blockstats as bs
        stats, _, _ = banlab.collect(self.store, self.store.profiles(), 90)
        rate = {r['key']: r for r in stats['locations']}
        alts = []
        for L in cat['locations']:
            if not L.get('offers'):
                continue
            r = rate.get(L['code']) or {}
            alts.append({'loc': L['code'], 'loc_name': L['name'], 'flag': L['flag'], 'rate': r.get('rate'), 'months': r.get('months') or 0,
                         'offers': sorted(({'idx': o['idx'], 'label': svc.spec_text(o), 'price_kop': o['price_kop']} for o in L['offers']),
                                          key=lambda o: o['price_kop'])})
        known = [a for a in alts if a['rate'] is not None and a['months'] >= 1]  # советуем, только если разница не случайна (bs.advice)
        best = min(known, key=lambda a: a['rate']) if known else None
        subnet = self.neigh_of(prof, st) == 'subnet' or self.how_of(prof, st) == 'freeze'
        adv = bs.advice(stats, loc)
        suggest, why = '', ''
        if best and best['loc'] != loc and (subnet or adv):
            suggest = best['loc']
            why = ('сеть этого сервера режут целиком — у того же хостера новая нода, скорее всего, получит IP из забаненной сети'
                   if subnet else 'в этой локации блокируют заметно чаще')
            why += f'; в {best["flag"]} {best["loc_name"]} — {str(best["rate"]).replace(".", ",")} в месяц на ноду'
        alts.sort(key=lambda a: (a['loc'] != loc, a['loc'] != suggest, a['rate'] is None, a['rate'] or 0))
        return alts[:20], suggest, why

    async def default_zone(self, prof: dict, st: dict, bd: dict) -> str:
        """Домен для имени новой ноды: домен группы для автоимён, иначе зона Cloudflare, в которой имя старой ноды."""
        if prof.get('base_domain'):
            return prof['base_domain']
        old = bd.get('domain') or ('' if engine.is_ip(st.get('addr') or '') else st.get('addr') or '')
        if not old:
            return ''
        try:
            zones = await asyncio.to_thread(lambda: svc.cf_for(self.store, prof).zone_names())
        except engine.StepError:
            return ''
        hit = [z for z in zones if old == z or old.endswith('.' + z)]
        return max(hit, key=len) if hit else ''

    async def replace_plan(self, prof: dict, st: dict) -> dict:
        """Что предложить в окне «Сразу новая нода»: локация старой ноды, домены, тарифы и какой как у старой."""
        cfg = settings_of(prof)
        bd = svc.bot_jobs_by_ip(self.store, prof['id']).get(st['addr']) or {}
        cat = await svc.load_catalog(self.store, prof)
        loc = bd.get('location') or (st.get('country') or '').lower()
        L = next((x for x in cat['locations'] if x['code'] == loc), None)
        try:
            zones = await asyncio.to_thread(lambda: svc.cf_for(self.store, prof).zone_names())
        except engine.StepError:
            zones = []
        zone = await self.default_zone(prof, st, bd)
        if zone and zone not in zones:
            zones = [zone, *zones]
        offers = [{'idx': o['idx'], 'label': svc.spec_text(o), 'price_kop': o['price_kop']} for o in (L['offers'] if L else [])]
        # сквады панели: по умолчанию — как у старой ноды (если её ставил бот), иначе — сквады группы
        try:
            raw = await asyncio.to_thread(lambda: engine.Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''))
                                          .call('GET', '/api/internal-squads'))
            squads = [{'uuid': x['uuid'], 'name': x['name']} for x in raw.get('internalSquads', [])]
        except engine.StepError:
            squads = []
        mine = bd.get('squads') if bd.get('squads') is not None else [x for x in re.split(r'[\s,]+', prof.get('squads') or '') if x]
        same = None
        if bd.get('idx') is not None and any(o['idx'] == bd['idx'] for o in offers):
            same = bd['idx']
        alts, suggest, why = self.replace_alts(prof, st, cat, loc)
        return {'alts': alts, 'suggest': suggest, 'suggest_why': why,
                'name': st.get('name') or st['addr'], 'loc': loc, 'loc_name': L['name'] if L else '', 'flag': L['flag'] if L else '',
                'available': bool(L), 'zones': zones, 'zone': zone, 'offers': sorted(offers, key=lambda o: o['price_kop']),
                'same': same, 'pid': prof['id'], **svc.conf_view(cat, bd), 'like': svc.like_view(self.store, prof, {**bd, 'script_id': 'group'} if not bd.get('installer') else bd),
                'squads': squads, 'squads_default': [x for x in mine if any(s['uuid'] == x for s in squads)],
                'step': st.get('step') if st.get('status') == 'confirm' else 'replace',
                'buys_left': max(0, cfg['mon_max_buys'] - len(self.buys_today(prof['id']))), 'old': cfg['mon_old']}

    async def pick_offer(self, prof: dict, cat: dict, L: dict, bd: dict, cfg: dict) -> tuple[int | None, dict | None, str]:
        """Первая доступная в локации конфигурация из списка группы → (idx, своя конфигурация, подпись)."""
        offers, loc = L['offers'], L['code']
        tried = []

        async def custom_of(spec: dict):
            try:
                return await svc.custom_offer(self.store, prof, cat, loc, spec)
            except (ValueError, BcloudError):
                return None

        def preset_of(spec: dict):
            return next((o for o in offers if (o['cpu'], o['ram'], o['disk']) == (spec['cpu'], spec['ram'], spec['disk'])), None)

        for n, c in enumerate(cfg['mon_buy'], 1):
            note = spec_label(c) + ('' if n == 1 else f' (вариант {n})')
            if c['type'] == 'same':
                if bd.get('custom'):
                    o = await custom_of(bd['custom'])
                    if o:
                        return None, o, note
                elif bd.get('idx') is not None and any(x['idx'] == bd['idx'] for x in offers):
                    return bd['idx'], None, note
            elif c['type'] == 'preset':
                o = preset_of(c)
                if o:
                    return o['idx'], None, note
            else:
                o = await custom_of(c)
                if o:
                    return None, o, note
            tried.append(spec_label(c))
        if cfg['mon_buy_last'] == 'cheapest' and offers:
            o = min(offers, key=lambda x: x['price_kop'])
            return o['idx'], None, f'самый дешёвый тариф {svc.spec_text(o)} — не нашлось: {", ".join(tried)}'
        raise ValueError(f'в {L["name"]} нет ни одной из заданных конфигураций: {", ".join(tried)}')

    async def finish_replace(self, prof: dict, st: dict, job: dict) -> None:
        """Новая нода готова: со старой — по настройке группы."""
        key = f'{prof["id"]}:{st["addr"]}'
        cfg = settings_of(prof)
        bd = svc.bot_jobs_by_ip(self.store, prof['id']).get(st['addr']) or {}
        ip = bd.get('ip') or (st['addr'] if engine.is_ip(st['addr']) else '')
        dom = bd.get('domain') or ('' if engine.is_ip(st['addr']) else st['addr'])
        what = 'старая нода оставлена как есть'
        if cfg['mon_old'] in ('panel', 'delete'):
            pconf = {**prof, 'cf_token': cf_token_of(self.store, prof)}
            try:
                await asyncio.to_thread(engine.remove_node, pconf, ip, dom, lambda t: None, st.get('uuid') or '', (),
                                        self.store.entry_ips(prof['id'], st.get('uuid') or ''))
                what = 'старая нода убрана из панели'
            except engine.StepError as e:
                what = f'старую ноду убрать из панели не удалось: {e}'
            if bd.get('_job'):
                self.store.patch_job_data(int(bd['_job']), removed=True, removed_at=int(time.time()))
        if cfg['mon_old'] == 'delete':
            srv = await self.bcloud_server(prof, bd, ip)
            if srv:
                try:
                    await self.runner.bcloud_factory(self.store, bd.get('buyer') or svc.buyer_of(self.store, prof)).delete(srv['id'])
                    what += ', сервер удалён в Bobr Cloud'
                except BcloudError as e:
                    what += f', удалить сервер в Bobr Cloud не удалось: {e}'
            else:
                what += ', сервера в Bobr Cloud не нашёл'
        st.update(status='replaced', step=None, job=None, replaced_by=job['data'].get('domain'))
        self.store.block_close(prof['id'], st['addr'], 'replace')
        self.store.set_mon(key, st)
        await self.say(prof, f'✅ {self.head(prof, st)}\nзаменена новой нодой <code>{html.escape(job["data"].get("domain", ""))}</code>; '
                       f'{html.escape(what)}.', st=st)

    # ───────── для админки ─────────
    def view(self) -> dict:
        from . import speed
        checkers = []
        for ch in self.store.checkers():
            checkers.append({**{k: ch.get(k) for k in ('id', 'name', 'ip', 'status', 'error', 'log', 'hoster_url',
                                                       'polled_at', 'poll_error', 'proxies', 'online', 'installed_at')},
                             'region': ch.get('region') or guess_region(ch.get('name', '')),
                             'ssh': sshaccess.view(ch), 'access': sshaccess.describe(ch)})
        groups = []
        for p in self.store.profiles():
            cfg = settings_of(p)
            nodes = sorted(({k: v for k, v in st.items() if k not in ('job_done', 'ports')} | {'key': key}
                            for key, st in self.store.mon_all(f'{p["id"]}:').items()), key=lambda x: (x.get('pos', 9999), x['key']))
            groups.append({'id': p['id'], 'name': p['name'], 'enabled': bool(p.get('mon_sub')),
                           **{k: v for k, v in cfg.items() if k != 'mon_sub'}, 'nodes': nodes,
                           'speed': speed.view(self.speed.load(p['id'])), 'speed_running': self.speed.running, 'speed_note': self.speed.note,
                           'buys_today': len(self.buys_today(p['id']))})
        return {'checkers': checkers, 'groups': groups, 'polled_at': int(self.polled_at), 'every': int(self.every),
                'steps': STEP_LABEL, 'modes': MODES, 'old': OLD, 'buy_last': BUY_LAST, 'precheck': PRECHECK}


# федеральные округа: код → название. Регион чекера выбирают в его карточке; пока не выбран — угадываем по названию
REGIONS = {'nw': 'Северо-Запад', 'c': 'Центр', 's': 'Юг', 'nc': 'Северный Кавказ', 'v': 'Поволжье', 'u': 'Урал',
           'sib': 'Сибирь', 'fe': 'Дальний Восток'}
_CITY = [
    ('c', 'москв мск moscow msk подмоск тул рязан тверь калуг владимир ярослав воронеж белгород курск брянск смоленск '
          'иванов кострома липецк орёл орел тамбов'),
    ('nw', 'петербург спб питер spb leningrad ленинград мурманск архангельск калининград новгород псков карел петрозавод '
           'вологд коми сыктывкар череповец'),
    ('s', 'краснодар ростов сочи волгоград астрахан крым севастопол симферопол адыге калмык'),
    ('nc', 'дагестан махачкал чечн грозн ставропол нальчик владикавказ осети ингуш черкес'),
    ('v', 'казан нижн новгород н.новгород самар уф башкир пермь саратов оренбург ижевск удмурт чебоксар пенз ульянов '
          'киров йошкар мордов саранск тольятти'),
    ('u', 'екатеринбург екб ural урал челябинск тюмен курган ханты сургут ямал нефтеюган магнитогорск'),
    ('sib', 'новосибирск нск сибир омск томск барнаул алта кемеров кузбас новокузнец красноярск иркутск тыва кызыл '
            'хакас абакан'),
    ('fe', 'владивосток хабаровск дальн якут саха магадан камчат сахалин бурят улан-удэ чит забайк благовещ амур '
           'чукот биробиджан'),
]


def guess_region(name: str) -> str:
    n = (name or '').casefold()
    for code, words in _CITY:
        if any(w in n for w in words.split()):
            return code
    return ''


def resolve_all(names: set[str]) -> dict[str, set[str]]:
    """A-записи доменов (параллельно): к какой ноде ведёт хост. IP и пустые — пропускаем."""
    import socket
    from concurrent.futures import ThreadPoolExecutor
    todo = sorted(n for n in names if n and not engine.is_ip(n))

    def one(n):
        try:
            return n, {a[4][0] for a in socket.getaddrinfo(n, None, socket.AF_INET)}
        except (OSError, UnicodeError):
            return n, set()
    with ThreadPoolExecutor(16) as ex:
        return dict(ex.map(one, todo))


class _Sink:
    """Журнал установки чекера не нужен на диске: строки идут в поле log чекера."""
    def write(self, *_):
        pass

    def flush(self):
        pass



def clean_choice(choice: dict | None) -> dict:
    """Решение администратора о новой ноде: домен, тариф (idx или None — как у старой) и хотя бы один сквад."""
    c = choice or {}
    zone = str(c.get('zone') or '').strip().lower()
    if not zone:
        raise ValueError('Выберите домен для имени новой ноды')
    squads = c.get('squads')
    if not isinstance(squads, list) or not squads or not all(isinstance(x, str) and x for x in squads):
        raise ValueError('Выберите хотя бы один сквад — без него пользователи не увидят новую ноду')
    idx = c.get('idx')
    if idx is not None and (not isinstance(idx, int) or isinstance(idx, bool)):
        raise ValueError('Неверный тариф')
    loc = str(c.get('loc') or '').strip().lower()
    if loc and not re.fullmatch(r'[a-z0-9_-]{1,40}', loc):
        raise ValueError('Неверная локация')
    spec = c.get('spec')
    if spec is not None:       # своя конфигурация: диапазоны и цену проверит svc.custom_offer
        if not isinstance(spec, dict) or not all(isinstance(spec.get(k), int) and not isinstance(spec.get(k), bool) for k in ('cpu', 'ram', 'disk')):
            raise ValueError('Своя конфигурация: нужны vCPU, память и диск числами')
        idx, spec = None, {k: spec[k] for k in ('cpu', 'ram', 'disk')}
    return {'zone': zone, 'idx': idx, 'squads': squads[:20], **({'spec': spec} if spec else {}), **({'loc': loc} if loc else {})}
