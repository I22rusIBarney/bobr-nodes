'use strict';
/* LuxHost и TurtleGuard в мастере установки: выбрать уже купленный сервер или купить новый — дальше обычная установка по SSH. */

/* хостеры со своим API: код, имя, ключ в настройках администратора, поле состояния, раздел настроек пользователя, проверка */
const HOSTERS = [{ h: 'lux', n: 'LuxHost', key: 'luxhost_key', st: 'lux', set: 'luxhost', chk: 'luxhost',
  cab: 'https://app.luxhost.net', reg: 'https://app.luxhost.net/auth/invite/6ac3c624a24080a1b794cbbe' },
{ h: 'tg', n: 'TurtleGuard', key: 'turtle_key', st: 'turtle', set: 'turtle', chk: 'turtle',
  cab: 'https://turtleguard.cloud/panel', reg: 'https://turtleguard.cloud/register?ref=BK6JFQ9S' }];
const extA = (url, text) => h('a', { href: url, target: '_blank', rel: 'noopener', style: 'text-decoration:underline;text-underline-offset:3px', onclick: e => { e.preventDefault(); openExternal(url); } }, text);
/* куда идти за ключом: кабинет — всем, регистрация — пока ключа нет */
const hostLinks = (H, set) => h('p', { class: 'muted', style: 'margin:0' }, extA(H.cab, 'Открыть кабинет ' + H.n), set ? null : h('span', { style: 'display:block;margin-top:6px' }, 'Нет аккаунта? ', extA(H.reg, 'Зарегистрироваться')));
const LXA = {};
const lxOf = H => LXA[H.h + (H.pid || '')] || (LXA[H.h + (H.pid || '')] = { d: null, err: '', loading: false, buy: null });
/* у каждого свой ключ: у администратора — в «Подключениях», у пользователя — в «Настройки → имя хостера» */
const hostOn = H => isAdmin() ? !!((D.st.settings || {})[H.key] || {}).set : !!(D.st[H.st] || {}).set;
/* счёт владельца группы, если он открыл его администратору: тот же хостер, но деньги и серверы — его */
const luxClient = g => { const c = g && g.lux_client; return c ? HOSTERS.filter(H => c.h.includes(H.h)).map(H => ({ ...H, pid: g.id, by: c.label, code: `${H.h}@${g.id}` })) : []; };
const luxOn = () => HOSTERS.some(hostOn);
const luxNames = () => HOSTERS.filter(hostOn).map(H => H.n).join(' и ');
function luxLoad(H, force) {
  const LX = lxOf(H);
  if (LX.loading || (LX.d && !force)) return;
  LX.loading = true; LX.err = '';
  api('lux?h=' + H.h + (H.pid ? '&pid=' + H.pid : '')).then(d => { LX.d = d; }).catch(e => { LX.err = e.message; }).then(() => { LX.loading = false; render(true); });
}
/* деньги у хостеров: баланс, на сколько хватит, кнопка в кабинет — пополнить через API у них нельзя */
const LXM = { rows: null, at: 0, loading: false }, LXMP = {};
const lxmOf = pid => pid ? LXMP[pid] || (LXMP[pid] = { rows: null, at: 0, loading: false }) : LXM;
function luxMoneyLoad(fresh, pid) {
  const LXM = lxmOf(pid);
  if (LXM.loading || (!pid && !luxOn()) || (!fresh && LXM.rows && Date.now() - LXM.at < 300e3)) return Promise.resolve();
  LXM.loading = true;
  return api('lux/money?' + (fresh ? 'fresh=1' : '') + (pid ? '&pid=' + pid : '')).then(r => { LXM.rows = r.rows; }, () => { LXM.rows = LXM.rows || []; }).then(() => { LXM.loading = false; LXM.at = Date.now(); document.querySelectorAll(`[data-lxm="${pid || 1}"]`).forEach(el => el.replaceChildren(...luxMoneyRows(pid))); });
}
/* вернулись из кабинета — баланс мог измениться */
const luxPay = url => { openExternal(url); const back = () => { if (document.visibilityState !== 'visible') return; document.removeEventListener('visibilitychange', back); HOSTERS.forEach(H => { if (lxOf(H).d) luxLoad(H, true); }); luxMoneyLoad(true); }; document.addEventListener('visibilitychange', back); };
const luxDays = f => f.days == null ? (f.renewing ? 'Хватит больше чем на 4 месяца' : 'Автопродление выключено, списаний не будет') : f.days ? `Хватит на ${pl(f.days, 'день', 'дня', 'дней')}` : 'Не хватает уже сейчас';
function luxMoney(title, pid) {
  if (!pid && !luxOn()) return null;
  luxMoneyLoad(false, pid);
  return [title ? h('h4', null, title) : null, h('div', { class: 'list', style: 'margin-bottom:16px', 'data-lxm': String(pid || 1) }, luxMoneyRows(pid))];
}
/* список обновляет себя сам: он бывает и на странице, и в открытом окне */
function luxMoneyRows(pid) {
  const LXM = lxmOf(pid);
  if (!LXM.rows) return [h('div', { class: 'sk', style: 'height:76px' })];
  if (!LXM.rows.length) return [luxRow('Хостеры не ответили', 'Попробуйте ещё раз чуть позже.', btn('Повторить', () => luxMoneyLoad(true, pid), 's'))];
  return LXM.rows.map(x => { const f = x.forecast, low = f && f.days != null && f.days <= 7;
    return luxRow(x.error ? x.name : [`${x.name}: `, h('b', null, x.balance)], x.error ? x.error : [h('span', { class: low ? 'st warn' : '' }, luxDays(f)),
      f.topup_text ? h('div', null, `На 30 дней нужно ${f.month_text}, положите ${f.topup_text}`) : f.month ? h('div', null, `Продления за 30 дней: ${f.month_text}`) : null,
      f.manual ? h('div', null, `Без автопродления: ${pl(f.manual, 'сервер', 'сервера', 'серверов')}, в расчёт не входит`) : null,
      f.skipped ? h('div', null, `Не посчитал: ${pl(f.skipped, 'сервер', 'сервера', 'серверов')}, цена в другой валюте или почасовая`) : null],
      pid ? null : btn('Пополнить', () => luxPay(x.cabinet), low || (f && f.topup_text) ? 's primary' : 's', 'wallet')); });
}
function luxPick(w, s) {
  const known = ((w.cat && w.cat.locations) || []).some(l => l.code === s.country);
  Object.assign(w.ssh, { lux: { ...s, client: (luxCur(w) || {}).pid }, ip: s.ip, hoster: s.hoster || 'LuxHost', cc: s.country ? (known ? s.country : 'other') : '', other: known ? '' : s.country });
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
    if (r.state === 'ready') { LX.buy = null; toast(`Сервер ${H.n} готов`, r.server.ip); luxLoad(H, true); if (UI.wiz && !UI.wiz.ids && (luxCur(UI.wiz) || {}).n === H.n && (luxCur(UI.wiz) || {}).pid === H.pid && !UI.wiz.ssh.lux) luxPick(UI.wiz, r.server); break; }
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
      h('p', { style: 'margin:0 0 12px' }, `${p.price_text} спишется с ${H.by ? `баланса ${H.by} в` : 'баланса'} ${H.n} (сейчас ${LX.d.balance.text}). Система: ${p.os.name}. Удалить сервер и вернуть деньги через бота нельзя.${H.by ? ` Бот сразу напишет ${H.by} о покупке.` : ''}`),
      h('label', { style: 'display:flex;align-items:center;gap:10px' }, toggle(true, v => { auto = v; }, 'Автопродление'), 'Продлевать автоматически'), err),
    actions: [{ l: 'Отмена' }, { l: `Купить за ${p.price_text}`, cls: 'primary', fn: async (c, b) => {
      b.classList.add('busy'); b.disabled = true; err.textContent = '';
      try { const r = await api('lux/buy', 'POST', { h: H.h, id: p.id, term: p.term, unit: p.unit, price: p.price, currency: p.currency, auto, pid: H.pid }); c(); luxWatch(H, r.tok, `${p.name} · ${p.place}`); }
      catch (e) { err.textContent = e.message; b.classList.remove('busy'); b.disabled = false; }
    } }] });
}
/* выбор источника в мастере: код хостера или '' — любой другой сервер по IP и SSH */
function luxSrc(w, code) {
  if (w.src === 'ssh' && (w.hst || '') === code) return;
  if ((w.hst || '') !== code) Object.assign(w.ssh, { lux: null, ip: '', hoster: '', cc: '', other: '' });
  w.src = 'ssh'; w.hst = code; render();
}
const luxCur = w => w.src === 'ssh' && !w.rebuild ? HOSTERS.find(H => H.h === w.hst) || luxClient(G(w.pid)).find(H => H.code === w.hst) || null : null;
function luxBlock(w) {
  if (w.rebuild) return null;
  const x = w.ssh, H = luxCur(w);
  if (x.lux) return [h('h4', null, 'Сервер ' + (x.lux.hoster || 'LuxHost')), h('div', { class: 'list', style: 'margin-bottom:16px' }, luxRow(x.lux.name || x.lux.ip, [x.lux.place, x.lux.ip].filter(Boolean).join(' · ') + '. Доступ по SSH бот возьмёт у хостера сам.',
    btn('Другой', () => { Object.assign(x, { lux: null, ip: '', hoster: '', cc: '', other: '' }); render(); }, 's')))];
  if (H) return luxShop(w, H);
  const off = isAdmin() ? [] : HOSTERS.filter(H => !hostOn(H));
  return off.length ? h('div', { class: 'chips', style: 'margin-bottom:14px' }, off.map(H => btn(`Серверы в ${H.n}? Подключите`, () => { closeOverlay(); setTimeout(() => go('settings/' + H.set)); }, 's ghost', 'key'))) : null;
}
const luxRow = (t, s, act) => h('div', { class: 'li' }, h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't', style: 'white-space:normal' }, t), h('div', { class: 's', style: 'white-space:normal' }, s)), act);
const luxLand = p => { if (p.country === 'us') return 'США'; try { return new Intl.DisplayNames(['ru'], { type: 'region' }).of(p.country.toUpperCase()); } catch (e) { return p.place; } };
/* страны плитками, как у Bobr Cloud; нажали — ниже тарифы этой страны */
function luxShop(w, H) {
  const LX = lxOf(H);
  if (LX.buy) return h('div', { class: 'notice info', role: 'status' }, h('span', { class: 'i' }, ic('refresh')), h('div', { class: 'grow' }, h('b', null, LX.buy.title), `${LX.buy.note}. Обычно это несколько минут, страницу можно закрыть.`));
  luxLoad(H);
  if (LX.err) return [h('div', { class: 'err', role: 'alert' }, LX.err), h('div', { class: 'chips', style: 'margin:8px 0 16px' }, btn('Повторить', () => { luxLoad(H, true); render(); }, 's'))];
  if (!LX.d) return h('div', { class: 'sk', style: 'height:160px;margin-bottom:16px' });
  const bal = LX.d.balance, free = LX.d.servers.filter(s => !s.busy && s.ip), by = new Map();
  LX.d.products.forEach(p => { const k = p.country || p.place; if (!by.has(k)) by.set(k, []); by.get(k).push(p); });
  const month = p => p.term === 1 && p.unit === 'month', low = ps => [...ps].sort((a, b) => month(b) - month(a) || a.price - b.price)[0];
  const lands = [...by].map(([k, ps]) => ({ k, ps, name: luxLand(ps[0]) })).sort((a, b) => a.name.localeCompare(b.name, 'ru')), at = lands.find(l => l.k === LX.place);
  const cities = at && new Set(at.ps.map(p => p.place)).size > 1;
  const pick = k => { LX.place = LX.place === k ? '' : k; render(); if (LX.place) setTimeout(() => { const el = document.getElementById('lx-plans'); if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' }); }, 60); };
  return [h('div', { class: 'chips', style: 'align-items:center;margin-bottom:16px' }, h('span', { class: 'muted' }, H.by ? `На балансе ${H.by} ` : 'На балансе ', h('b', null, bal.text)), H.by ? null : btn('Пополнить', () => luxPay(H.cab), 's', 'wallet'), btn('Обновить', () => luxLoad(H, true), 's ghost', 'refresh')),
    free.length ? [h('h4', null, 'Свободные серверы'), h('div', { class: 'list', style: 'margin-bottom:20px' }, free.map(s => luxRow(s.name || s.ip, [s.place, s.ip].filter(Boolean).join(' · '), btn('Выбрать', () => luxPick(w, s), 's'))))] : null,
    h('h4', null, 'Страны'), !lands.length ? h('div', { class: 'muted' }, `В ${H.n} сейчас нет подходящих тарифов.`)
      : h('div', { class: 'chips' + (signalOn() ? ' sg-locs' : '') }, lands.map(l => h('button', { type: 'button', class: 'chip', 'aria-pressed': String(l === at), onclick: () => pick(l.k) },
        flag((l.ps[0].country || '').toUpperCase()) ? h('span', { class: 'flag' }, flag(l.ps[0].country.toUpperCase())) : null, h('span', l.name.length > 12 ? { style: 'font-size:13.5px' } : null, l.name), h('span', { class: 's' }, 'от ' + low(l.ps).price_text.replace(' ', '\u00a0'))))),
    at ? h('div', { id: 'lx-plans', style: 'margin-top:20px' }, h('h4', null, 'Тарифы · ' + at.name), h('div', { class: 'list' }, [...at.ps].sort((a, b) => a.price - b.price).map(p => luxRow(p.name,
      [cities ? p.place : '', p.specs, LUX_UNIT(p), bal.currency === p.currency && bal.minor < p.price ? 'не хватает денег на балансе' : ''].filter(Boolean).join(' · '), btn(p.price_text.replace(' ', '\u00a0'), () => luxBuy(H, p), 's primary'))))) : null];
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
const luxJobMine = j => j.lux && !!j.lux_mine;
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

/* пользователь сам решает, пускать ли администратора к своим деньгам; из браузера это не меняется */
function luxShare(H, L, fresh) {
  const save = async on => { try { fresh(await api('lux/share', 'POST', { h: H.h, on })); toast(on ? 'Доступ открыт' : 'Доступ закрыт', on ? 'О каждой трате бот вам напишет' : ''); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); };
  return h('div', { class: 'sheet', style: 'padding:4px 0;margin-bottom:16px' }, switchRow('Доступ администратору к счёту', `Администратор бота сможет тратить ваш баланс ${H.n} на серверы для ваших групп.`, !!L.shared, v => {
    if (!v) return save(false);
    render();
    confirmAct({ title: `Открыть счёт ${H.n}?`, ok: 'Открыть доступ', cls: 'primary', icon: ['wallet', 'warn'],
      text: 'Администратор увидит баланс, сможет покупать и продлевать серверы для ваших групп за ваш счёт, менять автопродление, перезапускать и переустанавливать серверы с нодами. Сам ключ и остальные ваши серверы он не увидит. О тратах бот напишет сразу, закрыть доступ можно в любой момент.', fn: () => save(true) });
  }));
}
/* свой хостер пользователя: ключ, проверка, отключение */
function setLux(H) {
  const k = 'key_' + H.h, st = GD[k] || (GD[k] = { val: '', res: null }), L = D.st[H.st] || {}, LX = lxOf(H);
  const fresh = r => { D.st.lux = r.lux; D.st.turtle = r.turtle; LX.d = null; LX.err = ''; LXM.rows = null; D.rent = {}; D.detail = {}; loadAll(); };
  const go_ = e => busyBtn(e, async () => {
    try {
      if (st.val) { fresh(await api('lux/key', 'POST', { h: H.h, key: st.val })); st.val = ''; toast('Ключ сохранён'); }
      st.res = hostOn(H) ? await api('check/' + H.chk, 'POST') : { ok: false, message: 'Вставьте ключ' };
    } catch (x) { st.res = { ok: false, message: x.message }; }
    render();
  });
  const off = () => confirmAct({ title: `Отключить ${H.n}?`, ok: 'Отключить', cls: 'danger solid', icon: ['key', 'warn'], text: 'Бот забудет ваш ключ и закроет доступ администратору, если вы его давали. Серверы и ноды останутся работать, но срок аренды, продление и перезапуск из бота пропадут.',
    fn: async () => { fresh(await api('lux/key', 'POST', { h: H.h, key: '' })); st.res = null; toast(H.n + ' отключён'); render(); } });
  return h('div', { style: 'max-width:680px' },
    h('p', { class: 'muted', style: 'margin:0 0 14px' }, `Подключите свой аккаунт ${H.n}: бот покажет срок аренды ваших нод, предупредит об оплате, продлит, перезапустит или купит сервер. Деньги списываются только с вашего баланса.`),
    L.set ? luxMoney() : null, L.set ? luxShare(H, L, fresh) : null,
    h('div', { class: 'sheet form', style: 'padding:16px' },
      fld(`Ключ API ${H.n}`, h('input', { class: 'inp mono', type: 'password', 'data-k': H.h + '-key', autocomplete: 'off', value: st.val, placeholder: L.set ? `сохранён ${L.hint} · введите новый, чтобы заменить` : H.h === 'tg' ? 'crp_…' : 'lux_…', oninput: e => { st.val = e.target.value.trim(); } }),
        H.h === 'tg' ? 'Кабинет TurtleGuard → Настройки → API-токены, право «Управление VPS». Токен хранится на сервере бота, с ним можно тратить ваш баланс.' : 'Создаётся в кабинете LuxHost. Если там включён список разрешённых IP, добавьте адрес сервера бота — его подскажет администратор. Ключ хранится на сервере бота, с ним можно тратить ваш баланс.'),
      hostLinks(H, L.set),
      h('div', { class: 'chips', style: 'margin:0;padding:0' }, btn('Сохранить и проверить', go_, 'primary', 'refresh'), L.set ? btn('Отключить', off, 'ghost') : null),
      st.res ? h('div', { class: st.res.ok ? 'ru ok' : 'ru bad', role: 'status', style: 'font-weight:500' }, ic(st.res.ok ? 'check' : 'alert'), h('span', null, st.res.message)) : null));
}

/* администратору: чьи счета открыты и у кого можно попросить доступ */
const LXU = { rows: null, loading: false, err: '' };
function luxUsers() {
  if (!LXU.rows && !LXU.loading && !LXU.err) { LXU.loading = true; api('users/hosters').then(r => { LXU.rows = r.rows; }, e => { LXU.err = e.message; }).then(() => { LXU.loading = false; render(true); }); }
  const again = () => { LXU.rows = null; LXU.err = ''; render(); };
  if (LXU.err) return [h('div', { class: 'section-h' }, h('h2', null, 'Счета у хостеров')), h('div', { class: 'list', style: 'margin-bottom:18px' }, luxRow('Не загрузилось', LXU.err, btn('Повторить', again, 's')))];
  if (!LXU.rows || !LXU.rows.length) return null;
  const ask = x => confirmAct({ title: `Попросить доступ у ${x.label}?`, ok: 'Отправить просьбу', cls: 'primary', icon: ['wallet', 'run'], text: 'Бот напишет, что вы хотите ставить ноды с баланса пользователя, и даст кнопку в настройки. Разрешает и запрещает сам пользователь.',
    fn: async () => { const r = await api(`users/${x.tg_id}/hosters/ask`, 'POST'); toast(r.sent ? 'Просьба отправлена' : 'Сообщение в Telegram не дошло', r.sent ? x.label : 'Просьба осталась в колокольчике пользователя', r.sent ? 'ok' : 'bad'); again(); } });
  return [h('div', { class: 'section-h' }, h('h2', null, 'Счета у хостеров')), h('div', { class: 'list', style: 'margin-bottom:18px' }, LXU.rows.map(x => luxRow(`${x.label} · ${x.name}`,
    !x.shared ? (x.asked ? 'Просьба отправлена, ждём ответа' : 'Доступ не открыт') : x.error || [h('b', null, x.balance), x.days != null ? ` · хватит на ${pl(x.days, 'день', 'дня', 'дней')}` : ''],
    x.shared ? (x.pid ? btn('Поставить ноду', () => openDeploy(x.pid), 's primary', 'plus') : null) : x.asked ? null : btn('Попросить доступ', () => ask(x), 's'))))];
}
