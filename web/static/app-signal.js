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
  // хосты под отдельным наблюдением: сами ноды в порядке, но «Всё работает» — уже неправда
  const hs = ((D.mon || {}).groups || []).filter(g => gs.some(p => p.id === g.id)).flatMap(g => g.nodes || []).filter(x => x.kind === 'host' && x.data && !x.parent), hb = hs.filter(x => x.fail * 2 > x.data).length, hw = hs.some(x => x.fail);
  return { ns, off, blk, errs, loading, mood,
    word: mood === 'ok' ? (hb ? (hb > 1 ? 'Сбои хостов' : 'Сбой хоста') : hw ? 'Ноды в сети' : 'Всё работает') : off.length ? 'Авария' : blk.length ? 'Блокировка' : errs.length ? 'Не все данные' : gs.length ? 'Проверяю…' : all.length ? 'Всё в фоне' : 'Нет групп', back: all.length - gs.length };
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
/* процессор, память и диск под именем ноды — вместо «На связи»: раз есть свежие замеры, она на связи */
const SG_MET = { cpu: ['Процессор', '<rect x="4" y="4" width="12" height="12" rx="1.6"/><path d="M7 2v2m3-2v2m3-2v2M7 16v2m3-2v2m3-2v2M2 7h2m-2 3h2m-2 3h2M16 7h2m-2 3h2m-2 3h2"/>'],
  mem: ['Память', '<rect x="1.5" y="5" width="17" height="8" rx="1"/><path d="M7 8v2m6-2v2M3 13v2m3.5-2v2m3.5-2v2m3.5-2v2m3.5-2v2"/>'],
  disk: ['Диск', '<path d="M1.8 11 5 5.2a1.8 1.8 0 0 1 1.6-1h6.8a1.8 1.8 0 0 1 1.6 1l3.2 5.8"/><rect x="1.5" y="10.5" width="17" height="5.5" rx="1.6"/><circle cx="14.8" cy="13.25" r=".85" stroke="none" fill="currentColor"/>'] };
const sgFresh = n => { const l = n.load || {}; return conn(n).cls === 'ok' && n.connected && !n.disabled && !n.busy_job && l.mem != null && (!l.at || Date.now() / 1000 - l.at < 2400); };
const sgMetrics = l => h('span', { class: 'sg-met' }, Object.keys(SG_MET).map(k => { const v = l[k], t = v == null ? 'none' : v >= LOAD_LIM[k] ? 'hot' : v >= LOAD_LIM[k] - 10 ? 'near' : '';
  return h('span', { class: t, role: 'img', 'aria-label': `${SG_MET[k][0]} ${v == null ? 'нет данных' : v + '%'}` + (t === 'hot' ? ', на пределе' : t === 'near' ? ', близко к пределу' : '') },
    h('i', { html: `<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${SG_MET[k][1]}</svg>` }), v == null ? '—' : v + '%'); }));
const sgCountry = cc => { if (cc === 'US') return 'США'; if (cc === 'GB') return 'Британия'; try { const x = new Intl.DisplayNames(['ru'], { type: 'region' }).of(cc); return x && x !== cc ? x : ''; } catch (e) { return ''; } };
/* много нод — складываем по странам: с бедой и одиночные видны сразу, остальное раскрывается. Поиск, фильтр и выбор показывают всё подряд */
function sgCards(list) {
  const f = UI.nf, flat = list.length <= 12 || UI.selMode || f.cc || (parse().name === 'nodes' && (f.q.trim() || f.status !== 'all')) || f.sort !== 'attn';
  if (flat) return h('div', { class: 'cards sg-cards' }, list.map(sgCard));
  const by = new Map(), top = [], off = [], open = UI.nOpen || (UI.nOpen = {}), key = parse().arg || '';
  for (const n of list) { if (n.disabled) off.push(n); else if (ill(n)) top.push(n); else { const c = n.country || '—'; by.has(c) ? by.get(c).push(n) : by.set(c, [n]); } }
  const fold = (id, head, sub, ns, on) => h('details', { class: 'sheet nd-fold', open: open[key + id] || null, ontoggle: e => { if (!!open[key + id] !== e.target.open) { open[key + id] = e.target.open; render(); } } },
    h('summary', null, h('span', { class: 'sg-cc ' + (id === 'off' ? 'off' : 'on') }, id === 'off' ? ic('unplug') : id), h('span', { class: 'grow' }, h('b', null, head), h('small', null, sub)), on ? h('b', { class: 'sg-on', 'aria-label': `${on} онлайн` }, on.toLocaleString('ru-RU')) : null, ic('chevD')),
    open[key + id] ? h('div', { class: 'cards sg-cards' }, ns.map(sgCard)) : null);
  const one = [], many = []; for (const [c, ns] of by) (ns.length > 1 ? many : one).push([c, ns]);
  const sum = ns => ns.reduce((s, n) => s + (n.online || 0), 0), hot = ns => ns.filter(n => loadHot(n.load).length).length, old = ns => ns.filter(outdated).length;
  return h('div', { class: 'nd-all' }, top.length || one.length ? h('div', { class: 'cards sg-cards' }, top.map(sgCard)) : null,
    many.sort((a, b) => b[1].length - a[1].length).map(([c, ns]) => fold(c, sgCountry(c.toUpperCase()) || c, [pl(ns.length, 'нода', 'ноды', 'нод'), hot(ns) ? `под нагрузкой ${hot(ns)}` : '', old(ns) ? `старая версия у ${old(ns)}` : ''].filter(Boolean).join(' · '), ns, sum(ns))),
    one.length ? h('div', { class: 'cards sg-cards' }, one.map(x => sgCard(x[1][0]))) : null,
    off.length ? fold('off', 'Выключены', pl(off.length, 'нода', 'ноды', 'нод'), off) : null);
}
function sgCard(n) {
  const c = conn(n), exit = bridgeExit(n);
  return h('button', { type: 'button', class: 'node-card' + (UI.sel.has(n.id) ? ' sel' : ''), onclick: () => UI.selMode ? toggleSel(n.id) : go('node/' + n.id) },
      UI.selMode ? h('span', { class: 'cb-m' + (UI.sel.has(n.id) ? ' on' : '') }, UI.sel.has(n.id) ? ic('check') : null) : h('span', { class: 'sg-cc ' + sgCell(n) }, n.country || '—'),
      h('div', { class: 'grow' }, h('div', { class: 't' }, h('span', { class: 'nm' }, n.name)),
        sgFresh(n) ? sgMetrics(n.load) : null,
        (t => t ? h('div', { class: 's' + (['bad', 'warn'].includes(c.cls) ? ' alert' : '') }, t) : null)([sgFresh(n) ? '' : c.word, outdated(n) ? 'старая версия' : '', rentSoon(n) ? 'аренда кончается' : '', exit ? `вход моста → ${exit.name}` : ''].filter(Boolean).join(' · '))),
      n.connected && !n.disabled && n.online != null ? h('b', { class: 'sg-on', 'aria-label': `${n.online} онлайн` }, n.online) : null);
}

/* шапка карточки ноды; цвет карточки — состояние этой ноды */
const sgNodeMood = n => { const c = sgCell(n); return c === 'bad' ? 'sg-bad' : c === 'off' ? 'sg-wait' : 'sg-ok'; };
function sgNodeHead(n) {
  const c = conn(n), land = sgCountry((n.country || '').toUpperCase());
  // страна — справа от имени; рядом с длинным именем ей тесно — тогда в строке с адресом
  const room = Math.min(innerWidth, 600) - (nativeBack ? 40 : 104), side = land && n.name.length * 42 * (/[А-яё]/.test(n.name) ? 0.86 : 0.76) + land.length * 9 + 40 <= room;      // в Telegram крестика нет — «Назад» его
  return h('div', { class: 'drawer-h sg-node-h' },
    h('div', { style: 'min-width:0;flex:1' }, side ? h('div', { class: 'sg-name' }, sgBig(n.name, 42, 104), h('span', { class: 'sg-land' }, h('i', { html: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true"><path d="M12 21.5c4.2-4.6 6.8-8.2 6.8-11.7a6.8 6.8 0 0 0-13.6 0c0 3.5 2.6 7.1 6.8 11.7z"/><circle cx="12" cy="9.8" r="2.2"/></svg>' }), land)) : sgBig(n.name, 42, 104),
      h('p', { class: 'sg-sub' }, n.busy_job ? h('button', { type: 'button', class: 'sg-job', onclick: () => go('task/' + n.busy_job) }, c.word) : c.word, (n.connected && !n.disabled && n.online != null ? `, ${n.online} ${plural(n.online, 'человек', 'человека', 'человек')} онлайн` : '')),
      h('p', { class: 'sg-note' }, `${land && !side ? land + ' · ' : ''}${n.domain || n.address} · ${n.group}${n.profile ? ' · ' + n.profile : ''}`)),
    h('button', { type: 'button', class: 'icon-btn x', onclick: closeOverlay, 'aria-label': 'Закрыть' }, ic('x')));
}
/* нижнее меню словами */
function sgTabbar(cur) {
  const tab = (id, l, cnt, on) => { const c = cnt && cnt(); return h('button', { type: 'button', 'data-tab': id, 'aria-current': on ? 'page' : null, onclick: () => navGo(id) }, h('span', null, l), c ? h('span', { class: 'cnt', 'aria-label': `требуют внимания: ${c}` }, c) : null); };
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
  const word = D.nerr[p.id] ? 'панель не отвечает' : bad ? `${bad} требуют внимания` : '', U = (D.nodes[p.id] || {}).usual || {};
  return h('button', { type: 'button', class: 'sheet sg-group', onclick: e => sgGroupTap(e, p, ns.filter(ill)) },
    h('span', { class: 'hd' }, h('b', null, p.name), word ? h('span', { class: 'st bad' }, bad === 1 && !D.nerr[p.id] ? '1 требует внимания' : word) : U.state ? h('span', { class: 'st warn' }, U.state === 'low' ? 'людей меньше обычного' : 'людей больше обычного') : null),
    ns.length ? sgMini(ns) : null,
    h('span', { class: 'ft' }, [D.nodes[p.id] ? pl(ns.length, 'нода', 'ноды', 'нод') : D.nerr[p.id] ? '' : 'загружаю…', online ? `${online.toLocaleString('ru-RU')} онлайн` + (U.usual ? `, обычно ~${U.usual.toLocaleString('ru-RU')}` : '') : '', who, inBg(p.id) ? 'в фоне' : ''].filter(Boolean).join(' · ')));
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
