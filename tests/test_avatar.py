"""Живая аватарка: какие ролики годятся и когда бот её меняет."""
import asyncio
import struct
import time

import pytest

from bot import avatar as av
from tests.test_automation import env  # noqa: F401


def mp4(w=640, h=640, sec=3.0):
    box = lambda k, b: struct.pack('>I', len(b) + 8) + k + b  # noqa: E731
    mvhd = box(b'mvhd', struct.pack('>IIIII', 0, 0, 0, 1000, int(sec * 1000)) + bytes(80))
    tkhd = box(b'tkhd', bytes(76) + struct.pack('>II', w << 16, h << 16))
    return box(b'ftyp', b'isomiso2') + box(b'mdat', b'x' * 50) + box(b'moov', mvhd + box(b'trak', tkhd))


def test_video():
    assert av.video(mp4()) == {'w': 640, 'h': 640, 'sec': 3.0}
    for data, why in ((mp4(640, 360), 'квадрат'), (mp4(sec=12), '12 сек'), (mp4(100, 100), 'от 160'), (b'GIF89a....', 'MP4'),
                      (mp4()[:60], 'пересохраните'), (mp4() + bytes(av.MAX), '2 МБ')):
        with pytest.raises(ValueError, match=why):
            av.video(data)


def test_switch(env, tmp_path):  # noqa: F811
    store, prof, pilot, *_ = env
    a, sent = pilot.avatar, []
    pilot.data_dir = tmp_path

    class Bot:
        fail = None

        async def __call__(self, m, request_timeout=None):
            if self.fail:
                raise self.fail
            sent.append((m.photo.animation.path.name, m.photo.main_frame_timestamp))
    pilot.bot = Bot()
    key, t = f'{prof["id"]}:a.x', time.time()
    a.upload('ok', mp4())
    a.upload('alert', mp4())
    a.frame('alert', 1.5)
    with pytest.raises(ValueError):
        a.frame('ok', 9)

    async def tick(sec):
        n = len(sent)
        store_at = a.get().get('at')
        await a.tick(t + sec)
        if len(sent) > n and store_at != t + sec:
            a.put(at=int(t + sec))          # время смены — по часам теста

    async def go():
        await tick(0)
        assert not sent                     # выключено
        a.put(on=True)
        await tick(60)
        await tick(120)
        assert sent == [('avatar-ok.mp4', 0.0)]
        store.set_mon(key, {'status': 'down', 'name': 'a', 'addr': 'a.x'})
        await tick(180)
        assert len(sent) == 1               # не чаще раза в пять минут
        await tick(500)
        assert sent[-1] == ('avatar-alert.mp4', 1.5) and a.view()['why'] == ['a']
        store.set_mon(key, {'status': 'ok', 'name': 'a', 'addr': 'a.x'})
        await tick(900)
        store.set_mon(key, {'status': 'down', 'name': 'a', 'addr': 'a.x'})
        await tick(1300)
        store.set_mon(key, {'status': 'ignored', 'name': 'a', 'addr': 'a.x'})
        await tick(1400)
        await tick(1900)
        assert len(sent) == 2               # снова падала — десять спокойных минут считаются заново
        pilot.bot.fail = RuntimeError('Too Many Requests')
        await tick(2100)
        pilot.bot.fail = None
        assert 'Too Many' in a.view()['err']
        await tick(2200)
        assert len(sent) == 2               # отказал — не долбим
        await tick(2800)
        assert sent[-1][0] == 'avatar-ok.mp4' and a.view()['err'] == '' and a.view()['now'] == 'ok'
        store.set_mon(key, {'status': 'down', 'name': 'a', 'addr': 'a.x'})
        store.save_profile({**prof, 'mon_quiet': True, 'mon_mode': 'watch'})
        assert a.trouble() == ['a']         # как цвет панели: заглушённая нода тоже видна
        store.save_profile({**prof, 'created_by': 555})
        assert a.trouble() == []            # чужая группа на аватарку не влияет
    asyncio.run(go())


def test_background_changes_at_once(env, tmp_path):  # noqa: F811
    from bot.access import Access
    from bot.notify import set_background
    store, prof, pilot, *_ = env
    a, sent = pilot.avatar, []
    pilot.data_dir, pilot.access = tmp_path, Access(store, {1})

    class Bot:
        async def __call__(self, m, request_timeout=None):
            sent.append(m.photo.animation.path.name)
    pilot.bot = Bot()
    for k in av.KINDS:
        a.upload(k, mp4())
    key = f'{prof["id"]}:a.x'
    store.set_mon(key, {'status': 'down', 'name': 'a', 'addr': 'a.x'})
    a.put(on=True, set='alert', at=int(time.time()) - 900, good=0)

    async def go():
        await a.tick()
        assert not sent and a.view()['back'] == 0
        store.set_mon(key, {'status': 'ok'})
        await a.tick()
        assert not sent and a.view()['back'] == 10                     # починилась сама — ждём
        store.set_mon(key, {'status': 'down', 'name': 'a', 'addr': 'a.x'})
        await a.tick()
        set_background(store, 1, prof['id'], True)
        await a.recheck()
        assert sent == ['avatar-ok.mp4']                               # убрали в фон — сразу
    asyncio.run(go())
