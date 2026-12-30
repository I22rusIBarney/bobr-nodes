'use strict';
/* Страницы «Защиты»: торренты, входящий и исходящий фильтр, свои адреса, проверка Xray. Список и общие части — в app-protect.js. */
/* ── общее: свои адреса (входящий, исходящий фильтр, исключения торрентов) ──
   Пишем адреса — сразу видно, какие новые, какие уже закрыты и чем, где ошибка. Ниже — что уже добавлено. */
const IPK = {
  'in-own': { kind: 'ingress', get: P => P.ingress.manual, set: L => ({ ingress: { manual: L } }), have: 'уже закрыт', none: 'Своих адресов пока нет', ph: '203.0.113.0/24\n198.51.100.7', hint: 'IPv4: адреса и подсети, по одному в строке. Можно вставить любой адрес, чтобы узнать, закрыт ли он.' },
  'out-own': { kind: 'egress', get: P => P.egress.manual_ips, set: L => ({ egress: { manual_ips: L } }), have: 'уже закрыт', none: 'Своих адресов пока нет', ph: '203.0.113.0/24\n2001:db8::/32', hint: 'Адреса и подсети IPv4 и IPv6, по одному в строке. Клиенты через ноду туда не попадут.' },
  'tor-own': { kind: 'torrent', get: P => P.torrent.ignore_ips, set: L => ({ torrent: { ignore_ips: L } }), have: 'уже в исключениях', none: 'Исключений нет', ph: '203.0.113.10', hint: 'Отдельные адреса, по одному в строке. Подсети здесь панель не понимает.' },
};
function ptIps(g, page) {
  const { S, load, save } = ptPlugins(g); if (!S.p) return ptWait(S, load);
  const K = IPK[page], cur = K.get(S.p), D0 = GD['ip' + page + g.id] || (GD['ip' + page + g.id] = { t: '' }), rows = D0.t.trim() ? D0.rows || [] : [], add = rows.filter(r => r.what === 'new').map(r => r.ip);
  const type = v => { D0.t = v; clearTimeout(D0.tm); if (!v.trim()) { D0.rows = null; return render(); }
    const my = D0.n = (D0.n || 0) + 1; D0.tm = setTimeout(async () => { try { const r = await api(`profiles/${g.id}/plugins/look`, 'POST', { kind: K.kind, text: v, manual: K.get(GD['p' + g.id].p) }); if (D0.n === my) { D0.rows = r.rows; D0.err = ''; } } catch (e) { D0.err = e.message; } render(true); }, 350); };
  const put = async (L, said) => { await save(K.set(L), said); return !!(GD['p' + g.id].p && K.get(GD['p' + g.id].p).length === L.length); };
  const say = r => r.what === 'have' ? [K.have + (r.by[0] !== r.ip ? `, входит в ${r.by[0]}` : ''), r.by[1] ? `, «${r.by[1]}»` : ''].join('') : r.what === 'own' ? `внутри ваш сервер ${r.by}, закрывать нельзя` : r.by;
  const other = rows.filter(r => r.what !== 'new');
  return [h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:18px' }, fld('Добавить', h('textarea', { class: 'inp mono', 'data-k': 'ipadd', rows: '3', spellcheck: 'false', autocapitalize: 'none', placeholder: K.ph, oninput: e => type(e.target.value) }, D0.t), rows.length ? null : K.hint),
      D0.err ? h('p', { class: 'muted', style: 'margin:0' }, 'Проверить не вышло: ' + D0.err) : null,
      rows.length ? h('div', { class: 'ip-look', role: 'status' }, add.length ? h('div', { class: 'ok' }, ic('plus'), h('span', null, h('b', null, `Новых: ${add.length}`), add.length <= 3 ? h('small', { class: 'mono' }, add.join(', ')) : null)) : null,
        other.slice(0, 8).map(r => h('div', { class: r.what === 'have' ? '' : 'bad' }, ic(r.what === 'have' ? 'check' : 'alert'), h('span', null, h('b', { class: 'mono' }, r.ip), h('small', null, say(r))))), other.length > 8 ? h('small', { class: 'muted' }, `и ещё ${other.length - 8}`) : null) : null,
      h('div', { class: 'chips' }, btn(add.length ? `Добавить ${add.length}` : 'Добавить', e => busyBtn(e, async () => { if (await put([...cur, ...add], 'Добавлено: ' + add.length)) { D0.t = rows.filter(r => r.what === 'bad' || r.what === 'own').map(r => r.ip).join('\n'); D0.rows = rows.filter(r => r.what === 'bad' || r.what === 'own'); render(); } }), 'primary', 'plus', { disabled: !add.length || null }))),
    h('div', { class: 'ns-g' }, cur.length ? `Уже добавлены: ${cur.length}` : K.none),
    cur.length && !D0.all ? h('div', { class: 'list' }, cur.slice(0, D0.more ? 300 : 8).map(x => h('div', { class: 'li' }, h('div', { class: 'grow' }, h('div', { class: 't mono', style: 'overflow-wrap:anywhere' }, x), page === 'tor-own' && x.includes('/') ? h('div', { class: 's ns-badt' }, 'Подсеть здесь не работает, впишите отдельные адреса') : null), h('button', { type: 'button', class: 'ip-x', 'aria-label': 'Убрать ' + x, onclick: e => busyBtn(e, () => put(cur.filter(y => y !== x), 'Убран ' + x)) }, ic('x'))))) : null,
    D0.all ? h('div', { class: 'sheet form', style: 'padding:16px' }, area(D0.txt, 10, v => { D0.txt = v; }), h('div', { class: 'chips' }, btn('Сохранить', e => busyBtn(e, async () => { await save(K.set(D0.txt), 'Сохранено'); if (GD['p' + g.id].p) D0.all = false; render(); }), 'primary'), btn('Отмена', () => { D0.all = false; render(); }, 's ghost'))) : null,
    cur.length && !D0.all ? h('div', { class: 'chips', style: 'margin-top:10px' }, cur.length > 8 ? btn(D0.more ? 'Свернуть' : `Показать все (${cur.length})`, () => { D0.more = !D0.more; render(); }, 's ghost') : null, btn('Править списком', () => { D0.all = true; D0.txt = cur.join('\n'); render(); }, 's ghost')) : null];
}

/* ── торренты: сколько и когда, кто сейчас в бане, кто чаще всех ── */
const tbDay = t => new Date(t * 1000).toLocaleDateString('ru-RU', { day: 'numeric', month: 'long' }), tbTime = t => new Date(t * 1000).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
const tbHits = n => pl(n, 'срабатывание', 'срабатывания', 'срабатываний');
function tbStats(g, force) {
  const key = 'ts' + g.id; let S = GD[key];
  if (!S || force) { S = GD[key] = { ...(S || {}), loading: true }; api(`profiles/${g.id}/plugins/stats`).then(r => { GD[key] = { d: r, off: Date.now() / 1000 - r.time }; }).catch(e => { GD[key] = { err: e.message }; }).then(() => render(true)); }
  return S;
}
const tbNow = S => Date.now() / 1000 - (S.off || 0);
/* по одной строке на IP: последнее срабатывание, если бан ещё идёт */
const tbBans = S => { const seen = new Set(), now = tbNow(S); return S.d.events.filter(e => e.ip && !seen.has(e.ip) && seen.add(e.ip) && e.till > now); };
const tbUsers = ev => { const m = new Map(); for (const e of ev) { const k = e.user || 'Без имени'; m.has(k) ? m.get(k).push(e) : m.set(k, [e]); } return [...m]; };
const tbFree = (g, e) => btn('Снять', () => confirmAct({ title: 'Снять бан?', ok: 'Снять', text: `${e.ip} снова сможет подключаться ко всем нодам. Скачает ещё торрент — забанит опять.`,
  fn: async () => { await api(`profiles/${g.id}/plugins/unblock`, 'POST', { ip: e.ip }); toast('Бан снят', e.ip); tbStats(g, true); render(); } }), 's');
const tbLeft = s => s < 3600 ? `ещё ${Math.max(1, Math.round(s / 60))} мин` : `ещё ${durText(s >= 86400 ? Math.round(s / 3600) * 3600 : Math.round(s / 60) * 60)}`;
const cfTag = e => e.cf ? h('span', { class: 'tb-cf' }, 'Cloudflare') : null;
/* столбики за две недели; нажали — кто и сколько */
function tbChart(S) {
  const day = d => new Date(d.getFullYear(), d.getMonth(), d.getDate()), t0 = day(new Date(tbNow(S) * 1000)), days = Array.from({ length: 14 }, (_, i) => { const d = new Date(t0); d.setDate(d.getDate() - 13 + i); return { d, ev: [] }; });
  for (const e of S.d.events) { const k = +day(new Date(e.at * 1000)), x = days.find(q => +q.d === k); if (x) x.ev.push(e); }
  const m = Math.max(1, ...days.map(x => x.ev.length)), nm = x => x.d.toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' }).replace('.', ''), out = h('div', { class: 'go-read st-read', 'aria-live': 'polite' });
  if (!days.some(x => x.ev.length)) return null;
  const bars = days.map((x, i) => h('button', { type: 'button', 'aria-label': `${nm(x)}: ${x.ev.length ? tbHits(x.ev.length) : 'не было'}`, onclick: () => show(i) }, x.ev.length ? h('b', null, x.ev.length) : null, h('i', { class: x.ev.length ? '' : 'z', style: x.ev.length ? `height:${Math.max(6, x.ev.length / m * 80)}px` : null })));
  const show = i => { S.day = i; const u = tbUsers(days[i].ev); bars.forEach((b, k) => b.classList.toggle('on', k === i)); out.replaceChildren(h('span', null, nm(days[i])), h('span', null, u.length ? u.slice(0, 2).map(([n, e]) => n + (e.length > 1 ? ` (${e.length})` : '')).join(', ') + (u.length > 2 ? ` и ещё ${u.length - 2}` : '') : 'не было')); };
  let at = S.day ?? 13; if (S.day == null) while (at > 0 && !days[at].ev.length) at--; show(at);
  return [h('div', { class: 'st-bars tb-bars' }, bars), h('div', { class: 'st-ax', 'aria-hidden': 'true' }, h('span', null, nm(days[0])), h('span', null, 'сегодня')), out];
}
function ptTorrent(g) {
  const { S, load, save } = ptPlugins(g); if (!S.p) return ptWait(S, load);
  const T = S.p.torrent, to = p => () => go(`group/${g.id}/protect/${p}`), sw = h('div', { class: 'list', style: 'margin-bottom:14px' }, switchRow('Блокировать торренты', T.on ? `Поймал торрент — нода не пускает этот IP ${durText(T.duration)}` : 'После первого торрент-пакета нода перестаёт пускать этот IP', T.on, v => save({ torrent: { on: v } }, v ? 'Включено' : 'Выключено')));
  if (!T.on) return sw;
  const X = tbStats(g), W = (GD['tb' + g.id] || {}).w; if (!GD['tb' + g.id]) tbHook(g);
  let main = null;
  if (X.err) main = h('div', { class: 'notice', style: 'margin-bottom:14px' }, h('span', { class: 'i' }, ic('alert')), h('div', { class: 'grow' }, h('b', null, 'Срабатывания не загрузились'), X.err), btn('Повторить', () => { tbStats(g, true); render(); }, 's'));
  else if (!X.d) main = h('div', { class: 'sk', style: 'height:240px;margin-bottom:14px' });
  else if (!X.d.total) main = h('div', { class: 'sheet hub-ok' }, ic('check'), h('span', null, h('b', null, 'Торрентов не было'), h('small', null, 'Здесь появится, кого и когда забанило')));
  else { const bans = tbBans(X), us = tbUsers(X.d.events).sort((a, b) => b[1].length - a[1].length), top = us[0] ? us[0][1].length : 1, cf = X.d.events.filter(e => e.cf && e.at > tbNow(X) - 7 * 86400).length;
    main = [h('div', { class: 'sheet go-card st-hero sg-t-near' }, h('div', { class: 'st-n' }, h('b', null, X.d.total.toLocaleString('ru-RU')), h('span', null, plural(X.d.total, 'срабатывание', 'срабатывания', 'срабатываний') + ' за всё время', h('br'), `у ${pl(X.d.users || us.length, 'клиента', 'клиентов', 'клиентов')}`)), tbChart(X)),
      bans.length ? [h('div', { class: 'ns-g' }, `Сейчас в бане: ${bans.length}`), h('div', { class: 'list', style: 'margin-bottom:18px' }, bans.slice(0, 5).map(e => h('div', { class: 'li' }, h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't tb-u' }, e.user || 'Без имени'), h('div', { class: 's' }, h('span', { class: 'mono' }, e.ip), ' ', cfTag(e)), h('div', { class: 's' }, tbLeft(e.till - tbNow(X)))), tbFree(g, e))),
        bans.length > 5 ? h('div', { class: 'li' }, btn(`Ещё ${bans.length - 5}`, to('tor-log'), 's ghost')) : null)] : null,
      cf ? h('div', { class: 'sheet os-att' }, h('div', { class: 'os-h' }, h('span', { class: 'ic-tile ns-bad' }, ic('alert')), h('div', { class: 'grow' }, h('b', null, 'Банит адреса Cloudflare'), h('small', null, `${tbHits(cf)} за неделю`))),
        h('p', { class: 'os-names' }, 'Эти клиенты пришли через CDN, и нода видит не их IP, а общий адрес Cloudflare. Вместе с нарушителем на ноду могут не попасть другие клиенты с CDN. Если жалуются, снимите бан или поставьте срок короче.')) : null,
      us.length ? [h('div', { class: 'ns-g' }, 'Чаще всех'), h('div', { class: 'sheet st-list', style: 'margin-bottom:10px' }, us.slice(0, 3).map(([n, e]) => h('button', { type: 'button', class: 'st-row tb-row sg-t-near', onclick: () => { UI.tbQ = n; go(`group/${g.id}/protect/tor-log`); } }, h('span', { class: 'nm' }, n), h('b', null, e.length), h('i', { 'aria-hidden': 'true' }, h('u', { style: `width:${e.length / top * 100}%` }))))),
        h('div', { class: 'chips', style: 'margin-bottom:18px' }, btn('Все срабатывания', () => { UI.tbQ = ''; go(`group/${g.id}/protect/tor-log`); }, 's', 'activity'))] : null]; }
  const O = GD['to' + g.id] || (GD['to' + g.id] = {});
  return [sw, main, h('div', { class: 'ns-g' }, 'Настройки'),
    h('details', { class: 'sheet hub-fold', open: O.dur || null, ontoggle: e => { O.dur = e.target.open; } }, h('summary', null, h('span', { class: 'grow' }, h('b', null, 'Срок бана'), h('small', null, durText(T.duration))), ic('chevD')), h('div', { style: 'padding-bottom:16px' }, banDuration(T.duration, x => save({ torrent: { duration: x } }, 'Срок бана: ' + durText(x))))),
    h('div', { class: 'list' }, [['shield', 'Не банить эти IP', T.ignore_ips.length ? pl(T.ignore_ips.length, 'адрес', 'адреса', 'адресов') : 'Исключений нет', to('tor-own')],
      ['zap', 'Вебхук в ваш бот', !W ? 'Смотрю…' : !W.set ? 'Не настроен' : W.last_err ? 'Не доходит' : W.paused ? 'На паузе' : 'Работает', to('hook'), { bad: W && W.last_err }]].map(hubRow))];
}
function ptTorLog(g) {
  const X = tbStats(g); if (X.err) return empty('alert', 'Не загрузилось', X.err, btn('Повторить', () => { tbStats(g, true); render(); }, 'primary')); if (!X.d) return h('div', { class: 'sk', style: 'height:260px' });
  if (!X.d.events.length) return empty('check', 'Срабатываний не было', '');
  const q = (UI.tbQ || '').trim().toLowerCase(), by = UI.tbBy || 'user', ev = X.d.events.filter(e => !q || [e.user, e.ip, e.node].some(v => v.toLowerCase().includes(q))), ban = new Set(tbBans(X)), lim = UI.tbN || 20;
  const line = (e, who) => h('div', { class: 'tb-ev' }, h('span', { class: 'tb-t' }, tbTime(e.at)), h('div', { class: 'grow' }, who ? h('b', null, e.user || 'Без имени') : null, h('div', null, h('span', { class: 'mono' }, e.ip || 'без IP'), ' ', cfTag(e)), h('small', null, [e.node, ban.has(e) ? 'в бане ' + tbLeft(e.till - tbNow(X)) : ''].filter(Boolean).join(' · '))), ban.has(e) ? tbFree(g, e) : null);
  const byDay = (L, who) => { const m = new Map(); L.forEach(e => { const d = tbDay(e.at); m.has(d) ? m.get(d).push(e) : m.set(d, [e]); }); return [...m].map(([d, es]) => [h('div', { class: 'tb-d' }, d), es.map(e => line(e, who))]); };
  const more = n => n > lim ? h('div', { class: 'chips', style: 'margin-top:10px' }, btn('Показать ещё', () => { UI.tbN = lim + 30; render(); }, 's ghost')) : null, O = UI.tbO || (UI.tbO = {});
  const us = tbUsers(ev);
  return [h('div', { class: 'toolbar' }, h('label', { class: 'field-s', style: 'flex:1 1 100%;max-width:none' }, ic('search'), h('span', { class: 'sr' }, 'Поиск'), h('input', { class: 'inp', type: 'search', 'data-k': 'tbq', placeholder: 'Клиент, IP или нода', value: UI.tbQ || '', oninput: e => { UI.tbQ = e.target.value; UI.tbN = 20; render(); } })),
      seg([{ v: 'user', l: 'По клиентам' }, { v: 'time', l: 'По времени' }], by, v => { UI.tbBy = v; render(); }, 'Как показать')),
    !ev.length ? empty('search', 'Ничего не нашлось', 'Измените запрос.') : by === 'time' ? [h('div', { class: 'sheet tb-list' }, byDay(ev.slice(0, lim), true)), more(ev.length)]
      : [us.slice(0, lim).map(([n, L]) => h('details', { class: 'sheet hub-fold', open: (O[n] ?? us.length === 1) || null, ontoggle: e => { O[n] = e.target.open; } }, h('summary', null, h('span', { class: 'grow' }, h('b', null, n), h('small', null, `${tbHits(L.length)}, последнее ${ago((L[0].at + (X.off || 0)) * 1000)}`)), ic('chevD')),
          h('div', { style: 'padding-bottom:14px' }, byDay(L.slice(0, O['+' + n] ? 200 : 8)), L.length > 8 ? h('div', { class: 'chips', style: 'margin-top:8px' }, btn(O['+' + n] ? 'Свернуть' : `Ещё ${L.length - 8}`, () => { O['+' + n] = !O['+' + n]; render(); }, 's ghost')) : null, L[0].key ? h('div', { class: 'chips', style: 'margin-top:12px' }, btn('Карточка в «Страже»', () => go(`guard/${g.id}/${L[0].key}`), 's', 'users')) : null))), more(us.length)],
    X.d.total > X.d.events.length ? h('p', { class: 'faint', style: 'font-size:13px' }, `Показаны последние ${X.d.events.length} из ${X.d.total.toLocaleString('ru-RU')}.`) : null];
}

/* ── входящий фильтр: сколько закрыто и чем ── */
function ptIn(g) {
  const { S, load, save, preset } = ptPlugins(g); if (!S.p) return ptWait(S, load);
  const I = S.p.ingress, on = I.presets.filter(x => x.on), num = n => n.toLocaleString('ru-RU'), ICO = { ru: 'radar', classic: 'search', fofa: 'layers', gov: 'shield' };
  return [h('div', { class: 'sheet go-card in-top' }, h('div', { class: 'in-n' }, h('div', { class: 'grow' }, h('b', { class: I.on ? '' : 'off' }, I.on ? num(I.count) : 'Выключен'), h('span', null, I.on ? plural(I.count, 'подсеть', 'подсети', 'подсетей') + ' не достучится до нод' : I.count ? `В списке ${pl(I.count, 'подсеть', 'подсети', 'подсетей')}, но ноды отвечают всем` : 'Включите готовый список ниже')),
      toggle(I.on, v => save({ ingress: { on: v } }, v ? 'Включено' : 'Выключено'), 'Входящий фильтр')),
      h('p', { class: 'muted', style: 'margin:0' }, 'Сканеры и проверяющие не получают от нод ответа, поэтому не видят на них VPN. Клиентам это не мешает.')),
    h('div', { class: 'ns-g', style: 'margin-top:18px' }, 'Кого не пускать'),
    h('div', { class: 'list', style: 'margin-bottom:10px' }, I.presets.map(x => h('div', { class: 'li' }, h('div', { class: 'ic-tile' }, ic(ICO[x.id] || 'shield')), h('div', { class: 'grow' }, h('div', { class: 't' }, x.title), h('div', { class: 's', style: 'white-space:normal' }, x.on ? pl(x.count, 'подсеть', 'подсети', 'подсетей').replace(/^\d+/, num(x.count)) + (x.at ? `, список от ${tbDay(x.at)}` : '') : x.sub[0].toUpperCase() + x.sub.slice(1))),
      toggle(x.on, v => preset('ingress', x.id, v), x.title)))),
    on.length ? h('div', { class: 'chips', style: 'margin-bottom:18px' }, btn('Скачать свежие списки', e => busyBtn(e, async () => { for (const x of on) await preset('ingress', x.id, true); }), 's', 'refresh')) : null,
    h('div', { class: 'list' }, hubRow(['plus', 'Свои адреса', I.manual.length ? pl(I.manual.length, 'адрес или подсеть', 'адреса и подсети', 'адресов и подсетей') : 'Добавить или проверить адрес', () => go(`group/${g.id}/protect/in-own`)]))];
}
function ptOut(g) {
  const { S, load, save, preset } = ptPlugins(g); if (!S.p) return ptWait(S, load);
  const E = S.p.egress, F = S.f3 || (S.f3 = { ports: E.manual_ports.join('\n') }), was = E.manual_ports.join('\n');
  return [h('div', { class: 'list', style: 'margin-bottom:18px' }, switchRow('Закрыть лишние направления', 'Взломанный аккаунт не попадёт в частные сети и не начнёт рассылать спам', E.on, v => save({ egress: { on: v } }, v ? 'Включено' : 'Выключено'))),
    h('div', { class: 'ns-g' }, 'Куда не пускать'), h('div', { class: 'list', style: 'margin-bottom:18px' }, E.presets.map(x => switchRow(x.title, x.sub, x.on, v => (v && x.id === 'private')
      ? (render(), confirmAct({ title: 'Закрыть частные сети?', icon: ['shield', 'warn'], ok: 'Закрыть', text: 'Если у серверов нод внутренняя сеть провайдера или DNS в этих диапазонах, ноды потеряют связь. На обычных VPS это безопасно.', fn: async () => preset('egress', x.id, true) }))
      : preset('egress', x.id, v)))),
    h('div', { class: 'list', style: 'margin-bottom:14px' }, hubRow(['plus', 'Свои адреса', E.manual_ips.length ? pl(E.manual_ips.length, 'адрес или подсеть', 'адреса и подсети', 'адресов и подсетей') : 'Не добавлены', () => go(`group/${g.id}/protect/out-own`)])),
    sheet2(fld('Свои порты', h('input', { class: 'inp mono', 'data-k': 'egp', inputmode: 'numeric', placeholder: '25 465', value: F.ports.replace(/\n/g, ' '), oninput: e => { F.ports = e.target.value.trim().split(/[\s,;]+/).join('\n'); render(); } }), 'Через пробел.'),
      F.ports !== was ? h('div', { class: 'chips' }, btn('Сохранить', e => busyBtn(e, () => save({ egress: { manual_ports: F.ports } }, 'Сохранено')), 'primary s')) : null)];
}

/* ── проверка Xray: что проверено, где риск; профиль — на своей странице ── */
const XR_LV = { bad: ['bad', 'исправить'], warn: ['warn', 'риск'], info: ['', 'можно лучше'] };
const xrItems = p => [...(p.lint || []).map(x => ({ ...x, own: true })), ...(p.res ? p.res.items : [])];
const xrRisk = p => xrItems(p).filter(x => x.level === 'bad' || x.level === 'warn').length;
function xrLoad(pid) { const S = CFG[pid] || (CFG[pid] = {}); return { S, url: `profiles/${pid}/config-check`, wait: S.d ? null : lkWait(S, `profiles/${pid}/config-check`) }; }
async function xrCheck(S, url, uuid) { S.busy = uuid; render(true); try { S.d = await api(url, 'POST', { uuid }); return true; } catch (x) { S.fail = x.message; return false; } finally { S.busy = ''; render(true); } }
/* все подряд: по одному, пока панель открыта; две ошибки подряд — останавливаемся */
async function xrAll(S, url, todo) {
  S.run = { n: todo.length, i: 0 }; let bad = 0; render();
  for (const u of todo) { if (S.run.stop) break; if (await xrCheck(S, url, u)) bad = 0; else if (++bad > 1) { toast('Остановился', S.fail, 'bad'); break; } S.run.i++; }
  S.run = null; render(true);
}
function ptXray(pid) {
  if (!isAdmin()) return empty('code', 'Только для администратора', '');
  const { S, url, wait } = xrLoad(pid); if (wait) return wait;
  const d = S.d, use = d.profiles.filter(p => p.nodes), idle = d.profiles.filter(p => !p.nodes), R = S.run;
  if (!d.profiles.length) return empty('code', 'Профилей нет', 'В панели пока нет профилей Xray.');
  const risky = use.filter(xrRisk).sort((a, b) => xrRisk(b) - xrRisk(a)), clean = use.filter(p => p.res && !xrRisk(p)), fresh = use.filter(p => !p.res), done = use.length - fresh.length, stale = use.filter(p => p.res && p.res.old);
  const open = p => go(`group/${pid}/protect/xr-${p.uuid}`), nodes = p => p.nodes ? pl(p.nodes, 'нода', 'ноды', 'нод') : 'без нод';
  const row = p => { const n = xrRisk(p), bad = xrItems(p).some(x => x.level === 'bad'); return h('button', { type: 'button', class: 'li', onclick: () => open(p) }, h('div', { class: 'ic-tile' + (n ? ' ns-bad' : '') }, ic(n ? 'alert' : p.res ? 'check' : 'code')), h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't' }, p.name || 'Профиль'),
    h('div', { class: 's', style: 'white-space:normal' }, n ? xrItems(p).filter(x => x.level !== 'info')[0].title : [nodes(p), p.res ? ago(p.res.at * 1000) + (p.res.old ? ', с тех пор изменился' : '') : ''].filter(Boolean).join(' · '))), n ? h('span', { class: 'st ' + (bad ? 'bad' : 'warn') }, n) : null, h('span', { class: 'chev' }, ic('chevR'))); };
  const todo = p => h('div', { class: 'li' }, h('button', { type: 'button', class: 'grow tb-row', onclick: () => open(p) }, h('div', { class: 't' }, p.name || 'Профиль'), h('div', { class: 's' }, nodes(p))), d.ready ? btn(S.busy === p.uuid ? 'Проверяю…' : 'Проверить', async () => { if (!await xrCheck(S, url, p.uuid)) toast('Не получилось', S.fail, 'bad'); }, 's', null, { disabled: !!S.busy || null }) : null);
  const list = (t, L, k, n, fn) => L.length ? [h('div', { class: 'ns-g' }, t), h('div', { class: 'list', style: 'margin-bottom:' + (L.length > n ? '10px' : '18px') }, (S[k] ? L : L.slice(0, n)).map(fn)), L.length > n ? h('div', { class: 'chips', style: 'margin-bottom:18px' }, btn(S[k] ? 'Свернуть' : `Ещё ${L.length - n}`, () => { S[k] = !S[k]; render(); }, 's ghost')) : null] : null;
  const cell = p => { const it = xrItems(p); return it.some(x => x.level === 'bad') ? 'b' : xrRisk(p) ? 'w' : p.res ? 'o' : ''; }, left = fresh.length ? fresh : stale;
  return [use.length ? h('div', { class: 'sheet go-card os-top sg-t-ok' }, h('div', { class: 'os-t' }, h('b', null, risky.length ? `Замечания в ${pl(risky.length, 'профиле', 'профилях', 'профилях')}` : fresh.length ? 'Замечаний нет' : 'Всё чисто'), h('span', null, `проверено ${done} из ${use.length}`)),
      h('span', { class: 'mn-bar os-bar', 'aria-hidden': 'true' }, [...use].sort((a, b) => 'bwo'.indexOf(cell(a) || 'z') - 'bwo'.indexOf(cell(b) || 'z') || 0).sort((a, b) => !cell(a) - !cell(b)).map(p => h('i', { class: S.busy === p.uuid ? 'n' : cell(p) }))),
      R ? h('div', { class: 'os-now' }, h('span', { class: 'os-spin', 'aria-hidden': 'true' }), h('div', { class: 'grow' }, h('b', null, (use.find(p => p.uuid === S.busy) || {}).name || 'Проверяю'), h('small', null, `${Math.min(R.i + 1, R.n)} из ${R.n}. Идёт, пока панель открыта`)), btn(R.stop ? 'Останавливаю' : 'Стоп', () => { R.stop = true; render(); }, 's', null, { disabled: R.stop || null }))
        : !d.ready ? [h('p', { class: 'muted', style: 'margin:0' }, 'Теги в правилах бот сверяет сам. Чтобы искать опасные и заметные для блокировок настройки, нужен ключ нейросети.'), h('div', null, btn('Подключить', () => go('settings/connections/ai'), 'primary'))]
        : left.length ? h('div', null, btn(fresh.length ? (done ? `Проверить остальные: ${fresh.length}` : 'Проверить все') : `Перепроверить изменённые: ${stale.length}`, () => confirmAct({ title: `Проверить ${pl(left.length, 'профиль', 'профиля', 'профилей')}?`, ok: 'Проверить', text: `Это ${pl(left.length, 'запрос', 'запроса', 'запросов')} к нейросети на вашем ключе. Ключи, пароли и пользователи ей не уходят, в конфигах ничего не меняется.`, fn: async () => { xrAll(S, url, left.map(p => p.uuid)); } }), 'primary', null, { disabled: !!S.busy || null })) : null) : null,
    list('Требуют внимания', risky, 'aR', 6, row), list('Не проверены', fresh.filter(p => !xrRisk(p)), 'aF', 5, todo), list('Чисто', clean, 'aC', 5, row),
    idle.length ? h('details', { class: 'sheet hub-fold', open: S.oI || null, ontoggle: e => { S.oI = e.target.open; } }, h('summary', null, h('span', { class: 'grow' }, h('b', null, 'Без нод'), h('small', null, `${pl(idle.length, 'профиль', 'профиля', 'профилей')}, на клиентов не влияют`)), ic('chevD')), h('div', { class: 'list', style: 'margin-bottom:16px' }, idle.map(p => p.res || xrRisk(p) ? row(p) : todo(p)))) : null];
}
function xrPage(pid, uuid) {
  if (!isAdmin()) return empty('code', 'Только для администратора', '');
  const { S, url, wait } = xrLoad(pid); if (wait) return wait;
  const p = S.d.profiles.find(x => x.uuid === uuid); if (!p) return empty('code', 'Профиля нет', 'Его удалили в панели.');
  const L = xrItems(p), n = xrRisk(p), copy = v => btn('Скопировать', async () => { try { await navigator.clipboard.writeText(v); toast('Скопировано', v); } catch (e) { toast('Скопируйте вручную', v, 'bad'); } }, 's', 'copy');
  /* различие подсвечиваем: общее начало — обычным, остальное — цветом */
  const diff = (a, b) => { let i = 0; while (i < a.length && a[i] === b[i]) i++; if (i < 3) i = 0; return h('code', null, b.slice(0, i), h('mark', null, b.slice(i))); };
  return [h('p', { class: 'muted', style: 'margin:0 0 14px' }, [p.nodes ? pl(p.nodes, 'нода', 'ноды', 'нод') : 'без нод', p.res ? `${p.res.who}, ${ago(p.res.at * 1000)}` : 'нейросеть ещё не проверяла'].join(' · ')),
    p.res && p.res.old ? h('div', { class: 'notice', style: 'background:var(--warn-soft);margin-bottom:14px' }, h('span', { class: 'i', style: 'color:var(--warn)' }, ic('clock')), h('div', { class: 'grow' }, h('b', null, 'Профиль с тех пор изменился'), 'Замечания нейросети могли устареть.')) : null,
    L.length ? L.map(x => h('div', { class: 'sheet xr-i' }, h('div', { class: 'xr-h' }, h('b', null, x.title), h('span', { class: 'st ' + XR_LV[x.level][0] }, XR_LV[x.level][1])), x.why ? h('p', null, x.why) : null,
        x.now && x.want ? [h('div', { class: 'xr-d sg-t-ok' }, h('div', null, h('small', null, 'Сейчас'), h('code', null, x.now)), h('div', null, h('small', null, x.own ? 'Похоже, нужно' : 'Нужно'), diff(x.now, x.want)))] : null,
        x.fix ? h('p', null, h('b', null, 'Что сделать: '), x.fix) : null, x.where ? h('small', { class: 'xr-w' }, `Где: ${x.where}`) : null, x.want ? copy(x.want) : null))
      : p.res ? h('div', { class: 'sheet hub-ok' }, ic('check'), h('span', null, h('b', null, 'Замечаний нет'), p.res.summary ? h('small', null, p.res.summary) : null)) : h('div', { class: 'sheet hub-ok' }, ic('check'), h('span', null, h('b', null, 'Теги в правилах сходятся'), h('small', null, 'Остальное проверит нейросеть'))),
    S.d.ready ? h('div', { class: 'chips', style: 'margin:16px 0 10px' }, btn(S.busy === uuid ? 'Проверяю…' : p.res ? 'Проверить снова' : 'Проверить нейросетью', async () => { if (!await xrCheck(S, url, uuid)) toast('Не получилось', S.fail, 'bad'); }, 'primary', 'refresh', { disabled: !!S.busy || null })) : null,
    h('p', { class: 'faint', style: 'font-size:13px' }, 'Бот только советует и сам конфиг не меняет.')];
}
