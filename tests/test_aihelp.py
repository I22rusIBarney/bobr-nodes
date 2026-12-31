"""Нейросеть в помощь: выбирает только из разрешённого, наружу без секретов, без неё всё работает как раньше."""
import asyncio
import json
import time

import pytest

from bot import ai, aihelp, monitor as M, sublook
from bot.feedback import Feedback
from bot.pcache import CACHE
from bot.runner import job_text
from bot.store import Store
from tests.test_tenant_guard import ADMIN, init_data


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / 'db')
    s.set('deepseek_key', 'sk-deep-123456')
    return s


@pytest.fixture
def say(monkeypatch):
    def make(answer):
        seen = []

        async def ask(self, system, turns):
            seen.append(turns[0]['text'])
            if isinstance(answer, Exception):
                raise answer
            return answer
        monkeypatch.setattr(ai.Http, 'ask', ask)
        return seen
    return make


def group(store, **kw):
    return store.profile(store.save_profile({'name': 'Осн', 'panel_url': f'https://panel{time.time_ns()}.example.org', 'panel_token': 'PANEL-tok-1', 'base_domain': 'example.com', **kw}))


def failed(store, tmp_path, pid):
    jid = store.add_job('b', pid, 7, {'domain': 'nl1.example.com', 'password': 'jobSecret1'})
    store.update_job(jid, status='failed', stage='install', error='apt занят jobSecret1')
    (tmp_path / 'log').write_text('вхожу jobSecret1 на 45.1.2.3\nfrom 91.2.3.4:55 accepted tcp:site.com:443\nE: Could not get lock\n')
    return jid


def test_failed_job(store, say, tmp_path):
    p = group(store)
    jid = failed(store, tmp_path, p['id'])
    was = store.job(jid)['updated_at']
    seen = say({'what': 'Занят <apt>', 'why': 'Идёт обновление', 'retry': 'yes', 'steps': ['Подождать', '', 'Повторить', 'c', 'd']})
    a = asyncio.run(aihelp.explain_job(store, jid, tmp_path / 'log'))
    assert a['retry'] == 'yes' and a['steps'] == ['Подождать', 'Повторить', 'c'] and store.job(jid)['data']['ai'] == a
    assert store.job(jid)['updated_at'] == was                                           # разбор не делает старую ошибку свежей
    assert 'Could not get lock' in seen[0] and not any(x in seen[0] for x in ('jobSecret1', '45.1.2.3', '91.2.3.4', 'site.com', 'example.com'))
    assert 'Занят &lt;apt&gt;' in job_text(store.job(jid)) and 'Можно просто повторить' in job_text(store.job(jid))
    say({})
    with pytest.raises(ai.AIError, match='непонятно'):
        asyncio.run(aihelp.explain_job(store, jid, tmp_path / 'log'))
    store.update_job(jid, status='done')
    with pytest.raises(ai.AIError, match='не упала'):
        asyncio.run(aihelp.explain_job(store, jid, tmp_path / 'log'))


@pytest.mark.parametrize('answer', [{'what': 'Причина', 'why': '', 'retry': 'no', 'steps': []}, None, RuntimeError('x')])
def test_report_is_sent_anyway(store, tmp_path, answer):
    from bot.access import Access
    p = group(store)
    jid = failed(store, tmp_path, p['id'])
    fb = Feedback(store, None, Access(store, {ADMIN}), tmp_path)
    sent, drawn = [], []

    async def tell(uid, text, prof=None):
        sent.append(text)

    async def explain(j):
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def draw(j):
        drawn.append(j)
    fb.tell_admins, fb.explain, fb.rerender = tell, explain, draw

    async def go():
        rid = await fb.job_failed(jid)
        assert not sent                                                                 # задача разбора не ждёт
        await asyncio.gather(*fb._bg)
        await fb.job_failed(jid)                                                        # упала ещё раз — новое сообщение не шлём
        await asyncio.gather(*fb._bg)
        return rid
    rid = asyncio.run(go())
    good = isinstance(answer, dict)
    assert len(sent) == 1 and ('Причина' in sent[0]) == good and bool(drawn) == good and bool(store.report(rid)['data'].get('ai')) == good


def test_auto_cap(store):
    assert sum(aihelp.auto_left(store) for _ in range(50)) == aihelp.AUTO_DAY
    store.set('deepseek_key', '')
    store.set('ai_auto_jobs', '')
    assert not aihelp.auto_left(store)


def test_repair_order(store, say, monkeypatch):
    monkeypatch.setattr(M.svc, 'bot_jobs_by_ip', lambda s, p: {'nl1.example.com': {'server_id': 7}})   # сервер из Bobr Cloud
    p = group(store, mon_mode='auto', mon_steps=['mask', 'reip', 'xhttp', 'replace'])
    store.block_open(p['id'], 'old', time.time() - 9e5, cause='ru_block', how='ip', hoster='H')
    store.block_close(p['id'], 'old', 'xhttp')
    seen = say({'order': ['xhttp', 'mask'], 'why': 'закрыт весь IP'})
    m = M.Monitor(store, None, None, {1})
    m.advise_steps = aihelp.orderer(store)
    said, ran = [], []

    async def tell(prof, text, *a, **k):
        said.append(text)

    async def step(prof, st, s, cfg):
        ran.append(s)
        raise ValueError('дальше')
    m.say, m.run_step = tell, step
    st = {'addr': 'nl1.example.com', 'name': 'nl1', 'uuid': 'u', 'status': 'down', 'tok': 't', 'data': 3, 'fail': 3}
    asyncio.run(m.start_repair(p, st))
    assert ran == ['xhttp', 'mask'] and st['status'] == 'confirm' and st['step'] == 'reip'   # платное — после бесплатного и ждёт согласия
    assert 'закрыт весь IP' in said[0] and json.loads(seen[0])['helped']['all'] == {'xhttp': 1}
    for bad in ({'order': ['replace', 'xhttp', 'mask']}, {'order': ['mask']}, {'order': 'xhttp'}, ai.AIError('нет')):
        say(bad)
        ran.clear()
        m.advise_steps = aihelp.orderer(store)
        asyncio.run(m.start_repair(p, {**st, 'steps_done': [], 'status': 'down'}))
        assert ran == ['mask'], bad                                                      # порядок администратора: дальше у него платный шаг
    off = {**p, 'mon_ai': False}
    seen = say({'order': ['xhttp', 'mask']})
    asyncio.run(m.start_repair(off, {**st, 'steps_done': [], 'status': 'down'}))
    assert not seen


CAT = {'locations': [{'code': 'de', 'name': 'Германия', 'flag': 'DE', 'offers': [{'idx': 1, 'cpu': 1, 'ram': 1, 'disk': 10, 'price_kop': 28000}]},
                     {'code': 'fi', 'name': 'Финляндия', 'flag': 'FI', 'offers': [{'idx': 1, 'cpu': 1, 'ram': 2, 'disk': 20, 'price_kop': 35000}]}, {'code': 'xx', 'name': 'Нет', 'offers': []}]}


def test_where_only_from_catalog(store, say):
    p = group(store)
    CACHE.put(p, 'nodes', [{'uuid': 'u', 'name': 'de1', 'address': '45.1.1.1', 'countryCode': 'DE', 'isConnected': True, 'usersOnline': 30}])
    seen = say({'best': {'offer': 'fi-1', 'why': 'реже блокируют'}, 'spare': {'offer': 'fi-1', 'why': 'x'}})
    r = asyncio.run(aihelp.where(store, p, CAT))
    assert (r['best']['loc'], r['best']['idx'], r['best']['price_kop']) == ('fi', 1, 35000) and r['spare'] is None
    d = json.loads(seen[0])['locations']
    assert [x['location'] for x in d] == ['Германия', 'Финляндия'] and (d[0]['nodes'], d[0]['online']) == (1, 30)
    say({'best': {'offer': 'us-9', 'why': 'x'}})
    with pytest.raises(ai.AIError):
        asyncio.run(aihelp.where(store, p, CAT))


def test_summary_compares_with_yesterday(store, say, monkeypatch):
    day = ['2026-12-24']
    monkeypatch.setattr(ai, 'today', lambda now=None: day[0])
    seen = say({'lines': ['Продлите <de1>', 'b', 'c', 'd']})
    top = asyncio.run(aihelp.summary_top(store, 1, '<b>вчера</b> 5 нод', []))
    assert top.count('•') == 3 and '&lt;de1&gt;' in top and json.loads(seen[0])['вчера'] is None
    asyncio.run(aihelp.summary_top(store, 1, 'днём', []))
    day[0] = '2026-12-25'
    asyncio.run(aihelp.summary_top(store, 1, 'сегодня 4 ноды', []))
    asyncio.run(aihelp.summary_top(store, 1, 'сегодня ещё раз', []))
    assert [json.loads(x)['вчера'] for x in seen[2:]] == ['вчера 5 нод'] * 2
    say(ai.AIError('лимит'))
    assert asyncio.run(aihelp.summary_top(store, 1, 'x', [])) == ''


def test_subscription_cause(store, say, monkeypatch):
    p = group(store, mon_sub='https://sub/x')
    host = lambda **k: {'uuid': 'h1', 'remark': 'NL', 'address': 'nl1.example.com', 'port': 443, 'isDisabled': False, **k}  # noqa: E731
    CACHE.put(p, 'nodes', [])
    CACHE.put(p, 'hosts', [host(), host(uuid='h2', remark='DE')])
    sent, now = [], time.time()

    class N:
        async def emit(self, t, text, *a, **k):
            sent.append(text)
    good = {'kind': 'json', 'n': 4, 'names': ['a', 'b', 'c', 'd'], 'bad': []}
    ans = {'cur': good}
    monkeypatch.setattr(sublook, 'fetch', lambda *a: dict(ans['cur']))
    lk = sublook.Looker(store, N())
    seen = say({'cause': 'Выключен хост NL', 'fix': ['Включить'], 'sure': True})
    asyncio.run(lk.tick(p, now))
    CACHE.put(p, 'hosts', [host(isDisabled=True, port=8443)])
    ans['cur'] = {**good, 'n': 1, 'names': ['a']}
    asyncio.run(lk.tick(p, now + 4000))
    asyncio.run(lk.tick(p, now + 8000))
    assert len(sent) == 1 and 'Выключен хост NL' in sent[0] and len(seen) == 1
    ch = json.loads(seen[0])['changes']
    assert 'хост «DE» — удалён(а)' in ch and 'хост «NL»: выключен было нет, стало да' in ch and 'хост «NL»: порт было 443, стало 8443' in ch


CFG = {'log': {'loglevel': 'debug'}, 'inbounds': [{'tag': 'IN', 'port': 443, 'protocol': 'vless', 'settings': {'clients': [{'id': 'uuid-1', 'email': 'vasya'}], 'decryption': 'mlkem.SECRETDEC'},
       'streamSettings': {'security': 'reality', 'realitySettings': {'dest': 'www.microsoft.com:443', 'privateKey': 'PRIVKEY', 'shortIds': ['ab12cd'], 'serverNames': ['www.microsoft.com']},
                          'xhttpSettings': {'path': '/hidden'}}}], 'outbounds': [{'protocol': 'socks', 'settings': {'servers': [{'address': '1.2.3.4', 'users': [{'user': 'u', 'pass': 'PASSW'}]}]}}]}


def test_config_check_hides_secrets(store, say):
    p, cp = group(store), {'uuid': 'c1', 'name': 'Основной', 'config': CFG, 'nodes': [1]}
    seen = say({'summary': 'Есть риск', 'items': [{'level': 'warn', 'title': 'Бренд', 'why': 'x', 'where': 'IN'}, {'level': 'ужас', 'title': 'Журнал'}, {'level': 'bad', 'title': 'Дыра'}, 'мусор']})
    r = asyncio.run(aihelp.check_config(store, p, cp))
    assert [x['level'] for x in r['items']] == ['bad', 'warn', 'info']
    for bad in ('uuid-1', 'vasya', 'SECRETDEC', 'PRIVKEY', 'ab12cd', 'PASSW', 'hidden', '1.2.3.4'):
        assert bad not in seen[0], bad
    assert 'microsoft' in seen[0] and 'debug' in seen[0]
    v = aihelp.config_view(store, p, [cp])[0]
    assert v['nodes'] == 1 and not v['res']['old'] and aihelp.config_view(store, p, [{**cp, 'config': {}}])[0]['res']['old']


def test_only_admin(store, tmp_path):
    from aiohttp.test_utils import TestClient, TestServer
    from bot.access import Access
    from bot.runner import Runner
    from bot.web import build_web
    access = Access(store, {ADMIN})
    assert access.redeem(access.create_invite(ADMIN, uses=1)['token'], {'id': 999, 'first_name': 'В'})[0]

    async def go():
        c = TestClient(TestServer(build_web(store, Runner(store, None, tmp_path / 'logs'), '42:TEST', {ADMIN}, access=access)))
        await c.start_server()
        try:
            return [(await c.request(m, u, json={}, headers={'X-Init-Data': init_data(999)})).status for m, u in
                    (('POST', '/api/jobs/1/explain'), ('POST', '/api/profiles/1/where'), ('GET', '/api/profiles/1/config-check'), ('POST', '/api/profiles/1/config-check'))]
        finally:
            await c.close()
    assert asyncio.run(go()) == [403] * 4


def test_lint_config_finds_lost_tags():
    c = {'inbounds': [{'tag': 'Vision-TLSDEE'}, {'tag': 'XHTTP'}], 'outbounds': [{'tag': 'DIRECT'}, {'tag': 'BLOCK'}],
         'routing': {'balancers': [{'tag': 'AUTO', 'selector': ['x']}], 'rules': [
             {'inboundTag': ['Vision-TLS'], 'network': 'udp', 'port': '443', 'outboundTag': 'BLOCK'}, {'inboundTag': ['XHTTP', 'НЕТ'], 'outboundTag': 'DIRECT'},
             {'inboundTag': ['api'], 'outboundTag': 'api'}, {'domain': ['geosite:x'], 'outboundTag': 'WARP'}, {'balancerTag': 'AUTO'}, {'snippet': 'мой'}, {'inboundTag': 'XHTTP', 'outboundTag': 'direct'}]}}
    got = aihelp.lint_config(c)
    assert [(x['level'], x['now'], x['want']) for x in got] == [('warn', 'Vision-TLS', 'Vision-TLSDEE'), ('warn', 'НЕТ', ''), ('bad', 'WARP', ''), ('bad', 'direct', 'DIRECT')]
    assert got[0]['title'] == 'Правило не срабатывает' and 'UDP' in got[0]['where'] and '443' in got[0]['where'] and 'не для всех' in got[1]['title'] and got[2]['fix']
    assert aihelp.lint_config({**c, 'inbounds': [{'snippet': 'x'}], 'outbounds': [{'snippet': 'y'}]}) == []
    for bad in (None, {}, {'routing': []}, {'routing': {'rules': 'x'}}, {'inbounds': None, 'routing': {'rules': [None, {}]}}):
        assert aihelp.lint_config(bad) == []


def test_config_check_now_want_only_from_config(store, say):
    p, cp = group(store), {'uuid': 'c1', 'name': 'Основной', 'config': CFG, 'nodes': [1]}
    say({'summary': '', 'items': [{'level': 'bad', 'title': 'a', 'now': 'debug', 'want': 'warning'}, {'level': 'warn', 'title': 'b', 'now': 'придумал', 'want': 'x'}, {'level': 'info', 'title': 'c', 'now': '[секрет]', 'want': 'y'}]})
    r = asyncio.run(aihelp.check_config(store, p, cp))
    assert r['items'][0]['now'] == 'debug' and r['items'][0]['want'] == 'warning' and 'now' not in r['items'][1] and 'now' not in r['items'][2]
