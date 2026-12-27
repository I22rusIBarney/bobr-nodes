"""Своя страница-приманка ноды вместо общей «PokéHabitat» установщика Nuvrion.

Установщик Nuvrion отдаёт на 443 без ключа (и на чужой SNI) один и тот же сайт-игру на всех нодах в мире. Ответ «как
сайт» спасает от активного зондирования, но одинаковый сайт на многих IP легко связать: нашли один — нашли все.
Здесь для каждой ноды собирается свой небольшой статический сайт (тема, название, город, цвета, страницы — случайные),
кладётся в /var/www/decoy (прежний — в /var/www/decoy.nuvrion), а игровой API установщика снаружи закрывается (404).
Сама игра на сервере остаётся: её проверяет `installer.sh --check`, по которому бот судит о готовности ноды.
"""
from __future__ import annotations

import base64
import html
import io
import json
import random
import re
import secrets
import shlex
import tarfile
import time

from . import engine

_RNG = random.SystemRandom()
MARK = 'BOBR_DECOY'
WRITER = None   # нейросеть, которая пишет содержание своего сайта (disguise.writer); ставит main
SITE = '/var/www/decoy'
BACKUP = '/var/www/decoy.nuvrion'
NGINX = '/opt/remnanode/nginx.conf'
# перезапуск службы приманки. Бывает, что сокеты держит nginx, запущенный мимо systemd (установщиком при первой
# установке): restart его не трогает, и новый nginx не может занять сокеты — «Address already in use». Или файлы
# сокетов остались от nginx, который завершился, не убрав их. Тогда останавливаем службу, гасим такой nginx,
# убираем никем не слушаемые файлы сокетов и запускаем службу заново
SOCKS = '/opt/remnanode/fallback-sockets/h1.sock /opt/remnanode/fallback-sockets/h2.sock'
# сервер выключился рывком — файлы сокетов остались, и служба установщика не поднимается уже никогда: bind() на существующий файл —
# «Address already in use». Дополнение к службе убирает их перед каждым запуском (к этому времени прежний nginx службы уже остановлен)
DROPIN = '/etc/systemd/system/nuvrion-decoy.service.d/bobr-sockets.conf'
# процессы ищем с начала строки (^): без этого шаблон находит в списке процессов и саму эту команду, и pkill убивает её на полпути
RESTART = ('rs() { '
           f'if systemctl cat nuvrion-decoy >/dev/null 2>&1 && [ ! -f {DROPIN} ]; then mkdir -p $(dirname {DROPIN}); '
           f'printf "[Service]\\nExecStartPre=/bin/rm -f {SOCKS}\\n" > {DROPIN}; systemctl daemon-reload; fi; '
           'systemctl reset-failed nuvrion-decoy >/dev/null 2>&1; '
           'systemctl restart nuvrion-decoy >/dev/null 2>&1; sleep 1; systemctl is-active --quiet nuvrion-decoy && return 0; '
           'systemctl stop nuvrion-decoy >/dev/null 2>&1; '
           'for p in $(pgrep -f "^nginx: master process .*/opt/remnanode/nginx[.]conf"); do kill -QUIT $p; sleep 2; pkill -KILL -P $p; kill -KILL $p 2>/dev/null; done; '
           # файлы убираем, только если их никто не слушает
           f'ss -xlH 2>/dev/null | grep -q "/opt/remnanode/fallback-sockets/" || rm -f {SOCKS}; '
           'systemctl reset-failed nuvrion-decoy >/dev/null 2>&1; '
           'systemctl start nuvrion-decoy >/dev/null 2>&1; sleep 1; systemctl is-active --quiet nuvrion-decoy && return 0; '
           'echo DECOY_DOWN; journalctl -u nuvrion-decoy -n 4 --no-pager -o cat 2>/dev/null | tail -4; return 1; }; ')

# исходный nginx.conf и сайт сохраняются один раз. Но если с тех пор установщик обновили, копия устарела: в ней другие пути,
# и собранный из неё конфиг не проходит проверку. Нынешние файлы не наши — значит, исходные именно они, копию обновляем
FRESH = (f'if ! grep -q "bobr-masq\\|/api/game/ {{ return 404; }}" {NGINX} && [ ! -f {SITE}/.bobr-decoy ]; then '
         f'cp -a {NGINX} {NGINX}.nuvrion; rm -rf {BACKUP}; cp -a {SITE} {BACKUP}; fi; ')
# nginx -t пробует создать pid-файл, а его каталог в /run живёт, только пока служба запущена: служба лежит — проверка
# падает «No such file or directory» и до запуска дело не доходит. Создаём каталог сами, дальше им займётся systemd
RUNDIR = f'D=$(sed -n "s/^ *pid  *\\(\\/run\\/.*\\)\\/[^/]*;.*/\\1/p" {NGINX} | head -1); [ -z "$D" ] || [ -d "$D" ] || mkdir -p "$D"; '
# служба может запуститься и тут же упасть — «поставлено» говорим, только если она прожила несколько секунд
STAYS = ('{ sleep 4; systemctl is-active --quiet nuvrion-decoy || { echo "DECOY_WHY служба приманки запустилась и сразу упала"; false; }; } ')

THEMES = [
    ('Interiors', 'Interior design studio', ['Residential interiors', 'Kitchen planning', 'Lighting design', 'Colour consultations',
                                              'Small office fit-outs'], ['room', 'light', 'texture', 'layout']),
    ('Cycles', 'Bicycle repair workshop', ['Full service', 'Wheel building', 'Brake and gear tuning', 'E-bike diagnostics',
                                           'Winter storage'], ['ride', 'wheel', 'chain', 'route']),
    ('Studio', 'Photography studio', ['Portrait sessions', 'Product photography', 'Event coverage', 'Studio rental',
                                      'Print and framing'], ['light', 'frame', 'session', 'portrait']),
    ('Translations', 'Translation agency', ['Legal documents', 'Technical manuals', 'Website localisation', 'Certified copies',
                                            'Interpreting'], ['text', 'language', 'deadline', 'glossary']),
    ('Bakery', 'Neighbourhood bakery', ['Sourdough bread', 'Seasonal pastries', 'Celebration cakes', 'Coffee and breakfast',
                                        'Wholesale for cafés'], ['dough', 'oven', 'morning', 'flour']),
    ('Gardens', 'Garden landscaping', ['Garden design', 'Planting plans', 'Lawn care', 'Paving and paths', 'Seasonal maintenance'],
     ['garden', 'season', 'plant', 'soil']),
    ('Ceramics', 'Ceramics workshop', ['Wheel classes', 'Hand-building', 'Glazing evenings', 'Commissioned tableware',
                                       'Kiln firing'], ['clay', 'glaze', 'kiln', 'form']),
    ('Bookkeeping', 'Bookkeeping for small businesses', ['Monthly bookkeeping', 'Payroll', 'VAT returns', 'Year-end accounts',
                                                         'Cash-flow planning'], ['ledger', 'invoice', 'quarter', 'report']),
    ('Tuning', 'Piano tuning and repair', ['Tuning visits', 'Regulation', 'String replacement', 'Restoration', 'Moving advice'],
     ['key', 'string', 'pitch', 'room']),
    ('Print', 'Small print shop', ['Business cards', 'Posters', 'Letterpress invitations', 'Booklets', 'Design help'],
     ['paper', 'ink', 'proof', 'press']),
]
PLACES = ['Northfield', 'Westbrook', 'Ashdown', 'Linden', 'Harbour', 'Elmwood', 'Riverside', 'Oakhill', 'Fairmont', 'Brookside',
          'Kingsley', 'Marlow', 'Stonebridge', 'Larkspur', 'Holloway', 'Seaton', 'Greystone', 'Wexford', 'Calder', 'Thornbury']
CITIES = ['Tallinn', 'Riga', 'Vilnius', 'Helsinki', 'Tampere', 'Gdańsk', 'Poznań', 'Wrocław', 'Brno', 'Leipzig', 'Dresden', 'Utrecht',
          'Ghent', 'Aarhus', 'Malmö', 'Göteborg', 'Graz', 'Ljubljana', 'Porto', 'Valencia']
PALETTES = [('#1f3a3d', '#e9f1ef', '#c8553d'), ('#2b2d42', '#f4f1ea', '#d68c45'), ('#283d3b', '#f2efe6', '#197278'),
            ('#3d2c2e', '#f6efe9', '#a4243b'), ('#22333b', '#f2f4f3', '#5e8c61'), ('#312244', '#f3f0f7', '#8f5d9e'),
            ('#2f2f2f', '#faf7f2', '#b5838d'), ('#14213d', '#f5f5f0', '#e09f3e')]
FONTS = ['Georgia, "Times New Roman", serif', '"Helvetica Neue", Arial, sans-serif', 'Palatino, "Book Antiqua", serif',
         'Verdana, Geneva, sans-serif', '"Trebuchet MS", Tahoma, sans-serif']
OPENERS = ['{name} is a small {noun} in {city}, open since {year}.', 'Founded in {year}, {name} is a {noun} based in {city}.',
           'Since {year} we have been a {noun} in {city} — the same small team, the same address.']
NOUNS = {'Interiors': 'interior design studio', 'Cycles': 'bicycle repair workshop', 'Studio': 'photography studio',
         'Translations': 'translation agency', 'Bakery': 'neighbourhood bakery', 'Gardens': 'landscaping company',
         'Ceramics': 'ceramics workshop', 'Bookkeeping': 'bookkeeping office', 'Tuning': 'piano workshop', 'Print': 'print shop'}
LINES = ['Every project starts with a conversation about what you actually need.', 'We keep our prices clear and our schedule honest.',
         'Most of our clients find us through friends and neighbours.', 'We prefer doing a few things well to doing everything quickly.',
         'You can always drop by during opening hours — no appointment needed for a quick question.',
         'We work with local suppliers wherever we can.', 'Small jobs are welcome too.',
         'If something is not right, tell us and we will fix it.', 'We are happy to give a rough estimate before you commit.']


def _p(rng: random.Random, words: list[str], n: int) -> str:
    return ' '.join(rng.sample(LINES, min(n, len(LINES)))).replace('projects', rng.choice(words) + ' projects')


def site(domain: str, seed: str | None = None, text: dict | None = None) -> dict[str, bytes]:
    """Файлы сайта {путь: содержимое}: свой у каждой ноды (seed — случайный, если не задан). text — содержание от нейросети
    (disguise.clean_text) вместо заготовок; вёрстка, цвета, телефон и даты — всё равно свои."""
    rng = random.Random(seed or secrets.token_hex(16))
    short, kind, services, words = rng.choice(THEMES)
    name = f'{rng.choice(PLACES)} {short}'
    city = rng.choice(CITIES)
    year = rng.randint(2004, 2019)
    if text:
        name, kind, city = text['name'], text['kind'], text['city']
    dark, light, accent = rng.choice(PALETTES)
    font = rng.choice(FONTS)
    css_name = f'assets/{rng.getrandbits(32):08x}.css'
    services = rng.sample(services, rng.randint(3, len(services)))
    e = html.escape
    nav = [('/', 'Home'), ('/services/', rng.choice(['Services', 'What we do'])), ('/about/', 'About'),
           ('/journal/', rng.choice(['Journal', 'News', 'Notes'])), ('/contact/', 'Contact')]
    posts = []
    for i in range(len(text['posts']) if text else rng.randint(2, 4)):
        w = rng.choice(words)
        title = text['posts'][i]['title'] if text else rng.choice([f'A note on {w}', f'What we learned about {w} this year', f'Choosing the right {w}',
                            f'Behind the {w}', f'{w.capitalize()} questions we hear most'])
        slug = re.sub(r'[^a-z0-9]+', '-', title.lower().replace("'", ''))[:40].strip('-') + f'-{rng.randint(10, 99)}'
        posts.append((slug, title, f'{rng.randint(1, 28):02d}.{rng.randint(1, 12):02d}.{rng.randint(year + 1, 2026)}',
                      f'<p>{e(text["posts"][i]["text"])}</p>' if text else
                      ' '.join(f'<p>{e(_p(rng, words, rng.randint(2, 4)))}</p>' for _ in range(rng.randint(2, 4)))))
    phone = f'+{rng.choice([372, 371, 370, 358, 48, 420, 49, 31, 32, 45, 46, 43, 386, 351, 34])} {rng.randint(200, 999)} {rng.randint(1000, 9999)}'
    email = f'{rng.choice(["hello", "info", "studio", "office", "team"])}@{domain}'
    hours = rng.choice(['Mon–Fri 9:00–18:00', 'Tue–Sat 10:00–19:00', 'Mon–Sat 8:00–16:00', 'Wed–Sun 11:00–20:00'])

    def page(title: str, body: str) -> bytes:
        links = ''.join(f'<a href="{u}">{e(t)}</a>' for u, t in nav)
        return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                f'<title>{e(title)}</title><meta name="description" content="{e(kind)} in {e(city)}.">'
                f'<link rel="icon" href="/favicon.svg" type="image/svg+xml"><link rel="stylesheet" href="/{css_name}"></head>'
                f'<body><header><a class="brand" href="/">{e(name)}</a><nav>{links}</nav></header><main>{body}</main>'
                f'<footer>© {year}–2026 {e(name)} · {e(city)} · {e(hours)}</footer></body></html>').encode()
    svc_items = ''.join(f'<li><h3>{e(s["title"])}</h3><p>{e(s["text"])}</p></li>' for s in text['services']) if text else \
        ''.join(f'<li><h3>{e(s)}</h3><p>{e(_p(rng, words, 1))}</p></li>' for s in services)
    lead, first = (text['lead'] if text else rng.choice(OPENERS).format(name=name, noun=NOUNS[short], city=city, year=year) for _ in range(2))
    about = text['about'] if text else [first, _p(rng, words, 3), _p(rng, words, 2)]
    files = {
        'index.html': page(f'{name} — {kind}, {city}',
                           f'<section class="hero"><h1>{e(name)}</h1><p>{e(lead)}</p>'
                           f'<a class="btn" href="/contact/">{rng.choice(["Get in touch", "Ask a question", "Book a visit"])}</a></section>'
                           f'<section><h2>{e(nav[1][1])}</h2><ul class="cards">{svc_items}</ul></section>'
                           f'<section><h2>{e(nav[3][1])}</h2><ul>' + ''.join(f'<li><a href="/journal/{s}/">{e(t)}</a> <small>{d}</small></li>'
                                                                              for s, t, d, _ in posts) + '</ul></section>'),
        'services/index.html': page(f'{nav[1][1]} — {name}', f'<h1>{e(nav[1][1])}</h1><ul class="cards">{svc_items}</ul>'
                                    + ('' if text else f'<p>{e(_p(rng, words, 2))}</p>')),
        'about/index.html': page(f'About — {name}', f'<h1>About {e(name)}</h1>' + ''.join(f'<p>{e(x)}</p>' for x in about)),
        'journal/index.html': page(f'{nav[3][1]} — {name}', f'<h1>{e(nav[3][1])}</h1><ul>' +
                                   ''.join(f'<li><a href="/journal/{s}/">{e(t)}</a> <small>{d}</small></li>' for s, t, d, _ in posts) + '</ul>'),
        'contact/index.html': page(f'Contact — {name}', f'<h1>Contact</h1><p>{e(city)}</p><p>Phone: {e(phone)}<br>E-mail: {e(email)}</p>'
                                   f'<p>Opening hours: {e(hours)}</p>' + ('' if text else f'<p>{e(_p(rng, words, 1))}</p>')),
        'favicon.svg': (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="{rng.randint(0, 16)}" fill="{dark}"/>'
                        f'<text x="16" y="22" font-size="18" text-anchor="middle" fill="{light}" font-family="sans-serif">{e(name[0])}</text></svg>').encode(),
        'robots.txt': b'User-agent: *\nAllow: /\nSitemap: https://' + domain.encode() + b'/sitemap.xml\n',
        css_name: (f'body{{margin:0;font-family:{font};background:{light};color:{dark};line-height:1.{rng.randint(5, 7)}}}'
                   f'header{{display:flex;flex-wrap:wrap;gap:16px;align-items:center;justify-content:space-between;padding:18px 6vw;'
                   f'border-bottom:{rng.randint(1, 3)}px solid {accent}}}.brand{{font-weight:700;font-size:1.{rng.randint(2, 5)}rem;color:{dark};'
                   f'text-decoration:none}}nav a{{margin-left:{rng.randint(12, 22)}px;color:{dark}}}main{{max-width:{rng.randint(46, 60)}rem;'
                   f'margin:0 auto;padding:32px 6vw}}.hero{{padding:{rng.randint(24, 60)}px 0}}.btn{{display:inline-block;padding:10px 18px;'
                   f'background:{accent};color:{light};border-radius:{rng.randint(0, 24)}px;text-decoration:none}}.cards{{list-style:none;padding:0;'
                   f'display:grid;gap:{rng.randint(12, 24)}px;grid-template-columns:repeat(auto-fit,minmax({rng.randint(14, 20)}rem,1fr))}}'
                   f'.cards li{{background:#fff;padding:16px;border-radius:{rng.randint(0, 14)}px}}h1,h2{{color:{accent if rng.random() < .5 else dark}}}'
                   f'footer{{padding:24px 6vw;font-size:.85rem;opacity:.8}}').encode(),
    }
    for s, t, d, body in posts:
        files[f'journal/{s}/index.html'] = page(f'{t} — {name}', f'<article><h1>{e(t)}</h1><p><small>{d}</small></p>{body}</article>')
    urls = ''.join(f'<url><loc>https://{domain}/{p[:-len("index.html")]}</loc></url>' for p in files if p.endswith('index.html'))
    files['sitemap.xml'] = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'.encode()
    files['.bobr-decoy'] = json.dumps({'name': name, 'kind': kind}).encode()
    return files


def own_site(domain: str, log) -> dict[str, bytes]:
    """Свой сайт для показа: содержание пишет нейросеть, если она подключена, иначе — заготовка."""
    return site(domain, text=WRITER(log) if WRITER is not None else None)


def pack(files: dict[str, bytes]) -> str:
    # даты файлов видны снаружи (Last-Modified, ETag): одинаковые на всех нодах выдали бы их одним запросом
    now = int(time.time())
    made = now - _RNG.randint(60, 900) * 86400
    stamps = {p: _RNG.randint(made, now - 86400) for p in files}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tar:
        for path, data in sorted(files.items()):
            info = tarfile.TarInfo(path)
            info.size, info.mode, info.mtime = len(data), 0o644, stamps[path]
            tar.addfile(info, io.BytesIO(data))
    return base64.b64encode(buf.getvalue()).decode()


# закрыть игровой API установщика снаружи: блок `location ^~ /api/game/ { … }` (с вложенным if) → 404
PATCH_NGINX = r"""
import re, sys
p = sys.argv[1]
s = open(p, encoding='utf-8').read()
i = s.find('location ^~ /api/game/ {')
while i != -1:
    depth, j = 0, s.index('{', i)
    for k in range(j, len(s)):
        depth += {'{': 1, '}': -1}.get(s[k], 0)
        if depth == 0:
            break
    s = s[:i] + 'location ^~ /api/game/ { return 404; }' + s[k + 1:]
    i = s.find('location ^~ /api/game/ {', i + 10)
open(p, 'w', encoding='utf-8').write(s)
"""

# ───────── прокси на сайт-донор (masquerade) ─────────
# Служба приманки установщика (nuvrion-decoy) ходит только через unix-сокеты — так её проверяет installer.sh --check,
# менять это нельзя. Поэтому к донору ходит отдельный маленький nginx (служба bobr-masq) с доступом в сеть: приманка
# отдаёт ему запросы через сокет, он — донору, ответ донора возвращается как есть. Донор недоступен — приманка
# отдаёт запасной статический сайт (у проверки установщика по-прежнему 200).
MASQ_DIR = '/etc/bobr-masq'
MASQ_SOCK = '/run/bobr-masq/masq.sock'
MASQ_UNIT = 'bobr-masq'

MASQ_SERVICE = """[Unit]
Description=Bobr Nodes: decoy masquerade proxy
After=network-online.target
Wants=network-online.target
Before=nuvrion-decoy.service

[Service]
Type=forking
PIDFile=/run/bobr-masq/nginx.pid
RuntimeDirectory=bobr-masq
RuntimeDirectoryMode=0755
ExecStartPre=/usr/sbin/nginx -t -q -c /etc/bobr-masq/nginx.conf
ExecStart=/usr/sbin/nginx -c /etc/bobr-masq/nginx.conf
ExecStartPost=/bin/sh -c 'for i in 1 2 3 4 5 6 7 8 9 10; do [ -S /run/bobr-masq/masq.sock ] && break; sleep 0.2; done; chmod 0666 /run/bobr-masq/masq.sock'
ExecReload=/bin/kill -HUP $MAINPID
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=/run/bobr-masq /var/log/nginx

[Install]
WantedBy=multi-user.target
"""


def masq_conf(donor: str) -> str:
    """nginx службы bobr-masq: всё, что пришло на сокет, — донору по HTTPS (SNI и Host — донора), ответ — как есть.
    Ссылки и переадресации донора ведут на сам донор: вход, загрузки и прочее работают у него."""
    return f"""user www-data;
worker_processes 1;
pid /run/bobr-masq/nginx.pid;
error_log /var/log/nginx/bobr-masq.log warn;
events {{ worker_connections 512; }}
http {{
    access_log off;
    server_tokens off;
    resolver 1.1.1.1 8.8.8.8 valid=300s ipv6=off;
    resolver_timeout 5s;
    client_body_temp_path /run/bobr-masq/body;
    proxy_temp_path /run/bobr-masq/proxy;
    fastcgi_temp_path /run/bobr-masq/fastcgi;
    uwsgi_temp_path /run/bobr-masq/uwsgi;
    scgi_temp_path /run/bobr-masq/scgi;
    client_max_body_size 16m;
    server {{
        listen unix:{MASQ_SOCK};
        location / {{
            set $donor "{donor}";
            proxy_pass https://$donor;
            proxy_http_version 1.1;
            proxy_set_header Host $donor;
            proxy_set_header Connection "";
            proxy_ssl_server_name on;
            proxy_ssl_name $donor;
            proxy_redirect off;
            proxy_connect_timeout 5s;
            proxy_read_timeout 30s;
        }}
    }}
}}
"""


# конфиг приманки установщика в режиме прокси: шапка (pid, временные каталоги) и сокеты h1/h2 — из исходного,
# каждый запрос — в bobr-masq, не ответил — запасной статический сайт
MASQ_NGINX = r"""
import re, sys
p = sys.argv[1]
s = open(p, encoding='utf-8').read()
i = s.find('\n    server {')
if i < 0:
    sys.exit(3)
head = s[:i]
listens = re.findall(r'listen\s+unix:[^;]+;', s)
if not listens:
    sys.exit(4)
h2on = 'http2 on;' in s
body = (
    '        root /var/www/decoy;\n'
    '        index index.html;\n'
    '        client_max_body_size 16m;\n'
    '        location / {\n'
    '            proxy_pass http://unix:/run/bobr-masq/masq.sock;\n'
    '            proxy_http_version 1.1;\n'
    '            proxy_set_header Connection "";\n'
    '            proxy_set_header Host $host;\n'
    '            proxy_intercept_errors on;\n'
    '            error_page 502 503 504 = @static;\n'
    '            proxy_connect_timeout 3s;\n'
    '            proxy_read_timeout 30s;\n'
    '        }\n'
    '        location @static { try_files $uri $uri/ /index.html; }\n'
    '        location = /.bobr-decoy { deny all; }\n')
out = head.rstrip() + '\n'
for l in listens:
    out += '    server {\n        ' + l + '\n' + ('        http2 on;\n' if h2on and 'h2.sock' in l else '') + body + '    }\n'
open(p, 'w', encoding='utf-8').write(out + '}\n')
"""

# сайт-донор: открывается с ноды, главная — 200 (её проверяет installer.sh --check через приманку)
DONOR_200 = ('for n in "$@"; do c=$(curl -s -o /dev/null -w "%{http_code}" --max-time 8 "https://$n/"); '
             '[ "$c" = 200 ] && echo "OK200 $n"; done; exit 0')


def find_donor(r: engine.Remote, ip: str, log, own: set[str] = frozenset()) -> list[dict]:
    """Доноры для прокси-приманки, лучший первым: живые сайты из той же сети (см. donor), которые открываются с ноды."""
    from . import donor

    def opens(names: list[str]) -> list[str]:  # nginx ноды ходит на донора по имени — главная должна открываться и так
        ok = engine.strip_ansi(r.run(f'{MARK}=donor; bash -c {shlex.quote(DONOR_200)} _ ' + ' '.join(shlex.quote(n) for n in names), 120)[1])
        return [n for n in names if f'OK200 {n}' in ok]
    d = donor.find(r, ip, log, need=opens, own=own)
    if not d or not d['solid']:  # сомнительный донор хуже своего сайта
        log('подходящего соседа не нашлось — будет свой статический сайт')
        return []
    log(f'сайт-донор: {d["name"]}' + (f' ({d["about"]})' if d['about'] else ''))
    return [d, *(d.get('more') or [])]


def check_donor_cmd(donor: str) -> str:
    return f'{MARK}=donor; bash -c {shlex.quote(DONOR_200)} _ {shlex.quote(donor)}'


def install_cmd(domain: str, files: dict[str, bytes], donor: str = '') -> str:
    """Команда для ноды. Исходные сайт и nginx.conf сохраняются один раз; каждый раз начинаем с исходного конфига.
    donor — прокси на этот сайт (служба bobr-masq), статический сайт — запасной; без donor — только свой сайт,
    игровой API закрыт. Проверка ответа на сокете приманки; не вышло — всё как было. DECOY_OK / NONUVRION / FAIL."""
    q = shlex.quote
    marker = q(json.loads(files['.bobr-decoy'])['name'])
    h1 = '/opt/remnanode/fallback-sockets/h1.sock'

    def code(sock: str, path: str = '/') -> str:
        return f'"$(curl -s -o /dev/null -w "%{{http_code}}" --max-time 20 --unix-socket {sock} http://localhost{path})"'
    head = (f'{MARK}=1; set -u; {RESTART}[ -f /opt/remnanode/.nuvrion-managed ] && [ -d {SITE} ] && [ -f {NGINX} ] || {{ echo DECOY_NONUVRION; exit 0; }}; '
            f'[ -d {BACKUP} ] || cp -a {SITE} {BACKUP}; [ -f {NGINX}.nuvrion ] || cp -a {NGINX} {NGINX}.nuvrion; ' + FRESH +
            f'T=$(mktemp -d) && echo {q(pack(files))} | base64 -d | tar -xz -C "$T" && '
            f'cp -a {NGINX} "$T.conf" && rm -rf "$T.site" && cp -a {SITE} "$T.site" && find {SITE} -mindepth 1 -delete && '
            f'cp -a "$T"/. {SITE}/ && rm -rf "$T" && '
            f'chown -R root:root {SITE} && find {SITE} -type d -exec chmod 755 {{}} + && find {SITE} -type f -exec chmod 644 {{}} + && '
            f'cp -a {NGINX}.nuvrion {NGINX} && ')
    masq_off = (f'systemctl disable --now {MASQ_UNIT} >/dev/null 2>&1; rm -f /etc/systemd/system/{MASQ_UNIT}.service; '
                f'rm -rf {MASQ_DIR}; systemctl daemon-reload')
    check = (f'{{ {RUNDIR}N=$(nginx -t -c {NGINX} 2>&1) || {{ echo "DECOY_WHY nginx: $(echo "$N" | tail -n 2 | tr "\\n" " ")"; false; }}; }}')
    if donor:
        mid = (f'rm -f "$T.masq"; [ -f {MASQ_DIR}/nginx.conf ] && cp -a {MASQ_DIR}/nginx.conf "$T.masq"; '
               f'mkdir -p {MASQ_DIR} && echo {q(base64.b64encode(masq_conf(donor).encode()).decode())} | base64 -d > {MASQ_DIR}/nginx.conf && '
               f'echo {q(base64.b64encode(MASQ_SERVICE.encode()).decode())} | base64 -d > /etc/systemd/system/{MASQ_UNIT}.service && '
               f'systemctl daemon-reload && systemctl enable {MASQ_UNIT} >/dev/null 2>&1 && systemctl restart {MASQ_UNIT} && sleep 1 && '
               f'{{ [ {code(MASQ_SOCK)} = 200 ] || {{ echo DECOY_DONOR; false; }}; }} && '
               f'python3 -c {q(MASQ_NGINX)} {NGINX} && {check} && {{ rs || {{ echo "DECOY_WHY nginx не перезапустился"; false; }}; }} && '
               f'{{ C={code(h1)}; [ "$C" = 200 ] || {{ echo "DECOY_WHY страница через ноду отвечает $C вместо 200"; false; }}; }} && {STAYS}')
    else:
        mid = (f'{{ {masq_off}; true; }} && python3 -c {q(PATCH_NGINX)} {NGINX} && {check} && {{ rs || {{ echo "DECOY_WHY nginx не перезапустился"; false; }}; }} && '
               f'curl -s --unix-socket {h1} http://localhost/ | grep -qF {marker} && [ {code(h1, "/api/game/me")} = 404 ] && {STAYS}')
    tail = (f'&& {{ rm -rf "$T.conf" "$T.site" "$T.masq"; echo DECOY_OK; exit 0; }}; '
            f'echo DECOY_FAIL; [ -f "$T.conf" ] && cp -a "$T.conf" {NGINX}; '
            f'if [ -d "$T.site" ]; then find {SITE} -mindepth 1 -delete; cp -a "$T.site"/. {SITE}/; fi; '
            + (f'if grep -q {MASQ_SOCK} {NGINX} 2>/dev/null && [ -f "$T.masq" ]; then cp -a "$T.masq" {MASQ_DIR}/nginx.conf; '
               f'systemctl restart {MASQ_UNIT} >/dev/null 2>&1; elif ! grep -q {MASQ_SOCK} {NGINX} 2>/dev/null; then {masq_off}; fi; ' if donor else '')
            + 'rm -rf "$T" "$T.conf" "$T.site" "$T.masq"; rs; exit 0')
    return head + mid + tail


def diag_cmd() -> str:
    """Всё, что нужно, чтобы понять, почему приманка не встала. Только чтение; ключей и паролей в этих файлах нет."""
    def part(title: str, cmd: str) -> str:
        return f'echo "=== {title}"; {{ {cmd}; }} 2>&1 | tail -n 45; '
    return (f'{MARK}=diag; export LC_ALL=C SYSTEMD_COLORS=0; ' +
            part('система', 'grep PRETTY_NAME /etc/os-release; nginx -v; uptime; df -h / /run /opt | sort -u; free -m | head -2') +
            part('службы', f'systemctl --no-pager -n 0 status nuvrion-decoy {MASQ_UNIT}') +
            part('описание службы', 'systemctl cat nuvrion-decoy') +
            part('журнал приманки', 'journalctl -u nuvrion-decoy -n 40 --no-pager -o short-iso') +
            part('журнал прокси', f'journalctl -u {MASQ_UNIT} -n 15 --no-pager -o short-iso') +
            part('процессы nginx', 'ps -eo pid,ppid,lstart,args | grep "[n]ginx: " | cut -c1-220') +
            part('сокеты', 'ss -xlpH | grep "remnanode\\|bobr-masq"; ls -la /opt/remnanode/fallback-sockets /run/nuvrion-nginx') +
            part('проверка конфига', f'nginx -t -c {NGINX}') +
            part('чем конфиг отличается от исходного', f'diff {NGINX}.nuvrion {NGINX} && echo одинаковые') +
            part('пути в конфиге', f'grep -n "pid \\|_path\\|listen\\|error_log" {NGINX}') +
            part('ошибки nginx', 'cat /var/log/nginx/nuvrion-error.log | tail -n 20') +
            part('контейнеры', 'docker ps -a --format "{{.Names}} {{.Status}}"') + 'true')


def rollback_cmd() -> str:
    """Вернуть сайт и nginx.conf установщика, убрать прокси на донора."""
    return (f'{MARK}=0; {RESTART}[ -d {BACKUP} ] && [ -f {NGINX}.nuvrion ] || {{ echo DECOY_NOBACKUP; exit 0; }}; '
            f'find {SITE} -mindepth 1 -delete && cp -a {BACKUP}/. {SITE}/ && cp -a {NGINX}.nuvrion {NGINX} && rs && '
            f'{{ systemctl disable --now {MASQ_UNIT} >/dev/null 2>&1; rm -f /etc/systemd/system/{MASQ_UNIT}.service; rm -rf {MASQ_DIR}; '
            f'systemctl daemon-reload; true; }} && echo DECOY_BACK')


def status_cmd() -> str:
    """Что сейчас на ноде: прокси (донор из конфига bobr-masq), свой сайт (.bobr-decoy) или сайт установщика."""
    return (f'{MARK}=st; [ -f /opt/remnanode/.nuvrion-managed ] && echo ST_NUV; '
            f'grep -q {MASQ_SOCK} {NGINX} 2>/dev/null && echo ST_PROXIED; '
            f'systemctl is-active --quiet {MASQ_UNIT} 2>/dev/null && echo ST_MASQ_UP; '
            f'sed -n \'s/.*set $donor "\\([^"]*\\)".*/ST_DONOR \\1/p\' {MASQ_DIR}/nginx.conf 2>/dev/null; '
            f'[ -f {SITE}/.bobr-decoy ] && {{ printf "ST_SITE "; head -c 300 {SITE}/.bobr-decoy; echo; }}; '
            f'systemctl is-active --quiet nuvrion-decoy 2>/dev/null && echo ST_DECOY_UP; true')


def parse_status(out: str) -> dict:
    """{'mode': masq | static | installer | other, 'donor', 'name', 'kind', 'up'} по выводу status_cmd."""
    out = engine.strip_ansi(out or '')
    if 'ST_NUV' not in out:
        return {'mode': 'other', 'up': False}
    site_meta = {}
    m = next((ln[8:] for ln in out.splitlines() if ln.startswith('ST_SITE ')), '')
    try:
        site_meta = json.loads(m) if m else {}
    except ValueError:
        site_meta = {}
    donor = next((ln.split(' ', 1)[1].strip() for ln in out.splitlines() if ln.startswith('ST_DONOR ')), '')
    up = 'ST_DECOY_UP' in out
    if 'ST_PROXIED' in out and donor:
        return {'mode': 'masq', 'donor': donor, 'masq_up': 'ST_MASQ_UP' in out, 'name': site_meta.get('name', ''), 'up': up}
    if site_meta:
        return {'mode': 'static', 'name': site_meta.get('name', ''), 'kind': site_meta.get('kind', ''), 'up': up}
    return {'mode': 'installer', 'up': up}


def why_failed(out: str) -> str:
    """Понятная причина по выводу install_cmd."""
    why = [ln.split(' ', 1)[1].strip() for ln in out.splitlines() if ln.startswith('DECOY_WHY ')]
    if why:
        return why[-1][:300]
    if 'DECOY_DONOR' in out:
        return 'сайт не ответил 200 через прокси'
    rest = ' '.join(ln for ln in out.splitlines() if ln.strip() and not ln.startswith('DECOY_')).strip()
    if 'DECOY_FAIL' not in out:   # даже до отката не дошло
        return 'команда на сервере оборвалась на полпути' + (f': {rest[-250:]}' if rest else '')
    return rest[-300:] or 'сервер не сообщил причину'


def install(r: engine.Remote, domain: str, log, masq: bool = True, donor: str = '', ip: str = '', detail: dict | None = None) -> dict | None:
    """Приманка на ноде: masq — прокси на сайт-донор (donor или найденный среди соседей по ip), не нашёлся или не
    открылся — свой статический сайт. Итог — {'mode', 'donor', 'name', 'kind', 'up'}; None — не установщик Nuvrion
    или не вышло (тогда всё как было). detail — сюда при неудаче кладём сведения с сервера для разбора ('diag')."""
    from . import donor as dn
    if masq and (who := dn.own_only(ip or str(getattr(r, 'n', {}).get('ip') or ''))):
        log(f'ставлю свой сайт: чужие здесь показывать нельзя ({who})')
        masq = False
    tries: list[dict] = [{'name': donor}] if masq and donor else []
    if masq and not donor and ip:
        try:
            tries = find_donor(r, ip, log, own={domain})
        except engine.StepError as e:
            log(f'поиск донора: {e} — будет свой статический сайт')
    elif tries:
        _, ok = r.run(check_donor_cmd(donor), 60)
        if f'OK200 {donor}' not in engine.strip_ansi(ok):
            log(f'⚠️ {donor} с ноды не открывается или главная не 200 — будет свой статический сайт')
            tries = []
    out, files, won = '', site(domain), None
    for i, d in enumerate(tries):
        out = engine.strip_ansi(r.run(install_cmd(domain, files, d['name']), 240)[1])
        if 'DECOY_OK' in out or 'DECOY_NONUVRION' in out or 'DECOY_DOWN' in out:
            won = d
            break
        log(f'прокси на {d["name"]} не заработал: {why_failed(out)} — ' + (f'пробую {tries[i + 1]["name"]}' if i + 1 < len(tries) else 'ставлю свой сайт'))
    if won is None:
        files = own_site(domain, log)
        out = engine.strip_ansi(r.run(install_cmd(domain, files, ''), 240)[1])
    meta = json.loads(files['.bobr-decoy'])
    if 'DECOY_OK' in out:
        if won:
            log(f'страница-приманка: прокси на {won["name"]} (если он не ответит — свой сайт «{meta["name"]}»)')
            return {'mode': 'masq', 'donor': won['name'], 'masq_up': True, 'name': meta['name'], 'up': True, 'why': won.get('why') or ''}
        log(f'страница-приманка: свой сайт — «{meta["name"]}» ({meta["kind"].lower()}), игровой API установщика закрыт снаружи')
        return {'mode': 'static', 'name': meta['name'], 'kind': meta['kind'], 'up': True}
    if 'DECOY_NONUVRION' in out:
        log('страница-приманка: нода поставлена не установщиком Nuvrion — не трогаю')
    elif 'DECOY_DOWN' in out:
        log('⚠️ страница-приманка не поставилась, и служба приманки (nginx) не поднялась даже с прежним сайтом: '
            + out.split('DECOY_DOWN', 1)[1].strip()[-300:] + ' — проверьте: systemctl status nuvrion-decoy')
    else:
        log(f'⚠️ страница-приманка не поставилась{", оставлена прежняя" if "DECOY_FAIL" in out else ""}: {why_failed(out)}')
    if detail is not None and 'DECOY_NONUVRION' not in out:
        try:
            detail['diag'] = engine.strip_ansi(r.run(diag_cmd(), 60)[1]).replace('\r', '')[-24000:]
        except Exception as e:  # noqa: BLE001 — разбор необязателен
            detail['diag'] = f'сведения с сервера собрать не вышло: {e}'
    return None
