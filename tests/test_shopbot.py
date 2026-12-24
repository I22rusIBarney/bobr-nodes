"""Аватарки бота продаж: календарь, Новый год, запасная картинка и сохранность токена."""
import asyncio
import datetime as dt
from types import SimpleNamespace as NS

import pytest

from bot import agent
from bot import shopbot as sb
from tests.test_automation import env  # noqa: F401
from tests.test_avatar import mp4

JPG = b'\xff\xd8\xff' + b'x' * 100
TOK = '123456789:' + 'A' * 35


def ts(y, m, d, h=12):
    return dt.datetime(y, m, d, h, tzinfo=dt.timezone.utc).timestamp()


def test_calendar():
    assert [sb.season(dt.date(2026, m, 1)) for m in range(1, 13)] == ['winter'] * 2 + ['spring'] * 3 + ['summer'] * 3 + ['autumn'] * 3 + ['winter']
    ny = lambda m, d: sb.is_newyear(dt.date(2026, m, d), sb.NY)  # noqa: E731
    assert ny(12, 20) and ny(12, 31) and ny(1, 14) and not ny(1, 15) and not ny(12, 19) and not ny(7, 1)
    assert sb.is_newyear(dt.date(2026, 1, 5), ('01-01', '01-08')) and not sb.is_newyear(dt.date(2026, 12, 31), ('01-01', '01-08'))
    assert sb.day('02-29') == '02-29'
    for bad in ('02-30', '13-01', '', None, '1-1'):
        with pytest.raises(ValueError):
            sb.day(bad)


def test_year(env, tmp_path, monkeypatch):  # noqa: F811
    store, _prof, pilot, *_ = env
    pilot.data_dir, pilot.bot = tmp_path, NS(id=1)
    s, sent = pilot.shop, []
    fail = []

    async def call(method, token=''):
        if fail:
            raise fail.pop()
        if type(method).__name__ == 'GetMe':
            return NS(id=5, full_name='Bobr VPN', username='bobr_vpn_bot')
        p = method.photo
        sent.append((p.type.value if hasattr(p.type, 'value') else p.type, (getattr(p, 'photo', None) or getattr(p, 'animation', None)).path.name.split('-')[1]))
    monkeypatch.setattr(s, 'call', call)

    async def go():
        with pytest.raises(ValueError):
            await s.connect('не токен')
        await s.connect(f' {TOK} ')
        assert s.view()['username'] == 'bobr_vpn_bot' and TOK not in str(s.view()) and TOK in agent.secret_values(store)
        s.upload('winter', JPG)
        s.upload('newyear', mp4())
        s.upload('base', JPG)
        await s.tick(ts(2026, 12, 25))
        assert not sent                                                   # ещё не включили
        s.put(on=True)
        await s.tick(ts(2026, 12, 25))
        await s.tick(ts(2026, 12, 26))
        assert sent == [('animated', 'newyear')]
        await s.tick(ts(2027, 1, 14, 23))
        assert len(sent) == 1
        await s.tick(ts(2027, 1, 15))
        assert sent[-1] == ('static', 'winter')
        fail.append(RuntimeError('Too Many Requests'))
        await s.tick(ts(2027, 3, 1))
        assert 'Too Many' in s.view()['err']
        await s.tick(ts(2027, 3, 1) + 60)
        assert len(sent) == 2                                             # отказал — ждём час
        await s.tick(ts(2027, 3, 1) + 4000)
        assert sent[-1][1] == 'base' and not s.view()['err']              # весенней нет — обычная
        s.remove('base')
        await s.tick(ts(2027, 6, 2))
        assert len(sent) == 3                                             # ничего нет — не трогаем
        s.put(ny_on=False)
        await s.tick(ts(2027, 12, 31))
        assert sent[-1][1] == 'winter'
        s.put(tz=420)
        assert s.today(ts(2027, 5, 31, 18)) == dt.date(2027, 6, 1)        # день — по местному времени
        s.forget()
        assert not store.get('shop_bot_token') and not s.view()['on']
        await s.tick(ts(2027, 12, 31))
        assert len(sent) == 4
    asyncio.run(go())


def test_token_never_in_errors(env, monkeypatch):  # noqa: F811
    store, _p, pilot, *_ = env
    import aiogram

    class Bad(aiogram.Bot):
        async def __call__(self, *a, **k):
            raise RuntimeError(f'нет связи: https://api.telegram.org/bot{TOK}/getMe')
    monkeypatch.setattr(aiogram, 'Bot', Bad)
    with pytest.raises(RuntimeError) as e:
        asyncio.run(pilot.shop.connect(TOK))
    assert TOK not in str(e.value) and not store.get('shop_bot_token')


def test_uploads(env, tmp_path):  # noqa: F811
    s = env[2].shop
    env[2].data_dir = tmp_path
    s.upload('summer', JPG)
    first = s.file('summer')
    s.upload('summer', JPG)
    assert s.file('summer') != first and not first.exists() and sb.NAME.fullmatch(s.file('summer').name)
    for slot, data in (('monday', JPG), ('summer', b'\x89PNG....'), ('summer', JPG + bytes(sb.MAX))):
        with pytest.raises(ValueError):
            s.upload(slot, data)
