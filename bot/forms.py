"""Поля настроек и профилей панелей с проверками — общие для чата и веб-админки.
Проверка получает строку и текущий профиль, возвращает нормализованное значение или бросает ValueError с понятным текстом."""
from __future__ import annotations

import ipaddress
import re
import urllib.parse
import uuid

from . import naming


def v_text(v, _=None):
    v = v.strip()
    if not 1 <= len(v) <= 40:
        raise ValueError('от 1 до 40 символов')
    return v


def v_url(v, _=None):
    v = v.strip().rstrip('/')
    if not re.match(r'^https?://[^\s/]+', v):
        raise ValueError('нужен адрес вида https://panel.example.com')
    return v


def v_nonempty(v, _=None):
    v = v.strip()
    if len(v) < 8 or ' ' in v:
        raise ValueError('похоже на неполный токен')
    return v


def v_cookie(v, _=None):
    v = v.strip()
    if v == '-':
        return ''
    if v.startswith('http'):
        q = urllib.parse.parse_qsl(urllib.parse.urlparse(v).query)
        if not q:
            raise ValueError('в ссылке нет параметра ?ИМЯ=ЗНАЧЕНИЕ')
        v = f'{q[0][0]}={q[0][1]}'
    if not re.fullmatch(r'[^=;\s]+=[^;\s]+', v):
        raise ValueError('нужно ИМЯ=ЗНАЧЕНИЕ, например secretkey=AbC123')
    return v


def v_ips(v, _=None):
    ips = [x for x in re.split(r'[\s,]+', v.strip()) if x]
    if not ips:
        raise ValueError('укажите хотя бы один IP')
    try:
        return ' '.join(str(ipaddress.ip_address(x)) for x in ips)
    except ValueError:
        raise ValueError('только IP-адреса, без доменов и подсетей') from None


def v_email(v, _=None):
    v = v.strip()
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', v):
        raise ValueError('нужен рабочий email')
    return v


def v_base(v, prof=None):
    v = naming.norm_domain(v)
    if v in ('', '-'):
        return ''
    if not naming.valid_domain(v):
        raise ValueError('нужен домен вида example.com или nodes.example.com')
    err = naming.check_pattern((prof or {}).get('name_pattern') or naming.DEFAULT_PATTERN, v)
    if err:
        raise ValueError(err)
    return v


def v_more(v, prof=None):
    if v.strip() in ('', '-'):
        return ''
    return ' '.join(dict.fromkeys(d for d in (v_base(x, prof) for x in re.split(r'[\s,]+', v.strip()) if x) if d))


def v_pattern(v, prof=None):
    v = v.strip().lower()
    err = naming.check_pattern(v, (prof or {}).get('base_domain') or 'example.com')
    if err:
        raise ValueError(err)
    return v


def v_squads(v, _=None):
    if v.strip() == '-':
        return ''
    out = []
    for x in re.split(r'[\s,]+', v.strip()):
        if x:
            try:
                uuid.UUID(x)
            except ValueError:
                raise ValueError(f'«{x}» — не UUID сквада') from None
            out.append(x)
    return ', '.join(out)


def v_port(v, _=None):
    if not v.strip().isdigit() or not 1024 <= int(v) <= 65535:
        raise ValueError('число от 1024 до 65535')
    return int(v)


def v_opt_token(v, _=None):
    return '' if v.strip() == '-' else v_nonempty(v)


def v_int(v, _=None):
    if not v.strip().isdigit():
        raise ValueError('только цифры')
    return v.strip()


def v_pubkey(v, _=None):
    v = ' '.join(v.split())
    if v == '-':
        return ''
    if not re.match(r'^(ssh-(ed25519|rsa)|ecdsa-sha2-nistp\d+) [A-Za-z0-9+/=]+( \S+)?$', v):
        raise ValueError('нужен публичный ключ: ssh-ed25519 AAAA… (содержимое .pub)')
    return v


def v_owner(v, _=None):
    v = v.strip()
    if v in ('', '-'):
        return ''
    if re.fullmatch(r'\d{3,15}', v):
        return v
    if re.fullmatch(r'@?[A-Za-z][A-Za-z0-9_]{3,31}', v):
        return '@' + v.lstrip('@')
    raise ValueError('нужен Telegram ID (цифры) или @username')


def v_parallel(v, _=None):
    if not v.strip().isdigit() or not 1 <= int(v) <= 10:
        raise ValueError('число от 1 до 10')
    return v.strip()


def v_hosters(v, _=None):
    v = ', '.join(dict.fromkeys(x.strip() for x in v.split(',') if x.strip() not in ('', '-')))
    if len(v) > 300 or not re.fullmatch(r"[\w .,&'-]*", v):
        raise ValueError('названия хостеров через запятую, например Astra, Aeza')
    return v


# key: (название, подсказка, секрет, проверка)
SETTINGS = {
    'bcloud_url': ('Адрес Bobr Cloud', 'Адрес бота Bobr Cloud, как PUBLIC_URL, например https://bobr-cloud.online', False, v_url),
    'bcloud_token': ('Токен Bobr Cloud', 'На сервере Bobr Cloud выполните: <code>bcloud api-token</code>', True, v_nonempty),
    'bcloud_tg_id': ('Ваш аккаунт в Bobr Cloud (Telegram ID)', 'С его баланса покупаются серверы групп без своего клиента.', False, v_int),
    'luxhost_key': ('Ключ API LuxHost', 'Создаётся в кабинете LuxHost. Если там включён список разрешённых IP, добавьте адрес сервера бота. '
                    'С ключом можно тратить баланс — никому его не присылайте', True, v_nonempty),
    'turtle_key': ('Токен TurtleGuard', 'Кабинет TurtleGuard → Настройки → API-токены, право «Управление VPS». '
                   'С токеном можно тратить баланс — никому его не присылайте', True, v_nonempty),
    'cf_token': ('Токен Cloudflare', 'Права: Zone → DNS → Edit и Zone → Zone → Read', True, v_nonempty),
    'ssh_pubkey': ('Мой SSH-ключ', 'Публичный ключ (содержимое .pub) — добавим на каждый сервер. «-» — не добавлять', False, v_pubkey),
    'own_site_only': ('Хостеры, где можно только свой сайт', 'Через запятую. У них бот не ставит чужие сайты для маскировки и не сканирует соседей: нода прячется за свой сайт на своём домене. '
                      '«-» — разрешить везде', False, v_hosters),
    'parallel': ('Параллельных установок', 'Сколько нод ставить одновременно, 1–10', False, v_parallel),
}
def v_proxy(v, _=None):
    v = v.strip()
    if v in ('', '-'):
        return ''
    if not re.match(r'^(https?|socks5h?)://[^\s/]+(:\d+)?/?$', v):
        raise ValueError('нужен адрес вида http://user:pass@host:port или socks5://host:port')
    return v


def v_model(v, _=None):
    v = v.strip().removeprefix('models/')
    if v in ('', '-'):
        return ''
    if not re.fullmatch(r'[a-z0-9][a-z0-9.\-]{2,60}', v):
        raise ValueError('название модели, например gemini-2.5-pro')
    return v


def v_aikey(v, _=None):
    v = v.strip()
    if v == '-':
        return ''
    if not re.fullmatch(r'[\x21-\x7e]{8,400}', v):
        raise ValueError('скопируйте ключ целиком, без пробелов')
    return v


def v_ai(v, _=None):
    from .ai import PROVIDERS
    if v not in PROVIDERS:
        raise ValueError('выберите из списка')
    return v


def v_usd(v, _=None):
    try:
        x = float(v.replace(',', '.').replace('$', '').strip())
    except ValueError:
        x = -1
    if not 0.05 <= x <= 100:
        raise ValueError('число от 0.05 до 100')
    return f'{x:g}'


def v_github(v, _=None):
    v = v.strip()
    if v == '-':
        return ''
    if not re.fullmatch(r'(github_pat_|ghp_)[A-Za-z0-9_]{20,255}', v):
        raise ValueError('токен вида github_pat_… или ghp_…')
    return v


SETTINGS.update({
    'ai_provider': ('Основная нейросеть', 'Отвечает в «Помощнике» и делает все разборы', False, v_ai),
    'ai_second': ('Второе мнение', 'Кого спрашивать кнопкой «Второе мнение»', False, v_ai),
    'ai_limit': ('Лимит в день, $', 'Больше этого бот на нейросети за сутки не потратит: новые запросы остановятся', False, v_usd),
    'deepseek_key': ('Ключ DeepSeek', 'platform.deepseek.com → API keys. «-» — убрать', True, v_aikey),
    'deepseek_model': ('Модель DeepSeek', 'В часы пик (01–04 и 06–10 UTC по будням) DeepSeek берёт вдвое больше.', False, v_model),
    'kimi_key': ('Ключ Kimi', 'platform.kimi.ai → API keys. «-» — убрать', True, v_aikey),
    'kimi_model': ('Модель Kimi', 'Автоматически — K3.2 Flash, как только её откроют для ключей, а до этого K3.1 Pro.', False, v_model),
    'qwen_key': ('Ключ Qwen', 'Alibaba Cloud Model Studio, регион Singapore → API key. «-» — убрать', True, v_aikey),
    'qwen_model': ('Модель Qwen', 'Автоматически — в «Помощнике» qwen4-max, в разборах qwen3.8-flash.', False, v_model),
    'claude_key': ('Ключ Claude', 'platform.claude.com → API keys. «-» — убрать', True, v_aikey),
    'claude_model': ('Модель Claude', 'Автоматически — в «Помощнике» Sonnet 5.6, в разборах Haiku 5.5.', False, v_model),
    'gemini_key': ('Ключ Gemini', 'Google AI Studio → Get API key. «-» — убрать', True, v_aikey),
    'gemini_model': ('Модель Gemini', 'Автоматически — самая свежая pro-модель из доступных.', False, v_model),
    'gemini_proxy': ('Прокси для Gemini', 'Если Gemini не работает из страны сервера: http://… или socks5://…', True, v_proxy),
    'github_token': ('Токен GitHub', 'Необязательно. Лимит запросов к GitHub — 5000 в час вместо 60: проверка обновлений бота, версии Xray и '
                     'панели. GitHub → Settings → Developer settings → Fine-grained tokens: доступ «Public repositories», без прав. «-» — убрать',
                     True, v_github),
})
SECRET_SETTINGS = {k for k, (_, _, secret, _) in SETTINGS.items() if secret}

PFIELDS = {
    'name': ('Название группы', 'Например «Мои ноды» или имя клиента', False, v_text),
    'owner': ('Клиент Bobr Cloud', 'Telegram ID или @username владельца в Bobr Cloud: серверы покупаются от его имени, с его баланса и видны ему в Bobr Cloud. Пусто — с вашего аккаунта', False, v_owner),
    'panel_url': ('Адрес панели', 'Как открываете панель в браузере: https://panel.example.com', False, v_url),
    'panel_token': ('API-токен панели', 'Панель → Настройки → API Tokens → создать', True, v_nonempty),
    'panel_cookie': ('Cookie-защита', 'Пришлите секретную ссылку входа целиком или пару ИМЯ=ЗНАЧЕНИЕ. «-» — защиты нет', True, v_cookie),
    'outgoing_ips': ('Исходящие IP панели', 'Только им будет открыт API ноды. Через пробел', False, v_ips),
    'email': ("Email для Let's Encrypt", 'На него приходят уведомления о сертификатах', False, v_email),
    'base_domain': ('Домен для автоимён', 'Например example.com → ноды garden.example.com, studio.example.com. «-» — домены только вручную', False, v_base),
    'more_domains': ('Ещё домены для нод', 'Через пробел. Новые ноды бот разложит поровну между всеми доменами: если один попадёт под фильтр, остальные ноды это не затронет. Домены должны быть в том же аккаунте Cloudflare', False, v_more),
    'name_pattern': ('Шаблон автоимён', '{word} — обычное слово (garden, studio), {cc} — код локации, {n} — номер. По умолчанию {word}: по именам вроде de1 и nl2 ноды легко узнать и перебрать. Без «vpn»', False, v_pattern),
    'squads': ('Сквады', 'UUID внутренних сквадов через запятую — туда добавим inbound новых нод. «-» — не добавлять', False, v_squads),
    'node_port': ('Порт API ноды', 'По умолчанию 2222', False, v_port),
    'cf_token': ('Токен Cloudflare группы', 'Если домены группы в другом аккаунте Cloudflare. Пусто — общий из «Подключений»', True, v_opt_token),
}
SECRET_FIELDS = {k for k, (_, _, secret, _) in PFIELDS.items() if secret}
REQUIRED = ['name', 'panel_url', 'panel_token', 'outgoing_ips', 'email']
WIZARD = ['name', 'panel_url', 'panel_token', 'panel_cookie', 'outgoing_ips', 'email', 'base_domain']
PROFILE_DEFAULTS = {'owner': '', 'owner_tg_id': '', 'owner_label': '', 'name_pattern': naming.DEFAULT_PATTERN, 'node_port': 2222, 'traffic_control': True, 'squads': '',
                    'cf_token': '', 'panel_cookie': '', 'base_domain': '', 'more_domains': '', 'autoremove': True}


def clean_profile(data: dict, current: dict | None = None) -> dict:
    """Профиль из формы: проверяет каждое поле. Пустой секрет — оставить текущий. Ошибки — ValueError «Поле: текст»."""
    prof = {**PROFILE_DEFAULTS, **(current or {})}
    order = ['base_domain', 'name_pattern']  # шаблон проверяется вместе с доменом — сначала сохраним оба как есть
    for k in order:
        if k in data and data[k] is not None:
            prof[k] = str(data[k]).strip().lower() if k == 'name_pattern' else naming.norm_domain(str(data[k]))
    # адрес панели: только origin; секретная ссылка входа в поле адреса — берём из неё и cookie
    url = str(data.get('panel_url') or '').strip()
    if url.startswith('http'):
        u = urllib.parse.urlparse(url)
        if u.query and not str(data.get('panel_cookie') or '').strip() and not prof.get('panel_cookie'):
            data = {**data, 'panel_cookie': url}
        data = {**data, 'panel_url': f'{u.scheme}://{u.netloc}'}
    errors = []
    for k, (label, _, secret, check) in PFIELDS.items():
        if k not in data or data[k] is None:
            continue
        raw = str(data[k])
        if secret and raw.strip() == '' and prof.get(k):
            continue  # оставить текущий
        if raw.strip() == '' and k not in REQUIRED:
            prof[k] = '' if k != 'name_pattern' else naming.DEFAULT_PATTERN
            if k == 'node_port':
                prof[k] = 2222
            continue
        try:
            prof[k] = check(raw if raw.strip() else '-', prof) if k not in REQUIRED else check(raw, prof)
        except ValueError as e:
            errors.append(f'{label}: {e}')
    if 'traffic_control' in data:
        prof['traffic_control'] = bool(data['traffic_control'])
    for k in REQUIRED:
        if not prof.get(k) and not any(e.startswith(PFIELDS[k][0]) for e in errors):
            errors.append(f'{PFIELDS[k][0]}: обязательно')
    if errors:
        raise ValueError('; '.join(errors))
    return prof
