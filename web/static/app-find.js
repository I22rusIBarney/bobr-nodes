'use strict';
/* Поиск: что лежит внутри разделов. Новый блок с заголовком — допишите сюда; tests/test_find.py напомнит, если забыли.
   Где: 'overview' — страница; 'g:auto' — раздел группы; 'h:mihomo' — инструмент хостов; 'n:more' — вкладка ноды; 'guard:' — Страж группы.
   [где, название, слова для поиска, { at: заголовок на экране, если он другой ('' — просто открыть), i: значок, admin, none: что сказать, когда блока сейчас нет }] */
const PLACES = [
  ['overview', 'Рекомендации', 'совет советы запасной путь балансировщикам собрать в балансировщик страны провайдер чужой сайт приманка fingerprint отпечаток обновить xray указать убрать донор', { i: 'zap', none: 'Сейчас советов нет — всё, что бот умеет улучшить, уже сделано. Или список ещё собирается: загляните через минуту.' }],
  ['overview', 'Требует внимания', 'проблемы ошибки авария скрытые уведомления', { i: 'alert' }],
  ['overview', 'Недавно', 'последние задачи установки', { i: 'activity' }],
  ['overview', 'Блокировки', 'бан сводка', { i: 'chart', none: 'Блокировок пока не было.' }],
  ['stats', 'Где блокируют реже', 'хостер страна порт бан статистика', { i: 'chart' }],
  ['stats', 'Почему блокируют', 'причина признаки бан', { i: 'chart' }],
  ['stats', 'Разбор нейросетью', 'ии ai почему банят', { i: 'zap' }],
  ['stats', 'Последние блокировки', 'история бан', { i: 'chart', none: 'Блокировок за это время не было.' }],
  ['stats', 'Сбои серверов', 'сервер лежал аренда выключен', { i: 'server', none: 'Сбоев за это время не было.' }],
  ['stats', 'Расходы', 'деньги аренда сколько трачу', { i: 'wallet' }],
  ['stats', 'Во что обошлись блокировки', 'деньги потери', { i: 'wallet', none: 'За это время на блокировки ничего не ушло.' }],
  ['stats', 'Окупаемость нод', 'деньги прибыль цена доход', { i: 'wallet' }],
  ['clients', 'Перестали пользоваться', 'ушли пропали отток клиенты', { i: 'users', none: 'Таких клиентов сейчас нет.' }],
  ['clients', 'Кого задели аварии', 'пострадали клиенты компенсация', { i: 'users', none: 'Аварий, которые задели клиентов, сейчас нет.' }],
  ['clients', 'Вопрос клиента: готовый ответ', 'что пишет клиент поддержка скриншот устройство приложение старое', { i: 'users', at: '' }],

  ['guard:', 'Карточка клиента: трафик и карта', 'трафик расход график всплеск норма характер трафика торрент города ip устройства подписчик', { i: 'chart', at: '' }],
  ['guard:', 'Итог дня от нейросети', 'разбор ночь ии подозрительные', { i: 'zap' }],
  ['guard:', 'Сейчас ограничены', 'отключённые блокированные клиенты', { i: 'shield', none: 'Никто не ограничен.' }],
  ['guard:', 'Для магазина', 'ключ бот магазин подключить страж api', { i: 'shield' }],

  ['g:map', 'Пользователи на карте', 'карта города страны откуда подключаются ip история', { i: 'globe', at: '' }],
  ['g:map', 'Хранение данных', 'сколько хранить история ip журнал подключений', { i: 'globe' }],
  ['g:online', 'Онлайн группы', 'средний онлайн обычный пик по дням недели часам график упал вырос отклонение сигнал', { i: 'chart', at: '' }],
  ['g:auto', 'Минимум участия', 'сам автопилот автоматически без вопросов', { i: 'zap' }],
  ['g:auto/nodes', 'Обновление нод', 'автообновление версия remnawave node', { i: 'up', at: '' }],
  ['g:auto/os', 'Обновление серверов', 'обновлять систему ubuntu перезагружать если нужно пакеты vps', { i: 'up', at: '' }],
  ['g:auto/ssh', 'Вход по SSH', 'только для бота закрыть порт 22 кого ещё пускать', { i: 'key', at: '' }],
  ['g:auto/load', 'Нагрузка и онлайн', 'следить за нагрузкой процессор cpu перегрузка предел людей', { i: 'chart', at: '' }],
  ['g:auto/fix', 'Автоматический перезапуск серверов', 'зависла перезагрузить перезапускать зависший сервер', { i: 'refresh', at: 'Перезапускать зависший сервер', none: 'Перезапуск есть у групп с серверами LuxHost или TurtleGuard.' }],
  ['g:auto/fix', 'Перезапускать Xray, когда кончается память', 'память оперативная ram автоматически ночью', { i: 'refresh' }],
  ['g:auto/rent', 'Деньги: автопродление и запас', 'автопродление предупредить баланс оплата', { i: 'wallet', at: '' }],
  ['g:auto/scale', 'Автомасштабирование: докупка нод', 'докупить ноды лимит перегружена купить сам', { i: 'plus', at: '' }],
  ['g:auto/rent', 'Аренда серверов', 'продлить срок оплата сервер luxhost turtleguard', { i: 'wallet', at: '' }],
  ['g:protect', 'Блокировка торрентов', 'torrent blocker торрент бан вебхук webhook', { i: 'shield' }],
  ['g:protect', 'Фильтр входящих', 'ingress filter сканеры', { i: 'shield' }],
  ['g:protect', 'Фильтр исходящих', 'egress filter порты спам', { i: 'shield' }],
  ['g:protect', 'Настройки Стража', 'страж подписок следить за подписчиками перепродажа трафик за сутки искать сканеры и госсети писать только если согласна нейросеть итог дня', { i: 'shield', at: 'Страж подписок' }],
  ['g:protect', 'Проверка конфига Xray', 'ошибка конфиг профиль ии', { i: 'code' }],
  ['g:mon', 'Подписка для проверки', 'ссылка подписки чекеры мерить скорость нод сообщения в telegram', { i: 'radar' }],
  ['g:mon', 'Глазами клиента', 'подписка открывается проверять каждый час представляться устройством', { i: 'users', none: 'Сначала укажите «Подписку для проверки» — она на этой же странице.' }],
  ['g:mon', 'Когда нода недоступна', 'что делать блокировка чинить сам', { i: 'refresh' }],
  ['g:mon', 'Шаги починки', 'порядок подбирает нейросеть смена ip порт переустановка замена', { i: 'refresh' }],
  ['g:mon', 'Конфигурация новой ноды', 'замена купить тариф старый сервер покупок за сутки', { i: 'server' }],
  ['g:mon', 'Не проверять', 'исключить балансировщики хосты', { i: 'shieldX' }],
  ['g:mon', 'Запасные ноды', 'резерв запас блокировка скрытые', { i: 'server', none: 'Сначала укажите «Подписку для проверки» — она на этой же странице.' }],
  ['g:mon', 'Сравнение настроек', 'что помогает от блокировок группа а б эксперимент', { i: 'chart', none: 'Сначала укажите «Подписку для проверки» — она на этой же странице.' }],
  ['g:settings', 'Держать группу в фоне', 'фон не беспокоить второстепенная не отслеживать', { i: 'bell', at: 'Держать в фоне' }],
  ['g:settings', 'Панель и токен группы', 'remnawave адрес домен cookie сквады шаблон имён ещё домены traffic control', { i: 'sliders', at: '' }],
  ['g:settings', 'Скрипт установки группы', 'установщик нод профиль панели', { i: 'code', at: 'Скрипт установки' }],
  ['g:settings', 'Уборка', 'удалить лишнее оплачиваются впустую ноды без связи', { i: 'trash' }],
  ['g:settings', 'Дубли в Cloudflare', 'dns a-записи лишние', { i: 'globe' }],
  ['g:settings', 'Удалить группу', 'опасные действия забыть панель', { i: 'trash', none: 'Эту группу удалить нельзя: она задана на сервере бота или не ваша.' }],
  ['h:routing', 'Россия напрямую', 'роутинг свои сайты apple напрямую серверы продавцов банки госуслуги', { i: 'route' }],
  ['h:routing', 'Защита нод от российских сайтов', 'роутинг блок ru', { i: 'shield', at: 'Защита нод' }],
  ['h:routing', 'Загрузить готовые конфиги файлами', 'архив zip json шаблоны', { i: 'box' }],
  ['h:balancer', 'Проба запасного пути', 'балансировщик fallback упала нода страна тест проверка ноды балансировка', { i: 'layers', none: 'Сначала соберите балансировщик страны.' }],
  ['h:mihomo', 'Подписка для mihomo', 'clash flclash роутер openwrt ssclash ссылка для mihomo', { i: 'route', at: '' }],

  ['n:overview', 'Диагностика ноды', 'почему не работает проверить 16 кб заморозка', { i: 'radar', at: 'Диагностика' }],
  ['n:overview', 'Доступность из России', 'график чекеры проверка ноды', { i: 'shield' }],
  ['n:overview', 'Нагрузка ноды', 'график динамика сколько людей потянет предел процессор память оперативная озу ram диск место cpu', { i: 'chart', at: '' }],
  ['n:overview', 'Перезагрузить ноду', 'перезапустить xray сервер зависла reboot restart', { i: 'refresh', at: '' }],
  ['n:overview', 'Скорость из России', 'замер мбит проверить на 16 кб ноды', { i: 'chart' }],
  ['n:overview', 'Сменить IP или убрать ноду', 'опасные действия удалить ноду новый адрес', { i: 'globe', at: 'Опасные действия' }],
  ['n:more/extras', 'Дополнения ноды', 'psiphon warp запасной xhttp hysteria2 шифрование смена портов port hopping', { i: 'plus', at: '' }],
  ['n:more/conn', 'Подключение: порт и маскировка', 'порт для клиентов уникальные настройки final mask', { i: 'sliders', at: '' }],
  ['n:more/squads', 'Кто видит ноду', 'сквады squad доступ личная персональная нода скрыть от клиентов', { i: 'users', at: '' }],
  ['n:more/ip', 'Несколько входов', 'дополнительные ip от хостера свой домен на каждом ip', { i: 'route' }],
  ['n:more/ip', 'IP для выхода', 'отдельный адрес исходящий', { i: 'globe' }],
  ['n:more/xray', 'Версия Xray', 'обновить ядро xray заодно обновить ноду', { i: 'up', at: '' }],
  ['n:more/decoy', 'Страница для проверяющих', 'приманка сайт маскировка sni донор reality чужой сайт свой статический astra', { i: 'globe', at: '' }],
  ['n:more/ssh', 'Доступ SSH', 'пароль ключ вход на сервер root', { i: 'key', at: '' }],
  ['n:more', 'Поставить ноду заново', 'переустановка переустановить', { i: 'refresh', at: 'Переустановить ноду' }],
  ['n:bridge', 'Вход через Россию', 'мост каскад реле relay', { i: 'route', at: '' }],
  ['n:history', 'История ноды', 'что было задачи блокировки', { i: 'clock', at: '' }],

  ['settings/connections', 'Bobr Cloud: адрес и токен', 'подключить серверы', { i: 'server', admin: 1, at: 'Bobr Cloud' }],
  ['settings/connections', 'LuxHost: ключ', 'api серверы аренда хостер', { i: 'server', admin: 1, at: 'LuxHost' }],
  ['settings/connections', 'TurtleGuard: токен', 'api серверы аренда хостер', { i: 'server', admin: 1, at: 'TurtleGuard' }],
  ['settings/connections', 'Хостеры, где можно только свой сайт', 'astra астра чужой sni маскировка запрет', { i: 'globe', admin: 1 }],
  ['settings/notifications', 'Тихие часы', 'ночь не беспокоить', { i: 'clock' }],
  ['settings/notifications', 'Спокойный режим', 'меньше сообщений авария одним сообщением', { i: 'bell' }],
  ['settings/notifications', 'Закреплённый статус', 'светофор сообщение вверху чата', { i: 'bell' }],
  ['settings/look', 'Фирменные эмодзи', 'значки телеграм показывать в сообщениях бота бобр набор premium', { i: 'contrast', admin: 1, at: 'Эмодзи и стикеры' }],
  ['settings/look', 'Каталог эмодзи BobrNet и BobrGO', 'custom emoji id скопировать скачать png webp новости рассылки скидки', { i: 'contrast', admin: 1, at: 'Эмодзи и стикеры' }],
  ['settings/look', 'Эмодзи и стикеры', 'бобровые будни набор стикеров bobrgo бот продаж', { i: 'contrast', admin: 1 }],
  ['settings/look', 'Живая аватарка', 'показывать состояние ролик бобр светофор', { i: 'contrast', admin: 1 }],
  ['settings/look', 'Оформление для всех пользователей', 'тема общая', { i: 'contrast', admin: 1, at: 'Для всех пользователей', none: 'Общего оформления сейчас нет.' }],
  ['settings/users', 'Приглашения', 'инвайт ссылка пригласить', { i: 'users', admin: 1, none: 'Действующих приглашений нет — кнопка «Пригласить» вверху.' }],
  ['settings/health', 'Сторож бота', 'бот упал следить', { i: 'shield', admin: 1, at: 'Сторож' }],
  ['settings/health', 'Входы по SSH на сервер бота', 'кто заходил', { i: 'key', admin: 1, at: 'Входы по SSH' }],
  ['settings/health', 'Нагрузка сервера бота', 'процессор память диск', { i: 'chart', admin: 1, at: 'Нагрузка сервера' }],
  ['settings/backup', 'Пароль восстановления', 'бэкап копия', { i: 'key', admin: 1 }],
  ['settings/backup', 'Как восстановить бота из копии', 'бэкап', { i: 'box', admin: 1, at: 'Как восстановить' }],
];
/* корень слова: «рекомендация» находит «Рекомендации», «торренты» — «торрент» */
const findNorm = s => String(s || '').toLowerCase().replace(/ё/g, 'е');
const findStem = w => { const s = w.replace(/[аеиоуыэюяйь]{1,2}$/, ''); return s.length >= 3 ? s : w; };

/* открыть страницу и прокрутить к блоку: он может дорисоваться позже, а то, что выше него, — подвинуть его */
let findRun = 0;
function goPlace(path, at, none) {
  const my = ++findRun, t0 = Date.now(), from = location.hash;
  go(path);
  if (!at) return;
  let seen = 0, touched = false;
  const touch = () => { touched = true; };
  ['pointerdown', 'wheel', 'touchstart'].forEach(e => addEventListener(e, touch, { capture: true, passive: true, once: true }));
  const want = findNorm(at);
  const look = () => {
    const box = path.startsWith('node/') ? $('#ov .drawer-body') : $('.main');
    return box && [...box.querySelectorAll('h2:not(.set-h),h3,summary,label,.switch b,.sheet>b,.li .t')].find(e => e.offsetParent !== null && findNorm(e.textContent).trim().startsWith(want));
  };
  const tick = () => {
    if (my !== findRun || touched || (location.hash !== '#/' + path && location.hash !== from)) return;
    const el = look();
    if (el) {
      el.style.scrollMarginTop = 'calc(var(--sa-top, 0px) + 84px)';
      el.scrollIntoView({ block: 'start' });
      if (!seen) { seen = Date.now(); const row = el.closest('.switch,.fld') || el; row.animate && row.animate([{ background: 'color-mix(in srgb, currentColor 28%, transparent)' }, { background: 'transparent' }], { duration: 1800 }); }
    }
    if (seen ? Date.now() - seen < 2500 : Date.now() - t0 < 9000) return setTimeout(tick, seen ? 300 : 150);
    if (!seen) toast(`«${at}» — сейчас пусто`, none || 'Этого блока сейчас нет на странице.', 'info');
  };
  setTimeout(tick, 60);
}
/* список команд поиска; для ноды и группы, если их несколько, — сначала спросить какую */
function placeCmds() {
  const gs = groups(), ns = allNodes();
  const NW = { overview: 'Нода', more: 'Нода → Настройки', bridge: 'Нода', history: 'Нода' };
  return PLACES.filter(([w, , , o]) => (!o.admin || isAdmin()) && (/^(g|h|guard):/.test(w) ? gs.length : w.startsWith('n:') ? ns.length : true)).map(([w, l, kw, o]) => {
    const [k, sub] = w.split(':'), at = o.at === undefined ? l : o.at, run = p => goPlace(p, at, o.none);
    const inGroup = pid => { if (k === 'h') UI.ghost = sub; run(k === 'guard' ? 'guard/' + pid : `group/${pid}/${k === 'h' ? 'hosts' : sub}`); };
    const askGroup = () => gs.length === 1 ? inGroup(gs[0].id) : openPalette({ ph: 'В какой группе?', cmds: gs.map(p => ({ g: 'Группы', once: 1, l: p.name, s: inBg(p.id) ? 'в фоне' : '', i: 'layers', fn: () => inGroup(p.id) })) });
    const askNode = () => openPalette({ ph: 'У какой ноды?', cmds: ns.map(n => ({ g: 'Ноды', once: 1, l: n.name, s: (n.domain || n.address) + ' · ' + n.group, flag: n.country,
      fn: () => { const [tab, page] = sub.split('/'); UI.tabs.node = tab; UI.relay = null; UI.nset = page ? { id: n.id, page, jump: true } : null; if (parse().name === 'node') UI.ovKey = ''; run('node/' + n.id); }, q: [n.name, n.address, n.domain, n.country, n.group].join(' ') })) });
    const S = k === 'g' ? GSEC(gs[0], []).find(x => x.id === sub.split('/')[0]).l : '', set = w.startsWith('settings/') && SETTINGS().find(x => 'settings/' + x.id === w), nav = NAV.find(x => x.id === w);
    const where = k === 'g' ? 'Группа → ' + S : k === 'h' ? 'Группа → Хосты' : k === 'n' ? NW[sub.split('/')[0]] : k === 'guard' ? 'Страж' : set ? 'Настройки → ' + set.l : nav ? nav.l : '';
    if (w.startsWith('settings/') && !set) return null;
    return { g: 'Внутри разделов', l, s: where, i: o.i, k: 'place/' + w + '/' + l, q: [l, kw, where].join(' '), fn: k === 'n' ? askNode : /^(g|h|guard)$/.test(k) ? askGroup : () => run(w) };
  }).filter(Boolean);
}
