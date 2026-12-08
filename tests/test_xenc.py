"""Нода «только XHTTP + VLESS Encryption»: профиль, команда установки."""
import subprocess

from bot import engine, xenc


def test_profile_config_both():
    cfg = xenc.profile_config('cz1', 'shop.example.com', 'PRIV', 'abcd', engine.vless_decryption(), cdn=True)
    d, c = cfg['inbounds']
    assert d['port'] == 443 and d['streamSettings']['security'] == 'reality'
    assert d['streamSettings']['network'] == 'xhttp' and d['streamSettings']['realitySettings']['serverNames'] == ['shop.example.com']
    assert d['streamSettings']['realitySettings']['dest'] == 'shop.example.com:443'
    assert d['settings']['decryption'].startswith(engine.VLESS_ENC_PREFIX) and d['settings']['flow'] == 'xtls-rprx-vision'
    assert c['port'] == xenc.CDN_PORT and c['streamSettings']['security'] == 'tls' and c['tag'].startswith(engine.XHTTP_PREFIX)
    x = engine.xhttp_of(cfg)  # CDN-inbound находит та же логика, что у запасного XHTTP
    assert x and x['tag'] == c['tag'] and x['port'] == xenc.CDN_PORT
    assert d['streamSettings']['xhttpSettings']['path'] != c['streamSettings']['xhttpSettings']['path']


def test_profile_config_direct_only_keeps_paths():
    cfg = xenc.profile_config('cz1', 's.example.com', 'P', 'a', 'none', cdn=False, paths=('/aa', '/bb'))
    assert len(cfg['inbounds']) == 1 and cfg['inbounds'][0]['streamSettings']['xhttpSettings']['path'] == '/aa'


def test_install_cmd_is_valid_bash():
    for cdn in (True, False):
        cmd = xenc.install_cmd('cz1.example.com', 'SECRET', 2222, ['1.2.3.4'], cdn)
        assert subprocess.run(['bash', '-n', '-c', cmd]).returncode == 0
        assert ('openssl req' in cmd) == cdn and xenc.MARK in cmd


def test_net_tune_writes_sysctl(tmp_path):
    """Настройка сети — валидный bash и записывает BBR + fq (проверяем на подменённых путях)."""
    cmd = engine.NET_TUNE.replace('/etc/sysctl.d/', str(tmp_path) + '/').replace('sysctl -p', 'true').replace(
        'modprobe', 'true').replace('/proc/sys/net/ipv4/tcp_available_congestion_control', str(tmp_path / 'cc'))
    (tmp_path / 'cc').write_text('reno cubic bbr\n')
    assert subprocess.run(['bash', '-c', cmd], capture_output=True).returncode in (0, 1)
    conf = (tmp_path / '90-bobr-net.conf').read_text()
    assert 'tcp_congestion_control = bbr' in conf and 'default_qdisc = fq' in conf and 'tcp_fastopen = 3' in conf
    assert 'NET_TUNE' not in xenc.install_cmd('a.example.com', 'S', 2222, [], True) and '90-bobr-net.conf' in xenc.install_cmd('a.example.com', 'S', 2222, [], True)


def test_hy2_profile_and_install():
    cfg = xenc.hy2_profile('swe1', 'swe1.example.com', 'OBFS')
    assert len(cfg['inbounds']) == 1
    x = engine.hy2_of(cfg)
    assert x and x['obfs'] == 'OBFS' and x['port'] == engine.HY2_PORT
    certs = cfg['inbounds'][0]['streamSettings']['tlsSettings']['certificates']
    assert certs[0]['certificateFile'] == '/etc/letsencrypt/live/swe1.example.com/fullchain.pem'
    cmd = xenc.install_cmd('swe1.example.com', 'S', 2222, ['1.2.3.4'], False, hy2=True, email='a@b.c')
    assert subprocess.run(['bash', '-n', '-c', cmd]).returncode == 0
    assert 'certbot certonly' in cmd and '443/udp' in cmd and 'openssl req' not in cmd and '443/tcp' not in cmd


class FakePanel:
    def __init__(self):
        self.patches = []

    def call(self, method, path, body=None):
        if method == 'GET':
            return [{'uuid': 'hb', 'remark': 'SE', 'xrayJsonTemplateUuid': 'T', 'inbound': {'configProfileInboundUuid': 'D'}},
                    {'uuid': 'hd', 'remark': 'SE', 'inbound': {'configProfileInboundUuid': 'D'}},
                    {'uuid': 'hc', 'remark': 'SE ☁️', 'inbound': {'configProfileInboundUuid': 'C'}}]
        self.patches.append(body)


def test_tune_hosts_balancer_and_blocked():
    p = FakePanel()
    xenc.tune_hosts(p, {'host': {'mode': 'balancer', 'tags': ['SE', 'NORMAL']}, 'ip_blocked': True}, 'D', 'C', lambda t: None)
    assert {'uuid': 'hc', 'isHidden': True, 'tags': ['SE', 'NORMAL']} in p.patches
    assert {'uuid': 'hd', 'isHidden': True, 'tags': []} in p.patches
    assert not any(x.get('uuid') == 'hb' for x in p.patches)  # хост-балансировщик остаётся видимым
    p = FakePanel()
    xenc.tune_hosts(p, {'host': {'mode': 'simple'}}, 'D', 'C', lambda t: None)
    assert p.patches == []


def test_free_node_name():
    assert engine.free_node_name('nl1', {'de1'}) == 'nl1'
    assert engine.free_node_name('nl1', {'nl1'}) == 'nl1-2'
    assert engine.free_node_name('nl1', {'nl1', 'nl1-2'}) == 'nl1-3'
    long = 'x' * 30
    assert len(engine.free_node_name(long, {long})) <= 30


def test_installed_check_command():
    class R:
        def __init__(self, out):
            self.out, self.cmds = out, []

        def run(self, cmd, timeout=0):
            self.cmds.append(cmd)
            return 0, self.out
    r = R('XE_HAVE\n')
    assert xenc.installed(r) and '{{.Names}}' in r.cmds[0] and xenc.MARK in r.cmds[0]
    assert subprocess.run(['bash', '-n', '-c', r.cmds[0]]).returncode == 0
    r = R('')
    assert not xenc.installed(r, hy2=True, domain='a.example.com') and 'letsencrypt/live/a.example.com' in r.cmds[0]


def test_xhttp_on_hy2_only_node_takes_hy2_cert():
    """Нода «только Hysteria2»: основного TCP-входа нет — XHTTP берёт сертификат Let's Encrypt у inbound Hysteria2."""
    from bot import engine
    cfg = xenc.hy2_profile('Latvia', 'lv.ex.com', 'salt')
    out = engine.add_xhttp(cfg, engine.XHTTP_PORT)
    hy, xh = engine.hy2_of(out), engine.xhttp_of(out)
    assert hy and xh and xh['port'] == engine.XHTTP_PORT and xh['tag'] == 'XHTTP-SOLO-Latvia'
    ib = next(i for i in out['inbounds'] if i['tag'] == xh['tag'])
    certs = ib['streamSettings']['tlsSettings']['certificates']
    assert certs[0]['certificateFile'] == '/etc/letsencrypt/live/lv.ex.com/fullchain.pem'
    assert 'quic' not in ib['sniffing']['destOverride']
    again = engine.add_hy2(out, engine.HY2_PORT, 'salt')   # Hysteria2 переприменяется на месте, без HY2-HY2-…
    assert [i['tag'] for i in again['inbounds']] == ['XHTTP-SOLO-Latvia', 'HY2-SOLO-Latvia']
    assert engine.hy2_of(again)['obfs'] == 'salt'


def test_xhttp_on_own_hy2_profile_without_prefix():
    """Свой профиль с Hysteria2 (тег без HY2-, как «Hy2slv»): вход узнаётся по протоколу, сертификат берётся у него."""
    from bot import engine
    cfg = {'inbounds': [{'tag': 'Hy2slv', 'port': 443, 'protocol': 'hysteria', 'streamSettings': {
        'network': 'hysteria', 'security': 'tls', 'tlsSettings': {'certificates': [{'certificateFile': '/c/f.pem', 'keyFile': '/c/k.pem'}]}}}]}
    out = engine.apply_extras(cfg, {'xhttp': {}})
    assert [(i['tag'], i['port']) for i in out['inbounds']] == [('Hy2slv', 443), ('XHTTP-Hy2slv', engine.XHTTP_PORT)]
    assert out['inbounds'][1]['streamSettings']['tlsSettings']['certificates'][0]['certificateFile'] == '/c/f.pem'


def test_xhttp_error_lists_inbounds():
    from bot import engine
    cfg = {'inbounds': [{'tag': 'VL', 'protocol': 'vless', 'streamSettings': {'network': 'raw', 'security': 'reality'}}]}
    try:
        engine.add_xhttp(cfg)
    except engine.StepError as e:
        assert 'VL (vless/raw/reality)' in str(e)
    else:
        raise AssertionError('без сертификата XHTTP не ставится')
