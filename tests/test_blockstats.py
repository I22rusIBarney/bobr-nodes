"""История блокировок: открытие и закрытие в базе, сводка по локациям и конфигурациям, совет при покупке."""
from bot import blockstats as bs
from bot.store import Store

DAY = 86400


def test_store_open_close_no_duplicates(tmp_path):
    store = Store(tmp_path / 'db.sqlite')
    store.block_open(1, 'a', start=100, location='de', cause='')
    store.block_open(1, 'a', start=200, cause='ru_block')         # уже открыта — уточняем причину, не дублируем
    store.block_close(1, 'a', 'mask', end=300)
    store.block_close(1, 'a', 'reip', end=400)                    # закрытую не трогаем
    rows = store.blocks(0)
    assert len(rows) == 1 and rows[0]['cause'] == 'ru_block' and rows[0]['fix'] == 'mask' and rows[0]['end'] == 300
    assert store.blocks(0, pids=[2]) == []


def test_summary_and_advice():
    now = 100 * DAY
    nodes = [{'location': 'de', 'loc_name': 'Германия', 'flag': 'DE', 'config': 'встроенный', 'born': now - 60 * DAY} for _ in range(2)] + \
            [{'location': 'fi', 'loc_name': 'Финляндия', 'flag': 'FI', 'config': 'встроенный', 'born': now - 60 * DAY}]
    blocks = [{'location': 'de', 'config': 'встроенный', 'start': now - 10 * DAY - i * DAY, 'end': now - 10 * DAY - i * DAY + 7200,
               'born': now - 60 * DAY, 'cause': 'ru_block', 'fix': 'mask'} for i in range(6)] + \
             [{'location': 'fi', 'config': 'встроенный', 'start': now - 5 * DAY, 'end': None, 'born': None, 'cause': 'down', 'fix': ''}]
    s = bs.summarize(blocks, nodes, now, 90)
    de, fi = s['locations']
    assert de['label'] == 'Германия' and de['nodes'] == 2 and de['blocks'] == 6 and de['rate'] == 1.5 and de['hours'] == 2.0
    assert de['fixes'] == {'mask': 6} and fi['blocks'] == 0 and fi['outages'] == 1 and s['total'] == 6   # падение — не блокировка
    a = bs.advice(s, 'de')
    assert a and a['best']['key'] == 'fi'
    assert bs.advice(s, 'fi') is None and bs.advice(s, 'nl') is None


def test_costs_by_kind(tmp_path):
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g'})
    add = lambda **d: store.add_job('b', pid, 1, d)
    add(server_id=1, price_kop=28000, domain='de1')                         # новая нода
    add(server_id=2, price_kop=28000, monitor=True, domain='de2')           # замена из мониторинга
    add(server_id=3, price_kop=56000, autoscale=True, domain='de3')         # докупка
    add(server_id=4, existing=True, price_kop=0, domain='own')              # свой сервер — не трата
    add(kind='reip', charged_kop=15000, domain='de1')                       # смена IP
    add(kind='reip', domain='de1')                                          # цена неизвестна — не выдумываем
    add(price_kop=28000, domain='x')                                        # до покупки не дошло
    c = bs.costs(store.jobs_since([pid], 0))
    assert c['total_kop'] == 127000
    assert {k['kind']: (k['kop'], k['n']) for k in c['kinds']} == {'new': (28000, 1), 'replace': (28000, 1), 'scale': (56000, 1), 'reip': (15000, 1)}
    assert store.jobs_since([pid + 1], 0) == [] and store.jobs_since([], 0) == []


def test_flapping_is_one_episode_and_removed_nodes_count():
    """Мигания одной ноды (бан снят и снова через минуты) — одна блокировка; убранная нода считается до удаления;
    пустые поля блокировки — из ноды."""
    now = 100 * DAY
    a = {'location': 'de', 'config': 'x', 'born': now - 60 * DAY, 'holder': 'FLAP', 'addrs': ['a.example', '1.1.1.1'],
         'port': 443, 'fp': 'firefox'}
    b = {**a, 'holder': 'CALM', 'addrs': ['b.example'], 'died': now - 30 * DAY}       # убрана месяц назад
    t0 = now - 5 * DAY
    flap = [{'addr': 'a.example', 'start': t0 + i * 3600, 'end': t0 + i * 3600 + 900, 'cause': 'ru_block', 'fix': '', 'neigh': 'single'}
            for i in range(10)]                                                       # 10 раз по 15 минут подряд
    later = [{'addr': 'a.example', 'start': now - DAY, 'end': now - DAY + 600, 'cause': 'ru_block', 'fix': 'mask'}]
    gone = [{'addr': 'b.example', 'start': now - 40 * DAY, 'end': now - 39 * DAY, 'cause': 'ru_block', 'fix': 'removed'}]
    eps = bs.episodes(flap + later + gone)
    assert [e['n'] for e in eps] == [1, 10, 1]
    s = bs.summarize(flap + later + gone, [a, b], now, 90)
    h = {r['label']: r for r in s['hosters']}                                         # holder блокировки — из ноды
    assert (h['FLAP']['blocks'], h['FLAP']['episodes'], h['FLAP']['flaps'], h['FLAP']['blocked_nodes']) == (11, 2, 9, 1)
    assert h['FLAP']['rate'] == 1.0                                                   # 2 эпизода за 2 мес, а не 11
    assert h['CALM']['months'] == 1.0 and h['CALM']['episodes'] == 1                  # 60 дней жизни минус 30 после удаления
    assert {r['label'] for r in s['ports']} == {'порт 443'} and s['ports'][0]['episodes'] == 3
    assert s['total'] == 12 and s['total_episodes'] == 3 and s['flapping'] == 1 and s['neighbors'] == {'single': 1}
    assert h['FLAP']['hours'] == 4.7      # медиана эпизодов: мигание 9,25 ч (от первой до последней записи) и 10 минут


def _ban(addr, start, hours=5, **kw):
    return {'addr': addr, 'start': start, 'end': start + hours * 3600, 'cause': 'ru_block', 'fix': '', **kw}


def test_rate_counts_only_nodes_with_known_time():
    """Баны нод, о времени работы которых ничего не известно, в частоту не входят."""
    now = 100 * DAY
    node = {'location': 'de', 'born': now - 60 * DAY, 'addrs': ['1.1.1.1', 'a.ru']}
    s = bs.summarize([_ban('a.ru', now - 9 * DAY)] + [_ban(f'x{i}', now - (20 + i * 3) * DAY, location='de') for i in range(5)], [node], now, 90)
    de = s['locations'][0]
    assert (de['episodes'], de['foreign'], de['rated'], de['rate'], s['foreign']) == (6, 5, 1, 0.5, 5)


def test_no_zero_rate_when_only_unknown_nodes_blocked():
    now = 100 * DAY
    s = bs.summarize([_ban('x', now - 9 * DAY, location='se')], [{'location': 'se', 'born': now - 60 * DAY, 'addrs': ['a']}], now, 90)
    assert s['locations'][0]['rate'] is None and s['locations'][0]['foreign'] == 1


def test_domain_moved_to_another_server():
    """Домен перешёл к новому серверу: старая блокировка — старого сервера, данные не путаются."""
    now = 100 * DAY
    old = {'location': 'de', 'holder': 'OLD', 'born': now - 80 * DAY, 'died': now - 50 * DAY, 'addrs': ['1.1.1.1', 'a.ru']}
    new = {'location': 'fi', 'holder': 'NEW', 'born': now - 40 * DAY, 'addrs': ['2.2.2.2', 'a.ru']}
    s = bs.summarize([_ban('a.ru', now - 60 * DAY), _ban('a.ru', now - 45 * DAY)], [old, new], now, 90)
    h = {r['label']: r for r in s['hosters']}
    assert h['OLD']['rated'] == 1 and h['NEW']['rated'] == 0 and s['foreign'] == 1     # между серверами ноды не было


def test_short_glitch_and_mass_loss_are_not_bans():
    now = 100 * DAY
    nodes = [{'location': 'de', 'born': now - 60 * DAY, 'addrs': [f'n{i}'], 'asn': f'AS{i}', 'holder': f'H{i}'} for i in range(4)]
    blip = _ban('n0', now - 30 * DAY, .5)
    fixed = _ban('n1', now - 30 * DAY, .5) | {'fix': 'mask'}                           # починили — значит, был бан
    mass = [_ban(f'n{i}', now - 9 * DAY + i) for i in range(4)]
    s = bs.summarize([blip, fixed, *mass], nodes, now, 90)
    assert s['total_episodes'] == 1 and s['blips'] == 1 and [(m['n'], m['nets']) for m in s['mass']] == [(4, 4)]
    same = [m | {'asn': 'AS1'} for m in mass]                                          # одна сеть — это бан хостера, не общая причина
    assert bs.summarize(same, [n | {'asn': 'AS1'} for n in nodes], now, 90)['mass'] == []


def test_marks_and_advice_need_real_difference():
    now = 100 * DAY
    mk = lambda loc, n: [{'location': loc, 'born': now - 60 * DAY, 'addrs': [f'{loc}{i}']} for i in range(n)]
    one = bs.summarize([_ban('de0', now - 9 * DAY)], mk('de', 2) + mk('fi', 2), now, 90)
    assert bs.advice(one, 'de') is None and not any(r['mark'] for r in one['locations'])   # один бан — случайность
    many = bs.summarize([_ban(f'de{i % 2}', now - (5 + i * 4) * DAY) for i in range(8)], mk('de', 2) + mk('fi', 2), now, 90)
    marks = {r['key']: r['mark'] for r in many['locations']}
    assert marks == {'de': 'often', 'fi': 'rare'} and bs.advice(many, 'de')['best']['key'] == 'fi'
    lo, hi = bs.rate_range(1, 1)
    assert .1 <= lo <= .12 and 3.8 <= hi <= 3.95 and bs.rate_range(0, 2)[0] == 0


def test_alive_share_counts_nodes_never_blocked():
    d = DAY
    assert bs.alive_share([(5 * d, True), (40 * d, False), (40 * d, False), (40 * d, False), (40 * d, False)]) == 80
    assert bs.alive_share([(5 * d, True)] * 3) is None and bs.alive_share([(5 * d, False)] * 9) is None


def test_country_and_hoster_written_differently():
    now = 100 * DAY
    base = {'born': now - 60 * DAY, 'asn': 'AS1'}
    nodes = [{**base, 'location': 'fl', 'holder': 'ASTRAVPS-AS Paul', 'addrs': ['a']}, {**base, 'location': 'FI', 'loc_name': 'Finland', 'holder': 'ASTRAVPS-AS LTD', 'addrs': ['b']},
             {**base, 'location': 'fi', 'hoster': 'AstraVPS', 'holder': 'ASTRAVPS-AS LTD', 'addrs': ['c']}, {**base, 'location': 'fi', 'hoster': 'Luxhost', 'holder': 'ASTRAVPS-AS LTD', 'addrs': ['d']}]
    s = bs.summarize([], nodes, now, 90)
    assert [(r['label'], r['nodes'], r['flag']) for r in s['locations']] == [('Финляндия', 4, '🇫🇮')]
    assert {r['label']: r['nodes'] for r in s['hosters']} == {'ASTRAVPS-AS LTD': 3, 'Luxhost': 1}


def test_collect_lifetime_watch_and_lost(tmp_path):
    """Срок ноды — от создания задачи до удаления, даже если задачу правили; за чужими нодами — сколько следили;
    блокировка без проверок не тянется бесконечно."""
    import time
    from bot import banlab
    store = Store(tmp_path / 'db.sqlite')
    pid = store.save_profile({'name': 'g'})
    now = time.time()
    p = store.profile(pid)
    jid = store.add_job('b', pid, 1, {'ip': '10.0.0.1', 'domain': 'a.ru', 'location': 'de'})
    store.update_job(jid, status='done')
    store._q('UPDATE jobs SET created_at=? WHERE id=?', (now - 60 * DAY, jid))
    store.patch_job_data(jid, removed=True, removed_at=now - 30 * DAY)                 # правка сдвигает updated_at
    for i in range(0, 25):
        store.watch(pid, [('x.ru', '10.0.0.2', 'FI')], now - 2 * DAY + i * 3600)
    store.watch(pid, [('x.ru', '10.0.0.2', 'FI')], now)                                # после перерыва — новый период
    assert len(store.watched(pid, 0)) == 2
    store.set_mon(f'{pid}:x.ru', {'addr': 'x.ru', 'checked_at': int(now)})
    store.set_mon(f'{pid}:y.ru', {'addr': 'y.ru', 'checked_at': int(now - 14 * DAY)})
    store.block_open(pid, 'y.ru', start=now - 15 * DAY, cause='ru_block')
    s, blocks, _ = banlab.collect(store, [p], 90)
    loc = {r['key']: r for r in s['locations']}
    assert loc['de']['months'] == 1.0 and loc['fi']['nodes'] == 1 and loc['fi']['months'] == 0.0
    assert blocks[0]['lost'] and abs(blocks[0]['end'] - (now - 14 * DAY)) < 2 and s['overall']['hours'] is None


def test_timeline_sums_to_total():
    now = 100 * DAY
    blocks = [{'addr': f'n{i}', 'name': f'n{i}', 'start': now - d * DAY, 'end': now - d * DAY + 9 * 3600, 'cause': 'ru_block', 'fix': 'mask'} for i, d in enumerate((1, 2, 40, 89))]
    for days in (30, 90, 180, 365):
        s = bs.summarize([b for b in blocks if b['start'] >= now - days * DAY], [], now, days)
        line = s['timeline']
        assert sum(x['n'] for x in line) == s['total_episodes'] and line[0]['t'] == now - days * DAY and line[-1]['end'] == now
        assert all(a['end'] == b['t'] for a, b in zip(line, line[1:])) and len(line) <= 14 and 'n0' in line[-1]['who']
