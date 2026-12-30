'use strict';
/* «Защита» и «Роутинг» группы: на первом экране — что включено и где нужно внимание, сами настройки — на страницах.
   Адреса: group/<группа>/protect/<страница>, group/<группа>/hosts/rt-<страница>. */
const PSET = { torrent: ['Торренты', 'shieldX'], hook: ['Вебхук в ваш бот', 'zap'], in: ['Входящий фильтр', 'shield'], out: ['Исходящий фильтр', 'globe'], guard: ['Страж подписок', 'users'], xray: ['Проверка Xray', 'code'], 'tor-log': ['Срабатывания', 'activity'], 'tor-own': ['Не банить эти IP', 'shield'], 'in-own': ['Свои адреса', 'plus'], 'out-own': ['Свои адреса', 'plus'] };
/* страница второго уровня → её родитель */
const subUp = p => /^os-/.test(p || '') ? 'os' : /^tor-/.test(p || '') ? 'torrent' : /^xr-/.test(p || '') ? 'xray' : { 'in-own': 'in', 'out-own': 'out' }[p] || '';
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
function groupProtect(g, page) {
  return h('div', { style: 'max-width:760px' }, /^xr-/.test(page || '') ? xrPage(g.id, page.slice(3)) : IPK[page] ? ptIps(g, page) : page ? { torrent: ptTorrent, 'tor-log': ptTorLog, hook: tbHook, in: ptIn, out: ptOut, guard: ptGuardSet, xray: () => ptXray(g.id) }[page](g) : protectHub(g));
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
    X ? hubGroup('Конфиги', [['code', 'Проверка Xray', X.err ? fail : !X.d ? wait : !X.d.ready && !risky.length ? 'Нужен ключ нейросети' : fresh ? `Не проверены: ${fresh} из ${xp.length}` : 'Все профили проверены', to('xray')]]) : null];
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
