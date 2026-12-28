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

function statsCards() {
  loadStats();
  const S = D.stats || {};
  const B = S.blocks, C = S.costs;
  const by = UI.statsBy || 'locations';
  const steps = (D.mon && D.mon.steps) || {};
  const fixName = k => k === 'self' ? 'восстановилась сама' : k === 'replace' ? 'новая нода' : k === 'removed' ? 'нода убрана' : steps[k] || k;
  const rows = B ? B[by].filter(r => r.nodes || r.blocks) : [];
  const blocksCard = h('section', { class: 'section' },
    h('div', { class: 'section-h', style: 'flex-wrap:wrap;row-gap:8px' }, h('h2', null, 'Где блокируют реже'), h('span', { class: 'faint', style: 'font-size:13px' }, (B ? B.days : UI.statsDays || 90) + ' дней'),
      h('select', { class: 'sel', 'aria-label': 'Разрез', style: 'margin-left:auto;max-width:200px', onchange: e => { UI.statsBy = e.target.value; render(); } },
        STATS_BY.map(([k, l]) => h('option', { value: k, selected: by === k || null }, l)))),
    !B ? h('div', { class: 'sk', style: 'height:160px' })
      : !rows.length ? h('div', { class: 'sheet', style: 'padding:16px' }, h('div', { class: 'muted' }, by === 'locations' || by === 'configs'
        ? 'Пока нечего сравнивать: бот начнёт записывать блокировки нод, купленных через него, с этой версии.'
        : 'Пока нет данных в этом разрезе: сети нод бот узнаёт в фоне (обновите через минуту), настройки и соседей записывает с новых блокировок.'))
      : h('div', { class: 'list' }, rows.slice(0, 12).map(r => {
        const top = Object.entries(r.fixes).sort((a, b) => b[1] - a[1])[0];
        return h('div', { class: 'li' },
          by === 'locations' ? h('span', { class: 'flag', style: 'font-size:20px;width:28px;text-align:center' }, r.flag || '🏳') : h('div', { class: 'ic-tile' }, ic('box')),
          h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't', style: 'white-space:normal' }, r.label || 'не указано', r.mark ? h('span', { class: 'st ' + (r.mark === 'rare' ? 'ok' : 'warn'), style: 'margin-left:8px' }, r.mark === 'rare' ? 'реже остальных' : 'чаще остальных') : null),
            h('div', { class: 's', style: 'white-space:normal' }, [pl(r.nodes, 'нода', 'ноды', 'нод'), epText(r), r.foreign ? `${r.foreign} из них не в частоте` : '', r.dirty ? `${pl(r.dirty, 'IP достался', 'IP достались', 'IP достались')} уже заблокированным` : '',
              r.blips ? pl(r.blips, 'короткий сбой', 'коротких сбоя', 'коротких сбоев') : '',
              r.partial ? pl(r.partial, 'частичная', 'частичные', 'частичных') : '', r.calm ? pl(r.calm, "сомнительный случай", "сомнительных случая", "сомнительных случаев") : '',
              r.alive30 != null ? `30 дней без блокировок: ${r.alive30}% нод` : '', r.hours != null ? `блокировка ~${dec(r.hours)} ч` : '', top && !['self', 'removed'].includes(top[0]) ? 'чаще помогало: ' + fixName(top[0]) : '',
              r.outages ? pl(r.outages, 'падение сервера', 'падения сервера', 'падений сервера') : ''].filter(Boolean).join(' · ')),
            (r.who || []).length ? h('details', { class: 'more-opts' }, h('summary', { style: 'padding:4px 0;font-size:13px' }, 'Какие ноды: ' + (r.label || 'не указано')),
              h('div', { class: 's', style: 'white-space:normal' }, r.who.map(w => w.name + (w.bans ? ` — ${pl(w.bans, 'блокировка', 'блокировки', 'блокировок')}` : '')).join(', '))) : null),
          r.rate ? h('div', { style: 'text-align:right;flex:none' }, h('b', { class: 'num', style: 'font-size:17px;' + (r.mark === 'often' ? 'color:var(--warn)' : '') }, dec(r.rate)),
            h('div', { class: 's', style: 'font-size:12px;color:var(--ink-3)' }, rateSpan(r) || 'в месяц на ноду')) : h('span', { class: 's', style: 'flex:none;font-size:13px;color:var(--ink-3)' }, rate(r)));
      })));
  const rent = groups().flatMap(p => D.rent[p.id] || []).filter(x => x.src !== 'lux');
  const monthly = rent.filter(x => x.auto_renew !== false).reduce((s, x) => s + (x.price_kop || 0), 0);
  const costCard = h('section', { class: 'section' },
    h('div', { class: 'section-h' }, h('h2', null, 'Расходы'), h('span', { class: 'faint', style: 'font-size:13px' }, '30 дней')),
    !C ? h('div', { class: 'sk', style: 'height:160px' }) : h('div', { class: 'list' },
      h('div', { class: 'li' }, h('div', { class: 'ic-tile' }, ic('server')), h('div', { class: 'grow' }, h('div', { class: 't' }, 'Аренда в месяц'),
        h('div', { class: 's' }, rent.length ? `${pl(rent.filter(x => x.auto_renew !== false).length, 'сервер', 'сервера', 'серверов')} с автопродлением` : 'серверы бота в Bobr Cloud')), h('b', { class: 'num' }, rubK(monthly))),
      C.kinds.map(k => h('div', { class: 'li' }, h('div', { class: 'ic-tile' }, ic(k.kind === 'reip' ? 'globe' : k.kind === 'replace' ? 'refresh' : 'box')),
        h('div', { class: 'grow' }, h('div', { class: 't' }, k.label), h('div', { class: 's' }, pl(k.n, 'раз', 'раза', 'раз'))), h('span', { class: 'num' }, rubK(k.kop)))),
      h('div', { class: 'li' }, h('div', { class: 'grow' }, h('b', null, 'Разово за 30 дней'), h('div', { class: 's', style: 'white-space:normal' }, 'по задачам бота: покупки, замены, докупка и смены IP')),
        h('b', { class: 'num' }, rubK(C.total_kop)))),
    C && (C.hosters || []).length ? [h('div', { class: 'section-h', style: 'margin-top:16px' }, h('h2', { style: 'font-size:15px' }, 'Во что обошлись блокировки'),
      h('span', { class: 'faint', style: 'font-size:13px' }, 'замены и смены IP по хостерам')),
      h('div', { class: 'list' }, C.hosters.map(x => h('div', { class: 'li' }, h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't', style: 'white-space:normal' }, x.label),
        h('div', { class: 's' }, pl(x.n, 'раз', 'раза', 'раз'))), h('span', { class: 'num' }, rubK(x.kop)))))] : null);
  return { blocksCard, costCard, B };
}
/* «Обзор»: итоги одной карточкой и вход в раздел */
function statsSection() {
  const { B } = statsCards(), o = B && B.overall;
  return h('section', { class: 'section' }, h('div', { class: 'section-h' }, h('h2', null, 'Блокировки'), btn('Статистика', () => go('stats'), 'ghost s more')),
    !B ? h('div', { class: 'sk', style: 'height:80px' }) : h('button', { type: 'button', class: 'sheet', style: 'display:block;width:100%;text-align:left;padding:16px;cursor:pointer;border:0;color:inherit;font:inherit', onclick: () => go('stats') },
      h('div', null, B.total ? `${pl(B.total_episodes ?? B.total, 'блокировка', 'блокировки', 'блокировок')} за ${B.days} дней` + (o && o.rate != null ? ` · ${dec(o.rate)} в месяц на ноду` : '') : `За ${B.days} дней блокировок не было`),
      h('div', { class: 'muted', style: 'margin-top:4px' }, B.ai ? 'Нейросеть: ' + B.ai.summary.slice(0, 160) + (B.ai.summary.length > 160 ? '…' : '') : 'Хостеры, подсети, проверки соседей и разбор нейросетью — в «Статистике».')));
}
/* раздел «Статистика» */
function vStats() {
  const { blocksCard, costCard, B } = statsCards(), o = B && B.overall, days = UI.statsDays || 90;
  const tile = (v, l, warn) => h('div', { class: 'sheet', style: 'padding:14px 16px;min-width:0' }, h('b', { class: 'num', style: 'font-size:22px;display:block;' + (warn ? 'color:var(--warn)' : '') }, v), h('div', { class: 'muted', style: 'font-size:13px' }, l));
  const top = B && (B.hosters || []).filter(r => r.mark === 'often').sort((a, b) => b.rate - a.rate)[0];
  return [
    pageH('Статистика', 'Где и почему блокируют ноды, разбор нейросетью и расходы'),
    h('div', { class: 'toolbar' }, seg([[30, '30 дней'], [90, '90 дней'], [180, '180 дней'], [365, 'Год']].map(([v, l]) => ({ v, l })), days,
      v => { UI.statsDays = v; loadStats(true); render(); }, 'Период')),
    !B ? h('div', { class: 'sk', style: 'height:90px;margin-bottom:16px' }) : h('div', { style: 'display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;margin-bottom:20px' },
      tile(o ? o.nodes : 0, 'нод под наблюдением'), tile(B.total_episodes ?? B.total, 'блокировок' + (B.foreign ? `, ${B.foreign} не в частоте` : ''), B.total > 0),
      tile(o && o.rate != null ? dec(o.rate) : '—', 'в месяц на ноду' + (o && rateSpan(o) ? ', ' + rateSpan(o) : '')), tile(o && o.alive30 != null ? o.alive30 + '%' : '—', 'работают 30 дней без блокировок'),
      top ? tile(top.label.length > 18 ? top.label.slice(0, 17) + '…' : top.label, `чаще всех: ${dec(top.rate)} в месяц`, true) : null),
    h('div', { class: 'grid2' }, blocksCard, B ? banSignals(B) || h('div') : h('div')),
    B ? aiCard(B) : null,
    B ? recentBlocks(B) : null,
    costCard,
    econSection(),
  ];
}
/* последние блокировки со снимком ноды */
const OUT = { down: 'сервер не отвечал', node_down: 'нода на сервере не работала', server_off: 'сервер был выключен у хостера',
  panel: 'панель не видела ноду', offline: 'панель тоже не видела ноду', dns: 'домен вёл не на сервер ноды', ip_moved: 'домен вёл не на сервер ноды', ru_partial: 'частичная: не у всех чекеров' };
const OUT_WHY = { rent: 'закончилась аренда', off: 'сервер был выключен у хостера', host: 'сервер оплачен — сбой у хостера' };
/* блокировки и поломки серверов — отдельно: лежащий сервер не открывается отовсюду, это не бан */
function recentBlocks(B) {
  return [blockList(B, B.recent || [], 'Последние блокировки', '', 'recentAll'),
    blockList(B, B.outages || [], 'Сбои серверов', 'не блокировки, в частоту не входят', 'outagesAll')];
}
function blockList(B, rs, title, note, all) {
  if (!rs.length) return null;
  const steps = (D.mon && D.mon.steps) || {};
  const fixName = k => !k ? '' : k === 'self' ? 'восстановилась сама' : k === 'replace' ? 'новая нода' : k === 'removed' ? 'нода убрана' : k === 'disabled' ? 'ноду выключили в панели' : steps[k] || k;
  const dur = b => { const s = (b.end || Date.now() / 1000) - b.start; return s < 3600 ? Math.max(1, Math.round(s / 60)) + ' мин' : s < 86400 ? Math.round(s / 3600) + ' ч' : pl(Math.round(s / 86400), 'день', 'дня', 'дней'); };
  return h('section', { class: 'section' }, h('div', { class: 'section-h' }, h('h2', null, title), note ? h('span', { class: 'faint', style: 'font-size:13px' }, note) : null),
    h('div', { class: 'list' }, rs.slice(0, UI[all] ? 40 : note ? 5 : 10).map(b => h('div', { class: 'li' },
      h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't', style: 'white-space:normal' }, b.name && b.flag && !b.name.includes(b.flag) ? b.flag + ' ' + b.name : b.name || '—'),
        h('div', { class: 's', style: 'white-space:normal' }, [new Date(b.start * 1000).toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }), groups().length > 1 ? b.group : '', OUT[b.cause] || '', OUT_WHY[b.why] || '',
          b.hoster || b.holder || '', b.net24 || '', b.port ? 'порт ' + b.port : '', b.stealth ? 'уникальные настройки' : '',
          b.usual >= 10 && b.online != null ? `онлайн ${b.online} вместо обычных ${b.usual}` : b.users != null ? `${b.users} онлайн` : '', b.how ? HOW[b.how] || '' : '', b.neigh ? NEIGH[b.neigh] : '', b.fix ? (['removed', 'disabled'].includes(b.fix) ? '' : 'помогло: ') + fixName(b.fix) : ''].filter(Boolean).join(' · '))),
      h('span', { class: 'st ' + (b.end ? '' : 'bad'), style: 'flex:none' }, b.lost ? 'не проверяется' : b.end ? dur(b) : 'идёт ' + dur(b))))),
    rs.length > (note ? 5 : 10) ? h('div', { class: 'chips', style: 'margin-top:10px' }, btn(UI[all] ? 'Свернуть' : `Показать все (${rs.length})`, () => { UI[all] = !UI[all]; render(); }, 's ghost')) : null);
}
const STATS_BY = [['locations', 'Локации'], ['hosters', 'Хостеры'], ['asns', 'Сети (ASN)'], ['nets', 'Подсети /24'], ['configs', 'Тарифы'],
  ['stealth', 'Уникальные настройки'], ['hy2', 'Hysteria2'], ['ports', 'Порты'], ['fps', 'TLS-отпечатки']];
const NEIGH = { subnet: 'режут и соседей — бан подсети или хостера', single: 'соседи открываются — узнали именно ноду',
  mixed: 'часть соседей тоже недоступна', unknown: 'живых соседей мало — вывода нет' };
/* нода не заблокирована: говорим только о соседях */
const NEIGH_CALM = { ...NEIGH, subnet: 'соседи из России не открываются — подсеть под угрозой', single: 'соседи из России открываются, с подсетью порядок', mixed: 'часть соседей из России не открывается' };
const HOW = { ip: 'закрыт весь IP', port: 'закрыт только порт ноды', closed: 'порт закрыт', tls: 'режут рукопожатие по имени',
  flow: 'IP открыт, замораживают соединение', freeze: 'замораживают сеть хостера после 16 КБ' };
/* сигналы из истории: пачки блокировок в одной сети за сутки и итоги проверок соседей по /24 */
function banSignals(B) {
  const cl = B.clusters || [], nb = Object.entries(B.neighbors || {});
  const mass = B.mass || [], hw = Object.entries(B.how || {}).sort((a, b) => b[1] - a[1]);
  if (!hw.length && !cl.length && !nb.length && !mass.length && !B.blips && !B.partial && !B.calm) return null;
  return h('section', { class: 'section' }, h('div', { class: 'section-h' }, h('h2', null, 'Почему блокируют'), h('span', { class: 'faint', style: 'font-size:13px' }, B.days + ' дней')),
    h('div', { class: 'list' },
      mass.slice(0, 4).map(m => h('div', { class: 'li' }, h('div', { class: 'ic-tile' }, ic('alert')), h('div', { class: 'grow', style: 'min-width:0' },
        h('div', { class: 't', style: 'white-space:normal' }, `${pl(m.n, 'нода', 'ноды', 'нод')} из ${m.nets} разных сетей пропали разом`),
        h('div', { class: 's', style: 'white-space:normal' }, new Date(m.start * 1000).toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) + ' · '
          + (m.lost ? 'после этого группу перестали проверять: похоже на сбой самой проверки — посмотрите подписку для чекеров' : 'общая причина: подписка чекеров, сбой проверки или утечка списка нод')
          + ' · в частоту не входят · ' + m.nodes.join(', '))))),
      B.foreign ? h('div', { class: 'li' }, h('div', { class: 'ic-tile' }, ic('info')), h('div', { class: 'grow', style: 'min-width:0' },
        h('div', { class: 't' }, `${B.foreign} не в частоте`),
        h('div', { class: 's', style: 'white-space:normal' }, 'Блокировки нод, о времени работы которых бот не знает: их ставили не через него. Теперь он следит и за ними'))) : null,
      B.blips ? h('div', { class: 'li' }, h('div', { class: 'ic-tile' }, ic('clock')), h('div', { class: 'grow', style: 'min-width:0' },
        h('div', { class: 't' }, pl(B.blips, 'короткий сбой', 'коротких сбоя', 'коротких сбоев')),
        h('div', { class: 's', style: 'white-space:normal' }, 'меньше трёх часов и прошли сами: скорее маршрут, чем бан. В частоту не входят'))) : null,
      B.partial ? h('div', { class: 'li' }, h('div', { class: 'ic-tile' }, ic('radar')), h('div', { class: 'grow', style: 'min-width:0' },
        h('div', { class: 't' }, pl(B.partial, 'частичная блокировка', 'частичные блокировки', 'частичных блокировок')),
        h('div', { class: 's', style: 'white-space:normal' }, 'нода не открывалась только у части чекеров. В частоту не входят'))) : null,
      B.calm ? h('div', { class: 'li' }, h('div', { class: 'ic-tile' }, ic('info')), h('div', { class: 'grow', style: 'min-width:0' },
        h('div', { class: 't' }, pl(B.calm, 'сомнительный случай', 'сомнительных случая', 'сомнительных случаев')),
        h('div', { class: 's', style: 'white-space:normal' }, 'чекеры ноду не видели, а онлайн на ней не просел. В частоту не входят'))) : null,
      hw.length ? h('div', { class: 'li' }, h('div', { class: 'ic-tile' }, ic('shield')), h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't' }, 'Что именно не проходит из России'),
        h('div', { class: 's', style: 'white-space:normal' }, hw.map(([k, n]) => `${n} — ${HOW[k] || k}`).join(' · ')))) : null,
      nb.length ? h('div', { class: 'li' }, h('div', { class: 'ic-tile' }, ic('radar')), h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't' }, 'Проверка соседей по /24 из России'),
        h('div', { class: 's', style: 'white-space:normal' }, nb.sort((a, b) => b[1] - a[1]).map(([k, n]) => `${n} — ${NEIGH[k] || k}`).join(' · ')))) : null,
      cl.slice(0, 6).map(c => h('div', { class: 'li' }, h('div', { class: 'ic-tile' }, ic('alert')), h('div', { class: 'grow', style: 'min-width:0' },
        h('div', { class: 't', style: 'white-space:normal' }, `${pl(c.n, 'нода', 'ноды', 'нод')} за сутки в ${c.key}`),
        h('div', { class: 's', style: 'white-space:normal' }, new Date(c.start * 1000).toLocaleDateString('ru-RU') + ' · ' + c.nodes.join(', ')))))));
}
/* разбор нейросетью: последний отчёт и вопрос своими словами (только администратор — ключ его) */
function aiCard(B) {
  const r = UI.aiAns || B.ai, CONF = { high: ['bad', 'уверенно'], medium: ['warn', 'вероятно'], low: ['', 'слабый сигнал'] };
  const ask = e => busyBtn(e, async () => {
    try { UI.aiAns = await api('stats/ask', 'POST', { question: UI.aiQ || '', days: B.days }); render(); }
    catch (x) { toast('Нейросеть не ответила', x.message, 'bad'); }
  });
  if (!isAdmin() && !r) return null;
  return h('section', { class: 'section' }, h('div', { class: 'section-h' }, h('h2', null, 'Разбор нейросетью'),
      r ? h('span', { class: 'faint', style: 'font-size:13px' }, ago(r.ts * 1000) + ' · по ' + pl(r.blocks, 'блокировке', 'блокировкам', 'блокировкам')) : null),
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

/* ── группа, «Хосты»: какие хосты панели проверять из России отдельно (по умолчанию — без нод, например обход белых
   списков) и как они проходят. Хосты нод видны и на карточках нод; их и балансировщики можно включить вручную. ── */
const HKIND = { loose: 'без ноды', node: 'вход ноды', balancer: 'балансировщик', disabled: 'выключен в панели', '': '' };
function loadHosts(pid, force) {
  D.hw = D.hw || {};
  const x = D.hw[pid];
  if (!force && x && (x.loading || Date.now() - x.at < 60e3)) return;
  D.hw[pid] = { ...(x || {}), loading: true, at: Date.now() };
  api(`profiles/${pid}/hosts/watch`).then(r => { D.hw[pid] = { ...r, at: Date.now() }; }, e => { D.hw[pid] = { err: e.message, at: Date.now() }; }).then(() => render(true));
}
function hostState(x) {
  const m = x.mon;
  if (!m || !m.data) return { cls: '', t: m ? 'чекеры его не видят' : 'ещё не проверялся' };
  const ms = Object.values(m.by || {}).map(v => v[2]).filter(Boolean);
  const best = ms.length ? ` · ${Math.min(...ms)} мс` : '';
  if (m.status === 'down' || m.fail * 2 > m.data) return { cls: 'bad', t: `не проходит у ${m.fail} из ${m.data} чекеров` };
  if (m.fail) return { cls: 'warn', t: `не проходит у ${m.fail} из ${m.data}${best}` };
  return { cls: 'ok', t: `проходит у ${m.data} из ${m.data}${best}` };
}
/* Нажатия отмечаются сразу, без ожидания сервера и перерисовки списка: копятся в HW.want и уходят одним запросом, когда человек
   остановился. Порядок и состав списка не меняются, пока не сменили фильтр, — строка не убегает из-под пальца. */
const HW = { want: {}, sending: {}, timer: {}, view: null };
const hwOn = (pid, x) => ((HW.want[pid] || {})[x.uuid] ?? (HW.sending[pid] || {})[x.uuid] ?? x.watched);
function hwSet(pid, list, on) {
  const w = HW.want[pid] = HW.want[pid] || {};
  list.forEach(x => { w[x.uuid] = on; });
  clearTimeout(HW.timer[pid]); HW.timer[pid] = setTimeout(() => hwSave(pid), 700);
}
async function hwSave(pid) {
  clearTimeout(HW.timer[pid]);
  const w = HW.want[pid]; if (HW.sending[pid] || !w || !Object.keys(w).length) return;
  HW.sending[pid] = w; HW.want[pid] = {}; hwPaint();
  const send = on => { const uuids = Object.keys(w).filter(u => w[u] === on); return uuids.length ? api(`profiles/${pid}/hosts/watch`, 'POST', { uuids, on }) : null; };
  const done = on => ((D.hw[pid] || {}).hosts || []).forEach(x => { if (w[x.uuid] === on) { x.watched = on; if (!on) x.mon = null; } });
  try { await send(true); done(true); await send(false); done(false); HW.saved = Date.now(); HW.sending[pid] = null; }
  catch (e) { HW.sending[pid] = null; toast('Не сохранилось', e.message + '. Переключатели вернул как было', 'bad'); render(); }
  hwPaint(); hwSave(pid);
}
['pagehide', 'visibilitychange'].forEach(t => addEventListener(t, () => { if (t === 'pagehide' || document.hidden) Object.keys(HW.want).forEach(hwSave); }, true));
function hwPaint() {      // только числа и состояние сохранения: сам список не трогаем
  const v = HW.view, box = document.querySelector('[data-hw]'); if (!v || !box) return;
  const all = ((D.hw || {})[v.pid] || {}).hosts || [], n = all.filter(x => hwOn(v.pid, x)).length;
  const set = (k, t) => { const e = box.querySelector(`[data-hw-${k}]`); if (e && e.textContent !== t) e.textContent = t; };
  set('n', `Проверяются ${n} из ${all.length}`);
  const busy = HW.sending[v.pid] || Object.keys(HW.want[v.pid] || {}).length;
  set('save', busy ? 'Сохраняю…' : HW.saved ? 'Сохранено. Первые результаты — в течение 5 минут' : 'Нажмите на строку, чтобы включить или выключить. Сохраняется само.');
  const can = v.list.filter(x => x.kind !== 'disabled'), on = can.filter(x => hwOn(v.pid, x)).length;
  [['on', 'Включить', can.length - on], ['off', 'Выключить', on]].forEach(([k, t, c]) => { set(k, `${t} ${v.part ? 'показанные' : 'все'} (${c})`); const b = box.querySelector(`[data-hw-${k}]`); if (b) b.disabled = !c; });
}
function hostsWatch(pid) {   // «Группа → Хосты → Проверка из России»
  if (UI.hg !== pid) { UI.hg = pid; UI.hq = ''; UI.hf = ''; UI.ht = ''; HW.saved = 0; HW.view = null; }   // поиск и фильтры — свои у каждой группы
  loadHosts(pid);
  const x = (D.hw || {})[pid], p = groups().find(g => g.id === pid);
  if (!p) return null;
  if (!x || (!x.hosts && !x.err)) return h('div', { class: 'sk', style: 'height:240px' });
  if (!x.hosts) return h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('alert')), h('div', { class: 'grow' }, h('b', null, 'Список хостов не загрузился'), x.err), btn('Повторить', () => loadHosts(pid, true), 's'));
  const q = (UI.hq || '').trim().toLowerCase(), f = UI.hf || '', t = UI.ht || '', key = [q, f, t].join('\n');
  const text = y => [y.remark, y.address, HKIND[y.kind], ...(y.tags || [])].join(' ').toLowerCase();
  const fits = y => (!q || text(y).includes(q)) && (!t || (t[0] === '#' ? (y.tags || []).includes(t.slice(1)) : y.kind === t)) && (!f || hwOn(pid, y) === (f === 'on'));
  let v = HW.view;
  if (!v || v.pid !== pid || v.key !== key) {
    const ids = x.hosts.filter(fits); ids.sort((a, b) => hwOn(pid, b) - hwOn(pid, a));     // включённые сверху — на момент открытия
    v = HW.view = { pid, key, ids: ids.map(y => y.uuid) };
  }
  const by = Object.fromEntries(x.hosts.map(y => [y.uuid, y]));
  v.list = v.ids.map(u => by[u]).filter(Boolean); v.part = !!(q || f || t);
  if (!v.part) v.list.push(...x.hosts.filter(y => !v.ids.includes(y.uuid)));               // появились в панели, пока экран открыт
  const state = y => { const s = hostState(y); return h('div', { class: 'ru ' + s.cls, style: 'margin-top:4px;white-space:normal;' + (s.cls === 'warn' ? 'color:var(--warn)' : s.cls ? '' : 'color:var(--ink-3)') }, s.t); };
  const row = y => {
    const off = y.kind === 'disabled', slot = h('div', null, !off && hwOn(pid, y) ? state(y) : null);
    return h(off ? 'div' : 'label', { class: 'li hw-row' },
      h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't', style: 'white-space:normal' }, y.remark || y.address),
        h('div', { class: 's', style: 'white-space:normal' }, [y.address + (y.port ? ':' + y.port : ''), HKIND[y.kind], y.hidden ? 'скрытый' : '',
          (y.tags || []).length ? 'теги ' + y.tags.join(', ') : '', y.watched && y.mon && y.mon.checked_at ? 'проверен ' + ago(y.mon.checked_at * 1000) : ''].filter(Boolean).join(' · ')),
        y.hidden && Array.isArray(y.reach) ? (y.reach.length
          ? h('div', { class: 's', style: 'white-space:normal;margin-top:4px' }, 'в подписке через: ' + y.reach.join(', '))
          : h('div', { class: 's', style: 'white-space:normal;margin-top:4px;color:var(--warn)' },
            'Скрытый и не входит ни в один балансировщик — его нет в подписке: ни клиенты, ни чекеры его не видят. Добавьте ему тег, который подхватывает балансировщик (например NORMAL или тег страны)')) : null, slot),
      off ? null : toggle(hwOn(pid, y), on => { hwSet(pid, [y], on); slot.replaceChildren(...(on ? [state(y)] : [])); hwPaint(); }, 'Проверять ' + (y.remark || y.address)));
  };
  const chip = (l, on, fn) => h('button', { type: 'button', class: 'chip', 'aria-pressed': String(on), onclick: () => { fn(); render(); } }, l);
  const count = fn => x.hosts.filter(fn).length, tags = [...new Set(x.hosts.flatMap(y => y.tags || []))].sort((a, b) => count(y => (y.tags || []).includes(b)) - count(y => (y.tags || []).includes(a)));
  const kinds = ['node', 'loose', 'balancer'].filter(k => count(y => y.kind === k));
  const many = on => { hwSet(pid, v.list.filter(y => y.kind !== 'disabled' && hwOn(pid, y) !== on), on); render(); };
  setTimeout(hwPaint);
  return h('div', { 'data-hw': '1' },
    h('div', { class: 'section-h' }, h('h2', { 'data-hw-n': '1' })),
    h('div', { class: 'muted', style: 'margin-bottom:14px' }, 'Чекеры проверяют включённые хосты отдельно, и бот сообщит, если хост перестанет проходить. Сам он включает только хосты без нод, например обход белых списков.'),
    !x.enabled ? h('div', { class: 'notice', style: 'margin-bottom:10px' }, h('span', { class: 'i' }, ic('radar')), h('div', { class: 'grow' }, 'У группы не включён мониторинг — без подписки чекеры хосты не проверят.')) : null,
    x.enabled && !x.known ? h('div', { class: 'muted', style: 'margin-bottom:10px' }, 'Бот разберёт, какие хосты без нод, при следующем опросе чекеров — до 5 минут.') : null,
    h('label', { class: 'field-s hw-q' }, ic('search'), h('span', { class: 'sr' }, 'Поиск'),
      h('input', { 'data-k': 'hq', type: 'search', placeholder: 'Название, адрес или тег', value: UI.hq || '', oninput: e => { UI.hq = e.target.value; render(); } })),
    h('div', { class: 'chips em-cats', 'data-keep': 'hw-f' },
      chip('Все', !f && !t, () => { UI.hf = UI.ht = ''; }), chip('Включённые', f === 'on', () => { UI.hf = f === 'on' ? '' : 'on'; }), chip('Выключенные', f === 'off', () => { UI.hf = f === 'off' ? '' : 'off'; }),
      kinds.length > 1 ? kinds.map(k => chip({ node: 'Входы нод', loose: 'Без ноды', balancer: 'Балансировщики' }[k], t === k, () => { UI.ht = t === k ? '' : k; })) : null,
      tags.slice(0, 20).map(g => chip(g, t === '#' + g, () => { UI.ht = t === '#' + g ? '' : '#' + g; }))),
    v.list.length ? h('div', { class: 'hw-bar' },
      h('div', { class: 'chips' }, h('button', { type: 'button', class: 'btn s primary', 'data-hw-on': '1', onclick: () => many(true) }), h('button', { type: 'button', class: 'btn s', 'data-hw-off': '1', onclick: () => many(false) })),
      h('div', { class: 'hint', role: 'status', 'data-hw-save': '1' })) : null,
    v.list.length ? h('div', { class: 'list' }, v.list.map(row)) : empty('search', 'Таких хостов нет', x.hosts.length ? 'Измените поиск или фильтр.' : 'В панели пока нет хостов.'));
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
function adviceSection(gs) {
  gs.forEach(p => loadAdvice(p.id));
  const A = D.advice || {};
  const rows = gs.map(p => ({ p, a: A[p.id] || {} })).filter(({ a }) => (a.recs && a.recs.length) || (a.run && (a.run.running || (a.run.log || []).length)));
  if (!rows.length) return null;
  const apply = (pid, ids) => e => busyBtn(e, async () => {
    try { const r = await api(`profiles/${pid}/advice/apply`, 'POST', { ids }); D.advice[pid] = { ...D.advice[pid], run: r.run, at: 0 }; loadAdvice(pid); toast('Применяю', 'Ход — в этой карточке, можно закрыть страницу'); }
    catch (x) { toast('Не получилось', x.message, 'bad'); }
  });
  return h('section', { class: 'section' },
    h('div', { class: 'section-h' }, h('h2', null, 'Рекомендации'), h('span', { class: 'faint', style: 'font-size:13px' }, 'чтобы реже блокировали · нажмите, чтобы раскрыть')),
    rows.map(({ p, a }) => {
      const run = a.run || {}, recs = a.recs || [], ready = recs.filter(r => !r.blocked);
      return h('div', { class: 'sheet', style: 'padding:14px 16px;margin-bottom:12px;display:grid;gap:10px' },
        gs.length > 1 ? h('b', null, p.name, h('span', { class: 'faint', style: 'font-weight:400;margin-left:8px;font-size:13px' }, pl(recs.length, 'совет', 'совета', 'советов'))) : null,
        recs.map(r => h('details', { class: 'adv' },
          h('summary', { style: 'display:flex;align-items:center;gap:10px;cursor:pointer;list-style:none' },
            h('span', { style: 'flex:none;color:var(--ink-3);display:flex' }, ic(r.kind === 'bridge' ? 'route' : r.kind === 'xray' ? 'up' : r.kind === 'provider' ? 'server' : r.kind === 'join' || r.kind === 'fallback' ? 'layers' : r.kind === 'decoy' || r.kind === 'foreign' ? 'globe' : 'key')),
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
    }));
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
  const head = [h('div', { class: 'section-h' }, h('h2', null, 'Окупаемость нод'), h('span', { class: 'faint', style: 'font-size:13px' }, 'за 7 дней')),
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
