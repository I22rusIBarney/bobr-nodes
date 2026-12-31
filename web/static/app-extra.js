'use strict';
/* Новый интерфейс: настройки ноды и SSH, чекеры в России, пополнение баланса, обновление бота и резервные копии. */

/* ═════════ Настройки ноды ═════════ */
const EXTRAS = [['psiphon', 'Psiphon', 'Запасной выход, когда сайты блокируют IP хостера'], ['warp', 'WARP', 'Выход через Cloudflare для сервисов, которые не любят IP дата-центров'],
  ['xhttp', 'Запасной XHTTP', 'Второй вход: напрямую на порт 2083 и/или через Cloudflare CDN, если основной режут'],
  ['xenc', 'Шифрование XHTTP', 'Эксперимент. Запасной XHTTP — с VLESS Encryption и Vision: внутри соединения не видно ни TLS сайта, ни размеров пакетов. Нужны свежие приложения на Xray от 25.9 (Happ, v2rayN, v2rayNG) — старые к этому хосту не подключатся'],
  ['hy2', 'Hysteria2', 'Второй протокол на UDP 443 с обфускацией Salamander, быстрый на плохих каналах. Делит IP с основным входом: если его распознают и забанят IP, отвалится и VLESS']];
/* смена портов Hysteria2: клиент прыгает по UDP 20000–30000, нода переадресует их на 443 */
const HY_HOP_NOTE = 'Эксперимент. Клиент каждые 20–40 секунд переходит на другой UDP-порт из 20000–30000 — против провайдеров, которые душат долгий UDP на одном порту. '
  + 'Incy такую подписку не понимает, в Happ связь может рваться через пару минут. Если у хостера есть внешний фаервол — откройте в нём UDP 20000–30000.';
const hyHopRow = (on, set) => switchRow('Смена портов (port hopping)', HY_HOP_NOTE, on, set);
/* запасной XHTTP: напрямую на домен ноды, через Cloudflare CDN или оба */
const XH_MODES = [{ v: 'direct', l: 'Напрямую' }, { v: 'cdn', l: 'Через CDN' }, { v: 'both', l: 'Оба' }];
const XH_LABEL = { direct: 'напрямую', cdn: 'через CDN', both: 'напрямую и через CDN', off: 'без хостов' };
function xhNote(mode) {
  const direct = '«… XHTTP» — напрямую на домен ноды, порт 2083', cdn = '«… CDN» — через Cloudflare';
  const why = ' Через CDN клиенты подключаются к адресам Cloudflare, а не к IP ноды, — такой вход переживает и бан IP. Нужен токен Cloudflare; '
    + 'для порта 443 через CDN ему нужны права «Origin Rules: Edit» и «Config Rules: Edit», иначе клиенты пойдут через CDN на 2083.';
  return mode === 'cdn' ? 'Появится хост ' + cdn + '.' + why
    : mode === 'both' ? 'Появятся два хоста: ' + direct + ', и ' + cdn + '.' + why
    : 'Появится хост ' + direct + '. Записей и правил в Cloudflare бот не создаёт.';
}
/* тонкие настройки дополнений: страна и домены Psiphon, домены WARP, своя Final Mask — общие для установки, одной ноды и выбранных;
   бот запоминает их на устройстве. Пусто — значения по умолчанию у бота */
const PSI_DEF = 'google.com\ngoogleapis.com\ngstatic.com\ngoogleusercontent.com', WARP_DEF = 'geosite:tiktok\ndomain:cloudflare.com';
const MASK_DEF = JSON.stringify({ tcp: [{ type: 'fragment', settings: { length: '10-20', packets: 'tlshello', interval: '10-20' } }] }, null, 2);
function XO() {
  if (!UI.xo) { let v = {}; try { v = JSON.parse(localStorage.getItem('bn_xo') || '{}') || {}; } catch (e) { /* без памяти */ }
    UI.xo = { region: v.region || '', psi: v.psi || PSI_DEF, warp: v.warp || WARP_DEF, mask: v.mask || MASK_DEF }; }
  return UI.xo;
}
const xoSave = () => { try { localStorage.setItem('bn_xo', JSON.stringify(UI.xo)); } catch (e) { /* без памяти */ } };
const jsonOk = t => { try { return typeof JSON.parse(t) === 'object'; } catch (e) { return false; } };
function extrasFields(on) {  // on: { psi, warp, mask } — какие поля показать
  const o = XO(), area = (k, rows, ph) => h('textarea', { class: 'inp mono', rows: String(rows), spellcheck: 'false', placeholder: ph, oninput: e => { o[k] = e.target.value; xoSave(); } }, o[k]);
  const out = [];
  if (on.psi) out.push(fld('Psiphon: страна выхода', h('input', { class: 'inp mono', style: 'max-width:200px', value: o.region, placeholder: 'любая или DE, NL',
      oninput: e => { o.region = e.target.value.toUpperCase().trim(); xoSave(); } })),
    fld('Psiphon: какие сайты через него', area('psi', 4, PSI_DEF), 'По одному домену в строке.'));
  if (on.warp) out.push(fld('WARP: какие сайты через него', area('warp', 3, WARP_DEF), 'Домены или geosite:, по одному в строке.'));
  if (on.mask) out.push(fld('Final Mask (JSON)', area('mask', 6, MASK_DEF), jsonOk(o.mask) ? 'По умолчанию — фрагментация начала соединения.' : h('span', { class: 'err' }, 'Это не JSON-объект')));
  return out.length ? h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:16px' }, out) : null;
}
const extrasOut = on => { const o = XO(); return {
  psiphon: on.psi ? { enabled: true, region: o.region, domains: o.psi } : undefined, warp: on.warp ? { enabled: true, domains: o.warp } : undefined,
  final_mask_json: on.mask && jsonOk(o.mask) ? o.mask : undefined }; };
/* вход через Cloudflare CDN одной кнопкой (из диагностики): к прямому XHTTP — добавить CDN, иначе — только CDN */
function cdnXhttp(n, d, after) {
  const mode = d && d.xhttp_mode === 'direct' ? 'both' : 'cdn';
  confirmAct({ title: `XHTTP через CDN для ${n.name}?`, icon: ['route', 'run'], ok: 'Добавить',
    text: (d && d.features && d.features.includes('xhttp') ? '' : 'Бот поставит на ноду запасной XHTTP и ') + xhNote(mode)
      + ' Бот зайдёт на сервер по SSH и перезапустит ноду — клиенты переподключатся за несколько секунд; новый хост появится в подписке.',
    fn: async () => { const r = await api(`profiles/${n.pid}/nodes/${n.uuid}/apply`, 'POST', { xhttp: { enabled: true, mode } });
      jobToast(`${n.name}: XHTTP через CDN`, r.id); if (after) after(); refreshSoon(); } });
}
/* Настройки ноды: короткий список с тем, что стоит сейчас, а каждая настройка — на своей странице */
const NSET = { squads: ['Кто видит ноду', 'users'], extras: ['Дополнения', 'layers'], conn: ['Подключение', 'sliders'], ip: ['IP-адреса', 'route'],
  decoy: ['Страница для проверяющих', 'globe'], xray: ['Версия Xray', 'up'], ssh: ['Доступ SSH', 'key'] };
const nsPage = n => (UI.nset && UI.nset.id === n.id && UI.tabs.node === 'more' ? UI.nset.page : '');
const nsOpen = (n, page) => { UI.nset = page ? { id: n.id, page } : null; render(); };
function nsHead(n) {  // шапка страницы настройки: название крупно, под ним — чья она; «Назад» в Telegram своя
  return h('div', { class: 'drawer-h ns-h' }, h('div', { style: 'min-width:0;flex:1' },
    h('button', { type: 'button', class: 'back', onclick: () => nsOpen(n, '') }, ic('chevL'), 'Настройки'),
    h('h2', { class: 'set-h' }, NSET[nsPage(n)][0]), h('p', { class: 'muted', style: 'margin:2px 0 0;overflow-wrap:anywhere' }, n.name)),
    h('button', { type: 'button', class: 'icon-btn x', onclick: closeOverlay, 'aria-label': 'Закрыть' }, ic('x')));
}
function nsSaved(n, d) { return UI.ns && UI.ns.id === n.id ? UI.ns : (UI.ns = { id: n.id, add: {}, port: '', mask: null, xhMode: 'direct', xhChange: null, hyHop: false, ssh: { user: d.ssh.user, port: String(d.ssh.port), key: d.ssh.key, password: '', key_text: '', sudo_password: '' } }); }
/* порт, на который идут клиенты: у основного хоста, а не у запасных входов */
const nsPort = d => ((d.hosts || []).find(x => x.port && x.address === (d.domain || d.address) && !/(XHTTP|HY2|CDN)\s*$/.test(x.remark || '')) || {}).port || d.inbound_port || 443;
function nodeSettings(n, det) {
  const d = det.d;
  if (!d) return det.err ? empty('alert', 'Не загрузилось', det.err) : h('div', { class: 'sk', style: 'height:280px' });
  const page = nsPage(n);
  if (!page) return nsHub(n, d);
  const body = { squads: () => nodeSquads(n), extras: () => nodeTune(n, d, 'extras'), conn: () => nodeTune(n, d, 'conn'), decoy: () => nodeDecoy(n, d),
    ip: () => [...nodeEntries(n, d), ...nodeExitIp(n, d)], xray: () => nodeXray(n, d), ssh: () => nodeSsh(n, d, nsSaved(n, d).ssh) }[page]();
  return h('div', { class: 'ns-page' + (page === 'ip' ? '' : ' one') }, body);
}
function nsHub(n, d) {
  const st = nsSaved(n, d), Q = squadState(n), I = exitState(n).info, Y = decoyState(n);
  if (!Q.d && !Q.err && !Q.busy) Q.load();
  if (d.domain && !Y.st && !Y.loading) setTimeout(() => Y.load(false), 0);
  const has = d.features || [], on = Q.d ? Q.d.squads.filter(x => x.on) : [], ents = (d.entries || []).length, info = Y.st && Y.st.info, run = Y.st && Y.st.run;
  const wait = (Object.keys(st.add).some(k => st.add[k]) || (st.xhChange && st.xhChange !== d.xhttp_mode)) ? 'extras' : '', wait2 = st.stealth || st.port || st.mask != null;
  const unsaved = 'Есть неприменённые изменения', old = xrayBelow(d.xray, XRAY_RU_MIN);
  // [что сейчас, требует внимания, коротко справа]
  const now = {
    squads: Q.err ? ['Не загрузилось', 1] : !Q.d ? ['Смотрю…'] : !Q.d.hosts.length ? ['У ноды нет хостов в панели', 1] : !on.length ? ['Никто', 1]
      : [on.length === Q.d.squads.length ? 'Все сквады' : `${on.length} из ${Q.d.squads.length}: ${on.slice(0, 3).map(x => x.name).join(', ')}${on.length > 3 ? '…' : ''}`],
    extras: [wait ? unsaved : has.length ? EXTRAS.filter(([k]) => has.includes(k)).map(([k, t]) => t + (k === 'xhttp' && XH_LABEL[d.xhttp_mode] ? ' ' + XH_LABEL[d.xhttp_mode] : '')).join(' · ') : 'Не стоят', wait],
    conn: [wait2 ? unsaved : `Порт ${nsPort(d)} · Final Mask ${(d.hosts || []).some(x => x.final_mask) ? 'включён' : 'выключен'}`, wait2],
    ip: [`${ents ? pl(1 + ents, 'вход', 'входа', 'входов') : 'Один вход'} · ${!I ? 'выход с него же' : I.on ? 'выход ' + I.ip : I.ip ? 'отдельный выход не работает' : 'выход с него же'}`, I && !I.on && I.ip],
    decoy: !d.domain ? ['Нужен домен'] : run && run.running ? ['Ставлю…'] : info ? [info.mode !== 'other' && info.up === false ? 'Не работает' : info.mode === 'masq' && info.masq_up === false ? 'Прокси не запущен, показывается запасной сайт'
      : info.mode === 'installer' ? 'Общий сайт установщика' : info.mode === 'other' ? 'Не от нашего установщика' : info.donor && !info.own ? info.donor : 'Свой сайт', (info.mode !== 'other' && info.up === false) || (info.mode === 'masq' && info.masq_up === false)]
      : Y.st && Y.st.error ? ['Не удалось проверить', 1] : [Y.st ? 'Ещё не проверял' : 'Смотрю…'],
    xray: [old ? 'Старая: в новых есть исправления для России' : '', old, d.xray || '?'],
    ssh: d.ssh.bad ? ['Вход не удаётся', 1] : d.ssh.closed ? ['Порт не отвечает', 1] : !d.ssh.source ? ['Не указан, бот не сможет зайти на сервер', 1] : [d.ssh.summary.replace(/ — с тех пор.*/, '')],
  };
  const row = k => { const [text, bad, side] = now[k];
    return h('button', { type: 'button', class: 'li', 'data-ns': k, onclick: () => nsOpen(n, k) }, h('div', { class: 'ic-tile' + (bad ? ' ns-bad' : '') }, ic(bad ? 'alert' : NSET[k][1])),
      h('div', { class: 'grow' }, h('div', { class: 't' }, NSET[k][0]), text ? h('div', { class: 's' + (bad ? ' ns-badt' : '') }, text) : null),
      side ? h('span', { class: 'faint mono', style: 'font-size:14px' }, side) : null, h('span', { class: 'chev' }, ic('chevR'))); };
  const group = (t, ks) => [h('div', { class: 'ns-g' }, t), h('div', { class: 'list', style: 'margin-bottom:18px' }, ks.map(row))];
  return [group('Для клиентов', ['squads', 'extras', 'conn']), group('Сервер', ['ip', 'decoy', 'xray', 'ssh']),
    h('div', { class: 'list', style: 'margin-bottom:24px' }, h('button', { type: 'button', class: 'li', onclick: () => openRebuild(n) }, h('div', { class: 'ic-tile' }, ic('refresh')),
      h('div', { class: 'grow' }, h('div', { class: 't' }, 'Переустановить ноду'), h('div', { class: 's' }, 'На том же сервере, начисто')), h('span', { class: 'chev' }, ic('chevR'))))];
}
/* дополнения и подключение: выбор общий, применяется вместе — нода перезапустится один раз */
function nodeTune(n, d, part) {
  const st = nsSaved(n, d), port = nsPort(d);
  const has = new Set(d.features || []), adds = Object.keys(st.add).filter(k => st.add[k]);
  const xhNow = d.xhttp_mode || '', xhChanged = has.has('xhttp') && !!st.xhChange && st.xhChange !== xhNow;
  const changes = adds.length + (xhChanged ? 1 : 0) + (st.stealth ? 1 : (st.port ? 1 : 0) + (st.mask != null ? 1 : 0));
  const apply = () => confirmAct({ title: `Применить к ${n.name}?`, icon: ['sliders', 'run'], ok: 'Применить',
    text: h('div', null, h('ul', { style: 'margin:0 0 10px;padding-left:18px;color:var(--ink)' },
      adds.map(k => h('li', null, 'Добавить ' + EXTRAS.find(x => x[0] === k)[1] + (k === 'xhttp' ? ` (${XH_LABEL[st.xhMode]})` : k === 'hy2' && st.hyHop ? ' (со сменой портов)' : ''))),
      xhChanged ? h('li', null, `Запасной XHTTP: ${XH_LABEL[st.xhChange]} вместо «${XH_LABEL[xhNow] || 'как сейчас'}»`) : null,
      st.stealth ? h('li', null, 'Уникальные настройки: случайные порт, отпечаток и маска') : null,
      !st.stealth && st.port ? h('li', null, `Порт для клиентов: ${st.port}`) : null,
      !st.stealth && st.mask != null ? h('li', null, 'Final Mask: ' + (st.mask ? 'включить' : 'выключить')) : null),
      'Бот зайдёт на сервер по SSH и перезапустит ноду — клиенты переподключатся за несколько секунд.'),
    fn: async () => {
      const r = await api(`profiles/${n.pid}/nodes/${n.uuid}/apply`, 'POST', { stealth: !!st.stealth || undefined,
        port: st.stealth ? undefined : st.port || undefined, final_mask: st.stealth || st.mask == null ? undefined : st.mask,
        ...extrasOut({ psi: st.add.psiphon, warp: st.add.warp, mask: !st.stealth && st.mask === true }),
        xhttp: st.add.xhttp ? { enabled: true, mode: st.xhMode, enc: !!st.add.xenc } : xhChanged ? { enabled: true, mode: st.xhChange, enc: has.has('xenc') }
          : st.add.xenc && has.has('xhttp') ? { enabled: true, mode: xhNow || 'direct', enc: true } : undefined,
        hy2: st.add.hy2 ? { enabled: true, hop: !!st.hyHop } : undefined });
      UI.ns = null; jobToast(`${n.name}: настройки применяются`, r.id); refreshSoon();
    } });
  const hasFM = (d.hosts || []).some(x => x.final_mask);
  const bar = changes ? h('div', { class: 'apply-bar' }, h('span', { class: 'muted' }, pl(changes, 'изменение', 'изменения', 'изменений')),
    h('span', { class: 'sp' }), btn('Сбросить', () => { UI.ns = null; render(); }, 's'), btn('Применить', apply, 's primary')) : null;
  if (part === 'extras') return [
    h('div', { class: 'section-h' }, h('h2', null, 'Дополнения'), has.size ? btn('Убрать все', () => confirmAct({ title: 'Убрать дополнения?', icon: ['trash', 'warn'], ok: 'Убрать',
      text: `Нода и её хосты вернутся в профиль без ${[...has].map(k => (EXTRAS.find(x => x[0] === k) || [k, k])[1]).join(', ')}. Бот зайдёт по SSH и перезапустит ноду.`,
      fn: async () => { const r = await api(`profiles/${n.pid}/nodes/${n.uuid}/rollback`, 'POST', {}); jobToast(`${n.name}: убираю дополнения`, r.id); refreshSoon(); } }), 's ghost', null, { style: 'margin-left:auto' }) : null),
    h('div', { class: 'list', style: 'margin-bottom:' + (st.add.xhttp || has.has('xhttp') ? '12px' : '20px') }, EXTRAS.filter(([k]) => k !== 'xenc' || has.has('xhttp') || st.add.xhttp).map(([k, t, s]) => has.has(k)
      ? h('div', { class: 'switch' }, h('span', { class: 'grow' }, h('b', null, t), h('span', null, k === 'xhttp' && XH_LABEL[xhNow] ? 'Сейчас: ' + XH_LABEL[xhNow] : s)), h('span', { class: 'st ok' }, 'стоит'))
      : switchRow(t, s, !!st.add[k], v => { st.add[k] = v; render(); }))),
    st.add.hy2 && !has.has('hy2') ? h('div', { class: 'list', style: 'margin:-8px 0 20px' }, hyHopRow(!!st.hyHop, v => { st.hyHop = v; render(); })) : null,
    extrasFields({ psi: st.add.psiphon, warp: st.add.warp }),
    st.add.xhttp || has.has('xhttp') ? (() => {
      const cur = has.has('xhttp') ? (st.xhChange || xhNow || 'direct') : st.xhMode;
      return h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:20px' },
        fld(has.has('xhttp') ? 'Режим запасного XHTTP' : 'Как подключаться к запасному XHTTP',
          seg(XH_MODES, cur, v => { if (has.has('xhttp')) st.xhChange = v; else st.xhMode = v; render(); }, 'Режим XHTTP'),
          (has.has('xhttp') && !xhChanged ? 'Выберите другой режим, чтобы сменить. ' : '') + xhNote(cur)));
    })() : null,
    bar,
  ];
  return [
    h('div', { class: 'section-h' }, h('h2', null, 'Подключение')),
    h('div', { class: 'list', style: 'margin-bottom:12px' }, switchRow('Уникальные настройки', 'Случайные порт (половина нод остаётся на 443), TLS-отпечаток и фрагментация — чтобы ноды не были похожи друг на друга. 443 продолжит работать для старых подписок',
      !!st.stealth, v => { st.stealth = v; render(); })),
    st.stealth ? null : h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:12px' },
      fld('Порт для клиентов', h('input', { class: 'inp mono', 'data-k': 'nport', inputmode: 'numeric', style: 'max-width:160px', placeholder: String(port), value: st.port,
        oninput: e => { st.port = e.target.value.trim(); render(); } }), `Сейчас ${port}. Пусто — не менять, 443 — вернуть стандартный.`),
      fld('Final Mask', seg([{ v: null, l: 'Не менять' }, { v: true, l: 'Включить' }, { v: false, l: 'Выключить' }], st.mask, v => { st.mask = v; render(); }, 'Final Mask'),
        `Сейчас ${hasFM ? 'включён' : 'выключен'}. Маскирует начало соединения — помогает, когда провайдер режет по шаблону.`)),
    !st.stealth && st.mask === true ? extrasFields({ mask: true }) : null,
    bar,
  ];
}
/* отдельный IP для выхода: сайты видят не тот адрес, на который подключаются клиенты */
function exitState(n) {
  const S = UI.xip && UI.xip.id === n.id ? UI.xip : (UI.xip = { id: n.id, ip: '', info: undefined, busy: false });
  if (S.info === undefined) { S.info = null; api(`profiles/${n.pid}/nodes/${n.uuid}/exit-ip`).then(r => { if (r.info) { S.info = r.info; render(true); } }).catch(() => {}); }
  return S;
}
function nodeExitIp(n, d) {
  const S = exitState(n), url = `profiles/${n.pid}/nodes/${n.uuid}/exit-ip`;
  const run = f => async () => { if (S.busy) return; S.busy = true; render();
    try { const r = await f(); S.info = { ...r.info, at: Date.now() / 1000 }; if (r.ok) toast(r.info.on ? 'Готово' : 'Выход с основного IP', r.info.on ? `Сайты теперь видят ${r.info.ip}` : ''); }
    catch (x) { toast('Не получилось', x.message, 'bad'); }
    S.busy = false; render(); };
  const I = S.info, on = I && I.on, main = d.ip || d.address;
  const set = () => confirmAct({ title: 'Выходить с другого IP?', icon: ['route', 'run'], ok: 'Включить',
    text: `Клиенты по-прежнему подключаются к ${main}, а сайты увидят ${S.ip || 'второй адрес сервера'}. Бот проверит адрес и вернёт всё как было, если он не работает. Нода не перезапускается.`,
    fn: async () => { run(() => api(url, 'POST', { on: true, ip: S.ip }))(); } });
  const bad = S.ip && !/^\d{1,3}(\.\d{1,3}){3}$/.test(S.ip);
  return [h('div', { class: 'section-h' }, h('h2', null, 'IP для выхода'), btn('Проверить', run(() => api(url + '?check=1')), 's ghost', 'refresh', { disabled: S.busy, title: 'Зайти на ноду и посмотреть' })),
    h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:24px' },
      I ? h('div', { style: 'overflow-wrap:anywhere' }, h('span', { class: 'st ' + (on ? 'ok' : I.ip ? 'bad' : '') }, on ? 'отдельный' : I.ip ? 'не работает' : 'общий'), ' ',
        on ? `Вход ${main}, выход ${I.ip}` : I.ip ? `Задан ${I.ip}, но сайты видят ${I.seen || 'неизвестно что'}` : `Сайты видят ${I.seen || main} — тот же адрес, что и вход`,
        I.at ? h('span', { class: 'faint' }, ' · ' + ago(I.at * 1000)) : null) : null,
      h('div', { class: 'hint', style: 'margin:0' }, 'Сайты запоминают IP, с которого пришёл клиент. Если это не адрес входа, то при его блокировке подключение к ноде уцелеет. На сервере нужен второй IPv4, который не занят входом. IPv6 это не меняет.'),
      on ? null : fld('Адрес для выхода', h('input', { class: 'inp mono', value: S.ip, placeholder: 'пусто — найти на сервере', spellcheck: 'false', inputmode: 'decimal', style: 'max-width:240px',
        onchange: () => render(), oninput: e => { S.ip = e.target.value.trim(); } }), 'Если хостер выдал второй IP, но на сервере его ещё нет, укажите его — бот добавит сам.', bad ? 'Это не IPv4' : ''),
      h('div', { class: 'chips', style: 'margin:0;padding:0' }, S.busy ? h('span', { class: 'st run' }, 'работаю на ноде…')
        : on || (I && I.ip) ? btn('Вернуть основной IP', run(() => api(url, 'POST', { on: false })), 's') : btn('Включить', set, 's primary', 'route', { disabled: !!bad })))];
}
/* несколько входов: хост на каждом IPv4 сервера, все в балансировщике (общем по тегу или своём у страны) */
function nodeEntries(n, d) {
  const cc = (d.country || '').toUpperCase(), ents = d.entries || [];
  const st = UI.ne && UI.ne.id === n.id ? UI.ne : (UI.ne = { id: n.id, ips: '', mode: 'balancer', tags: 'NORMAL', ctag: cc && cc !== 'XX' ? cc : 'NODES', extra: 'NORMAL', sni: false });
  const main = (d.hosts || []).filter(x => x.address === (d.domain || d.address)), tagged = main.some(x => (x.tags || []).length);
  const ips = ipList(st.ips), badIp = ips.filter(x => !/^\d{1,3}(\.\d{1,3}){3}$/.test(x));
  const tagIn = (k, ph) => h('input', { class: 'inp mono', value: st[k], placeholder: ph, spellcheck: 'false', style: 'max-width:240px;text-transform:uppercase',
    oninput: e => { st[k] = e.target.value.toUpperCase(); } });
  let lang = 'ru'; if (D.st.hosts_en) lang = 'en'; else try { lang = (JSON.parse(localStorage.getItem('bn:hosts:' + n.pid) || '{}').lang) || 'ru'; } catch (e) { /* без хранилища */ }
  const go_ = () => confirmAct({ title: `Несколько входов для ${n.name}?`, icon: ['layers', 'run'], ok: 'Добавить',
    text: 'Бот зайдёт на сервер по SSH, найдёт его IPv4' + (ips.length ? ` и поднимет ${ips.join(', ')}` : '') + ', проверит каждый снаружи и сделает хост на каждом рабочем адресе. '
      + (tagged ? 'Хосты ноды уже с тегами — новые встанут в те же балансировщики.' : st.mode === 'balancer'
        ? `Хост ноды станет скрытым, клиенты увидят балансировщик страны (тег ${(st.ctag || cc).toUpperCase()}).` : `Хосты получат теги ${tagList(st.tags).join(', ')} — их подхватит ваш общий балансировщик.`)
      + (st.sni ? ' У каждого IP будет свой домен и SNI — бот добавит их в сертификат и перезапустит ноду на несколько секунд.' : ' Нода не перезапускается.'),
    fn: async () => {
      const r = await api(`profiles/${n.pid}/nodes/${n.uuid}/apply`, 'POST', { entries: { auto: true, ips, remark_lang: lang, own_sni: st.sni || undefined,
        host_mode: tagged ? 'keep' : st.mode, tags: tagged ? undefined : (st.mode === 'normal' ? tagList(st.tags) : tagList(st.extra)).join(','),
        balancer_tag: !tagged && st.mode === 'balancer' ? (st.ctag || '').trim().toUpperCase() : undefined } });
      UI.ne = null; jobToast(`${n.name}: несколько входов`, r.id); refreshSoon();
    } });
  return [h('div', { class: 'section-h' }, h('h2', null, 'Несколько входов')),
    h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:24px' },
      h('div', { class: 'hint', style: 'margin:0 0 10px' }, ents.length ? `Входов: ${1 + ents.length} — ${d.ip || d.address} и ${ents.join(', ')}. Можно добавить ещё.`
        : 'Если хостер дал серверу несколько IPv4: хост на каждом адресе, все в балансировщике. Заблокируют один IP у какого-то оператора — приложение уйдёт на другой.'),
      fld('Дополнительные IP от хостера', h('input', { class: 'inp mono', value: st.ips, placeholder: 'пусто — найти на сервере', spellcheck: 'false',
        oninput: e => { st.ips = e.target.value; render(true); } }), 'Адреса, уже настроенные на сервере, бот найдёт сам. Здесь — выданные, но не настроенные: бот поднимет их и сохранит на перезагрузку.',
        badIp.length ? 'Нужны адреса IPv4: ' + badIp.join(', ') : ''),
      h('div', { class: 'list', style: 'margin:4px 0 12px' }, switchRow('Свой домен на каждом IP',
        SNI_NOTE + (ents.length ? ' Уже сделанным входам бот тоже сменит SNI.' : ''), !!st.sni, v => { st.sni = v; render(); })),
      tagged ? h('div', { class: 'hint' }, 'Хосты ноды уже с тегами ' + [...new Set(main.flatMap(x => x.tags || []))].join(', ') + ' — новые входы получат те же.')
        : [fld('Балансировщик', seg([{ v: 'balancer', l: 'По стране' }, { v: 'normal', l: 'Общий тег' }], st.mode, v => { st.mode = v; render(); }, 'Балансировщик'),
            st.mode === 'balancer' ? 'Хост ноды станет скрытым, клиенты увидят хост-балансировщик страны. Нет такого — бот создаст.' : 'Видимые хосты с тегами — их подхватит общий балансировщик, настроенный в панели.'),
          st.mode === 'balancer' ? [fld('Тег страны', tagIn('ctag', cc || 'DE')), fld('Ещё теги', tagIn('extra', 'NORMAL'), 'Например NORMAL — чтобы входы попали и в общий авто-выбор.')]
            : fld('Теги', tagIn('tags', 'NORMAL'))],
      h('div', { style: 'margin-top:12px' }, btn('Добавить входы', go_, 's primary', 'layers', { disabled: !!badIp.length || !(d.domain) })),
      !d.domain ? h('div', { class: 'hint' }, 'Нужен домен ноды: на дополнительных IP клиенты подключаются с SNI домена.') : null)];
}
/* какие сквады видят ноду: у хостов в панели своё ограничение, профиль и соседние ноды не трогаем */
function squadState(n) {
  if (UI.nsq && UI.nsq.id === n.id) return UI.nsq;
  const S = UI.nsq = { id: n.id, d: null, err: '', sel: null, q: '' };
  S.take = r => { S.d = r; S.err = ''; S.sel = new Set(r.squads.filter(x => x.on).map(x => x.uuid)); };
  S.load = () => { S.err = ''; S.busy = true; api(`profiles/${n.pid}/nodes/${n.uuid}/squads`).then(S.take, e => { S.err = e.message; }).then(() => { S.busy = false; render(true); }); };
  return S;
}
function nodeSquads(n) {
  const S = squadState(n);
  if (!S.d && !S.err && !S.busy) S.load();
  const head = h('div', { class: 'section-h' }, h('h2', null, 'Кто видит ноду'));
  if (S.err) return [head, h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('alert')), h('div', { class: 'grow' }, S.err), btn('Повторить', () => { S.load(); render(); }, 's'))];
  if (!S.d) return [head, h('div', { class: 'sk', style: 'height:280px' })];
  const L = S.d.squads, was = new Set(L.filter(x => x.on).map(x => x.uuid)), plus = L.filter(x => S.sel.has(x.uuid) && !was.has(x.uuid)), minus = L.filter(x => was.has(x.uuid) && !S.sel.has(x.uuid));
  const part = L.some(x => x.part), news = plus.filter(x => !x.inbound), names = a => a.map(x => x.name).join(', ');
  if (!S.d.hosts.length) return [head, h('p', { class: 'muted', style: 'margin:0' }, 'У ноды нет хостов в панели, поэтому в подписках её нет ни у кого.')];
  const send = async () => { S.take(await api(`profiles/${n.pid}/nodes/${n.uuid}/squads`, 'POST', { squads: [...S.sel] })); toast('Сохранено', minus.length ? 'У остальных нода пропадёт после обновления подписки' : ''); render(); };
  // спрашиваем, только если это заденет и другие ноды; остальное меняется обратно одной галочкой
  const save = e => news.length ? confirmAct({ title: 'Перезапустить ноды профиля?', icon: ['refresh', 'run'], ok: 'Сохранить',
    text: `Пока без доступа к профилю ноды: ${names(news)}. Бот его добавит, и панель перезапустит все ноды этого профиля на несколько секунд. Другие ноды эти сквады не увидят.`, fn: send })
    : busyBtn(e, async () => { try { await send(); } catch (x) { toast('Не получилось', x.message, 'bad'); } });
  const q = S.q.trim().toLowerCase(), shown = L.filter(x => !q || x.name.toLowerCase().includes(q)), all = S.sel.size === L.length;
  return [head,
    h('p', { class: 'muted', style: 'margin:0 0 14px' }, S.d.can ? 'Нода будет в подписке у отмеченных сквадов.' : 'Эта версия панели не умеет ограничивать хосты по сквадам. Обновите Remnawave, и здесь можно будет выбирать.'),
    L.length > 8 ? h('input', { class: 'inp', type: 'search', 'data-k': 'sqq', placeholder: 'Найти сквад', 'aria-label': 'Найти сквад', value: S.q, style: 'margin-bottom:12px', oninput: e => { S.q = e.target.value; render(); } }) : null,
    h('div', { class: 'ns-sum' }, h('b', { 'aria-live': 'polite' }, `Выбрано ${S.sel.size} из ${L.length}`), S.d.can && !q ? h('button', { type: 'button', class: 'ns-all', onclick: () => { S.sel = new Set(all ? [] : L.map(x => x.uuid)); render(); } }, all ? 'Снять все' : 'Выбрать все') : null),
    shown.length ? h('div', { class: 'list' }, shown.map(x => h('label', { class: 'li ns-sq' },
      h('input', { type: 'checkbox', class: 'ns-ck', checked: S.sel.has(x.uuid) || null, disabled: !S.d.can || null, onchange: e => { e.target.checked ? S.sel.add(x.uuid) : S.sel.delete(x.uuid); render(); } }),
      h('span', { class: 'grow' }, h('span', { class: 't' }, x.name), x.part ? h('span', { class: 's', style: 'display:block' }, 'видит не все хосты ноды') : null),
      x.members != null ? h('span', { class: 'faint num' }, pl(x.members, 'клиент', 'клиента', 'клиентов')) : null))) : h('p', { class: 'muted' }, 'Такого сквада нет.'),
    S.d.can && S.sel.size && S.sel.size < L.length ? h('p', { class: 'muted', style: 'margin:12px 0 0;font-size:14px' }, 'Новые сквады ноду не увидят, пока вы не отметите их здесь.') : null,
    S.d.can && (plus.length || minus.length || part) ? h('div', { class: 'apply-bar ns-bar' }, h('span', { class: 'ns-diff' }, !S.sel.size ? 'Нужен хотя бы один сквад'
      : [plus.length ? h('span', null, 'Увидят: ' + names(plus)) : null, minus.length ? h('span', null, 'Перестанут видеть: ' + names(minus)) : null, !plus.length && !minus.length ? 'Часть хостов видна не всем' : null]),
      btn('Сохранить', save, 'primary', null, { disabled: !S.sel.size })) : null];
}
/* своя версия Xray: релизы XTLS или как в образе ноды (по версии панели — так рекомендует Remnawave) */
function nodeXray(n, d) {
  const loadX = () => api('xray/versions?pid=' + n.pid).then(r => ({ ...r, pid: n.pid })).then(r => { D.xrv = r; if (!r.mapping) setTimeout(() => { if (D.xrv === r) loadX(); }, 20000); },
    e => { const E = D.xrv = { error: e.message, pid: n.pid }; setTimeout(() => { if (D.xrv === E) loadX(); }, 20000); })  // GitHub API лёг — через 20 с ещё раз
    .then(() => render(true));  // сопоставление с версиями ноды досчитывается в фоне
  if (!D.xrv || D.xrv.pid !== n.pid) { D.xrv = { loading: true, pid: n.pid }; loadX(); }
  const X = D.xrv, sel = UI.xsel && UI.xsel.id === n.id ? UI.xsel : (UI.xsel = { id: n.id, v: 'image' });
  const upN = outdated(n), both = upN && sel.node !== false;
  const rel = X.releases || [], nodesOf = x => x.nodes && x.nodes.length ? (x.nodes.length > 2 ? `${x.nodes[x.nodes.length - 1]}–${x.nodes[0]}` : x.nodes.join(', ')) : '';
  const go_ = () => confirmAct({ title: sel.v === 'image' ? 'Вернуть Xray из образа ноды?' : `Поставить Xray ${sel.v} на ${n.name}?`, icon: ['up', 'run'], ok: 'Поставить',
    text: (both ? `Сначала нода обновится с ${n.version} до ${n.target}. ` : '') + (sel.v === 'image' ? 'Нода вернётся к версии Xray, которая идёт с её образом.' : `Бот скачает Xray ${sel.v} с GitHub (с проверкой контрольной суммы) и подключит его к ноде, не трогая её docker-compose.`)
      + ' Нода перезапустится на несколько секунд. Если с новой версией она не выйдет на связь, бот вернёт прежнюю.',
    fn: async () => { const r = await api(`profiles/${n.pid}/nodes/${n.uuid}/xray`, 'POST', { version: sel.v, node: both }); jobToast(`${n.name}: ${both ? 'обновляю ноду и Xray' : 'меняю Xray'}`, r.id); refreshSoon(); } });
  const old = xrayBelow(d.xray, XRAY_RU_MIN);
  return [h('div', { class: 'section-h' }, h('h2', null, 'Версия Xray')),
    old ? h('div', { class: 'notice', style: 'background:var(--warn-soft);margin:0 0 12px' }, h('span', { class: 'i', style: 'color:var(--warn)' }, ic('alert')),
      h('div', null, h('b', null, `Xray ${d.xray} старше ${XRAY_RU_MIN}`), 'В новых версиях исправления для России: XHTTP с ограничением соединений, отпечатки без устаревшего Chrome 133. '
        + 'Если нода часто «мигает» из России — поставьте версию не ниже ' + XRAY_RU_MIN + ' и обновите приложения у клиентов (Happ с Xray от 26.9).')) : null,
    h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:20px' },
      fld('Версия', X.loading ? sk(40) : h('select', { class: 'sel', style: 'width:100%', 'aria-label': 'Версия Xray', onchange: e => { sel.v = e.target.value; render(); } },
        h('option', { value: 'image', selected: sel.v === 'image' || null }, 'Как в образе ноды (рекомендуется)'),
        rel.map(x => h('option', { value: x.tag, selected: sel.v === x.tag || null },
          x.tag + (x.tag === X.recommended ? ' ★ для вашей панели' : '') + (nodesOf(x) ? ` · в ноде ${nodesOf(x)}` : '') + (x.pre ? ' · тестовая' : '') + (x.date ? ` · ${x.date}` : '')))),
        X.error ? X.error : `Сейчас ${d.xray ? 'Xray ' + d.xray : 'версия неизвестна'}.` + (X.recommended ? ` Для вашей панели${X.panel ? ' ' + X.panel : ''} подходит нода ${X.node_target}, в ней Xray ${X.recommended} (★).` : '')
          + ' «В ноде» — в какие версии ноды этот Xray вшит. Свою версию ставьте, если в ней есть нужное исправление.'),
      upN ? h('div', { class: 'list', style: 'margin:12px 0' }, switchRow(`Заодно обновить ноду до ${n.target}`, `Сейчас ${n.version}. Xray и нода — разные программы: смена Xray версию ноды не меняет.`, both, v => { sel.node = v; render(); })) : null,
      h('div', { class: 'chips' }, btn(sel.v === 'image' ? 'Вернуть из образа' : `Поставить ${sel.v}`, go_, 's primary', 'up'),
        X.error ? btn('Повторить', () => { D.xrv = null; render(); }, 's', 'refresh') : null))];
}
/* страница, которую видит проверяющий без ключа: своя у каждой ноды вместо общей у установщика Nuvrion */
const DECOY_MODE = { masq: 'прокси на сайт-донор', static: 'свой статический сайт', installer: 'общий сайт установщика', other: 'не установщик Nuvrion — бот приманку не меняет',
  reality: 'подбираю сайт', reality_own: 'свой сайт' };
function decoyNow(i) {
  if (!i) return null;
  const what = i.mode === 'reality' ? (i.own ? `свой сайт на ${i.donor}` : i.donor) : i.mode === 'masq' ? `прокси на ${i.donor}` + (i.name ? ` · запасной сайт «${i.name}»` : '')
    : i.mode === 'static' ? `свой сайт «${i.name || '—'}»` + (i.kind ? ` (${String(i.kind).toLowerCase()})` : '') : DECOY_MODE[i.mode] || i.mode;
  const down = i.mode !== 'other' && i.up === false, mdown = i.mode === 'masq' && i.masq_up === false;
  return h('div', { class: 'li', style: 'padding:10px 12px' }, h('div', { class: 'ic-tile' }, ic('globe')),
    h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't', style: 'white-space:normal' }, 'Сейчас: ' + what),
      h('div', { class: 's', style: 'white-space:normal' }, (mdown ? 'прокси не запущен — показывается запасной сайт · ' : '') + (i.why ? i.why + ' · ' : '') + (i.ts ? 'проверено ' + ago(i.ts * 1000) : ''))),
    i.mode === 'reality' && i.up == null ? null : h('span', { class: 'st ' + (down ? 'bad' : mdown ? 'warn' : i.mode === 'installer' ? 'off' : 'ok') }, down ? 'не работает' : mdown ? 'запасной' : i.mode === 'installer' ? 'общий' : 'работает'));
}
function decoyState(n) {
  if (UI.decoy && UI.decoy.id === n.uuid) return UI.decoy;
  const S = UI.decoy = { id: n.uuid, donor: '', st: null, loading: false, checked: false };
  S.load = check => {
    if (S.loading) return;
    S.loading = true;
    api(`profiles/${n.pid}/nodes/${n.uuid}/decoy` + (check ? '?check=1' : '')).then(r => {
      const was = S.st && S.st.run && S.st.run.running;
      const same = JSON.stringify(S.st) === JSON.stringify(r);
      S.st = r; S.loading = false;
      if (same) return;
      if (was && r.run && !r.run.running) toast(r.run.ok ? (r.run.undo ? 'Готово' : 'Страница стоит') : 'Не получилось', r.run.message, r.run.ok ? 'ok' : 'bad');
      render(true);
    }).catch(x => { S.loading = false; if (S.st && S.st.error === x.message) return; S.st = { ...(S.st || {}), error: x.message }; render(true); });
  };
  return S;
}
function nodeDecoy(n, d) {
  if (d && !d.domain) return [h('div', { class: 'section-h' }, h('h2', null, 'Страница для проверяющих')),
    h('div', { class: 'notice', style: 'margin-bottom:20px' }, h('span', { class: 'i' }, ic('globe')),
      h('div', { class: 'grow' }, h('b', null, 'У ноды нет домена'),
        'Нода подключена по голому IP — без домена нет сертификата, а с ним ни своей страницы, ни прокси на сайт-донор. '
        + 'Бот может поставить её заново на этом же сервере — с доменом, как новую.'),
      btn('Поставить заново', () => openRebuild(n), 's primary', 'refresh'))];
  const S = decoyState(n), load = S.load;
  if (!S.st && !S.loading) setTimeout(() => load(false), 0);
  else if (S.st && !S.st.info && !S.st.error && !S.checked && !S.loading && !(S.st.run && S.st.run.running)) { S.checked = true; setTimeout(() => load(true), 0); }
  const run = S.st && S.st.run, busy = !!(run && run.running);
  if (busy && !S.poll) S.poll = setTimeout(() => { S.poll = null; if (UI.decoy === S && document.querySelector('[data-decoy]')) load(false); }, 3000);
  const go_ = (mode, undo) => e => busyBtn(e, async () => {
    try { const r = await api(`profiles/${n.pid}/nodes/${n.uuid}/decoy`, 'POST', { undo: !!undo, mode, donor: mode === 'masq' ? S.donor : '' }); S.st = { ...(S.st || {}), run: r.run }; render(true); }
    catch (x) { toast('Не получилось', x.message, 'bad'); }
  });
  const R = !!(S.st && S.st.reality), O = S.st && S.st.own_only;       // хостер запрещает чужие сайты — только свой
  const log = run && run.log && run.log.length ? h('div', { class: 'mono', style: 'font-size:12px;line-height:1.5;max-height:180px;overflow:auto;white-space:pre-wrap;opacity:.85' }, run.log.slice(-12).join('\n')) : null;
  return [h('div', { class: 'section-h', 'data-decoy': '1' }, h('h2', null, 'Страница для проверяющих'),
      btn('Проверить', () => load(true), 's ghost', 'refresh', { disabled: busy || S.loading, title: 'Зайти на ноду и посмотреть, что стоит' })),
    h('div', { class: 'sheet', style: 'padding:16px;margin-bottom:20px;display:grid;gap:12px' },
      S.st && S.st.info ? decoyNow(S.st.info) : h('div', { class: 'muted' }, S.loading ? 'Смотрю, что стоит на ноде…' : S.st && S.st.error ? 'Не узнал, что стоит: ' + S.st.error : 'Ещё не проверял, что стоит на ноде.'),
      S.st && S.st.info && S.st.error ? h('div', { class: 'faint', style: 'font-size:13px' }, 'Не удалось обновить: ' + S.st.error) : null,
      busy ? h('div', { class: 'li', style: 'padding:10px 12px;display:grid;gap:8px' },
        h('div', { class: 't' }, h('span', { class: 'st run' }, run.undo ? 'возвращаю' : 'ставлю'), ' ', run.undo ? 'сайт установщика' : DECOY_MODE[run.mode] + (R ? ' · до 10 минут' : ' · обычно 1–3 минуты')), log)
        : run && run.ok === false ? h('div', { class: 'li', style: 'padding:10px 12px;display:grid;gap:8px' },
          h('div', { class: 't', style: 'white-space:normal' }, h('span', { class: 'st bad' }, 'не вышло'), ' ', run.message || ''), log, h('div', null, logBtn(`profiles/${n.pid}/nodes/${n.uuid}/decoy/log`))) : null,
      O ? h('div', { class: 'muted' }, `Здесь можно только свой сайт (${O}): за чужой сервер могут заблокировать. Бот поставит небольшой сайт на домене ноды, ключи и подключения останутся прежними. Список хостеров — в «Настройки» → «Подключения».`)
      : R ? h('div', { class: 'muted' }, 'Кто откроет ноду без ключа, увидит этот сайт, а клиенты подключаются под его именем (SNI). Бот заново просмотрит соседей по сети и выберет живой сайт, '
        + 'а если надёжного нет — поставит свой на домене ноды. Переустанавливать ноду не нужно: ключи прежние, перезапустится только Xray. Не заработает — вернёт как было.')
        : h('div', { class: 'muted' }, 'Кто откроет ноду без ключа (например, проверка ТСПУ), увидит обычный сайт. Установщик ставит один и тот же сайт на все ноды — по нему их легко связать. '
        + '«Прокси на сайт-донор»: нода прозрачно показывает настоящий сайт — соседа по подсети (бот найдёт сам, как SNI для моста) или тот, что укажете; '
        + 'вход, загрузки и ссылки ведут на сам донор. Не откроется — будет свой небольшой сайт. Новые ноды получают это сами.'),
      O ? null : fld(R ? 'Указать сайт вручную' : 'Сайт-донор', h('input', { class: 'inp mono', placeholder: R ? 'пусто — бот подберёт сам' : 'пусто — бот найдёт соседа по подсети', value: S.donor, oninput: e => { S.donor = e.target.value.trim(); } }),
        'Настоящий работающий сайт с HTTPS, главная страница должна открываться без переадресации.'),
      O ? h('div', { class: 'chips' }, btn(R ? 'Свой сайт на домене ноды' : 'Свой статический сайт', go_('static'), 's primary', null, { disabled: busy }))
      : R ? h('div', { class: 'chips' }, btn('Подобрать и применить', go_('masq'), 's primary', 'refresh', { disabled: busy }), btn('Свой сайт на домене ноды', go_('static'), 's', null, { disabled: busy }))
        : h('div', { class: 'chips' }, btn('Прокси на сайт-донор', go_('masq'), 's primary', 'refresh', { disabled: busy }), btn('Свой статический сайт', go_('static'), 's', null, { disabled: busy }),
        btn('Вернуть как было', go_('', true), 's ghost', null, { disabled: busy })))];
}
/* версия Xray, с которой в России заметно лучше (XHTTP + XMUX, свежие uTLS) */
const XRAY_RU_MIN = 'v26.10.21';
function xrayBelow(v, min) {
  const p = x => (String(x || '').match(/(\d+)\.(\d+)\.(\d+)/) || []).slice(1).map(Number);
  const a = p(v), b = p(min);
  if (a.length < 3) return false;
  for (let i = 0; i < 3; i++) if (a[i] !== b[i]) return a[i] < b[i];
  return false;
}
function nodeSsh(n, d, s) {
  const KEYS = [{ v: '', l: 'Без ключа' }, { v: 'own', l: 'Свой ключ' }, ...(isAdmin() || d.ssh.key === 'bot' ? [{ v: 'bot', l: 'Ключ бота' }] : [])];
  const save = e => busyBtn(e, async () => {
    try {
      const r = await api(`profiles/${n.pid}/nodes/${n.uuid}/ssh`, 'POST', { ...s, ip: d.ip || n.address });
      toast(r.ok ? 'Доступ сохранён' : 'Сохранено, но вход не удался', r.message, r.ok ? 'ok' : 'bad');
      s.password = s.key_text = s.sudo_password = ''; D.detail[n.id] = null; render();
    } catch (x) { toast('Не получилось', x.message, 'bad'); }
  });
  const changed = !!(s.password || s.key_text || s.sudo_password) || s.key !== d.ssh.key || s.user !== d.ssh.user || s.port !== String(d.ssh.port);
  return [h('div', { class: 'section-h' }, h('h2', null, 'Доступ SSH'), h('span', { class: 'faint', style: 'font-size:13px' }, d.ssh.summary)),
    d.ssh.source === 'bot' ? h('p', { class: 'muted', style: 'margin:-4px 0 12px' }, 'Сервер купил бот — он заходит паролем из покупки. Менять доступ нужно, только если вы сменили пароль сами.') : null,
    d.ssh.source === 'bcloud' ? h('p', { class: 'muted', style: 'margin:-4px 0 12px' }, 'Сервер из Bobr Cloud — бот сам взял оттуда пароль root по IP ноды. Менять нужно, только если вы сменили пароль или вход.') : null,
    d.ssh.source === 'luxhost' ? h('p', { class: 'muted', style: 'margin:-4px 0 12px' }, `Сервер в ${d.ssh.hoster || 'LuxHost'} — бот сам взял оттуда пароль.`) : null,
    d.ssh.closed ? h('p', { style: 'margin:-4px 0 12px;color:var(--warn)' }, `Порт ${d.ssh.port || 22} не отвечает боту. Меняли порт SSH на сервере — впишите новый ниже` + (d.ssh.has_password ? ', пароль вводить не нужно.' : '.')) : null,
    luxAccessNote(n, d) || luxAccessBtn(n),
    d.ssh.source === 'history' ? h('p', { class: 'muted', style: 'margin:-4px 0 12px' }, 'Бот заходит с доступом, с которым ставил этот сервер раньше (мостом или нодой).') : null,
    !d.ssh.source && d.ssh.why ? h('p', { class: 'muted', style: 'margin:-4px 0 12px;color:var(--warn)' }, 'Из Bobr Cloud доступ не взял: ' + d.ssh.why) : null,
    h('div', { class: 'sheet form', style: 'padding:16px' },
      h('div', { class: 'row2' },
        fld('Пользователь', h('input', { class: 'inp mono', 'data-k': 'su', value: s.user, oninput: e => { s.user = e.target.value.trim(); render(); } })),
        fld('Порт', h('input', { class: 'inp mono', 'data-k': 'sp', inputmode: 'numeric', value: s.port, oninput: e => { s.port = e.target.value.trim(); render(); } }))),
      fld('Пароль', h('input', { class: 'inp', type: 'password', autocomplete: 'off', 'data-k': 'spw', value: s.password, placeholder: d.ssh.has_password ? 'сохранён · введите новый, чтобы заменить' : '', oninput: e => { s.password = e.target.value; render(); } }),
        d.ssh.has_password ? '«-» — убрать сохранённый пароль.' : null),
      fld('Ключ', seg(KEYS, s.key, v => { s.key = v; render(); }, 'Ключ'), s.key === 'bot' ? 'Бот заходит своим ключом. В группах приглашённых пользователей — только на серверы, которые бот сам купил или поставил.' : null),
      s.key === 'own' ? fld('Закрытый ключ', h('textarea', { class: 'inp mono', 'data-k': 'skey', rows: '4', placeholder: d.ssh.has_key ? 'сохранён · вставьте новый, чтобы заменить' : '-----BEGIN OPENSSH PRIVATE KEY-----',
        oninput: e => { s.key_text = e.target.value; render(); } }, s.key_text)) : null,
      s.user !== 'root' ? fld('Пароль sudo', h('input', { class: 'inp', type: 'password', autocomplete: 'off', 'data-k': 'ssudo', value: s.sudo_password, placeholder: d.ssh.has_sudo_password ? 'сохранён' : 'если sudo спрашивает пароль',
        oninput: e => { s.sudo_password = e.target.value; render(); } })) : null,
      h('div', { class: 'chips' }, btn('Сохранить и проверить вход', save, 'primary', null, { disabled: !changed, title: changed ? null : 'Нет изменений' }), btn('Скопировать команду', () => copy(`ssh -p ${s.port || 22} ${s.user}@${d.ip || n.address}`, 'Команда'), '', 'terminal')))];
}

/* ═════════ Чекеры в России ═════════ */
const CK_ST = { running: ['ok', 'работает'], idle: ['ok', 'ждёт подписку'], installing: ['run', 'ставится'], new: ['run', 'ставится'], failed: ['bad', 'ошибка'] };
function setCheckers() {
  if (!D.mon) return empty('radar', 'Мониторинг выключен', 'На этом боте нет проверки из России.');
  const cs = D.mon.checkers || [], R = D.mon.regions || {};
  if (cs.some(c => ['installing', 'new'].includes(c.status))) setTimeout(() => { if (parse().arg === 'checkers') api('monitor').then(r => { D.mon = r; render(true); }).catch(() => {}); }, 6000);
  return h('div', { style: 'max-width:760px' },
    h('p', { class: 'muted', style: 'margin:0 0 14px' }, 'Чекеры — серверы в России. Они проверяют, открываются ли ноды оттуда; бот решает по большинству. Хватит двух-трёх у разных провайдеров.'),
    h('div', { class: 'chips', style: 'margin-bottom:14px' }, btn('Добавить чекер', addChecker, 'primary', 'plus'),
      btn('Проверить сейчас', e => busyBtn(e, async () => { try { await api('monitor/check', 'POST'); toast('Проверка запущена', 'Итог — через 1–2 минуты'); } catch (x) { toast('Не получилось', x.message, 'bad'); } }), '', 'refresh')),
    cs.length ? h('div', { class: 'list' }, cs.map(c => { const [cls, word] = CK_ST[c.status] || ['off', c.status || '—'];
      return h('div', { class: 'li', style: 'flex-wrap:wrap' }, h('div', { class: 'ic-tile' }, ic('radar')),
        h('div', { class: 'grow', style: 'flex:1 1 220px;min-width:0' }, h('div', { class: 't' }, c.name),
          h('div', { class: 's', style: 'white-space:normal' }, [R[c.region], c.ip, c.access, c.by ? 'добавил ' + c.by : ''].filter(Boolean).join(' · ')
            + (c.poll_error ? ' · ' + c.poll_error : c.polled_at ? ` · ответил ${ago(c.polled_at * 1000)}` : '') + (c.status === 'failed' && c.error ? ' · ' + c.error : ''))),
        h('span', { class: 'st ' + (c.poll_error ? 'warn' : cls) }, c.poll_error ? 'не отвечает' : word),
        c.mine ? [btn('Переустановить', () => confirmAct({ title: `Переустановить «${c.name}»?`, icon: ['radar', 'run'], ok: 'Переустановить',
          text: 'Бот зайдёт на сервер и поставит проверку заново. Пара минут.', fn: async () => { await api(`checkers/${c.id}/install`, 'POST', {}); toast('Переустановка началась'); D.mon = await api('monitor'); render(); } }), 's ghost'),
          btn('Убрать', () => confirmAct({ title: `Убрать чекер «${c.name}»?`, icon: ['trash', 'bad'], ok: 'Убрать', cls: 'danger solid',
            text: 'Бот перестанет проверять ноды с этого сервера и остановит на нём проверку. Сам сервер останется.',
            fn: async () => { await api('checkers/' + c.id, 'DELETE'); toast('Чекер убран'); D.mon = await api('monitor'); render(); } }), 's danger')] : null);
    })) : empty('radar', 'Чекеров нет', 'Без них бот не узнает, что ноду заблокировали в России.'));
}
function addChecker() {
  const v = { name: '', ip: '', user: 'root', port: '22', password: '', key: '' }, err = h('div', { class: 'err', role: 'alert' });
  modal({ title: 'Добавить чекер', icon: ['radar', 'run'], body: h('div', { class: 'form' },
    h('div', null, 'Подойдёт любой VPS в России с Ubuntu или Debian. Бот сам поставит проверку.'),
    fld('Название', h('input', { class: 'inp', placeholder: 'Например, Москва МТС', oninput: e => { v.name = e.target.value; } }), 'По названию города бот угадает регион.'),
    h('div', { class: 'row2' }, fld('IP-адрес', h('input', { class: 'inp mono', inputmode: 'decimal', oninput: e => { v.ip = e.target.value.trim(); } })),
      fld('SSH-порт', h('input', { class: 'inp mono', inputmode: 'numeric', value: '22', oninput: e => { v.port = e.target.value.trim(); } }))),
    fld('Пароль root', h('input', { class: 'inp', type: 'password', autocomplete: 'off', oninput: e => { v.password = e.target.value; } }), 'Нужен, чтобы поставить проверку.'), err),
    actions: [{ l: 'Отмена' }, { l: 'Добавить и поставить', cls: 'primary', fn: async (c, b) => {
      b.classList.add('busy'); err.textContent = '';
      try { await api('checkers', 'POST', v); c(); toast('Чекер добавлен', 'Установка займёт пару минут'); D.mon = await api('monitor'); render(); }
      catch (x) { err.textContent = x.message; b.classList.remove('busy'); }
    } }] });
}

/* ═════════ Пополнение баланса Bobr Cloud ═════════ */
function topUp() {
  const W = D.wallet;
  if (!W && luxOn()) return modal({ title: 'Баланс', icon: ['wallet', 'run'], body: h('div', null, luxMoney()), actions: [{ l: 'Закрыть' }] });
  if (!W) return toast('Bobr Cloud не ответил', 'Попробуйте позже', 'bad');
  if (W.astra) return modal({ title: 'Баланс Astra', icon: ['wallet', 'run'], body: h('div', null, `Сейчас ${rubK(W.balance_kop)}. Ваши серверы, продление и смена IP оплачиваются прямо с этого счёта. Пополнить его можно в боте Astra.`, luxOn() ? h('div', { style: 'margin-top:18px' }, luxMoney('Другие хостеры')) : null),
    actions: [{ l: 'Закрыть' }, { l: 'Открыть бота Astra', cls: 'primary', fn: c => { c(); try { tg && tg.openTelegramLink ? tg.openTelegramLink(W.url) : window.open(W.url, '_blank', 'noopener'); } catch (_) { location.href = W.url; }
      setTimeout(() => api('wallet').then(x => { D.wallet = x; render(true); }).catch(() => {}), 60000); } }] });
  const v = { amount: Math.max(W.min_rub || 100, 500), provider: (W.providers[0] || {}).code }, err = h('div', { class: 'err', role: 'alert' });
  const sums = [500, 1000, 3000, 5000].filter(x => x >= (W.min_rub || 0) && x <= (W.max_rub || 1e9));
  const body = h('div', { class: 'form' });
  const draw = () => body.replaceChildren(h('div', null, `На балансе ${rubK(W.balance_kop)} (${W.account}). С него оплачиваются серверы, продление и смена IP.`),
    h('div', { class: 'chips' }, sums.map(x => h('button', { type: 'button', class: 'chip', 'aria-pressed': String(v.amount === x), onclick: () => { v.amount = x; draw(); } }, rub(x)))),
    fld('Своя сумма, ₽', h('input', { class: 'inp mono', inputmode: 'numeric', value: String(v.amount), style: 'max-width:180px', oninput: e => { v.amount = parseInt(e.target.value, 10) || 0; } }), `От ${W.min_rub} до ${W.max_rub} ₽`),
    W.providers.length > 1 ? fld('Способ', seg(W.providers.map(p => ({ v: p.code, l: p.label })), v.provider, x => { v.provider = x; draw(); }, 'Способ оплаты')) : '', err, luxOn() ? h('div', null, luxMoney('Другие хостеры')) : '');
  draw();
  modal({ title: 'Пополнить баланс', icon: ['wallet', 'run'], body, actions: [{ l: 'Отмена' }, { l: 'Перейти к оплате', cls: 'primary', fn: async (c, b) => {
    b.classList.add('busy'); err.textContent = '';
    try {
      const r = await api('wallet/topup', 'POST', { amount_rub: v.amount, provider: v.provider });
      c();
      if (r.url) { try { tg && tg.openLink ? tg.openLink(r.url) : window.open(r.url, '_blank', 'noopener'); } catch (_) { location.href = r.url; } }
      toast('Откройте оплату', 'После оплаты баланс обновится сам', 'info');
      setTimeout(() => api('wallet').then(x => { D.wallet = x; render(true); }).catch(() => {}), 30000);
    } catch (x) { err.textContent = x.message; b.classList.remove('busy'); }
  } }] });
}

/* ═════════ Сервер бота: обновление и резервные копии ═════════ */
function setBot() {
  if (!D.su) {  // настройки — сразу (свои); GitHub и резервные копии — следом, каждый сам дорисует свою часть
    const S0 = D.su = { loading: true, remLoading: true, bk: null };
    api('selfupdate').then(c => { S0.c = c; S0.loading = false; }, e => { S0.error = e.message; }).then(() => render(true));
    api('selfupdate/check').then(r => { S0.rem = r; }, () => { S0.rem = null; }).then(() => { S0.remLoading = false; render(true); });
    api('backup').then(b => { S0.bk = b; }, e => { S0.bk = { error: e.message }; }).then(() => render(true));
  }
  const S = D.su;
  if (S.error) return empty('alert', 'Не загрузилось', S.error, btn('Повторить', () => { D.su = null; render(); }, 'primary'));
  if (S.loading) return h('div', { class: 'sk', style: 'height:300px' });
  const { c, rem, bk } = S, latest = rem && rem.state === 'latest', testing = rem && rem.state === 'testing';
  if (testing && !S.poll) S.poll = setTimeout(() => api('selfupdate/check?force=1').then(r => { S.rem = r; }).catch(() => {}).then(() => { S.poll = null; render(true); }), 20000);
  const upNow = () => confirmAct({ title: testing ? 'Обновить, когда пройдут тесты?' : 'Обновить бота сейчас?', icon: ['up', 'run'], ok: 'Обновить',
    text: (testing ? 'Новая версия ещё проходит тесты на GitHub. Сервер дождётся их (обычно 2–3 минуты) и обновит бота; если тесты не пройдут, обновление отменится. ' : '')
      + 'Бот перезапустится примерно на 10 секунд, ' + (c.busy ? `а задачи (${c.busy}) продолжит сам с того же места` : 'настройки и ноды не тронет') + '. Если новая версия не запустится, бот сам вернёт прежнюю.',
    fn: async () => { const r = await api('selfupdate/now', 'POST', { force: true }); UI.updating = true; toast('Обновление запланировано', r.message + '. Страница обновится сама, когда бот перезапустится'); pollFast(); } });
  const fresh = (rem && rem.version && rem.version !== c.version.number) ? rem.version : '';
  const saveUpd = async p => { try { Object.assign(c, await api('selfupdate', 'POST', p)); toast('Сохранено'); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); };
  const next = (c.changelog || [])[0];
  return h('div', { style: 'max-width:720px' },
    h('div', { class: 'list', style: 'margin-bottom:12px' },
      h('div', { class: 'li', style: 'flex-wrap:wrap' }, h('div', { class: 'ic-tile' }, ic('up')),
        h('div', { class: 'grow', style: 'flex:1 1 220px' }, h('div', { class: 't' }, `BobrNet ${c.version.number}`),
          h('div', { class: 's', style: 'white-space:normal' }, S.remLoading ? 'Проверяю GitHub…' : !rem ? 'GitHub не ответил' : latest ? 'Последняя версия' : rem.state === 'ready' ? (fresh ? `Есть ${fresh}` : 'Есть обновление')
            : testing ? `${fresh ? 'Готовится ' + fresh : 'Новая версия'} — проходит тесты на GitHub, обычно 2–3 минуты` : rem.state === 'failed' ? `${fresh || 'Новая версия'} не прошла тесты — обновление недоступно` : rem.error || 'Не удалось проверить')),
        rem && (rem.state === 'ready' || testing) ? h('span', { class: 'chips', style: 'margin:0;padding:0' }, btn(testing ? 'Обновить, когда пройдут тесты' : 'Обновить сейчас', upNow, 's primary'),
          !c.on && !c.once ? btn(`Ночью в ${String(c.hour).padStart(2, '0')}:00`, e => busyBtn(e, async () => { try { const r = await api('selfupdate/night', 'POST', {}); c.once = true; toast('Запланировано', r.message); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); }), 's')
            : c.once && !c.on ? h('span', { class: 'tag' }, `обновлюсь ночью в ${String(c.hour).padStart(2, '0')}:00`) : null)
          : btn('Проверить', e => busyBtn(e, async () => {
            try { S.rem = await api('selfupdate/check?force=1');
              const st = S.rem.state; toast(st === 'latest' ? 'Новых версий нет' : st === 'ready' ? 'Есть обновление' : st === 'testing' ? 'Новая версия проходит тесты' : st === 'failed' ? 'Новая версия не прошла тесты' : 'Не удалось проверить', st === 'unknown' ? S.rem.error : null, st === 'failed' || st === 'unknown' ? 'bad' : 'ok'); }
            catch (x) { toast('Не получилось', x.message, 'bad'); } render(); }), 's', 'refresh')),
      rem && rem.via === 'raw' ? h('div', { class: 'li' }, h('div', { class: 's', style: 'white-space:normal' },
        `${rem.note}. Версию бот узнал прямо из репозитория; тесты сервер проверит сам при обновлении.`)) : null,
      rem && (rem.state === 'ready' || testing) && (rem.changes || []).length ? h('details', { class: 'li', style: 'display:block' }, h('summary', { style: 'cursor:pointer;font-weight:600' }, `Что будет в ${fresh || 'новой версии'}`),
        h('ul', { style: 'margin:8px 0 0;padding-left:20px' }, rem.changes.flatMap(r => (r.items || []).map(i => h('li', { style: 'margin:4px 0' }, i.text))).slice(0, 12))) : null,
      switchRow('Обновляться автоматически', `Ночью в ${c.hour}:00 по вашему времени`, c.on, v => saveUpd({ on: v }))),
    next ? h('details', { class: 'more-opts', style: 'margin-bottom:22px' }, h('summary', null, `Что нового в ${next.version}`),
      h('ul', { style: 'margin:8px 0 0;padding-left:18px' }, next.items.map(i => h('li', { style: 'margin-bottom:6px' }, i.text)))) : null,
    h('div', { class: 'list' }, dangerRow('box', 'Резервные копии', !bk ? 'Загружаю…' : bk.error ? bk.error : bk.on ? `Каждую ночь в ${bk.hour}:00` + (bk.last_at ? ` · последняя ${ago(bk.last_at * 1000)}` : '') : 'Выключены', btn('Открыть', () => go('settings/backup'), 's'))));
}

/* выбранные ноды: дополнения, порт, Final Mask, уникальные настройки — задача на каждую */
function bulkApply(list) {
  const S = { add: {}, xh: 'direct', port: '', mask: null, stealth: false, hyHop: false };
  const body = () => h('div', { class: 'form' },
    h('div', { class: 'muted' }, list.map(n => n.name).join(', ')),
    h('div', { class: 'list' }, EXTRAS.filter(([k]) => k !== 'xenc' || S.add.xhttp).map(([k, t, sub]) => switchRow(t, sub, !!S.add[k], v => { S.add[k] = v; draw(); }))),
    S.add.hy2 ? h('div', { class: 'list', style: 'margin-top:8px' }, hyHopRow(S.hyHop, v => { S.hyHop = v; draw(); })) : null,
    S.add.xhttp ? fld('Запасной XHTTP', seg(XH_MODES, S.xh, v => { S.xh = v; draw(); }, 'Режим XHTTP'), xhNote(S.xh)) : null,
    extrasFields({ psi: S.add.psiphon, warp: S.add.warp }),
    h('div', { class: 'list' }, switchRow('Уникальные настройки', 'У каждой ноды свои случайные порт, отпечаток и маска — порт и маска ниже не нужны', S.stealth, v => { S.stealth = v; draw(); })),
    S.stealth ? null : [fld('Порт для клиентов', h('input', { class: 'inp mono', inputmode: 'numeric', style: 'max-width:160px', placeholder: 'не менять', value: S.port,
        oninput: e => { S.port = e.target.value.replace(/\D/g, ''); } }), 'Пусто — не менять, 443 — вернуть стандартный.'),
      fld('Final Mask', seg([{ v: null, l: 'Не менять' }, { v: true, l: 'Включить' }, { v: false, l: 'Выключить' }], S.mask, v => { S.mask = v; draw(); }, 'Final Mask')),
      S.mask === true ? extrasFields({ mask: true }) : null]);
  const box = h('div'); const draw = () => box.replaceChildren(body()); draw();
  modal({ title: `Настроить ${pl(list.length, 'ноду', 'ноды', 'нод')}`, icon: ['sliders', 'run'], body: box,
    actions: [{ l: 'Отмена' }, { l: 'Применить', cls: 'primary', fn: async (c, b) => {
      const adds = Object.keys(S.add).filter(k => S.add[k]);
      if (!adds.length && !S.stealth && !S.port && S.mask == null) return toast('Нечего менять', 'Включите дополнение или выберите, что поменять', 'info');
      b.classList.add('busy');
      const payload = { stealth: S.stealth || undefined, port: S.stealth || !S.port ? undefined : +S.port, final_mask: S.stealth || S.mask == null ? undefined : S.mask,
        ...extrasOut({ psi: S.add.psiphon, warp: S.add.warp, mask: !S.stealth && S.mask === true }),
        xhttp: S.add.xhttp ? { enabled: true, mode: S.xh, enc: !!S.add.xenc } : undefined, hy2: S.add.hy2 ? { enabled: true, hop: !!S.hyHop } : undefined };
      const by = {}; list.forEach(n => { (by[n.pid] = by[n.pid] || []).push(n.uuid); });
      let ids = 0; const skipped = [];
      try { for (const [pid, uuids] of Object.entries(by)) { const r = await api(`profiles/${pid}/nodes/apply-many`, 'POST', { uuids, ...payload }); ids += r.ids.length; skipped.push(...r.skipped.map(x => `${x.name}: ${x.why}`)); } }
      catch (x) { b.classList.remove('busy'); return toast('Не получилось', x.message, 'bad'); }
      c(); UI.sel.clear(); UI.selMode = false;
      toast(`Запущено: ${pl(ids, 'задача', 'задачи', 'задач')}`, skipped.length ? 'Пропущены — ' + skipped.join('; ') : 'Ход — в «Задачах»', skipped.length && !ids ? 'bad' : 'ok'); refreshSoon();
    } }] });
}
