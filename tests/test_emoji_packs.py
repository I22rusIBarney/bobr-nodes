"""Наборы эмодзи: независимость, сохранность ID, обрывы загрузки, сверка, выдача картинок."""
import asyncio
import json
import struct
from types import SimpleNamespace as NS

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton as B, InlineKeyboardMarkup as M

from bot import emoji_pack as ep
from bot.store import Store

GO = ep.KITS['go']


class Tg:
    """Telegram с наборами: помнит владельца и отвечает так же, как настоящий, вплоть до обрывов."""
    def __init__(self, sets=None):
        self.sets, self.n, self.fail, self.calls = sets or {}, 0, [], []

    def _st(self, emoji):
        self.n += 1
        return NS(emoji=emoji, custom_emoji_id=str(9000 + self.n), file_id=f'file{self.n}')

    async def get_me(self):
        return NS(username='x_bot')

    async def get_sticker_set(self, name):
        if name not in self.sets:
            raise TelegramBadRequest(method=None, message='Bad Request: STICKERSET_INVALID')
        return self.sets[name]

    async def create_new_sticker_set(self, name, title, stickers, sticker_type, **k):
        assert len(stickers) <= 50 and all(bool(s.keywords) == (sticker_type == 'regular') for s in stickers)
        self.calls.append(('new', name))
        self.sets[name] = NS(title=title, sticker_type=sticker_type, stickers=[self._st(s.emoji_list[0]) for s in stickers])

    async def add_sticker_to_set(self, user_id, name, sticker, **k):
        what = self.fail.pop(0) if self.fail else None
        self.calls.append(('add', sticker.emoji_list[0], user_id))
        if what == 'wait':
            raise TelegramRetryAfter(method=None, message='x', retry_after=1)
        if what != 'lost':
            self.sets[name].stickers.append(self._st(sticker.emoji_list[0]))
        if what in ('lost', 'late'):       # late — рисунок дошёл, а ответ потерялся
            raise TelegramNetworkError(method=None, message='обрыв')

    async def send_message(self, uid, text, **k):
        return NS(entities=[NS(type='custom_emoji')], caption_entities=None, reply_markup=None)


@pytest.fixture
def packs(tmp_path, monkeypatch):
    real = asyncio.sleep
    monkeypatch.setattr(ep.asyncio, 'sleep', lambda *_: real(0))
    ps = ep.packs(Store(tmp_path / 'e.db'))
    tg = Tg()
    for p in ps.values():
        p.bot = tg
    return ps, tg


def old72(tg, name='BobrNetNodes_by_x_bot'):
    tg.sets[name] = NS(title=ep.TITLE, sticker_type='custom_emoji', stickers=[NS(emoji=i['emoji'], custom_emoji_id=str(100 + n)) for n, i in enumerate(ep.ITEMS[:72])])
    return {i['key']: str(100 + n) for n, i in enumerate(ep.ITEMS[:72])}


def test_manifests_and_pictures():
    assert {k: len(v.items) for k, v in ep.KITS.items()} == {'net': 144, 'go': 48, 'budni': 36} and [k for k, v in ep.KITS.items() if v.send] == ['net']
    st = ep.KITS['budni']
    for i in st.items:
        w = st.file(i['file']).read_bytes()
        assert w[8:12] == b'WEBP' and len(w) <= 512 * 1024 and st.file(i['file'], small=True).stat().st_size < 30_000 and st.file(i['file'], True) is None
        assert 1 <= len([i['emoji'], *i['more']]) <= 20 and len(i['words']) <= 20 and len(''.join(i['words'])) <= 64
    assert (st.dir / 'icon.png').stat().st_size <= 128 * 1024
    for kit in [k for k in ep.KITS.values() if not k.stickers]:
        for i in kit.items:
            w, p = kit.file(i['file']).read_bytes(), kit.file(i['file'], True).read_bytes()
            assert w[8:12] == b'WEBP' and p[:4] == b'\x89PNG' and struct.unpack('>II', p[16:24]) == (100, 100) and max(len(w), len(p)) < 512 * 1024
            assert i['cat'] and i['use'] and i['key'].isascii()
        assert set(kit.other) | set(kit.other.values()) <= {i['key'] for i in kit.items} and kit.file('../set.json') is None


def test_old_ids_survive_the_top_up(packs):
    ps, tg = packs
    p, ids = ps['net'], old72(tg)
    p.put(on=False, name='BobrNetNodes_by_x_bot', ids=ids, text=True, buttons=True)        # как сохранила прежняя версия
    assert p.view()['ready'] == 72 and p.view()['some'][0]['name'] == 'В сети'
    tg.fail = [None, 'wait', 'late', 'lost', None]
    asyncio.run(p.upload(1))
    v, c = p.view(), p.cfg()
    assert v['ready'] == 144 and not v['error'] and all(c['ids'][k] == x for k, x in ids.items()) and not c['on']      # выключенный не включился
    assert not any(x[0] == 'new' for x in tg.calls)
    got = [s.emoji for s in tg.sets[c['name']].stickers]
    assert len(got) == len(set(got)) == 144 and len(set(c['ids'].values())) == 144          # обрывы не дали дублей
    n = len(tg.calls)
    asyncio.run(p.upload(1))
    assert len(tg.calls) == n                                                               # второй раз загружать нечего


def test_broken_upload_keeps_what_is_there_and_goes_on(packs):
    ps, tg = packs
    p = ps['net']
    old72(tg)
    tg.fail = [None] * 5 + ['lost'] * ep.NET_TRIES
    asyncio.run(p.upload(1))
    assert p.view()['ready'] == 77 and 'с того же места' in p.view()['error'] and not p.run['running']
    asyncio.run(p.upload(1))
    assert p.view()['ready'] == 144 and not p.view()['error']


def test_packs_do_not_mix(packs):
    ps, tg = packs
    asyncio.run(ps['go'].upload(7))
    go, net = ps['go'], ps['net']
    assert go.view()['ready'] == 48 and go.link() == 'https://t.me/addemoji/BobrGONews_by_x_bot' and go.cfg()['owner'] == 7 and not net.ids()
    asyncio.run(net.upload(7))
    assert not set(go.ids().values()) & set(net.ids().values()) and set(tg.sets) == {'BobrGONews_by_x_bot', 'BobrNetNodes_by_x_bot'}
    t, n = ep.swap_text('🎁 🎄 🦫', net.ids())                                                # рекламные в сообщения о нодах не попадают
    assert n == 1 and '🎁 🎄 ' in t and not any(x in t for x in go.ids().values())
    x = go.export()
    assert len(x['ids']) == 48 and all(isinstance(e['custom_emoji_id'], str) for e in x['emoji']) and json.dumps(x)


def test_sync_only_reads(packs):
    ps, tg = packs
    p, ids = ps['net'], old72(tg)
    with pytest.raises(ValueError, match='ещё не загружен'):
        asyncio.run(ps['go'].sync())
    asyncio.run(p.sync())                                                                    # база потерялась — ID нашлись в Telegram
    assert p.ids() == ids and not tg.calls
    st = tg.sets['BobrNetNodes_by_x_bot'].stickers
    st.insert(0, NS(emoji='🦫', custom_emoji_id='777'))                                       # дубль в наборе прежний ID не вытесняет
    st.append(NS(emoji='🍕', custom_emoji_id='778'))
    asyncio.run(p.sync())
    assert p.ids() == ids


def test_deleted_set_is_not_silently_recreated(packs):
    ps, tg = packs
    p, ids = ps['net'], old72(tg)
    asyncio.run(p.sync())
    tg.sets.clear()
    asyncio.run(p.upload(1))
    assert p.view()['lost'] and p.ids() == ids and not tg.calls and 'удалили' in p.view()['error']
    asyncio.run(p.upload(1, fresh=True))
    assert p.view()['ready'] == 144 and not p.view()['lost']


def test_foreign_set_and_read_errors_do_not_create(packs):
    ps, tg = packs
    tg.sets['BobrGONews_by_x_bot'] = NS(title='Чужой', sticker_type='custom_emoji', stickers=[])
    asyncio.run(ps['go'].upload(1))
    assert 'не набор BobrGO' in ps['go'].view()['error'] and not tg.calls

    async def down(name):
        raise TelegramNetworkError(method=None, message='нет сети')
    tg.get_sticker_set = down
    asyncio.run(ps['net'].upload(1))
    assert ps['net'].view()['error'] and not tg.calls


def test_new_arrow_falls_back_to_the_old_one():
    mk = M(inline_keyboard=[[B(text='🔙 Назад', callback_data='a'), B(text='⬅️ Предыдущий', callback_data='b'), B(text='📂 Группы', callback_data='c'), B(text='🟢 В сети', callback_data='d')]])
    row = ep.swap_buttons(mk, {'back': '1', 'group': '2'})[0].inline_keyboard[0]              # новые 72 ещё не загружены
    assert [(b.text, b.icon_custom_emoji_id) for b in row] == [('Назад', '1'), ('Предыдущий', '1'), ('Группы', '2'), ('🟢 В сети', None)]
    row = ep.swap_buttons(mk, {'back': '1', 'return_back': '3'})[0].inline_keyboard[0]
    assert [b.icon_custom_emoji_id for b in row] == ['3', '1', None, None]
    s = '<code>🟢</code> <a href="https://a.b/🔴">x</a> <pre>⚡</pre>'
    assert ep.swap_text(s, {i['key']: '5' for i in ep.ITEMS}) == (s, 0)


class Shop(Tg):
    """Бот продаж: свой токен, свои наборы."""
    def __init__(self):
        super().__init__()
        self.session, self.sent = NS(close=self._close), []

    async def _close(self):
        pass

    async def get_me(self):
        return NS(username='shop_bot')

    async def set_sticker_set_thumbnail(self, **k):
        raise TelegramBadRequest(method=None, message='обложка не подошла')       # набору это не мешает

    async def send_sticker(self, uid, ident):
        self.sent.append((uid, ident))


def test_client_packs_are_made_by_the_shop_bot(tmp_path, monkeypatch):
    import aiogram
    shop, tg, tok = Shop(), Tg(), ['1:tok', 'shop_bot']
    monkeypatch.setattr(aiogram, 'Bot', lambda t: shop)
    ps = ep.packs(Store(tmp_path / 'e.db'), None, lambda: tok)
    for p in ps.values():
        p.bot = p.tg = tg
    b = ps['budni']
    assert b.view()['by'] == '@shop_bot' and ps['net'].via() == 'self'
    asyncio.run(b.upload(5))
    v = b.view()
    assert v['ready'] == 36 and not v['error'] and b.link() == 'https://t.me/addstickers/BobrGO_Budni_by_shop_bot' and shop.sent[0][0] == 5 and not tg.sets
    assert shop.sets['BobrGO_Budni_by_shop_bot'].sticker_type == 'regular' and b.tg is tg
    tok[0] = ''                                                                # бот продаж отключили
    with pytest.raises(ValueError, match='Подключите'):
        asyncio.run(b.sync())
    go = ps['go']
    asyncio.run(go.upload(5))                                                  # без него набор делает сам BobrNet
    old = go.ids()
    assert go.link().endswith('_by_x_bot') and not go.view()['move']
    tok[0] = '1:tok'
    assert go.via() == 'self' and go.view()['move']                            # уже созданный сам не переезжает
    asyncio.run(go.upload(5))
    assert go.ids() == old and len(shop.sets) == 1
    asyncio.run(go.upload(5, fresh=True))
    assert go.link().endswith('_by_shop_bot') and go.view()['ready'] == 48 and 'BobrGONews_by_x_bot' in tg.sets and not go.view()['move']
