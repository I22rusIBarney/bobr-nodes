"""Подписка группы не доходит до чекера: узнать почему и, если дело в связи, передать её самим.

Чекер стоит в России и берёт подписку по ссылке. Адрес подписки оттуда часто не открывается — тогда у группы нет ни одной
проверки, хотя ссылка верная. Бот скачивает подписку сам и кладёт на чекер файлом. Имя группы у файла чекер не знает,
поэтому она записана в названиях серверов («bnodes-g7¦Netherlands») — checker.poll снимает метку обратно."""
from __future__ import annotations

import json
import shlex

from . import engine
from . import upstream as ups
from .engine import StepError

HWID = '0JLQq9Ca0JvQrtCn0Jgg0JHQm9Cp0KLQrCBIV0lE'   # с такими заголовками xray-checker сам берёт JSON-подписку
UA = 'Happ/1.0'


def load(url: str, public_only: bool = False) -> list[dict]:
    """Подписка глазами чекера → конфиги с настоящими серверами. StepError — причина словами."""
    from .sublook import stub
    code, raw, _ = ups._get(url, {'User-Agent': UA, 'Accept': '*/*', 'X-Hwid': HWID}, public_only)
    if code >= 400:
        raise StepError(f'по ссылке подписки панель отвечает ошибкой {code}' + ('. Похоже, пользователя с такой ссылкой уже нет' if code == 404 else ''))
    if raw[:300].lstrip().lower().startswith((b'<!doctype', b'<html')):
        raise StepError('по ссылке открывается веб-страница, а не подписка')
    kind, items = ups.parse_body(raw)
    if kind != 'json':
        out = []
        for x in items:
            try:
                out.append(ups.link_config(x))
            except (ValueError, KeyError, IndexError, TypeError, StepError):
                continue
        items = out
    real = [c for c in items if not ups.placeholder(ups.main_of(c)) or any(ends(c))]
    if not real:
        name = str((items[0] if items else {}).get('remarks') or '')
        raise StepError(stub(name) + '. Обычно это истёкший или выключенный пользователь либо лимит устройств')
    return real


def ends(cfg: dict):
    """Все серверы конфига: (адрес, порт)."""
    for o in cfg.get('outbounds') or []:
        s = o.get('settings') if isinstance(o, dict) and isinstance(o.get('settings'), dict) else {}
        for srv in [*(s.get('vnext') or []), *(s.get('servers') or []), s]:
            if isinstance(srv, dict) and srv.get('address') and srv.get('port') and not isinstance(srv['address'], list):
                m = {'address': srv['address'], 'port': srv['port']}
                if not ups.placeholder(m):
                    yield str(srv['address']), int(srv['port'])


def has(cfgs: list[dict], host: dict) -> bool:
    """Есть ли хост панели в подписке: по адресу и порту или по названию."""
    want = (str(host.get('address') or ''), int(host.get('port') or 0))
    return any(want in set(ends(c)) or ups.norm(c.get('remarks')) == ups.norm(host.get('remark')) for c in cfgs)


def text(cfgs: list[dict], mark: str) -> str:
    return json.dumps([{**c, 'remarks': f'{mark}¦{c.get("remarks") or ""}'} for c in cfgs], ensure_ascii=False, separators=(',', ':'))


def probe(r: engine.Remote, url: str) -> str:
    """Открывается ли подписка с самого чекера. '' — да, иначе что не так."""
    _, out = r.run('T=$(mktemp); W=$(curl -sS -L -m 25 --max-filesize 4194304 -A ' + shlex.quote(UA) + ' -H ' + shlex.quote('X-Hwid: ' + HWID) + ' -o $T '
                   '-w "%{http_code}" ' + shlex.quote(url) + ' 2>/dev/null); echo "SUB_CODE ${W:-000} SUB_RC $?"; echo "SUB_HEAD $(head -c 1 $T)"; rm -f $T', 60)
    out = engine.strip_ansi(out)
    code = out.split('SUB_CODE ', 1)[-1].split()[0] if 'SUB_CODE ' in out else ''
    head = out.split('SUB_HEAD ', 1)[-1].strip()[:1] if 'SUB_HEAD ' in out else ''
    if not code:
        raise StepError('чекер не ответил')
    if code == '000':
        return 'адрес подписки не открывается из России'
    if code[:1] != '2':
        return f'серверу в России подписка отвечает ошибкой {code}'
    return '' if head in ('[', '{') else 'серверу в России вместо подписки приходит что-то другое'


# ───────── пользователь для проверки ─────────
USER = 'bobr_checker'
NOTE = 'Bobr Nodes: проверка нод из России — не удалять'


def make_user(panel: engine.Panel) -> tuple[dict, bool]:
    """Отдельный пользователь панели для чекеров: бессрочный, без лимитов, во всех сквадах. (пользователь, создан ли сейчас).
    Уже заводили — берём его и чиним, а чужого с таким именем не трогаем."""
    import datetime as dt

    from .autowatch import PROBE
    from .xbridge import _merge, _squad_ids, _unwrap, find_user, user_ref
    squads = [s['uuid'] for s in panel.call('GET', '/api/internal-squads')['internalSquads']
              if s.get('inbounds') and not str(s.get('name') or '').startswith(PROBE)]
    if not squads:
        raise StepError('в панели нет ни одного сквада со входами нод — сначала добавьте сквад')
    far = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=3650)).strftime('%Y-%m-%dT%H:%M:%S.000Z')
    good = {'expireAt': far, 'trafficLimitBytes': 0, 'trafficLimitStrategy': 'NO_RESET', 'hwidDeviceLimit': 0}
    for name in (USER, f'{USER}_2', f'{USER}_3'):
        u = find_user(panel, name)
        if u and str(u.get('description') or '') != NOTE:
            continue
        if u:
            return _merge(u, panel.call('PATCH', '/api/users', {**user_ref(u), **good, 'status': 'ACTIVE',
                                                                'activeInternalSquads': sorted({x for x in _squad_ids(u) if x} | set(squads))})), False
        try:
            u = _unwrap(panel.call('POST', '/api/users', {'username': name, **good, 'activeInternalSquads': squads, 'description': NOTE}))
        except StepError as e:
            if 'already exists' in str(e):
                continue
            raise
        return u or {}, True
    raise StepError(f'в панели уже есть другие пользователи с именем {USER} — вставьте ссылку подписки сами')
