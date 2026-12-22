from bot import naming


def test_auto_names_skip_used_and_existing():
    names = naming.auto_names('{cc}{n}', 'example.com', 'de', 3, used={'de1.example.com'},
                              exists=lambda d: d == 'de3.example.com')
    assert names == ['de2.example.com', 'de4.example.com', 'de5.example.com']


def test_pattern_rules():
    assert naming.check_pattern('{cc}{n}', 'example.com') is None
    assert 'vpn' in naming.check_pattern('vpn-{n}', 'example.com')
    assert 'vpn' in naming.check_pattern('{cc}{n}', 'vpn.example.com')
    assert '{n}' in naming.check_pattern('{cc}', 'example.com')
    assert naming.check_pattern('{cc}_{n}', 'example.com')  # подчёркивание в DNS-имени нельзя


def test_node_name_and_os():
    assert naming.node_name('de1.example.com') == 'de1'
    assert len(naming.node_name('a.example.com')) >= 3
    assert naming.pick_os(['win2022', 'debian12', 'ubuntu2204']) == 'debian12'
    assert naming.pick_os(['ubuntu-24.04', 'debian12']) == 'ubuntu-24.04'
    assert naming.pick_os(['win2022']) is None


def test_cc_for_odd_location_codes():
    assert naming.cc_of('nl') == 'nl'
    assert naming.cc_of('de-fra1') == 'defra'


def test_word_names_and_spread():
    import random
    rng = random.Random(1)
    ns = naming.auto_names('{word}', 'example.com', 'de', 5, used=set(), rng=rng)
    assert len(set(ns)) == 5 and all(n.split('.')[0] in naming.WORDS for n in ns)
    full = {f'{w}.example.com' for w in naming.WORDS}
    assert '-' in naming.auto_names('{word}', 'example.com', 'de', 1, used=full, rng=rng)[0]  # слова кончились — пары
    assert naming.check_pattern('{word}', 'example.com') is None and naming.check_pattern('node', 'example.com')
    assert naming.spread(['a.com', 'b.com'], {'x.a.com', 'y.a.com'}, 3) == ['b.com', 'b.com', 'a.com']


def test_modernize_once_and_keeps_custom(tmp_path):
    from bot.store import Store
    s = Store(str(tmp_path / 'b.db'))
    a, b = s.save_profile({'name': 'a', 'name_pattern': '{cc}{n}'}), s.save_profile({'name': 'b', 'name_pattern': 'x{n}'})
    assert naming.modernize(s) == 1 and s.profile(a)['name_pattern'] == '{word}' and s.profile(b)['name_pattern'] == 'x{n}'
    s.save_profile({**s.profile(a), 'name_pattern': '{cc}{n}'})   # вернули прежний — больше не трогаем
    assert naming.modernize(s) == 0 and s.profile(a)['name_pattern'] == '{cc}{n}'
