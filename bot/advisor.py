"""Советник: что поменять в группе, чтобы ноды реже блокировали, — и всё это одной кнопкой.

Здесь только разбор (чистые функции): что найдено и какие шаги нужны. Выполняет шаги web.py — по порядку:
отпечатки хостов (панель) → свои страницы-приманки (SSH) → Xray на нодах (задачи по одной) → мосты из России
(XHTTP на выходе задачей, потом пересборка профиля моста в панели).
"""
from __future__ import annotations

import re

from . import engine
from . import xbridge as xb

FLAGGED_FP = ('chrome', 'safari', 'ios')   # uTLS-отпечатки на подозрении у ТСПУ (Chrome 133 — подтверждено)
XRAY_MIN = 'v26.10.21'                     # с этой версии — XHTTP с ограничением соединений и свежие отпечатки
ORDER = ('foreign', 'fp', 'decoy', 'xray', 'bridge', 'balancer', 'join', 'fallback', 'provider')


def semver(v: str) -> tuple[int, int, int] | None:
    m = re.search(r'(\d+)\.(\d+)\.(\d+)', str(v or ''))
    return tuple(int(x) for x in m.groups()) if m else None


def xray_old(v: str) -> bool:
    s = semver(v)
    return s is not None and s < semver(XRAY_MIN)


def xray_target(releases: list[dict]) -> str:
    """Версия Xray для обновления: самый свежий не тестовый релиз не ниже XRAY_MIN ('' — такого нет)."""
    ok = [r['tag'] for r in releases if not r.get('pre') and semver(r.get('tag')) and semver(r['tag']) >= semver(XRAY_MIN)]
    return max(ok, key=semver) if ok else ''


def _outbound(profile: dict | None) -> dict:
    return next((o for o in ((profile or {}).get('config') or {}).get('outbounds', []) if o.get('tag') == xb.OUT_TAG), {})


def exit_has_xhttp(pnode: dict | None, profiles: dict[str, dict]) -> bool:
    """На ноде-выходе включён запасной XHTTP (без шифрования или с ключом X25519 — его мост умеет)."""
    cp = (pnode or {}).get('configProfile') or {}
    prof = profiles.get(cp.get('activeConfigProfileUuid'))
    x = engine.xhttp_of((prof or {}).get('config'))
    if not prof or not x:
        return False
    xin = next((i['uuid'] for i in prof.get('inbounds', []) if i['tag'] == x['tag']), None)
    if not xin or xin not in engine.active_inbounds(pnode):
        return False
    return x.get('decryption', 'none') == 'none' or engine.vless_encryption(x['decryption']) is not None


def bridge_recs(relays: list[dict], nodes: dict[str, dict], profiles: dict[str, dict], ssh_ok: set[str]) -> list[dict]:
    """Мосты со входом в России, которые ходят на выход не через XHTTP (или по Shadowsocks — его ТСПУ узнаёт)."""
    out = []
    for x in relays:
        if x.get('mode') not in xb.ROUTED or not x.get('made') or x.get('status') not in ('ok', 'warn') or not xb.is_ru(x):
            continue
        ob = _outbound(profiles.get((x['made'] or {}).get('profile')))
        net = (ob.get('streamSettings') or {}).get('network') or ''
        if ob.get('protocol') == 'vless' and net == 'xhttp':
            continue
        pnode = nodes.get(x['node_uuid'])
        if not pnode:
            continue
        need_exit = not exit_has_xhttp(pnode, profiles)
        why = ('Shadowsocks до выхода ТСПУ узнаёт' if ob.get('protocol') == 'shadowsocks'
               else 'каждое подключение через мост — отдельное TLS-соединение с выходом, а частые рукопожатия ТСПУ замораживает')
        name = x.get('remark') or x.get('node_name') or x['ip']
        out.append({'id': f'bridge:{x["id"]}', 'kind': 'bridge', 'rid': x['id'], 'exit': x['node_uuid'], 'need_exit': need_exit,
                    'title': f'Мост «{name}»: на выход через XHTTP',
                    'why': f'Вход в России, а {why}. Будет: ' + ('на выходе «' + pnode.get('name', '') + '» включится запасной XHTTP, потом ' if need_exit else '')
                           + 'мост пойдёт на выход одним-двумя соединениями. Подписку клиентам обновлять не нужно.',
                    'blocked': 'нет доступа по SSH к ноде-выходу — укажите его на её странице' if need_exit and x['node_uuid'] not in ssh_ok else ''})
    return out


def fp_rec(hosts: list[dict], mine: set[str], hy2_inbounds: set[str]) -> dict | None:
    """Хосты нод бота с отпечатком chrome/safari/ios (хосты продавцов и Hysteria2 — не трогаем)."""
    bad = [h for h in hosts if h.get('uuid') in mine and (h.get('fingerprint') or '') in FLAGGED_FP
           and (h.get('inbound') or {}).get('configProfileInboundUuid') not in hy2_inbounds]
    if not bad:
        return None
    return {'id': 'fp', 'kind': 'fp', 'hosts': [h['uuid'] for h in bad],
            'title': f'TLS-отпечаток firefox на {len(bad)} {_pl(len(bad), "хосте", "хостах", "хостах")}',
            'why': 'Сейчас стоит ' + ', '.join(sorted({h["fingerprint"] for h in bad})) + ': chrome в клиентах на Xray — устаревший Chrome 133, '
                   'ТСПУ ограничивает его соединения; safari и ios тоже на подозрении. Клиенты подхватят с обновлением подписки.',
            'names': [h.get('remark') or h.get('address') or '' for h in bad][:20], 'blocked': ''}


UNKNOWN = 'хостер неизвестен'     # так отвечает donor.own_only_rule


def decoy_rec(cands: list[dict]) -> dict | None:
    """Ноды установщика Nuvrion с общей страницей «PokéHabitat»."""
    if not cands:
        return None
    own = [c for c in cands if c.get('own')]
    mine = 'Бот поставит свой небольшой сайт на домене ноды: чужие здесь показывать нельзя, соседей он не сканирует. '
    near = ('Бот найдёт по соседству с каждой нодой настоящие сайты, проверит их, а нейросеть (если подключена) отсеет подозрительные и выберет '
            'лучший; нода будет прозрачно показывать его (прокси). Не найдётся — поставит свой небольшой сайт. ')
    how = mine if len(own) == len(cands) else near + (f'Для {", ".join(c["name"] for c in own)} — сразу свой сайт: чужие там показывать нельзя. ' if own else '')
    return {'id': 'decoy', 'kind': 'decoy', 'nodes': [c['uuid'] for c in cands],
            'title': f'Своя страница-приманка на {len(cands)} {_pl(len(cands), "ноде", "нодах", "нодах")}',
            'why': 'Без ключа эти ноды показывают один и тот же сайт установщика — по нему их легко связать между собой. '
                   + how + 'Служебный API установщика закроется снаружи. Клиенты ничего не заметят.',
            'names': [c['name'] + (f' ({c["own"]})' if c.get('own') else '') for c in cands][:20], 'blocked': ''}


def foreign_rec(cands: list[dict]) -> dict | None:
    """Ноды у хостеров, которые запрещают чужие сайты, а нода показывает чужой: [{uuid, name, donor, reality}]."""
    if not cands:
        return None
    hard = [c for c in cands if c['reality']]
    return {'id': 'foreign', 'kind': 'foreign', 'nodes': [c['uuid'] for c in cands], 'reality': [c['uuid'] for c in hard],
            'title': f'Убрать чужой сайт на {len(cands)} {_pl(len(cands), "ноде", "нодах", "нодах")}',
            'why': ('Хостер запрещает прятаться за чужие сайты и может заблокировать сервер. ' if any(c.get('own') != UNKNOWN for c in cands) else '')
                   + ('Где хостер неизвестен, бот перестраховывается. ' if any(c.get('own') == UNKNOWN for c in cands) else '') + 'Бот поставит вместо них свой сайт на домене ноды.'
                   + (' Там, где чужое имя стоит в самих подключениях, Xray перезапустится, а клиентам может понадобиться обновить подписку.' if hard else ' Клиенты ничего не заметят.'),
            'names': [c['name'] + (f' ({c["own"]})' if c.get('own') else '') + f': {c["donor"]}' for c in cands][:20], 'blocked': ''}


def join_rec(todo: list[dict]) -> dict | None:
    """У страны есть балансировщик, а часть её нод — отдельными хостами (joinbal.plan)."""
    left = [f'{name} — {why}' for t in todo for name, why in t.get('left') or []]
    todo = [t for t in todo if t['nodes']]
    if not todo and not left:
        return None
    if not todo:
        return {'id': 'join', 'kind': 'join', 'nodes': [], 'title': f'{len(left)} {_pl(len(left), "нода", "ноды", "нод")} вне балансировщика своей страны',
                'why': 'Скрыть их бот не может: часть клиентов осталась бы без этой страны. Откройте этим сквадам в панели вход, на котором стоит балансировщик, и рекомендация применится.',
                'names': left[:20], 'blocked': 'сначала откройте сквадам вход балансировщика'}
    many = sum(len(t['nodes']) for t in todo)
    return {'id': 'join', 'kind': 'join', 'nodes': [],
            'title': f'Собрать в балансировщик страны ещё {many} {_pl(many, "ноду", "ноды", "нод")}',
            'why': 'У страны уже есть общий пункт, а эти ноды стоят в подписке отдельно, и люди сидят на них. Бот скроет их хосты, поставит теги балансировщика и '
                   'пронумерует. Клиенты увидят один пункт страны, приложение само выберет свободную ноду. Изменится после обновления подписки.',
            'names': ([f'{", ".join(t["nodes"])} → {t["label"]}' for t in todo] + left)[:20], 'blocked': ''}


def balancer_rec(todo: list[dict], shield: bool = False) -> dict | None:
    """Балансировщики с ошибкой в маршрутах или в связи с хостами (balfix.look)."""
    if not todo:
        return None
    n = len(todo)
    return {'id': 'balancer', 'kind': 'balancer', 'nodes': [],
            'title': f'Починить {n} {_pl(n, "балансировщик", "балансировщика", "балансировщиков")}',
            'why': 'Бот поправит шаблоны этих балансировщиков набором «Россия напрямую»: российские сайты и сервисы проверки IP пойдут мимо VPN и не увидят адрес ноды. '
                   'Хосты и их теги останутся как есть, а ваши правила из шаблонов переедут в «Роутинг» → «Свои сайты» и будут действовать на всю группу. '
                   + ('Если среди них есть сайты «через VPN», Xray на нодах перезапустится: включена защита нод. ' if shield else '')
                   + 'Вернуть прежние правила можно там же: снимите отметку с шаблона. Дойдёт до клиентов, когда обновится подписка.',
            'names': [f'{t["name"]}: {", ".join(t["why"])}' for t in todo][:20], 'blocked': ''}


def fallback_rec(templates: list[dict]) -> dict | None:
    """Шаблоны с балансировщиком, которым некуда уйти от упавшей ноды: [{uuid, name}]."""
    if not templates:
        return None
    n = len(templates)
    return {'id': 'fallback', 'kind': 'fallback', 'nodes': [],
            'title': f'Запасной путь {n} {_pl(n, "балансировщику", "балансировщикам", "балансировщикам")}',
            'why': 'Сейчас приложение не смотрит, жива ли нода: упавшая продолжает получать свою долю соединений, и часть сайтов не открывается. С запасным путём она '
                   'выпадает из выбора через 1–2 минуты и возвращается сама. Меняется только шаблон подписки, ноды не перезапускаются. Дойдёт до клиентов, когда обновится подписка. '
                   'Попробовать на себе можно в «Хосты» → «Балансировщик».',
            'names': [t['name'] for t in templates][:20], 'blocked': ''}


def provider_rec(todo: dict[str, dict], names: dict[str, str]) -> dict | None:
    """Ноды, у которых в панели не указан провайдер, а бот его знает (provider.plan)."""
    if not todo:
        return None
    new = sorted({t['name'] for t in todo.values() if not t['uuid']})
    return {'id': 'provider', 'kind': 'provider', 'nodes': list(todo),
            'title': f'Указать провайдера у {len(todo)} {_pl(len(todo), "ноды", "нод", "нод")}',
            'why': 'В карточке ноды в панели провайдер пустой, а бот его знает. Заполнит только пустые, поставленное вами не изменит. На работу нод не влияет.'
                   + (f' Заведёт в панели новых провайдеров: {", ".join(new)}.' if new else ''),
            'names': [f'{names.get(u, u)}: {t["name"]}' for u, t in todo.items()][:20], 'blocked': ''}


def xray_rec(nodes: list[dict], target: str) -> dict | None:
    """Ноды бота (с доступом по SSH) с Xray старше XRAY_MIN."""
    if not nodes:
        return None
    return {'id': 'xray', 'kind': 'xray', 'nodes': [n['uuid'] for n in nodes], 'target': target,
            'title': f'Xray {target or "посвежее"} на {len(nodes)} {_pl(len(nodes), "ноде", "нодах", "нодах")}',
            'why': f'Сейчас Xray старше {XRAY_MIN}: в новых версиях — XHTTP с ограничением соединений и отпечатки без Chrome 133. '
                   'Ноды обновляются по одной; каждая перезапустится на несколько секунд, а если не выйдет на связь — бот вернёт прежнюю версию. '
                   'Пользователям стоит обновить Happ.',
            'names': [n['name'] for n in nodes][:20], 'blocked': '' if target else 'GitHub не ответил — не знаю, какую версию ставить'}


def sort_recs(recs: list[dict]) -> list[dict]:
    return sorted((r for r in recs if r), key=lambda r: ORDER.index(r['kind']) if r['kind'] in ORDER else len(ORDER))   # новый вид без места в списке — в конец, а не ошибка на всю группу


def _pl(n: int, one: str, few: str, many: str) -> str:
    n = abs(n) % 100
    if 10 < n < 20:
        return many
    return one if n % 10 == 1 else few if 1 < n % 10 < 5 else many
