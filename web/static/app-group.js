'use strict';
/* Новый интерфейс: группа целиком — автоматизация, проверка и починка, плагины нод, уборка; утренняя сводка. */

const tzNow = () => -new Date().getTimezoneOffset();
const numIn = (val, onset, attrs = {}) => h('input', { class: 'inp mono', inputmode: 'numeric', style: 'max-width:140px', value: String(val ?? ''), ...attrs,
  onchange: e => { const v = parseInt(e.target.value.replace(/\D/g, ''), 10); onset(Number.isFinite(v) ? v : 0); } });
/* выбор из словаря {значение: подпись} — длинные подписи на телефоне не влезают в сегменты */
const optSel = (opts, val, onset, label) => h('select', { class: 'sel', style: 'width:100%', 'aria-label': label, onchange: e => onset(e.target.value) },
  Object.entries(opts).map(([v, l]) => h('option', { value: v, selected: val === v || null }, l[0].toUpperCase() + l.slice(1))));
const hourSel = (val, onset, label) => h('select', { class: 'sel', 'aria-label': label || 'Час', value: String(val), onchange: e => onset(+e.target.value) },
  Array.from({ length: 24 }, (_, i) => h('option', { value: String(i) }, `${i}:00`)));
const area = (val, rows, oninput, ph) => h('textarea', { class: 'inp mono', rows: String(rows), spellcheck: 'false', placeholder: ph || '', oninput: e => oninput(e.target.value) }, val);
const section = (title, ...kids) => [h('div', { class: 'section-h' }, h('h2', null, title)), ...kids];

/* ═════════ Автоматизация ═════════ */
const osWhy = e => /Connection refused|timed out|No route to host/i.test(e) ? `Порт ${(/port (\d+)/.exec(e) || [0, 22])[1]} не отвечает боту` : e.replace(/^(SSH|apt): /, '');
function osLast(s) {   // чем кончилось последнее обновление серверов
  if (s.running) return h('div', null, h('b', null, 'Идёт обновление'), h('div', { class: 'muted' }, [s.now ? `сейчас ${s.now}` : 'готовлюсь', `готово ${(s.done || []).length}`, s.left ? `осталось ${s.left}` : ''].filter(Boolean).join(' · ')));
  if (!(s.done || []).length) return h('div', { class: 'muted' }, 'Ещё не запускали.');
  const bad = s.done.filter(x => x.error), need = s.done.filter(x => x.need), ok = s.done.filter(x => !x.error && !x.skip);
  return h('div', null, h('b', null, `Последний раз ${ago(s.at * 1000)}: ${pl(ok.length, 'сервер', 'сервера', 'серверов')}, пакетов ${ok.reduce((n, x) => n + (x.n || 0), 0)}`),
    need.length ? h('div', { style: 'color:var(--warn);margin-top:4px' }, 'Ждут перезагрузки: ' + need.map(x => x.name).join(', ')) : null,
    bad.length ? h('div', { style: 'margin-top:12px' }, h('b', null, `Не обновились: ${bad.length}`), bad.map(x => h('div', { style: 'margin-top:8px;overflow-wrap:anywhere' }, x.name,
      h('div', { class: 'muted' }, osWhy(x.error))))) : null,
    (s.noway || []).length ? h('div', { class: 'muted', style: 'margin-top:4px' }, 'Нет входа по SSH: ' + s.noway.join(', ')) : null);
}
/* SSH на нодах — только для бота */
function sshSection(g, a, save) {
  const s = a.ssh || {}, rows = s.rows || [], closed = rows.filter(x => x.state === 'closed'), hour = rows.filter(x => x.state === 'hour'), bad = rows.filter(x => x.state === 'err' || (x.err && x.state !== 'skip')), skip = rows.filter(x => x.state === 'skip');
  const again = () => { clearTimeout(sshSection.t); sshSection.t = setTimeout(() => api(`profiles/${g.id}/ssh`).then(r => { a.ssh = r; render(true); }).catch(() => {}), 4000); };
  if (s.busy) again();
  const act = (what, uuid, msg) => api(`profiles/${g.id}/ssh`, 'POST', { what, uuid }).then(() => { a.ssh = { ...s, busy: true }; toast(msg); render(); }).catch(x => toast('Не получилось', x.message, 'bad'));
  const toggle = v => { const go = async () => { await save({ ssh_lock: v }); a.ssh = { ...(a.ssh || {}), busy: true }; render(); };
    if (!v) return go();
    render();
    confirmAct({ title: 'Закрыть SSH для всех, кроме бота?', icon: ['shield', 'run'], ok: 'Закрыть', text: ['Вы сами по SSH на ноды тоже не войдёте: сначала нажмите «Открыть на час» или добавьте свой адрес.',
      'Каждый сервер закрывается на пробу: бот не смог войти заново — вход откроется сам через четыре минуты. Бот не появлялся трое суток — тоже откроется.'], fn: go }); };
  const t = x => new Date(x * 1000).toLocaleTimeString('ru', { hour: '2-digit', minute: '2-digit' });
  return [
    h('div', { class: 'list', style: 'margin-bottom:10px' }, switchRow('Только для бота', 'Подборщики паролей до серверов не достучатся. VPN и панель это не затрагивает', a.ssh_lock, toggle)),
    a.ssh_lock || rows.some(x => x.state === 'closed' || x.state === 'hour') ? sheet2(
      h('div', null, h('b', null, s.busy ? 'Обхожу серверы…' : closed.length ? `Закрыт: ${pl(closed.length, 'сервер', 'сервера', 'серверов')}` : hour.length ? 'Открыт на время' : 'Пока не закрыт'),
        hour.length ? h('div', { class: 'muted', style: 'margin-top:4px' }, hour.map(x => `${x.name} — открыт до ${t(x.until)}`).join(', ')) : null,
        skip.length ? h('div', { class: 'muted', style: 'margin-top:4px' }, `Не трогаю: ${skip.map(x => x.name).join(', ')} — там стоит бот или панель`) : null,
        bad.map(x => h('div', { style: 'color:var(--warn);margin-top:4px;overflow-wrap:anywhere' }, `${x.name}: ${x.err}`))),
      a.ssh_lock ? fld('Кого ещё пускать', h('input', { class: 'inp mono', 'data-k': 'sship', placeholder: 'например, 203.0.113.7', value: (a.ssh_ips || []).join(', '), onchange: e => save({ ssh_ips: e.target.value }) }), 'Ваши постоянные адреса через запятую. Мобильный интернет сюда не подойдёт: адрес там меняется.') : null,
      closed.length && !s.busy ? h('div', { class: 'chips' }, h('select', { class: 'sel', 'aria-label': 'Какую ноду открыть', onchange: e => { sshSection.pick = e.target.value; } },
          h('option', { value: '' }, 'все ноды'), closed.map(x => h('option', { value: x.uuid, selected: sshSection.pick === x.uuid || null }, x.name))),
        btn('Открыть на час', () => act('hour', closed.some(x => x.uuid === sshSection.pick) ? sshSection.pick : '', 'Открываю на час'), 's', 'clock')) : null,
      a.ssh_lock && bad.length && !s.busy ? h('div', null, btn('Попробовать ещё раз', () => act('retry', '', 'Пробую'), 's', 'retry')) : null) : null];
}
const sheet2 = (...kids) => h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:22px' }, ...kids);
/* короткий список: что сейчас включено — видно сразу, сами настройки на отдельных страницах (адрес group/<группа>/auto/<страница>) */
const ASET = { nodes: ['Обновление нод', 'up'], os: ['Обновление серверов', 'server'], ssh: ['Вход по SSH', 'key'], load: ['Нагрузка и онлайн', 'chart'], fix: ['Автоматический перезапуск', 'refresh'],
  rent: ['Аренда серверов', 'wallet'], scale: ['Докупка нод', 'plus'] };
const WDAYS = ['по понедельникам', 'по вторникам', 'по средам', 'по четвергам', 'по пятницам', 'по субботам', 'по воскресеньям'];
const whenText = (day, hour) => { const t = `${day == null ? 'каждый день' : WDAYS[day]} в ${hour}:00`; return t[0].toUpperCase() + t.slice(1); };
const dayText = d => new Date(d + 'T12:00:00').toLocaleDateString('ru-RU', { day: 'numeric', month: 'long' });
function groupAuto(g, page) {
  const key = 'a' + g.id, st = GD[key];
  if (!st) { GD[key] = { loading: true }; api(`profiles/${g.id}/auto`).then(r => { GD[key] = { a: r }; }).catch(e => { GD[key] = { err: e.message }; }).then(() => render(true)); }
  if (!st || st.loading) return h('div', { class: 'sk', style: 'height:300px' });
  if (st.err) return empty('alert', 'Не загрузилось', st.err, btn('Повторить', () => { delete GD[key]; render(); }, 'primary'));
  const a = st.a;
  const save = async patch => { try { Object.assign(a, await api(`profiles/${g.id}/auto`, 'POST', { ...patch, tz: tzNow() })); toast('Сохранено'); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); };
  return h('div', { style: 'max-width:760px' }, page ? AUTO_PAGE[page](g, a, save, st) : autoHub(g, a, st));
}
function autoHub(g, a, st) {
  const os = a.os_last || {}, need = (os.done || []).filter(x => x.need).length, osBad = (os.done || []).filter(x => x.error).length;
  const ssh = a.ssh || {}, rows = ssh.rows || [], closed = rows.filter(x => x.state === 'closed').length, hour = rows.filter(x => x.state === 'hour').length, sshBad = rows.filter(x => x.state === 'err' || (x.err && x.state !== 'skip')).length;
  const full = a.online_max ? (a.online || []).filter(x => !x.off && x.peak >= a.online_max).length : 0;
  const rs = D.rent[g.id], risk = (rs || []).filter(x => x.risk || (x.days_left <= 3 && !x.auto_renew)), next = rs && rs.length ? Math.max(0, Math.round(Math.min(...rs.map(x => x.days_left)))) : null;
  const srv = n => pl(n, 'сервер', 'сервера', 'серверов'), days = n => pl(n, 'день', 'дня', 'дней');
  // [что сейчас, требует внимания]
  const now = {
    nodes: [a.update ? whenText(a.weekday, a.hour) : 'Выключено', a.update && ((a.last || {}).failed || []).length],
    os: os.running ? ['Идёт сейчас'] : osBad ? [`Не обновились: ${srv(osBad)}`, 1] : need ? [`Ждут перезагрузки: ${srv(need)}`, 1] : [a.os ? whenText(a.os_day, a.os_hour) : 'Выключено'],
    ssh: ssh.busy ? ['Обхожу серверы…'] : a.ssh_lock && sshBad ? [`Не закрылся: ${srv(sshBad)}`, 1] : hour ? [`Открыт на время: ${srv(hour)}`] : [a.ssh_lock ? 'Только для бота' + (closed ? ` · ${srv(closed)}` : '') : 'Открыт для всех'],
    load: full ? [`Заполнены: ${pl(full, 'нода', 'ноды', 'нод')}`, 1] : [[a.load ? 'Бот следит' : 'Не следит', a.online_max ? `до ${a.online_max} онлайн на ноду` : ''].filter(Boolean).join(' · ')],
    fix: [luxOn() && a.lux_restart ? (a.mem_restart ? 'Xray и зависший сервер' : 'Зависший сервер') : a.mem_restart ? 'Xray, когда кончается память' : 'Выключен'],
    rent: rs == null ? ['Смотрю…'] : (D.rentErr || {})[g.id] ? ['Хостер не ответил', 1] : !rs.length ? ['Арендованных серверов нет'] : risk.length ? [`Скоро кончится аренда: ${srv(risk.length)}`, 1] : [`${srv(rs.length)} · ближайшая оплата ${next ? 'через ' + days(next) : 'сегодня'}`],
    scale: [a.scale === 'off' ? 'Не предлагать' : `Предлагать, не больше ${a.scale_max}`],
  };
  if (now.nodes[1]) now.nodes[0] = `Не обновились: ${pl(a.last.failed.length, 'нода', 'ноды', 'нод')}`;
  const row = k => { const [text, bad] = now[k];
    return h('button', { type: 'button', class: 'li', 'data-as': k, onclick: () => go(`group/${g.id}/auto/${k}`) }, h('div', { class: 'ic-tile' + (bad ? ' ns-bad' : '') }, ic(bad ? 'alert' : ASET[k][1])),
      h('div', { class: 'grow' }, h('div', { class: 't' }, ASET[k][0]), h('div', { class: 's' + (bad ? ' ns-badt' : '') }, text)), h('span', { class: 'chev' }, ic('chevR'))); };
  const group = (t, ks) => [h('div', { class: 'ns-g' }, t), h('div', { class: 'list', style: 'margin-bottom:18px' }, ks.map(row))];
  return [calmSection(g, st), group('Обслуживание', ['nodes', 'os', 'ssh']), group('Если нода не справляется', ['load', 'fix', 'scale']), group('Деньги', ['rent']),
    h('div', { class: 'list' }, h('button', { type: 'button', class: 'li', onclick: () => go('settings/summary') }, h('div', { class: 'ic-tile' }, ic('clock')),
      h('div', { class: 'grow' }, h('div', { class: 't' }, 'Утренняя сводка'), h('div', { class: 's' }, 'Одна на все группы')), h('span', { class: 'chev' }, ic('chevR'))))];
}
const daySel = (a, val, on, every) => h('select', { class: 'sel', 'aria-label': 'День', value: val == null ? '' : String(val), onchange: e => on(e.target.value === '' ? null : +e.target.value) },
  every ? h('option', { value: '' }, 'каждый день') : null, (a.weekdays || WD).map((d, i) => h('option', { value: String(i) }, d)));
const AUTO_PAGE = {
  nodes(g, a, save) {
    const last = a.last || {}, bad = last.failed || [];
    return [h('div', { class: 'list', style: 'margin-bottom:10px' }, switchRow('Автообновление', 'По одной ноде. Новая версия не вышла на связь — бот вернёт прежнюю и остановится', a.update, v => save({ update: v }))),
      a.update ? sheet2(fld('Когда', h('div', { class: 'chips' }, daySel(a, a.weekday, x => save({ weekday: x }), true), hourSel(a.hour, x => save({ hour: x }))), 'По часам этого устройства.'),
        last.date ? h('div', null, h('b', null, `Последний раз ${dayText(last.date)}`), h('div', { class: 'muted' }, last.tag ? `Версия ${last.tag}, обновлено нод: ${(last.done || []).length}` : 'Обновлять было нечего'),
          bad.map(x => h('div', { style: 'color:var(--warn);margin-top:4px;overflow-wrap:anywhere' }, `${x.name}: ${x.result || 'не обновилась'}`))) : null) : null];
  },
  os(g, a, save) {
    const run = () => confirmAct({ title: 'Обновить систему на серверах?', icon: ['up', 'run'], ok: 'Обновить', text: ['Все ноды группы на связи, по одному серверу. Займёт от нескольких минут до часа и больше, итог придёт в Telegram.',
      a.os_reboot ? 'Если серверу нужна перезагрузка, бот её сделает: нода пропадёт на минуту-две.' : 'Перезагружать серверы бот не будет.'],
      fn: async () => { await api(`profiles/${g.id}/os`, 'POST', {}); a.os_last = { ...(a.os_last || {}), running: true, now: '', done: [] }; render(); toast('Обновление началось'); } });
    return [h('div', { class: 'list', style: 'margin-bottom:10px' },
      switchRow('Обновлять систему', 'Раз в неделю свежие пакеты Ubuntu и Debian, по одному серверу. Docker и настройки бот не трогает', a.os, v => save({ os: v })),
      switchRow('Перезагружать, если нужно', 'Для нового ядра. Нода пропадает на минуту-две, следующая — когда эта вернулась. Сервер с ботом или панелью бот не перезагружает', a.os_reboot, v => save({ os_reboot: v }))),
    sheet2(a.os ? fld('Когда', h('div', { class: 'chips' }, daySel(a, a.os_day, x => save({ os_day: x })), hourSel(a.os_hour, x => save({ os_hour: x }))), 'По часам этого устройства.') : null, osLast(a.os_last || {}),
      h('div', null, (a.os_last || {}).running ? btn('Обновить состояние', () => { delete GD['a' + g.id]; render(); }, 's', 'refresh') : btn('Обновить сейчас', run, 's', 'up')))];
  },
  ssh: (g, a, save) => sshSection(g, a, save),
  load(g, a, save, st) {
    const on = a.online || [];
    return [h('div', { class: 'list', style: 'margin-bottom:10px' }, switchRow('Следить за нагрузкой', 'Процессор, память, диск и трафик раз в 15 минут. Нода на пределе 45 минут — бот напишет', a.load, v => save({ load: v }))),
      sheet2(fld('Онлайн на ноду, не больше', numIn(a.online_max, x => save({ online_max: x }), { placeholder: '0' }),
        a.online_max ? 'Бот напишет, когда онлайн 15 минут держится у предела.' : '0 — не следить. Поставьте чуть выше обычного пика ноды.'),
      on.length ? h('div', { class: 'list', style: 'background:var(--sheet-2)' }, (st.all ? on : on.slice(0, 6)).map(x => h('div', { class: 'li' },
        flag(x.country) ? h('span', { class: 'flag' }, flag(x.country)) : null, h('div', { class: 'grow' }, h('div', { class: 't' }, x.name), h('div', { class: 's' }, x.off ? 'выключена' : `сейчас ${x.now ?? '—'} · пик за сутки ${x.peak}`)),
        a.online_max && x.peak >= a.online_max * 0.9 ? h('span', { class: 'st ' + (x.peak >= a.online_max ? 'bad' : 'warn') }, x.peak >= a.online_max ? 'полна' : 'почти полна') : null))) : null,
      on.length > 6 ? btn(st.all ? 'Свернуть' : `Показать все ноды (${on.length})`, () => { st.all = !st.all; render(); }, 's') : null)];
  },
  fix: (g, a, save) => h('div', { class: 'list' },
    switchRow('Перезапускать Xray, когда кончается память', 'Память занята на 90% и больше, и держит её Xray: перезапуск с 3 до 6 утра, а от 96% сразу. Связь прервётся на несколько секунд. Не чаще раза в 12 часов', a.mem_restart, v => save({ mem_restart: v })),
    luxOn() ? switchRow('Перезапускать зависший сервер', `Нода пропала, а сервер не отвечает: бот перезапустит его через ${luxNames()} и напишет. Не чаще раза в 6 часов. Выключенные вами серверы не трогает`, a.lux_restart, v => save({ lux_restart: v })) : null),
  scale: (g, a, save) => sheet2(fld('Когда нода перегружена', seg([{ v: 'off', l: 'Только сообщить' }, { v: 'ask', l: 'Предлагать докупить' }], a.scale, x => save({ scale: x }), 'Докупка нод'),
      a.scale === 'off' ? 'Бот может предложить вторую ноду в той же стране.' : 'Раз в сутки на ноду и только для нод, купленных ботом. Без вашего подтверждения бот ничего не покупает.'),
    a.scale !== 'off' ? h('div', { class: 'row2' }, fld('Докупить не больше, нод', numIn(a.scale_max, x => save({ scale_max: Math.max(1, x) }))),
      fld('Оставлять на балансе, ₽', numIn(a.scale_floor, x => save({ scale_floor: x })))) : null),
  rent: (g, a, save) => [sheet2(fld('Автопродление серверов', seg([{ v: null, l: 'Не трогать' }, { v: true, l: 'Включать всем' }], a.renew === true ? true : null, x => save({ renew: x }), 'Автопродление'),
      'Если сервер кончится через 3 дня и сам не продлится, бот напишет в любом случае.'),
    fld('Предупредить, если денег хватит меньше чем на', seg([{ v: 0, l: 'никогда' }, { v: 3, l: '3 дня' }, { v: 7, l: 'неделю' }, { v: 14, l: '2 недели' }], a.bal_days, x => save({ bal_days: x }), 'Прогноз баланса'))), groupRent(g)],
};

/* ═════════ Страж подписок: раздача и перепродажа ═════════ */
function groupGuard(g) {
  const key = 'gd' + g.id, st = GD[key];
  if (!st) { GD[key] = { loading: true }; api(`profiles/${g.id}/guard`).then(r => { GD[key] = { a: r }; }).catch(e => { GD[key] = { err: e.message }; }).then(() => render(true)); }
  if (!st || st.loading) return h('div', { class: 'sk', style: 'height:300px' });
  if (st.err) return empty('alert', 'Не загрузилось', st.err, btn('Повторить', () => { delete GD[key]; render(); }, 'primary'));
  const a = st.a, last = a.last || {};
  const save = async patch => { try { st.a = await api(`profiles/${g.id}/guard`, 'POST', { ...patch, tz: tzNow() }); toast('Сохранено'); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); };
  const check = () => guardStart(g.id, r => { st.a = r; });
  if (a.running) guardWatch(g.id, r => { st.a = r; });
  const act = (f, what) => {
    const T = { revoke: ['Перевыпустить подписку?', 'Старая ссылка и ключи перестанут работать — пользователю нужно будет заново добавить подписку из бота продаж.', 'Перевыпустить', 'primary'],
      disable: ['Отключить пользователя?', 'Пользователь будет отключён в панели Remnawave. Включить обратно можно в самой панели.', 'Отключить', 'danger solid'],
      ok: ['Всё в порядке?', 'Бот больше не будет писать об этом пользователе — только если появится что-то критичное.', 'Да, всё в порядке', 'primary'] }[what];
    confirmAct({ title: T[0], text: T[1], ok: T[2], cls: T[3], icon: ['shield', what === 'disable' ? 'bad' : what === 'ok' ? 'run' : 'warn'],
      fn: async () => { const r = await api(`profiles/${g.id}/guard/users/${encodeURIComponent(f.key)}/${what}`, 'POST', {}); toast(r.msg); if (what === 'ok') f.ok = true; render(); } });
  };
  const sheet = (...kids) => h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:22px' }, ...kids);
  const found = last.found || [];
  return h('div', { style: 'max-width:760px' },
    section('Страж подписок',
      h('div', { class: 'list', style: 'margin-bottom:10px' }, switchRow('Следить за подписчиками', 'Раз в час бот смотрит подписчиков в панели: серверы и скрипты вместо приложений, IP подключений больше, чем устройств, смена устройств, раздача ссылки, круглосуточный трафик, хостинги, обход бана, сбор пробных периодов. Делиться в пределах лимита устройств — не нарушение. О подозрительных — сообщение с кнопками', a.on, v => save({ on: v }))),
      a.on ? sheet(
        fld('При критичных признаках', optSel(a.actions, a.auto, x => save({ auto: x }), 'Автодействие'),
          'Критичные — устройство-сервер (3x-ui, xray, curl…) или устройство отключённого пользователя. Бот действует, если признак повторился в следующей проверке. Давних клиентов без нарушений сам не трогает.'),
        fld('Ограниченный сквад', st.squads ? h('select', { class: 'sel', style: 'width:100%', 'aria-label': 'Ограниченный сквад', onchange: e => save({ squad: e.target.value }) },
          h('option', { value: '', selected: !a.squad || null }, 'не выбран'), st.squads.map(x => h('option', { value: x.uuid, selected: a.squad === x.uuid || null }, x.name)))
          : btn(a.squad ? 'Выбран · сменить' : 'Выбрать', e => busyBtn(e, async () => { try { st.squads = (await api(`profiles/${g.id}/guard/squads`)).squads; } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); }), 's'),
          'Мягкая мера: сюда переводят подозрительного вместо отключения. Создайте в панели сквад, например, с одной нодой. Через сутки без признаков бот вернёт прежние сквады.'),
        h('div', { class: 'row2' },
          fld('Трафик за сутки, ГБ', numIn(a.day_gb, x => save({ day_gb: x })), 'больше — подозрительно; 0 — не смотреть'),
          fld('Всплеск, во сколько раз', numIn(a.spike, x => save({ spike: x })), 'выше обычного; 0 — не смотреть')),
        h('div', { class: 'row2' },
          fld('Новых устройств за сутки', numIn(a.burst, x => save({ burst: x })), 'только у подписок без лимита устройств; 0 — не смотреть'),
          fld('Расход в час, ГБ', numIn(a.hour_gb, x => save({ hour_gb: x })), 'только подписки без лимита трафика; 0 — не смотреть')),
        h('div', { class: 'list', style: 'background:var(--sheet-2)' }, switchRow('Искать сканеры и госсети',
          'Подписку забирают день за днём, а VPN не пользуются — так собирают адреса нод для блокировки. ' + (a.gov && a.gov.n ? `Список госсетей: ${a.gov.n.toLocaleString('ru-RU')}, обновлён ${ago(a.gov.at * 1000)}` : 'Список госсетей загрузится при первой проверке'), a.scout, v => save({ scout: v }))),
        fld('Свои сети', h('textarea', { class: 'inp mono', rows: '3', spellcheck: 'false', placeholder: '203.0.113.0/24\nrostelecom-office', onchange: e => save({ nets: e.target.value }) }, a.nets || ''),
          'По одной в строке: IP, подсеть или слово из названия сети. Офис, свои серверы — эти адреса не считаются признаком.'),
        Object.keys(a.fp || {}).length || (a.mute || []).length ? h('div', { class: 'fld' }, h('label', null, 'Признаки, которые ошибаются'),
          h('div', { class: 'list', style: 'background:var(--sheet-2)' }, [...new Set([...(a.mute || []), ...Object.keys(a.fp || {})])].map(k => switchRow(a.signs[k][0].toUpperCase() + a.signs[k].slice(1),
            ((a.fp || {})[k] ? `«всё в порядке» нажато раз: ${a.fp[k]}. ` : '') + (a.mute.includes(k) ? 'Не учитывается' : 'Учитывается'), !a.mute.includes(k), v => save({ mute: v ? a.mute.filter(x => x !== k) : [...a.mute, k] }))))) : null,
        fld('Какие подписки проверять', h('input', { class: 'inp mono', value: a.names ?? '', placeholder: 'все', spellcheck: 'false', onchange: e => save({ names: e.target.value.trim() }) }),
          'Шаблон имени (регулярное выражение). По умолчанию — подписки бота продаж: BOBR_123… и 160_123…; test, bridge_…, statistics и другие системные не проверяются. Пусто — все.'),
        a.admin ? h('div', { class: 'list', style: 'background:var(--sheet-2)' }, switchRow('Писать, только если согласна нейросеть',
          a.ai_ready ? 'Нейросеть разбирает подозрительного до сообщения. Считает, что клиент в норме, — бот не пишет, он виден только в «Страже». О критичном (сервер, устройство отключённого) пишет всегда, как и если нейросеть не ответила. Имени, TG ID, HWID и полных IP она не видит. До 60 разборов в сутки на группу'
            : 'Нужен ключ нейросети — задайте его в «Подключениях»', a.ai, v => save({ ai: v })),
          switchRow('Итог дня от нейросети', a.ai_ready ? 'В полночь по времени группы нейросеть разбирает всех подозрительных за сутки и присылает одно сообщение: с кем действовать, кого понаблюдать, где ложная тревога. Один запрос к нейросети в сутки'
            : 'Нужен ключ нейросети — задайте его в «Подключениях»', a.night, v => save({ night: v }))) : null) : h('div', { style: 'margin-bottom:22px' })),
    a.on || found.length ? section('Последняя проверка',
      h('div', { class: 'chips', style: 'margin-bottom:10px' },
        a.running ? guardRunning(a.running) : h('span', { class: 'faint' }, last.at ? `${ago(last.at * 1000)} · подписок ${last.users ?? '—'}` + (last.skipped ? ` (ещё ${last.skipped} не по шаблону)` : '') + `, устройств ${last.devices ?? '—'}` : 'ещё не было'),
        a.running ? null : btn('Проверить сейчас', check, 's', 'radar'), btn('Открыть раздел «Страж»', () => go('guard/' + g.id), 's', 'shield')),
      last.error ? h('div', { class: 'err', role: 'alert', style: 'margin-bottom:10px' }, 'Панель не ответила: ' + last.error) : null,
      last.dev_err ? h('div', { class: 'hint', style: 'margin-bottom:10px' }, 'Список устройств панель не отдала — проверяю только трафик. ' + last.dev_err) : null,
      found.length ? h('div', { class: 'list' }, found.map(f => h('div', { class: 'li', style: 'align-items:flex-start' },
        h('span', { class: 'st ' + (f.level === 'crit' ? 'bad' : 'warn') }, f.level === 'crit' ? 'критично' : 'внимание'),
        h('div', { class: 'grow', style: 'min-width:0' },
          h('div', { class: 't' }, f.name + (f.ok ? ' · отмечен «всё в порядке»' : '')),
          h('div', { class: 's' }, `устройств ${f.devices}` + (f.limit ? ` из ${f.limit}` : '') + (f.ips ? ` · IP сейчас ${f.ips}` : '') + (f.tg ? ` · TG ${f.tg}` : '')),
          f.reasons.slice(0, 5).map(r => h('div', { class: 's' }, '• ' + r)),
          h('div', { class: 'chips', style: 'margin-top:8px' },
            btn('Перевыпустить', () => act(f, 'revoke'), 's'), btn('Отключить', () => act(f, 'disable'), 's'),
            f.ok ? null : btn('Всё в порядке', () => act(f, 'ok'), 's')))))) : last.at ? empty('shield', 'Подозрительных нет', 'Бот напишет, если кто-то начнёт раздавать или перепродавать подписку.') : null) : null);
}

/* ═════════ Проверка и починка ═════════ */
function groupMon(g) {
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
  const save = e => busyBtn(e, async () => {
    try {
      const r = await api(`profiles/${g.id}/monitor`, 'POST', { mon_sub: S.sub, mon_mode: S.mode, mon_steps: S.order.filter(k => S.on.has(k)), mon_script: S.script, mon_port: S.port,
        mon_old: S.old, mon_precheck: S.pre, mon_max_buys: S.max, mon_buy: S.buy, mon_buy_last: S.last, mon_skip: S.skip, mon_ai: S.ai });
      toast('Сохранено', r.resync ? 'Записываю подписку на чекеры — результаты примерно через минуту' : null); delete GD[key]; delete LK[g.id]; D.mon = await api('monitor'); render();
    } catch (x) { toast('Не получилось', x.message, 'bad'); }
  });
  const notify = async (patch, msg) => { try { await api(`profiles/${g.id}/monitor/notify`, 'POST', patch); D.mon = await api('monitor'); toast(msg); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); };
  const muted = (m.mon_mute || []).length;
  let n = 0;
  const MODE_SUB = { watch: 'только отметка в интерфейсе', notify: 'сообщение в чат', ask: 'сообщение с кнопками «Починить», «Новая нода», «Не трогать»', auto: 'шаги ниже по порядку, без вопросов' };
  return h('div', { style: 'max-width:760px' },
    h('div', { class: 'list', style: 'margin-bottom:22px' },
      switchRow('Сообщения в Telegram', m.mon_quiet ? 'выключены для всей группы' : muted ? `без уведомлений: ${pl(muted, 'нода', 'ноды', 'нод')}` : 'когда нода упала, ожила и что сделала починка',
        !m.mon_quiet, v => notify({ quiet: !v }, v ? 'Уведомления включены' : 'Уведомления выключены')),
      switchRow('Мерить скорость нод', 'три раза в день чекер качает через каждую ноду 10 МБ; о медленных бот напишет', m.mon_speed !== false, speedSw),
      muted ? dangerRow('bell', 'Заглушённые ноды', `${muted}: проверяются и чинятся молча`, btn('Включить всем', () => notify({ clear: true }, 'Уведомления нод включены'), 's')) : null),
    section('Подписка для проверки', h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:22px' },
      fld('Ссылка подписки', h('input', { class: 'inp mono', type: 'password', autocomplete: 'off', 'data-k': 'msub', value: S.sub, oninput: e => { S.sub = e.target.value.trim(); },
        placeholder: m.sub_hint ? `сохранена ${m.sub_hint} · введите новую, чтобы заменить («-» — убрать)` : 'https://…' }),
        'Отдельный пользователь панели со всеми сквадами нод. Бот запишет его подписку на все чекеры.'))),
    m.sub_hint ? lookCard(g.id) : null,
    section('Когда нода недоступна', h('div', { class: 'list', role: 'radiogroup', style: 'margin-bottom:22px' }, Object.entries(D.mon.modes).map(([k, t]) =>
      h('button', { type: 'button', class: 'li', role: 'radio', 'aria-checked': String(S.mode === k), onclick: () => { S.mode = k; render(); } },
        h('span', { class: 'cb-m' + (S.mode === k ? ' on' : ''), style: 'border-radius:50%' }, S.mode === k ? ic('check') : null),
        h('div', { class: 'grow' }, h('div', { class: 't' }, t[0].toUpperCase() + t.slice(1)), h('div', { class: 's', style: 'white-space:normal' }, MODE_SUB[k] || '')))))),
    h('div', { class: 'section-h' }, h('h2', null, 'Шаги починки'), h('span', { class: 'faint', style: 'font-size:13px' }, `${S.on.size} из ${S.order.length} · сверху вниз`)),
    h('div', { class: 'list', style: 'margin-bottom:8px' }, S.order.map((k, i) => { const on = S.on.has(k);
      return [h('div', { class: 'li', style: 'flex-wrap:wrap' }, toggle(on, v => { v ? S.on.add(k) : S.on.delete(k); render(); }, D.mon.steps[k]),
        h('div', { class: 'grow', style: 'flex:1 1 160px' }, h('div', { class: 't', style: on ? '' : 'color:var(--ink-3)' }, (on ? (++n) + '. ' : '') + D.mon.steps[k][0].toUpperCase() + D.mon.steps[k].slice(1))),
        arrows(S.order, i)),
      on && k === 'script' ? h('div', { class: 'li' }, fld('Чем переустановить', h('select', { class: 'sel', value: String(S.script ?? ''), onchange: e => { S.script = e.target.value ? +e.target.value : null; } },
        h('option', { value: '' }, 'Встроенный установщик'), (D.mon.scripts || []).map(x => h('option', { value: String(x.id) }, x.title))))) : null,
      on && k === 'mask' ? h('div', { class: 'li' }, fld('Порт для клиентов', h('input', { class: 'inp mono', inputmode: 'numeric', style: 'max-width:140px', value: S.port, oninput: e => { S.port = e.target.value.replace(/\D/g, ''); } }))) : null];
    })),
    h('p', { class: 'muted', style: 'margin:0 0 22px;font-size:13px' }, 'После каждого шага бот ждёт две проверки (~10 мин): ожила — готово, нет — следующий. Смена IP — только для нод, купленных ботом.'),
    h('div', { class: 'list', style: 'margin-bottom:22px' }, switchRow('Порядок подбирает нейросеть', 'Начнёт с шага, который вернее поможет при этом виде блокировки. Только из включённых выше; платные — всегда последними и с вашего согласия. Нейросеть не подключена — порядок ваш', S.ai, v => { S.ai = v; render(); })),
    section('Конфигурация новой ноды',
      h('div', { class: 'list', style: 'margin-bottom:10px' }, S.buy.map((c, i) => h('div', { class: 'li' }, h('div', { class: 'grow' }, h('div', { class: 't' }, `${i + 1}. ${BL(c)}`)), arrows(S.buy, i, true)))),
      h('div', { class: 'chips', style: 'margin-bottom:12px' }, S.buy.some(x => x.type === 'same') ? null : btn('Как у старой', () => addBuy({ type: 'same' }), 's', 'plus'),
        btn('Готовый тариф', pickPreset, 's', 'plus'), btn('Своя конфигурация', pickCustom, 's', 'plus')),
      h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:22px' },
        fld('Если не подошёл ни один', optSel(D.mon.buy_last, S.last, v => { S.last = v; }, 'Запасной вариант')),
        fld('Старый сервер после замены', optSel(D.mon.old, S.old, v => { S.old = v; }, 'Старый сервер'),
          'Удалённый в Bobr Cloud сервер не вернуть.'),
        fld('Покупок за сутки, не больше', h('input', { class: 'inp mono', inputmode: 'numeric', style: 'max-width:140px', value: S.max, oninput: e => { S.max = e.target.value.replace(/\D/g, ''); } }), `Сегодня куплено: ${m.buys_today}.`),
        fld('Если IP нового сервера уже заблокирован', optSel(D.mon.precheck || {}, S.pre, v => { S.pre = v; }, 'Заблокированный IP'),
          'Перед установкой бот проверяет новый IP с чекеров в России — после покупки и после смены IP.'))),
    section('Не проверять', h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:22px' },
      fld('Группы подписки (балансировщики)', h('input', { class: 'inp', 'data-k': 'mskip', value: S.skip, placeholder: 'АВТО-ВЫБОР, NORMAL', oninput: e => { S.skip = e.target.value; } }),
        'Через запятую, достаточно части названия: общий балансировщик повторяет ноды, которые и так проверяются.'))),
    h('div', { class: 'chips' }, btn('Сохранить', save, 'primary'), btn('Сбросить', () => { delete GD[key]; render(); }), btn('Чекеры', () => go('settings/checkers'), 'ghost', 'radar')),
    m.sub_hint ? h('div', { style: 'margin-top:28px' }, spareCard(g.id), compareCard(g.id)) : null);
}

/* ═════════ Плагины нод ═════════ */
const PDUR = [{ v: 900, l: '15 мин' }, { v: 3600, l: '1 ч' }, { v: 6 * 3600, l: '6 ч' }, { v: 86400, l: 'сутки' }, { v: 3 * 86400, l: '3 дня' }, { v: 7 * 86400, l: 'неделя' }, { v: 30 * 86400, l: 'месяц' }];
const DUNIT = [{ v: 60, l: 'мин' }, { v: 3600, l: 'ч' }, { v: 86400, l: 'дней' }];
/* срок в секундах → «1 ч 30 мин» */
function durText(sec) {
  const d = Math.floor(sec / 86400), hh = Math.floor(sec % 86400 / 3600), m = Math.round(sec % 3600 / 60);
  return [d && pl(d, 'день', 'дня', 'дней'), hh && hh + ' ч', m && m + ' мин'].filter(Boolean).join(' ') || '1 мин';
}
/* срок бана: быстрые значения + своё число с единицей */
let banDraft = null;
function banDuration(cur, onpick) {
  if (!banDraft || banDraft.cur !== cur) { const u = cur % 86400 === 0 ? 86400 : cur % 3600 === 0 ? 3600 : 60; banDraft = { cur, u, n: String(cur / u) }; }
  const S = banDraft;
  const known = PDUR.some(x => x.v === cur);
  const apply = () => { const v = Math.round(parseFloat(String(S.n).replace(',', '.')) * S.u); if (!(v >= 60 && v <= 30 * 86400)) return toast('Срок бана: от 1 минуты до 30 дней', '', 'bad'); onpick(v); };
  return h('div', null,
    seg(PDUR, cur, onpick, 'Срок бана'),
    h('div', { class: 'muted', style: 'margin:8px 0 6px' }, 'Сейчас: ' + durText(cur) + (known ? '' : ' (своё значение)')),
    h('div', { class: 'chips', style: 'align-items:center' },
      h('input', { class: 'inp mono', 'data-k': 'tbdur', type: 'text', inputmode: 'decimal', style: 'width:90px', value: S.n, 'aria-label': 'Свой срок бана', oninput: e => { S.n = e.target.value; } }),
      seg(DUNIT, S.u, v => { S.u = v; render(true); }, 'Единица срока'),
      btn('Задать', apply, 's')));
}
function groupPlugins(g) {
  const key = 'p' + g.id, st = GD[key];
  const load = () => { GD[key] = { loading: true }; api(`profiles/${g.id}/plugins`).then(r => { GD[key] = { p: r }; }).catch(e => { GD[key] = { err: e.message }; }).then(() => render(true)); };
  if (!st) load();
  if (!st || st.loading) return h('div', { class: 'sk', style: 'height:300px' });
  if (st.err) return empty('alert', 'Плагины не загрузились', st.err, btn('Повторить', load, 'primary'));
  const P = st.p, F = st.f || (st.f = { ignore: (P.torrent.ignore_ips || []).join('\n'), ig: P.ingress.manual.join('\n'), egIps: P.egress.manual_ips.join('\n'), egPorts: P.egress.manual_ports.join('\n') });
  const done = r => { GD[key] = { p: r }; render(); };
  const save = async (patch, msg) => { try { done(await api(`profiles/${g.id}/plugins`, 'POST', patch)); toast(msg); } catch (x) { toast('Не получилось', x.message, 'bad'); render(); } };
  const preset = async (kind, id, on) => { try { done(await api(`profiles/${g.id}/plugins/preset`, 'POST', { kind, id, on })); toast(on ? 'Пресет добавлен' : 'Пресет убран'); } catch (x) { toast('Не получилось', x.message, 'bad'); render(); } };
  const all = P.total > 0 && P.bound === P.total, T = P.torrent, I = P.ingress, E = P.egress;
  const sheet = (...kids) => h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:10px' }, ...kids);
  return h('div', { style: 'max-width:760px' },
    h('div', { class: 'list', style: 'margin-bottom:22px' }, dangerRow('layers', P.exists ? `Нод под плагином: ${P.bound} из ${P.total}` : 'Плагин ещё не создан',
      P.exists ? `${P.name} · новые ноды бот привязывает сам` : 'Создастся при первом включении функции',
      P.exists && !all ? btn('Привязать ко всем', () => P.foreign.length
        ? modal({ title: 'У части нод другой плагин', icon: ['layers', 'warn'], body: `${P.foreign.slice(0, 5).join(', ')}${P.foreign.length > 5 ? '…' : ''} — у ноды может быть только один плагин. Заменить на этот?`,
          actions: [{ l: 'Только свободные', fn: c => { c(); save({ bind: false }, 'Привязано'); } }, { l: 'Заменить', cls: 'primary', fn: c => { c(); save({ bind: true }, 'Привязано'); } }] })
        : save({ bind: false }, 'Привязано'), 's primary') : P.exists ? h('span', { class: 'st ok' }, 'все') : null)),
    section('Блокировка торрентов',
      h('div', { class: 'list', style: 'margin-bottom:10px' }, switchRow('Torrent Blocker', 'IP пользователя банится после первого торрент-пакета (nftables на ноде)', T.on, v => save({ torrent: { on: v } }, v ? 'Включено' : 'Выключено'))),
      T.on ? sheet(fld('Срок бана', banDuration(T.duration, x => save({ torrent: { duration: x } }, 'Срок бана: ' + durText(x)))),
        fld('Не банить эти IP (по одному в строке)', area(F.ignore, 3, x => { F.ignore = x; })),
        h('div', { class: 'chips' }, btn('Сохранить исключения', () => save({ torrent: { ignore_ips: F.ignore } }, 'Сохранено'), 's'), btn('Срабатывания', () => torrentStats(g), 's', 'activity'))) : null,
      T.on ? tbHook(g) : null,
      h('div', { style: 'margin-bottom:12px' })),
    section('Фильтр входящих',
      h('div', { class: 'list', style: 'margin-bottom:10px' }, switchRow('Ingress Filter', I.count ? `в списке ${I.count} подсетей — сканеры не получают ответа от ноды` : 'список пуст — включите пресет', I.on, v => save({ ingress: { on: v } }, v ? 'Включено' : 'Выключено')),
        I.presets.map(x => switchRow(x.title, x.on ? `${x.sub} · ${x.count} подсетей` : x.sub, x.on, v => preset('ingress', x.id, v)))),
      sheet(fld('Свои адреса и подсети IPv4', area(F.ig, 3, x => { F.ig = x; })),
        h('div', { class: 'chips' }, btn('Сохранить свои адреса', () => save({ ingress: { manual: F.ig } }, 'Сохранено'), 's'),
          I.presets.some(x => x.on) ? btn('Обновить пресеты', async e => busyBtn(e, async () => { for (const x of I.presets.filter(y => y.on)) await preset('ingress', x.id, true); }), 's', 'refresh') : null)),
      h('div', { style: 'margin-bottom:12px' })),
    section('Фильтр исходящих',
      h('div', { class: 'list', style: 'margin-bottom:10px' }, switchRow('Egress Filter', 'Куда серверу ноды нельзя подключаться: взломанный аккаунт не уйдёт в частные сети и не начнёт рассылать спам', E.on, v => save({ egress: { on: v } }, v ? 'Включено' : 'Выключено')),
        E.presets.map(x => switchRow(x.title, x.sub, x.on, v => (v && x.id === 'private')
          ? confirmAct({ title: 'Закрыть частные сети?', icon: ['shield', 'warn'], ok: 'Закрыть', text: 'Если у серверов нод внутренняя сеть провайдера или DNS в этих диапазонах, ноды потеряют связь. На обычных VPS это безопасно.', fn: async () => preset('egress', x.id, true) })
          : preset('egress', x.id, v)))),
      sheet(fld('Свои адреса и подсети (IPv4 / IPv6)', area(F.egIps, 2, x => { F.egIps = x; })), fld('Свои порты', area(F.egPorts, 1, x => { F.egPorts = x; })),
        h('div', { class: 'chips' }, btn('Сохранить свои списки', () => save({ egress: { manual_ips: F.egIps, manual_ports: F.egPorts } }, 'Сохранено'), 's')))));
}
/* вебхук срабатываний в VPN-бот: формат xray-torrent-blocker, бот шлёт его сам по отчётам панели */
function tbHook(g) {
  const key = 'tb' + g.id, st = GD[key];
  const load = () => { GD[key] = { loading: true }; api(`profiles/${g.id}/torrent-hook`).then(r => { GD[key] = { w: r }; }).catch(e => { GD[key] = { err: e.message }; }).then(() => render(true)); };
  if (!st) load();
  if (!st || st.loading) return h('div', { class: 'sk', style: 'height:120px;margin-bottom:10px' });
  if (st.err) return h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('alert')), h('div', null, h('b', null, 'Вебхук не загрузился'), st.err));
  const W = st.w, F = st.f || (st.f = { url: '', header: W.header || '', open: !W.set });
  const save = async (patch, msg, e) => { const b = e && e.currentTarget; if (b) b.classList.add('busy');
    let ok = false;
    try { GD[key] = { w: await api(`profiles/${g.id}/torrent-hook`, 'POST', patch), f: { ...F, open: false, url: '' } }; ok = true; toast(msg); } catch (x) { toast('Не получилось', x.message, 'bad'); }
    if (b) b.classList.remove('busy'); render(); return ok; };
  const test = async e => { const b = e.currentTarget; if (b.dataset.u && !F.tu) return toast('Укажите клиента', 'Telegram ID или имя в панели', 'bad'); b.classList.add('busy');
    try { const r = await api(`profiles/${g.id}/torrent-hook/test`, 'POST', e.currentTarget.dataset.u ? { user: F.tu || '' } : {}); r.ok ? toast('Доходит', r.note) : toast('Не доходит', r.error, 'bad'); } catch (x) { toast('Не получилось', x.message, 'bad'); }
    b.classList.remove('busy'); };
  const state = !W.set ? null : W.paused ? h('span', { class: 'st warn' }, 'пауза') : W.last_err ? h('span', { class: 'st bad' }, 'не доходит') : h('span', { class: 'st ok' }, 'работает');
  return h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:10px;min-width:0' },
    h('div', { style: 'display:flex;gap:10px;align-items:flex-start' }, h('div', { style: 'flex:1;min-width:0' }, h('b', null, 'Вебхук в ваш VPN-бот'),
      h('div', { class: 'hint', style: 'margin-top:4px' }, 'Бот сообщит клиенту о блокировке сам. Срабатывания уходят в формате xray-torrent-blocker: username, ip, server, action, duration, timestamp — примерно через полминуты.')), state),
    W.set ? h('div', { class: 's muted', style: 'overflow-wrap:anywhere' }, [W.url, W.sent ? 'отправлено ' + W.sent : 'пока ничего не отправлено', W.last_ok ? 'последнее ' + ago(W.last_ok * 1000) : ''].filter(Boolean).join(' · ')) : null,
    W.last_err ? h('div', { class: 'err' }, W.last_err + '. Бот повторяет отправку сам.') : null,
    W.replay ? h('div', { class: 's muted' }, `Последняя рассылка прошлых: ${W.replay.sent} из ${W.replay.records}, клиентов ${W.replay.clients}` + (W.replay.failed ? `, ошибок ${W.replay.failed}: ${(W.replay.errors || [])[0] || ''}` : '') + (W.replay.at ? ' · ' + ago(W.replay.at * 1000) : '')) : null,
    F.open ? [
      fld('Webhook URL', h('input', { class: 'inp mono', 'data-k': 'tbhurl', value: F.url, placeholder: W.set ? 'пусто — оставить прежний' : 'https://bot.example.com/api/webhook/…', autocomplete: 'off', spellcheck: 'false',
        oninput: e => { F.url = e.target.value.trim(); } }), 'Скопируйте из настроек Torrent Blocker в админке вашего бота. Адрес — это доступ: бот хранит его у себя и целиком не показывает.'),
      fld('Заголовок авторизации', h('input', { class: 'inp mono', value: F.header, placeholder: 'можно пусто, например Authorization: Bearer токен', autocomplete: 'off', spellcheck: 'false',
        oninput: e => { F.header = e.target.value; } }), 'Нужен, только если ваш бот просит заголовок; обычно секрет уже в адресе.'),
      fld('Что передавать как username', seg([{ v: 'username', l: 'Имя в панели' }, { v: 'email', l: 'Email из Xray' }, { v: 'tgid', l: 'Telegram ID' }, { v: 'rid', l: 'Номер в панели' }], W.who, v => { W.who = v; render(); }, 'username'),
        'Как ваш бот находит клиента. Обычно — имя пользователя в панели Remnawave; «Номер в панели» — числовой ID клиента в Remnawave (его ждут боты, которые хранят клиентов по remnawave_id, например bobrgo); «Telegram ID» — если бот ждёт только число (из поля Telegram ID клиента или из имени вида 1_304403447).'),
      fld('Как называть сервер', seg([{ v: 'name', l: 'Имя' }, { v: 'flag', l: 'Флаг + имя' }, { v: 'full', l: 'Флаг + имя + адрес' }], W.srv, v => { W.srv = v; render(); }, 'Сервер'),
        'Что клиент увидит в поле «Сервер»: например «DE-1», «🇩🇪 DE-1» или «🇩🇪 DE-1 (de1.example.com)». Страна и адрес берутся из ноды в панели.'),
      h('div', { class: 'chips', style: 'margin:0;padding:0' }, btn('Сохранить', e => save({ ...(F.url ? { url: F.url } : {}), header: F.header, who: W.who, srv: W.srv }, 'Вебхук сохранён', e), 'primary', null, { disabled: !W.set && !F.url }),
        W.set ? btn('Отмена', () => { F.open = false; render(); }, 's ghost') : null)]
      : h('div', { class: 'chips', style: 'margin:0;padding:0' },
        btn('Проверить', test, 's', 'zap'),
        h('input', { class: 'inp mono', style: 'max-width:170px', placeholder: 'Telegram ID или имя', value: F.tu || '', autocomplete: 'off', oninput: e => { F.tu = e.target.value.trim(); } }),
        btn('Срабатывание клиенту', e => { e.currentTarget.dataset.u = '1'; return test(e); }, 's', 'zap'),
        btn('Разослать прошлые', async () => { let c; try { c = await api(`profiles/${g.id}/torrent-hook/replay`, 'POST', { limit: 20, dry: true }); } catch (x) { return toast('Не получилось', x.message, 'bad'); }
          if (!c.records) return toast('Прошлых срабатываний нет', 'В панели пока нет записей Torrent Blocker', 'bad');
          confirmAct({ title: 'Разослать прошлые срабатывания?', icon: ['zap', 'warn'], ok: 'Разослать', text: `Последние ${c.records} срабатываний (клиентов: ${c.clients}) уйдут в ваш бот так, как будто они только что произошли. Клиенты получат уведомления о блокировке.`,
            fn: async () => { const r = await api(`profiles/${g.id}/torrent-hook/replay`, 'POST', { limit: 20 }); W.replay = r; r.failed ? toast('Дошло не всё', `${r.sent} из ${r.records}. ${r.errors[0] || ''}`, 'bad') : toast('Разослано', `${r.sent} из ${r.records}, клиентов: ${r.clients}`); render(); } }); }, 's', 'zap'), btn('Изменить', () => { F.open = true; render(); }, 's', 'sliders'),
        btn(W.paused ? 'Включить' : 'Пауза', e => save({ paused: !W.paused }, W.paused ? 'Вебхук включён' : 'Вебхук на паузе', e), 's'),
        btn('Убрать', () => confirmAct({ title: 'Убрать вебхук?', icon: ['trash', 'warn'], ok: 'Убрать', text: 'Бот перестанет отправлять срабатывания Torrent Blocker в ваш VPN-бот.',
          fn: async () => { GD[key] = { w: await api(`profiles/${g.id}/torrent-hook`, 'POST', { off: true }) }; render(); toast('Вебхук убран'); } }), 's danger')));
}
async function torrentStats(g) {
  let S; try { S = await api(`profiles/${g.id}/plugins/stats`); } catch (x) { return toast('Не загрузилось', x.message, 'bad'); }
  const close = modal({ title: 'Срабатывания торрент-блока', icon: ['activity', 'run'], body: h('div', null,
    h('p', { style: 'margin:0 0 12px' }, `За сутки ${S.day}, всего ${S.total}, пользователей ${S.users}. Нажмите на запись, чтобы снять бан раньше срока.`),
    S.recent.length ? h('div', { class: 'list', style: 'background:var(--sheet-2)' }, S.recent.slice(0, 30).map(x => h('button', { type: 'button', class: 'li', disabled: !x.ip,
      onclick: () => confirmAct({ title: 'Разблокировать?', icon: ['shield', 'run'], ok: 'Разблокировать', text: `${x.ip} снова сможет подключаться ко всем нодам.`,
        fn: async () => { await api(`profiles/${g.id}/plugins/unblock`, 'POST', { ip: x.ip }); toast('Разблокирован', x.ip); close(); } }) },
      h('div', { class: 'grow' }, h('div', { class: 't mono' }, x.user || '—'), h('div', { class: 's' }, [x.ip, x.node, x.at ? new Date(x.at).toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : ''].filter(Boolean).join(' · '))))))
      : h('div', { class: 'muted' }, 'Срабатываний пока не было.')) });
}

/* ═════════ Уборка ═════════ */
function groupCleanup(g) {
  const key = 'c' + g.id, st = GD[key];
  const load = () => { GD[key] = { loading: true }; api(`profiles/${g.id}/cleanup`).then(r => { GD[key] = { c: r }; }).catch(e => { GD[key] = { err: e.message }; }).then(() => render(true)); };
  if (!st) load();
  if (!st || st.loading) return h('div', { class: 'sk', style: 'height:200px' });
  if (st.err) return empty('alert', 'Не удалось проверить', st.err, btn('Повторить', load, 'primary'));
  const C = st.c;
  const delServer = x => confirmTyped({ title: `Удалить ${x.name || x.ip}?`, word: x.name || x.ip, ok: 'Удалить сервер',
    text: 'Сервер удалится в Bobr Cloud вместе с нодой, хостами и A-записью. Отменить нельзя.',
    fn: async () => { await api(`profiles/${g.id}/cleanup/servers/${x.id}`, 'POST', {}); toast('Удалено'); load(); refreshSoon(); } });
  const delNode = x => confirmTyped({ title: `Убрать ${x.name} из панели?`, word: x.name, ok: 'Убрать',
    text: 'Нода, её хосты и A-запись. Сам сервер бот не трогает — он куплен не через бота.',
    fn: async () => { await api(`profiles/${g.id}/nodes/${x.uuid}`, 'DELETE'); toast('Убрано'); load(); refreshSoon(); } });
  if (!C.servers.length && !C.dead.length) return empty('check', 'Убирать нечего', 'Все оплаченные серверы в панели, мёртвых нод нет. Бот проверяет это каждые 6 часов и напишет, если что-то найдётся.');
  return h('div', { style: 'max-width:760px' },
    C.servers.length ? section('Оплачиваются впустую', h('p', { class: 'muted', style: 'margin:0 0 10px' }, `${rubK(C.waste_kop)} в месяц за серверы, которых нет в панели.`),
      h('div', { class: 'list', style: 'margin-bottom:22px' }, C.servers.map(x => h('div', { class: 'li', style: 'flex-wrap:wrap' }, h('span', { class: 'flag' }, x.flag || ''),
        h('div', { class: 'grow', style: 'flex:1 1 200px' }, h('div', { class: 't' }, x.name || x.ip), h('div', { class: 's', style: 'white-space:normal' }, `${x.why} · ${rubK(x.price_kop)}/мес`)),
        btn('Удалить', () => delServer(x), 's danger'))))) : null,
    C.dead.length ? section('Ноды без связи', h('p', { class: 'muted', style: 'margin:0 0 10px' }, 'Купленные ботом удаляются вместе с сервером, остальные — только из панели.'),
      h('div', { class: 'list' }, C.dead.map(x => h('div', { class: 'li', style: 'flex-wrap:wrap' },
        h('div', { class: 'grow', style: 'flex:1 1 200px' }, h('div', { class: 't' }, x.name), h('div', { class: 's' }, `${x.address} · нет связи ${pl(x.days, 'день', 'дня', 'дней')}`)),
        btn(x.server_id ? 'Удалить' : 'Убрать', () => x.server_id ? delServer({ id: x.server_id, name: x.name }) : delNode(x), 's danger'))))) : null);
}

// Чистка Cloudflare: дубли A-записей доменов нод (домен «то работает, то нет», по IP — всегда)
const CFK = { fix: ['Направить на сервер ноды', 'warn'], dupe: ['Дубли', 'warn'], stale: ['Осиротевшая запись', ''], unclear: ['Решите сами', ''] };
function groupCfClean(g) {
  const key = 'cf' + g.id, st = GD[key];
  const scan = () => { GD[key] = { loading: true }; render(true);
    api(`profiles/${g.id}/cf-clean`).then(r => { GD[key] = { r, sel: new Set(r.items.filter(x => x.default).map(x => x.name)) }; })
      .catch(e => { GD[key] = { err: e.message }; }).then(() => render(true)); };
  const intro = h('p', { class: 'muted', style: 'margin:0 0 10px;max-width:760px' }, 'Если у домена несколько A-записей, DNS отдаёт их по очереди — нода по домену то работает, то нет, хотя по IP работает всегда. Бот сверит записи в зонах доменов нод с IP серверов и покажет, что лишнее. Ничего не удаляется без вашего подтверждения.');
  if (!st) return [intro, btn('Проверить Cloudflare', scan, '', 'search')];
  if (st.loading) return [intro, h('div', { class: 'sk', style: 'height:120px;max-width:760px' })];
  if (st.err) return [intro, h('div', { class: 'notice', style: 'max-width:760px' }, h('span', { class: 'i' }, ic('alert')), h('div', null, h('b', null, 'Не получилось'), st.err)), btn('Повторить', scan, 's')];
  const R = st.r, act = R.items.filter(x => x.kind !== 'unclear');
  const zones = 'Зоны: ' + (R.zones || []).join(', ');
  const D_ = GD[key + 'd'], done = D_ ? h('div', { style: 'margin-top:12px;max-width:760px' }, h('div', { class: 'notice ok' }, h('span', { class: 'i' }, ic('check')), h('div', null, h('b', null, 'Готово'), D_.message)),
    D_.log.length ? h('div', { class: 'log' }, D_.log.join('\n')) : null) : null;
  if (!R.items.length) return [intro, empty('check', 'Дублей нет', `У каждого домена — одна A-запись, и смотрит она куда надо. ${zones}.`, btn('Проверить ещё раз', scan, 's')), done];
  const go = () => {
    const names = act.filter(x => st.sel.has(x.name)).map(x => x.name);
    if (!names.length) return toast('Отметьте, что чистить', null, 'info');
    const del = act.filter(x => st.sel.has(x.name)).reduce((s, x) => s + x.drop.length, 0);
    confirmAct({ title: 'Почистить Cloudflare?', cls: 'danger solid', icon: ['trash', 'bad'], ok: 'Почистить',
      text: `Доменов: ${names.length}, A-записей на удаление или замену: ${del}. Бот ещё раз всё проверит перед удалением.`,
      fn: async () => { const r = await api(`profiles/${g.id}/cf-clean`, 'POST', { names }); toast('Готово', r.message); haptic('ok'); GD[key + 'd'] = r; scan(); refreshSoon(); } });
  };
  return h('div', { style: 'max-width:760px' }, intro, h('p', { class: 'muted', style: 'margin:0 0 10px' }, zones),
    h('div', { class: 'list', style: 'margin-bottom:12px' }, R.items.map(x => {
      const can = x.kind !== 'unclear';
      return h('label', { class: 'switch', style: can ? null : 'opacity:.75' },
        can ? h('input', { type: 'checkbox', class: 'cb', checked: st.sel.has(x.name), onchange: e => { e.target.checked ? st.sel.add(x.name) : st.sel.delete(x.name); render(); } }) : h('span', { class: 'cb', style: 'visibility:hidden' }),
        h('span', { class: 'grow' }, h('b', null, x.name), h('span', { style: 'white-space:normal' }, [
          CFK[x.kind][0] + ': ' + x.why,
          x.keep.length ? 'оставить ' + x.keep.join(', ') : '',
          x.drop.length ? 'удалить ' + x.drop.map(d => d.ip + (d.bot ? '' : ' (не бота)')).join(', ') : '',
        ].filter(Boolean).join(' · '))));
    })),
    h('div', { class: 'chips' }, act.length ? btn(`Почистить (${act.filter(x => st.sel.has(x.name)).length})`, go, 'primary', 'trash') : null, btn('Проверить ещё раз', scan, 's')), done);
}

/* ═════════ Утренняя сводка ═════════ */
function setSummary() {
  if (!D.sum) { D.sum = { loading: true }; api('summary').then(r => { D.sum = r; }).catch(e => { D.sum = { error: e.message }; }).then(() => render(true)); }
  const S = D.sum;
  if (S.loading) return h('div', { class: 'sk', style: 'height:160px' });
  if (S.error) return empty('alert', 'Не загрузилось', S.error, btn('Повторить', () => { D.sum = null; render(); }, 'primary'));
  const save = async p => { try { D.sum = await api('summary', 'POST', { ...p, tz: tzNow() }); toast('Сохранено'); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); };
  return h('div', { style: 'max-width:640px' },
    h('p', { class: 'muted', style: 'margin:0 0 14px' }, 'По каждой группе: сколько нод на связи и онлайн, что недоступно из России и что бот чинил, обновления за сутки, нагрузка, старые версии и аренда, которая скоро кончится. В чате — команда /summary.'),
    h('div', { class: 'list', style: 'margin-bottom:12px' }, switchRow('Присылать каждый день', S.on ? `в ${S.hour}:00 по вашему времени` : 'выключено', S.on, v => save({ on: v }))),
    S.on ? h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:12px' }, fld('Время', hourSel(S.hour, x => save({ hour: x })))) : null,
    btn('Прислать сейчас', e => busyBtn(e, async () => { try { const r = await api('summary/now', 'POST', {}); toast('Отправлено', r.message); } catch (x) { toast('Не получилось', x.message, 'bad'); } }), '', 'bell'));
}

// Подписка для mihomo (SSClash, Clash Verge, FlClash): бот склеивает YAML панели с балансировщиками и хостами продавцов.
function groupMihomo(pid) {
  D.mh = D.mh || {};
  const M = UI.mh || (UI.mh = { url: '', name: '' });
  if (!D.mh[pid]) { D.mh[pid] = { loading: true }; api(`profiles/${pid}/mihomo`).then(r => { D.mh[pid] = r; }, e => { D.mh[pid] = { error: e.message || String(e) }; }).then(() => render(true)); }
  const L = D.mh[pid];
  const reload = () => { delete D.mh[pid]; render(); };
  const sheet = (...k) => h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:16px;max-width:820px' }, ...k);
  const make = e => busyBtn(e, async () => {
    if (!/^https?:\/\//.test(M.url.trim())) return toast('Вставьте ссылку на подписку', 'Ссылка вида https://…/sub/…', 'info');
    const r = await api(`profiles/${pid}/mihomo`, 'POST', { url: M.url.trim(), name: M.name.trim() });
    M.url = ''; M.name = '';
    await copy(r.url, 'Ссылка для mihomo');
    reload();
  });
  const list = L.loading ? sk(80) : L.error ? h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('alert')), h('div', null, h('b', null, 'Не получилось'), L.error))
    : (L.links || []).length ? h('div', { class: 'list', style: 'max-width:820px' }, L.links.map(x => h('div', { class: 'li' },
      h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't' }, x.name || 'Подписка'), h('div', { class: 's', style: 'overflow-wrap:anywhere' }, x.url)),
      btn('Скопировать', () => copy(x.url, 'Ссылка для mihomo'), 's'),
      btn('Убрать', () => confirmAct({ title: 'Убрать ссылку?', icon: ['trash', 'bad'], ok: 'Убрать', cls: 'danger solid', text: 'Клиенты с этой ссылкой перестанут обновляться.',
        fn: async () => { await api(`profiles/${pid}/mihomo/${encodeURIComponent(x.token)}`, 'DELETE'); reload(); } }), 's'))))
      : h('div', { class: 'muted', style: 'max-width:820px' }, 'Ссылок пока нет.');
  return [sheet(
    h('p', { class: 'muted', style: 'margin:0 0 12px' }, 'Mihomo не понимает балансировщики из Xray-шаблонов и не видит хосты продавцов. Бот берёт вашу подписку, добавляет их как группы url-test и отдаёт готовый YAML. Ссылку вставьте в SSClash, Clash Verge или FlClash.'),
    fld('Ваша ссылка на подписку', h('input', { class: 'inp mono', 'data-k': 'mhurl', value: M.url, placeholder: 'https://sub.example.com/…', oninput: e => { M.url = e.target.value; } })),
    fld('Название', h('input', { class: 'inp', 'data-k': 'mhname', value: M.name, placeholder: 'например Роутер', oninput: e => { M.name = e.target.value; } }), 'Чтобы отличать ссылки друг от друга'),
    h('div', null, btn('Сделать ссылку для mihomo', make, 'primary'))), list];
}
