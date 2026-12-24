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
if [ -n "$LIST" ]; then
  apt-get $L install -y -q --only-upgrade --no-remove $LIST >/var/lib/bnodes-os/err 2>&1 || { echo "OS_FAIL $(grep -m1 '^E:' /var/lib/bnodes-os/err | cut -c1-200)"; exit 0; }
  apt-get clean
fi
echo "OS_DONE $(echo $LIST | wc -w) $SEC"
'''

PID = '/run/bnodes-os.pid'   # в /run: после перезагрузки старый номер процесса не помешает
START = (f'mkdir -p {DIR}; chmod 700 {DIR}; if [ -f {PID} ] && kill -0 "$(cat {PID})" 2>/dev/null; then echo OS_STARTED; exit 0; fi; '
         f'printf %s {{}} | base64 -d > {DIR}/run.sh; rm -f {DIR}/out; '
         f'setsid nohup bash -c "bash {DIR}/run.sh > {DIR}/part 2>&1; mv {DIR}/part {DIR}/out" >/dev/null 2>&1 < /dev/null & '
         f'echo $! > {PID}; echo OS_STARTED')
POLL = f'if [ -f {DIR}/out ]; then cat {DIR}/out; echo; echo OS_END; else echo OS_WAIT; fi'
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
    m = re.search(r'^OS_FAIL ?(.*)', out, re.M)
    return {'error': 'apt: ' + ((m[1].strip() if m else '') or 'не ответил')}


def update(run, connected, reboot: bool, sleep=time.sleep, clock=time.monotonic) -> dict:
    """Один сервер: пакеты → при разрешении перезагрузка → нода на связи. run(cmd, timeout) → вывод; connected() → bool.
    {n, sec, rebooted, need, self, error, lost}: lost — нода после этого не вышла на связь."""
    import base64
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
    if 'OS_END' not in out:
        return {'error': 'обновление идёт дольше 45 минут — посмотрите сервер'}
    res = parse(out)
    if 'skip' in res:
        return res
    st = run(STATE, 40)
    res.update(need='OS_REBOOT' in st, self='OS_SELF' in st)
    if res['need'] and reboot and not res['self'] and not res.get('error'):
        boot = re.search(r'OS_BOOTID (\S+)', st)
        try:
            run(REBOOT, 30)
        except engine.StepError:
            pass
        end, up = clock() + BACK, False
        while clock() < end and not up:
            sleep(15)
            try:
                now = re.search(r'OS_BOOTID (\S+)', run(STATE, 30))
                up = bool(now and boot and now[1] != boot[1])
            except engine.StepError:
                continue
        if not up:
            return {**res, 'lost': True, 'error': 'сервер не вернулся после перезагрузки за 6 минут'}
        res.update(rebooted=True, need=False)
    end, tried = clock() + BACK, False
    while not connected():
        if clock() >= end:
            return {**res, 'lost': True, 'error': 'нода не вышла на связь с панелью'}
        if not tried and clock() > end - BACK / 2:   # половина срока прошла — поднимаем контейнер сами
            tried = True
            try:
                run('systemctl start docker; docker start remnanode; echo ok', 90)
            except engine.StepError:
                pass
        sleep(10)
    return res


def report(prof: dict, st: dict) -> str:
    e, rows = html.escape, st.get('done') or []
    good = [x for x in rows if not x.get('error') and not x.get('skip')]
    out = [f'🛠 <b>Обновление серверов</b> · {e(prof["name"])}']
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
    out += [f'➖ {e(x["name"])}: {e(x["skip"])}' for x in rows if x.get('skip')]
    if st.get('stopped'):
        out.append(f'⛔ Остальные ({len(st["stopped"])}) не трогал: сначала разберитесь с этой нодой.')
    if st.get('noway'):
        out.append('🔑 Нет входа по SSH: ' + ', '.join(e(x) for x in st['noway'][:20]))
    return '\n'.join(out)


class OsUpdates:
    def __init__(self, pilot):
        self.p, self.lock, self.running = pilot, asyncio.Lock(), set()

    def state(self, pid: int) -> dict:
        return {**self.p.get(f'ap:os:{pid}'), 'running': pid in self.running}

    def start(self, prof: dict, date: str = '', only: list[str] | None = None) -> bool:
        """only — перезагрузить эти ноды (разрешено человеком), остальные не трогать."""
        pid = prof['id']
        if pid in self.running:
            return False
        self.running.add(pid)
        self.p._bg_task(self.run(prof, date, only))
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
        return any(j['profile_id'] == pid and j['data'].get('node_uuid') == uuid for j in self.p.store.active_jobs())

    def one(self, prof: dict, t: dict, reboot: bool) -> dict:
        from . import sshaccess
        node = {'ip': t['ip'], **sshaccess.to_node(t['ssh'], self.p.runner.bot_key()[0]), 'known_hosts': self.p.runner.known_hosts()}
        run = lambda cmd, timeout: engine.strip_ansi(engine.Remote(node, None).run(cmd, timeout)[1]).replace('\r', '')  # noqa: E731

        def connected() -> bool:
            try:
                return any(n['uuid'] == t['uuid'] and n.get('isConnected') for n in self.p.panel(prof).call('GET', '/api/nodes'))
            except engine.StepError:
                return False
        try:
            return update(run, connected, reboot)
        except Exception as e:  # noqa: BLE001 — один сервер не мешает остальным
            return {'error': str(e)[:200]}

    async def run(self, prof: dict, date: str = '', only: list[str] | None = None) -> None:
        from .autopilot import auto_cfg
        pid, key = prof['id'], f'ap:os:{prof["id"]}'
        st = {'date': date or self.p.get(key).get('date', ''), 'at': int(time.time()), 'done': [], 'left': 0}
        try:
            async with self.lock:       # группы — по очереди: одновременно лежит не больше одного сервера
                nodes = await asyncio.to_thread(lambda: self.p.panel(prof).call('GET', '/api/nodes'))
                todo, st['noway'] = await asyncio.to_thread(self.targets, prof, nodes)
                if only is not None:
                    todo, st['noway'] = [t for t in todo if t['uuid'] in only], []
                for _ in range(180):    # обновляется сама нода — сначала закончим с ней
                    upd = self.p.get(f'ap:upd:{pid}')
                    if not (upd.get('job') or upd.get('queue')):
                        break
                    await asyncio.sleep(60)
                while todo:
                    t = todo.pop(0)
                    st.update(now=t['name'], left=len(todo))
                    self.p.put(key, st)
                    if self.busy(pid, t['uuid']):
                        res = {'skip': 'по ноде идёт другая задача'}
                    else:
                        res = await asyncio.to_thread(self.one, prof, t, only is not None or auto_cfg(self.p.store.profile(pid) or prof)['os_reboot'])
                    st['done'].append({'uuid': t['uuid'], 'name': t['name'], **res})
                    if res.get('lost'):
                        st['stopped'] = [x['name'] for x in todo]
                        break
                    if res.get('rebooted') and todo:
                        await asyncio.sleep(60)      # людям — вернуться, прежде чем трогать следующий сервер
        except Exception as e:  # noqa: BLE001
            log.info('os update %s: %s', pid, e)
            st['done'].append({'name': prof['name'], 'error': str(e)[:200]})
        finally:
            self.running.discard(pid)
            st.update(now='', left=0, at=int(time.time()))
            self.p.put(key, st)
        if st['done'] or st.get('noway'):
            await self.p.say(prof, report(prof, st), type_='task.osupdate')
        need = [x for x in st['done'] if x.get('need') and not x.get('self') and not x.get('error') and x.get('uuid')]
        if need and only is None and not st.get('stopped'):
            await self.p.decisions.ask_reboot(prof, need)

