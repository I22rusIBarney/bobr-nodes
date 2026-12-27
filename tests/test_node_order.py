"""Новая нода в списке панели — рядом с нодами своей страны."""
from bot import engine
from bot.runner import Runner, near_country


def N(u, cc, p):
    return {'uuid': u, 'name': u, 'countryCode': cc, 'viewPosition': p}


def order(nodes, moves):
    pos = {n['uuid']: n['viewPosition'] for n in nodes} | {m['uuid']: m['viewPosition'] for m in moves}
    return sorted(pos, key=pos.get)


def test_after_last_of_same_country():
    ns = [N('pl1', 'PL', 1), N('swe', 'SE', 3), N('de1', 'DE', 4), N('ru1', 'RU', 9), N('barn', 'SE', 12)]
    moves, after = near_country(ns, 'barn')
    assert order(ns, moves) == ['pl1', 'swe', 'barn', 'de1', 'ru1'] and after == 'swe'
    assert {m['uuid'] for m in moves} == {'barn', 'de1', 'ru1'} and {m['viewPosition'] for m in moves} == {4, 9, 12}     # места те же
    same = [{**n, 'viewPosition': 0} for n in ns]
    assert order(same, near_country(same, 'barn')[0]) == ['pl1', 'swe', 'barn', 'de1', 'ru1']


def test_left_alone():
    a, b, c = N('pl1', 'PL', 1), N('de1', 'DE', 2), N('x', 'FR', 3)
    assert near_country([a, b, c], 'x') == ([], '')                                  # первая в своей стране
    assert near_country([a, b, N('d2', 'DE', 3)], 'd2') == ([], '')                  # уже рядом
    assert near_country([a, N('p2', 'PL', 2), b], 'p2') == ([], '')                  # не в конце — поставили руками
    assert near_country([{**a, 'viewPosition': None}, b, N('p', 'PL', 3)], 'p') == ([], '')      # старая панель


def test_failure_does_not_break_install(monkeypatch):
    sent, said = [], []

    class P:
        def __init__(self, *a):
            pass

        def call(self, m, path, body=None):
            if m == 'GET':
                return [N('se', 'SE', 1), N('de', 'DE', 2), N('n', 'SE', 3)]
            sent.append((path, body))
            if len(sent) > 1:
                raise engine.StepError('403')
    monkeypatch.setattr(engine, 'Panel', P)
    prof = {'panel_url': 'u', 'panel_token': 't'}
    Runner.place_node(prof, {'panel_uuid': 'n'}, said.append)
    assert sent[0] == ('/api/nodes/actions/reorder', {'nodes': [{'uuid': 'n', 'viewPosition': 2}, {'uuid': 'de', 'viewPosition': 3}]}) and 'рядом с «se»' in said[0]
    Runner.place_node(prof, {'panel_uuid': 'n'}, said.append)
    assert 'не влияет' in said[1]
