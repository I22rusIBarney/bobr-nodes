"""Советник: что предложить (мосты из России, отпечатки, приманки, Xray) и страна входа по IP."""
from bot import advisor, banlab, engine
from bot import xbridge as xb
from bot.store import Store


def profiles_with(exit_xhttp: bool, bridge_net: str = 'tcp', proto: str = 'vless'):
    exit_cfg = {'inbounds': [{'tag': 'Vision-NV', 'protocol': 'vless'}]}
    exit_in = [{'uuid': 'i-main', 'tag': 'Vision-NV'}]
    if exit_xhttp:
        exit_cfg['inbounds'].append({'tag': 'XHTTP-Vision-NV', 'port': 2083, 'protocol': 'vless', 'settings': {'decryption': 'none'},
                                     'streamSettings': {'network': 'xhttp', 'xhttpSettings': {'path': '/a'}}})
        exit_in.append({'uuid': 'i-xh', 'tag': 'XHTTP-Vision-NV'})
    ob = {'tag': xb.OUT_TAG, 'protocol': proto, 'streamSettings': {'network': bridge_net}}
    return {'p-exit': {'uuid': 'p-exit', 'inbounds': exit_in, 'config': exit_cfg},
            'p-br': {'uuid': 'p-br', 'inbounds': [], 'config': {'outbounds': [ob]}}}


NODES = {'exit': {'uuid': 'exit', 'name': 'Sweden', 'configProfile': {'activeConfigProfileUuid': 'p-exit',
                                                                       'activeInbounds': ['i-main', 'i-xh']}}}
RELAY = {'id': 7, 'mode': 'xray', 'status': 'ok', 'made': {'profile': 'p-br'}, 'node_uuid': 'exit', 'ip': '203.0.113.5',
         'remark': 'RU ⇄', 'country': 'RU'}


def test_bridge_recs_only_for_russian_entries():
    r = advisor.bridge_recs([RELAY], NODES, profiles_with(False), {'exit'})
    assert len(r) == 1 and r[0]['need_exit'] and not r[0]['blocked'] and 'XHTTP' in r[0]['title']
    assert advisor.bridge_recs([RELAY], NODES, profiles_with(False), set())[0]['blocked']          # без SSH к выходу
    assert not advisor.bridge_recs([RELAY], NODES, profiles_with(True, 'xhttp'), {'exit'})  # уже через XHTTP
    r = advisor.bridge_recs([RELAY], NODES, profiles_with(True), {'exit'})
    assert r and not r[0]['need_exit']                                                            # XHTTP на выходе есть
    assert 'Shadowsocks' in advisor.bridge_recs([RELAY], NODES, profiles_with(True, '', 'shadowsocks'), {'exit'})[0]['why']
    assert not advisor.bridge_recs([{**RELAY, 'country': 'DE'}], NODES, profiles_with(False), {'exit'})   # Европа — ТСПУ нет
    assert not advisor.bridge_recs([{**RELAY, 'status': 'failed'}], NODES, profiles_with(False), {'exit'})


def test_fp_decoy_xray_recs():
    hosts = [{'uuid': 'a', 'fingerprint': 'chrome', 'remark': 'A'}, {'uuid': 'b', 'fingerprint': 'firefox'},
             {'uuid': 'c', 'fingerprint': 'safari'}, {'uuid': 'seller', 'fingerprint': 'chrome'},
             {'uuid': 'hy', 'fingerprint': 'chrome', 'inbound': {'configProfileInboundUuid': 'i-hy'}}]
    r = advisor.fp_rec(hosts, {'a', 'b', 'c', 'hy'}, {'i-hy'})
    assert r['hosts'] == ['a', 'c'] and 'chrome, safari' in r['why']                              # продавцы и Hysteria2 — нет
    assert advisor.fp_rec(hosts, {'b'}, set()) is None
    assert advisor.decoy_rec([]) is None and advisor.decoy_rec([{'uuid': 'n', 'name': 'N'}])['nodes'] == ['n']
    assert advisor.xray_old('26.3.27') and advisor.xray_old('Xray 26.10.20') and not advisor.xray_old('26.10.21')
    assert not advisor.xray_old('') and not advisor.xray_old('26.11.9')
    rel = [{'tag': 'v26.11.20', 'pre': True}, {'tag': 'v26.11.9', 'pre': False}, {'tag': 'v26.10.31', 'pre': False}, {'tag': 'v26.3.27', 'pre': False}]
    assert advisor.xray_target(rel) == 'v26.11.9' and advisor.xray_target(rel[-1:]) == ''
    x = advisor.xray_rec([{'uuid': 'n', 'name': 'N'}], '')
    assert x['blocked'] and advisor.xray_rec([], 'v26.11.9') is None
    kinds = [r['kind'] for r in advisor.sort_recs([x, None, r, advisor.decoy_rec([{'uuid': 'n', 'name': 'N'}])])]
    assert kinds == ['fp', 'decoy', 'xray']


def test_country_of_cached(tmp_path):
    store = Store(tmp_path / 'db.sqlite')
    calls = []

    def get(url, params):
        calls.append(params['resource'])
        return {'data': {'located_resources': [{'locations': [{'country': 'ru', 'covered_percentage': 90},
                                                              {'country': 'DE', 'covered_percentage': 10}]}]}}
    assert banlab.country_of(store, '5.255.255.5', get) == 'RU'
    assert banlab.country_of(store, '5.255.255.5', get) == 'RU' and calls == ['5.255.255.5']   # второй раз — из кэша
    assert banlab.country_of(store, '10.0.0.1', get) == ''                                    # не публичный


def test_ru_entry_detected_from_country():
    assert xb.is_ru({'country': 'ru '}) and not xb.is_ru({'country': ''}) and not xb.is_ru({})
    assert engine.FP == 'firefox'


def test_every_kind_has_place():
    """Совет, которого нет в ORDER, раньше ронял все советы группы."""
    import inspect
    import re
    kinds = set(re.findall(r"'kind': '(\w+)'", inspect.getsource(advisor)))
    assert kinds == set(advisor.ORDER)
    fb = advisor.fallback_rec([{'uuid': 't', 'name': 'Авто'}])
    assert [r['kind'] for r in advisor.sort_recs([{'kind': 'provider'}, None, {'kind': 'new'}, fb, {'kind': 'join'}])] == ['join', 'fallback', 'provider', 'new']
