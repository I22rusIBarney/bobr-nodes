'use strict';
/* Страницы разделов, которые раньше были одним длинным экраном: «Проверка и починка», «Настройки группы», «Уведомления», «Подключения», «Интерфейс».
   На первом экране — что сейчас и что требует внимания, сами настройки — внутри. Списки собирает hubGroup из app-protect.js. */
const MSET = { sub: ['Подписка для проверки', 'key'], look: ['Глазами клиента', 'users'], act: ['Когда нода недоступна', 'alert'], steps: ['Шаги починки', 'refresh'], buy: ['Новая нода на замену', 'server'], spare: ['Запасные ноды', 'shield'], ab: ['Сравнение настроек', 'chart'] };
const CSET = { conn: ['Панель Remnawave', 'layers'], names: ['Домены и имена', 'globe'], new: ['Установка новых нод', 'server'], cf: ['Cloudflare', 'shield'], clean: ['Уборка', 'trash'] };

const bare = (...k) => k;   // раньше у этих карточек был свой заголовок, теперь он у страницы

/* ═════════ Проверка и починка ═════════ */
function groupMon(g, page) {
  if (!D.mon) return empty('radar', 'Мониторинг выключен', 'На этом боте нет проверки из России.');
  const m = (D.mon.groups || []).find(x => x.id === g.id);
  if (!m) return h('div', { class: 'sk', style: 'height:200px' });
  const ALL = Object.keys(D.mon.steps), key = 'm' + g.id;
  const S = GD[key] || (GD[key] = { sub: '', mode: m.mon_mode, on: new Set(m.mon_steps), order: [...m.mon_steps, ...ALL.filter(k => !m.mon_steps.includes(k))],
    script: m.mon_script, port: String(m.mon_port || 8443), old: m.mon_old, pre: m.mon_precheck || 'stop', max: String(m.mon_max_buys), buy: (m.mon_buy || []).map(x => ({ ...x })), last: m.mon_buy_last, ai: m.mon_ai !== false, skip: m.mon_skip || '' });
  const speedSw = async v => { try { await api(`profiles/${g.id}/monitor`, 'POST', { mon_speed: v }); m.mon_speed = v; toast(v ? 'Скорость будет мериться' : 'Замер скорости выключен'); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); };
  const mv = (arr, i, j) => { [arr[i], arr[j]] = [arr[j], arr[i]]; render(); };
  const arrows = (arr, i, removable) => h('span', { class: 'chips', style: 'gap:4px;flex-wrap:nowrap' },
    btn('', () => mv(arr, i, i - 1), 's', 'up', { disabled: i === 0, 'aria-label': 'Выше', style: 'padding:0 8px' }),
    btn('', () => mv(arr, i, i + 1), 's', 'chevD', { disabled: i === arr.length - 1, 'aria-label': 'Ниже', style: 'padding:0 8px' }),
    removable ? btn('', () => { arr.splice(i, 1); render(); }, 's', 'x', { disabled: arr.length === 1, 'aria-label': 'Убрать', style: 'padding:0 8px' }) : null);
  const BL = c => c.type === 'same' ? 'Как у старой ноды' : `${c.cpu} vCPU · ${c.ram} ГБ · ${c.disk} ГБ` + (c.type === 'custom' ? ' — своя' : ' — тариф');
  const addBuy = c => { if (S.buy.some(x => JSON.stringify(x) === JSON.stringify(c))) return toast('Такой вариант уже есть', null, 'info'); if (S.buy.length >= 8) return toast('Не больше 8 вариантов', null, 'bad'); S.buy.push(c); render(); };
  const pickPreset = async e => busyBtn(e, async () => {
    let c; try { c = await api('catalog?pid=' + g.id); } catch (x) { return toast('Bobr Cloud не ответил', x.message, 'bad'); }
    const specs = {};
    c.locations.forEach(l => l.offers.forEach(o => { const k = `${o.cpu}/${o.ram}/${o.disk}`; const s = specs[k] || (specs[k] = { cpu: o.cpu, ram: o.ram, disk: o.disk, min: o.price_kop, max: o.price_kop, n: 0 }); s.min = Math.min(s.min, o.price_kop); s.max = Math.max(s.max, o.price_kop); s.n++; }));
    const close = modal({ title: 'Готовый тариф', icon: ['server', 'run'], body: h('div', null, h('p', { style: 'margin:0 0 10px' }, 'Ищется в локации старой ноды по vCPU, памяти и диску. Нет там такого — следующий вариант.'),
      h('div', { class: 'list', style: 'background:var(--sheet-2)' }, Object.values(specs).sort((a, b) => a.min - b.min).map(s => h('button', { type: 'button', class: 'li', onclick: () => { close(); addBuy({ type: 'preset', cpu: s.cpu, ram: s.ram, disk: s.disk }); } },
        h('div', { class: 'grow' }, h('div', { class: 't' }, `${s.cpu} vCPU · ${s.ram} ГБ · ${s.disk} ГБ`), h('div', { class: 's' }, `локаций: ${s.n}`)),
        h('span', { class: 'num' }, s.min === s.max ? rubK(s.min) : `${rubK(s.min)}–${rubK(s.max)}`))))) });
  });
  const pickCustom = async e => busyBtn(e, async () => {
    let c; try { c = await api('catalog?pid=' + g.id); } catch (x) { return toast('Bobr Cloud не ответил', x.message, 'bad'); }
    const conf = c.configurator;
    if (!conf) return toast('Конструктора нет', 'В Bobr Cloud доступны только готовые тарифы', 'info');
    const sp = { cpu: conf.cpu.min, ram: conf.ram.min, disk: conf.disk.min };
    modal({ title: 'Своя конфигурация', icon: ['sliders', 'run'], body: h('div', { class: 'form' }, [['cpu', 'vCPU'], ['ram', 'Память, ГБ'], ['disk', 'Диск, ГБ']].map(([k, t]) =>
      fld(t, h('input', { class: 'inp mono', type: 'number', min: conf[k].min, max: conf[k].max, step: conf[k].step || 1, value: String(sp[k]), style: 'max-width:140px', oninput: x => { sp[k] = +x.target.value; } }), `от ${conf[k].min} до ${conf[k].max}`))),
      actions: [{ l: 'Отмена' }, { l: 'Добавить', cls: 'primary', fn: cl => { cl(); addBuy({ type: 'custom', ...sp }); } }] });
  });
  const body = () => ({ mon_sub: S.sub, mon_mode: S.mode, mon_steps: S.order.filter(k => S.on.has(k)), mon_script: S.script, mon_port: S.port, mon_old: S.old, mon_precheck: S.pre, mon_max_buys: S.max, mon_buy: S.buy, mon_buy_last: S.last, mon_skip: S.skip, mon_ai: S.ai });
  if (S.was === undefined) S.was = JSON.stringify(body());
  const save = e => busyBtn(e, async () => {
    try {
      const r = await api(`profiles/${g.id}/monitor`, 'POST', body());
      toast('Сохранено', r.resync ? 'Записываю подписку на чекеры — результаты примерно через минуту' : null); delete GD[key]; delete LK[g.id]; D.mon = await api('monitor'); render();
    } catch (x) { toast('Не получилось', x.message, 'bad'); }
  });
  const notify = async (patch, msg) => { try { await api(`profiles/${g.id}/monitor/notify`, 'POST', patch); D.mon = await api('monitor'); toast(msg); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); };
  const muted = (m.mon_mute || []).length;
  const bar = JSON.stringify(body()) !== S.was ? h('div', { class: 'bulk', role: 'toolbar', 'aria-label': 'Изменения не сохранены' }, h('b', { style: 'flex:1' }, 'Не сохранено'), btn('Сбросить', () => { delete GD[key]; render(); }, 's'), btn('Сохранить', save, 's primary')) : null;
  const wrap = (...k) => h('div', { style: 'max-width:760px' }, ...k, bar), up = t => t[0].toUpperCase() + t.slice(1);
  if (page === 'look') return wrap(m.sub_hint ? lookCard(g.id) : needSub(g));
  if (page === 'spare') return wrap(m.sub_hint ? spareCard(g.id) : needSub(g));
  if (page === 'ab') return wrap(m.sub_hint ? compareCard(g.id) : needSub(g));
  if (page === 'sub') return wrap(m.sub_hint ? null : h('div', { class: 'notice', style: 'margin-bottom:14px' }, h('span', { class: 'i' }, ic('radar')), h('div', { class: 'grow' }, h('b', null, 'Бот может всё сделать сам'), 'Заведёт в панели пользователя для проверки и подставит ссылку.', h('div', { class: 'chips', style: 'margin-top:10px' }, makeSub(g.id, 's primary')))), sheet2(
      fld('Ссылка подписки', h('input', { class: 'inp mono', type: 'password', autocomplete: 'off', 'data-k': 'msub', value: S.sub, oninput: e => { S.sub = e.target.value.trim(); render(); },
        placeholder: m.sub_hint ? `сохранена ${m.sub_hint} · введите новую, чтобы заменить` : 'https://…' }), 'Заведите в панели отдельного пользователя со всеми сквадами нод. Бот запишет его подписку на все чекеры. «-» — убрать.')),
    sheet2(fld('Не проверять', h('input', { class: 'inp', 'data-k': 'mskip', value: S.skip, placeholder: 'АВТО-ВЫБОР, NORMAL', oninput: e => { S.skip = e.target.value; render(); } }),
      'Балансировщики из подписки, через запятую. Они повторяют ноды, которые и так проверяются.')));
  const MODE_SUB = { watch: 'Только отметка здесь, в панели', notify: 'Сообщение в чат', ask: 'Сообщение с кнопками «Починить», «Новая нода», «Не трогать»', auto: 'По шагам, без вопросов. Платное — только с вашего согласия' };
  if (page === 'act') return wrap(h('div', { class: 'list', role: 'radiogroup', 'aria-label': 'Когда нода недоступна' }, Object.entries(D.mon.modes).map(([k, t]) =>
      h('button', { type: 'button', class: 'li', role: 'radio', 'aria-checked': String(S.mode === k), onclick: () => { S.mode = k; render(); } },
        h('span', { class: 'cb-m' + (S.mode === k ? ' on' : ''), style: 'border-radius:50%' }, S.mode === k ? ic('check') : null),
        h('div', { class: 'grow' }, h('div', { class: 't', style: 'white-space:normal' }, up(t)), h('div', { class: 's', style: 'white-space:normal' }, MODE_SUB[k] || ''))))));
  let n = 0;
  if (page === 'steps') return wrap(h('p', { class: 'muted', style: 'margin:0 0 14px' }, 'Бот идёт сверху вниз. После каждого шага ждёт около 10 минут: ожила — готово, нет — следующий.'),
    h('div', { class: 'list', style: 'margin-bottom:14px' }, S.order.map((k, i) => { const on = S.on.has(k);
      return [h('div', { class: 'li', style: 'flex-wrap:wrap' }, toggle(on, v => { v ? S.on.add(k) : S.on.delete(k); render(); }, D.mon.steps[k]),
        h('div', { class: 'grow', style: 'flex:1 1 160px' }, h('div', { class: 't', style: on ? '' : 'color:var(--ink-3)' }, (on ? (++n) + '. ' : '') + up(D.mon.steps[k])), k === 'reip' ? h('div', { class: 's' }, 'Для нод, купленных ботом') : null),
        arrows(S.order, i)),
      on && k === 'script' ? h('div', { class: 'li' }, fld('Чем переустановить', h('select', { class: 'sel', value: String(S.script ?? ''), onchange: e => { S.script = e.target.value ? +e.target.value : null; render(); } },
        h('option', { value: '' }, 'Встроенный установщик'), (D.mon.scripts || []).map(x => h('option', { value: String(x.id) }, x.title))))) : null,
      on && k === 'mask' ? h('div', { class: 'li' }, fld('Порт для клиентов', h('input', { class: 'inp mono', inputmode: 'numeric', 'data-k': 'mport', style: 'max-width:140px', value: S.port, oninput: e => { S.port = e.target.value.replace(/\D/g, ''); render(); } }))) : null];
    })),
    h('div', { class: 'list' }, switchRow('Порядок подбирает нейросеть', 'Начнёт с шага, который вернее поможет при этом виде блокировки. Берёт только включённые, платные — последними', S.ai, v => { S.ai = v; render(); })));
  if (page === 'buy') return wrap(h('p', { class: 'muted', style: 'margin:0 0 14px' }, 'Какой сервер брать на замену. Бот пробует варианты по порядку в той же локации.'),
      h('div', { class: 'list', style: 'margin-bottom:10px' }, S.buy.map((c, i) => h('div', { class: 'li' }, h('div', { class: 'grow' }, h('div', { class: 't' }, `${i + 1}. ${BL(c)}`)), arrows(S.buy, i, true)))),
      h('div', { class: 'chips', style: 'margin-bottom:18px' }, S.buy.some(x => x.type === 'same') ? null : btn('Как у старой', () => addBuy({ type: 'same' }), 's', 'plus'),
        btn('Готовый тариф', pickPreset, 's', 'plus'), btn('Своя конфигурация', pickCustom, 's', 'plus')),
      sheet2(fld('Если не подошёл ни один', optSel(D.mon.buy_last, S.last, v => { S.last = v; render(); }, 'Запасной вариант')),
        fld('Покупок за сутки, не больше', h('input', { class: 'inp mono', inputmode: 'numeric', 'data-k': 'mmax', style: 'max-width:140px', value: S.max, oninput: e => { S.max = e.target.value.replace(/\D/g, ''); render(); } }), `Сегодня куплено: ${m.buys_today}.`),
        fld('Если IP нового сервера уже заблокирован', optSel(D.mon.precheck || {}, S.pre, v => { S.pre = v; render(); }, 'Заблокированный IP'), 'Новый IP бот проверяет из России до установки.'),
        fld('Старый сервер после замены', optSel(D.mon.old, S.old, v => { S.old = v; render(); }, 'Старый сервер'), 'Удалённый в Bobr Cloud сервер не вернуть.')));
  return wrap(monHub(g, m, S, { notify, speedSw, muted, BL, up }));
}
/* завести в панели группы пользователя для чекеров и сразу подключить его подписку */
const makeSub = (pid, cls = 'primary') => btn('Создать автоматически', () => confirmAct({ title: 'Создать пользователя для проверки?', icon: ['radar', 'run'], ok: 'Создать',
  text: 'Бот заведёт в панели группы пользователя bobr_checker: бессрочного, без лимитов, со всеми сквадами. Его подписку поставит на чекеры. Остальных пользователей не тронет.',
  fn: async () => { const r = await api(`profiles/${pid}/monitor/make-sub`, 'POST'); toast('Проверка подключена', r.warn || `Пользователь ${r.user}. Первые результаты через 5–10 минут`, r.warn ? 'info' : 'ok');
    delete GD['m' + pid]; delete LK[pid]; D.hwhy = {}; D.mon = await api('monitor').catch(() => D.mon); loadHosts(pid, true); render(); } }), cls, 'plus');
const needSub = g => empty('key', 'Нужна подписка для проверки', 'По ней чекеры открывают ноды так же, как клиенты.', h('div', { class: 'chips', style: 'justify-content:center' }, makeSub(g.id), btn('Указать свою', () => go(`group/${g.id}/mon/sub`))));
function monHub(g, m, S, { notify, speedSw, muted, BL, up }) {
  const to = p => () => go(`group/${g.id}/mon/${p}`), ns = allNodes().filter(n => n.pid === g.id && !n.disabled), seen = ns.filter(n => !['none', 'ign'].includes(ruState(n))), ok = seen.filter(n => ruState(n) === 'ok').length, bad = seen.filter(n => ruState(n) === 'bad');
  const at = Math.max(0, ...ns.map(n => (n.mon && n.mon.checked_at) || 0)), chk = (D.mon.checkers || []).length, sub = !!m.sub_hint, wait = 'Смотрю…';
  const lk = sub ? LK[g.id] || (LK[g.id] = {}) : {}, sp = sub ? SP[g.id] || (SP[g.id] = {}) : {}, ab = sub ? AB[g.id] || (AB[g.id] = {}) : {};
  if (sub) [[lk, 'look'], [sp, 'spares'], [ab, 'compare']].forEach(([x, u]) => { if (!x.d && !x.err) lkWait(x, `profiles/${g.id}/${u}`); });
  const lkBad = lk.d && lk.d.sub ? lk.d.rows.filter(r => !r.never && (r.err || r.why)).length : 0, spare = sp.d ? sp.d.nodes.filter(n => n.on) : [], work = spare.filter(n => n.for).length;
  return [seen.length ? h(bad.length ? 'button' : 'div', { type: bad.length ? 'button' : null, class: 'sheet mn-top ' + (bad.length ? 'sg-t-hot' : 'sg-t-ok'), onclick: bad.length ? () => { if (bad.length === 1) return go('node/' + bad[0].id); UI.nf = { ...UI.nf, status: 'blocked', cc: null, q: '', group: String(g.id) }; go('nodes'); } : null },
      h('b', null, bad.length ? `${pl(bad.length, 'нода не открывается', 'ноды не открываются', 'нод не открываются')} из России` : ok === seen.length ? 'Все ноды открываются из России' : `Открываются ${ok} из ${seen.length}`),
      h('small', null, [bad.length ? `проходят ${ok} из ${seen.length}` : pl(seen.length, 'нода', 'ноды', 'нод'), at ? 'проверено ' + ago(at * 1000) : ''].filter(Boolean).join(' · ')), h('span', { class: 'mn-bar', 'aria-hidden': 'true' }, seen.map(n => ({ c: ruState(n) })).sort((a, b) => (a.c === 'bad') - (b.c === 'bad')).map(x => h('i', { class: x.c === 'bad' ? 'b' : x.c === 'ok' ? 'o' : '' })))) : null,
    hubGroup('Проверка', [
      ['key', 'Подписка для проверки', sub ? 'Подключена' : 'Не указана, проверка не идёт', to('sub'), { bad: !sub }],
      sub ? ['users', 'Глазами клиента', lk.err ? 'Не загрузилось' : !lk.d ? wait : lk.d.off ? 'Не проверяется' : lkBad ? 'Подписка с проблемой' : lk.d.at ? `В порядке, проверена ${ago(lk.d.at * 1000)}` : 'Ещё не проверялась', to('look'), { bad: lkBad }] : null,
      ['radar', 'Чекеры', chk ? pl(chk, 'сервер в России', 'сервера в России', 'серверов в России') : 'Не добавлены', () => go('settings/checkers'), { bad: !chk }]]),
    hubGroup('Если нода не открывается', [
      ['alert', 'Что делать', up(D.mon.modes[S.mode] || ''), to('act')],
      ['refresh', 'Шаги починки', S.on.size ? pl(S.on.size, 'шаг', 'шага', 'шагов') + (S.ai ? ', порядок подбирает нейросеть' : ' по порядку') : 'Все выключены', to('steps')],
      ['server', 'Новая нода на замену', `${S.buy.length ? BL(S.buy[0]) : 'Самый дешёвый тариф'}${S.buy.length > 1 ? ` и ещё ${S.buy.length - 1}` : ''}, до ${S.max} в сутки`, to('buy')],
      sub ? ['shield', 'Запасные ноды', sp.err ? 'Не загрузилось' : !sp.d ? wait : !spare.length ? 'Нет' : work ? `${work} в работе из ${spare.length}` : pl(spare.length, 'нода ждёт', 'ноды ждут', 'нод ждут'), to('spare')] : null,
      sub ? ['chart', 'Сравнение настроек', ab.err ? 'Не загрузилось' : !ab.d ? wait : ab.d.test ? 'Идёт сравнение' : 'Что помогает от блокировок', to('ab')] : null]),
    h('div', { class: 'ns-g' }, 'Сообщения'),
    h('div', { class: 'list' }, switchRow('Сообщения в Telegram', m.mon_quiet ? 'Выключены для всей группы' : 'Нода упала, ожила, чем помогла починка', !m.mon_quiet, v => notify({ quiet: !v }, v ? 'Уведомления включены' : 'Уведомления выключены')),
      switchRow('Мерить скорость нод', 'Три раза в день, по 10 МБ. О медленных бот напишет', m.mon_speed !== false, speedSw),
      muted ? dangerRow('bell', 'Заглушённые ноды', `${muted}: проверяются и чинятся молча`, btn('Включить всем', () => notify({ clear: true }, 'Уведомления нод включены'), 's')) : null)];
}

/* ═════════ Настройки группы ═════════ */
const CKEYS = { conn: ['name', 'panel_url', 'panel_token', 'panel_cookie', 'outgoing_ips', 'owner'], names: ['base_domain', 'more_domains', 'name_pattern', 'email'], new: ['squads', 'node_port'], cf: ['cf_token'] };
function groupSet(g, page) {
  if (page === 'clean') return h('div', { style: 'max-width:760px' }, groupCleanup(g));
  const F = loadFields(), st = GD[g.id] || (GD[g.id] = {});
  if (!st.prof && !st.loading && !st.err) { st.loading = true; api('profiles/' + g.id).then(r => { st.prof = r; st.val = { ...r }; MAIN_KEYS.concat(MORE_KEYS).forEach(k => { if (F.profile && F.profile[k] && F.profile[k].secret) st.val[k] = ''; }); })
    .catch(e => { st.err = e.message; }).then(() => { st.loading = false; render(true); }); }
  if (!st.zones) { st.zones = []; api(`profiles/${g.id}/zones`).then(r => { st.zones = r.zones || []; }).catch(() => {}).then(() => render(true)); }  // не вышло — останется поле ввода
  if (st.err) return empty('alert', 'Не загрузилось', st.err, btn('Повторить', () => { delete GD[g.id]; render(); }, 'primary'));
  if (!st.prof || !F.profile) return h('div', { class: 'sk', style: 'height:300px' });
  const p = st.prof, locked = p.locked || [];
  const save = e => busyBtn(e, async () => {
    try { const r = await api('profiles/' + g.id, 'PUT', { ...Object.fromEntries(MAIN_KEYS.concat(MORE_KEYS).filter(k => k in st.val).map(k => [k, st.val[k]])), ...(st.script !== undefined ? { script_id: st.script } : {}), ...(st.tc !== undefined ? { traffic_control: st.tc } : {}),
      ...(st.pprof !== undefined ? { panel_profile_uuid: st.pprof, panel_inbounds: [...(st.pinb || [])] } : {}) }); st.check = r.check; toast(r.check.ok ? 'Сохранено, панель отвечает' : 'Сохранено, но панель не ответила', r.check.message, r.check.ok ? 'ok' : 'bad'); delete GD[g.id].prof; refreshSoon(); }
    catch (x) { st.check = { ok: false, message: x.message }; }
    render();
  });
  const check = e => busyBtn(e, async () => { try { st.check = await api(`profiles/${g.id}/check`, 'POST'); } catch (x) { st.check = { ok: false, message: x.message }; } render(); });
  const said = st.check && (page === 'conn' || !st.check.ok) ? h('div', { class: 'notice' + (st.check.ok ? ' ok' : ''), role: 'status', style: 'margin:0' }, h('span', { class: 'i' }, ic(st.check.ok ? 'check' : 'alert')),
    h('div', { class: 'grow' }, h('b', null, st.check.ok ? 'Панель отвечает' : 'Не получилось'), st.check.message)) : null;
  if (page) return h('div', { style: 'max-width:680px' },
    h('div', { class: 'sheet form', style: 'padding:18px;margin-bottom:16px' }, profileForm(F, st.val, locked, p.hints || {}, F.required, CKEYS[page], st.zones),
      page === 'new' ? h('div', { class: 'list' }, switchRow('Traffic Control', 'Фильтрация сканеров на новых нодах группы', st.tc !== undefined ? st.tc : p.traffic_control !== false, v => { st.tc = v; render(); })) : null,
      page === 'new' ? null : [said, h('div', { class: 'chips' }, btn('Сохранить', save, 'primary'), page === 'conn' ? btn('Проверить подключение', check, '', 'refresh') : null)]),
    page === 'new' ? [groupScript(g, st), said ? h('div', { style: 'margin-bottom:14px' }, said) : null, btn('Сохранить', save, 'primary')] : null,
    page === 'cf' ? [section('Порядок в Cloudflare', cfWatch(g)), section('Проверить сейчас', groupCfClean(g))] : null);
  const to = x => () => go(`group/${g.id}/settings/${x}`), ck = 'c' + g.id; if (!GD[ck]) groupCleanup(g);
  const C = GD[ck] || {}, junk = C.c ? C.c.servers.length + C.c.dead.length : 0, more = String(p.more_domains || '').split(/[\s,]+/).filter(Boolean).length, PR = (D.prel || {})[g.id] || {};
  const scr = p.script_id && Array.isArray(D.scrList) ? (D.scrList.find(x => x.id === p.script_id) || {}).title : '';
  return h('div', { style: 'max-width:760px' }, groupBg(g),
    hubGroup('Подключение', [['layers', 'Панель Remnawave', (p.panel_url || '').replace(/^https?:\/\//, '') + (PR.current ? ` · ${PR.current}` : ''), to('conn'), { bad: !!D.nerr[g.id] }],
      ['shield', 'Cloudflare', (p.hints || {}).cf_token ? 'Свой токен группы, порядок в DNS' : 'Токен из «Подключений», порядок в DNS', to('cf')]]),
    hubGroup('Новые ноды', [['globe', 'Домены и имена', p.base_domain ? p.base_domain + (more ? ` и ещё ${more}` : '') : 'Домены вписываете сами', to('names')],
      ['server', 'Установка новых нод', scr || 'Сквады, порт, Traffic Control', to('new')]]),
    hubGroup('Порядок', [['trash', 'Уборка', C.err ? 'Не удалось проверить' : !C.c ? 'Смотрю…' : C.c.servers.length ? `${rubK(C.c.waste_kop)} в месяц впустую` : junk ? pl(junk, 'нода без связи', 'ноды без связи', 'нод без связи') : 'Лишнего нет', to('clean'), { bad: junk }],
      p.can_delete ? ['x', 'Удалить группу', 'Ноды и серверы останутся', () => confirmTyped({
        title: `Удалить группу «${g.name}»?`, word: g.name, ok: 'Удалить группу',
        text: 'Бот перестанет управлять нодами этой группы и следить за ними. Ноды в панели и серверы в Bobr Cloud не удаляются.',
        fn: async () => { await api('profiles/' + g.id, 'DELETE'); toast(`Группа «${g.name}» удалена`); go('groups'); refreshSoon(); } })] : null]));
}

/* ═════════ Уведомления ═════════ */
const NMODE = [['tg', 'Telegram'], ['bell', 'Колокольчик'], ['off', 'Не присылать']];
const NCAT = { nodes: ['Ноды', 'server'], panels: ['Панели', 'layers'], clients: ['Клиенты', 'users'], tasks: ['Задачи', 'activity'], money: ['Деньги', 'wallet'], security: ['Безопасность', 'shield'], system: ['Бот', 'home'] };
function setNotif(cat) {
  if (!D.np) { D.np = { loading: true }; api('notify/prefs?tz=' + -new Date().getTimezoneOffset()).then(r => { D.np = r; }).catch(e => { D.np = { error: e.message }; }).then(() => render(true)); }
  const P = D.np;
  if (P.loading) return h('div', { class: 'sk', style: 'height:300px' });
  if (P.error) return empty('alert', 'Не загрузилось', P.error, btn('Повторить', () => { D.np = null; render(); }, 'primary'));
  const save = async patch => { try { D.np = await api('notify/prefs', 'POST', patch); toast('Сохранено'); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); };
  const of = c => P.catalog.filter(t => t.cat === c), many = (c, m) => of(c).filter(t => P.types[t.type] === m).length;
  if (cat) {
    const L = of(cat), all = L.length && L.every(t => P.types[t.type] === P.types[L[0].type]) ? P.types[L[0].type] : '';
    const sel = (v, label, fn) => h('select', { class: 'sel nt-sel' + (v === 'off' ? ' off' : ''), 'aria-label': label, onchange: e => { if (e.target.value) fn(e.target.value); } }, v ? null : h('option', { value: '', selected: true }, 'По-разному'), NMODE.map(([k, l]) => h('option', { value: k, selected: v === k || null }, l)));
    return h('div', { style: 'max-width:720px' }, L.length > 2 ? h('div', { class: 'list', style: 'margin-bottom:14px' }, h('div', { class: 'li nt' }, h('b', null, 'Все сразу'), sel(all, 'Все сразу', v => save({ categories: { [cat]: v } })))) : null,
      h('div', { class: 'list' }, L.map(t => h('div', { class: 'li nt' }, h('span', null, t.title), sel(P.types[t.type], t.title, v => save({ types: { [t.type]: v } }))))));
  }
  return h('div', { style: 'max-width:720px' },
    h('div', { class: 'list', style: 'margin-bottom:18px' }, switchRow(`Тихие часы ${P.quiet.from}:00–${P.quiet.to}:00`, 'Ночью в Telegram только критичное', P.quiet.on, v => save({ quiet: { on: v } })),
      switchRow('Спокойный режим', 'Авария — одним сообщением, мелочи ждут утренней сводки', P.calm, v => save({ calm: v })),
      switchRow('Закреплённый статус', 'Вверху чата с ботом: всё работает или что упало. Без звука', P.pin, v => save({ pin: v }))),
    hubGroup('Что присылать', P.categories.filter(c => of(c.id).length).map(c => { const n = of(c.id).length, tg = many(c.id, 'tg'), bell = many(c.id, 'bell');
      return [(NCAT[c.id] || [])[1] || 'bell', c.title, tg === n ? 'Всё в Telegram' : [tg ? `${tg} в Telegram` : '', bell ? `${bell} в колокольчике` : '', n - tg - bell ? `${n - tg - bell} не присылать` : ''].filter(Boolean).join(', '), () => go('settings/notifications/' + c.id)]; })));
}

/* ═════════ Подключения ═════════ */
const NCON = { bcloud: ['Bobr Cloud', 'server', ['bcloud_url', 'bcloud_token', 'bcloud_tg_id'], 'bcloud_token'], luxhost: ['LuxHost', 'server', ['luxhost_key'], 'luxhost_key'], turtle: ['TurtleGuard', 'server', ['turtle_key'], 'turtle_key'],
  cloudflare: ['Cloudflare', 'globe', ['cf_token'], 'cf_token'], ai: ['Нейросети', 'zap', []], github: ['GitHub', 'code', ['github_token'], 'github_token'], install: ['Установка нод', 'sliders', ['parallel', 'ssh_pubkey', 'own_site_only']] };
function setConnections(page) {
  const st = GD.set || (GD.set = { val: {}, res: {} }), S = D.st.settings || {};
  const input = k => { const f = S[k]; if (!f) return null;
    return fld(f.label, h('input', { class: 'inp' + (k === 'parallel' || k === 'own_site_only' ? '' : ' mono'), 'data-k': 'st-' + k, type: f.secret ? 'password' : 'text', autocomplete: 'off',
      value: st.val[k] ?? (f.secret ? '' : f.value || ''), placeholder: f.secret && f.set ? `сохранён ${f.hint} · можно заменить` : '', oninput: e => { st.val[k] = e.target.value; } }), rich(f.help)); };
  const save = e => busyBtn(e, async () => {
    try { const r = await api('settings', 'POST', { values: st.val }); D.st.settings = r.settings; D.st.issues = r.issues; D.agent = null; D.aiModels = {}; if ('luxhost_key' in st.val || 'turtle_key' in st.val) { D.rent = {}; D.detail = {}; loadAll(); } st.val = {}; toast('Сохранено'); }
    catch (x) { toast('Не получилось', x.message, 'bad'); }
    render();
  });
  const checkRow = (chk, keys) => h('div', { class: 'chips', style: 'align-items:center' }, btn('Сохранить и проверить', e => busyBtn(e, async () => {
        try {  // проверяется сохранённое — поэтому сначала сохраняем введённое в этой карточке
          const mine = Object.fromEntries(keys.filter(k => k in st.val && (st.val[k] || !S[k].secret)).map(k => [k, st.val[k]]));
          if (Object.keys(mine).length) {
            const r = await api('settings', 'POST', { values: mine }); D.st.settings = r.settings; D.st.issues = r.issues; D.agent = null; D.aiModels = {};
            Object.keys(mine).forEach(k => { if (st.val[k] === mine[k]) delete st.val[k]; }); toast('Сохранено');
          }
          st.res[chk] = await api('check/' + chk, 'POST');
          if (chk === 'luxhost' || chk === 'turtle') { D.rent = {}; D.detail = {}; loadAll(); }  // аренда и хостер — сразу, а не через 10 минут
        } catch (x) { st.res[chk] = { ok: false, message: x.message }; } render(); }), 's primary', 'refresh'),
        st.res[chk] ? h('span', { class: st.res[chk].ok ? 'ru ok' : 'ru bad', style: 'font-weight:500' }, ic(st.res[chk].ok ? 'check' : 'alert'), st.res[chk].message) : null);
  if (page === 'ai') return h('div', { style: 'max-width:680px' }, S.ai_provider ? [aiConn(st, S, input, checkRow), h('div', { class: 'chips' }, btn('Сохранить', save, 'primary'))] : null);
  if (page) { const [, , keys] = NCON[page], H = HOSTERS.find(x => x.chk === page);
    return h('div', { style: 'max-width:680px' }, h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:14px' }, page === 'github' ? h('p', { class: 'muted', style: 'margin:0' }, 'Нужен для обновлений бота, версий Xray и панели.') : null, keys.map(input), H ? hostLinks(H, hostOn(H)) : null,
      page === 'install' ? h('div', { class: 'chips' }, btn('Сохранить', save, 'primary')) : [checkRow(page, keys), page === 'bcloud' || keys.some(k => S[k] && S[k].set) ? h('div', null, btn('Сохранить без проверки', save, 's ghost')) : null])); }
  const set = id => { const k = NCON[id][3]; return S[k] && S[k].set; }, ai = AI_NAMES.filter(([p]) => S[p + '_key'] && S[p + '_key'].set), r = id => st.res[id], val = k => S[k] && S[k].value;
  const row = id => [NCON[id][1], NCON[id][0], r(id) && !r(id).ok ? r(id).message : set(id) ? 'Подключён' : 'Не подключён', () => go('settings/connections/' + id), { bad: r(id) && !r(id).ok }];
  return h('div', { style: 'max-width:680px' }, D.st.issues && D.st.issues.length ? h('div', { class: 'notice', style: 'background:var(--warn-soft)' }, h('span', { class: 'i', style: 'color:var(--warn)' }, ic('sliders')),
    h('div', { class: 'grow' }, h('b', null, 'Чтобы начать'), D.st.issues.join(', '))) : null,
    hubGroup('Серверы', ['bcloud', 'luxhost', 'turtle'].map(row)),
    hubGroup('Сервисы', [row('cloudflare'), row('github'), S.ai_provider ? ['zap', 'Нейросети', ai.length ? ai.map(([, l]) => l).join(', ') : 'Нет ключа', () => go('settings/connections/ai')] : null]),
    hubGroup('Ноды', [['sliders', 'Установка нод', val('parallel') ? `Одновременно: ${val('parallel')}` : 'Сколько сразу, SSH-ключ, свой сайт', () => go('settings/connections/install')]]));
}

/* ═════════ Интерфейс и тема ═════════ */
const NLOOK = { emoji: ['Эмодзи и стикеры', 'grid'], avatar: ['Живая аватарка', 'contrast'] };
function setLook(page) {
  if (page === 'emoji') return h('div', { style: 'max-width:640px' }, isAdmin() ? emojiPack() || sk() : null);
  if (page === 'avatar') return h('div', { style: 'max-width:640px' }, isAdmin() ? avatarLive() || sk() : null);
  const E = D.emo, A = D.av; if (isAdmin()) { if (!E) emojiPack(); if (!A) avatarLive(); }
  const P = (E && E.packs) || [], full = P.filter(p => p.ready === p.total && !p.lost).length;
  return h('div', { style: 'max-width:640px' }, h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:18px' }, fld('Тема', seg([{ v: 'auto', l: 'Как в Telegram' }, { v: 'light', l: 'Светлая' }, { v: 'dark', l: 'Тёмная' }], themePref, v => { setTheme(v); render(); }, 'Тема'),
      'Только для вас, на всех ваших устройствах.'),
      canVibro() ? switchRow('Виброотклик', 'Короткая вибрация на нажатия и итог действия. Только на этом устройстве', vibroOn(), v => { setVibro(v); render(); }) : null,
      BobrIntro.can() && !WEB ? [switchRow('Заставка при открытии', 'Бобр за ноутбуком, раз в день. Только на этом устройстве', BobrIntro.on(), v => { BobrIntro.set(v); render(); }),
        h('div', { class: 'chips' }, [['Посмотреть', false], ['Как при аварии', true]].map(([l, bad]) => btn(l, () => { BobrIntro.open(); BobrIntro.hint(bad); BobrIntro.ready({ bad, buzz: () => haptic(bad ? 'warn' : 'tap') }); }, 's')))] : null),
    isAdmin() ? hubGroup('Для администратора', [
      ['grid', 'Эмодзи и стикеры', !P.length ? 'Наборы для Telegram' : full === P.length ? 'Все наборы загружены' : `Загружено ${full} из ${pl(P.length, 'набора', 'наборов', 'наборов')}`, () => go('settings/look/emoji')],
      ['contrast', 'Живая аватарка', A && A.on ? 'Показывает состояние' : 'Выключена', () => go('settings/look/avatar')],
      D.st.theme_global ? ['users', 'Оформление для всех', 'Сделать вашу тему общей', lookForAll] : null]) : null);
}
/* раздел настроек → его страницы */
const SPAGES = { notifications: NCAT, connections: NCON, look: NLOOK };
