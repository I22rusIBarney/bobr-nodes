import pytest

from bot import checker as ck
from bot import monitor as M


def test_sub_names_and_env():
    assert ck.sub_name(7) == 'bnodes-g7' and ck.pid_of('bnodes-g7') == 7 and ck.pid_of('чужая') is None
    env = ck.env_text([(1, 'https://a.example/s/1'), (2, 'https://b.example/s/2')], 'pw')
    assert 'SUBSCRIPTION_URL="https://a.example/s/1#bnodes-g1,https://b.example/s/2#bnodes-g2"' in env
    assert 'METRICS_PROTECTED="true"' in env and 'METRICS_PASSWORD="pw"' in env and 'SUBSCRIPTION_JSON_FORMAT="true"' in env
    assert '127.0.0.1:2112:2112' in ck.COMPOSE  # API чекера наружу не публикуется


@pytest.mark.parametrize('bad', ['ftp://x', 'https://a b', 'https://a/x#y', 'https://a/x,y'])
def test_sub_url_rejected(bad):
    with pytest.raises(ValueError):
        ck.check_sub_url(bad)


def test_settings():
    cfg = M.clean_settings({'mon_sub': 'https://sub.example/AbC', 'mon_mode': 'auto', 'mon_steps': ['replace', 'reip'],
                            'mon_port': '443', 'mon_old': 'keep', 'mon_max_buys': '0'}, {}, [])
    assert cfg['mon_steps'] == ['replace', 'reip'] and cfg['mon_port'] == 443 and cfg['mon_max_buys'] == 0  # порядок — как задан
    with pytest.raises(ValueError):
        M.clean_settings({'mon_steps': ['mask', 'mask']}, {}, [])
    buy = M.clean_settings({'mon_buy': [{'type': 'preset', 'cpu': '2', 'ram': 4, 'disk': 40}, {'type': 'same'},
                                        {'type': 'custom', 'cpu': 1, 'ram': 2, 'disk': 30}, {'type': 'same'}],
                            'mon_buy_last': 'none'}, {}, [])
    assert buy['mon_buy'] == [{'type': 'preset', 'cpu': 2, 'ram': 4, 'disk': 40}, {'type': 'same'},
                              {'type': 'custom', 'cpu': 1, 'ram': 2, 'disk': 30}] and buy['mon_buy_last'] == 'none'
    for bad in ({'mon_buy': []}, {'mon_buy': [{'type': 'gold'}]}, {'mon_buy': [{'type': 'preset', 'cpu': 'x'}]},
                {'mon_buy_last': 'maybe'}):
        with pytest.raises(ValueError):
            M.clean_settings(bad, {}, [])
    assert M.spec_label({'type': 'custom', 'cpu': 1, 'ram': 2, 'disk': 30}) == '1 vCPU · 2 ГБ · 30 ГБ (своя)'
    # пустая ссылка — оставить текущую, «-» — убрать
    assert M.clean_settings({'mon_sub': ''}, {'mon_sub': 'https://x/1'}, [])['mon_sub'] == 'https://x/1'
    assert M.clean_settings({'mon_sub': '-'}, {'mon_sub': 'https://x/1'}, [])['mon_sub'] == ''
    for bad in ({'mon_mode': 'yolo'}, {'mon_steps': ['dance']}, {'mon_old': 'burn'}, {'mon_max_buys': 99},
                {'mon_port': '2222'}, {'mon_script': 5}):
        with pytest.raises(ValueError):
            M.clean_settings(bad, {}, [{'id': 5, 'status': 'draft'}])
    assert M.settings_of({})['mon_steps'] == M.STEPS and M.settings_of({})['mon_mode'] == 'ask'
    assert M.settings_of({})['mon_buy'] == [{'type': 'same'}] and M.settings_of({})['mon_buy_last'] == 'cheapest'
    assert M.STEPS.index('reip') == M.STEPS.index('replace') - 1  # платная смена IP — прямо перед покупкой


def test_healthy():
    on = {'online': True, 'lastCheck': 1}
    off = {'online': False, 'lastCheck': 1}
    assert not M.Monitor.healthy([{'online': False, 'lastCheck': 0}])  # чекер только запустился — ещё не судим
    assert M.Monitor.healthy([off, off])  # мало проверок — голосует
    assert not M.Monitor.healthy([off, off, off])  # ни одна не прошла — лежит сеть самого чекера
    assert M.Monitor.healthy([off, off, on]) and not M.Monitor.healthy(None)


def test_assign_hosts():
    pl = {'uuid': 'n-pl', 'address': '201.10.91.118', 'configProfile': {'activeInbounds': ['i-pl']}}
    ee = {'uuid': 'n-ee', 'address': 'ee.example.com', 'configProfile': {'activeInbounds': ['i-ee', 'i-ee-xh', 'i-ws']}}
    ya = {'uuid': 'n-ya', 'address': '203.0.113.9', 'configProfile': {'activeInbounds': ['i-ya']}}
    H = lambda a, inb, **kw: {'uuid': a, 'address': a, 'port': 443, 'inbound': {'configProfileInboundUuid': inb}, **kw}  # noqa: E731
    hosts = [H('pl.example.com', 'i-pl'), H('pl2.example.com', 'i-pl'),
             H('cdn-ee.example.com', 'i-ee-xh'),                       # CDN: адрес другой, inbound — эстонский
             H('vk.com', 'i-ws', xrayJsonTemplateUuid='t-bal'),         # балансировщик Poland на эстонском inbound
             H('full.example.com', 'i-yacdn', nodes=['n-ya']),          # явная привязка «Ноды»
             H('188.68.218.46', 'i-arenda', remark='Обход 3'),          # хост без ноды: свой xray.json
             H('off.example.com', 'i-pl', isDisabled=True)]
    dns = {'pl.example.com': {'201.10.91.118'}, 'pl2.example.com': {'201.10.91.118'}, 'cdn-ee.example.com': {'104.16.0.1'},
           'ee.example.com': {'198.51.100.7'}, 'full.example.com': {'87.250.0.1'}}
    out, loose = M.Monitor.assign([pl, ee, ya], hosts, dns, {}, {'t-bal'})
    got = {k: sorted((h['address'], d) for h, d in v) for k, v in out.items()}
    assert got['201.10.91.118'] == [('pl.example.com', True), ('pl2.example.com', True)]  # нода по IP — хосты по домену
    assert got['ee.example.com'] == [('cdn-ee.example.com', False)]  # CDN — к своей ноде, не прямой вход
    assert got['203.0.113.9'] == [('full.example.com', False)]
    assert [h['address'] for h in loose] == ['188.68.218.46']  # балансировщик и выключенный — ни к кому


def test_skip():
    assert M.Monitor.skip_group('🌀 АВТО-ВЫБОР', M.SKIP_DEFAULT) and not M.Monitor.skip_group('Poland', M.SKIP_DEFAULT)
    assert not M.Monitor.skip_group('', M.SKIP_DEFAULT) and not M.Monitor.skip_group('АВТО-ВЫБОР', '')
    assert M.clean_settings({'mon_skip': ' NORMAL ,, авто '}, {}, [])['mon_skip'] == 'NORMAL, авто'


def test_votes_per_checker_and_regions(tmp_path):
    from bot.store import Store
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't'})
    prof = store.profile(pid)
    mon = M.Monitor(store, None, None, {1})
    sub = ck.sub_name(pid)
    P = lambda ok, ms=None: {'subName': sub, 'server': '201.10.91.118', 'port': 443, 'online': ok, 'lastCheck': 1, 'latencyMs': ms}  # noqa: E731
    node = {'uuid': 'n1', 'address': '201.10.91.118', 'name': 'Poland', 'isConnected': True, 'configProfile': {'activeInbounds': ['i1']}}
    host = {'uuid': 'h1', 'address': '201.10.91.118', 'port': 443, 'inbound': {'configProfileInboundUuid': 'i1'}}
    results = {1: [P(True, 80), P(True, 40)], 2: [P(False), P(False), P(True, 90)], 3: [{'subName': 'other', 'online': True, 'lastCheck': 1}]}
    v = mon.votes(prof, results, [node], [host], {})['201.10.91.118']
    assert v['by'] == {'1': [2, 2, 40], '2': [1, 3, 90]} and v['data'] == 2 and v['fail'] == 0
    assert M.guess_region('Сбер Клауд мск') == 'c' and M.guess_region('Новосибирск') == 'sib'
    assert M.guess_region('Владивосток') == 'fe' and M.guess_region('Мой чекер') == ''


def test_default_zone_from_old_node(tmp_path, monkeypatch):
    import asyncio

    from bot import services as svc
    from bot.store import Store
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't'})
    mon = M.Monitor(store, None, None, {1})

    class CF:
        def zone_names(self):
            return ['example.com', 'bobr-cloud.online', 'cloud.online']
    monkeypatch.setattr(svc, 'cf_for', lambda store, prof: CF())
    prof = store.profile(pid)
    z = lambda addr, bd=None: asyncio.run(mon.default_zone(prof, {'addr': addr}, bd or {}))  # noqa: E731
    assert z('swe.bobr-cloud.online') == 'bobr-cloud.online'          # самая длинная подходящая зона
    assert z('203.0.113.5', {'domain': 'de-1.example.com'}) == 'example.com'
    assert z('203.0.113.5') == '' and z('node.other.net') == ''
    store.save_profile({**prof, 'base_domain': 'example.com'})
    assert asyncio.run(mon.default_zone(store.profile(pid), {'addr': 'swe.bobr-cloud.online'}, {})) == 'example.com'


def test_host_watch_choice(tmp_path):
    """Хосты без нод проверяются по умолчанию; хост ноды или балансировщик — если включить; выключенный — нет."""
    from bot.store import Store
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't'})
    mon = M.Monitor(store, None, None, {1})
    sub = ck.sub_name(pid)
    node = {'uuid': 'n1', 'address': '201.10.91.118', 'name': 'Poland', 'isConnected': True, 'configProfile': {'activeInbounds': ['i1']}}
    own = {'uuid': 'h1', 'address': '201.10.91.118', 'port': 443, 'remark': 'Poland', 'inbound': {'configProfileInboundUuid': 'i1'}}
    wl = {'uuid': 'h2', 'address': 'ok.ru', 'port': 443, 'remark': 'Обход белых списков', 'inbound': {'configProfileInboundUuid': 'x'}}
    bal = {'uuid': 'h3', 'address': 'vk.com', 'port': 8443, 'remark': 'АВТО-ВЫБОР', 'xrayJsonTemplateUuid': 't1'}
    res = {1: [{'subName': sub, 'groupName': g, 'name': g, 'server': a, 'port': pt, 'online': ok, 'lastCheck': 1}
               for g, a, pt, ok in [('Poland', '201.10.91.118', 443, True), ('Обход белых списков', 'ok.ru', 443, False),
                                    ('АВТО-ВЫБОР', 'vk.com', 8443, True)]]}
    v = mon.votes(store.profile(pid), res, [node], [own, wl, bal], {}, {'t1'})
    assert set(v) == {'201.10.91.118', 'host:h2'} and v['host:h2']['fail'] == 1
    store.save_profile({**store.profile(pid), 'mon_hosts': {'h2': False, 'h3': True, 'h1': True}})
    v = mon.votes(store.profile(pid), res, [node], [own, wl, bal], {}, {'t1'})
    assert set(v) == {'201.10.91.118', 'host:h1', 'host:h3'}
    assert v['host:h3']['data'] == 1 and v['host:h3']['fail'] == 0   # АВТО-ВЫБОР в «не проверять», но включён вручную
    assert M.host_kinds([own, wl, bal, {'uuid': 'h4', 'isDisabled': True}], {'h2'}, {'t1'}) == \
        {'h1': 'node', 'h2': 'loose', 'h3': 'balancer', 'h4': 'disabled'}


def test_hidden_host_reach():
    """Скрытый хост виден в подписке только через балансировщик, который выбирает его по тегу и сам показан клиентам."""
    from bot import engine
    tpl = lambda u, pat, t='tagRegex': {'uuid': u, 'templateJson': {'remnawave': {'injectHosts': [{'selector': {'type': t, 'pattern': pat}}]}}}  # noqa: E731
    hosts = [{'uuid': 'lv', 'remark': 'Latvia', 'isHidden': True, 'tags': ['LV', 'NORMAL']},
             {'uuid': 'se', 'remark': 'Sweden', 'isHidden': True, 'tags': ['SE']},
             {'uuid': 'pl', 'remark': 'Poland', 'isHidden': True, 'tags': ['PL']},
             {'uuid': 'odd', 'remark': 'X', 'isHidden': True, 'tags': []},
             {'uuid': 'auto', 'remark': 'АВТО-ВЫБОР', 'xrayJsonTemplateUuid': 't1'},
             {'uuid': 'plb', 'remark': 'Poland bal', 'xrayJsonTemplateUuid': 't2', 'isDisabled': True}]
    r = engine.host_reach(hosts, [tpl('t1', '^NORMAL$'), tpl('t2', '^PL$'), tpl('t3', 'x', 'uuids')])
    assert r['lv'] == ['АВТО-ВЫБОР'] and r['se'] is None   # незнакомый селектор (uuids) — не утверждаем, что не виден
    r = engine.host_reach(hosts, [tpl('t1', '^NORMAL$'), tpl('t2', '^PL$')])
    assert r['se'] == [] and r['pl'] == [] and 'auto' not in r   # балансировщик PL выключен — Польши в подписке нет


def test_cdn_twin_and_hidden_host():
    """Хост ноды, чей DNS ушёл в Cloudflare (IP в бане), — к ноде через двойника cdn-…, а не «хост без ноды»;
    скрытый вход не решает судьбу ноды, пока у неё есть видимый."""
    n = {'uuid': 'n1', 'address': '203.0.113.5', 'name': 'Finland', 'isConnected': True,
         'configProfile': {'activeInbounds': ['i-a', 'i-b', 'i-cdn']}}
    n2 = {'uuid': 'n2', 'address': '203.0.113.6', 'configProfile': {'activeInbounds': ['i-a']}}
    alice = {'uuid': 'h1', 'address': 'alice.example.com', 'port': 443, 'isHidden': True,
             'inbound': {'configProfileInboundUuid': 'i-a'}}
    cdn = {'uuid': 'h2', 'address': 'cdn-alice.example.com', 'port': 443, 'inbound': {'configProfileInboundUuid': 'i-cdn'}}
    dns = {'alice.example.com': {'104.21.0.1'}, 'cdn-alice.example.com': {'104.21.0.2'}}
    out, loose = M.Monitor.assign([n, n2], [alice, cdn], dns, {}, set())
    assert not loose and {h['address'] for h, _ in out['203.0.113.5']} == {'alice.example.com', 'cdn-alice.example.com'}


def test_votes_prefer_visible_host(tmp_path):
    from bot.store import Store
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't'})
    mon = M.Monitor(store, None, None, {1})
    sub = ck.sub_name(pid)
    n = {'uuid': 'n1', 'address': '203.0.113.5', 'isConnected': True, 'configProfile': {'activeInbounds': ['i-a', 'i-cdn']}}
    own = {'uuid': 'h1', 'address': '203.0.113.5', 'port': 443, 'isHidden': True, 'inbound': {'configProfileInboundUuid': 'i-a'}}
    cdn = {'uuid': 'h2', 'address': 'cdn-x.example.com', 'port': 443, 'inbound': {'configProfileInboundUuid': 'i-cdn'}}
    res = {1: [{'subName': sub, 'server': a, 'port': 443, 'online': ok, 'lastCheck': 1} for a, ok in
               [('203.0.113.5', False), ('cdn-x.example.com', True)]]}
    v = mon.votes(store.profile(pid), res, [n], [own, cdn], {})['203.0.113.5']
    assert v['fail'] == 0 and v['up'] == 1          # IP в бане и скрыт — нода жива через CDN


def _flap_rig(tmp_path, monkeypatch):
    import asyncio

    from bot import engine
    from bot.store import Store
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'mon_mode': 'notify'})
    mon = M.Monitor(store, None, None, {1})
    sent = []

    async def say(prof, text, markup=None, st=None, type_='', quiet=False):
        sent.append((type_, quiet, text))

    async def nodiag(prof, st):
        return ''
    mon.say, mon.diagnose_into = say, nodiag
    mon.track_block = lambda *a: None
    host = {'uuid': 'h1', 'address': '198.51.100.9', 'port': 443, 'remark': 'Обход', 'inbound': {'configProfileInboundUuid': 'x'}}

    class P:
        def __init__(self, *a):
            pass

        def call(self, m, path):
            return [] if path == '/api/nodes' else [host]

        def templates(self):
            return []
    monkeypatch.setattr(engine, 'Panel', P)
    monkeypatch.setattr(M, 'resolve_all', lambda names: {})
    sub = ck.sub_name(pid)
    clock = [100000.0]
    monkeypatch.setattr(M.time, 'time', lambda: clock[0])

    def cycle(ok):
        clock[0] += 300
        res = {c: [{'subName': sub, 'groupName': 'Обход', 'name': 'Обход', 'server': host['address'], 'port': 443,
                    'online': ok, 'lastCheck': 1}] for c in (1, 2)}
        mon.healthy = lambda r: True
        asyncio.run(mon.check_group(store.profile(pid), res))
    return cycle, sent


def test_up_needs_two_checks_and_flapping_goes_quiet(tmp_path, monkeypatch):
    cycle, sent = _flap_rig(tmp_path, monkeypatch)
    for _ in range(3):
        cycle(False)
    assert [s[0] for s in sent] == ['node.ru_down'] and 'без ноды' in sent[0][2]
    cycle(True)
    assert len(sent) == 1                             # одна удачная проверка — ещё не «снова доступна»
    cycle(False)
    cycle(True)
    cycle(True)
    assert [s[0] for s in sent] == ['node.ru_down', 'node.ru_up']
    for _ in range(2):                                # ещё два пропадания за сутки
        for _ in range(3):
            cycle(False)
        cycle(True)
        cycle(True)
    third = [s for s in sent if s[0] == 'node.ru_down'][2]
    assert not third[1] and 'мигает' in third[2]
    for _ in range(3):
        cycle(False)
    cycle(True)
    cycle(True)
    assert sent[-2][:2] == ('node.ru_down', True) and sent[-1][:2] == ('node.ru_up', True)  # дальше — только лента
