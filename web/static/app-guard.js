'use strict';
/* Раздел «Страж»: подозрительные подписчики по группам, сводка по дням и карточка подписчика — всё, чтобы решить,
   жулик клиент или нет: признаки, устройства, IP подключений с сетями, запросы подписки, трафик, связанные аккаунты. */

const GU = { list: null, grp: {}, card: {}, map: {}, q: {}, found: {}, lvl: {} };
const gbs = b => b == null ? '—' : (b / 2 ** 30).toFixed(b >= 10 * 2 ** 30 ? 0 : 1).replace('.', ',') + ' ГБ';
const tsAgo = t => t ? ago(t * 1000) : '—';
const STATUS_RU = { ACTIVE: 'активен', DISABLED: 'отключён', LIMITED: 'лимит трафика', EXPIRED: 'истёк' };
const TRUST_RU = { new: 'новый клиент', trusted: 'давний, без нарушений' };
const lvlChip = l => h('span', { class: 'st ' + (l === 'crit' ? 'bad' : l === 'warn' ? 'warn' : 'ok') }, l === 'crit' ? 'критично' : l === 'warn' ? 'внимание' : 'чисто');
const netTag = n => n ? h('span', { class: 's', style: 'color:' + (n.own || n.seller ? 'var(--muted)' : n.hosting ? 'var(--air-red)' : 'inherit') },
  n.own ? 'своя нода или вход' : n.seller ? 'сервер продавца' + (n.holder ? ` · ${n.holder}` : '') + ' — за ним клиент' : (n.holder || 'сеть неизвестна') + (n.hosting ? ' · хостинг' : n.relay ? ' · WARP или iCloud Private Relay' : '')) : null;

/* имя в заголовке карточки: нажали — скопировали, чтобы найти клиента в панели */
const guName = (head, name) => { head.querySelector('h1').replaceChildren(h('button', { type: 'button', class: 'h-copy', title: 'Скопировать имя', 'aria-label': `${name} — скопировать имя`, onclick: () => copy(name, 'Логин') }, name, ic('copy'))); return head; };

/* «Проверить сейчас»: проверка идёт в фоне (большая панель — минуты), раздел раз в 3 секунды спрашивает, как дела */
const GW = {};
function guardWatch(pid, apply) {
  if (GW[pid]) return;
  GW[pid] = setTimeout(async () => {
    let r = null;
    try { r = await api(`profiles/${pid}/guard`); } catch (x) { /* сеть моргнула — спросим ещё раз */ }
    delete GW[pid];
    if (r) {
      apply(r); GU.grp[pid] = { a: r, at: Date.now() };
      if (!r.running) {
        GU.list = null; Object.keys(GU.card).filter(k => k.startsWith(pid + '/')).forEach(k => delete GU.card[k]);
        const l = r.last || {};
        l.error ? toast('Проверка не прошла', l.error, 'bad') : toast('Проверено', `${(l.found || []).filter(f => !f.calm).length} подозрительных · подписчиков ${l.users ?? '—'}`);
      }
    }
    render(true);
    if (!r || r.running) guardWatch(pid, apply);
  }, 3000);
}
async function guardStart(pid, apply) {
  try { const r = await api(`profiles/${pid}/guard/check`, 'POST', {}); apply(r); GU.grp[pid] = { a: r, at: Date.now() }; toast('Проверка началась', 'Большая панель проверяется несколько минут — можно уйти со страницы.'); }
  catch (x) { return toast('Не получилось', x.message, 'bad'); }
  render(); guardWatch(pid, apply);
}
const guardRunning = run => h('span', { class: 'chips', style: 'align-items:center;gap:8px' }, h('span', { class: 'spin', 'aria-hidden': 'true' }),
  h('span', { class: 'faint' }, `${run.stage || 'Проверяю'} · ${since(run.started * 1000)}`));

function guardLoad(force) {
  if (!force && GU.list && (GU.list.loading || Date.now() - GU.list.at < 60e3)) return;
  GU.list = { ...(GU.list || {}), loading: true, at: Date.now() };
  api('guard').then(r => { GU.list = { ...r, at: Date.now() }; }).catch(e => { GU.list = { err: e.message, at: Date.now() }; }).then(() => render(true));
}
function guardGroup(pid, force) {
  const st = GU.grp[pid];
  if (!force && st && (st.loading || Date.now() - st.at < 60e3)) return st;
  GU.grp[pid] = { ...(st || {}), loading: true, at: Date.now() };
  api(`profiles/${pid}/guard`).then(r => { GU.grp[pid] = { a: r, at: Date.now() }; }).catch(e => { GU.grp[pid] = { err: e.message, at: Date.now() }; }).then(() => render(true));
  return GU.grp[pid];
}
function guardAct(pid, f, what, after) {
  const T = { revoke: ['Перевыпустить подписку?', 'Старая ссылка и ключи перестанут работать — пользователю нужно будет заново добавить подписку из бота продаж.', 'Перевыпустить', 'primary'],
    disable: ['Отключить пользователя?', 'Пользователь будет отключён в панели Remnawave. Включить обратно можно в самой панели.', 'Отключить', 'danger solid'],
    limit: ['Ограничить подписчика?', 'Бот переведёт его в ограниченный сквад и запомнит прежние. Когда сутки не будет признаков, вернёт сам.', 'Ограничить', 'primary'],
    free: ['Снять ограничение?', 'Подписчику вернутся прежние сквады.', 'Снять', 'primary'],
    ok: ['Всё в порядке?', 'Бот больше не будет писать об этом пользователе — только если появится что-то критичное.', 'Да, всё в порядке', 'primary'] }[what];
  confirmAct({ title: T[0], text: T[1], ok: T[2], cls: T[3], icon: ['shield', what === 'disable' ? 'bad' : what === 'ok' ? 'run' : 'warn'],
    fn: async () => { const r = await api(`profiles/${pid}/guard/users/${encodeURIComponent(f.key)}/${what}`, 'POST', {}); toast(r.msg); if (what === 'ok') f.ok = true; after && after(); render(); } });
}
const actBtns = (pid, f, after) => h('div', { class: 'chips' },
  f.limited ? btn('Снять ограничение', () => guardAct(pid, f, 'free', after), 's') : f.can_limit ? btn('Ограничить', () => guardAct(pid, f, 'limit', after), 's') : null,
  btn('Перевыпустить', () => guardAct(pid, f, 'revoke', after), 's', 'refresh'), btn('Отключить', () => guardAct(pid, f, 'disable', after), 's danger'),
  f.ok ? null : btn('Всё в порядке', () => guardAct(pid, f, 'ok', after), 's'));

/* столбики по дням: сколько подозрительных было в проверках. big — с подписями и чтением по нажатию */
function dailyBars(daily, big) {
  const days = Object.keys(daily || {}).sort().slice(-14);
  if (days.length < 2) return null;
  const of = d => ({ c: daily[d].crit || 0, w: daily[d].warn || 0 }), max = Math.max(1, ...days.map(d => of(d).c + of(d).w)), nm = d => new Date(d + 'T12:00').toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' }).replace('.', '');
  const H = big ? 96 : 40, bar = d => { const { c, w } = of(d); return [w ? h('u', { class: 'w', style: `height:${Math.max(3, w / max * H)}px` }) : null, c ? h('u', { class: 'c', style: `height:${Math.max(3, c / max * H)}px` }) : null, c + w ? null : h('u', { class: 'z' })]; };
  if (!big) return h('div', { class: 'gd-bars', 'aria-hidden': 'true' }, days.map(d => h('i', null, bar(d))));
  const out = h('div', { class: 'go-read st-read', 'aria-live': 'polite' }), cells = days.map((d, i) => h('button', { type: 'button', 'aria-label': `${nm(d)}: критично ${of(d).c}, на заметку ${of(d).w}`, onclick: () => show(i) }, bar(d)));
  const show = i => { const d = days[i], { c, w } = of(d), x = daily[d]; cells.forEach((b, k) => b.classList.toggle('on', k === i));
    out.replaceChildren(h('span', null, nm(d)), h('span', null, [c ? `критично ${c}` : '', w ? `на заметку ${w}` : '', x.revoke ? `перевыпущено ${x.revoke}` : '', x.disable ? `отключено ${x.disable}` : ''].filter(Boolean).join(', ') || 'никого')); };
  show(days.length - 1);
  return h('div', { class: 'sheet go-card sg-t-ok' }, h('div', { class: 'go-h' }, h('h3', null, 'Подозрительные по дням')), h('div', { class: 'gd-leg' }, h('span', null, h('i', { class: 'c' }), 'Критично'), h('span', null, h('i', { class: 'w' }), 'На заметку')),
    h('div', { class: 'gd-bars big' }, cells), h('div', { class: 'st-ax', 'aria-hidden': 'true' }, h('span', null, nm(days[0])), h('span', null, nm(days[days.length - 1]))), out);
}

function vGuard(arg) {
  const [pidS, key] = (arg || '').split('/');
  if (pidS && key) return guardCard(+pidS, key);
  if (pidS) return guardGroupView(+pidS);
  guardLoad();
  const L = GU.list;
  const head = pageH('Страж подписок', 'Кто раздаёт или перепродаёт подписку: серверы вместо приложений, IP подключений больше, чем устройств, хостинги, обход бана, всплески трафика.');
  if (!L || (L.loading && !L.groups)) return [head, h('div', { class: 'sk', style: 'height:240px' })];
  if (L.err) return [head, empty('alert', 'Не загрузилось', L.err, btn('Повторить', () => guardLoad(true), 'primary'))];
  if (!L.groups.length) return [head, empty('layers', 'Групп нет', 'Страж смотрит подписчиков в панелях ваших групп.')];
  return [head, h('div', { class: 'list' }, L.groups.map(g => h('button', { type: 'button', class: 'li', onclick: () => go('guard/' + g.pid), style: 'align-items:flex-start' },
    h('div', { class: 'ic-tile' }, ic('shield')),
    h('div', { class: 'grow', style: 'min-width:0' },
      h('div', { class: 't' }, g.name),
      h('div', { class: 's' }, g.running ? `проверяю: ${g.running.stage || ''}` : !g.on ? 'выключен — включите в группе' : g.error ? 'панель не ответила: ' + g.error
        : g.at ? `проверено ${tsAgo(g.at)} · подписчиков ${g.users ?? '—'} · устройств ${g.devices ?? '—'}` + (g.ips != null ? ` · IP сейчас ${g.ips}` : '') : 'первая проверка — в течение часа'),
      g.on ? dailyBars(g.daily) : null),
    g.crit ? h('span', { class: 'st bad' }, `критично ${g.crit}`) : null, g.warn ? h('span', { class: 'st warn' }, `внимание ${g.warn}`) : null,
    g.on && g.at && !g.crit && !g.warn ? h('span', { class: 'st ok' }, 'чисто') : null,
    h('span', { class: 'chev' }, ic('chevR')))))];
}

const guardFold = (k, title, now, ...kids) => { const O = GU.open || (GU.open = {}); return h('details', { class: 'sheet hub-fold', open: O[k] || null, ontoggle: e => { O[k] = e.target.open; } }, h('summary', null, h('span', { class: 'grow' }, h('b', null, title), h('small', null, now)), ic('chevD')), ...kids); };
/* итог дня от нейросети: последний разбор — сверху, раньшие — свёрнуто */
const ACT_ICON = { disable: '🔴', revoke: '🟠', message: '🟠', watch: '🟡', none: '⚪' };
function nightBlock(pid, a) {
  const nights = a.nights || [];
  if (!a.admin && !nights.length) return null;
  const run = e => busyBtn(e, async () => {
    try { const r = await api(`profiles/${pid}/guard/night`, 'POST', {}); GU.grp[pid] = { a: r, at: Date.now() }; toast('Нейросеть разбирает день', 'Итог придёт в Telegram и появится здесь примерно через минуту.'); setTimeout(() => guardGroup(pid, true), 60e3); }
    catch (x) { toast('Не получилось', x.message, 'bad'); } render(); });
  const n = nights[0], day = d => d.split('-').slice(1).reverse().join('.');
  const users = n ? n.users : [];
  return guardFold(pid + 'n', 'Итог дня от нейросети', n ? `За ${day(n.day)}: ` + (users.length ? pl(users.length, 'клиент', 'клиента', 'клиентов') + ' на разбор' : 'подозрительных не было') : a.night ? 'Первый придёт в полночь' : 'Выключен',
    h('div', null,
      !n ? h('p', { style: 'margin:0 0 10px' }, a.night ? 'Первый итог придёт в ближайшую полночь по времени группы.' : 'Включите «Итог дня от нейросети» в настройках стража группы — или сделайте разбор сейчас.') : null,
      n && n.summary ? h('p', { style: 'margin:0 0 10px' }, n.summary) : null,
      n && !users.length ? h('p', { class: 'faint', style: 'margin:0 0 10px' }, 'За сутки подозрительных не было.') : null,
      users.length ? h('div', { class: 'list', style: 'margin-bottom:10px' }, users.map(u => h('button', { type: 'button', class: 'li', style: 'align-items:flex-start', onclick: () => go(`guard/${pid}/${encodeURIComponent(u.key)}`) },
        h('span', { 'aria-hidden': 'true' }, ACT_ICON[u.action] || '⚪'),
        h('div', { class: 'grow', style: 'min-width:0' },
          h('div', { class: 't' }, u.name + (u.handle ? ` · ${u.handle}` : '')),
          h('div', { class: 's' }, `${(VERDICT[u.verdict] || VERDICT.unclear)[0]} · ${u.confidence}% · совет: ${AI_ACT[u.action] || u.action}`),
          h('div', { class: 's' }, u.why)),
        h('span', { class: 'chev' }, ic('chevR'))))) : null,
      a.admin ? h('div', { class: 'chips' }, a.night_running ? h('span', { class: 'faint' }, 'Нейросеть разбирает…') : btn(n ? 'Разобрать сейчас ещё раз' : 'Сделать итог сейчас', run, 's', 'chart')) : null,
      h('div', { class: 'hint', style: 'margin-top:6px' }, 'Нейросеть не видит имён, TG ID, HWID и полных IP и может ошибаться: решение за вами.')));
}

/* ключ, по которому магазин забирает выводы стража этой группы (только чтение) */
function extBlock(pid, a) {
  const put = async m => { const r = await api(`profiles/${pid}/guard/ext`, m, m === 'POST' ? {} : undefined); guardGroup(pid, true); return r; };
  const make = e => busyBtn(e, async () => { try { GU.ext = { pid, ...await put('POST') }; } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); });
  const off = () => confirmAct({ title: 'Отключить магазин?', text: 'Ключ перестанет работать, магазин больше не увидит выводы стража.', ok: 'Отключить', cls: 'danger', icon: ['shield', 'bad'],
    fn: async () => { await put('DELETE'); GU.ext = null; render(); } });
  const x = GU.ext && GU.ext.pid === pid ? GU.ext : null;
  return guardFold(pid + 'x', 'Для магазина', a.ext ? (a.ext.used ? `Подключён, заходил ${ago(a.ext.used * 1000)}` : 'Код создан, магазин не подключался') : 'Показывать выводы в карточке клиента',
    h('div', null,
      h('p', { style: 'margin:0 0 10px' }, 'Магазин покажет выводы стража в карточке клиента. Ключ даёт только чтение и только этой группы.'),
      x ? h('div', null,
        h('p', { style: 'margin:0 0 8px' }, 'В коде сразу и адрес, и ключ. Скопируйте его сейчас, второй раз не покажем, и вставьте в магазине: «Безопасность» → «Страж подписок».'),
        h('div', { class: 'chips', style: 'margin-bottom:10px' }, btn('Скопировать код', () => copy(x.code, 'Код'), 's primary')),
        h('p', { class: 'faint', style: 'margin:0 0 10px;overflow-wrap:anywhere' }, 'Адрес: ' + x.url)) : null,
      a.ext && !x ? h('p', { class: 'faint', style: 'margin:0 0 10px' }, a.ext.used ? `Магазин подключён, заходил ${ago(a.ext.used * 1000)}` : 'Код создан, магазин ещё не подключался') : null,
      h('div', { class: 'chips' }, x ? null : btn(a.ext ? 'Создать новый код' : 'Создать код', make, 's'), a.ext ? btn('Отключить', off, 's danger') : null)));
}

function guardGroupView(pid) {
  const g = groups().find(p => p.id === pid);
  const back = h('button', { type: 'button', class: 'back', onclick: () => go('guard') }, ic('chevL'), 'Страж');
  if (!g) return [back, empty('layers', 'Группа не найдена', 'Возможно, её удалили или у вас нет к ней доступа.')];
  const st = guardGroup(pid);
  guardLoad();  // сводка по дням — из общего списка
  if (!st.a) return [back, pageH(g.name), st.err ? empty('alert', 'Не загрузилось', st.err, btn('Повторить', () => guardGroup(pid, true), 'primary')) : h('div', { class: 'sk', style: 'height:300px' })];
  const a = st.a, last = a.last || {}, lvl = GU.lvl[pid] || 'all', q = GU.q[pid] || '';
  const check = () => guardStart(pid, r => { st.a = r; });
  if (a.running) guardWatch(pid, r => { st.a = r; });
  const calm = (last.found || []).filter(f => f.calm), odd = (last.found || []).filter(f => !f.calm);
  const found = lvl === 'calm' ? calm : odd.filter(f => lvl === 'all' || f.level === lvl);
  const search = async v => { GU.q[pid] = v; if (v.trim().length < 2) { GU.found[pid] = null; return render(); }
    try { GU.found[pid] = (await api(`profiles/${pid}/guard/users?q=${encodeURIComponent(v.trim())}`)).users; } catch (x) { GU.found[pid] = []; } render(); };
  const crit = odd.filter(f => f.level === 'crit').length, warn = odd.filter(f => f.level === 'warn').length;
  return [back,
    pageH(g.name, last.at ? `Последняя проверка ${tsAgo(last.at)}` : 'Ещё не проверяли', [a.running ? guardRunning(a.running) : btn('Проверить сейчас', check, '', 'radar'), btn('Настройки', () => { go('group/' + pid + '/protect/guard'); }, '', 'sliders')]),
    !a.on ? h('div', { class: 'notice', style: 'background:var(--warn-soft);margin-bottom:14px' }, h('span', { class: 'i', style: 'color:var(--warn)' }, ic('alert')),
      h('div', null, h('b', null, 'Страж в этой группе выключен'), 'Сам по расписанию не проверяет и не пишет. Включите в настройках группы — или проверьте разово кнопкой выше.')) : null,
    last.error ? h('div', { class: 'err', role: 'alert', style: 'margin-bottom:10px' }, 'Панель не ответила: ' + last.error) : null,
    last.conn_err ? h('div', { class: 'hint', style: 'margin-bottom:10px' }, 'IP подключений ноды не отдали (нужна панель 2.7+): ' + last.conn_err) : null,
    last.dev_err ? h('div', { class: 'hint', style: 'margin-bottom:10px' }, 'Список устройств панель не отдала: ' + last.dev_err) : null,
    h('div', { class: 'chips', style: 'margin-bottom:10px;align-items:center' },
      seg([{ v: 'all', l: 'Все' }, { v: 'crit', l: 'Критично' }, { v: 'warn', l: 'Внимание' }, ...(calm.length ? [{ v: 'calm', l: `В норме по ИИ · ${calm.length}` }] : [])], lvl, v => { GU.lvl[pid] = v; render(); }, 'Уровень'),
      h('input', { class: 'inp', type: 'search', 'data-k': 'guard-q' + pid, placeholder: 'Найти подписчика: имя или TG ID', value: q, style: 'flex:1;min-width:180px', oninput: e => search(e.target.value) })),
    GU.found[pid] ? h('div', { class: 'list', style: 'margin-bottom:16px' }, GU.found[pid].length ? GU.found[pid].map(u => h('button', { type: 'button', class: 'li', onclick: () => go(`guard/${pid}/${encodeURIComponent(u.key)}`) },
      h('div', { class: 'grow' }, h('div', { class: 't' }, u.name), h('div', { class: 's' }, (STATUS_RU[u.status] || u.status || '') + (u.handle ? ` · ${u.handle}` : '') + (u.tg ? ` · TG ${u.tg}` : '') + (u.checked === false ? ' · не проверяется: системная или не по шаблону' : ''))), h('span', { class: 'chev' }, ic('chevR'))))
      : h('div', { class: 'li' }, h('span', { class: 'faint' }, 'Никого не нашлось в последней проверке'))) : null,
    found.length ? h('div', { class: 'list' }, found.map(f => h('button', { type: 'button', class: 'li', style: 'align-items:flex-start', onclick: () => go(`guard/${pid}/${encodeURIComponent(f.key)}`) },
      h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't' }, f.name + (f.ok ? ' · «всё в порядке»' : '')),
        h('div', { style: 'overflow-wrap:anywhere;margin-top:2px' }, (f.reasons[0] || '') + (f.reasons.length > 1 ? ` и ещё ${f.reasons.length - 1}` : '')),
        h('div', { class: 's' }, [f.limit ? `${f.devices} из ${pl(f.limit, 'устройства', 'устройств', 'устройств')}` : pl(f.devices, 'устройство', 'устройства', 'устройств'), f.ips ? `${f.ips} IP сейчас` : '', TRUST_RU[f.trust] || ''].filter(Boolean).join(' · '))),
      lvlChip(f.level))))
      : last.at ? empty('shield', lvl === 'all' ? 'Подозрительных нет' : 'Таких нет', 'Бот напишет, если кто-то начнёт раздавать или перепродавать подписку.') : null,
    h('div', { style: 'height:18px' }),
    (a.limited || []).length ? section('Сейчас ограничены', h('div', { class: 'list', style: 'margin-bottom:18px' }, a.limited.map(x => h('div', { class: 'li' },
      h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't' }, x.name), h('div', { class: 's' }, `${ago(x.at * 1000)} · чистых проверок ${x.clean} из 24`)),
      btn('Снять', () => guardAct(pid, x, 'free', () => guardGroup(pid, true)), 's'))))) : null,
    dailyBars((GU.list && (GU.list.groups || []).find(x => x.pid === pid) || {}).daily, true),
    last.users != null ? h('div', { class: 'sheet go-card' }, h('div', { class: 'st-facts four' }, [[last.users, 'подписчиков'], [last.online, 'сейчас в сети'], [last.devices, 'устройств'], [last.ips, 'IP сейчас']].map(([v, l]) => h('div', null, h('b', null, v == null ? '—' : v.toLocaleString('ru-RU')), h('span', null, l))))) : null,
    nightBlock(pid, a),
    extBlock(pid, a)];
}

const VERDICT = { honest: ['честный клиент', 'ok'], family: ['семья или друзья', 'ok'], sharing: ['пользуется сверх лимита', 'warn'], traffic: ['аномальный трафик', 'warn'], reselling: ['перепродаёт подписку', 'bad'],
  relay: ['сервер-посредник', 'bad'], evasion: ['обход бана', 'bad'], unclear: ['неясно', ''] };
const AI_ACT = { none: 'ничего не делать', watch: 'понаблюдать', message: 'написать клиенту', revoke: 'перевыпустить подписку', disable: 'отключить' };
function aiBlock(pid, key, d) {
  const ask = (e, force) => busyBtn(e, async () => {
    try { d.ai = await api(`profiles/${pid}/guard/users/${encodeURIComponent(key)}/ai`, 'POST', { force: !!force }); } catch (x) { toast('Нейросеть не ответила', x.message, 'bad'); }
    render(); });
  const a = d.ai;
  if (!a) return h('div', { class: 'sheet', style: 'padding:14px 16px' },
    h('p', { style: 'margin:0 0 10px' }, 'Нейросеть посмотрит на всё, что есть в карточке, и скажет, похоже ли это на семью, раздачу, перепродажу или посредника. Имя, TG ID, HWID и полные IP ей не отправляются.'),
    btn('Разобрать', e => ask(e), 'primary', 'chart'));
  const V = VERDICT[a.verdict] || VERDICT.unclear, list = (t, xs) => xs && xs.length ? [h('div', { class: 's', style: 'margin-top:10px' }, h('b', null, t)), xs.map(x => h('div', { class: 's' }, '• ' + x))] : null;
  return h('div', { class: 'sheet', style: 'padding:14px 16px' },
    h('div', { class: 'chips', style: 'align-items:center' }, h('span', { class: 'st ' + V[1] }, V[0]), h('span', { class: 'faint' }, `уверенность ${a.confidence}% · совет: ${AI_ACT[a.action] || a.action}` + (a.night ? ' · из итога дня' : ''))),
    a.summary ? h('p', { style: 'margin:10px 0 0' }, a.summary) : null,
    list('На чём основан вывод', a.evidence), list('В пользу клиента', a.doubts), list('Проверьте руками', a.check),
    h('div', { style: 'margin-top:12px' }, btn('Разобрать заново', e => ask(e, true), 's', 'refresh')),
    h('div', { class: 'hint', style: 'margin-top:6px' }, 'Нейросеть может ошибаться: решение — за вами.'));
}
/* города, из которых подключался клиент: та же карта, что в «Пользователях»; нажали на город — его адреса */
function guardPlaces(g, ck, d) {
  const S = GU.map[ck] || (GU.map[ck] = {}); S.d = { points: d.places }; S.dh = d.places.map(p => p.id).join('|');
  S.pick = items => { S.sel = { ids: items.map(p => p.id) }; render(); };
  const geo = d.geo || {}, load = geo.state === 'loading';
  if (!d.places.length) return h('div', { class: 'sheet', style: 'padding:14px 16px' },
    geo.state === 'off' ? 'Карта на этом сервере недоступна.' : load ? 'Скачиваю базу городов (около 60 МБ) — карта появится через пару минут.'
    : geo.state === 'ok' ? 'Адресов, по которым можно узнать город, пока нет.'
    : ['Чтобы показать города, боту нужна база адресов: около 60 МБ, на диске — до 700 МБ.' + (geo.error ? ` Прошлый раз не вышло: ${geo.error}.` : ''),
      h('div', { style: 'margin-top:10px' }, btn('Скачать базу', e => busyBtn(e, async () => { try { await api(`profiles/${g.id}/guard/geo`, 'POST', {}); toast('Скачиваю базу городов', 'Пара минут'); GU.card[ck].at = 0; } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); }), 's', 'globe'))]);
  const sel = S.sel && d.places.filter(p => S.sel.ids.includes(p.id)), list = sel && sel.length ? sel : d.places;
  return [umMap(g, S),
    sel && sel.length ? h('div', { class: 'chips', style: 'margin:10px 0 0;align-items:center' }, h('b', null, sel.map(p => p.city || p.country).join(', ')), btn('Все города', () => { S.sel = null; render(); }, 's ghost')) : null,
    h('div', { class: 'list', style: 'margin-top:10px' }, list.slice(0, S.all || sel ? 60 : 6).map(p => h('div', { class: 'li', style: 'align-items:flex-start' },
      h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't' }, umFlag(p.cc) + (p.city || 'город неизвестен') + (p.country ? `, ${p.country}` : '')),
        p.ips.slice(0, sel ? 40 : 3).map(x => h('div', { class: 's', style: 'white-space:normal;overflow-wrap:anywhere' }, h('span', { class: 'mono' }, x.ip), [x.holder, x.kinds.join(', '), x.live ? 'сейчас' : x.last ? ago(x.last * 1000) : ''].filter(Boolean).map(t => ' · ' + t).join(''))),
        !sel && p.ips.length > 3 ? h('div', { class: 's' }, `и ещё ${p.ips.length - 3} — нажмите на город на карте`) : null),
      h('span', { class: 'st ' + (p.live ? 'ok' : '') }, p.live ? 'сейчас' : 'раньше')))),
    !sel && !S.all && d.places.length > 6 ? h('div', { style: 'margin-top:8px' }, btn(`Показать все города: ${d.places.length}`, () => { S.all = true; render(); }, 's')) : null,
    h('div', { class: 'hint', style: 'margin-top:8px' }, 'Кружок стоит в центре города, а не у дома: по IP видно только город, и тот приблизительно. Мобильный оператор часто выпускает в интернет из другого.' + (d.places_lost ? ` Не на карте: ${d.places_lost} — свои ноды, WARP или место неизвестно.` : '')
      + (d.past ? '' : ' Здесь только последние сутки. Включите «Пользователи на карте» в группе — будет видно и прошлые дни.'))];
}
/* Трафик клиента: 30 дней, последние сутки между проверками и ноды. Нажали или провели по столбикам — над ними цифры этого дня */
const DM = s => s.slice(5).split('-').reverse().join('.');
const times = x => (x >= 10 ? String(Math.round(x)) : x.toFixed(1).replace('.', ',').replace(',0', '')) + '×';
function barPick(S, k, n, label, bars) {
  const at = e => { const b = box.getBoundingClientRect(), i = Math.max(0, Math.min(n - 1, Math.floor((e.clientX - b.left) / b.width * n))); if (S[k] !== i) { S[k] = i; show(); } };
  const out = h('div', { class: 'ut-read', 'aria-live': 'polite' });
  const show = () => { out.replaceChildren(...label(S[k])); [...box.querySelectorAll('.ut-b')].forEach((x, i) => x.classList.toggle('on', i === S[k])); };
  const box = h('div', { class: 'ut-plot', tabindex: '0', role: 'slider', 'aria-label': k === 'day' ? 'День' : 'Промежуток', 'aria-valuemin': '0', 'aria-valuemax': String(n - 1),
    onpointerdown: at, onpointermove: e => { if (e.pointerType === 'mouse' || e.buttons) at(e); },
    onkeydown: e => { const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (d) { e.preventDefault(); S[k] = Math.max(0, Math.min(n - 1, S[k] + d)); show(); } } }, bars);
  if (S[k] == null || S[k] >= n) S[k] = n - 1;
  show();
  return [out, box];
}
const GUT = {};
function guardTraffic(ck, m) {
  const S = GUT[ck] || (GUT[ck] = {}), st = m.story || {}, D30 = m.days, tone = st.tone || '';
  if (!D30.length) return h('div', { class: 'sheet', style: 'padding:14px 16px' }, 'Расхода пока не видно: бот только начал его записывать.');
  const top = Math.max(1, ...D30.map(d => d.bytes)), u = st.usual, spike = new Set(st.spikes || []);
  const canZoom = u && top > 8 * u, max = canZoom && S.zoom ? Math.max(3 * u, 1) : top;
  const bar = (b, cls, mx) => h('div', { class: 'ut-b' }, h('i', { class: cls + (b > mx * 1.001 ? ' cut' : ''), style: `height:${b ? Math.max(2, Math.min(100, b / mx * 100)) : 0}%` }));
  const last = D30.length - 1;
  const days = barPick(S, 'day', D30.length, i => { const d = D30[i];
    return [h('b', null, gbs(d.bytes)), h('span', null, (i === last ? 'сегодня' : DM(d.day)) + (u && d.bytes ? ` · ${times(d.bytes / u)} от обычного` : '')),
      h('span', { class: 'ut-n' }, d.nodes.length ? d.nodes.slice(0, 3).map(n => `${n[0]} ${gbs(n[2])}`).join(', ') : '')]; },
    [D30.map((d, i) => bar(d.bytes, spike.has(d.day) ? 'hot' : i === last ? 'now' : '', max)),
      u && u <= max ? h('span', { class: 'ut-line', style: `bottom:${u / max * 100}%` }) : null]);
  const key = (cls, t) => h('span', null, h('i', { class: cls }), t);
  const steps = m.steps || [], hm = t => new Date(t * 1000).toLocaleTimeString('ru', { hour: '2-digit', minute: '2-digit' });
  const smax = Math.max(1, ...steps.map(s => s.bytes || 0)), nmax = m.nodes.length ? m.nodes[0].bytes : 1;
  if (S.st == null && steps.length) S.st = steps.findIndex(s => (s.bytes || 0) === (Math.max(...steps.map(x => x.bytes || 0))));   // сразу показываем самый большой промежуток
  return [
    h('div', { class: 'sheet ut' },
      h('div', { class: 'ut-top' }, h('b', { style: 'color:' + (tone === 'warn' ? 'var(--warn)' : tone === 'ok' ? 'var(--ok)' : 'inherit') }, st.title), h('div', null, st.text), st.via ? h('div', { class: 's' }, st.via) : null),
      h('div', { class: 'ut-k' }, [[gbs(st.today), 'сегодня'], [u ? gbs(u) : '—', 'обычный день'], [gbs(top), 'самый большой'], [gbs(st.total), m.source === 'panel' ? 'за 30 дней' : `за ${pl(D30.length, 'день', 'дня', 'дней')}`]]
        .map(([v, l]) => h('div', null, h('b', null, v), h('span', null, l)))),
      h('div', { class: 'ut-h' }, h('b', null, 'По дням'), canZoom ? btn(S.zoom ? 'Весь график' : 'Крупнее обычные дни', () => { S.zoom = !S.zoom; render(); }, 's') : null),
      days, h('div', { class: 'axis-x' }, h('span', null, DM(D30[0].day)), h('span', null, 'сегодня')),
      h('div', { class: 'ut-leg' }, spike.size ? key('hot', 'всплеск: в 5 раз больше обычного') : null, key('now', 'сегодня, день ещё идёт'), u ? key('line', 'обычный день') : null, canZoom && S.zoom ? h('span', null, 'Столбик со срезанным верхом выше графика') : null),
      m.loading ? h('div', { class: 'hint' }, 'Панель ещё считает месяц — пока показаны дни, которые записал бот.') : m.source === 'bot' ? h('div', { class: 'hint' }, 'Панель не отдала расход по дням — показаны дни, которые записал бот.') : null,
      steps.length ? [h('div', { class: 'ut-h' }, h('b', null, 'Последние сутки')),
        barPick(S, 'st', steps.length, i => { const s = steps[i], min = Math.round((s.to - s.from) / 60);
          return s.bytes == null ? [h('b', null, 'нет данных'), h('span', null, `${hm(s.from)}–${hm(s.to)}: бот не проверял`)] : [h('b', null, gbs(s.bytes)), h('span', null, `${hm(s.from)}–${hm(s.to)}, за ${min} мин`), h('span', { class: 'ut-n' }, s.bytes ? `в среднем ${Math.max(1, Math.round(s.bytes * 8 / (s.to - s.from) / 1e6))} Мбит/с` : '')]; },
          steps.map((s, i) => bar(s.bytes || 0, s.bytes == null ? '' : i === steps.length - 1 ? 'now' : '', smax))),
        h('div', { class: 'axis-x' }, h('span', null, hm(steps[0].from)), h('span', null, hm(steps[steps.length - 1].to))),
        h('div', { class: 'hint' }, 'У людей ночью трафик почти пропадает. Ровный круглые сутки — так качает сервер или раздача.')] : null),
    m.nodes.length ? h('div', { class: 'sheet ut', style: 'margin-top:10px' }, h('div', { class: 'ut-h', style: 'margin-top:0' }, h('b', null, 'Через какие ноды, 30 дней')),
      m.nodes.slice(0, S.all ? 60 : 5).map(n => h('div', { class: 'ut-node' }, h('span', null, umFlag(n.cc) + n.name), h('span', { class: 'num' }, `${gbs(n.bytes)} · ${Math.round(n.bytes / Math.max(1, st.total) * 100)}%`), h('i', null, h('i', { style: `width:${Math.max(1, n.bytes / nmax * 100)}%` })))),
      m.nodes.length > 5 && !S.all ? btn(`Все ноды: ${m.nodes.length}`, () => { S.all = true; render(); }, 's') : null) : null,
    h('details', { class: 'ut-all', open: S.table || null, ontoggle: e => { S.table = e.target.open; } }, h('summary', null, 'Все дни числами'),
      h('div', { class: 'list' }, [...D30].reverse().map((d, i) => h('div', { class: 'li', style: 'align-items:flex-start' }, h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't' }, i ? DM(d.day) : 'Сегодня'),
        d.nodes.length ? h('div', { class: 's', style: 'white-space:normal' }, d.nodes.map(n => `${n[0]} ${gbs(n[2])}`).join(', ')) : null), h('span', { class: 'num', style: spike.has(d.day) ? 'font-weight:700;color:var(--warn)' : '' }, gbs(d.bytes))))),
      m.source === 'panel' ? h('div', { class: 'hint', style: 'margin-top:6px' }, 'Дни считает панель по UTC: новый начинается в 03:00 по Москве.') : null)];
}
/* Характер трафика: на что похоже то, что делал клиент. Списка сайтов нет ни здесь, ни на ноде */
const FLW = {};
function flowAsk(pid, ck, n, on) {
  const run = async () => { await api(`profiles/${pid}/nodes/${n.uuid}/flow`, 'POST', { on }); toast(on ? 'Включено' : 'Выключено', on ? 'Первые числа появятся через пару минут' : ''); Object.keys(FLW).forEach(k => delete FLW[k]); render(); };
  confirmAct(on ? { title: `Считать на ${n.name}?`, icon: ['chart', 'run'], ok: 'Включить', fn: run, text: h('div', null,
      h('p', { style: 'margin:0 0 8px' }, 'На ноду встанет небольшая служба. Она посчитает подключения всех клиентов этой ноды и сутки будет хранить только числа: сколько подключений и разных адресов, TCP или UDP, какие порты.'),
      h('p', { style: 'margin:0 0 8px' }, 'Сайты не сохраняются. Сейчас Xray сам пишет их в журнал на ноде — служба будет стирать их оттуда каждые полминуты.'),
      h('p', { style: 'margin:0' }, 'Xray не перезапускается, связь у клиентов не прервётся. Упомяните об учёте в правилах для клиентов.')) }
    : { title: `Не считать на ${n.name}?`, icon: ['chart', 'warn'], ok: 'Выключить', fn: run, text: 'Служба и накопленные числа удалятся с ноды. Xray снова будет хранить последние подключения с адресами в своём журнале, до 10 МБ.' });
}
function guardFlow(pid, key, ck) {
  const S = FLW[ck] || (FLW[ck] = {});
  if (!S.load && Date.now() - (S.at || 0) > 60e3) { S.load = true; S.at = Date.now();
    api(`profiles/${pid}/guard/users/${encodeURIComponent(key)}/flow`).then(r => { S.d = r; S.err = ''; }).catch(e => { S.err = e.message; }).then(() => { S.load = false; render(true); }); }
  const d = S.d;
  if (!d) return h('div', { class: 'sheet', style: 'padding:14px 16px' }, S.err || 'Спрашиваю ноды…');
  const pick = () => { const list = [...d.pick].sort((a, b) => b.exit - a.exit || a.name.localeCompare(b.name));
    const m = modal({ title: 'На какой ноде считать', icon: ['chart', 'run'], body: h('div', { class: 'list', style: 'max-height:55vh;overflow:auto' }, list.map(n => h('button', { type: 'button', class: 'li', onclick: () => { if (m && m.close) m.close(); else if (typeof m === 'function') m(); flowAsk(pid, ck, n, true); } },
      h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't' }, n.name), n.exit ? h('div', { class: 's' }, 'через неё идут серверы продавца') : null), h('span', { class: 'chev' }, ic('chevR'))))), actions: [{ l: 'Отмена' }] }); };
  const add = d.pick.length ? btn(d.nodes.length ? 'Добавить ноду' : 'Выбрать ноду', pick, d.nodes.length ? 's' : 'primary', d.nodes.length ? 'plus' : 'chart') : null;
  if (!d.nodes.length) return h('div', { class: 'sheet', style: 'padding:14px 16px' }, h('p', { style: 'margin:0 0 12px' }, 'Бот может показать, на что похож трафик клиента: торрент, зависшее приложение, толпа людей или обычные сайты. Нода считает только числа, список сайтов не сохраняется.'), add);
  const st = d.story, half = {};
  for (const r of d.rows) { const t = Math.floor(r.t / 1800) * 1800, x = half[t] || (half[t] = { t, n: 0, uniq: 0, udp: 0, top: 0, dns: 0 }); x.n += r.n; x.udp += r.udp; x.dns += r.dns; x.uniq = Math.max(x.uniq, r.uniq); x.top = Math.max(x.top, r.n > r.dns ? r.top / (r.n - r.dns) : 0); }
  const end = Math.floor(Date.now() / 1000 / 1800) * 1800, H = Array.from({ length: 48 }, (_, i) => half[end - (47 - i) * 1800] || { t: end - (47 - i) * 1800, n: 0 });
  const mx = Math.max(1, ...H.map(x => x.n)), hm = t => new Date(t * 1000).toLocaleTimeString('ru', { hour: '2-digit', minute: '2-digit' });
  if (S.b == null) S.b = H.findIndex(x => x.n === mx) < 0 ? 47 : H.findIndex(x => x.n === mx);
  return [h('div', { class: 'sheet ut' },
      st ? h('div', { class: 'ut-top' }, h('b', { style: `color:var(--${st.tone})` }, st.title), h('div', null, st.text),
        st.peak ? h('div', { style: 'margin-top:8px' }, h('b', null, `Самый большой расход: ${gbs(st.peak.bytes)} с ${hm(st.peak.from)} до ${hm(st.peak.to)}. `), st.peak.kind === st.kind ? 'Тогда это и происходило.' : st.peak.text[0].toUpperCase() + st.peak.text.slice(1) + '.') : null)
        : h('div', { class: 'ut-top' }, d.since ? 'Через эти ноды клиент за сутки не ходил.' : 'Учёт только включён: первые числа появятся через пару минут.'),
      d.rows.length ? [h('div', { class: 'ut-h' }, h('b', null, 'Подключений за полчаса')),
        barPick(S, 'b', 48, i => { const x = H[i]; return [h('b', null, String(x.n)), h('span', null, `${hm(x.t)}–${hm(x.t + 1800)}`), h('span', { class: 'ut-n' }, x.n ? `разных адресов до ${x.uniq} за 10 минут · на самый частый ${Math.round(x.top * 100)}% · UDP ${Math.round(x.udp / Math.max(1, x.n) * 100)}%` : '')]; },
          H.map((x, i) => h('div', { class: 'ut-b' }, h('i', { class: i === 47 ? 'now' : '', style: `height:${x.n ? Math.max(2, x.n / mx * 100) : 0}%` })))),
        h('div', { class: 'axis-x' }, h('span', null, hm(H[0].t)), h('span', null, 'сейчас'))] : null,
      d.errors.map(e => h('div', { class: 'hint', style: 'color:var(--warn);overflow-wrap:anywhere' }, e)),
      h('div', { class: 'hint' }, 'Это догадка по числам, а не доказательство. Объём и оборванные загрузки по журналу не видны.')),
    h('div', { class: 'chips', style: 'margin-top:10px;align-items:center' }, d.nodes.map(n => btn(`${n.name}: выключить`, () => flowAsk(pid, ck, n, false), 's ghost')), add)];
}
const factIc = t => h('span', { style: 'flex:none;color:' + ({ ok: 'var(--ok)', warn: 'var(--warn)', bad: 'var(--bad, var(--air-red))' }[t] || 'var(--muted)') }, ic({ ok: 'check', warn: 'alert', bad: 'x' }[t] || 'info'));
function guardCard(pid, key) {
  const back = h('button', { type: 'button', class: 'back', onclick: () => go('guard/' + pid) }, ic('chevL'), (groups().find(p => p.id === pid) || {}).name || 'Группа');
  const ck = pid + '/' + key, st = GU.card[ck];
  if (!st || (!st.loading && Date.now() - st.at > (st.d && st.d.month && st.d.month.loading ? 5e3 : 60e3))) {
    GU.card[ck] = { ...(st || {}), loading: true, at: Date.now() };
    api(`profiles/${pid}/guard/users/${encodeURIComponent(key)}`).then(r => { GU.card[ck] = { d: r, at: Date.now() }; if (r.month && r.month.loading) setTimeout(() => render(true), 5500); }).catch(e => { GU.card[ck] = { err: e.message, at: Date.now() }; }).then(() => render(true));
  }
  const S = GU.card[ck];
  if (!S.d) return [back, S.err ? empty('alert', 'Не загрузилось', S.err) : h('div', { class: 'sk', style: 'height:420px' })];
  const d = S.d, refresh = () => { delete GU.card[ck]; GU.grp[pid] = null; GU.list = null; };
  const sec = (title, sub, ...kids) => h('section', { class: 'section', style: 'margin-top:18px' }, h('div', { class: 'section-h' }, h('h2', null, title), sub ? h('span', { class: 'faint' }, sub) : null), ...kids);
  /* подробности — свёрнуты, в строке главное */
  const fold = (title, now, ...kids) => guardFold(ck + title, title, now, h('div', { style: 'padding-bottom:16px' }, ...kids));
  const row = (main, sub, right, extra) => h('div', { class: 'li', style: 'align-items:flex-start' + (extra || '') },
    h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't', style: 'overflow-wrap:anywhere' }, main), sub), right || null);
  const at = ip => { const w = (d.where || {})[ip]; return w && w.text ? ' · ' + w.text : ''; };
  return [back,
    guName(pageH(d.name, [STATUS_RU[d.status] || d.status, d.handle || '', d.tg ? `TG ${d.tg}` : '', `проверено ${tsAgo(d.at)}`].filter(Boolean).join(' · '), [lvlChip(d.level), btn('История IP', () => umHistory(pid, key, d.name), 's', 'globe')]), d.name),
    d.facts ? h('div', { class: 'sheet', style: 'padding:14px 16px;margin-bottom:12px' },
      h('div', { style: 'font-weight:700;margin-bottom:8px' }, d.facts.title),
      d.facts.items.map(x => h('div', { style: 'display:flex;gap:10px;align-items:flex-start;margin-top:8px' }, factIc(x.tone), h('div', { style: 'min-width:0;overflow-wrap:anywhere' }, x.text))),
      d.facts.todo ? h('div', { style: 'margin-top:14px;padding-top:12px;border-top:1px solid var(--rule);overflow-wrap:anywhere' }, h('b', null, 'Что делать. '), d.facts.todo) : null,
      h('div', { style: 'margin-top:14px' }, actBtns(pid, d, refresh)),
      d.ok ? h('div', { class: 'hint', style: 'margin-top:8px' }, 'Отмечен «всё в порядке»: бот напишет только о новом критичном признаке.') : null) : null,
    sec('Почему подозрительно', d.reasons.length ? `${d.reasons.length}` : '',
      d.reasons.length ? h('div', { class: 'list' }, d.reasons.map(r => row(r.text, null, h('span', { class: 'st ' + (r.crit ? 'bad' : r.w >= 50 ? 'warn' : '') }, r.crit ? 'критично' : r.w ? `+${r.w}` : r.same ? 'уже учтено' : 'не в счёт'))))
        : h('div', { class: 'sheet', style: 'padding:14px 16px' }, 'Признаков нет: устройства обычные, IP подключений не больше устройств, трафик в норме.')),
    d.month ? sec('Трафик', '', guardTraffic(ck, d.month)) : null,
    sec('Характер трафика', '', guardFlow(pid, key, ck)),
    d.places ? sec('Откуда подключался', d.places.length ? pl(d.places.length, 'город', 'города', 'городов') : '', guardPlaces({ id: pid }, ck, d)) : null,
    h('div', { style: 'height:18px' }),
    isAdmin() ? fold('Разбор нейросетью', d.ai ? `Сделан ${ago(d.ai.at * 1000)}` : 'Семья, раздача или перепродажа', aiBlock(pid, key, d)) : null,
    fold('Цифры', `Риск ${d.score}, трафик за вчера ${gbs(d.yesterday)}`,
      h('div', { class: 'hs-kv' },
        ...[[d.score, 'баллов риска', d.level === 'crit' ? 'bad' : d.level === 'warn' ? 'warn' : ''], [d.devices + (d.limit ? ` / ${d.limit}` : ''), 'устройств / лимит'],
          [d.nets ?? '—', 'сетей одновременно', d.limit && d.nets > d.limit ? 'warn' : ''], [d.addrs ?? d.ips, 'активных IP сейчас', d.limit && d.addrs > d.limit ? 'warn' : ''],
          ...(d.nets_checks ? [[d.nets_checks, 'проверок за сутки сверх лимита', d.nets_checks >= 3 ? 'bad' : 'warn']] : []), [gbs(d.yesterday), 'трафик за вчера'], [gbs(d.usual), 'обычно в сутки'], [gbs(d.used), 'всего'],
          ...(d.norm ? [[gbs(d.daily), 'в среднем в сутки', d.much && d.daily >= d.much ? 'warn' : ''], [gbs(d.norm), 'середина у похожих: половина тратит меньше'], ...(d.much ? [['от ' + gbs(d.much), 'много для стольких устройств']] : [])] : []),
          [d.week_devices ?? '—', 'устройств за 7 дней', d.limit && d.week_devices >= d.limit + 3 ? 'warn' : ''],
          [`${d.sub_nets ?? '—'} / ${(d.sub_ips || []).length}`, 'сетей / IP ссылки за сутки'],
          [d.active_hours ?? '—', 'часов с трафиком из 24', d.active_hours >= 22 ? 'warn' : ''],
          ...(d.torrents ? [[d.torrents, 'торренты за неделю', 'warn']] : [])]
          .map(([k, l, c]) => h('div', null, h('span', null, l[0].toUpperCase() + l.slice(1)), h('b', { class: c ? 'gd-' + c : '' }, String(k)))))),
    fold('Устройства', d.device_list.length ? `${d.device_list.length}${d.limit ? ` из ${d.limit}` : ''}` : 'Нет',
      d.device_list.length ? h('div', { class: 'list' }, d.device_list.map(x => row(
        [x.platform, x.os, x.model].filter(Boolean).join(' · ') || 'платформа неизвестна',
        h('div', null, h('div', { class: 's mono', style: 'overflow-wrap:anywhere' }, (x.ua || 'без User-Agent') + ' · ' + x.hwid),
          h('div', { class: 's' }, (x.ip ? `IP ${x.ip}` + at(x.ip) : 'IP неизвестен') + (x.created ? ` · добавлено ${ago(x.created * 1000)}` : '')), x.net ? netTag(x.net) : null),
        x.server ? h('span', { class: 'st bad' }, 'сервер') : null))) : h('div', { class: 'sheet', style: 'padding:14px 16px' }, 'Устройств нет — подписку ещё не добавляли или HWID не присылают.')),
    fold('IP подключений на нодах', d.conn_err ? 'Ноды не отдали' : d.conn_list.length ? `${d.conn_list.length}, сейчас ${d.conn_list.filter(c => c.live).length}` : 'Сейчас не подключён',
      h('div', { class: 'hint', style: 'margin-bottom:8px' }, 'Важно, больше ли активных IP одновременно, чем устройств в подписке, и повторяется ли это. Соседние адреса одного оператора считаются за один: телефон меняет их сам.'),
      d.conn_list.length ? h('div', { class: 'list' }, d.conn_list.map(c => row(c.ip + at(c.ip),
        h('div', null, netTag(c.net), h('div', { class: 's' }, (c.nodes.length ? 'ноды: ' + c.nodes.join(', ') : '') + (c.last ? ` · виден ${ago(c.last * 1000)}` : ''))),
        h('span', { class: 'st ' + (c.live ? 'ok' : '') }, c.live ? 'сейчас' : 'раньше'))))
        : h('div', { class: 'sheet', style: 'padding:14px 16px' }, d.conn_err ? 'Ноды не отдали IP подключений (нужна панель 2.7+): ' + d.conn_err : 'Сейчас не подключён.')),
    (d.device_history || []).some(x => !x.current) ? fold('История устройств', `За 30 дней: ${d.device_history.length}`,
      h('div', { class: 'list' }, d.device_history.map(x => row(h('span', { class: 'mono' }, x.hwid),
        h('div', { class: 's' }, `впервые ${ago(x.first * 1000)}` + (x.current ? '' : ` · пропало ${ago(x.last * 1000)}`)),
        h('span', { class: 'st ' + (x.current ? 'ok' : '') }, x.current ? 'сейчас' : 'удалено'))))) : null,
    (d.sub_ips || []).length ? fold('С каких IP забирали ссылку подписки', `За сутки: ${d.sub_ips.length}`,
      h('div', { class: 'list' }, d.sub_ips.map(x => row(x.ip + at(x.ip), h('div', null, netTag(x.net), h('div', { class: 's' }, ago(x.at * 1000))))))) : null,
    (d.torrent_list || []).length ? fold('Торренты', `За неделю: ${d.torrent_list.length}`,
      h('div', { class: 'sheet', style: 'padding:14px 16px' }, 'Torrent Blocker срабатывал: ' + d.torrent_list.slice(0, 8).map(t => ago(t * 1000)).join(', '))) : null,
    fold('Запросы подписки', d.subs.length ? `Последние: ${d.subs.length}` : 'Истории нет',
      d.subs.length ? h('div', { class: 'list' }, d.subs.map(r => row(r.ua || 'без User-Agent',
        h('div', null, h('div', { class: 's' }, `${r.at ? ago(r.at * 1000) : ''}` + (r.ip ? ` · IP ${r.ip}` : '') + (r.rule ? ` · правило «${r.rule}»` : '')), r.net ? netTag(r.net) : null),
        h('span', { class: 'st ' + (r.blocked ? 'bad' : 'ok') }, r.blocked ? 'отказано' : (r.type || 'выдано').toLowerCase()))))
        : h('div', { class: 'sheet', style: 'padding:14px 16px' }, 'Панель не отдала историю запросов или их не было.')),
    fold('Связанные аккаунты', d.links.length ? `Найдено: ${d.links.length}` : 'Нет',
      d.links.length ? h('div', { class: 'list' }, d.links.map(l => h('button', { type: 'button', class: 'li', onclick: () => go(`guard/${pid}/${encodeURIComponent(l.key)}`) },
        h('div', { class: 'grow' }, h('div', { class: 't' }, l.name), h('div', { class: 's' }, 'общее: ' + l.via.join(', ') + (l.newer ? ' · этот аккаунт создан после отключения того' : l.off_expired ? ' · у того вышел срок' : ''))),
        h('span', { class: 'st ' + (l.status === 'DISABLED' ? 'bad' : '') }, STATUS_RU[l.status] || l.status), h('span', { class: 'chev' }, ic('chevR')))))
        : h('div', { class: 'sheet', style: 'padding:14px 16px' }, 'Общих устройств и домашних IP с другими подписчиками нет. Адреса CDN, ваших нод, продавцов и мобильных операторов связью не считаются.'))];
}
