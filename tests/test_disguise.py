"""Нейросеть в подборе маскировки: выбирает только из проверенных, не ответила — выбирает код, свой сайт пишет она."""
import json

import pytest

from bot import ai, decoy, disguise, donor
from bot.store import Store
from tests.test_decoy import FakeRemote
from tests.test_donor import GOOD, OLD, R, c

TEXT = {'name': 'Holm Clocks', 'kind': 'Clock repair', 'city': 'Odense', 'lead': 'We mend clocks.', 'about': ['One.', 'Two <b>x</b>.'],
        'services': [{'title': f'Service {i}', 'text': 'Slow work.'} for i in range(3)], 'posts': [{'title': "Why it's slow?", 'text': 'Oil dries.'}, {'title': 'Springs', 'text': 'They break.'}]}


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / 'db')
    s.set('deepseek_key', 'sk-deep-123456')
    return s


@pytest.fixture
def say(monkeypatch, store):
    """Подменить ответ нейросети; возвращает список запросов."""
    def make(answer):
        seen = []

        async def ask(self, system, turns):
            seen.append((system, turns[0]['text']))
            if isinstance(answer, Exception):
                raise answer
            return answer
        monkeypatch.setattr(ai.Http, 'ask', ask)
        monkeypatch.setattr(donor, 'ADVISER', disguise.picker(store))
        monkeypatch.setattr(decoy, 'WRITER', disguise.writer(store))
        return seen
    return make


SITES = [c(name='big-radio.com', words=3000, links=99, hash='h2', title='Радио дяди Миши', ip='203.0.113.8'), GOOD, c(name='tiles.com', hash='h3', ip='203.0.113.9')]
know = lambda n: OLD  # noqa: E731


def find(log, wide=lambda ip: []):
    return donor.find(R(SITES), '203.0.113.50', log.append, know=know, wide=wide)


def test_ai_rejects_and_orders(say):
    log = []
    seen = say({'sites': [{'id': 'S1', 'ok': False, 'score': 9, 'why': 'намёк на VPN'}, {'id': 'S2', 'ok': True, 'score': 4, 'why': 'мало данных'},
                          {'id': 'S3', 'ok': True, 'score': '8', 'why': 'обычный магазин'}, {'id': 'S9', 'ok': True, 'score': 10, 'why': 'нет такого'}]})
    d = find(log)
    order = [x['domain'] for x in json.loads(seen[0][1])]
    assert order[0] == 'big-radio.com' and d['name'] == order[2] and d['why'] == 'обычный магазин' and [x['name'] for x in d['more']] == [order[1]]
    assert any('против: big-radio.com — намёк на VPN' in x for x in log) and any('выбрал ' + d['name'] in x and '8 из 10' in x for x in log)
    assert '203.0.113' not in seen[0][1]                                              # адрес ноды и соседей нейросети не нужен


def test_all_rejected_goes_wider_then_nothing(say):
    say({'sites': [{'id': f'S{i}', 'ok': False, 'why': 'x'} for i in (1, 2, 3)]})
    asked = []
    assert find([], wide=lambda ip: asked.append(ip) or []) is None and asked


@pytest.mark.parametrize('answer', [ai.AIError('лимит исчерпан'), {'sites': 'мусор'}, {}, RuntimeError('x')])
def test_falls_back_to_code(say, answer):
    say(answer)
    log = []
    d = find(log)
    assert d['name'] == 'big-radio.com' and d['why'] == '' and any('выбираю сам' in x for x in log)


def test_no_key_no_request(say, store):
    seen = say({})
    store.set('deepseek_key', '')
    assert find([])['name'] == 'big-radio.com' and disguise.writer(store)(print) is None and not seen


def test_next_donor_then_own_site(say, monkeypatch):
    say(TEXT)
    monkeypatch.setattr(decoy, 'find_donor', lambda *a, **k: [{'name': 'a.com', 'why': 'раз'}, {'name': 'b.com', 'why': 'два'}])
    log = []
    r = FakeRemote('DECOY_DONOR\nDECOY_FAIL', 'DECOY_OK')
    got = decoy.install(r, 'nl1.example.com', log.append, True, '', '203.0.113.50')
    assert got['donor'] == 'b.com' and got['why'] == 'два' and 'пробую b.com' in log[0]
    log.clear()
    r = FakeRemote('DECOY_FAIL', 'DECOY_FAIL', 'DECOY_OK')
    got = decoy.install(r, 'nl1.example.com', log.append, True, '', '203.0.113.50')
    assert got == {'mode': 'static', 'name': 'Holm Clocks', 'kind': 'Clock repair', 'up': True} and any('написал содержание' in x for x in log)


def test_written_site(say):
    say(TEXT)
    f = decoy.own_site('n1.example.org', print)
    page = f['index.html'].decode()
    assert 'Holm Clocks' in page and 'We mend clocks.' in page and 'Service 2' in page and 'Odense' in page
    assert 'Two x.' in f['about/index.html'].decode() and any(p.startswith('journal/why-its-slow-') for p in f)
    assert not any(x in b''.join(f.values()).decode() for x in decoy.LINES)            # общих фраз заготовки нет
    for bad in ({**TEXT, 'services': []}, {**TEXT, 'lead': 'Best VPN'}, {**TEXT, 'about': ['Mail us a@b.com']}, {}):
        with pytest.raises(ValueError):
            disguise.clean_text(bad)
