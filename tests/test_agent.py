"""Помощник и общий клиент нейросетей: инструменты, расход и лимит, что не уходит наружу, доступ."""
import asyncio
import json
import time

import httpx
import pytest

from bot import agent as ag, ai
from bot.access import Access
from bot.runner import Runner
from bot.store import Store
from tests.test_tenant_guard import ADMIN, init_data

NODES = [{'uuid': 'u1', 'name': 'nl1', 'address': 'nl1.example.com', 'domain': 'nl1.example.com', 'connected': True, 'disabled': False, 'country': 'NL', 'online': 12, 'version': '3.4.6', 'load': {}},
         {'uuid': 'u2', 'name': 'de1', 'address': '45.10.20.30', 'domain': '', 'connected': False, 'disabled': False, 'country': 'DE', 'online': 0, 'version': '3.4.6', 'load': {}}]


class Src:
    ssh_node = {}

    @staticmethod
    async def nodes(p):
        return {'nodes': NODES}

    @staticmethod
    async def diagnose(p, uuid):
        return {'facts': {'panel': False, 'tcp': False, 'ssh': False, 'port': 443, 'ip': '45.10.20.30', 'dns': [], 'russia': {'c': ['bad']}},
                'verdict': {'title': 'Сервер не отвечает', 'text': '45.10.20.30 молчит', 'fixes': []}}

    @staticmethod
    async def rent(p):
        raise ValueError('нет связи')

    @staticmethod
    def load(pid, uuid):
        return {}

    @staticmethod
    async def ssh(p, n):
        return Src.ssh_node


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / 'db.sqlite')
    s.save_profile({'name': 'Основная', 'panel_url': 'https://panel.example.org', 'panel_token': 'PANEL-token-1', 'base_domain': 'example.com', 'mon_sub': 'https://sub/x'})
    s.set('deepseek_key', 'sk-deep-123456')
    return s


def serve(monkeypatch, fn):
    """Поддельный провайдер: fn(тело, запрос) → (код, ответ)."""
    seen = []

    def handler(r):
        b = json.loads(r.content or b'{}')
        seen.append((r, b))
        code, j = fn(b, len(seen))
        return httpx.Response(code, json=j)
    monkeypatch.setattr(ai.Http, '_client', lambda self, timeout=1: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return seen


def oa(text='', calls=(), **u):
    return 200, {'choices': [{'finish_reason': 'tool_calls' if calls else 'stop', 'message': {
        'role': 'assistant', 'content': text, 'reasoning_content': 'думаю',
        **({'tool_calls': [{'id': f'c{i}', 'type': 'function', 'function': {'name': n, 'arguments': json.dumps(a)}} for i, (n, a) in enumerate(calls)]} if calls else {})}}],
        'usage': {'prompt_tokens': 1000, 'prompt_cache_hit_tokens': 400, 'completion_tokens': 100, **u}}


async def wait(a, uid):
    for _ in range(300):
        if uid not in a.runs:
            return a.history(uid)
        await asyncio.sleep(.01)
    raise AssertionError('не ответил')


def test_chat_with_tools_and_second_opinion(store, monkeypatch):
    monkeypatch.setattr(ai, 'peak', lambda now=None: False)
    store.set('claude_key', 'sk-ant-123456')

    def fn(b, n):
        if 'system' in b:  # Claude
            if b['messages'][-1]['role'] == 'user' and isinstance(b['messages'][-1]['content'], str):
                return 200, {'content': [{'type': 'thinking', 'thinking': 'x', 'signature': 's'}, {'type': 'tool_use', 'id': 't1', 'name': 'overview', 'input': {}}],
                             'stop_reason': 'tool_use', 'usage': {'input_tokens': 100, 'output_tokens': 10}}
            return 200, {'content': [{'type': 'text', 'text': 'Мнение Claude'}], 'stop_reason': 'end_turn', 'usage': {'input_tokens': 100, 'output_tokens': 10}}
        return oa('', [('overview', {}), ('node', {'name': 'de1'})]) if n == 1 else oa('Лежит сервер **[de1]**, IP [IP de1].')
    seen = serve(monkeypatch, fn)
    a = ag.Agent(store, Src)

    async def go():
        a.ask(1, store.profiles(), 'Что с 45.10.20.30? пароль: qwerty99')
        with pytest.raises(ValueError, match='прошлый вопрос'):
            a.ask(1, store.profiles(), 'ещё')
        h = await wait(a, 1)
        a.ask(1, store.profiles(), second=True)
        return h, await wait(a, 1)
    h, h2 = asyncio.run(go())
    assert [m['role'] for m in h] == ['user', 'model'] and h[1]['text'] == 'Лежит сервер **de1**, IP IP de1.'
    assert h[1]['steps'] == ['Смотрю общее состояние', 'Проверяю ноду: de1'] and h[1]['name'] == 'DeepSeek'
    assert h[1]['usd'] == pytest.approx(2 * (600 * .15 + 400 * .003 + 100 * .6) / 1e6, abs=1e-6)
    sent = json.dumps([b for _, b in seen], ensure_ascii=False)
    assert '45.10.20.30' not in sent and 'qwerty99' not in sent and 'example.com' not in sent and '[IP de1]' in sent
    second = seen[1][1]['messages']
    assert second[2]['reasoning_content'] == 'думаю' and [m['role'] for m in second[3:]] == ['tool', 'tool']  # иначе DeepSeek ответит 400
    # второе мнение: Claude, без ответа первой нейросети; размышления вернулись как были
    assert h2[-1]['text'] == 'Мнение Claude' and h2[-1]['second'] and h2[-1]['model'] == 'claude-sonnet-5-6'
    cl = [b for _, b in seen if 'system' in b]
    assert 'Лежит сервер' not in json.dumps(cl, ensure_ascii=False) and cl[1]['messages'][1]['content'][0]['signature'] == 's'
    assert cl[1]['messages'][2]['content'][0]['tool_use_id'] == 't1'
    assert ai.state(store)['today'] == pytest.approx(h[1]['usd'] + h2[-1]['usd'], abs=2e-6)


def test_limit_and_errors(store, monkeypatch):
    seen = serve(monkeypatch, lambda b, n: (402, {'error': {'message': 'Insufficient Balance'}}))
    a = ag.Agent(store, Src)

    async def go():
        a.ask(1, store.profiles(), 'привет')
        return await wait(a, 1)
    h = asyncio.run(go())
    assert h[-1]['error'] and 'пополните' in h[-1]['text'] and len(seen) == 1
    store.set('ai_limit', '0.5')
    ai.add_spent(store, .6)

    async def over():
        a.ask(2, store.profiles(), 'привет')
    with pytest.raises(ai.AIError, match='лимит'):
        asyncio.run(over())
    assert not a.history(2) and not a.runs and len(seen) == 1                       # сверх лимита запрос не ушёл
    with pytest.raises(ai.AIError, match='лимит'):
        asyncio.run(ai.client(store).ask('JSON', [{'role': 'user', 'text': 'x'}]))   # лимит общий и на разборы
    store.set('deepseek_key', '')
    with pytest.raises(ai.AIError, match='не подключена'):
        ai.client(store)


def test_steps_are_bounded(store, monkeypatch):
    seen = serve(monkeypatch, lambda b, n: oa('', [('overview', {})]) if b['tool_choice'] == 'auto' else oa('Итог'))
    a = ag.Agent(store, Src)

    async def go():
        a.ask(1, store.profiles(), 'крути')
        return await wait(a, 1)
    assert asyncio.run(go())[-1]['text'] == 'Итог' and len(seen) == ai.STEPS


def test_json_answer_and_model_choice(store, monkeypatch):
    models = {'data': [{'id': 'kimi-k3.1-pro'}]}
    seen = serve(monkeypatch, lambda b, n: (200, models) if not b else oa('не json') if n == 2 else oa('```json\n{"ok": 1}\n```'))
    store.set('kimi_key', 'sk-kimi-1234')
    g = ai.client(store, 'kimi')
    assert asyncio.run(g.ask('JSON', [{'role': 'user', 'text': 'x'}, {'role': 'model', 'text': 'y'}, {'role': 'user', 'text': 'z'}])) == {'ok': 1}
    assert g.model == 'kimi-k3.1-pro' and [m['role'] for m in seen[-1][1]['messages']] == ['system', 'user', 'assistant', 'user']
    models['data'].append({'id': 'kimi-k3.2-flash'})                                  # открыли дешёвую — подхватится сама
    store.set('ai_models:kimi', '')
    assert asyncio.run(ai.client(store, 'kimi').ensure_model()) == 'kimi-k3.2-flash'


def test_model_list(store, monkeypatch):
    data = [{'id': x} for x in ('deepseek-v4-pro', 'deepseek-flash', 'deepseek-embed', 'Bad Id')]
    code = [200]
    serve(monkeypatch, lambda b, n: (code[0], {'data': data, 'error': {'message': 'x'}}))
    d = asyncio.run(ai.choices(store, 'deepseek'))
    assert d['live'] and d['auto'] == 'deepseek-flash'
    assert {m['id']: m['price'] for m in d['models']} == {'deepseek-v4-pro': '0.66 / 1.98 $', 'deepseek-flash': '0.15 / 0.6 $'}
    code[0] = 404                                                                     # список не отдают — известные боту модели
    d = asyncio.run(ai.choices(store, 'deepseek'))
    assert not d['live'] and 'deepseek-flash' in [m['id'] for m in d['models']]
    code[0] = 401
    with pytest.raises(ai.AIError, match='не принял ключ'):
        asyncio.run(ai.choices(store, 'deepseek'))

    async def gem(self):
        return ['gemini-3.8-flash', 'gemini-3.1-pro', 'gemini-embedding-001', 'gemini-3-pro-image', 'gemini-4-argon']
    monkeypatch.setattr(ai.sc.Gemini, 'models', gem)
    store.set('gemini_key', 'gem-key-123')
    d = asyncio.run(ai.choices(store, 'gemini'))
    assert d['auto'] == 'gemini-3.1-pro' and [m['id'] for m in d['models']] == ['gemini-3.8-flash', 'gemini-4-argon', 'gemini-3.1-pro']
    assert ai.price_of('gemini', 'gemini-3.8-flash', ai.GEMINI_HALF - 9) == '0.75 / 3.75 $' and ai.price_of('gemini', 'gemini-3.8-flash', ai.GEMINI_HALF) == '1.5 / 7.5 $'


def test_cost():
    u = {'fresh': 1_000_000, 'cached': 0, 'out': 0}
    night, noon = 1_798_146_000 - 1_798_146_000 % 86400 + 12 * 3600, None
    assert ai.cost('deepseek', 'deepseek-flash', u, night) == pytest.approx(.15)
    noon = next(t for t in range(night, night + 7 * 86400, 3600) if ai.peak(t))
    assert ai.cost('deepseek', 'deepseek-flash', u, noon) == pytest.approx(.3)
    assert ai.cost('claude', 'claude-haiku-5-5', u) == pytest.approx(.5) and ai.cost('claude', 'claude-haiku-5-5', {**u, 'fresh': 1000}) == pytest.approx(1e-4)
    assert ai.cost('gemini', 'gemini-x', u) == 4 and not ai.known_price('gemini', 'gemini-x')


def test_mask(store):
    store.set('node_ssh:1:u1', json.dumps({'user': 'root', 'password': 'Passw0rd!x', 'key': 'bot'}))
    store.save_checker({'name': 'Москва', 'ip': '77.1.2.3', 'password': 'checkerpw'})
    t = ag.Tools(store, Src, store.profiles(), 1)
    asyncio.run(t.prepare())
    m = t.mask
    s = m.text('root Passw0rd!x checkerpw PANEL-token-1 на 45.10.20.30:22 и 8.8.4.4. Клиент user@mail.ru @vasya_pupkin 2001:db8::1 '
               'vless://abc@1.2.3.4:443 https://panel.example.org/api?token=zz api_key=abcdef123 '
               '123e4567-e89b-12d3-a456-426614174000 eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9abc nl1.example.com x.example.com 45.1.2.0/24 12:30:45 config.json')
    for bad in ('Passw0rd', 'checkerpw', 'PANEL-token', '45.10.20.30', '8.8.4.4', 'mail.ru', 'vasya', '2001:db8', 'vless://', 'token=zz', 'abcdef123', '426614174000', 'eyJ', 'example'):
        assert bad not in s, (bad, s)
    for good in ('[IP de1]:22', '8.8.x.x.', '[nl1]', '[домен группы]', 'https://[панель]', '45.1.2.0/24', '12:30:45', 'config.json'):
        assert good in s, (good, s)
    assert m.text('dial youtube.com failed', strict=True) == 'dial [сайт] failed'
    assert m.back('Нода [nl1]') == 'Нода nl1'


def test_server_log_is_read_only_and_without_clients(store, monkeypatch):
    ran = []

    def run(self, cmd, timeout=0):
        ran.append(cmd)
        return 0, ('== журнал ноды\n2026/12/24 from 91.2.3.4:5555 accepted tcp:site.com:443 email: 42\n'
                   'started\nfailed to dial secret-site.com: 91.2.3.4 timeout\n')
    monkeypatch.setattr(ag.engine.Remote, 'run', run)
    t = ag.Tools(store, Src, store.profiles(), 1)

    async def go():
        await t.prepare()
        no = await t.run('server_log', {'name': 'nl1'})
        Src.ssh_node = {'ip': '45.10.20.31'}
        try:
            return no, await t.run('server_log', {'name': 'nl1; reboot'}), await t.run('server_log', {'name': 'nl1', 'cmd': 'reboot'}), await t.run('delete', {})
        finally:
            Src.ssh_node = {}
    no, wrong, text, unknown = asyncio.run(go())
    assert 'нет доступа' in no and 'нет такой ноды' in wrong and unknown == 'Нет такого инструмента.'
    assert ran == [ag.SERVER_CMD]                                                     # команда всегда одна, модель её не меняет
    assert 'started' in text and 'accepted' not in text and 'site.com' not in text and '91.2.3.4' not in text


def test_every_tool_answers(store, monkeypatch, tmp_path):
    pid = store.profiles()[0]['id']
    now = time.time()
    store.block_open(pid, 'nl1.example.com', now - 5 * 3600, name='nl1', cause='ru_block', usual=40, online=3)
    store.block_open(pid, '45.10.20.30', now - 3600, name='de1', cause='offline')
    jid = store.add_job('b', pid, 1, {'domain': 'nl1.example.com', 'password': 'jobSecret1'})
    store.update_job(jid, status='failed', error='SSH: Permission denied')
    store.add_event('node.down', pid, '<b>nl1</b> пропала', [1])
    store.add_event('security.guard', pid, 'Петя раздаёт подписку', [1])
    (tmp_path / f'{jid}.log').write_text('пароль jobSecret1\nупало')
    monkeypatch.setattr(Src, 'log_path', staticmethod(lambda j: tmp_path / f'{j}.log'), raising=False)
    t = ag.Tools(store, Src, store.profiles(), 1)
    args = {'node': {'name': 'de1'}, 'server_log': {'name': 'de1'}, 'task_log': {'id': jid}}

    async def go():
        await t.prepare()
        return {x['name']: await t.run(x['name'], args.get(x['name'], {})) for x in ag.tools()}
    out = asyncio.run(go())
    assert not [k for k, v in out.items() if v.startswith('Ошибка:')], out
    assert '3 вместо обычных 40' in out['incidents'] and '"группа":"Основная"' in out['incidents']
    assert '"блокировок всего":1' in out['incidents'] and '"сбоев серверов всего":1' in out['incidents']
    assert 'упало' in out['task_log'] and 'jobSecret1' not in str(out)
    assert 'пропала' in out['events'] and 'Петя' not in out['events']
    assert 'Permission denied' in out['tasks'] and 'нет связи' in out['rent'] and 'Сервер не отвечает' in out['node']


def test_web_admin_only(store, tmp_path, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer
    from bot.web import build_web
    serve(monkeypatch, lambda b, n: oa('{"ok": true}'))
    access = Access(store, {ADMIN})
    inv = access.create_invite(ADMIN, uses=1)
    assert access.redeem(inv['token'], {'id': 999, 'first_name': 'Вася'})[0]

    async def go():
        c = TestClient(TestServer(build_web(store, Runner(store, None, tmp_path / 'logs'), '42:TEST', {ADMIN}, access=access)))
        await c.start_server()
        try:
            async def call(m, path, uid=ADMIN, body=None):
                r = await c.request(m, path, json=body, headers={'X-Init-Data': init_data(uid)})
                t = await r.text()
                assert 'sk-deep' not in t
                return r.status, json.loads(t)
            for m, path in (('GET', '/api/agent'), ('POST', '/api/agent'), ('POST', '/api/agent/stop'), ('DELETE', '/api/agent'), ('POST', '/api/check/ai/deepseek'), ('GET', '/api/ai/deepseek/models')):
                assert (await call(m, path, 999, {}))[0] == 403
            assert (await call('POST', '/api/agent', body={'text': ' '}))[0] == 400
            s, d = await call('POST', '/api/check/ai/deepseek')
            assert d == {'ok': True, 'message': 'Ключ работает. Модель: deepseek-flash'}
            s, d = await call('POST', '/api/agent', body={'text': 'Как дела?', 'tz': 420})
            assert s == 200 and d['run'] and d['messages'][0]['text'] == 'Как дела?'
            for _ in range(200):
                s, d = await call('GET', '/api/agent')
                if not d['run']:
                    break
                await asyncio.sleep(.02)
            assert d['messages'][-1]['role'] == 'model' and d['ai']['main'] == 'deepseek' and d['ai']['today'] > 0
            assert (await call('DELETE', '/api/agent'))[1]['messages'] == []
            assert (await call('POST', '/api/settings', body={'values': {'ai_limit': 'много'}}))[0] == 400
            s, d = await call('POST', '/api/settings', body={'values': {'ai_limit': '2,5', 'deepseek_key': '-', 'ai_provider': ''}})
            assert s == 200 and store.get('ai_limit') == '2.5' and not store.get('deepseek_key') and d['settings']['deepseek_key']['value'] == ''
        finally:
            await c.close()
    asyncio.run(go())
