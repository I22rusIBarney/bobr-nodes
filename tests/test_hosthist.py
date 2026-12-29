"""История доступности хостов из России: полоска за сутки и процент за неделю."""
from bot import hosthist as hh

NOW = 1_799_020_800


def chk(data, fail, ms=0):
    return {'data': data, 'fail': fail, 'by': {str(i): [int(i >= fail), 1, ms + i if ms and i >= fail else None] for i in range(data)}}


def test_day_and_week():
    h = {}
    for k in range(200, -1, -1):                                   # раз в час, больше недели
        hh.add(h, 'a', chk(2, 2 if k == 3 else 1 if k == 5 else 0, 100), NOW - k * 3600)
    hh.add(h, 'a', chk(0, 0), NOW)                                 # чекеры молчат — это не сбой
    v = hh.view(h['a'], NOW)
    assert len(h['a']) == hh.KEEP and v['hours'] == hh.KEEP
    assert len(v['day']) == 24 and v['day'][-4] == 'b' and v['day'][-6] == 'w' and v['day'].count('o') == 22
    assert v['pct'][-4:] == [0, 100, 100, 100] and v['pct'][-6] == 50
    assert v['ms'][-1] == 100 and v['ms'][-4] is None and v['week'] == round(100 * (336 - 3) / 336, 1)


def test_gaps_and_mixed_hour():
    h = {}
    hh.add(h, 'a', chk(2, 0, 50), NOW)
    hh.add(h, 'a', chk(2, 2), NOW + 300)
    hh.add(h, 'a', chk(2, 0, 70), NOW + 600)
    v = hh.view(h['a'], NOW + 700)
    assert v['day'] == '-' * 23 + 'w' and v['ms'][-1] == 60        # часть часа лежал — не весь час красный
    assert v['pct'][-1] == 67 and v['pct'][0] is None
    assert hh.view(None, NOW) is None and hh.view([], NOW) is None
