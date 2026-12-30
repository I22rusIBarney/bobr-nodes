"""BobrNet: покупка серверов в Bobr Cloud → Nuvrion Vision → регистрация нод в Remnawave.
Telegram-бот + веб-админка (Mini App) в одном процессе."""
import asyncio
import logging
import os

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, MenuButtonWebApp, WebAppInfo
from aiohttp import web

from bot import backup, migrate, naming, selfupdate
from bot.access import Access
from bot.autopilot import Autopilot
from bot.hostload import HostLoad
from bot.handlers import AdminOnly, router
from bot.monitor import Monitor
from bot.runner import Runner
from bot.security import Watch
from bot.store import Store
from bot.web import build_web

# Значения, которые установщик может передать через .env при первом запуске (дальше правятся в админке)
SEED = {'BCLOUD_URL': 'bcloud_url', 'BCLOUD_TOKEN': 'bcloud_token', 'BCLOUD_TG_ID': 'bcloud_tg_id', 'CF_TOKEN': 'cf_token'}


def load_env(path='.env'):
    if os.path.exists(path):
        for line in open(path, encoding='utf-8'):
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                os.environ.setdefault(k.strip(), v.strip().strip("'\""))


async def main():
    # панели, SSH и Bobr Cloud ходят в потоках; стандартных 5–6 потоков на маленьком VPS не хватает: одна
    # зависшая панель и замеры нагрузки занимают их все, и страницы панели управления перестают грузиться
    from concurrent.futures import ThreadPoolExecutor
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=48, thread_name_prefix='bn'))
    load_env()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    token = os.environ.get('BOT_TOKEN', '')
    admins = {int(x) for x in os.environ.get('ADMIN_IDS', '').replace(' ', '').split(',') if x}
    if not token or not admins:
        raise SystemExit('Заполните BOT_TOKEN и ADMIN_IDS в .env (bnodes setup)')
    public_url = os.environ.get('PUBLIC_URL', '').rstrip('/')
    data_dir = os.environ.get('DATA_DIR', 'data')
    os.makedirs(data_dir, mode=0o700, exist_ok=True)

    gone = migrate.moved(data_dir)
    if gone:  # бот переехал на другой сервер: здесь только данные для отката, сам он не запускается
        logging.warning('бот переехал на %s — на этом сервере не запускаюсь (откат: удалите %s/%s и bnodes restart)',
                        gone.get('to'), data_dir, migrate.MOVED)
        while True:
            await asyncio.sleep(3600)

    restored = backup.apply_pending(data_dir)  # прислали копию и подтвердили — подставить её до открытия базы
    if restored:
        logging.warning('восстановлено из копии: %s', backup.describe(restored))
    store = Store(f'{data_dir}/bot.db')
    naming.modernize(store)
    from bot import ghapi
    ghapi.load(store)  # токен GitHub из «Подключений» — для всех запросов к API GitHub
    for env_key, key in SEED.items():
        # из .env берём, только если в админке ещё пусто или установщик выдал новый токен bcloud
        v = os.environ.get(env_key, '')
        if v and (not store.get(key) or (key == 'bcloud_token' and store.get('seed_' + key) != v)):
            store.set(key, v)
            store.set('seed_' + key, v)
    if not store.get('bcloud_tg_id'):
        store.set('bcloud_tg_id', str(sorted(admins)[0]))

    bot = Bot(token, default=DefaultBotProperties(parse_mode='HTML'))
    me = await bot.get_me()
    dp = Dispatcher(storage=MemoryStorage())
    access = Access(store, admins)
    mw = AdminOnly(admins, access)
    dp.message.outer_middleware(mw)
    dp.callback_query.outer_middleware(mw)
    dp.include_router(router)
    runner = Runner(store, bot, f'{data_dir}/logs')
    monitor = Monitor(store, runner, bot, admins, access=access)
    runner.after_deploy = monitor.expect  # новая нода — сразу проверка из России
    runner.cut_check = monitor.cut_check  # и не замораживают ли его после 16 КБ
    runner.ip_check = monitor.ip_check  # новый IP — до установки: не заблокирован ли уже
    dp['store'], dp['runner'], dp['public_url'], dp['monitor'] = store, runner, public_url, monitor
    if monitor is not None:
        monitor.public_url = public_url
    dp['access'] = access
    autopilot = Autopilot(store, runner, bot, access, public_url)
    autopilot.decisions.monitor = monitor
    hostload = HostLoad(data_dir, store)  # нагрузка сервера бота — для админки и сводки
    autopilot.hostload = hostload
    from bot import aihelp
    monitor.rent_why, monitor.advise_steps = autopilot.rent_why, aihelp.orderer(store)
    monitor.clients = autopilot.clients
    from bot import decoy, disguise, donor  # маскировка: донора оценивает, а свой сайт пишет нейросеть, если она подключена
    donor.ADVISER, decoy.WRITER = disguise.picker(store), disguise.writer(store)
    donor.POLICY = donor.own_only_rule(store)   # у кого из хостеров чужой сайт запрещён
    from bot.feedback import Feedback
    feedback = Feedback(store, bot, access, f'{data_dir}/logs', autopilot.button)
    runner.feedback = autopilot.feedback = dp['feedback'] = feedback

    async def explain(jid: int):   # упала задача — нейросеть читает журнал; не больше aihelp.AUTO_DAY раз в сутки
        return await aihelp.quiet('job', aihelp.explain_job(store, jid, runner.log_path(jid))) if aihelp.auto_left(store) else None
    feedback.explain, feedback.rerender = explain, lambda jid: runner.render(jid, force=True)
    autopilot.data_dir = data_dir
    from bot.billing import Billing
    billing = Billing(store, autopilot.notify, autopilot.button)
    autopilot.billing = dp['billing'] = billing
    backups = backup.Backup(store, autopilot.notify, data_dir, version=selfupdate.current)
    autopilot.backup = dp['backup'] = backups
    backups.app_link = autopilot.app_link
    dp['autopilot'] = autopilot
    dp['guard'] = autopilot.guard

    # остальное — кнопками; /summary, /decisions и /cancel по-прежнему работают, если их набрать
    await bot.set_my_commands([BotCommand(command='start', description='Главное меню')])
    if public_url.startswith('https://'):
        try:
            await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text='Панель', web_app=WebAppInfo(url=public_url + '/app')))
        except Exception as e:  # кнопка меню — удобство, не обязательна
            logging.warning('menu button: %s', e)

    watch = Watch(store, bot, admins, data_dir)
    watch_task = asyncio.create_task(watch.run())  # входы по SSH и блокировки fail2ban на сервере бота
    sync_task = asyncio.create_task(runner.sync_loop())  # серверы, удалённые в bcloud, — убрать из панели
    mon_task = asyncio.create_task(monitor.run())
    pilot_task = asyncio.create_task(autopilot.run())
    from bot.upstream import Upstreams
    upstreams = Upstreams(store, autopilot.notify, admins)
    monitor.upstreams = upstreams  # хост продавца не открывается из России — сразу перечитать его подписку
    ups_task = asyncio.create_task(upstreams.run())  # подписки продавцов → хосты панели по расписанию
    from bot.activity import Activity
    activity = Activity(store, data_dir, admins)
    act_task = asyncio.create_task(activity.run())  # откуда подключаются пользователи: карта и история IP
    from bot.tbhook import TorrentHooks
    tbhooks = TorrentHooks(store, autopilot.notify, admins)
    tb_task = asyncio.create_task(tbhooks.run())  # срабатывания Torrent Blocker → вебхук бота пользователя
    from bot.cfclean import Watch as DnsWatch
    dns_task = asyncio.create_task(DnsWatch(store, autopilot.notify, admins, dict(os.environ)).run())  # ненужные A-записи в Cloudflare
    host_task = asyncio.create_task(hostload.run())  # автообновление, нагрузка, аренда, утренняя сводка  # доступность нод из России: чекеры, сообщения, починка
    mover = migrate.Migration(store, runner, data_dir)
    from bot.weblogin import WebLogin
    weblogin = WebLogin(store, access, autopilot.notify, public_url, os.environ.get('WEB_DOMAIN', ''))
    dp['weblogin'] = weblogin
    app = build_web(store, runner, token, admins, public_url, me.username, security=watch, data_dir=data_dir, monitor=monitor,
                    access=access, autopilot=autopilot, hostload=hostload, mover=mover, feedback=feedback,
                    billing=billing, backups=backups, upstreams=upstreams, tbhooks=tbhooks, activity=activity, weblogin=weblogin)
    web_runner = web.AppRunner(app, access_log=None)
    await web_runner.setup()
    await web.TCPSite(web_runner, os.environ.get('WEB_HOST', '0.0.0.0'), int(os.environ.get('WEB_PORT', '8080'))).start()
    logging.info('веб-админка: %s/app', public_url or 'http://localhost:8080')

    selfupdate.take_note(data_dir)  # список коммитов от bnodes больше не нужен — что нового берём из истории версий
    rolled = selfupdate.rollback_note(data_dir)
    if rolled:
        await autopilot.notify.emit('system.update', rolled)
    note = selfupdate.whats_new(store)
    if note:
        await autopilot.notify.emit('system.update', note)
    arrived = migrate.arrived_note(data_dir)
    if arrived:
        await autopilot.notify.emit('system.update', arrived)
    back = backup.restored_note(data_dir)
    if back:
        await autopilot.notify.emit('system.update', back)

    async def stop_for_move():  # переезд: перестать принимать сообщения и проверять ноды, пока копируется база
        for t in (watch_task, sync_task, mon_task, pilot_task, host_task, ups_task, tb_task, dns_task):
            t.cancel()
        await dp.stop_polling()
    migrate.HOOKS.update(stop=stop_for_move, exit=os._exit, allow=autopilot.sshlock.allow_move)

    resumed = await runner.resume_all()
    if resumed:
        logging.info('продолжаю незавершённые задачи: %s', resumed)
    try:
        await dp.start_polling(bot)
    finally:
        watch_task.cancel()
        sync_task.cancel()
        mon_task.cancel()
        pilot_task.cancel()
        host_task.cancel()
        ups_task.cancel()
        tb_task.cancel()
        dns_task.cancel()


if __name__ == '__main__':
    asyncio.run(main())
