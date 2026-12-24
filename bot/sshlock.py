"""SSH на нодах — только для бота: остальных отсекает фаервол, подборщики паролей не доходят ни до sshd, ни до fail2ban.

Чтобы никто не остался снаружи:
- адрес бота берём из самого соединения (так, как его видит сервер), а закрываем на пробу: если бот не войдёт заново
  за четыре минуты, сервер откроет вход сам;
- бот не появлялся трое суток (упал, переехал) — сервер тоже открывает вход сам;
- «Открыть на час» — по кнопке, закрывается обратно само; свои адреса можно пустить насовсем;
- сервер, где стоит бот или панель, не трогаем.
Правила живут в своей цепочке iptables: ufw, Docker и чужие правила не меняются. Раз в минуту их проверяет systemd-таймер.
"""
from __future__ import annotations

import asyncio
import base64
import html
import ipaddress
import logging
import re
import time

from . import engine
from .osup import STATE

log = logging.getLogger(__name__)

CONF = '/etc/bnodes-ssh'
BIN = '/usr/local/sbin/bnodes-ssh'
TRIAL = 240               # столько секунд на пробу: бот должен войти заново
ALIVE_DAYS = 3
EVERY = 6 * 3600          # отметиться на сервере и сверить адреса
RETRY = 24 * 3600         # не вышло — следующая попытка
TICK = 1800

SCRIPT = r'''#!/bin/bash
# Bobr Nodes: вход по SSH только с адресов из ips. Убрать совсем: bnodes-ssh off
C=/etc/bnodes-ssh; PATH=/usr/sbin:/usr/bin:/sbin:/bin; now=$(date +%s)
exec 9>/run/bnodes-ssh.lock; flock -w 20 9 || exit 0
num() { local v; v=$(cat "$C/$1" 2>/dev/null | tr -dc 0-9); echo "${v:-0}"; }
[ "$1" = off ] && rm -f $C/closed $C/trial
if [ -f $C/trial ] && [ "$now" -ge "$(num trial)" ]; then rm -f $C/closed $C/trial; fi
want=0; why=
if [ -f $C/closed ]; then want=1
  [ "$(num until)" -gt "$now" ] && { want=0; why=hour; }
  [ $((now - $(num alive))) -gt 259200 ] && { want=0; why=alive; }
fi
P=$(tr -dc '0-9,' < $C/ports 2>/dev/null); [ -n "$P" ] || want=0
bad=0
for T in iptables ip6tables; do
  command -v $T >/dev/null || continue
  $T -w 10 -S INPUT >/dev/null 2>&1 || continue
  J="-p tcp --syn -m multiport --dports $P -j BNSSH"
  if [ $want = 1 ]; then
    if [ $T = iptables ]; then L=$(grep -v : $C/ips); else L=$(grep : $C/ips); fi
    K=$(echo "$P $L" | md5sum | cut -c1-32)
    if [ "$(cat /run/bnodes-ssh.$T 2>/dev/null)" != "$K" ] || ! $T -w 10 -S BNSSH 2>/dev/null | grep -q -- '-j DROP' \
       || ! $T -w 10 -S INPUT | grep -m1 '^-A' | grep -q BNSSH; then
      $T -w 10 -N BNSSH 2>/dev/null; $T -w 10 -F BNSSH
      for ip in $L; do $T -w 10 -A BNSSH -s "$ip" -j ACCEPT || bad=1; done
      # своего адреса в цепочке нет — глухую стену не ставим (для IPv6 без адресов — ставим: IPv4 остаётся боту)
      if [ $T = ip6tables ] || $T -w 10 -S BNSSH | grep -q ACCEPT; then $T -w 10 -A BNSSH -j DROP || bad=1; else bad=1; fi
      $T -w 10 -S INPUT | grep -- '-j BNSSH' | sed 's/^-A/-D/' | while read -r r; do $T -w 10 $r; done
      $T -w 10 -I INPUT 1 $J || bad=1
      echo "$K" > /run/bnodes-ssh.$T
    fi
  else
    $T -w 10 -S INPUT | grep -- '-j BNSSH' | sed 's/^-A/-D/' | while read -r r; do $T -w 10 $r; done
    $T -w 10 -F BNSSH 2>/dev/null; $T -w 10 -X BNSSH 2>/dev/null; rm -f /run/bnodes-ssh.$T
  fi
done
if [ $bad = 1 ]; then echo SSHL_BAD; elif [ $want = 1 ]; then echo SSHL_CLOSED; elif [ -f $C/closed ]; then echo "SSHL_OPEN $why"; else echo SSHL_OFF; fi
'''
UNIT = ('[Unit]\nDescription=Bobr Nodes: SSH only for the bot\n[Service]\nType=oneshot\nExecStart=' + BIN + '\n')
TIMER = '[Unit]\nDescription=Bobr Nodes: SSH only for the bot\n[Timer]\nOnBootSec=10\nOnUnitActiveSec=60\nAccuracySec=10\n[Install]\nWantedBy=timers.target\n'

# адрес, с которого вошёл бот: переменная сеанса; под sudo её нет — ищем у родительских процессов
WHO = ('A=${SSH_CONNECTION%% *}; p=$$; while [ -z "$A" ] && [ "${p:-0}" -gt 1 ]; do '
       "A=$(tr '\\0' '\\n' < /proc/$p/environ 2>/dev/null | sed -n 's/^SSH_CONNECTION=\\([^ ]*\\).*/\\1/p' | head -1); "
       "p=$(awk '/^PPid/{print $2}' /proc/$p/status 2>/dev/null); done; A=${A#::ffff:}; ")


def _b64(s: str) -> str:
    return base64.b64encode(s.encode()).decode()


def clean_ips(raw) -> list[str]:
    """Свои адреса и подсети: через запятую, пробел или с новой строки."""
    out = []
    for x in re.split(r'[\s,;]+', raw if isinstance(raw, str) else ' '.join(map(str, raw or []))):
        if not x:
            continue
        try:
            n = ipaddress.ip_network(x, strict=False)
        except ValueError:
            raise ValueError(f'«{x[:40]}» — не IP и не подсеть') from None
        if n.prefixlen < (8 if n.version == 4 else 24):
            raise ValueError(f'{x}: слишком большая подсеть')
        s = str(n.network_address) if n.num_addresses == 1 else str(n)
        if s not in out:
            out.append(s)
    if len(out) > 30:
        raise ValueError('Не больше 30 адресов')
    return out


def _ips_cmd(extra: list[str]) -> str:
    """Файл адресов: бот (как видит сервер) и свои. Без адреса бота файл не трогаем."""
    lst = ' '.join(f"'{ip}'" for ip in extra)       # адреса уже проверены clean_ips
    return (WHO + f'if [ -z "$A" ]; then echo SSHL_NOIP; exit 0; fi; mkdir -p {CONF}; chmod 700 {CONF}; '
            f'printf "%s\\n" "$A" {lst} | sort -u > {CONF}/ips.new && mv {CONF}/ips.new {CONF}/ips; date +%s > {CONF}/alive; ')


def close_cmd(port: int, extra: list[str]) -> str:
    return ('command -v systemctl >/dev/null || { echo SSHL_NOSYSTEMD; exit 0; }; '
            'command -v iptables >/dev/null || { apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq iptables >/dev/null; } >/dev/null 2>&1; '
            'command -v iptables >/dev/null || { echo SSHL_NOFW; exit 0; }; ' + _ips_cmd(extra) +
            f"{{ echo {int(port)}; sshd -T 2>/dev/null | awk '/^port /{{print $2}}'; }} | sort -un | head -10 | paste -sd, > {CONF}/ports; "
            f'printf %s {_b64(SCRIPT)} | base64 -d > {BIN}; chmod 700 {BIN}; '
            f'printf %s {_b64(UNIT)} | base64 -d > /etc/systemd/system/bnodes-ssh.service; '
            f'printf %s {_b64(TIMER)} | base64 -d > /etc/systemd/system/bnodes-ssh.timer; '
            f'rm -f {CONF}/until; echo $(($(date +%s) + {TRIAL})) > {CONF}/trial; touch {CONF}/closed; '
            f'systemctl daemon-reload; systemctl enable --now bnodes-ssh.timer >/dev/null 2>&1; '
            f'systemctl is-active -q bnodes-ssh.timer || {{ {BIN} off; echo SSHL_NOTIMER; exit 0; }}; {BIN}')


CONFIRM = f'rm -f {CONF}/trial; {BIN}'


def keep_cmd(extra: list[str]) -> str:
    """Бот на месте: обновить отметку и адреса. Нет скрипта (систему переустановили) — SSHL_GONE."""
    return f'[ -x {BIN} ] || {{ echo SSHL_GONE; exit 0; }}; ' + _ips_cmd(extra) + BIN


def hour_cmd(minutes: int = 60) -> str:
    return f'[ -x {BIN} ] || {{ echo SSHL_GONE; exit 0; }}; echo $(($(date +%s) + {int(minutes) * 60})) > {CONF}/until; {BIN}'


OPEN = (f'[ -x {BIN} ] || {{ echo SSHL_OFF; exit 0; }}; {BIN} off; systemctl disable --now bnodes-ssh.timer >/dev/null 2>&1; '
        f'rm -rf {CONF} {BIN} /etc/systemd/system/bnodes-ssh.service /etc/systemd/system/bnodes-ssh.timer; systemctl daemon-reload; echo SSHL_OFF')

WHY = {'SSHL_NOIP': 'не узнал, с какого адреса входит бот', 'SSHL_NOSYSTEMD': 'на сервере нет systemd', 'SSHL_NOFW': 'не поставился iptables',
       'SSHL_NOTIMER': 'не запустился таймер, который сторожит правила', 'SSHL_BAD': 'фаервол не принял правила'}


def close(run, port: int, extra: list[str], sleep=time.sleep) -> dict:
    """Закрыть вход на пробу, войти заново, закрепить. run(cmd, timeout) — каждый раз новое соединение."""
    if 'OS_SELF' in run(STATE, 40):
        return {'state': 'skip', 'err': 'тут стоит бот или панель'}
    out = run(close_cmd(port, extra), 240)
    if 'SSHL_CLOSED' not in out:
        why = next((t for k, t in WHY.items() if k in out), 'неожиданный ответ сервера')
        run(OPEN, 60)
        return {'state': 'err', 'err': why}
    for i in range(3):
        try:
            if 'SSHL_CLOSED' in run(CONFIRM, 40):
                return {'state': 'closed', 'err': ''}
        except engine.StepError:
            pass
        if i < 2:
            sleep(15)
    return {'state': 'err', 'err': 'после закрытия бот не смог войти — сервер откроет вход сам через несколько минут'}


class SshLock:
    def __init__(self, pilot):
        self.p, self.busy, self.at = pilot, set(), 0.0

    # ── настройки ──
    def extra(self, prof: dict) -> list[str]:
        """Свои адреса группы и адрес, куда переезжает бот."""
        return [*((prof.get('auto') or {}).get('ssh_ips') or []), *(self.p.store.get('sshlock:move') or '').split()]

    def mem(self, pid: int) -> dict:
        return self.p.get(f'ssh:lock:{pid}')

    def save(self, pid: int, uuid: str, **kw) -> None:
        m = self.mem(pid)
        m[uuid] = {**(m.get(uuid) or {}), **kw}
        self.p.put(f'ssh:lock:{pid}', m)

    def view(self, prof: dict, nodes: list[dict]) -> dict:
        m, now, rows = self.mem(prof['id']), time.time(), []
        for n in nodes:
            x = m.get(n['uuid'])
            if x:
                rows.append({'uuid': n['uuid'], 'name': n.get('name') or n.get('address') or '', 'state': 'hour' if x.get('state') == 'closed' and x.get('until', 0) > now else x.get('state'),
                             'until': x.get('until') if x.get('until', 0) > now else None, 'err': x.get('err', ''), 'at': x.get('at')})
        return {'rows': rows, 'busy': prof['id'] in self.busy}

    # ── работа ──
    def runner(self, prof: dict, t: dict):
        from . import sshaccess
        node = {'ip': t['ip'], **sshaccess.to_node(t['ssh'], self.p.runner.bot_key()[0]), 'known_hosts': self.p.runner.known_hosts()}
        return (lambda cmd, timeout: engine.strip_ansi(engine.Remote(node, None).run(cmd, timeout)[1]).replace('\r', '')), node['ssh_port']

    def one(self, prof: dict, t: dict, what: str) -> dict:
        """what: keep — закрыть или отметиться; hour — открыть на час; open — открыть совсем."""
        run, port = self.runner(prof, t)
        now = int(time.time())
        try:
            if what == 'open':
                return {'state': 'open' if 'SSHL_OFF' in run(OPEN, 60) else 'err', 'err': '', 'until': 0, 'at': now}
            if what == 'hour':
                out = run(hour_cmd(), 40)
                return {'until': now + 3600, 'at': now, 'err': ''} if 'SSHL_OPEN' in out else {'at': now, 'err': 'на сервере вход не был закрыт' if 'SSHL_GONE' in out else 'не открылся'}
            if t.get('was') == 'closed':
                out = run(keep_cmd(self.extra(prof)), 60)
                if 'SSHL_CLOSED' in out or 'SSHL_OPEN' in out:
                    return {'state': 'closed', 'err': '', 'at': now}
            return {**close(run, port, self.extra(prof)), 'until': 0, 'at': now}
        except Exception as e:  # noqa: BLE001 — один сервер не мешает остальным
            return {'state': 'closed' if t.get('was') == 'closed' else 'err', 'err': str(e)[:160], 'at': now}

    async def run(self, prof: dict, what: str = 'keep', only: str = '', force: bool = False) -> list[dict]:
        pid = prof['id']
        for _ in range(300 if force else 0):        # нажали, пока идёт прежнее, — дождёмся
            if pid not in self.busy:
                break
            await asyncio.sleep(2)
        if pid in self.busy:
            return []
        self.busy.add(pid)
        try:
            nodes = await asyncio.to_thread(lambda: self.p.panel(prof).call('GET', '/api/nodes'))
            m = self.mem(pid)
            # закрытые сопровождаем, даже если нода выключена или потеряла связь с панелью
            look = [{**n, 'isDisabled': False, 'isConnected': True} if (m.get(n['uuid']) or {}).get('state') == 'closed' else n for n in nodes]
            todo, _ = await asyncio.to_thread(self.p.osup.targets, prof, look)
            now, done, gate = time.time(), [], asyncio.Semaphore(4)

            async def go(t):
                x = m.get(t['uuid']) or {}
                if only and t['uuid'] != only:
                    return
                if what == 'keep' and not force and x.get('at') and now - x['at'] < ((TICK - 60 if x.get('err') else EVERY) if x.get('state') == 'closed' else RETRY):
                    return
                if what in ('open', 'hour') and x.get('state') != 'closed' and not only:
                    if what == 'hour' or not x:
                        return
                if self.p.osup.busy(pid, t['uuid']) or pid in self.p.osup.running:
                    return
                async with gate:
                    res = await asyncio.to_thread(self.one, prof, {**t, 'was': x.get('state')}, what)
                self.save(pid, t['uuid'], **res)
                done.append({'name': t['name'], 'was': x.get('state'), 'err0': x.get('err', ''), **res})
            await asyncio.gather(*[go(t) for t in todo])
            live = {n['uuid'] for n in nodes}
            self.p.put(f'ssh:lock:{pid}', {k: v for k, v in self.mem(pid).items() if k in live})
            return sorted(done, key=lambda x: x['name'])
        finally:
            self.busy.discard(pid)

    async def tell(self, prof: dict, done: list[dict]) -> None:
        e = html.escape
        new = [x['name'] for x in done if x.get('state') == 'closed' and x['was'] != 'closed']
        bad = [x for x in done if x.get('err') and x['err'] != x['err0'] and x.get('state') != 'closed']
        out = []
        if new:
            out.append(f'🔒 <b>SSH только для бота</b> · {e(prof["name"])}\nЗакрыл вход для остальных: ' + ', '.join(map(e, new[:30])))
        if bad:
            out.append(('' if new else f'🔓 <b>SSH</b> · {e(prof["name"])}\n') + 'Остались открытыми:\n' + '\n'.join(f'• {e(x["name"])} — {e(x["err"])}' for x in bad[:20]))
        if out:
            await self.p.say(prof, '\n\n'.join(out), type_='security.ssh')

    async def tick(self, now: float) -> None:
        if now - self.at < TICK:
            return
        self.at = now
        for prof in self.p.profiles():
            if (prof.get('auto') or {}).get('ssh_lock'):
                await self.safe(prof)
            elif any(x.get('state') == 'closed' for x in self.mem(prof['id']).values()):
                await self.safe(prof, 'open')       # выключили, а до кого-то не достучались

    async def safe(self, prof: dict, what: str = 'keep', only: str = '', force: bool = False) -> None:
        try:
            await self.tell(prof, await self.run(prof, what, only, force)) if what == 'keep' else await self.run(prof, what, only, force)
        except Exception as e:  # noqa: BLE001
            log.info('ssh lock %s: %s', prof.get('id'), e)

    async def allow_move(self, ips: list[str]) -> list[str]:
        """Бот переезжает: пустить новый адрес на все закрытые ноды. Возвращает имена, где не получилось.
        Пустой список — переезд не состоялся."""
        good = []
        for ip in ips:
            try:
                good += clean_ips([ip])
            except ValueError:
                pass
        self.p.store.set('sshlock:move', ' '.join(good))
        bad = []
        for prof in self.p.profiles():
            if any(x.get('state') == 'closed' for x in self.mem(prof['id']).values()):
                try:
                    bad += [x['name'] for x in await self.run(prof, force=True) if x.get('err')]
                except engine.StepError:
                    bad.append(f'группа «{prof["name"]}» (панель не ответила)')
        return bad

