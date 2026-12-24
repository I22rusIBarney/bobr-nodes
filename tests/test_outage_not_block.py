"""Сервер лежит — это не блокировка: записи, которые панель тоже не видела, отделяются от банов."""
from bot import blockstats as bs
from bot.monitor import Monitor
from bot.store import Store


def test_offline_needs_majority():
    assert Monitor.offline({'off': 2, 'seen': 3})
    assert not Monitor.offline({'off': 1, 'seen': 3}) and not Monitor.offline({'off': 1, 'seen': 2})
    assert not Monitor.offline({})                                   # старое состояние без счётчиков


def test_cause_refined_only_for_open_blocks(tmp_path):
    store = Store(tmp_path / 'b.db')
    store.block_open(1, 'a', start=100, cause='ru_block')
    store.block_open(1, 'b', start=100, cause='server_off')
    store.block_open(1, 'c', start=100, cause='ru_block')
    store.block_close(1, 'c', end=200)
    for x in 'abc':
        store.block_cause(1, x, 'offline')
    got = {b['addr']: b['cause'] for b in store.blocks(0)}
    assert got == {'a': 'offline', 'b': 'server_off', 'c': 'ru_block'}


def test_outages_are_not_episodes():
    rows = [{'addr': c, 'start': 1e6, 'end': 1.1e6, 'cause': c, 'fix': ''} for c in (*bs.OUTAGE, 'ru_block')]
    assert [e['cause'] for e in bs.episodes(rows)] == ['ru_block'] and 'offline' in bs.OUTAGE
