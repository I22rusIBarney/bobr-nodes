'use strict';
/* Нагрузка ноды: в карточке — три строки и вывод, по нажатию — динамика за сутки и неделю и разбор:
   когда упирается, при каком числе людей, когда кончится диск. Считает бот (loadstat.py). */

const LDN = { cpu: ['CPU', 'Процессор'], mem: ['RAM', 'Память'], disk: ['SSD', 'Диск'] };
const ldTone = (k, v) => v == null ? 'none' : v >= LOAD_LIM[k] ? 'hot' : v >= LOAD_LIM[k] - 10 ? 'near' : 'ok';
const ldGb = b => { const g = b / 2 ** 30; return g.toFixed(g >= 9.95 ? 0 : 1).replace('.', ','); };
const ldLine = l => { const h_ = loadHot(l), near = ['mem', 'disk', 'cpu'].find(k => ldTone(k, l[k]) === 'near');
  return h_.length > 1 ? ['hot', h_.map(k => LDN[k][1]).join(' и ').replace(' и П', ' и п').replace(' и Д', ' и д') + ' на пределе']
    : h_.length ? ['hot', { mem: 'Память почти заполнена', disk: 'Диск почти заполнен', cpu: 'Процессор на пределе' }[h_[0]]]
      : near ? ['near', { mem: 'Памяти остаётся мало', disk: 'Места на диске остаётся мало', cpu: 'Процессор сильно занят' }[near]] : ['ok', 'Запас есть. Динамика и разбор']; };
const ldRow = (label, v, tone, right) => h('div', { class: 'sg-lr sg-t-' + tone }, h('span', null, label), h('div', { class: 'sg-lb', 'aria-hidden': 'true' }, h('i', { style: `width:${v || 0}%` })), h('b', null, right || (v == null ? '—' : v + '%')));

function sgLoad(n, d) {
  const l = { ...(n.load || {}), ...((d && d.load) || {}) };
  if (l.cpu == null && l.mem == null) return null;
  const [tone, text] = ldLine(l);
  return h('button', { type: 'button', class: 'sheet sg-load', onclick: () => { UI.nload = n.id; UI.ldk = loadHot(l)[0] || 'mem'; render(); const b = $('.drawer-body'); if (b) b.scrollTop = 0; } },
    h('div', { class: 'sg-load-rows' }, Object.keys(LDN).map(k => ldRow(LDN[k][0], l[k], ldTone(k, l[k])))),
    h('div', { class: 'sg-load-more sg-t-' + tone }, tone === 'ok' ? null : h('span', { style: 'display:flex;color:var(--ltx)' }, ic('alert')), h('span', null, text), h('span', { class: 'chev' }, ic('chevR'))));
}

/* линия по точкам [доля по x 0…1, значение]; разрыв, если замеров не было */
function ldPath(pts, w, ht, max, gap, area) {
  let out = '', from = null, last = null;
  const Y = v => (ht - Math.min(1, v / max) * ht).toFixed(1), X = x => (x * w).toFixed(1);
  const end = () => { if (area && from != null) out += `L${X(last)} ${ht}L${X(from)} ${ht}Z`; };
  pts.forEach(([x, v]) => { if (last == null || x - last > gap) { end(); from = x; out += `M${X(x)} ${Y(v)}`; } else out += `L${X(x)} ${Y(v)}`; last = x; });
  end(); return out;
}
function ldSpark(pts) {
  if (pts.length < 2) return h('div', { style: 'height:52px' });
  const t0 = pts[0].t, dt = Math.max(1, pts[pts.length - 1].t - t0), q = pts.map(p => [(p.t - t0) / dt, p.v]);
  return h('div', { html: `<svg viewBox="0 0 100 44" preserveAspectRatio="none" aria-hidden="true"><path d="${ldPath(q, 100, 42, 100, 9, true)}" fill="var(--lt)" opacity=".2"/><path d="${ldPath(q, 100, 42, 100, 9)}" fill="none" stroke="var(--lt)" stroke-width="2" vector-effect="non-scaling-stroke" stroke-linejoin="round"/></svg>` });
}
const LD = {};
function sgLoadPage(n) {
  const S = LD[n.id] || (LD[n.id] = { at: 0 });
  if (!S.loading && Date.now() - S.at > 60e3) {
    S.loading = true;
    api(`profiles/${n.pid}/nodes/${n.uuid}/load?tz=${-new Date().getTimezoneOffset()}`).then(r => { S.d = r; S.err = ''; }, e => { S.err = e.message; }).then(() => { S.loading = false; S.at = Date.now(); render(true); });
  }
  const back = h('button', { type: 'button', class: 'back', onclick: () => { UI.nload = null; render(); } }, ic('chevL'), 'Обзор'), d = S.d;
  if (!d) return [back, S.err ? empty('alert', 'Не загрузилось', S.err, btn('Повторить', () => { S.at = 0; render(); }, 'primary')) : h('div', { class: 'sk', style: 'height:420px' })];
  const l = { ...(n.load || {}), ...d.now }, k = LDN[UI.ldk] ? UI.ldk : 'mem', per = k === 'disk' ? 'week' : UI.ldp || 'day', tone = ldTone(k, l[k]);
  const sub = { cpu: l.cores ? pl(l.cores, 'ядро', 'ядра', 'ядер') : '', mem: l.mem_total ? `${ldGb(l.mem_total * l.mem / 100)} из ${ldGb(l.mem_total)} ГБ` : '', disk: l.disk_total ? `${ldGb(l.disk_total - l.disk_free)} из ${ldGb(l.disk_total)} ГБ` : '' };
  const series = (key, p) => d[p].filter(x => x[key] != null).map(x => ({ t: x.t, v: x[key], o: x.online }));
  return [back,
    h('div', { class: 'sg-tiles' }, Object.keys(LDN).map(x => h('button', { type: 'button', class: 'sg-tile sg-t-' + ldTone(x, l[x]), 'aria-pressed': String(x === k), 'aria-label': `${LDN[x][1]}: ${l[x] ?? 'нет данных'}%`, onclick: () => { UI.ldk = x; render(); } },
      h('span', null, LDN[x][0]), h('b', null, l[x] == null ? '—' : l[x] + '%'), h('small', null, sub[x]), ldSpark(series(x, x === 'disk' ? 'week' : 'day'))))),
    k === 'disk' ? null : h('div', { style: 'margin-bottom:12px' }, seg([{ v: 'day', l: 'Сутки' }, { v: 'week', l: 'Неделя' }], per, v => { UI.ldp = v; render(); }, 'Период')),
    ldChart(k, series(k, per), tone, per, l),
    h('div', { class: 'sheet sg-notes' }, (d.notes[k] || []).map(x => h('div', { class: 'sg-nt sg-t-' + ({ bad: 'hot', warn: 'near', ok: 'ok' }[x.tone] || 'none') }, h('i', { 'aria-hidden': 'true' }), h('div', null, h('b', null, x.t), h('span', null, x.s))))),
    k === 'mem' ? ldCause(n, d) : null,
    (d.levels[k] || []).length > 1 ? [h('h4', { style: 'margin:18px 0 10px' }, 'Сколько занято при разном онлайне'), h('div', { class: 'sheet sg-lv' },
      d.levels[k].map(x => ldRow(x === d.levels[k][d.levels[k].length - 1] ? `от ${x.from}` : `${x.from}–${x.to}`, x.avg, ldTone(k, x.avg))),
      h('div', { class: 'faint', style: 'font-size:13px' }, 'Среднее за часы с таким числом людей, до двух недель. Онлайн — по данным панели.'))] : null,
    h('div', { class: 'chips' }, btn('Перезагрузить', () => nodeRestart(n), 's', 'refresh', { disabled: n.busy || n.rebooting || null })),
    h('p', { class: 'faint', style: 'font-size:13px' }, [l.rx != null ? `Трафик ↓ ${dec(l.rx)} ↑ ${dec(l.tx)} Мбит/с` : '', l.at ? 'замер ' + ago(l.at * 1000) : '',
      l.disk == null && l.error ? 'диск не узнал, не вышло зайти по SSH: ' + l.error : l.disk == null ? 'диск бот видит, только когда может войти по SSH и включено «Следить за нагрузкой»' : l.disk_at && l.at - l.disk_at > 1800 ? 'диск — ' + ago(l.disk_at * 1000) : ''].filter(Boolean).join(' · '))];
}
/* из-за чего занята память: выводы, кто держит, что сделать, сравнение с другими нодами */
const ldNote = x => h('div', { class: 'sg-nt sg-t-' + ({ bad: 'hot', warn: 'near' }[x.tone] || x.tone || 'none') }, h('i', { 'aria-hidden': 'true' }), h('div', null, h('b', null, x.t), h('span', null, x.s)));
const ldUp = s => s == null ? '' : s < 3600 ? `${Math.max(1, Math.round(s / 60))} мин` : s < 172800 ? `${Math.round(s / 3600)} ч` : `${Math.round(s / 86400)} дн`;
const ldMb = b => b >= 2 ** 30 ? ldGb(b) + ' ГБ' : Math.round(b / 2 ** 20) + ' МБ';
function ldCause(n, d) {
  const c = d.cause || {}, fix = c.fix || [], R = ((d.others || {}).rows || []), on = d.mem_restart;
  const auto = async v => { try { await api(`profiles/${n.pid}/auto`, 'POST', { mem_restart: v, tz: -new Date().getTimezoneOffset() }); d.mem_restart = v; delete GD['a' + n.pid]; toast(v ? 'Включено для всей группы' : 'Выключено'); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); };
  return [(c.notes || []).length ? [h('h4', { style: 'margin:18px 0 10px' }, 'Из-за чего занята память'), h('div', { class: 'sheet sg-notes' }, c.notes.map(ldNote))] : null,
    (c.parts || []).length ? h('div', { class: 'sheet sg-lv sg-parts' }, h('b', null, 'Кто её держит'), c.parts.slice(0, 7).map(x => ldRow(x.name, x.pct, 'ok', ldMb(x.bytes))), d.now.parts_at ? h('div', { class: 'faint', style: 'font-size:13px' }, 'замер ' + ago(d.now.parts_at * 1000)) : null)
      : h('div', { class: 'hint', style: 'margin-bottom:12px' }, 'Кто именно держит память, бот покажет после ближайшего замера по SSH: он раз в 15 минут.'),
    fix.length || on ? [h('h4', { style: 'margin:18px 0 10px' }, 'Что сделать'),
      fix.includes('auto') || on ? h('div', { class: 'list', style: 'margin-bottom:12px' }, switchRow('Перезапускать Xray, когда кончается память', 'Если она держится выше 90%: с 3 до 6 утра, от 96% — сразу. Связь прервётся на несколько секунд. Действует на всю группу', on, auto)) : null,
      fix.includes('size') ? h('div', { class: 'sheet sg-notes' }, ldNote({ t: 'Больше памяти или ещё одна нода', s: 'Перезапуск здесь даст мало. Возьмите сервер от 2 ГБ или поставьте вторую ноду в этой стране: люди разделятся.', tone: 'none' })) : null] : null,
    R.length > 1 ? [h('h4', { style: 'margin:18px 0 10px' }, 'Память на человека у ваших нод'), h('div', { class: 'sheet sg-lv' }, d.others.note ? ldNote(d.others.note) : null,
      R.map(x => h('div', { class: 'sg-cmp' + (x.me ? ' me' : '') }, h('div', null, h('b', null, x.name), h('span', null, [x.proto.join(' + '), pl(x.online, 'человек', 'человека', 'человек'), x.up != null ? `Xray ${ldUp(x.up)}` : ''].filter(Boolean).join(' · '))), h('b', null, `${dec(x.per)} МБ`))),
      h('div', { class: 'faint', style: 'font-size:13px' }, (R.every(x => x.xray) ? 'Память Xray, делённая на онлайн.' : 'Память Xray, делённая на онлайн; где разбивки ещё нет — вся занятая память.') + ' Чем дольше работает Xray, тем больше он мог накопить.'))] : null];
}
/* крупный график с пределом и онлайн под ним на той же оси времени; ведёшь пальцем — значения в этот момент */
function ldChart(k, pts, tone, per, l) {
  if (pts.length < 3) return h('div', { class: 'sheet sg-big-ch' }, h('b', null, LDN[k][1]), h('div', { class: 'muted', style: 'margin-top:4px' }, l[k] == null ? 'Данных нет.' : 'График появится, когда бот накопит замеры.'));
  const t0 = pts[0].t, dt = Math.max(1, pts[pts.length - 1].t - t0), W = 320, H = 130, O = 44, step = per === 'day' ? 180 : 3600, gap = Math.max(step * 5, 3000) / dt;
  const q = pts.map(p => [(p.t - t0) / dt, p.v]), on = pts.filter(p => p.o != null), top = Math.max(1, ...on.map(p => p.o)), lim = H - LOAD_LIM[k] / 100 * H;
  const when = t => new Date(t * 1000).toLocaleString('ru-RU', per === 'day' ? { hour: '2-digit', minute: '2-digit' } : { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  const max = pts.reduce((a, p) => p.v > a.v ? p : a), info = h('span'), cur = h('div', { class: 'cur', hidden: true }), cur2 = h('div', { class: 'cur', hidden: true });
  const idle = () => { info.textContent = `больше всего ${Math.round(max.v)}% · ${when(max.t)}`; cur.hidden = cur2.hidden = true; }; idle();
  const move = e => { const b = box.getBoundingClientRect(), x = Math.max(0, Math.min(1, (e.clientX - b.left) / b.width)), t = t0 + x * dt, p = pts.reduce((a, c) => Math.abs(c.t - t) < Math.abs(a.t - t) ? c : a);
    info.textContent = `${when(p.t)} · ${Math.round(p.v)}%` + (p.o != null ? ` · ${pl(Math.round(p.o), 'человек', 'человека', 'человек')}` : ''); [cur, cur2].forEach(c => { c.hidden = false; c.style.left = (p.t - t0) / dt * 100 + '%'; }); };
  const box = h('div', { class: 'sg-plot' }, h('div', { html: `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" style="height:${H}px" aria-hidden="true">${[0, .5, 1].map(y => `<line x1="0" x2="${W}" y1="${y * H}" y2="${y * H}" stroke="var(--rule-2)" vector-effect="non-scaling-stroke"/>`).join('')}
    <path d="${ldPath(q, W, H, 100, gap, true)}" fill="var(--lt)" opacity=".18"/><line x1="0" x2="${W}" y1="${lim}" y2="${lim}" stroke="var(--ink-2)" stroke-dasharray="4 4" vector-effect="non-scaling-stroke"/>
    <path d="${ldPath(q, W, H, 100, gap)}" fill="none" stroke="var(--lt)" stroke-width="2" stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>` }), cur);
  return h('div', { class: 'sheet sg-big-ch sg-t-' + tone, onpointermove: move, onpointerdown: move, onpointerleave: idle }, h('div', { class: 'sg-ch-h' }, h('b', null, LDN[k][1]), info), box,
    h('div', { class: 'sg-ch-l' }, h('i', { 'aria-hidden': 'true' }), `предел ${LOAD_LIM[k]}%`),
    k !== 'disk' && on.length > 2 ? [h('div', { class: 'sg-ch-o' }, `Онлайн, до ${Math.round(top)}`), h('div', { class: 'sg-plot' }, h('div', { html: `<svg viewBox="0 0 ${W} ${O}" preserveAspectRatio="none" style="height:${O}px" aria-hidden="true">
      <path d="${ldPath(on.map(p => [(p.t - t0) / dt, p.o]), W, O, top, gap, true)}" fill="var(--ink-3)" opacity=".45"/></svg>` }), cur2)] : null,
    h('div', { class: 'sg-ch-x' }, h('span', null, when(t0)), h('span', null, 'сейчас')));
}
