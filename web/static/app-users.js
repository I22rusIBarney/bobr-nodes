'use strict';
/* Пользователи на карте: города, из которых подключаются люди, и история IP подписчика.
   Карта — свой файл (/static/world-map.json), сторонних серверов карт нет. */

const UM = {};                       // группа → {hours, d, at, sel, vb, q, found}
const UM_HOURS = [[1, 'За час'], [24, 'За сутки'], [168, 'За неделю']];
let UM_GEO = null;
const umGeo = () => UM_GEO || (UM_GEO = fetch('/static/world-map.json').then(r => (r.ok ? r.json() : null)).catch(() => null));
const umX = lon => lon + 180;
const umY = (lat, top) => top - Math.log(Math.tan(Math.PI / 4 + Math.max(-57, Math.min(83.5, lat)) * Math.PI / 360)) * 180 / Math.PI;
const umFlag = cc => (/^[A-Z]{2}$/.test(cc || '') ? String.fromCodePoint(...[...cc].map(c => 0x1F1E6 + c.charCodeAt(0) - 65)) + ' ' : '');
const umWho = n => pl(n, 'человек', 'человека', 'человек');

function umLoad(g, S, force) {
  if (!force && (S.loading || S.at && Date.now() - S.at < 60e3 && S.dh === S.hours)) return;
  const hours = S.hours; S.loading = true;
  api(`profiles/${g.id}/activity?hours=${hours}`).then(r => { S.d = r; S.err = ''; S.dh = hours; }).catch(e => { S.err = e.message; })
    .then(() => { S.loading = false; S.at = Date.now(); render(true);
      if (S.d && S.d.on && (S.d.busy || S.d.geo.state === 'loading' || S.d.geo.state === 'none' && !S.d.geo.error)) { clearTimeout(S.t); S.t = setTimeout(() => { if (UI.umOpen === g.id) umLoad(g, S, true); }, 5000); } });
}
const umPost = (g, S, body, msg) => async () => {
  S.d = await api(`profiles/${g.id}/activity?hours=${S.hours}`, 'POST', body); S.dh = S.hours; S.at = body.on || body.now ? 0 : Date.now(); S.sel = null; S.found = null; S.q = ''; if (msg) toast(msg); render(); };

/* точки рядом (ближе 26 пикселей) — одной: на мелком масштабе города не слипаются */
function umCluster(pts, k) {
  const out = [];
  for (const p of pts) {
    const near = out.find(c => Math.hypot(c.x - p.x, c.y - p.y) < 26 * k);
    if (near) { near.items.push(p); near.n += p.n; } else out.push({ x: p.x, y: p.y, n: p.n, items: [p] });
  }
  return out;
}
function umMap(g, S) {
  const box = h('div', { class: 'um-map', role: 'group', 'aria-label': 'Карта подключений' }, h('div', { class: 'sk', style: 'height:100%' }));
  umGeo().then(geo => {
    if (!geo) { box.replaceChildren(h('div', { class: 'muted', style: 'padding:12px' }, 'Карта не загрузилась — города ниже списком.')); return; }
    const pts = S.d.points.map(p => ({ ...p, x: umX(p.lon), y: umY(p.lat, geo.top) }));
    const W = () => box.clientWidth || 340, H = () => box.clientHeight || 260;
    const fit = () => {                                // показать все точки, но не ближе ~12° по ширине
      const xs = pts.map(p => p.x), ys = pts.map(p => p.y);
      let x1 = xs.length ? Math.min(...xs) : 10, x2 = xs.length ? Math.max(...xs) : 350, y1 = ys.length ? Math.min(...ys) : 20, y2 = ys.length ? Math.max(...ys) : geo.h - 20;
      const w = Math.min(360, Math.max((x2 - x1) * 1.25, (y2 - y1) * 1.35 * W() / H(), 12));
      return { x: (x1 + x2 - w) / 2, y: (y1 + y2 - w * H() / W()) / 2, w };
    };
    if (!S.vb || S.vbKey !== S.dh) { S.vb = fit(); S.vbKey = S.dh; }
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('preserveAspectRatio', 'xMidYMid slice');
    svg.innerHTML = `<g transform="scale(${1 / geo.k})"><path class="um-l" d="${geo.land}"/><path class="um-b" d="${geo.borders}"/></g><g class="um-pts"></g>`;
    const layer = svg.querySelector('.um-pts');
    let clusters = [];
    const draw = () => {
      const v = S.vb; v.w = Math.max(1.5, Math.min(360, v.w));
      const hh = v.w * H() / W();
      v.x = Math.max(-v.w / 2, Math.min(360 - v.w / 2, v.x)); v.y = Math.max(-hh / 2, Math.min(geo.h - hh / 2, v.y));
      svg.setAttribute('viewBox', `${v.x} ${v.y} ${v.w} ${hh}`);
      const k = v.w / W(); svg.style.setProperty('--k', k);
      clusters = umCluster(pts, k);
      layer.innerHTML = clusters.map((c, i) => { const r = (9 + Math.min(13, Math.sqrt(c.n) * 2)) * k, on = S.sel && c.items.some(p => S.sel.ids.includes(p.id));
        return `<g class="um-p${on ? ' on' : ''}" data-i="${i}" tabindex="0" role="button" aria-label="${esc(c.items.slice(0, 3).map(p => p.city || p.country).join(', '))}: ${c.n}"><circle cx="${c.x}" cy="${c.y}" r="${Math.max(r, 20 * k)}" fill="transparent"/><circle class="um-c" cx="${c.x}" cy="${c.y}" r="${r}"/><text x="${c.x}" y="${c.y}" font-size="${12 * k}" dy="${4.2 * k}">${c.n}</text></g>`; }).join('');
    };
    const pick = c => S.pick ? S.pick(c.items) : umPick(g, S, c.items.map(p => p.id), c.items);
    const zoom = (f, cx, cy) => { const v = S.vb, hh = v.w * H() / W(), px = cx == null ? .5 : cx / W(), py = cy == null ? .5 : cy / H(); const w = Math.max(1.5, Math.min(360, v.w * f));
      v.x += (v.w - w) * px; v.y += (hh - w * H() / W()) * py; v.w = w; draw(); };
    const at = e => { const b = box.getBoundingClientRect(); return [e.clientX - b.left, e.clientY - b.top]; };
    const ptr = new Map(); let moved = 0;
    svg.addEventListener('pointerdown', e => { if (!ptr.size) moved = 0; ptr.set(e.pointerId, at(e)); });
    svg.addEventListener('pointermove', e => {
      const was = ptr.get(e.pointerId); if (!was) return;
      const now = at(e), k = S.vb.w / W();
      if (ptr.size === 1) { moved += Math.abs(now[0] - was[0]) + Math.abs(now[1] - was[1]); if (moved > 6) { try { svg.setPointerCapture(e.pointerId); } catch (x) { /* палец уже убран */ } S.vb.x -= (now[0] - was[0]) * k; S.vb.y -= (now[1] - was[1]) * k; } }
      else { const o = [...ptr].find(([id]) => id !== e.pointerId)[1], d0 = Math.hypot(was[0] - o[0], was[1] - o[1]), d1 = Math.hypot(now[0] - o[0], now[1] - o[1]); moved = 99;
        if (d0 > 8 && d1 > 8) { ptr.set(e.pointerId, now); zoom(d0 / d1, (now[0] + o[0]) / 2, (now[1] + o[1]) / 2); return; } }
      ptr.set(e.pointerId, now); if (moved > 6) draw();
    });
    ['pointerup', 'pointercancel', 'pointerleave'].forEach(t => svg.addEventListener(t, e => ptr.delete(e.pointerId)));
    svg.addEventListener('wheel', e => { e.preventDefault(); zoom(e.deltaY > 0 ? 1.25 : .8, ...at(e)); }, { passive: false });
    svg.addEventListener('click', e => { const p = e.target.closest('[data-i]'); if (p && moved <= 6) pick(clusters[+p.dataset.i]); });
    svg.addEventListener('keydown', e => { const p = e.target.closest('[data-i]'); if (p && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); pick(clusters[+p.dataset.i]); } });
    const b = (t, label, fn) => h('button', { type: 'button', class: 'um-z', 'aria-label': label, title: label, onclick: fn }, t);
    box.replaceChildren(svg, h('div', { class: 'um-zs' }, b('+', 'Приблизить', () => zoom(.6)), b('−', 'Отдалить', () => zoom(1.67)), b('⤢', 'Показать всех', () => { S.vb = fit(); draw(); })));
    requestAnimationFrame(draw);
  });
  return box;
}
function umPick(g, S, ids, items) {
  S.sel = { ids, title: items.slice(0, 2).map(p => p.city || p.country).join(', ') + (items.length > 2 ? ` и ещё ${items.length - 2}` : ''), users: null };
  const sel = S.sel; render();
  api(`profiles/${g.id}/activity/place?hours=${S.hours}&` + ids.map(i => 'id=' + encodeURIComponent(i)).join('&')).then(r => { sel.users = r.users; }).catch(e => { sel.err = e.message; }).then(() => { if (S.sel === sel) render(true); });
}
const umUsers = (g, list) => h('div', { class: 'list' }, list.map(u => h('button', { type: 'button', class: 'li', onclick: () => umHistory(g.id, u.key, u.name) },
  h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't', style: 'overflow-wrap:anywhere' }, u.name),
    h('div', { class: 's' }, [u.city, `${u.ips} IP`, 'был ' + ago(u.last * 1000)].filter(Boolean).join(' · '))), h('span', { class: 'chev' }, ic('chevR')))));

/* история IP подписчика — окном: открывается с карты, из поиска и из карточки Стража */
async function umHistory(pid, key, name) {
  let d; try { d = await api(`profiles/${pid}/activity/users/${encodeURIComponent(key)}`); } catch (e) { toast(name || 'История IP', e.message, 'bad'); return; }
  const day = t => new Date(t * 1000).toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  modal({ title: d.name, icon: ['globe', 'run'], body: h('div', { class: 'form' },
    h('div', { class: 'muted' }, `Адресов: ${d.ips.length}` + (d.days ? ` за ${pl(d.days, 'день', 'дня', 'дней')}` : '') + '. Телефон меняет IP сам, поэтому много адресов — это обычно.'),
    h('div', { class: 'list', style: 'max-height:55vh;overflow:auto' }, d.ips.map(x => h('div', { class: 'li', style: 'align-items:flex-start' }, h('div', { class: 'grow', style: 'min-width:0' },
      h('div', { class: 't' }, umFlag(x.cc) + (x.city || x.country || 'место неизвестно')),
      h('div', { class: 's mono', style: 'overflow-wrap:anywhere;user-select:text' }, x.ip),
      h('div', { class: 's', style: 'white-space:normal' }, `${x.first === x.last ? day(x.last) : day(x.first) + ' — ' + day(x.last)}` + (x.nodes.length ? ` · ${x.nodes.join(', ')}` : ''))))))),
    actions: [{ l: 'Закрыть' }] });
}

function groupMap(g) {
  UI.umOpen = g.id;
  const S = UM[g.id] || (UM[g.id] = { hours: 1, q: '' }), d = S.d;
  umLoad(g, S);
  if (!d) return S.err ? empty('alert', 'Не загрузилось', S.err, btn('Повторить', () => { S.at = 0; umLoad(g, S, true); }, 'primary')) : h('div', { class: 'sk', style: 'height:320px' });
  const daysSel = (v, fn) => h('select', { class: 'sel', 'aria-label': 'Сколько хранить', style: 'max-width:160px', onchange: e => fn(+e.target.value) }, d.day_options.map(x => h('option', { value: x, selected: x === v }, pl(x, 'день', 'дня', 'дней'))));
  if (!d.on) {
    let days = d.days;
    return h('div', { class: 'sheet form', style: 'padding:16px;max-width:640px' }, h('h3', { style: 'margin:0' }, 'Откуда подключаются пользователи'),
      h('div', null, 'Бот раз в 10 минут спросит у панели, с каких IP подключены люди, и покажет их города на карте. По каждому подписчику будет история адресов.'),
      h('div', { class: 'hint', style: 'margin:0' }, 'IP клиентов — личные данные. Они хранятся только на сервере бота, стираются по сроку и не попадают в резервные копии. Раздел видят все, у кого есть доступ к этой группе.'),
      fld('Сколько хранить', daysSel(d.days, v => { days = v; })),
      h('div', null, btn('Включить', e => busyBtn(e, async () => { try { await umPost(g, S, { on: true, days })(); } catch (x) { toast('Не получилось', x.message, 'bad'); } }), 'primary', 'globe')));
  }
  const find = async () => { const q = S.q.trim(); if (q.length < 2) { S.found = null; render(); return; }
    try { const r = await api(`profiles/${g.id}/activity/search?q=${encodeURIComponent(q)}`); if (S.q.trim() === q) { S.found = r.users; render(true); } } catch (x) { toast('Не нашлось', x.message, 'bad'); } };
  const safe = fn => e => busyBtn(e, async () => { try { await fn(); } catch (x) { toast('Не получилось', x.message, 'bad'); } });
  const geoMsg = d.geo.state === 'loading' || d.geo.state === 'none' && !d.geo.error ? 'Скачиваю базу городов (около 60 МБ) — карта появится через пару минут.'
    : d.geo.state !== 'ok' ? `База городов не скачалась: ${d.geo.error}. Повторю через час.` : '';
  const top = d.points.slice(0, S.all ? 500 : 8);
  return h('div', { style: 'max-width:820px;min-width:0' },
    h('div', { style: 'margin-bottom:12px' }, seg(UM_HOURS.map(([v, l]) => ({ v, l })), S.hours, v => { S.hours = v; S.sel = null; S.all = false; umLoad(g, S, true); render(); }, 'Период')),
    geoMsg ? h('div', { class: 'notice info', style: 'margin-bottom:12px' }, h('span', { class: 'i' }, ic('info')), h('div', null, geoMsg)) : null,
    d.error ? h('div', { class: 'notice', style: 'margin-bottom:12px' }, h('span', { class: 'i' }, ic('alert')), h('div', { style: 'min-width:0;overflow-wrap:anywhere' }, h('b', null, 'Данные неполные'), d.error)) : null,
    h('div', { class: 'muted', style: 'margin-bottom:8px' }, `${umWho(d.people)}, ${pl(d.points.length, 'город', 'города', 'городов')}` + (d.unknown ? ` · место неизвестно: ${d.unknown}` : '') + (d.busy ? ' · опрашиваю ноды…' : d.at ? ` · обновлено ${ago(d.at * 1000)}` : '')),
    umMap(g, S),
    S.sel ? h('section', { style: 'margin:14px 0' }, h('div', { class: 'section-h' }, h('h2', null, S.sel.title), btn('', () => { S.sel = null; render(); }, 's ghost', 'x', { 'aria-label': 'Закрыть' })),
      S.sel.err ? h('p', { class: 'muted' }, S.sel.err) : !S.sel.users ? h('div', { class: 'sk', style: 'height:80px' }) : umUsers(g, S.sel.users)) : null,
    h('div', { style: 'margin:14px 0' }, h('input', { class: 'inp', type: 'search', 'data-k': 'umq', placeholder: 'Найти по имени или IP', 'aria-label': 'Найти по имени или IP', value: S.q, oninput: e => { S.q = e.target.value; clearTimeout(S.qt); S.qt = setTimeout(find, 350); } })),
    S.found ? (S.found.length ? umUsers(g, S.found) : h('p', { class: 'muted' }, 'Никого не нашлось за время хранения.')) : null,
    top.length && !S.found ? [h('div', { class: 'section-h' }, h('h2', null, 'Города')), h('div', { class: 'list' }, top.map(p => h('button', { type: 'button', class: 'li', onclick: () => umPick(g, S, [p.id], [p]) },
      h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't' }, umFlag(p.cc) + (p.city || 'город неизвестен')), h('div', { class: 's' }, p.country)), h('span', { class: 'num' }, p.n), h('span', { class: 'chev' }, ic('chevR'))))),
      d.points.length > top.length ? h('div', { style: 'margin-top:8px' }, btn(`Показать все ${d.points.length}`, () => { S.all = true; render(); }, 's')) : null] : null,
    h('div', { class: 'hint', style: 'margin:14px 0' }, 'Город приблизительный: мобильные операторы часто выпускают клиентов из другого города. Клиентов, которые идут через мосты и серверы продавцов, здесь может не быть: нода видит адрес моста, а не их. ',
      h('a', { href: 'https://db-ip.com', target: '_blank', rel: 'noopener' }, 'IP Geolocation by DB-IP')),
    h('details', { class: 'sheet', style: 'padding:14px 16px' }, h('summary', null, 'Хранение данных'), h('div', { class: 'form', style: 'margin-top:12px' },
      fld('Сколько хранить', daysSel(d.days, v => { umPost(g, S, { days: v }, 'Сохранено')().catch(x => toast('Не получилось', x.message, 'bad')); })),
      h('div', { class: 'chips' }, btn('Опросить сейчас', safe(umPost(g, S, { now: true })), 's', 'refresh'),
        btn('Стереть собранное', () => confirmAct({ title: 'Стереть историю IP?', text: 'Все адреса и подключения этой группы будут удалены без возможности вернуть. Новые начнут собираться сразу.', ok: 'Стереть', cls: 'danger solid', icon: ['trash', 'bad'], fn: umPost(g, S, { wipe: true }, 'Стёрто') }), 's danger'),
        btn('Выключить', () => confirmAct({ title: 'Выключить карту?', text: 'Бот перестанет собирать адреса и сотрёт всё собранное в этой группе.', ok: 'Выключить', cls: 'danger solid', icon: ['globe', 'bad'], fn: umPost(g, S, { on: false }, 'Выключено') }), 's danger')))));
}
