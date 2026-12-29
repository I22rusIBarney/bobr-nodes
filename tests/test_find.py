"""Поиск в приложении: новый блок с заголовком должен находиться, иначе список отстаёт от экранов."""
import re
from pathlib import Path

ST = Path(__file__).parent.parent / 'web/static'
FIND = (ST / 'app-find.js').read_text('utf-8')
# не места, куда идут из поиска: шаги мастеров и окон, части карточек, отчёты и страницы одного скрипта
SKIP_FN = {'vScript', 'vReport', 'setProblem', 'intro', 'openDeploy', 'wizard', 'wizWhere', 'wizTariff', 'wizNamesStep', 'wizReview', 'wizEntriesBlock', 'relayAdd', 'relayDetail',
           'clientCard', 'drawerTask', 'setMigrate', 'setTariff', 'setSubscription', 'userAccess', 'setBot', 'guardTraffic', 'upCard', 'upConnFields', 'bulkApply', 'agMsg', 'tbHook', 'nodeXray'}
SKIP = {'Группы', 'Тема', 'Города', 'Последняя проверка', 'Пользователи', 'Ноды без связи', 'Оплачиваются впустую', 'Защита', 'Расписание', 'Откуда подключаются пользователи', 'Каждый день',
        'Присылать каждый день', 'Менять по временам года', 'Новогодняя', 'Разрешить пользователям', 'Собрать вместе с теми, что уже стоят', 'Новые хосты — по-английски', 'Обновляться автоматически', 'Серверы'}


def titles():
    for f in sorted(ST.glob('app*.js')):
        fn = ''
        for line in f.read_text('utf-8').splitlines():
            if m := re.match(r'(?:async )?function (\w+)', line):
                fn = m[1]
            for m in re.finditer(r"(?:section\(|h\('h2', [^,]*, |switchRow\()'([^'$]{3,70})'", line):
                if f.name not in ('app-login.js', 'app-jokes.js') and fn not in SKIP_FN:
                    yield f.name, fn, m[1].strip()


def test_every_block_is_found():
    low = FIND.lower().replace('ё', 'е')

    def known(t):
        words = re.findall(r'[\w-]+', t.lower().replace('ё', 'е'))
        return any(all(w in line for w in words) for line in low.splitlines() if line.startswith("  ['"))
    lost = [t for t in titles() if t[2] not in SKIP and not known(t[2])]
    assert not lost, f'допишите в PLACES (web/static/app-find.js): {lost}'


def test_places_point_to_real_sections():
    more, app = (ST / 'app-more.js').read_text('utf-8'), (ST / 'app.js').read_text('utf-8')
    every = ''.join(f.read_text('utf-8') for f in ST.glob('app*.js') if f.name != 'app-find.js') + (ST.parent.parent / 'bot/forms.py').read_text('utf-8')
    rows = re.findall(r"^  \['([^']+)', '([^']+)', '([^']*)', \{(.*)\}\],$", FIND, re.M)
    assert len(rows) == len(re.findall(r"^  \['[^\n]*\],$", FIND, re.M)) and len({r[1] for r in rows}) == len(rows)
    for where, label, _, o in rows:
        k, _, sub = where.partition(':')
        if k == 'g':
            sec, _, page = sub.partition('/')
            assert f"{{ id: '{sec}'" in more, where
            assert not page or re.search(rf"(\b|'){page}'?: \['", every), where
        elif k == 'h':
            assert f"['{sub}'" in more, where
        elif k == 'n':
            tab, _, page = sub.partition('/')
            assert f"['{tab}'" in app, where
            assert not page or re.search(rf"\b{page}: \['", every[every.index('const NSET'):][:700]), where
        elif k.startswith('settings/'):
            sec, _, page = k[9:].partition('/')
            assert f"id: '{sec}'" in more, where
            assert not page or re.search(rf"\b{page}: \['", every), where
        elif k not in ('guard', 'advice'):
            base, _, page = k.partition('/')
            assert f"id: '{base}'" in app, where
            assert not page or re.search(rf"\b{page}: \['", every), where
        at = m[1] if (m := re.search(r"at: '([^']*)'", o)) else label
        assert not at or at in every, f'на экранах нет заголовка «{at}»'
