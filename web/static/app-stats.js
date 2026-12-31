'use strict';
/* Раздел «Статистика»: где и почему блокируют ноды (по истории блокировок), разбор нейросетью и сколько тратит бот.
   На «Обзоре» — короткая карточка. Советы по локации при покупке берутся отсюда же. Обновляем раз в 10 минут. */

const STATS_TTL = 600e3;
function loadStats(force) {
  const S = D.stats, days = UI.statsDays || 90;
  if (!force && S && S.days === days && (S.loading || Date.now() - S.at < STATS_TTL)) return;
  D.stats = { ...(S || {}), loading: true, at: Date.now(), days };
  Promise.all([api('stats/blocks?days=' + days).catch(() => null), api('stats/costs?days=30').catch(() => null)])
    .then(([blocks, costs]) => { D.stats = { blocks, costs, at: Date.now(), days }; render(true); });
}
/* совет для покупки в локации code: { here, best } или null */
function locAdvice(code) {
  loadStats();
  return code && D.stats && D.stats.blocks && (D.stats.blocks.advice || {})[code] || null;
}
const dec = x => String(x).replace('.', ',');
/* блокировка — эпизод: мигания одной ноды (бан снят и снова через минуты) — одна блокировка, их число — отдельно */
const epText = r => {
  const n = r.episodes ?? r.blocks;
  if (!n) return 'без блокировок';
  return pl(n, 'блокировка', 'блокировки', 'блокировок') + (r.blocked_nodes && r.blocked_nodes < n ? ` у ${pl(r.blocked_nodes, 'ноды', 'нод', 'нод')}` : '')
    + (r.flaps ? `, мигали ещё ${pl(r.flaps, 'раз', 'раза', 'раз')}` : '');
};
const rate = r => r.rate == null ? 'мало данных' : `${r.rate === 0 ? 'не блокировали' : dec(r.rate) + ' в месяц на ноду'}`;
/* частота по редким событиям неточна: показываем и пределы, в которых лежит настоящая */
const rateSpan = r => r.rate == null || r.rate_hi == null ? '' : `от ${dec(r.rate_lo)} до ${dec(r.rate_hi)}`;
function adviceNote(a) {
  if (!a) return null;
  const x = a.here, b = a.best;
  return h('div', { class: 'notice', style: 'background:var(--warn-soft);margin:0' }, h('span', { class: 'i', style: 'color:var(--warn)' }, ic('alert')),
    h('div', null, h('b', null, `${x.flag || ''} ${x.label}: ` + (x.subnet >= 2 ? 'режут подсети хостера' : 'ноды блокируют часто')),
      `За ${D.stats.blocks.days} дней: ${rate(x)}` + (x.alive30 != null ? `, 30 дней без блокировок работают ${x.alive30}% нод` : '') +
      `. Для сравнения, ${b.flag || ''} ${b.label}: ${rate(b)}` + (b.alive30 != null ? `, 30 дней без блокировок — ${b.alive30}%` : '') + '.'
      + (x.subnet ? ` Здесь ${pl(x.subnet, 'раз', 'раза', 'раз')} резали всю подсеть /24 — похоже на бан хостера.` : '')));
}

/* ═════════ Раздел «Статистика» ═════════
   Первый экран: сколько блокировок и когда, ниже — разделы. Адреса: stats/<страница>. */
const SSET = { where: ['Где блокируют', 'globe'], why: ['Почему блокируют', 'shieldX'], last: ['Последние блокировки', 'clock'], ai: ['Разбор нейросетью', 'zap'], fails: ['Сбои серверов', 'server'], costs: ['Расходы', 'wallet'], econ: ['Окупаемость нод', 'chart'] };
const stDay = t => new Date(t * 1000).toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' }).replace('.', '');
const stBlocks = n => pl(n, 'блокировка', 'блокировки', 'блокировок');
function vStats(page) {
  loadStats();
  const S = D.stats || {}, B = S.blocks, C = S.costs, days = UI.statsDays || 90;
  if (page && !SSET[page]) page = '';
  const per = h('div', { class: 'toolbar' }, seg([[30, '30 дней'], [90, '90 дней'], [180, 'Полгода'], [365, 'Год']].map(([v, l]) => ({ v, l })), days, v => { UI.statsDays = v; loadStats(true); render(); }, 'Период'));
  if (page) {
    const body = page === 'econ' ? econSection() : page === 'costs' ? stCosts(C) : !B ? (S.loading ? h('div', { class: 'sk', style: 'height:300px' }) : stFail()) : { where: stWhere, why: banSignals, last: b => blockList(b, b.recent || [], 'lastAll'), fails: b => blockList(b, b.outages || [], 'failAll', 1), ai: aiCard }[page](B);
    return [h('button', { type: 'button', class: 'back', onclick: () => go('stats') }, ic('chevL'), 'Статистика'), pageH(SSET[page][0]), h('div', { style: 'max-width:760px' }, ['costs', 'econ'].includes(page) ? null : per, body)];
  }
  const to = p => () => go('stats/' + p), W = B && stTop(B), hw = B ? Object.entries(B.how || {}).sort((a, b) => b[1] - a[1]) : [], hwN = hw.reduce((s, x) => s + x[1], 0), r0 = B && (B.recent || [])[0], out = B ? (B.outages || []).length : 0;
  return [pageH('Статистика'), h('div', { style: 'max-width:760px' }, per,
    !B ? (S.loading ? h('div', { class: 'sk', style: 'height:300px;margin-bottom:18px' }) : stFail()) : stHero(B),
    B ? hubGroup('Блокировки', [
      ['globe', 'Где блокируют', W ? `Чаще всего: ${W.label}` : 'Страны, хостеры, сети, порты', to('where')],
      ['shieldX', 'Почему блокируют', hw.length ? `${HOW_T[hw[0][0]] || HOW[hw[0][0]]}: ${hw[0][1]} из ${hwN}` : 'Как именно закрывают доступ', to('why')],
      ['clock', 'Последние блокировки', r0 ? `${r0.name || '—'}, ${stDay(r0.start)}` : 'Не было', to('last')],
      isAdmin() || B.ai ? ['zap', 'Разбор нейросетью', B.ai ? `Обновлён ${ago(B.ai.ts * 1000)}` : 'Что связано с блокировками и что делать', to('ai')] : null]) : null,
    hubGroup('Серверы и деньги', [
      B ? ['server', 'Сбои серверов', out ? pl(out, 'сбой', 'сбоя', 'сбоев') + ', это не блокировки' : 'Не было', to('fails')] : null,
      ['wallet', 'Расходы', stRent() ? `${rubK(stRent())} в месяц за аренду` : 'Аренда, замены, смены IP', to('costs')],
      groups().length ? ['chart', 'Окупаемость нод', 'Цена ноды и сколько людей на ней', to('econ')] : null]))];
}
/* строка на «Обзоре» */
function statsRow() {
  loadStats(); const B = (D.stats || {}).blocks, n = B && (B.total_episodes ?? B.total);
  return ['chart', 'Статистика', !B ? (D.stats.loading ? 'Считаю…' : 'Где и почему блокируют') : n ? `${stBlocks(n)} за ${pl(B.days, 'день', 'дня', 'дней')}` : `За ${pl(B.days, 'день', 'дня', 'дней')} блокировок не было`, () => go('stats')];
}
const stFail = () => empty('alert', 'Статистика не загрузилась', 'Попробуйте ещё раз через минуту.', btn('Повторить', () => { loadStats(true); render(); }, 'primary'));
/* где чаще всего — по частоте, а не по числу: у страны с десятью нодами блокировок больше просто потому, что нод больше */
const stTop = B => (B.locations || []).concat(B.hosters || []).filter(r => r.mark === 'often').sort((a, b) => b.rate - a.rate)[0];
const stRent = () => groups().flatMap(p => D.rent[p.id] || []).filter(x => x.src !== 'lux' && x.auto_renew !== false).reduce((s, x) => s + (x.price_kop || 0), 0);
/* столбики: сколько блокировок началось за каждый отрезок. Нажали — кто и когда */
function stHero(B) {
  const o = B.overall, n = B.total_episodes ?? B.total, L = B.timeline || [], m = Math.max(1, ...L.map(x => x.n)), out = h('div', { class: 'go-read st-read', 'aria-live': 'polite' });
  const span = x => stDay(x.t) === stDay(x.end - 60) ? stDay(x.t) : `${stDay(x.t)} – ${stDay(x.end - 60)}`;
  const bars = L.map((x, i) => h('button', { type: 'button', 'aria-label': `${span(x)}: ${x.n ? stBlocks(x.n) : 'без блокировок'}`, onclick: () => show(i) }, x.n ? h('b', null, x.n) : null, h('i', { class: x.n ? '' : 'z', style: x.n ? `height:${Math.max(6, x.n / m * 100)}px` : null })));
  const show = i => { UI.stBar = L[i].t; bars.forEach((b, k) => b.classList.toggle('on', k === i)); out.replaceChildren(h('span', null, span(L[i])), h('span', null, L[i].n ? L[i].who.slice(0, 4).join(', ') + (L[i].who.length > 4 ? ` и ещё ${L[i].who.length - 4}` : '') : 'без блокировок')); };
  if (L.length) { const at = L.findIndex(x => x.t === UI.stBar); let last = L.length - 1; while (last > 0 && !L[last].n) last--; show(at < 0 ? last : at); }
  const f = (v, l) => h('div', null, h('b', null, v), h('span', null, l));
  return h('div', { class: 'sheet go-card st-hero ' + (n ? 'sg-t-near' : 'sg-t-ok') },
    h('div', { class: 'st-n' }, h('b', null, n), h('span', null, plural(n, 'блокировка', 'блокировки', 'блокировок'), h('br'), `за ${pl(B.days, 'день', 'дня', 'дней')}`)),
    n && L.length ? [h('div', { class: 'st-bars' }, bars), h('div', { class: 'st-ax', 'aria-hidden': 'true' }, h('span', null, stDay(L[0].t)), h('span', null, 'сегодня')), out] : null,
    o ? h('div', { class: 'st-facts' }, f(o.alive30 != null ? o.alive30 + '%' : '—', 'нод живут месяц без блокировок'), f(o.rate != null ? dec(o.rate) : '—', 'блокировки на ноду в месяц'), f(o.nodes, plural(o.nodes, 'нода', 'ноды', 'нод') + ' под наблюдением')) : null);
}
/* полосы: чем длиннее, тем чаще блокируют; черта — среднее по всем нодам. Нажали — подробности */
function stWhere(B) {
  const by = UI.statsBy || 'locations', rows = (B[by] || []).filter(r => r.nodes || r.blocks), known = rows.filter(r => r.rate != null).sort((a, b) => b.rate - a.rate), few = rows.filter(r => r.rate == null), avg = B.overall && B.overall.rate, m = Math.max(.1, avg || 0, ...known.map(r => r.rate));
  const steps = (D.mon && D.mon.steps) || {}, fixName = k => k === 'replace' ? 'новая нода' : steps[k] || k;
  const more = r => { const top = Object.entries(r.fixes || {}).sort((a, b) => b[1] - a[1])[0];
    return h('div', { class: 'hs-kv st-more' }, [['Ноды', r.nodes], ['Блокировки', epText(r)], r.rate_hi != null ? ['Возможный разброс', rateSpan(r)] : null, r.alive30 != null ? ['Месяц без блокировок', `${r.alive30}% нод`] : null, r.hours != null ? ['Обычно длится', `${dec(r.hours)} ч`] : null,
      top && !['self', 'removed'].includes(top[0]) ? ['Чаще помогало', fixName(top[0])] : null, r.dirty ? ['IP достался уже заблокированным', r.dirty] : null, r.foreign ? ['Не в частоте', r.foreign] : null, r.blips ? ['Короткие сбои', r.blips] : null, r.partial ? ['Не у всех чекеров', r.partial] : null, r.calm ? ['Сомнительные случаи', r.calm] : null,
      r.outages ? ['Падения сервера', r.outages] : null].filter(Boolean).map(([k, v]) => h('div', null, h('span', null, k), h('b', null, v))),
      (r.who || []).length ? h('div', { class: 'st-who' }, r.who.map(w => w.name + (w.bans ? ` (${w.bans})` : '')).join(', ')) : null); };
  const open = UI.stOpen || (UI.stOpen = {}), row = r => h('details', { class: 'st-row ' + (r.mark === 'often' ? 'sg-t-near' : 'sg-t-ok'), open: open[by + r.key] || null, ontoggle: e => { open[by + r.key] = e.target.open; } },
    h('summary', null, h('span', { class: 'nm' }, r.flag ? h('span', { class: 'flag' }, r.flag) : null, String(r.label || 'Не указано').replace(r.flag || '\u0000', '').trim()), h('b', null, r.rate == null ? '' : r.rate ? dec(r.rate) : '0'),
      r.rate == null ? h('small', null, 'Мало данных') : h('i', { 'aria-hidden': 'true', style: avg ? `--avg:${Math.min(100, avg / m * 100)}%` : null }, h('u', { style: `width:${r.rate / m * 100}%` })), r.mark ? h('small', { class: r.mark === 'often' ? 'warn' : '' }, r.mark === 'often' ? 'Чаще остальных' : 'Реже остальных') : null), more(r));
  return [h('div', { class: 'st-by' }, h('select', { class: 'sel', 'aria-label': 'Сравнить', onchange: e => { UI.statsBy = e.target.value; render(); } }, STATS_BY.map(([k, l]) => h('option', { value: k, selected: by === k || null }, l)))),
    !rows.length ? empty('chart', 'Пока нечего сравнивать', 'Бот узнаёт сети нод в фоне. Настройки и соседей записывает с новых блокировок.')
      : [h('p', { class: 'muted', style: 'margin:0 0 12px' }, 'Сколько блокировок в месяц приходится на одну ноду. Чем короче полоса, тем лучше.' + (avg ? ` Черта — среднее, ${dec(avg)}.` : '')),
        h('div', { class: 'sheet st-list' }, known.concat(few).slice(0, UI.stAll ? 60 : 12).map(row)), rows.length > 12 ? h('div', { class: 'chips', style: 'margin-top:10px' }, btn(UI.stAll ? 'Свернуть' : `Показать все (${rows.length})`, () => { UI.stAll = !UI.stAll; render(); }, 's ghost')) : null]];
}
function stCosts(C) {
  if (!C) return D.stats && D.stats.loading ? h('div', { class: 'sk', style: 'height:200px' }) : stFail();
  const n = groups().flatMap(p => D.rent[p.id] || []).filter(x => x.src !== 'lux' && x.auto_renew !== false).length, K = C.kinds || [], H = C.hosters || [];
  const bars = (rows, name) => { const m = Math.max(1, ...rows.map(x => x.kop)); return h('div', { class: 'sheet st-list' }, rows.map(x => h('div', { class: 'st-row sg-t-ok' }, h('span', { class: 'nm' }, x[name]), h('b', null, rubK(x.kop)), h('i', { 'aria-hidden': 'true' }, h('u', { style: `width:${x.kop / m * 100}%` })), h('small', null, pl(x.n, 'раз', 'раза', 'раз'))))); };
  return [h('div', { class: 'sheet go-card st-hero sg-t-ok' }, h('div', { class: 'st-facts two' }, h('div', null, h('b', null, rubK(stRent())), h('span', null, n ? `в месяц за ${pl(n, 'сервер', 'сервера', 'серверов')} с автопродлением` : 'в месяц за аренду')), h('div', null, h('b', null, rubK(C.total_kop)), h('span', null, 'разово за 30 дней')))),
    K.length ? [h('div', { class: 'ns-g' }, 'На что ушло за 30 дней'), bars(K, 'label')] : null,
    H.length ? [h('div', { class: 'ns-g', style: 'margin-top:18px' }, 'Во что обошлись блокировки'), bars(H, 'label')] : null];
}
/* последние блокировки со снимком ноды */
const OUT = { down: 'сервер не отвечал', node_down: 'нода на сервере не работала', server_off: 'сервер был выключен у хостера',
  panel: 'панель не видела ноду', offline: 'панель тоже не видела ноду', dns: 'домен вёл не на сервер ноды', ip_moved: 'домен вёл не на сервер ноды', ru_partial: 'частичная: не у всех чекеров' };
const OUT_WHY = { rent: 'закончилась аренда', off: 'сервер был выключен у хостера', host: 'сервер оплачен — сбой у хостера' };
/* строка — кто и когда; подробности — по нажатию */
function blockList(B, rs, all, fails) {
  if (!rs.length) return empty('check', fails ? 'Сбоев не было' : 'Блокировок не было', `За ${pl(B.days, 'день', 'дня', 'дней')}.`);
  const steps = (D.mon && D.mon.steps) || {}, open = UI.stOpen || (UI.stOpen = {});
  const fixName = k => !k ? '' : k === 'self' ? 'восстановилась сама' : k === 'replace' ? 'новая нода' : k === 'removed' ? 'ноду убрали' : k === 'disabled' ? 'ноду выключили в панели' : steps[k] || k;
  const dur = b => { const s = (b.end || Date.now() / 1000) - b.start; return s < 3600 ? Math.max(1, Math.round(s / 60)) + ' мин' : s < 86400 ? Math.round(s / 3600) + ' ч' : pl(Math.round(s / 86400), 'день', 'дня', 'дней'); };
  const cap = t => t ? t[0].toUpperCase() + t.slice(1) : '';
  return [fails ? h('p', { class: 'muted', style: 'margin:0 0 12px' }, 'Сервер не отвечал ниоткуда. Это не блокировки, в их число сбои не входят.') : null,
    h('div', { class: 'sheet st-list' }, rs.slice(0, UI[all] ? 40 : 10).map(b => { const id = b.name + b.start, how = b.how && (HOW_T[b.how] || HOW[b.how]);
      return h('details', { class: 'st-ev', open: open[id] || null, ontoggle: e => { open[id] = e.target.open; } },
        h('summary', null, h('span', { class: 'grow' }, h('b', null, b.name && b.flag && !b.name.includes(b.flag) ? b.flag + ' ' + b.name : b.name || '—'), h('small', null, [stDay(b.start), new Date(b.start * 1000).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })].join(', ') + (b.hoster || b.holder ? ` · ${b.hoster || b.holder}` : ''))),
          h('span', { class: 'st-d' + (b.end || b.lost ? '' : ' bad') }, b.lost ? 'не проверяется' : b.end ? dur(b) : 'идёт ' + dur(b)), ic('chevD')),
        h('div', { class: 'hs-kv st-more' }, [groups().length > 1 && b.group ? ['Группа', b.group] : null, OUT[b.cause] ? ['Что было', cap(OUT[b.cause])] : null, OUT_WHY[b.why] ? ['Причина', cap(OUT_WHY[b.why])] : null, how ? ['Как закрыли', how] : null, b.neigh ? ['Соседние адреса', cap(NEIGH[b.neigh])] : null,
          b.usual >= 10 && b.online != null ? ['Людей на ноде', `${b.online} вместо обычных ${b.usual}`] : b.users != null ? ['Людей на ноде', b.users] : null, b.fix ? [['removed', 'disabled'].includes(b.fix) ? 'Итог' : 'Помогло', cap(fixName(b.fix))] : null, b.net24 ? ['Подсеть', b.net24] : null, b.port ? ['Порт', b.port] : null, b.stealth ? ['Настройки', 'Уникальные'] : null]
          .filter(Boolean).map(([k, v]) => h('div', null, h('span', null, k), h('b', null, v))))); })),
    rs.length > 10 ? h('div', { class: 'chips', style: 'margin-top:10px' }, btn(UI[all] ? 'Свернуть' : `Показать все (${rs.length})`, () => { UI[all] = !UI[all]; render(); }, 's ghost')) : null];
}
const STATS_BY = [['locations', 'Локации'], ['hosters', 'Хостеры'], ['asns', 'Сети (ASN)'], ['nets', 'Подсети /24'], ['configs', 'Тарифы'],
  ['stealth', 'Уникальные настройки'], ['hy2', 'Hysteria2'], ['ports', 'Порты'], ['fps', 'TLS-отпечатки']];
const NEIGH = { subnet: 'режут и соседей — бан подсети или хостера', single: 'соседи открываются — узнали именно ноду',
  mixed: 'часть соседей тоже недоступна', unknown: 'живых соседей мало — вывода нет' };
/* нода не заблокирована: говорим только о соседях */
const NEIGH_CALM = { ...NEIGH, subnet: 'соседи из России не открываются — подсеть под угрозой', single: 'соседи из России открываются, с подсетью порядок', mixed: 'часть соседей из России не открывается' };
const HOW = { ip: 'закрыт весь IP', port: 'закрыт только порт ноды', closed: 'порт закрыт', tls: 'режут рукопожатие по имени',
  flow: 'IP открыт, замораживают соединение', freeze: 'замораживают сеть хостера после 16 КБ' };
const HOW_T = { ip: 'Закрыт весь IP', port: 'Закрыт порт ноды', closed: 'Порт закрыт', tls: 'Узнают по имени сайта', flow: 'Замораживают соединение', freeze: 'Замораживают сеть хостера' };
const NEIGH_T = { single: 'Только нашу ноду', subnet: 'Всю подсеть вместе с соседями', mixed: 'Нас и часть соседей', unknown: 'Соседей мало, вывода нет' };
/* как закрывают, задевает ли соседей и что не считаем блокировкой */
function banSignals(B) {
  const list = o => Object.entries(o || {}).sort((a, b) => b[1] - a[1]), hw = list(B.how), nb = list(B.neighbors), cl = B.clusters || [], mass = B.mass || [];
  const share = (rows, T) => { const sum = rows.reduce((s, x) => s + x[1], 0); return h('div', { class: 'sheet st-list', style: 'margin-bottom:18px' }, rows.map(([k, n]) => h('div', { class: 'st-row sg-t-near' }, h('span', { class: 'nm' }, T[k] || k), h('b', null, `${Math.round(n / sum * 100)}%`), h('i', { 'aria-hidden': 'true' }, h('u', { style: `width:${n / sum * 100}%` })), h('small', null, stBlocks(n))))); };
  const row = (icon, t, s) => h('div', { class: 'li' }, h('div', { class: 'ic-tile' }, ic(icon)), h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't', style: 'white-space:normal' }, t), h('div', { class: 's', style: 'white-space:normal' }, s)));
  const skip = [...mass.slice(0, 4).map(m => row('alert', `${pl(m.n, 'нода', 'ноды', 'нод')} пропали разом, ${stDay(m.start)}`, (m.lost ? 'Потом группу перестали проверять. Посмотрите подписку для чекеров. ' : 'Причина общая: подписка чекеров, сбой проверки или утечка списка нод. ') + m.nodes.join(', '))),
    B.blips ? row('clock', pl(B.blips, 'короткий сбой', 'коротких сбоя', 'коротких сбоев'), 'Меньше трёх часов и прошли сами') : null, B.partial ? row('radar', pl(B.partial, 'частичная блокировка', 'частичные блокировки', 'частичных блокировок'), 'Не открывалась только у части чекеров') : null,
    B.calm ? row('users', pl(B.calm, 'сомнительный случай', 'сомнительных случая', 'сомнительных случаев'), 'Чекеры ноду не видели, а люди на ней остались') : null, B.foreign ? row('info', `${stBlocks(B.foreign)} без срока ноды`, 'Эти ноды ставили не через бота. Он не знает, сколько они работают, и не считает по ним частоту') : null].filter(Boolean);
  if (!hw.length && !nb.length && !cl.length && !skip.length) return empty('check', 'Пока нечего показать', 'Причины появятся после первых блокировок.');
  return [hw.length ? [h('div', { class: 'ns-g' }, 'Как закрывают доступ'), share(hw, HOW_T)] : null, nb.length ? [h('div', { class: 'ns-g' }, 'Кого задевает'), share(nb, NEIGH_T)] : null,
    cl.length ? [h('div', { class: 'ns-g' }, 'Несколько нод одной сети за сутки'), h('div', { class: 'list', style: 'margin-bottom:18px' }, cl.slice(0, 6).map(c => row('alert', `${pl(c.n, 'нода', 'ноды', 'нод')} в ${c.key}`, `${stDay(c.start)} · ${c.nodes.join(', ')}`)))] : null,
    skip.length ? [h('div', { class: 'ns-g' }, 'Не считаем блокировками'), h('div', { class: 'list' }, skip)] : null];
}
/* разбор нейросетью: последний отчёт и вопрос своими словами (только администратор — ключ его) */
function aiCard(B) {
  const r = UI.aiAns || B.ai, CONF = { high: ['bad', 'уверенно'], medium: ['warn', 'вероятно'], low: ['', 'слабый сигнал'] };
  const ask = e => busyBtn(e, async () => {
    try { UI.aiAns = await api('stats/ask', 'POST', { question: UI.aiQ || '', days: B.days }); render(); }
    catch (x) { toast('Нейросеть не ответила', x.message, 'bad'); }
  });
  if (!isAdmin() && !r) return null;
  return h('section', { class: 'section' }, r ? h('p', { class: 'muted', style: 'margin:0 0 12px' }, ago(r.ts * 1000) + ' · по ' + pl(r.blocks, 'блокировке', 'блокировкам', 'блокировкам')) : null,
    h('div', { class: 'sheet', style: 'padding:16px;display:grid;gap:12px' },
      r ? [r.calc !== 2 ? h('div', { class: 'notice info', style: 'margin:0' }, h('span', { class: 'i' }, ic('info')), h('div', null, 'Этот разбор сделан по старому расчёту, частоты в нём завышены. ', isAdmin() ? 'Нажмите «Разобрать заново».' : 'Новый бот сделает сам.')) : null, h('div', null, r.summary),
        r.actions.length ? h('div', null, h('b', null, 'Что сделать'), h('ul', { style: 'margin:6px 0 0;padding-left:20px' }, r.actions.map(a => h('li', null, a)))) : null,
        r.findings.length || r.need_data.length ? h('details', { class: 'more-opts' }, h('summary', null, 'На чём основано'),
          r.findings.map(f => h('div', { style: 'padding:10px 0;border-top:1px solid var(--rule)' }, h('span', { class: 'st ' + CONF[f.confidence][0] }, CONF[f.confidence][1]),
            h('b', { style: 'display:block;margin:6px 0 2px' }, f.factor), h('div', { class: 'muted' }, f.evidence))),
          r.need_data.length ? h('div', { class: 'muted', style: 'padding-top:10px;border-top:1px solid var(--rule)' }, 'Для уверенного вывода не хватает: ' + r.need_data.join('; ')) : null) : null]
        : h('div', { class: 'muted' }, 'Нейросеть посмотрит частоту блокировок по хостерам, подсетям, настройкам и нагрузке, пачки банов и проверки соседей — и скажет, что сильнее всего связано с блокировками. Раз в неделю бот делает такой разбор сам и присылает итог.'),
      isAdmin() ? (B.ai_ready ? [h('textarea', { class: 'inp', rows: 2, placeholder: 'Свой вопрос (необязательно): например, стоит ли уходить от этого хостера?', value: UI.aiQ || '',
          oninput: e => { UI.aiQ = e.target.value; } }),
        h('div', { class: 'chips' }, btn(r ? 'Разобрать заново' : 'Разобрать', ask, 's primary', 'refresh'), exportBtn(B))]
        : [h('div', { class: 'muted' }, 'Нужен ключ нейросети: «Настройки» → «Подключения».'), h('div', { class: 'chips' }, exportBtn(B))]) : null));
}
/* выгрузка для разбора вручную: история блокировок, разрезы и что видела нейросеть — файлом в личку */
function exportBtn(B) {
  return btn('Выгрузить JSON', e => busyBtn(e, async () => {
    try { const x = await api('stats/export', 'POST', { days: B.days }); toast('Файл в чате с ботом', `${x.file} · ${Math.ceil(x.bytes / 1024)} КБ`); }
    catch (x) { toast('Не выгрузилось', x.message, 'bad'); }
  }), 's', 'box');
}
/* страница ноды: сеть, хостер и проверка соседей по /24 */
function nodeNet(n, d) {
  const x = d && d.net;
  if (!x || !d.ip) return null;
  const saveHoster = async v => {
    try { const r = await api(`profiles/${n.pid}/nodes/${n.uuid}/hoster`, 'POST', { hoster: v }); x.hoster = r.hoster; toast('Сохранено', r.hoster ? 'Хостер: ' + r.hoster : 'Хостер — по владельцу сети'); }
    catch (e) { toast('Не сохранилось', e.message, 'bad'); }
  };
  const probe = e => busyBtn(e, async () => {
    try { x.neigh = await api(`profiles/${n.pid}/nodes/${n.uuid}/neighbors`, 'POST'); render(); }
    catch (er) { toast('Проверка не удалась', er.message, 'bad'); }
  });
  const nb = x.neigh;
  return [
    kv('Сеть', h('span', { style: 'display:grid;gap:2px;min-width:0' }, h('span', null, x.asn || 'неизвестно', h('span', { class: 'faint' }, ' · ' + (x.net24 || x.prefix))),
      x.holder ? h('span', { class: 'faint', style: 'font-size:13px;overflow-wrap:anywhere' }, x.holder) : null)),
    kv('Хостер', h('input', { class: 'inp', style: 'width:100%;max-width:220px', placeholder: x.holder ? x.holder.split(' ')[0] : 'например, Aeza', value: x.hoster || '', 'aria-label': 'Хостер',
      onchange: e => saveHoster(e.target.value.trim()) })),
    d.bcloud ? null : kv('Кабинет', h('span', { style: 'display:flex;gap:8px;align-items:center;min-width:0;flex-wrap:wrap' },
      h('input', { class: 'inp mono', style: 'flex:1;min-width:0;max-width:260px', placeholder: 'https://… — панель хостера', value: x.hoster_url || '', 'aria-label': 'Кабинет хостера',
        onchange: async e => { try { const r = await api(`profiles/${n.pid}/nodes/${n.uuid}/hoster`, 'POST', { url: e.target.value.trim() }); x.hoster_url = r.url; e.target.value = r.url;
          toast('Сохранено', r.url ? 'Ссылка на кабинет хостера' : 'Ссылка убрана'); } catch (er) { toast('Не сохранилось', er.message, 'bad'); } } }),
      x.hoster_url ? btn('Открыть', () => openExternal(x.hoster_url), 's ghost') : null)),
    kv('Соседи', h('span', { style: 'display:grid;gap:8px;justify-items:start;min-width:0' },
      h('span', { style: 'white-space:normal' }, nb ? `${(nb.hit ? NEIGH : NEIGH_CALM)[nb.kind] || nb.kind}` + (nb.checked ? ` (недоступны ${nb.blocked} из ${nb.checked})` : '') + ' · ' + ago(nb.ts * 1000)
        : h('span', { class: 'faint' }, 'по /24 не проверялись')),
      btn('Проверить соседей', probe, 's', 'radar'))),
  ];
}

/* ═════════ Рекомендации: что поменять, чтобы реже блокировали, — одной кнопкой ═════════ */
const ADV_TTL = 600e3;
function loadAdvice(pid, force) {
  const A = D.advice = D.advice || {}, cur = A[pid];
  if (!force && cur && (cur.loading || Date.now() - cur.at < (cur.run && cur.run.running ? 4e3 : ADV_TTL))) return;
  A[pid] = { ...(cur || {}), loading: true, at: Date.now() };
  api(`profiles/${pid}/advice` + (force ? '?force=1' : '')).then(r => { A[pid] = { ...r, at: Date.now() }; }, e => { A[pid] = { err: e.message, at: Date.now() }; })
    .then(() => {
      render(true);
      if (A[pid].run && A[pid].run.running) setTimeout(() => { if (D.advice[pid] && D.advice[pid].run && D.advice[pid].run.running) loadAdvice(pid); }, 4000);
    });
}
/* журнал файлом — в чат с ботом, чтобы переслать на разбор */
const logBtn = path => btn('Прислать файлом', e => busyBtn(e, async () => { try { await api(path, 'POST', {}); toast('Отправил в чат с ботом', 'Там журнал и сведения с сервера, пароли вырезаны'); } catch (x) { toast('Не получилось', x.message, 'bad'); } }), 's', 'copy');
/* на «Обзоре» — одна строка, сами советы по группам — на странице advice */
function adviceRow(gs) {
  gs.forEach(p => loadAdvice(p.id));
  const L = gs.map(p => (D.advice || {})[p.id] || {}), run = L.find(a => a.run && a.run.running), left = L.flatMap(a => (a.recs || []).filter(r => !((a.run || {}).done || []).includes(r.id))), can = left.filter(r => !r.blocked).length;
  return ['zap', 'Советы', run ? 'Применяю' + (run.run.step ? ': ' + run.run.step : '…') : can ? `${pl(can, 'совет', 'совета', 'советов')} можно применить сразу` : left.length ? pl(left.length, 'совет', 'совета', 'советов') : 'Как реже попадать под блокировки', () => go('advice')];
}
function vAdvice() {
  const gs = groups().filter(p => D.nodes[p.id]); gs.forEach(p => loadAdvice(p.id));
  return [h('button', { type: 'button', class: 'back', onclick: () => go('overview') }, ic('chevL'), 'Обзор'), pageH('Советы', 'Что поменять, чтобы ноды реже блокировали'),
    h('div', { style: 'max-width:760px' }, gs.map(p => { const a = (D.advice || {})[p.id] || {}, some = (a.recs || []).length || (a.run && (a.run.running || (a.run.log || []).length));
      return [gs.length > 1 ? h('div', { class: 'ns-g' }, p.name) : null, a.err ? h('div', { class: 'notice', style: 'margin-bottom:18px' }, h('span', { class: 'i' }, ic('alert')), h('div', { class: 'grow' }, h('b', null, 'Не загрузилось'), a.err), btn('Повторить', () => { loadAdvice(p.id, true); render(); }, 's'))
        : !a.recs ? h('div', { class: 'sk', style: 'height:120px;margin-bottom:18px' }) : some ? adviceCard(p, a) : h('div', { class: 'sheet hub-ok' }, ic('check'), h('span', null, h('b', null, 'Менять нечего'), h('small', null, 'Всё, что бот умеет улучшить, сделано')))]; }))];
}
function adviceCard(p, a) {
  const apply = (pid, ids) => e => busyBtn(e, async () => {
    try { const r = await api(`profiles/${pid}/advice/apply`, 'POST', { ids }); D.advice[pid] = { ...D.advice[pid], run: r.run, at: 0 }; loadAdvice(pid); toast('Применяю', 'Ход — в этой карточке, можно закрыть страницу'); }
    catch (x) { toast('Не получилось', x.message, 'bad'); }
  });
      const run = a.run || {}, recs = a.recs || [], ready = recs.filter(r => !r.blocked);
      return h('div', { class: 'sheet', style: 'padding:14px 16px;margin-bottom:12px;display:grid;gap:10px' },
        recs.map(r => h('details', { class: 'adv' },
          h('summary', { style: 'display:flex;align-items:center;gap:10px;cursor:pointer;list-style:none' },
            h('span', { style: 'flex:none;color:var(--ink-3);display:flex' }, ic(r.kind === 'bridge' ? 'route' : r.kind === 'xray' ? 'up' : r.kind === 'provider' ? 'server' : r.kind === 'join' || r.kind === 'fallback' || r.kind === 'balancer' ? 'layers' : r.kind === 'decoy' || r.kind === 'foreign' ? 'globe' : 'key')),
            h('span', { style: 'flex:1;min-width:0' }, r.title),
            (run.done || []).includes(r.id) ? h('span', { class: 'st ok', style: 'flex:none' }, 'сделано') : r.blocked ? h('span', { class: 'st warn', style: 'flex:none' }, 'нельзя') : null),
          h('div', { style: 'display:grid;gap:6px;margin:8px 0 4px 30px;font-size:13px' },
            h('div', { class: 'muted', style: 'white-space:normal' }, r.why),
            r.names && r.names.length ? h('div', { class: 'faint', style: 'white-space:normal' }, r.names.join(', ')) : null,
            r.blocked ? h('div', { style: 'white-space:normal;color:var(--warn)' }, 'Не получится: ' + r.blocked) : null,
            !run.running && !r.blocked && recs.length > 1 ? h('div', null, btn('Только это', apply(p.id, [r.id]), 's ghost')) : null))),
        run.running ? h('div', { class: 'notice', style: 'margin:0' }, h('span', { class: 'i' }, ic('refresh')), h('div', null, h('b', null, 'Применяю' + (run.step ? ': ' + run.step : '')),
          'Ноды обновляются по одной, клиенты переподключатся за несколько секунд.')) : null,
        (run.log || []).length ? h('details', { open: run.running || null }, h('summary', null, run.running ? 'Журнал' : 'Журнал последнего применения'),
          h('pre', { class: 'mono', style: 'white-space:pre-wrap;font-size:12px;margin:8px 0 0;max-height:260px;overflow:auto' }, run.log.slice(-60).join('\n')),
          run.running ? null : h('div', { style: 'margin-top:10px' }, logBtn(`profiles/${p.id}/advice/log`))) : null,
        h('div', { class: 'chips' },
          !run.running && ready.length ? btn(ready.length > 1 ? 'Применить всё' : 'Применить', apply(p.id, ready.map(r => r.id)), 's primary', 'zap') : null,
          !run.running ? btn('Проверить заново', () => loadAdvice(p.id, true), 's', 'refresh') : null));
}

/* окупаемость нод: цена против людей, простой, цена клиента, запас мест */
const EC = {};
function econLoad(pid, force) {
  const S = EC[pid];
  if (!force && S && (S.loading || Date.now() - S.at < 120e3)) return S;
  EC[pid] = { ...(S || {}), loading: true, at: Date.now() };
  api(`profiles/${pid}/econ`).then(d => { EC[pid] = { d, at: Date.now() }; }).catch(e => { EC[pid] = { err: e.message, at: Date.now() }; }).then(() => render(true));
  return EC[pid];
}
function econAsk(pid, title, hint, val, body) {
  let v = val == null ? '' : String(val);
  modal({ title, icon: ['wallet', 'run'], body: h('div', { class: 'form' }, fld('Рублей в месяц', h('input', { class: 'inp', inputmode: 'decimal', value: v, oninput: e => { v = e.target.value; } }), hint)),
    actions: [{ l: 'Отмена' }, { l: 'Сохранить', cls: 'primary', fn: async close => {
      try { await api(`profiles/${pid}/econ`, 'POST', body(v.trim())); close(); econLoad(pid, true); render(); } catch (x) { toast('Не получилось', x.message, 'bad'); } } }] });
}
const EC_MARK = { idle: ['простаивает', 'warn'], full: ['заполнена', 'bad'], off: ['выключена, но оплачена', 'warn'] };
function econSection() {
  const gs = groups(); if (!gs.length) return null;
  const pid = gs.some(g => g.id === UI.econPid) ? UI.econPid : gs[0].id, S = econLoad(pid), d = S.d;
  const tile = (v, l, warn) => h('div', { class: 'sheet', style: 'padding:14px 16px;min-width:0' }, h('b', { class: 'num', style: 'font-size:20px;display:block;' + (warn ? 'color:var(--warn)' : '') }, v), h('div', { class: 'muted', style: 'font-size:13px' }, l));
  const head = [h('p', { class: 'muted', style: 'margin:0 0 12px' }, 'По данным за 7 дней.'),
    gs.length > 1 ? h('div', { style: 'margin-bottom:12px' }, seg(gs.map(g => ({ v: g.id, l: g.name })), pid, v => { UI.econPid = v; render(); }, 'Группа')) : null];
  if (!d) return h('section', { class: 'section' }, head, S.err ? empty('alert', 'Не загрузилось', S.err, btn('Повторить', () => { econLoad(pid, true); render(); }, 'primary')) : h('div', { class: 'sk', style: 'height:200px' }));
  const R = d.room, shown = UI.econAll ? d.rows : d.rows.slice(0, 8);
  const room = !d.cap ? ['Прогноз мест', 'Укажите в «Автоматизации» группы, сколько людей тянет одна нода, — бот скажет, когда их перестанет хватать.']
    : R && R.days != null ? [R.days <= 0 ? 'Мест уже не хватает' : `Мест хватит примерно на ${pl(R.days, 'день', 'дня', 'дней')}`, `Пик сейчас ${R.peak ?? '—'} из ${R.top}, прибавляется около ${Math.round(R.grow)} в неделю.`]
    : R ? [R.grow == null ? 'Мест пока хватает' : 'Мест хватает', `Пик ${R.peak ?? '—'} из ${R.top}` + (R.grow == null ? '. Для прогноза нужна неделя наблюдений.' : ', заметного роста нет.')] : null;
  return h('section', { class: 'section' }, head,
    h('div', { style: 'display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;margin-bottom:12px' },
      tile(rubK(d.kop), 'ноды в месяц' + (d.unknown ? `, без ${pl(d.unknown, 'ноды', 'нод', 'нод')} без цены` : '')),
      d.waste ? tile(rubK(d.waste), 'из них впустую', true) : null,
      tile(d.per_client != null ? rubK(d.per_client) : '—', d.clients ? `на клиента, их ${d.clients}` : 'на клиента: нужен включённый Страж'),
      d.profit != null ? tile(rubK(d.profit), 'остаётся после оплаты нод', d.profit < 0) : null),
    d.error ? h('div', { class: 'hint', style: 'margin-bottom:10px' }, 'Цены серверов загрузились не все: ' + d.error) : null,
    room ? h('div', { class: 'sheet', style: 'padding:14px 16px;margin-bottom:12px' }, h('b', null, room[0]), h('div', { class: 'muted', style: 'margin-top:2px' }, room[1])) : null,
    h('div', { class: 'list' }, shown.map(r => h('button', { type: 'button', class: 'li', style: 'align-items:flex-start', onclick: () => econAsk(pid, r.name, r.manual ? 'Своя цена. Сотрите, чтобы брать цену из кабинета.' : 'Для нод, цену которых бот не знает сам.', r.kop == null ? '' : r.kop / 100, v => ({ uuid: r.uuid, cost: v })) },
      h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't' }, r.name),
        h('div', { class: 's', style: 'white-space:normal' }, [r.peak == null ? 'ещё нет замеров' : `до ${pl(r.peak, 'человека', 'человек', 'человек')} сразу`, r.avg != null ? `в среднем ${dec(r.avg)}` : '', r.bytes ? gbs(r.bytes) : '', r.per ? `${rubK(r.per)} на человека` : ''].filter(Boolean).join(' · ')),
        EC_MARK[r.mark] ? h('span', { class: 'st ' + EC_MARK[r.mark][1], style: 'margin-top:6px;display:inline-flex' }, EC_MARK[r.mark][0]) : null),
      r.kop == null ? h('span', { style: 'color:var(--ink-3);flex:none;font-size:13px' }, 'указать цену') : h('b', { class: 'num', style: 'flex:none' }, rubK(r.kop))))),
    h('div', { class: 'chips', style: 'margin-top:10px' },
      d.rows.length > 8 ? btn(UI.econAll ? 'Свернуть' : `Все ноды (${d.rows.length})`, () => { UI.econAll = !UI.econAll; render(); }, 's ghost') : null,
      btn(d.income ? `Доход с клиента: ${rub(d.income)}` : 'Указать доход с клиента', () => econAsk(pid, 'Доход с клиента', 'Сколько в среднем приносит один клиент в месяц. По нему бот посчитает, что остаётся после оплаты нод.', d.income || '', v => ({ income: v })), 's')));
}
