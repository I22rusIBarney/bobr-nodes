'use strict';
/* LuxHost в мастере установки: выбрать уже купленный сервер или купить новый — дальше обычная установка по SSH. */

const LX = { d: null, err: '', loading: false, buy: null };
const luxOn = () => isAdmin() && !!((D.st.settings || {}).luxhost_key || {}).set;
function luxLoad(force) {
  if (LX.loading || (LX.d && !force)) return;
  LX.loading = true; LX.err = '';
  api('lux').then(d => { LX.d = d; }).catch(e => { LX.err = e.message; }).then(() => { LX.loading = false; render(true); });
}
function luxPick(w, s) {
  const known = ((w.cat && w.cat.locations) || []).some(l => l.code === s.country);
  Object.assign(w.ssh, { lux: s, ip: s.ip, hoster: 'LuxHost', cc: s.country ? (known ? s.country : 'other') : '', other: known ? '' : s.country });
  render();
}
/* покупка идёт на сервере бота: страницу можно закрыть, сервер появится в списке */
async function luxWatch(tok, title) {
  LX.buy = { tok, title, note: 'Покупаю сервер' }; render();
  for (let i = 0; i < 150 && LX.buy && LX.buy.tok === tok; i++) {
    await new Promise(r => setTimeout(r, i ? 8000 : 3000));
    let r; try { r = await api('lux/buy/' + tok); } catch (x) { continue; }
    if (r.state === 'failed') { LX.buy = null; toast('Сервер не куплен', r.note, 'bad'); break; }
    if (r.state === 'ready') { LX.buy = null; toast('Сервер LuxHost готов', r.server.ip); luxLoad(true); if (UI.wiz && !UI.wiz.ids) luxPick(UI.wiz, r.server); break; }
    LX.buy.note = r.note || LX.buy.note; render(true);
  }
  render(true);
}
function luxBuy(p) {
  let auto = true;
  const err = h('div', { class: 'err', role: 'alert', style: 'margin-top:10px' });
  modal({ title: 'Купить сервер в LuxHost?', icon: ['wallet', 'warn'],
    body: h('div', null, h('p', { style: 'margin:0 0 8px' }, h('b', null, `${p.name} · ${p.place}`)), p.specs ? h('p', { class: 'muted', style: 'margin:0 0 8px' }, p.specs) : null,
      h('p', { style: 'margin:0 0 12px' }, `${p.price_text} спишется с баланса LuxHost (сейчас ${LX.d.balance.text}). Система: ${p.os.name}. Удалить сервер и вернуть деньги через бота нельзя.`),
      h('label', { style: 'display:flex;align-items:center;gap:10px' }, toggle(true, v => { auto = v; }, 'Автопродление'), 'Продлевать автоматически'), err),
    actions: [{ l: 'Отмена' }, { l: `Купить за ${p.price_text}`, cls: 'primary', fn: async (c, b) => {
      b.classList.add('busy'); b.disabled = true; err.textContent = '';
      try { const r = await api('lux/buy', 'POST', { id: p.id, term: p.term, unit: p.unit, price: p.price, currency: p.currency, auto }); c(); luxWatch(r.tok, `${p.name} · ${p.place}`); }
      catch (e) { err.textContent = e.message; b.classList.remove('busy'); b.disabled = false; }
    } }] });
}
function luxBlock(w) {
  if (!luxOn() || w.rebuild) return null;
  const x = w.ssh, row = (t, s, act, dim) => h('div', { class: 'li', style: dim ? 'opacity:.6' : '' }, h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't', style: 'white-space:normal' }, t), h('div', { class: 's', style: 'white-space:normal' }, s)), act);
  if (x.lux) return [h('h4', null, 'Сервер LuxHost'), h('div', { class: 'list', style: 'margin-bottom:16px' }, row(x.lux.name || x.lux.ip, [x.lux.place, x.lux.ip].filter(Boolean).join(' · ') + '. Доступ по SSH бот возьмёт у LuxHost сам.',
    btn('Другой', () => { Object.assign(x, { lux: null, ip: '', hoster: '', cc: '', other: '' }); render(); }, 's')))];
  if (LX.buy) return [h('h4', null, 'LuxHost'), h('div', { class: 'notice info', role: 'status' }, h('span', { class: 'i' }, ic('refresh')), h('div', { class: 'grow' }, h('b', null, LX.buy.title), `${LX.buy.note}. Обычно это несколько минут, страницу можно закрыть.`))];
  luxLoad();
  if (LX.err) return [h('h4', null, 'LuxHost'), h('div', { class: 'err', role: 'alert' }, LX.err), h('div', { class: 'chips', style: 'margin:8px 0 16px' }, btn('Повторить', () => { luxLoad(true); render(); }, 's'))];
  if (!LX.d) return [h('h4', null, 'LuxHost'), h('div', { class: 'sk', style: 'height:90px;margin-bottom:16px' })];
  const free = LX.d.servers.filter(s => !s.busy && s.ip), places = [...new Set(LX.d.products.map(p => p.place))].sort(), at = places.includes(LX.place) ? LX.place : '';
  return [h('h4', null, 'LuxHost'), h('p', { class: 'muted', style: 'margin:0 0 10px;font-size:13px' }, `На балансе ${LX.d.balance.text}. Выберите сервер, купите новый или укажите любой другой ниже.`),
    free.length ? h('div', { class: 'list', style: 'margin-bottom:10px' }, free.map(s => row(s.name || s.ip, [s.place, s.ip].filter(Boolean).join(' · '), btn('Выбрать', () => luxPick(w, s), 's')))) : null,
    LX.shop ? h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:10px' },
      fld('Где', h('select', { class: 'sel', style: 'width:100%', 'aria-label': 'Место', onchange: e => { LX.place = e.target.value; render(); } }, h('option', { value: '', selected: !at || null }, 'Выберите место'), places.map(p => h('option', { value: p, selected: at === p || null }, p)))),
      at ? h('div', { class: 'list', style: 'background:var(--sheet-2)' }, LX.d.products.filter(p => p.place === at).map(p => row(p.name, [p.specs, LUX_UNIT(p)].filter(Boolean).join(' · '), btn(p.price_text, () => luxBuy(p), 's primary')))) : null) : null,
    h('div', { class: 'chips', style: 'margin-bottom:18px' }, btn(LX.shop ? 'Скрыть тарифы' : 'Купить новый', () => { LX.shop = !LX.shop; render(); }, 's', LX.shop ? null : 'plus'), btn('Обновить', () => luxLoad(true), 's ghost', 'refresh'))];
}
const LUX_UNIT = p => { const u = { month: ['месяц', 'месяца', 'месяцев'], day: ['день', 'дня', 'дней'], year: ['год', 'года', 'лет'], hour: ['час', 'часа', 'часов'] }[p.unit]; return 'срок ' + (u ? pl(p.term, ...u) : `${p.term} ${p.unit}`); };
