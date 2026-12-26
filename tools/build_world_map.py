"""Сборка карты мира и русских названий городов для раздела «Пользователи на карте»:
python3 tools/build_world_map.py <папка с geojson> web/static/world-map.json bot/cities_ru.json

Исходники — Natural Earth (github.com/nvkelso/natural-earth-vector, geojson/), общественное достояние:
ne_50m_land, ne_50m_admin_0_boundary_lines_land, ne_50m_admin_0_countries, ne_10m_populated_places. Границы обобщённые.
Проекция — Меркатор: x = долгота + 180, y — в тех же градусах от LAT_TOP вниз (те же формулы — в app-users.js)."""
import json
import math
import re
import sys
import unicodedata

SRC, MAP, CITIES = sys.argv[1:4]
LAT_TOP, LAT_LOW, TOL = 83.5, -57.0, 0.06


def my(lat):
    return math.degrees(math.log(math.tan(math.pi / 4 + math.radians(max(LAT_LOW, min(LAT_TOP, lat))) / 2)))


TOP = my(LAT_TOP)


def pt(c):
    return c[0] + 180, TOP - my(c[1])


def simplify(p, tol):
    """Дуглас — Пекер без рекурсии."""
    if len(p) < 3:
        return p
    keep, stack = {0, len(p) - 1}, [(0, len(p) - 1)]
    while stack:
        a, b = stack.pop()
        (x1, y1), (x2, y2) = p[a], p[b]
        dx, dy = x2 - x1, y2 - y1
        n = math.hypot(dx, dy)
        best, at = 0, None
        for i in range(a + 1, b):
            x, y = p[i]
            d = abs(dy * (x - x1) - dx * (y - y1)) / n if n else math.hypot(x - x1, y - y1)
            if d > best:
                best, at = d, i
        if best > tol:
            keep.add(at)
            stack += [(a, at), (at, b)]
    return [p[i] for i in sorted(keep)]


def path(p, close):
    out, px, py = [], None, None
    for x, y in p:
        x, y = round(x * 100), round(y * 100)
        if px is None:
            out.append(f'M{x} {y}')
        elif (x, y) != (px, py):
            out.append(f'l{x - px} {y - py}')
        px, py = x, y
    return ''.join(out) + ('z' if close else '') if len(out) > 1 else ''


def load(name):
    with open(f'{SRC}/{name}.json', encoding='utf-8') as f:
        return json.load(f)['features']


def rings(g):
    return g['coordinates'] if g['type'] == 'Polygon' else [r for p in g['coordinates'] for r in p]


land = []
for f in load('ne_50m_land'):
    for ring in rings(f['geometry']):
        if max(c[1] for c in ring) < LAT_LOW:
            continue
        p = [pt(c) for c in ring]
        w, h = max(x for x, _ in p) - min(x for x, _ in p), max(y for _, y in p) - min(y for _, y in p)
        if max(w, h) < 0.35:
            continue
        half = len(p) // 2  # кольцо замкнуто: упрощаем двумя половинами, иначе хорда нулевой длины
        land.append(path(simplify(p[:half + 1], TOL) + simplify(p[half:], TOL)[1:], True))
lines = []
for f in load('ne_50m_admin_0_boundary_lines_land'):
    g = f['geometry']
    for ln in [g['coordinates']] if g['type'] == 'LineString' else g['coordinates']:
        lines.append(path(simplify([pt(c) for c in ln], TOL), False))
# подписи запасной карты: [название, x, y, при какой ширине обзора в градусах уже видно, страна ли]; крупные — первыми
labels = []
for f in load('ne_50m_admin_0_countries'):
    q = f['properties']
    if q.get('NAME_RU') and q.get('LABEL_X') is not None:
        x, y = pt((q['LABEL_X'], q['LABEL_Y']))
        labels.append([re.sub(r'\s*\(.*\)$', '', q['NAME_RU']), round(x, 2), round(y, 2), {1: 400, 2: 400, 3: 120, 4: 70, 5: 45}.get(int(q.get('LABELRANK') or 9), 25), 1])
labels.sort(key=lambda x: -x[3])
for f in sorted(load('ne_10m_populated_places'), key=lambda f: -(f['properties'].get('POP_MAX') or 0)):
    q = f['properties']
    pop = q.get('POP_MAX') or 0
    if q.get('NAME_RU') and pop >= 250_000 and re.search('[а-яё]', q['NAME_RU'].lower()):
        x, y = pt(f['geometry']['coordinates'])
        labels.append([re.sub(r'\s*\(.*\)$', '', q['NAME_RU']), round(x, 2), round(y, 2), 120 if pop >= 5e6 else 60 if pop >= 1e6 else 30 if pop >= 5e5 else 15, 0])
with open(MAP, 'w', encoding='utf-8') as f:
    json.dump({'w': 360, 'h': round(TOP - my(LAT_LOW), 2), 'top': round(TOP, 6), 'k': 100, 'land': ''.join(land), 'borders': ''.join(lines), 'labels': labels},
              f, ensure_ascii=False, separators=(',', ':'))


def norm(s):
    s = unicodedata.normalize('NFKD', s or '').encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]', '', s)


cities = {}
for f in sorted(load('ne_10m_populated_places'), key=lambda f: -(f['properties'].get('POP_MAX') or 0)):
    q = f['properties']
    ru, cc = (q.get('NAME_RU') or '').strip(), (q.get('ISO_A2') or '').upper()
    if not ru or not re.search('[а-яё]', ru.lower()) or not re.fullmatch('[A-Z]{2}', cc):
        continue
    for n in {norm(q.get('NAME')), norm(q.get('NAMEASCII')), norm(q.get('NAMEALT')), norm(q.get('NAME_EN'))} - {''}:
        cities.setdefault(f'{cc}:{n}', re.sub(r'\s*\(.*\)$', '', ru))
with open(CITIES, 'w', encoding='utf-8') as f:
    json.dump(cities, f, ensure_ascii=False, separators=(',', ':'), sort_keys=True)
print(len(land), 'контуров,', len(lines), 'границ,', len(cities), 'названий')
