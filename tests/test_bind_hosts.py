"""Поле «Ноды» у хостов после установки: только свои хосты, балансировщики и уже привязанные не трогаем."""
from bot import engine
from bot.runner import Runner

NODE = {'uuid': 'n1', 'name': 'sun', 'address': 'sun.example.com', 'configProfile': {'activeInbounds': [{'uuid': 'in1'}, {'uuid': 'in2'}]}}


def host(u, addr, inb='in1', **kw):
    return {'uuid': u, 'address': addr, 'inbound': {'configProfileInboundUuid': inb}, 'nodes': [], 'tags': [], **kw}


def run(monkeypatch, hosts, fail=False):
    sent, said = [], []

    def call(self, method, path, body=None, **k):
        if method == 'PATCH':
            if fail:
                raise engine.StepError('панель не ответила')
            sent.append(body)
            return {}
        return [NODE] if path == '/api/nodes' else hosts
    monkeypatch.setattr(engine.Panel, 'call', call)
    monkeypatch.setattr(engine.Panel, 'balancer_templates', lambda self: {'t1'})
    monkeypatch.setattr(engine, 'resolve_many', lambda names: {})
    Runner.bind_hosts({'panel_url': 'https://p', 'panel_token': 't'}, {'panel_uuid': 'n1', 'domain': 'sun.example.com', 'ip': '1.1.1.1', 'entry_ips': ['1.1.1.2']}, said.append)
    return sent, said


def test_only_own_hosts_are_bound(monkeypatch):
    hosts = [host('direct', 'sun.example.com'), host('cdn', 'cdn-sun.example.com', 'in2'), host('entry', '1.1.1.2'),
             host('balancer', 'sun.example.com', xrayJsonTemplateUuid='t1'), host('routed', 'sun.example.com', xrayJsonTemplateUuid='t2'), host('copy', 'sun.example.com', tags=['BN_VIA_1']),
             host('bound', 'sun.example.com', nodes=['n9']), host('other', 'nl1.example.com'), host('foreign', 'sun.example.com', 'in9')]
    sent, said = run(monkeypatch, hosts)
    assert sent == [{'uuid': u, 'nodes': ['n1']} for u in ('direct', 'cdn', 'entry', 'routed')]
    assert said == ['панель: хосты привязаны к ноде — 4']


def test_failure_does_not_break_install(monkeypatch):
    sent, said = run(monkeypatch, [host('direct', 'sun.example.com')], fail=True)
    assert not sent and 'на работу это не влияет' in said[0]
