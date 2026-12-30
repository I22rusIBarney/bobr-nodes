"""Чистка Cloudflare: что бот считает лишним среди A-записей."""
from bot import cfclean


def rec(i, name, ip, bot=True, proxied=False):
    return {'id': i, 'type': 'A', 'name': name, 'content': ip, 'comment': 'nv-deploy' if bot else '', 'proxied': proxied}


NODES = [{'uuid': 'u1', 'address': 'de1.ex.com'}, {'uuid': 'u2', 'address': 'nl1.ex.com'}, {'uuid': 'u3', 'address': '9.9.9.9'}]
JOBS = {'de1.ex.com': {'ip': '1.1.1.1'}, 'nl1.ex.com': {'ip': '2.2.2.2'}}


def test_expected_map():
    exp, live = cfclean.expected_map(NODES, JOBS, {'u1': ['1.1.1.2']})
    assert exp == {'de1.ex.com': '1.1.1.1', 'cdn-de1.ex.com': '1.1.1.1', 'nl1.ex.com': '2.2.2.2', 'cdn-nl1.ex.com': '2.2.2.2'}
    assert live == {'1.1.1.1', '1.1.1.2', '2.2.2.2', '9.9.9.9'}


def plan(recs, alive=None, bot_only=False):
    exp, live = cfclean.expected_map(NODES, JOBS, {'u1': ['1.1.1.2']})
    zones = {'z': recs}
    assert set(alive or {}) <= cfclean.probe_targets(zones, exp, live) | set(alive or {})
    return {x['name']: x for x in cfclean.plan(zones, exp, live, alive or {}, bot_only)}


def test_node_domain_duplicates_keep_server_ip():
    p = plan([rec('a', 'de1.ex.com', '1.1.1.1'), rec('b', 'de1.ex.com', '5.5.5.5'), rec('c', 'de1.ex.com', '6.6.6.6', bot=False)])
    it = p['de1.ex.com']
    assert it['kind'] == 'dupe' and it['keep'] == ['1.1.1.1'] and {d['id'] for d in it['drop']} == {'b', 'c'} and it['default']


def test_node_domain_wrong_ip_is_fixed():
    p = plan([rec('a', 'nl1.ex.com', '5.5.5.5'), rec('b', 'nl1.ex.com', '6.6.6.6')])
    assert p['nl1.ex.com']['kind'] == 'fix' and p['nl1.ex.com']['set'] == '2.2.2.2'


def test_clean_domain_untouched_and_twins():
    p = plan([rec('a', 'de1.ex.com', '1.1.1.1'), rec('b', 'nl1.ex.com', '2.2.2.2'), rec('c', 'nl1.ex.com', '2.2.2.2')])
    assert 'de1.ex.com' not in p
    assert p['nl1.ex.com']['kind'] == 'dupe' and [d['id'] for d in p['nl1.ex.com']['drop']] == ['c']


def test_tenant_does_not_touch_foreign_records():
    p = plan([rec('a', 'de1.ex.com', '1.1.1.1'), rec('c', 'de1.ex.com', '6.6.6.6', bot=False)], bot_only=True)
    assert p['de1.ex.com']['kind'] == 'unclear' and not p['de1.ex.com']['drop']


def test_unknown_name_drops_only_dead_non_group_ips():
    p = plan([rec('a', 'old.ex.com', '1.1.1.2'), rec('b', 'old.ex.com', '7.7.7.7'), rec('c', 'old.ex.com', '8.8.8.8')],
             alive={'7.7.7.7': False, '8.8.8.8': True})
    it = p['old.ex.com']
    assert it['kind'] == 'dupe' and [d['ip'] for d in it['drop']] == ['7.7.7.7'] and set(it['keep']) == {'1.1.1.2', '8.8.8.8'}


def test_unknown_name_ambiguous_is_only_shown():
    p = plan([rec('a', 'x.ex.com', '7.7.7.7'), rec('b', 'x.ex.com', '8.8.8.8')], alive={'7.7.7.7': True, '8.8.8.8': True})
    assert p['x.ex.com']['kind'] == 'unclear'


def test_stale_bot_record_offered_unchecked():
    p = plan([rec('a', 'gone.ex.com', '7.7.7.7'), rec('b', 'site.ex.com', '7.7.7.8', bot=False)],
             alive={'7.7.7.7': False, '7.7.7.8': False})
    assert p['gone.ex.com']['kind'] == 'stale' and not p['gone.ex.com']['default']
    assert 'site.ex.com' not in p  # чужая одиночная запись — не наше дело


def test_apply_runs_only_selected_and_never_unclear():
    calls = []

    class CF:
        def delete_record(self, z, rid):
            calls.append(('del', rid))

        def upsert_a(self, name, ip, log, proxied=False):
            calls.append(('set', name, ip))
    p = plan([rec('a', 'de1.ex.com', '1.1.1.1'), rec('b', 'de1.ex.com', '5.5.5.5'),
              rec('c', 'nl1.ex.com', '5.5.5.5'), rec('d', 'x.ex.com', '7.7.7.7'), rec('e', 'x.ex.com', '8.8.8.8')],
             alive={'7.7.7.7': True, '8.8.8.8': True})
    res = cfclean.apply(CF(), list(p.values()), {'de1.ex.com', 'nl1.ex.com', 'x.ex.com'}, lambda s: None)
    assert calls == [('set', 'nl1.ex.com', '2.2.2.2'), ('del', 'b')] or sorted(calls) == sorted([('set', 'nl1.ex.com', '2.2.2.2'), ('del', 'b')])
    assert res == {'deleted': 1, 'fixed': 1}


# ── имена, которых нет в панели ──

def plan2(recs, used, alive=None, bot_only=False, known=None, named=()):
    exp, live = cfclean.expected_map(NODES, JOBS, {'u1': ['1.1.1.2']})
    return {x['name']: x for x in cfclean.plan({'z': recs}, exp, live, alive or {}, bot_only, used, known or {}, set(named))}


USED = {'de1.ex.com', 'nl1.ex.com', 'cdn-nl1.ex.com'}


def test_unused_names_after_reinstall_with_new_domain():
    p = plan2([rec('a', 'de1.ex.com', '1.1.1.1'), rec('b', 'ee1.ex.com', '1.1.1.1'), rec('c', 'cdn-ee1.ex.com', '6.6.6.6', proxied=True),
               rec('d', 'cdn-nl1.ex.com', '2.2.2.2', proxied=True)], USED, {'6.6.6.6': True}, known={'1.1.1.1': 'Germany'}, named=['ee1.ex.com'])
    assert set(p) == {'ee1.ex.com', 'cdn-ee1.ex.com'}   # cdn на давно чужом живом адресе — тоже: имя давал бот
    assert all(x['kind'] == 'unused' and x['auto'] for x in p.values()) and 'Germany' in p['ee1.ex.com']['why']


def test_unused_foreign_records_never_auto():
    p = plan2([rec('a', 'blog.ex.com', '1.1.1.1', bot=False), rec('b', 'mail.ex.com', '7.7.7.7', bot=False), rec('c', 'x.ex.com', '8.8.8.8')],
              USED, {'8.8.8.8': True})
    assert set(p) == {'blog.ex.com'} and not p['blog.ex.com']['auto'] and not p['blog.ex.com']['default']
    assert not plan2([rec('a', 'blog.ex.com', '1.1.1.1', bot=False)], USED, bot_only=True)


def test_unused_needs_readable_panel_and_keeps_entry_names():
    assert not plan2([rec('b', 'ee1.ex.com', '1.1.1.1')], None)
    assert not plan2([rec('b', 'de1-2.ex.com', '1.1.1.2')], USED)   # вход живой ноды — имя в её сертификате


def test_config_names_ignore_certificates_but_keep_outbounds():
    cfg = {'inbounds': [{'streamSettings': {'realitySettings': {'serverNames': ['old.ex.com'], 'target': 'site.ex.com:443'},
                                            'tlsSettings': {'certificates': [{'certificateFile': '/etc/letsencrypt/live/old2.ex.com/a.pem'}]}}}],
           'outbounds': [{'settings': {'vnext': [{'address': 'exit.ex.com'}]}}]}
    assert cfclean.config_names(cfg) == {'site.ex.com', 'exit.ex.com'}


def test_spare_names_keep_used_and_new():
    from bot import engine
    got = engine.spare_names([{'address': 'ee1.ex.com'}], [{'address': 'ee1.ex.com'}, {'address': 'cdn-ee1.ex.com'}, {'address': 'all.ex.com'}],
                             [{'address': 'de1.ex.com'}], [{'address': 'all.ex.com', 'sni': ''}], '')
    assert got == {'ee1.ex.com', 'cdn-ee1.ex.com', 'cdn-all.ex.com'}
    assert not engine.spare_names([{'address': 'ee1.ex.com'}], [], [], [], '', ('ee1.ex.com', 'cdn-ee1.ex.com'))


def test_drop_name_bot_records_and_server_ip():
    from bot import engine
    cf = engine.Cloudflare('t')
    cf.zones = {'ex.com': 'z'}
    rows = [rec('a', 'cdn-ee1.ex.com', '6.6.6.6'), rec('b', 'cdn-ee1.ex.com', '1.1.1.1', bot=False), rec('c', 'cdn-ee1.ex.com', '9.9.9.8', bot=False)]
    gone, rules = [], []
    cf.call = lambda m, path, body=None: rows if m == 'GET' else gone.append(path.rsplit('/', 1)[1])
    cf.xhttp_rules = lambda host, port, log, add=True: rules.append((host, add))
    assert cf.drop_name('cdn-ee1.ex.com', {'1.1.1.1'}, print) == 2
    assert gone == ['a', 'b'] and rules == [('cdn-ee1.ex.com', False)]


def test_watch_deletes_on_second_look_and_restores(tmp_path, monkeypatch):
    import asyncio
    from bot import services
    from bot.store import Store
    st = Store(str(tmp_path / 'b.db'))
    pid = st.save_profile({'name': 'G', 'panel_url': 'https://p.ex.com', 'panel_token': 't', 'cf_token': 'c'})
    gone, sent, made = [], [], []

    class CF:
        def delete_record(self, z, rid):
            gone.append(rid)

        def xhttp_rules(self, *a, **k):
            pass

        def records(self, name):
            return []

        def upsert_a(self, name, ip, log, proxied=False):
            made.append((name, ip, proxied))

    class N:
        async def emit(self, typ, text, prof):
            sent.append((typ, text))
    it = plan2([rec('c', 'cdn-ee1.ex.com', '6.6.6.6', proxied=True), rec('s', 'blog.ex.com', '1.1.1.1', bot=False)], USED, named=['ee1.ex.com'])
    ctx = {'cf': CF(), 'blocked': ''}

    async def look(*a):
        return ctx, list(it.values())
    monkeypatch.setattr(cfclean, 'look', look)
    monkeypatch.setattr(services, 'cf_for', lambda s, p: CF())
    w = cfclean.Watch(st, N(), [1], {})
    prof = st.profile(pid)
    assert asyncio.run(w.one(prof)) == [] and not gone   # первый раз — только запомнил
    s = cfclean.load(st, pid)
    cfclean.save(st, pid, seen={k: v - cfclean.SURE_AFTER for k, v in s['seen'].items()})
    ctx['blocked'] = 'Другая'
    assert asyncio.run(w.one(prof)) == [] and not gone   # панель с тем же Cloudflare не прочиталась
    ctx['blocked'] = ''
    assert [x['name'] for x in asyncio.run(w.one(prof))] == ['cdn-ee1.ex.com']
    assert gone == ['c'] and sent[0][0] == 'node.dns'
    s = cfclean.restore(st, prof, 'cdn-ee1.ex.com', print)
    assert made == [('cdn-ee1.ex.com', '6.6.6.6', True)] and s['keep'] == ['cdn-ee1.ex.com'] and s['log'][0]['back']
    cfclean.save(st, pid, on=False)
    assert asyncio.run(w.one(prof)) == []


def test_collect_reads_panel_and_marks_unused(tmp_path, monkeypatch):
    import asyncio
    from bot import engine, services
    from bot.store import Store
    st = Store(str(tmp_path / 'b.db'))
    pid = st.save_profile({'name': 'G', 'panel_url': 'https://p.ex.com', 'panel_token': 't', 'cf_token': 'c'})
    for dom, ip in (('ee1.ex.com', '1.1.1.1'), ('pine.ex.com', '1.1.1.1')):
        j = st.add_job('x' + dom, pid, 1, {'domain': dom, 'ip': ip})
        st.update_job(j, status='done')
    PANEL = {'/api/nodes': [{'uuid': 'n', 'name': 'Estonia', 'address': 'pine.ex.com', 'configProfile': {'activeConfigProfileUuid': 'c1'}}],
             '/api/hosts': [{'address': 'pine.ex.com', 'remark': 'ee1.ex.com', 'sni': ''}],
             '/api/config-profiles': {'configProfiles': [{'uuid': 'c1', 'config': {}}]}, '/api/subscription-templates': {'templates': []}}
    monkeypatch.setattr(engine.Panel, '__init__', lambda self, *a, **k: None)
    monkeypatch.setattr(engine.Panel, 'call', lambda self, m, path, body=None: PANEL[path])

    class CF:
        zones = {'ex.com': 'z'}

        def zone_for(self, d):
            return 'z'

        def zone_a_records(self, z):
            return [rec('a', 'pine.ex.com', '1.1.1.1'), rec('b', 'ee1.ex.com', '1.1.1.1'), rec('c', 'cdn-ee1.ex.com', '6.6.6.6'),
                    rec('d', 'p.ex.com', '1.1.1.1', bot=False)]
    monkeypatch.setattr(services, 'cf_for', lambda s, p: CF())

    async def probe(ips, timeout=4):
        return {ip: True for ip in ips}
    monkeypatch.setattr(cfclean, 'probe', probe)
    c, items = asyncio.run(cfclean.look(st, st.profile(pid), {}, False))
    assert {x['name'] for x in items} == {'ee1.ex.com', 'cdn-ee1.ex.com'} and all(x['auto'] for x in items)


def test_cdn_without_cloud_is_fixed():
    p = plan2([rec('a', 'cdn-nl1.ex.com', '2.2.2.2', proxied=False)], USED)
    it = p['cdn-nl1.ex.com']
    assert it['kind'] == 'fix' and it['set'] == '2.2.2.2' and it['proxied'] and it['cloud']
    assert not plan2([rec('a', 'cdn-nl1.ex.com', '2.2.2.2', proxied=True)], USED)
