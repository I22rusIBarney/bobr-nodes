"""Адреса «Решений», «Минимума участия», SSH и ответа клиенту: доступ и сохранение."""
import asyncio
import json

from aiohttp.test_utils import TestClient, TestServer

from bot.access import Access
from bot.autopilot import Autopilot
from bot.monitor import Monitor
from bot.pcache import CACHE
from bot.runner import Runner
from bot.store import Store
from bot.web import build_web
from tests.test_clients_api import ADMIN, MEMBER, TOKEN, head


def test_endpoints(tmp_path, monkeypatch):
    store = Store(tmp_path / 'bot.db')
    store.save_user({'tg_id': MEMBER, 'username': 'vasya'})
    runner, access = Runner(store, None, tmp_path / 'logs'), Access(store, {ADMIN})
    mon = Monitor(store, runner, None, {ADMIN}, access=access)
    ap = Autopilot(store, runner, None, access)
    ap.decisions.monitor = mon
    pid = store.save_profile({'name': 'M', 'panel_url': 'https://p', 'panel_token': 't'})
    prof = store.profile(pid)
    CACHE.put(prof, 'nodes', [{'uuid': 'n1', 'name': 'de1', 'address': '10.0.0.1', 'isConnected': True}])
    store.set_mon(f'{pid}:a.x', {'tok': 'aaaaaaaa', 'status': 'gave_up', 'name': 'a', 'addr': 'a.x', 'uuid': 'a', 'since': 5})
    ran = []

    async def safe(p, what='keep', only='', force=False):
        ran.append((what, only, (p.get('auto') or {}).get('ssh_ips')))
    monkeypatch.setattr(ap.sshlock, 'safe', safe)
    monkeypatch.setattr(ap.clients, 'why', lambda p, k: {'apps': [], 'reasons': [{'title': 't', 'text': 'x', 'tone': 'ok', 'reply': 'Ответ'}]} if k == 'u1' else None)

    async def go():
        app = build_web(store, runner, TOKEN, {ADMIN}, 'https://b.example.com', 'bot', data_dir=tmp_path, monitor=mon, access=access, autopilot=ap)
        async with TestClient(TestServer(app)) as c:
            a, m = head(ADMIN), head(MEMBER)

            async def call(meth, path, h=a, **kw):
                r = await c.request(meth, '/api/' + path, headers=h, **({'json': kw} if meth == 'POST' else {}))
                return r.status, json.loads(await r.text())
            st, d = await call('GET', 'decisions')
            assert st == 200 and [x['key'] for x in d['items']] == ['mon:aaaaaaaa']
            assert (await call('GET', 'decisions', m))[1]['items'] == []
            await call('POST', f'profiles/{pid}/background', on=True)          # группа «в фоне» — её вопросов не видно
            assert (await call('GET', 'decisions'))[1]['items'] == []
            await call('POST', f'profiles/{pid}/background', on=False)
            for st_ in ('failed', 'done'):                                     # упало, потом получилось
                j = store.add_job('b', pid, 0, {'kind': 'upgrade', 'node_uuid': 'n1', 'domain': 'de1.x'})
                store.update_job(j, status=st_, error='SSH' if st_ == 'failed' else '')
            assert {x['status']: x.get('over') for x in (await call('GET', 'jobs'))[1]['jobs']} == {'failed': 'done', 'done': None}
            assert (await call('POST', 'decisions', m, key='mon:aaaaaaaa', yes=False))[0] == 400
            st, d = await call('POST', 'decisions', key='mon:aaaaaaaa', yes=False)
            assert st == 200 and d['ok'] and d['items'] == []
            for path in ('calm', 'ssh', 'clients/u1/answer'):
                assert (await call('POST', f'profiles/{pid}/{path}', m, on=True, what='hour', question='x'))[0] in (403, 404)
            st, d = await call('POST', f'profiles/{pid}/calm', on=True)
            assert st == 200 and d['on'] and store.profile(pid)['mon_mode'] == 'auto'
            assert (await call('GET', 'notify/prefs'))[1]['calm'] and (await call('GET', 'summary'))[1]['on']
            st, d = await call('GET', f'profiles/{pid}/auto')
            assert d['calm']['on'] and d['ssh'] == {'rows': [], 'busy': False} and not d['ssh_lock']
            st, d = await call('POST', f'profiles/{pid}/calm', on=False)
            assert not d['on'] and not (await call('GET', 'notify/prefs'))[1]['calm']
            assert (await call('POST', f'profiles/{pid}/auto', ssh_ips='мусор'))[0] == 400
            st, d = await call('POST', f'profiles/{pid}/auto', ssh_lock=True, ssh_ips='1.2.3.4')
            await call('POST', f'profiles/{pid}/ssh', what='hour', uuid='n1')
            await call('POST', f'profiles/{pid}/auto', ssh_lock=False)
            assert d['ssh_lock'] and ran == [('keep', '', ['1.2.3.4']), ('hour', 'n1', ['1.2.3.4']), ('open', '', ['1.2.3.4'])]
            assert (await call('POST', f'profiles/{pid}/clients/u1/answer', question='не работает'))[1]['answer'] == 'Ответ'
            assert (await call('POST', f'profiles/{pid}/clients/u2/answer', question='не работает'))[0] == 404
    asyncio.run(go())


def test_log_goes_to_chat_without_secrets(tmp_path):
    store = Store(tmp_path / 'bot.db')
    store.save_user({'tg_id': MEMBER, 'username': 'vasya'})
    store.set('github_token', 'ghp_SuperSecret123')
    runner, access = Runner(store, None, tmp_path / 'logs'), Access(store, {ADMIN})
    ap, sent = Autopilot(store, runner, None, access), []

    class Bot:
        id = 1

        async def send_document(self, uid, doc, **kw):
            sent.append((uid, doc.filename, doc.data.decode()))
    ap.bot = Bot()
    pid = store.save_profile({'name': 'M', 'panel_url': 'https://p', 'panel_token': 'panel-token-12345'})

    async def go():
        app = build_web(store, runner, TOKEN, {ADMIN}, 'https://b.example.com', 'bot', data_dir=tmp_path, access=access, autopilot=ap)
        async with TestClient(TestServer(app)) as c:
            r = await c.post(f'/api/profiles/{pid}/advice/log', headers=head(ADMIN), json={})
            assert r.status == 400 and not sent                         # журнала нет
            r = await c.post(f'/api/profiles/{pid}/advice/log', headers=head(MEMBER), json={})
            assert r.status in (403, 404)
            send = next(h for h in [f for f in app.router.routes()] if getattr(h.resource, 'canonical', '').endswith('/advice/log')).handler
            cell = dict(zip(send.__code__.co_freevars, send.__closure__))
            cell['advice_runs'].cell_contents[pid] = {'log': ['шаг ghp_SuperSecret123'], 'diag': 'panel-token-12345 inactive', 'running': False}
            r = await c.post(f'/api/profiles/{pid}/advice/log', headers=head(ADMIN), json={})
            assert r.status == 200 and sent[0][0] == ADMIN and sent[0][1].endswith('.txt')
            assert 'шаг [секрет]' in sent[0][2] and 'inactive' in sent[0][2] and 'panel-token' not in sent[0][2]
    asyncio.run(go())
