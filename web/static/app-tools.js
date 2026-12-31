'use strict';
/* Новый интерфейс: перенос хостов между панелями и переезд бота на другой сервер. */

/* ═════════ Перенос хостов ═════════ */
// метаданные панели группы (хосты, сквады) — в T.srcMeta / T.dstMeta; T.src / T.dst — выбранные группы
function txMeta(T, pid, key) {
  if (!pid || pid === 'json' || T[key + 'Pid'] === pid) return;
  T[key + 'Pid'] = pid; T[key] = null;
  apiHot('profiles/' + pid + '/panel', (m, again) => { if (T[key + 'Pid'] === pid) { T[key] = m; if (key === 'dstMeta' && !again) T.squads = new Set(m.default_squads); render(true); } })
    .catch(e => { if (T[key + 'Pid'] === pid) { T[key] = { error: e.message, hosts: [], squads: [] }; render(true); } });
}
function setTransfer(pid) {
  const gs = groups();
  if (!gs.length) return empty('layers', 'Групп нет', 'Перенос работает между панелями ваших групп.');
  if (pid && UI.tx && UI.tx.ctx !== pid) UI.tx = null;  // открыли из другой группы — начать с её хостов
  const T = UI.tx || (UI.tx = { ctx: pid, src: pid || gs[0].id, dst: (gs.find(p => p.id !== (pid || gs[0].id)) || gs[0]).id, hosts: new Set(), squads: new Set(), mode: 'copy', json: '', tname: '', filter: '' });
  txMeta(T, T.src, 'srcMeta'); txMeta(T, T.dst, 'dstMeta');
  let parsed = null; try { parsed = JSON.parse(T.json); } catch (e) { /* ещё не JSON */ }
  const kind = parsed && parsed.kind === 'bobr-nodes/hosts' ? 'bundle' : parsed && typeof parsed === 'object' ? 'template' : null;
  const sheet = (...k) => h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:16px' }, ...k);
  let srcBox;
  if (T.src === 'json') srcBox = sheet(
    fld('JSON', h('textarea', { class: 'inp mono', rows: '8', 'data-k': 'txjson', spellcheck: 'false', placeholder: 'Набор хостов из BobrNet («Скачать набор JSON») или Xray JSON-шаблон', oninput: e => { T.json = e.target.value; } }, T.json),
      kind === 'bundle' ? `Набор: хостов ${(parsed.hosts || []).length}, профилей ${(parsed.profiles || []).length}, шаблонов ${(parsed.templates || []).length}.`
        : kind === 'template' ? 'Это Xray JSON — бот создаст или обновит шаблон с этим именем.' : 'Набор переносит хосты вместе с их профилями и Xray JSON-шаблонами.'),
    h('div', null, btn('Разобрать', () => render(), 's')),
    kind === 'template' ? fld('Имя шаблона', h('input', { class: 'inp', value: T.tname, placeholder: 'например Arenda5', oninput: e => { T.tname = e.target.value; } })) : null);
  else {
    const M = T.srcMeta;
    if (!M) srcBox = sk(200);
    else if (M.error) srcBox = h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('alert')), h('div', null, h('b', null, 'Панель недоступна'), M.error));
    else {
      const q = T.filter.trim().toLowerCase(), items = M.hosts.filter(x => !q || [x.remark, x.address, x.profile, x.template].join(' ').toLowerCase().includes(q));
      srcBox = [h('div', { class: 'toolbar' }, h('label', { class: 'field-s' }, ic('search'), h('input', { 'data-k': 'txq', placeholder: 'Название, адрес, профиль, шаблон', value: T.filter, oninput: e => { T.filter = e.target.value; render(); } })),
          h('span', { class: 'muted' }, T.hosts.size ? `выбрано ${T.hosts.size} из ${M.hosts.length}` : pl(M.hosts.length, 'хост', 'хоста', 'хостов')),
          btn(items.every(x => T.hosts.has(x.uuid)) && items.length ? 'Снять все' : 'Выбрать все', () => { const all = items.every(x => T.hosts.has(x.uuid)); items.forEach(x => all ? T.hosts.delete(x.uuid) : T.hosts.add(x.uuid)); render(); }, 's')),
        h('div', { class: 'list', style: 'max-height:50vh;overflow:auto;margin-bottom:10px' }, items.length ? items.map(x => h('label', { class: 'switch' },
          h('input', { type: 'checkbox', class: 'cb', checked: T.hosts.has(x.uuid), onchange: e => { e.target.checked ? T.hosts.add(x.uuid) : T.hosts.delete(x.uuid); render(); } }),
          h('span', { class: 'grow' }, h('b', null, x.remark || x.address), h('span', null, [`${x.address}:${x.port}`, x.profile, x.template ? 'шаблон ' + x.template : '', x.balancer ? 'балансировщик' : ''].filter(Boolean).join(' · ')))))
          : h('div', { class: 'empty' }, 'Ничего не нашлось')),
        h('div', { class: 'chips', style: 'margin-bottom:16px' }, btn('Скачать набор JSON', e => busyBtn(e, async () => {
          if (!T.hosts.size) return toast('Выберите хосты', null, 'info');
          try { T.exported = JSON.stringify(await api('hosts/export', 'POST', { pid: T.src, hosts: [...T.hosts] }), null, 2); render(); } catch (x) { toast('Не получилось', x.message, 'bad'); }
        }), 's', 'box')),
        T.exported ? sheet(fld('Набор JSON', h('textarea', { class: 'inp mono', rows: '6', readonly: true }, T.exported), 'Его можно вставить в любом BobrNet: «Откуда → Вставить JSON».'),
          h('div', null, btn('Скопировать', () => copy(T.exported, 'Набор'), 's', 'copy'))) : null];
    }
  }
  const dm = T.dstMeta, sq = dm && !dm.error ? dm.squads : [];
  const go = e => busyBtn(e, async () => {
    const body = { pid: T.dst, squads: [...T.squads], template_mode: T.mode };
    if (T.src === 'json') {
      if (!parsed) return toast('Это не JSON', null, 'bad');
      if (kind === 'bundle') body.bundle = parsed; else { body.template_json = parsed; body.template_name = T.tname; }
    } else { if (!T.hosts.size) return toast('Выберите хосты', null, 'info'); body.from_pid = T.src; body.hosts = [...T.hosts]; }
    try { T.result = await api('hosts/import', 'POST', body); T.dstMetaPid = null; haptic(T.result.ok ? 'ok' : 'bad'); } catch (x) { T.result = { ok: false, error: x.message, log: [] }; }
    render();
  });
  const r = T.result, dstName = (groups().find(p => p.id === T.dst) || {}).name || '';
  return h('div', { style: 'max-width:820px' },
    h('p', { class: 'muted', style: 'margin:0 0 14px' }, 'Хосты переносятся вместе с профилями и Xray JSON-шаблонами. Хост с тем же названием, адресом и портом обновляется, а не дублируется.'),
    fld('Откуда', h('div', { class: 'chips', style: 'margin-bottom:12px' }, [...gs.map(p => ({ v: p.id, l: p.name })), { v: 'json', l: 'Вставить JSON' }].map(o =>
      h('button', { type: 'button', class: 'chip', 'aria-pressed': String(T.src === o.v), onclick: () => { T.src = o.v; T.hosts = new Set(); T.result = null; T.exported = null; render(); } }, o.l)))),
    srcBox,
    fld('Куда', h('div', { class: 'chips', style: 'margin-bottom:12px' }, gs.map(p => h('button', { type: 'button', class: 'chip', 'aria-pressed': String(T.dst === p.id), onclick: () => { T.dst = p.id; T.result = null; render(); } }, p.name)))),
    sheet(fld('Сквады', !dm ? sk(60) : dm.error ? h('div', { class: 'err' }, 'Панель недоступна: ' + dm.error) : sq.length ? h('div', { class: 'chips' }, sq.map(s =>
        h('button', { type: 'button', class: 'chip', 'aria-pressed': String(T.squads.has(s.uuid)), onclick: () => { T.squads.has(s.uuid) ? T.squads.delete(s.uuid) : T.squads.add(s.uuid); render(); } }, s.name))) : h('div', { class: 'muted' }, 'В панели нет сквадов'),
        'Inbound перенесённых хостов добавится в отмеченные сквады — иначе пользователи хосты не увидят.'),
      fld('Если шаблон уже есть', seg([{ v: 'copy', l: 'Создать копию' }, { v: 'update', l: 'Обновить его' }], T.mode, v => { T.mode = v; render(); }, 'Шаблон'),
        '«Обновить» меняет роутинг у всех хостов с этим шаблоном. Профили не перезаписываются: другой конфиг — копия с новыми тегами.')),
    btn('Перенести', go, 'primary'),
    r ? h('div', { style: 'margin-top:16px' }, h('div', { class: 'notice' + (r.ok ? ' ok' : '') }, h('span', { class: 'i' }, ic(r.ok ? 'check' : 'alert')),
        h('div', null, h('b', null, r.ok ? `Перенесено в «${dstName}»` : 'Не перенесено'),
          r.ok ? `Хостов создано: ${r.created}, обновлено: ${r.updated}. Профилей: ${r.profiles}, шаблонов: ${r.templates}.` : r.error + (r.log.length ? ' Ниже — что успело выполниться.' : ' В панели ничего не изменилось.'))),
      r.log.length ? h('div', { class: 'log' }, r.log.join('\n')) : null) : null);
}

/* ═════════ Новый роутинг хостов ═════════ */
// присланные Xray JSON (по одному или архивом) → в шаблоны выбранных хостов; хост, профиль и адрес не меняются
async function rtUpload(pid, file) {
  const r = await fetch('/api/hosts/templates/files?pid=' + pid, { method: 'PUT', body: file,
    headers: { 'X-File-Name': encodeURIComponent(file.name), ...AUTH() } });
  let j = null; try { j = await r.json(); } catch (e) { /* не JSON */ }
  if (!r.ok) throw new Error((j && (j.detail || j.error)) || `Ошибка ${r.status}`);
  return j.files;
}
function rtAssign(R, hosts) {  // файлам без ручного выбора: хост с тем же главным сервером, иначе — выбранные хосты по порядку
  const free = hosts.filter(x => R.sel.has(x.uuid)), taken = new Set(Object.entries(R.map).filter(([f]) => R.manual[f]).map(([, u]) => u));
  R.files.forEach(f => { if (!R.manual[f.id]) delete R.map[f.id]; });
  R.files.forEach(f => { if (!R.manual[f.id] && f.suggest && !taken.has(f.suggest)) { R.map[f.id] = f.suggest; taken.add(f.suggest); } });
  R.files.forEach(f => { if (R.manual[f.id] || R.map[f.id]) return; const h0 = free.find(x => !taken.has(x.uuid)); if (h0) { R.map[f.id] = h0.uuid; taken.add(h0.uuid); } });
}
const setRouting = (pid, page) => page === 'rt-import' ? routingImport(pid) : h('div', { style: 'max-width:820px' }, routingSet(pid, page));
function routingImport(pid) {
  const gs = groups();
  if (!gs.length) return empty('layers', 'Групп нет', 'Роутинг обновляется у хостов в панелях ваших групп.');
  if (pid && UI.rt && UI.rt.pid !== pid) UI.rt = null;
  const R = UI.rt || (UI.rt = { pid: pid || gs[0].id, files: [], map: {}, manual: {}, sel: new Set(), filter: '', result: null });
  txMeta(R, R.pid, 'meta');
  if (R.undoPid !== R.pid) { R.undoPid = R.pid; R.undo = undefined; api('hosts/templates/undo?pid=' + R.pid).then(x => { R.undo = x.undo; render(true); }).catch(() => { R.undo = null; }); }
  const M = R.meta, hosts = M && !M.error ? M.hosts.filter(x => x.template) : [];
  const H = u => hosts.find(x => x.uuid === u);
  const sheet = (...k) => h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:16px' }, ...k);
  const pick = e => { const fs = [...e.target.files]; e.target.value = ''; if (!fs.length) return;
    R.busy = true; R.err = ''; render();
    (async () => {
      for (const f of fs) { try { R.files.push(...await rtUpload(R.pid, f)); } catch (x) { R.err = (R.err ? R.err + '\n' : '') + x.message; } }
      const key = n => n.replace(/[⁰¹²³⁴⁵⁶⁷⁸⁹]+/g, m => '.' + [...m].map(c => '⁰¹²³⁴⁵⁶⁷⁸⁹'.indexOf(c)).join(''));  // 3¹ → 3.1
      R.files.sort((a, b) => key(a.name).localeCompare(key(b.name), 'ru', { numeric: true }));
      R.busy = false; rtAssign(R, hosts); render();
    })(); };
  const pairs = R.files.filter(f => R.map[f.id]);
  const tplCount = {}; pairs.forEach(f => { const t = (H(R.map[f.id]) || {}).template_uuid; tplCount[t] = (tplCount[t] || 0) + 1; });
  const clash = pairs.filter(f => tplCount[(H(R.map[f.id]) || {}).template_uuid] > 1);
  const apply = () => confirmAct({ title: `Обновить роутинг у ${pl(pairs.length, 'хоста', 'хостов', 'хостов')}?`, icon: ['layers', 'run'], ok: 'Обновить',
    text: h('div', null, h('div', { style: 'margin-bottom:8px' }, 'Содержимое Xray JSON-шаблонов заменится на присланное. Хосты, профили и адреса не меняются. Старые шаблоны бот сохранит — можно вернуть.'),
      h('div', { class: 'list', style: 'max-height:40vh;overflow:auto' }, pairs.map(f => { const x = H(R.map[f.id]);
        return h('div', { class: 'li' }, h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't' }, x.remark), h('div', { class: 's' }, `шаблон ${x.template} ← ${f.name}`))); }))),
    fn: async () => {
      const r = await api('hosts/templates/apply', 'POST', { pid: R.pid, pairs: pairs.map(f => ({ host: R.map[f.id], file: f.id })) });
      R.result = r; haptic(r.ok ? 'ok' : 'bad');
      if (r.ok) { R.files = []; R.map = {}; R.manual = {}; R.undoPid = null; R.metaPid = null; }
      render();
    } });
  const undo = () => confirmAct({ title: 'Вернуть прежний роутинг?', icon: ['refresh', 'warn'], ok: 'Вернуть',
    text: `Шаблоны ${R.undo.templates.join(', ')} станут такими, какими были до обновления ${dt(R.undo.at)}.`,
    fn: async () => { const r = await api('hosts/templates/undo', 'POST', { pid: R.pid }); R.result = { ...r, undone: true }; R.undoPid = null; render(); } });
  const q = R.filter.trim().toLowerCase(), shown = hosts.filter(x => !q || [x.remark, x.address, x.profile, x.template].join(' ').toLowerCase().includes(q));
  const r = R.result;
  return h('div', { style: 'max-width:820px' }, h('div', null,
    intro('Прислали новые Xray JSON — отметьте хосты и загрузите файлы или архив.',
      'Бот разложит файлы по хостам: сначала по совпадению главного сервера, остальные — по порядку. Заменится только содержимое шаблонов; хост, профиль и адрес остаются как есть. Прежний роутинг можно вернуть одной кнопкой.'),
    gs.length > 1 && !pid ? fld('Группа', h('div', { class: 'chips', style: 'margin-bottom:12px' }, gs.map(p => h('button', { type: 'button', class: 'chip', 'aria-pressed': String(R.pid === p.id),
      onclick: () => { if (R.pid !== p.id) { UI.rt = { pid: p.id, files: [], map: {}, manual: {}, sel: new Set(), filter: '', result: null }; } render(); } }, p.name)))) : null,
    R.undo ? h('div', { class: 'notice info', style: 'margin-bottom:16px' }, h('span', { class: 'i' }, ic('refresh')),
      h('div', { class: 'grow' }, h('b', null, 'Последнее обновление роутинга'), `${dt(R.undo.at)}${R.undo.who ? ', ' + R.undo.who : ''}: ${R.undo.templates.join(', ')}.`),
      btn('Вернуть как было', undo, 's')) : null,
    h('h3', { style: 'margin:0 0 8px' }, '1. Хосты'),
    !M ? sk(160) : M.error ? h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('alert')), h('div', null, h('b', null, 'Панель недоступна'), M.error))
      : !hosts.length ? h('div', { class: 'notice', style: 'margin-bottom:16px' }, h('span', { class: 'i' }, ic('info')), h('div', null, 'В панели нет хостов с Xray JSON-шаблоном. Назначьте хосту шаблон в панели — потом здесь можно будет обновлять его роутинг.'))
      : [h('div', { class: 'toolbar' }, h('label', { class: 'field-s' }, ic('search'), h('input', { 'data-k': 'rtq', placeholder: 'Название, адрес, шаблон', value: R.filter, oninput: e => { R.filter = e.target.value; render(); } })),
          h('span', { class: 'muted' }, R.sel.size ? `выбрано ${R.sel.size}` : pl(hosts.length, 'хост с шаблоном', 'хоста с шаблоном', 'хостов с шаблоном'))),
        h('div', { class: 'list', style: 'max-height:40vh;overflow:auto;margin-bottom:16px' }, shown.map(x => h('label', { class: 'switch' },
          h('input', { type: 'checkbox', class: 'cb', checked: R.sel.has(x.uuid), onchange: e => { e.target.checked ? R.sel.add(x.uuid) : R.sel.delete(x.uuid); rtAssign(R, hosts); render(); } }),
          h('span', { class: 'grow' }, h('b', null, x.remark || x.address), h('span', null, [`${x.address}:${x.port}`, x.profile, 'шаблон ' + x.template].filter(Boolean).join(' · '))))))],
    h('h3', { style: 'margin:0 0 8px' }, '2. Файлы'),
    sheet(h('label', { class: 'btn s' + (R.busy ? ' busy' : ''), style: 'align-self:flex-start;cursor:pointer' }, ic('box'), R.files.length ? 'Добавить файлы' : 'Выбрать JSON или архив',
        h('input', { type: 'file', accept: '.json,.zip,application/json,application/zip', multiple: true, style: 'display:none', onchange: pick, disabled: !M || !!M.error })),
      h('div', { class: 'hint' }, 'Можно несколько .json или один .zip. Файл подходит хосту, если в нём тот же главный сервер, что сейчас в шаблоне хоста; остальные — по порядку номеров к отмеченным хостам. Любую пару можно поменять.'),
      R.err ? h('div', { class: 'err', style: 'white-space:pre-line' }, R.err) : null),
    R.files.length ? h('div', { class: 'list', style: 'margin-bottom:16px' }, R.files.map(f => {
      const x = H(R.map[f.id]), m = f.main || {}, bad = clash.includes(f);
      return h('div', { class: 'li', style: 'flex-wrap:wrap;row-gap:8px' },
        h('div', { class: 'grow', style: 'min-width:200px' }, h('div', { class: 't', style: 'white-space:normal' }, f.name),
          h('div', { class: 's', style: 'white-space:normal' }, [m.tag ? `${m.tag} → ${m.address}:${m.port}` : 'без прокси-сервера', pl(f.rules, 'правило', 'правила', 'правил'), pl(f.outbounds, 'выход', 'выхода', 'выходов')].join(' · '))),
        h('select', { class: 'sel', style: 'max-width:300px;flex:1 1 220px', 'aria-label': 'Хост для ' + f.name,
            onchange: e => { R.map[f.id] = e.target.value || undefined; R.manual[f.id] = true; if (!e.target.value) delete R.map[f.id]; render(); } },
          h('option', { value: '', selected: !x }, '— не применять —'),
          hosts.map(o => h('option', { value: o.uuid, selected: x && x.uuid === o.uuid }, `${o.remark} · ${o.template}`))),
        x && f.suggest === x.uuid ? h('span', { class: 'st ok', title: 'Главный сервер совпадает с текущим шаблоном хоста' }, 'тот же сервер') : x ? h('span', { class: 'st warn' }, R.manual[f.id] ? 'выбрано вручную' : 'по порядку') : null,
        bad ? h('span', { class: 'st bad' }, 'шаблон уже занят') : null,
        btn('', () => { R.files = R.files.filter(y => y !== f); delete R.map[f.id]; delete R.manual[f.id]; rtAssign(R, hosts); render(); }, 's ghost', 'x', { 'aria-label': 'Убрать файл', title: 'Убрать файл' }));
    })) : null,
    clash.length ? h('div', { class: 'notice', style: 'margin-bottom:16px' }, h('span', { class: 'i' }, ic('alert')), h('div', null, h('b', null, 'Один шаблон для двух файлов'),
      'У этих хостов общий шаблон — второй файл перетёр бы первый. Выберите хосты с разными шаблонами.')) : null,
    btn(pairs.length ? `Обновить роутинг у ${pl(pairs.length, 'хоста', 'хостов', 'хостов')}` : 'Обновить роутинг', apply, 'primary', null, { disabled: !pairs.length || clash.length > 0 }),
    r ? h('div', { style: 'margin-top:16px' }, h('div', { class: 'notice' + (r.ok ? ' ok' : '') }, h('span', { class: 'i' }, ic(r.ok ? 'check' : 'alert')),
        h('div', null, h('b', null, r.undone ? (r.ok ? 'Прежний роутинг возвращён' : 'Не вернулось') : r.ok ? 'Роутинг обновлён' : 'Не обновлено'),
          r.ok ? (r.undone ? `Шаблонов: ${r.restored}.` : `Шаблонов обновлено: ${r.updated}` + (r.same ? `, уже такие же: ${r.same}` : '') + '. Клиенты получат новый роутинг при следующем обновлении подписки.')
            : r.error + (r.log.length ? ' Ниже — что успело выполниться.' : ' В панели ничего не изменилось.'))),
      r.log.length ? h('div', { class: 'log' }, r.log.join('\n')) : null) : null));
}

/* ═════════ Подписки продавцов ═════════ */
// бот читает подписку продавца как Happ (ваш HWID — продавец видит вас как своё устройство) и держит в актуальном
// состоянии хосты панели: продавец сменил сервер — у ваших хостов новый адрес и конфиг при следующем обновлении
const UP_EVERY = [0, 10, 15, 30, 60, 120, 360, 720, 1440];
const upEvery = m => m === 0 ? 'только когда сервер не открывается' : m < 60 ? `${m} мин` : m % 60 ? `${Math.floor(m / 60)} ч ${m % 60} мин` : m === 1440 ? 'раз в сутки' : `${m / 60} ч`;
const upGb = b => b >= 1024 ** 4 ? (b / 1024 ** 4).toFixed(2) + ' ТБ' : (b / 1024 ** 3).toFixed(b >= 10 * 1024 ** 3 ? 0 : 1) + ' ГБ';
function upInfo(i) {
  if (!i) return '';
  const used = (i.upload || 0) + (i.download || 0);
  return [used || i.total ? `трафик ${upGb(used)}${i.total ? ' из ' + upGb(i.total) : ''}` : '', i.expire ? 'до ' + dt(i.expire) : ''].filter(Boolean).join(' · ');
}
// последние известные названия хостов панели: список подписки показывает их сразу, не ждёт ответа панели
const HN = (() => { try { return JSON.parse(localStorage.getItem('bn_up_hn') || '{}') || {}; } catch (e) { return {}; } })();
const hnSave = () => { try { localStorage.setItem('bn_up_hn', JSON.stringify(HN)); } catch (e) { /* без памяти */ } };
function hnSync(hosts) {
  let ch = false;
  for (const x of hosts) if (x.remark && HN[x.uuid] !== x.remark) { HN[x.uuid] = x.remark; ch = true; }
  if (Object.keys(HN).length > 600) { for (const k of Object.keys(HN)) delete HN[k]; hosts.forEach(x => { if (x.remark) HN[x.uuid] = x.remark; }); ch = true; }
  if (ch) hnSave();
}
// переименовали — запоминаем и правим уже загруженный список хостов панели, без повторных запросов
function hnSet(U, host, name) {
  if (!name) return;
  HN[host] = name; hnSave();
  const o = U.meta && U.meta.hosts && U.meta.hosts.find(x => x.uuid === host); if (o) o.remark = name;
}
function upLoad(U) {
  if (U.listPid === U.pid) return;
  U.listPid = U.pid;   // прежний список остаётся на экране, пока приходит новый
  api(`profiles/${U.pid}/upstreams`).then(r => { if (U.listPid === U.pid) { U.list = r; render(true); } })
    .catch(e => { if (U.listPid === U.pid) { U.list = { error: e.message }; render(true); } });
}
// хосты, которые отвязали от подписки, а в панели они остались — клиенты их видят, обновлять их некому
function upLeft(U) {
  if (U.leftPid !== U.pid) { U.leftPid = U.pid; const pid = U.pid;
    api(`profiles/${pid}/upstreams/left`).then(r => { if (U.leftPid === pid) { U.left = r.hosts; render(true); } }).catch(() => { if (U.leftPid === pid) { U.left = []; } }); }
  const L = U.left || [];
  if (!L.length) return null;
  const pick = () => {
    const sel = new Set(), rows = [];
    const all = btn('Выбрать все', () => { const on = sel.size < L.length; rows.forEach(([o, i]) => { i.checked = on; on ? sel.add(o.uuid) : sel.delete(o.uuid); }); }, 's');
    modal({ title: 'Убрать хосты из панели', icon: ['trash', 'bad'], body: h('div', { class: 'form' },
      h('div', null, 'Бот удалит выбранные хосты, вернуть их нельзя. У клиентов они пропадут после обновления подписки. Не отмечайте те, которыми ещё пользуетесь.'),
      h('div', null, all),
      h('div', { class: 'list', style: 'max-height:300px;overflow:auto' }, L.map(o => { const i = h('input', { type: 'checkbox', 'aria-label': o.name, onchange: e => { e.target.checked ? sel.add(o.uuid) : sel.delete(o.uuid); } }); rows.push([o, i]);
        return h('label', { class: 'li', style: 'cursor:pointer' }, i, h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't', style: 'white-space:normal;overflow-wrap:anywhere' }, o.name),
          h('div', { class: 's', style: 'white-space:normal;overflow-wrap:anywhere' }, o.address + (o.off ? ' · выключен' : '')))); }))),
      actions: [{ l: 'Отмена' }, { l: 'Удалить', cls: 'danger solid', fn: async (c, b) => {
        if (!sel.size) { toast('Выберите хосты', 'Хотя бы один', 'bad'); return; }
        b.classList.add('busy');
        try { const r = await api(`profiles/${U.pid}/upstreams/left`, 'POST', { hosts: [...sel] }); c(); toast('Убрано', pl(r.removed.length, 'хост', 'хоста', 'хостов')); }
        catch (er) { toast('Не получилось', er.message, 'bad'); b.classList.remove('busy'); }
        U.leftPid = null; U.metaPid = null; render(); } }] });
  };
  return h('div', { class: 'notice', style: 'margin:16px 0 0;flex-wrap:wrap' }, h('span', { class: 'i' }, ic('info')),
    h('div', { class: 'grow', style: 'min-width:0;flex:1 1 200px' }, h('b', null, 'Отвязаны, но остались в панели: ' + L.length),
      'Из подписки продавца они не обновляются. ' + (L.some(o => !o.off) ? 'Клиенты их до сих пор видят.' : 'Все выключены, клиенты их не видят.')),
    h('div', { class: 'chips', style: 'margin:0;padding:0;flex-basis:100%' }, btn('Посмотреть и убрать', pick, 's primary')));
}
/* выбор серверов: новый хост, привязать к существующему или не брать; заглушки и уже привязанные — без выбора */
// название хоста: своё, если ввели; для нового хоста — как у продавца или по-английски (+ начало названия)
const upName = (F, it) => F.names[it.key] !== undefined ? F.names[it.key] : F.picks[it.key] ? '' : (F.prefix || '') + (F.en ? it.en || it.remark : it.remark);
const upEnSave = v => { if (!D.st.hosts_en) try { localStorage.setItem('bn_up_en', v); } catch (e) { /* без памяти */ } };   // при общей настройке выбор здесь разовый
const upEnSaved = () => { if (D.st.hosts_en) return true; try { return localStorage.getItem('bn_up_en') === '1'; } catch (e) { return false; } };
/* профиль (inbound) для хостов продавца: первыми — те, на которых такие хосты уже есть; рядом — в каких сквадах он виден */
const WL_RE = /\blte\b|обход|бел\S* спис|white\s*-?list|\bбс\b/i;
function upInbounds(M) {
  if (!M || M.error) return [];
  const used = {}; (M.hosts || []).forEach(x => { if (x.template_uuid && !x.balancer) used[x.inbound_uuid] = (used[x.inbound_uuid] || 0) + 1; });
  const sq = M.squads || [];
  return (M.profiles || []).flatMap(p => p.inbounds.map(i => { const seen = sq.filter(s => (s.inbounds || []).includes(i.uuid));
    return { v: p.uuid + '|' + i.uuid, name: p.name, l: p.inbounds.length > 1 ? `${p.name} · ${i.tag}` : p.name, n: used[i.uuid] || 0, squads: seen.map(s => s.name), all: sq.length, wl: WL_RE.test(p.name.replace(/[_-]/g, ' ') + ' ' + i.tag.replace(/[_-]/g, ' ')) }; }))
    .sort((a, b) => b.n - a.n);
}
const upIbSquads = o => !o || !o.all ? '' : !o.squads.length ? 'нет ни в одном скваде — клиенты его не увидят' : o.squads.length === o.all ? 'во всех сквадах' : 'в сквадах: ' + o.squads.join(', ');
const upIbList = (opts, v) => { const row = o => h('option', { value: o.v, selected: v === o.v || null }, o.l + (o.all ? ` · ${o.squads.length === o.all ? 'все сквады' : `сквадов ${o.squads.length} из ${o.all}`}` : ''));
  const a = opts.filter(o => o.n), b = opts.filter(o => !o.n);
  return a.length && b.length ? [h('optgroup', { label: 'Здесь уже есть серверы продавцов' }, a.map(row)), h('optgroup', { label: 'Остальные' }, b.map(row))] : opts.map(row); };
// сервер для белых списков — на профиль с таким же названием, обычный — на обычный; в обоих случаях среди тех, где серверы продавцов уже есть
function upGuess(opts, wl, dflt) {
  const d = opts.find(o => o.v === dflt);
  if (d && d.wl === wl) return dflt;
  const same = opts.filter(o => o.n && o.wl === wl);
  return wl ? (same.length === 1 ? same[0].v : dflt) : d && d.wl && same.length ? same[0].v : dflt;
}
// заголовок раздела («⬇️ Обходы белых списков ⬇️») относится ко всем серверам под ним
function upWl(items) { const out = {}; let head = ''; items.forEach(it => { if (it.stub) head = it.remark; out[it.key] = WL_RE.test(it.remark) || WL_RE.test(head); }); return out; }
const upIb = (F, opts, it) => (F.ibs || {})[it.key] || upGuess(opts, (F.wl || (F.wl = upWl(F.prev.items)))[it.key], F.inbound || '');
const upIbObj = v => { const [profile, inbound] = (v || '|').split('|'); return { profile, inbound }; };
function upPicker(F, hosts, ibOpts) {
  const tplHosts = hosts.filter(x => x.template);
  const anyNew = F.prev.items.some(it => !it.stub && !it.linked && it.en && it.en !== it.remark);
  const free = F.prev.items.filter(it => !it.stub && !it.linked), nOn = free.filter(it => F.picks[it.key] !== undefined).length;
  return [free.length > 1 ? h('div', { class: 'chips', style: 'margin:0 0 8px;padding:0;align-items:center' },
      btn('Выбрать все', () => { free.forEach(it => { if (F.picks[it.key] === undefined) F.picks[it.key] = it.suggest || ''; }); render(); }, 's ghost', null, { disabled: nOn === free.length }),
      btn('Снять все', () => { free.forEach(it => { delete F.picks[it.key]; delete F.names[it.key]; }); render(); }, 's ghost', null, { disabled: !nOn }),
      h('span', { class: 'faint s' }, `выбрано ${nOn} из ${free.length}`)) : null,
    anyNew ? h('div', { class: 'chips', style: 'margin:0;padding:0' },
      h('button', { type: 'button', class: 'chip', 'aria-pressed': String(!F.en), onclick: () => { F.en = false; F.names = {}; upEnSave('0'); render(); } }, 'Названия как у продавца'),
      h('button', { type: 'button', class: 'chip', 'aria-pressed': String(!!F.en), onclick: () => { F.en = true; F.names = {}; upEnSave('1'); render(); } }, 'По-английски')) : null,
    h('div', { class: 'list', style: 'margin-bottom:16px' }, F.prev.items.map(it => {
    const m = it.main || {}, on = F.picks[it.key] !== undefined;
    const sub = [m.address ? `${m.protocol || ''} ${m.address}:${m.port}`.trim() : 'без сервера', m.sni ? 'SNI ' + m.sni : ''].filter(Boolean).join(' · ');
    if (it.linked) {
      const x = hosts.find(o => o.uuid === it.linked);
      return h('div', { class: 'li', style: 'flex-wrap:wrap;row-gap:6px' }, h('div', { class: 'grow', style: 'min-width:0;flex:1 1 200px' }, h('div', { class: 't', style: 'white-space:normal;overflow-wrap:anywhere' }, it.remark), h('div', { class: 's', style: 'white-space:normal;overflow-wrap:anywhere' }, sub)),
        h('span', { class: 'st ok' }, 'обновляется' + (x ? ' → ' + x.remark : '')));
    }
    if (it.stub) return h('div', { class: 'li', style: 'flex-wrap:wrap;row-gap:6px' }, h('div', { class: 'grow', style: 'min-width:0;flex:1 1 200px' }, h('div', { class: 't faint', style: 'white-space:normal' }, it.remark), h('div', { class: 's' }, sub)),
      h('span', { class: 'st warn', title: 'Продавец отдал заглушку вместо сервера: подписка истекла или устройство не принято' }, 'заглушка'));
    return h('div', { class: 'li', style: 'flex-wrap:wrap;row-gap:8px' },
      h('label', { class: 'grow', style: 'display:flex;gap:10px;align-items:center;min-width:0;flex:1 1 220px;cursor:pointer' },
        h('input', { type: 'checkbox', class: 'cb', checked: on, onchange: e => { if (e.target.checked) F.picks[it.key] = it.suggest || ''; else delete F.picks[it.key]; delete F.names[it.key]; render(); } }),
        h('div', { style: 'min-width:0' }, h('div', { class: 't', style: 'white-space:normal;overflow-wrap:anywhere' }, it.remark, F.fresh && F.fresh.has(it.key) ? h('span', { class: 'st run', style: 'margin-left:8px' }, 'новый') : null), h('div', { class: 's', style: 'white-space:normal;overflow-wrap:anywhere' }, sub))),
      on ? h('select', { class: 'sel', style: 'flex:1 1 180px;max-width:100%', 'aria-label': 'Куда ' + it.remark, onchange: e => { F.picks[it.key] = e.target.value; delete F.names[it.key]; render(); } },
        h('option', { value: '', selected: !F.picks[it.key] }, 'Новый хост'),
        tplHosts.map(o => h('option', { value: o.uuid, selected: F.picks[it.key] === o.uuid }, `В хост «${o.remark}»`))) : null,
      on && !F.picks[it.key] && ibOpts.length ? (() => { const v = upIb(F, ibOpts, it), o = ibOpts.find(q => q.v === v);
        return h('div', { style: 'flex:1 1 100%;min-width:0' }, h('select', { class: 'sel', style: 'width:100%', 'aria-label': 'Профиль для ' + it.remark,
            onchange: e => { (F.ibs = F.ibs || {})[it.key] = e.target.value; render(); } }, o ? null : h('option', { value: '', selected: true }, '— выберите профиль —'), upIbList(ibOpts, v)),
          o ? h('div', { class: 'hint', style: 'margin-top:4px' }, `Профиль ${upIbSquads(o)}`) : null); })() : null,
      on ? h('input', { class: 'inp', style: 'flex:1 1 100%;min-width:0', value: upName(F, it), 'aria-label': 'Название хоста для ' + it.remark,
        placeholder: F.picks[it.key] ? `название оставить: «${(hosts.find(o => o.uuid === F.picks[it.key]) || {}).remark || ''}»` : 'название хоста',
        oninput: e => { F.names[it.key] = e.target.value; } }) : null,
      it.suggest && !on ? h('span', { class: 'st', title: 'Тот же сервер или название уже есть в панели' }, 'уже в панели') : null);
  }))];
}
function upConnFields(F) {
  return [
    fld('Ссылка подписки', h('input', { class: 'inp mono', 'data-k': 'upurl', placeholder: 'https://sub.seller.com/AbC123', value: F.url, autocomplete: 'off', spellcheck: 'false',
      oninput: e => { F.url = e.target.value.trim(); } }), F.id ? 'Пусто — оставить прежнюю. Ссылка — это доступ к подписке: бот хранит её у себя и никому не показывает целиком.' : 'Ссылка — это доступ к подписке: бот хранит её у себя и никому не показывает целиком.'),
    fld('HWID устройства', h('input', { class: 'inp mono', 'data-k': 'uphwid', placeholder: 'как в Happ: Настройки → HWID', value: F.hwid, autocomplete: 'off', spellcheck: 'false',
      oninput: e => { F.hwid = e.target.value.trim(); } }), 'По HWID продавец видит вас как своё устройство и считает трафик. Возьмите его в Happ, которым пользуетесь.'),
    h('details', { class: 'more-opts', style: 'margin-bottom:12px' }, h('summary', null, 'Как представляться продавцу', h('span', { class: 'faint', style: 'font-weight:400' }, ` — ${F.ua || 'Happ/6.4.0'}`)),
      h('div', { class: 'form', style: 'margin-top:10px' },
        fld('User-Agent', h('input', { class: 'inp mono', value: F.ua, placeholder: 'Happ/6.4.0', oninput: e => { F.ua = e.target.value.trim(); } }), 'Как у приложения Happ — от этого зависит, в каком виде продавец отдаёт подписку.'),
        fld('ОС', h('input', { class: 'inp', value: F.os, placeholder: 'iOS, Android, Windows — можно пусто', oninput: e => { F.os = e.target.value.trim(); } })),
        fld('Версия ОС', h('input', { class: 'inp', value: F.os_ver, placeholder: 'можно пусто', oninput: e => { F.os_ver = e.target.value.trim(); } })),
        fld('Модель устройства', h('input', { class: 'inp', value: F.model, placeholder: 'можно пусто', oninput: e => { F.model = e.target.value.trim(); } }), 'Так устройство будет подписано в панели продавца.'))),
  ];
}
const upConn = F => ({ url: F.url, hwid: F.hwid, ua: F.ua, os: F.os, os_ver: F.os_ver, model: F.model });
function upForm(U, M) {
  const F = U.form, hosts = M && !M.error ? M.hosts : [];
  const remember = () => { try { localStorage.setItem('bn_up_conn', JSON.stringify({ hwid: F.hwid, ua: F.ua, os: F.os, os_ver: F.os_ver, model: F.model })); } catch (e) { /* без памяти */ } };
  const preview = async e => {
    const b = e.currentTarget; b.classList.add('busy'); F.err = '';
    try {
      F.prev = F.id ? await api(`upstreams/${F.id}/items`) : await api('upstreams/preview', 'POST', { pid: U.pid, ...upConn(F) });
      F.picks = {}; F.ibs = {}; F.wl = null;
      if (!F.id) { remember(); F.name = F.name || (F.prev.info && F.prev.info.title) || ''; if (F.prev.inbound && !F.inbound) F.inbound = F.prev.inbound.profile + '|' + F.prev.inbound.inbound; }
    } catch (x) { F.err = x.message; }
    b.classList.remove('busy'); render();
  };
  if (F.id && !F.prev && !F.loading && !F.err) {
    F.loading = true;
    api(`upstreams/${F.id}/items`).then(r => { F.prev = r; F.picks = {}; F.wl = null; if (!F.inbound && r.inbound) F.inbound = r.inbound.profile + '|' + r.inbound.inbound; })
      .catch(x => { F.err = x.message; }).finally(() => { F.loading = false; if (U.form === F) render(true); });
  }
  F.names = F.names || {}; if (F.en === undefined) F.en = upEnSaved();
  const ibOpts = upInbounds(M);
  const picks = Object.entries(F.picks).map(([key, host]) => {
    const it = F.prev && F.prev.items.find(i => i.key === key);
    const ib = !host && it ? upIb(F, ibOpts, it) : '';
    return { key, host, name: it ? upName(F, it).trim() : '', ...(ib ? { inbound: upIbObj(ib) } : {}) };
  });
  const needIb = picks.some(p => !p.host);
  const submit = async e => {
    const b = e.currentTarget; b.classList.add('busy'); F.err = '';
    try {
      const r = F.id ? await api(`upstreams/${F.id}/link`, 'POST', { picks })
        : await api('upstreams', 'POST', { pid: U.pid, ...upConn(F), name: F.name, every: F.every, squads: [...F.squads], prefix: F.prefix, inbound: F.inbound ? upIbObj(F.inbound) : (picks.find(p => p.inbound) || {}).inbound || {}, picks,
          ignored: F.prev.items.filter(i => !i.stub && !i.linked && F.picks[i.key] === undefined).map(i => i.key) });
      U.result = r; haptic(r.ok ? 'ok' : 'bad');
      if (r.upstream) { U.form = null; U.listPid = null; U.metaPid = null; }
      else F.err = (r.errors || []).join('\n') || r.error || 'Не получилось';
    } catch (x) {
      // долго не отвечает — бот, скорее всего, ещё создаёт хосты: повторное нажатие сделало бы их второй раз
      F.err = x.status === 0 ? 'Бот долго не отвечает, но хосты, скорее всего, ещё создаются. Подождите минуту и обновите список подписок, прежде чем нажимать снова.' : x.message;
      if (x.status === 0 || x.status === 409) U.listPid = null;
    }
    b.classList.remove('busy'); render();
  };
  return h('div', { class: 'sheet form', 'data-upform': F.id || 'new', style: 'padding:16px;margin-bottom:16px;min-width:0;overflow:hidden' + (F.id ? ';margin:12px 0 0;box-shadow:inset 0 0 0 1.5px var(--air-blue)' : '') },
    h('h3', { style: 'margin:0' }, F.id ? 'Добавить серверы из подписки' : 'Новая подписка продавца'),
    F.id ? null : upConnFields(F),
    F.id && F.loading ? [h('div', { class: 'hint' }, 'Читаю подписку…'), sk(120)] : null,
    F.id && !F.prev && !F.loading ? btn('Отмена', () => { U.form = null; render(); }, 's ghost') : null,
    F.id && !F.prev ? null : btn(F.prev ? 'Обновить список серверов' : 'Показать серверы', preview, 's' + (F.prev ? '' : ' primary'), 'refresh', { disabled: !F.id && (!F.url || !F.hwid) }),
    F.err ? h('div', { class: 'err', style: 'white-space:pre-line' }, F.err) : null,
    F.prev ? [
      h('div', { class: 'hint' }, [pl(F.prev.items.length, 'сервер', 'сервера', 'серверов'), F.prev.kind === 'links' ? 'продавец отдал ссылки — конфиги собраны из них' : 'Xray JSON', upInfo(F.prev.info)].filter(Boolean).join(' · ')),
      (F.prev.skipped || []).length ? h('div', { class: 'hint' }, 'Не поддерживаются: ' + F.prev.skipped.slice(0, 5).join('; ')) : null,
      upPicker(F, hosts, ibOpts),
      F.id ? null : [
        needIb ? fld('Профиль по умолчанию', h('select', { class: 'sel', 'aria-label': 'Inbound', onchange: e => { F.inbound = e.target.value; render(); } },
          h('option', { value: '', selected: !F.inbound }, '— выберите —'), upIbList(ibOpts, F.inbound)),
          'Для серверов, у которых вы не выбрали свой. Серверы продавца работают на любом профиле: от него зависит только, кто их увидит — клиенты сквадов, где есть этот профиль.') : null,
        needIb && M && M.squads ? fld('Сквады', h('div', { class: 'chips' }, M.squads.map(s => h('button', { type: 'button', class: 'chip', 'aria-pressed': String(F.squads.has(s.uuid)),
          onclick: () => { F.squads.has(s.uuid) ? F.squads.delete(s.uuid) : F.squads.add(s.uuid); render(); } }, s.name))), 'Профиль по умолчанию добавится в эти сквады. Пусто — сквады не трогать.') : null,
        needIb ? fld('Начало названия хостов', h('input', { class: 'inp', value: F.prefix, placeholder: 'например 🛒 — можно пусто', oninput: e => { F.prefix = e.target.value; }, onchange: () => render() }),
          'Добавится к названиям новых хостов, которые вы не меняли.') : null,
        fld('Название подписки', h('input', { class: 'inp', value: F.name, placeholder: 'например Продавец Иван', oninput: e => { F.name = e.target.value; } })),
        fld('Как часто обновлять', h('select', { class: 'sel', style: 'max-width:340px', onchange: e => { F.every = +e.target.value; } }, UP_EVERY.map(m => h('option', { value: m, selected: F.every === m }, upEvery(m)))),
          'Кроме расписания бот перечитывает подписку сразу, как только чекеры в России перестают открывать сервер продавца. «Только когда сервер не открывается» — без расписания.')],
      h('div', { class: 'chips' }, btn(picks.length ? `${F.id ? 'Добавить' : 'Подключить'}: ${pl(picks.length, 'сервер', 'сервера', 'серверов')}` : 'Выберите серверы', submit, 'primary', null,
        { disabled: !picks.length || picks.some(p => !p.host && !p.inbound) }), btn('Отмена', () => { U.form = null; render(); }, 's ghost'))] : null);
}
function upCard(U, x, hosts) {
  const H = u => (hosts.find(o => o.uuid === u) || {}).remark || HN[u];
  const L = x.last || {};
  const act = (path, method, body, done) => async e => { const b = e.currentTarget; b.classList.add('busy');
    try { const r = await api(path, method, body); U.result = r; if (done) done(r); U.listPid = null; U.metaPid = null; } catch (er) { toast('Не получилось', er.message, 'bad'); }
    b.classList.remove('busy'); render(); };
  // Итог «Обновить сейчас» — прямо в карточке и тостом: общий итог страницы висит наверху, его не видно у карточки
  const R = U.refreshed && U.refreshed.id === x.id ? U.refreshed : null;
  const refresh = async e => { const b = e.currentTarget; b.classList.add('busy');
    let r; try { r = await api(`upstreams/${x.id}/refresh`, 'POST', {}); } catch (er) { r = { ok: false, error: er.message }; }
    const upd = (r.updated || []).length, text = r.ok
      ? [upd ? `Обновлены хосты: ${r.updated.join(', ')}.` : 'Хосты без изменений.', (r.new || []).length ? `Новых серверов у продавца: ${r.new.length}.` : ''].filter(Boolean).join(' ')
      : (r.error || 'Неизвестная ошибка') + '. Хосты не тронуты.';
    U.refreshed = { id: x.id, ok: !!r.ok, text, at: Date.now() };
    r.ok ? toast('Подписка прочитана', text) : toast('Подписка всё ещё не читается', r.error || '', 'bad');
    U.listPid = null; U.metaPid = null; b.classList.remove('busy'); render(); };
  const settings = () => {
    const S = { every: x.every, hwid: x.hwid, ua: x.ua || '', os: x.os || '', os_ver: x.os_ver || '', model: x.model || '', url: '', name: x.name || '', id: x.id };
    modal({ title: 'Настройки подписки', icon: ['sliders', 'run'], body: h('div', { class: 'form' },
      fld('Название', h('input', { class: 'inp', value: S.name, oninput: e => { S.name = e.target.value; } })),
      fld('Как часто обновлять', h('select', { class: 'sel', onchange: e => { S.every = +e.target.value; } }, UP_EVERY.map(m => h('option', { value: m, selected: S.every === m }, upEvery(m))))),
      upConnFields(S)),
      actions: [{ l: 'Отмена' }, { l: 'Сохранить', cls: 'primary', fn: async (c, b) => { b.classList.add('busy');
        try { const body = { name: S.name, every: S.every, hwid: S.hwid, ua: S.ua, os: S.os, os_ver: S.os_ver, model: S.model, ...(S.url ? { url: S.url } : {}) };
          await api(`upstreams/${x.id}`, 'PATCH', body); c(); U.listPid = null; render(); toast('Сохранено', ''); }
        catch (er) { toast('Не получилось', er.message, 'bad'); b.classList.remove('busy'); } } }] });
  };
  const rename = l => {
    let name = H(l.host) || l.remark;
    modal({ title: 'Название хоста', icon: ['edit', 'run'], body: h('div', { class: 'form' },
      fld('Название', h('input', { class: 'inp', value: name, oninput: e => { name = e.target.value; } }), 'У продавца: ' + l.remark)),
      actions: [{ l: 'Отмена' }, { l: 'Сохранить', cls: 'primary', fn: async (c, b) => { b.classList.add('busy');
        try { await api(`upstreams/${x.id}/rename`, 'POST', { names: [{ host: l.host, name: name.trim() }] }); hnSet(U, l.host, name.trim()); c(); render(); toast('Переименовано', ''); }
        catch (er) { toast('Не получилось', er.message, 'bad'); b.classList.remove('busy'); } } }] });
  };
  const namesEn = async e => {
    const b0 = e.currentTarget; b0.classList.add('busy');
    let r; try { r = await api(`upstreams/${x.id}/names-en`); } catch (er) { toast('Не получилось', er.message, 'bad'); b0.classList.remove('busy'); return; }
    b0.classList.remove('busy');
    if (!r.names.length) { toast('Уже по-английски', 'Переводить нечего'); return; }
    modal({ title: 'Назвать хосты по-английски?', icon: ['globe', 'run'], body: h('div', { class: 'form' },
      h('div', { class: 'list' }, r.names.map(n => h('div', { class: 'li', style: 'flex-wrap:wrap' }, h('div', { class: 'grow', style: 'min-width:0' },
        h('div', { class: 's', style: 'white-space:normal;overflow-wrap:anywhere' }, n.old), h('div', { class: 't', style: 'white-space:normal;overflow-wrap:anywhere' }, '→ ' + n.name))))),
      h('div', { class: 'hint' }, 'Страны и города — по словарю, остальное — транслитом. Любой хост потом можно переименовать вручную.')),
      actions: [{ l: 'Отмена' }, { l: 'Переименовать', cls: 'primary', fn: async (c, b) => { b.classList.add('busy');
        try { const q = await api(`upstreams/${x.id}/rename`, 'POST', { en: true }); r.names.forEach(n => hnSet(U, n.host, n.name)); c(); render(); toast('Переименовано', pl(q.renamed.length, 'хост', 'хоста', 'хостов')); }
        catch (er) { toast('Не получилось', er.message, 'bad'); b.classList.remove('busy'); } } }] });
  };
  const detach = l => {
    let drop = true; const name = H(l.host) || l.remark;
    modal({ title: 'Отвязать сервер?', icon: ['trash', 'warn'], body: h('div', { class: 'form' },
      h('div', { style: 'overflow-wrap:anywhere' }, `«${name}» больше не будет обновляться из подписки продавца.`),
      switchRow('Убрать и у клиентов', (l.created ? 'Бот удалит хост из панели.' : 'Это ваш хост, поэтому бот его не удалит, а выключит.') + ' Если не убирать, клиенты так и будут видеть этот сервер.', true, v => { drop = v; })),
      actions: [{ l: 'Отмена' }, { l: 'Отвязать', cls: 'danger solid', fn: async (c, b) => { b.classList.add('busy');
        try { await api(`upstreams/${x.id}`, 'PATCH', { unlink: [l.key], ...(drop ? { drop: 1 } : {}) }); c(); U.listPid = null; U.metaPid = null; U.leftPid = null; render();
          toast(drop ? (l.created ? 'Хост удалён' : 'Хост выключен') : 'Отвязан, хост остался', drop ? 'У клиентов пропадёт после обновления подписки в приложении' : ''); }
        catch (er) { toast('Не получилось', er.message, 'bad'); b.classList.remove('busy'); } } }] });
  };
  const remove = () => {
    let drop = x.links.some(l => l.created);
    modal({ title: 'Отключить подписку?', icon: ['trash', 'bad'], body: h('div', { class: 'form' },
      h('div', null, 'Бот перестанет обновлять хосты из этой подписки.'),
      x.links.some(l => l.created) ? switchRow('Убрать и созданные хосты', `Хосты и шаблоны, которые бот создал для подписки (${x.links.filter(l => l.created).length}). Ваши хосты, к которым привязаны серверы, останутся. Если не убирать, клиенты так и будут видеть эти серверы.`, true, v => { drop = v; }) : null),
      actions: [{ l: 'Отмена' }, { l: 'Отключить', cls: 'danger solid', fn: async (c, b) => { b.classList.add('busy');
        try { const q = await api(`upstreams/${x.id}` + (drop ? '?drop=1' : ''), 'DELETE'); c(); U.listPid = null; if (!drop) U.leftPid = null; render();
          toast('Подписка отключена', q.background ? 'Созданные хосты убираю из панели — это займёт до пары минут' : ''); }
        catch (er) { toast('Не получилось', er.message, 'bad'); b.classList.remove('busy'); } } }] });
  };
  const VS = x.via_state || {}, VH = (x.via && (x.via.hosts || (x.via.host ? [x.via.host] : []))) || [], V = VH.length ? x.via : null;
  const viaName = u => H(u) || ((V && V.names) || {})[u] || 'ваш сервер';
  // «Через мои серверы»: клиент входит у продавца, а выходит через вашу ноду — она и считает трафик каждого
  const viaPick = async e => {
    const b0 = e.currentTarget; b0.classList.add('busy');
    let r; try { r = await api(`upstreams/${x.id}/via`); } catch (er) { toast('Не получилось', er.message, 'bad'); b0.classList.remove('busy'); return; }
    b0.classList.remove('busy');
    const good = r.exits.filter(o => !o.why), off = r.exits.filter(o => o.why);
    if (!good.length) { toast('Подходящих серверов нет', off.length ? `${off[0].name}: ${off[0].why}` : 'В панели нет хостов ваших нод', 'bad'); return; }
    const sel = new Set(good.filter(o => r.hosts.includes(o.uuid)).map(o => o.uuid)); let squads = false;
    const more = h('div'), lack = () => [...new Set(good.filter(o => sel.has(o.uuid)).flatMap(o => o.squads))];
    const draw = () => { const l = lack(); squads = false;
      more.replaceChildren(...(l.length ? [switchRow('Дать доступ к этим серверам', 'Без него цепочка не соберётся. Клиенты этих сквадов увидят в подписке и сами серверы, если они не скрыты: ' + l.join(', '), false, v => { squads = v; })] : [])); };
    draw();
    modal({ title: 'Считать трафик через мои серверы', icon: ['chart', 'run'], body: h('div', { class: 'form' },
      h('div', null, 'Клиент подключится к продавцу, а в интернет выйдет через вашу ноду, и ваша панель посчитает его трафик. Сайты увидят IP и страну вашей ноды.'),
      h('div', { class: 'fld' }, h('label', null, 'Ваши серверы'),
        h('div', { class: 'list', style: 'max-height:260px;overflow:auto' }, good.map(o => h('label', { class: 'li', style: 'cursor:pointer' },
          h('input', { type: 'checkbox', checked: sel.has(o.uuid), 'aria-label': o.name, onchange: e2 => { e2.target.checked ? sel.add(o.uuid) : sel.delete(o.uuid); draw(); } }),
          h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't', style: 'white-space:normal;overflow-wrap:anywhere' }, o.name), h('div', { class: 's', style: 'white-space:normal;overflow-wrap:anywhere' }, o.address))))),
        h('div', { class: 'hint' }, 'Выберите два или больше: приложение само берёт самый быстрый из работающих. Лучше из одной страны, иначе страна у клиента будет меняться.')),
      more,
      h('div', { class: 'hint' }, 'Подсчёт приблизительный. Если у клиента медленный интернет и он обрывает загрузки, нода насчитает в разы больше, чем он получил. Лимит трафика у таких клиентов сгорит быстрее.'),
      h('div', { class: 'hint' }, 'Если не отвечает ни один, клиент выходит прямо с сервера продавца — связь остаётся, но этот трафик не считается. Скорость ниже: путь длиннее. Трафик тратится и у продавца, и на вашей ноде.'),
      off.length ? h('details', null, h('summary', { class: 'muted' }, 'Не подходят: ' + off.length), h('div', { class: 'hint', style: 'overflow-wrap:anywhere' }, off.slice(0, 30).map(o => h('div', null, `${o.name} — ${o.why}`)))) : null),
      actions: [{ l: 'Отмена' }, { l: V ? 'Сохранить' : 'Включить', cls: 'primary', fn: async (c, b) => {
        if (!sel.size) { toast('Выберите сервер', 'Хотя бы один', 'bad'); return; }
        if (lack().length && !squads) { toast('Нужен доступ', 'Включите доступ к серверам или выберите другие', 'bad'); return; }
        b.classList.add('busy');
        await viaSet({ hosts: [...sel], squads }, c); b.classList.remove('busy'); } }] });
  };
  // новые серверы из выбранного раздела подписки бот добавляет сам
  const autoPick = async e => {
    const b0 = e.currentTarget; b0.classList.add('busy');
    let r; try { r = await api(`upstreams/${x.id}/sections`); } catch (er) { toast('Не получилось', er.message, 'bad'); b0.classList.remove('busy'); return; }
    b0.classList.remove('busy');
    const ibOpts = upInbounds(U.meta), own = x.inbound && x.inbound.profile ? x.inbound.profile + '|' + x.inbound.inbound : '';
    if (!r.ready && !ibOpts.length) { toast('Нет списка профилей', 'Панель ещё не ответила — попробуйте через минуту', 'bad'); return; }
    if (!r.sections.length) { toast('Серверов в подписке нет', '', 'bad'); return; }
    const A = r.auto || {}, S = { section: (r.sections.find(s => A.on && s.key === A.section) || r.sections.find(s => /бел|обход/i.test(s.name)) || r.sections[0]).key, title: A.title || '', rename: false };
    const secWl = () => WL_RE.test(r.sections.find(q => q.key === S.section).name);
    let ib = A.on && A.inbound ? A.inbound.profile + '|' + A.inbound.inbound : A.on ? own : upGuess(ibOpts, secWl(), own), touched = !!A.on;
    const ibBox = h('div'), drawIb = () => { const o = ibOpts.find(q => q.v === ib);
      ibBox.replaceChildren(...(ibOpts.length ? [fld('На какой профиль', h('select', { class: 'sel', 'aria-label': 'Профиль', onchange: e2 => { ib = e2.target.value; touched = true; drawIb(); } },
        o ? null : h('option', { value: '', selected: true }, '— выберите —'), upIbList(ibOpts, ib)), o ? `Профиль ${upIbSquads(o)}. Уже добавленные серверы останутся на своих профилях.` : 'От профиля зависит, клиенты каких сквадов увидят серверы.')] : [])); };
    drawIb();
    const what = h('div', { class: 'hint', style: 'overflow-wrap:anywhere' });
    const draw = () => { const s = r.sections.find(q => q.key === S.section); what.textContent = `Серверов: ${s.servers.length}, ещё не добавлено: ${s.new}. ${s.servers.slice(0, 6).join(', ')}${s.servers.length > 6 ? ' и другие' : ''}`; };
    draw();
    modal({ title: 'Добавлять новые серверы', icon: ['plus', 'run'], body: h('div', { class: 'form' },
      fld('Откуда', h('select', { class: 'sel', 'aria-label': 'Раздел', onchange: e2 => { S.section = e2.target.value; draw(); if (!touched) { ib = upGuess(ibOpts, secWl(), own); drawIb(); } } }, r.sections.map(s => h('option', { value: s.key, selected: s.key === S.section }, `${s.name} (${s.servers.length})`)))),
      what, ibBox,
      fld('Как называть', h('input', { class: 'inp', placeholder: 'пусто — как у продавца', value: S.title, oninput: e2 => { S.title = e2.target.value; } }), 'Например, «Белый список» → «Белый список 1», «Белый список 2»…'),
      switchRow('Назвать так и уже добавленные', 'Серверы этого раздела получат номера по порядку', false, v => { S.rename = v; }),
      h('div', { class: 'hint' }, 'Продавец убрал такой сервер больше чем на сутки — бот выключит его хост, вернул — включит. Удалённые и отвязанные вами серверы бот заново не добавит.')),
      actions: [A.on ? { l: 'Выключить', fn: (c, b) => autoSet({ on: false }, c, b) } : { l: 'Отмена' }, { l: A.on ? 'Сохранить' : 'Включить', cls: 'primary', fn: (c, b) => { if (ibOpts.length && !ib) { toast('Выберите профиль', '', 'bad'); return; } return autoSet({ on: true, ...S, ...(ib ? { inbound: upIbObj(ib) } : {}) }, c, b); } }] });
  };
  const autoSet = async (body, c, b) => { b.classList.add('busy');
    try { const r = await api(`upstreams/${x.id}/auto`, 'POST', body); c(); U.listPid = null; U.metaPid = null; render();
      if (r.ok === false || r.auto_error) toast('Сохранено, но есть ошибка', r.auto_error || r.error || '', 'bad');
      else toast(body.on ? 'Включено' : 'Выключено', body.on ? ((r.added || []).length ? 'Добавлены: ' + r.added.join(', ') : 'Новых серверов пока нет') : ''); }
    catch (er) { toast('Не получилось', er.message, 'bad'); b.classList.remove('busy'); } };
  const viaSet = async (body, done) => {
    try { const r = await api(`upstreams/${x.id}/via`, 'POST', body), s = r.state || {}, n = (s.via || []).length;
      done && done(); U.listPid = null; U.metaPid = null; render();
      if (r.ok === false) toast('Подписка не прочитана', (r.error || '') + (body.hosts.length ? '. Включу, как только продавец ответит' : ''), 'bad');
      else if (!body.hosts.length) toast('Снова напрямую', 'Клиенты увидят это после обновления подписки');
      else if (s.via_error || !n) toast('Не получилось', s.via_error || (s.via_skip || [])[0] || 'Нет привязанных серверов', 'bad');
      else toast('Включено', `${pl(n, 'сервер', 'сервера', 'серверов')} через ваши ноды. ` + (r.check === 'ok' ? 'Цепочку проверил по подписке мониторинга' : 'Обновите подписку в приложении и проверьте сами'));
    } catch (er) { toast('Не получилось', er.message, 'bad'); U.listPid = null; render(); } };
  const viaOff = () => modal({ title: 'Пустить напрямую?', icon: ['chart', 'warn'], body: h('div', null, 'Клиенты снова пойдут в интернет с серверов продавца. Ваша панель перестанет считать их трафик на этих серверах.'),
    actions: [{ l: 'Отмена' }, { l: 'Пустить напрямую', cls: 'primary', fn: async (c, b) => { b.classList.add('busy'); await viaSet({ hosts: [] }, c); b.classList.remove('busy'); } }] });
  const open = fresh => { U.form = { id: x.id, picks: {}, prev: null, squads: new Set(), fresh: new Set(fresh), inbound: x.inbound && x.inbound.profile ? x.inbound.profile + '|' + x.inbound.inbound : '' }; U.result = null; render();
    setTimeout(() => { const el = document.querySelector(`[data-upform="${x.id}"]`); if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' }); }, 50); };
  const NEW = L.new || [], here = U.form && U.form.id === x.id;
  const O = U.fold || (U.fold = {}), one = (U.list.upstreams || []).length === 1, state = x.error ? 'Не читается' : [x.paused ? 'На паузе' : pl(x.links.length, 'хост', 'хоста', 'хостов'), NEW.length ? `новых серверов: ${NEW.length}` : '', x.last_ok ? 'прочитана ' + ago(x.last_ok * 1000) : 'ещё не читалась'].filter(Boolean).join(' · ');
  return h('details', { class: 'sheet hub-fold up-card', open: here || (O[x.id] ?? one) || null, ontoggle: e => { O[x.id] = e.target.open; } },
    h('summary', null, h('span', { class: 'ic-tile' + (x.error ? ' ns-bad' : '') }, ic(x.error ? 'alert' : 'server')), h('span', { class: 'grow' }, h('b', null, x.name || x.url), h('small', { class: x.error ? 'ns-badt' : '' }, state)), ic('chevD')),
    h('div', { class: 's mono', style: 'font-size:12.5px;color:var(--ink-2);word-break:break-all' }, x.url + ' · HWID ' + x.hwid),
    h('div', { class: 's', style: 'margin-top:4px;color:var(--ink-2)' }, [x.paused ? 'На паузе' : x.every === 0 ? 'Обновляется, когда сервер не открывается из России' : 'Обновляется каждые ' + upEvery(x.every) + ' и когда сервер не открывается', upInfo(x.info)].filter(Boolean).join(' · ')),
    x.error ? h('div', { class: 'notice', style: 'margin:10px 0 0' }, h('span', { class: 'i' }, ic('alert')), h('div', null, h('b', null, 'Не читается'),
      x.error.replace(/[.\s]*$/, '. ') + 'Хосты не тронуты.', x.last_try ? h('div', { class: 's faint', style: 'margin-top:4px' }, 'последняя попытка ' + ago(x.last_try * 1000)) : null)) : null,
    R ? h('div', { class: 'notice' + (R.ok ? ' ok' : ''), style: 'margin:10px 0 0' }, h('span', { class: 'i' }, ic(R.ok ? 'check' : 'alert')),
      h('div', { class: 'grow', style: 'min-width:0' }, h('b', null, R.ok ? 'Подписка прочитана' : 'Обновить не получилось'), R.text),
      btn('', () => { U.refreshed = null; render(); }, 's ghost', 'x', { 'aria-label': 'Скрыть' })) : null,
    NEW.length && !here ? h('div', { class: 'notice info', style: 'margin:10px 0 0;flex-wrap:wrap' }, h('span', { class: 'i' }, ic('plus')),
      h('div', { class: 'grow', style: 'min-width:0;flex:1 1 200px' }, h('b', null, 'Новые серверы у продавца: ' + NEW.length),
        NEW.slice(0, 5).join(', ') + (NEW.length > 5 ? ` и ещё ${NEW.length - 5}` : '')),
      h('div', { class: 'chips', style: 'margin:0;padding:0;flex-basis:100%' },
        btn('Выбрать и добавить', () => open(L.new_keys || []), 's primary', 'plus'),
        btn('Не напоминать', act(`upstreams/${x.id}`, 'PATCH', { ignored: [...(x.ignored || []), ...(L.new_keys || [])] }), 's ghost',
          null, { title: 'Не показывать эти серверы как новые; добавить их можно в «Добавить серверы»' }))) : null,
    (L.missing || []).length ? h('div', { class: 'notice', style: 'margin:10px 0 0' }, h('span', { class: 'i' }, ic('info')), h('div', { style: 'min-width:0' }, h('b', null, 'Пропали у продавца'), L.missing.slice(0, 8).join(', ') + (L.missing.length > 8 ? ` и ещё ${L.missing.length - 8}` : '') + '. Хосты оставлены как есть.')) : null,
    V ? h('div', { class: 'notice' + (VS.via_error ? '' : (VS.via_skip || []).length || (VS.via_bad || []).length ? ' info' : ' ok'), style: 'margin:10px 0 0;flex-wrap:wrap' }, h('span', { class: 'i' }, ic(VS.via_error ? 'alert' : 'chart')),
      h('div', { class: 'grow', style: 'min-width:0;flex:1 1 200px' }, h('b', null, VS.via_error ? 'Трафик не считается' : VH.length > 1 ? 'Трафик считают ваши серверы' : 'Трафик считает ваш сервер'),
        VS.via_error ? `Серверы продавца работают напрямую: ${VS.via_error}` : `Выход: ${VH.map(viaName).join(', ')}. Серверов продавца с учётом: ${(VS.via || []).length}.`,
        !VS.via_error && (VS.via_skip || []).length ? h('div', { class: 's', style: 'margin-top:4px' }, 'Напрямую: ' + VS.via_skip.join(', ')) : null,
        !VS.via_error && (VS.via_bad || []).length ? h('div', { class: 's', style: 'margin-top:4px' }, 'Сейчас не используются: ' + VS.via_bad.join('; ')) : null),
      h('div', { class: 'chips', style: 'margin:0;padding:0;flex-basis:100%' }, btn('Выбрать серверы', viaPick, 's'), btn('Пустить напрямую', viaOff, 's ghost'))) : null,
    h('div', { class: 'chips', style: 'margin-top:14px' }, btn('Обновить сейчас', refresh, 'primary', 'refresh'), here ? null : btn('Добавить серверы', () => open([]), '', 'plus')),
    here ? upForm(U, U.meta) : null,
    h('div', { class: 'up-more' },
    x.links.length ? h('details', { class: 'up-links', open: U.openLinks === x.id || null, ontoggle: e => { U.openLinks = e.target.open ? x.id : null; } },
      h('summary', null, h('span', { class: 'ic-tile' }, ic('route')), h('span', { class: 'grow' }, h('b', null, 'Хосты'), h('small', null, `Обновляются: ${x.links.length}`)), ic('chevD')),
      h('div', { class: 'hint', style: 'margin-top:6px' }, 'Названия бот при обновлениях не трогает.'),
      h('div', { class: 'list', style: 'margin-top:8px' }, x.links.map(l => h('div', { class: 'li', style: 'flex-wrap:wrap;row-gap:6px' },
        h('div', { class: 'grow', style: 'min-width:0;flex:1 1 180px' }, h('div', { class: 't', style: 'white-space:normal;overflow-wrap:anywhere' }, H(l.host) || l.remark),
          h('div', { class: 's', style: 'white-space:normal;overflow-wrap:anywhere' }, 'у продавца: ' + l.remark + (l.created ? ' · создан ботом' : ''))),
        btn('', () => rename(l), 's ghost', 'edit', { 'aria-label': 'Переименовать', title: 'Переименовать хост' }),
        btn('Отвязать', () => detach(l), 's ghost'))))) : null,
      h('div', null, [x.links.length ? ['plus', 'Новые серверы', x.auto && x.auto.on ? `Добавляются сами${x.auto.section ? ` из «${x.auto.name}»` : ''}${x.auto.title ? ` как «${x.auto.title} N»` : ''}` : 'Добавляете сами', autoPick] : null,
        V || !x.links.length ? null : ['chart', 'Считать трафик', 'Через ваши ноды', viaPick], x.links.length ? ['globe', 'Назвать по-английски', '', namesEn] : null,
        ['sliders', 'Настройки подписки', 'Название, расписание, устройство', settings], [x.paused ? 'refresh' : 'clock', x.paused ? 'Продолжить' : 'Пауза', x.paused ? '' : 'Хосты останутся как есть', act(`upstreams/${x.id}`, 'PATCH', { paused: !x.paused })],
        ['trash', 'Отключить подписку', '', remove]].filter(Boolean).map(hubRow))));
}
function setUpstreams(pid) {
  const gs = groups();
  if (!gs.length) return empty('route', 'Групп нет', 'Подписка продавца добавляет хосты в панель одной из ваших групп.');
  if (pid && UI.up && UI.up.pid !== pid) UI.up = null;
  const U = UI.up || (UI.up = { pid: pid || gs[0].id, form: null, result: null });
  upLoad(U); txMeta(U, U.pid, 'meta');
  const M = U.meta, hosts = M && !M.error ? M.hosts : [], L = U.list, r = U.result;
  if (hosts.length) hnSync(hosts);
  const startForm = () => {
    let saved = {}; try { saved = JSON.parse(localStorage.getItem('bn_up_conn') || '{}') || {}; } catch (e) { /* пусто */ }
    U.form = { url: '', hwid: saved.hwid || '', ua: saved.ua || 'Happ/6.4.0', os: saved.os || '', os_ver: saved.os_ver || '', model: saved.model || '',
      name: '', every: 60, squads: new Set(), prefix: '', inbound: '', picks: {}, prev: null };
    U.result = null; render();
  };
  return h('div', { style: 'max-width:820px;min-width:0;overflow-wrap:anywhere' },
    intro('Серверы из подписки продавца — хостами в вашей панели, с автообновлением.',
      'Бот читает подписку как приложение Happ с вашим HWID — продавец видит вас как своего клиента и считает ваш трафик. По расписанию бот перечитывает подписку: продавец сменил сервер после бана — у хоста новый адрес и конфиг, клиенты получат их при следующем обновлении своей подписки. Названия хостов бот при обновлениях не трогает.'),
    gs.length > 1 && !pid ? fld('Группа', h('div', { class: 'chips', style: 'margin-bottom:12px' }, gs.map(p => h('button', { type: 'button', class: 'chip', 'aria-pressed': String(U.pid === p.id),
      onclick: () => { if (U.pid !== p.id) UI.up = { pid: p.id, form: null, result: null }; render(); } }, p.name)))) : null,
    r ? h('div', { class: 'notice' + (r.ok ? ' ok' : ''), style: 'margin-bottom:16px' }, h('span', { class: 'i' }, ic(r.ok ? 'check' : 'alert')),
      h('div', { class: 'grow' }, h('b', null, r.ok ? 'Готово' : 'Не всё получилось'),
        r.ok ? [r.added ? `Хостов добавлено: ${r.added}. ` : '', r.updated ? `Обновлено: ${r.updated.length ? r.updated.join(', ') : 'ничего'}. ` : ''].join('') || 'Изменений нет.'
          : [r.error, ...(r.errors || [])].filter(Boolean).join(' '),
        (r.log || []).length ? h('div', { class: 'log', style: 'margin-top:8px' }, r.log.join('\n')) : null),
      btn('', () => { U.result = null; render(); }, 's ghost', 'x', { 'aria-label': 'Скрыть' })) : null,
    U.form && !U.form.id ? upForm(U, M) : null,
    upLeft(U),
    h('div', { style: 'margin-top:16px' },
      !L ? sk(120) : L.error ? h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('alert')), h('div', null, L.error))
        : !L.upstreams.length ? (U.form ? null : h('p', { class: 'faint' }, 'Подписок продавцов в этой группе пока нет.'))
        : L.upstreams.map(x => upCard(U, x, hosts))),
    U.form ? null : btn('Подключить подписку продавца', startForm, L && L.upstreams && L.upstreams.length ? '' : 'primary', 'plus'));
}

/* ═════════ Переезд бота ═════════ */
function setMigrate() {
  const M = loader('mig', 'migrate');
  if (M.loading) return sk();
  if (M.error && !M.status) return failBox('mig', M.error);
  const F = UI.migf || (UI.migf = { ip: '', port: '22', password: '', key_text: '', showKey: false, bcloud_url: '', dns: true });
  if (['running', 'done'].includes(M.status) || (M.status === 'failed' && M.log.length)) {
    if (M.status === 'running') setTimeout(() => { if (parse().arg === 'migrate') { D.mig = null; render(true); } }, 2000);
    const cur = M.stages.findIndex(x => x.code === M.stage);
    return h('div', { style: 'max-width:720px' },
      h('div', { class: 'list', style: 'margin-bottom:14px' }, M.stages.map((x, i) => { const k = M.status === 'done' || i < cur ? 'done' : i === cur ? (M.status === 'failed' ? 'fail' : 'now') : 'wait';
        return h('div', { class: 'li' }, h('span', { class: 'step-dot ' + k }, k === 'done' ? ic('check') : k === 'fail' ? ic('x') : i + 1), h('div', { class: 'grow' }, h('div', { class: 't', style: k === 'wait' ? 'color:var(--ink-3);font-weight:500' : '' }, x.title)),
          k === 'now' ? h('span', { class: 'st run' }, 'идёт') : null); })),
      M.status === 'done' ? h('div', { class: 'notice ok' }, h('span', { class: 'i' }, ic('check')), h('div', null, h('b', null, 'Готово'),
        `Бот работает на ${M.target.ip}. Через минуту закройте и откройте приложение заново — оно откроется уже с нового сервера. Старый сервер остановлен, данные на нём остались: удалите его, когда убедитесь, что всё работает.`)) : null,
      M.status === 'failed' ? [h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('alert')), h('div', null, h('b', null, 'Переезд не удался'), M.error + '. Бот остался на этом сервере и работает как раньше.')),
        btn('Попробовать снова', () => { D.mig = { ...M, status: 'idle', log: [] }; render(); })] : null,
      h('div', { class: 'section-h', style: 'margin-top:16px' }, h('h2', null, 'Журнал')), h('div', { class: 'log' }, M.log.slice(-14).join('\n')));
  }
  const body = () => ({ ip: F.ip, port: Number(F.port) || 22, password: F.password, key_text: F.showKey ? F.key_text : '', bcloud_url: F.bcloud_url, dns: F.dns });
  const checked = M.facts && M.facts.OS && M.target && M.target.ip === F.ip;
  const ready = M.status === 'ready' && M.target && M.target.ip === F.ip && !M.bad.length;
  const f = M.facts || {};
  return h('div', { style: 'max-width:720px' },
    h('p', { class: 'muted', style: 'margin:0 0 14px' }, 'Переносится всё: база (группы, ноды, задачи, пользователи, история), SSH-ключи бота, журналы, оформление и настройки. Ноды и чекеры трогать не нужно — ключ бота тот же.'),
    h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:14px' },
      h('div', { class: 'row2' }, fld('IP нового сервера', h('input', { class: 'inp mono', 'data-k': 'migip', value: F.ip, placeholder: '203.0.113.10', oninput: e => { F.ip = e.target.value.trim(); } })),
        fld('SSH-порт', h('input', { class: 'inp mono', inputmode: 'numeric', value: F.port, oninput: e => { F.port = e.target.value.trim(); } }))),
      fld('Пароль root', h('input', { class: 'inp', type: 'password', autocomplete: 'new-password', 'data-k': 'migpw', value: F.password, oninput: e => { F.password = e.target.value; } }),
        'Чистый VPS с Ubuntu или Debian. Пароль нужен один раз — бот добавит свой ключ, в базу пароль не сохраняется.'),
      h('div', { class: 'list', style: 'background:var(--sheet-2)' }, switchRow('Вход по SSH-ключу', 'если на сервере вход только по ключу', F.showKey, v => { F.showKey = v; render(); })),
      F.showKey ? fld('Закрытый ключ', h('textarea', { class: 'inp mono', rows: '4', 'data-k': 'migkey', oninput: e => { F.key_text = e.target.value; } }, F.key_text)) : null,
      M.bcloud_internal ? fld('Публичный адрес Bobr Cloud', h('input', { class: 'inp mono', value: F.bcloud_url, placeholder: 'https://cloud.example.com', oninput: e => { F.bcloud_url = e.target.value.trim(); } }),
        'Сейчас бот на одном сервере с Bobr Cloud и ходит к нему напрямую. С нового сервера — по этому адресу.') : null,
      M.cf ? h('div', { class: 'list', style: 'background:var(--sheet-2)' }, switchRow(`Переключить ${M.domain || 'домен'} на новый IP`, 'A-запись в Cloudflare', F.dns, v => { F.dns = v; }))
        : h('div', { class: 'hint' }, `Cloudflare не подключён — A-запись ${M.domain || 'домена'} поменяете сами после переезда.`)),
    checked ? h('div', { class: 'notice' + (M.bad.length ? '' : ' ok') }, h('span', { class: 'i' }, ic(M.bad.length ? 'alert' : 'check')),
      h('div', null, h('b', null, M.bad.length ? 'Сюда переехать нельзя' : 'Сервер подходит'),
        [`${f.OS} ${f.VER || ''}`.trim(), f.MEM ? `${Math.round(f.MEM / 102.4) / 10} ГБ памяти` : '', f.DISK ? `${f.DISK} ГБ свободно` : '', f.DOCKER ? 'Docker есть' : 'Docker поставлю'].filter(Boolean).join(' · '),
        [...M.bad, ...M.warn].map(x => h('div', { style: 'margin-top:4px' }, '· ' + x)))) : null,
    M.busy_jobs ? h('p', { class: 'muted' }, `Идут задачи (${M.busy_jobs}) — переезд станет доступен, когда они закончатся.`) : null,
    h('div', { class: 'chips' },
      btn('Проверить сервер', e => busyBtn(e, async () => { try { D.mig = await api('migrate/check', 'POST', body()); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); }), '', 'shield'),
      btn('Переехать', () => confirmAct({ title: `Переехать на ${F.ip}?`, icon: ['server', 'warn'], ok: 'Переехать',
        text: 'Бот остановится на 2–5 минут: база скопируется, бот запустится на новом сервере' + (M.cf && F.dns ? ', домен переключится на новый IP' : '') + '. Если что-то пойдёт не так, всё вернётся как было.',
        fn: async () => { D.mig = await api('migrate/start', 'POST', body()); F.password = ''; F.key_text = ''; render(); } }), 'primary', null, { disabled: !ready || M.busy_jobs > 0 })));
}

/* ═════════ Резервные копии ═════════ */
function setBackup() {
  const B = loader('bk', 'backup');
  if (B.loading) return sk();
  if (B.error && B.on === undefined) return failBox('bk', B.error);
  const save = async p => { try { D.bk = await api('backup', 'POST', { ...p, tz: tzNow() }); D.su = null; toast('Сохранено'); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); };
  const key = UI.bkKey;
  return h('div', { style: 'max-width:720px' },
    h('p', { class: 'muted', style: 'margin:0 0 14px' }, 'Зашифрованная копия базы — каждый день вам в Telegram. Восстанавливается всё: группы, ноды, пользователи и подписки, задачи, SSH-ключи, настройки.'),
    ...section('Пароль восстановления'),
    key ? h('div', { class: 'sheet', style: 'padding:16px;margin-bottom:14px' }, h('div', { class: 'mono', style: 'font-size:20px;font-weight:600;letter-spacing:.04em;word-break:break-all;margin-bottom:12px' }, key),
        h('div', { class: 'chips' }, btn('Скопировать', () => copy(key, 'Пароль'), 's', 'copy'),
          B.key_saved ? btn('Скрыть', () => { UI.bkKey = null; render(); }, 's') : btn('Я сохранил', async () => { await save({ key_saved: true }); UI.bkKey = null; render(); }, 's primary')))
      : h('div', { class: 'list', style: 'margin-bottom:14px' }, dangerRow('key', B.key_saved ? 'Сохранён у вас' : 'Ещё не сохранён', B.key_saved ? 'Показать снова можно в любой момент' : 'Без него копию не открыть — сохраните в менеджер паролей',
        btn('Показать', e => busyBtn(e, async () => { try { UI.bkKey = (await api('backup/key')).key; } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); }), 's ' + (B.key_saved ? '' : 'primary')))),
    h('p', { class: 'muted', style: 'margin:-6px 0 20px;font-size:13px' }, 'В Telegram пароль не отправляется: тот, у кого окажется файл копии, без пароля её не откроет.'),
    ...section('Расписание'),
    h('div', { class: 'list', style: 'margin-bottom:10px' }, switchRow('Каждый день', 'Файл придёт без звука', B.on, v => save({ on: v }))),
    B.on ? h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:10px' }, h('div', { class: 'row2' }, fld('Время', hourSel(B.hour, x => save({ hour: x }))),
      fld('Хранить на сервере, копий', numIn(B.keep, x => save({ keep: Math.min(30, Math.max(1, x)) }))))) : null,
    h('p', { class: 'muted', style: 'margin:0 0 12px;font-size:13px' }, B.last_at ? `Последняя копия — ${dt(B.last_at, true)}` + (B.last_size ? `, ${gb(B.last_size)}` : '') + '.' : 'Копий ещё не было.'),
    B.last_error ? h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('alert')), h('div', null, h('b', null, 'Последняя копия не удалась'), B.last_error)) : null,
    h('div', { class: 'chips', style: 'margin-bottom:22px' }, btn('Сделать копию сейчас', e => busyBtn(e, async () => {
      try { D.bk = await api('backup/now', 'POST'); const r = D.bk.result; toast(r && r.ok ? 'Копия отправлена вам в Telegram' : (r && r.error) || 'Готово', null, r && r.ok === false ? 'bad' : 'ok'); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); }), 'primary', 'box')),
    ...section('Как восстановить'),
    h('ol', { class: 'sheet', style: 'padding:14px 16px 14px 34px;margin:0 0 22px;line-height:1.6' },
      h('li', null, 'Поставьте бота на новый сервер обычной установкой — тот же токен бота и ваш Telegram ID.'),
      h('li', null, 'Перешлите боту файл последней копии (.bnb) из этого чата.'),
      h('li', null, 'Пришлите пароль — бот покажет, что в копии, и после «Восстановить» перезапустится с ней.')),
    h('div', { class: 'list' }, dangerRow('refresh', 'Новый пароль', 'Новые копии — под новым паролем, старые открываются только старым', btn('Сменить', () => confirmAct({ title: 'Сменить пароль?', icon: ['key', 'warn'], ok: 'Сменить', cls: 'danger solid',
      text: 'Новые копии будут под новым паролем. Старые копии откроются только старым — сохраните оба, пока старые нужны.',
      fn: async () => { const r = await api('backup/key', 'POST'); UI.bkKey = r.key; D.bk = r; render(); } }), 's danger'))));
}

/* ручная смена IP: нода куплена не через бота — новый адрес указывают сами (preset — адрес, на который уже ведёт домен) */
function manualIp(n, d, preset) {
  const v = { ip: preset || '' }, err = h('div', { class: 'err', role: 'alert' });
  modal({ title: `Новый IP для ${n.name}`, icon: ['globe', 'run'], body: h('div', { class: 'form' },
    h('div', null, 'Укажите адрес, который выдал хостер. Бот направит на него домен (если домен в Cloudflare бота; если вы уже поправили его сами — оставит как есть), '
      + 'проверит вход по SSH на новом адресе и обновит адрес ноды и хосты в панели. Доступ SSH — прежний: пароль или ключ не меняются.'),
    fld('Новый IP', h('input', { class: 'inp mono', inputmode: 'decimal', placeholder: '203.0.113.10', value: v.ip, oninput: e => { v.ip = e.target.value.trim(); } }),
      (d && d.ip ? `Бот сейчас заходит на ${d.ip}` : '') + (preset ? `. Домен ноды уже ведёт на ${preset}` : '')), err),
    actions: [{ l: 'Отмена' }, { l: 'Сменить', cls: 'primary', fn: async (c, b) => {
      b.classList.add('busy'); err.textContent = '';
      try { const r = await api(`profiles/${n.pid}/nodes/${n.uuid}/ip`, 'POST', { mode: 'manual', ip: v.ip }); c(); jobToast(`${n.name}: смена IP началась`, r.id); refreshSoon(); }
      catch (x) { err.textContent = x.message; b.classList.remove('busy'); }
    } }] });
}

/* проверка балансировщиков, которые уже стоят в панели */
const BC = {};
function balCheck(pid) {
  const S = BC[pid] || (BC[pid] = {});
  const load = () => { S.loading = true; S.err = ''; return api(`profiles/${pid}/balancer/check`).then(d => { S.d = d; S.at = Date.now(); }, e => { S.err = e.message; }).then(() => { S.loading = false; render(true); }); };
  if (!S.loading && !S.err && (!S.d || Date.now() - S.at > 60e3)) load();
  const fix = ids => e => busyBtn(e, async () => {
    try { const r = await api(`profiles/${pid}/advice/apply`, 'POST', { ids }); D.advice = D.advice || {}; D.advice[pid] = { ...D.advice[pid], run: r.run, at: 0 }; S.d = null; go('advice'); }
    catch (x) { toast('Не получилось', x.message, 'bad'); }
  });
  const wrap = (...x) => h('section', { class: 'section', style: 'max-width:820px' }, h('div', { class: 'section-h' }, h('h2', null, 'Проверка балансировщиков')), x);
  if (S.err) return wrap(h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('alert')), h('div', { class: 'grow' }, h('b', null, 'Не проверил'), S.err), btn('Повторить', load, 's')));
  if (!S.d) return wrap(sk(90));
  const R = S.d.recs, ready = R.filter(r => !r.blocked), N = S.d.notes;
  if (!R.length && !N.length) return wrap(h('div', { class: 'sheet hub-ok' }, ic('check'), h('span', null, h('b', null, 'Всё в порядке'), h('small', null, 'Маршруты и теги балансировщиков проверены'))));
  return wrap(h('div', { class: 'sheet', style: 'padding:14px 16px;display:grid;gap:12px;overflow-wrap:anywhere' },
    R.map(r => h('details', { class: 'adv' }, h('summary', { style: 'cursor:pointer' }, r.title), h('div', { class: 'muted', style: 'margin-top:6px;font-size:13px' }, r.why),
      h('div', { style: 'margin-top:6px;font-size:13px' }, r.names.map(n => h('div', null, n))))),
    N.length ? h('div', null, h('b', null, 'Нужно решить вам'), N.map(n => h('div', { class: 'muted', style: 'font-size:13px' }, n))) : null,
    h('div', { class: 'chips' }, ready.length ? btn('Починить', fix(ready.map(r => r.id)), 's primary', 'zap') : null, btn('Проверить заново', e => busyBtn(e, load), 's', 'refresh'))));
}

/* проба запасного пути: копия балансировщика страны, которую видит один клиент */
const BT = {};
function balTest(pid) {
  const S = BT[pid] || (BT[pid] = { q: '', tag: '', who: null, found: null, n: 0 });
  const load = () => { S.loading = true; S.err = ''; api(`profiles/${pid}/baltest`).then(d => { S.d = d; }, e => { S.err = e.message; }).then(() => { S.loading = false; render(true); }); };
  if (!S.d && !S.loading && !S.err) load();
  if (!S.d || (!S.d.test && !S.d.countries.length)) return null;
  const T = S.d.test, C = S.d.countries, cur = C.find(c => c.tag === S.tag) || C[0];
  const post = b => e => busyBtn(e, async () => {
    try { S.d = await api(`profiles/${pid}/baltest`, 'POST', b); S.who = null; S.q = ''; S.found = null; haptic('ok'); toast(b.off ? 'Проба убрана' : 'Проба включена', b.off ? 'Обновите подписку в приложении' : 'Обновите подписку: три новых пункта в конце списка'); }
    catch (x) { toast('Не получилось', x.message, 'bad'); load(); }
    render();
  });
  const find = v => { S.q = v; S.who = null; clearTimeout(S.t); const n = ++S.n; if (v.trim().length < 2) { S.found = null; return render(); }
    S.t = setTimeout(async () => { let r = []; try { r = (await api('clients/find?q=' + encodeURIComponent(v.trim()))).users.filter(u => u.pid === pid); } catch (x) { r = []; } if (n === S.n) { S.found = r; render(); } }, 350); };
  const step = (t, s) => h('div', { class: 'li', style: 'cursor:default' }, h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't', style: 'white-space:normal' }, t), h('div', { class: 's', style: 'white-space:normal' }, s)));
  const wrap = (...x) => h('section', { class: 'section', style: 'max-width:820px' }, h('div', { class: 'section-h' }, h('h2', null, 'Проба запасного пути')), x);
  if (T) return wrap(h('p', { class: 'muted', style: 'margin:0 0 12px' }, `Идёт для ${T.name}, больше её никто не видит. Обновите подписку в приложении и по очереди включите три новых пункта. Каждому дайте 2–3 минуты и походите по сайтам.`),
    h('div', { class: 'list', style: 'margin-bottom:12px' },
      step(`${T.label} · проба`, 'Обычная работа: сайты открываются как всегда, скорость та же'),
      step(`${T.label} · проба: одна нода упала`, 'В списке есть нода, которой не существует. Первые 1–2 минуты часть сайтов может не открываться, потом всё ровно'),
      step(`${T.label} · проба: проверка недоступна`, 'Приложению кажется, что упали все. Интернет должен работать всё время')),
    btn('Убрать пробу', post({ off: 1 }), '', 'x'));
  if (!S.d.can) return wrap(h('p', { class: 'muted', style: 'margin:0' }, 'Нужна Remnawave поновее: эта версия не умеет показывать хост только одному клиенту.'));
  return wrap(h('p', { class: 'muted', style: 'margin:0 0 12px' }, 'Сейчас приложение продолжает посылать часть соединений на упавшую ноду. Запасной путь это исправляет. Проверьте на себе: рабочие хосты и чужие подписки не меняются.'),
    h('div', { class: 'sheet form', style: 'padding:16px' },
      fld('Страна', h('select', { class: 'sel', onchange: e => { S.tag = e.target.value; render(); } }, C.map(c => h('option', { value: c.tag, selected: c === cur }, `${c.label} · ${pl(c.nodes, 'нода', 'ноды', 'нод')}${c.has ? ' · запасной путь уже есть' : ''}`))),
        cur.nodes < 2 ? 'Внутри пока одна нода — сначала «Рекомендации» → «Собрать в балансировщик страны»' : null),
      fld('Кому показать', h('input', { class: 'inp', 'data-k': 'btq', value: S.who ? S.who.name : S.q, placeholder: 'Имя, @ник или Telegram ID', autocapitalize: 'off', spellcheck: 'false', oninput: e => find(e.target.value) }), 'Ваша собственная подписка'),
      !S.who && S.found ? S.found.length ? h('div', { class: 'list' }, S.found.slice(0, 6).map(u => h('button', { type: 'button', class: 'li', onclick: () => { S.who = u; S.found = null; render(); } },
        h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't' }, u.name), u.handle ? h('div', { class: 's' }, u.handle) : null)))) : h('div', { class: 'hint' }, 'Никого не нашлось') : null,
      h('div', null, btn('Включить пробу', post({ tag: cur.tag, key: S.who && S.who.key }), 'primary', '', { disabled: !S.who || cur.nodes < 2 || null }))));
}

/* ═════════ Балансировщик из хостов ═════════ */
// выбранные хосты → скрытые с тегом; бот делает шаблон Balancer_<тег> и видимый хост-балансировщик (или дополняет готовый)
function setBalancer(pid) {
  const B = UI.bal && UI.bal.pid === pid ? UI.bal : (UI.bal = { pid, meta: null, sel: [], tag: '', remark: '', tpl: '', q: '', showHidden: false });
  const load = () => { B.meta = null; api('profiles/' + pid + '/panel').then(m => { if (UI.bal === B) { B.meta = m; render(true); } })
    .catch(e => { if (UI.bal === B) { B.meta = { error: e.message, hosts: [], templates: [] }; render(true); } }); };
  if (!B.meta && !B.loading) { B.loading = true; load(); }
  const M = B.meta;
  if (!M) return sk(240);
  if (M.error) return [h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('alert')), h('div', null, h('b', null, 'Панель недоступна'), M.error)), btn('Повторить', load, 's')];
  const btags = M.templates.filter(t => t.balancer_tag);
  const q = B.q.trim().toLowerCase();
  const items = M.hosts.filter(x => !x.balancer && (B.showHidden || !x.hidden || B.sel.includes(x.uuid)) &&
    (!q || [x.remark, x.address, x.profile, x.template, ...(x.tags || [])].join(' ').toLowerCase().includes(q)));
  const tag = B.tag.trim().toUpperCase(), tagOk = /^[A-Z0-9_]{1,30}$/.test(tag);
  const exists = btags.find(t => t.balancer_tag === tag);
  const toggle = (u, on) => { B.sel = on ? [...B.sel.filter(x => x !== u), u] : B.sel.filter(x => x !== u); render(); };
  const go = e => busyBtn(e, async () => {
    if (B.sel.length < 2) return toast('Выберите хотя бы два хоста', null, 'info');
    if (!tagOk) return toast('Тег', 'Латиница, цифры, подчёркивание — например DE или FAST', 'info');
    try {
      B.result = await api(`profiles/${pid}/balancer`, 'POST', { hosts: B.sel, tag, remark: B.remark.trim() || tag, template: B.tpl });
      haptic('ok'); toast('Готово', B.result.message); B.sel = []; B.loading = false; B.meta = null; delete (D.hw || {})[pid]; refreshSoon();
    } catch (x) { B.result = { ok: false, message: x.message, log: [] }; haptic('bad'); }
    render();
  });
  const r = B.result;
  return h('div', { style: 'max-width:820px' },
    h('p', { class: 'muted', style: 'margin:0 0 14px' }, 'Отметьте хосты и задайте тег: они станут скрытыми с этим тегом, а в подписке вместо них появится один хост-балансировщик. Если балансировщик с таким тегом уже есть — хосты добавятся в него.'),
    h('div', { class: 'toolbar' }, h('label', { class: 'field-s' }, ic('search'), h('input', { 'data-k': 'balq', placeholder: 'Название, адрес, тег', value: B.q, oninput: e => { B.q = e.target.value; render(); } })),
      h('span', { class: 'muted' }, B.sel.length ? `выбрано ${B.sel.length}` : pl(items.length, 'хост', 'хоста', 'хостов')),
      h('label', { class: 'muted', style: 'display:flex;gap:6px;align-items:center' }, h('input', { type: 'checkbox', class: 'cb', checked: B.showHidden, onchange: e => { B.showHidden = e.target.checked; render(); } }), 'и скрытые')),
    h('div', { class: 'list', style: 'max-height:50vh;overflow:auto;margin-bottom:14px' }, items.length ? items.map(x => h('label', { class: 'switch' },
      h('input', { type: 'checkbox', class: 'cb', checked: B.sel.includes(x.uuid), onchange: e => toggle(x.uuid, e.target.checked) }),
      h('span', { class: 'grow' }, h('b', null, (B.sel.indexOf(x.uuid) === 0 ? '① ' : '') + (x.remark || x.address)),
        h('span', null, [`${x.address}:${x.port}`, x.hidden ? 'скрытый' : '', x.disabled ? 'выключен' : '', (x.tags || []).length ? 'теги ' + x.tags.join(', ') : '', x.template ? 'шаблон ' + x.template : ''].filter(Boolean).join(' · ')))))
      : h('div', { class: 'empty' }, 'Ничего не нашлось')),
    h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:16px' },
      fld('Тег', h('input', { class: 'inp', 'data-k': 'baltag', value: B.tag, placeholder: 'например DE', oninput: e => { B.tag = e.target.value; render(); } }),
        !tag ? 'Латиница, цифры, подчёркивание. По нему балансировщик находит свои хосты.' : !tagOk ? 'Только латиница, цифры и подчёркивание, до 30 символов'
          : exists ? `Балансировщик ${tag} уже есть («${exists.name}») — хосты добавятся в него` : `Будет создан шаблон Balancer_${tag.toLowerCase()} и хост-балансировщик`),
      exists ? null : fld('Название хоста-балансировщика', h('input', { class: 'inp', 'data-k': 'balrem', value: B.remark, placeholder: tag || 'как увидят клиенты', oninput: e => { B.remark = e.target.value; } }),
        'Встанет на место первого отмеченного хоста (①), возьмёт его адрес и inbound.'),
      exists || !btags.length ? null : fld('Шаблон-образец', h('select', { class: 'inp', onchange: e => { B.tpl = e.target.value; } },
        h('option', { value: '' }, 'Сам выберу (NORMAL или первый подходящий)'), btags.map(t => h('option', { value: t.uuid, selected: B.tpl === t.uuid }, `${t.name} · ${t.balancer_tag}`))),
        'Новый балансировщик — копия этого шаблона с вашим тегом.'),
      !btags.length ? h('div', { class: 'hint' }, 'В панели пока нет ни одного шаблона-балансировщика — бот не из чего скопировать новый. Создайте один в панели (Xray JSON с remnawave.injectHosts).') : null),
    btn(exists ? `Добавить в ${tag}` : 'Создать балансировщик', go, 'primary'),
    r ? h('div', { style: 'margin-top:16px' }, h('div', { class: 'notice' + (r.ok ? ' ok' : '') }, h('span', { class: 'i' }, ic(r.ok ? 'check' : 'alert')),
      h('div', null, h('b', null, r.ok ? 'Готово' : 'Не получилось'), r.message)), (r.log || []).length ? h('div', { class: 'log' }, r.log.join('\n')) : null) : null);
}
