'use strict';
/* Онлайн группы: сейчас против обычного, сегодня с прогнозом, неделя, дни недели, карта часов, вклад нод, рекорды.
   Считает бот (online.py); время — по поясу группы. */
const GO = {};
const goK = v => Math.round(v).toLocaleString('ru-RU');
const goPct = (v, u) => { const p = Math.round((v / u - 1) * 100); return `${p > 0 ? '+' : p < 0 ? '−' : ''}${Math.abs(p)}%`; };
const goT = (t, tz) => new Date((t + tz * 60) * 1000);
const goH = (t, tz) => `${String(goT(t, tz).getUTCHours()).padStart(2, '0')}:00`;
const goDay = (t, d) => { const n = Math.floor((d.now + d.tz * 60) / 86400) - Math.floor((t + d.tz * 60) / 86400);
  return n === 0 ? 'сегодня' : n === 1 ? 'вчера' : n === -1 ? 'завтра' : goT(t, d.tz).toLocaleDateString('ru-RU', { day: 'numeric', month: 'short', timeZone: 'UTC' }); };
const goCard = (title, side, ...kids) => h('div', { class: 'sheet go-card sg-t-ok' }, h('div', { class: 'go-h' }, h('h3', null, title), side ? h('span', null, side) : null), ...kids);
function groupOnline(g) {
  const pid = g.id, S = GO[pid] || (GO[pid] = { at: 0 });
  if (!S.loading && Date.now() - S.at > 60e3) { S.loading = true;
    api(`profiles/${pid}/online`).then(r => { S.d = r; S.err = ''; }, e => { S.err = e.message; }).then(() => { S.loading = false; S.at = Date.now(); render(true); }); }
  const d = S.d;
  if (!d) return S.err ? empty('alert', 'Не загрузилось', S.err, btn('Повторить', () => { S.at = 0; render(); }, 'primary')) : h('div', { class: 'sk', style: 'height:420px' });
  const per = UI.goP || 'today';
  return h('div', { class: 'go' }, goHero(d),
    h('div', { class: 'go-seg', role: 'group', 'aria-label': 'Что показать' }, [['today', 'Сегодня'], ['week', 'Неделя'], ['dow', 'По дням недели']].map(([v, l]) =>
      h('button', { type: 'button', 'aria-pressed': String(per === v), onclick: () => { UI.goP = v; S.pick = null; haptic(); render(); } }, l))),
    per === 'dow' ? goDow(d) : goChart(d, per, S), goNotify(pid, d), goNext(d), goHeat(d, S), goNodes(pid, d, S), goRecords(d));
}
function goHero(d) {
  const note = d.src === 'q' ? 'Каждый человек посчитан один раз' : 'Сумма по нодам · возможны повторы' + (d.uniq && d.left ? ` · точный счёт через ${pl(d.left, 'день', 'дня', 'дней')}` : '');
  if (d.cur == null) return h('div', { class: 'go-hero' }, h('div', { class: 'go-lbl' }, 'Пока не с чем сравнить'), h('div', { class: 'go-note' }, 'Боту нужны хотя бы два прошлых дня с тем же часом. Дальше он сам начнёт следить.'));
  const p = Math.round((d.cur / d.usual - 1) * 100), diff = d.cur - d.usual, same = Math.abs(p) < 5;
  return h('div', { class: 'go-hero' }, h('div', { class: 'go-lbl' }, 'Сейчас'),
    h('div', { class: 'go-row' }, h('b', { class: 'go-big' }, goK(d.cur)),
      h('span', { class: 'go-pill' + (d.state ? ' bad' : '') }, same ? 'как обычно' : [h('span', { 'aria-hidden': 'true', html: `<svg viewBox="0 0 12 12" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="${p > 0 ? 'M2 10 10 2M4 2h6v6' : 'M2 2l8 8M10 4v6H4'}"/></svg>` }), `${p > 0 ? '+' : '−'}${Math.abs(p)}%`]),
      h('div', { class: 'go-us' }, h('b', null, `Обычно ${goK(d.usual)}`), same || !diff ? null : h('span', null, `На ${goK(Math.abs(diff))} ${diff > 0 ? 'больше' : 'меньше'}`))),
    h('div', { class: 'go-note' }, note));
}
/* ровные деления шкалы: 300, 500, 700… */
function goTicks(lo, hi) {
  const raw = Math.max(1, (hi - lo) / 4), p = 10 ** Math.floor(Math.log10(raw)), st = Math.max(1, [1, 2, 2.5, 5, 10].find(k => k * p >= raw) * p), a = Math.max(0, Math.floor(lo / st) * st), out = [];
  for (let v = a; v < hi + st; v += st) out.push(v);
  return out.length > 1 ? out : [a, a + st];
}
/* сплошная — как было, пунктир — как обычно, точки — прогноз; ведёшь пальцем — внизу числа этого часа */
function goChart(d, per, S) {
  const day = per === 'today', pts = d[per], real = pts.filter(p => p.v != null), us = pts.filter(p => p.u != null), fc = day ? pts.filter(p => p.f != null) : [], tz = d.tz;
  const title = day ? 'Динамика' : 'Последние 7 дней';
  if (real.length < (day ? 1 : 3)) return goCard(title, '', h('div', { class: 'muted' }, 'График появится через несколько часов.'));
  const all = pts.flatMap(p => [p.v, p.u, day ? p.f : null]).filter(v => v != null), tk = goTicks(Math.min(...all), Math.max(...all)), lo = tk[0], hi = tk[tk.length - 1];
  const W = 320, H = 170, t0 = pts[0].t, dt = pts[pts.length - 1].t - t0, X = p => (p.t - t0) / dt, Y = v => 1 - (v - lo) / (hi - lo), gap = 3600 * 2.5 / dt;
  const path = (a, k) => ldPath(a.map(p => [X(p), p[k] - lo]), W, H, hi - lo, gap), last = real[real.length - 1];
  const name = p => day ? `В ${goH(p.t, tz)}` : `${WD[(goT(p.t, tz).getUTCDay() + 6) % 7]} ${goT(p.t, tz).getUTCDate()}, ${goH(p.t, tz)}`;
  const cur = h('div', { class: 'cur' }), dot = h('i', { class: 'go-dot' }), dotU = h('i', { class: 'go-dot u' }), out = h('div', { class: 'go-read', 'aria-live': 'polite' });
  const show = p => { const v = p.v ?? (day ? p.f : null), guess = p.v == null && v != null;
    cur.style.left = X(p) * 100 + '%'; [[dot, v], [dotU, p.u]].forEach(([el, y]) => { el.hidden = y == null; if (y != null) { el.style.left = X(p) * 100 + '%'; el.style.top = Y(y) * 100 + '%'; } });
    out.replaceChildren(h('span', null, p.t === d.now ? 'Сейчас' : name(p)), h('b', null, v == null ? 'нет данных' : (guess ? '≈ ' : '') + goK(v)),
      h('span', null, [guess ? 'прогноз' : '', p.u != null ? `Обычно ${goK(p.u)}` : '', !guess && v != null && p.u ? goPct(v, p.u) : ''].filter(Boolean).join(' · '))); };
  const move = e => { const b = box.getBoundingClientRect(), x = Math.max(0, Math.min(1, (e.clientX - b.left) / b.width)), p = pts.reduce((a, c) => Math.abs(X(c) - x) < Math.abs(X(a) - x) ? c : a);
    if (S.pick !== p.t) { S.pick = p.t; show(p); } };
  const line = y => `<line x1="0" x2="${W}" y1="${y * H}" y2="${y * H}" stroke="var(--rule-2)" stroke-opacity=".6" vector-effect="non-scaling-stroke"/>`, ln = 'fill="none" vector-effect="non-scaling-stroke" stroke-linejoin="round" stroke-linecap="round"';
  const box = h('div', { class: 'sg-plot', onpointermove: move, onpointerdown: move, role: 'img', 'aria-label': `${title}: сейчас ${goK(last.v)}` }, h('div', { html: `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" style="height:${H}px" aria-hidden="true">${tk.map(v => line(Y(v))).join('')}
    <path d="${path(us, 'u')}" ${ln} stroke="var(--ink-2)" stroke-width="1.6" stroke-dasharray="4 5"/>${fc.length ? `<path d="${path([{ ...last, f: last.v }, ...fc], 'f')}" ${ln} stroke="var(--lt)" stroke-width="2.4" stroke-dasharray="0.1 6"/>` : ''}
    <path d="${path(real, 'v')}" ${ln} stroke="var(--lt)" stroke-width="2.6"/></svg>` }), cur, dotU, dot);
  const xs = day ? [0, 6, 12, 18, 23].map(i => [i / 23, String(i).padStart(2, '0')]) : pts.filter(p => goT(p.t, tz).getUTCHours() === 12).map(p => [X(p), WD[(goT(p.t, tz).getUTCDay() + 6) % 7]]);
  show(pts.find(p => p.t === S.pick) || last);
  return goCard(title, day ? `00:00 – ${goH(d.now, tz)}` : '',
    h('div', { class: 'go-leg' }, h('span', null, h('i'), day ? 'Сегодня' : 'Онлайн'), us.length > 2 ? h('span', null, h('i', { class: 'u' }), 'Обычно') : null, fc.length ? h('span', null, h('i', { class: 'f' }), 'Прогноз') : null),
    h('div', { class: 'go-plot' }, h('div', { class: 'go-y', style: `height:${H}px` }, tk.map(v => h('span', { style: `top:${Y(v) * 100}%` }, goK(v)))), h('div', null, box, h('div', { class: 'go-x' }, xs.map(([x, l]) => h('span', { style: `left:${x * 100}%` }, l))))), out);
}
function goDow(d) {
  if (!d.dow.length) return goCard('Активность', '', h('div', { class: 'muted' }, 'Появится, когда наберутся первые сутки.'));
  const m = Math.max(1, ...d.dow.map(x => x.avg));
  return goCard('Активность', 'до 4 последних недель', h('div', { class: 'go-dow', role: 'table' }, h('div', { class: 'hd', role: 'row' }, ['День', '', 'Среднее', 'Пик', 'Когда'].map(t => h('span', { role: 'columnheader' }, t))),
    d.dow.map(x => h('div', { class: x.avg === m ? 'top' : '', role: 'row' }, h('b', { role: 'cell' }, WD[x.d][0].toUpperCase() + WD[x.d][1]), h('i', { 'aria-hidden': 'true' }, h('u', { style: `width:${Math.round(100 * x.avg / m)}%` })),
      h('b', { role: 'cell' }, goK(x.avg)), h('span', { role: 'cell' }, goK(x.peak)), h('span', { role: 'cell' }, `${String(x.hour).padStart(2, '0')}:00`)))));
}
function goNotify(pid, d) {
  const text = d.sens ? `Падение от ${d.lim[0]}% · рост от ${d.lim[1]}% · 30 мин` : 'Выключены';
  const open = () => { const box = h('div');
    const save = v => api(`profiles/${pid}/auto`, 'POST', { online_dev: v, tz: tzNow() }).then(() => { d.sens = v; d.lim = [v, Math.round(v * 1.4)]; GO[pid].at = 0; delete GD['a' + pid]; toast('Сохранено'); draw(); render(); }, x => toast('Не получилось', x.message, 'bad'));
    const draw = () => box.replaceChildren(h('div', { class: 'form' }, fld('Писать, если онлайн отличается от обычного', seg([{ v: 25, l: 'от 25%' }, { v: 35, l: 'от 35%' }, { v: 50, l: 'от 50%' }, { v: 0, l: 'Не писать' }], d.sens, save, 'Отклонение'),
      d.sens ? 'И держится 30 минут. Бот напишет, на каких нодах изменилось сильнее всего, а потом — что всё вернулось. Для роста порог в 1,4 раза выше. Если онлайн и так сильно скачет, бот поднимает порог сам.' : 'Бот только копит историю.')));
    draw(); modal({ title: 'Уведомления', body: box, low: true, actions: [{ l: 'Готово', cls: 'primary' }] }); };
  return h('div', { class: 'list go-list' }, h('button', { type: 'button', class: 'li', onclick: open }, h('div', { class: 'grow' }, h('div', { class: 't' }, 'Уведомления'), h('div', { class: 's' }, text)), h('span', { class: 'chev' }, ic('chevR'))));
}
function goNext(d) {
  if (!d.next.length) return null;
  return goCard('Ближайшие часы', 'прогноз', h('div', { class: 'go-next' }, d.next.map(x => h('div', null, h('span', null, goH(x.t, d.tz)), h('b', null, goK(x.v))))),
    d.peak ? h('div', { class: 'go-note' }, `Больше всего ждём ${goDay(d.peak.t, d)} около ${goH(d.peak.t, d.tz)}: примерно ${goK(d.peak.v)}.`) : null);
}
/* 7 × 24: чем ярче, тем больше людей в среднем */
function goHeat(d, S) {
  const vals = d.heat.flat().filter(v => v != null);
  if (vals.length < 24) return null;
  const lo = Math.min(...vals), hi = Math.max(...vals), now = goT(d.now, d.tz), nd = (now.getUTCDay() + 6) % 7, nh = now.getUTCHours();
  const mix = v => `color-mix(in srgb, var(--lt) ${Math.round(8 + 92 * (v - lo) / Math.max(1, hi - lo))}%, var(--sheet-2))`, out = h('div', { class: 'go-read', 'aria-live': 'polite' }), cells = {};
  const show = (y, x) => { const v = d.heat[y][x]; Object.values(cells).forEach(c => c.classList.remove('on')); cells[y + '.' + x].classList.add('on');
    out.replaceChildren(h('span', null, `${WD[y][0].toUpperCase() + WD[y][1]}, ${String(x).padStart(2, '0')}:00`), h('b', null, v == null ? 'нет данных' : goK(v)), h('span', null, v == null ? '' : v === hi ? 'самый людный час' : v === lo ? 'самый тихий час' : 'в среднем')); };
  const grid = h('div', { class: 'go-heat', onpointerdown: e => pick(e), onpointermove: e => pick(e), role: 'img', 'aria-label': `От ${goK(lo)} до ${goK(hi)} человек` }, d.heat.map((r, y) => h('div', null, r.map((v, x) => (cells[y + '.' + x] = h('i', { style: v == null ? null : `background:${mix(v)}`, class: v == null ? 'no' : '' }))))));
  const pick = e => { const b = grid.getBoundingClientRect(), x = Math.floor((e.clientX - b.left) / b.width * 24), y = Math.floor((e.clientY - b.top) / b.height * 7); if (x >= 0 && x < 24 && y >= 0 && y < 7) { S.cell = [y, x]; show(y, x); } };
  show(...(S.cell || [nd, nh]));
  return goCard('Активность по часам', 'в среднем за 4 недели', h('div', { class: 'go-hm' }, h('div', { class: 'go-hd' }, WD.map(w => h('span', null, w[0].toUpperCase() + w[1]))), h('div', null, grid, h('div', { class: 'go-x' }, [0, 6, 12, 18, 23].map(i => h('span', { style: `left:${(i + .5) / 24 * 100}%` }, String(i).padStart(2, '0')))))),
    h('div', { class: 'go-scale', 'aria-hidden': 'true' }, goK(lo), h('i'), goK(hi)), out);
}
function goNodes(pid, d, S) {
  const rs = d.nodes.filter(x => Math.abs(x.diff) >= 3 || x.off);
  if (!rs.length) return null;
  const m = Math.max(1, ...rs.map(x => Math.abs(x.diff))), up = rs.filter(x => x.diff > 0).length, down = rs.filter(x => x.diff < 0).length;
  return goCard('Вклад нод', [up ? `выросли ${up}` : '', down ? `просели ${down}` : ''].filter(Boolean).join(' · '), h('div', { class: 'go-nodes' }, (S.all ? rs : rs.slice(0, 5)).map(x =>
    h('button', { type: 'button', onclick: () => { const n = allNodes().find(n => n.pid === pid && n.uuid === x.uuid); n && go('node/' + n.id); } }, h('span', { class: 'nm' }, flag(x.country) ? flag(x.country) + ' ' : '', x.name),
      h('b', { class: x.diff < 0 || x.off ? 'dn' : '' }, x.diff ? `${x.diff > 0 ? '+' : '−'}${goK(Math.abs(x.diff))}` : '0'),
      h('i', { 'aria-hidden': 'true' }, h('u', { class: x.diff < 0 ? 'dn' : '', style: `width:${Math.max(2, Math.round(100 * Math.abs(x.diff) / m))}%` })), h('small', null, x.off ? 'нет связи' : x.usual == null ? 'новая, сравнить не с чем' : `${goK(x.cur)}, обычно ${goK(x.usual)}`)))),
    rs.length > 5 ? h('div', { style: 'margin-top:12px' }, btn(S.all ? 'Свернуть' : `Показать все (${rs.length})`, () => { S.all = !S.all; render(); }, 's')) : null);
}
function goRecords(d) {
  const r = d.rec; if (!r.ever) return null;
  const t = (l, x) => h('div', null, h('span', null, l), h('b', null, x ? goK(x.v) : '—'), h('small', null, x ? `${goDay(x.t, d)}, ${goH(x.t, d.tz)}` : ''));
  return goCard('Рекорды', r.since ? `бот считает с ${goT(r.since, d.tz).toLocaleDateString('ru-RU', { day: 'numeric', month: 'long', timeZone: 'UTC' })}` : '', h('div', { class: 'go-rec' }, t('Сегодня', r.day), t('За 7 дней', r.week), t('За всё время', r.ever)));
}
