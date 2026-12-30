"""Обновление системы на серверах нод: пакеты Ubuntu/Debian (безопасность, ядро) раз в неделю или по кнопке.

По одному серверу за раз. Пакеты только обновляются: ничего не удаляется, изменённые настройки остаются своими, Docker не
трогаем — его обновление перезапускает ноду. apt идёт на сервере сам по себе, обрыв SSH ему не мешает. После каждого
сервера ждём ноду на связи с панелью; не вышла — останавливаемся и пишем. Новое ядро начинает работать только после
перезагрузки: её бот делает, если разрешили, и никогда — на сервере, где стоит он сам или панель.
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
import shlex
import time

from . import engine

log = logging.getLogger(__name__)

DIR = '/var/lib/bnodes-os'
WAIT = 45 * 60            # дольше apt не ждём
BACK = 6 * 60             # столько ждём сервер после перезагрузки и ноду на связи

# OS_* — итог строками; apt может быть занят своими ночными обновлениями: ждём до 15 минут
SCRIPT = r'''#!/bin/bash
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
command -v apt-get >/dev/null || { echo OS_NOAPT; exit 0; }
FREE=$(df -Pm / | awk 'NR==2{print $4}'); [ "$FREE" -ge 1500 ] || { echo "OS_DISK $FREE"; exit 0; }
BOOT=$(df -Pm /boot | awk 'NR==2{print $4}'); [ "$BOOT" -ge 200 ] || { echo "OS_BOOT $BOOT"; exit 0; }
L='-o DPkg::Lock::Timeout=900 -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold'
apt-get $L update -qq >/var/lib/bnodes-os/err 2>&1 || { echo "OS_FAIL $(grep -m1 '^E:' /var/lib/bnodes-os/err | cut -c1-200)"; exit 0; }
SIM=$(apt-get -s --with-new-pkgs upgrade 2>/dev/null | grep '^Inst ')
SEC=$(echo "$SIM" | grep -ci 'security')
# только уже стоящие пакеты (новые придут зависимостями) и без Docker
LIST=$(echo "$SIM" | awk '$3 ~ /^\[/{print $2}' | grep -Ev '^(docker|containerd|runc|moby)' )
echo "OS_PKGS $(echo $LIST | wc -w)"
if [ -n "$LIST" ]; then
  if ! apt-get $L install -y -q --only-upgrade --no-remove $LIST >/var/lib/bnodes-os/err 2>&1; then
    # пакет встал наполовину (часто мешал другой) — донастроить и попробовать ещё раз
    dpkg --configure -a --force-confdef --force-confold >/dev/null 2>&1
    apt-get $L -f install -y -q --no-remove >/dev/null 2>&1
    if ! apt-get $L install -y -q --only-upgrade --no-remove $LIST >/var/lib/bnodes-os/err 2>&1; then
      E=/var/lib/bnodes-os/err
      BAD=$(sed -n '/^Errors were encountered while processing/,$p' $E | sed -n 's/^ \+//p' | head -3 | paste -sd' ')
      [ -z "$BAD" ] || echo "OS_PKG $BAD"
      grep -iE 'no space left|grub-install: error|GRUB install devices|cannot find|failed|error' $E | grep -vE '^(E:|Errors were|dpkg: error processing)|script subprocess returned' | head -1 | cut -c1-160 | sed 's/^/OS_WHY /'
      echo "OS_FAIL $(grep -m1 '^E:' $E | cut -c1-200)"; exit 0
    fi
  fi
  apt-get clean
fi
echo "OS_DONE $(echo $LIST | wc -w) $SEC"
'''

PID = '/run/bnodes-os.pid'   # в /run: после перезагрузки старый номер процесса не помешает
START = (f'mkdir -p {DIR}; chmod 700 {DIR}; if [ -f {PID} ] && kill -0 "$(cat {PID})" 2>/dev/null; then echo OS_STARTED; exit 0; fi; '
         f'printf %s {{}} | base64 -d > {DIR}/run.sh; rm -f {DIR}/out; '
         f'setsid nohup bash -c "bash {DIR}/run.sh > {DIR}/part 2>&1; mv {DIR}/part {DIR}/out" >/dev/null 2>&1 < /dev/null & '
         f'echo $! > {PID}; echo OS_STARTED')
POLL = (f'if [ -f {DIR}/out ]; then cat {DIR}/out; echo; echo OS_END; else echo OS_WAIT; grep -h "^OS_PKGS" {DIR}/part 2>/dev/null; '
        f'echo "OS_SET $(grep -Ec "^(Unpacking|Setting up)" {DIR}/err 2>/dev/null)"; fi')
# нужна ли перезагрузка: метка системы или установлено ядро новее работающего (той же разновидности); OS_SELF — тут живёт бот или панель
STATE = ('echo "OS_BOOTID $(cat /proc/sys/kernel/random/boot_id)"; '
         'F=$(uname -r | sed "s/.*-//"); K=$(ls /boot/vmlinuz-*-"$F" 2>/dev/null | sed "s#.*/vmlinuz-##" | sort -V | tail -1); '
         '{ [ -f /var/run/reboot-required ] || { [ -n "$K" ] && [ "$K" != "$(uname -r)" ] && [ -d "/lib/modules/$(uname -r)" ]; }; } && echo OS_REBOOT; '
         "docker ps --format '{{.Image}} {{.Names}}' 2>/dev/null | grep -Eqi 'bobr-nodes|remnawave/backend' && echo OS_SELF; true")
REBOOT = '(sleep 2; systemctl reboot || reboot) >/dev/null 2>&1 & echo OS_REBOOTING'


def parse(out: str) -> dict:
    """Итог скрипта: {n, sec} — обновлено пакетов и сколько из них безопасность; {skip|error: почему}."""
    if m := re.search(r'^OS_DONE (\d+) (\d+)', out, re.M):
        return {'n': int(m[1]), 'sec': min(int(m[2]), int(m[1]))}
    if 'OS_NOAPT' in out:
        return {'skip': 'система не Ubuntu и не Debian'}
    if m := re.search(r'^OS_DISK (\d+)', out, re.M):
        return {'error': f'мало места на диске: свободно {m[1]} МБ, нужно 1,5 ГБ'}
    if m := re.search(r'^OS_BOOT (\d+)', out, re.M):
        return {'error': f'мало места в /boot: свободно {m[1]} МБ — уберите старые ядра'}
    if p := re.search(r'^OS_PKG (.+)', out, re.M):
        why = re.search(r'^OS_WHY +(.+)', out, re.M)
        return {'error': f'не встал пакет {p[1].strip()}' + (f': {why[1].strip()}' if why else '')}
    m = re.search(r'^OS_FAIL ?(.*)', out, re.M)
    return {'error': 'apt: ' + ((m[1].strip() if m else '') or 'не ответил')}


def progress(out: str) -> tuple[str, int]:
    """Чем занят сервер по ответу POLL: (check | install, процент — 0, если пока не видно). Каждый пакет распаковывают и настраивают."""
    m = re.search(r'^OS_PKGS (\d+)', out, re.M)
    if not m or not int(m[1]):
        return 'check', 0
    k = re.search(r'^OS_SET (\d+)', out, re.M)
    return 'install', min(99, int(int(k[1]) * 50 / int(m[1]))) if k else 0


def update(run, connected, reboot: bool, sleep=time.sleep, clock=time.monotonic, tell=lambda step, pct=0: None) -> dict:
    """Один сервер: пакеты → при разрешении перезагрузка → нода на связи. run(cmd, timeout) → вывод; connected() → bool.
    {n, sec, rebooted, need, self, error, lost}: lost — нода после этого не вышла на связь. tell(шаг, процент) — ход для панели."""
    import base64
    tell('check')
    if 'OS_STARTED' not in run(START.format(shlex.quote(base64.b64encode(SCRIPT.encode()).decode())), 60):
        return {'error': 'не запустил обновление на сервере'}
    end, out = clock() + WAIT, ''
    while clock() < end:
        sleep(15)
        try:
            out = run(POLL, 40)
        except engine.StepError:      # связь моргнула — apt на сервере продолжает
            continue
        if 'OS_END' in out:
            break
        tell(*progress(out))
    if 'OS_END' not in out:
        return {'error': 'обновление идёт дольше 45 минут — посмотрите сервер'}
    res = parse(out)
    if 'skip' in res:
        return res
    st = run(STATE, 40)
    res.update(need='OS_REBOOT' in st, self='OS_SELF' in st)
    if res['need'] and reboot and not res['self'] and not res.get('error'):
        tell('reboot')
        if not reboot_wait(run, st, sleep, clock):
            return {**res, 'lost': True, 'error': NOT_BACK}
        res.update(rebooted=True, need=False)
    tell('link')
    return res if node_up(run, connected, sleep, clock) else {**res, 'lost': True, 'error': NO_LINK}


NOT_BACK, NO_LINK = 'сервер не вернулся после перезагрузки за 6 минут', 'нода не вышла на связь с панелью'


def reboot_wait(run, st: str, sleep, clock) -> bool:
    """Перезагрузить и дождаться: загрузка другая — сервер вернулся. st — вывод STATE до этого."""
    boot = re.search(r'OS_BOOTID (\S+)', st)
    try:
        run(REBOOT, 30)
    except engine.StepError:
        pass
    end = clock() + BACK
    while clock() < end:
        sleep(15)
        try:
            now = re.search(r'OS_BOOTID (\S+)', run(STATE, 30))
        except engine.StepError:
            continue
        if now and boot and now[1] != boot[1]:
            return True
    return False


def node_up(run, connected, sleep, clock) -> bool:
    end, tried = clock() + BACK, False
    while not connected():
        if clock() >= end:
            return False
        if not tried and clock() > end - BACK / 2:   # половина срока прошла — поднимаем контейнер сами
            tried = True
            try:
                run('systemctl start docker; docker start remnanode; echo ok', 90)
            except engine.StepError:
                pass
        sleep(10)
    return True


def reboot(run, connected, st: str, sleep=time.sleep, clock=time.monotonic) -> str:
    """Перезагрузка по кнопке. '' — сервер и нода снова на связи, иначе — что не так."""
    if not reboot_wait(run, st, sleep, clock):
        return NOT_BACK
    sleep(20)            # панель ещё помнит прежнюю связь
    return '' if node_up(run, connected, sleep, clock) else NO_LINK


def report(prof: dict, st: dict) -> str:
    e, rows = html.escape, st.get('done') or []
    good = [x for x in rows if not x.get('error') and not x.get('skip')]
    out = [f'👷 <b>Обновление серверов</b> · {e(prof["name"])}']
    if good:
        n, sec = sum(x.get('n', 0) for x in good), sum(x.get('sec', 0) for x in good)
        out.append(f'Серверов: {len(good)}, обновлено пакетов: {n}' + (f', из них безопасность: {sec}' if sec else '') if n else f'Серверов: {len(good)}, всё уже свежее')
    names = lambda xs: ', '.join(e(x['name']) for x in xs[:20]) + (f' и ещё {len(xs) - 20}' if len(xs) > 20 else '')  # noqa: E731
    if back := [x for x in good if x.get('rebooted')]:
        out.append('🔄 Перезагружены и снова на связи: ' + names(back))
    if need := [x for x in good if x.get('need') and not x.get('self')]:
        out.append('⏳ Ждут перезагрузки, чтобы заработало новое ядро: ' + names(need))
    if own := [x for x in good if x.get('need') and x.get('self')]:
        out.append('⏳ Перезагрузите сами — там стоит бот или панель: ' + names(own))
    out += [f'❌ {e(x["name"])}: {e(x["error"])}' for x in rows if x.get('error')]
    out += [f'⏭️ {e(x["name"])}: {e(x["skip"])}' for x in rows if x.get('skip')]
    if st.get('stopped'):
        out.append(f'⛔ Остальные ({len(st["stopped"])}) не трогал: сначала разберитесь с этой нодой.')
    if st.get('halted'):
        out.append(f'⏹️ Остановлено по вашей просьбе, не тронуто серверов: {st["halted"]}.')
    if st.get('noway'):
        out.append('🔑 Нет входа по SSH: ' + ', '.join(e(x) for x in st['noway'][:20]))
    return '\n'.join(out)


class OsUpdates:
    def __init__(self, pilot):
        self.p, self.lock, self.running = pilot, asyncio.Lock(), set()
        self.reboots: dict[str, float] = {}      # нода → когда нажали «Перезагрузить сервер»

        self.live: dict[int, dict] = {}          # группа → чем занята сейчас: {step, pct, since, why}
        self.halt: set[int] = set()              # остановиться после текущего сервера

    def state(self, pid: int) -> dict:
        """Ход и итог для панели. cut — обновление оборвал перезапуск бота; avg — сколько в среднем уходит на сервер, секунд."""
        st, run = self.p.get(f'ap:os:{pid}'), pid in self.running
        took = [x['took'] for x in st.get('done') or [] if x.get('took') and not x.get('error')]
        if not took:
            took = [x['took'] for old in self.runs(pid)[:3] for x in old.get('done') or [] if x.get('took') and not x.get('error')]
        return {**st, 'running': run, 'live': self.live.get(pid) or {}, 'halting': run and pid in self.halt, 'cut': bool(st.get('on')) and not run,
                'avg': int(sum(took) / len(took)) if took else 0, 'time': int(time.time())}

    def runs(self, pid: int) -> list[dict]:
        """Прошлые обновления, свежие сверху."""
        log_ = self.p.get(f'ap:oslog:{pid}').get('runs')
        if log_:
            return log_
        st = self.p.get(f'ap:os:{pid}')          # до 4.3 журнала не было — есть только последний раз
        return [st] if st.get('done') and not st.get('on') and pid not in self.running else []

    def stop(self, pid: int) -> bool:
        if pid not in self.running:
            return False
        self.halt.add(pid)
        return True

    def start(self, prof: dict, date: str = '', only: list[str] | None = None, pick: list[str] | None = None) -> bool:
        """only — перезагрузить эти ноды (разрешено человеком), pick — обновить только эти; остальные не трогать."""
        pid = prof['id']
        if pid in self.running:
            return False
        self.running.add(pid)
        self.halt.discard(pid)
        self.live[pid] = {'step': 'wait', 'why': 'Собирает список серверов', 'since': int(time.time())}
        self.p._bg_task(self.run(prof, date, only, pick))
        return True

    def targets(self, prof: dict, nodes: list[dict]) -> tuple[list[dict], list[str]]:
        """Что обновлять: включённые ноды на связи, по одной на сервер; и куда у бота нет входа."""
        from . import services as svc
        out, noway, seen = [], [], set()
        jobs = svc.bot_jobs_by_ip(self.p.store, prof['id'])
        for n in nodes:
            if n.get('isDisabled') or not n.get('isConnected') or n.get('address') in seen:
                continue
            seen.add(n.get('address'))
            ssh = svc.node_ssh(self.p.store, self.p.runner, prof['id'], n['uuid'], n['address'])
            if ssh:
                out.append({'uuid': n['uuid'], 'name': n.get('name') or n['address'], 'ip': (jobs.get(n['address']) or {}).get('ip') or n['address'], 'ssh': ssh})
            else:
                noway.append(n.get('name') or n['address'])
        return out, noway

    def busy(self, pid: int, uuid: str) -> bool:
        return uuid in self.reboots or any(j['profile_id'] == pid and j['data'].get('node_uuid') == uuid for j in self.p.store.active_jobs())

    def reach(self, prof: dict, t: dict):
        """(команда на сервере, на связи ли нода) — для одного сервера."""
        from . import sshaccess
        node = {'ip': t['ip'], **sshaccess.to_node(t['ssh'], self.p.runner.bot_key()[0]), 'known_hosts': self.p.runner.known_hosts()}
        run = lambda cmd, timeout: engine.strip_ansi(engine.Remote(node, None).run(cmd, timeout)[1]).replace('\r', '')  # noqa: E731

        def connected() -> bool:
            try:
                return any(n['uuid'] == t['uuid'] and n.get('isConnected') for n in self.p.panel(prof).call('GET', '/api/nodes'))
            except engine.StepError:
                return False
        return run, connected

    def one(self, prof: dict, t: dict, reboot: bool) -> dict:
        def tell(step: str, pct: int = 0) -> None:
            self.live[prof['id']] = {**self.live.get(prof['id'], {}), 'step': step, 'pct': pct, 'why': ''}
        try:
            return update(*self.reach(prof, t), reboot, tell=tell)
        except Exception as e:  # noqa: BLE001 — один сервер не мешает остальным
            return {'error': str(e)[:200]}

    async def reboot_now(self, prof: dict, t: dict, power=None) -> None:
        """Перезагрузить сервер ноды по кнопке: отказ — ValueError сразу, остальное — в фоне, итог сообщением.
        power — перезапуск у хостера (async), если по SSH не войти: зависшему серверу поможет только он."""
        pid, u = prof['id'], t['uuid']
        if pid in self.running and self.p.get(f'ap:os:{pid}').get('now'):
            raise ValueError('Сейчас бот обновляет серверы этой группы — дождитесь, пока закончит')
        if self.busy(pid, u):
            raise ValueError('По ноде уже идёт задача — дождитесь её')
        self.reboots[u] = time.time()
        try:
            run, connected, st, why = None, None, '', 'у бота нет входа на сервер по SSH'
            if t.get('ssh'):
                run, connected = self.reach(prof, t)
                try:
                    st = await asyncio.to_thread(run, STATE, 40)
                except Exception as e:  # noqa: BLE001 — сервер завис или пароль не подошёл
                    why = f'по SSH войти не вышло ({str(e)[:120]})'
            if 'OS_SELF' in st:
                raise ValueError('На этом сервере работает сам бот или панель — отсюда его не перезагружаю. Сделайте это по SSH или у хостера')
            if 'OS_BOOTID' not in st:
                if not power:
                    raise ValueError(f'Не получилось: {why}. Укажите доступ в «Настройках» ноды или перезагрузите сервер у хостера')
                await power()
                st = ''
        except BaseException:
            self.reboots.pop(u, None)
            raise
        self.p._bg_task(self.reboot_watch(prof, t, run, connected, st))

    async def reboot_watch(self, prof: dict, t: dict, run, connected, st: str) -> None:
        t0, name = time.time(), html.escape(t['name'])
        try:
            if st:
                err = await asyncio.to_thread(reboot, run, connected, st)
            else:                                    # перезапустил хостер — ждём только связь с панелью
                conn = connected or self.reach(prof, {**t, 'ssh': {}})[1]
                await asyncio.sleep(60)
                err = '' if await asyncio.to_thread(node_up, lambda *a: '', conn, time.sleep, time.monotonic) else NO_LINK
        except Exception as e:  # noqa: BLE001
            err = str(e)[:200]
        finally:
            self.reboots.pop(t['uuid'], None)
        await self.p.say(prof, f'⚠️ <b>{name}</b> · {html.escape(prof["name"])}\nпосле перезагрузки: {html.escape(err)}. Посмотрите сервер у хостера.' if err else
                         f'✅ <b>{name}</b> · {html.escape(prof["name"])}\nсервер перезагружен, нода снова на связи. Заняло ~{max(1, round((time.time() - t0) / 60))} мин.',
                         type_='task.reboot')

    async def run(self, prof: dict, date: str = '', only: list[str] | None = None, pick: list[str] | None = None) -> None:
        from .autopilot import auto_cfg
        pid, key = prof['id'], f'ap:os:{prof["id"]}'
        chosen, prev, runs = only if only is not None else pick, self.p.get(key), self.runs(pid)
        st = {'date': date or prev.get('date', ''), 'at': int(time.time()), 'started': int(time.time()), 'done': [], 'left': 0, 'rest': [], 'on': True}
        wait = lambda why: self.live.__setitem__(pid, {'step': 'wait', 'why': why, 'since': int(time.time())})  # noqa: E731
        try:
            if self.lock.locked():
                wait('Ждёт, пока закончится другая группа')
            async with self.lock:       # группы — по очереди: одновременно лежит не больше одного сервера
                wait('Собирает список серверов')
                nodes = await asyncio.to_thread(lambda: self.p.panel(prof).call('GET', '/api/nodes'))
                todo, st['noway'] = await asyncio.to_thread(self.targets, prof, nodes)
                if chosen is not None:
                    got, names = {t['uuid'] for t in todo}, {n['uuid']: n.get('name') or n.get('address') for n in nodes}
                    st['done'] = [{'uuid': u, 'name': names[u], 'error': 'нет входа по SSH' if names[u] in st['noway'] else 'нода не на связи с панелью'}
                                  for u in chosen if u in names and u not in got]
                    todo, st['noway'] = [t for t in todo if t['uuid'] in chosen], []
                for _ in range(180):    # обновляется сама нода — сначала закончим с ней
                    upd = self.p.get(f'ap:upd:{pid}')
                    if not (upd.get('job') or upd.get('queue')) or pid in self.halt:
                        break
                    wait('Ждёт, пока обновятся ноды')
                    await asyncio.sleep(60)
                short = lambda ts: [{'uuid': t['uuid'], 'name': t['name']} for t in ts]  # noqa: E731
                while todo:
                    if pid in self.halt:
                        st.update(halted=len(todo), rest=short(todo))
                        break
                    t = todo.pop(0)
                    t0 = time.time()
                    st.update(now=t['name'], left=len(todo), rest=short([t, *todo]))      # с текущим: оборвётся — будет с чего продолжить
                    self.live[pid] = {'step': 'check', 'pct': 0, 'since': int(t0), 'why': ''}
                    self.p.put(key, st)
                    if self.busy(pid, t['uuid']):
                        res = {'skip': 'по ноде идёт другая задача'}
                    else:
                        res = await asyncio.to_thread(self.one, prof, t, only is not None or auto_cfg(self.p.store.profile(pid) or prof)['os_reboot'])
                    st['done'].append({'uuid': t['uuid'], 'name': t['name'], 'took': max(1, int(time.time() - t0)), **res})
                    st.update(now='', rest=short(todo))
                    if res.get('lost'):
                        st['stopped'] = [x['name'] for x in todo]
                        break
                    if res.get('rebooted') and todo and pid not in self.halt:
                        self.p.put(key, st)
                        wait('Минута паузы, чтобы люди вернулись на ноду')
                        await asyncio.sleep(60)      # людям — вернуться, прежде чем трогать следующий сервер
        except Exception as e:  # noqa: BLE001
            log.info('os update %s: %s', pid, e)
            st['done'].append({'name': prof['name'], 'error': str(e)[:200]})
        finally:
            self.running.discard(pid)
            self.halt.discard(pid)
            self.live.pop(pid, None)
            st.update(now='', left=0, at=int(time.time()), on=False)
            whole = dict(st)
            if chosen is not None:      # трогали часть серверов — про остальные помним прежний итог
                seen = {x.get('uuid') for x in st['done']} | {x['uuid'] for x in st['rest']}
                whole['done'] = [x for x in prev.get('done') or [] if x.get('uuid') and x['uuid'] not in seen] + st['done']
                whole['rest'] = st['rest'] + [x for x in prev.get('rest') or [] if x['uuid'] not in seen]
            self.p.put(key, whole)
            if st['done']:
                self.p.put(f'ap:oslog:{pid}', {'runs': [{**{k: st[k] for k in ('started', 'at', 'done')}, 'left': len(st['rest'])}, *runs][:12]})
        if st['done'] or st.get('noway') or st.get('halted'):
            await self.p.say(prof, report(prof, st), type_='task.osupdate')
        need = [x for x in st['done'] if x.get('need') and not x.get('self') and not x.get('error') and x.get('uuid')]
        if need and only is None and not st.get('stopped'):
            await self.p.decisions.ask_reboot(prof, need)
