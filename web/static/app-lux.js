'use strict';
/* LuxHost и TurtleGuard в мастере установки: выбрать уже купленный сервер или купить новый — дальше обычная установка по SSH. */

/* хостеры со своим API: код, имя, ключ в настройках администратора, поле состояния, раздел настроек пользователя, проверка */
const HOSTERS = [{ h: 'lux', n: 'LuxHost', key: 'luxhost_key', st: 'lux', set: 'luxhost', chk: 'luxhost' }, { h: 'tg', n: 'TurtleGuard', key: 'turtle_key', st: 'turtle', set: 'turtle', chk: 'turtle' }];
const LXA = {};
const lxOf = H => LXA[H.h] || (LXA[H.h] = { d: null, err: '', loading: false, buy: null });
/* у каждого свой ключ: у администратора — в «Подключениях», у пользователя — в «Настройки → имя хостера» */
const hostOn = H => isAdmin() ? !!((D.st.settings || {})[H.key] || {}).set : !!(D.st[H.st] || {}).set;
const luxOn = () => HOSTERS.some(hostOn);
const luxNames = () => HOSTERS.filter(hostOn).map(H => H.n).join(' и ');
function luxLoad(H, force) {
  const LX = lxOf(H);
  if (LX.loading || (LX.d && !force)) return;
  LX.loading = true; LX.err = '';
  api('lux?h=' + H.h).then(d => { LX.d = d; }).catch(e => { LX.err = e.message; }).then(() => { LX.loading = false; render(true); });
}
function luxPick(w, s) {
  const known = ((w.cat && w.cat.locations) || []).some(l => l.code === s.country);
  Object.assign(w.ssh, { lux: s, ip: s.ip, hoster: s.hoster || 'LuxHost', cc: s.country ? (known ? s.country : 'other') : '', other: known ? '' : s.country });
  render();
}
/* покупка идёт на сервере бота: страницу можно закрыть, сервер появится в списке */
async function luxWatch(H, tok, title) {
  const LX = lxOf(H);
  LX.buy = { tok, title, note: 'Покупаю сервер' }; render();
  for (let i = 0; i < 150 && LX.buy && LX.buy.tok === tok; i++) {
    await new Promise(r => setTimeout(r, i ? 8000 : 3000));
    let r; try { r = await api('lux/buy/' + tok); } catch (x) { continue; }
    if (r.state === 'failed') { LX.buy = null; toast('Сервер не куплен', r.note, 'bad'); break; }
    if (r.state === 'ready') { LX.buy = null; toast(`Сервер ${H.n} готов`, r.server.ip); luxLoad(H, true); if (UI.wiz && !UI.wiz.ids) luxPick(UI.wiz, r.server); break; }
    LX.buy.note = r.note || LX.buy.note; render(true);
  }
  render(true);
}
function luxBuy(H, p) {
  const LX = lxOf(H);
  let auto = true;
  const err = h('div', { class: 'err', role: 'alert', style: 'margin-top:10px' });
  modal({ title: `Купить сервер в ${H.n}?`, icon: ['wallet', 'warn'],
    body: h('div', null, h('p', { style: 'margin:0 0 8px' }, h('b', null, `${p.name} · ${p.place}`)), p.specs ? h('p', { class: 'muted', style: 'margin:0 0 8px' }, p.specs) : null,
      h('p', { style: 'margin:0 0 12px' }, `${p.price_text} спишется с баланса ${H.n} (сейчас ${LX.d.balance.text}). Система: ${p.os.name}. Удалить сервер и вернуть деньги через бота нельзя.`),
      h('label', { style: 'display:flex;align-items:center;gap:10px' }, toggle(true, v => { auto = v; }, 'Автопродление'), 'Продлевать автоматически'), err),
    actions: [{ l: 'Отмена' }, { l: `Купить за ${p.price_text}`, cls: 'primary', fn: async (c, b) => {
      b.classList.add('busy'); b.disabled = true; err.textContent = '';
      try { const r = await api('lux/buy', 'POST', { h: H.h, id: p.id, term: p.term, unit: p.unit, price: p.price, currency: p.currency, auto }); c(); luxWatch(H, r.tok, `${p.name} · ${p.place}`); }
      catch (e) { err.textContent = e.message; b.classList.remove('busy'); b.disabled = false; }
    } }] });
}
function luxBlock(w) {
  if (w.rebuild) return null;
  if (!luxOn()) return isAdmin() ? null : h('div', { class: 'chips', style: 'margin-bottom:14px' }, HOSTERS.map(H => btn(`Серверы в ${H.n}? Подключите`, () => { closeOverlay(); setTimeout(() => go('settings/' + H.set)); }, 's ghost', 'key')));
  if (w.ssh.lux) { const x = w.ssh; return [h('h4', null, 'Сервер ' + (x.lux.hoster || 'LuxHost')), h('div', { class: 'list', style: 'margin-bottom:16px' }, luxRow(x.lux.name || x.lux.ip, [x.lux.place, x.lux.ip].filter(Boolean).join(' · ') + '. Доступ по SSH бот возьмёт у хостера сам.',
    btn('Другой', () => { Object.assign(x, { lux: null, ip: '', hoster: '', cc: '', other: '' }); render(); }, 's')))]; }
  return HOSTERS.filter(hostOn).map(H => luxShop(w, H));
}
const luxRow = (t, s, act) => h('div', { class: 'li' }, h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't', style: 'white-space:normal' }, t), h('div', { class: 's', style: 'white-space:normal' }, s)), act);
function luxShop(w, H) {
  const LX = lxOf(H), row = luxRow;
  if (LX.buy) return [h('h4', null, H.n), h('div', { class: 'notice info', role: 'status' }, h('span', { class: 'i' }, ic('refresh')), h('div', { class: 'grow' }, h('b', null, LX.buy.title), `${LX.buy.note}. Обычно это несколько минут, страницу можно закрыть.`))];
  luxLoad(H);
  if (LX.err) return [h('h4', null, H.n), h('div', { class: 'err', role: 'alert' }, LX.err), h('div', { class: 'chips', style: 'margin:8px 0 16px' }, btn('Повторить', () => { luxLoad(H, true); render(); }, 's'))];
  if (!LX.d) return [h('h4', null, H.n), h('div', { class: 'sk', style: 'height:90px;margin-bottom:16px' })];
  const free = LX.d.servers.filter(s => !s.busy && s.ip), places = [...new Set(LX.d.products.map(p => p.place))].sort(), at = places.includes(LX.place) ? LX.place : '';
  return [h('h4', null, H.n), h('p', { class: 'muted', style: 'margin:0 0 10px;font-size:13px' }, `На балансе ${LX.d.balance.text}. Выберите сервер, купите новый или укажите любой другой ниже.`),
    free.length ? h('div', { class: 'list', style: 'margin-bottom:10px' }, free.map(s => row(s.name || s.ip, [s.place, s.ip].filter(Boolean).join(' · '), btn('Выбрать', () => luxPick(w, s), 's')))) : null,
    LX.shop ? h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:10px' },
      fld('Где', h('select', { class: 'sel', style: 'width:100%', 'aria-label': 'Место', onchange: e => { LX.place = e.target.value; render(); } }, h('option', { value: '', selected: !at || null }, 'Выберите место'), places.map(p => h('option', { value: p, selected: at === p || null }, p)))),
      at ? h('div', { class: 'list', style: 'background:var(--sheet-2)' }, LX.d.products.filter(p => p.place === at).map(p => row(p.name, [p.specs, LUX_UNIT(p)].filter(Boolean).join(' · '), btn(p.price_text, () => luxBuy(H, p), 's primary')))) : null) : null,
    h('div', { class: 'chips', style: 'margin-bottom:18px' }, btn(LX.shop ? 'Скрыть тарифы' : 'Купить новый', () => { LX.shop = !LX.shop; render(); }, 's', LX.shop ? null : 'plus'), btn('Обновить', () => luxLoad(H, true), 's ghost', 'refresh'))];
}
const LUX_UNIT = p => { const u = { month: ['месяц', 'месяца', 'месяцев'], day: ['день', 'дня', 'дней'], year: ['год', 'года', 'лет'], hour: ['час', 'часа', 'часов'] }[p.unit]; return 'срок ' + (u ? pl(p.term, ...u) : `${p.term} ${p.unit}`); };

/* сервер LuxHost на странице ноды: состояние, питание, имя */
const LXS = {};
function luxState(n, force) {
  const id = n.rent.id, c = LXS[id];
  if (c && (c.loading || (!force && Date.now() - c.at < 45000))) return c;
  LXS[id] = { ...(c || {}), loading: true, at: Date.now() };
  api(`profiles/${n.pid}/rent/${id}/state`).then(r => { LXS[id] = { d: r, at: Date.now() }; }).catch(e => { LXS[id] = { ...(c || {}), err: e.message, at: Date.now() }; }).then(() => render(true));
  return LXS[id];
}
const luxNode = n => n.rent && n.rent.src === 'lux' && n.rent.mine !== false;
const luxJobMine = j => j.lux && (j.lux_by || '') === (isAdmin() ? '' : String(D.st.me_id));
function luxPower(n, what) {
  const T = { restart: ['Перезапустить сервер?', 'Перезапустить', 'Нода пропадёт на 1–2 минуты, клиенты переподключатся сами.'],
    stop: ['Выключить сервер?', 'Выключить', 'Нода перестанет работать, пока вы не включите сервер снова. Аренда при этом идёт дальше.'],
    start: ['Включить сервер?', 'Включить', 'Сервер загрузится за 1–2 минуты, нода запустится сама.'] }[what];
  confirmAct({ title: T[0], ok: T[1], cls: what === 'stop' ? 'danger solid' : 'primary', icon: ['server', what === 'start' ? 'run' : 'warn'], text: `${n.name} · ${n.rent.ip}. ${T[2]}`,
    fn: async () => { const r = await api(`profiles/${n.pid}/rent/${n.rent.id}/power`, 'POST', { do: what }); toast(n.name, r.message); delete LXS[n.rent.id]; setTimeout(() => { delete LXS[n.rent.id]; refreshSoon(); }, 15000); render(); } });
}
function luxServerRow(n) {
  if (!luxNode(n)) return null;
  const S = luxState(n), s = S.d || { state: n.rent.state, state_text: n.rent.state_text, name: n.rent.name };
  const cls = { on: 'ok', off: 'bad', unpaid: 'bad', busy: 'run', other: 'warn' }[s.state] || '';
  const rename = async () => { try { await api(`profiles/${n.pid}/rent/${n.rent.id}/rename`, 'POST', { name: n.name }); n.rent.name = n.name; if (S.d) S.d.name = n.name; toast('Сервер переименован', n.name); render(); } catch (x) { toast('Не получилось', x.message, 'bad'); } };
  return kv('Сервер', h('span', { style: 'display:grid;gap:8px;min-width:0' },
    h('span', null, h('span', { class: 'st ' + cls }, s.state_text || 'неизвестно'), s.cpu != null ? h('span', { class: 'faint' }, ` · процессор ${dec(s.cpu)}%`) : null),
    S.err ? h('span', { class: 'faint', style: 'font-size:13px' }, S.err) : null,
    s.name && s.name !== n.name ? h('span', { class: 'faint', style: 'overflow-wrap:anywhere' }, `в ${n.rent.hoster || 'LuxHost'}: ${s.name}`) : null,
    h('span', { style: 'display:flex;gap:8px;flex-wrap:wrap' },
      s.state === 'off' ? btn('Включить', () => luxPower(n, 'start'), 's primary') : s.state === 'on' ? [btn('Перезапустить', () => luxPower(n, 'restart'), 's'), btn('Выключить', () => luxPower(n, 'stop'), 's ghost')] : null,
      s.name && s.name !== n.name ? btn('Назвать как ноду', rename, 's ghost') : null)));
}
/* бот не может войти по SSH: сначала проверяем вход, пароль меняем, только если сервер его не принимает */
async function luxAccess(n, then) {
  const call = change => api(`profiles/${n.pid}/rent/${n.rent.id}/password`, 'POST', { uuid: n.uuid, change });
  const done = r => { toast(r.ok ? 'Доступ есть' : 'Входа пока нет', r.message, r.ok ? 'ok' : 'bad'); D.detail[n.id] = null; if (r.ok && then) then(); render(); };
  let r; try { r = await call(false); } catch (x) { return toast('Не получилось', x.message, 'bad'); }
  if (r.state !== 'bad') return done(r);
  confirmAct({ title: 'Сменить пароль root?', ok: 'Сменить пароль', cls: 'danger solid', icon: ['key', 'warn'],
    text: r.message + `. ${n.rent.hoster || 'LuxHost'} поставит новый пароль, бот сохранит его у себя. Прежний пароль перестанет подходить, если вы заходите с ним сами. Нода продолжит работать.`, fn: async () => done(await call(true)) });
}
const luxAccessBtn = n => luxNode(n) ? h('div', { class: 'chips', style: 'margin:-2px 0 12px' }, btn('Проверить вход', e => busyBtn(e, () => luxAccess(n)), 's', 'key')) : null;
function luxAccessNote(n, d) {
  if (!luxNode(n) || !d || !d.ssh || !d.ssh.bad) return null;
  return h('div', { class: 'notice', style: 'flex-wrap:wrap;margin-bottom:16px' }, h('span', { class: 'i' }, ic('key')), h('div', { class: 'grow', style: 'flex:1 1 200px' }, h('b', null, 'Бот не может войти на сервер'),
    'Сервер отвечает, но не принимает сохранённый доступ. Нода работает, но обновлять и чинить её бот не сможет.'), btn('Восстановить доступ', e => busyBtn(e, () => luxAccess(n)), 's primary'));
}

/* свой хостер пользователя: ключ, проверка, отключение */
function setLux(H) {
  const k = 'key_' + H.h, st = GD[k] || (GD[k] = { val: '', res: null }), L = D.st[H.st] || {}, LX = lxOf(H);
  const fresh = r => { D.st.lux = r.lux; D.st.turtle = r.turtle; LX.d = null; LX.err = ''; D.rent = {}; D.detail = {}; loadAll(); };
  const go_ = e => busyBtn(e, async () => {
    try {
      if (st.val) { fresh(await api('lux/key', 'POST', { h: H.h, key: st.val })); st.val = ''; toast('Ключ сохранён'); }
      st.res = hostOn(H) ? await api('check/' + H.chk, 'POST') : { ok: false, message: 'Вставьте ключ' };
    } catch (x) { st.res = { ok: false, message: x.message }; }
    render();
  });
  const off = () => confirmAct({ title: `Отключить ${H.n}?`, ok: 'Отключить', cls: 'danger solid', icon: ['key', 'warn'], text: 'Бот забудет ваш ключ. Серверы и ноды останутся работать, но срок аренды, продление и перезапуск из бота пропадут.',
    fn: async () => { fresh(await api('lux/key', 'POST', { h: H.h, key: '' })); st.res = null; toast(H.n + ' отключён'); render(); } });
  return h('div', { style: 'max-width:680px' },
    h('p', { class: 'muted', style: 'margin:0 0 14px' }, `Подключите свой аккаунт ${H.n}: бот покажет срок аренды ваших нод, предупредит об оплате, продлит, перезапустит или купит сервер. Деньги списываются только с вашего баланса.`),
    h('div', { class: 'sheet form', style: 'padding:16px' },
      fld(`Ключ API ${H.n}`, h('input', { class: 'inp mono', type: 'password', 'data-k': H.h + '-key', autocomplete: 'off', value: st.val, placeholder: L.set ? `сохранён ${L.hint} · введите новый, чтобы заменить` : H.h === 'tg' ? 'crp_…' : 'lux_…', oninput: e => { st.val = e.target.value.trim(); } }),
        H.h === 'tg' ? 'Кабинет TurtleGuard → Настройки → API-токены, право «Управление VPS». Токен хранится на сервере бота, с ним можно тратить ваш баланс.' : 'Создаётся в кабинете LuxHost. Если там включён список разрешённых IP, добавьте адрес сервера бота — его подскажет администратор. Ключ хранится на сервере бота, с ним можно тратить ваш баланс.'),
      h('div', { class: 'chips', style: 'margin:0;padding:0' }, btn('Сохранить и проверить', go_, 'primary', 'refresh'), L.set ? btn('Отключить', off, 'ghost') : null),
      st.res ? h('div', { class: st.res.ok ? 'ru ok' : 'ru bad', role: 'status', style: 'font-weight:500' }, ic(st.res.ok ? 'check' : 'alert'), h('span', null, st.res.message)) : null));
}
