import asyncio
import json
import time

import pytest

from bot import autopilot as ap
from bot.store import Store


class Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, uid, text, reply_markup=None, **kw):
        self.sent.append((uid, text, reply_markup))


class Access:
    admins = {1}

    def recipients(self, prof):
        return [1]


def srv(price, days, auto=True, name='s'):
    return {'price_kop': price, 'days_left': days, 'auto_renew': auto, 'domain': name}


def test_forecast_walks_renewals():
    f = ap.forecast([srv(30000, 5, name='a'), srv(20000, 10, name='b')], 60000)
    # день 5: −300 → 300; день 10: −200 → 100; день 35: на «a» нужно 300, есть 100
    assert f['days'] == 35 and f['server'] == 'a' and f['need_kop'] == 20000 and f['monthly_kop'] == 50000
    assert ap.forecast([srv(30000, 5, auto=False)], 0)['days'] is None   # без автопродления — не тратит
    assert ap.forecast([srv(100, 1)], 10**9)['days'] is None


def test_clean_auto_new_fields():
    a = ap.clean_auto({'scale': 'ask', 'scale_max': 3, 'scale_floor': 1000, 'bal_days': 14}, {})
    assert (a['scale'], a['scale_max'], a['scale_floor'], a['bal_days']) == ('ask', 3, 1000, 14)
    assert ap.auto_cfg({})['scale'] == 'off' and ap.auto_cfg({})['bal_days'] == 7
    for bad in ({'scale': 'yes'}, {'scale_max': 0}, {'scale_floor': -1}, {'bal_days': 100}, {'scale_max': True}):
        with pytest.raises(ValueError):
            ap.clean_auto(bad, {})


@pytest.fixture
def env(tmp_path, monkeypatch):
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g', 'panel_url': 'https://p', 'panel_token': 't', 'base_domain': 'ex.com',
                              'auto': {'scale': 'ask', 'scale_max': 1, 'scale_floor': 500}})
    bot = Bot()
    pilot = ap.Autopilot(store, None, bot, Access())
    cat = {'locations': [{'code': 'de', 'name': 'Германия', 'flag': '🇩🇪',
                          'offers': [{'idx': 0, 'cpu': 1, 'ram': 1, 'disk': 10, 'price_kop': 20000},
                                     {'idx': 1, 'cpu': 2, 'ram': 2, 'disk': 20, 'price_kop': 40000}]}],
           'periods': [{'code': '1m', 'months': 1, 'pct': 0}]}

    async def load_catalog(store, prof):
        return cat

    class BC:
        bal = 100000

        async def balance(self):
            return BC.bal
    created = []

    async def create_jobs(store, runner, chat, pid, cat, loc, idx, period, doms, **kw):
        jid = store.add_job('b', pid, chat, {'location': loc, 'idx': idx, 'domain': doms[0], **(kw.get('note') or {})})
        created.append((loc, idx, doms, kw))
        return [jid]

    async def auto_domains(store, prof, loc, n, *a, **k):
        return [f'de-{len(created) + 1}.ex.com']
    monkeypatch.setattr(ap.svc, 'load_catalog', load_catalog)
    monkeypatch.setattr(ap.svc, 'create_jobs', create_jobs)
    monkeypatch.setattr(ap.svc, 'auto_domains', auto_domains)
    monkeypatch.setattr(ap, 'bcloud_from', lambda store, tg: BC())
    return store, store.profile(pid), pilot, bot, BC, created


NODE = {'uuid': 'u1', 'address': 'hot.ex.com', 'name': 'hot'}
BD = {'location': 'de', 'idx': 1, 'squads': ['sq'], 'host': {'mode': 'simple'}, 'warp': {'domains': ['x']}}


def test_plan_same_offer_and_reasons(env):
    store, prof, pilot, bot, BC, created = env
    plan = asyncio.run(pilot.plan_scale(prof, NODE, BD))
    assert plan['idx'] == 1 and plan['price'] == 40000
    assert 'не через бота' in asyncio.run(pilot.plan_scale(prof, NODE, {}))
    BC.bal = 40000 + 49900                                   # после покупки останется 499 ₽ < 500 ₽
    assert 'порога' in asyncio.run(pilot.plan_scale(prof, NODE, BD))


def test_offer_waits_for_admin_choice_then_buys_once(env):
    store, prof, pilot, bot, BC, created = env
    offer, note = asyncio.run(pilot.scale_offer(prof, NODE, BD))
    text, _ = pilot.load_card(prof, NODE, {'mem': 90, 'cpu': 23, 'disk': 78, 'high': 3}, ['mem'], offer)
    assert '400 ₽/мес' in text and 'после подтверждения' in text and 'Память занята на 90%' in text and 'CPU 23%' in text and not created   # само ничего не покупает
    [ask] = pilot.scale_pending()
    tok = ask['tok']
    assert pilot.scale_owner(tok) == prof['id'] and ask['price'] == 40000
    j0 = store.add_job('b0', prof['id'], 1, {'domain': 'hot.ex.com', 'ip': '1.2.3.4', **BD})   # перегруженная нода — от бота
    store.update_job(j0, status='done')
    with pytest.raises(ValueError, match='сквад'):                 # без сквадов покупки нет
        asyncio.run(pilot.scale_confirm(tok, choice={'zone': 'ex.com', 'idx': None, 'squads': []}))
    msg = asyncio.run(pilot.scale_confirm(tok, choice={'zone': 'ex.com', 'idx': 0, 'squads': ['sq2']}))
    assert msg.startswith('Покупаю') and created[0][:2] == ('de', 0)   # тариф, который выбрал администратор
    assert created[0][3]['squads'] == ['sq2'] and created[0][3]['extras'] == {'warp': {'domains': ['x']}}
    assert any('Докупаю ноду' in t for _, t, _ in bot.sent)
    assert 'устарело' in asyncio.run(pilot.scale_confirm(tok, choice={'zone': 'ex.com', 'idx': None, 'squads': ['sq']}))   # одноразово
    other = {**NODE, 'uuid': 'u2'}
    assert 'лимит' in asyncio.run(pilot.plan_scale(prof, other, BD))   # scale_max = 1
    assert 'уже докупал' in asyncio.run(pilot.plan_scale(prof, NODE, BD))


def test_auto_mode_never_buys_by_itself_and_off_mode_silent(env):
    store, prof, pilot, bot, BC, created = env
    store.save_profile({**prof, 'auto': {**prof['auto'], 'scale': 'auto'}})   # старое «докупить сам»
    offer, note = asyncio.run(pilot.scale_offer(store.profile(prof['id']), NODE, BD))
    assert offer['price'] == 40000 and not created and ap.auto_cfg(store.profile(prof['id']))['scale'] == 'ask'
    store.save_profile({**prof, 'auto': {**prof['auto'], 'scale': 'off'}})
    assert asyncio.run(pilot.scale_offer(store.profile(prof['id']), NODE, BD)) == (None, '')


def test_balance_warning_once_a_day_per_account(env):
    store, prof, pilot, bot, BC, created = env
    r = {'servers': [srv(30000, 4, name='a')], 'balance_kop': 10000}
    now = time.time()
    asyncio.run(pilot.balance_warn(1, [(prof, r)], now))
    asyncio.run(pilot.balance_warn(1, [(prof, r)], now + 60))
    warns = [t for _, t, _ in bot.sent if 'хватит' in t]
    assert len(warns) == 1 and '~4 дня' in warns[0]
    r2 = {'servers': [srv(30000, 2, name='a')], 'balance_kop': 0}   # ≤ 3 дней — это уже «Скоро конец аренды»
    store.set('ap:balwarn:2', '')
    asyncio.run(pilot.balance_warn(2, [(prof, r2)], now))
    assert len([t for _, t, _ in bot.sent if 'хватит' in t]) == 1


def test_one_question_per_node_and_refusal(env):
    """Сколько бы раз нода ни перегружалась — вопрос один; отказ молчит неделю, спавшая нагрузка вопрос снимает."""
    store, prof, pilot, bot, BC, created = env
    offer = lambda n=NODE: asyncio.run(pilot.scale_offer(prof, n, BD))  # noqa: E731
    offer()
    tok = pilot.scale_pending()[0]['tok']
    offer()
    assert [a['tok'] for a in pilot.scale_pending()] == [tok] and json.loads(store.get('ap:scaleasks')) == [tok]
    old = {**pilot.get(f'ap:scaleask:{tok}'), 'at': time.time() - 3600}          # дубль, накопленный прежней версией
    pilot.put('ap:scaleask:old', old)
    store.set('ap:scaleasks', json.dumps(['old', tok]))
    assert [a['tok'] for a in pilot.scale_pending()] == [tok]
    items = asyncio.run(pilot.decisions.items([prof]))
    assert len(items) == 1
    asyncio.run(pilot.decisions.answer(items[0]['key'], False, [prof]))
    assert pilot.scale_pending() == [] and offer() == (None, '')
    store.set(f'ap:scaleno:{prof["id"]}:u1', str(time.time() - ap.SCALE_NO - 1))
    offer()
    assert len(pilot.scale_pending()) == 1
    pilot.scale_drop(prof['id'], 'u1')
    assert pilot.scale_pending() == []


def test_settled_failures():
    J = lambda i, st, **d: {'id': i, 'profile_id': 1, 'status': st, 'data': d}  # noqa: E731
    up = {'kind': 'upgrade', 'node_uuid': 'g'}
    s = ap.svc.settled
    assert s([J(1, 'failed', **up), J(2, 'failed', **up), J(3, 'done', **up)]) == {1: 'done', 2: 'done'}
    assert s([J(1, 'failed', **up), J(2, 'failed', **up)]) == {1: 'again'}                       # последняя ошибка остаётся
    assert s([J(1, 'done', **up), J(2, 'failed', **up)]) == {}
    assert s([J(1, 'failed', **up, xray='26'), J(2, 'done', **up)]) == {}                         # обновили ноду, а не Xray
    assert s([J(1, 'failed', **up), J(2, 'done', **up, xray='26', with_node=True)]) == {1: 'done'}
    assert s([J(1, 'failed', **up), J(2, 'done', kind='upgrade', node_uuid='other')]) == {}
    assert s([J(1, 'failed', domain='de1.x', ip='1.1.1.1'), J(2, 'done', domain='de1.x', ip='2.2.2.2')]) == {1: 'done'}
    assert s([J(1, 'failed', domain='de1.x'), {**J(2, 'done', domain='de1.x'), 'profile_id': 2}]) == {}


def test_no_purchase_when_people_have_where_to_go(env, monkeypatch):
    """Рядом новая нода, идущая установка или свободный сосед — покупать третью не зовём, старый вопрос снимаем."""
    from datetime import datetime, timezone
    store, prof, pilot, bot, BC, created = env
    now = time.time()

    def N(u, users, age_h, cc='PL', **k):
        return {'uuid': u, 'name': u, 'address': u + '.x', 'countryCode': cc, 'usersOnline': users, 'isConnected': True,
                'createdAt': datetime.fromtimestamp(now - age_h * 3600, timezone.utc).isoformat().replace('+00:00', 'Z'), **k}
    pl1, lodge, lux = N('u1', 67, 900), N('lodge', 9, 2), N('lux', 48, 900)
    pilot.put(f'ap:load:{prof["id"]}:lux', {'mem': 31, 'cpu': 5})
    t = pilot.relief(prof, pl1, [pl1, lodge, lux], now)
    assert t.startswith('Покупать не нужно') and 'lodge' in t and '9 против 67' in t and 'обновят подписку' in t and 'lux' in t and 'память 31%' in t
    assert pilot.relief(prof, pl1, [pl1, N('se', 1, 2, 'SE')], now) == ''                                     # другая страна
    assert pilot.relief(prof, pl1, [pl1, {**lodge, 'isConnected': False}], now) == ''
    assert pilot.relief(prof, pl1, [pl1, N('new', 60, 2)], now) == ''                                         # новая уже набрала людей
    assert pilot.relief(prof, pl1, [pl1, N('old', 9, 900)], now) == ''                                        # давняя, нагрузку не знаем
    pilot.put(f'ap:load:{prof["id"]}:lodge', {'mem': 95})
    assert pilot.relief(prof, pl1, [pl1, lodge], now) == ''                                                   # соседу самому тесно
    pilot.put(f'ap:load:{prof["id"]}:lodge', {})
    text, mk = pilot.load_card(prof, pl1, {'mem': 90, 'high': 3}, ['mem'], None, t)
    assert 'Покупать не нужно' in text and 'ещё одна нода' not in text and 'Выбрать ноду' not in str(mk)
    asyncio.run(pilot.scale_offer(prof, pl1, BD))
    assert pilot.scale_pending()

    class P:
        def call(self, *a):
            return [pl1, lodge]
    monkeypatch.setattr(pilot, 'panel', lambda p: P())
    monkeypatch.setattr(ap.svc, 'node_ssh', lambda *a: None)
    store.save_profile({**prof, 'auto': {**prof['auto'], 'load': True}})
    asyncio.run(pilot.check_load())
    assert not pilot.scale_pending()
    store.add_job('b', prof['id'], 1, {'location': 'pl', 'domain': 'pl2.ex.com'})
    assert 'уже ставится нода <b>pl2.ex.com' in pilot.relief(prof, pl1, [pl1], now)


def test_scale_with_own_configuration(env, monkeypatch):
    from bot import monitor as M
    store, prof, pilot, bot, BC, created = env
    asked = []

    async def custom_offer(store_, p, cat, loc, spec):
        asked.append((loc, spec))
        if spec['ram'] > 64:
            raise ValueError('память, ГБ: от 1 до 64')
        return {'idx': None, **spec, 'price_kop': spec['ram'] * 10000, 'speed': ''}
    monkeypatch.setattr(ap.svc, 'custom_offer', custom_offer)
    asyncio.run(pilot.scale_offer(prof, NODE, BD))
    tok = pilot.scale_pending()[0]['tok']
    j = store.add_job('b0', prof['id'], 1, {'domain': 'hot.ex.com', 'ip': '1.2.3.4', **BD})
    store.update_job(j, status='done')

    def buy(ram):
        return asyncio.run(pilot.scale_confirm(tok, choice={'zone': 'ex.com', 'squads': ['s'], 'spec': {'cpu': 1, 'ram': ram, 'disk': 15}}))
    assert 'от 1 до 64' in buy(99) and pilot.scale_pending() and not created          # неверно — вопрос остаётся
    assert 'меньше порога' in buy(9) and pilot.scale_pending() and not created        # 1000 ₽ − 900 ₽ < 500 ₽
    assert buy(3).startswith('Покупаю')
    loc, idx, _, kw = created[0]
    assert loc == 'de' and idx is None and kw['custom']['ram'] == 3 and asked[-1] == ('de', {'cpu': 1, 'ram': 3, 'disk': 15})
    with pytest.raises(ValueError):
        M.clean_choice({'zone': 'x.com', 'squads': ['s'], 'spec': {'cpu': 1, 'ram': '2', 'disk': 10}})
    v = ap.svc.conf_view({'configurator': {'cpu': {}}}, {'custom': {'cpu': 1, 'ram': 2, 'disk': 20, 'price_kop': 5}})
    assert v == {'configurator': {'cpu': {}}, 'custom': {'cpu': 1, 'ram': 2, 'disk': 20}}


def test_wizard_copies_node_and_closes_question(env):
    store, prof, pilot, bot, BC, created = env
    bd = {**BD, 'script_id': None, 'hy2': {'hop': True}, 'host': {'mode': 'balancer', 'tags': ['DE', 'NORMAL'], 'balancer': {'tag': 'DE'}, 'port': 8433}}
    v = ap.svc.like_view(store, prof, bd)
    assert (v['script'], v['mode'], v['ctag'], v['extra'], v['port'], v['hyHop']) == (None, 'balancer', 'DE', ['NORMAL'], 8433, True)
    assert 'балансировщике DE' in v['hosts'] and 'Hysteria2' in v['extras'] and 'порт 8433' in v['extras'] and v['known'] and 'встроенный' in v['script_title']
    assert ap.svc.like_view(store, prof, {'installer': 'xenc'})['script'] == 'xenc' and not ap.svc.like_view(store, prof, {})['known']
    assert ap.svc.like_view(store, prof, {'script_id': 77})['script'] == 'group'                  # скрипт удалили
    asyncio.run(pilot.scale_offer(prof, NODE, BD))
    tok = pilot.scale_pending()[0]['tok']
    assert pilot.scale_done(tok, 1, 'я', 'de-2.ex.com') == 'u1' and not pilot.scale_pending() and pilot.scale_done(tok) == ''
    assert 'уже докупал' in asyncio.run(pilot.plan_scale(prof, NODE, BD))
