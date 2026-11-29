"""Запасной XHTTP с VLESS Encryption + Vision: свой вариант профиля, ключ сохраняется, клиентская строка — как у панели."""
from bot import engine

BASE = {'inbounds': [{'tag': 'Vision-NV', 'port': 443, 'protocol': 'vless', 'settings': {'clients': []},
                      'streamSettings': {'network': 'raw', 'security': 'tls', 'tlsSettings': {
                          'certificates': [{'certificateFile': '/c/fullchain.pem', 'keyFile': '/c/privkey.pem'}]}}}],
        'outbounds': [{'tag': 'DIRECT', 'protocol': 'freedom'}]}


def test_xhttp_with_encryption():
    plain = engine.apply_extras(BASE, {'xhttp': {'port': 2083}})
    assert engine.xhttp_of(plain)['decryption'] == 'none' and engine.features_of(plain) == {'xhttp'}
    enc = engine.apply_extras(BASE, {'xhttp': {'port': 2083}, 'xenc': {}})
    x = engine.xhttp_of(enc)
    assert x['decryption'].startswith(engine.VLESS_ENC_PREFIX) and x['flow'] == 'xtls-rprx-vision'
    assert engine.features_of(enc) == {'xhttp', 'xenc'}
    again = engine.apply_extras(enc, {'xhttp': {'port': 2083}, 'xenc': {}})          # повтор — тот же ключ и путь
    assert engine.xhttp_of(again)['decryption'] == x['decryption'] and engine.xhttp_of(again)['path'] == x['path']
    assert engine.variant('NV Vision', ['Vision-NV'], {'xhttp', 'xenc'})[0] == 'NV Vision XHTTP Enc'
    assert engine.variant('NV Vision XHTTP Enc', ['Vision-NV-XH-XE'], {'xhttp'}) == ('NV Vision XHTTP', {'Vision-NV-XH-XE': 'Vision-NV-XH'})
    assert 'нет шифрования' in engine.extras_problem(plain, {'xhttp': {}, 'xenc': {}}, 'P')


def test_encryption_string_like_panel():
    dec = engine.vless_decryption()
    enc = engine.vless_encryption(dec)
    assert enc.startswith('mlkem768x25519plus.native.0rtt.') and len(enc.split('.')[-1]) == 43
    assert engine.vless_encryption(dec.replace('.600s.', '.0s.')).startswith('mlkem768x25519plus.native.1rtt.')
    padded = dec.replace('.600s.', '.600s.100-111-1111.75-0-111.')
    assert engine.vless_encryption(padded) == enc.replace('.0rtt.', '.0rtt.100-111-1111.75-0-111.')
    assert engine.vless_encryption('none') is None and engine.vless_encryption('aes.native.600s.x') is None


def test_register_log_with_extras_without_domains():
    """Новый общий профиль с XHTTP/Hysteria2: строка в логе не падает на дополнениях без списка доменов."""
    class P(engine.Panel):
        def __init__(self):
            self.made = None

        def call(self, m, path, body=None):
            if (m, path) == ('GET', '/api/config-profiles'):
                return {'configProfiles': []}
            if (m, path) == ('POST', '/api/config-profiles'):
                self.made = body
                return {'uuid': 'p', 'name': body['name'], 'config': body['config'],
                        'inbounds': [{'uuid': 'i-' + i['tag'], 'tag': i['tag']} for i in body['config']['inbounds']]}
            raise AssertionError((m, path))

        def attach(self, *a, **k):
            return 'n'
    pn, log = P(), []
    prof = pn.register({'domain': 'a.example.com'}, BASE, [], 2222, log.append, {'xhttp': {'port': 2083, 'mode': 'direct'}, 'xenc': {}})
    assert prof['name'].endswith('XHTTP Enc') and any('создан' in t for t in log)
