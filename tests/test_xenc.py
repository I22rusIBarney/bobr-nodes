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
