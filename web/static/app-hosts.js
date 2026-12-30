'use strict';
/* «Группа → Хосты → Проверка из России»: сбои сверху, полоска за сутки у каждого, подробности — на странице хоста.
   По умолчанию бот проверяет все хосты, которые доходят до клиентов; выключенные вручную не трогает. */
const HKIND = { loose: 'Без ноды', node: 'Вход ноды', balancer: 'Балансировщик', disabled: 'Выключен в панели', '': '—' };
function loadHosts(pid, force) {
  D.hw = D.hw || {};
  const x = D.hw[pid];
  if (!force && x && (x.loading || Date.now() - x.at < 60e3)) return;
  D.hw[pid] = { ...(x || {}), loading: true, at: Date.now() };
  api(`profiles/${pid}/hosts/watch`).then(r => { D.hw[pid] = { ...r, at: Date.now() }; }, e => { D.hw[pid] = { ...(x && x.hosts ? x : {}), err: e.message, at: Date.now() }; }).then(() => render(true));
}
/* Переключили — отмечаем сразу, на сервер уходит одним запросом чуть позже; не сохранилось — возвращаем как было. */
const HW = { want: {}, sending: {}, timer: {} };
const hwOn = (pid, x) => x.kind !== 'disabled' && ((HW.want[pid] || {})[x.uuid] ?? (HW.sending[pid] || {})[x.uuid] ?? x.watched);
function hwSet(pid, list, on) {
  const w = HW.want[pid] = HW.want[pid] || {};
  list.forEach(x => { w[x.uuid] = on; });
  clearTimeout(HW.timer[pid]); HW.timer[pid] = setTimeout(() => hwSave(pid), 500); render();
}
async function hwSave(pid) {
  clearTimeout(HW.timer[pid]);
  const w = HW.want[pid]; if (HW.sending[pid] || !w || !Object.keys(w).length) return;
  HW.sending[pid] = w; HW.want[pid] = {};
  const send = on => { const uuids = Object.keys(w).filter(u => w[u] === on); return uuids.length ? api(`profiles/${pid}/hosts/watch`, 'POST', { uuids, on }) : null; };
  const done = on => ((D.hw[pid] || {}).hosts || []).forEach(x => { if (w[x.uuid] === on) { x.watched = on; if (!on) x.mon = null; } });
  try { await send(true); done(true); await send(false); done(false); HW.sending[pid] = null; }
  catch (e) { HW.sending[pid] = null; toast('Не сохранилось', e.message + '. Вернул как было', 'bad'); }
  render(true); hwSave(pid);
}
['pagehide', 'visibilitychange'].forEach(t => addEventListener(t, () => { if (t === 'pagehide' || document.hidden) Object.keys(HW.want).forEach(hwSave); }, true));
/* {k: ok | warn | bad | wait | off, ok, all, ms} */
function hostState(pid, x) {
  if (!hwOn(pid, x)) return { k: 'off' };
  if (((D.hw || {})[pid] || {}).enabled === false) return { k: 'nosub' };
  const m = x.mon; if (!m || !m.data) return { k: 'wait' };
  const ms = Object.values(m.by || {}).map(v => v[2]).filter(Boolean);
  return { k: m.status === 'down' || m.fail * 2 > m.data ? 'bad' : m.fail ? 'warn' : 'ok', ok: m.data - m.fail, all: m.data, ms: ms.length ? Math.min(...ms) : null };
}
const HS_RANK = { bad: 0, warn: 1, wait: 2, nosub: 2, ok: 3, off: 4 }, HS_WORD = { nosub: 'Проверка не подключена', ok: 'Доступен', warn: 'Доступен не всем', bad: 'Недоступен', wait: 'Ждём первую проверку', off: 'Проверка выключена' };
const hostLost = x => x.hidden && Array.isArray(x.reach) && !x.reach.length;     // скрыт и не входит ни в один балансировщик
/* флаг стоит в самом названии — вынимаем его в свою колонку */
function hostName(x) {
  const m = /[\u{1F1E6}-\u{1F1FF}]{2}/u.exec(x.remark || '');
  return { flag: m ? m[0] : '', name: (m ? x.remark.replace(m[0], '') : x.remark || '').replace(/\s+/g, ' ').trim() || x.address };
}
const hostAddr = x => x.address + (x.port ? ':' + x.port : '');
const hostPill = s => h('span', { class: 'hs-p ' + (s.all ? s.k : ''), 'aria-label': HS_WORD[s.k] }, s.all ? `${s.ok}/${s.all}` : s.k === 'wait' ? '…' : '—');
/* полоса в списке — только «сейчас»: 24 деления, красных столько, какая доля чекеров не открыла хост */
const hostBar = s => { const n = s.all ? Math.round(24 * s.ok / s.all) : -1; return h('div', { class: 'hs-up', 'aria-hidden': 'true' }, Array.from({ length: 24 }, (_, i) => h('i', { class: n < 0 ? '' : i < n ? 'o' : 'b' }))); };
const hostErr = (pid, x) => h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('alert')), h('div', { class: 'grow' }, h('b', null, 'Список хостов не загрузился'), x.err), btn('Повторить', () => loadHosts(pid, true), 's'));
function hostsWatch(pid) {
  if (UI.hg !== pid) Object.assign(UI, { hg: pid, hq: '', hf: '', ht: '', hsel: null });   // поиск и фильтры — свои у каждой группы
  loadHosts(pid);
  const X = (D.hw || {})[pid];
  if (!X || (!X.hosts && !X.err)) return h('div', { class: 'sk', style: 'height:240px' });
  if (!X.hosts) return hostErr(pid, X);
  const all = X.hosts.map((x, i) => ({ x, i, s: hostState(pid, x), n: hostName(x) })), q = (UI.hq || '').trim().toLowerCase(), f = UI.hf || '', t = UI.ht || '', sel = UI.hsel;
  const bad = all.filter(r => r.s.k === 'bad' || r.s.k === 'warn'), on = all.filter(r => r.s.k !== 'off'), dis = all.filter(r => r.x.kind === 'disabled').length;
  const match = r => (!q || [r.x.remark, hostAddr(r.x), HKIND[r.x.kind], ...(r.x.tags || [])].join(' ').toLowerCase().includes(q)) && (!t || (t[0] === '#' ? (r.x.tags || []).includes(t.slice(1)) : t === 'lost' ? hostLost(r.x) : r.x.kind === t));
  const fits = r => match(r) && (f === 'bad' ? bad.includes(r) : f === 'off' ? r.s.k === 'off' : r.s.k !== 'off');
  const list = all.filter(fits).sort((a, b) => HS_RANK[a.s.k] - HS_RANK[b.s.k] || (a.x.kind === 'disabled') - (b.x.kind === 'disabled') || a.i - b.i);
  const rest = f || (!q && !t) ? 0 : all.filter(r => r.s.k === 'off' && match(r)).length, long = !sel && !q && !t && f !== 'bad' && list.length > 20 && !UI.hAll;
  const flt = (v, l, n, cls) => h('button', { type: 'button', class: cls || '', 'aria-pressed': String(f === v), onclick: () => { UI.hf = v; render(); } }, l + (n ? ' ' + n : ''));
  const row = r => { const { x, s, n } = r, lost = hostLost(x), can = x.kind !== 'disabled';
    return h('button', { type: 'button', class: 'hs-row' + (s.k === 'off' ? ' off' : ''), 'data-host': x.uuid, disabled: sel && !can || null, 'aria-pressed': sel ? String(sel.has(x.uuid)) : null,
      onclick: () => { if (!sel) return go(`group/${pid}/hosts/${x.uuid}`); sel.has(x.uuid) ? sel.delete(x.uuid) : sel.add(x.uuid); render(); } },
      sel ? h('input', { type: 'checkbox', class: 'ns-ck', checked: sel.has(x.uuid) || null, disabled: !can || null, tabindex: '-1', style: 'pointer-events:none', 'aria-hidden': 'true' }) : h('span', { class: 'fl' }, n.flag || ic(x.kind === 'balancer' ? 'layers' : 'globe')),
      h('span', { style: 'min-width:0' }, h('span', { class: 'nm', style: 'display:block' }, n.name), h('span', { class: 'ad' + (lost ? ' warn' : ''), style: lost ? 'display:block' : null }, lost ? 'Скрыт, клиенты его не получают' : [h('span', null, x.address), x.port ? h('span', null, ':' + x.port) : null]), s.k === 'off' ? null : hostBar(s)),
      s.k === 'off' ? null : [hostPill(s), h('span', { class: 'ms' }, s.ms ? `${s.ms} мс` : '—')]); };
  const sum = h(bad.length ? 'button' : 'div', { type: bad.length ? 'button' : null, class: 'sheet hs-sum ' + (bad.some(r => r.s.k === 'bad') ? 'sg-t-hot' : bad.length ? 'sg-t-near' : 'sg-t-ok'), onclick: bad.length ? () => { UI.hf = f === 'bad' ? '' : 'bad'; UI.hq = UI.ht = ''; render(); } : null },
    h('span', null, h('small', null, 'Под наблюдением'), h('b', null, `${on.length} из ${all.length}`), dis ? h('small', null, `${dis} ${dis === 1 ? 'выключен' : 'выключены'} в панели`) : null),
    h('span', { class: 'st2' }, h('span', null, h('b', null, !X.enabled ? 'Проверка не идёт' : !on.length ? 'Ничего не выбрано' : bad.length ? 'Есть сбои' : on.every(r => r.s.k === 'wait') ? 'Ждём проверку' : 'Сбоев нет'),
      h('small', null, !X.enabled ? 'У группы не включён мониторинг' : !on.length ? 'Выберите хосты ниже' : bad.length ? `${pl(bad.length, 'хост', 'хоста', 'хостов')}, показать` : on.every(r => r.s.k === 'wait') ? 'До 5 минут' : 'Проходят все проверенные')), bad.length ? ic('chevR') : null));
  const free = list.filter(r => r.x.kind !== 'disabled'), pick = sel ? all.filter(r => sel.has(r.x.uuid)) : [], toOn = pick.filter(r => r.s.k === 'off'), toOff = pick.filter(r => r.s.k !== 'off');
  const bulk = (rs, v) => { hwSet(pid, rs.map(r => r.x), v); UI.hsel = null; toast(v ? `Включил проверку: ${rs.length}` : `Выключил проверку: ${rs.length}`, v ? 'Первые результаты — в течение 5 минут' : ''); render(); };
  const setAuto = async v => { X.auto = v; render(); try { await api(`profiles/${pid}/monitor`, 'POST', { mon_auto: v }); if (v) { await api('monitor/check', 'POST').catch(() => {}); setTimeout(() => loadHosts(pid, true), 30e3); } toast(v ? 'Новые хосты бот добавит сам' : 'Проверяются только выбранные', v ? 'Нынешние появятся в течение 5 минут' : ''); loadHosts(pid, true); } catch (e) { X.auto = !v; toast('Не сохранилось', e.message, 'bad'); render(); } };
  return h('div', { class: 'hs' }, sum,
    X.enabled || sel ? null : hostNoSub(pid),
    sel || !X.enabled ? null : h('div', { class: 'list go-list', style: 'margin-bottom:14px' }, switchRow('Добавлять хосты самому', 'Новые попадут в проверку сразу. Выключенные вручную бот не трогает', X.auto !== false, setAuto)),
    X.enabled && !sel && on.length && on.every(r => r.s.k === 'wait') ? groupWhy(pid) : null,
    X.cover_err && !sel ? h('div', { class: 'notice', style: 'margin-bottom:14px' }, h('span', { class: 'i' }, ic('alert')), h('div', { class: 'grow' }, h('b', null, 'Не проверил сквады пользователя чекеров'), X.cover_err + '. Если новые хосты долго ждут первую проверку, добавьте ему их сквад в панели.')) : null,
    h('div', { class: 'hs-find' }, h('label', { class: 'field-s hw-q', style: 'margin:0' }, ic('search'), h('span', { class: 'sr' }, 'Поиск'),
      h('input', { 'data-k': 'hq', type: 'search', placeholder: 'Название, адрес или тег', value: UI.hq || '', oninput: e => { UI.hq = e.target.value; render(); } })),
      h('button', { type: 'button', class: 'icon-btn' + (t ? ' on' : ''), 'aria-label': 'Фильтр по типу и тегу', onclick: () => hostFilter(all) }, ic('sliders'))),
    h('div', { class: 'hs-flt' }, sel ? [h('b', null, `Отмечено: ${pick.length}`), h('button', { type: 'button', class: 'pick', onclick: () => { free.every(r => sel.has(r.x.uuid)) ? sel.clear() : free.forEach(r => sel.add(r.x.uuid)); render(); } }, free.length && free.every(r => sel.has(r.x.uuid)) ? 'Снять все' : `Отметить все (${free.length})`)]
      : [flt('', 'Все', on.length), flt('bad', 'Сбои', bad.length, bad.length ? 'warn' : ''), flt('off', 'Без проверки', all.length - on.length), h('button', { type: 'button', class: 'pick', onclick: () => { UI.hsel = new Set(); render(); } }, 'Выбрать')]),
    t ? h('div', { class: 'chips', style: 'margin-bottom:10px' }, h('button', { type: 'button', class: 'chip', 'aria-pressed': 'true', onclick: () => { UI.ht = ''; render(); } }, t[0] === '#' ? t.slice(1) : t === 'lost' ? 'Не в подписке' : HKIND[t], ' ', ic('x'))) : null,
    list.length ? [f === 'off' ? null : h('div', { class: 'hs-hd', 'aria-hidden': 'true' }, h('span', { style: 'grid-column:1/3' }, 'Хост'), h('span', null, 'Проходит'), h('span', null, 'Отклик')), h('div', { class: 'sheet hs-list sg-t-ok' }, list.slice(0, long ? 15 : list.length).map(row)), long ? h('div', { class: 'chips', style: 'margin-top:10px' }, btn(`Показать все (${list.length})`, () => { UI.hAll = true; render(); }, 's ghost')) : null]
      : f === 'bad' && !q && !t ? empty('check', 'Сбоев нет', 'Все проверенные хосты открываются из России.')
      : !all.length ? empty('search', 'Хостов нет', 'В панели пока нет хостов.') : !q && !t && f === 'off' ? empty('check', 'Проверяются все хосты', '') : !q && !t ? empty('radar', 'Ничего не проверяется', 'Выберите хосты, которые бот будет открывать из России.', btn('Выбрать хосты', () => { UI.hf = 'off'; UI.hsel = new Set(); render(); }, 'primary'))
      : empty('search', 'Таких хостов нет', rest ? '' : 'Измените поиск или фильтр.'),
    rest ? h('button', { type: 'button', class: 'btn s ghost', style: 'margin-top:10px', onclick: () => { UI.hf = 'off'; render(); } }, `Без проверки нашлось: ${rest}`) : null,
    sel ? h('div', { class: 'bulk', role: 'toolbar', 'aria-label': 'Проверка отмеченных' }, f === '' ? null : btn(`Включить${toOn.length ? ` (${toOn.length})` : ''}`, () => bulk(toOn, true), 's primary', null, { disabled: !toOn.length || null }), f === 'off' ? null : btn(`Выключить${toOff.length ? ` (${toOff.length})` : ''}`, () => bulk(toOff, false), 's', null, { disabled: !toOff.length || null }),
      h('span', { class: 'sp' }), btn('Готово', () => { UI.hsel = null; render(); }, 's')) : null);
}
function hostFilter(all) {
  const count = fn => all.filter(r => fn(r.x)).length, tags = [...new Set(all.flatMap(r => r.x.tags || []))].sort((a, b) => count(x => (x.tags || []).includes(b)) - count(x => (x.tags || []).includes(a)));
  let close; const chip = (v, l) => h('button', { type: 'button', class: 'chip', 'aria-pressed': String((UI.ht || '') === v), onclick: () => { UI.ht = UI.ht === v ? '' : v; if (UI.ht === 'disabled') UI.hf = 'off'; close(); render(); } }, l);
  const lost = count(hostLost);
  close = modal({ title: 'Показать хосты', low: true, body: h('div', { class: 'form' },
    fld('Тип', h('div', { class: 'chips' }, chip('', 'Любой'), ['node', 'loose', 'balancer', 'disabled'].filter(k => count(x => x.kind === k)).map(k => chip(k, `${HKIND[k]} ${count(x => x.kind === k)}`)), lost ? chip('lost', `Не в подписке ${lost}`) : null)),
    tags.length ? fld('Тег', h('div', { class: 'chips' }, tags.slice(0, 40).map(g => chip('#' + g, `${g} ${count(x => (x.tags || []).includes(g))}`)))) : null) });
}
/* ни один хост не проверен — причину спрашиваем сразу, по каждому чекеру */
function groupWhy(pid) {
  const W = D.gwhy || (D.gwhy = {}), x = W[pid];
  if (!x || (!x.loading && Date.now() - x.at > 60e3)) { W[pid] = { ...(x || {}), loading: true, at: Date.now() };
    api(`profiles/${pid}/hosts/why`).then(r => ({ r }), e => ({ r: { text: 'Не вышло выяснить: ' + e.message, by: [] } })).then(v => { W[pid] = { ...v, at: Date.now() }; render(true); }); }
  const r = W[pid].r;
  return h('div', { class: 'notice', style: 'margin-bottom:14px' }, h('span', { class: 'i' }, ic('radar')), h('div', { class: 'grow', style: 'overflow-wrap:anywhere' }, h('b', null, 'Почему ещё нет проверок'),
    !r ? 'Смотрю подписку и чекеры, до полминуты…' : [r.text, (r.by || []).map(b => h('div', { style: 'margin-top:6px' }, h('b', { style: 'display:inline' }, b[0] + ': '), b[1])),
      r.renew ? h('div', { class: 'chips', style: 'margin-top:10px' }, makeSub(pid, 's primary', true), btn('Указать другую', () => go(`group/${pid}/mon/sub`), 's')) : null]));
}
const hostNoSub = pid => h('div', { class: 'notice', style: 'margin-bottom:14px' }, h('span', { class: 'i' }, ic('alert')), h('div', { class: 'grow' }, h('b', null, 'Проверка из России не подключена'), 'Чекерам нужна подписка этой группы, без неё хосты не проверяются.',
  h('div', { class: 'chips', style: 'margin-top:10px' }, makeSub(pid, 's primary'), btn('Указать свою', () => go(`group/${pid}/mon/sub`), 's'))));
/* хост ещё ни разу не проверен — причина с сервера, один запрос на заход */
function hostWhy(pid, uuid) {
  const W = D.hwhy || (D.hwhy = {}), x = W[uuid];
  if (!x || (!x.loading && Date.now() - x.at > 120e3)) { W[uuid] = { ...(x || {}), loading: true, at: Date.now() };
    api(`profiles/${pid}/hosts/${uuid}/why`).then(r => r.text, e => 'Не вышло выяснить: ' + e.message).then(t => { W[uuid] = { text: t, at: Date.now() }; render(true); }); }
  const t = W[uuid].text;
  return h('div', { class: 'notice', style: 'margin-bottom:14px' }, h('span', { class: 'i' }, ic('radar')), h('div', { class: 'grow', style: 'overflow-wrap:anywhere' }, h('b', null, 'Почему ещё нет результата'), t || 'Смотрю подписку чекеров…'));
}
/* страница одного хоста */
function hostPage(g, uuid) {
  const pid = g.id; loadHosts(pid);
  const X = (D.hw || {})[pid];
  if (!X || (!X.hosts && !X.err)) return h('div', { class: 'sk', style: 'height:340px' });
  if (!X.hosts) return hostErr(pid, X);
  const x = X.hosts.find(y => y.uuid === uuid);
  if (!x) return empty('search', 'Такого хоста нет', 'Возможно, его удалили в панели.', btn('К хостам', () => go(`group/${pid}/hosts`), 'primary'));
  const s = hostState(pid, x), n = hostName(x), m = x.mon || {}, H = x.hist, node = x.node && allNodes().find(y => y.pid === pid && y.uuid === x.node), names = X.checkers || {};
  const tone = { ok: 'sg-t-ok', warn: 'sg-t-near', bad: 'sg-t-hot' }[s.k] || 'sg-t-none', card = (...k) => h('div', { class: 'sheet go-card ' + tone }, ...k), okCard = (...k) => h('div', { class: 'sheet go-card sg-t-ok' }, ...k), head = (t, side) => h('div', { class: 'go-h' }, h('h3', null, t), side ? h('span', null, side) : null);
  const check = e => busyBtn(e, async () => { try { await api('monitor/check', 'POST'); toast('Проверяю', 'Свежие результаты — через минуту-две'); [30e3, 75e3].forEach(t => setTimeout(() => loadHosts(pid, true), t)); } catch (er) { toast('Не получилось', er.message, 'bad'); } });
  const by = Object.entries(m.by || {});
  return h('div', { class: 'go' }, pageH((n.flag ? n.flag + ' ' : '') + n.name),
    h('button', { type: 'button', class: 'muted', style: 'margin:-10px 0 16px;padding:0;border:0;background:none;font:inherit;color:var(--ink-2);overflow-wrap:anywhere;text-align:left;cursor:pointer', onclick: () => copy(x.address, 'Адрес') }, hostAddr(x)),
    card(h('div', { class: 'hs-st' }, h('b', null, HS_WORD[s.k]), s.all && m.checked_at ? h('span', null, ago(m.checked_at * 1000)) : null),
      s.k === 'bad' && m.status === 'down' && m.since ? h('div', { class: 'muted', style: 'margin-top:4px' }, `Не открывается ${since(m.since * 1000)}`) : null,
      x.kind === 'disabled' ? h('div', { class: 'muted', style: 'margin-top:4px' }, 'Хост выключен в панели, проверить его нельзя.') : null,
      s.all ? h('div', { class: 'hs-2' }, h('div', null, h('b', null, `${s.ok} из ${s.all}`), h('span', null, 'Чекеров проходят')), h('div', null, h('b', null, s.ms ? `${s.ms} мс` : '—'), h('span', null, 'Лучший отклик'))) : null),
    hostLost(x) ? h('div', { class: 'notice', style: 'margin-bottom:14px' }, h('span', { class: 'i' }, ic('alert')), h('div', { class: 'grow' }, h('b', null, 'Клиенты его не получают'), 'Хост скрыт и не входит ни в один балансировщик. Добавьте ему тег, который подхватывает балансировщик, например NORMAL или тег страны.')) : null,
    x.kind === 'disabled' ? null : h('div', { class: 'list go-list' }, switchRow('Проверять из России', s.k === 'off' ? '' : 'Перестанет открываться — бот напишет', s.k !== 'off', v => hwSet(pid, [x], v))),
    s.k === 'wait' ? hostWhy(pid, uuid) : null,
    by.length && s.k !== 'off' ? hostLanes(by, H, names, okCard, head) : null,
    s.k === 'nosub' ? hostNoSub(pid) : s.k === 'off' ? null : h('div', { class: 'chips', style: 'margin-bottom:14px' }, btn('Проверить сейчас', check, '', 'refresh')),
    h('div', { class: 'sheet go-card' }, head('Параметры'), h('div', { class: 'hs-kv' }, [['Тип', HKIND[x.kind]], ['Видимость', x.hidden ? 'Скрыт' : 'Виден клиентам'], (x.tags || []).length ? ['Теги', x.tags.join(' · ')] : null].filter(Boolean).map(([k, v]) => h('div', null, h('span', null, k), h('b', null, v))))),
    x.hidden && (x.reach || []).length ? h('div', { class: 'sheet go-card' }, head('В подписке через'), h('div', { class: 'hs-kv' }, x.reach.map(r => h('div', null, h('b', { style: 'text-align:left' }, r))))) : null,
    node ? h('div', { class: 'list go-list' }, h('button', { type: 'button', class: 'li', onclick: () => go('node/' + node.id) }, h('div', { class: 'ic-tile' }, ic('server')), h('div', { class: 'grow' }, h('div', { class: 't' }, node.name), h('div', { class: 's' }, 'Нода этого хоста')), h('span', { class: 'chev' }, ic('chevR')))) : null);
}
/* сутки по каждому чекеру: своя дорожка, час — деление. Сверху — вывод словами, под пальцем — что было в этот час */
function hostLanes(by, H, names, card, head) {
  const t0 = Math.floor(Date.now() / 3600e3) - 23, hh = i => new Date((t0 + i) * 3600e3).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
  const rows = by.map(([id, v]) => ({ name: names[id] || 'Чекер', now: v[0], ms: v[2], c: ((H || {}).by || {})[id] || Array(24).fill(null) }));
  const cls = p => p == null ? '' : p === 100 ? 'o' : p ? 'w' : 'b', bad = rows.filter(r => !r.now), list = a => a.length > 1 ? a.slice(0, -1).join(', ') + ' и ' + a[a.length - 1] : a[0];
  const from = r => { let i = 23; while (i > 0 && r.c[i - 1] != null && r.c[i - 1] < 100) i--; return i; };
  const hrs = rows[0].c.map((_, i) => rows.some(r => r.c[i] != null && r.c[i] < 100)).filter(Boolean).length;
  const say = bad.length ? (bad.length === rows.length ? 'Никто не открывает' : `${list(bad.map(r => r.name))} не ${bad.length > 1 ? 'открывают' : 'открывает'}`) + (f => f < 23 ? `\u00a0с\u00a0${hh(f)}` : '')(Math.min(...bad.map(from)))
    : hrs ? `Сейчас открывают все. Сбои за сутки были ${hrs === 1 ? 'в одном часе' : `в ${hrs} часах`} из 24` : 'Открывают все, сбоев за сутки не было';
  const cells = rows.map(r => r.c.map(p => h('i', { class: cls(p) }))), out = h('div', { class: 'go-read', 'aria-live': 'polite' });
  const show = i => { cells.forEach(l => l.forEach((c, k) => c.classList.toggle('on', k === i)));
    const b = rows.filter(r => r.c[i] === 0), w = rows.filter(r => r.c[i] > 0 && r.c[i] < 100), any = rows.some(r => r.c[i] != null);
    out.replaceChildren(h('span', null, `${hh(i)} – ${hh(i + 1)}`), h('span', null, !any ? 'нет данных' : !b.length && !w.length ? 'открывался' : [b.length ? 'не открывался: ' + list(b.map(r => r.name)) : '', w.length ? 'с перебоями: ' + list(w.map(r => r.name)) : ''].filter(Boolean).join('; '))); };
  const pick = e => { const b = cells[0][0].parentNode.getBoundingClientRect(); show(Math.max(0, Math.min(23, Math.floor((e.clientX - b.left) / b.width * 24)))); };
  const wk = H && H.week != null ? `${H.hours >= 160 ? 'за неделю' : H.hours >= 24 ? `за ${pl(Math.round(H.hours / 24), 'день', 'дня', 'дней')}` : `за ${pl(H.hours, 'час', 'часа', 'часов')}`} ${String(H.week).replace('.', ',')}%` : '';
  const box = h('div', { class: 'hs-lanes', role: 'img', 'aria-label': say, onpointerdown: pick, onpointermove: pick }, rows.map((r, k) => h('div', null,
    h('div', { class: 'hs-ln' }, h('b', null, r.name), h('span', { class: r.now ? '' : 'bad' }, r.now ? (r.ms ? `сейчас ${r.ms} мс` : 'сейчас открывает') : 'сейчас не открывает')), h('div', { class: 'hs-up big' }, cells[k]))));
  const ax = []; for (let i = 0; i < 23; i++) if (new Date((t0 + i) * 3600e3).getHours() % 6 === 0) ax.push(h('span', { style: `left:${(i + .5) / 24 * 100}%` }, hh(i)));
  const seen = new Set(rows.flatMap(r => r.c.map(cls)));
  show(23);
  return card(head('За сутки', wk), h('p', { class: 'hs-say' }, say), box, h('div', { class: 'go-x', 'aria-hidden': 'true' }, ax),
    h('div', { class: 'hs-leg' }, [['o', 'открывался'], ['w', 'с перебоями'], ['b', 'не открывался'], ['', 'нет данных']].filter(([c]) => c === 'o' || seen.has(c)).map(([c, l]) => h('span', null, h('i', { class: c }), l))), out);
}
