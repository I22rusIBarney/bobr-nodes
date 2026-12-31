"""Баланс и прогноз по счетам LuxHost и TurtleGuard."""
from bot import autopilot as ap_mod
from bot.runner import Runner
from tests.test_luxhost import ADMIN, run, web
from tests.test_turtle import env, env0, fake  # noqa: F401

USD = {'minor': 1000, 'currency': 'USD', 'text': '10 $'}


def srv(price, days, auto=True, cur='USD', period='1 month', name='s'):
    return {'id': name, 'name': name, 'price': price, 'currency': cur, 'period': period, 'auto_renew': auto, 'days_left': days}


def test_account_forecast():
    f = ap_mod.account_forecast([srv(650, 5, name='a'), srv(650, 12, name='b'), srv(900, 3, auto=False, name='c'),
                                 srv(100, 2, cur='RUB', name='d'), srv(10, 1, period='1 hour', name='e'), srv(650, -30, name='old')], USD)
    assert (f['days'], f['server'], f['short_text']) == (12, 'b', '3 $')
    assert (f['month_text'], f['topup_text'], f['renewing'], f['manual'], f['skipped']) == ('13 $', '3 $', 2, 1, 2)
    # год считается годом, а не месяцем; на месяц вперёд платить нечего
    f = ap_mod.account_forecast([srv(900, 100, period='1 year')], USD)
    assert f['days'] is None and f['month'] == 0 and not f['topup_text']
    assert ap_mod.account_forecast([], USD)['days'] is None


def test_topup_is_enough():
    """Положили столько, сколько сказано, — на 30 дней хватает."""
    rows = [srv(650, 0.5, name='a'), srv(300, 29.9, name='b'), srv(70, 3, period='1 week', name='w')]
    f = ap_mod.account_forecast(rows, USD)
    f2 = ap_mod.account_forecast(rows, {**USD, 'minor': 1000 + f['topup']})
    assert f2['topup'] == 0 and (f2['days'] is None or f2['days'] >= 30)


def spy(ap):
    said = []

    async def emit(type_, text, prof=None, markup=None, to=None, **kw):
        said.append((type_, text, markup, to))
    ap.notify.emit = emit
    return said


def test_warn_once_a_day(env, fake):  # noqa: F811
    store, _, ap, _ = env
    said, fake.bal = spy(ap), 500
    fake.add('9.9.9.9', 5.5, auto_renew=True, display_name='Без ноды')     # ноды на нём нет, а деньги общие
    run(ap.lux_money_warn())
    run(ap.lux_money_warn())
    (type_, text, markup, to), = said
    assert type_ == 'money.balance' and to == [ADMIN]
    assert 'Денег на TurtleGuard хватит на ~5 дней' in text and 'Без ноды' in text and 'Положите 1.50 $' in text
    assert markup.inline_keyboard[0][0].url == 'https://turtleguard.cloud/panel'


def test_quiet_when_enough_or_already_told(env, fake):  # noqa: F811
    store, _, ap, _ = env
    said, fake.bal = spy(ap), 5000
    a = fake.add('45.0.0.1', 2, auto_renew=True)
    run(ap.lux_money_warn())
    assert not said
    ap.lux_forget()
    fake.bal = 100          # о сервере с нодой за 2 дня до конца пишет «Скоро конец аренды»
    run(ap.lux_money_warn())
    assert not said
    ap.lux_forget()
    fake.vm[a]['expires_at'] = None
    fake.err = (401, 'auth.invalid_token')
    run(ap.lux_money_warn())    # хостер не ответил — это не повод пугать деньгами
    assert not said


def test_users_money_goes_to_user(env, fake):  # noqa: F811
    store, pid, ap, _ = env
    said, fake.bal = spy(ap), 0
    fake.add('9.9.9.9', 6, auto_renew=True)
    store.set('turtle_key', '')
    store.set('turtle_key:77', 'crp_token1')
    ap.lux_who = lambda prof: '77'
    run(ap.lux_money_warn())
    assert said[0][3] == [77]


def test_web_money(env, fake, tmp_path):  # noqa: F811
    store, _, ap, _ = env
    fake.add('9.9.9.9', 40, auto_renew=True)

    async def go(call):
        s, d = await call('GET', '/api/lux/money')
        assert s == 200 and [x['h'] for x in d['rows']] == ['tg']
        x = d['rows'][0]
        assert x['balance'] == '50 $' and x['cabinet'].startswith('https://') and x['forecast']['renewing'] == 1
        fake.bal = 7000
        assert (await call('GET', '/api/lux/money'))[1]['rows'][0]['balance'] == '50 $'
        assert (await call('GET', '/api/lux/money?fresh=1'))[1]['rows'][0]['balance'] == '70 $'
        fake.err = (401, 'auth.invalid_token')
        x = (await call('GET', '/api/lux/money?fresh=1'))[1]['rows'][0]
        assert 'токен' in x['error'] and x['forecast'] is None
    web(store, Runner(store, None, tmp_path / 'logs'), ap, tmp_path, go)
