"""Имена и домены нод, выбор ОС."""
from __future__ import annotations

import random
import re
from typing import Callable

DEFAULT_PATTERN = '{word}'
OLD_PATTERN = '{cc}{n}'  # прежний шаблон: de1, de2, nl1 — по такому имени видно, что это нода, а соседние легко перебрать
# обычные имена поддоменов: как у сайта, а не у сервера
WORDS = ('about archive art atlas audio autumn bakery barn bazaar berry bike bistro bloom blog board books bridge brook cabin cafe '
         'camp canvas career casa catalog cedar chef city class clinic cloud clover club coast coffee corner craft daily deco delta '
         'design desk diary dish docs dress eco event expo fabric family farm fashion field film flora folk food forest forum '
         'fresh fruit gallery garden gift glass gold grain green grove guide harbor health help hill history home honey hotel house '
         'idea info island journal kids kitchen lab lake lamp learn library life light linen lodge loft lunch magazine maple market '
         'meadow media menu mint mobile moon mountain museum music news north notes oak ocean office olive orange orchard order '
         'outlet paper park partner pearl photo pine place planet poem portal press print promo quilt radio recipe rent review '
         'river road roof room rose sale salon school sea season shop silver sky smile snow song spring star start stone store '
         'story studio style summer sun support tea team theatre ticket toys trade travel tree trend trip valley velvet video view '
         'village vintage violet water wave weekend wiki willow wind winter wood wool work world yard yoga zen').split()
_RNG = random.SystemRandom()
FORBIDDEN = ('vpn',)  # в автоматических именах не светим назначение сервера

DOMAIN_RE = re.compile(r'^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$')
LABEL_RE = re.compile(r'^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$')

OS_PREFERENCE = ('ubuntu2404', 'debian12', 'ubuntu2204', 'debian13')


def norm_domain(d: str) -> str:
    d = (d or '').strip().lower().removeprefix('https://').removeprefix('http://').split('/')[0].rstrip('.')
    return d


def valid_domain(d: str) -> bool:
    return bool(DOMAIN_RE.match(d))


def check_pattern(pattern: str, base: str) -> str | None:
    """Ошибка в шаблоне автоимён или None."""
    if '{n}' not in pattern and '{word}' not in pattern:
        return 'в шаблоне нужно обычное слово {word} или номер {n}, например {word} или {cc}{n}'
    low = (pattern + '.' + base).lower()
    for w in FORBIDDEN:
        if w in low:
            return f'в автоматических именах не должно быть «{w}»'
    sample = render(pattern, 'de', 12)
    if not LABEL_RE.match(sample):
        return f'получается некорректное имя «{sample}» — только латиница, цифры и дефис'
    if not valid_domain(f'{sample}.{base}'):
        return f'некорректный базовый домен «{base}»'
    return None


def spread(bases: list[str], used: set[str], count: int) -> list[str]:
    """По какому домену назвать каждую из count нод: каждый раз — тот, на котором нод меньше всего. Так один домен,
    попавший под фильтр или в чужой список, не тянет за собой остальные ноды."""
    load = {b: sum(1 for d in used if d.endswith('.' + b)) for b in bases}
    out = []
    for _ in range(count):
        b = min(bases, key=load.get)
        load[b] += 1
        out.append(b)
    return out


def cc_of(location: str) -> str:
    cc = re.sub(r'[^a-z]', '', (location or '').lower())
    return cc or 'n'


def render(pattern: str, cc: str, n: int, word: str = 'garden') -> str:
    return pattern.replace('{cc}', cc).replace('{n}', str(n)).replace('{word}', word).lower()


def auto_names(pattern: str, base: str, location: str, count: int, used: set[str],
               exists: Callable[[str], bool] | None = None, limit: int = 500, rng=_RNG) -> list[str]:
    """Свободные домены по шаблону: со словом — garden.example.com, studio.example.com в случайном порядке, с номером —
    de1.example.com, de2.example.com… Занятые (в задачах бота или уже с DNS-записью) пропускаются."""
    cc = cc_of(location)
    if '{word}' in pattern:
        out = []
        words = rng.sample(WORDS, len(WORDS))
        # слова кончились — пары: garden-studio (их хватит на любую группу)
        pairs = (f'{a}-{b}' for a in words for b in words if a != b)
        for i, w in enumerate(w for src in (words, pairs) for w in src):
            if len(out) >= count or i >= limit + len(words):
                break
            d = f'{render(pattern, cc, i % 9 + 1, w)}.{base}'
            if d not in used and d not in out and not (exists and exists(d)):
                out.append(d)
        if len(out) < count:
            raise ValueError('не удалось подобрать свободные имена')
        return out
    out: list[str] = []
    n = 0
    while len(out) < count and n < limit:
        n += 1
        d = f'{render(pattern, cc, n)}.{base}'
        if d in used or d in out:
            continue
        if exists and exists(d):
            continue
        out.append(d)
    if len(out) < count:
        raise ValueError('не удалось подобрать свободные имена')
    return out


def modernize(store) -> int:
    """Один раз: группы с прежним шаблоном по умолчанию (de1, nl2) переводит на обычные слова. Свои шаблоны не трогает;
    вернуть прежний можно в настройках группы — второй раз бот его не поменяет."""
    if store.get('names_word'):
        return 0
    old = [p for p in store.profiles() if (p.get('name_pattern') or OLD_PATTERN) == OLD_PATTERN]
    for p in old:
        store.save_profile({**p, 'name_pattern': DEFAULT_PATTERN})
    store.set('names_word', '1')
    return len(old)


def node_name(domain: str) -> str:
    """Имя ноды в панели: первая часть домена, 3–30 символов."""
    label = domain.split('.')[0]
    if len(label) < 3:
        label = (label + '-node')[:30]
    return label[:30]


def pick_os(codes: list[str]) -> str | None:
    low = {c.lower(): c for c in codes}
    for want in OS_PREFERENCE:
        for k, orig in low.items():
            if re.sub(r'[^a-z0-9]', '', k) == want:
                return orig
    for k, orig in low.items():
        if k.startswith(('ubuntu', 'debian')):
            return orig
    return None
