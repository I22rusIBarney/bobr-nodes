"""«Минимум участия»: один переключатель на группу. Включает всё, что бот может сделать сам и вернуть назад;
что стоит денег, касается клиента или может сломать — остаётся вопросом. Выключили — вернутся прежние настройки,
кроме тех, что меняли после включения."""
from __future__ import annotations

import json

from . import guard as gd
from .autopilot import auto_cfg
from .monitor import settings_of

SELF = ['Чинит ноды, которые не открываются из России: маскировка, запасной вход, переустановка', 'Обновляет ноды и Xray, при сбое возвращает прежнюю версию',
        'Ставит обновления системы на серверы, без перезагрузки', 'Перезапускает зависшие серверы у хостера', 'Следит за нагрузкой, скоростью и клиентами',
        'Проверяет подозрительных клиентов нейросетью и лишнее не присылает']
ASK = ['Купить или продлить сервер, сменить IP', 'Перевыпустить подписку или отключить клиента', 'Перезагрузить серверы после обновления']


def want(prof: dict, admin: bool = True) -> dict:
    """Какие настройки должны стоять: {раздел: {ключ: значение}}."""
    a = auto_cfg(prof)
    return {'auto': {'update': True, 'os': True, 'load': True, 'lux_restart': True, 'mem_restart': True, 'scale': 'ask', 'bal_days': max(7, a['bal_days'])},
            'mon': {'mon_mode': 'auto', 'mon_quiet': False, 'mon_speed': True, **({'mon_ai': True} if admin else {})},
            'guard': {'on': True, 'auto': 'off', **({'ai': True} if admin else {})}}     # нейросеть — на ключе администратора


def now(prof: dict) -> dict:
    return {'auto': auto_cfg(prof), 'mon': settings_of(prof), 'guard': gd.cfg(prof)}


def write(prof: dict, part: str, vals: dict) -> dict:
    if part == 'mon':
        return {**prof, **vals}
    base = auto_cfg(prof) if part == 'auto' else gd.cfg(prof)
    return {**prof, part: {**base, **vals}}


def view(store, prof: dict) -> dict:
    on = bool(store.get(f'calm:{prof["id"]}'))
    cur, off = now(prof), []
    if on:
        names = {'update': 'автообновление нод', 'os': 'обновление серверов', 'load': 'нагрузка', 'lux_restart': 'перезапуск серверов', 'mem_restart': 'перезапуск Xray при нехватке памяти', 'scale': 'предложения докупить',
                 'bal_days': 'прогноз баланса', 'mon_mode': 'починка', 'mon_quiet': 'сообщения мониторинга', 'mon_ai': 'советы нейросети при починке', 'mon_speed': 'замер скорости',
                 'on': 'Страж', 'ai': 'нейросеть в Страже', 'auto': 'действия Стража'}
        mine = json.loads(store.get(f'calm:{prof["id"]}') or '{}')
        off = [names[k] for part, vals in want(prof).items() for k, v in vals.items() if k in (mine.get(part) or {}) and cur[part].get(k) != v and k != 'bal_days']
    return {'on': on, 'self': SELF, 'ask': ASK, 'changed': off}


def turn(store, prof: dict, on: bool, admin: bool = True) -> dict:
    """Включить или выключить; возвращает новые настройки группы (сохраняет вызывающий)."""
    key = f'calm:{prof["id"]}'
    if on:
        was, cur = {}, now(prof)
        prev = json.loads(store.get(key) or '{}')
        for part, vals in want(prof, admin).items():
            was[part] = {k: (prev.get(part) or {}).get(k, cur[part].get(k)) for k in vals}   # повторное включение не затирает исходное
            prof = write(prof, part, vals)
        store.set(key, json.dumps(was))
        return prof
    was = json.loads(store.get(key) or '{}')
    store.set(key, '')
    cur, tgt = now(prof), want(prof)
    for part, vals in was.items():
        prof = write(prof, part, {k: v for k, v in vals.items() if cur[part].get(k) == tgt[part].get(k)})
    return prof
