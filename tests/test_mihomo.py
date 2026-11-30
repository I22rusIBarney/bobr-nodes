"""Подписка для mihomo: балансировщики Xray JSON → группы url-test, хосты с шаблоном → настоящие серверы."""
import yaml

from bot import mihomo

BASE = """
proxies:
  - {name: "🇳🇱 Netherlands", type: vless, server: nl1.example.com, port: 443, uuid: U}
  - {name: "🇩🇪 Germany", type: vless, server: de1.example.com, port: 443, uuid: U}
  - {name: "🇪🇸 Seller", type: vless, server: placeholder.example.com, port: 443, uuid: U}
proxy-groups:
  - {name: "🛡️ VPN", type: select, proxies: ["⚡️ Авто", "🇳🇱 Netherlands", "🇩🇪 Germany", "🇪🇸 Seller"]}
  - {name: "⚡️ Авто", type: url-test, include-all: true, url: "https://www.gstatic.com/generate_204"}
rules: ["MATCH,🛡️ VPN"]
"""


def vless(tag, addr, net='xhttp', sec='reality', enc='none'):
    st = {'network': net, 'security': sec}
    if net == 'xhttp':
        st['xhttpSettings'] = {'path': '/p', 'mode': 'auto'}
    if sec == 'reality':
        st['realitySettings'] = {'serverName': 'shop.example.com', 'publicKey': 'PBK', 'shortId': 'ab', 'fingerprint': 'firefox'}
    else:
        st['tlsSettings'] = {'serverName': addr, 'alpn': ['h2', 'http/1.1'], 'fingerprint': 'firefox'}
    return {'tag': tag, 'protocol': 'vless', 'streamSettings': st,
            'settings': {'vnext': [{'address': addr, 'port': 443, 'users': [{'id': 'UID', 'encryption': enc, 'flow': 'xtls-rprx-vision'}]}]}}


CONFIGS = [
    {'remarks': '🇳🇱 Netherlands', 'outbounds': [vless('nl0', '1.2.3.4', enc='mlkem768x25519plus.native.0rtt.KEY'),
                                                vless('nl1', 'cdn-nl1.example.com', sec='tls'),
                                                {'tag': 'direct', 'protocol': 'freedom'}],
     'routing': {'balancers': [{'tag': 'Main_Balancer', 'selector': ['nl'], 'strategy': {'type': 'random'}}]}},
    {'remarks': '🇩🇪 Germany', 'outbounds': [vless('proxy', 'de1.example.com', net='raw', sec='tls')]},
    {'remarks': '🇪🇸 Seller', 'outbounds': [vless('proxy', '9.9.9.9', net='ws', sec='tls')]},
    {'remarks': '🇫🇮 Hidden only', 'outbounds': [{'tag': 'x', 'protocol': 'wireguard', 'settings': {'address': '1.1.1.1', 'port': 1}}]},
]


def test_merge():
    out, skipped = mihomo.merge(BASE, CONFIGS)
    cfg = yaml.safe_load(out)
    px = {p['name']: p for p in cfg['proxies']}
    groups = {g['name']: g for g in cfg['proxy-groups']}
    # балансировщик → группа с тем же именем, хоста-«балансировщика» среди прокси больше нет
    assert '🇳🇱 Netherlands' not in px and groups['🇳🇱 Netherlands']['type'] == 'url-test'
    m = groups['🇳🇱 Netherlands']['proxies']
    assert len(m) == 2 and px[m[0]]['encryption'].startswith('mlkem768') and px[m[0]]['reality-opts']['public-key'] == 'PBK'
    assert px[m[0]]['network'] == 'xhttp' and px[m[0]]['xhttp-opts']['path'] == '/p' and px[m[1]]['servername'] == 'cdn-nl1.example.com'
    # обычный хост — как у панели; хост с Xray JSON-шаблоном продавца — настоящий сервер
    assert px['🇩🇪 Germany']['server'] == 'de1.example.com'
    assert px['🇪🇸 Seller']['server'] == '9.9.9.9' and px['🇪🇸 Seller']['ws-opts']['path'] == '/'
    assert '🇳🇱 Netherlands' in groups['🛡️ VPN']['proxies'] and cfg['rules'] == ['MATCH,🛡️ VPN']
    assert any('wireguard' in s for s in skipped)


def test_merge_without_panel_yaml():
    out, _ = mihomo.merge('', CONFIGS[:2])
    cfg = yaml.safe_load(out)
    assert cfg['proxy-groups'][0]['name'] == '🇳🇱 Netherlands' and cfg['rules']


def test_hysteria2_salamander():
    ob = {'protocol': 'hysteria', 'settings': {'version': 2, 'address': 'h.example.com', 'port': 443},
          'streamSettings': {'network': 'hysteria', 'security': 'tls', 'tlsSettings': {'serverName': 'h.example.com'},
                             'hysteriaSettings': {'auth': 'PASS'}, 'finalmask': {'udp': [{'type': 'salamander', 'settings': {'password': 'OB'}}]}}}
    p = mihomo.outbound_to_proxy(ob, 'HY')
    assert p['type'] == 'hysteria2' and p['password'] == 'PASS' and p['obfs'] == 'salamander' and p['obfs-password'] == 'OB'


def test_country_groups_hidden_and_urltest():
    cfg = yaml.safe_load(mihomo.merge(BASE, CONFIGS)[0])
    g = {x['name']: x for x in cfg['proxy-groups']}['🇳🇱 Netherlands']
    assert g['hidden'] is True and g['type'] == 'url-test'  # скрыта в клиенте, внутри — меньший пинг


def test_skip_general_autoselect():
    base = BASE.replace('⚡️ Авто', '⚡️ АВТО-ВЫБОР')
    cfg = yaml.safe_load(mihomo.merge(base, CONFIGS, 'АВТО-ВЫБОР, NORMAL')[0])
    names = [g['name'] for g in cfg['proxy-groups']]
    assert '⚡️ АВТО-ВЫБОР' not in names and '⚡️ АВТО-ВЫБОР' not in cfg['proxy-groups'][0]['proxies']
    assert '🇳🇱 Netherlands' in cfg['proxy-groups'][0]['proxies']
    # хост-балансировщик продавца/общий с таким именем из Xray JSON тоже не превращается в группу
    auto = {'remarks': '🇪🇺 АВТО-ВЫБОР', 'outbounds': [vless('a', '5.5.5.5'), vless('b', '6.6.6.6')],
            'routing': {'balancers': [{'tag': 'B', 'selector': [''], 'strategy': {'type': 'leastPing'}}]}}
    cfg = yaml.safe_load(mihomo.merge(BASE, CONFIGS + [auto], 'АВТО-ВЫБОР')[0])
    assert not any('АВТО-ВЫБОР' in g['name'] for g in cfg['proxy-groups'])
    assert not any('5.5.5.5' == p.get('server') for p in cfg['proxies'])
