"""Очередь задач: покупка в Bobr Cloud → ожидание IP → установка ноды. Каждая задача — одно сообщение,
которое обновляется по мере прохождения этапов. Незавершённые задачи продолжаются после перезапуска бота."""
from __future__ import annotations

import asyncio
import html
import logging
import secrets
import time
from pathlib import Path

from . import engine, upgrade
from .bcloud import Bcloud, BcloudError, BcloudUnavailable
from .store import Store

log = logging.getLogger(__name__)

STAGES = [('buy', 'Покупка в Bobr Cloud'), ('ip', 'Создание сервера'), ('dns', 'DNS в Cloudflare'),
          ('ssh', 'Вход по SSH'), ('install', 'Установка ноды'), ('extras', 'Дополнения на ноде'), ('panel', 'Регистрация в панели'),
          ('check', 'Проверка')]
STAGE_ORDER = [s for s, _ in STAGES]
SERVICE_KINDS = ('node', 'reip', 'upgrade')  # задачи по уже работающей ноде: без покупки и сервера в Bobr Cloud


def buys_again(d: dict) -> bool:
    """Повтор этой задачи купит сервер в Bobr Cloud: сервера ещё нет, и он не свой (LuxHost, TurtleGuard и другие хостеры — свои)."""
    return not d.get('server_id') and not d.get('own') and not d.get('existing') and d.get('kind') not in SERVICE_KINDS


def xhttp_label(x) -> str:
    mode = x.get('mode') if isinstance(x, dict) else None
    return {'direct': 'XHTTP напрямую', 'cdn': 'XHTTP через CDN'}.get(mode, 'XHTTP')


def extras_label(d: dict) -> str:
    port = (d.get('host') or {}).get('port') if d.get('kind') != 'node' else d.get('port')
    parts = (['входы на всех IP'] if d.get('kind') == 'node' and d.get('entries') else []) + (['Psiphon'] if d.get('psiphon') else []) + (['WARP'] if d.get('warp') else []) + ([xhttp_label(d['xhttp'])] if d.get('xhttp') else []) + (['Hysteria2'] if d.get('hy2') else []) + \
        ([f'порт {port}'] if port not in (None, '', 443, '443') else []) + \
        (['уникальные настройки'] if (d.get('host') or {}).get('stealth') or d.get('kind') == 'node' and d.get('stealth') else [])
    return ', '.join(parts)


REIP_IP = {'bcloud': 'Смена IP в Bobr Cloud', 'sync': 'Новый IP из Bobr Cloud', 'manual': 'Новый IP'}


def stages_for(d: dict) -> list[tuple[str, str]]:
    """Этапы задачи с подписями. Дополнения — только если они есть; у задач по готовой ноде — без покупки и установки."""
    if d.get('kind') == 'upgrade':
        xr = '' if not d.get('xray') else 'Xray из образа ноды' if d['xray'] == 'image' else f'Xray {d["xray"]}'
        image = f'Образ ноды {d.get("tag") or "latest"}'
        return [('ssh', 'Вход по SSH'), ('install', (f'{image} и {xr}' if d.get('with_node') else xr) if xr else image), ('check', 'Нода на связи')]
    if d.get('kind') == 'reip':
        return [('ip', REIP_IP.get(d.get('mode'), 'Новый IP')), ('dns', 'DNS в Cloudflare'), ('ssh', 'Вход по SSH на новом IP'),
                ('panel', 'Адрес в панели'), ('check', 'Нода на связи')]
    extra = extras_label(d)
    if d.get('kind') == 'node' and d.get('rollback'):
        return [('panel', 'Исходный профиль в панели'), ('check', 'Нода на связи')]
    if d.get('kind') == 'node':
        out = ([('ssh', 'Вход по SSH'), ('extras', 'Установка: ' + extra)] if extra else []) + \
            [('panel', 'Профиль и хосты в панели')] + ([('check', 'Нода на связи')] if d.get('psiphon') or d.get('warp') or d.get('xhttp') or d.get('hy2') else [])
        return out
    skip = set(d.get('skipped_stages') or []) | (set() if extra else {'extras'})
    names = {'extras': 'Дополнения: ' + extra, **({'ip': 'Сервер из Bobr Cloud'} if d.get('existing') else {})}
    return [(c, names.get(c, lbl)) for c, lbl in STAGES if c not in skip]


# доступность новой ноды из России — по чекерам мониторинга, уже после установки
RU_CHECK = {'wait': ('⏳', 'проверяю на чекерах, обычно 2–5 минут'), 'ok': ('🟢', 'доступна'),
            'bad': ('🔴', 'не проходит проверку'), 'none': ('▫️', 'чекеры не успели проверить')}

STATUS_ICON = {'queued': '🕓', 'buying': '⏳', 'provisioning': '⏳', 'deploying': '⏳', 'done': '✅', 'failed': '❌'}


CREATE_TRIES = 2  # сколько раз бот сам покупает сервер, если Bobr Cloud не смог его создать


class Fail(Exception):
    pass


def created_after(srv: dict, period: str, ts: float) -> bool:
    """Сервер создан не раньше ts: Bobr Cloud не отдаёт дату создания, но срок у нового сервера — срок аренды
    от момента покупки. Нет срока — не знаем, считаем подходящим (сервер ещё создаётся)."""
    from datetime import datetime
    exp = srv.get('expires_at')
    if not exp:
        return True
    try:
        end = datetime.fromisoformat(str(exp).replace('Z', '+00:00')).timestamp()
    except ValueError:
        return True
    days = {'1m': 30, '3m': 90, '6m': 180, '1y': 365}.get(period, 30)
    return end - days * 86400 >= ts


def bcloud_from(store: Store, tg_id: int | str | None = None) -> Bcloud:
    """Клиент Bobr Cloud от имени tg_id (владелец группы); по умолчанию — аккаунт из настроек."""
    return Bcloud(store.get('bcloud_url'), store.get('bcloud_token'), int(tg_id or store.get('bcloud_tg_id') or 0))


def buyer_of(store: Store, prof: dict) -> int:
    """Чей баланс у группы: владелец группы или аккаунт из настроек. Группа приглашённого пользователя —
    только с его баланса, никогда с аккаунта администратора."""
    return int(prof.get('owner_tg_id') or prof.get('created_by') or store.get('bcloud_tg_id') or 0)


def cf_token_of(store: Store, prof: dict) -> str:
    """Токен Cloudflare группы; общий из «Подключений» — только у групп администратора, не у групп пользователей."""
    if prof.get('cf_token'):
        return prof['cf_token']
    return '' if prof.get('created_by') else store.get('cf_token')


def done_text(job: dict, profile_name: str, panel: bool) -> str:
    """Нода установлена: итог вместо списка этапов — они остаются в журнале. panel — пароль root смотрят в панели."""
    d, e = job['data'], html.escape
    place = f'{d.get("flag", "")} {e(d.get("loc_name", ""))}'.strip()
    port = (d.get('host') or {}).get('port') if isinstance(d.get('host'), dict) else None
    lines = [f'🥳 <b>Нода установлена · №{job["id"]}</b>', ' · '.join(x for x in (f'<b>{e(d["domain"])}</b>', place) if x),
             ' · '.join(x for x in (e(profile_name), f'порт {port}' if port else '', f'<code>{e(d["ip"])}</code>' if d.get('ip') else '') if x), e(d.get('spec', '')), '',
             f'🏁 Все этапы пройдены: <b>{len(stages_for(d))}</b>']
    if ru := RU_CHECK.get(d.get('ru_check') or ''):
        lines.append(f'{ru[0]} Из России: {e(d.get("ru_note") or ru[1])}')
    if d.get('password'):
        lines += ['', 'Root-пароль — в карточке задачи в панели.' if panel else f'Root-пароль: <tg-spoiler><code>{e(d["password"])}</code></tg-spoiler>']
    return '\n'.join(x for i, x in enumerate(lines) if x or i == 4 or i > 5)


def job_text(job: dict, profile_name: str = '', last: str = '', panel: bool = False) -> str:
    d = job['data']
    if job['status'] == 'done' and d.get('kind') not in SERVICE_KINDS:
        return done_text(job, profile_name, panel)
    icon = STATUS_ICON.get(job['status'], '•')
    head = f'{icon} <b>{html.escape(d["domain"])}</b>  #{job["id"]}\n{d.get("flag", "")} {html.escape(d.get("loc_name", ""))} · {html.escape(d.get("spec", ""))}'
    if profile_name:
        head += f'\n📂 {html.escape(profile_name)}'
    lines = [head, '']
    cur = job['stage']
    cur_i = STAGE_ORDER.index(cur) if cur in STAGE_ORDER else -1
    for code, label in stages_for(d):
        i = STAGE_ORDER.index(code)
        if job['status'] == 'done' or i < cur_i:
            mark = '✅'
        elif i == cur_i:
            mark = '❌' if job['status'] == 'failed' else '⏳'
        else:
            mark = '▫️'
        extra = ''
        if code == 'ip' and d.get('ip') and (i < cur_i or job['status'] == 'done'):
            extra = f' · <code>{d.get("new_ip") or d["ip"]}</code>'
        lines.append(f'{mark} {label}{extra}')
    ru = RU_CHECK.get(d.get('ru_check') or '')
    if job['status'] == 'done' and ru:
        lines.append(f'{ru[0]} Из России: {html.escape(d.get("ru_note") or ru[1])}')
    if job['status'] == 'failed' and job['error']:
        lines += ['', f'<b>Ошибка:</b> {html.escape(job["error"][:600])}']
        if d.get('ai'):
            from .feedback import ai_text
            lines += ['', ai_text(d['ai'])]
        if d.get('report') and d.get('report_to_admin'):
            lines += ['', f'📨 Отчёт об ошибке #{d["report"]} уже у администратора — писать ему не нужно. '
                          'Если есть подробности, нажмите «Добавить подробности».']
    elif job['status'] in ('provisioning', 'deploying', 'buying') and last:
        lines += ['', f'<i>{html.escape(last[:160])}</i>']
    elif job['status'] == 'done' and d.get('kind') == 'upgrade' and d.get('result'):
        lines += ['', html.escape(d['result'])]
    return '\n'.join(lines)


def near_country(nodes: list[dict], uuid: str) -> tuple[list[dict], str]:
    """Перестановка: нода uuid — после последней ноды своей страны. ([{uuid, viewPosition}] изменившихся, имя соседа).
    Двигаем, только если она в самом конце списка: стоит не там — значит, её уже поставили руками."""
    if not all(isinstance(n.get('viewPosition'), int) for n in nodes):
        return [], ''
    order = sorted(nodes, key=lambda n: n['viewPosition'])
    if len(order) < 3 or order[-1]['uuid'] != uuid:
        return [], ''
    me, rest = order[-1], order[:-1]
    cc = (me.get('countryCode') or '').upper()
    at = max((i for i, n in enumerate(rest) if (n.get('countryCode') or '').upper() == cc), default=-1) if cc and cc != 'XX' else -1
    if at < 0 or at == len(rest) - 1:       # страна новая или нода уже рядом
        return [], ''
    new, pos = rest[:at + 1] + [me] + rest[at + 1:], [n['viewPosition'] for n in order]
    if len(set(pos)) < len(pos):            # одинаковые места — нумеруем заново
        pos = list(range(pos[0], pos[0] + len(pos)))
    return [{'uuid': n['uuid'], 'viewPosition': p} for n, p in zip(new, pos) if n['viewPosition'] != p], rest[at].get('name') or ''


class Runner:
    def __init__(self, store: Store, bot, logdir: str | Path = 'data/logs', *, deploy=engine.deploy,
                 deploy_recipe=engine.deploy_recipe, update_node=engine.update_node, reip=engine.reip,
                 upgrade_node=upgrade.upgrade_node, deploy_xenc=None,
                 bcloud_factory=bcloud_from, poll_every: float = 10, ip_timeout: float = 20 * 60, edit_every: float = 3):
        self.store = store
        self.bot = bot
        # администраторы: их группам доверяем полностью (см. services.guard_bot_key)
        from .services import admin_ids
        self.admins = admin_ids()
        self.logdir = Path(logdir)
        self.logdir.mkdir(parents=True, exist_ok=True)
        self.deploy = deploy
        self.deploy_recipe = deploy_recipe
        if deploy_xenc is None:
            from . import xenc
            deploy_xenc = xenc.deploy
        self.deploy_xenc = deploy_xenc  # нода «только XHTTP + VLESS Encryption» без установщика Nuvrion
        from . import xenc as _xenc
        self.deploy_hy2 = _xenc.deploy_hy2  # нода «только Hysteria2 + Salamander»
        self.resume_apt = engine.resume_apt
        self.update_node = update_node
        self.upgrade_node = upgrade_node
        self.reip = reip
        self.reip_timeout = 15 * 60
        self.keydir = self.logdir.parent / 'ssh'
        self.bcloud_factory = bcloud_factory
        self.poll_every = poll_every
        self.ip_timeout = ip_timeout
        self.rebuy_wait = min(5.0, poll_every)
        self.feedback = None  # отзывы и ошибки: отчёт при падении задачи, опрос после установки (задаётся в main)
        self.cut_check = None  # async ({ip, вход}) -> {'state': 'frozen'…} | None: не застревают ли данные из России (мониторинг)
        self.ip_check = None  # async (ip) -> {'blocked': bool} | None: открывается ли IP из России (мониторинг, задаётся в main)
        self.after_deploy = None  # (jid) -> None: мониторинг проверяет новую ноду из России  # Bobr Cloud возвращает деньги за несозданный сервер сразу
        self.edit_every = edit_every
        self.tasks: dict[int, asyncio.Task] = {}
        self.last: dict[int, str] = {}
        self._edited: dict[int, float] = {}
        self._pending: set[int] = set()
        self._sem: asyncio.Semaphore | None = None
        self._sem_n = 0

    def sem(self) -> asyncio.Semaphore:
        n = max(1, int(self.store.get('parallel', '3') or 3))
        if self._sem is None or n != self._sem_n:
            self._sem, self._sem_n = asyncio.Semaphore(n), n
        return self._sem

    def bot_key(self) -> tuple[str, str]:
        from . import sshkey
        return sshkey.ensure(self.keydir)

    def known_hosts(self) -> str:
        self.keydir.mkdir(parents=True, exist_ok=True)
        return str(self.keydir / 'known_hosts')

    def pubkeys(self, prof: dict | None = None) -> str:
        """Ключи для authorized_keys новой ноды: ваш (из настроек) и ключ бота. На серверы групп приглашённых
        пользователей ваш личный ключ не кладём — только ключ бота (он нужен для починки и дополнений)."""
        mine = '' if (prof or {}).get('created_by') else self.store.get('ssh_pubkey')
        return '\n'.join(x for x in (mine, self.bot_key()[1]) if x and x != '-')

    def log_path(self, jid: int) -> Path:
        return self.logdir / f'job-{jid}.log'

    # ── запуск ──
    def start(self, jid: int) -> None:
        t = self.tasks.get(jid)
        if t and not t.done():
            return
        self.tasks[jid] = asyncio.create_task(self._run(jid))

    def can_stop(self, job: dict) -> bool:
        """Остановить можно установку новой ноды, пока бот работает на сервере. Покупку, смену IP и обновление живой
        ноды — нет: оборвать их посередине хуже, чем дождаться."""
        return job['status'] == 'deploying' and job['data'].get('kind') not in SERVICE_KINDS

    async def stop(self, jid: int, wait: float = 20) -> bool:
        """Прервать установку. True — уже остановлена; False — закончит текущий шаг и остановится."""
        await asyncio.to_thread(engine.stop_job, str(self.log_path(jid)))
        self.last[jid] = 'останавливаю'
        t = self.tasks.get(jid)
        if t and not t.done():
            await asyncio.wait([t], timeout=wait)
        elif self.store.job(jid)['status'] in ('queued', 'deploying'):
            self.store.update_job(jid, status='failed', error='остановлено вами')
        return self.store.job(jid)['status'] == 'failed'

    # ── серверы, удалённые в bcloud ──
    async def sync_bcloud(self) -> list[int]:
        """Готовые ноды, чей сервер удалён в Bobr Cloud (вручную или по окончании срока): нода и хосты — из панели,
        A-запись — из Cloudflare, сервер — из списка бота. Профиль остаётся. Возвращает id таких задач."""
        done = []
        for j in self.store.jobs(5000):
            d = j['data']
            if j['status'] != 'done' or d.get('kind') in SERVICE_KINDS or not d.get('server_id') or d.get('removed'):
                continue
            prof = self.store.profile(j['profile_id'])
            if not prof:
                continue
            try:
                bc = self.bcloud_factory(self.store, d.get('buyer') or buyer_of(self.store, prof))
                bc.RETRY_FOR = 0  # фоновая сверка: bcloud недоступен — просто проверим в следующий раз
                srv = await bc.server(int(d['server_id']))
            except BcloudError as e:  # 404 — сервер передан другому клиенту или bcloud недоступен: ничего не удаляем
                log.info('sync bcloud job %s: %s', j['id'], e)
                continue
            if srv.get('status') != 'deleted':
                continue
            lines: list[str] = []
            pconf = {**prof, 'cf_token': cf_token_of(self.store, prof)}
            try:
                from .services import bridge_entries
                res = await asyncio.to_thread(engine.remove_node, pconf, d.get('ip', ''), d.get('domain', ''), lines.append,
                                              d.get('node_uuid') or '', bridge_entries(self.store, prof['id']),
                                              d.get('entry_ips') or self.store.entry_ips(prof['id'], d.get('node_uuid') or ''))
            except engine.StepError as e:
                log.warning('remove node job %s: %s', j['id'], e)
                continue  # панель недоступна — попробуем в следующий раз
            with open(self.log_path(j['id']), 'a', encoding='utf-8') as lf:
                lf.write(f'\n\n===== {time.strftime("%Y-%m-%d %H:%M:%S")} сервер удалён в Bobr Cloud\n' +
                         ''.join(f'### {x}\n' for x in lines))
            self.store.patch_job_data(j['id'], removed=True, removed_at=int(time.time()))
            self.store.update_job(j['id'], hidden=1)
            done.append(j['id'])
            from .notify import Notifier
            await Notifier(self.store, self.bot).emit('task.removed', (
                f'🗑 <b>Сервер {html.escape(d.get("domain") or d.get("name", ""))} удалён в Bobr Cloud</b>\n\n'
                f'Из панели «{html.escape(prof.get("name", ""))}» убраны нода и хосты: {res["nodes"]} / {res["hosts"]}'
                + (', A-запись в Cloudflare удалена' if res['dns'] else '') + '. Профиль не тронут.'), prof, to=[j['chat_id']])
        return done

    async def sync_loop(self, every: float = 300) -> None:
        while True:
            await asyncio.sleep(every)
            try:
                await self.sync_bcloud()
            except Exception:  # noqa: BLE001 — сверка не должна ронять бота
                log.exception('sync bcloud')

    async def resume_all(self) -> int:
        jobs = self.store.active_jobs()
        for j in jobs:
            self.start(j['id'])
        return len(jobs)

    async def wait_all(self) -> None:
        while any(not t.done() for t in self.tasks.values()):
            await asyncio.gather(*[t for t in self.tasks.values() if not t.done()], return_exceptions=True)

    # ── сообщение задачи ──
    def link(self, path: str) -> str | None:
        """Экран приложения для кнопки (app_link задаёт автопилот); адреса у панели нет — None."""
        return self.app_link(path) if callable(getattr(self, 'app_link', None)) else None

    async def render(self, jid: int, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._edited.get(jid, 0) < self.edit_every:
            if jid not in self._pending:
                self._pending.add(jid)
                asyncio.get_running_loop().call_later(self.edit_every, lambda: asyncio.ensure_future(self._flush(jid)))
            return
        self._edited[jid] = now
        job = self.store.job(jid)
        if not job or not job['chat_id']:  # без чата — тихая задача (автообновление ночью): итог придёт сводкой
            return
        prof = self.store.profile(job['profile_id']) or {}
        text = job_text(job, prof.get('name', ''), self.last.get(jid, ''), bool(self.link('overview')))
        from .handlers import job_kb  # отложенный импорт: handlers импортирует runner
        try:
            if job['msg_id']:
                await self.bot.edit_message_text(text, chat_id=job['chat_id'], message_id=job['msg_id'],
                                                 reply_markup=job_kb(job, self.link), parse_mode='HTML')
            else:
                m = await self.bot.send_message(job['chat_id'], text, reply_markup=job_kb(job, self.link), parse_mode='HTML')
                self.store.update_job(jid, msg_id=m.message_id)
        except Exception as e:  # сообщение не изменилось / удалено — не мешает работе
            if 'not modified' not in str(e):
                log.warning('render job %s: %s', jid, e)

    async def _flush(self, jid: int) -> None:
        self._pending.discard(jid)
        await self.render(jid, force=True)

    # ── этапы ──
    async def _set(self, jid: int, **fields) -> None:
        self.store.update_job(jid, **fields)
        if fields.get('status') in ('done', 'failed'):  # задача поменяла панель — кэш группы устарел
            from .pcache import CACHE
            j = self.store.job(jid)
            if j and j.get('profile_id'):
                CACHE.drop(j['profile_id'])
                if prof := self.store.profile(j['profile_id']):
                    CACHE.warm(prof, force=True)
            if self.feedback is not None:
                try:
                    if fields['status'] == 'failed':
                        await self.feedback.job_failed(jid)  # отчёт — до перерисовки: в сообщении будет «отчёт отправлен»
                    else:
                        self.feedback.job_done(jid)
                except Exception:  # noqa: BLE001 — отчёт не должен ломать задачу
                    log.exception('feedback %s', jid)
        await self.render(jid, force='status' in fields)

    def ssh_of(self, pid: int, node_uuid: str) -> dict:
        """Как заходить на ноду панели: сохранённый доступ → пароль из задачи бота, купившей её → пусто."""
        import json as _json
        try:
            saved = _json.loads(self.store.get(f'node_ssh:{pid}:{node_uuid}') or '{}')
        except ValueError:
            saved = {}
        return saved

    def _node_ssh(self, d: dict, prof: dict) -> dict:
        """Поля входа для задачи по ноде: сохранённый доступ, иначе — из задачи (пароль root из покупки)."""
        from . import services, sshaccess
        ssh = self.ssh_of(prof['id'], d['node_uuid']) or d.get('ssh') or {}
        ssh = services.guard_bot_key(self.store, prof, ssh, d.get('ip') or '', self.admins)
        return {**sshaccess.to_node(ssh, self.bot_key()[0]), 'known_hosts': self.known_hosts()}

    async def _run_reip(self, jid: int, d: dict, prof: dict) -> None:
        """Новый IP ноды: сменить в Bobr Cloud (или взять уже сменённый), затем DNS, SSH и адрес в панели."""
        loop = asyncio.get_running_loop()
        await self._set(jid, status='deploying', stage='ip', error='')
        if not d.get('new_ip'):
            bc = self.bcloud_factory(self.store, d.get('buyer') or buyer_of(self.store, prof))
            if d['mode'] == 'bcloud' and not d.get('change_sent'):
                try:  # цена смены — для «Расходов»; не узнали — смена всё равно идёт
                    price = (await bc.server(d['server_id'])).get('change_ip_price_kop')
                except BcloudError:
                    price = None
                # отмечаем до запроса: повтор задачи не должен списать деньги второй раз
                d = self.store.patch_job_data(jid, change_sent=True)
                try:
                    r = await bc.change_ip(d['server_id'])
                except BcloudUnavailable as e:
                    if not e.sent:
                        self.store.patch_job_data(jid, change_sent=False)
                        raise
                    # ответ потерялся, а IP мог смениться: деньги могли списаться — ждём новый IP, второй раз не просим
                    d = self.store.patch_job_data(jid, change_unsure=True)
                    r = {'message': 'Bobr Cloud не ответил вовремя — проверяю, сменился ли IP'}
                except BcloudError:
                    self.store.patch_job_data(jid, change_sent=False)
                    raise
                if price is not None:
                    d = self.store.patch_job_data(jid, charged_kop=int(price))
                self.last[jid] = r.get('message') or 'Bobr Cloud меняет IP'
            end = time.monotonic() + self.reip_timeout
            while True:
                srv = await bc.server(d['server_id'], sync=True)
                if srv.get('ip') and srv['ip'] != d['old_ip']:
                    d = self.store.patch_job_data(jid, new_ip=srv['ip'])
                    break
                if d['mode'] == 'sync':
                    raise Fail(f'в Bobr Cloud у сервера прежний IP {d["old_ip"]} — сначала смените его в Bobr Cloud или выберите «Сменить IP через Bobr Cloud»')
                if time.monotonic() > end:
                    if d.get('change_unsure'):  # столько ждали, а IP прежний: запрос не дошёл — повтор попросит смену заново
                        self.store.patch_job_data(jid, change_sent=False, change_unsure=False)
                    raise Fail('Bobr Cloud так и не сообщил новый IP — проверьте сервер в Bobr Cloud и нажмите «Повторить»')
                self.last[jid] = 'ждём новый IP от Bobr Cloud'
                await self.render(jid)
                await asyncio.sleep(self.poll_every * 3)
        self.last[jid] = f'новый IP: {d["new_ip"]}'
        res = await self._ip_blocked(jid, d['new_ip'], prof)
        if res:
            # повтор задачи — новая смена IP: этот адрес уже заблокирован, ставить на него ноду незачем
            self.store.patch_job_data(jid, new_ip='', change_sent=False)
            raise Fail(f'новый IP {d["new_ip"]} уже заблокирован в России (проверили {res["checkers"]} чекера) — '
                       'нажмите «Повторить», чтобы сменить IP ещё раз, или выберите другую починку')
        node = {'node_uuid': d['node_uuid'], 'name': d.get('name', ''), 'old_ip': d['old_ip'], 'new_ip': d['new_ip'],
                'domains': d.get('domains') or [], **self._node_ssh(d, prof)}
        pconf = {**prof, 'cf_token': cf_token_of(self.store, prof)}
        async with self.sem():
            def on_log(text: str) -> None:
                self.last[jid] = text
                lf.write(f'\n### {time.strftime("%H:%M:%S")} {text}\n')
                lf.flush()
                loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self.render(jid)))

            def on_stage(name: str) -> None:
                self.store.update_job(jid, stage=name)
                loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self.render(jid)))

            with open(self.log_path(jid), 'a', encoding='utf-8') as lf:
                lf.write(f'\n\n===== {time.strftime("%Y-%m-%d %H:%M:%S")} смена IP #{jid}: {d.get("name")} {d["old_ip"]} → {d["new_ip"]}\n')
                await asyncio.to_thread(self.reip, node, pconf, lf, on_log, on_stage)
        if d.get('deploy_job'):  # задача покупки помнит IP сервера — для SSH и поиска ноды дальше
            self.store.patch_job_data(int(d['deploy_job']), ip=d['new_ip'])
        then = self.store.job(int(d['then_job'])) if d.get('then_job') else None
        if then and then['status'] == 'failed':  # задача упала на входе по старому IP — повторяем её на новом
            self.store.patch_job_data(then['id'], ip=d['new_ip'])
            self.store.update_job(then['id'], status='queued', error='')
            self.start(then['id'])

    @staticmethod
    def find_node(prof: dict, node: dict) -> str:
        """UUID ноды в панели по её домену или IP; '' — не нашли."""
        try:
            nodes = engine.Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers')).call('GET', '/api/nodes')
        except Exception as e:  # noqa: BLE001 — нода уже работает, без UUID не будет только удобств
            log.warning('find node %s: %s', node.get('domain'), e)
            return ''
        return next((n['uuid'] for a in (node.get('domain'), node.get('ip')) if a for n in nodes if n.get('address') == a), '')

    def finish_old(self, prof: dict, nodes: list[dict]) -> int:
        """Ноды, у которых установка не записала свою ноду панели: дописать, привязать хосты, указать провайдера. Сколько доделали."""
        at, done = {n['address']: n for n in nodes if n.get('address')}, 0
        for j in self.store.done_jobs(prof['id']):
            d = j['data']
            if d.get('node_uuid') or d.get('removed') or d.get('kind') in SERVICE_KINDS:
                continue
            n = at.get(d.get('domain')) or at.get(d.get('ip'))
            if not n:
                continue
            self.store.note_job(j['id'], node_uuid=n['uuid'])
            node = {'panel_uuid': n['uuid'], 'domain': d.get('domain') or '', 'ip': d.get('ip') or ''}
            self.bind_hosts(prof, node, lambda t: None)
            if 'providerUuid' in n and not n['providerUuid']:
                self.set_provider(prof, node, d, lambda t: None)
            done += 1
        return done

    @staticmethod
    def bind_hosts(prof: dict, node: dict, say) -> None:
        """Отметить в панели, какой ноде принадлежат её хосты. Для удобства: не вышло — установка всё равно удалась."""
        try:
            panel = engine.Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers'))
            n = panel.bind_hosts(node['panel_uuid'], {node.get('domain') or ''}, {node.get('ip') or '', *(node.get('entry_ips') or [])})
            if n:
                say(f'панель: хосты привязаны к ноде — {n}')
        except Exception as e:  # noqa: BLE001
            log.warning('bind hosts %s: %s', node.get('domain'), e)
            say('⚠️ хосты к ноде в панели привязать не вышло — на работу это не влияет')

    @staticmethod
    def place_node(prof: dict, node: dict, say) -> None:
        """Новая нода в списке панели — сразу после нод своей страны. Для удобства: не вышло — установка всё равно удалась."""
        try:
            panel = engine.Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers'))
            nodes = panel.call('GET', '/api/nodes')
            moves, after = near_country(nodes, node['panel_uuid'])
            if moves:
                panel.call('POST', '/api/nodes/actions/reorder', {'nodes': moves})
                say(f'панель: нода поставлена в списке рядом с «{after}»')
        except Exception as e:  # noqa: BLE001
            log.warning('place node %s: %s', node.get('domain'), e)
            say('⚠️ поставить ноду в списке панели рядом с нодами её страны не вышло — на работу это не влияет')

    @staticmethod
    def place_own(prof: dict, node: dict, place: dict, say) -> None:
        """Хосты новой ноды — на выбранное место. Не вышло — установка всё равно удалась."""
        try:
            panel = engine.Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers'))
            pnode = next(n for n in panel.call('GET', '/api/nodes') if n['uuid'] == node['panel_uuid'])
            mine = [h['uuid'] for h in panel.node_hosts(pnode, {node.get('domain') or ''} - {''}, {node.get('ip') or ''} - {''})]
            panel.place_hosts(mine, place, say)
        except Exception as e:  # noqa: BLE001
            log.warning('place hosts %s: %s', node.get('domain'), e)
            say('⚠️ хосты на выбранное место переставить не вышло — они в конце списка')

    def join_country(self, prof: dict, node: dict, d: dict, say) -> None:
        """Нода встала в балансировщик страны — собрать туда же те, что стояли раньше. Не вышло — установка всё равно удалась."""
        from . import joinbal, services, spare
        host = d.get('host') if isinstance(d.get('host'), dict) else {}
        bal = host.get('balancer') or {}
        if host.get('mode') != 'balancer' or not bal.get('tag') or bal.get('join') is False or d.get('ip_blocked'):
            return
        try:
            panel = engine.Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers'))
            bots = {**services.bot_jobs_by_ip(self.store, prof['id']), **{a: {'domain': d.get('domain'), 'ip': d.get('ip')} for a in (d.get('domain'), d.get('ip')) if a}}
            with engine.PANEL_LOCK:
                todo, hosts = joinbal.look(panel, bots, only=bal['tag'], new=node['panel_uuid'], near=not d.get('place'), skip=set(spare.load(self.store, prof['id'])['nodes']))
                joinbal.apply(panel, todo, hosts, say)
        except Exception as e:  # noqa: BLE001
            log.warning('join country %s: %s', node.get('domain'), e)
            say('⚠️ собрать ноды страны в балансировщик не вышло — новая нода работает, остальные остались отдельными хостами')

    def set_provider(self, prof: dict, node: dict, d: dict, say) -> None:
        """Провайдер в карточке ноды панели. Для удобства: не вышло — установка всё равно удалась."""
        from . import provider, services
        try:
            panel = engine.Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers'))
            nodes = panel.call('GET', '/api/nodes')
            me = next((n for n in nodes if n['uuid'] == node['panel_uuid']), None)
            if not me or 'providerUuid' not in me or me['providerUuid']:
                return
            bots = {**services.bot_jobs_by_ip(self.store, prof['id']), me['address']: {**d, 'ip': node.get('ip') or d.get('ip')}}
            src = provider.sources(self.store, prof['id'], [n for n in nodes if n is me or n.get('providerUuid')], bots)
            todo = provider.plan(nodes, src, provider.providers(panel))
            provider.apply(panel, {k: v for k, v in todo.items() if k == me['uuid']}, say)
        except Exception as e:  # noqa: BLE001
            log.warning('provider %s: %s', node.get('domain'), e)
            say('⚠️ провайдера ноды в панели указать не вышло — на работу это не влияет')

    async def _ip_blocked(self, jid: int, ip: str, prof: dict) -> dict | None:
        """Проверка нового IP из России: результат, если IP заблокирован; None — открыт, проверять нечем или выключено."""
        from .monitor import settings_of
        if self.ip_check is None or settings_of(prof)['mon_precheck'] == 'off':
            return None
        self.last[jid] = f'проверяю из России, не заблокирован ли {ip}'
        await self.render(jid)
        try:
            res = await self.ip_check(ip)
        except Exception:  # noqa: BLE001 — проверка вспомогательная, установку не роняет
            log.exception('ip_check %s', ip)
            return None
        if res and res.get('bad') and res.get('good'):
            self._pre_note(jid, f'IP {ip} открывается не у всех: не открылся у {", ".join(res["bad"])}.')
        return res if res and res.get('blocked') else None

    # сверх переделки в мост: своя приманка, прыжки портов, проброс моста и nginx целиком — установщик Nuvrion
    # не ставится поверх «чужого» nginx (сайт-приманка ставил его на сервер)
    WIPE_EXTRA = ('systemctl disable --now bobr-masq bnodes-hy2-hop bobr-relay nginx >/dev/null 2>&1; '
                  'rm -f /etc/systemd/system/bobr-masq.service /etc/systemd/system/bnodes-hy2-hop.service '
                  '/etc/systemd/system/bobr-relay.service; rm -rf /etc/bobr-masq /run/bobr-masq /var/www/decoy; '
                  'DEBIAN_FRONTEND=noninteractive apt-get purge -y -q "nginx*" "libnginx-mod-*" >/dev/null 2>&1; '
                  'rm -rf /etc/nginx; systemctl daemon-reload; '
                  'command -v nginx >/dev/null 2>&1 && echo WIPE_NGINX_LEFT; ')

    LUX_CLEAN = ('{ [ -e /root/.bnodes-old ] || ls -d /opt/remnanode* >/dev/null 2>&1; } && echo BN_OLD || echo BN_CLEAN')

    async def _lux_reinstall(self, jid: int, d: dict, rb: dict, say) -> dict:
        """Чистая система через хостера. Запрос — один раз; потом ждём, пока сервер пустит с паролем от хостера и
        на нём не будет следов прежней ноды: статуса «переустановка закончена» в API нет."""
        from . import hosters, luxhost as lx, sshaccess
        c, sid = hosters.client(self.store, d.get('lux_by') or '', rb['lux'])
        kh = self.known_hosts()
        remote = lambda acc: engine.Remote({'ip': d['ip'], **sshaccess.to_node(acc, self.bot_key()[0]), 'known_hosts': kh}, None)  # noqa: E731
        if not rb.get('reinstall_at'):
            try:  # метка старой системы; входа может и не быть — тогда смотрим только на файлы ноды
                await asyncio.to_thread(remote(d.get('ssh') or {}).run, 'touch /root/.bnodes-old', 25)
            except Exception:  # noqa: BLE001
                pass
            await say(f'переустанавливаю систему через {c.NAME}, обычно 3–15 минут')
            rb = {**rb, 'reinstall_at': int(time.time())}
            d = self.store.patch_job_data(jid, rebuild=rb)
            try:
                await c.reinstall(sid)
            except lx.LuxError as e:
                if not e.sent:
                    d = self.store.patch_job_data(jid, rebuild={k: v for k, v in rb.items() if k != 'reinstall_at'})
                    raise Fail(str(e)) from None
                await say(f'{c.NAME} долго отвечает — переустановка, скорее всего, уже идёт, жду её')
        else:
            await say(f'переустановка системы уже запущена — жду, пока {c.NAME} её закончит')
        end, last = rb['reinstall_at'] + 40 * 60, ''
        while True:
            await asyncio.sleep(self.poll_every)
            try:
                s = await c.server(sid)
                acc = lx.access(s)
                kind = lx.view(s)['state']
                if str(s.get('status') or '').lower() in ('failed', 'error', 'deleted'):
                    raise Fail(f'переустановка системы в {c.NAME} не удалась (статус {s["status"]})')
                if kind == 'on':
                    ssh = {'user': acc['user'], 'port': acc['port'], 'password': acc['password'], 'key': ''}
                    if acc['ip'] != d['ip']:
                        d = self.store.patch_job_data(jid, ip=acc['ip'])
                    engine.forget_host(kh, d['ip'], acc['port'])  # у новой системы новый ключ SSH
                    _, out = await asyncio.to_thread(remote(ssh).run, self.LUX_CLEAN, 30)
                    if 'BN_CLEAN' in out:
                        d = self.store.patch_job_data(jid, ssh=ssh)
                        break
                    last = 'на сервере ещё прежняя система'
                else:
                    last = 'сервер ' + lx.view(s)['state_text']
            except (lx.LuxError, engine.StepError) as e:
                last = str(e)
            if time.time() > end:
                self.store.patch_job_data(jid, rebuild={k: v for k, v in rb.items() if k != 'reinstall_at'})
                raise Fail(f'система переустанавливается дольше 40 минут ({last}) — проверьте сервер в кабинете {c.NAME}, потом нажмите «Переустановить систему»')
        await say('система переустановлена, жду SSH')
        await asyncio.to_thread(engine.wait_ssh, remote(d['ssh']), lambda t: None)
        return d

    async def _rebuild(self, jid: int, d: dict, prof: dict, bc) -> dict:
        """Нода заново на том же сервере: убрать с сервера прежнюю (как при переделке в мост — каталог ноды
        уезжает в /opt/remnanode.bridge-<время>); не вышло — переустановить систему через Bobr Cloud.
        Потом прежняя нода уходит из панели — её место займёт новая с доменом."""
        from . import leftovers, relay as rl
        from .services import bridge_entries
        rb = d['rebuild']
        sid = d.get('server_id')

        async def say(text: str) -> None:
            self.last[jid] = text
            with open(self.log_path(jid), 'a', encoding='utf-8') as lf:
                lf.write(f'\n### {time.strftime("%H:%M:%S")} {text}\n')
            await self.render(jid)

        if rb.get('fresh') and not rb.get('wiped'):  # свой сервер: систему переустановили у хостера — он чистый
            engine.forget_host(self.known_hosts(), d['ip'])  # у новой системы новый ключ SSH
            await say('система переустановлена у хостера — ставлю ноду на чистый сервер')
            d = self.store.patch_job_data(jid, rebuild={**rb, 'wiped': True})
            rb = d['rebuild']
        if not rb.get('wiped'):
            why = ''
            if not rb.get('reinstall'):  # пользователь мог сразу попросить чистую систему
                if rb.get('left'):   # ноду раньше убрали из панели; систему могли с тех пор переустановить — ключ SSH другой
                    engine.forget_host(self.known_hosts(), d['ip'], int((d.get('ssh') or {}).get('port') or 22))
                    await say('проверяю, не осталось ли на сервере прежней ноды')
                else:
                    await say('убираю прежнюю ноду с сервера')
                if d.get('own'):  # свой сервер: доступ, который указали в мастере
                    from . import services, sshaccess
                    acc = services.guard_bot_key(self.store, prof, d.get('ssh') or {}, d['ip'], self.admins)
                    login = sshaccess.to_node(acc, self.bot_key()[0])
                else:
                    login = {'ssh_user': 'root', 'ssh_password': d['password']}
                r = engine.Remote({'ip': d['ip'], **login, 'known_hosts': self.known_hosts()}, None)
                cmd = rl.convert_cmd('').replace('set +e; ', 'set +e; ' + self.WIPE_EXTRA + leftovers.SWEEP + 'bn_sweep; ', 1)
                if rb.get('left'):   # самой ноды нет — чужое на сервере не трогаем, остатки установщика уберёт установка
                    cmd = 'if [ ! -d /opt/remnanode ] && ! docker inspect remnanode >/dev/null 2>&1; then echo CONVERT_OK; exit 0; fi; ' + cmd
                try:
                    _, out = await asyncio.to_thread(r.run, cmd, 300)
                    out = engine.strip_ansi(out)
                    why = ('nginx не удалился' if 'WIPE_NGINX_LEFT' in out else '' if 'CONVERT_OK' in out
                           else 'порт 443 так и не освободился' if 'CONVERT_BUSY' in out else out.strip()[-160:] or 'нет ответа')
                except engine.StepError as e:
                    why = f'SSH: {e}'
            if rb.get('lux') and rb.get('reinstall'):
                d = await self._lux_reinstall(jid, d, rb, say)
                rb = d['rebuild']
            elif rb.get('reinstall') or why:
                if bc is None or not sid:
                    if why.startswith('SSH'):
                        raise Fail(f'не удалось войти на сервер по SSH ({why}) — укажите новый доступ ниже, бот повторит сам')
                    if rb.get('lux'):
                        raise Fail(f'прежнюю ноду с сервера убрать не вышло ({why}). Нажмите «Переустановить систему» — '
                                   'бот сделает это через хостера и поставит ноду на чистый сервер')
                    # свой сервер: переустановить систему может только хостер — дальше бот ставит на чистую
                    self.store.patch_job_data(jid, rebuild={**rb, 'fresh': True})
                    raise Fail(f'прежнюю ноду с сервера убрать не вышло ({why}). Переустановите систему у хостера '
                               '(Ubuntu 24.04 или Debian 12) и нажмите «Повторить» — бот поставит ноду на чистый сервер; '
                               'если хостер выдал новый пароль, укажите его ниже')
                await say((f'прежнюю ноду убрать не вышло ({why}) — ' if why else '') + 'переустанавливаю систему через Bobr Cloud, обычно 3–10 минут')
                old_pw = rb.get('old_pw', d.get('password') or '')
                if not rb.get('reinstall_at'):  # запрос — один раз: после перезапуска бота только ждём
                    rb = {**rb, 'reinstall_at': int(time.time()), 'old_pw': old_pw}
                    d = self.store.patch_job_data(jid, rebuild=rb)
                    try:
                        await bc.reinstall(int(sid), d.get('os') or '')
                    except BcloudUnavailable:  # Astra отвечает на переустановку до пары минут — она, скорее всего, уже идёт
                        await say('Bobr Cloud долго отвечает — переустановка, скорее всего, уже идёт, жду её')
                    except BcloudError:
                        d = self.store.patch_job_data(jid, rebuild={k: v for k, v in rb.items() if k not in ('reinstall_at', 'old_pw')})
                        raise
                else:
                    await say('переустановка системы уже запущена — жду, пока Bobr Cloud её закончит')
                started = time.monotonic() - max(0, time.time() - rb['reinstall_at'])
                end = started + 30 * 60
                await asyncio.sleep(self.poll_every)
                while True:
                    try:
                        srv = await bc.server(int(sid), sync=True)
                    except BcloudError:  # в том числе «недоступен»: Bobr Cloud перезапускается — ждём дальше
                        srv = {}
                    pw = srv.get('root_password') or ''
                    ready = srv.get('status') == 'active' and srv.get('ip') and pw and not srv.get('reinstalling')
                    if ready and (pw != old_pw or time.monotonic() - started > 600):
                        break
                    if srv.get('status') in ('deleted', 'failed', 'error'):
                        raise Fail(f'переустановка системы в Bobr Cloud не удалась (статус {srv["status"]})')
                    if time.monotonic() > end:
                        raise Fail('система переустанавливается дольше 30 минут — проверьте сервер в Bobr Cloud и нажмите «Повторить»')
                    await asyncio.sleep(self.poll_every)
                engine.forget_host(self.known_hosts(), srv['ip'])
                d = self.store.patch_job_data(jid, ip=srv['ip'], password=pw)
                await say('система переустановлена, жду SSH')
                r = engine.Remote({'ip': d['ip'], 'ssh_user': 'root', 'ssh_password': pw, 'known_hosts': self.known_hosts()}, None)
                await asyncio.to_thread(engine.wait_ssh, r, lambda t: None)
            else:
                await say('прежняя нода с сервера убрана (её файлы — в /opt/remnanode.bridge-<время>)')
            d = self.store.patch_job_data(jid, rebuild={**{k: v for k, v in rb.items() if k not in ('reinstall_at', 'old_pw')},
                                                        'wiped': True, 'reinstall': False})
        rb = d['rebuild']
        if not rb.get('uuid'):  # обычная установка, которой просто переустановили систему: прежней ноды в панели нет
            return self.store.patch_job_data(jid, rebuild={**rb, 'done': True})
        pconf = {**prof, 'cf_token': cf_token_of(self.store, prof)}
        try:
            lines: list[str] = []
            new = d.get('domain') or ''
            res = await asyncio.to_thread(engine.remove_node, pconf, rb.get('ip') or '', '', lines.append, rb['uuid'],
                                          bridge_entries(self.store, prof['id']), self.store.entry_ips(prof['id'], rb['uuid']),
                                          (new, engine.CDN_PREFIX + new) if new else (), (d.get('ip') or '',))
            with open(self.log_path(jid), 'a', encoding='utf-8') as lf:
                lf.write(''.join(f'### {x}\n' for x in lines))
            await say('прежняя нода и её хосты убраны из панели' + (', старые домены — из Cloudflare' if res.get('dns') else '')
                      + ' — на её место встанет новая')
        except engine.StepError as e:
            await say(f'прежнюю ноду из панели убрать не вышло ({e}) — уберите её вручную после установки')
        for k in ('node_ssh', 'node_srv', 'decoy', 'decoyinfo'):
            self.store.set(f'{k}:{prof["id"]}:{rb["uuid"]}', '')
        return self.store.patch_job_data(jid, rebuild={**rb, 'done': True})

    def _login(self, d: dict, prof: dict) -> dict:
        """Вход на сервер задачи: купленный — root с паролем, свой — как указал человек."""
        if not d.get('own'):
            return {'ssh_user': 'root', 'ssh_password': d.get('password') or ''}
        from . import services, sshaccess
        return sshaccess.to_node(services.guard_bot_key(self.store, prof, d.get('ssh') or {}, d['ip'], self.admins), self.bot_key()[0])

    async def _frozen(self, jid: int, d: dict, prof: dict) -> None:
        """Порт открывается, но данные из России застревают после 16 КБ — ставить ноду незачем. Сменой IP у того же хостера
        это обычно не лечится, поэтому сами ничего не покупаем и не меняем."""
        from .monitor import settings_of
        if self.cut_check is None or settings_of(prof)['mon_precheck'] == 'off' or d.get('installer') == 'xenc':
            return
        self.last[jid] = f'проверяю, доходят ли данные с {d["ip"]} до России целиком'
        await self.render(jid)
        try:
            res = await self.cut_check({'ip': d['ip'], **self._login(d, prof), 'known_hosts': self.known_hosts()})
        except Exception:  # noqa: BLE001 — проверка вспомогательная, установку не роняет
            log.exception('cut_check %s', d['ip'])
            return
        if res and res['state'] == 'frozen':
            if not d.get('own'):
                self.store.patch_job_data(jid, ip=None)
            raise Fail(f'Сервер {d["ip"]} открывается, но из России доходят только первые {res["kb"]} КБ, дальше данные пропадают. Это режут сеть хостера: '
                       'маскировка и смена протокола не помогут, VPN будет «подключён», а сайты не загрузятся. Возьмите сервер у другого хостера или в другой локации. '
                       'Поставить всё равно — выключите в мониторинге группы проверку нового IP и нажмите «Повторить»')
        if res and res['state'] == 'part':  # у части операторов не заработает — ставим, но не молчим
            from . import cut16
            self._pre_note(jid, cut16.words(res))

    def _pre_note(self, jid: int, text: str) -> None:
        """Что показала проверка из России перед установкой — остаётся в карточке задачи и в журнале."""
        d = (self.store.job(jid) or {}).get('data') or {}
        old = d.get('pre_note') or ''
        if text not in old:
            self.store.patch_job_data(jid, pre_note=f'{old} {text}'.strip())
            with open(self.log_path(jid), 'a', encoding='utf-8') as lf:
                lf.write(f'\n### проверка из России: {text}\n')

    async def _precheck(self, jid: int, d: dict, prof: dict, bc) -> dict:
        """Новый сервер: IP не заблокирован ли уже в России. По настройке группы — остановиться или один раз сменить IP."""
        from .monitor import settings_of
        if d.get('ip_checked') == d['ip']:
            return d
        res = await self._ip_blocked(jid, d['ip'], prof)
        if not res:
            await self._frozen(jid, d, prof)
            return self.store.patch_job_data(jid, ip_checked=d['ip'])
        if d.get('installer') == 'xenc':  # у этой ноды есть хост через Cloudflare CDN: ему блок IP не мешает
            self.last[jid] = (f'⚠️ IP {d["ip"]} уже заблокирован в России — прямой хост там работать не будет, '
                              'а через Cloudflare CDN — будет. Ставлю')
            await self.render(jid)
            return self.store.patch_job_data(jid, ip_checked=d['ip'], ip_blocked=True)
        if settings_of(prof)['mon_precheck'] == 'reip' and d.get('server_id') and bc is not None and not d.get('precheck_reip'):
            old = d['ip']
            d = self.store.patch_job_data(jid, precheck_reip=True)  # до запроса: повтор не спишет деньги второй раз
            try:
                price = (await bc.server(d['server_id'])).get('change_ip_price_kop')
            except BcloudError:
                price = None
            try:
                await bc.change_ip(d['server_id'])
            except BcloudError as e:
                if not getattr(e, 'sent', False):  # точно не сменили — повтор задачи попробует ещё раз
                    self.store.patch_job_data(jid, precheck_reip=False)
                    raise
            if price is not None:
                d = self.store.patch_job_data(jid, precheck_kop=int(price))
            self.last[jid] = f'IP {old} уже заблокирован в России — меняю IP в Bobr Cloud'
            await self.render(jid)
            end = time.monotonic() + self.reip_timeout
            while True:
                srv = await bc.server(d['server_id'], sync=True)
                if srv.get('ip') and srv['ip'] != old:
                    engine.forget_host(self.known_hosts(), srv['ip'])
                    d = self.store.patch_job_data(jid, ip=srv['ip'])
                    break
                if time.monotonic() > end:
                    raise Fail('Bobr Cloud так и не сообщил новый IP — проверьте сервер в Bobr Cloud и нажмите «Повторить»')
                await asyncio.sleep(self.poll_every * 3)
            return await self._precheck(jid, d, prof, bc)
        if d.get('own'):  # свой сервер: IP знаем только мы — менять его вам у своего хостера
            raise Fail(f'IP сервера {d["ip"]} уже заблокирован в России (проверили {res["checkers"]} чекера) — нода на нём работать не будет. '
                       'Смените IP у своего хостера или возьмите другой сервер')
        # повтор возьмёт IP из Bobr Cloud заново: сменили его там — проверим новый
        self.store.patch_job_data(jid, ip=None)
        raise Fail(f'IP сервера {d["ip"]} уже заблокирован в России (проверили {res["checkers"]} чекера) — нода на нём работать не будет. '
                   'Смените IP сервера в Bobr Cloud и нажмите «Повторить» или включите в мониторинге группы автоматическую смену')

    async def _run_node(self, jid: int, d: dict, prof: dict) -> None:
        """Дополнения на уже работающей ноде панели (без покупки и установки)."""
        loop = asyncio.get_running_loop()
        node = {'node_uuid': d['node_uuid'], 'name': d.get('name', ''), 'ip': d.get('ip', ''),
                'domains': d.get('domains') or [], 'psiphon': d.get('psiphon'), 'warp': d.get('warp'), 'xhttp': d.get('xhttp'), 'hy2': d.get('hy2'),
                'port': d.get('port'), 'final_mask': d.get('final_mask'), 'rollback': d.get('rollback'), 'stealth': d.get('stealth'),
                'entries': d.get('entries'), 'entry_ips': self.store.entry_ips(prof['id'], d['node_uuid']),
                **self._node_ssh(d, prof)}
        pconf = {**prof, 'ssh_pubkey': self.pubkeys(prof), 'cf_token': cf_token_of(self.store, prof)}
        self.last[jid] = 'ждём свободный слот'
        await self.render(jid)
        async with self.sem():
            await self._set(jid, status='deploying', stage=stages_for(d)[0][0], error='')

            def on_log(text: str) -> None:
                self.last[jid] = text
                lf.write(f'\n### {time.strftime("%H:%M:%S")} {text}\n')
                lf.flush()
                loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self.render(jid)))

            def on_stage(name: str) -> None:
                self.store.update_job(jid, stage=name)
                loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self.render(jid)))

            with open(self.log_path(jid), 'a', encoding='utf-8') as lf:
                lf.write(f'\n\n===== {time.strftime("%Y-%m-%d %H:%M:%S")} дополнения на ноде #{jid}: {d.get("name")} {d.get("ip")}\n')
                await asyncio.to_thread(self.update_node, node, pconf, lf, on_log, on_stage)
            if d.get('entries') and node.get('entry_ips'):  # дополнительные входы — чтобы потом найти и убрать их хосты
                self.store.set_entry_ips(prof['id'], d['node_uuid'], node['entry_ips'])
                self.store.patch_job_data(jid, entry_ips=node['entry_ips'])

    async def _own_extras(self, jid: int, d: dict, node: dict, pconf: dict, lf, on_log, on_stage) -> None:
        """Дополнения для установщиков без Nuvrion: тем же путём, что и на странице ноды, когда сама нода уже работает.
        Xray с ними не поднялся — нода возвращается в свой профиль, и об этом говорит ошибка."""
        if not node.get('panel_uuid'):
            raise Fail('нода установлена, но в панели её не нашёл — дополнения поставьте на странице ноды')
        self.store.patch_job_data(jid, node_uuid=node['panel_uuid'])
        extra = {'node_uuid': node['panel_uuid'], 'name': d['name'], 'ip': d['ip'], 'domains': [d['domain']],
                 **{k: v for k, v in node.items() if k.startswith('ssh_') or k in ('known_hosts', 'sudo_password')},
                 **{k: d.get(k) for k in ('psiphon', 'warp', 'xhttp', 'hy2')}}
        on_stage('extras')
        try:
            await asyncio.to_thread(self.update_node, extra, pconf, lf, on_log, lambda s: on_stage(s) if s != 'ssh' else None)
        except engine.StepError as e:
            raise Fail(f'нода стоит и работает, но дополнения не встали: {e}. «Повторить» попробует ещё раз, саму ноду заново ставить не будет') from None

    async def _run_upgrade(self, jid: int, d: dict, prof: dict) -> None:
        """Новая версия remnawave/node на ноде: образ, перезапуск, проверка связи с панелью, откат при неудаче."""
        loop = asyncio.get_running_loop()
        node = {'node_uuid': d['node_uuid'], 'name': d.get('name', ''), 'ip': d.get('ip', ''), 'tag': d.get('tag') or 'latest',
                'xray': d.get('xray'), **self._node_ssh(d, prof)}
        self.last[jid] = 'ждём свободный слот'
        await self.render(jid)
        async with self.sem():
            await self._set(jid, status='deploying', stage='ssh', error='')

            def on_log(text: str) -> None:
                self.last[jid] = text
                lf.write(f'\n### {time.strftime("%H:%M:%S")} {text}\n')
                lf.flush()
                loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self.render(jid)))

            def on_stage(name: str) -> None:
                self.store.update_job(jid, stage=name)
                loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self.render(jid)))

            with open(self.log_path(jid), 'a', encoding='utf-8') as lf:
                lf.write(f'\n\n===== {time.strftime("%Y-%m-%d %H:%M:%S")} обновление ноды #{jid}: {d.get("name")} → {d.get("xray") or node["tag"]}\n')
                fn = upgrade.both_node if d.get('xray') and d.get('with_node') else upgrade.xray_node if d.get('xray') else self.upgrade_node  # своя версия Xray — та же задача «обновление»
                res = await asyncio.to_thread(fn, node, prof, lf, on_log, on_stage)
        self.store.patch_job_data(jid, result=res)

    async def _lost_purchase(self, jid: int, bc, d: dict) -> int | None:
        """Сервер, который купила прошлая попытка этой задачи, но ответ Bobr Cloud не дошёл (таймаут, перезапуск).
        Признаки: та же локация, ещё создаётся или работает, не занят другой задачей или входом, root-пароль —
        тот, что бот задал этой покупке (пока сервер создаётся, пароля может ещё не быть). Несколько подходящих —
        не угадываем, просим проверить."""
        used = {int(j['data']['server_id']) for j in self.store.jobs(5000, include_hidden=True)
                if j['id'] != jid and j['data'].get('server_id')}
        used |= {int(r['server_id']) for r in self.store.relays() if r.get('server_id')}
        servers = [x for x in await bc.servers() if int(x['id']) not in used and x.get('location') == d['location']]
        exact = [x for x in servers if x.get('status') in ('provisioning', 'active') and x.get('root_password') == d['password']]
        # пароля у сервера ещё может не быть, пока он создаётся. Такой берём, только если он создан после нашей
        # попытки и рядом не идёт другая покупка в той же локации — иначе это может быть её сервер
        busy = any(j['id'] != jid and j['status'] == 'buying' and j['data'].get('location') == d['location']
                   and not j['data'].get('server_id') for j in self.store.jobs(5000))
        fresh = [] if busy or not d.get('buy_at') else [
            x for x in servers if x.get('status') == 'provisioning' and not x.get('root_password')
            and created_after(x, d.get('period', '1m'), d['buy_at'] - 600)]
        pick = exact or fresh
        if len(pick) > 1:
            raise Fail('прошлая покупка могла пройти без ответа, а в Bobr Cloud несколько похожих новых серверов: '
                       + ', '.join(str(x.get('name') or x['id']) for x in pick[:5])
                       + ' — проверьте «Мои серверы» и удалите лишний, затем «Повторить»')
        return int(pick[0]['id']) if pick else None

    async def _run(self, jid: int) -> None:
        job = self.store.job(jid)
        if not job:
            return
        d = job['data']
        loop = asyncio.get_running_loop()
        engine.STOPPED.discard(str(self.log_path(jid)))
        try:
            prof = self.store.profile(job['profile_id'])
            if not prof:
                raise Fail('группа удалена')
            if d.get('kind') == 'reip':
                await self._run_reip(jid, d, prof)
                await self._set(jid, status='done', error='')
                return
            if d.get('kind') == 'upgrade':
                await self._run_upgrade(jid, d, prof)
                await self._set(jid, status='done', error='')
                return
            if d.get('kind') == 'node':
                await self._run_node(jid, d, prof)
                await self._set(jid, status='done', error='')
                return
            bc = None
            if not d.get('own'):  # свой сервер у другого хостера: покупки и Bobr Cloud нет, IP и доступ уже известны
                bc = self.bcloud_factory(self.store, d.get('buyer') or buyer_of(self.store, prof))

                # Bobr Cloud (Astra) иногда не выдаёт сервер — деньги возвращаются, а бот сам пробует купить ещё раз;
                # после второй неудачи предлагает другую конфигурацию или локацию
                while True:
                    # bcloud с API 2 сам узнаёт повтор по ключу покупки — гадать по списку серверов не нужно
                    if not d.get('server_id') and d.get('buy_tried') and not (d.get('buy_ref') and await bc.api() >= 2):
                        sid = await self._lost_purchase(jid, bc, d)  # прошлая покупка могла пройти без ответа
                        if sid:
                            d = self.store.patch_job_data(jid, server_id=sid)
                            self.last[jid] = 'сервер из прошлой попытки уже куплен — продолжаю с ним'
                        elif job['status'] == 'buying' and not d.get('create_tries'):
                            raise Fail('бот перезапустился во время покупки, а сервера в Bobr Cloud пока нет — '
                                       'проверьте «Мои серверы» в Bobr Cloud. Повтор купит новый сервер.')
                    if not d.get('server_id'):
                        await self._set(jid, status='buying', stage='buy', error='')
                        # до запроса: ответ может не дойти. Ключ живёт, пока покупка не прошла: повтор с ним не купит второй сервер
                        d = self.store.patch_job_data(jid, buy_tried=True, buy_at=int(time.time()),
                                                      buy_ref=d.get('buy_ref') or f'job{jid}-{secrets.token_hex(4)}')
                        srv = await bc.buy(d['location'], d['os'], d['idx'], d.get('period', '1m'), d['password'], d.get('custom'),
                                           ref=d['buy_ref'])
                        d = self.store.patch_job_data(jid, server_id=srv['id'])

                    await self._set(jid, status='provisioning', stage='ip', error='')
                    self.last[jid] = 'ждём, пока Bobr Cloud создаст сервер'
                    end = time.monotonic() + self.ip_timeout
                    rebuy = False
                    while not d.get('ip'):  # IP уже известен (повтор, перезапуск бота) — bcloud больше не нужен
                        try:
                            srv = await bc.server(d['server_id'])
                        except BcloudUnavailable as e:
                            if time.monotonic() > end:
                                raise Fail(f'{e} — проверьте, что Bobr Cloud запущен, и нажмите «Повторить»') from e
                            self.last[jid] = 'Bobr Cloud не отвечает — жду'
                            await self.render(jid)
                            await asyncio.sleep(self.poll_every)
                            continue
                        if srv['status'] == 'active' and srv.get('ip'):
                            if d.get('ip') != srv['ip']:  # новый сервер: прежний ключ этого IP (если был) больше не его
                                engine.forget_host(self.known_hosts(), srv['ip'])
                            d = self.store.patch_job_data(jid, ip=srv['ip'], password=srv.get('root_password') or d['password'])
                            break
                        if srv['status'] in ('deleted', 'failed', 'error'):
                            if d.get('existing'):
                                raise Fail(f'сервер в Bobr Cloud недоступен (статус {srv["status"]})')
                            tries = int(d.get('create_tries') or 0) + 1
                            if tries < CREATE_TRIES:
                                d = self.store.patch_job_data(jid, server_id=None, buy_ref=None, create_tries=tries)
                                self.last[jid] = 'Bobr Cloud не смог создать сервер — покупаю ещё раз'
                                await self.render(jid)
                                await asyncio.sleep(self.rebuy_wait)  # пусть Bobr Cloud вернёт деньги за первую попытку
                                rebuy = True
                                break
                            # следующий «Повторить» — снова с двумя попытками
                            d = self.store.patch_job_data(jid, server_id=None, buy_ref=None, create_tries=0, create_failed=True)
                            raise Fail(f'Bobr Cloud дважды не смог создать сервер (статус {srv["status"]}) — похоже, в этой локации '
                                       'сейчас нет мощностей под такую конфигурацию. Выберите другую конфигурацию или локацию. '
                                       'Деньги за обе попытки Bobr Cloud возвращает сам')
                        if time.monotonic() > end:
                            raise Fail('сервер слишком долго создаётся — проверьте его в Bobr Cloud и нажмите «Повторить»')
                        await asyncio.sleep(self.poll_every)
                    if not rebuy:
                        break
                if not d.get('renamed'):
                    try:
                        await bc.rename(d['server_id'], d['name'])
                        d = self.store.patch_job_data(jid, renamed=True)
                    except BcloudError as e:  # имя в bcloud — удобство, не повод останавливать установку
                        log.info('rename %s: %s', jid, e)

            # IP проверяем до переустановки: заблокирован — прежнюю ноду не трогаем
            d = await self._precheck(jid, d, prof, bc)
            if d.get('rebuild') and not d['rebuild'].get('done'):
                d = await self._rebuild(jid, d, prof, bc)
                d = await self._precheck(jid, d, prof, bc)  # переустановка системы могла сменить IP
            self.last[jid] = 'ждём свободный слот установки'
            await self.render(jid)
            async with self.sem():
                await self._set(jid, status='deploying', stage='dns')
                login = self._login(d, prof)
                node = {'name': d['name'], 'ip': d['ip'], 'domain': d['domain'], 'country': d.get('country', ''),
                        'remark': d.get('remark', ''), **login,
                        'host': d.get('host'), 'squads': d.get('squads'), 'place': d.get('place'),
                        'psiphon': d.get('psiphon'), 'warp': d.get('warp'), 'xhttp': d.get('xhttp'), 'hy2': d.get('hy2'),
                        'traffic_control': prof.get('traffic_control', True), 'known_hosts': self.known_hosts(),
                        'own_uuids': [d['node_uuid']] if d.get('node_uuid') else [], 'ip_blocked': bool(d.get('ip_blocked'))}
                pconf = {**prof, 'cf_token': cf_token_of(self.store, prof),
                         'ssh_pubkey': self.pubkeys(prof)}
                fn = self.deploy
                sid = d.get('script_id', prof.get('script_id'))
                if d.get('installer') == 'xenc':
                    fn = self.deploy_xenc
                elif d.get('installer') == 'hy2':
                    fn = self.deploy_hy2
                elif sid:
                    script = self.store.script(int(sid))
                    if not script or script.get('status') != 'approved' or not script.get('recipe'):
                        raise Fail('скрипт установки группы удалён или не утверждён — проверьте «Мои скрипты»')
                    pconf['script'] = script
                    fn = self.deploy_recipe

                def on_log(text: str) -> None:
                    engine.stop_check(lf)
                    self.last[jid] = text
                    lf.write(f'\n### {time.strftime("%H:%M:%S")} {text}\n')
                    lf.flush()
                    loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self.render(jid)))

                def on_stage(name: str) -> None:
                    engine.stop_check(lf)
                    self.store.update_job(jid, stage=name)
                    loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self.render(jid)))

                with open(self.log_path(jid), 'a', encoding='utf-8') as lf:
                    lf.write(f'\n\n===== {time.strftime("%Y-%m-%d %H:%M:%S")} запуск задачи #{jid}: {d["domain"]} {d["ip"]}\n')
                    await asyncio.to_thread(fn, node, pconf, lf, on_log, on_stage)
                    if not node.get('panel_uuid') and not pconf.get('skip_panel'):     # не все установщики говорят, какую ноду создали
                        node['panel_uuid'] = await asyncio.to_thread(self.find_node, pconf, node)
                    if node.get('panel_uuid'):
                        await asyncio.to_thread(self.bind_hosts, pconf, node, on_log)
                        if d.get('installer') and d.get('place') is not None:      # у этих установщиков хосты появляются по-своему
                            await asyncio.to_thread(self.place_own, pconf, node, d['place'], on_log)
                        await asyncio.to_thread(self.join_country, {**pconf, 'id': prof['id']}, node, d, on_log)
                        await asyncio.to_thread(self.set_provider, {**pconf, 'id': prof['id']}, node, d, on_log)
                        await asyncio.to_thread(self.place_node, pconf, node, on_log)
                    if d.get('installer') and any(d.get(k) for k in ('psiphon', 'warp', 'xhttp', 'hy2')):
                        await self._own_extras(jid, d, node, pconf, lf, on_log, on_stage)
                    if node.get('apt_paused'):
                        await asyncio.to_thread(self.resume_apt, node, on_log)   # на неудаче не возвращаем: повтор снова упёрся бы в них
            if node.get('panel_uuid'):  # своя запись: какая нода в панели — эта задача (удаление и починка — по UUID, не по адресу)
                self.store.patch_job_data(jid, node_uuid=node['panel_uuid'])
                if node.get('entry_ips'):  # дополнительные входы ноды: по ним бот найдёт и уберёт их хосты
                    self.store.patch_job_data(jid, entry_ips=node['entry_ips'])
                    self.store.set_entry_ips(prof['id'], node['panel_uuid'], node['entry_ips'])
            await self._set(jid, status='done', error='')
            if self.after_deploy is not None:  # проверка из России — фоном, задача уже готова
                try:
                    self.after_deploy(jid)
                except Exception:  # noqa: BLE001
                    log.exception('after_deploy %s', jid)
        except engine.Stopped as e:  # остановил человек: отчёт об ошибке и разбор ИИ не нужны
            self.store.update_job(jid, status='failed', error=str(e))
            await self.render(jid, force=True)
        except (Fail, engine.StepError, BcloudError) as e:
            await self._set(jid, status='failed', error=str(e))
        except Exception as e:  # noqa: BLE001
            log.exception('job %s', jid)
            await self._set(jid, status='failed', error=f'{type(e).__name__}: {e}')
