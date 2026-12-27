'use strict';
/* Вид «Сигнал»: цвет экрана — состояние нод, каждая нода — клеточка. Включается в «Интерфейс и тема».
   Здесь только разметка: данные, действия и подтверждения — те же, что у обычного вида (app.js). */

const signalOn = () => document.documentElement.classList.contains('signal');

/* ok — все данные есть и всё работает; bad — есть ноды без связи или не проходящие из России;
   wait — данных ещё нет или панель не ответила: зелёным такое не показываем */
function sgState() {
  const all = groups(), gs = all.filter(p => !inBg(p.id)), ns = allNodes().filter(n => !inBg(n.pid));
  const off = ns.filter(offline), blk = ns.filter(n => !offline(n) && !n.disabled && ruState(n) === 'bad');
  const errs = gs.filter(p => D.nerr[p.id]), loading = gs.some(p => !D.nodes[p.id] && !D.nerr[p.id]);
  const mood = off.length + blk.length ? 'bad' : errs.length || loading || !gs.length ? 'wait' : 'ok';
  return { ns, off, blk, errs, loading, mood,
    word: mood === 'ok' ? 'Всё работает' : off.length ? 'Авария' : blk.length ? 'Блокировка' : errs.length ? 'Не все данные' : gs.length ? 'Проверяю…' : all.length ? 'Всё в фоне' : 'Нет групп', back: all.length - gs.length };
}
const SG_MOODS = ['sg-ok', 'sg-bad', 'sg-wait'];
function sgApplyMood() {
  const r = document.documentElement, was = SG_MOODS.find(c => r.classList.contains(c));
  const now = signalOn() ? 'sg-' + (D.st && D.st.role !== 'paused' && !D.err ? sgState().mood : 'wait') : null;
  if (was === now) return;
  r.classList.remove(...SG_MOODS); if (now) r.classList.add(now);
  tgColors();
}
const sgCell = n => { const c = conn(n).cls; return c === 'ok' ? 'on' : c === 'off' ? 'off' : c === 'run' ? 'run' : 'bad'; };
/* крупная надпись всегда в одну строку: чем длиннее, тем мельче */
const sgBig = (text, max, side = 40) => h('h1', { class: 'sg-big', style: `font-size:min(${max}px, calc((min(100vw, 600px) - ${side}px) / ${(Math.max(4, text.length) * (/[А-яё]/.test(text) ? 0.82 : 0.68)).toFixed(2)}))` }, text);

function sgHero() {
  const s = sgState(), { ns, off, blk } = s, k = off.length + blk.length;
  const online = ns.reduce((a, n) => a + (n.online || 0), 0), live = online.toLocaleString('ru-RU');
  const people = `${plural(online, 'человек', 'человека', 'человек')} онлайн`;
  const big = k ? pl(k, 'нода', 'ноды', 'нод') : s.loading && !ns.length ? 'Минуту…' : live;
  const blkText = blk.length === 1 ? 'не проходит из России' : 'не проходят из России';
  const sub = !k ? (s.loading && !ns.length ? 'загружаю данные с панелей' : people)
    : off.length && blk.length ? `${off.length} без связи, ${blk.length} ${blkText}` : off.length ? 'не на связи' : blkText;
  const cnt = { on: 0, bad: 0, run: 0, off: 0 };
  // проблемные — первыми, выключенные — последними: «дырки» видно сразу
  const cells = ns.map(n => ({ n, c: sgCell(n) })).sort((a, b) => SG_ORDER[a.c] - SG_ORDER[b.c] || a.n.name.localeCompare(b.n.name));
  cells.forEach(x => { cnt[x.c]++; });
  const leg = (c, text) => cnt[c] ? h('span', null, h('i', { class: 'sg-c ' + c }), `${cnt[c]} ${text}`) : null;
  return h('section', { class: 'sg-hero' },
    sgBig(big, 92), h('p', { class: 'sg-sub' }, sub),
    ns.length ? h('div', { class: 'sg-cells' + (ns.length > 60 ? ' many' : ''), role: 'group', 'aria-label': 'Все ноды' }, cells.map(({ n, c }) =>
      h('button', { type: 'button', class: 'sg-c ' + c, title: `${n.name} — ${conn(n).word}`, 'aria-label': `${n.name}: ${conn(n).word}`, onclick: () => go('node/' + n.id) }))) : null,
    h('div', { class: 'sg-leg' }, leg('bad', 'с проблемой'), leg('run', 'в работе'), leg('on', cnt.on === 1 ? 'работает' : 'работают'), leg('off', cnt.off === 1 ? 'выключена' : 'выключены'),
      k && online ? h('span', null, `${live} ${people}`) : null),
    h('p', { class: 'sg-note' }, D.cachedAt ? `Данные на ${clock(D.cachedAt)}, обновляю…` : D.mon && D.mon.every ? `Проверка из России раз в ${Math.round(D.mon.every / 60)} мин` + (s.back ? ` · ${pl(s.back, 'группа', 'группы', 'групп')} в фоне` : '') : null));
}

/* список нод на телефоне: квадратик страны закрашен — работает, пустой — выключена */
function sgCards(list) {
  return h('div', { class: 'cards sg-cards' }, list.map(n => { const c = conn(n), exit = bridgeExit(n);
    return h('button', { type: 'button', class: 'node-card' + (UI.sel.has(n.id) ? ' sel' : ''), onclick: () => UI.selMode ? toggleSel(n.id) : go('node/' + n.id) },
      UI.selMode ? h('span', { class: 'cb-m' + (UI.sel.has(n.id) ? ' on' : '') }, UI.sel.has(n.id) ? ic('check') : null) : h('span', { class: 'sg-cc ' + sgCell(n) }, n.country || '—'),
      h('div', { class: 'grow' }, h('div', { class: 't' }, h('span', { class: 'nm' }, n.name)),
        h('div', { class: 's' + (['bad', 'warn'].includes(c.cls) || (n.connected && !n.disabled && loadHot(n.load).length) ? ' alert' : '') }, [c.word, outdated(n) ? 'старая версия' : '', rentSoon(n) ? 'аренда кончается' : '', n.connected && !n.disabled ? loadHot(n.load).map(k => `${LOAD_W[k]} ${n.load[k]}%`).join(', ') : '', exit ? `вход моста → ${exit.name}` : ''].filter(Boolean).join(' · '))),
      n.connected && !n.disabled && n.online != null ? h('b', { class: 'sg-on', 'aria-label': `${n.online} онлайн` }, n.online) : null); }));
}

/* шапка карточки ноды; цвет карточки — состояние этой ноды */
const sgNodeMood = n => { const c = sgCell(n); return c === 'bad' ? 'sg-bad' : c === 'off' ? 'sg-wait' : 'sg-ok'; };
function sgNodeHead(n) {
  const c = conn(n);
  return h('div', { class: 'drawer-h sg-node-h' },
    h('div', { style: 'min-width:0;flex:1' }, sgBig(n.name, 42, 104),
      h('p', { class: 'sg-sub' }, n.busy_job ? h('button', { type: 'button', class: 'sg-job', onclick: () => go('task/' + n.busy_job) }, c.word) : c.word, (n.connected && !n.disabled && n.online != null ? `, ${n.online} ${plural(n.online, 'человек', 'человека', 'человек')} онлайн` : '')),
      h('p', { class: 'sg-note' }, `${n.domain || n.address} · ${n.group}${n.profile ? ' · ' + n.profile : ''}`)),
    h('button', { type: 'button', class: 'icon-btn x', onclick: closeOverlay, 'aria-label': 'Закрыть' }, ic('x')));
}
/* нагрузка: процессор, память, диск — сколько занято из скольких; что на пределе, выделено и объяснено */
const sgSize = b => { const g = b / 2 ** 30; return g.toFixed(g >= 9.95 ? 0 : 1).replace('.', ','); };
const SG_HELP = { mem: 'Память почти кончилась: нода может зависать и рвать связь. Перезагрузка освободит её на время, надёжнее — сервер побольше или ещё одна нода в этой стране.',
  disk: 'Место на диске кончается: обновления могут не пройти, а журналы — остановить ноду.', cpu: 'Процессор на пределе: у клиентов падает скорость. Поможет ещё одна нода в этой стране.' };
function sgLoad(n, d) {
  const l = { ...(n.load || {}), ...((d && d.load) || {}) };
  if (l.cpu == null && l.mem == null) return null;
  const hot = loadHot(l), of = (free, total) => total ? `${sgSize(total - free)} из ${sgSize(total)} ГБ` : '';
  const row = (k, name, sub) => { const v = l[k], tone = hot.includes(k) ? ' hot' : v >= LOAD_LIM[k] - 10 ? ' near' : '';
    return h('div', { class: 'sg-load' + tone }, h('div', { class: 'sg-load-h' }, h('span', null, name), h('span', { class: 'sub' }, v == null ? '' : sub), h('b', null, v == null ? '—' : v + '%')),
      h('div', { class: 'sg-bar', 'aria-hidden': 'true' }, Array.from({ length: 10 }, (_, i) => h('i', { class: 'sg-c ' + (v != null && i < Math.max(v > 0 ? 1 : 0, Math.round(v / 10)) ? 'on' : 'off') })))); };
  const late = l.disk != null && l.disk_at && l.at - l.disk_at > 1800;
  return h('div', { class: 'sheet sg-cpu' },
    row('cpu', 'Процессор', l.cores ? pl(l.cores, 'ядро', 'ядра', 'ядер') : ''),
    row('mem', 'Память', of(l.mem_total * (1 - l.mem / 100), l.mem_total)),
    row('disk', 'Диск', of(l.disk_free, l.disk_total)),
    hot.map(k => h('div', { class: 'sg-load-tip' }, ic('alert'), h('span', null, SG_HELP[k]))),
    h('div', { class: 'sg-load-f' }, l.rx != null ? h('span', null, `Трафик ↓ ${dec(l.rx)} ↑ ${dec(l.tx)} Мбит/с`) : null,
      l.at ? h('span', null, 'замер ' + ago(l.at * 1000) + (late ? `, диск ${ago(l.disk_at * 1000)}` : '')) : null,
      l.disk == null ? h('span', null, 'диск бот видит, только когда может войти по SSH и включено «Следить за нагрузкой»') : null));
}

/* нижнее меню словами */
function sgTabbar(cur) {
  const tab = (id, l, cnt, on) => { const c = cnt && cnt(); return h('button', { type: 'button', 'aria-current': on ? 'page' : null, onclick: () => navGo(id) }, h('span', null, l), c ? h('span', { class: 'cnt', 'aria-label': `требуют внимания: ${c}` }, c) : null); };
  const by = id => NAV.find(x => x.id === id);
  return h('nav', { class: 'tabbar sg-tabbar', 'aria-label': 'Разделы' },
    tab('overview', 'Обзор', null, cur === 'overview'), tab('nodes', 'Ноды', by('nodes').cnt, cur === 'nodes'), tab('groups', 'Группы', null, cur === 'groups'),
    tab('more', 'Ещё', () => by('activity').cnt() + by('decisions').cnt(), ['more', 'decisions', 'activity', 'settings', 'stats', 'clients', 'guard', 'agent'].includes(cur)),
    h('button', { type: 'button', class: 'plus', onclick: () => openDeploy(), 'aria-label': 'Добавить ноды' }, ic('plus')));
}

/* ── группы: у каждой свои клеточки, проблемная видна без открытия ── */
const SG_ORDER = { bad: 0, run: 1, on: 2, off: 3 };
const sgMini = ns => h('div', { class: 'sg-mini', 'aria-hidden': 'true' }, ns.map(n => ({ n, c: sgCell(n) })).sort((a, b) => SG_ORDER[a.c] - SG_ORDER[b.c]).map(x => h('i', { class: 'sg-c ' + x.c, 'data-bad': x.c === 'bad' ? x.n.id : null })));
/* нажатие по карточке группы: белая клеточка (или рядом с ней — она мелкая) — сразу нода, пометка — список проблемных, остальное — группа */
function sgGroupTap(e, p, ill) {
  if (e.detail && e.target.closest('.st.bad') && ill.length) {
    if (ill.length === 1) return go('node/' + ill[0].id);
    UI.nf = { ...UI.nf, status: 'attn', cc: null, q: '', group: String(p.id) }; return go('nodes');
  }
  let best = null, dist = 26;
  if (e.detail) for (const c of e.currentTarget.querySelectorAll('[data-bad]')) { const r = c.getBoundingClientRect(), d = Math.hypot(e.clientX - r.left - r.width / 2, e.clientY - r.top - r.height / 2); if (d < dist) { best = c; dist = d; } }
  go(best ? 'node/' + best.dataset.bad : 'group/' + p.id);
}
function sgGroupRow(p) {
  const ns = allNodes().filter(n => n.pid === p.id), bad = ns.filter(ill).length, online = ns.reduce((a, n) => a + (n.online || 0), 0);
  const who = p.kind === 'user' ? p.created_by_label : p.kind === 'shared' ? 'от администратора' : '';
  const word = D.nerr[p.id] ? 'панель не отвечает' : bad ? `${bad} требуют внимания` : '';
  return h('button', { type: 'button', class: 'sheet sg-group', onclick: e => sgGroupTap(e, p, ns.filter(ill)) },
    h('span', { class: 'hd' }, h('b', null, p.name), word ? h('span', { class: 'st bad' }, bad === 1 && !D.nerr[p.id] ? '1 требует внимания' : word) : null),
    ns.length ? sgMini(ns) : null,
    h('span', { class: 'ft' }, [D.nodes[p.id] ? pl(ns.length, 'нода', 'ноды', 'нод') : D.nerr[p.id] ? '' : 'загружаю…', online ? `${online.toLocaleString('ru-RU')} онлайн` : '', who, inBg(p.id) ? 'в фоне' : ''].filter(Boolean).join(' · ')));
}
const sgGroups = gs => h('div', { class: 'sg-groups' }, gs.map(sgGroupRow));

/* «Ещё»: тема под рукой, без похода в настройки */
const sgThemeCard = () => h('div', { class: 'sg-dark' }, h('h2', null, 'Тема'),
  seg([{ v: 'auto', l: 'Авто' }, { v: 'light', l: 'День' }, { v: 'dark', l: 'Ночь' }], themePref, v => { setTheme(v); render(); }, 'Тема'),
  h('p', null, 'Ночью фон чёрный, цветом светятся только цифры и клеточки. «Авто» — как в Telegram.'));

/* итог в мастере: крупная сумма и сразу — хватает ли баланса */
function sgWizSum(cost, total, bal, why) {
  if (!cost) return total ? pl(total, 'нода', 'ноды', 'нод') : h('span', { class: 'faint' }, why);
  return [h('b', { class: 'sg-total' }, rubK(cost)), h('span', null, pl(total, 'нода', 'ноды', 'нод') + (bal == null ? '' : bal < cost ? ` · не хватает ${rubK(cost - bal)}` : ` · на балансе ${rubK(bal)}`))];
}
