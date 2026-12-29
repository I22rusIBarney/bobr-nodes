'use strict';
/* «Защита» и «Роутинг» группы: на первом экране — что включено и где нужно внимание, сами настройки — на страницах.
   Адреса: group/<группа>/protect/<страница>, group/<группа>/hosts/rt-<страница>. */
const PSET = { torrent: ['Торренты', 'shieldX'], hook: ['Вебхук в ваш бот', 'zap'], in: ['Входящий фильтр', 'shield'], out: ['Исходящий фильтр', 'globe'], guard: ['Страж подписок', 'users'], xray: ['Проверка Xray', 'code'] };
const RSET = { 'rt-tpls': ['Шаблоны', 'layers'], 'rt-sites': ['Свои сайты', 'globe'], 'rt-shield': ['Защита нод', 'shield'], 'rt-where': ['Куда пойдёт сайт', 'route'], 'rt-import': ['Загрузить конфиги', 'box'] };
/* строка списка: [значок, название, что сейчас, куда, {bad, side}] */
const hubRow = ([icon, title, text, fn, o = {}]) => h('button', { type: 'button', class: 'li', 'data-hub': title, onclick: fn }, h('div', { class: 'ic-tile' + (o.bad ? ' ns-bad' : '') }, ic(icon)),
  h('div', { class: 'grow' }, h('div', { class: 't' }, title), text ? h('div', { class: 's' + (o.bad ? ' ns-badt' : '') }, text) : null), o.side ? h('span', { class: 'faint', style: 'font-size:14px;white-space:nowrap' }, o.side) : null, h('span', { class: 'chev' }, ic('chevR')));
const hubGroup = (t, rows) => (rows = rows.filter(Boolean), rows.length ? [h('div', { class: 'ns-g' }, t), h('div', { class: 'list', style: 'margin-bottom:18px' }, rows.map(hubRow))] : null);

/* ═════════ Защита ═════════ */
function ptPlugins(g) {
  const key = 'p' + g.id, st = GD[key];
  const load = () => { GD[key] = { loading: true }; api(`profiles/${g.id}/plugins`).then(r => { GD[key] = { p: r }; }).catch(e => { GD[key] = { err: e.message }; }).then(() => render(true)); };
  if (!st) load();
  const S = GD[key], done = r => { GD[key] = { p: r }; render(); };
  return { S, load, save: async (patch, msg) => { try { done(await api(`profiles/${g.id}/plugins`, 'POST', patch)); toast(msg); } catch (x) { toast('Не получилось', x.message, 'bad'); render(); } },
    preset: async (kind, id, on) => { try { done(await api(`profiles/${g.id}/plugins/preset`, 'POST', { kind, id, on })); toast(on ? 'Список добавлен' : 'Список убран'); } catch (x) { toast('Не получилось', x.message, 'bad'); render(); } } };
}
function ptGuard(g) {
  const key = 'gd' + g.id, st = GD[key];
  if (!st) { GD[key] = { loading: true }; api(`profiles/${g.id}/guard`).then(r => { GD[key] = { a: r }; }).catch(e => { GD[key] = { err: e.message }; }).then(() => render(true)); }
  return GD[key];
}
const ptWait = (S, retry) => S.err ? empty('alert', 'Не загрузилось', S.err, btn('Повторить', retry, 'primary')) : h('div', { class: 'sk', style: 'height:260px' });
const xrRisk = p => (p.res ? p.res.items : []).filter(x => x.level === 'bad' || x.level === 'warn').length;
function groupProtect(g, page) {
  return h('div', { style: 'max-width:760px' }, page ? { torrent: ptTorrent, hook: tbHook, in: ptIn, out: ptOut, guard: ptGuardSet, xray: () => ptXray(g.id) }[page](g) : protectHub(g));
}
function protectHub(g) {
  const { S: PS, save } = ptPlugins(g), GS = ptGuard(g), P = PS.p, A = GS.a, last = (A && A.last) || {}, to = p => () => go(`group/${g.id}/protect/${p}`);
  const X = isAdmin() ? CFG[g.id] || (CFG[g.id] = {}) : null; if (X && !X.d && !X.err) lkWait(X, `profiles/${g.id}/config-check`);
  const hk = P && P.torrent.on ? GD['tb' + g.id] : null, W = hk && hk.w; if (P && P.torrent.on && !hk) tbHook(g);
  const found = (last.found || []).filter(f => !f.calm && !f.ok), crit = found.filter(f => f.level === 'crit').length, warn = found.length - crit;
  const xp = X && X.d ? X.d.profiles.filter(p => p.nodes) : [], risky = xp.filter(xrRisk), fresh = xp.filter(p => !p.res).length;
  const free = P && P.exists && P.bound < P.total, wait = 'Смотрю…', fail = 'Не загрузилось';
  const bind = () => P.foreign.length ? modal({ title: 'У части нод другой плагин', icon: ['layers', 'warn'], body: `${P.foreign.slice(0, 5).join(', ')}${P.foreign.length > 5 ? '…' : ''} — у ноды может быть только один плагин. Заменить на этот?`,
    actions: [{ l: 'Только свободные', fn: c => { c(); save({ bind: false }, 'Привязано'); } }, { l: 'Заменить', cls: 'primary', fn: c => { c(); save({ bind: true }, 'Привязано'); } }] }) : save({ bind: false }, 'Привязано');
  const need = [
    found.length ? ['users', 'Страж подписок', [crit ? `${crit} критично` : '', warn ? `${warn} на заметку` : ''].filter(Boolean).join(' · '), () => go('guard/' + g.id), { bad: 1 }] : null,
    last.error ? ['users', 'Страж не смог проверить', 'Панель не ответила', to('guard'), { bad: 1 }] : null,
    risky.length ? ['code', 'Конфиг Xray', risky.map(p => `${p.name || 'Профиль'}: ${pl(xrRisk(p), 'замечание', 'замечания', 'замечаний')}`).slice(0, 2).join(', ') + (risky.length > 2 ? '…' : ''), to('xray'), { bad: 1 }] : null,
    W && W.last_err ? ['zap', 'Вебхук не доходит', 'Бот повторяет отправку сам', to('hook'), { bad: 1 }] : null,
    free ? ['layers', `Защищены ${P.bound} из ${pl(P.total, 'ноды', 'нод', 'нод')}`, 'Нажмите, чтобы включить на остальных', bind, { bad: 1 }] : null].filter(Boolean);
  const T = P && P.torrent, I = P && P.ingress, E = P && P.egress, off = 'Выключен';
  return [need.length ? hubGroup('Требует внимания', need) : P && A ? h('div', { class: 'sheet hub-ok' }, ic('check'), h('span', null, h('b', null, 'Всё спокойно'), h('small', null, last.at ? `Подписки проверены ${ago(last.at * 1000)}` : 'Подозрительного не видно'))) : null,
    hubGroup('Ноды', [
      ['shieldX', 'Торренты', PS.err ? fail : !P ? wait : T.on ? `Бан на ${durText(T.duration)}` : 'Не блокируются', to('torrent')],
      T && T.on ? ['zap', 'Вебхук в ваш бот', !W ? wait : !W.set ? 'Не настроен' : W.paused ? 'На паузе' : W.sent ? `Отправлено: ${W.sent}` : 'Работает', to('hook')] : null,
      ['shield', 'Входящий фильтр', PS.err ? fail : !P ? wait : I.on ? (I.count ? pl(I.count, 'подсеть закрыта', 'подсети закрыты', 'подсетей закрыто').replace(/^\d+/, n => (+n).toLocaleString('ru-RU')) : 'Включён, но список пуст') : off, to('in'), { bad: P && I.on && !I.count }],
      ['globe', 'Исходящий фильтр', PS.err ? fail : !P ? wait : E.on ? 'Включён' : off, to('out')]]),
    hubGroup('Подписчики', [['users', 'Страж подписок', GS.err ? fail : !A ? wait : !A.on ? off : last.at ? `Следит за ${pl(last.users ?? 0, 'подпиской', 'подписками', 'подписками')}` : 'Первая проверка — в течение часа', to('guard')]]),
    X ? hubGroup('Конфиги', [['code', 'Проверка Xray', X.err ? fail : !X.d ? wait : !X.d.ready ? 'Нужен ключ нейросети' : fresh ? `Не проверены: ${fresh} из ${xp.length}` : 'Все профили проверены', to('xray')]]) : null];
}
function ptTorrent(g) {
  const { S, load, save } = ptPlugins(g); if (!S.p) return ptWait(S, load);
  const T = S.p.torrent, F = S.f1 || (S.f1 = { ignore: (T.ignore_ips || []).join('\n') });
  return [h('div', { class: 'list', style: 'margin-bottom:10px' }, switchRow('Блокировать торренты', 'После первого торрент-пакета нода перестаёт пускать этот IP', T.on, v => save({ torrent: { on: v } }, v ? 'Включено' : 'Выключено'))),
    T.on ? [sheet2(fld('Срок бана', banDuration(T.duration, x => save({ torrent: { duration: x } }, 'Срок бана: ' + durText(x))))),
      sheet2(fld('Не банить эти IP', area(F.ignore, 3, x => { F.ignore = x; }), 'По одному в строке.'), h('div', { class: 'chips' }, btn('Сохранить', () => save({ torrent: { ignore_ips: F.ignore } }, 'Сохранено'), 's'))),
      btn('Кого банило', () => torrentStats(g), '', 'activity')] : null];
}
function ptIn(g) {
  const { S, load, save, preset } = ptPlugins(g); if (!S.p) return ptWait(S, load);
  const I = S.p.ingress, F = S.f2 || (S.f2 = { ig: I.manual.join('\n') });
  return [h('div', { class: 'list', style: 'margin-bottom:18px' }, switchRow('Не отвечать сканерам', I.count ? `Закрыто подсетей: ${I.count.toLocaleString('ru-RU')}` : 'Список пуст — включите готовый ниже', I.on, v => save({ ingress: { on: v } }, v ? 'Включено' : 'Выключено'))),
    h('div', { class: 'ns-g' }, 'Готовые списки'), h('div', { class: 'list', style: 'margin-bottom:10px' }, I.presets.map(x => switchRow(x.title, x.on ? `${x.sub} · ${x.count.toLocaleString('ru-RU')}` : x.sub, x.on, v => preset('ingress', x.id, v)))),
    I.presets.some(x => x.on) ? h('div', { style: 'margin-bottom:18px' }, btn('Обновить списки', e => busyBtn(e, async () => { for (const x of I.presets.filter(y => y.on)) await preset('ingress', x.id, true); }), 's', 'refresh')) : null,
    sheet2(fld('Свои адреса и подсети IPv4', area(F.ig, 3, x => { F.ig = x; }), 'По одному в строке.'), h('div', { class: 'chips' }, btn('Сохранить', () => save({ ingress: { manual: F.ig } }, 'Сохранено'), 's')))];
}
function ptOut(g) {
  const { S, load, save, preset } = ptPlugins(g); if (!S.p) return ptWait(S, load);
  const E = S.p.egress, F = S.f3 || (S.f3 = { ips: E.manual_ips.join('\n'), ports: E.manual_ports.join('\n') });
  return [h('div', { class: 'list', style: 'margin-bottom:18px' }, switchRow('Закрыть лишние направления', 'Взломанный аккаунт не попадёт в частные сети и не начнёт рассылать спам', E.on, v => save({ egress: { on: v } }, v ? 'Включено' : 'Выключено'))),
    h('div', { class: 'ns-g' }, 'Готовые списки'), h('div', { class: 'list', style: 'margin-bottom:18px' }, E.presets.map(x => switchRow(x.title, x.sub, x.on, v => (v && x.id === 'private')
      ? (render(), confirmAct({ title: 'Закрыть частные сети?', icon: ['shield', 'warn'], ok: 'Закрыть', text: 'Если у серверов нод внутренняя сеть провайдера или DNS в этих диапазонах, ноды потеряют связь. На обычных VPS это безопасно.', fn: async () => preset('egress', x.id, true) }))
      : preset('egress', x.id, v)))),
    sheet2(fld('Свои адреса и подсети', area(F.ips, 2, x => { F.ips = x; }), 'IPv4 и IPv6, по одному в строке.'), fld('Свои порты', area(F.ports, 1, x => { F.ports = x; })),
      h('div', { class: 'chips' }, btn('Сохранить', () => save({ egress: { manual_ips: F.ips, manual_ports: F.ports } }, 'Сохранено'), 's')))];
}
/* настройки Стража: главное сразу, пороги и исключения — под заголовками; кого нашёл — в разделе «Страж» */
function ptGuardSet(g) {
  const st = ptGuard(g); if (!st.a) return ptWait(st, () => { delete GD['gd' + g.id]; render(); });
  const a = st.a, last = a.last || {}, found = (last.found || []).filter(f => !f.calm && !f.ok);
  const save = async patch => { try { st.a = await api(`profiles/${g.id}/guard`, 'POST', { ...patch, tz: tzNow() }); toast('Сохранено'); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); };
  if (a.running) guardWatch(g.id, r => { st.a = r; });
  const fold = (k, title, now, ...kids) => h('details', { class: 'sheet hub-fold', open: st['o' + k] || null, ontoggle: e => { st['o' + k] = e.target.open; } }, h('summary', null, h('span', { class: 'grow' }, h('b', null, title), h('small', null, now)), ic('chevD')), h('div', { class: 'form' }, ...kids));
  const signs = [...new Set([...(a.mute || []), ...Object.keys(a.fp || {})])], nets = String(a.nets || '').split('\n').filter(x => x.trim()).length, lim = v => v ? v + ' ГБ' : 'нет';
  return [h('div', { class: 'list', style: 'margin-bottom:10px' }, switchRow('Следить за подписчиками', 'Раз в час ищет раздачу и перепродажу подписки. О подозрительных пишет вам', a.on, v => save({ on: v }))),
    h('div', { class: 'list', style: 'margin-bottom:18px' }, hubRow(['users', found.length ? `Подозрительных: ${found.length}` : 'Подозрительных нет', a.running ? a.running.stage || 'Проверяю…' : last.error ? 'Панель не ответила' : last.at ? `Проверено ${ago(last.at * 1000)}` : 'Ещё не проверял', () => go('guard/' + g.id), { bad: found.length || last.error }])),
    a.on ? [sheet2(fld('Если признак критичный', optSel(a.actions, a.auto, x => save({ auto: x }), 'Автодействие'), 'Бот действует, когда признак повторился в следующей проверке. Давних клиентов без нарушений не трогает.'),
      fld('Куда ограничивать', st.squads ? h('select', { class: 'sel', style: 'width:100%', 'aria-label': 'Ограниченный сквад', onchange: e => save({ squad: e.target.value }) },
        h('option', { value: '', selected: !a.squad || null }, 'сквад не выбран'), st.squads.map(x => h('option', { value: x.uuid, selected: a.squad === x.uuid || null }, x.name)))
        : btn(a.squad ? 'Сквад выбран · сменить' : 'Выбрать сквад', e => busyBtn(e, async () => { try { st.squads = (await api(`profiles/${g.id}/guard/squads`)).squads; } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); }), 's'),
        'Мягкая мера вместо отключения, например сквад с одной нодой. Сутки без признаков — бот вернёт прежние.')),
      fold('lim', 'Пороги', `Трафик за сутки: ${lim(a.day_gb)}`, h('div', { class: 'hint', style: 'margin:0' }, '0 — не смотреть.'),
        h('div', { class: 'row2' }, fld('Трафик за сутки, ГБ', numIn(a.day_gb, x => save({ day_gb: x }))), fld('Больше обычного, раз', numIn(a.spike, x => save({ spike: x })))),
        h('div', { class: 'row2' }, fld('Новых устройств за сутки', numIn(a.burst, x => save({ burst: x })), 'если у подписки нет лимита'), fld('Расход в час, ГБ', numIn(a.hour_gb, x => save({ hour_gb: x })), 'если нет лимита трафика')),
        switchRow('Искать сканеры и госсети', 'Подписку забирают каждый день, а VPN не пользуются' + (a.gov && a.gov.n ? `. Сетей в списке: ${a.gov.n.toLocaleString('ru-RU')}` : ''), a.scout, v => save({ scout: v }))),
      fold('ex', 'Исключения', [nets ? pl(nets, 'своя сеть', 'своих сети', 'своих сетей') : 'своих сетей нет', (a.mute || []).length ? `не учитывается признаков: ${a.mute.length}` : ''].filter(Boolean).join(' · '),
        fld('Свои сети', h('textarea', { class: 'inp mono', rows: '3', spellcheck: 'false', placeholder: '203.0.113.0/24\nrostelecom-office', onchange: e => save({ nets: e.target.value }) }, a.nets || ''), 'IP, подсеть или слово из названия сети, по одному в строке.'),
        fld('Какие подписки проверять', h('input', { class: 'inp mono', value: a.names ?? '', placeholder: 'все', spellcheck: 'false', onchange: e => save({ names: e.target.value.trim() }) }), 'Шаблон имени (регулярное выражение), пусто — все. По умолчанию только подписки бота продаж.'),
        signs.length ? h('div', { class: 'fld' }, h('label', null, 'Признаки, которые ошибаются'), signs.map(k => switchRow(a.signs[k][0].toUpperCase() + a.signs[k].slice(1), (a.fp || {})[k] ? `«Всё в порядке» нажато раз: ${a.fp[k]}` : '', !a.mute.includes(k), v => save({ mute: v ? a.mute.filter(x => x !== k) : [...a.mute, k] })))) : null),
      a.admin ? fold('ai', 'Нейросеть', !a.ai_ready ? 'Нужен ключ в «Подключениях»' : [a.ai ? 'проверяет до сообщения' : '', a.night ? 'итог дня' : ''].filter(Boolean).join(' · ') || 'Выключена',
        switchRow('Писать, только если согласна нейросеть', 'О критичном бот пишет всегда. Имён, TG ID и полных IP нейросеть не видит', a.ai, v => save({ ai: v })),
        switchRow('Итог дня от нейросети', 'В полночь одно сообщение: с кем действовать, а где ложная тревога', a.night, v => save({ night: v }))) : null] : null];
}
/* конфиги Xray: с замечаниями — сверху, непроверенные — списком с кнопкой, профили без нод — свёрнуты */
function ptXray(pid) {
  if (!isAdmin()) return empty('code', 'Только для администратора', '');
  const S = CFG[pid] || (CFG[pid] = {}), url = `profiles/${pid}/config-check`;
  if (!S.d) return lkWait(S, url);
  const d = S.d, LV = { bad: ['bad', 'исправить'], warn: ['warn', 'риск'], info: ['', 'можно лучше'] };
  if (!d.profiles.length) return empty('code', 'Профилей нет', 'В панели пока нет профилей Xray.');
  if (!d.ready) return empty('key', 'Нужен ключ нейросети', 'Она ищет в профиле опасные, нерабочие и заметные для блокировок настройки. Ключи, пароли и пользователи ей не уходят.', btn('Подключить', () => go('settings/connections/ai'), 'primary'));
  const check = p => e => { e.stopPropagation(); return busyBtn(e, async () => { S.busy = p.uuid; render(); try { S.d = await api(url, 'POST', { uuid: p.uuid }); } catch (x) { toast('Не получилось', x.message, 'bad'); } S.busy = ''; render(); }); };
  const again = p => btn(S.busy === p.uuid ? 'Проверяю…' : p.res ? 'Проверить снова' : 'Проверить', check(p), 's', p.res ? 'refresh' : null, { disabled: !!S.busy || null });
  const done = p => { const r = xrRisk(p), bad = p.res.items.some(x => x.level === 'bad');
    return h('details', { class: 'sheet hub-fold', open: (S.open || {})[p.uuid] ?? (r ? true : null), ontoggle: e => { (S.open = S.open || {})[p.uuid] = e.target.open; } },
      h('summary', null, h('span', { class: 'grow' }, h('b', null, p.name || 'Профиль'), h('small', null, [pl(p.nodes, 'нода', 'ноды', 'нод'), ago(p.res.at * 1000), p.res.old ? 'конфиг с тех пор изменился' : ''].filter(Boolean).join(' · '))),
        h('span', { class: 'st ' + (bad ? 'bad' : r ? 'warn' : 'ok') }, r ? pl(r, 'риск', 'риска', 'рисков') : 'чисто'), ic('chevD')),
      h('div', { class: 'form' }, p.res.items.length ? p.res.items.map(x => h('div', { class: 'xr' }, h('div', { style: 'display:flex;gap:10px;justify-content:space-between;align-items:flex-start' }, h('b', null, x.title), h('span', { class: 'st ' + LV[x.level][0], style: 'flex:none' }, LV[x.level][1])),
        h('div', { class: 'muted' }, x.why), x.fix || x.where ? h('details', { class: 'more-opts' }, h('summary', null, 'Как исправить'), h('div', { style: 'display:grid;gap:6px;padding-top:6px' }, x.fix ? h('div', null, x.fix) : null, x.where ? h('div', { class: 'faint mono', style: 'font-size:13px;overflow-wrap:anywhere' }, x.where) : null)) : null))
        : h('div', { class: 'muted' }, p.res.summary || 'Замечаний нет.'), h('div', { class: 'faint', style: 'font-size:13px' }, 'Проверила ' + p.res.who), h('div', null, again(p)))); };
  const todo = p => h('div', { class: 'li' }, h('div', { class: 'grow' }, h('div', { class: 't' }, p.name || 'Профиль'), h('div', { class: 's' }, p.nodes ? pl(p.nodes, 'нода', 'ноды', 'нод') : 'без нод')), again(p));
  const use = d.profiles.filter(p => p.nodes), idle = d.profiles.filter(p => !p.nodes), ready = use.filter(p => p.res).sort((a, b) => xrRisk(b) - xrRisk(a)), fresh = use.filter(p => !p.res);
  return [ready.map(done), fresh.length ? [h('div', { class: 'ns-g', style: 'margin-top:18px' }, 'Не проверены'), h('div', { class: 'list', style: 'margin-bottom:18px' }, fresh.map(todo))] : null,
    idle.length ? h('details', { class: 'more-opts', style: 'margin-bottom:14px' }, h('summary', null, `Профили без нод: ${idle.length}`), h('div', { style: 'margin-top:10px' }, idle.filter(p => p.res).map(done), idle.some(p => !p.res) ? h('div', { class: 'list' }, idle.filter(p => !p.res).map(todo)) : null)) : null,
    h('p', { class: 'faint', style: 'font-size:13px' }, 'Нейросеть только советует, сама ничего не меняет. Ключи, пароли и пользователи ей не уходят.')];
}
