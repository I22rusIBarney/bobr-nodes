"""Списки geosite (category-ru, telegram, apple…) текстом — для ответа «куда пойдёт сайт». Исходник тот же, из которого
собирают geosite.dat: github.com/v2fly/domain-list-community. Только справка: сами правила работают на клиенте."""
from __future__ import annotations

import logging
import re
import threading
import time

URL = 'https://raw.githubusercontent.com/v2fly/domain-list-community/master/data/{}'
KEEP, RETRY, MAX_FILES = 7 * 86400, 600, 400
_cache: dict[str, tuple[float, list[str] | None]] = {}
_lock = threading.Lock()


def _load(name: str, get, seen: set[str]) -> list[str]:
    if name in seen or len(seen) >= MAX_FILES:
        return []
    seen.add(name)
    out = []
    for ln in get(URL.format(name)).splitlines():
        ln = ln.split('#')[0].strip()
        if not ln:
            continue
        x = ln.split()[0]
        if x.startswith('include:'):
            inc = x[8:]
            if re.fullmatch(r'[a-z0-9_!-]+', inc):
                out += _load(inc, get, seen)
        elif x.startswith(('full:', 'keyword:', 'regexp:', 'domain:')):
            out.append(x)
        else:
            out.append('domain:' + x)
    return out


def _get(url: str) -> str:
    import httpx
    r = httpx.get(url, timeout=10, follow_redirects=True)
    r.raise_for_status()
    return r.text


def get(name: str, fetch=_get, now: float | None = None) -> list[str] | None:
    """Домены списка; None — узнать не удалось."""
    if name == 'private':
        return ['full:localhost', 'domain:local', 'domain:lan', 'domain:internal', 'domain:home.arpa']
    now = now or time.time()
    with _lock:
        hit = _cache.get(name)
        if hit and now - hit[0] < (KEEP if hit[1] is not None else RETRY):
            return hit[1]
        try:
            v = _load(name, fetch, set())
        except Exception as e:  # noqa: BLE001 — справка: без списка ответим «скорее всего»
            logging.getLogger(__name__).info('geosite %s: %s', name, e)
            v = hit[1] if hit else None
        _cache[name] = (now, v)
        return v
