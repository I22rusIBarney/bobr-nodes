"""История доступности хостов из России: сутки по каждому чекеру и процент за неделю."""
from bot import hosthist as hh

NOW = 1_799_020_800


def chk(*ok):
    return {'data': len(ok), 'fail': ok.count(0), 'by': {str(i): [x, 1, 100 if x else None] for i, x in enumerate(ok)}}


def test_lanes_and_week():
    h = {}
    for k in range(200, -1, -1):                                   # раз в час, больше недели
        hh.add(h, 'a', chk(0, 0) if k == 3 else chk(1, 0) if k == 5 else chk(1, 1), NOW - k * 3600)
    hh.add(h, 'a', {'data': 0, 'fail': 0}, NOW)                    # чекеры молчат — это не сбой
    v = hh.view(h['a'], NOW, ['0', '1', '9'])
    assert len(h['a']) == hh.KEEP == v['hours'] and [len(x) for x in h['a']].count(6) == hh.LANES
    assert v['by']['0'][-4] == 0 and v['by']['0'].count(100) == 23 and v['by']['1'][-6] == 0 and v['by']['1'].count(100) == 22
    assert v['by']['9'] == [None] * 24 and v['week'] == round(100 * (336 - 3) / 336, 1)


def test_gaps_mixed_hour_and_old_rows():
    h = {'a': [[NOW // 3600 - 2, 24, 0, 1, 1], [NOW // 3600 - 1, 24, 24, 0, 0], [NOW // 3600, 4, 1, 1, 1]]}   # часы прежней версии: без разбивки
    hh.add(h, 'a', chk(1, 1), NOW)
    v = hh.view(h['a'], NOW, ['0'])
    assert v['by']['0'][-4:] == [None, 100, 0, None]               # кто именно не открыл в текущем часе — уже не узнать
    h = {}
    for c in (chk(1, 1), chk(1, 0), chk(1, 1), chk(1, 1)):
        hh.add(h, 'a', c, NOW)
    assert hh.view(h['a'], NOW, ['1'])['by']['1'][-1] == 75
    assert hh.view(None, NOW) is None and hh.view([], NOW) is None
