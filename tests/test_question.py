"""Вопрос клиента: кого имели в виду, что уходит нейросети, что отвечаем без неё."""
import asyncio

from bot import ai, aihelp, handlers
from bot import question as qs
from tests.test_automation import env  # noqa: F401

U = [{'key': 'k1', 'name': 'vasya_77', 'handle': '@vasya', 'tg': 123456789, 'status': 'ACTIVE'}, {'key': 'k2', 'name': 'vasya_770', 'handle': '', 'tg': 5, 'status': 'ACTIVE'}]
WHY = {'key': 'k1', 'name': 'vasya_77', 'handle': '@vasya', 'tg': 123456789, 'apps': ['Happ/3.1'],
       'reasons': [{'code': 'expired', 'tone': 'bad', 'title': 'Закончился срок', 'text': 'Подписка vasya_77 до 01.12', 'reply': 'Здравствуйте! Срок закончился.'}]}


class C:
    def find(self, prof, q):
        return [u for u in U if q.lower().lstrip('@') in f'{u["name"]} {u["handle"]} {u["tg"]}'.lower()]

    def why(self, prof, key):
        return WHY if key == 'k1' else None


def test_who():
    assert qs.whos('Привет, @vasya пишет: не работает vpn на iphone 15, id 123456789, цена 199.90') == ['vasya', '123456789']
    assert qs.whos('vasya_77 не грузит ютуб') == ['vasya_77']
    assert qs.whos('не работает впн что делать') == [] and qs.whos('смотри https://a.b/x_1 и me@mail_1.ru') == []

    async def go():
        ps = [{'id': 1, 'name': 'Г'}]
        hit, by = await qs.locate(C(), ps, 'vasya_77 не грузит')
        assert [x['key'] for x in hit] == ['k1'] and by == 'vasya_77'        # vasya_770 — другой человек
        assert (await qs.locate(C(), ps, 'не грузит', ['123456789']))[0][0]['key'] == 'k1'
        assert (await qs.locate(C(), ps, 'happ_9 не грузит'))[0] == []
    asyncio.run(go())


def test_draft(env, monkeypatch):  # noqa: F811
    store, prof, *_ = env
    sent = []

    async def ask(store, system, data, mask, wait=90):
        sent.append(str(data))
        if len(sent) > 1:
            raise ai.AIError('упал')
        return {'answer': 'Здравствуйте! Подписка закончилась, продлите её.', 'note': 'Продлить'}, 'DeepSeek'
    monkeypatch.setattr(aihelp, 'ask', ask)
    go = lambda **k: asyncio.run(qs.draft(store, C(), prof, 'k1', 'Это @Vasya, 123456789, не работает', **k))  # noqa: E731
    r = go()
    assert r['answer'] == 'Здравствуйте! Срок закончился.' and not sent       # нейросеть не подключена
    monkeypatch.setattr(ai, 'main', lambda s: 'deepseek')
    r = go()
    assert r['who'] == 'DeepSeek' and r['note'] == 'Продлить'
    assert 'asya' not in sent[0] and '123456789' not in sent[0] and 'не работает' in sent[0]
    assert go()['answer'] == 'Здравствуйте! Срок закончился.'                 # сбой — заготовка
    assert go(use_ai=False)['who'] == '' and len(sent) == 2
    t = qs.message(r, 'Группа <1>')
    assert 'Закончился срок' in t and '<code>Здравствуйте! Подписка' in t and '&lt;1&gt;' in t and 'Вам: Продлить' in t


def test_chat(env, monkeypatch):  # noqa: F811
    store, prof, pilot, *_ = env
    pilot.clients = C()
    out = []

    class M:
        forward_origin = None

        def __init__(self, text):
            self.text = text

        async def answer(self, text, **kw):
            out.append(text)
            return self

        async def delete(self):
            pass

    class S:
        st, data = None, {}

        async def set_state(self, s):
            self.st = s

        async def update_data(self, **kw):
            self.data = {**self.data, **kw}

        async def get_data(self):
            return self.data

        async def clear(self):
            self.st, self.data = None, {}
    s = S()

    async def go():
        await handlers.question_text(M('не работает впн'), s, store, autopilot=pilot)
        assert s.st == handlers.Question.who and 'от кого' in out[-1]
        await handlers.question_who(M('кто-то'), s, store, autopilot=pilot)
        assert 'не нашёл' in out[-1] and s.st
        await handlers.question_who(M('@vasya'), s, store, autopilot=pilot)
        assert 'Закончился срок' in out[-1] and s.st is None
        await handlers.question_text(M('vasya_77 не грузит ютуб'), s, store, autopilot=pilot)
        assert 'Срок закончился' in out[-1] and s.st is None
    asyncio.run(go())
