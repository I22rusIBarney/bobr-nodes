"""Названия хостов по-английски: словарь и общая настройка."""
import asyncio

from bot import names_en
from bot import upstream as U
from bot.access import Access
from bot.names_en import to_en
from bot.runner import Runner
from bot.store import Store
from tests.test_tenant_guard import ADMIN, init_data


def test_common_words():
    for a, b in (('🇪🇺 LTE | Обход · автовыбор', '🇪🇺 LTE | Bypass · Auto select'), ('Белый список 1', 'Whitelist 1'), ('🇩🇪 Германия II 🔥', '🇩🇪 Germany II 🔥'),
                 ('⚡ Скоростной сервер для игр', '⚡ High speed Server for gaming'), ('🇩🇪 Франкфурт YouTube без рекламы', '🇩🇪 Frankfurt YouTube no ads'),
                 ('Мобильный интернет МТС', 'Mobile data MTS'), ('Vasya в Дзене', 'Vasya in Dzene'), ('🇷🇺 → 🇳🇱 Нидерланды через Россию', '🇷🇺 → 🇳🇱 Netherlands via Russia')):
        assert to_en(a) == b


def test_auto_add_uses_setting():
    items = U.items_of([{'remarks': '🇵🇱 Польша 🔥', 'outbounds': []}])
    for it in items:
        it['stub'] = False
    src = {'prefix': 'S ', 'auto': {'on': True, 'section': '', 'title': ''}}
    assert U.auto_picks(src, items, set(), True)[0][0]['name'] == 'S 🇵🇱 Poland 🔥'
    assert U.auto_picks(src, items, set())[0][0]['name'] == ''                                            # выключено — как у продавца
    assert U.auto_picks({**src, 'auto': {**src['auto'], 'title': 'WL'}}, items, set(), True)[0][0]['name'] == 'WL 1'      # своё название важнее


def test_setting_is_saved_per_person(tmp_path):
    from aiohttp.test_utils import TestClient, TestServer

    from bot.web import build_web
    store = Store(tmp_path / 'bot.db')

    async def go():
        c = TestClient(TestServer(build_web(store, Runner(store, None, tmp_path / 'logs'), '42:TEST', {ADMIN}, access=Access(store, {ADMIN}), data_dir=tmp_path)))
        await c.start_server()
        hd = {'X-Init-Data': init_data(ADMIN)}
        seen = [(await (await c.get('/api/state', headers=hd)).json())['hosts_en']]
        for on in (True, False):
            await c.post('/api/names', json={'en': on}, headers=hd)
            seen.append((await (await c.get('/api/state', headers=hd)).json())['hosts_en'])
            assert (store.get(names_en.key(ADMIN)) == '1') is on
        await c.close()
        return seen
    assert asyncio.run(go()) == [False, True, False]
