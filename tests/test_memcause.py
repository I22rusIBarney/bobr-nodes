"""Из-за чего занята память: перезапуск, накопление, кто держит, протоколы, автоперезапуск."""
import asyncio
import math
import subprocess

from bot import autopilot as ap, memcause as mc
from tests.test_automation import env, node  # noqa: F401

G, NOW = 2 ** 30, 1_800_000_000 // 86400 * 86400 + 86400
people = lambda t: 40 + 20 * math.sin(t / 86400 * 2 * math.pi)  # noqa: E731


def hist(f, hours=24):
    return [{'t': NOW - hours * 3600 + i * 180, 'online': round(people(i * 180)), 'mem': round(f(i * 180 / 3600, people(i * 180)))} for i in range(hours * 20)]


def titles(v):
    return ' | '.join(x['t'] for x in v['notes'])


def test_command_and_parse():
    out = subprocess.run(['bash', '-c', mc.CMD], capture_output=True, text=True).stdout
    assert mc.parse(out, 8 * G, 50)['parts'] and mc.parse('', G, 50) == {}
    out = 'PS 600000 7200 rw-core\nPS 100000 9000 node\nPS 40000 90000 systemd\nPS 30000 90000 dockerd\nPS 20000 90000 containerd\nMI SUnreclaim: 40960\nSK TCP: 25600 812\nSK UDP: 256 5\n'
    r = mc.parse(out, 2 * G, 60)
    assert r['parts']['xray'] == 600000 * 1024 and r['parts']['sock'] == 25856 * 4096 and r['parts']['docker'] == 50000 * 1024 and r['xray_up'] == 7200 and r['conns'] == 812
    assert abs(sum(r['parts'].values()) - 1.2 * G) < 2 ** 20


def test_like_pl1():
    """Было 90%, человек перезапустил Xray 6–40 минут назад, людей не убавилось — 29%."""
    h = hist(lambda t, o: 90 if t < 23.5 else 29)
    v = mc.verdict(h, {'mem': 29, 'mem_total': 2 * G, 'xray_up': 1800}, NOW)
    assert 'было 90%, стало 29%' in titles(v) and v['helped'] and v['fix'] == ['auto'] and 'запущен недавно' in titles(v)


def test_growth_is_told_from_people():
    up = 24 * 3600
    v = mc.verdict(hist(lambda t, o: 20 + 2 * t + .3 * o), {'mem': 78, 'mem_total': 2 * G, 'xray_up': up}, NOW)
    assert 'Копится: около 2,0% в час' in titles(v) and 'auto' in v['fix'] and '~6 ч' in v['notes'][0]['s']
    v = mc.verdict(hist(lambda t, o: 20 + .8 * o), {'mem': 50, 'mem_total': 2 * G, 'xray_up': up}, NOW)
    assert 'не копится' in titles(v) and not v['fix']
    v = mc.verdict(hist(lambda t, o: 20 + 40 * (1 - math.exp(-t / 2)) + .3 * o), {'mem': 70, 'mem_total': 2 * G, 'xray_up': up}, NOW)
    assert 'не копится' in titles(v)                       # вырос за первые часы и встал на полку


def test_who_holds():
    v = mc.verdict([], {'mem': 92, 'mem_total': 2 * G, 'xray_up': 90000, 'parts': {'xray': 1.2 * G, 'other': .4 * G}}, NOW)
    assert 'Больше всего держит Xray: 1,2 ГБ' in titles(v) and v['fix'][:2] == ['auto', 'restart'] and v['parts'][0]['pct'] == 60
    v = mc.verdict([], {'mem': 92, 'mem_total': G, 'xray_up': 90000, 'parts': {'xray': .2 * G, 'other': .5 * G}}, NOW)
    assert 'Дело не в Xray' in titles(v) and 'всего 1,0 ГБ' in titles(v) and 'size' in v['fix'] and 'auto' not in v['fix']
    old = {'mem': 30, 'mem_total': G, 'xray_up': 600, 'parts': {'xray': .8 * G}, 'parts_at': NOW - 900}
    assert mc.verdict([], old, NOW)['parts'] == []          # разбивка снята до перезапуска
    assert mc.verdict([], {}, NOW) == {'notes': [], 'parts': [], 'fix': [], 'helped': False}


def test_protocols_and_compare():
    cfg = {'inbounds': [{'tag': 'a', 'protocol': 'vless', 'streamSettings': {'network': 'xhttp', 'security': 'reality'}},
                        {'tag': 'b', 'protocol': 'vless', 'streamSettings': {'network': 'raw', 'security': 'tls'}}, {'tag': 'api', 'protocol': 'dokodemo-door'}]}
    assert mc.protocols(cfg, {'a', 'b', 'api'}) == ['XHTTP', 'Vision'] and mc.protocols(cfg, {'b'}) == ['Vision'] and mc.protocols(None, set()) == []
    row = lambda name, p, mb, on=50, **k: {'name': name, 'proto': p, 'online': on, 'used': mb * 2 ** 20, 'xray': True, 'up': 90000, **k}  # noqa: E731
    r = mc.compare([row('pl1', ['XHTTP', 'Vision'], 900), row('swe', ['XHTTP'], 800), row('de1', ['Vision'], 300), row('ee1', ['Vision'], 400), {'name': 'нет', 'online': 5, 'used': None, 'proto': []}])
    assert [x['name'] for x in r['rows']] == ['pl1', 'swe', 'ee1', 'de1'] and 'больше' in r['note']['t'] and '17 МБ на человека, без него — 7 МБ' in r['note']['s']
    assert mc.compare([row('pl1', ['XHTTP'], 900), row('de1', ['Vision'], 300)])['note'] is None                      # по одной ноде выводов не делаем
    assert mc.compare([row('a', ['XHTTP'], 900, up=60), row('b', ['XHTTP'], 900), row('c', ['Vision'], 3), row('d', ['Vision'], 3)])['note'] is None


def test_auto_restart(env, monkeypatch):  # noqa: F811
    store, prof, pilot, pl, bot = env
    pid, n, calls = prof['id'], node('a'), []
    pl.call = lambda m, path, body=None: calls.append(path) if body == {'forceRestart': True} else 1 / 0      # без force панель отвечает 400
    night, noon = NOW + 4 * 3600, NOW + 12 * 3600

    def go(t, mem, up=90000, on=True, parts=None):
        p = {**prof, 'auto': {'mem_restart': on, 'tz': 0}}
        pilot.put(f'ap:pload:{pid}:a', {'at': t, 'mem': mem, 'mem_total': 2 * G, 'xray_up': up, 'hist': [{'t': t - i * 180, 'mem': mem} for i in (2, 1, 0)]})
        pilot.put(f'ap:load:{pid}:a', {'at': t - 600, 'parts': parts} if parts else {})
        c, s = len(calls), len(bot.sent)
        asyncio.run(pilot.mem_guard(p, n, t))
        return len(calls) - c, ' '.join(x[1] for x in bot.sent[s:])
    assert go(night, 92, on=False) == (0, '') and go(night, 80) == (0, '') and go(night, 92, up=3600) == (0, '') and go(noon, 92) == (0, '')
    assert go(night, 92, parts={'xray': .1 * G, 'other': 1.5 * G}) == (0, '')            # держит не Xray
    assert go(night, 92, parts={'xray': 1.2 * G}) == (1, '') and calls == ['/api/nodes/a/actions/restart']
    assert go(night + 300, 40, up=280) == (0, '')
    k, said = go(night + 1000, 35, up=980)
    assert k == 0 and 'было 92%, стало 35%' in said
    assert go(night + 3600, 97) == (0, '')                                                # недавно уже было
    assert go(noon + 86400, 97)[0] == 1                                                    # вот-вот кончится — и днём
    assert 'не освободил' in go(noon + 86400 + 1000, 95)[1] and go(noon + 3 * 86400, 97) == (0, '')
    assert ap.clean_auto({'mem_restart': 1}, prof)['mem_restart'] is True
