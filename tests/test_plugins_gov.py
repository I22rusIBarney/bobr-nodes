"""Пресет «Госсети РФ»: файл для ipset restore и свои адреса не блокируются."""
from bot import plugins


class R:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


class C:
    def get(self, url):
        return R('# comment\ncreate blacklist-v4 hash:net family inet\nadd blacklist-v4 109.120.180.0/22\n'
                 'add blacklist-v4 10.20.0.0/16\n203.0.113.0/24\n')


def test_gov_preset_parses_ipset_and_keeps_own():
    assert 'gov' in plugins.INGRESS_PRESETS
    got = plugins.fetch_preset('gov', C())
    assert got == ['10.20.0.0/16', '109.120.180.0/22', '203.0.113.0/24']
    assert plugins.fetch_preset('gov', C(), keep={'10.20.5.5'}) == ['109.120.180.0/22', '203.0.113.0/24']
