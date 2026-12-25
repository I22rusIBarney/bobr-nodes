"""Сайт-донор для REALITY: отбор настоящих сайтов среди соседей, запасной свой сайт, без известных брендов."""
import json
import subprocess

import pytest

from bot import donor, engine, xbridge, xenc

GOOD = {'ip': '203.0.113.7', 'name': 'www.garden-shop.com', 'code': 200, 'title': 'Garden shop', 'text': 'Plants and tools', 'words': 400,
        'links': 30, 'scripts': 2, 'size': 20000, 'hash': 'h1', 'free': False, 'ports': []}
OLD = {'age': 6 * donor.YEAR, 'mx': True, 'rank': 0}


def c(**kw):
    return {**GOOD, **kw}


class R:
    """Сервер: первый скан — своя /24, второй — соседние подсети; остальные команды — по таблице."""
    def __init__(self, *scans, **answers):
        self.scans, self.answers, self.cmds = list(scans), answers, []

    def run(self, cmd, timeout=0):
        self.cmds.append(cmd)
        if cmd.startswith(donor.MARK):
            return 0, ''.join('DONOR ' + json.dumps(x) + '\n' for x in (self.scans.pop(0) if self.scans else []))
        return 0, next((v for k, v in self.answers.items() if k in cmd), '')


def test_judge_rejects_stubs_and_other_vpns():
    assert donor.judge(GOOD) == ''
    bad = {'имя сервера': c(name='de1.speedy.net'), 'бренд': c(name='www.microsoft.com'), 'имя похоже': c(name='myvpn.net'),
           'про VPN': c(text='Быстрый ВПН для всех'), 'заглушка': c(title='Welcome to nginx!'), 'панель': c(title='Sign in · Grafana'),
           'порты': c(ports=[2222]), 'пустая': c(words=5, scripts=0), 'отвечает 403': c(code=403), 'не открывается': c(code=0)}
    for part, x in bad.items():
        assert part in donor.judge(x), (part, donor.judge(x))
    assert donor.judge(c(name='nl.shop.com')) and donor.judge(c(name='vds12345.host.ru')) and donor.judge(c(name='mail.shop.com'))
    assert donor.judge(c(name='shop.co.uk')) == '' and donor.judge(c(name='blog.shop.com')) == ''
    assert donor.judge(GOOD, own={'garden-shop.com'}) == 'свой домен'
    same = [c(name='a-one.com'), c(name='b-two.com')]
    assert 'шаблонная' in donor.judge(same[0], donor.twins_of(same))
    assert donor.twins_of([c(name='a.com'), c(name='www.a.com')]) == set()  # один сайт на двух именах — не шаблон


def test_find_prefers_living_site_and_goes_wider():
    know = {'www.garden-shop.com': OLD, 'fresh.com': {'age': 20 * 86400, 'mx': False, 'rank': 0}}.get
    r = R([c(name='fresh.com', words=3000, links=99, hash='h2'), GOOD])
    d = donor.find(r, '203.0.113.50', print, know=know, wide=lambda ip: pytest.fail('своей подсети хватило'))
    assert d['name'] == 'www.garden-shop.com' and d['solid'] and 'домену 6 лет' in d['about']
    # в своей подсети только молодой сайт — ищем шире, в соседней нашёлся настоящий
    r = R([c(name='fresh.com')], [c(ip='203.0.114.9')])
    assert donor.find(r, '203.0.113.50', print, know=know, wide=lambda ip: ['203.0.114'])['ip'] == '203.0.114.9'
    # нигде нет — сомнительный, с пометкой; занятый другой нодой не берём вовсе
    d = donor.find(R([c(name='fresh.com')]), '203.0.113.50', print, know=know, wide=lambda ip: [])
    assert d['name'] == 'fresh.com' and not d['solid']
    assert donor.find(R([GOOD]), '203.0.113.50', print, skip={'www.garden-shop.com'}, know=know, wide=lambda ip: []) is None


def test_facts_and_wide_nets():
    class Resp:
        def __init__(self, d):
            self.status_code, self.d = 200, d

        def json(self):
            return self.d

    def get(url, headers=None):
        assert 'shop.co.uk' in url and 'www' not in url
        return Resp({'events': [{'eventAction': 'registration', 'eventDate': '2015-02-03T00:00:00Z'}]} if 'rdap' in url else
                    {'Status': 0, 'Answer': [{'type': 15, 'data': '10 mx.shop.co.uk.'}]} if 'dns-query' in url else
                    {'ranks': [{'rank': 90000}, {'rank': 80000}]})
    f = donor.facts('www.shop.co.uk', get)
    assert f['age'] > 9 * donor.YEAR and f['mx'] is True and f['rank'] == 80000 and donor.solid(f)
    assert donor.solid({}) and not donor.solid({'mx': False, 'rank': 0, 'age': 86400})

    def ripe(url, params):
        return {'data': {'asns': ['1']}} if 'network-info' in url else {'data': {'prefixes': [
            {'prefix': '203.0.112.0/22'}, {'prefix': '10.0.0.0/24'}, {'prefix': '2001:db8::/32'}]}}
    assert donor.wide_nets('203.0.113.5', ripe) == ['203.0.112', '203.0.114', '203.0.115']


def test_scan_cmd_is_valid():
    cmd = donor.scan_cmd('203.0.113.50', ['203.0.113'], {"x'; rm -rf /"})
    assert subprocess.run(['bash', '-n', '-c', cmd]).returncode == 0 and 'rm -rf /;' not in cmd
    compile(donor.SCAN, 'scan', 'exec')


def test_bridge_never_falls_back_to_a_brand(monkeypatch):
    monkeypatch.setattr(donor, 'wide_nets', lambda ip: [])
    monkeypatch.setattr(donor.find, '__defaults__', (*donor.find.__defaults__[:-1], lambda ip: []))
    assert xbridge.find_sni(R([c(name='www.microsoft.com')]), '203.0.113.50', print) == ''
    assert not hasattr(xbridge, 'SNI_SUGGEST')


def test_xenc_own_site_when_no_neighbour(monkeypatch):
    class Panel:
        def call(self, m, path, body=None):
            return {'configProfiles': [{'config': xenc.profile_config('a', 'taken.com', 'P', 'a', 'none', False)}]} if 'profiles' in path else \
                [{'address': 'garden.mine.com'}, {'address': '9.9.9.9'}]
    found = {}
    monkeypatch.setattr(donor, 'find', lambda r, ip, log, **kw: found.update(kw) or found.get('d'))
    node = {'ip': '203.0.113.50', 'domain': 'studio.mine.com'}
    assert xenc.pick_sni(R(**{'BOBR_XENC-SELF': 'XS_OK'}), node, {}, Panel(), print) == ('studio.mine.com', '127.0.0.1:8443')
    assert found['skip'] == {'taken.com'} and found['own'] == {'garden.mine.com', 'studio.mine.com'}
    with pytest.raises(engine.StepError):   # ни соседа, ни своего сайта: ставить под чужой бренд не станем
        xenc.pick_sni(R(**{'BOBR_XENC-SELF': 'XS_LEFAIL\nlimit'}), node, {}, Panel(), print)
    found['d'] = {'name': 'small.com', 'solid': False, 'about': ''}
    assert xenc.pick_sni(R(**{'BOBR_XENC-SELF': 'XS_DOWN'}), node, {}, Panel(), print) == ('small.com', '')
    found['d'] = {'name': 'big.com', 'solid': True, 'about': 'x'}
    assert xenc.pick_sni(R(), node, {}, Panel(), print) == ('big.com', '')


def test_xenc_self_command_and_dest():
    from bot import decoy
    cmd = xenc.self_cmd('studio.mine.com', 'a@b.co', decoy.site('studio.mine.com'))
    assert subprocess.run(['bash', '-n', '-c', cmd]).returncode == 0
    cfg = xenc.profile_config('n', 'studio.mine.com', 'P', 'a', 'none', False, dest='127.0.0.1:8443')
    rs = cfg['inbounds'][0]['streamSettings']['realitySettings']
    assert rs['dest'] == '127.0.0.1:8443' and rs['serverNames'] == ['studio.mine.com']


def test_kvn_slang_is_vpn():
    from bot import donor
    for t in ('КВН от дяди Миши', 'Обход блокировок за 100 рублей'):
        assert donor.VPN_TEXT.search(t), t
    assert not donor.VPN_TEXT.search('Интернет-радио и новости города')


def test_free_subdomain_is_not_solid():
    """Поддомен общего сервиса: чужие возраст и рейтинг не засчитываются, сайт на своём домене — выше."""
    assert donor.shared_of('enterframe.isgood.host') == 'isgood.host' and donor.shared_of('a.b.duckdns.org') == 'duckdns.org'
    assert donor.shared_of('x.us.to') == 'us.to' and donor.shared_of('www.garden-shop.com') == '' == donor.shared_of('isgood.host')
    asked = []

    def know(name):
        asked.append(name)
        return {'age': 9 * donor.YEAR, 'mx': True, 'rank': 5}
    free = c(name='studio.isgood.host', ip='203.0.113.8', hash='h9')
    d = donor.find(R([free]), '203.0.113.50', print, know=know, wide=lambda ip: [])
    assert d['name'] == 'studio.isgood.host' and not d['solid'] and 'общего сервиса isgood.host' in d['about'] and not asked
    d = donor.find(R([free, GOOD]), '203.0.113.50', print, know=know, wide=lambda ip: [])
    assert d['name'] == GOOD['name'] and d['solid'] and d['more'] == []
    # сервиса нет в списке, но его поддомены — у трёх соседей
    crowd = [c(name=f'{n}.newfree.site', ip=f'203.0.113.{i}', hash=n) for i, n in enumerate(('studio', 'garden', 'bakery'), 10)]
    assert donor.crowds(crowd) == {'newfree.site'} and donor.crowds(crowd[:2]) == set()
    assert not donor.find(R(crowd), '203.0.113.50', print, know=know, wide=lambda ip: [])['solid']
