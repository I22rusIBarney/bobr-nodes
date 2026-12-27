'use strict';
/* Онлайн группы: сейчас против обычного для этого дня и часа, сутки и неделя, средний по дням недели, с какого отклонения писать.
   Считает бот (online.py). */
const GO = {};
const goK = v => Math.round(v).toLocaleString('ru-RU');
function groupOnline(g) {
  const pid = g.id, S = GO[pid] || (GO[pid] = { at: 0 });
  if (!S.loading && Date.now() - S.at > 60e3) { S.loading = true;
    api(`profiles/${pid}/online`).then(r => { S.d = r; S.err = ''; }, e => { S.err = e.message; }).then(() => { S.loading = false; S.at = Date.now(); render(true); }); }
  const d = S.d;
  if (!d) return S.err ? empty('alert', 'Не загрузилось', S.err, btn('Повторить', () => { S.at = 0; render(); }, 'primary')) : h('div', { class: 'sk', style: 'height:420px' });
  const dev = d.cur != null && d.usual ? Math.round((d.cur / d.usual - 1) * 100) : null, tone = d.state ? 'sg-t-hot' : 'sg-t-ok', per = UI.goP || 'day';
  const save = v => api(`profiles/${pid}/auto`, 'POST', { online_dev: v, tz: -new Date().getTimezoneOffset() }).then(() => { d.sens = v; delete GD['a' + pid]; toast('Сохранено'); render(); }, x => toast('Не получилось', x.message, 'bad'));
  return h('div', { style: 'max-width:760px' },
    h('div', { class: 'sheet sg-go-now ' + tone }, d.cur == null ? h('div', null, h('b', null, 'Пока не с чем сравнить'), h('span', null, 'Боту нужны хотя бы два прошлых дня с тем же часом. Дальше он сам начнёт следить.'))
      : h('div', null, h('b', { class: 'big' }, goK(d.cur)), h('span', null, `онлайн сейчас, обычно ${d.when} около ${goK(d.usual)}`)),
      dev == null ? null : h('span', { class: 'st ' + (d.state ? 'bad' : Math.abs(dev) >= 25 ? 'warn' : 'ok') }, Math.abs(dev) < 5 ? 'как обычно' : `${dev > 0 ? '+' : '−'}${Math.abs(dev)}%`)),
    h('div', { style: 'margin:12px 0' }, seg([{ v: 'day', l: 'Сутки' }, { v: 'week', l: 'Неделя' }], per, v => { UI.goP = v; render(); }, 'Период')),
    goChart(d[per], per),
    d.dow.length ? [h('h4', { style: 'margin:18px 0 10px' }, 'По дням недели'), h('div', { class: 'sheet sg-lv' }, (m => d.dow.map(x => h('div', { class: 'sg-lr sg-go-dow sg-t-ok' }, h('span', null, WD[x.d]), h('div', { class: 'sg-lb', 'aria-hidden': 'true' }, h('i', { style: `width:${Math.round(100 * x.avg / m)}%` })),
      h('b', null, goK(x.avg)), h('small', null, `пик ${goK(x.peak)}, около ${x.hour}:00`))))(Math.max(1, ...d.dow.map(x => x.avg))),
      h('div', { class: 'faint', style: 'font-size:13px' }, 'Среднее за сутки, до четырёх последних недель.'))] : null,
    h('h4', { style: 'margin:18px 0 10px' }, 'Когда писать'),
    h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:12px' }, fld('Онлайн отличается от обычного', seg([{ v: 25, l: 'от 25%' }, { v: 35, l: 'от 35%' }, { v: 50, l: 'от 50%' }, { v: 0, l: 'Не следить' }], d.sens, save, 'Отклонение'),
      d.sens ? 'И держится полчаса. Бот напишет, на каких нодах изменилось сильнее всего, а потом — что всё вернулось. Для роста порог в 1,4 раза выше.' : 'Бот только копит историю, сообщений не будет.')),
    h('p', { class: 'faint', style: 'font-size:13px' }, d.src === 'q' ? 'Каждый человек посчитан один раз, по данным панели.'
      : 'Пока это сумма по нодам: кто пользуется балансировщиком, может попасть в неё несколько раз.' + (d.uniq ? ` Точный онлайн панели бот уже копит и перейдёт на него ${d.left ? 'через ' + pl(d.left, 'день', 'дня', 'дней') : 'скоро'}.` : ' Точный онлайн панель не отдала.')));
}
/* сплошная — как было, пунктир — как обычно; ведёшь пальцем — оба числа */
function goChart(pts, per) {
  const real = pts.filter(p => p.v != null);
  if (real.length < 3) return h('div', { class: 'sheet sg-big-ch' }, h('b', null, 'Онлайн'), h('div', { class: 'muted', style: 'margin-top:4px' }, 'График появится через несколько часов.'));
  const W = 320, H = 150, t0 = pts[0].t, dt = Math.max(1, pts[pts.length - 1].t - t0), top = Math.max(...pts.map(p => Math.max(p.v || 0, p.u || 0))) * 1.08, gap = 3600 * 2.5 / dt, X = p => (p.t - t0) / dt;
  const when = t => new Date(t * 1000).toLocaleString('ru-RU', per === 'day' ? { hour: '2-digit' } : { weekday: 'short', day: 'numeric', hour: '2-digit' }) + ':00';
  const info = h('span'), cur = h('div', { class: 'cur', hidden: true }), max = real.reduce((a, p) => p.v > a.v ? p : a), us = pts.filter(p => p.u != null);
  const idle = () => { info.textContent = `больше всего ${goK(max.v)} · ${when(max.t)}`; cur.hidden = true; }; idle();
  const move = e => { const b = box.getBoundingClientRect(), x = Math.max(0, Math.min(1, (e.clientX - b.left) / b.width)), p = pts.reduce((a, c) => Math.abs(X(c) - x) < Math.abs(X(a) - x) ? c : a);
    info.textContent = `${when(p.t)} · ${p.v == null ? 'нет данных' : goK(p.v)}` + (p.u != null ? ` · обычно ${goK(p.u)}` : ''); cur.hidden = false; cur.style.left = X(p) * 100 + '%'; };
  const box = h('div', { class: 'sg-plot' }, h('div', { html: `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" style="height:${H}px" aria-hidden="true">${[0, .5, 1].map(y => `<line x1="0" x2="${W}" y1="${y * H}" y2="${y * H}" stroke="var(--rule-2)" vector-effect="non-scaling-stroke"/>`).join('')}
    <path d="${ldPath(real.map(p => [X(p), p.v]), W, H, top, gap, true)}" fill="var(--lt)" opacity=".16"/><path d="${ldPath(us.map(p => [X(p), p.u]), W, H, top, gap)}" fill="none" stroke="var(--ink-2)" stroke-width="1.6" stroke-dasharray="4 4" vector-effect="non-scaling-stroke"/>
    <path d="${ldPath(real.map(p => [X(p), p.v]), W, H, top, gap)}" fill="none" stroke="var(--lt)" stroke-width="2.2" stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>` }), cur);
  return h('div', { class: 'sheet sg-big-ch sg-t-ok', onpointermove: move, onpointerdown: move, onpointerleave: idle }, h('div', { class: 'sg-ch-h' }, h('b', null, 'Онлайн'), info), box,
    h('div', { class: 'sg-ch-x' }, h('span', null, when(t0)), h('span', null, 'сейчас')),
    us.length > 2 ? h('div', { class: 'sg-ch-l' }, h('i', { 'aria-hidden': 'true' }), 'обычно в этот день и час') : null);
}
