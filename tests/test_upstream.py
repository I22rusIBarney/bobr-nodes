"""Подписка продавца → хосты панели: чтение подписки как у Happ, ссылки → Xray JSON, привязка и обновление хостов."""
import asyncio
import base64
import json

import pytest

from bot import upstream as U
from bot.engine import StepError
from bot.store import Store


def cfg(remark, addr, port=443, tag='proxy'):
    return {'remarks': remark, 'outbounds': [{'tag': tag, 'protocol': 'vless', 'settings': {'vnext': [{'address': addr, 'port': port,
            'users': [{'id': 'u'}]}]}}, {'tag': 'direct', 'protocol': 'freedom'}], 'routing': {'rules': []}}


def test_headers_like_happ():
    h = U.headers({'hwid': '8sjgig2dlzgo058i', 'ua': 'Happ/6.4.0', 'os': 'iOS', 'model': ''})
    assert h['User-Agent'] == 'Happ/6.4.0' and h['x-hwid'] == '8sjgig2dlzgo058i' and h['x-device-os'] == 'iOS'
    assert 'x-device-model' not in h
    assert U.headers({'hwid': 'abcd'})['User-Agent'] == U.UA_DEFAULT
    with pytest.raises(ValueError):
        U.clean_hwid('плохой hwid')
    with pytest.raises(ValueError):
        U.clean_url('ftp://x')
    assert U.mask_url('https://sub.seller.com/api/sub/AbCdEf123') == 'https://sub.seller.com/…f123'


def test_parse_json_links_and_crypt():
    kind, cfgs = U.parse_body(json.dumps([cfg('DE 1', '1.2.3.4'), {'nope': 1}]).encode())
    assert kind == 'json' and len(cfgs) == 1
    links = 'vless://id@1.2.3.4:443?security=reality&pbk=K&sni=a.com#DE\ntrojan://pw@5.6.7.8:443?sni=b.com#NL'
    assert U.parse_body(base64.b64encode(links.encode()))[0] == 'links'
    assert U.parse_body(links.encode())[1][1].startswith('trojan://')
    with pytest.raises(StepError, match='шифрует'):
        U.parse_body(b'happ://crypt4/abcdef')
    with pytest.raises(StepError):
        U.parse_body(b'')


def test_userinfo():
    t = 'base64:' + base64.b64encode('Продавец'.encode()).decode()
    i = U.userinfo({'subscription-userinfo': 'upload=10; download=20; total=100; expire=1700000000', 'profile-title': t,
                    'profile-update-interval': '12'})
    assert i == {'upload': 10, 'download': 20, 'total': 100, 'expire': 1700000000, 'title': 'Продавец', 'interval_h': 12}


def test_links_to_xray():
    c = U.link_config('vless://uuid-1@1.2.3.4:443?type=tcp&security=reality&pbk=PUB&sid=ab&sni=www.a.com&fp=chrome&flow=xtls-rprx-vision#DE%201')
    ob = c['outbounds'][0]
    assert c['remarks'] == 'DE 1' and ob['protocol'] == 'vless' and ob['tag'] == 'proxy'
    assert ob['settings']['vnext'][0] == {'address': '1.2.3.4', 'port': 443, 'users': [{'id': 'uuid-1', 'encryption': 'none', 'flow': 'xtls-rprx-vision'}]}
    assert ob['streamSettings']['realitySettings'] == {'serverName': 'www.a.com', 'fingerprint': 'chrome', 'publicKey': 'PUB', 'shortId': 'ab'}
    t = U.link_config('trojan://pw@5.6.7.8:8443?type=ws&path=%2Fws&host=b.com&sni=b.com#NL')['outbounds'][0]
    assert t['streamSettings']['security'] == 'tls' and t['streamSettings']['wsSettings'] == {'path': '/ws', 'host': 'b.com'}
    ss1 = U.link_config('ss://' + base64.b64encode(b'aes-256-gcm:secret').decode() + '@9.9.9.9:8388#SS')['outbounds'][0]
    ss2 = U.link_config('ss://' + base64.b64encode(b'aes-256-gcm:secret@9.9.9.9:8388').decode() + '#SS')['outbounds'][0]
    assert ss1['settings'] == ss2['settings'] == {'servers': [{'address': '9.9.9.9', 'port': 8388, 'method': 'aes-256-gcm', 'password': 'secret'}]}
    vm = base64.b64encode(json.dumps({'add': '7.7.7.7', 'port': '443', 'id': 'v', 'net': 'ws', 'path': '/v', 'tls': 'tls', 'ps': 'VM'}).encode()).decode()
    v = U.link_config('vmess://' + vm)
    assert v['remarks'] == 'VM' and v['outbounds'][0]['settings']['vnext'][0]['address'] == '7.7.7.7'
    with pytest.raises(ValueError):
        U.link_config('hysteria2://x@1.1.1.1:443#H')
    with pytest.raises(ValueError):
        U.link_config('vless://id@1.2.3.4:443?security=reality#no-key')


def test_items_keys_and_stubs():
    its = U.items_of([cfg('DE 1', '1.2.3.4'), cfg('DE  1', '1.2.3.5'), cfg('Истекла', '0.0.0.0'), cfg('Лимит', '127.0.0.1', 1)])
    assert [i['key'] for i in its] == ['de 1', 'de 1 #2', 'истекла', 'лимит']
    assert [i['stub'] for i in its] == [False, False, True, True]


class Panel:
    """Хосты и Xray JSON-шаблоны панели."""

    def __init__(self, hosts=(), tpls=()):
        self.hosts = {h['uuid']: dict(h) for h in hosts}
        self.tpls = {t['uuid']: dict(t) for t in tpls}
        self.calls, self.n = [], 0

    def templates(self):
        return [dict(t) for t in self.tpls.values()]

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if (method, path) == ('GET', '/api/subscription-templates'):
            return {'templates': [{k: v for k, v in t.items() if k != 'templateJson'} for t in self.tpls.values()]}
        if (method, path) == ('GET', '/api/hosts'):
            return [dict(h) for h in self.hosts.values()]
        if (method, path) == ('POST', '/api/subscription-templates'):
            self.n += 1
            t = {'uuid': f't{self.n}', 'templateType': body['templateType'], 'name': body['name'], 'templateJson': None}
            self.tpls[t['uuid']] = t
            return t
        if (method, path) == ('PATCH', '/api/subscription-templates'):
            self.tpls[body['uuid']]['templateJson'] = body['templateJson']
            return self.tpls[body['uuid']]
        if (method, path) == ('POST', '/api/hosts'):
            self.n += 1
            h = {'uuid': f'h{self.n}', **body}
            self.hosts[h['uuid']] = h
            return h
        if (method, path) == ('PATCH', '/api/hosts'):
            self.hosts[body['uuid']].update(body)
            return self.hosts[body['uuid']]
        if method == 'DELETE':
            uid = path.rsplit('/', 1)[1]
            self.hosts.pop(uid, None)
            self.tpls.pop(uid, None)
            return {}
        raise AssertionError((method, path))


SRC = {'id': 7, 'inbound': {'profile': 'p1', 'inbound': 'i1'}, 'prefix': ''}


def test_link_new_and_existing_hosts():
    mine = {'uuid': 'hm', 'remark': 'NL old', 'address': '5.5.5.5', 'port': 443, 'xrayJsonTemplateUuid': 'tm'}
    pl = Panel([mine], [{'uuid': 'tm', 'name': 'NL', 'templateType': 'XRAY_JSON', 'templateJson': {**cfg('NL', '5.5.5.5'), 'remnawave': {'k': 1}}}])
    items = U.items_of([cfg('DE 1', '1.2.3.4'), cfg('NL', '5.5.5.5'), cfg('Истекла', '0.0.0.0')])
    assert U.suggest(items, list(pl.hosts.values()), pl.tpls) == {'nl': 'hm'}      # тот же сервер — уже есть в панели
    log = []
    links, errors = U.link_items(pl, SRC, [{'key': 'de 1', 'host': ''}, {'key': 'nl', 'host': 'hm'}, {'key': 'истекла', 'host': ''}], items, log.append)
    assert len(links) == 2 and len(errors) == 1 and 'заглушка' in errors[0]
    new = next(h for h in pl.hosts.values() if h['uuid'] != 'hm')
    assert new['address'] == '1.2.3.4' and new['inbound'] == {'configProfileUuid': 'p1', 'configProfileInboundUuid': 'i1'}
    assert pl.tpls[new['xrayJsonTemplateUuid']]['name'] == 'Up7-DE-1'
    assert pl.tpls['tm']['templateJson']['remnawave'] == {'k': 1}                    # служебное панели сохраняется
    assert [ln['created'] for ln in links] == [True, False]


def test_sync_updates_moves_and_reports():
    pl = Panel()
    items = U.items_of([cfg('DE 1', '1.2.3.4'), cfg('NL', '5.5.5.5'), cfg('FI', '6.6.6.6')])
    links, _ = U.link_items(pl, SRC, [{'key': 'de 1', 'host': ''}, {'key': 'nl', 'host': ''}, {'key': 'fi', 'host': ''}], items, lambda t: None)
    src = {**SRC, 'links': links, 'ignored': []}
    # продавец сменил сервер DE 1 (бан), переименовал NL, FI убрал, добавил PL; один хост вы удалили сами
    de_host = links[0]['host']
    pl.hosts.pop(links[2]['host'])
    fresh = U.items_of([cfg('DE 1', '9.9.9.9', 8443), cfg('Netherlands', '5.5.5.5'), cfg('PL', '4.4.4.4')])
    res = U.sync(pl, src, fresh, lambda t: None)
    assert pl.hosts[de_host]['address'] == '9.9.9.9' and pl.hosts[de_host]['port'] == 8443
    assert U.main_of(pl.tpls[links[0]['tpl']]['templateJson'])['address'] == '9.9.9.9'
    # NL: тот же сервер под новым названием — узнан по адресу, в шаблон ушло новое название
    assert res['updated'] == ['DE 1', 'NL'] and res['renamed'] == ['NL → Netherlands'] and res['gone'] == ['FI'] and res['new'] == ['PL']
    assert {ln['key'] for ln in res['links']} == {'de 1', 'netherlands'}
    # повтор без изменений — ничего не меняем; заглушка вместо сервера рабочий конфиг не затирает
    again = U.sync(pl, {**src, 'links': res['links']}, fresh, lambda t: None)
    assert again['updated'] == [] and again['same'] == 2
    stub = U.items_of([cfg('DE 1', '0.0.0.0'), cfg('Netherlands', '5.5.5.5')])
    r3 = U.sync(pl, {**src, 'links': res['links']}, stub, lambda t: None)
    assert r3['stub'] == ['DE 1'] and pl.hosts[de_host]['address'] == '9.9.9.9'


def test_unlink_removes_only_created():
    pl = Panel([{'uuid': 'hm', 'remark': 'mine', 'xrayJsonTemplateUuid': 'tm'}], [{'uuid': 'tm', 'name': 'm', 'templateType': 'XRAY_JSON', 'templateJson': {}}])
    src = {'links': [{'key': 'a', 'remark': 'A', 'host': 'hm', 'tpl': 'tm', 'created': False},
                     {'key': 'b', 'remark': 'B', 'host': 'h9', 'tpl': 't9', 'created': True}]}
    pl.hosts['h9'] = {'uuid': 'h9'}
    pl.tpls['t9'] = {'uuid': 't9', 'name': 'x', 'templateType': 'XRAY_JSON'}
    assert U.unlink(pl, src, lambda t: None, True) == 1 and 'hm' in pl.hosts and 'h9' not in pl.hosts and 't9' not in pl.tpls


class Notify:
    def __init__(self):
        self.sent = []

    async def emit(self, type_, text, prof=None, markup=None, **kw):
        self.sent.append((type_, text))


def test_refresh_notifies_once(tmp_path, monkeypatch):
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't'})
    pl = Panel()
    items = U.items_of([cfg('DE 1', '1.2.3.4')])
    links, _ = U.link_items(pl, SRC, [{'key': 'de 1', 'host': ''}], items, lambda t: None)
    sid = store.save_upstream({'pid': pid, 'url': 'https://s.example/x', 'hwid': 'abcd', 'every': 60, 'links': links})
    n = Notify()
    ups = U.Upstreams(store, n)
    monkeypatch.setattr(ups, 'panel', lambda prof: pl)
    monkeypatch.setattr(ups, 'public_only', lambda prof: False)
    answer = {'v': [cfg('DE 1', '2.2.2.2'), cfg('PL', '4.4.4.4')]}

    def fetch(src, public_only=False):
        if isinstance(answer['v'], Exception):
            raise answer['v']
        return {'kind': 'json', 'configs': answer['v'], 'info': {'download': 5}}
    monkeypatch.setattr(U, 'fetch', fetch)
    r = asyncio.run(ups.refresh(sid))
    assert r['ok'] and r['updated'] == ['DE 1'] and r['new'] == ['PL']
    assert [t for t, _ in n.sent] == ['upstream.update', 'upstream.problem'] and 'PL' in n.sent[1][1]
    n.sent.clear()
    asyncio.run(ups.refresh(sid))
    assert n.sent == []                                                      # о том же втором разе не пишем
    answer['v'] = StepError('продавец не отдал подписку (код 403)')
    r = asyncio.run(ups.refresh(sid))
    assert not r['ok'] and len(n.sent) == 1 and '403' in n.sent[0][1]
    asyncio.run(ups.refresh(sid))
    assert len(n.sent) == 1                                                  # та же ошибка — один раз
    answer['v'] = [cfg('DE 1', '0.0.0.0')]
    r = asyncio.run(ups.refresh(sid))
    assert not r['ok'] and 'заглушки' in r['error'] and pl.hosts[links[0]['host']]['address'] == '2.2.2.2'
    assert U.due(store.upstream(sid)) is False and U.due({**store.upstream(sid), 'last_try': 0}) is True


def test_names_en():
    from bot.names_en import to_en
    assert to_en('🇩🇪 Германия 2') == '🇩🇪 Germany 2'
    assert to_en('🇺🇸 США | Нью-Йорк') == '🇺🇸 USA | New York'
    assert to_en('⬇️ Обходы белых списков ⬇️') == '⬇️ Whitelist bypass ⬇️'
    assert to_en('🇳🇱 Netherlands') == '🇳🇱 Netherlands'                       # уже по-английски — как есть
    assert to_en('Новоалтайск') == 'Novoaltaysk'                              # не из словаря — транслитом
    assert U.tpl_name(7, '🇫🇮 Финляндия', set()) == 'Up7-Finland'


def test_link_with_own_names_and_rename():
    mine = {'uuid': 'hm', 'remark': 'NL old', 'address': '5.5.5.5', 'port': 443, 'xrayJsonTemplateUuid': 'tm'}
    pl = Panel([mine], [{'uuid': 'tm', 'name': 'NL', 'templateType': 'XRAY_JSON', 'templateJson': cfg('NL', '5.5.5.5')}])
    items = U.items_of([cfg('🇩🇪 Германия', '1.2.3.4'), cfg('NL', '5.5.5.5')])
    assert U.view(items[0])['en'] == '🇩🇪 Germany'
    links, errors = U.link_items(pl, {**SRC, 'prefix': '🛒 '}, [{'key': items[0]['key'], 'host': '', 'name': '🇩🇪 Germany'},
                                                              {'key': 'nl', 'host': 'hm', 'name': ''}], items, lambda t: None)
    assert not errors
    new = pl.hosts[links[0]['host']]
    assert new['remark'] == '🇩🇪 Germany'                                      # своё название — без начала названия
    assert pl.hosts['hm']['remark'] == 'NL old'                                # пустое — свой хост не переименован
    src = {**SRC, 'links': links}
    assert U.rename_hosts(pl, src, [{'host': 'hm', 'name': 'Netherlands'}], lambda t: None) == ['Netherlands']
    assert pl.hosts['hm']['remark'] == 'Netherlands'
    with pytest.raises(U.StepError):
        U.rename_hosts(pl, {**SRC, 'links': []}, [{'host': 'hm', 'name': 'X'}], lambda t: None)   # чужой хост не трогаем
    # обновление из подписки название не возвращает
    U.sync(pl, src, items, lambda t: None)
    assert pl.hosts['hm']['remark'] == 'Netherlands' and new['remark'] == '🇩🇪 Germany'


def test_sync_reattaches_lost_template_and_transfer_keeps_it():
    """Хост из подписки потерял шаблон (перенос хостов без шаблона, правка в панели) — обновление привязывает его снова."""
    pl = Panel()
    items = U.items_of([cfg('🇨🇭 Швейцария-1', '1.2.3.4')])
    links, _ = U.link_items(pl, SRC, [{'key': items[0]['key'], 'host': ''}], items, lambda t: None)
    h = pl.hosts[links[0]['host']]
    assert h['xrayJsonTemplateUuid'] == links[0]['tpl']
    h['xrayJsonTemplateUuid'] = None
    log = []
    res = U.sync(pl, {**SRC, 'links': links}, items, log.append)
    assert h['xrayJsonTemplateUuid'] == links[0]['tpl'] and res['updated'] and any('снова привязан' in t for t in log)
    # перенос хоста с тем же названием и адресом, у которого шаблона нет, — шаблон совпавшего хоста не стирается
    from bot import engine
    pcfg = {'inbounds': [{'tag': 'I', 'port': 443}]}

    class TP(Panel):
        def call(self, method, path, body=None):
            if (method, path) == ('GET', '/api/config-profiles'):
                return {'configProfiles': [{'uuid': 'p1', 'name': 'P', 'config': pcfg, 'inbounds': [{'uuid': 'i1', 'tag': 'I'}]}]}
            return super().call(method, path, body)
    tp = TP([dict(h)])
    bundle = {'kind': engine.BUNDLE_KIND, 'version': 1, 'templates': [], 'profiles': [{'name': 'P', 'config': pcfg}],
              'hosts': [{'remark': h['remark'], 'address': h['address'], 'port': h['port'], 'profile': 'P', 'inbound': 'I'}]}
    assert engine.import_bundle(tp, bundle, [], 'copy', lambda t: None)['updated'] == 1
    assert tp.hosts[h['uuid']]['xrayJsonTemplateUuid'] == links[0]['tpl']


def test_refresh_when_host_down_from_russia(tmp_path):
    """Чекеры не открывают хост продавца — подписка перечитывается сразу, не чаще раза в 10 минут; без расписания — every=0."""
    assert U.clean_every(0) == 0 and not U.due({'every': 0, 'last_try': 0})
    assert U.due({'every': 10, 'last_try': 0})
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'Моя', 'panel_url': 'https://p', 'panel_token': 't'})
    sid = store.save_upstream({'pid': pid, 'url': 'https://s/x', 'hwid': 'h', 'every': 0,
                               'links': [{'key': 'de', 'remark': '🇩🇪 Германия', 'host': 'h1', 'tpl': 't1'}]})
    n = Notify()
    ups = U.Upstreams(store, n)
    calls = []

    async def refresh(s, by_user=False):
        calls.append(s)
        x = store.upstream(s)
        x['last_try'] = 1000.0
        store.save_upstream(x)
        return {'ok': True, 'updated': [], 'updated_hosts': calls[-1:] and (['h1'] if len(calls) > 1 else [])}
    ups.refresh = refresh
    prof = store.profile(pid)
    assert asyncio.run(ups.on_host_down(prof, 'h-other', now=2000)) == ''          # чужой хост — не наша подписка
    assert asyncio.run(ups.on_host_down(prof, 'h1', now=2000)) == 'same'           # у продавца прежний сервер — сообщили
    assert len(n.sent) == 1 and 'не открывается из России' in n.sent[0][1]
    assert asyncio.run(ups.on_host_down(prof, 'h1', now=1000 + 60)) == 'wait'      # через минуту — не дёргаем продавца
    assert asyncio.run(ups.on_host_down(prof, 'h1', now=1000 + 11 * 60)) == 'updated'  # продавец сменил сервер
    assert len(n.sent) == 1 and store.upstream(sid).get('down_said') == []


def test_template_is_served_as_is():
    """Свой сервер в конфиге — шаблон с пустым injectHosts: иначе Remnawave добавит второй «proxy» из inbound панели."""
    t = U.template_json(cfg('🇫🇮 Финляндия-2', '1.2.3.4'), None)
    assert t['remnawave'] == {'injectHosts': []}
    kept = U.template_json(cfg('X', '1.2.3.4'), {'remnawave': {'injectHosts': [{'selector': {'type': 'sameTagAsRecipient'}}]}})
    assert kept['remnawave']['injectHosts'][0]['selector']['type'] == 'sameTagAsRecipient'   # настройку из панели не трогаем
    assert 'remnawave' not in U.template_json({'outbounds': [{'tag': 'direct', 'protocol': 'freedom'}]}, None)  # без своего сервера — как было


def test_deleted_upstream_does_not_come_back(tmp_path):
    """Обновление, начатое до отключения, сохраняет подписку уже после — она не должна вернуться."""
    store = Store(tmp_path / 'bot.db')
    sid = store.save_upstream({'pid': 1, 'url': 'https://s/x', 'hwid': 'h', 'links': []})
    x = store.upstream(sid)
    store.delete_upstream(sid)
    store.save_upstream({**x, 'error': ''})
    assert store.upstream(sid) is None and store.upstreams() == []


def test_web_upstream_no_duplicates_and_instant_delete(tmp_path, monkeypatch):
    import threading

    from aiohttp.test_utils import TestClient, TestServer

    from bot import engine
    from bot.access import Access
    from bot.runner import Runner
    from bot.web import build_web
    from tests.test_tenant_guard import ADMIN, init_data
    store = Store(tmp_path / 'bot.db')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't'})
    runner = Runner(store, None, tmp_path / 'logs')
    body = json.dumps([cfg('DE 1', '1.2.3.4')]).encode()
    monkeypatch.setattr(U, '_get', lambda url, hdrs, public_only: (200, body, {}))
    release, created = threading.Event(), []

    class P:
        def __init__(self, *a, **k):
            pass

        def templates(self):
            return []

        def call(self, method, path, body=None):
            if method == 'GET' and path == '/api/hosts':
                return []
            if method == 'POST' and path == '/api/hosts':
                release.wait(5)  # панель медленная: второй запрос приходит, пока первый ещё создаёт хост
                created.append(body)
                return {'uuid': f'h{len(created)}', 'xrayJsonTemplateUuid': body['xrayJsonTemplateUuid']}
            if method == 'POST':
                return {'uuid': 't1'}
            return {}
    monkeypatch.setattr(engine, 'Panel', P)

    class Ups:
        notify = None

        async def refresh(self, sid, by_user=False):
            return {'ok': True}

    async def go():
        client = TestClient(TestServer(build_web(store, runner, '42:TEST', {ADMIN}, access=Access(store, {ADMIN}),
                                                 data_dir=tmp_path, upstreams=Ups())))
        await client.start_server()
        try:
            hd = {'X-Init-Data': init_data(ADMIN)}
            req = {'pid': pid, 'url': 'https://s.example/x', 'hwid': 'abcd', 'inbound': {'profile': 'p', 'inbound': 'i'}}
            items = (await (await client.post('/api/upstreams/preview', json=req, headers=hd)).json())['items']
            req['picks'] = [{'key': items[0]['key'], 'host': ''}]
            first = asyncio.ensure_future(client.post('/api/upstreams', json=req, headers=hd))
            await asyncio.sleep(0.3)
            again = await client.post('/api/upstreams', json=req, headers=hd)     # нажали ещё раз, пока первый идёт
            release.set()
            r1 = await first
            later = await client.post('/api/upstreams', json=req, headers=hd)     # и ещё раз, когда уже подключена
            sid = (await r1.json())['upstream']['id']
            d = await client.delete(f'/api/upstreams/{sid}?drop=1', headers=hd)
            return again.status, r1.status, later.status, d.status, await d.json()
        finally:
            await client.close()
    again, ok, later, dst, dj = asyncio.run(go())
    assert (again, ok, later, dst) == (409, 200, 409, 200)
    assert len(created) == 1 and store.upstreams() == []
    assert dj['background'] is True


def test_get_retries_timeout_then_says_it_in_russian(monkeypatch):
    import httpx
    calls = []

    class Boom:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, *a, **k):
            calls.append(1)
            raise httpx.ReadTimeout('timed out')

    monkeypatch.setattr(httpx, 'Client', Boom)
    monkeypatch.setattr(U, 'GET_PAUSE', 0)
    with pytest.raises(U.StepError) as e:
        U._get('https://example.com/sub', {}, False)
    assert len(calls) == U.GET_TRIES == 2
    assert 'не ответил вовремя' in str(e.value) and 'timed out' not in str(e.value)


def test_own_profile_for_each_server():
    """Обходы — на свой профиль, обычные — на профиль подписки; сквады подписки трогаем только ради её профиля."""
    class Sq(Panel):
        squads = {'s1': [], 's2': []}

        def call(self, method, path, body=None):
            if method == 'GET' and path.startswith('/api/internal-squads/'):
                u = path.rsplit('/', 1)[1]
                return {'uuid': u, 'name': u, 'inbounds': [{'uuid': i} for i in self.squads[u]]}
            if (method, path) == ('PATCH', '/api/internal-squads'):
                self.squads[body['uuid']] = body['inbounds']
                return {}
            return super().call(method, path, body)
    items = U.items_of([cfg('DE', '1.2.3.4'), cfg('LTE | Обход', '1.2.3.5')])
    src, lte, pl = {**SRC, 'squads': ['s1']}, {'profile': 'pl', 'inbound': 'il'}, Sq()
    picks = [{'key': items[1]['key'], 'host': '', 'inbound': lte}]
    U.default_squads(pl, src, picks, print)
    assert pl.squads == {'s1': [], 's2': []}                     # свой профиль сервера в сквады не добавляем
    picks.append({'key': 'de', 'host': ''})
    U.default_squads(pl, src, picks, print)
    assert pl.squads == {'s1': ['i1'], 's2': []}
    links, errors = U.link_items(pl, src, picks, items, lambda t: None)
    assert not errors and [pl.hosts[ln['host']]['inbound'] for ln in links] == [
        {'configProfileUuid': 'pl', 'configProfileInboundUuid': 'il'}, {'configProfileUuid': 'p1', 'configProfileInboundUuid': 'i1'}]
    links, errors = U.link_items(Sq(), {'id': 8}, picks, items, lambda t: None)          # у подписки профиля нет вовсе
    assert len(links) == 1 and len(errors) == 1 and 'профиль' in errors[0]
    # автодобавление — на свой профиль; без него — как раньше
    au = {'on': True, 'section': '', 'title': ''}
    assert all(pk['inbound'] == lte for pk in U.auto_picks({'auto': {**au, 'inbound': lte}}, items, set())[0])
    assert all('inbound' not in pk for pk in U.auto_picks({'auto': au}, items, set())[0])
    assert U.own_inbound({'profile': 'x'}) is None and U.own_inbound('x') is None and U.own_inbound({**lte, 'z': 1}) == lte


def test_web_saves_profile_choice(tmp_path, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    from bot import engine
    from bot.access import Access
    from bot.runner import Runner
    from bot.web import build_web
    from tests.test_tenant_guard import ADMIN, init_data
    store = Store(tmp_path / 'bot.db')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't'})
    raw = json.dumps([cfg('DE', '1.2.3.4'), cfg('LTE', '1.2.3.5')]).encode()
    monkeypatch.setattr(U, '_get', lambda url, hdrs, public_only: (200, raw, {}))
    pl = Panel()
    monkeypatch.setattr(engine, 'Panel', lambda *a, **k: pl)

    class Ups:
        notify = None

        async def refresh(self, sid, by_user=False):
            return {'ok': True}

    async def go():
        c = TestClient(TestServer(build_web(store, Runner(store, None, tmp_path / 'logs'), '42:TEST', {ADMIN}, access=Access(store, {ADMIN}), data_dir=tmp_path, upstreams=Ups())))
        await c.start_server()
        hd, lte, al = {'X-Init-Data': init_data(ADMIN)}, {'profile': 'pl', 'inbound': 'il'}, {'profile': 'pa', 'inbound': 'ia'}
        req = {'pid': pid, 'url': 'https://s.example/x', 'hwid': 'abcd', 'inbound': {}, 'picks': [{'key': 'de', 'host': ''}]}
        assert (await c.post('/api/upstreams', json=req, headers=hd)).status == 400
        req['picks'][0]['inbound'] = al
        r = await (await c.post('/api/upstreams', json=req, headers=hd)).json()
        assert r['ok'] and r['upstream']['inbound'] == al, r            # первый выбранный профиль — теперь профиль подписки
        sid = r['upstream']['id']
        r = await (await c.post(f'/api/upstreams/{sid}/link', json={'picks': [{'key': 'lte', 'host': '', 'inbound': lte}]}, headers=hd)).json()
        assert r['ok'] and r['upstream']['inbound'] == al, r
        r = await (await c.post(f'/api/upstreams/{sid}/auto', json={'on': True, 'section': '', 'inbound': lte}, headers=hd)).json()
        assert r['upstream']['auto']['inbound'] == lte, r
        await c.close()
    asyncio.run(go())
    assert [h['inbound']['configProfileInboundUuid'] for h in pl.hosts.values()] == ['ia', 'il']


def _seller_panel():
    """Два хоста созданы ботом, один ваш; ещё один создан ботом, но давно отвязан."""
    xj = {'templateType': 'XRAY_JSON'}
    return Panel([{'uuid': 'a', 'remark': 'A', 'address': '1.1.1.1', 'xrayJsonTemplateUuid': 'ta'},
                  {'uuid': 'b', 'remark': 'B', 'address': '2.2.2.2', 'xrayJsonTemplateUuid': 'tb'},
                  {'uuid': 'mine', 'remark': 'M', 'address': '3.3.3.3', 'xrayJsonTemplateUuid': 'tm'},
                  {'uuid': 'old', 'remark': 'Old', 'address': '4.4.4.4', 'xrayJsonTemplateUuid': 'to'},
                  {'uuid': 'plain', 'remark': 'P', 'address': '5.5.5.5'}],
                 [{'uuid': 'ta', 'name': 'Up1-A', **xj}, {'uuid': 'tb', 'name': 'Up1-B', **xj}, {'uuid': 'tm', 'name': 'Upstairs', **xj},
                  {'uuid': 'to', 'name': 'Up1', **xj}])


def test_leftovers_only_bot_hosts_nobody_updates():
    pl = _seller_panel()
    assert [x['uuid'] for x in U.leftovers(pl, {'a', 'b'})] == ['old']            # ваш шаблон «Upstairs» и обычный хост не трогаем
    assert U.drop_leftovers(pl, {'a', 'b'}, ['old', 'a', 'mine', 'plain'], lambda t: None) == ['Old']
    assert set(pl.hosts) == {'a', 'b', 'mine', 'plain'} and 'to' not in pl.tpls


def test_detach_keeps_template_used_by_other_host():
    pl = _seller_panel()
    pl.hosts['plain']['xrayJsonTemplateUuid'] = 'ta'
    U.detach(pl, [{'host': 'a', 'tpl': 'ta', 'created': True}], lambda t: None)
    assert 'a' not in pl.hosts and 'ta' in pl.tpls


def test_web_unlink_removes_host_from_clients(tmp_path, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    from bot import engine
    from bot.access import Access
    from bot.runner import Runner
    from bot.web import build_web
    from tests.test_tenant_guard import ADMIN, init_data
    store = Store(tmp_path / 'bot.db')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't'})
    pl = _seller_panel()
    monkeypatch.setattr(engine, 'Panel', lambda *a, **k: pl)
    sid = store.save_upstream({'pid': pid, 'url': 'https://s.example/x', 'hwid': 'abcd', 'links': [
        {'key': 'a', 'remark': 'A', 'host': 'a', 'tpl': 'ta', 'created': True},
        {'key': 'b', 'remark': 'B', 'host': 'b', 'tpl': 'tb', 'created': True},
        {'key': 'm', 'remark': 'M', 'host': 'mine', 'tpl': 'tm', 'created': False}]})

    async def go():
        client = TestClient(TestServer(build_web(store, Runner(store, None, tmp_path / 'logs'), '42:TEST', {ADMIN},
                                                 access=Access(store, {ADMIN}), data_dir=tmp_path)))
        await client.start_server()
        try:
            hd = {'X-Init-Data': init_data(ADMIN)}
            r = await client.patch(f'/api/upstreams/{sid}', json={'unlink': ['a', 'm'], 'drop': 1}, headers=hd)
            assert r.status == 200, await r.text()
            assert 'a' not in pl.hosts and 'ta' not in pl.tpls
            assert pl.hosts['mine']['isDisabled'] is True and 'tm' in pl.tpls     # ваш хост — только выключен
            assert [ln['key'] for ln in store.upstream(sid)['links']] == ['b']
            assert set(store.upstream(sid)['ignored']) == {'a', 'm'}              # не предлагаем заново как новые
            await client.patch(f'/api/upstreams/{sid}', json={'unlink': ['b']}, headers=hd)
            assert 'b' in pl.hosts                                                # без drop хост остаётся…
            left = await (await client.get(f'/api/profiles/{pid}/upstreams/left', headers=hd)).json()
            assert [x['uuid'] for x in left['hosts']] == ['b', 'old']             # …и виден как оставшийся
            r = await client.post(f'/api/profiles/{pid}/upstreams/left', json={'hosts': ['b', 'old', 'plain']}, headers=hd)
            assert (await r.json())['removed'] == ['B', 'Old'] and set(pl.hosts) == {'mine', 'plain'}
        finally:
            await client.close()
    asyncio.run(go())
