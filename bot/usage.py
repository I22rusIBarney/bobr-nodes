"""Расход клиента для карточки Стража: месяц по дням и нодам (из панели), последние сутки между проверками и вывод словами."""
from __future__ import annotations

import datetime as dt
import re

DAYS = 30
USED = 100 * 2**20         # день, когда человек пользовался VPN: меньше — фон приложений
BIG = 5                    # во столько раз больше обычного — всплеск (до пяти раз — жизнь)
BIG_MIN = 10 * 2**30       # и не меньше этого: в пять раз больше ста мегабайт никого не волнует
GROW = 3                   # неделя держится во столько раз выше прежнего — расход вырос
SHORT = 20 * 60            # проверки чаще (нажали «Проверить сейчас») склеиваем в один промежуток


# признаки, которые судят по объёму, и за сколько последних дней этот объём
VOLUME = {'rate': 2, 'day': 3, 'spike': 3, 'peer': 8}
SOFT = ' (почти всё — через серверы продавца, там цифра бывает завышена в разы, поэтому баллов не даю)'


def share(m: dict, exits, days: int) -> float:
    """Какая доля расхода за последние дни прошла через ноды exits."""
    last = m['days'][-days:]
    total = sum(d['bytes'] for d in last)
    return sum(b for d in last for name, _cc, b in d['nodes'] if name in set(exits)) / total if total else 0


def fetch(call, ids, now: float) -> dict | None:
    """{'days': [{'day', 'bytes', 'nodes': [[нода, страна, байт], …]}, …], 'nodes': [{'name', 'cc', 'bytes'}, …]} или None — панель так не умеет.
    Панель 3.x ждёт номер клиента, прежние — uuid: пробуем оба."""
    end = dt.datetime.fromtimestamp(now, dt.timezone.utc).date()
    q = f'?start={end - dt.timedelta(days=DAYS - 1)}&end={end}&topNodesLimit=100'
    for i in sorted({str(x) for x in ids}, key=lambda x: not x.isdigit()):
        if not re.fullmatch(r'[\w-]{1,64}', i):
            continue
        try:
            got = parse(call('GET', f'/api/bandwidth-stats/users/{i}{q}'))
        except Exception as e:  # noqa: BLE001
            if 'HTTP 404' in str(e) or 'HTTP 400' in str(e):
                continue
            raise
        if got:
            return got
    return None


def parse(r) -> dict | None:
    cats = (r or {}).get('categories') if isinstance(r, dict) else None
    if not isinstance(cats, list) or not cats:
        return None
    num = lambda xs, i: int(float(xs[i] or 0)) if isinstance(xs, list) and i < len(xs) else 0  # noqa: E731
    series = [s for s in r.get('series') or [] if isinstance(s, dict)]
    total = r.get('sparklineData')
    days = []
    for i, c in enumerate(cats):
        by = sorted(([str(s.get('name') or 'нода удалена')[:40], str(s.get('countryCode') or ''), num(s.get('data'), i)] for s in series), key=lambda x: -x[2])
        days.append({'day': str(c)[:10], 'bytes': num(total, i) if total else sum(x[2] for x in by), 'nodes': [x for x in by if x[2] > 0][:8]})
    nodes = sorted(({'name': str(s.get('name') or 'нода удалена')[:40], 'cc': str(s.get('countryCode') or ''),
                     'bytes': sum(num(s.get('data'), i) for i in range(len(cats)))} for s in series), key=lambda x: -x['bytes'])
    return {'days': days, 'nodes': [n for n in nodes if n['bytes'] > 0]}


def steps(pts, now: float) -> list[dict]:
    """Последние сутки как есть: сколько прошло между соседними проверками, без пересчёта на час. bytes = None — проверки не было больше двух часов."""
    pts = sorted(p for p in (pts or []) if p[0] >= now - 25 * 3600)
    out, a = [], None
    for i, p in enumerate(pts):
        if a is None:
            a = p
            continue
        if p[0] - a[0] < SHORT and i < len(pts) - 1:
            continue
        out.append({'from': a[0], 'to': p[0], 'bytes': p[1] - a[1] if p[0] - a[0] <= 2 * 3600 and p[1] >= a[1] else None})
        a = p
    return out


def _mid(xs: list) -> float:
    xs = sorted(xs)
    return (xs[(len(xs) - 1) // 2] + xs[len(xs) // 2]) / 2


def story(m: dict, exits=(), even: bool = False) -> dict:
    """Что значит этот график. usual — обычный день (середина по дням, когда человек пользовался), spikes — дни-всплески.
    exits — ноды, через которые идут клиенты серверов продавца; even — последние сутки качает ровно, без ночи."""
    from .guard import fold, gb
    days = m['days']
    today, past = days[-1], days[:-1]
    on = [d['bytes'] for d in past if d['bytes'] >= USED]
    before = [d['bytes'] for d in past[:-7] if d['bytes'] >= USED]
    usual = _mid(before if len(before) >= 3 else on) if len(on) >= 3 else None
    out = {'today': today['bytes'], 'usual': usual, 'total': sum(d['bytes'] for d in days), 'spikes': [], 'kind': 'new', 'tone': '',
           'title': 'Данных пока мало', 'text': 'Обычный расход будет виден, когда клиент попользуется VPN хотя бы три дня.', 'todo': '', 'via': ''}
    if usual is None:
        return out
    big = lambda b: b >= BIG * usual and b >= BIG_MIN  # noqa: E731
    out['spikes'] = [d['day'] for d in days if big(d['bytes'])]
    week = days[-8:]
    hot = [d for d in week if big(d['bytes'])]
    last = [d['bytes'] for d in past[-7:]]
    ru = lambda s: '.'.join(reversed(s[5:].split('-')))  # noqa: E731
    if len(before) >= 3 and sum(1 for b in last if b >= GROW * usual and b >= BIG_MIN / 2) >= 5:
        out.update(kind='grow', tone='warn', title='Расход вырос и держится', text=f'За последнюю неделю — {gb(_mid(last))} в день, раньше было {gb(usual)}.',
                   todo='Проверьте, не появились ли новые устройства и сети. Если нет — спросите клиента, что изменилось.')
    elif len(hot) >= 3:
        out.update(kind='repeat', tone='warn', title='Всплески повторяются', text=f'За неделю таких дней {len(hot)}, самый большой — {gb(max(d["bytes"] for d in hot))}. Обычно {gb(usual)} в день.',
                   todo='Спросите клиента, что он качает. Внятного ответа нет — перевыпустите подписку.')
    elif hot:
        top = max(hot, key=lambda d: d['bytes'])
        when = 'Сегодня' if top is today else ru(top['day'])
        out.update(kind='spike', tone='warn', title='Разовый всплеск' if len(hot) == 1 else 'Два всплеска за неделю',
                   text=f'{when} — {gb(top["bytes"])}, в {fold(top["bytes"] / usual)} больше обычного дня ({gb(usual)}).',
                   todo='Одна большая загрузка — это ещё не раздача. Вернитесь, если повторится.')
    else:
        out.update(kind='calm', tone='ok', title='Расход обычный', text=f'Сегодня {gb(today["bytes"])}, обычно {gb(usual)} в день.')
    if hot:
        by: dict[str, int] = {}
        for d in hot:
            for name, _cc, b in d['nodes']:
                by[name] = by.get(name, 0) + b
        name = max(by, key=by.get) if by else ''
        if name and by[name] >= 0.7 * sum(d['bytes'] for d in hot):
            out['via'] = f'Почти всё — через {name}.'
            if name in set(exits):
                out['via'] += (' Через неё идут серверы продавца, и цифра может быть завышена в разы: нода качает с запасом на своей скорости, а если клиент '
                               'с медленным интернетом обрывает загрузку, лишнее уже посчитано.')
                out.update(tone='', todo='По этой цифре не судите. Спросите клиента, качал ли он что-то большое.')
    if even:
        out.update(tone='warn', title=out['title'] if out['kind'] != 'calm' else 'Качает круглые сутки',
                   text=out['text'] + ' Последние сутки трафик идёт ровно, без ночной паузы: так чаще работает сервер, а не человек.',
                   todo=out['todo'] or 'Посмотрите, нет ли среди устройств сервера, и вернитесь через день: повторится — спросите клиента.')
    return out


def view(d: dict, got: dict | None) -> dict:
    """Блок «Трафик» карточки. got — месяц из панели; None — показываем то, что накопил бот."""
    m = got or {'days': [{'day': t['day'], 'bytes': t['bytes'], 'nodes': []} for t in [*d['traffic'], *([d['today']] if d.get('today') else [])]], 'nodes': []}
    if not m['days']:
        return {'days': [], 'nodes': [], 'steps': d.get('steps') or [], 'source': 'bot', 'story': None}
    return {**m, 'steps': d.get('steps') or [], 'source': 'panel' if got else 'bot', 'norm': d.get('norm'),
            'story': story(m, d.get('exits') or (), bool(d.get('even')))}
