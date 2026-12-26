'use strict';
/* Пользователи на карте: города, из которых подключаются люди, и история IP подписчика.
   Карта — MapLibre с улицами OpenFreeMap: серверу карт видны адрес браузера и участок карты, адреса клиентов туда не уходят.
   Не открылась (нет WebGL, сервер карт недоступен) — своя простая карта из /static/world-map.json. */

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
/* ── подробная карта ── */
const GLM = { v: '6.11.2', tiles: 'https://tiles.openfreemap.org/styles/', live: new Set(), styles: {}, bad: 0 };
const umDark = () => document.documentElement.dataset.theme === 'dark';
const umCss = n => getComputedStyle(document.querySelector('.main') || document.body).getPropertyValue(n).trim();
function umSoon(p, ms) { return Promise.race([p, new Promise((_, no) => setTimeout(() => no(new Error('долго')), ms))]); }
function umLib() {
  return GLM.lib || (GLM.lib = (async () => {
    const c = document.createElement('canvas'); if (!c.getContext('webgl2')) throw new Error('нет WebGL');
    document.head.append(h('link', { rel: 'stylesheet', href: '/static/maplibre-gl.css' }));
    const lib = await import('/static/maplibre-gl.mjs'); lib.setWorkerUrl('/static/maplibre-gl-worker.mjs'); return lib;
  })().catch(e => { GLM.lib = null; throw e; }));
}
/* стиль карты под тему приложения: русские подписи, и чтобы их было видно */
async function umStyle(dark) {
  const name = dark ? 'dark' : 'positron';
  const st = structuredClone(await (GLM.styles[name] || (GLM.styles[name] = fetch(GLM.tiles + name).then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); }).catch(e => { delete GLM.styles[name]; throw e; }))));
  const ink = dark ? '#D5DACB' : '#24281F', soft = dark ? '#A9B09D' : '#4A5042';
  for (const l of st.layers) {
    if (dark && l.id === 'background') l.paint = { ...l.paint, 'background-color': '#1A1D16' };
    if (dark && l.id === 'water') l.paint = { ...l.paint, 'fill-color': '#0B0D0E' };
    if (dark && /^boundary_country/.test(l.id)) l.paint = { ...l.paint, 'line-color': '#5C6453' };
    if (dark && /^boundary_state/.test(l.id)) l.paint = { ...l.paint, 'line-color': '#3A4034' };
    if (dark && /^highway_(minor|major_inner|motorway_inner|major_subtle|motorway_subtle)$/.test(l.id)) l.paint = { ...l.paint, 'line-color': '#3B4135' };
    if (dark && l.id === 'building') l.paint = { ...l.paint, 'fill-color': '#22261D', 'fill-outline-color': '#2F342A' };
    if (l.type !== 'symbol' || !l.layout || !/name/.test(JSON.stringify(l.layout['text-field'] || ''))) continue;
    if (/state/.test(l.id)) { l.layout = { ...l.layout, visibility: 'none' }; continue; }       // области вытесняют названия городов
    const big = /country|city|capital/.test(l.id);
    if (/city|capital/.test(l.id)) l.minzoom = Math.max(l.minzoom || 0, 6);       // издалека в плитках почти нет городов — там подписи из своего списка
    l.layout = { ...l.layout, 'text-field': ['coalesce', ['get', 'name:ru'], ['get', 'name']], 'text-transform': 'none' };
    if (/^(place|label)_/.test(l.id)) l.paint = { ...l.paint, 'text-color': big ? ink : soft, 'text-halo-color': dark ? 'rgba(13,15,10,.9)' : 'rgba(255,255,255,.9)', 'text-halo-width': 1.3 };
    else if (dark && /^highway_name/.test(l.id)) l.paint = { ...l.paint, 'text-color': '#8F9684', 'text-halo-color': 'rgba(13,15,10,.9)' };
  }
  return st;
}
const umFeatures = S => ({ type: 'FeatureCollection', features: S.d.points.map((p, i) => ({ type: 'Feature', geometry: { type: 'Point', coordinates: [p.lon, p.lat] }, properties: { i, n: p.n, on: S.sel && S.sel.ids.includes(p.id) ? 1 : 0 } })) });
function umSweep() {      // ушли с экрана с картой — освобождаем видеопамять
  for (const x of GLM.live) { if (x.box.isConnected) { x.miss = 0; continue; } if (++x.miss > 1) { x.map.remove(); GLM.live.delete(x); if (x.S.gl === x) { x.S.gl = null; x.S.box = null; } } }
  if (GLM.live.size) setTimeout(umSweep, 4000); else GLM.sweep = false;
}
function umBounds(map, S, ms) {
  const P = S.d.points; if (!P.length) { map.easeTo({ center: [50, 50], zoom: 2, duration: ms }); return; }
  const lo = P.map(p => p.lon), la = P.map(p => p.lat);
  map.fitBounds([[Math.min(...lo), Math.min(...la)], [Math.max(...lo), Math.max(...la)]], { padding: { top: 44, bottom: 44, left: 40, right: 64 }, maxZoom: 6, duration: ms });
}
async function umDraw(S, box, dark) {
  const [lib, style] = await umSoon(Promise.all([umLib(), umStyle(dark)]), 9000);
  const stage = h('div', { class: 'um-gl' });
  box.replaceChildren(stage);
  const map = new lib.Map({ container: stage, style, center: [50, 50], zoom: 2, maxZoom: 16, attributionControl: { compact: true }, dragRotate: false, pitchWithRotate: false, renderWorldCopies: false,
    locale: { 'AttributionControl.ToggleAttribution': 'Чьи карты' } });
  map.touchZoomRotate.disableRotation();
  const x = S.gl = { map, box, S, dark, miss: 0 }; GLM.live.add(x); if (!GLM.sweep) { GLM.sweep = true; setTimeout(umSweep, 4000); }
  umBounds(map, S, 0); x.key = S.dh;
  map.on('load', () => {
    const btn = umCss('--btn') || '#B8F04A', on = umCss('--sg-on') || '#fff', ring = dark ? '#F2F5EC' : '#0D0F0A';
    const by = stage.querySelector('.maplibregl-ctrl-attrib'); if (by) { by.classList.remove('maplibregl-compact-show'); by.removeAttribute('open'); }      // авторы карты — под значком, чтобы не закрывать низ
    umGeo().then(geo => {
      if (!geo || !geo.labels || !GLM.live.has(x)) return;
      const lat = y => Math.atan(Math.exp((geo.top - y) * Math.PI / 180)) * 360 / Math.PI - 90;
      map.addSource('towns', { type: 'geojson', data: { type: 'FeatureCollection', features: geo.labels.filter(l => !l[4]).map((l, i) => ({ type: 'Feature', geometry: { type: 'Point', coordinates: [l[1] - 180, lat(l[2])] }, properties: { t: l[0], i, z: Math.log2(239 / l[3]) } })) } });
      map.addLayer({ id: 'towns', type: 'symbol', source: 'towns', maxzoom: 6, filter: ['<=', ['get', 'z'], ['zoom']], layout: { 'text-field': ['get', 't'], 'text-font': ['Noto Sans Regular'], 'text-size': 12, 'symbol-sort-key': ['get', 'i'], 'text-variable-anchor': ['top', 'bottom', 'left', 'right'], 'text-radial-offset': 1.3, 'text-padding': 4 },
        paint: { 'text-color': dark ? '#D5DACB' : '#24281F', 'text-halo-color': dark ? 'rgba(13,15,10,.9)' : 'rgba(255,255,255,.9)', 'text-halo-width': 1.3 } }, 'people');
    });
    map.addSource('people', { type: 'geojson', data: umFeatures(S), cluster: true, clusterRadius: 30, clusterMaxZoom: 12, clusterProperties: { n: ['+', ['get', 'n']], on: ['max', ['get', 'on']] } });
    map.addLayer({ id: 'people', type: 'circle', source: 'people', paint: { 'circle-radius': ['min', 24, ['+', 11, ['*', 2, ['sqrt', ['get', 'n']]]]], 'circle-color': btn, 'circle-opacity': .94,
      'circle-stroke-color': ['case', ['==', ['get', 'on'], 1], ring, 'rgba(0,0,0,.45)'], 'circle-stroke-width': ['case', ['==', ['get', 'on'], 1], 3, 1] } });
    map.addLayer({ id: 'people-n', type: 'symbol', source: 'people', layout: { 'text-field': ['to-string', ['get', 'n']], 'text-font': ['Noto Sans Bold'], 'text-size': 13, 'text-allow-overlap': true, 'text-padding': 14 }, paint: { 'text-color': on } });
    x.ready = true;
  });
  map.on('click', async e => {
    if (!x.ready) return;
    const p = e.point, hit = map.queryRenderedFeatures([[p.x - 10, p.y - 10], [p.x + 10, p.y + 10]], { layers: ['people'] })[0]; if (!hit) return;
    const q = hit.properties, all = q.cluster ? await map.getSource('people').getClusterLeaves(q.cluster_id, 500, 0) : [hit];
    const items = all.map(f => S.d.points[f.properties.i]).filter(Boolean);
    map.easeTo({ center: hit.geometry.coordinates, duration: 350 });
    if (items.length) S.pick ? S.pick(items) : umPick(S.g, S, items.map(i => i.id), items);
  });
  map.on('mouseenter', 'people', () => { map.getCanvas().style.cursor = 'pointer'; }); map.on('mouseleave', 'people', () => { map.getCanvas().style.cursor = ''; });
  const b = (t, label, fn) => h('button', { type: 'button', class: 'um-z', 'aria-label': label, title: label, onclick: fn }, t);
  box.append(h('div', { class: 'um-zs' }, b('+', 'Приблизить', () => map.zoomIn()), b('−', 'Отдалить', () => map.zoomOut()), b('⤢', 'Показать всех', () => umBounds(map, S, 500))));
  return x;
}
function umMap(g, S) {
  S.g = g;
  const dark = umDark(), x = S.gl;
  if (S.box && S.boxDark === dark && !(x && !GLM.live.has(x))) {       // карта уже есть: переносим её в новую разметку как есть, без перезагрузки
    if (x && x.ready) { x.map.getSource('people').setData(umFeatures(S)); if (x.key !== S.dh) { x.key = S.dh; umBounds(x.map, S, 400); } requestAnimationFrame(() => x.map.resize()); }
    return S.box;
  }
  if (Date.now() - GLM.bad < 10 * 60e3) return umSimple(g, S);
  if (x) { x.map.remove(); GLM.live.delete(x); S.gl = null; }
  const box = S.box = h('div', { class: 'um-map', role: 'group', 'aria-label': 'Карта подключений' }, h('div', { class: 'sk', style: 'height:100%' })); S.boxDark = dark;
  umDraw(S, box, dark).catch(() => { GLM.bad = Date.now(); S.box = null; S.gl = null; if (box.isConnected) box.replaceWith(umSimple(g, S)); });
  return box;
}
/* запасная карта: свой файл, без сторонних серверов */
function umSimple(g, S) {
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
    svg.innerHTML = `<g transform="scale(${1 / geo.k})"><path class="um-l" d="${geo.land}"/><path class="um-b" d="${geo.borders}"/></g><g class="um-names"></g><g class="um-pts"></g>`;
    const layer = svg.querySelector('.um-pts'), names = svg.querySelector('.um-names');
    let clusters = [];
    const draw = () => {
      const v = S.vb; v.w = Math.max(1.5, Math.min(360, v.w));
      const hh = v.w * H() / W();
      v.x = Math.max(-v.w / 2, Math.min(360 - v.w / 2, v.x)); v.y = Math.max(-hh / 2, Math.min(geo.h - hh / 2, v.y));
      svg.setAttribute('viewBox', `${v.x} ${v.y} ${v.w} ${hh}`);
      const k = v.w / W(); svg.style.setProperty('--k', k);
      clusters = umCluster(pts, k);
      const busy = clusters.map(c => [c.x - 22 * k, c.y - 20 * k, c.x + 22 * k, c.y + 20 * k]), put = [];      // подписи не налезают на кружки и друг на друга
      for (const [t, x, y, seen, land] of geo.labels || []) {
        if (v.w > seen || put.length > 40) continue;
        const fs = (land ? 12.5 : 11) * k, a = [x - t.length * fs * .31, y - fs, x + t.length * fs * .31, y + fs * .5];
        if (a[0] < v.x || a[2] > v.x + v.w || a[1] < v.y || a[3] > v.y + hh || busy.some(b => a[0] < b[2] && a[2] > b[0] && a[1] < b[3] && a[3] > b[1])) continue;
        busy.push(a); put.push(`<text class="${land ? 'um-land' : ''}" x="${x}" y="${y}" font-size="${fs}">${esc(t)}</text>`);
      }
      names.innerHTML = put.join('');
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
