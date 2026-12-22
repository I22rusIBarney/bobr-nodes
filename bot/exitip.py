"""Отдельный IP для выхода ноды: клиенты входят на один адрес, а сайты видят другой.

Российские сервисы запоминают IP, с которого пришёл клиент, и он быстрее попадает в блокировку. Если это не адрес входа,
вход остаётся цел. Работает на самом сервере (SNAT только для новых исходящих соединений): профиль Xray в панели общий
для нескольких нод, и свой sendThrough в него не вписать. Маршруты и входящие соединения не меняются, SSH не рвётся.

Раз в 5 минут сервер сам проверяет адрес выхода: хостер его отобрал — выход идёт с основного, пока адрес не вернётся."""
from __future__ import annotations

import base64

from .engine import StepError, public_v4, server_ipv4, strip_ansi

FILE = '/etc/bnodes-exit-ip'
OWN = '/etc/bnodes-exit-ip-added'      # адреса на сервере не было, его поднял бот
SCRIPT = '/usr/local/sbin/bnodes-exit-ip'
UNIT = 'bnodes-exit-ip'
CHAIN = 'BN_EXIT'

# TCP — только с SYN, UDP — только с временных портов: ответы Hysteria2 и QUIC идут с порта сервера и должны уходить
# с того адреса, на который пришёл клиент
SH = f'''#!/bin/sh
# Bobr Nodes: отдельный IP для исходящих соединений ноды
IP=$(cat {FILE} 2>/dev/null)
off() {{ while iptables -t nat -D POSTROUTING -j {CHAIN} 2>/dev/null; do :; done; iptables -t nat -F {CHAIN} 2>/dev/null; iptables -t nat -X {CHAIN} 2>/dev/null; true; }}
[ "$1" = off ] && {{ off; exit 0; }}
[ -n "$IP" ] || exit 0
DEV=$(ip -4 route show default | awk '{{for(i=1;i<NF;i++) if($i=="dev"){{print $(i+1); exit}}}}')
SRC=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \\([0-9.]*\\).*/\\1/p' | head -1)
[ -n "$DEV" ] && [ -n "$SRC" ] && [ "$SRC" != "$IP" ] || exit 0
[ -f {OWN} ] && ip addr replace "$IP/32" dev "$DEV"
alive() {{ for u in https://www.gstatic.com/generate_204 https://cp.cloudflare.com/generate_204; do curl -4 -s -o /dev/null -m 8 --interface "$IP" "$u" && return 0; done; return 1; }}
if ! alive; then sleep 5; alive || {{ off; echo EXIT_DEAD; exit 0; }}; fi
want=$(printf '%s\\n' "-o $DEV -s $SRC $IP")
if [ "$(cat /run/bnodes-exit-ip 2>/dev/null)" = "$want" ] && iptables -t nat -C POSTROUTING -j {CHAIN} 2>/dev/null; then exit 0; fi
off
iptables -t nat -N {CHAIN}
iptables -t nat -A {CHAIN} -o "$DEV" -s "$SRC" -p tcp --syn -j SNAT --to-source "$IP" &&
iptables -t nat -A {CHAIN} -o "$DEV" -s "$SRC" -p udp --sport 32768:65535 -j SNAT --to-source "$IP" &&
iptables -t nat -I POSTROUTING 1 -j {CHAIN} && echo "$want" > /run/bnodes-exit-ip
'''
SERVICE = ('[Unit]\nDescription=Bobr Nodes: separate exit IPv4\nAfter=network-online.target docker.service\nWants=network-online.target\n'
           f'[Service]\nType=oneshot\nExecStart={SCRIPT}\n')
TIMER = '[Unit]\nDescription=Bobr Nodes: check exit IPv4\n[Timer]\nOnBootSec=20\nOnUnitActiveSec=5min\n[Install]\nWantedBy=timers.target\n'
WHO = 'who() { for u in https://api.ipify.org https://ipv4.icanhazip.com https://ifconfig.me/ip; do x=$(curl -4 -s -m 8 "$@" "$u" | tr -d " \\n\\r"); echo "$x" | grep -Eqx "[0-9]{1,3}(\\.[0-9]{1,3}){3}" && { echo "$x"; return; }; done; echo none; }; '


def _b64(s: str) -> str:
    return base64.b64encode(s.encode()).decode()


def _out(r, cmd: str, timeout: int = 60) -> str:
    return strip_ansi(r.run(cmd, timeout)[1])


def _val(out: str, key: str) -> str:
    return next((ln.split(' ', 1)[1].strip() for ln in out.splitlines() if ln.startswith(key + ' ')), '')


def status(r) -> dict:
    """{ip — заданный адрес выхода, seen — что видят сайты, on, ips — публичные адреса на сервере}"""
    out = _out(r, WHO + f'echo "XIP_SET $(cat {FILE} 2>/dev/null)"; '
               f'iptables -t nat -C POSTROUTING -j {CHAIN} 2>/dev/null && echo "XIP_ON 1"; echo "XIP_SEEN $(who)"; true')
    ip, seen = _val(out, 'XIP_SET'), _val(out, 'XIP_SEEN')
    return {'ip': ip, 'seen': '' if seen == 'none' else seen, 'on': bool(ip) and seen == ip, 'ips': server_ipv4(r)}


def turn_off(r, log) -> dict:
    _out(r, f'[ -x {SCRIPT} ] && {SCRIPT} off; systemctl disable -q --now {UNIT}.timer 2>/dev/null; '
            f"[ -f {OWN} ] && ip addr del \"$(cat {FILE})/32\" dev \"$(ip -4 route show default | awk '{{for(i=1;i<NF;i++) if($i==\"dev\"){{print $(i+1); exit}}}}')\"; "
            f'rm -f {FILE} {OWN} {SCRIPT} /run/bnodes-exit-ip /etc/systemd/system/{UNIT}.service /etc/systemd/system/{UNIT}.timer; systemctl daemon-reload; true')
    log('выход снова с основного IP')
    return status(r)


def turn_on(r, main_ip: str, want: str, used: set[str], log) -> dict:
    """want — адрес для выхода ('' — найти на сервере). used — адреса входов: выходом они быть не должны."""
    have = server_ipv4(r)
    if want:
        if not public_v4(want):
            raise StepError('нужен публичный IPv4')
        if want == main_ip or want in used:
            raise StepError(f'{want} — адрес входа. Смысл в том, чтобы вход и выход были на разных адресах')
    else:
        want = next((x for x in have if x != main_ip and x not in used), '')
        if not want:
            raise StepError('свободного второго IPv4 на сервере нет' + (' — все остальные заняты входами' if len(have) > 1 else '')
                            + '. Закажите адрес у хостера и укажите его здесь')
    old = _val(_out(r, f'echo "XIP_SET $(cat {FILE} 2>/dev/null)"'), 'XIP_SET')
    if old and old != want:
        turn_off(r, lambda _t: None)
    dev = "DEV=$(ip -4 route show default | awk '{for(i=1;i<NF;i++) if($i==\"dev\"){print $(i+1); exit}}'); "
    added = want not in have
    if added:
        if 'IP_ADDED' not in _out(r, dev + f'[ -n "$DEV" ] && ip addr add {want}/32 dev "$DEV" && echo IP_ADDED; true'):
            raise StepError(f'не удалось добавить {want} на сервер')
        log(f'{want}: адреса на сервере не было — добавил')

    def undo():
        if added:
            _out(r, dev + f'ip addr del {want}/32 dev "$DEV"; true')
    seen = _val(_out(r, 'command -v curl >/dev/null || { apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq curl >/dev/null 2>&1; }; '
                     + WHO + f'echo "XIP_SEEN $(who --interface {want})"; true', 180), 'XIP_SEEN')
    if seen != want:
        undo()
        raise StepError(f'через {want} выйти в интернет не получилось' + (f': сайты видят {seen}' if seen not in ('', 'none') else ' — хостер не довёл адрес до сервера'))
    log(f'{want}: выход в интернет есть ✓')
    out = _out(r, 'command -v iptables >/dev/null || { apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq iptables >/dev/null 2>&1; }; '
               f'echo {_b64(SH)} | base64 -d > {SCRIPT} && chmod 755 {SCRIPT} && echo {want} > {FILE} && ' + (f'touch {OWN} && ' if added else '')
               + f'echo {_b64(SERVICE)} | base64 -d > /etc/systemd/system/{UNIT}.service && echo {_b64(TIMER)} | base64 -d > /etc/systemd/system/{UNIT}.timer && '
               f'rm -f /run/bnodes-exit-ip && {SCRIPT} && systemctl daemon-reload && systemctl enable -q --now {UNIT}.timer && echo XIP_SAVED; true', 240)
    st = status(r) if 'XIP_SAVED' in out else {'on': False, 'seen': ''}
    if not st['on']:
        turn_off(r, lambda _t: None)
        undo()
        raise StepError('сервер не принял правило для исходящих соединений — вернул как было' + (f' (сайты видят {st["seen"]})' if st.get('seen') else ''))
    log(f'сайты теперь видят {want}, клиенты входят на {main_ip} ✓')
    return st
