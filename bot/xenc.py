"""Нода «только XHTTP + VLESS Encryption» — без установщика Nuvrion.

На сервере — Docker и контейнер remnawave/node; nginx и сертификат — только если не нашлось сайта-соседа.
В профиле панели два inbound'а, оба VLESS XHTTP с шифрованием VLESS Encryption (ML-KEM + X25519) и Vision:

- напрямую — на 443 через REALITY под живой сайт из той же сети (бот находит его сам, см. donor). Кто зайдёт на 443
  без ключа, получит настоящий сайт соседа: Xray прозрачно проксирует ему соединение. Подходящего соседа нет — нода
  прячется за свой сайт на своём домене (SELF: nginx на 127.0.0.1 и сертификат Let's Encrypt);
- через Cloudflare CDN — на 2083 с самоподписанным сертификатом (Cloudflare в режиме SSL «Full» его принимает):
  клиенты идут на cdn-имя ноды через Cloudflare, IP ноды им не виден. Без токена Cloudflare — только напрямую.
"""
from __future__ import annotations

import base64
import json
import re
import secrets
import shlex
import time

from . import engine

MARK = 'BOBR_XENC'
NODE_DIR = '/opt/remnanode'
CERT_DIR = '/etc/bobr-xenc'
CDN_PORT = 2083
DIRECT_PREFIX = 'XRE-'
SELF_PORT = 8443  # свой сайт для REALITY: слушает только 127.0.0.1


def tags(name: str) -> tuple[str, str]:
    """(прямой REALITY, CDN) — теги inbound уникальны в панели; CDN — с префиксом запасного XHTTP: его хосты
    ставит и чинит та же логика, что у запасного XHTTP."""
    slug = re.sub(r'[^A-Za-z0-9_-]', '-', name)[:40]
    return DIRECT_PREFIX + slug, engine.XHTTP_PREFIX + 'XENC-' + slug


def profile_name(name: str) -> str:
    return re.sub(r'[^A-Za-z0-9_ -]', '-', f'XE {name}')[:30]


def _vless(tag: str, port: int, dec: str, path: str, stream: dict) -> dict:
    return {'tag': tag, 'port': int(port), 'listen': '0.0.0.0', 'protocol': 'vless',
            'settings': {'clients': [], 'decryption': dec, 'flow': 'xtls-rprx-vision'},
            'sniffing': {'enabled': True, 'routeOnly': True, 'destOverride': ['http', 'tls', 'quic']},
            'streamSettings': {'network': 'xhttp', 'xhttpSettings': {'path': path, 'mode': 'auto'}, **stream}}


def profile_config(name: str, sni: str, private_key: str, short_id: str, dec: str, cdn: bool,
                   paths: tuple[str, str] | None = None, dest: str = '') -> dict:
    direct_tag, cdn_tag = tags(name)
    p1, p2 = paths or ('/' + secrets.token_hex(8), '/' + secrets.token_hex(8))
    inbounds = [_vless(direct_tag, 443, dec, p1, {
        'security': 'reality',
        'realitySettings': {'show': False, 'dest': dest or f'{sni}:443', 'xver': 0, 'serverNames': [sni],
                            'privateKey': private_key, 'shortIds': [short_id]}})]
    if cdn:
        inbounds.append(_vless(cdn_tag, CDN_PORT, dec, p2, {
            'security': 'tls',
            'tlsSettings': {'alpn': ['h2', 'http/1.1'], 'minVersion': '1.2', 'rejectUnknownSni': False,
                            'certificates': [{'certificateFile': f'{CERT_DIR}/cert.pem', 'keyFile': f'{CERT_DIR}/key.pem'}]}}))
    return {'log': {'loglevel': 'warning'},
            'dns': {'queryStrategy': 'UseIPv4', 'servers': [{'address': 'https://dns.google/dns-query', 'skipFallback': False}]},
            'inbounds': inbounds,
            'outbounds': [{'tag': 'DIRECT', 'protocol': 'freedom'}, {'tag': 'BLOCK', 'protocol': 'blackhole'}],
            'routing': {'rules': [{'type': 'field', 'ip': ['geoip:private'], 'outboundTag': 'BLOCK'},
                                  {'type': 'field', 'protocol': ['bittorrent'], 'outboundTag': 'BLOCK'}]}}


def hy2_profile(name: str, domain: str, obfs: str) -> dict:
    """Профиль «только Hysteria2»: UDP 443, сертификат Let's Encrypt домена ноды, Salamander."""
    slug = re.sub(r'[^A-Za-z0-9_-]', '-', name)[:40]
    base = {'inbounds': [{'tag': 'SOLO-' + slug, 'streamSettings': {'security': 'tls', 'tlsSettings': {'certificates': [
        {'certificateFile': f'/etc/letsencrypt/live/{domain}/fullchain.pem', 'keyFile': f'/etc/letsencrypt/live/{domain}/privkey.pem'}]}}}]}
    cfg = engine.add_hy2(base, engine.HY2_PORT, obfs)
    cfg['inbounds'] = [i for i in cfg['inbounds'] if str(i.get('tag', '')).startswith(engine.HY2_PREFIX)]
    return {'log': {'loglevel': 'warning'},
            'dns': {'queryStrategy': 'UseIPv4', 'servers': [{'address': 'https://dns.google/dns-query', 'skipFallback': False}]},
            'inbounds': cfg['inbounds'],
            'outbounds': [{'tag': 'DIRECT', 'protocol': 'freedom'}, {'tag': 'BLOCK', 'protocol': 'blackhole'}],
            'routing': {'rules': [{'type': 'field', 'ip': ['geoip:private'], 'outboundTag': 'BLOCK'},
                                  {'type': 'field', 'protocol': ['bittorrent'], 'outboundTag': 'BLOCK'}]}}


def compose_text(secret: str, node_port: int, image: str = 'remnawave/node:latest') -> str:
    return f'''# {MARK}
services:
  remnanode:
    image: {image}
    container_name: remnanode
    hostname: remnanode
    restart: always
    network_mode: host
    cap_add:
      - NET_ADMIN
    ulimits:
      nofile:
        soft: 1048576
        hard: 1048576
    logging:
      driver: json-file
      options:
        max-size: 100m
        max-file: "5"
    environment:
      - NODE_PORT={int(node_port)}
      - SECRET_KEY={secret}
    volumes:
      - /var/log/remnanode:/var/log/remnanode
      - {CERT_DIR}:{CERT_DIR}:ro
      - /etc/letsencrypt:/etc/letsencrypt:ro
'''


def le_cmd(domain: str, email: str = '') -> str:
    """Сертификат Let's Encrypt на домен ноды (порт 80 — на время выпуска), после продления нода перезапускается."""
    d = shlex.quote(domain)
    hook = base64.b64encode(b'#!/bin/sh\ndocker restart remnanode >/dev/null 2>&1 || true\n').decode()
    return ('command -v certbot >/dev/null || apt-get install -y -qq certbot >/dev/null 2>&1; '
            'if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then ufw allow 80/tcp comment bobr-xenc >/dev/null; fi; '
            f'if [ ! -s /etc/letsencrypt/live/{d}/fullchain.pem ]; then '
            f'certbot certonly --standalone --non-interactive --agree-tos '
            + (f'-m {shlex.quote(email)} ' if email else '--register-unsafely-without-email ') +
            f'-d {d} --preferred-challenges http >/tmp/xe-certbot.log 2>&1 || {{ echo XE_LEFAIL; tail -5 /tmp/xe-certbot.log; exit 0; }}; fi; '
            f'mkdir -p /etc/letsencrypt/renewal-hooks/deploy && echo {hook} | base64 -d > /etc/letsencrypt/renewal-hooks/deploy/bobr-xenc.sh '
            '&& chmod +x /etc/letsencrypt/renewal-hooks/deploy/bobr-xenc.sh; ')


def ensure_cert(r: engine.Remote, domain: str, log) -> str:
    """Нода этого установщика: у неё нет настоящего сертификата на домен (REALITY и CDN обходятся без него), а Hysteria2 он нужен.
    Выпускает его и возвращает домен; '' — ноду ставили иначе, сертификат возьмём из её профиля."""
    _, out = r.run(f'grep -q {MARK} {NODE_DIR}/docker-compose.yml 2>/dev/null && echo XE_MINE; true', 60)
    if 'XE_MINE' not in out:
        return ''
    if not domain:
        raise engine.StepError('для Hysteria2 нужен домен ноды: сертификат выпускается на домен, а не на IP')
    log(f"сертификат Let's Encrypt на {domain} для Hysteria2")
    out = engine.strip_ansi(r.run('export DEBIAN_FRONTEND=noninteractive; (apt-get update -qq) >/dev/null 2>&1; ' + le_cmd(domain) + 'echo XE_CERT', 600)[1])
    if 'XE_LEFAIL' in out or 'XE_CERT' not in out:
        raise engine.StepError("Let's Encrypt не выдал сертификат для Hysteria2 (нужен открытый порт 80 и A-запись домена на этот сервер): "
                               + out.split('XE_LEFAIL', 1)[-1].strip()[-300:])
    return domain


def install_cmd(domain: str, secret: str, node_port: int, panel_ips: list[str], cdn: bool,
                image: str = 'remnawave/node:latest', hy2: bool = False, email: str = '') -> str:
    """Docker и remnawave/node; для CDN — самоподписанный сертификат, для Hysteria2 — Let's Encrypt на домен ноды
    (через порт 80, продление — таймером certbot, после него нода перезапускается). Чужую ноду в /opt/remnanode
    откладывает в сторону."""
    b64 = lambda t: base64.b64encode(t.encode()).decode()  # noqa: E731
    ips = ' '.join(shlex.quote(i) for i in panel_ips if engine.is_ip(i))
    ports = [] if hy2 else [443] + ([CDN_PORT] if cdn else [])
    le = le_cmd(domain, email) if hy2 else ''
    cn = shlex.quote('/CN=' + (domain or 'localhost'))
    return (
        f': {MARK}; set +e; export DEBIAN_FRONTEND=noninteractive; '
        'systemctl disable --now bobr-relay >/dev/null 2>&1; '
        f'if [ -f {NODE_DIR}/docker-compose.yml ] && ! grep -q {MARK} {NODE_DIR}/docker-compose.yml; then '
        f'(cd {NODE_DIR} && docker compose down >/dev/null 2>&1); mv {NODE_DIR} "{NODE_DIR}.before-xenc-$(date +%Y%m%d-%H%M%S)"; '
        'echo XE_MOVED; fi; '
        f'for p in {" ".join(map(str, ports))}; do if ss -Hltnp "sport = :$p" | grep -vE \'"(rw-core|xray|docker-proxy)"\' | grep -q .; then '
        'echo "XE_BUSY $p"; ss -Hltnp "sport = :$p" | head -2; exit 0; fi; done; '
        '(apt-get update -qq; apt-get install -y -qq curl ca-certificates openssl >/dev/null) >/dev/null 2>&1; '
        'if ! command -v docker >/dev/null; then curl -fsSL https://get.docker.com | sh >/dev/null 2>&1 || '
        'apt-get install -y -qq docker.io docker-compose-v2 >/dev/null 2>&1; fi; '
        'command -v docker >/dev/null || { echo XE_NODOCKER; exit 0; }; systemctl enable --now docker >/dev/null 2>&1; '
        'docker compose version >/dev/null 2>&1 || apt-get install -y -qq docker-compose-plugin docker-compose-v2 >/dev/null 2>&1; '
        + engine.NET_TUNE + le +
        f'mkdir -p {CERT_DIR} /var/log/remnanode; '
        + (f'[ -s {CERT_DIR}/cert.pem ] || openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 3650 '
           f'-subj {cn} -keyout {CERT_DIR}/key.pem -out {CERT_DIR}/cert.pem >/dev/null 2>&1 || {{ echo XE_CERTFAIL; exit 0; }}; '
           f'chmod 644 {CERT_DIR}/cert.pem {CERT_DIR}/key.pem; ' if cdn else '') +
        f'mkdir -p {NODE_DIR} && cd {NODE_DIR} && echo {b64(compose_text(secret, node_port, image))} | base64 -d > docker-compose.yml '
        '&& chmod 600 docker-compose.yml; '
        'if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then '
        + ''.join(f'ufw allow {p}/tcp comment bobr-xenc >/dev/null; ' for p in ports)
        + (f'ufw allow {engine.HY2_PORT}/udp comment bobr-xenc >/dev/null; ' if hy2 else '') +
        (f'for ip in {ips}; do ufw allow from "$ip" to any port {int(node_port)} proto tcp comment bobr-xenc >/dev/null; done; '
         if ips else f'ufw allow {int(node_port)}/tcp comment bobr-xenc >/dev/null; ') + 'fi; '
        'timeout 600 docker compose pull -q >/dev/null 2>&1; docker compose up -d >/dev/null 2>&1 || '
        '{ echo XE_UPFAIL; docker compose up -d 2>&1 | tail -5; exit 0; }; sleep 4; '
        'docker ps --format "{{.Names}} {{.Status}}" | grep -q "^remnanode Up" && echo XE_OK || '
        '{ echo XE_DOWN; docker logs --tail 8 remnanode 2>&1; }')


def installed(r: engine.Remote, hy2: bool = False, domain: str = '') -> bool:
    """Повтор задачи: нода этого установщика уже стоит и работает — ставить заново не нужно."""
    cert = f' && [ -s /etc/letsencrypt/live/{shlex.quote(domain)}/fullchain.pem ]' if hy2 else ''
    _, out = r.run(f'grep -q {MARK} {NODE_DIR}/docker-compose.yml 2>/dev/null && '
                   f'docker ps --format "{{{{.Names}}}} {{{{.Status}}}}" | grep -q "^remnanode Up"{cert} && echo XE_HAVE; true', 60)
    return 'XE_HAVE' in engine.strip_ansi(out)


def install(r: engine.Remote, domain: str, secret: str, node_port: int, panel_ips: list[str], cdn: bool, log,
            hy2: bool = False, email: str = '') -> None:
    log(('ставлю ноду Hysteria2: Docker, сертификат Let\'s Encrypt' if hy2 else 'ставлю ноду XHTTP + VLESS Encryption: Docker')
        + ' и remnawave/node' + (', сертификат для CDN' if cdn and not hy2 else '') + ' (до 5 минут)')
    rc, out = r.run(install_cmd(domain, secret, node_port, panel_ips, cdn and not hy2, hy2=hy2, email=email), 1200)
    out = engine.strip_ansi(out)
    if 'NET_BBR' in out:
        log('сеть сервера настроена: BBR + fq, буферы TCP/UDP по памяти, TCP Fast Open')
    if 'XE_MOVED' in out:
        log('прежняя нода на сервере остановлена и отложена в /opt/remnanode.before-xenc-…')
    if 'XE_BUSY' in out:
        raise engine.StepError('порт ' + out.split('XE_BUSY', 1)[1].strip()[:200] + ' на сервере занят другой программой — '
                               'поставьте ноду заново с переустановкой системы')
    if 'XE_NODOCKER' in out:
        raise engine.StepError('не удалось поставить Docker')
    if 'XE_LEFAIL' in out:
        raise engine.StepError("Let's Encrypt не выдал сертификат (нужен открытый порт 80 и A-запись домена на этот сервер): "
                               + out.split('XE_LEFAIL', 1)[1].strip()[-300:])
    if 'XE_CERTFAIL' in out:
        raise engine.StepError('не удалось сделать сертификат для CDN (openssl)')
    if 'XE_UPFAIL' in out or 'XE_DOWN' in out:
        raise engine.StepError('контейнер ноды не запустился: ' + out.strip()[-300:])
    if 'XE_OK' not in out:
        raise engine.StepError('нода не поставилась: ' + (out.strip()[-300:] or f'код {rc}'))
    log('remnawave/node запущен')


def self_conf(domain: str) -> str:
    """nginx со своим сайтом для REALITY: только 127.0.0.1, TLS 1.3 и HTTP/2, сертификат домена ноды."""
    live = f'/etc/letsencrypt/live/{domain}'
    return f"""# {MARK}
server {{
    listen 127.0.0.1:{SELF_PORT} ssl http2 default_server;
    server_name {domain};
    ssl_certificate {live}/fullchain.pem;
    ssl_certificate_key {live}/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_ecdh_curve X25519:prime256v1;
    server_tokens off;
    access_log off;
    root /var/www/bobr-self;
    index index.html;
    location / {{ try_files $uri $uri/ =404; }}
    location ~ /\\. {{ deny all; }}
}}
""".replace('\\\\', '\\')


def self_cmd(domain: str, email: str, files: dict[str, bytes]) -> str:
    """Свой сайт на сервере: nginx на 127.0.0.1, сертификат Let's Encrypt (порт 80 — только на время выпуска и продления)."""
    from . import decoy
    b64 = lambda t: base64.b64encode(t.encode()).decode()  # noqa: E731
    d = shlex.quote(domain)
    hook = '#!/bin/sh\nsystemctl reload nginx >/dev/null 2>&1 || true\n'
    return (
        f': {MARK}-SELF; set +e; export DEBIAN_FRONTEND=noninteractive; '
        '(apt-get update -qq; apt-get install -y -qq nginx certbot openssl curl) >/dev/null 2>&1; '
        'command -v nginx >/dev/null && command -v certbot >/dev/null || { echo XS_NOPKG; exit 0; }; '
        'rm -f /etc/nginx/sites-enabled/default; systemctl restart nginx >/dev/null 2>&1; '  # освобождаем порт 80 для certbot
        'if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then ufw allow 80/tcp comment bobr-xenc >/dev/null; fi; '
        f'if [ ! -s /etc/letsencrypt/live/{d}/fullchain.pem ]; then certbot certonly --standalone --non-interactive --agree-tos '
        + (f'-m {shlex.quote(email)} ' if email else '--register-unsafely-without-email ')
        + f'-d {d} --preferred-challenges http >/tmp/xs-certbot.log 2>&1 || {{ echo XS_LEFAIL; tail -5 /tmp/xs-certbot.log; exit 0; }}; fi; '
        f'rm -rf /var/www/bobr-self && mkdir -p /var/www/bobr-self && echo {decoy.pack(files)} | base64 -d | tar -xz -C /var/www/bobr-self '
        '&& chmod -R a+rX /var/www/bobr-self; '
        f'echo {b64(self_conf(domain))} | base64 -d > /etc/nginx/conf.d/bobr-self.conf; '
        f'mkdir -p /etc/letsencrypt/renewal-hooks/deploy && echo {b64(hook)} | base64 -d > /etc/letsencrypt/renewal-hooks/deploy/bobr-self.sh '
        '&& chmod +x /etc/letsencrypt/renewal-hooks/deploy/bobr-self.sh; '
        'nginx -t >/tmp/xs-nginx.log 2>&1 || { echo XS_CONF; tail -3 /tmp/xs-nginx.log; exit 0; }; '
        'systemctl enable nginx >/dev/null 2>&1; systemctl restart nginx >/dev/null 2>&1; sleep 1; '
        f'[ "$(curl -s -o /dev/null -w "%{{http_code}}" --max-time 10 --noproxy "*" --resolve {d}:{SELF_PORT}:127.0.0.1 https://{d}:{SELF_PORT}/)" = 200 ] '
        '&& echo XS_OK || echo XS_DOWN')


def self_site(r: engine.Remote, domain: str, email: str, log) -> bool:
    """Поставить свой сайт для REALITY; False — не вышло (в журнале — почему)."""
    from . import decoy
    files = decoy.own_site(domain, log)
    log(f'прячу ноду за свой сайт на {domain}: nginx и сертификат Let\'s Encrypt')
    out = engine.strip_ansi(r.run(self_cmd(domain, email, files), 600)[1])
    if 'XS_OK' in out:
        return True
    why = ("Let's Encrypt не выдал сертификат: " + out.split('XS_LEFAIL', 1)[1].strip()[-250:] if 'XS_LEFAIL' in out else
           'не поставились nginx и certbot' if 'XS_NOPKG' in out else 'сайт не открылся: ' + out.strip()[-250:])
    log(f'⚠️ свой сайт не заработал — {why}')
    return False


def pick_sni(r: engine.Remote, node: dict, prof: dict, panel, log, mine: set[str] = frozenset()) -> tuple[str, str]:
    """(SNI, dest) для REALITY: живой сайт из той же сети, иначе свой сайт на домене ноды, иначе сосед попроще.
    Известные чужие сайты не ставим: их имя на IP хостера — готовый признак подмены. mine — имена самой этой ноды: их можно оставить."""
    from . import donor
    if (who := donor.own_only(node['ip'])):
        log(f'только свой сайт: чужие имена здесь запрещены ({who})')
        if node.get('domain') and self_site(r, node['domain'], prof.get('email') or '', log):
            return node['domain'], f'127.0.0.1:{SELF_PORT}'
        raise engine.StepError('свой сайт на домене ноды не заработал, а чужой у этого хостера ставить нельзя: сервер могут заблокировать. '
                               'Проверьте домен и повторите или поставьте ноду встроенным установщиком')
    used, own = donor.own_domains(panel)
    used = used - set(mine)
    d = donor.find(r, node['ip'], log, skip=used, own=own | {node['domain']})
    if not (d and d['solid']):
        if d:
            log(f'среди соседей только сомнительный сайт {d["name"]} — сначала пробую свой')
        if node.get('domain') and self_site(r, node['domain'], prof.get('email') or '', log):
            log(f'SNI для REALITY: {node["domain"]} (свой сайт)')
            return node['domain'], f'127.0.0.1:{SELF_PORT}'
        if not d:
            raise engine.StepError('не нашлось, под какой сайт спрятать ноду: живых сайтов среди соседей нет, а свой не заработал. '
                                   'Повторите задачу или поставьте ноду встроенным установщиком')
    log(f'SNI для REALITY: {d["name"]}' + (f' ({d["about"]})' if d['about'] else ''))
    return d['name'], ''


# ───────── сменить сайт для маскировки без переустановки ─────────
def reality_in(profile: dict | None) -> dict | None:
    """Прямой inbound этого установщика (REALITY) в профиле панели; None — нода поставлена иначе."""
    return next((i for i in ((profile or {}).get('config') or {}).get('inbounds') or [] if str(i.get('tag') or '').startswith(DIRECT_PREFIX)
                 and (i.get('streamSettings') or {}).get('security') == 'reality'), None)


def mask_now(profile: dict | None) -> dict | None:
    """Под какой сайт нода спрятана сейчас: {'mode': 'reality', 'donor', 'own'} — own: свой сайт на самой ноде."""
    i = reality_in(profile)
    if not i:
        return None
    rs = i['streamSettings'].get('realitySettings') or {}
    return {'mode': 'reality', 'donor': (rs.get('serverNames') or [''])[0], 'own': str(rs.get('dest') or rs.get('target') or '').startswith('127.0.0.1:')}


def seen_cmd(name: str, wait: int = 0, trust: bool = True) -> str:
    """Что нода отвечает на 443 тому, кто пришёл без ключа с этим именем. trust — сертификат должен быть настоящим и на это имя:
    так видно, что новое имя уже действует. MASK_OK / MASK_BAD."""
    q = shlex.quote(name)
    return (f': BOBR_MASK; end=$(( $(date +%s) + {int(wait)} )); while :; do '
            f'c=$(curl -s{"" if trust else "k"} -o /dev/null -w "%{{http_code}}" --max-time 8 --noproxy "*" --tlsv1.3 --resolve {q}:443:127.0.0.1 https://{q}/ 2>/dev/null); '
            '[ -n "$c" ] && [ "$c" != 000 ] && { echo "MASK_OK $c"; exit 0; }; '
            '[ "$(date +%s)" -ge "$end" ] && { echo MASK_BAD; exit 0; }; sleep 3; done')


def fits_cmd(name: str) -> str:
    """Годится ли сайт, который указали вручную: открывается с ноды по TLS 1.3 и HTTP/2, главная — 200, есть X25519."""
    q = shlex.quote(name)
    return (f': BOBR_MASK; curl -s -o /dev/null -w "FIT %{{http_code}} %{{http_version}}\n" --max-time 12 --noproxy "*" --tlsv1.3 --http2 https://{q}/ 2>/dev/null; '
            f'timeout 12 openssl s_client -connect {q}:443 -servername {q} -tls1_3 -groups X25519 </dev/null 2>/dev/null | grep -q "TLSv1.3" && echo FIT_X25519; true')


def check_manual(r: engine.Remote, name: str, own: set[str], log) -> None:
    from . import donor
    if donor.BRANDS.search(name):
        raise engine.StepError(f'{name} — крупный бренд: его имя на IP хостера сразу выдаёт подмену. Укажите небольшой сайт')
    if donor.base_of(name) in {donor.base_of(x) for x in own if x}:
        raise engine.StepError('это домен ваших нод — для своего сайта есть кнопка «Свой сайт на домене ноды»')
    log(f'проверяю {name} с ноды')
    out = engine.strip_ansi(r.run(fits_cmd(name), 40)[1])
    m = re.search(r'FIT (\d+) (\S+)', out)
    code, ver = (m[1], m[2]) if m else ('000', '')
    why = ('не открывается с ноды по TLS 1.3' if code == '000' else f'главная страница отвечает {code}, а нужно 200' if code != '200' else
           'не умеет HTTP/2' if ver != '2' else 'не поддерживает X25519' if 'FIT_X25519' not in out else '')
    if why:
        raise engine.StepError(f'{name} не подходит: {why}')


def change_mask(panel: engine.Panel, uuid: str, r: engine.Remote, node: dict, prof: dict, log, mode: str = 'auto', name: str = '') -> dict:
    """Другой сайт для REALITY на работающей ноде: ключи, пути и порт прежние. mode: auto — подобрать (или взять name), own — свой сайт.
    Прежнее имя остаётся вторым: клиенты со старой подпиской и мосты ходят дальше. Нода не заработала с новым — всё как было."""
    from . import donor
    pnode = next((n for n in panel.call('GET', '/api/nodes') if n['uuid'] == uuid), None) or {}
    cp = (pnode.get('configProfile') or {}).get('activeConfigProfileUuid')

    def load() -> tuple[dict, dict]:
        pr = next((p for p in panel.call('GET', '/api/config-profiles')['configProfiles'] if p['uuid'] == cp), None)
        i = reality_in(pr)
        if not i:
            raise engine.StepError('нода поставлена другим установщиком — у неё нет REALITY этого вида')
        return pr, i
    pr, i = load()
    if sum((n.get('configProfile') or {}).get('activeConfigProfileUuid') == cp for n in panel.call('GET', '/api/nodes')) > 1:
        raise engine.StepError(f'профиль «{pr["name"]}» общий у нескольких нод — смена сайта задела бы и их')
    rs = i['streamSettings']['realitySettings']
    names, was = [x for x in rs.get('serverNames') or [] if x], mask_now(pr)
    if mode == 'own':
        if not self_site(r, node['domain'], prof.get('email') or '', log):
            raise engine.StepError('свой сайт не заработал — нода осталась с прежним')
        sni, dest = node['domain'], f'127.0.0.1:{SELF_PORT}'
    elif name:
        if (who := donor.own_only(node['ip'])):
            raise engine.StepError(f'чужой сайт у этого хостера ставить нельзя ({who}) — выберите «Свой сайт на домене ноды»')
        check_manual(r, name, donor.own_domains(panel)[1], log)
        sni, dest = name, ''
    else:
        sni, dest = pick_sni(r, node, prof, panel, log, mine=set(names))
    dest = dest or f'{sni}:443'
    if names[:1] == [sni] and dest == str(rs.get('dest') or rs.get('target') or ''):
        log(f'лучше нынешнего не нашлось — остаётся {sni}')
        return {**was, 'up': True, 'same': True}
    old = names[0] if names and names[0] != sni and not donor.BRANDS.search(names[0]) else ''
    moved: list[tuple[str, str]] = []    # хосты, где имя вписано вручную: (uuid, прежнее)

    def put(new_names: list[str], new_dest: str) -> dict:
        with engine.PANEL_LOCK:
            fresh, inb = load()          # профиль мог измениться, пока шёл поиск
            x = inb['streamSettings']['realitySettings']
            x.pop('target', None)
            x.update({'serverNames': new_names, 'dest': new_dest})
            panel.call('PATCH', '/api/config-profiles', {'uuid': fresh['uuid'], 'config': fresh['config']})
            return next((a for a in fresh.get('inbounds') or [] if a.get('tag') == inb['tag']), {})
    log(f'меняю в панели: {names[0] if names else "—"} → {sni}')
    a = put([sni, *([old] if old else [])], dest)
    ok = 'MASK_OK' in r.run(seen_cmd(sni, 90), 130)[1]
    if not ok:
        put(names, str(rs.get('dest') or rs.get('target') or ''))
        raise engine.StepError(f'с {sni} нода за полторы минуты не заработала — вернул {names[0] if names else "как было"}')
    for h in panel.call('GET', '/api/hosts'):
        if h.get('sni') and h['sni'] in names and h['sni'] != sni and a.get('uuid') and (h.get('inbound') or {}).get('configProfileInboundUuid') == a['uuid']:
            panel.call('PATCH', '/api/hosts', {'uuid': h['uuid'], 'sni': sni})
            moved.append((h['uuid'], h['sni']))
    if moved:
        log(f'имя сайта обновлено в хостах: {len(moved)}')
    still = bool(old) and 'MASK_OK' in r.run(seen_cmd(old, 0, trust=False), 30)[1]
    log(f'готово: нода спрятана под {sni}' + (' (свой сайт)' if dest.startswith('127.') else '') + '. '
        + ('Прежние подписки тоже должны работать, новое имя клиенты получат при обновлении' if still else 'Клиентам нужно обновить подписку'))
    return {'mode': 'reality', 'donor': sni, 'own': dest.startswith('127.'), 'up': True, 'old_ok': still}


def tune_hosts(panel: engine.Panel, node: dict, direct_uuid: str, cdn_uuid: str | None, log) -> None:
    """Хост через CDN — как прямой: скрытый и с тегами, если хосты ноды уходят в балансировщик или общий тег.
    IP уже заблокирован в России — прямой хост скрыт и без тегов: толку от него нет, а балансировщик его не возьмёт."""
    from .viaexit import is_copy
    opts = node.get('host') or {}
    tags = [t for t in (opts.get('tags') or []) if re.fullmatch(r'[A-Z0-9_:]{1,36}', t)]
    hidden = bool(opts.get('hidden', opts.get('mode') == 'balancer'))
    for h in panel.call('GET', '/api/hosts'):
        if is_copy(h):  # служебная копия для серверов продавца — её ведёт сама подписка продавца
            continue
        if h.get('xrayJsonTemplateUuid'):  # хост-балансировщик страны: он и есть то, что видят клиенты — не трогаем
            continue
        iu = str(((h.get('inbound') or {}).get('configProfileInboundUuid')) or '')
        if cdn_uuid and iu == cdn_uuid and (hidden or tags):
            panel.call('PATCH', '/api/hosts', {'uuid': h['uuid'], **({'isHidden': True} if hidden else {}), **({'tags': tags} if tags else {})})
            log(f'панель: хост «{h.get("remark", "")}» — ' + ', '.join(x for x in ('скрытый' if hidden else '',
                                                                               f'теги {", ".join(tags)}' if tags else '') if x))
        elif iu == direct_uuid and node.get('ip_blocked') and cdn_uuid:
            panel.call('PATCH', '/api/hosts', {'uuid': h['uuid'], 'isHidden': True, 'tags': []})
            log(f'панель: прямой хост «{h.get("remark", "")}» скрыт — IP заблокирован в России, клиенты идут через ☁️. '
                'Когда IP разблокируют, сделайте его видимым (и верните теги, если хосты в балансировщике)')


def deploy(node: dict, prof: dict, logfile, log, stage, check_tries: int = 18, check_every: int = 10) -> str:
    """Установка ноды «только XHTTP + VLESS Encryption» (см. описание модуля)."""
    from . import donor
    from . import xbridge as xb
    panel = engine.Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers'))
    secret = panel.secret_key()
    node_port = int(prof.get('node_port') or 2222)
    cf = engine.Cloudflare(prof['cf_token']) if prof.get('cf_token') else None
    cdn = cf is not None
    if not cdn:
        log('⚠️ нет токена Cloudflare — нода будет только напрямую, без CDN')

    if not prof.get('skip_dns') and cf:
        stage('dns')
        cf.upsert_a(node['domain'], node['ip'], log)
        engine.wait_dns(node['domain'], node['ip'], log, cf=cf)

    stage('ssh')
    r = engine.Remote(node, logfile)
    engine.wait_ssh(r, log)
    engine.add_keys(r, prof.get('ssh_pubkey') or '', log)

    stage('install')
    direct_tag, cdn_tag = tags(node['name'])
    prev = next((p for p in panel.call('GET', '/api/config-profiles')['configProfiles'] if p['name'] == profile_name(node['name'])), None)
    prev_in = next((i for i in ((prev or {}).get('config') or {}).get('inbounds', []) if i.get('tag') == direct_tag), {})
    prev_rs = (prev_in.get('streamSettings') or {}).get('realitySettings') or {}
    prev_sni, prev_dest = (prev_rs.get('serverNames') or [''])[0], str(prev_rs.get('dest') or prev_rs.get('target') or '')
    keep = prev_sni and not donor.BRANDS.search(prev_sni)  # раньше бот мог поставить www.microsoft.com — его меняем
    if keep and not prev_dest.startswith('127.0.0.1:') and donor.own_only(node['ip']):
        keep = False    # прежде бот поставил чужой сайт, а хостер это запрещает
    if keep and prev_dest.startswith('127.0.0.1:'):  # свой сайт: на переустановленном сервере его нужно вернуть
        keep = self_site(r, node['domain'], prof.get('email') or '', log)
    if node.get('sni') and not donor.own_only(node['ip']):
        sni, dest = node['sni'], ''
    elif keep:  # повтор: SNI — прежний, соседей заново не ищем
        sni, dest = prev_sni, prev_dest if prev_dest.startswith('127.0.0.1:') else ''
        log(f'SNI для REALITY: {sni} (как в прошлый раз)')
    else:
        sni, dest = pick_sni(r, node, prof, panel, log)
    if installed(r):
        log('нода на сервере уже стоит и работает — установку пропускаю, продолжаю с панели')
    else:
        install(r, node['domain'], secret, node_port, prof['outgoing_ips'].split(), cdn, log)

    stage('panel')
    # свой порт и Final Mask относятся к TCP-ноде установщика; здесь хосты ставит сам модуль
    node = {**node, 'host': {k: v for k, v in (node.get('host') or {}).items() if k not in ('port', 'final_mask', 'stealth')}}
    squads = list(node['squads']) if node.get('squads') is not None else \
        [x for x in re.split(r'[\s,]+', prof.get('squads') or '') if x]
    with engine.PANEL_LOCK:
        pname = profile_name(node['name'])
        profiles = panel.call('GET', '/api/config-profiles')['configProfiles']
        have = next((p for p in profiles if p['name'] == pname), None)
        if have:  # повтор задачи: ключи и пути — прежние, клиенты не теряют подписку
            old = {i['tag']: i for i in (have.get('config') or {}).get('inbounds', [])}
            d_in = old.get(direct_tag) or {}
            rs = (d_in.get('streamSettings') or {}).get('realitySettings') or {}
            priv, sid = rs.get('privateKey') or xb.reality_keys()[0], (rs.get('shortIds') or [secrets.token_hex(8)])[0]
            dec = (d_in.get('settings') or {}).get('decryption') or engine.vless_decryption()
            paths = tuple(((old.get(t) or {}).get('streamSettings') or {}).get('xhttpSettings', {}).get('path')
                          or '/' + secrets.token_hex(8) for t in (direct_tag, cdn_tag))
            cfg = profile_config(node['name'], sni, priv, sid, dec, cdn, paths, dest)
            panel.call('PATCH', '/api/config-profiles', {'uuid': have['uuid'], 'config': cfg})
            log(f'панель: профиль «{pname}» обновлён (SNI {sni})')
        else:
            cfg = profile_config(node['name'], sni, xb.reality_keys()[0], secrets.token_hex(8), engine.vless_decryption(), cdn, dest=dest)
            panel.call('POST', '/api/config-profiles', {'name': pname, 'config': cfg})
            log(f'панель: профиль «{pname}» создан (REALITY под {sni}' + (', CDN' if cdn else '') + ')')
        pr = next(p for p in panel.call('GET', '/api/config-profiles')['configProfiles'] if p['name'] == pname)
        d_in = next(i for i in pr['inbounds'] if i['tag'] == direct_tag)
        c_in = next((i for i in pr['inbounds'] if i['tag'] == cdn_tag), None)
        panel.attach(node, pr, [d_in], squads, node_port, log, tls=False, also=[c_in] if c_in else [])
        for h in panel.call('GET', '/api/hosts'):  # прямой хост: отпечаток и XMUX — как у остальных XHTTP-хостов
            if str(((h.get('inbound') or {}).get('configProfileInboundUuid')) or '') == d_in['uuid']:
                panel.call('PATCH', '/api/hosts', {'uuid': h['uuid'], 'fingerprint': engine.FP,
                                                   'xhttpExtraParams': json.loads(json.dumps(engine.XHTTP_EXTRA))})
        if c_in:
            try:
                panel.xhttp_publish({**pr, 'config': cfg}, node['domain'], node['ip'], node.get('remark') or node['name'],
                                    cf, log, mode='cdn')
            except engine.StepError as e:  # CDN — второй путь: без него нода всё равно работает напрямую
                log(f'⚠️ хост через CDN не создан: {e}')
        tune_hosts(panel, node, d_in['uuid'], (c_in or {}).get('uuid'), log)

    stage('check')
    for attempt in range(check_tries):
        st = panel.node_state(node['ip'], node.get('domain', '')) or {}
        if st.get('isConnected'):
            log('нода подключилась к панели ✓')
            return 'готово'
        log(f'жду подключения ноды к панели ({attempt + 1}/{check_tries})' +
            (f': {st["lastStatusMessage"]}' if st.get('lastStatusMessage') else ''))
        time.sleep(check_every)
    raise engine.StepError('нода установлена, но к панели так и не подключилась — проверьте порт API и фаервол')


def deploy_hy2(node: dict, prof: dict, logfile, log, stage, check_tries: int = 18, check_every: int = 10) -> str:
    """Нода «только Hysteria2 + Salamander»: Docker, сертификат Let's Encrypt и remnawave/node — без Nuvrion и TCP-входа."""
    panel = engine.Panel(prof['panel_url'], prof['panel_token'], prof.get('panel_cookie', ''), prof.get('panel_headers'))
    secret = panel.secret_key()
    node_port = int(prof.get('node_port') or 2222)
    if not prof.get('cf_token'):
        raise engine.StepError('нужен токен Cloudflare: сертификату Hysteria2 нужна A-запись домена ноды')
    cf = engine.Cloudflare(prof['cf_token'])
    if not prof.get('skip_dns'):
        stage('dns')
        cf.upsert_a(node['domain'], node['ip'], log)
        engine.wait_dns(node['domain'], node['ip'], log, cf=cf)

    stage('ssh')
    r = engine.Remote(node, logfile)
    engine.wait_ssh(r, log)
    engine.add_keys(r, prof.get('ssh_pubkey') or '', log)

    stage('install')
    if installed(r, hy2=True, domain=node['domain']):
        log('нода и сертификат на сервере уже есть — установку пропускаю, продолжаю с панели')
    else:
        install(r, node['domain'], secret, node_port, prof['outgoing_ips'].split(), False, log, hy2=True, email=prof.get('email', ''))

    stage('panel')
    node = {**node, 'host': {'mode': 'simple'}}  # хост Hysteria2 ставит hy2_publish
    squads = list(node['squads']) if node.get('squads') is not None else \
        [x for x in re.split(r'[\s,]+', prof.get('squads') or '') if x]
    with engine.PANEL_LOCK:
        pname = re.sub(r'[^A-Za-z0-9_ -]', '-', f'HY {node["name"]}')[:30]
        profiles = panel.call('GET', '/api/config-profiles')['configProfiles']
        have = next((p for p in profiles if p['name'] == pname), None)
        obfs = (engine.hy2_of((have or {}).get('config')) or {}).get('obfs') or secrets.token_hex(16)  # повтор — прежний пароль
        cfg = hy2_profile(node['name'], node['domain'], obfs)
        if have:
            panel.call('PATCH', '/api/config-profiles', {'uuid': have['uuid'], 'config': cfg})
            log(f'панель: профиль «{pname}» обновлён')
        else:
            panel.call('POST', '/api/config-profiles', {'name': pname, 'config': cfg})
            log(f'панель: профиль «{pname}» создан (Hysteria2 + Salamander на UDP {engine.HY2_PORT})')
        pr = next(p for p in panel.call('GET', '/api/config-profiles')['configProfiles'] if p['name'] == pname)
        hin = [i for i in pr['inbounds'] if str(i['tag']).startswith(engine.HY2_PREFIX)]
        panel.attach(node, pr, [], squads, node_port, log, tls=False, also=hin)
        panel.hy2_publish({**pr, 'config': cfg}, node['domain'], node.get('remark') or node['name'], None, log)

    stage('check')
    for attempt in range(check_tries):
        st = panel.node_state(node['ip'], node.get('domain', '')) or {}
        if st.get('isConnected'):
            log('нода подключилась к панели ✓')
            return 'готово'
        log(f'жду подключения ноды к панели ({attempt + 1}/{check_tries})' +
            (f': {st["lastStatusMessage"]}' if st.get('lastStatusMessage') else ''))
        time.sleep(check_every)
    raise engine.StepError('нода установлена, но к панели так и не подключилась — проверьте порт API и фаервол')
