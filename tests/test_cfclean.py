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
