'use strict';
/* Покупка только с согласия администратора: окно подтверждения новой ноды (замена при починке, докупка при нагрузке).
   Что можно — берём из конфигурации (локация, тариф старой ноды, её сквады); что важно — показываем и даём поменять;
   кнопка покупки активна, только когда выбраны домен, тариф и хотя бы один сквад. */

function buyConfirm({ title, intro, plan, onBuy, note }) {
  const P0 = plan, alts = plan.alts || [];
  let P = plan;
  if (!P.available && !alts.length) return modal({ title, icon: ['alert', 'warn'], body: `Локации ${P.loc_name || ''} сейчас нет в Bobr Cloud — купить ноду там же нельзя.` });
  const sel = { zone: P.zone || (P.zones || [])[0] || '', idx: P.same ?? ((P.offers || [])[0] || {}).idx, squads: new Set(P.squads_default || []), loc: P.loc };
  // конструктор: своя конфигурация, цену считает Bobr Cloud
  const conf = P0.configurator, own = { spec: P0.custom ? { ...P0.custom } : null, k: '', o: null, err: '', t: 0 };
  if (conf && P0.custom && P.same == null) sel.idx = 'custom';
  const askPrice = () => {
    if (sel.idx !== 'custom') return;
    own.spec = own.spec || { cpu: conf.cpu.min, ram: conf.ram.min, disk: conf.disk.min };
    const s = own.spec, k = [sel.loc, s.cpu, s.ram, s.disk].join('/');
    if (own.k === k) return;
    Object.assign(own, { k, o: null, err: '' }); clearTimeout(own.t);
    own.t = setTimeout(() => api(`quote?pid=${P0.pid}&location=${encodeURIComponent(sel.loc)}&cpu=${s.cpu}&ram=${s.ram}&disk=${s.disk}`)
      .then(o => { if (own.k === k) own.o = o; }, e => { if (own.k === k) own.err = e.message; }).then(() => { if (own.k === k) draw(); }), 400);
  };
  const setSpec = (k, v) => { const c = conf[k], st = c.step || 1; v = Math.min(c.max, Math.max(c.min, isFinite(v) ? v : c.min));
    if (v !== c.max) v = c.min + Math.round((v - c.min) / st) * st; own.spec[k] = Math.min(c.max, v); draw(); };
  const ownForm = () => h('div', { class: 'form', style: 'margin-top:10px' },
    h('div', { style: 'display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px' }, [['cpu', 'vCPU'], ['ram', 'Память, ГБ'], ['disk', 'Диск, ГБ']].map(([k, t]) => fld(t,
      h('input', { class: 'inp mono', type: 'number', inputmode: 'numeric', min: conf[k].min, max: conf[k].max, step: conf[k].step || 1, value: String(own.spec[k]), 'aria-label': t, onchange: e => setSpec(k, Math.round(+e.target.value)) }),
      `${conf[k].min}–${conf[k].max}` + ((conf[k].step || 1) > 1 ? `, шаг ${conf[k].step}` : '')))),
    h('div', { class: own.err ? 'err' : 'muted', role: 'status', style: 'font-size:13px' }, own.err ? 'Цена: ' + own.err : own.o ? `${rubK(own.o.price_kop)} в месяц` : 'Считаю цену в Bobr Cloud…'));
  const nb = t => String(t).replace(/ (ГБ|vCPU)/g, '\u00a0$1');
  // другая локация (замена при починке): тарифы — её, «как у старой» — только в своей
  const pickLoc = code => { const a = alts.find(x => x.loc === code); if (!a) return;
    P = code === P0.loc && P0.available ? P0 : { ...P0, loc: a.loc, loc_name: a.loc_name, flag: a.flag, offers: a.offers, same: null, available: true };
    sel.loc = code; if (sel.idx !== 'custom') sel.idx = P.same ?? ((P.offers || [])[0] || {}).idx; };
  if (P0.suggest) pickLoc(P0.suggest);
  else if (!P0.available && alts.length) pickLoc(alts[0].loc);
  const rateTxt = a => a.rate == null || a.months < 1 ? 'мало данных' : a.rate === 0 ? 'не блокировали' : `${String(a.rate).replace('.', ',')} в месяц`;
  const ask = {};
  const body = h('div', { class: 'form' }), err = h('div', { class: 'err', role: 'alert' });
  let buyBtn;
  const draw = () => {
    askPrice();
    const o = sel.idx === 'custom' ? own.o && { label: `${own.spec.cpu} vCPU · ${own.spec.ram} ГБ · ${own.spec.disk} ГБ`, price_kop: own.o.price_kop } : (P.offers || []).find(x => x.idx === sel.idx);
    const ready = sel.zone && o && sel.squads.size > 0 && P.buys_left !== 0;
    if (buyBtn) { buyBtn.disabled = !ready; buyBtn.textContent = o ? `Купить за ${rubK(o.price_kop)}/мес` : sel.idx === 'custom' ? 'Считаю цену…' : 'Выберите тариф'; }
    if (buyBtn && own.err && sel.idx === 'custom') buyBtn.textContent = 'Цена неизвестна';
    body.replaceChildren(...h('div', null,      // через h(): пустые блоки пропускаются, иначе на экране пишется «null»
      intro ? h('div', null, intro) : null,
      kvRows([['Где', `${P.flag || ''} ${P.loc_name || '—'}`], P0.like ? ['Установщик', P0.like.script_title] : null, P0.like ? ['Хосты', P0.like.hosts] : null, P0.like && P0.like.extras ? ['Дополнения', P0.like.extras] : null,
        P.buys_left != null ? ['Покупок сегодня осталось', P.buys_left ? String(P.buys_left) : h('span', { class: 'st bad' }, 'лимит')] : null]),
      P0.suggest_why ? h('div', { class: 'notice info', style: 'margin:0' }, h('span', { class: 'i' }, ic('info')), h('div', null, h('b', null, 'Совет: другая локация'), P0.suggest_why + '.')) : null,
      P0.ask ? aiWhere(ask, P0.ask.pid, P0.ask.uuid, o => { if (o.loc !== sel.loc) pickLoc(o.loc); if (sel.loc === o.loc && (P.offers || []).some(x => x.idx === o.idx)) sel.idx = o.idx; draw(); }) : null,
      alts.length > 1 ? fld('Локация', h('div', { class: 'chips' }, alts.map(a => h('button', { type: 'button', class: 'chip', 'aria-pressed': String(sel.loc === a.loc),
        onclick: () => { pickLoc(a.loc); draw(); } }, `${a.flag} ${a.loc_name}`, h('span', { class: 'faint', style: 'margin-left:6px' }, (a.loc === P0.loc ? 'старая · ' : '') + rateTxt(a))))),
        'Частота блокировок нод за 90 дней — по всем группам.') : null,
      adviceNote(locAdvice(P.loc)),
      fld('Домен для имени', (P.zones || []).length ? h('div', { class: 'chips' }, P.zones.map(z => h('button', { type: 'button', class: 'chip', 'aria-pressed': String(sel.zone === z), onclick: () => { sel.zone = z; draw(); } }, z)))
        : h('div', { class: 'err' }, 'Нет доменов Cloudflare — подключите Cloudflare для группы: новой ноде нужно имя.')),
      fld('Тариф', h('div', { class: 'list', style: 'background:var(--sheet-2)' }, (P.offers || []).map(x => h('button', { type: 'button', class: 'li', onclick: () => { sel.idx = x.idx; draw(); } },
        h('span', { class: 'cb-m' + (sel.idx === x.idx ? ' on' : ''), style: 'border-radius:50%' }, sel.idx === x.idx ? ic('check') : null),
        h('div', { class: 'grow' }, h('div', { class: 't' }, nb(x.label)), x.idx === P.same ? h('div', { class: 's' }, 'как у старой ноды') : null), h('span', { class: 'num', style: 'white-space:nowrap' }, rubK(x.price_kop) + '/мес'))),
        conf ? h('button', { type: 'button', class: 'li', onclick: () => { sel.idx = 'custom'; draw(); } },
          h('span', { class: 'cb-m' + (sel.idx === 'custom' ? ' on' : ''), style: 'border-radius:50%' }, sel.idx === 'custom' ? ic('check') : null),
          h('div', { class: 'grow' }, h('div', { class: 't' }, 'Своя конфигурация'), h('div', { class: 's', style: 'white-space:normal' }, P0.custom ? 'как у старой ноды — можно поменять' : 'vCPU, память и диск — сколько нужно'))) : null),
        P.same == null && !P0.custom ? 'Старая нода куплена не через бота — выберите тариф.' : null),
      conf && sel.idx === 'custom' ? ownForm() : null,
      fld('Сквады', (P.squads || []).length ? h('div', { class: 'chips' }, P.squads.map(s => h('button', { type: 'button', class: 'chip', 'aria-pressed': String(sel.squads.has(s.uuid)),
          onclick: () => { sel.squads.has(s.uuid) ? sel.squads.delete(s.uuid) : sel.squads.add(s.uuid); draw(); } }, s.name)))
        : h('div', { class: 'err' }, 'В панели нет сквадов — создайте сквад в Remnawave, иначе пользователи не увидят новую ноду.'),
        sel.squads.size ? 'Пользователи этих сквадов увидят новую ноду.' : h('span', { class: 'err' }, 'Выберите хотя бы один сквад — без него нода не будет готова.')),
      o ? h('div', { class: 'notice info', style: 'margin:0' }, h('span', { class: 'i' }, ic('info')), h('div', null, h('b', null, 'Итог'),
        `${P.flag || ''} ${P.loc_name}, ${nb(o.label)}, домен ${sel.zone || '—'}, сквады: ${[...sel.squads].map(u => (P.squads.find(s => s.uuid === u) || {}).name).join(', ') || '—'}. `
        + `${rubK(o.price_kop)} в месяц спишется с баланса Bobr Cloud.` + (note ? ' ' + note : ''))) : null,
      err).childNodes);
  };
  ask.draw = draw;
  draw();
  modal({ title, icon: ['wallet', 'warn'], body, actions: [{ l: 'Отмена' }, { l: 'Купить', cls: 'primary', ref: b => { buyBtn = b; draw(); }, fn: async (c, b) => {
    b.classList.add('busy'); b.disabled = true; err.textContent = '';
    try { await onBuy({ zone: sel.zone, ...(sel.idx === 'custom' ? { idx: null, spec: own.spec } : { idx: sel.idx }), squads: [...sel.squads], ...(sel.loc && sel.loc !== P0.loc ? { loc: sel.loc } : {}) }); c(); }
    catch (x) { err.textContent = x.message; b.classList.remove('busy'); b.disabled = false; }
  } }] });
}

/* замена ноды при починке: «Сразу новая нода» или подтверждение шага, на котором бот остановился */
async function replaceNode(n, confirmStep) {
  const ref = monRef(n);
  let P; try { P = await api(`monitor/replace-plan?tok=${encodeURIComponent(ref.tok)}&pid=${ref.pid}&uuid=${encodeURIComponent(ref.uuid)}`); } catch (x) { return toast('Не получилось', x.message, 'bad'); }
  const OLD = { panel: 'Когда новая нода заработает, старую бот уберёт из панели.', delete: 'Когда новая нода заработает, старую бот уберёт из панели и удалит её сервер.', keep: 'Старая нода останется как есть.' };
  if (isAdmin()) P.ask = { pid: ref.pid, uuid: ref.uuid };
  buyConfirm({ title: `Новая нода вместо ${n.name}`, plan: P, note: OLD[P.old] || '',
    intro: confirmStep ? 'Бесплатные шаги починки не помогли. Бот готов купить новую ноду — проверьте выбор.' : 'Бот купит новую ноду и поставит её.',
    onBuy: async ch => { const r = await api('monitor/action', 'POST', { ...ref, action: confirmStep ? 'confirm' : 'replace', ...ch }); toast('Покупаю новую ноду', r.message); refreshSoon(); } });
}
/* платная смена IP, на которой починка остановилась */
async function confirmReip(n) {
  let price = null;
  try { const d = await api(`profiles/${n.pid}/nodes/${n.uuid}`); if (!(d.bcloud && d.bcloud.server_id)) return manualIp(n, d); price = d.bcloud && d.bcloud.price_kop; } catch (x) { /* цена — не главное */ }
  confirmAct({ title: `Сменить IP у ${n.name}?`, icon: ['globe', 'warn'], ok: price != null ? `Сменить за ${rubK(price)}` : 'Сменить IP',
    text: 'Бесплатные шаги починки не помогли. Bobr Cloud выдаст серверу новый адрес, бот обновит DNS и панель и проверит ноду из России.' + (price != null ? ` Спишется ${rubK(price)}.` : ''),
    fn: async () => { const r = await api('monitor/action', 'POST', { ...monRef(n), action: 'confirm' }); toast(`${n.name} · ${n.group}`, r.message); refreshSoon(); } });
}
/* докупка при нагрузке: обычный мастер, заполненный как перегруженная нода */
async function scaleNode(a) {
  let P; try { P = await api('scale/plan?tok=' + encodeURIComponent(a.tok)); } catch (x) { return toast('Не получилось', x.message, 'bad'); }
  openLike(P, a.tok);
}
