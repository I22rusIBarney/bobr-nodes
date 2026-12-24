"""Что человек чаще открывает из поиска панели — это показываем первым. Свой счёт у каждого, хранит бот: он одинаков на всех устройствах.
Каждый выбор — плюс один, через две недели он весит вдвое меньше: привычки меняются."""
from __future__ import annotations

import json
import time

HALF = 14 * 86400
KEEP = 60


def _load(store, uid: int) -> dict:
    try:
        d = json.loads(store.get(f'search:{int(uid)}') or '{}')
        return {k: v for k, v in d.items() if isinstance(v, list) and len(v) == 2} if isinstance(d, dict) else {}
    except ValueError:
        return {}


def weights(store, uid: int, now: float | None = None) -> dict[str, float]:
    now = now or time.time()
    out = {k: round(w * .5 ** (max(0.0, now - t) / HALF), 2) for k, (w, t) in _load(store, uid).items()}
    return {k: w for k, w in out.items() if w >= .1}


def pick(store, uid: int, key: str, now: float | None = None) -> dict[str, float]:
    now = now or time.time()
    w = weights(store, uid, now)
    w[key] = round(w.get(key, 0) + 1, 2)
    w = dict(sorted(w.items(), key=lambda x: -x[1])[:KEEP]) | {key: w[key]}
    store.set(f'search:{int(uid)}', json.dumps({k: [v, int(now)] for k, v in w.items()}, ensure_ascii=False))
    return w
