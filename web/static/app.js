'use strict';
/* Новый интерфейс BobrNet — экраны. Данные — те же запросы, что у классического интерфейса.
   Классический интерфейс остаётся рядом: в него можно вернуться в «Интерфейс и тема». */

const D = { st: null, err: null, loading: true, nodes: {}, nerr: {}, mon: null, jobs: [], rent: {}, wallet: null, detail: {}, job: {}, diag: {}, hist: {} };
const UI = { base: null, lastKey: '', ovKey: '', tabs: {}, nf: { status: 'all', group: 'all', q: '', sort: 'attn', cc: null }, sel: new Set(), selMode: false };
/* группа в «Нодах»: выбор в списке помнит устройство. Переходы с обзора («Все ноды», страна, «Показать») его не меняют:
   они открывают то, что нажали, а вкладка «Ноды» возвращает к своей группе */
const NG_KEY = 'bn:nodes-group';
const ngSaved = () => { try { return localStorage.getItem(NG_KEY) || 'all'; } catch (e) { return 'all'; } };
const ngSave = v => { try { localStorage.setItem(NG_KEY, v); } catch (e) { /* без хранилища */ } };
UI.nf.group = ngSaved();
const navGo = id => { if (id === 'nodes') { const g = ngSaved(); UI.nf = { ...UI.nf, ...(UI.nf.group === g ? {} : { status: 'all', q: '' }), group: g, cc: null }; } go(id); };
const isAdmin = () => D.st && D.st.role === 'admin';
const groups = () => (D.st ? D.st.profiles : []);
const G = pid => groups().find(p => p.id === pid) || { name: '—' };

/* ── загрузка ── */
let pollTimer = 0;
/* кэш на устройстве: при открытии сразу показываем то, что видели в прошлый раз, свежее подставляется по мере ответа.
   Только то, что и так видно на экранах (без секретов); чужой аккаунт или старше суток — не берём. */
const CACHE_KEY = 'bn:cache', CACHE_TTL = 86400e3;
function cacheSave() {
  if (WEB || !D.st || D.st.role === 'paused') return;  // чужой компьютер: в браузере данные не оставляем
  const detail = {};  // подробности открытых нод — повторное открытие без ожидания (в них нет секретов: доступ SSH — только вид)
  for (const [k, v] of Object.entries(D.detail || {})) if (v && v.d) detail[k] = { d: v.d, at: 0 };
  try { localStorage.setItem(CACHE_KEY, JSON.stringify({ at: Date.now(), me: D.st.me_id, st: D.st, nodes: D.nodes, mon: D.mon, jobs: D.jobs, wallet: D.wallet, rent: D.rent, detail })); }
  catch (e) { /* переполнено или недоступно — без кэша */ }
}
function cacheLoad() {
  if (WEB) return;
  let c = null;
  try { c = JSON.parse(localStorage.getItem(CACHE_KEY) || 'null'); } catch (e) { return; }
  const me = tg && tg.initDataUnsafe && tg.initDataUnsafe.user && tg.initDataUnsafe.user.id;
  if (!c || !c.st || Date.now() - c.at > CACHE_TTL || (me && c.me && me !== c.me)) return;
  Object.assign(D, { st: c.st, nodes: c.nodes || {}, mon: c.mon, jobs: c.jobs || [], wallet: c.wallet, rent: c.rent || {}, detail: c.detail || {}, loading: false, cachedAt: c.at });
}
cacheLoad();
/* как часто что обновлять: статусы и задачи меняются часто, ноды — из кэша панели на сервере,
   баланс и аренда — внешний Bobr Cloud и меняются редко. Свёрнутое окно не опрашивает ничего. */
const EVERY = { nodes: 60e3, monitor: 60e3, scale: 120e3, dec: 60e3, wallet: 300e3, rent: 600e3 };
const AT = {};
const due = (k, force) => force || !AT[k] || Date.now() - AT[k] >= EVERY[k];
/* бот обновился (другая сборка, чем у этой страницы) — перезагрузить; если человек что-то вводит, предложить */
const PAGE_VER = (document.querySelector('meta[name=app-ver]') || {}).content || '';
function pollFast() { clearTimeout(pollTimer); pollTimer = setTimeout(loadAll, 5000); }
function newBuild() {
  const v = D.st && D.st.app_ver;
  if (!v || !PAGE_VER || v === PAGE_VER) return false;
  const busy = UI.wiz || document.querySelector('.modal, .palette') || (document.activeElement && /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName));
  let tried = ''; try { tried = sessionStorage.getItem('bn:reloaded') || ''; } catch (e) { /* без хранилища */ }
  if ((!busy || UI.updating) && tried !== v) {  // один раз на версию: если что-то не так, не перезагружаем по кругу
    try { sessionStorage.setItem('bn:reloaded', v); } catch (e) { /* без хранилища */ }
    location.reload(); return true;
  }
  if (!UI.newBuildSaid) { UI.newBuildSaid = true; toast('Бот обновился', 'Обновите страницу, чтобы увидеть новую версию', 'info', { l: 'Обновить', fn: () => location.reload() }); }
  return false;
}
const introDone = () => BobrIntro.ready({ bad: document.documentElement.classList.contains('sg-bad'), buzz: () => haptic(document.documentElement.classList.contains('sg-bad') ? 'warn' : 'tap') });
async function loadAll(force) {
  clearTimeout(pollTimer);
  if (document.hidden && !force) return;  // вернётся к окну — обновим сразу (visibilitychange)
  try { const st = await api('state'); if (D.st && st.me_id !== D.st.me_id) { D.nodes = {}; D.rent = {}; D.mon = null; D.jobs = []; } D.st = st; D.err = null; }
  catch (e) {
    if (!D.cachedAt) BobrIntro.cancel();      // ошибку показываем сразу
    if (WEB && e.status === 401) { webGate(); return; }
    if ((UI.updating || D.cachedAt) && !D.loading && D.st) { pollTimer = setTimeout(loadAll, 5000); return; }  // бот перезапускается или из кэша — ждём молча
    D.err = e; D.loading = false; render(true); pollTimer = setTimeout(loadAll, 30000); return;
  }
  if (newBuild()) return;
  if (D.st.role === 'paused') { BobrIntro.cancel(); D.loading = false; render(true); return; }  // подписка на паузе — только экран оплаты
  if (D.st.theme) { syncTheme(D.st.theme.mode); applyLook(D.st.theme); }
  const first = D.loading, mark = k => { AT[k] = Date.now(); };
  // экран — сразу по /api/state; панели, мониторинг и Bobr Cloud догружаются следом: медленная панель не держит всё
  if (first) { D.loading = false; render(true); }
  await Promise.all([
    api('jobs').then(r => { D.jobs = r.jobs || []; }).catch(() => {}),
    ...(due('nodes', force || first) ? (mark('nodes'), groups().map(p => loadNodes(p.id))) : []),
    due('monitor', force || first) ? (mark('monitor'), api('monitor').then(r => { D.mon = r; }).catch(() => { D.mon = null; })) : null,
    due('wallet', force || first) ? (mark('wallet'), api('wallet').then(r => { D.wallet = r; }).catch(() => { D.wallet = null; })) : null,
    due('scale', force || first) ? (mark('scale'), api('scale/pending').then(r => { D.scale = r.pending || []; }).catch(() => { D.scale = []; })) : null,
    due('dec', force || first) ? (mark('dec'), api('decisions').then(r => { D.dec = r.items || []; }).catch(() => {})) : null,
  ]);
  D.loading = false; D.cachedAt = 0; render(true); introDone(); cacheSave();
  // аренда — из Bobr Cloud (по 2 запроса на группу): после первой отрисовки, раз в 10 минут или если её сбросили (продление)
  const rentFor = groups().filter(p => due('rent', first) || D.rent[p.id] == null);
  if (rentFor.length) { if (due('rent', first)) mark('rent'); Promise.all(rentFor.map(p => api(`profiles/${p.id}/rent`).then(r => { D.rent[p.id] = r.servers || []; (D.rentErr = D.rentErr || {})[p.id] = r.lux_error || ''; }).catch(() => {}))).then(() => { render(true); cacheSave(); }); }
  pollTimer = setTimeout(loadAll, UI.updating ? 5000 : activeJobs().length ? 6000 : 30000);
}
document.addEventListener('visibilitychange', () => { if (!document.hidden && D.st) loadAll(); });
async function loadNodes(pid, fresh) {
  try {
    const r = await api(`profiles/${pid}/nodes` + (fresh ? '?fresh=1' : ''));
    D.nodes[pid] = r; delete D.nerr[pid];
    if (D.cachedAt || D.st) render(true);  // группа ответила — показать сразу, не дожидаясь медленных
    if (r.stale && !fresh) loadNodes(pid, true).then(() => render(true));  // устаревший кэш показали сразу, свежий — следом
  } catch (e) { D.nerr[pid] = e.message; }
}
async function refreshSoon() { await new Promise(r => setTimeout(r, 1200)); loadAll(true); }  // после действия — всё сразу
const activeJobs = () => D.jobs.filter(j => !['done', 'failed'].includes(j.status));

/* ── ноды всех групп одной таблицей ── */
let memo = null;
function allNodes() {
  if (memo) return memo;
  const out = [];
  for (const p of groups()) {
    const L = D.nodes[p.id]; if (!L) continue;
    const mg = D.mon && (D.mon.groups || []).find(g => g.id === p.id);
    const rent = D.rent[p.id] || [];
    for (const n of L.nodes) {
      const host = n.domain || n.address;
      out.push({ ...n, id: p.id + '~' + n.uuid, pid: p.id, group: p.name, target: (L.versions || {}).target || '',
        mon: mg ? (mg.nodes || []).find(x => x.uuid === n.uuid && (x.kind || 'node') === 'node') || null : null,
        // сервер ноды — по домену или адресу; по имени — только сервер без домена: имена нод в группах совпадают
        rent: rent.find(s => s.domain === host || s.domain === n.address || (s.src === 'lux' && [...(s.addrs || []), ...(s.ips || [])].includes(n.address))) || rent.find(s => !s.domain && s.name === n.name) || null });
    }
  }
  return (memo = out);
}
const N = id => allNodes().find(n => n.id === id);
/* последняя проверка из России прошла, но бот ждёт ещё одну — пока не «недоступна», а «оживает» */
/* что бот уже попробовал бесплатно: не делал — так и говорим */
const freeDone = n => { const L = (D.mon && D.mon.steps) || {}, did = (n.mon.tried || []).filter(x => x !== 'reip' && x !== 'replace').map(x => L[x] || x); return did.length ? `Сделано: ${did.join(', ')} — не помогло.` : 'Бесплатные шаги тут не помогут.'; };
const ruBack = n => !!(n.mon && ['down', 'gave_up', 'confirm', 'repairing'].includes(n.mon.status) && n.mon.data > 0 && n.mon.fail * 2 <= n.mon.data);
const ruState = n => { const s = n.mon && n.mon.status; return !s || !n.mon.total ? 'none' : s === 'ok' ? 'ok' : ruBack(n) ? 'back' : ['down', 'gave_up', 'confirm'].includes(s) ? 'bad' : ['repairing', 'replaced'].includes(s) ? 'run' : 'ign'; };
const waitsMe = n => !!(n.mon && n.mon.status === 'confirm' && n.mon.tok && !ruBack(n));  // починка остановилась перед платным шагом
const outdated = n => !!(n.version && n.target && n.version !== n.target && !n.disabled && !n.busy);
const rentSoon = n => !!(n.rent && (n.rent.risk || (n.rent.days_left != null && n.rent.days_left <= 3 && !n.rent.auto_renew)));
const offline = n => !n.connected && !n.disabled;
const ill = n => offline(n) || ruState(n) === 'bad' || rentSoon(n);
const inBg = pid => !!(D.st && (D.st.bg || []).includes(pid));   // группа «в фоне»: на светофор и счётчики не влияет
const jobBad = j => j.status === 'failed' && !j.over && !inBg(j.profile_id) && Date.now() / 1000 - j.updated_at < 3 * 86400;   // упала недавно, и потом не получилось само
const urgent = n => !inBg(n.pid) && ill(n);
function conn(n) {
  if (n.disabled) return { cls: 'off', word: 'Выключена', short: 'ВЫКЛЮЧЕНА' };
  if (n.busy) return { cls: 'run', word: 'Идёт задача', short: 'В РАБОТЕ' };
  if (!n.connected) return { cls: 'bad', word: 'Нет связи', short: 'НЕТ СВЯЗИ' };
  if (waitsMe(n)) return { cls: 'warn', word: 'Ждёт решения', short: 'РЕШЕНИЕ' };
  if (ruState(n) === 'bad') return { cls: 'warn', word: 'Не из России', short: 'БЛОК РФ' };
  if (ruState(n) === 'back') return { cls: 'run', word: 'Оживает', short: 'ОЖИВАЕТ' };
  if (ruState(n) === 'run') return { cls: 'run', word: 'Чинится', short: 'ЧИНИТСЯ' };
  return { cls: 'ok', word: 'На связи', short: 'НА СВЯЗИ' };
}
const stChip = n => { const c = conn(n); return h('span', { class: 'st ' + c.cls }, c.word); };

/* ── роутер и отрисовка ── */
const OVERLAYS = { node: 'nodes', task: 'activity', deploy: 'overview' };
const parse = () => { const [name = 'overview', ...rest] = location.hash.replace(/^#\/?/, '').split('/'); return { name: name || 'overview', arg: rest.join('/') ? decodeURIComponent(rest.join('/')) : '' }; };
const keyOf = r => r.name + (r.arg ? '/' + encodeURIComponent(r.arg) : '');
function go(path) { if (location.hash === '#/' + path) render(); else location.hash = '#/' + path; }
function closeOverlay() { UI.nload = null; go(UI.base ? keyOf(UI.base) : 'overview'); }
window.addEventListener('hashchange', () => render());

let pending = 0, pressed = false, deferred = false;
// фоновое обновление не должно перерисовать экран посреди нажатия — иначе нажатие теряется
let letGo = 0;
document.addEventListener('pointerdown', () => { clearTimeout(letGo); pressed = true; }, true);
// на телефоне само нажатие приходит чуть позже, чем палец отпущен: перерисуй экран раньше — и оно пропадёт
const release = () => { clearTimeout(letGo); letGo = setTimeout(() => { pressed = false; if (deferred) { deferred = false; render(true); } }, 120); };
document.addEventListener('pointerup', release, true);
document.addEventListener('pointercancel', release, true);
// выбор в системном списке (на iPhone фокус с <select> уходит, пока открыт выбор): фоновая перерисовка его закрыла бы
let picking = 0;
document.addEventListener('pointerdown', e => { if (e.target.closest && e.target.closest('select')) picking = Date.now() + 15000; }, true);
document.addEventListener('change', e => { if (e.target.tagName === 'SELECT') picking = 0; }, true);
/* Окна, которые вбок не ездят. iOS при повороте экрана всё равно может сдвинуть их (overflow-x: hidden запрещает это только
   пальцу), и содержимое остаётся наполовину за краем — возвращаем на место сразу и ещё раз, когда поворот доиграет */
const NOSIDE = '.wiz-body, .drawer-body, .modal, .modal-b, .log, pre.mono';
function unshift() { document.querySelectorAll(NOSIDE).forEach(e => { if (e.scrollLeft) e.scrollLeft = 0; }); if (window.scrollX) window.scrollTo(0, window.scrollY); }
document.addEventListener('scroll', e => { const t = e.target; if (t === document ? window.scrollX : t.scrollLeft && t.matches && t.matches(NOSIDE)) unshift(); }, { capture: true, passive: true });
['resize', 'orientationchange'].forEach(ev => addEventListener(ev, () => [0, 120, 400, 900].forEach(ms => setTimeout(unshift, ms))));
function render(soft) {
  if (soft && pressed) { deferred = true; return; }
  if (soft && ((document.activeElement && document.activeElement.tagName === 'SELECT') || Date.now() < picking)) { clearTimeout(pending); pending = setTimeout(() => render(true), 600); return; }
  memo = null;
  const r = parse();
  if (!(r.name in OVERLAYS) && !VIEWS[r.name]) return go('overview');
  if (r.name in OVERLAYS) { if (!UI.base) UI.base = { name: OVERLAYS[r.name] }; } else UI.base = r;
  const a = document.activeElement, fk = a && a.dataset && a.dataset.k, sel = fk && a.selectionStart != null ? [a.selectionStart, a.selectionEnd] : null;
  // прокрутка переживает перерисовку: и вертикальная, и горизонтальная; журнал с data-tail, прокрученный до конца, — едет за новыми строками
  const scrolls = {}; document.querySelectorAll('[data-keep]').forEach(e => {
    scrolls[e.dataset.keep] = { t: e.scrollTop, l: e.scrollLeft, end: e.scrollHeight - e.scrollTop - e.clientHeight < 24 }; });
  const key = keyOf(UI.base), changed = key !== UI.lastKey;
  // раскрытые «Подробнее» и прочие <details> переживают перерисовку: иначе фоновое обновление их закрывает
  const opened = changed ? {} : detailsState();
  UI.lastKey = key;
  sgApplyMood();
  $('#app').replaceChildren(shell(UI.base, changed));
  tabScrub($('.tabbar'));
  renderOverlay(r);
  detailsRestore(opened);
  if (fk) { const e = document.querySelector(`[data-k="${fk}"]`); if (e) { e.focus({ preventScroll: true }); if (sel && e.setSelectionRange) try { e.setSelectionRange(...sel); } catch (_) { /* не текст */ } } }
  document.querySelectorAll('[data-keep]').forEach(e => {
    const v = scrolls[e.dataset.keep];
    if (!v) { if (e.dataset.tail != null) e.scrollTop = e.scrollHeight; return; }  // журнал впервые на экране — сразу его конец
    e.scrollTop = e.dataset.tail != null && v.end ? e.scrollHeight : v.t; if (!e.matches(NOSIDE)) e.scrollLeft = v.l;
  });
  if (changed && !(r.name in OVERLAYS)) window.scrollTo(0, 0);
}
// ключ блока — текст его заголовка (и номер среди одинаковых): после перерисовки находим тот же блок
function detailsKeys() {
  const seen = {};
  return [...document.querySelectorAll('#app details, #ov details')].map(d => {
    const s = d.querySelector('summary'), t = ((s && s.textContent) || '').trim().slice(0, 80), n = seen[t] = (seen[t] || 0) + 1;
    return [t + '#' + n, d];
  });
}
function detailsState() { const m = {}; detailsKeys().forEach(([k, d]) => { m[k] = d.open; }); return m; }
function detailsRestore(m) { detailsKeys().forEach(([k, d]) => { if (k in m && d.open !== m[k]) d.open = m[k]; }); }
function parentOf(r) {
  const phone = innerWidth < 720;
  if (r.name === 'group' && /^\d+\/((auto|hosts|protect|mon|settings)\/.|rent|guard)/.test(r.arg)) { const [p, s, w] = r.arg.split('/'); return `group/${p}/${{ rent: 'auto', guard: 'protect' }[s] || s}` + (subUp(w) ? '/' + subUp(w) : ''); }
  if (r.name === 'group') return r.arg.includes('/') && phone ? 'group/' + r.arg.split('/')[0] : 'groups';
  if (r.name === 'script') return 'settings/scripts';
  if (r.name === 'report') return 'settings/reports';
  if (r.name === 'emoji') return 'settings/look/emoji';
  if (r.name === 'settings' && r.arg.includes('/')) return 'settings/' + r.arg.split('/')[0];
  if (r.name === 'stats' && r.arg) return 'stats';
  if (r.name === 'advice') return 'overview';
  if (r.name === 'guard' && r.arg) return r.arg.includes('/') ? 'guard/' + r.arg.split('/')[0] : 'guard';  // карточка → группа → раздел
  if (r.name === 'settings' && r.arg) return phone ? 'settings' : null;
  if (r.name === 'clients' && r.arg) return 'clients';
  if (phone && ['decisions', 'activity', 'settings', 'clients', 'guard', 'stats'].includes(r.name)) return 'more';  // на телефоне задачи, статистика и настройки — из «Ещё»
  return null;
}
function renderOverlay(r) {
  const host = $('#ov');
  const key = r.name in OVERLAYS ? keyOf(r) : '';
  const fresh = key && key.split('/')[0] !== UI.ovKey.split('/')[0];
  UI.ovKey = key;
  if (fresh && UI.nset) { if (UI.nset.jump) UI.nset.jump = false; else UI.nset = null; }  // нода открывается со списка настроек, а не с последней страницы
  document.body.style.overflow = key ? 'hidden' : '';
  // нативная «Назад»: окно — закрыть, мастер — шаг назад, вложенная страница — к родителю; на разделах её нет
  const up = parentOf(UI.base);
  const relayBack = r.name === 'node' && UI.relay && UI.relay.node === r.arg && UI.tabs.node === 'bridge' ? () => { UI.relay = null; render(); }
    : r.name === 'node' && UI.nset && UI.nset.id === r.arg && UI.tabs.node === 'more' ? () => { UI.nset = null; render(); }
    : r.name === 'node' && UI.nload === r.arg && (UI.tabs.node || 'overview') === 'overview' && signalOn() ? () => { UI.nload = null; render(); } : null;  // мост → список мостов
  backHandler = key ? (r.name === 'deploy' ? wizBack : relayBack || closeOverlay) : up ? Object.assign(() => go(up), { nav: true }) : null; syncBack();
  if (!key || D.loading || D.err) return host.replaceChildren();
  let panel;
  if (r.name === 'deploy') {
    if (!UI.wiz) { setTimeout(closeOverlay); return host.replaceChildren(); }
    panel = wizard(); host.replaceChildren(panel);
    if (fresh) requestAnimationFrame(() => requestAnimationFrame(() => panel.classList.add('show'))); else panel.classList.add('show');
    return;
  }
  if (r.name === 'node') { const n = N(r.arg); if (!n) { if (Object.keys(D.nodes).length >= groups().length) setTimeout(closeOverlay); return host.replaceChildren(); } panel = drawerNode(n); }
  else panel = drawerTask(r.arg);
  host.replaceChildren(h('div', { class: 'scrim show', onclick: closeOverlay }), panel);
  if (fresh) requestAnimationFrame(() => requestAnimationFrame(() => panel.classList.add('show'))); else panel.classList.add('show');
}

/* ── оболочка ── */
const NAV = [
  { id: 'overview', l: 'Обзор', i: 'home' },
  { id: 'nodes', l: 'Ноды', i: 'server', cnt: () => allNodes().filter(urgent).length },
  { id: 'groups', l: 'Группы', i: 'layers' },
  { id: 'decisions', l: 'Решения', i: 'inbox', cnt: () => (D.dec || []).length },
  { id: 'activity', l: 'Задачи', i: 'activity', cnt: () => D.jobs.filter(j => jobBad(j)).length },
  { id: 'agent', l: 'Помощник', i: 'zap', admin: 1 },
  { id: 'stats', l: 'Статистика', i: 'chart' },
  { id: 'clients', l: 'Клиенты', i: 'users' },
  { id: 'guard', l: 'Страж', i: 'shield' },
  { id: 'settings', l: 'Настройки', i: 'sliders' },
];
const SECTION_OF = { node: 'nodes', task: 'activity', group: 'groups', look: 'settings', script: 'settings', report: 'settings' };
function shell(base, changed) {
  const cur = SECTION_OF[base.name] || base.name;
  const navBtn = x => { const c = x.cnt && x.cnt();
    return h('button', { type: 'button', class: 'nav-a', 'aria-current': cur === x.id ? 'page' : null, onclick: () => navGo(x.id), title: x.l },
      ic(x.i), h('span', { class: 'lbl' }, x.l), c ? h('span', { class: 'cnt', 'aria-label': `требуют внимания: ${c}` }, c) : null); };
  const unread = D.st ? D.st.notif_unread : 0, name = (D.st && D.st.me) || (tg && tg.initDataUnsafe && tg.initDataUnsafe.user && tg.initDataUnsafe.user.first_name) || 'Вы';
  const bal = D.wallet && D.wallet.balance_kop != null ? D.wallet.balance_kop : null;
  return h('div', { class: 'app' },
    h('aside', { class: 'rail', 'aria-label': 'Разделы' },
      h('div', { class: 'brand' }, h('span', null, 'BobrNet')),
      NAV.filter(x => !x.admin || isAdmin()).map(navBtn),
      h('div', { class: 'spacer' }),
      h('button', { type: 'button', class: 'me nav-a', style: 'height:auto', onclick: () => go('settings/look'), title: 'Интерфейс и тема' },
        avatar({ tg_id: D.st && D.st.me_id, first_name: name }, 32),
        h('span', { class: 'who' }, h('b', null, name), h('span', null, 'интерфейс и тема')))),
    h('main', { class: 'main' },
      h('header', { class: 'topbar' + (window.scrollY > 4 ? ' scrolled' : '') },
        signalOn() ? h('span', { class: 'sg-word' }, D.st && !D.err ? sgState().word : 'BobrNet') : null,
        signalOn() ? h('span', { class: 'sp show-m' }) : null,
        h('button', { type: 'button', class: 'search-btn', onclick: () => openPalette(), 'aria-label': 'Поиск и команды' }, ic('search'), h('span', { class: 'lbl' }, 'Найти ноду или действие'), h('kbd', null, '⌘K')),
        h('span', { class: 'sp' }),
        bal != null ? h('button', { type: 'button', class: 'balance', onclick: topUp, title: 'Пополнить баланс Bobr Cloud · ' + (D.wallet.account || '') }, ic('wallet'), h('span', { class: 'num' }, rubK(bal))) : null,
        h('button', { type: 'button', class: 'icon-btn', id: 'bell', onclick: openBell, 'aria-label': `Уведомления${unread ? `, новых: ${unread}` : ''}` }, ic('bell'), unread ? h('span', { class: 'dot' }) : null),
        h('button', { type: 'button', class: 'btn primary hide-m', onclick: () => openDeploy() }, ic('plus'), 'Добавить ноды')),
      h('div', { class: 'page' + (changed ? ' view-in' : '') }, D.err ? errorView() : D.loading ? skeleton() : D.st.role === 'paused' ? paywall() : VIEWS[base.name](base.arg))),
    signalOn() ? sgTabbar(cur) : h('nav', { class: 'tabbar', 'aria-label': 'Разделы' },
      tabBtn(NAV[0], cur), tabBtn(NAV[1], cur),
      h('button', { type: 'button', onclick: () => openDeploy(), 'aria-label': 'Добавить ноды' }, h('span', { class: 'add' }, ic('plus'))),
      tabBtn(NAV[2], cur),
      tabBtn({ id: 'more', l: 'Ещё', i: 'grid', cnt: NAV.find(x => x.id === 'activity').cnt }, ['decisions', 'activity', 'settings', 'stats', 'clients', 'guard', 'agent'].includes(cur) ? 'more' : cur)));
}
/* Ведём пальцем по нижней строке — разделы переключаются на ходу. Пока палец на экране, строка остаётся той же самой:
   перерисовка страницы заменила бы её, и движение оборвалось бы. */
let scrub = null, tabAt = null;      // tabAt — где заливка стояла в прошлый раз: оттуда она и поедет
const tabSpots = nav => [...nav.querySelectorAll('[data-tab]')].map(b => { const r = b.getBoundingClientRect(); return { b, id: b.dataset.tab, x: r.left + r.width / 2, w: r.width }; });
/* заливка: верхний слой с теми же словами другого цвета, видно только окошко — поэтому слово перекрашивается ровно по краю */
function tabFill(nav, x, w) {
  const W = nav.clientWidth, half = w / 2 + 11; tabAt = { x, w };
  nav.querySelector('.tab-ink').style.clipPath = `inset(0 ${W - x - half}px 0 ${x - half}px round 19px)`;
}
function tabRest(nav, slide) {
  const cur = nav.querySelector('[data-tab][aria-current="page"]'), ink = nav.querySelector('.tab-ink');
  if (!ink || !nav.clientWidth) return;
  ink.style.visibility = cur ? '' : 'hidden'; if (!cur) { tabAt = null; return; }
  const s = tabSpots(nav).find(t => t.b === cur), was = tabAt;
  if (slide && was && Math.abs(was.x - s.x) > 1) { tabFill(nav, was.x, was.w); ink.getBoundingClientRect(); nav.classList.add('settle'); setTimeout(() => nav.classList.remove('settle'), 280); }
  tabFill(nav, s.x, s.w);
}
['resize', 'orientationchange'].forEach(ev => addEventListener(ev, () => { const n = $('.tabbar'); if (n && !(scrub && scrub.on)) tabRest(n); }));
if (document.fonts) document.fonts.addEventListener('loadingdone', () => { const n = $('.tabbar'); if (n && !(scrub && scrub.on)) tabRest(n); });
function tabScrub(nav) {
  if (!nav) return;
  if (scrub && scrub.on) {
    nav.querySelectorAll('[data-tab]').forEach(b => { const old = scrub.nav.querySelector(`[data-tab="${b.dataset.tab}"]`), cur = b.getAttribute('aria-current'); if (old) cur ? old.setAttribute('aria-current', cur) : old.removeAttribute('aria-current'); });
    nav.replaceWith(scrub.nav); return;
  }
  nav.append(h('div', { class: 'tab-ink', 'aria-hidden': 'true' }, [...nav.children].map(b => { const c = b.cloneNode(true); c.tabIndex = -1; c.removeAttribute('data-tab'); c.removeAttribute('aria-current'); c.removeAttribute('aria-label'); return c; })));
  tabRest(nav, true);
  const finger = e => [...e.touches, ...e.changedTouches].find(t => t.identifier === scrub.id);
  const pick = id => { clearTimeout(scrub.t); if (id && id !== scrub.at) { scrub.at = id; navGo(id); } };
  const move = x => {
    const s = scrub, T = s.tabs, near = T.reduce((a, b) => Math.abs(b.x - x) < Math.abs(a.x - x) ? b : a);
    const px = Math.max(T[0].x, Math.min(T[T.length - 1].x, x)), i = Math.max(1, T.findIndex(t => t.x >= px)), f = (px - T[i - 1].x) / (T[i].x - T[i - 1].x);
    tabFill(s.nav, px, T[i - 1].w + (T[i].w - T[i - 1].w) * f);      // ширина перетекает из слова в слово вместе с пальцем
    if (near === s.hot) return;
    if (s.hot) haptic();
    s.hot = near;
    clearTimeout(s.t); s.t = setTimeout(() => scrub === s && pick(near.id), 90);   // быстро проводим мимо — лишние страницы не открываем
  };
  const end = ok => {
    const s = scrub; if (!s) return;
    if (!s.on) { scrub = null; return; }
    clearTimeout(s.t); if (ok) pick(s.hot.id);
    clearTimeout(s.c); s.nav.classList.remove('catch');
    scrub = null; tabRest(s.nav, true); release();
  };
  nav.addEventListener('touchstart', e => {
    if (e.touches.length > 1) return end(false);
    const t = e.touches[0], b = e.target.closest('[data-tab]'); if (b) scrub = { nav, id: t.identifier, x0: t.clientX, y0: t.clientY, on: false };
  }, { passive: true });
  nav.addEventListener('touchmove', e => {
    if (!scrub || scrub.nav !== nav) return;
    const t = finger(e); if (!t) return;
    if (!scrub.on) {
      const dx = Math.abs(t.clientX - scrub.x0), dy = Math.abs(t.clientY - scrub.y0);
      if (dx < 10 && dy < 10) return;
      if (dy > dx) { scrub = null; return; }
      const cur = nav.querySelector('[data-tab][aria-current="page"]');
      nav.classList.remove('settle'); nav.classList.add('catch'); scrub.c = setTimeout(() => nav.classList.remove('catch'), 120);   // заливка догоняет палец, дальше идёт точно под ним
      Object.assign(scrub, { on: true, tabs: tabSpots(nav), at: cur ? cur.dataset.tab : '', hot: null });
    }
    e.preventDefault(); move(t.clientX);
  }, { passive: false });
  nav.addEventListener('touchend', e => { if (scrub && scrub.on && scrub.nav === nav) e.preventDefault(); if (scrub && scrub.nav === nav) end(true); }, { passive: false });
  nav.addEventListener('touchcancel', () => { if (scrub && scrub.nav === nav) end(false); });
}
function tabBtn(x, cur) {
  const c = x.cnt && x.cnt();
  return h('button', { type: 'button', 'data-tab': x.id, 'aria-current': cur === x.id ? 'page' : null, onclick: () => navGo(x.id) }, ic(x.i), x.l, c ? h('span', { class: 'cnt' }, c) : null);
}
function skeleton() {
  const bar = (w, ht = 14, mb = 10) => h('div', { class: 'sk', style: `width:${w};height:${ht}px;margin-bottom:${mb}px` });
  return h('div', { 'aria-busy': 'true', 'aria-label': 'Загрузка' }, bar('180px', 28, 8), bar('320px', 14, 24),
    h('div', { class: 'sheet', style: 'padding:16px' }, [0, 1, 2, 3, 4].map(i => h('div', { style: 'display:flex;gap:12px;align-items:center;margin-bottom:14px' },
      h('div', { class: 'sk', style: 'width:34px;height:34px;border-radius:9px' }), h('div', { style: 'flex:1' }, bar(`${40 + (i * 13) % 40}%`, 12, 6), bar(`${20 + (i * 7) % 25}%`, 10, 0))))));
}
function errorView() {
  const e = D.err;
  return [pageH(e.status === 403 ? 'Нет доступа' : 'Бот не ответил'),
    empty('alert', e.status === 403 ? 'Откройте бота из Telegram' : 'Не получилось загрузить данные', e.message,
      e.status === 403 ? null : btn('Повторить', () => { D.err = null; D.loading = true; render(); loadAll(); }, 'primary', 'retry'))];
}
function pageH(title, sub, acts) {
  return h('div', { class: 'page-h' }, h('div', { style: 'min-width:0' }, h('h1', { style: signalOn() && /\S{12,}/.test(title) ? `font-size:min(34px, calc((min(100vw, 600px) - 36px) / ${(Math.max(...String(title).split(/\s+/).map(w => w.length)) * 0.8).toFixed(1)}))` : null }, title), sub ? h('p', null, sub) : null),
    acts && acts.length ? h('div', { class: 'act' }, acts) : null);
}
function nodesErrors() {
  return Object.entries(D.nerr).map(([pid, msg]) => h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('unplug')),
    h('div', { class: 'grow' }, h('b', null, `Панель группы «${G(+pid).name}» не ответила`), msg),
    btn('Повторить', async e => { e.currentTarget.classList.add('busy'); await loadNodes(+pid, true); render(); }, 's')));
}

/* ── действия ── */
const jobToast = (title, id) => toast(title, 'Ход — в задаче', 'ok', id ? { l: 'Открыть', fn: () => go('task/' + id) } : null);
/* какая нода: группа и UUID однозначны (имена в разных группах совпадают, а токен кнопки мог устареть) */
const monRef = n => ({ tok: (n.mon && n.mon.tok) || '', pid: n.pid, uuid: n.uuid });
function fixNode(n) {
  return api('monitor/action', 'POST', { ...monRef(n), action: 'fix' }).then(r => { toast(`${n.name} · ${n.group}`, r.message); refreshSoon(); })
    .catch(e => toast('Не получилось', e.message, 'bad'));
}
function ignoreNode(n) {
  confirmAct({ title: `Не чинить ${n.name}?`, icon: ['shieldX', 'warn'], ok: 'Не чинить',
    text: 'Бот перестанет напоминать и чинить эту ноду, пока она снова не начнёт проходить из России.',
    fn: async () => { const r = await api('monitor/action', 'POST', { ...monRef(n), action: 'ignore' }); toast(`${n.name} · ${n.group}`, r.message); refreshSoon(); } });
}
function updateNodes(list, pick) {  // pick — выбрать версию самому (откатить или поставить конкретную)
  if (pick) {
    let tag = list[0].target || 'latest';
    return modal({ title: `Версия для ${pl(list.length, 'ноды', 'нод', 'нод')}`, icon: ['up', 'run'], body: h('div', { class: 'form' },
      fld('Версия remnawave/node', h('input', { class: 'inp mono', value: tag, placeholder: 'latest или 2.3.1', oninput: e => { tag = e.target.value.trim() || 'latest'; } }),
        `По умолчанию — ${list[0].target || 'latest'}, последняя для вашей панели. Можно указать старую, чтобы откатиться.`),
      h('div', { class: 'muted' }, 'Бот обновит по одной и вернёт прежнюю версию, если новая не запустится.')),
      actions: [{ l: 'Отмена' }, { l: 'Обновить', cls: 'primary', fn: async (c, b) => { b.classList.add('busy');
        const by = {}; list.forEach(n => { (by[n.pid] = by[n.pid] || []).push(n.uuid); });
        let ids = [], skipped = [];
        try { for (const [pid, uuids] of Object.entries(by)) { const r = await api(`profiles/${pid}/nodes/upgrade`, 'POST', { uuids, tag }); ids = ids.concat(r.ids || []); skipped = skipped.concat(r.skipped || []); } }
        catch (x) { b.classList.remove('busy'); return toast('Не получилось', x.message, 'bad'); }
        c(); UI.sel.clear(); toast(ids.length ? `Обновление запущено: ${ids.length}` : 'Ничего не запущено', skipped.length ? 'Пропущены: ' + skipped.map(s => `${s.name} — ${s.why}`).join('; ') : null, ids.length ? 'ok' : 'bad'); refreshSoon();
      } }] });
  }
  list = list.filter(outdated);
  if (!list.length) return toast('Обновлять нечего', 'Выбранные ноды уже на нужной версии', 'info');
  const byPid = {}; list.forEach(n => { (byPid[n.pid] = byPid[n.pid] || []).push(n); });
  confirmAct({ title: `Обновить ${pl(list.length, 'ноду', 'ноды', 'нод')}?`, icon: ['up', 'run'], ok: 'Обновить',
    text: `До версии ${list[0].target}. Бот обновит по одной, проверит каждую и вернёт прежнюю версию, если новая не запустится. Клиенты переподключатся за несколько секунд.`,
    fn: async () => {
      let ids = [], skipped = [];
      for (const [pid, ns] of Object.entries(byPid)) {
        const r = await api(`profiles/${pid}/nodes/upgrade`, 'POST', { uuids: ns.map(n => n.uuid), tag: ns[0].target });
        ids = ids.concat(r.ids || []); skipped = skipped.concat(r.skipped || []);
      }
      toast(ids.length ? `Обновление запущено: ${ids.length}` : 'Ничего не запущено', skipped.length ? 'Пропущены: ' + skipped.map(s => `${s.name} — ${s.why}`).join('; ') : null, ids.length ? 'ok' : 'bad');
      UI.sel.clear(); refreshSoon();
    } });
}
function renew(n) {
  const r = n.rent;
  if (r.src === 'lux') return confirmAct({ title: `Продлить ${n.name}?`, icon: ['clock', 'warn'], ok: `Продлить за ${r.price_text}`,
    text: `Сервер в ${r.hoster || 'LuxHost'} продлится на срок тарифа, ${r.price_text} спишется с баланса ${r.by ? r.by + ' в ' : ''}${r.hoster || 'LuxHost'}.${r.by ? ' Бот сразу напишет об этом хозяину счёта.' : ''}`,
    fn: async () => { const x = await api(`profiles/${n.pid}/rent/${r.id}/renew`, 'POST'); toast(`${n.name}: аренда продлена`, x.message); D.rent[n.pid] = null; refreshSoon(); } });
  confirmAct({ title: `Продлить ${n.name}?`, icon: ['clock', 'warn'], ok: `Продлить за ${rubK(r.price_kop)}`,
    text: `Ещё 30 дней аренды. ${rubK(r.price_kop)} спишется с баланса Bobr Cloud` + (D.wallet && D.wallet.balance_kop != null ? `, сейчас там ${rubK(D.wallet.balance_kop)}.` : '.'),
    fn: async () => { const x = await api(`profiles/${n.pid}/rent/${r.id}/renew`, 'POST'); toast(`${n.name}: аренда продлена`, x.message); D.rent[n.pid] = null; refreshSoon(); } });
}
async function setAutoRenew(n, v, input) {
  try { await api(`profiles/${n.pid}/rent/${n.rent.id}/autorenew`, 'POST', { value: v }); n.rent.auto_renew = v; toast(v ? 'Автопродление включено' : 'Автопродление выключено', n.name); }
  catch (e) { input.checked = !v; toast('Не получилось', e.message, 'bad'); }
}
const stopJob = j => confirmAct({ title: 'Остановить установку?', icon: ['x', 'warn'], ok: 'Остановить', cls: 'danger solid',
  text: 'Бот прервёт то, что делает на сервере. Сервер останется у вас, деньги за него не вернутся. Потом можно нажать «Повторить» или переустановить систему.',
  fn: async () => { const r = await api(`jobs/${j.id}/stop`, 'POST'); toast(r.stopped ? 'Установка остановлена' : 'Останавливаю', r.message); D.job[j.id] = null; refreshSoon(); } });
async function retryJob(j, reinstall, force, wipe) {
  let full;
  try { full = await api('jobs/' + j.id); } catch (e) { return toast('Не получилось', e.message, 'bad'); }
  const rebuy = !full.server_id && (full.stages || []).some(s => s.code === 'buy');
  const run = async () => { const r = await api(`jobs/${j.id}/retry`, 'POST', { reinstall: !!reinstall, force: !!force, wipe: !!wipe }); toast('Задача запущена снова', r.rebuy ? 'Сервер покупается заново' : r.message || null); D.job[j.id] = null; refreshSoon(); };
  if (rebuy) confirmAct({ title: 'Купить сервер заново?', icon: ['wallet', 'warn'], ok: 'Повторить с покупкой', cls: 'danger solid',
    text: 'В прошлый раз сервер так и не был создан, поэтому повтор купит его снова и спишет оплату с баланса Bobr Cloud. Bobr Cloud сам возвращает деньги за несозданный сервер.', fn: run });
  else if (reinstall) confirmAct({ title: 'Переустановить систему?', icon: ['refresh', 'warn'], ok: 'Переустановить и повторить', cls: 'danger solid',
    text: (full.lux ? full.lux_name || 'LuxHost' : 'Bobr Cloud') + ' сотрёт всё на сервере и поставит чистую систему (3–15 минут), потом бот поставит ноду заново. Нужно, только если установке мешает то, что осталось на сервере.', fn: run });
  else if (wipe) confirmAct({ title: 'Почистить сервер?', icon: ['trash', 'warn'], ok: 'Почистить и повторить', cls: 'danger solid',
    text: `Бот остановит на ${full.ip || 'сервере'} прежнюю ноду, уберёт её остатки, nginx и сайт на нём, потом поставит новую ноду. Файлы ноды останутся в папке /opt. Если на сервере есть ваш сайт или другая работающая программа с nginx, не чистите.`, fn: run });
  else if (force) confirmAct({ title: 'Ставить на заблокированный IP?', icon: ['alert', 'warn'], ok: 'Ставить всё равно',
    text: 'Из России напрямую к этому IP не подключиться. Имеет смысл, если у ноды будет хост через Cloudflare CDN (установщик «XHTTP + VLESS Encryption») или вы скоро смените IP у хостера.', fn: run });
  else run().catch(e => toast('Не получилось', e.message, 'bad'));
}

/* задача упала на входе по SSH: новый пароль, пользователь, порт или IP — бот проверит вход и повторит сам */
function jobAccess(j) {
  const A = j.access, F = UI.jacc && UI.jacc.id === j.id ? UI.jacc : (UI.jacc = { id: j.id, ip: A.ip, user: A.user, port: String(A.port), auth: A.key === 'own' ? 'key' : 'password',
    password: '', key_text: '', sudo_password: '', res: null });
  const inp = (k, ph, extra = {}) => h('input', { class: 'inp' + (extra.mono === false ? '' : ' mono'), 'data-k': 'ja-' + k, value: F[k], placeholder: ph, autocomplete: 'off', spellcheck: 'false',
    oninput: e => { F[k] = e.target.value.trim(); }, ...extra.attrs });
  const send = e => busyBtn(e, async () => {
    try {
      const body = { ip: F.ip, user: F.user, port: F.port, ...(F.auth === 'key' ? { key: 'own', key_text: F.key_text } : { key: '', password: F.password }),
        ...(F.user !== 'root' && F.sudo_password ? { sudo_password: F.sudo_password } : {}) };
      const r = await api(`jobs/${j.id}/access`, 'POST', body);
      F.res = r;
      if (r.ok) { toast(r.reip ? 'Сначала смена IP' : 'Повторяю задачу', r.message); UI.jacc = null; D.job[j.id] = null; refreshSoon(); if (r.reip) go('task/' + r.reip); }
    } catch (x) { F.res = { ok: false, message: x.message }; }
    render();
  });
  const moved = F.ip && F.ip !== A.ip;
  return h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:16px' },
    h('div', null, h('b', null, 'Вход на сервер'), h('div', { class: 'hint', style: 'margin-top:4px' },
      'Поменяли пароль, пользователя или IP у хостера — укажите новые. Бот проверит вход и сам повторит задачу.')),
    A.why && !F.res ? h('div', { class: 'hint', style: 'user-select:text' }, A.why + '.') : null,
    h('div', { style: 'display:grid;grid-template-columns:minmax(0,1fr) 92px;gap:10px' },
      fld('IP сервера', inp('ip', '203.0.113.10', { attrs: { inputmode: 'decimal' } })), fld('Порт', inp('port', '22', { attrs: { inputmode: 'numeric' } }))),
    moved && A.node ? h('div', { class: 'hint' }, `IP другой: сначала бот перепривяжет ноду на ${F.ip} — DNS и адрес в панели, — потом повторит эту задачу.`) : null,
    fld('Пользователь', inp('user', 'root')),
    seg([{ v: 'password', l: 'Пароль' }, { v: 'key', l: 'Ключ' }], F.auth, v => { F.auth = v; render(); }, 'Как входить'),
    F.auth === 'key' ? fld('Закрытый ключ', h('textarea', { class: 'inp mono', rows: '4', 'data-k': 'ja-key', spellcheck: 'false', placeholder: '-----BEGIN OPENSSH PRIVATE KEY-----', oninput: e => { F.key_text = e.target.value; } }, F.key_text),
      A.key === 'own' ? 'Пусто — оставить прежний ключ.' : null)
      : fld('Пароль', inp('password', 'новый пароль', { attrs: { type: 'password' } }), 'Пусто — оставить прежний.'),
    F.user && F.user !== 'root' ? fld('Пароль sudo', inp('sudo_password', 'если sudo спрашивает пароль', { attrs: { type: 'password' } })) : null,
    F.res && !F.res.ok ? h('div', { class: 'err', role: 'alert' }, F.res.message) : null,
    h('div', { class: 'chips', style: 'margin:0;padding:0' }, btn('Проверить и повторить', send, 'primary', 'retry'), btn('Повторить как есть', () => retryJob(j), 's ghost'),
      luxJobMine(j) ? btn('Переустановить систему', () => retryJob(j, true), 's ghost') : null));
}

/* ── «Требует внимания» ── */
function attention() {
  const ns = allNodes().filter(n => !inBg(n.pid)), out = [], st = D.st;
  if (st.issues && st.issues.length) out.push({ key: 'issues:' + st.issues.join(','), sev: 'warn', icon: 'sliders', title: 'Нужна настройка', text: st.issues.join(', '),
    acts: [{ l: 'Настроить', p: 1, fn: () => go(isAdmin() ? 'settings/connections' : 'groups') }] });
  if (st.host && st.host.level === 'bad') out.push({ key: 'host', sev: 'bad', icon: 'server', title: 'Серверу бота не хватает ресурсов', text: `Процессор ${st.host.cpu ?? '—'}%, память ${st.host.mem ?? '—'}%`,
    acts: [{ l: 'Подробнее', fn: () => go('settings/health') }] });
  for (const n of ns.filter(offline))
    out.push({ key: 'off:' + n.id, sev: 'bad', icon: 'unplug', title: `${n.name} не на связи`, text: `${n.group} · панель не видит ноду`,
      acts: [{ l: 'Открыть', p: 1, fn: () => go('node/' + n.id) }] });
  const dec = D.dec || [];
  if (dec.length) out.push({ key: 'dec:' + dec.map(x => x.key).join(','), sev: 'bad', icon: 'inbox', title: dec.length === 1 ? dec[0].title : `Ждут вашего решения: ${dec.length}`, text: dec.length === 1 ? dec[0].what : dec.slice(0, 3).map(x => x.title).join(' · ') + (dec.length > 3 ? '…' : ''),
    acts: [{ l: dec.length === 1 ? 'Решить' : 'Открыть', p: 1, fn: () => go('decisions') }] });
  const asked = new Set(dec.map(x => x.key));
  for (const n of ns.filter(n => waitsMe(n) && !asked.has('mon:' + n.mon.tok)))
    out.push({ key: 'me:' + n.id + ':' + n.mon.step, sev: 'bad', icon: 'wallet', title: `${n.name}: нужно ваше решение`,
      text: n.mon.step === 'replace' ? freeDone(n) + ' Купить новую ноду в той же локации? Домен, тариф и сквады — на ваш выбор.'
        : freeDone(n) + ' Сменить IP в Bobr Cloud? Это платно.',
      acts: [{ l: n.mon.step === 'replace' ? 'Выбрать и купить' : 'Сменить IP', p: 1, fn: () => n.mon.step === 'replace' ? replaceNode(n, true) : confirmReip(n) }, { l: 'Не трогать', fn: () => ignoreNode(n) }] });
  for (const n of ns.filter(n => ruState(n) === 'bad' && !waitsMe(n) && !asked.has('mon:' + n.mon.tok)))
    out.push({ key: 'ru:' + n.id, sev: 'warn', icon: 'shieldX', title: `${n.name} не проходит из России`,
      text: `${n.mon.since ? since(n.mon.since * 1000) + ' · ' : ''}${n.mon.dead ? 'сервер не отвечает нигде — проверьте оплату у хостера · ' : n.mon.status === 'gave_up' ? 'автопочинка не помогла · ' : ''}${n.online != null ? `у ${n.online} пользователей может не быть связи` : n.group}. Платное — только после вашего подтверждения`,
      acts: [{ l: 'Починить', p: 1, fn: () => fixNode(n) }, { l: 'Новая нода', fn: () => replaceNode(n, false) }, { l: 'Не чинить', fn: () => ignoreNode(n) }] });
  for (const a of (D.scale || []).filter(a => !inBg(a.pid) && !asked.has('scale:' + a.tok)))
    out.push({ key: 'scale:' + a.name, sev: 'run', icon: 'plus', title: `${a.name} перегружена — докупить ноду рядом?`, text: `${a.group} · ${a.label}${a.price_kop ? ', ' + rubK(a.price_kop) + '/мес' : ''}. Без вашего подтверждения бот ничего не покупает`,
      acts: [{ l: 'Выбрать и докупить', p: 1, fn: () => scaleNode(a) }] });
  const failed = D.jobs.filter(j => jobBad(j));
  if (failed.length > 3) out.push({ key: 'failed:' + failed.map(j => j.id).join(','), sev: 'bad', icon: 'alert', title: `${pl(failed.length, 'задача', 'задачи', 'задач')} с ошибкой за 3 дня`, text: failed.slice(0, 3).map(j => j.domain).join(', ') + '…',
    acts: [{ l: 'Показать', p: 1, fn: () => { UI.af = 'failed'; go('activity'); } }] });
  else for (const j of failed) out.push({ key: 'job:' + j.id, sev: 'bad', icon: 'alert', title: `${jobTitle(j)} — ошибка`, text: j.error || `остановилась на шаге «${j.stage}»`,
    acts: [{ l: 'Повторить', p: 1, fn: () => retryJob(j) }, { l: 'Подробнее', fn: () => go('task/' + j.id) }] });
  for (const n of ns.filter(n => rentSoon(n) && n.rent.mine !== false && !asked.has('rent:' + n.rent.id)))
    out.push({ key: 'rent:' + n.id, sev: 'warn', icon: 'clock', title: n.rent.src === 'lux' && !(n.rent.days_left > 0) ? `${n.name}: сервер отключают` : `Аренда ${n.name} кончится через ${pl(Math.max(0, Math.round(n.rent.days_left)), 'день', 'дня', 'дней')}`,
      text: (n.rent.src === 'lux' ? `${n.rent.hoster || 'LuxHost'} · ${n.rent.price_text} · ` : '') + (n.rent.risk || `Автопродление выключено · ${rubK(n.rent.price_kop)} за 30 дней`), acts: [{ l: 'Продлить', p: 1, fn: () => renew(n) }, { l: 'Открыть', fn: () => go('node/' + n.id) }] });
  const old = ns.filter(outdated);
  if (old.length) out.push({ key: 'old:' + old[0].target + ':' + old.length, sev: 'run', icon: 'up', title: `${pl(old.length, 'нода', 'ноды', 'нод')} на старой версии`, text: `Есть ${old[0].target}`,
    acts: [{ l: 'Обновить все', p: 1, fn: () => updateNodes(old) }, { l: 'Показать', fn: () => { UI.nf = { ...UI.nf, status: 'old', cc: null, q: '', group: 'all' }; go('nodes'); } }] });
  return out;
}
/* Смахнуть уведомление: скрыто на этом устройстве, пока проблема не уйдёт (или сутки) — вернётся, если случится снова.
   Нужен ключ, связанный с самой проблемой: другая проблема по той же ноде — новое уведомление. */
const ATTN_KEY = 'bn-attn-hidden', ATTN_TTL = 86400e3;
let attnHidden = {};
try { attnHidden = JSON.parse(localStorage.getItem(ATTN_KEY) || '{}') || {}; } catch (e) { /* без хранилища */ }
const attnSave = () => { try { localStorage.setItem(ATTN_KEY, JSON.stringify(attnHidden)); } catch (e) { /* без хранилища */ } };
function attnVisible(items, settled) {
  const now = Date.now(), live = new Set(items.map(a => a.key));
  let changed = false;
  for (const k of Object.keys(attnHidden))  // проблема ушла (данные загружены целиком) или прошли сутки — забываем
    if (now - attnHidden[k] > ATTN_TTL || (settled && !live.has(k))) { delete attnHidden[k]; changed = true; }
  if (changed) attnSave();
  return items.filter(a => !a.key || !attnHidden[a.key]);
}
function attnDismiss(a) {
  attnHidden[a.key] = Date.now(); attnSave(); render(true);
  toast('Скрыто', 'Вернётся, если проблема останется через сутки или случится снова', 'info',
    { l: 'Вернуть', fn: () => { delete attnHidden[a.key]; attnSave(); render(true); } });
}
function attnSwipe(el, a) {  // горизонтальный свайп; вертикальная прокрутка и нажатия на кнопки — как раньше
  let x0 = 0, y0 = 0, dx = 0, dir = '', far = false;
  el.addEventListener('touchstart', e => { const t = e.touches[0]; x0 = t.clientX; y0 = t.clientY; dx = 0; dir = ''; far = false; el.style.transition = 'none'; }, { passive: true });
  el.addEventListener('touchmove', e => {
    const t = e.touches[0], mx = t.clientX - x0, my = t.clientY - y0;
    if (!dir && Math.abs(mx) + Math.abs(my) > 8) dir = Math.abs(mx) > Math.abs(my) * 1.3 ? 'x' : 'y';
    if (dir !== 'x') return;
    e.preventDefault(); dx = mx;
    const over = Math.abs(dx) > el.offsetWidth * 0.35; if (over !== far) { far = over; haptic(); }   // отпустите — скроется
    el.style.transform = `translateX(${dx}px)`; el.style.opacity = String(Math.max(0.2, 1 - Math.abs(dx) / el.offsetWidth));
  }, { passive: false });
  const end = () => {
    if (dir !== 'x') return;
    el.style.transition = 'transform .2s ease, opacity .2s ease';
    if (Math.abs(dx) > el.offsetWidth * 0.35) {
      el.style.transform = `translateX(${dx > 0 ? '' : '-'}110%)`; el.style.opacity = '0';
      setTimeout(() => attnDismiss(a), 180);
    } else { el.style.transform = ''; el.style.opacity = ''; }
    dir = '';
  };
  el.addEventListener('touchend', end); el.addEventListener('touchcancel', end);
  el.addEventListener('click', e => { if (Math.abs(dx) > 8) { e.stopPropagation(); e.preventDefault(); } }, true);  // свайп — не нажатие
}
function attnRow(a) {
  const el = h('div', { class: 'attn-item' + (a.key ? ' swipe' : '') }, h('div', { class: 'attn-ic ' + a.sev }, ic(a.icon)),
    h('div', { class: 'what' }, h('b', null, a.title), h('span', null, a.text)),
    h('div', { class: 'acts' }, a.acts.map(x => btn(x.l, x.fn, 's ' + (x.p ? 'primary' : ''))),
      a.key ? h('button', { type: 'button', class: 'attn-x', title: 'Скрыть', 'aria-label': 'Скрыть уведомление', onclick: () => attnDismiss(a) }, ic('x')) : null));
  if (a.key) attnSwipe(el, a);
  return el;
}
const jobTitle = j => (j.spec && j.spec.startsWith('Xray') ? j.spec.split(' ').slice(0, 2).join(' ') + ' · ' : j.spec && j.spec.startsWith('обновление') ? 'Обновление ' : j.spec === 'смена IP' ? 'Смена IP ' : j.spec === 'дополнения на ноде' ? 'Дополнения ' : 'Установка ') + (j.loc_name && !/[А-я]/.test(j.loc_name) ? j.loc_name : j.domain);

/* ── Обзор ── */
function vOverview() {
  const ns = allNodes(), gs = groups();
  const all = attention(), items = attnVisible(all, gs.every(p => D.nodes[p.id] || D.nerr[p.id]) && !D.cachedAt), hiddenN = all.length - items.length;
  const showHidden = hiddenN ? h('button', { type: 'button', class: 'btn ghost s', style: 'margin-top:8px', onclick: () => { attnHidden = {}; attnSave(); render(true); } },
    `Показать скрытые (${hiddenN})`) : null;
  if (!gs.length) return [pageH('Добро пожаловать', 'Подключите панель Remnawave — бот начнёт ставить в неё ноды и следить за ними.'),
    empty('layers', 'Групп пока нет', 'Группа — это панель Remnawave со своим доменом и нодами.', btn('Подключить панель', newGroup, 'primary', 'plus'))];
  const cnt = f => ns.filter(f).length;
  const okN = cnt(n => n.connected && !n.disabled && ruState(n) !== 'bad'), offN = cnt(offline), blkN = cnt(n => ruState(n) === 'bad'), disN = cnt(n => n.disabled),
    online = ns.reduce((s, n) => s + (n.online || 0), 0);
  const byCc = {};
  for (const n of ns) { const c = byCc[n.country || '—'] || (byCc[n.country || '—'] = { n: 0, bad: 0 }); c.n++; if (urgent(n)) c.bad++; }
  const to = p => () => { UI.nf = { ...UI.nf, status: 'all', cc: null, q: '', group: 'all', ...p }; go('nodes'); };
  const stat = (k, l, p, cls) => h('button', { type: 'button', class: 'stat', onclick: to(p) }, h('span', { class: 'k ' + (cls || '') }, k), h('span', { class: 'l' }, l));
  const loadingNodes = gs.some(p => !D.nodes[p.id] && !D.nerr[p.id]);
  return [
    signalOn() ? sgHero() : [heroBanner(),
    pageH('Обзор', `${pl(ns.length, 'нода', 'ноды', 'нод')} в ${pl(gs.length, 'группе', 'группах', 'группах')}` + (D.cachedAt ? ` · данные на ${clock(D.cachedAt)}, обновляю…`
      : D.mon && D.mon.every ? ` · проверка из России раз в ${Math.round(D.mon.every / 60)} мин` : ''))],
    nodesErrors(),
    h('section', { class: 'section', 'aria-labelledby': 'h-attn' },
      h('div', { class: 'section-h' }, h('h2', { id: 'h-attn' }, 'Требует внимания'), items.length ? h('span', { class: 'tag' }, items.length) : null),
      items.length ? h('div', { class: 'airmail' }, h('div', { class: 'inner' }, items.map(attnRow)))
        : h('div', { class: 'sheet all-clear' }, h('div', { class: 'attn-ic', style: 'background:var(--ok-soft);color:var(--ok)' }, ic('check')),
          h('div', null, h('b', null, loadingNodes ? 'Проверяю панели…' : hiddenN ? 'Новых проблем нет' : 'Всё в порядке'),
            h('div', { class: 'muted' }, loadingNodes ? 'Загружаю свежие данные с панелей групп.' : hiddenN ? 'Остальные уведомления вы скрыли — они вернутся, если проблема не уйдёт за сутки.'
              : 'Ноды на связи и проходят из России. Если что-то случится, бот напишет в Telegram.'))),
      showHidden),
    h('div', { class: 'grid2' },
      h('div', null,
        h('section', { class: 'section' },
          h('div', { class: 'section-h' }, h('h2', null, signalOn() ? 'Страны' : 'Парк'), btn('Все ноды', to({}), 'ghost s more')),
          h('div', { class: 'sheet fleet' },
            signalOn() ? null : h('div', { class: 'stats' },
              stat(okN, 'в порядке', { status: 'ok' }), offN ? stat(offN, 'нет связи', { status: 'off' }, 'bad') : null, blkN ? stat(blkN, 'не из России', { status: 'blocked' }, 'warn') : null,
              disN ? stat(disN, 'выключено', {}, 'faint') : null,
              h('div', { class: 'stat', style: 'cursor:default' }, h('span', { class: 'k' }, online.toLocaleString('ru-RU')), h('span', { class: 'l' }, 'онлайн сейчас'))),
            h('div', { class: 'countries', role: 'list', 'aria-label': 'Страны' }, Object.entries(byCc).sort((a, b) => b[1].n - a[1].n).map(([cc, c]) =>
              h('button', { type: 'button', role: 'listitem', class: 'cty' + (c.bad ? ' has-bad' : ''), title: c.bad ? `${c.bad} требуют внимания` : '', onclick: to({ cc }) },
                flag(cc) ? h('span', { class: 'flag' }, flag(cc)) : null, cc, h('span', { class: 'n' }, c.bad ? `${c.bad}/${c.n}` : c.n)))))),
        h('section', { class: 'section' },
          h('div', { class: 'section-h' }, h('h2', null, 'Группы'), btn('Все группы', () => go('groups'), 'ghost s more')),
          signalOn() ? sgGroups(gs) : h('div', { class: 'list' }, gs.map(groupRow)))),
      h('section', { class: 'section' },
        h('div', { class: 'section-h' }, h('h2', null, 'Недавно'), btn('Все задачи', () => go('activity'), 'ghost s more')),
        D.jobs.length ? h('div', { class: 'list' }, D.jobs.slice(0, innerWidth < 720 ? 3 : 7).map(taskRow)) : empty('activity', 'Пока тихо', 'Здесь появятся установки, обновления и починки.'))),
    h('section', { class: 'section' }, h('div', { class: 'section-h' }, h('h2', null, 'Блокировки')), h('div', { class: 'list' }, [statsRow(), adviceRow(gs.filter(p => D.nodes[p.id]))].map(hubRow))),
  ];
}
function groupRow(p) {
  const ns = allNodes().filter(n => n.pid === p.id), bad = ns.filter(ill).length;
  const who = p.kind === 'user' ? p.created_by_label : p.kind === 'shared' ? 'от администратора' : '';
  return h('button', { type: 'button', class: 'li', onclick: () => go('group/' + p.id) },
    h('div', { class: 'ic-tile' }, ic('layers')),
    h('div', { class: 'grow' }, h('div', { class: 't' }, p.name), h('div', { class: 's' }, `${(p.panel_url || '').replace(/^https?:\/\//, '')} · ${D.nodes[p.id] ? pl(ns.length, 'нода', 'ноды', 'нод') : 'загружаю…'}`)),
    inBg(p.id) ? h('span', { class: 'tag' }, 'в фоне') : who ? h('span', { class: 'tag hide-m' }, who) : null,
    D.nerr[p.id] ? h('span', { class: 'st bad' }, 'панель не отвечает') : ns.length ? h('span', { class: 'st ' + (bad ? 'bad' : 'ok') }, bad ? `${bad} с проблемой` : 'в порядке') : null,
    h('span', { class: 'chev' }, ic('chevR')));
}
const JOB_ST = { done: ['ok', 'готово'], failed: ['bad', 'ошибка'] };
function taskRow(j) {
  const [cls, word] = j.over ? ['', j.over === 'done' ? 'потом получилось' : 'пробовали ещё'] : JOB_ST[j.status] || ['run', 'идёт'];
  const ts = (j.status === 'done' || j.status === 'failed' ? j.updated_at : j.created_at) * 1000;
  return h('button', { type: 'button', class: 'li', onclick: () => go('task/' + j.id) },
    h('div', { class: 'attn-ic ' + (cls === 'ok' ? '' : cls), style: cls === 'ok' ? 'background:var(--ok-soft);color:var(--ok)' : '' }, ic(j.spec && j.spec.startsWith('обновление') ? 'up' : j.spec === 'смена IP' ? 'globe' : 'box')),
    h('div', { class: 'grow' }, h('div', { class: 't' }, jobTitle(j)), h('div', { class: 's' }, `${ago(ts)} · ${j.profile}`)),
    h('span', { class: 'st ' + cls }, word), h('span', { class: 'chev' }, ic('chevR')));
}

/* ── Ноды ── */
const FILTERS = [
  { v: 'all', l: 'Все', f: () => true }, { v: 'attn', l: 'Внимание', f: ill },
  { v: 'ok', l: 'На связи', f: n => n.connected && !n.disabled }, { v: 'off', l: 'Нет связи', f: offline },
  { v: 'blocked', l: 'Не из России', f: n => ruState(n) === 'bad' }, { v: 'old', l: 'Старая версия', f: outdated },
];
const SORTS = { attn: 'По странам', name: 'По имени', load: 'По нагрузке', online: 'По онлайну' };
const rank = n => (offline(n) ? 0 : ruState(n) === 'bad' ? 1 : rentSoon(n) ? 2 : n.busy ? 3 : outdated(n) ? 4 : n.disabled ? 6 : 5);
/* вход моста — сразу под своей нодой выхода (если та тоже в списке) */
function pairBridges(list) {
  const ids = new Set(list.map(n => n.pid + '~' + n.uuid)), out = [];
  const under = n => n.bridge_exit && ids.has(n.pid + '~' + n.bridge_exit);
  for (const n of list) {
    if (under(n)) continue;
    out.push(n);
    out.push(...list.filter(e => e.pid === n.pid && e.bridge_exit === n.uuid));
  }
  return out;
}
const bridgeExit = n => n.bridge_exit ? N(n.pid + '~' + n.bridge_exit) : null;
function filtered(ns, f) {
  return pairBridges(sortedNodes(ns, f));
}
/* сверху — ноды с бедой, внизу — выключенные, остальные по странам: Швеция рядом со Швецией */
const LAND = {};
const land = n => { const c = (n.country || '').toUpperCase(); return LAND[c] || (LAND[c] = (/^[A-Z]{2}$/.test(c) && c !== 'XX' && (sgCountry(c) || c)) || 'яяя'); };
const tier = n => rank(n) < 2 ? rank(n) : n.disabled ? 3 : 2;
function sortedNodes(ns, f) {
  const q = f.q.trim().toLowerCase(), F = (FILTERS.find(x => x.v === f.status) || FILTERS[0]).f;
  return ns.filter(n => F(n) && (f.group === 'all' || String(n.pid) === f.group) && (!f.cc || (n.country || '—') === f.cc) &&
    (!q || [n.name, n.address, n.domain, n.country, n.group].some(s => (s || '').toLowerCase().includes(q))))
    .sort((a, b) => f.sort === 'name' ? a.name.localeCompare(b.name) : f.sort === 'load' ? ((b.load || {}).cpu ?? -1) - ((a.load || {}).cpu ?? -1)
      : f.sort === 'online' ? (b.online || 0) - (a.online || 0) : tier(a) - tier(b) || land(a).localeCompare(land(b), 'ru') || a.name.localeCompare(b.name, 'ru', { numeric: true }));
}
function vNodes() {
  const all = allNodes(), f = UI.nf, gs = groups();
  if (f.group !== 'all' && !gs.some(p => String(p.id) === f.group)) f.group = 'all';
  const add = btn('Добавить ноды', () => openDeploy(), 'primary', 'plus');
  const loadingNodes = gs.some(p => !D.nodes[p.id] && !D.nerr[p.id]);
  if (!all.length) return [pageH('Ноды'), nodesErrors(), loadingNodes ? skeleton() : empty('server', 'Нод пока нет', gs.length ? 'Выберите страны и тариф — бот купит серверы, поставит ноды и пропишет DNS.' : 'Сначала подключите панель Remnawave.', gs.length ? add : btn('Подключить панель', newGroup, 'primary', 'plus'))];
  const scoped = all.filter(n => (f.group === 'all' || String(n.pid) === f.group) && (!f.cc || (n.country || '—') === f.cc));
  const list = filtered(all, f);
  const mine = f.group === 'all' ? all : all.filter(n => String(n.pid) === f.group), others = all.length - mine.length ? all.filter(n => String(n.pid) !== f.group && urgent(n)).length : 0;
  const set = p => { UI.nf = { ...UI.nf, ...p }; render(); };
  return [
    pageH(signalOn() ? pl(mine.length, 'нода', 'ноды', 'нод') : 'Ноды', signalOn() ? null : `${pl(mine.length, 'нода', 'ноды', 'нод')} ${f.group === 'all' ? 'во всех группах' : 'в группе «' + G(+f.group).name + '»'} · строка открывает карточку`),
    nodesErrors(),
    h('div', { class: 'toolbar' },
      seg(FILTERS.map(x => ({ v: x.v, l: x.l, n: scoped.filter(x.f).length })).filter(x => x.v === 'all' || x.n || x.v === f.status), f.status, v => set({ status: v }), 'Состояние'),
      h('label', { class: 'field-s' }, ic('search'), h('span', { class: 'sr' }, 'Поиск'),
        h('input', { 'data-k': 'nq', placeholder: 'Имя, домен, страна', value: f.q, oninput: e => set({ q: e.target.value }) }),
        f.q ? h('button', { type: 'button', class: 'icon-btn', style: 'width:24px;height:24px;border:0', 'aria-label': 'Очистить', onclick: () => set({ q: '' }) }, ic('x')) : null),
      gs.length > 1 ? h('select', { class: 'sel', 'aria-label': 'Группа', value: f.group, onchange: e => { ngSave(e.target.value); set({ group: e.target.value }); } },
        h('option', { value: 'all' }, 'Все группы'), gs.map(p => h('option', { value: String(p.id) }, p.name))) : null,
      h('select', { class: 'sel hide-m', 'aria-label': 'Сортировка', value: f.sort, onchange: e => set({ sort: e.target.value }) }, Object.entries(SORTS).map(([v, l]) => h('option', { value: v }, l))),
      h('button', { type: 'button', class: 'btn show-m', 'aria-pressed': String(UI.selMode), onclick: () => { UI.selMode = !UI.selMode; if (!UI.selMode) UI.sel.clear(); render(); } }, UI.selMode ? 'Готово' : 'Выбрать')),
    others ? h('button', { type: 'button', class: 'btn s', style: 'margin:0 0 12px', onclick: () => set({ status: 'attn', group: 'all', cc: null, q: '' }) }, ic('alert'), `В других группах требуют внимания: ${others}`) : null,
    f.cc ? h('div', { style: 'margin:-2px 0 12px' }, h('button', { type: 'button', class: 'chip', 'aria-pressed': 'true', onclick: () => set({ cc: null }) },
      flag(f.cc) ? h('span', { class: 'flag' }, flag(f.cc)) : null, f.cc, ic('x'))) : null,
    list.length ? [nodesTable(list, gs.length > 1 && f.group === 'all'), nodeCards(list)]
      : empty('search', 'Ничего не нашлось', 'Попробуйте другой запрос или сбросьте фильтры.', btn('Сбросить фильтры', () => set({ status: 'all', q: '', cc: null, group: 'all' }))),
    bulkBar(),
  ];
}
function ruCell(n) {
  const s = ruState(n);
  if (!n.connected || n.disabled || s === 'none') return h('span', { class: 'faint', title: s === 'none' ? 'Чекеры ещё не проверяли эту ноду' : null }, '—');
  return s === 'bad' ? h('span', { class: 'ru bad' }, ic('shieldX'), 'не проходит') : s === 'run' ? h('span', { class: 'ru', style: 'color:var(--run)' }, ic('refresh'), 'чинится')
    : s === 'back' ? h('span', { class: 'ru', style: 'color:var(--run)' }, ic('refresh'), 'оживает') : s === 'ign' ? h('span', { class: 'faint' }, 'не чиним') : h('span', { class: 'ru ok' }, ic('check'), 'проходит');
}
/* пределы — те же, что у предупреждений бота (HIGH в autopilot.py) */
const LOAD_LIM = { mem: 90, disk: 90, cpu: 85 }, LOAD_W = { mem: 'память', disk: 'диск', cpu: 'процессор' };
const loadHot = l => l ? Object.keys(LOAD_LIM).filter(k => (l[k] || 0) >= LOAD_LIM[k]) : [];
function loadBar(l) {
  if (!l || l.cpu == null) return h('span', { class: 'faint' }, '—');
  const top = loadHot(l)[0], v = top ? l[top] : l.cpu;       // память или диск на пределе важнее свободного процессора
  return h('span', { class: 'load' + (top || v >= 80 ? ' hot' : ''), title: `Процессор ${l.cpu}%` + (l.mem != null ? `, память ${l.mem}%` : '') + (l.disk != null ? `, диск ${l.disk}%` : '') },
    h('span', { class: 'bar' }, h('i', { style: `width:${v}%` })), h('span', { class: 'num' }, v + '%' + (top && top !== 'cpu' ? ' ' + LOAD_W[top] : '')));
}
const verCell = n => !n.version ? h('span', { class: 'faint' }, '—') : outdated(n) ? h('span', { class: 'tag warn mono', title: `Есть ${n.target}` }, n.version) : h('span', { class: 'mono faint' }, n.version);
function toggleSel(id) { UI.sel.has(id) ? UI.sel.delete(id) : UI.sel.add(id); render(); }
function nodesTable(list, groupCol) {
  const allSel = list.every(n => UI.sel.has(n.id));
  return h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl' },
    h('thead', null, h('tr', null,
      h('th', { style: 'width:44px' }, h('input', { type: 'checkbox', class: 'cb', 'aria-label': 'Выбрать все', checked: allSel && list.length > 0,
        onchange: e => { list.forEach(n => e.target.checked ? UI.sel.add(n.id) : UI.sel.delete(n.id)); render(); } })),
      h('th', null, 'Нода'), groupCol ? h('th', { class: 'c-group' }, 'Группа') : null, h('th', null, 'Связь'), h('th', null, 'Из России'),
      h('th', { class: 'r' }, 'Онлайн'), h('th', null, 'Версия'), h('th', null, 'Нагрузка'))),
    h('tbody', null, list.map(n => h('tr', { class: UI.sel.has(n.id) ? 'sel' : '', tabindex: '0', onclick: () => go('node/' + n.id), onkeydown: e => { if (e.key === 'Enter') go('node/' + n.id); } },
      h('td', { onclick: e => e.stopPropagation() }, h('input', { type: 'checkbox', class: 'cb', 'aria-label': 'Выбрать ' + n.name, checked: UI.sel.has(n.id), onchange: () => toggleSel(n.id) })),
      h('td', null, h('div', { class: 'node-cell', style: n.bridge_exit ? 'padding-left:18px' : '' }, h('span', { class: 'flag', title: n.country }, flag(n.country)),
        h('div', { style: 'min-width:0' }, h('b', null, n.name), h('span', null, bridgeExit(n) ? `вход моста → ${bridgeExit(n).name}` : n.domain || n.address)))),
      groupCol ? h('td', { class: 'muted c-group' }, n.group) : null,
      h('td', null, stChip(n)), h('td', null, ruCell(n)),
      h('td', { class: 'r num' }, n.online ?? '—'), h('td', null, verCell(n)), h('td', null, loadBar(n.load)))))));
}
function nodeCards(list) {
  if (signalOn()) return sgCards(list);
  return h('div', { class: 'cards' }, list.map(n => h('button', { type: 'button', class: 'node-card' + (UI.sel.has(n.id) ? ' sel' : ''), onclick: () => UI.selMode ? toggleSel(n.id) : go('node/' + n.id) },
    UI.selMode ? h('span', { class: 'cb-m' + (UI.sel.has(n.id) ? ' on' : '') }, UI.sel.has(n.id) ? ic('check') : null) : h('span', { class: 'flag' }, flag(n.country)),
    h('div', { class: 'grow' }, h('div', { class: 't' }, n.name, outdated(n) ? h('span', { class: 'tag warn mono' }, n.version) : null, rentSoon(n) ? h('span', { class: 'tag warn' }, 'аренда') : null),
      h('div', { class: 's' }, bridgeExit(n) ? `↳ вход моста → ${bridgeExit(n).name}` : n.domain || n.address)),
    h('div', { class: 'side' }, stChip(n), h('span', { class: 'faint num', style: 'font-size:12.5px' }, n.connected && n.online != null ? `${n.online} онлайн` : '')))));
}
function bulkBar() {
  const list = allNodes().filter(n => UI.sel.has(n.id));
  if (!list.length) return null;
  return h('div', { class: 'bulk', role: 'toolbar', 'aria-label': 'Действия с выбранными' },
    h('b', null, `Выбрано: ${list.length}`),
    btn('Обновить', () => updateNodes(list), 's primary', 'up', { disabled: !list.some(outdated), title: list.some(outdated) ? null : 'Все выбранные уже на нужной версии' }),
    btn('Обновить до версии…', () => updateNodes(list, true), 's', 'up'),
    btn('Настроить', () => bulkApply(list), 's', 'sliders'),
    h('span', { class: 'sp' }),
    h('button', { type: 'button', class: 'btn s', 'aria-label': 'Снять выбор', onclick: () => { UI.sel.clear(); UI.selMode = false; render(); } }, ic('x')));
}

/* ── Карточка ноды ── */
function postmark(n) {
  const c = conn(n), id = 'pm' + n.uuid.replace(/\W/g, '');
  const ring = `BOBRNET · ${n.name.toUpperCase()} · ${n.group.toUpperCase()} ·`.slice(0, 40);
  return `<svg class="postmark ${c.cls}" viewBox="0 0 100 100" role="img" aria-label="Состояние: ${esc(c.word)}, ${clock()}">
    <defs><path id="${id}" d="M50,50 m-37,0 a37,37 0 1,1 74,0 a37,37 0 1,1 -74,0"/></defs>
    <circle cx="50" cy="50" r="47" fill="none" stroke="currentColor" stroke-width="2.2"/>
    <circle cx="50" cy="50" r="29" fill="none" stroke="currentColor" stroke-width="1.1"/>
    <text font-size="8" textLength="226" lengthAdjust="spacing"><textPath href="#${id}">${esc(ring)}</textPath></text>
    <text x="50" y="48" text-anchor="middle" font-size="${c.short.length > 8 ? 7.4 : 8.4}">${c.short}</text>
    <text x="50" y="61" text-anchor="middle" font-size="10.5">${clock()}</text></svg>`;
}
function loadDetail(n) {
  if (D.detail[n.id] && (D.detail[n.id].loading || Date.now() - D.detail[n.id].at < 20000)) return;
  const prev = (D.detail[n.id] || {}).d;  // прежние (из кэша) — на экране, пока грузятся свежие
  D.detail[n.id] = { d: prev, loading: true, at: Date.now() };
  api(`profiles/${n.pid}/nodes/${n.uuid}`).then(r => { D.detail[n.id] = { d: r, at: Date.now() }; cacheSave(); })
    .catch(e => { D.detail[n.id] = prev ? { d: prev, at: Date.now() } : { err: e.message, at: Date.now() }; }).then(() => render(true));
}
function drawerNode(n) {
  loadDetail(n);
  const tab = UI.tabs.node || 'overview', deep = tab === 'overview' && UI.nload === n.id && signalOn();
  const TABS = [['overview', 'Обзор'], ['more', 'Настройки'], ['bridge', 'Вход через Россию'], ['history', 'История']];
  const sub = nsPage(n);
  const body = { overview: deep ? sgLoadPage : nodeOverview, more: nodeSettings, bridge: nodeBridge, history: nodeHistory }[tab](n, D.detail[n.id] || {});
  return h('aside', { class: 'drawer' + (signalOn() ? ' ' + sgNodeMood(n) : ''), role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Нода ' + n.name },
    sub ? nsHead(n) : signalOn() ? sgNodeHead(n) : h('div', { class: 'drawer-h' }, h('div', { html: postmark(n) }),
      h('div', { style: 'min-width:0;flex:1' },
        h('h2', null, flag(n.country) ? h('span', { class: 'flag' }, flag(n.country)) : null, n.name),
        h('div', { class: 'mono', style: 'font-size:13px;overflow-wrap:anywhere' }, n.domain || n.address),
        h('div', { class: 'muted', style: 'font-size:13px;margin-top:2px' }, `${n.group}${n.profile ? ' · ' + n.profile : ''}`)),
      h('button', { type: 'button', class: 'icon-btn x', onclick: closeOverlay, 'aria-label': 'Закрыть' }, ic('x'))),
    sub ? null : h('div', { class: 'tabs', role: 'tablist' }, TABS.map(([v, l]) => h('button', { type: 'button', role: 'tab', 'aria-selected': String(v === tab), onclick: () => { UI.tabs.node = v; UI.relay = UI.nload = null; render(); } }, l))),
    h('div', { class: 'drawer-body', 'data-keep': 'node-' + n.id + tab + (UI.relay ? UI.relay.id : '') + sub + (deep ? '-load' : '') }, body));
}
const kv = (k, v, act) => [h('div', { class: 'k' }, k), h('div', { class: 'v' }, v), h('div', null, act || null)];
const copyBtn = (v, what) => h('button', { type: 'button', class: 'icon-btn', style: 'width:30px;height:30px;border:0', onclick: () => copy(v, what), 'aria-label': 'Скопировать ' + what }, ic('copy'));
function nodeOverview(n, det) {
  const d = det.d, c = conn(n), running = activeJobs().find(j => j.id === n.busy_job || j.profile_id === n.pid && (j.domain === n.domain || j.domain === n.address));
  const r = n.rent;
  return [
    waitsMe(n) ? h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('wallet')), h('div', { class: 'grow' }, h('b', null, 'Нужно ваше решение'),
        n.mon.step === 'replace' ? freeDone(n) + ' Бот готов купить новую ноду — выберите домен, тариф и сквады.' : freeDone(n) + ' Следующий шаг — платная смена IP.'),
      btn(n.mon.step === 'replace' ? 'Выбрать и купить' : 'Сменить IP', () => n.mon.step === 'replace' ? replaceNode(n, true) : confirmReip(n), 's primary')) : null,
    !n.disabled && ruState(n) === 'back' ? h('div', { class: 'notice info' }, h('span', { class: 'i' }, ic('refresh')), h('div', { class: 'grow' }, h('b', null, 'Снова открывается из России'), 'Жду ещё одну удачную проверку, обычно это до 5 минут. Потом отметка снимется сама.')) : null,
    !n.disabled && n.mon && n.mon.status === 'ok' && n.mon.direct_ok === false && n.mon.cdn_ok ? h('div', { class: 'notice info' }, h('span', { class: 'i' }, ic('globe')), h('div', { class: 'grow' }, h('b', null, 'Из России работает через Cloudflare'), 'Прямой вход закрыт, поэтому балансировщик ведёт клиентов через CDN. Нода работает. Новый IP вернёт прямой вход, он обычно быстрее.')) : null,
    n.rebooting ? h('div', { class: 'notice info' }, h('span', { class: 'i' }, ic('refresh')), h('div', { class: 'grow' }, h('b', null, 'Сервер перезагружается'), 'Обычно 1–2 минуты. Когда нода вернётся, бот напишет в Telegram.')) : null,
    running ? h('div', { class: 'notice info' }, h('span', { class: 'i' }, ic('refresh')), h('div', { class: 'grow' }, h('b', null, jobTitle(running)), 'Идёт сейчас'), btn('Подробнее', () => go('task/' + running.id), 's')) : null,
    h('div', { class: 'chips', style: 'margin-bottom:16px' },
      outdated(n) ? btn(`Обновить до ${n.target}`, () => updateNodes([n]), 's primary', 'up') : null,
      btn(outdated(n) ? 'Другая версия' : 'Версия ноды', () => updateNodes([n], true), 's ghost', outdated(n) ? null : 'up'),
      btn('Проверить из России', async e => { const b = e.currentTarget; b.classList.add('busy');
        try { await api('monitor/check', 'POST'); toast('Проверка из России запущена', 'Результат появится через 1–2 минуты'); } catch (x) { toast('Не получилось', x.message, 'bad'); }
        b.classList.remove('busy'); }, 's', 'shield'),
      btn('Перезагрузить', () => nodeRestart(n), 's', 'refresh', { disabled: n.busy || n.rebooting || null }),
      btn('Скопировать адрес', () => copy(n.domain || n.address, 'Адрес'), 's', 'copy')),
    signalOn() ? sgLoad(n, d) : null,
    luxAccessNote(n, d),
    nodeDiag(n, det),
    h('div', { class: 'kv', style: 'margin-bottom:16px' },
      kv('Состояние', n.busy_job ? h('button', { type: 'button', class: 'st sg-job-st ' + c.cls, onclick: () => go('task/' + n.busy_job) }, c.word, ic('chevR')) : h('span', { class: 'st ' + c.cls }, c.word)),
      kv('Адрес', h('span', { style: 'display:grid;gap:6px;min-width:0' }, h('span', { class: 'mono', style: 'overflow-wrap:anywhere' }, n.address),
        d && d.address_is_ip && d.domain ? h('span', null, btn('Писать в панели домен', () => addressDomain(n, d), 's ghost', null, { title: `В панели вместо IP будет ${d.domain}: сменится IP — клиенты не заметят` })) : null),
        copyBtn(n.address, 'Адрес')),
      d && d.ip ? kv('IP', h('span', { class: 'mono' }, d.ip), copyBtn(d.ip, 'IP')) : null,
      kv('Онлайн', n.online != null ? h('span', null, h('span', { class: 'num' }, n.online), ' ' + plural(n.online, 'пользователь', 'пользователя', 'пользователей')) : '—'),
      kv('Версия', h('span', null, verCell(n), d && d.xray ? h('span', { class: 'faint' }, ' · Xray ' + d.xray) : null)),
      d && d.inbound_port ? kv('Порт', h('span', { class: 'mono' }, d.inbound_port)) : null,
      d ? kv('Хосты', d.hosts.length ? h('details', { style: 'flex:1 1 100%;min-width:0' }, h('summary', { style: 'cursor:pointer' }, `${pl(d.hosts.length, 'хост', 'хоста', 'хостов')}` + (d.hosts.some(x => x.final_mask) ? ' · Final Mask' : '')),
        h('div', { style: 'display:grid;gap:4px;margin-top:6px' }, d.hosts.map(x => h('div', { style: 'min-width:0' }, h('div', null, x.remark), h('div', { class: 'mono faint', style: 'font-size:12.5px;overflow-wrap:anywhere' },
          `${x.address}:${x.port}` + (x.hidden ? ' · скрытый' : '') + (x.final_mask ? ' · Final Mask' : '')))))) : 'нет') : null,
      nodeNet(n, d),
      luxServerRow(n),
      r ? kv('Аренда', h('span', { style: 'display:grid;gap:8px' },
        h('span', { style: 'display:flex;align-items:center;gap:8px;flex-wrap:wrap' },
          h('span', { class: rentSoon(n) ? 'tag warn' : '' }, 'ещё ' + pl(Math.max(0, Math.round(r.days_left)), 'день', 'дня', 'дней')),
          h('span', { class: 'faint' }, r.src === 'lux' ? `${r.hoster || 'LuxHost'} · ${r.price_text}` : rubK(r.price_kop) + ' за 30 дней'), r.mine === false ? null : btn('Продлить', () => renew(n), 's ghost')),
        r.mine === false ? null : h('label', { style: 'display:flex;align-items:center;gap:10px;cursor:pointer' }, toggle(r.auto_renew, (v, el) => setAutoRenew(n, v, el), 'Автопродление'), h('span', { class: 'muted' }, 'Продлевать автоматически')))) : null),
    det.loading && !d ? h('div', { class: 'sheet', style: 'padding:16px;margin-bottom:16px' }, h('div', { class: 'sk', style: 'height:120px' })) : null,
    det.err ? h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('alert')), h('div', { class: 'grow' }, h('b', null, 'Подробности не загрузились'), det.err),
      btn('Повторить', () => { D.detail[n.id] = null; render(); }, 's')) : null,
    d && !signalOn() ? loadChart(d.load) : null,
    nodeChecks(n),
    nodeSpeed(n),
    h('div', { class: 'section-h' }, h('h2', null, 'Опасные действия')),
    h('div', { class: 'list' },
      d && d.bcloud && d.bcloud.server_id ? dangerRow('globe', 'Сменить IP', d.bcloud.price_kop != null ? `Новый адрес от Bobr Cloud за ${rubK(d.bcloud.price_kop)}, DNS и панель бот обновит сам` : 'Новый адрес от Bobr Cloud, DNS и панель бот обновит сам',
        btn('Сменить IP', () => changeIp(n, d), 's')) : dangerRow('globe', 'Сменить IP', 'Нода куплена не через бота — новый адрес указываете вы, остальное бот сделает сам', btn('Указать IP', () => manualIp(n, d), 's')),
      dangerRow('trash', 'Убрать из панели', 'Нода, её хосты и DNS-запись. Сервер в Bobr Cloud не удаляется', btn('Убрать', () => removeNode(n), 's danger'))),
  ];
}
function addressDomain(n, d) {
  confirmAct({ title: 'Писать в панели домен?', icon: ['globe', 'run'], ok: 'Писать домен',
    text: `В панели у ноды «${n.name}» вместо ${n.address} будет ${d.domain}. Тогда при смене IP достаточно поправить DNS — клиентам ничего обновлять не нужно.`,
    fn: async () => { const r = await api(`profiles/${n.pid}/nodes/${n.uuid}/address-domain`, 'POST', {}); toast(r.ok === false ? 'Не получилось' : 'Готово', r.message, r.ok === false ? 'bad' : 'ok'); D.detail[n.id] = null; refreshSoon(); } });
}
const dangerRow = (i, t, s, b) => h('div', { class: 'li' }, h('div', { class: 'ic-tile' }, ic(i)), h('div', { class: 'grow' }, h('div', { class: 't' }, t), h('div', { class: 's', style: 'white-space:normal' }, s)), b);
function loadChart(l) {
  const hist = ((l && l.hist) || []).filter(p => p.cpu != null || p.mem != null);
  if (hist.length < 3) return h('div', { class: 'chart', style: 'margin-bottom:16px' }, h('div', { class: 'chart-h' }, h('b', null, 'Нагрузка'),
    h('span', { class: 'faint', style: 'font-size:13px' }, l && l.cpu != null ? `сейчас: процессор ${l.cpu}%` + (l.mem != null ? `, память ${l.mem}%` : '') : 'данных пока нет — бот собирает их по ходу работы')));
  const w = 480, ht = 120, t0 = hist[0].t, t1 = hist[hist.length - 1].t || t0 + 1;
  const path = k => hist.filter(p => p[k] != null).map((p, i) => (i ? 'L' : 'M') + (((p.t - t0) / Math.max(1, t1 - t0)) * w).toFixed(1) + ' ' + (ht - (p[k] / 100) * ht).toFixed(1)).join('');
  return h('div', { class: 'chart', style: 'margin-bottom:16px' },
    h('div', { class: 'chart-h' }, h('b', null, 'Нагрузка'),
      h('span', { class: 'legend' }, h('span', null, h('i', { style: 'background:var(--air-blue)' }), 'процессор'), h('span', null, h('i', { style: 'background:var(--ink-3)' }), 'память')),
      h('span', { class: 'faint', style: 'margin-left:auto;font-size:12.5px' }, 'шкала 0–100 %')),
    h('div', { html: `<svg viewBox="0 0 ${w} ${ht}" preserveAspectRatio="none" aria-hidden="true"><g class="grid">${[0.5, 60, 119.5].map(y => `<line x1="0" x2="${w}" y1="${y}" y2="${y}" vector-effect="non-scaling-stroke"/>`).join('')}</g>
      <path d="${path('cpu')}" fill="none" stroke="var(--air-blue)" stroke-width="1.6" vector-effect="non-scaling-stroke"/>
      <path d="${path('mem')}" fill="none" stroke="var(--ink-3)" stroke-width="1.6" vector-effect="non-scaling-stroke"/></svg>` }),
    h('div', { class: 'axis-x' }, h('span', null, ago(t0 * 1000)), h('span', null, 'сейчас')));
}
function changeIp(n, d) {
  const price = d.bcloud.price_kop, bal = D.wallet && D.wallet.balance_kop;
  confirmAct({ title: `Сменить IP у ${n.name}?`, icon: ['globe', 'run'], ok: price != null ? `Сменить за ${rubK(price)}` : 'Сменить IP',
    text: h('div', null, 'Bobr Cloud выдаст серверу новый адрес, бот обновит DNS-запись и адрес в панели. Клиенты переподключатся за 1–2 минуты.',
      price != null ? h('div', { style: 'margin-top:10px' }, `Спишется ${rubK(price)}` + (bal != null ? `, на балансе ${rubK(bal)}.` : '.')) : null),
    fn: async () => { const r = await api(`profiles/${n.pid}/nodes/${n.uuid}/ip`, 'POST', { mode: 'bcloud' }); jobToast(`${n.name}: смена IP началась`, r.id); refreshSoon(); } });
}
/* перезагрузка: Xray — секунды, сервер — минута-две */
function nodeRestart(n) {
  let shut; const err = h('div', { class: 'err', role: 'alert' });
  const go_ = what => async e => { const b = e.currentTarget; b.classList.add('busy'); b.disabled = true; err.textContent = '';
    try { const r = await api(`profiles/${n.pid}/nodes/${n.uuid}/restart`, 'POST', { what }); if (what === 'server') n.rebooting = true; shut(); haptic('ok'); toast(n.name, r.message); render(); refreshSoon(); }
    catch (x) { err.textContent = x.message; b.classList.remove('busy'); b.disabled = false; haptic('bad'); } };
  const row = (i, t, s, what, off) => h('button', { type: 'button', class: 'li', disabled: off || null, onclick: go_(what) }, h('div', { class: 'ic-tile' }, ic(i)),
    h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't' }, t), h('div', { class: 's', style: 'white-space:normal' }, s)));
  modal({ title: `Перезагрузить ${n.name}?`, icon: ['refresh', 'warn'], body: h('div', { class: 'form' },
    n.online ? h('div', null, `Сейчас онлайн ${pl(n.online, 'человек', 'человека', 'человек')}: связь у них прервётся, приложения переподключатся сами.`) : null,
    h('div', { class: 'list' },
      row('refresh', 'Только Xray', n.disabled ? 'Нода выключена в панели' : 'Несколько секунд. Если нода на связи, а сайты не открываются', 'xray', n.disabled),
      row('server', 'Весь сервер', '1–2 минуты. Если сервер завис или кончилась память', 'server')), err),
    actions: [{ l: 'Отмена', ref: b => { shut = () => b.click(); } }] });
}
function removeNode(n) {
  confirmTyped({ title: `Убрать ${n.name} из панели?`, word: n.name, ok: 'Убрать',
    text: 'Бот удалит ноду из панели вместе с её хостами и DNS-записью. Клиенты потеряют эту ноду. Сервер в Bobr Cloud останется — удалить его можно в Bobr Cloud.',
    fn: async () => { const r = await api(`profiles/${n.pid}/nodes/${n.uuid}`, 'DELETE'); toast(r.message || `${n.name} убрана`); closeOverlay(); refreshSoon(); } });
}
function nodeHistory(n) {  // события мониторинга, задачи и действия людей по этой ноде — одной лентой, по дням
  // мост: вход и выход — одна связка, история общая
  const linked = [n, bridgeExit(n), ...(n.bridge_entries || []).map(u => N(n.pid + '~' + u))].filter(Boolean);
  const key = n.id, H = D.hist[key];
  if (!H || (!H.loading && Date.now() - H.at > 60000)) {
    D.hist[key] = { ...(H || {}), loading: true, at: Date.now() };
    const many = path => Promise.all(linked.map(m => api(path + encodeURIComponent(m.name)).then(r => r.items || []).catch(() => []))).then(rs => rs.flat());
    Promise.all([many('notify/feed?q='), isAdmin() ? many('audit?q=') : Promise.resolve([])])
      .then(([feed, aud]) => { D.hist[key] = { feed, aud, at: Date.now() }; render(true); });
  }
  const js = D.jobs.filter(j => j.profile_id === n.pid && linked.some(m => j.domain === m.domain || j.domain === m.address || j.loc_name === m.name));
  const esc_ = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const own = t => linked.some(m => new RegExp('(^|[^\\w.-])' + esc_(m.name) + '([^\\w-]|$)').test(t || ''));  // de5, но не de55
  const H2 = D.hist[key] || {};
  const seenEv = {}, ev = (H2.feed || []).filter(e => { if (!own(e.text)) return false; const k = e.type + '|' + e.text, prev = seenEv[k]; seenEv[k] = e.ts; return !(prev && Math.abs(prev - e.ts) < 300); }),  // одно событие дважды подряд (повтор опроса) — одной строкой
    au = (H2.aud || []).filter(a => own(a.label + ' ' + (a.detail || '')));
  const rows = [
    ...js.map(j => ({ ts: (j.status === 'done' || j.status === 'failed' ? j.updated_at : j.created_at), el: taskRow(j) })),
    ...ev.map(e => { const lines = String(e.text || '').split('\n'); const bad = /node\.(ru_down|down|offline)/.test(e.type) || e.crit, good = /ru_up|online|recover/.test(e.type);
      return { ts: e.ts, el: h('div', { class: 'li' }, h('span', { class: 'rm-dot ' + (bad ? 'bad' : good ? 'ok' : /degraded/.test(e.type) ? 'warn' : '') }),
        h('div', { class: 'grow' }, h('div', { class: 't', style: 'white-space:normal;font-weight:500' }, lines.slice(1).join(' ') || lines[0]), h('div', { class: 's' }, (e.title || '') + ' · ' + clock(e.ts * 1000)))) }; }),
    ...au.map(a => ({ ts: a.ts, el: h('div', { class: 'li' }, a.uid ? avatar({ uid: a.uid, who: a.who }, 28) : h('div', { class: 'ic-tile', style: 'width:28px;height:28px' }, ic('server')),
      h('div', { class: 'grow' }, h('div', { class: 't', style: 'white-space:normal;font-weight:500' }, a.label), h('div', { class: 's', style: 'white-space:normal' }, [a.who, a.detail, clock(a.ts * 1000)].filter(Boolean).join(' · ')))) })),
  ].sort((a, b) => b.ts - a.ts);
  if (!rows.length) return H2.loading ? sk(200) : empty('clock', 'Пока тихо', `По ${n.name} не было ни задач, ни событий мониторинга, ни изменений.`);
  const byDay = new Map();
  rows.forEach(r => { const d = new Date(r.ts * 1000).toLocaleDateString('ru-RU', { day: 'numeric', month: 'long' }); if (!byDay.has(d)) byDay.set(d, []); byDay.get(d).push(r.el); });
  const downs = ev.filter(e => /ru_down/.test(e.type)).length;
  return [downs ? h('p', { class: 'muted', style: 'margin:0 0 12px' }, `Блокировок из России в истории: ${downs}.` + (downs >= 3 ? ' Нода блокируется регулярно — возможно, стоит сменить локацию или конфигурацию.' : '')) : null,
    ...[...byDay].map(([d, els]) => [h('div', { class: 'section-h' }, h('h2', null, d)), h('div', { class: 'list', style: 'margin-bottom:16px' }, els)])];
}

/* ── Задача ── */
const TASK_POLL = {};
function drawerTask(id) {
  const st = D.job[id];
  if (!st || (!st.loading && Date.now() - st.at > 5000 && st.d && !['done', 'failed'].includes(st.d.status))) {
    D.job[id] = { ...(st || {}), loading: true, at: Date.now() };
    // сбой одного опроса не прячет задачу: на экране остаётся последнее состояние
    api('jobs/' + id).then(r => { D.job[id] = { d: r, at: Date.now() }; }).catch(e => { D.job[id] = st && st.d ? { d: st.d, at: Date.now() } : { err: e.message, at: Date.now() }; }).then(() => render(true));
  }
  const j = st && st.d;
  const head = h('div', { class: 'drawer-h' }, h('div', { style: 'min-width:0;flex:1' },
    h('h2', null, j ? jobTitle(j) : 'Задача'),
    j ? h('div', { class: 'muted', style: 'font-size:13px' }, h('span', { class: 'st ' + (JOB_ST[j.status] || ['run'])[0], style: 'margin-right:8px' }, (JOB_ST[j.status] || [0, 'идёт'])[1]), `${j.profile} · начата ${ago(j.created_at * 1000)}`) : null),
    h('button', { type: 'button', class: 'icon-btn x', onclick: closeOverlay, 'aria-label': 'Закрыть' }, ic('x')));
  if (!j) return h('aside', { class: 'drawer', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Задача' }, head,
    h('div', { class: 'drawer-body' }, st && st.err ? empty('alert', 'Не загрузилось', st.err, btn('Повторить', () => { D.job[id] = null; render(); }, 'primary')) : h('div', { class: 'sk', style: 'height:200px' })));
  if (!['done', 'failed'].includes(j.status) && !TASK_POLL[id]) TASK_POLL[id] = setTimeout(() => { delete TASK_POLL[id]; if (parse().name === 'task') render(true); }, 5000);  // один таймер, а не по одному на перерисовку
  const cur = j.stages.findIndex(s => s.code === j.stage);
  return h('aside', { class: 'drawer', role: 'dialog', 'aria-modal': 'true', 'aria-label': jobTitle(j) }, head,
    h('div', { class: 'drawer-body', 'data-keep': 'task' + id },
      j.status === 'failed' ? h('div', { class: 'notice', style: 'flex-wrap:wrap' }, h('span', { class: 'i' }, ic('alert')), h('div', { class: 'grow', style: 'min-width:0;flex:1 1 200px;white-space:normal;overflow-wrap:anywhere' }, h('b', null, 'Ошибка'), j.error),
        j.access ? null : j.ip_blocked
          ? h('div', { class: 'chips', style: 'margin:0;padding:0;flex-basis:100%' }, btn('Повторить', () => retryJob(j), 's primary', 'retry'),
              btn('Ставить всё равно', () => retryJob(j, false, true), 's ghost'), j.hoster_url ? btn('Кабинет хостера', () => openExternal(j.hoster_url), 's ghost', 'globe') : null)
          : j.retry_kind === 'wipe'
          ? h('div', { class: 'chips', style: 'margin:0;padding:0;flex-basis:100%' }, btn('Почистить сервер и повторить', () => retryJob(j, false, false, true), 's primary', 'refresh'), btn('Просто повторить', () => retryJob(j), 's ghost'),
              j.can_reinstall && (!j.lux || luxJobMine(j)) ? btn('Переустановить систему', () => retryJob(j, true), 's ghost') : null)
          : j.retry_kind === 'reinstall'
          ? h('div', { class: 'chips', style: 'margin:0;padding:0;flex-basis:100%' }, btn('Переустановить систему и повторить', () => retryJob(j, true), 's primary', 'refresh'), btn('Просто повторить', () => retryJob(j), 's ghost'))
          : h('div', { class: 'chips', style: 'margin:0;padding:0;flex-basis:100%' }, btn('Повторить', () => retryJob(j), 's primary', 'retry'), j.can_reinstall && (!j.lux || luxJobMine(j)) ? btn('Переустановить систему', () => retryJob(j, true), 's ghost') : null,
            j.hoster_url ? btn('Кабинет хостера', () => openExternal(j.hoster_url), 's ghost', 'globe') : null)) : null,
      j.status === 'failed' && j.access ? jobAccess(j) : null,
      j.status === 'failed' ? jobAi(j) : null,
      j.pre_note ? h('div', { class: 'notice', style: 'margin-bottom:16px' }, h('span', { class: 'i' }, ic('alert')), h('div', { style: 'min-width:0;overflow-wrap:anywhere' }, h('b', null, 'Работать будет не у всех'), j.pre_note)) : null,
      h('div', { class: 'list', style: 'margin-bottom:16px' }, j.stages.map((s, i) => {
        const x = j.status === 'done' || i < cur ? 'done' : i === cur ? (j.status === 'failed' ? 'fail' : 'now') : 'wait';
        return h('div', { class: 'li' }, h('span', { class: 'step-dot ' + x }, x === 'done' ? ic('check') : x === 'fail' ? ic('x') : i + 1),
          h('div', { class: 'grow' }, h('div', { class: 't', style: x === 'wait' ? 'color:var(--ink-3);font-weight:500' : '' }, s.label),
            x === 'now' && j.last ? h('div', { class: 's mono', style: 'white-space:normal' }, String(j.last).replace(/^#{2,}\s*/, '')) : null),
          x === 'now' ? h('span', { class: 'st run' }, 'сейчас') : null);
      })),
      j.can_stop ? h('div', { class: 'chips', style: 'margin-bottom:16px' }, btn('Остановить', () => stopJob(j), 's danger', 'x')) : null,
      j.log ? [h('div', { class: 'section-h' }, h('h2', null, 'Журнал'), btn('Скопировать', () => copy(j.log, 'Журнал'), 'ghost s more')),
        h('div', { class: 'log', tabindex: '0', 'data-keep': 'tasklog' + j.id, 'data-tail': '' }, j.log.slice(-8000).replace(/^#{2,}\s*/gm, ''))] : null,
      h('div', { class: 'chips', style: 'margin-top:16px' },
        j.status === 'done' || j.status === 'failed' ? btn('Скрыть из списка', async () => { try { await api(`jobs/${j.id}/hide`, 'POST'); D.jobs = D.jobs.filter(x => x.id !== j.id); closeOverlay(); } catch (x) { toast('Не получилось', x.message, 'bad'); } }, 'ghost') : null)));
}

/* ── Интерфейс и тема ── */
/* картинка на обзоре: времена года × день и ночь; «auto» — по календарю и часу на устройстве */
const SEASONS = { spring: 'Весна', summer: 'Лето', autumn: 'Осень', winter: 'Зима' }, DAYPART = { day: 'день', night: 'ночь' };
function heroNow(d = new Date()) {
  const m = d.getMonth(), hr = d.getHours();
  return `${m <= 1 || m === 11 ? 'winter' : m <= 4 ? 'spring' : m <= 7 ? 'summer' : 'autumn'}-${hr >= 7 && hr < 20 ? 'day' : 'night'}`;
}
function heroBanner() {
  const k0 = (D.st.theme && D.st.theme.hero) || 'auto', k = k0 === 'auto' ? heroNow() : k0;
  return k === 'none' ? null : h('div', { class: 'ov-hero', 'aria-hidden': 'true' }, h('img', { src: `/static/hero-${k}.webp`, alt: '', decoding: 'async', draggable: 'false' }));
}
const LOOK_KEYS = ['mode'];
function lookForAll() {  // администратор: оформление по умолчанию для всех пользователей бота
  const t = { ...(D.st.theme || {}), mode: themePref };
  confirmAct({ title: 'Применить для всех?', icon: ['contrast', 'run'], ok: 'Применить',
    text: 'Ваша тема станет у всех пользователей бота. Личный выбор у них сбросится на этот; потом каждый сможет поменять у себя. Своя картинка фона у других не появится.',
    fn: async () => {
      const r = await api('theme', 'POST', { scope: 'all', ...Object.fromEntries(LOOK_KEYS.filter(k => t[k] !== undefined && !(k === 'bg' && t.bg === 'image')).map(k => [k, t[k]])) });
      D.st.theme_global = r.global; toast('Оформление для всех обновлено', 'Пользователи увидят его при следующем открытии'); render();
    } });
}
function vMore() {
  const row = (i, t, s, fn) => h('button', { type: 'button', class: 'li', onclick: fn }, h('div', { class: 'ic-tile' }, ic(i)),
    h('div', { class: 'grow' }, h('div', { class: 't' }, t), h('div', { class: 's' }, s)), h('span', { class: 'chev' }, ic('chevR')));
  return [pageH('Ещё'), h('div', { class: 'list' },
    row('inbox', 'Решения', (D.dec || []).length ? `ждут ответа: ${D.dec.length}` : 'вопросы, на которые бот не отвечает сам', () => go('decisions')),
    isAdmin() ? row('zap', 'Помощник', 'нейросеть посмотрит ноды и скажет, в чём дело', () => go('agent')) : null,
    row('users', 'Клиенты', 'почему не работает, готовый ответ, кто пропал', () => go('clients')),
    row('activity', 'Задачи', 'установки, обновления, починка — ход и итог', () => go('activity')),
    row('chart', 'Статистика', 'блокировки, хостеры, разбор нейросетью, расходы', () => go('stats')),
    row('shield', 'Страж подписок', 'кто раздаёт или перепродаёт подписку — по всем группам', () => go('guard')),
    row('sliders', 'Настройки', 'уведомления, пользователи, сервер бота, тема', () => go('settings'))),
    signalOn() ? sgThemeCard() : null];
}

/* ── Колокольчик ── */
function openBell() {
  if ($('.popover')) return;
  const b = $('#bell').getBoundingClientRect();
  const listEl = h('div', { style: 'max-height:60vh;overflow:auto' }, h('div', { class: 'empty' }, 'Загружаю…'));
  const fill = items => listEl.replaceChildren(...(items.length ? items.slice(0, 20).map(x => {
    const lines = String(x.text || '').split('\n');
    return h('div', { class: 'li' + (x.unread ? ' unread' : '') }, h('div', { class: 'attn-ic ' + (x.crit ? 'bad' : 'run') }, ic(x.crit ? 'alert' : 'bell')),
      h('div', { class: 'grow' }, h('div', { class: 't', style: 'white-space:normal;font-weight:500' }, lines[0]),
        h('div', { class: 's', style: 'white-space:normal' }, (lines.slice(1).join(' ').slice(0, 140) || x.title) + ' · ' + ago(x.ts * 1000))));
  }) : [h('div', { class: 'empty' }, 'Уведомлений нет')]));
  api('notify/feed').then(r => { D.feed = r; fill(r.items || []); }).catch(e => listEl.replaceChildren(h('div', { class: 'empty' }, e.message)));
  const pop = h('div', { class: 'popover', role: 'dialog', 'aria-label': 'Уведомления', style: innerWidth < 720 ? 'left:12px;right:12px;top:calc(var(--sa-top) + 64px);width:auto' : `top:${b.bottom + 8}px;right:${innerWidth - b.right}px` },
    h('div', { style: 'display:flex;align-items:center;padding:14px 16px;border-bottom:1px solid var(--rule)' }, h('b', { style: 'flex:1' }, 'Уведомления'),
      btn('Прочитать все', async () => { try { await api('notify/read', 'POST'); D.st.notif_unread = 0; close(); render(); } catch (e) { toast('Не получилось', e.message, 'bad'); } }, 's ghost')),
    listEl);
  const off = e => { if (!pop.contains(e.target) && !e.target.closest('#bell')) close(); };
  const close = () => { pop.remove(); document.removeEventListener('mousedown', off); const i = layers.indexOf(close); if (i >= 0) layers.splice(i, 1); syncBack(); };
  document.body.append(pop); layers.push(close); syncBack();
  setTimeout(() => document.addEventListener('mousedown', off));
}

/* ── Поиск и команды ⌘K ── */
function openPalette(only) {   // only — выбор из короткого списка: { ph, cmds }
  if ($('.palette')) return;
  // синонимы: по ним раздел находится, даже если в названии этих слов нет
  const KW = { bot: 'обновить бота версия апдейт update автообновление', backup: 'бэкап копия восстановление пароль', connections: 'cloudflare токен gemini deepseek kimi qwen claude нейросеть ии ключ bobr cloud подключить',
    notifications: 'телеграм оповещения тихие часы', checkers: 'чекер россия мониторинг проверка', health: 'ssh безопасность нагрузка ресурсы vps', audit: 'лог журнал история кто',
    scripts: 'установщик github скрипт', transfer: 'перенести хосты панель', routing: 'xray json шаблон архив zip', upstreams: 'подписка продавец happ hwid хосты автообновление', migrate: 'перенос сервер переезд',
    users: 'приглашение доступ инвайт', tariff: 'цена подписка оплата', look: 'тема тёмная светлая классический' };
  const GTABS = [['nodes', 'Ноды', 'список нод'], ['upstreams', 'Хосты: подписки продавцов', 'подписка продавец happ hwid'], ['routing', 'Хосты: роутинг', 'xray json шаблон архив zip'],
    ['mihomo', 'Хосты: для mihomo', 'clash роутер openwrt подписка'], ['map', 'Пользователи на карте', 'карта города ip откуда подключаются'],
    ['watch', 'Хосты: проверка из России', 'что проверять чекеры белые списки балансировщик теги'], ['balancer', 'Хосты: балансировщик', 'балансир балансировщик тег скрытые хосты'], ['transfer', 'Хосты: перенос', 'перенести хосты панель'], ['protect', 'Защита', 'torrent blocker торренты вебхук сканеры ingress egress фильтр страж'],
    ['mon', 'Проверка и починка', 'мониторинг подписка чекеры починка замена'], ['auto', 'Автоматизация и аренда', 'автообновление нагрузка докупка продление сервер оплата'],
    ['settings', 'Настройки группы', 'панель токен домен сквады скрипт удалить лишнее уборка cloudflare дубли dns a-записи']];
  const tabGo = (pid, t) => () => { if (HOST_SET[t]) { UI.ghost = t; t = 'hosts'; } go(`group/${pid}/${t}`); };
  if (!only) groups().forEach(p => loadHosts(p.id));  // хосты — для поиска; пока печатают, успеют загрузиться
  const hostCmds = () => only ? [] : groups().flatMap(p => (((D.hw || {})[p.id] || {}).hosts || []).map(x => [p, x])).slice(0, 500).map(([p, x]) => ({ g: 'Хосты', l: x.remark || x.address,
    s: x.address + (x.port ? ':' + x.port : '') + ' · ' + p.name, i: 'radar', fn: () => { UI.ghost = 'watch'; go(`group/${p.id}/hosts/${x.uuid}`); }, q: [x.remark, x.address, p.name, ...(x.tags || [])].join(' ') }));
  const cmds = only ? only.cmds : [
    ...placeCmds(),
    ...NAV.filter(x => !x.admin || isAdmin()).map(x => ({ g: 'Разделы', q: x.id === 'agent' ? 'ии ai чат агент нейросеть спросить deepseek kimi claude' : '', l: x.l, i: x.i, fn: () => go(x.id) })),
    { g: 'Действия', l: 'Добавить ноды', i: 'plus', fn: () => openDeploy(), q: 'купить установить новая нода' },
    { g: 'Действия', l: 'Поставить ноду на свой сервер', i: 'server', fn: () => { openDeploy(); if (UI.wiz) { UI.wiz.src = 'ssh'; render(); } }, q: 'свой сервер ssh другой хостер' },
    { g: 'Действия', l: 'Новая группа', i: 'layers', fn: () => newGroup(), q: 'панель remnawave подключить' },
    ...(D.wallet && D.wallet.balance_kop != null ? [{ g: 'Действия', l: 'Пополнить баланс', i: 'wallet', fn: () => topUp(), q: 'деньги оплата bobr cloud кошелёк' }] : []),
    { g: 'Действия', l: 'Обновить устаревшие ноды', i: 'up', fn: () => updateNodes(allNodes().filter(outdated)) },
    { g: 'Действия', l: 'Проверить ноды из России', i: 'shield', fn: () => api('monitor/check', 'POST').then(() => toast('Проверка запущена', 'Результат — через 1–2 минуты')).catch(e => toast('Не получилось', e.message, 'bad')) },
    { g: 'Действия', l: 'У клиента не работает', i: 'users', k: 'clients', fn: () => go('clients'), q: 'клиенты у клиента не работает поддержка ответ пропали ушли подписчик' },
    { g: 'Действия', l: 'Разбор блокировок нейросетью', i: 'chart', fn: () => go('stats'), q: 'ии ai gemini почему банят статистика хостеры' },
    ...SETTINGS().map(x => ({ g: 'Настройки', l: x.l, s: x.s, i: x.i, k: 'settings/' + x.id, fn: () => go('settings/' + x.id), q: [x.l, x.s, KW[x.id] || ''].join(' ') })),
    ...groups().map(p => ({ g: 'Группы', l: p.name, s: (p.panel_url || '').replace(/^https?:\/\//, ''), i: 'layers', fn: () => go('group/' + p.id) })),
    ...groups().flatMap(p => GTABS.map(([t, l, kw]) => ({ g: 'Группы', l: `${p.name}: ${l}`, i: 'layers', fn: tabGo(p.id, t), q: [p.name, l, kw].join(' ') }))),
    ...allNodes().map(n => ({ g: 'Ноды', l: n.name, s: (n.domain || n.address) + ' · ' + n.group, flag: n.country, k: 'node/' + n.id, fn: () => go('node/' + n.id), q: [n.name, n.address, n.domain, n.country, n.group].join(' ') })),
    ...D.jobs.slice(0, 30).map(j => ({ g: 'Задачи', once: 1, l: jobTitle(j), s: j.domain || '', i: 'activity', fn: () => go('task/' + j.id), q: [jobTitle(j), j.domain, j.spec].join(' ') })),
  ];
  // что чаще открывают из поиска, то и первым: счёт у каждого свой, хранит его бот, давнее постепенно забывается
  const keyOfCmd = c => (c.k || c.g + '|' + c.l).slice(0, 160), used = c => c.once ? 0 : (D.st.search || {})[keyOfCmd(c)] || 0;
  const often = (list, min, n) => list.filter(c => used(c) >= min).sort((a, b) => used(b) - used(a)).slice(0, n);
  // поиск по словам в любом порядке; выше — где запрос в начале названия
  const score = (c, words, s) => {
    const l = findNorm(c.l), hay = findNorm(c.q || c.l + ' ' + (c.s || '')) + ' ' + l;
    if (!words.every(w => hay.includes(w))) return -1;
    return (l.startsWith(s) || l.startsWith(findStem(s)) ? 3 : 0) + (l.includes(s) ? 2 : 0) + (words.every(w => l.includes(w)) ? 1 : 0);
  };
  let q = '', idx = 0, shown = [];
  const list = h('div', { class: 'pal-list', role: 'listbox', id: 'pal-list' });
  const draw = () => {
    const s = findNorm(q).trim(), words = s.split(/\s+/).filter(Boolean).map(findStem);
    let top = [];
    if (only && !s) shown = cmds;
    else if (!s) {
      top = often([...cmds, ...hostCmds()], 0.5, 5);
      shown = [...top, ...cmds.filter(c => (c.g === 'Разделы' || c.g === 'Действия') && !top.includes(c))];
    } else {
      const hits = [...cmds, ...hostCmds()].map(c => [c, score(c, words, s)]).filter(([, v]) => v >= 0);
      const order = ['Действия', 'Настройки', 'Разделы', 'Внутри разделов', 'Ноды', 'Хосты', 'Группы', 'Задачи'];
      const best = Object.fromEntries(order.map(g => [g, Math.max(-1, ...hits.filter(([c]) => c.g === g).map(([, v]) => v))]));
      const groupsSorted = [...order].sort((a, b) => best[b] - best[a] || order.indexOf(a) - order.indexOf(b));
      // набрали название целиком — оно важнее привычек; один случайный выбор первым ещё не ставит
      top = hits.some(([c]) => findNorm(c.l) === s && used(c) < 1.5) ? [] : often(hits.map(([c]) => c), 1.5, 3);
      shown = top.concat(groupsSorted.flatMap(g => hits.filter(([c]) => c.g === g && !top.includes(c)).sort((a, b) => b[1] - a[1] || used(b[0]) - used(a[0])).map(([c]) => c).slice(0, ['Ноды', 'Хосты', 'Внутри разделов'].includes(g) ? 8 : 6)));
    }
    idx = Math.min(idx, Math.max(0, shown.length - 1));
    let g = '';
    list.replaceChildren(...(shown.length ? shown.flatMap((c, i) => { const cg = i < top.length ? 'Часто открываете' : c.g; return [cg !== g ? (g = cg, h('div', { class: 'pal-g' }, cg)) : null,
      h('button', { type: 'button', class: 'pal-i', role: 'option', id: 'pi' + i, 'aria-selected': String(i === idx), onmousemove: () => { if (idx !== i) { idx = i; draw(); } }, onclick: () => run(c) },
        c.flag ? h('span', { class: 'flag' }, flag(c.flag)) : ic(c.i || 'server'), c.l, c.s ? h('span', { class: 's' }, c.s) : null)]; }).filter(Boolean)
      : [h('div', { class: 'empty', style: 'padding:24px' }, 'Ничего не нашлось')]));
    const cur = list.querySelector('[aria-selected="true"]'); cur && cur.scrollIntoView({ block: 'nearest' });
    inp.setAttribute('aria-activedescendant', 'pi' + idx);
  };
  const run = c => { close(); c.fn();
    if (!c.once) api('search/pick', 'POST', { k: keyOfCmd(c) }).then(r => { D.st.search = r.search; }).catch(() => {}); };
  const inp = h('input', { placeholder: only ? only.ph : 'Нода, хост, настройка или действие…', 'aria-label': 'Поиск', role: 'combobox', 'aria-controls': 'pal-list', 'aria-expanded': 'true',
    oninput: e => { q = e.target.value; idx = 0; draw(); },
    onkeydown: e => {
      if (e.key === 'ArrowDown') { idx = (idx + 1) % shown.length; draw(); e.preventDefault(); }
      else if (e.key === 'ArrowUp') { idx = (idx - 1 + shown.length) % shown.length; draw(); e.preventDefault(); }
      else if (e.key === 'Enter' && shown[idx]) run(shown[idx]);
    } });
  const pal = h('div', { class: 'palette', role: 'dialog', 'aria-label': 'Поиск и команды' }, inp, list);
  const scrim = h('div', { class: 'scrim show', style: 'z-index:59', onclick: () => close() });
  const close = () => { pal.remove(); scrim.remove(); const i = layers.indexOf(close); if (i >= 0) layers.splice(i, 1); syncBack(); };
  document.body.append(scrim, pal); layers.push(close); syncBack(); draw(); inp.focus();
}

const VIEWS = { overview: vOverview, advice: vAdvice, nodes: vNodes, stats: vStats, guard: vGuard, clients: vClients, decisions: vDecisions, agent: vAgent, groups: vGroups, group: vGroup, activity: vActivity, settings: vSettings, script: vScript, report: vReport, emoji: vEmoji,
  look: () => { setTimeout(() => go('settings/look')); return skeleton(); }, more: () => (innerWidth >= 720 ? (setTimeout(() => go('settings')), skeleton()) : vMore()) };
// кнопка из сообщения бота открывает приложение сразу на нужном экране: /app?go=guard/1/ключ
{ const to = new URLSearchParams(location.search).get('go');
  if (to && /^((guard|node|task|group|clients|settings)(\/[^\s/?#]+){1,2}|decisions|overview)$/.test(to)) history.replaceState(null, '', location.pathname + '#/' + to); }
render();
loadAll();
if (D.cachedAt) { BobrIntro.hint(document.documentElement.classList.contains('sg-bad')); setTimeout(introDone, 1200); }      // данные с прошлого раза уже есть — медленный ответ не ждём
