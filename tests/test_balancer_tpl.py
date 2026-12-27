"""Шаблон балансировщика страны — копия эталона по NORMAL: одна группа инжекта, без повторов тегов."""
from bot import engine

NORMAL = {'routing': {'balancers': [{'tag': 'Main_Balancer', 'selector': ['normal'], 'strategy': {'type': 'random'}}]},
          'remnawave': {'injectHosts': [{'selector': {'type': 'tagRegex', 'pattern': '^NORMAL$'}, 'tagPrefix': 'normal', 'selectFrom': 'ALL'}]},
          'burstObservatory': {'subjectSelector': ['normal']}}
CDN2 = {'routing': {'balancers': [{'tag': 'Main_Balancer', 'selector': ['main']}, {'tag': 'CDN_Balancer', 'selector': ['cdn']}]},
        'remnawave': {'injectHosts': [{'selector': {'type': 'tagRegex', 'pattern': '^MAIN$'}, 'tagPrefix': 'main'},
                                      {'selector': {'type': 'tagRegex', 'pattern': '^CDNX$'}, 'tagPrefix': 'cdn'}]},
        'burstObservatory': {'subjectSelector': ['main', 'cdn']}}


def test_copy_from_normal():
    t = engine.make_balancer_template(NORMAL, 'NL')
    assert t['remnawave']['injectHosts'] == [{'selector': {'type': 'tagRegex', 'pattern': '^NL$'}, 'tagPrefix': 'nl', 'selectFrom': 'ALL'}]
    assert t['routing']['balancers'][0]['selector'] == ['nl'] and t['burstObservatory']['subjectSelector'] == ['nl']
    assert NORMAL['remnawave']['injectHosts'][0]['tagPrefix'] == 'normal'  # эталон не меняется


def test_two_groups_collapse_and_broken_detect():
    t = engine.make_balancer_template(CDN2, 'NL')
    assert len(t['remnawave']['injectHosts']) == 1 and t['burstObservatory']['subjectSelector'] == ['nl']
    assert not engine.balancer_broken(t)
    bad = {'remnawave': {'injectHosts': [{'tagPrefix': 'nl'}, {'tagPrefix': 'nl'}]}}
    assert engine.balancer_broken(bad)


def test_base_prefers_normal():
    xray = [{'uuid': 'a', 'name': 'cdn', 'templateJson': CDN2}, {'uuid': 'b', 'name': 'Balancer Normal', 'templateJson': NORMAL}]
    assert engine.balancer_base(xray)['uuid'] == 'b'


def test_fallback():
    t = engine.make_balancer_template(NORMAL, 'NL')                       # новые страны — сразу с запасным путём
    assert t['routing']['balancers'][0]['fallbackTag'] == 'nl' and 'fallbackTag' not in NORMAL['routing']['balancers'][0]
    assert engine.with_fallback(t) is None                                 # второй раз делать нечего
    assert engine.make_balancer_template(t, 'SE')['routing']['balancers'][0]['fallbackTag'] == 'se'
    two = engine.with_fallback(CDN2)
    assert [b['fallbackTag'] for b in two['routing']['balancers']] == ['main', 'cdn'] and 'fallbackTag' not in str(CDN2)
    own = {**NORMAL, 'routing': {'balancers': [{'tag': 'b', 'selector': ['normal'], 'fallbackTag': 'block'}]}}
    assert engine.with_fallback(own) is None                               # поставленное руками не меняем
    for bad in ({**NORMAL, 'burstObservatory': None}, {**NORMAL, 'remnawave': {}}, {**NORMAL, 'routing': {'balancers': [{'selector': ['x']}]}}, None, {}):
        assert engine.with_fallback(bad) is None
