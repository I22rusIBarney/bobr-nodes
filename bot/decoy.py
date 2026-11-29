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
import secrets
import shlex
import tarfile

from . import engine

MARK = 'BOBR_DECOY'
SITE = '/var/www/decoy'
BACKUP = '/var/www/decoy.nuvrion'
NGINX = '/opt/remnanode/nginx.conf'
# перезапуск службы приманки. Бывает, что сокеты держит nginx, запущенный мимо systemd (установщиком при первой
# установке): restart его не трогает, и новый nginx не может занять сокеты — «Address already in use». Или файлы
# сокетов остались от nginx, который завершился, не убрав их. Тогда останавливаем службу, гасим такой nginx,
# убираем никем не слушаемые файлы сокетов и запускаем службу заново
RESTART = ('rs() { systemctl restart nuvrion-decoy >/dev/null 2>&1; sleep 1; systemctl is-active --quiet nuvrion-decoy && return 0; '
           'systemctl stop nuvrion-decoy >/dev/null 2>&1; pkill -QUIT -f "nginx: master process.*/opt/remnanode/nginx.conf"; sleep 2; '
           'pkill -KILL -f "nginx: .*process.*/opt/remnanode/nginx.conf"; sleep 1; '
           # файлы сокетов от nginx, который завершился, не убрав их: bind() на существующий файл — тоже «Address already in use».
           # Удаляем, только если их никто не слушает
           'ss -xlH 2>/dev/null | grep -q "/opt/remnanode/fallback-sockets/" || rm -f /opt/remnanode/fallback-sockets/h1.sock /opt/remnanode/fallback-sockets/h2.sock; '
           'systemctl reset-failed nuvrion-decoy >/dev/null 2>&1; '
           'systemctl start nuvrion-decoy >/dev/null 2>&1; sleep 1; systemctl is-active --quiet nuvrion-decoy && return 0; '
           'echo DECOY_DOWN; journalctl -u nuvrion-decoy -n 4 --no-pager -o cat 2>/dev/null | tail -4; return 1; }; ')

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
OPENERS = ['We are a small team in {city} working on {thing} since {year}.', 'Founded in {year}, we help people around {city} with {thing}.',
           'Our {thing} work started in a shared workshop in {city} back in {year}.']
LINES = ['Every project starts with a conversation about what you actually need.', 'We keep our prices clear and our schedule honest.',
         'Most of our clients find us through friends and neighbours.', 'We prefer doing a few things well to doing everything quickly.',
         'You can always drop by during opening hours — no appointment needed for a quick question.',
         'We work with local suppliers wherever we can.', 'Small jobs are welcome too.',
         'If something is not right, tell us and we will fix it.', 'We are happy to give a rough estimate before you commit.']


def _p(rng: random.Random, words: list[str], n: int) -> str:
    return ' '.join(rng.sample(LINES, min(n, len(LINES)))).replace('projects', rng.choice(words) + ' projects')


def site(domain: str, seed: str | None = None) -> dict[str, bytes]:
    """Файлы сайта {путь: содержимое}: свой у каждой ноды (seed — случайный, если не задан)."""
    rng = random.Random(seed or secrets.token_hex(16))
    short, kind, services, words = rng.choice(THEMES)
    name = f'{rng.choice(PLACES)} {short}'
    city = rng.choice(CITIES)
    year = rng.randint(2004, 2019)
    dark, light, accent = rng.choice(PALETTES)
    font = rng.choice(FONTS)
    css_name = f'assets/{rng.getrandbits(32):08x}.css'
    services = rng.sample(services, rng.randint(3, len(services)))
    e = html.escape
    nav = [('/', 'Home'), ('/services/', rng.choice(['Services', 'What we do'])), ('/about/', 'About'),
           ('/journal/', rng.choice(['Journal', 'News', 'Notes'])), ('/contact/', 'Contact')]
    posts = []
    for _ in range(rng.randint(2, 4)):
        w = rng.choice(words)
        title = rng.choice([f'A note on {w}', f'What we learned about {w} this year', f'Choosing the right {w}',
                            f'Behind the {w}', f'{w.capitalize()} questions we hear most'])
        slug = '-'.join(title.lower().replace("'", '').split())[:40].strip('-') + f'-{rng.randint(10, 99)}'
        posts.append((slug, title, f'{rng.randint(1, 28):02d}.{rng.randint(1, 12):02d}.{rng.randint(year + 1, 2026)}',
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
    svc_items = ''.join(f'<li><h3>{e(s)}</h3><p>{e(_p(rng, words, 1))}</p></li>' for s in services)
    files = {
        'index.html': page(f'{name} — {kind}, {city}',
                           f'<section class="hero"><h1>{e(name)}</h1><p>{e(rng.choice(OPENERS).format(city=city, thing=kind.lower(), year=year))}</p>'
                           f'<a class="btn" href="/contact/">{rng.choice(["Get in touch", "Ask a question", "Book a visit"])}</a></section>'
                           f'<section><h2>{e(nav[1][1])}</h2><ul class="cards">{svc_items}</ul></section>'
                           f'<section><h2>{e(nav[3][1])}</h2><ul>' + ''.join(f'<li><a href="/journal/{s}/">{e(t)}</a> <small>{d}</small></li>'
                                                                              for s, t, d, _ in posts) + '</ul></section>'),
        'services/index.html': page(f'{nav[1][1]} — {name}', f'<h1>{e(nav[1][1])}</h1><ul class="cards">{svc_items}</ul>'
                                    f'<p>{e(_p(rng, words, 2))}</p>'),
        'about/index.html': page(f'About — {name}', f'<h1>About {e(name)}</h1><p>{e(rng.choice(OPENERS).format(city=city, thing=kind.lower(), year=year))}</p>'
                                 f'<p>{e(_p(rng, words, 3))}</p><p>{e(_p(rng, words, 2))}</p>'),
        'journal/index.html': page(f'{nav[3][1]} — {name}', f'<h1>{e(nav[3][1])}</h1><ul>' +
                                   ''.join(f'<li><a href="/journal/{s}/">{e(t)}</a> <small>{d}</small></li>' for s, t, d, _ in posts) + '</ul>'),
        'contact/index.html': page(f'Contact — {name}', f'<h1>Contact</h1><p>{e(city)}</p><p>Phone: {e(phone)}<br>E-mail: {e(email)}</p>'
                                   f'<p>Opening hours: {e(hours)}</p><p>{e(_p(rng, words, 1))}</p>'),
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


def pack(files: dict[str, bytes]) -> str:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tar:
        for path, data in sorted(files.items()):
            info = tarfile.TarInfo(path)
            info.size, info.mode, info.mtime = len(data), 0o644, 1_700_000_000
            tar.addfile(info, io.BytesIO(data))
    return base64.b64encode(buf.getvalue()).decode()


# закрыть игровой API установщика снаружи: блок `location ^~ /api/game/ { … }` (с вложенным if) → 404
PATCH_NGINX = r'''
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
'''


def install_cmd(domain: str, files: dict[str, bytes]) -> str:
    """Команда для ноды: сохранить исходные сайт и nginx.conf (один раз), положить новый сайт, закрыть игровой API,
    проверить nginx и ответ на сокете — иначе вернуть как было. Итог — DECOY_OK / DECOY_NONUVRION / DECOY_FAIL."""
    q = shlex.quote
    marker = q(json.loads(files['.bobr-decoy'])['name'])
    return (
        f'{MARK}=1; set -u; {RESTART}[ -f /opt/remnanode/.nuvrion-managed ] && [ -d {SITE} ] && [ -f {NGINX} ] || {{ echo DECOY_NONUVRION; exit 0; }}; '
        f'[ -d {BACKUP} ] || cp -a {SITE} {BACKUP}; [ -f {NGINX}.nuvrion ] || cp -a {NGINX} {NGINX}.nuvrion; '
        f'T=$(mktemp -d) && echo {q(pack(files))} | base64 -d | tar -xz -C "$T" && '
        f'cp -a {NGINX} "$T.conf" && rm -rf "$T.site" && cp -a {SITE} "$T.site" && find {SITE} -mindepth 1 -delete && '
        f'cp -a "$T"/. {SITE}/ && rm -rf "$T" && '
        f'chown -R root:root {SITE} && find {SITE} -type d -exec chmod 755 {{}} + && find {SITE} -type f -exec chmod 644 {{}} + && '
        f'python3 -c {q(PATCH_NGINX)} {NGINX} && nginx -t -c {NGINX} >/dev/null 2>&1 && rs && '
        f'curl -s --unix-socket /opt/remnanode/fallback-sockets/h1.sock http://localhost/ | grep -qF {marker} && '
        f'[ "$(curl -s -o /dev/null -w "%{{http_code}}" --unix-socket /opt/remnanode/fallback-sockets/h1.sock http://localhost/api/game/me)" = 404 ] '
        f'&& {{ rm -rf "$T.conf" "$T.site"; echo DECOY_OK; exit 0; }}; '
        f'echo DECOY_FAIL; [ -f "$T.conf" ] && cp -a "$T.conf" {NGINX}; '
        f'if [ -d "$T.site" ]; then find {SITE} -mindepth 1 -delete; cp -a "$T.site"/. {SITE}/; fi; '
        f'rm -rf "$T" "$T.conf" "$T.site"; rs; exit 0')


def rollback_cmd() -> str:
    """Вернуть сайт и nginx.conf установщика."""
    return (f'{MARK}=0; {RESTART}[ -d {BACKUP} ] && [ -f {NGINX}.nuvrion ] || {{ echo DECOY_NOBACKUP; exit 0; }}; '
            f'find {SITE} -mindepth 1 -delete && cp -a {BACKUP}/. {SITE}/ && cp -a {NGINX}.nuvrion {NGINX} && '
            f'rs && echo DECOY_BACK')


def install(r: engine.Remote, domain: str, log) -> bool:
    """Своя страница-приманка на ноде. False — не установщик Nuvrion или не вышло (тогда всё возвращено как было)."""
    files = site(domain)
    meta = json.loads(files['.bobr-decoy'])
    _, out = r.run(install_cmd(domain, files), 180)
    out = engine.strip_ansi(out)
    if 'DECOY_OK' in out:
        log(f'страница-приманка: своя — «{meta["name"]}» ({meta["kind"].lower()}), игровой API установщика закрыт снаружи')
        return True
    if 'DECOY_NONUVRION' in out:
        log('страница-приманка: нода поставлена не установщиком Nuvrion — не трогаю')
    elif 'DECOY_DOWN' in out:
        log('⚠️ страница-приманка не поставилась, и служба приманки (nginx) не поднялась даже с прежним сайтом: '
            + out.split('DECOY_DOWN', 1)[1].strip()[-300:] + ' — проверьте: systemctl status nuvrion-decoy')
    else:
        log(f'⚠️ страница-приманка не поставилась, оставлена прежняя: {out.strip()[-300:]}')
    return False
