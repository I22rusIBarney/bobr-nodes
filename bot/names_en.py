"""Названия серверов продавца по-английски: страны и города по словарю, остальное — транслитом.
Флаги-эмодзи, цифры и знаки остаются как были: «🇩🇪 Германия 2» → «🇩🇪 Germany 2»."""
import re

# формы, в которых продавцы пишут страны и города (именительный, иногда с уточнением)
_PLACES = {
    'Австралия': 'Australia', 'Австрия': 'Austria', 'Азербайджан': 'Azerbaijan', 'Албания': 'Albania',
    'Алжир': 'Algeria', 'Аргентина': 'Argentina', 'Армения': 'Armenia', 'Бангладеш': 'Bangladesh',
    'Бахрейн': 'Bahrain', 'Беларусь': 'Belarus', 'Белоруссия': 'Belarus', 'Бельгия': 'Belgium',
    'Болгария': 'Bulgaria', 'Боливия': 'Bolivia', 'Босния и Герцеговина': 'Bosnia and Herzegovina', 'Босния': 'Bosnia',
    'Бразилия': 'Brazil', 'Великобритания': 'United Kingdom', 'Британия': 'United Kingdom', 'Англия': 'England',
    'Шотландия': 'Scotland', 'Венгрия': 'Hungary', 'Венесуэла': 'Venezuela', 'Вьетнам': 'Vietnam',
    'Германия': 'Germany', 'Гонконг': 'Hong Kong', 'Греция': 'Greece', 'Грузия': 'Georgia', 'Дания': 'Denmark',
    'Египет': 'Egypt', 'Израиль': 'Israel', 'Индия': 'India', 'Индонезия': 'Indonesia', 'Иордания': 'Jordan',
    'Ирак': 'Iraq', 'Иран': 'Iran', 'Ирландия': 'Ireland', 'Исландия': 'Iceland', 'Испания': 'Spain',
    'Италия': 'Italy', 'Казахстан': 'Kazakhstan', 'Камбоджа': 'Cambodia', 'Канада': 'Canada', 'Катар': 'Qatar',
    'Кения': 'Kenya', 'Кипр': 'Cyprus', 'Киргизия': 'Kyrgyzstan', 'Кыргызстан': 'Kyrgyzstan', 'Китай': 'China',
    'Колумбия': 'Colombia', 'Корея': 'Korea', 'Южная Корея': 'South Korea', 'Коста-Рика': 'Costa Rica',
    'Кувейт': 'Kuwait', 'Латвия': 'Latvia', 'Ливан': 'Lebanon', 'Литва': 'Lithuania', 'Лихтенштейн': 'Liechtenstein',
    'Люксембург': 'Luxembourg', 'Малайзия': 'Malaysia', 'Мальта': 'Malta', 'Марокко': 'Morocco', 'Мексика': 'Mexico',
    'Молдова': 'Moldova', 'Молдавия': 'Moldova', 'Монако': 'Monaco', 'Монголия': 'Mongolia', 'Нигерия': 'Nigeria',
    'Нидерланды': 'Netherlands', 'Голландия': 'Netherlands', 'Новая Зеландия': 'New Zealand', 'Норвегия': 'Norway',
    'ОАЭ': 'UAE', 'Объединённые Арабские Эмираты': 'UAE', 'Объединенные Арабские Эмираты': 'UAE', 'Эмираты': 'UAE',
    'Пакистан': 'Pakistan', 'Панама': 'Panama', 'Перу': 'Peru', 'Польша': 'Poland', 'Португалия': 'Portugal',
    'Россия': 'Russia', 'РФ': 'Russia', 'Румыния': 'Romania', 'Саудовская Аравия': 'Saudi Arabia', 'Сербия': 'Serbia',
    'Сингапур': 'Singapore', 'Словакия': 'Slovakia', 'Словения': 'Slovenia', 'США': 'USA', 'Америка': 'USA',
    'Соединённые Штаты': 'United States', 'Соединенные Штаты': 'United States', 'Таджикистан': 'Tajikistan',
    'Таиланд': 'Thailand', 'Тайланд': 'Thailand', 'Тайвань': 'Taiwan', 'Тунис': 'Tunisia', 'Туркменистан': 'Turkmenistan',
    'Турция': 'Turkey', 'Узбекистан': 'Uzbekistan', 'Украина': 'Ukraine', 'Уругвай': 'Uruguay', 'Филиппины': 'Philippines',
    'Финляндия': 'Finland', 'Франция': 'France', 'Хорватия': 'Croatia', 'Черногория': 'Montenegro', 'Чехия': 'Czechia',
    'Чили': 'Chile', 'Швейцария': 'Switzerland', 'Швеция': 'Sweden', 'Эквадор': 'Ecuador', 'Эстония': 'Estonia',
    'ЮАР': 'South Africa', 'Южная Африка': 'South Africa', 'Япония': 'Japan', 'Северная Македония': 'North Macedonia',
    'Македония': 'North Macedonia', 'Абхазия': 'Abkhazia', 'Европа': 'Europe', 'Азия': 'Asia',
    # города
    'Москва': 'Moscow', 'Санкт-Петербург': 'Saint Petersburg', 'Петербург': 'Saint Petersburg', 'СПб': 'St. Petersburg',
    'Новосибирск': 'Novosibirsk', 'Екатеринбург': 'Yekaterinburg', 'Казань': 'Kazan', 'Франкфурт': 'Frankfurt',
    'Берлин': 'Berlin', 'Мюнхен': 'Munich', 'Нюрнберг': 'Nuremberg', 'Дюссельдорф': 'Dusseldorf', 'Гамбург': 'Hamburg',
    'Амстердам': 'Amsterdam', 'Роттердам': 'Rotterdam', 'Лондон': 'London', 'Манчестер': 'Manchester', 'Париж': 'Paris',
    'Марсель': 'Marseille', 'Стокгольм': 'Stockholm', 'Хельсинки': 'Helsinki', 'Осло': 'Oslo', 'Копенгаген': 'Copenhagen',
    'Варшава': 'Warsaw', 'Прага': 'Prague', 'Вена': 'Vienna', 'Цюрих': 'Zurich', 'Женева': 'Geneva', 'Милан': 'Milan',
    'Рим': 'Rome', 'Мадрид': 'Madrid', 'Барселона': 'Barcelona', 'Лиссабон': 'Lisbon', 'Дублин': 'Dublin',
    'Брюссель': 'Brussels', 'Будапешт': 'Budapest', 'Бухарест': 'Bucharest', 'София': 'Sofia', 'Белград': 'Belgrade',
    'Афины': 'Athens', 'Стамбул': 'Istanbul', 'Анкара': 'Ankara', 'Анталья': 'Antalya', 'Рига': 'Riga',
    'Таллин': 'Tallinn', 'Таллинн': 'Tallinn', 'Вильнюс': 'Vilnius', 'Кишинёв': 'Chisinau', 'Кишинев': 'Chisinau',
    'Минск': 'Minsk', 'Киев': 'Kyiv', 'Ереван': 'Yerevan', 'Тбилиси': 'Tbilisi', 'Баку': 'Baku', 'Алматы': 'Almaty',
    'Астана': 'Astana', 'Ташкент': 'Tashkent', 'Бишкек': 'Bishkek', 'Душанбе': 'Dushanbe', 'Дубай': 'Dubai',
    'Тель-Авив': 'Tel Aviv', 'Токио': 'Tokyo', 'Осака': 'Osaka', 'Сеул': 'Seoul', 'Пекин': 'Beijing',
    'Шанхай': 'Shanghai', 'Тайбэй': 'Taipei', 'Бангкок': 'Bangkok', 'Джакарта': 'Jakarta', 'Мумбаи': 'Mumbai',
    'Сидней': 'Sydney', 'Мельбурн': 'Melbourne', 'Торонто': 'Toronto', 'Монреаль': 'Montreal', 'Ванкувер': 'Vancouver',
    'Нью-Йорк': 'New York', 'Лос-Анджелес': 'Los Angeles', 'Майами': 'Miami', 'Чикаго': 'Chicago', 'Даллас': 'Dallas',
    'Сиэтл': 'Seattle', 'Сан-Франциско': 'San Francisco', 'Сан-Хосе': 'San Jose', 'Атланта': 'Atlanta',
    'Вашингтон': 'Washington', 'Нью-Джерси': 'New Jersey', 'Сан-Паулу': 'Sao Paulo', 'Буэнос-Айрес': 'Buenos Aires',
    'Йоханнесбург': 'Johannesburg', 'Каир': 'Cairo',
    # что ещё пишут в названиях
    'Обход белых списков': 'Whitelist bypass', 'Обходы белых списков': 'Whitelist bypass', 'белых списков': 'whitelists',
    'белые списки': 'whitelists', 'Обход': 'Bypass', 'Обходы': 'Bypass', 'Резерв': 'Reserve', 'Резервный': 'Reserve',
    'Игровой': 'Gaming', 'Игры': 'Games', 'Быстрый': 'Fast', 'Мобильный': 'Mobile', 'Мобильные': 'Mobile',
    'Сервер': 'Server', 'Серверы': 'Servers', 'Основной': 'Main', 'Запасной': 'Backup', 'Новый': 'New',
    'Премиум': 'Premium', 'Бесплатный': 'Free', 'Торренты': 'Torrents', 'Стриминг': 'Streaming', 'Ютуб': 'YouTube',
    'Авто': 'Auto', 'Автовыбор': 'Auto select', 'Лучший': 'Best', 'Трафик': 'Traffic', 'Осталось': 'Left',
    'Истекает': 'Expires', 'дней': 'days', 'день': 'day', 'дня': 'days', 'Безлимит': 'Unlimited', 'Тест': 'Test',
    'Белый список': 'Whitelist', 'Белые списки': 'Whitelists', 'Чёрные списки': 'Blacklists', 'БС': 'Whitelist', 'Автоматический выбор': 'Auto select',
    'Авто выбор': 'Auto select', 'Авто-выбор': 'Auto select', 'Автоматически': 'Auto', 'Автоматический': 'Auto', 'Выбор': 'Select',
    'Балансировщик': 'Balancer', 'Мобильный интернет': 'Mobile data', 'Интернет': 'Internet', 'Операторы': 'Carriers', 'Оператор': 'Carrier',
    'МТС': 'MTS', 'Мегафон': 'MegaFon', 'Билайн': 'Beeline', 'Теле2': 'Tele2', 'Йота': 'Yota', 'Т-Мобайл': 'T-Mobile', 'Ростелеком': 'Rostelecom',
    'Быстрая': 'Fast', 'Быстрые': 'Fast', 'Быстро': 'Fast', 'Скоростной': 'High speed', 'Скоростные': 'High speed', 'Скорость': 'Speed', 'Медленный': 'Slow',
    'Стабильный': 'Stable', 'Стабильные': 'Stable', 'Надёжный': 'Reliable', 'Надежный': 'Reliable', 'Рекомендуем': 'Recommended', 'Рекомендуется': 'Recommended',
    'Популярный': 'Popular', 'Основные': 'Main', 'Основная': 'Main', 'Запасные': 'Backup', 'Запасная': 'Backup', 'Резервные': 'Reserve', 'Резервная': 'Reserve',
    'Новые': 'New', 'Новая': 'New', 'Лучшие': 'Best', 'Все': 'All', 'Универсальный': 'Universal', 'Обычный': 'Standard', 'Обычные': 'Standard',
    'Прямой': 'Direct', 'Напрямую': 'Direct', 'Мост': 'Bridge', 'Каскад': 'Cascade', 'Через Россию': 'via Russia', 'Через': 'via', 'для игр': 'for gaming', 'для ТВ': 'for TV',
    'для телевизора': 'for TV', 'для телефона': 'for mobile', 'для': 'for', 'Игровые': 'Gaming', 'Игра': 'Game', 'без рекламы': 'no ads', 'Реклама': 'Ads', 'без': 'no',
    'и': 'and', 'или': 'or', 'на': 'on', 'в': 'in', 'с': 'with', 'только': 'only', 'только для': 'only for', 'Обхода': 'Bypass', 'Обходом': 'Bypass', 'Обход блокировок': 'Unblock',
    'Телеграм': 'Telegram', 'Телеграмм': 'Telegram', 'Ютуба': 'YouTube', 'Инстаграм': 'Instagram', 'Ютьюб': 'YouTube', 'Нейросети': 'AI', 'ИИ': 'AI', 'Музыка': 'Music',
    'Дом': 'Home', 'Домашний': 'Home', 'Домашний интернет': 'Home internet', 'Вайфай': 'Wi-Fi', 'Телефон': 'Phone', 'Компьютер': 'PC', 'Телевизор': 'TV',
    'Север': 'North', 'Юг': 'South', 'Запад': 'West', 'Восток': 'East', 'Центр': 'Center', 'Город': 'City', 'Страна': 'Country', 'Локация': 'Location', 'Нода': 'Node', 'Ноды': 'Nodes',
    'Поддержка': 'Support', 'Подписка': 'Subscription', 'Выделенный': 'Dedicated', 'Общий': 'Shared', 'Дополнительный': 'Extra', 'Экстра': 'Extra', 'Турбо': 'Turbo',
}
_KEYS = sorted(_PLACES, key=len, reverse=True)
_RX = re.compile(r'(?<![А-Яа-яЁё])(' + '|'.join(re.escape(k) for k in _KEYS) + r')(?![А-Яа-яЁё])', re.IGNORECASE)
_LOW = {k.lower(): v for k, v in _PLACES.items()}

_TR = dict(zip('абвгдеёжзийклмнопрстуфхцчшщъыьэюя',
               ['a', 'b', 'v', 'g', 'd', 'e', 'e', 'zh', 'z', 'i', 'y', 'k', 'l', 'm', 'n', 'o', 'p', 'r', 's', 't', 'u', 'f',
                'kh', 'ts', 'ch', 'sh', 'shch', '', 'y', '', 'e', 'yu', 'ya']))


def _translit(s: str) -> str:
    out = []
    for ch in s:
        lo = ch.lower()
        if lo in _TR:
            t = _TR[lo]
            out.append(t.capitalize() if ch != lo and t else t)
        else:
            out.append(ch)
    return ''.join(out)


def key(uid) -> str:
    """Настройка человека «названия хостов по-английски» в базе."""
    return f'hosts_en:{uid}'


def to_en(name: str) -> str:
    """«🇩🇪 Германия 2» → «🇩🇪 Germany 2»; неизвестные русские слова — транслитом."""
    s = _RX.sub(lambda m: _LOW[m.group(1).lower()], name or '')
    s = _translit(s)
    return re.sub(r'\s{2,}', ' ', s).strip()[:100]
