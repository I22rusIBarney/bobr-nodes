"""Свой сервер (не из Bobr Cloud) сменил IP: бот предлагает указать новый, а не возвращает домен на старый адрес;
«новым IP» в группе пользователя не может быть сервер, который бот знает в другой группе."""
import time

from bot import diagnose as dg
from bot import services as svc
from bot.store import Store

BASE = {'panel': False, 'domain': 'de1.ex.com', 'ip': '203.0.113.7', 'dns': ['198.51.100.20'], 'tcp': True, 'ssh': True,
        'tls': {'tls': 'ok', 'days': 60}, 'russia': {}, 'checked_at': time.time()}


def test_own_server_moved_offers_new_ip_first():
    r = dg.verdict({**BASE, 'own': True})
    assert r['code'] == 'ip_moved' and '198.51.100.20' in r['text'] and '203.0.113.7' in r['text']
    assert [x['id'] for x in r['fixes']] == ['new_ip', 'sync_ip'] and r['fixes'][0]['ip'] == '198.51.100.20'


def test_bcloud_server_keeps_dns_fix():
    r = dg.verdict({**BASE, 'own': False})
    assert r['code'] == 'dns' and [x['id'] for x in r['fixes']] == ['sync_ip']
    # свой сервер, но домен никуда не ведёт или ведёт на несколько адресов — гадать о новом IP нечего
    assert dg.verdict({**BASE, 'own': True, 'dns': []})['code'] == 'dns'
    assert dg.verdict({**BASE, 'own': True, 'dns': ['198.51.100.20', '198.51.100.21']})['code'] == 'dns'


def test_foreign_server(tmp_path):
    store = Store(tmp_path / 'db.sqlite')
    mine = store.save_profile({'name': 'Моя', 'panel_url': 'https://a', 'panel_token': 't'})
    other = store.save_profile({'name': 'Чужая', 'panel_url': 'https://b', 'panel_token': 't'})
    j = store.add_job('b', other, 1, {'ip': '198.51.100.9', 'domain': 'x.b.com', 'name': 'x'})
    store.update_job(j, status='done')
    assert svc.foreign_server(store, mine, '198.51.100.9') == 'нода другой группы'
    assert svc.foreign_server(store, other, '198.51.100.9') == ''          # своя нода своей группы
    assert svc.foreign_server(store, mine, '198.51.100.50') == ''


def test_reip_keeps_domain_when_dns_is_not_in_bots_cloudflare(monkeypatch):
    """Домен ноды ведёт на новый IP, но его зона не в Cloudflare бота (или токена нет): адрес ноды в панели остаётся
    доменом, а не превращается в голый IP."""
    from bot import engine
    patched, hosts = [], [{'uuid': 'h1', 'address': '203.0.113.7', 'remark': 'де1'}]

    class P:
        def __init__(self, *a, **k): pass
        def node_state(self, ip, domain='', uuid=''): return {'uuid': 'u1', 'address': 'de1.ex.com', 'isConnected': True}
        def node_hosts(self, *a, **k): return []
        def call(self, method, path, body=None):
            if (method, path) == ('GET', '/api/hosts'):
                return hosts
            patched.append((method, path, body))
            return {}
    monkeypatch.setattr(engine, 'Panel', P)
    monkeypatch.setattr(engine, 'resolve_many', lambda names, timeout=3: {n: {'198.51.100.20'} for n in names})
    monkeypatch.setattr(engine, 'wait_dns', lambda *a, **k: None)
    monkeypatch.setattr(engine, 'Remote', lambda node, lf: node)
    monkeypatch.setattr(engine, 'wait_ssh', lambda r, log, timeout=0: None)
    monkeypatch.setattr(engine, 'ipv6_guard', lambda r, log, country=None: False)
    log = []
    node = {'node_uuid': 'u1', 'old_ip': '203.0.113.7', 'new_ip': '198.51.100.20', 'domains': ['de1.ex.com']}
    assert engine.reip(node, {'panel_url': 'https://p', 'panel_token': 't'}, None, log.append, lambda s: None,
                       check_tries=1, check_every=0) == 'готово'
    assert ('PATCH', '/api/nodes', {'uuid': 'u1', 'address': '198.51.100.20'}) not in patched   # адрес — по-прежнему домен
    assert ('PATCH', '/api/hosts', {'uuid': 'h1', 'address': 'de1.ex.com'}) in patched          # хост со старым IP — на домен
    assert any('уже ведёт на 198.51.100.20' in t for t in log)


def test_reip_keeps_cdn_cloud(monkeypatch):
    """Смена IP: cdn-домен получает новый адрес и остаётся за облаком Cloudflare, основной — без облака."""
    from bot import engine
    puts, waited = [], []

    class P:
        def __init__(self, *a, **k): pass
        def node_state(self, ip, domain='', uuid=''): return {'uuid': 'u1', 'address': 'barn.ex.com', 'isConnected': True}
        def node_hosts(self, *a, **k): return [{'address': 'barn.ex.com'}, {'address': 'cdn-barn.ex.com'}]
        def call(self, method, path, body=None): return []

    class CF:
        def __init__(self, t): pass
        def records(self, d): return [{'type': 'A', 'content': '203.0.113.96', 'proxied': d.startswith('cdn-')}]
        def upsert_a(self, d, ip, log, proxied=False): puts.append((d, ip, proxied))
    monkeypatch.setattr(engine, 'Panel', P)
    monkeypatch.setattr(engine, 'Cloudflare', CF)
    monkeypatch.setattr(engine, 'resolve_many', lambda names, timeout=3: {n: set() for n in names})
    monkeypatch.setattr(engine, 'wait_dns', lambda d, *a, **k: waited.append(d))
    monkeypatch.setattr(engine, 'Remote', lambda node, lf: node)
    monkeypatch.setattr(engine, 'wait_ssh', lambda r, log, timeout=0: None)
    monkeypatch.setattr(engine, 'ipv6_guard', lambda r, log, country=None: False)
    engine._DNS['barn.ex.com'] = (9e12, {'203.0.113.96'})
    node = {'node_uuid': 'u1', 'old_ip': '203.0.113.96', 'new_ip': '203.0.113.49', 'domains': ['barn.ex.com']}
    engine.reip(node, {'panel_url': 'https://p', 'panel_token': 't', 'cf_token': 'c'}, None, print, lambda s: None, check_tries=1, check_every=0)
    assert puts == [('barn.ex.com', '203.0.113.49', False), ('cdn-barn.ex.com', '203.0.113.49', True)]
    assert waited == ['barn.ex.com'] and 'barn.ex.com' not in engine._DNS


def test_diagnosis_during_and_right_after_ip_change():
    from bot.diagnose import verdict
    f = {'domain': 'barn.ex.com', 'ip': '203.0.113.49', 'dns': ['203.0.113.96'], 'tcp': True, 'panel': True}
    assert verdict(f)['code'] == 'dns'
    assert verdict({**f, 'dns_set': True})['code'] == 'dns_wait'
    assert verdict({**f, 'busy': 'смена IP'})['code'] == 'busy'


def test_job_shows_new_ip():
    from bot.runner import job_text
    t = job_text({'id': 1, 'status': 'done', 'stage': 'check', 'error': '',
                  'data': {'kind': 'reip', 'mode': 'bcloud', 'domain': 'barn', 'ip': '203.0.113.96', 'new_ip': '203.0.113.49'}})
    assert '203.0.113.49' in t and '203.0.113.96' not in t
