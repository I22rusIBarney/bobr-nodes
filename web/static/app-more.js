'use strict';
/* Новый интерфейс: мастер «Добавить ноды», группы, задачи, настройки. Общие помощники — в app-core.js и app.js. */

const periodPrice = (kop, months, pct) => (months <= 1 ? kop : Math.ceil(kop * months * (100 - Math.max(0, pct)) / 100 / 100) * 100);  // как в Bobr Cloud
const busyBtn = async (e, fn) => { const b = e.currentTarget; b.classList.add('busy'); b.disabled = true; try { await fn(); } finally { b.classList.remove('busy'); b.disabled = false; } };
const fld = (label, input, hint, err) => h('div', { class: 'fld' }, h('label', null, label), input, err ? h('div', { class: 'err', role: 'alert' }, err) : hint ? h('div', { class: 'hint' }, hint) : null);

/* ═════════ Мастер «Добавить ноды» ═════════ */
function openDeploy(pid) {
  if (!groups().length) return modal({ title: 'Сначала подключите панель', icon: ['layers', 'run'], body: 'Ноды живут в группах: группа — это панель Remnawave со своим доменом.',
    actions: [{ l: 'Отмена' }, { l: 'Подключить панель', cls: 'primary', fn: c => { c(); newGroup(); } }] });
  // без Bobr Cloud можно поставить ноду на свой сервер; без Cloudflare и группы — нельзя (DNS и панель)
  const iss = D.st.issues || [], noBc = iss.some(x => /Bobr Cloud/.test(x)), rest = iss.filter(x => !/Bobr Cloud/.test(x));
  if (rest.length) return modal({ title: 'Нужна настройка', icon: ['sliders', 'warn'], body: 'Чтобы ставить ноды, сначала: ' + iss.join(', ') + '.',
    actions: [{ l: 'Отмена' }, { l: 'Открыть настройки', cls: 'primary', fn: c => { c(); go('settings/connections'); } }] });
  const p = parse();
  UI.wiz = { step: 0, pid: pid || (p.name === 'group' && +p.arg) || groups()[0].id, src: noBc ? 'ssh' : 'buy', locs: [], offer: {}, count: {}, period: '1m', sel: new Set(),
    domains: {}, err: '', extras: { psi: false, warp: false, xh: false, xhMode: 'direct', xhEnc: false, hy: false, hyHop: false }, port: '', ids: null,
    ssh: { ip: '', cc: '', other: '', hoster: '', user: 'root', port: '22', auth: 'password', password: '', key_text: '', lux: null } };
  wizLoad(); go('deploy');
}
/* нода заново на сервере другого хостера: бот чистит сервер сам по SSH или ставит на систему, которую переустановили у хостера */
function openRebuildOwn(n, t) {
  const st = { fresh: false, lux: false, url: t.hoster_url || '', opened: false }, box = h('div', { class: 'form' });
  let next = null;
  const openCab = e => busyBtn(e, async () => {
    try {
      if (st.url !== (t.hoster_url || '')) { const r = await api(`profiles/${n.pid}/nodes/${n.uuid}/hoster`, 'POST', { url: st.url }); st.url = t.hoster_url = r.url; }
      if (!st.url) return toast('Нужна ссылка', 'Вставьте адрес кабинета хостера', 'bad');
      openExternal(st.url); st.opened = true; draw();
    } catch (x) { toast('Не получилось', x.message, 'bad'); }
  });
  const draw = () => {
    box.replaceChildren(
      h('p', { class: 'muted', style: 'margin:0' }, (t.lux ? `Сервер ${t.ip} останется тем же. Бот поставит на него ноду заново` : `Сервер ${t.ip} не из Bobr Cloud — систему на нём бот переустановить не может, но поставит ноду заново`) + ` с доменом, как новую: `
        + 'установщик, домен, сквады и дополнения выберете в мастере. Прежняя нода уйдёт из панели. Пока ставится — 5–15 минут — нода не работает.'),
      fld('Сервер', t.lux ? seg([{ v: false, l: 'Почистить' }, { v: true, l: 'Чистая система' }], st.lux, v => { st.lux = v; draw(); }, 'Сервер')
          : seg([{ v: false, l: 'Почистит бот' }, { v: true, l: 'Переустановлю у хостера' }], st.fresh, v => { st.fresh = v; draw(); }, 'Сервер'),
        st.lux ? `${t.lux_name || 'LuxHost'} сотрёт все программы и файлы на сервере и заново поставит систему. Новый доступ бот возьмёт сам. Дольше на 3–15 минут.`
          : t.lux ? `Бот зайдёт по SSH, остановит прежнюю ноду и уберёт её файлы. Не выйдет — предложит переустановить систему через ${t.lux_name || 'LuxHost'}.` : st.fresh ? null : 'Бот зайдёт по SSH, остановит прежнюю ноду и уберёт её файлы. Не выйдет — подскажет переустановить систему у хостера и продолжит, когда она будет готова.'),
      st.fresh ? h('div', { class: 'sheet', style: 'padding:12px;display:grid;gap:10px' },
        h('b', null, st.opened ? '2. Когда система переустановится — вернитесь сюда' : '1. Переустановите систему у хостера'),
        h('div', { class: 'muted', style: 'font-size:13px' }, 'В кабинете хостера запросите переустановку ОС (Ubuntu 24.04 или Debian 12) и дождитесь, пока сервер включится. '
          + 'Новый пароль, если хостер его выдаст, понадобится в мастере.'),
        h('div', { style: 'display:flex;gap:8px;flex-wrap:wrap' },
          h('input', { class: 'inp mono', style: 'flex:1;min-width:180px', placeholder: 'https://… — кабинет хостера', value: st.url, oninput: e => { st.url = e.target.value.trim(); } }),
          btn('Открыть кабинет', openCab, 's' + (st.opened ? '' : ' primary'), 'globe'))) : '');
    if (next) next.textContent = st.fresh ? 'Систему переустановил — дальше' : 'Дальше';
  };
  draw();
  modal({ title: `Поставить ${n.name} заново?`, icon: ['refresh', 'run'], body: box,
    actions: [{ l: 'Отмена' }, { l: 'Дальше', cls: 'primary', ref: b => { next = b; draw(); }, fn: c => {
      if (st.fresh && st.url !== (t.hoster_url || '')) api(`profiles/${n.pid}/nodes/${n.uuid}/hoster`, 'POST', { url: st.url }).catch(() => {});
      c(); openDeploy(n.pid);
      const w = UI.wiz;
      if (!w) return;
      w.src = 'ssh';
      Object.assign(w.ssh, { ip: t.ip, cc: t.country || '', hoster: t.hoster || '', auth: t.has_ssh && !st.fresh ? 'saved' : 'password' });
      if (st.lux) w.ssh.lux = { id: t.lux, ip: t.ip, name: n.name, place: '', hoster: t.lux_name };
      w.rebuild = { uuid: n.uuid, own: true, fresh: st.fresh, lux: st.lux, luxName: t.lux_name, hasSsh: !!t.has_ssh, from: n.name };
      render();
    } }] });
}
/* нода заново на своём же сервере Bobr Cloud — с доменом, как новая */
function openRebuild(n) {
  api(`profiles/${n.pid}/nodes/${n.uuid}/rebuild`).then(t => {
    if (t.own) return openRebuildOwn(n, t);
    if (!t.server_id) return toast('Поставить заново не получится', t.why || '', 'bad');
    const st = { reinstall: false }, box = h('div', { class: 'form' });
    const draw = () => box.replaceChildren(
      h('p', { class: 'muted', style: 'margin:0' }, `Сервер ${t.name || '#' + t.server_id} (${t.ip}, ${t.os}) останется тем же — бот поставит на него ноду с доменом, как новую: `
        + 'домен, сквады и дополнения выберете в мастере. Прежняя нода уйдёт с сервера и из панели, клиенты переподключатся на новую. Пока ставится — 5–15 минут — эта нода не работает.'),
      fld('Сервер', seg([{ v: false, l: 'Почистить' }, { v: true, l: 'Переустановить систему' }], st.reinstall, v => { st.reinstall = v; draw(); }, 'Сервер'),
        st.reinstall ? 'Bobr Cloud сотрёт всё на сервере и поставит чистую систему — дольше на 3–10 минут.'
          : 'Бот остановит прежнюю ноду и уберёт её файлы. Не выйдет — сам переустановит систему через Bobr Cloud.'));
    draw();
    modal({ title: `Поставить ${n.name} заново?`, icon: ['refresh', 'run'], body: box,
      actions: [{ l: 'Отмена' }, { l: 'Дальше', cls: 'primary', fn: c => {
        c(); openDeploy(n.pid);
        const w = UI.wiz;
        if (!w) return;
        Object.assign(w, { src: 'own', rebuild: { uuid: n.uuid, sid: t.server_id, reinstall: st.reinstall, from: n.name } });
        wizLoadOwn(); render();
      } }] });
  }).catch(x => toast('Не получилось', x.message, 'bad'));
}
/* установщик этой установки: как в группе (по умолчанию), встроенный или другой утверждённый скрипт */
function wizScript(w) {
  const p = G(w.pid) || {};
  if (w.script === undefined) return { id: p.script_id || null, title: p.script || 'встроенный установщик', group: true };
  if (w.script === 'xenc') return { id: null, xenc: true, title: 'XHTTP + VLESS Encryption (без Nuvrion)' };
  if (w.script === 'hy2') return { id: null, xenc: true, hy2: true, title: 'Hysteria2 + Salamander (без Nuvrion)' };
  if (!w.script) return { id: null, title: 'встроенный установщик' };
  const s = (Array.isArray(D.scrList) ? D.scrList : []).find(x => x.id === w.script);
  return { id: w.script, title: s ? s.title : 'скрипт #' + w.script };
}
const wizScriptOut = w => ({ script_id: w.script === undefined ? 'group' : (w.script || null) });
/* что было с нодами, которые уже стояли на этом IP */
const wizStale = x => { const L = x.left || [x.domain || x.ip];
  return L.length ? ` · система переустановлена — ${L.length > 1 ? 'прежние ноды' : 'прежняя нода'} ${L.join(', ')} ${L.length > 1 ? 'уйдут' : 'уйдёт'} из панели` : ' · система переустановлена, сервер чистый'; };
const wizAgo = s => s < 5400 ? 'в первый час' : s < 172800 ? `через ${Math.round(s / 3600)} ч` : `через ${pl(Math.round(s / 86400), 'день', 'дня', 'дней')}`;
function wizPast(C) {
  const P = C.past; if (!P || !P.nodes) return null;
  if (!P.bad.length) return h('div', { class: 'muted', style: 'font-size:13px;margin-bottom:8px' },
    `Бот уже ставил сюда ноды: ${P.nodes}. Блокировок из России мониторинг у них не записал. Если клиенты жаловались, дело может быть в их операторах: у чекеров бот этого не увидит.`);
  return h('div', { class: 'notice', style: 'margin:0 0 10px;flex-wrap:wrap' }, h('span', { class: 'i' }, ic('alert')),
    h('div', { class: 'grow', style: 'min-width:0;flex:1 1 200px;overflow-wrap:anywhere' }, h('b', null, `На этом IP ноды уже блокировали: ${P.bad.length} из ${P.nodes}`),
      P.bad.slice(0, 3).map(b => h('div', null, `${b.domain}: ${b.partial ? 'не открывалась у части чекеров' : 'заблокирована'} ${wizAgo(b.after)} после установки` + (b.how ? `. ${b.how[0].toUpperCase()}${b.how.slice(1)}` : ''))),
      h('div', { style: 'margin-top:4px' }, 'Проверка ниже видит только сам адрес, а не VPN на нём. Надёжнее сменить IP или взять другой сервер, чем ставить сюда снова.')));
}
/* открывается ли сервер из России: заблокирован — предлагаем установщик с хостом через Cloudflare CDN */
function wizIpHint(w) {
  const x = wizIpState(w); return x ? [w.ipchk.st === 'done' ? wizPast(w.ipchk) : null, x] : null;
}
function wizIpState(w) {
  const ip = w.src === 'ssh' ? w.ssh.ip.trim() : w.src === 'own' && w.sel.size === 1 ? ((w.own || []).find(s => w.sel.has(s.id)) || {}).ip || '' : '';
  if (!/^\d{1,3}(\.\d{1,3}){3}$/.test(ip)) return null;
  const C = w.ipchk && w.ipchk.ip === ip ? w.ipchk : (w.ipchk = { ip, st: 'wait' });
  if (C.st === 'wait') {
    C.st = 'loading';
    api('ipcheck', 'POST', { pid: w.pid, ip, port: w.src === 'ssh' ? w.ssh.port || 22 : 22 }).then(r => { C.st = 'done'; C.dead = !!r.dead;
      if (r.dead && (C.tries = (C.tries || 0) + 1) < 13) setTimeout(() => { if (UI.wiz === w && w.ipchk === C && C.st === 'done' && C.manual == null) { C.st = 'wait'; render(true); } }, 15000);   /* новый сервер ещё включается */ C.blocked = r.blocked; C.why = r.why; C.past = r.past; C.part = r.part; C.bad = r.bad; C.total = r.total; })
      .catch(e => { C.st = 'done'; C.blocked = null; C.why = e.message; }).then(() => render(true));
  }
  const blocked = C.manual != null ? C.manual : C.blocked, isCdn = wizScript(w).xenc && !wizScript(w).hy2;
  const pickCdn = () => { w.script = 'xenc'; Object.assign(w.extras, { xh: false, xhEnc: false }); w.stealth = false; w.port = ''; render(); };
  if (C.dead && C.manual == null && blocked == null) return h('div', { class: 'sheet wz-note', style: 'margin-bottom:10px' }, h('div', { class: 'grow', style: 'min-width:0;flex:1 1 200px' }, h('b', null, `${ip} пока не отвечает`),
    h('div', { class: 'muted', style: 'font-size:13px' }, C.tries < 13 ? 'Даже из-за рубежа. Новый сервер включается несколько минут — проверяю сам каждые 15 секунд. Ставить ноду можно, когда он ответит.'
      : 'Даже из-за рубежа, уже больше трёх минут. Посмотрите у хостера, включён ли сервер и не закрыт ли SSH-порт.')),
    C.tries < 13 ? null : btn('Проверить снова', () => { C.tries = 0; C.st = 'wait'; render(); }, 's', 'refresh'));
  if (C.st === 'loading') return h('div', { class: 'muted', style: 'font-size:13px;margin-bottom:8px' }, `Проверяю из России, открывается ли ${ip}…`);
  if (blocked === true) return h('div', { class: 'notice', style: 'margin:0 0 10px;flex-wrap:wrap' }, h('span', { class: 'i' }, ic('alert')),
    h('div', { class: 'grow', style: 'min-width:0;flex:1 1 200px' }, h('b', null, `${ip} заблокирован в России` + (C.manual != null ? ' (по вашим словам)' : '')),
      isCdn ? 'Выбран установщик с хостом через Cloudflare CDN — клиенты подключатся через ☁️, прямой хост бот скроет.'
        : 'Напрямую к нему не подключиться. Подойдёт «Только XHTTP + VLESS Encryption»: у неё есть хост через Cloudflare CDN, ему блок IP не мешает.'),
    isCdn ? null : btn('Выбрать его', pickCdn, 's primary'));
  if (blocked === false && C.part && C.manual == null) return h('div', { class: 'notice', style: 'margin:0 0 10px' }, h('span', { class: 'i' }, ic('alert')),
    h('div', { style: 'min-width:0' }, h('b', null, `${ip} открывается не у всех`), `Из России не открылся у ${C.bad} из ${C.total} чекеров. У части клиентов нода работать не будет.`));
  if (blocked === false) return h('div', { class: 'muted', style: 'font-size:13px;margin-bottom:8px' }, `✓ ${ip} открывается из России` + (C.manual != null ? ' (по вашим словам)' : ''));
  return h('div', { class: 'sheet', style: 'padding:12px;margin-bottom:10px;display:grid;gap:8px' },
    h('div', null, h('b', null, `Открывается ли ${ip} из России?`), h('div', { class: 'muted', style: 'font-size:13px' },
      'Бот не смог проверить сам' + (C.why ? ` (${C.why})` : '') + '. Если заблокирован — лучше установщик с хостом через Cloudflare CDN.')),
    h('div', { class: 'chips', style: 'margin:0' }, btn('Открывается', () => { C.manual = false; render(); }, 's'),
      btn('Заблокирован', () => { C.manual = true; render(); }, 's'), btn('Проверить снова', () => { C.st = 'wait'; render(); }, 's ghost', 'refresh')));
}
function wizScriptField(w) {
  if (!D.scrList) { D.scrList = { loading: true }; api('scripts').then(r => { D.scrList = r.scripts || []; }).catch(() => { D.scrList = []; }).then(() => render(true)); }
  const p = G(w.pid) || {}, list = (Array.isArray(D.scrList) ? D.scrList : []).filter(x => x.status === 'approved' && x.has_recipe
    && (x.id === p.script_id || !x.profile_mode || x.profile_mode === 'file'));
  const v = w.script === undefined ? (p.script_id ? String(p.script_id) : 'builtin') : w.script ? String(w.script) : 'builtin';  // 'xenc', 'hy2' — строкой
  const mark = id => (p.script_id || null) === id ? ' — как в группе' : '';
  const cur = wizScript(w);
  return fld('Установщик', h('select', { class: 'sel', value: v, style: 'max-width:360px', onchange: e => {
      const x = e.target.value; if (wizScript(w).hy2) w.extras.hy = w.extras.hyHop = false; w.script = x === 'builtin' ? null : x === 'xenc' || x === 'hy2' ? x : +x;
      if (wizScript(w).id) Object.assign(w.extras, { xh: false, xhEnc: false, hy: false, hyHop: false });
      if (wizScript(w).xenc) { Object.assign(w.extras, wizScript(w).hy2 ? { hy: false, hyHop: false } : { xh: false, xhEnc: false }); w.stealth = false; w.port = ''; }   // то, что уже внутри
      render(); } },
    h('option', { value: 'builtin' }, 'Встроенный (Nuvrion): REALITY, по желанию XHTTP и Hysteria2' + mark(null)),
    h('option', { value: 'xenc' }, 'Только XHTTP + VLESS Encryption (без Nuvrion)'),
    h('option', { value: 'hy2' }, 'Только Hysteria2 + Salamander (без Nuvrion)'),
    list.map(x => h('option', { value: String(x.id) }, x.title + mark(x.id)))),
    cur.hy2 ? 'На сервере — только Docker, сертификат Let\'s Encrypt и нода. Один хост: Hysteria2 на UDP 443 с обфускацией Salamander — для DPI это случайные байты, а не QUIC. '
      + 'Быстрый, но на сетях, где режут UDP, не подключится — держите рядом ноду на TCP.'
      : cur.xenc ? 'На сервере — только Docker и нода. ' + (ownSite(w) ? 'Напрямую: XHTTP через REALITY под свой сайт на домене ноды. ' : 'Напрямую: XHTTP через REALITY под сайт соседа по подсети (без ключа видно его настоящий сайт). ')
      + 'Через Cloudflare CDN: второй хост, IP ноды скрыт. Оба — с VLESS Encryption: нужны свежие приложения (Happ, v2rayN, v2rayNG на Xray от 25.9).'
      : cur.id ? (ownSite(w) ? '⚠️ Какой сайт покажет нода, решает сам скрипт — проверьте, что он не подставляет чужой. ' : '') + 'Свой скрипт: запасной XHTTP, шифрование XHTTP и Hysteria2 недоступны — их ставит только встроенный установщик.'
      : 'Встроенный: VLESS REALITY, страница-приманка, по желанию — запасной XHTTP с шифрованием и Hysteria2 (в «Дополнениях»).');
}
function wizLoad() {
  const w = UI.wiz, pid = w.pid;
  if (w.like && w.like.pid !== pid) w.like = null;      // выбрали другую группу — образец уже не подходит
  Object.assign(w, { script: undefined, cat: null, catErr: '', zones: null, zone: '', own: null, ownErr: '', ru: null, ruDone: null, locs: [], offer: {}, spec: {}, cq: {}, count: {}, sel: new Set(), domains: {} });
  api('catalog?pid=' + pid).then(r => { if (w.pid === pid) { w.cat = r; w.period = (r.periods[0] || {}).code || '1m'; wizLikeApply(w); } }).catch(e => { w.catErr = e.message; }).then(() => render(true));
  api(`profiles/${pid}/zones`).then(r => { if (w.pid === pid) { w.zones = r; w.zone = r.default || ''; } }).catch(e => { w.zones = { zones: [], error: e.message }; }).then(() => render(true));
  // сквады панели: обязательны — без них пользователи не увидят новые ноды; по умолчанию — сквады группы
  w.meta = null; w.squads = new Set();
  apiHot(`profiles/${pid}/panel`, (r, again) => { if (w.pid === pid) { w.meta = r; if (!again) w.squads = new Set(w.like && w.like.squads_default.length ? w.like.squads_default : r.default_squads || []); render(true); } }).catch(e => { if (w.pid === pid) w.meta = { error: e.message, squads: [] }; }).then(() => render(true));
}
/* мастер «как у этой ноды»: докупка рядом с перегруженной — всё как у неё, но видно и можно поменять до покупки */
function openLike(P, tok) {
  openDeploy(P.pid);
  const w = UI.wiz; if (!w) return;
  w.like = { ...P, tok }; if (w.cat) wizLikeApply(w); render();
}
function wizLikeApply(w) {
  const P = w.like, X = P && P.like; if (!P || w.src !== 'buy') return;
  if (w.cat.locations.some(l => l.code === P.loc && l.offers.length)) {
    w.locs = [P.loc]; w.count = { [P.loc]: 1 }; w.ru = { mode: 'node', exit: '' };      // «ещё одна такая же» — нода, а не вход
    if (P.custom && w.cat.configurator) { w.offer = { [P.loc]: 'custom' }; w.spec = { [P.loc]: { ...P.custom } }; } else if (P.same != null) w.offer = { [P.loc]: P.same };
  }
  if (!X.known) return;       // ставили не ботом — как она настроена, не знаем
  w.script = X.script === 'group' ? undefined : X.script;
  Object.assign(w.extras, { psi: X.psi, warp: X.warp, xh: X.xh, xhMode: X.xhMode, xhEnc: X.xhEnc, hy: X.hy, hyHop: X.hyHop }); w.stealth = X.stealth; w.port = X.port;
  if (X.mode) { const H = wizHostsState(w); H.mode = X.mode; if (X.mode === 'normal') H.tags = X.tags.join(', '); if (X.mode === 'balancer') { H.extra = X.extra.join(', '); H.ctags = { ...H.ctags, [P.loc]: X.ctag }; } }
}
const HOT_WORD = { mem: 'память', cpu: 'процессор', disk: 'диск' };
function wizLikeNote(w) {
  const P = w.like, X = P.like, hot = (P.hot || []).map(k => HOT_WORD[k]).filter(Boolean).join(' и ');
  return h('div', { class: 'notice info', style: 'margin:0 0 14px' }, h('span', { class: 'i' }, ic('info')), h('div', null, h('b', null, `Ещё одна нода рядом с ${P.name}`),
    w.step ? null : X.known ? `Заполнено как у неё — любой пункт можно поменять. Установщик: ${X.script_title}. Хосты: ${X.hosts}.` + (X.extras ? ` Дополнения: ${X.extras}.` : '')
      : 'Её ставили не через бота, поэтому установщик и хосты выберите сами.',
    hot ? h('div', { style: w.step ? '' : 'margin-top:6px' }, `Перегружена: ${hot}` + (P.was ? ` (тариф ${P.was})` : '') + '. Возьмите тариф, где этого больше.') : null));
}
function wizLoadOwn() {
  const w = UI.wiz;
  if (w.own || w.ownLoading) return;
  w.ownLoading = true;
  api(`profiles/${w.pid}/servers` + (w.rebuild ? '?rebuild=' + encodeURIComponent(w.rebuild.uuid) : '')).then(r => { w.own = r.servers || []; if (w.rebuild) w.sel = new Set([w.rebuild.sid]); }).catch(e => { w.ownErr = e.message; w.own = []; }).then(() => { w.ownLoading = false; render(true); });
}
function wizBack() {  // кнопка «Назад» Telegram в мастере: шаг назад, с первого шага — закрыть
  const w = UI.wiz;
  if (w && !w.ids && w.edit) { if (!wizEditBad(w, wizItems(w))) { const names = w.edit === 'names'; w.edit = null; w.err = ''; if (names && w.step) w.step = Math.min(w.step, w.src === 'buy' ? 2 : 1); } render(); }   // имена надо проверить: возвращаем на их шаг
  else if (w && !w.ids && w.step > 0) { w.step--; w.err = ''; render(); } else closeWizard();
}
function closeWizard() {
  const w = UI.wiz, leave = () => { UI.wiz = null; closeOverlay(); };
  if (w && !w.ids && (w.locs.length || w.sel.size || w.step > 0)) confirmAct({ title: 'Закрыть мастер?', text: w.ruDone ? 'Вход в России уже куплен и ставится. Остальной выбор не сохранится.' : 'Выбор не сохранится. Ничего не куплено.', ok: 'Закрыть', cls: 'danger solid', fn: async () => leave() });
  else leave();
}
const L = code => ((UI.wiz.cat && UI.wiz.cat.locations) || []).find(l => l.code === code) || { code, name: code, flag: '', offers: [] };
const sshCC = w => (w.ssh.cc === 'other' ? w.ssh.other : w.ssh.cc).trim().toLowerCase();
const sshOwnOk = w => typeof w.ssh.own === 'boolean' || !!(w.ownq && w.ownq.must);
const sshReady = w => sshOwnOk(w) && /^\d{1,3}(\.\d{1,3}){3}$/.test(w.ssh.ip.trim()) && /^[a-z]{2}$/.test(sshCC(w)) && (!!w.ssh.lux || w.ssh.auth === 'saved' || !!(w.ssh.auth === 'key' ? w.ssh.key_text.trim() : w.ssh.password));
/* Россия в мастере: купленный сервер — вход для зарубежной ноды (каскад) или обычная нода. Вход ставит тот же механизм, что на странице ноды */
const isRuLoc = l => l.flag === '🇷🇺' || /^ru/i.test(l.code);
const wizRu = w => w.src === 'buy' && !w.rebuild && w.cat ? w.locs.find(c => isRuLoc(L(c))) || null : null;      // код локации или null
const wizEntry = w => { const c = wizRu(w); return c && w.ru && w.ru.mode === 'entry' ? c : null; };      // Россия покупается под вход
const ruExits = w => allNodes().filter(n => n.pid === w.pid && n.connected && !n.disabled && !n.bridge_exit && !n.busy_job && !/^ru$/i.test(n.country || '')).sort((a, b) => String(a.name).localeCompare(String(b.name), 'ru', { numeric: true }));
const ruExit = w => ruExits(w).find(n => w.ru && n.id === w.ru.exit) || null;
function wizRuBlock(w) {
  if (!wizRu(w)) return null;
  const R = w.ru || (w.ru = { mode: '', exit: '' }), ns = ruExits(w), can = ns.length > 0;
  if (!can && R.mode === 'entry') R.mode = '';
  if (R.mode === 'entry' && !ruExit(w)) R.exit = ns.length === 1 ? ns[0].id : '';
  const x = ruExit(w), has = x ? (x.bridge_entries || []).length : 0;
  return h('div', { class: 'block', style: 'margin-top:28px' }, h('h4', null, 'Чем будет сервер в России'), h('div', { class: 'choice' },
      can ? opt(R.mode === 'entry', 'Вход для зарубежной ноды', 'Рекомендуем. Клиенты подключаются к серверу в России, а в интернет выходят с вашей зарубежной ноды. Российские сайты открываются напрямую', () => { R.mode = 'entry'; w.count[wizRu(w)] = 1; render(); }) : null,
      opt(R.mode === 'node', 'Обычная нода', 'Клиенты выходят в интернет с российским IP. Сайты, закрытые в России, через неё не откроются', () => { R.mode = 'node'; render(); })),
    can ? null : h('p', { class: 'muted', style: 'margin:10px 0 0' }, 'Из сервера в России можно сделать вход для зарубежной ноды. Для этого в группе нужна хотя бы одна такая нода на связи.'),
    R.mode === 'entry' ? h('div', { class: 'form', style: 'margin-top:14px' }, fld('Куда вести клиентов', h('select', { class: 'sel', style: 'width:100%', 'aria-label': 'Зарубежная нода', onchange: e => { R.exit = e.target.value; render(); } },
      h('option', { value: '', selected: !x || null }, 'Выберите ноду'),
      ns.map(n => h('option', { value: n.id, selected: n.id === R.exit || null }, `${flag(n.country)} ${n.name}` + (n.online != null ? ` · ${n.online} онлайн` : '') + ((n.bridge_entries || []).length ? ' · вход уже есть' : '')))),
      has ? 'У этой ноды уже есть вход через Россию. Новый станет ещё одним.' : 'Сама нода продолжит работать и напрямую.')) : null);
}
function wizItems(w) {  // [{loc, n}] — сколько нод в какой локации
  if (w.src === 'ssh') return sshCC(w) ? [{ loc: sshCC(w), n: 1 }] : [];
  if (w.src === 'own') { const by = {}; (w.own || []).filter(s => w.sel.has(s.id)).forEach(s => { by[s.location] = (by[s.location] || 0) + 1; }); return Object.entries(by).map(([loc, n]) => ({ loc, n })); }
  const ru = wizEntry(w); return w.locs.filter(loc => loc !== ru).map(loc => ({ loc, n: w.count[loc] || 1 }));
}
// тариф страны: готовый или своя конфигурация (цена — из Bobr Cloud, когда посчитана)
const wizOffer = (w, loc) => w.offer[loc] === 'custom' ? ((w.cq || {})[loc] || {}).o || null : L(loc).offers.find(x => x.idx === w.offer[loc]);
function wizQuote(w, loc) {  // пересчитать цену своей конфигурации, если она поменялась
  const sp = w.spec[loc], k = [w.pid, loc, sp.cpu, sp.ram, sp.disk].join('/'), cq = w.cq || (w.cq = {});
  if (cq[loc] && cq[loc].k === k) return;
  cq[loc] = { k, loading: true };
  clearTimeout((w.cqt || (w.cqt = {}))[loc]);
  w.cqt[loc] = setTimeout(() => api(`quote?pid=${w.pid}&location=${loc}&cpu=${sp.cpu}&ram=${sp.ram}&disk=${sp.disk}`)
    .then(o => { if (cq[loc].k === k) cq[loc] = { k, o }; }).catch(e => { if (cq[loc].k === k) cq[loc] = { k, err: e.message }; }).then(() => render(true)), 400);
}
function wizCost(w) {
  if (w.src !== 'buy' || !w.cat) return 0;
  const per = w.cat.periods.find(p => p.code === w.period) || { months: 1, pct: 0 };
  const ru = wizEntry(w);      // вход всегда покупается на месяц
  return w.locs.reduce((s, loc) => { const o = wizOffer(w, loc); return s + (!o ? 0 : loc === ru ? (w.ruDone ? 0 : o.price_kop) : periodPrice(o.price_kop, per.months, per.pct) * (w.count[loc] || 1)); }, 0);
}
async function wizNames(w) {  // автоимена для каждой локации, кроме уже введённых
  const items = wizItems(w), taken = [];
  for (const { loc, n } of items) {
    const have = (w.domains[loc] || []).filter(Boolean);
    if (have.length === n) { taken.push(...have); continue; }
    // свой или уже купленный сервер: если в Cloudflare у него уже есть имя — берём его, а не заводим новое
    const ips = w.src === 'ssh' ? [w.ssh.ip.trim()] : w.src === 'own' ? (w.own || []).filter(s => w.sel.has(s.id) && s.location === loc).map(s => s.ip || '') : [];
    const r = await api('domains/auto', 'POST', { pid: w.pid, location: loc, count: n, base: w.zone || undefined, exclude: taken, ips });
    w.domains[loc] = r.domains; taken.push(...r.domains);
    w.existing = { ...(w.existing || {}), ...(r.existing || {}) };
  }
  for (const k of Object.keys(w.domains)) if (!items.some(i => i.loc === k)) delete w.domains[k];
}
function wizard() {
  const w = UI.wiz, own = w.src !== 'buy';  // уже купленный или свой сервер: без тарифа и оплаты
  const items = wizItems(w), ru = wizEntry(w), only = !!ru && !items.length;      // only — покупаем только вход: имён и хостов нет
  const STEPS = own ? ['Куда', 'Имена', 'Проверка'] : only ? ['Куда', 'Тариф', 'Проверка'] : ['Куда', 'Тариф', 'Имена', 'Проверка'];
  const kind = (own ? ['where', 'names', 'review'] : only ? ['where', 'tariff', 'review'] : ['where', 'tariff', 'names', 'review'])[w.step];
  const total = items.reduce((s, x) => s + x.n, 0), cost = wizCost(w), what = [ru ? total ? 'Вход' : 'Вход в России' : '', total ? pl(total, 'нода', 'ноды', 'нод') : ''].filter(Boolean).join(' и ');
  const bal = w.cat && w.cat.balance_kop;
  const ok = {
    where: w.src === 'ssh' ? sshReady(w) : own ? w.sel.size > 0 : w.locs.length > 0 && (!wizRu(w) || (!!w.ru && (w.ru.mode === 'node' || (w.ru.mode === 'entry' && !!ruExit(w))))),
    tariff: w.locs.every(l => w.offer[l] != null && (w.offer[l] !== 'custom' || !!wizOffer(w, l))),
    names: wizNamesFull(w, items) && w.squads && w.squads.size > 0 && !wizHostsBad(w, items),
    review: own || bal == null || bal >= cost,
  }[kind];
  const why = { where: luxCur(w) ? w.ssh.lux ? 'Выберите страну' : 'Купите или выберите сервер' : w.src === 'ssh' ? !sshOwnOk(w) && /^\d{1,3}(\.\d{1,3}){3}$/.test(w.ssh.ip.trim()) ? 'Ответьте, можно ли чужой сайт' : 'Укажите IP, страну и пароль или ключ' : own ? 'Выберите серверы' : !w.locs.length ? 'Выберите хотя бы одну страну' : ru ? 'Выберите зарубежную ноду' : 'Выберите, чем будет сервер в России', tariff: 'Выберите тариф для каждой страны', names: wizHostsBad(w, items) || (w.squads && w.squads.size ? 'Нужно имя для каждой ноды' : 'Выберите хотя бы один сквад'), review: 'Не хватает денег на балансе' }[kind];
  const next = async e => {
    w.err = '';
    if (kind === 'tariff' || (kind === 'where' && own)) {  // дальше — имена: подбираем автоматически
      await busyBtn(e, async () => { try { await wizNames(w); w.step++; } catch (x) { w.err = x.message; } });
    } else if (kind === 'names') {
      await busyBtn(e, async () => {
        try {
          await wizNamesCheck(w, items);
          w.step++;
        } catch (x) { w.err = x.message; }
      });
    } else w.step++;
    render();
  };
  const body = w.ids ? wizProgress(w) : w.src !== 'ssh' && !w.cat && !w.catErr ? h('div', { class: 'sk', style: 'height:240px' })
    : w.src !== 'ssh' && w.catErr ? empty('alert', 'Bobr Cloud не ответил', w.catErr, h('div', { class: 'chips' }, btn('Повторить', () => { wizLoad(); render(); }, 'primary', 'retry'),
      btn('Поставить на свой сервер', () => { w.src = 'ssh'; render(); }, '', 'server')))
    : w.edit ? h('div', { class: 'wz-edit wz-' + w.edit }, h('h3', null, WEDIT[w.edit][0]), h('p', null, WEDIT[w.edit][1]), WEDIT[w.edit][2](w, items))
    : { where: wizWhere, tariff: wizTariff, names: wizNamesStep, review: wizReview }[kind](w, items, cost);
  const ebad = w.edit ? wizEditBad(w, items) : '';
  const back = e => busyBtn(e, async () => {
    w.err = '';
    try { if (w.edit === 'names') await wizNamesCheck(w, items); w.edit = null; } catch (x) { w.err = x.message; }
    render();
  });
  return h('div', { class: 'wizard', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Добавить ноды' },
    h('div', { class: 'wiz-top' },
      h('h2', null, w.ids ? 'Установка' : w.rebuild ? `${w.rebuild.from} заново` : 'Добавить ноды'),
      w.ids ? null : h('div', { class: 'steps', 'aria-label': `Шаг ${w.step + 1} из ${STEPS.length}` }, STEPS.map((s, i) => [i ? h('span', { class: 'sep' }) : null,
        h('span', { class: 'stp' + (i === w.step ? ' on' : i < w.step ? ' done' : '') }, h('i', null, i < w.step ? '✓' : i + 1), h('span', null, s))])),
      h('span', { style: 'flex:1' }),
      h('button', { type: 'button', class: 'icon-btn x-close', onclick: closeWizard, 'aria-label': 'Закрыть' }, ic('x'))),
    h('div', { class: 'wiz-body', 'data-keep': 'wiz' + w.step + (w.edit || '') }, h('div', { class: 'wiz-in' },
      w.rebuild && !w.ids && !w.edit ? h('div', { class: 'notice', style: 'margin:0 0 14px' }, h('span', { class: 'i' }, ic('refresh')),
        h('div', null, h('b', null, `Нода ${w.rebuild.from} — заново на своём сервере`),
          (w.rebuild.own ? (w.rebuild.lux ? (w.rebuild.luxName || 'LuxHost') + ' сотрёт всё на сервере и поставит чистую систему, потом бот поставит ноду' : w.rebuild.fresh ? 'Систему вы переустановили у хостера — бот поставит ноду на чистый сервер' : 'Бот уберёт прежнюю ноду с сервера по SSH (не выйдет — подскажет переустановить систему у хостера)')
            : w.rebuild.reinstall ? 'Bobr Cloud переустановит систему' : 'Бот уберёт прежнюю ноду с сервера (не выйдет — переустановит систему)')
          + ', прежняя нода уйдёт из панели, новая встанет с доменом.')) : null,
      w.like && !w.ids && !w.edit && w.step < 2 && (!w.step || (w.like.hot || []).length) ? wizLikeNote(w) : null,
      body,
      w.err ? h('div', { class: 'notice', role: 'alert', style: 'margin-top:16px' }, h('span', { class: 'i' }, ic('alert')), h('div', { class: 'grow' }, h('b', null, 'Не получилось'), w.err)) : null)),
    w.ids || (!w.cat && w.src !== 'ssh') ? null : w.edit ? h('div', { class: 'wiz-foot' }, h('div', { class: 'sum' }, ebad ? h('span', { class: 'faint' }, ebad) : null), h('span', { class: 'sp' }),
      btn('Готово', back, 'primary', 'check', { disabled: !!ebad })) : h('div', { class: 'wiz-foot' },
      h('div', { class: 'sum' }, signalOn() ? sgWizSum(cost, what, bal, ok ? '' : why) : cost ? ['Итого ', h('b', null, rubK(cost)), ' · ', what] : total ? what : h('span', { class: 'faint' }, why)),
      h('span', { class: 'sp' }),
      w.step ? btn('Назад', () => { w.step--; w.err = ''; render(); }) : null,
      kind !== 'review' ? btn('Далее', next, 'primary', null, { disabled: !ok, title: ok ? null : why })
        : btn(own ? 'Установить' : `Купить и установить · ${rubK(cost)}`, e => busyBtn(e, () => wizSubmit(w, items)), 'primary', null, { disabled: !ok })));
}
function wizWhere(w) {
  const own = w.src === 'own', p = G(w.pid), cat = w.cat || { locations: [], buyer: '' };
  if (own) wizLoadOwn();
  const minPrice = l => Math.min(...l.offers.map(o => o.price_kop));
  return [h('h3', null, 'Куда ставим'), h('p', null, luxCur(w) ? 'Выберите страну и тариф. Бот купит сервер, а когда тот будет готов, поставит на него ноду.' : w.src === 'ssh' ? 'Сервер у любого хостера: бот зайдёт по SSH, поставит ноду, пропишет DNS и добавит в панель.'
      : own ? 'Отметьте серверы — бот поставит на них ноды.' : 'Выберите группу и страны. Тариф для каждой страны — на следующем шаге.'),
    groups().length > 1 ? h('div', { class: 'block' }, h('h4', null, 'Группа'), h('div', { class: 'chips' }, groups().map(g => h('button', { type: 'button', class: 'chip', 'aria-pressed': String(w.pid === g.id),
      onclick: () => { if (w.pid !== g.id) { if (String(w.hst || '').includes('@')) luxSrc(w, ''); w.pid = g.id; wizLoad(); render(); } } }, g.name)))) : null,
    h('div', { class: 'block' }, h('h4', null, 'Серверы'), h('div', { class: 'choice' },
      w.cat ? opt(w.src === 'buy', 'Купить в Bobr Cloud', `Бот купит серверы (${cat.buyer}), поставит ноды, пропишет DNS и добавит в панель`, () => { w.src = 'buy'; render(); }) : null,
      w.rebuild ? null : HOSTERS.filter(hostOn).map(H => opt(luxCur(w) === H, 'Купить в ' + H.n, 'Новый сервер с вашего баланса или уже купленный свободный', () => luxSrc(w, H.h))),
      w.rebuild ? null : luxClient(p).map(H => opt((luxCur(w) || {}).code === H.code, `Купить в ${H.n} за счёт ${H.by}`, 'Владелец группы открыл вам свой счёт. О покупке бот ему напишет', () => luxSrc(w, H.code))),
      w.cat ? opt(own, 'Уже купленные', 'Свободные серверы в Bobr Cloud — без новой покупки', () => { w.src = 'own'; render(); }) : null,
      opt(w.src === 'ssh' && !luxCur(w), 'Свой сервер', 'Купили у другого хостера — укажите IP и доступ по SSH', () => luxSrc(w, '')))),
    w.src === 'ssh' ? wizSsh(w, cat) : null,
    own ? h('div', { class: 'block' }, h('h4', null, 'Свободные серверы'),
      w.own == null ? h('div', { class: 'sk', style: 'height:120px' }) : w.ownErr ? h('div', { class: 'err' }, w.ownErr)
        : !w.own.length ? empty('server', 'Серверов нет', 'В Bobr Cloud у покупателя этой группы нет купленных серверов.')
        : h('div', { class: 'list' }, w.own.map(s => h('label', { class: 'switch', style: s.ready ? '' : 'opacity:.55;cursor:default' },
          h('input', { type: 'checkbox', class: 'cb', disabled: !s.ready, checked: w.sel.has(s.id), onchange: e => { e.target.checked ? w.sel.add(s.id) : w.sel.delete(s.id); render(); } }),
          h('span', { class: 'grow' }, h('b', null, `${s.flag || ''} ${s.name || s.ip}`), h('span', null, `${s.loc_name} · ${s.cpu} vCPU, ${s.ram} ГБ, ${s.disk} ГБ · ${s.ip}` + (s.ready ? (s.rebuild ? ' · прежняя нода уйдёт с сервера и из панели' : '') + (s.gone ? ` · ноды ${s.gone} в панели нет — сервер свободен` : '') + (s.stale ? wizStale(s.stale) : '') : ` · ${s.why}`))))))) : null,
    w.src === 'buy' ? h('div', { class: 'block' }, h('h4', null, 'Страны'), !w.cat.locations.length ? h('div', { class: 'muted' }, 'В Bobr Cloud сейчас нет доступных локаций.')
      : h('div', { class: 'chips' + (signalOn() ? ' sg-locs' : '') }, w.cat.locations.map(l => h('button', { type: 'button', class: 'chip', 'aria-pressed': String(w.locs.includes(l.code)),
        onclick: () => { w.locs = w.locs.includes(l.code) ? w.locs.filter(x => x !== l.code) : [...w.locs, l.code]; render(); } },
        l.flag ? h('span', { class: 'flag' }, l.flag) : null, l.name, l.offers.length ? h('span', { class: 's' }, 'от ' + rubK(minPrice(l))) : null))),
      wizRuBlock(w),
      isAdmin() && w.cat.locations.length ? h('div', { style: 'margin-top:12px' }, aiWhere(wizAsk(w), w.pid, '', o => { if (!w.locs.includes(o.loc)) w.locs = [...w.locs, o.loc]; w.offer[o.loc] = o.idx; toast('Выбрано', `${o.name}, ${o.label}`); render(); })) : null) : null,
    h('div', { class: 'block' }, wizIpHint(w), wizScriptField(w))];
}
const wizAsk = w => { if (!w.ask || w.ask.pid !== w.pid) w.ask = { pid: w.pid, draw: () => render(true) }; return w.ask; };
function wizCountry(w, cat) {
  const x = w.ssh;
  return fld('Страна', h('select', { class: 'sel', style: 'width:100%', 'aria-label': 'Страна', onchange: e => { x.cc = e.target.value; render(); } },
      h('option', { value: '', selected: !x.cc || null }, 'Выберите страну'),
      cat.locations.map(l => h('option', { value: l.code, selected: x.cc === l.code || null }, `${l.flag || ''} ${l.name}`)),
      h('option', { value: 'other', selected: x.cc === 'other' || null }, 'Другая — ввести код')),
      x.cc === 'other' ? h('input', { class: 'inp', 'data-k': 'ssh-other', value: x.other, placeholder: 'Код страны, например DE', maxlength: 2, style: 'margin-top:8px;max-width:160px;text-transform:uppercase', oninput: e => { x.other = e.target.value; render(); } }) : 'Для флага, имени хоста и статистики по странам.');
}
/* свой сервер: IP, страна (как в Bobr Cloud или любой код), хостер и доступ по SSH */
/* можно ли у хостера прятаться за чужой сайт: часть блокирует серверы за чужой SNI. Хостер из списка — не спрашиваем */
const ownSite = w => w.src !== 'ssh' ? null : w.ssh.own === true || !!(w.ownq && w.ownq.must);
function wizOwnSite(w) {
  const x = w.ssh, ip = x.ip.trim(), name = (x.lux ? x.lux.hoster || 'LuxHost' : x.hoster).trim();
  if (!/^\d{1,3}(\.\d{1,3}){3}$/.test(ip)) return null;
  const key = ip + '|' + name.toLowerCase();
  if (!w.ownq || w.ownq.key !== key) {
    const Q = w.ownq = { key, must: '' };
    setTimeout(() => { if (w.ownq !== Q) return;      // ещё печатают
      api(`profiles/${w.pid}/ownsite?ip=${encodeURIComponent(ip)}&hoster=${encodeURIComponent(name)}`).then(r => { if (w.ownq !== Q) return;
        Q.must = r.must; if (!x.ownTouched && r.said) x.own = r.said === '1'; render(true); }).catch(() => {}); }, 500);
  }
  if (w.ownq.must) return h('div', { class: 'notice', style: 'margin:0;background:var(--warn-soft)' }, h('span', { class: 'i', style: 'color:var(--warn)' }, ic('alert')),
    h('div', { class: 'grow' }, h('b', null, `${w.ownq.must}: чужие сайты запрещены`), 'За чужое имя сайта здесь блокируют серверы. Бот спрячет ноду за свой сайт на её домене.'));
  return fld('Можно ли прятать ноду за чужой сайт?', seg([{ v: true, l: 'Нельзя или не знаю' }, { v: false, l: 'Можно' }], x.own, v => { x.own = v; x.ownTouched = true; render(); }, 'Чужой сайт'),
    x.own === true ? 'Бот поставит свой сайт на домене ноды и не будет сканировать соседей. Для хостера это безопасно.'
      : x.own === false ? 'Бот подберёт настоящий сайт по соседству. Так ноду труднее заметить, но если хостер против — сервер могут заблокировать.'
        : 'Часть хостеров блокирует серверы за чужое имя сайта (SNI). Посмотрите правила своего или выберите «не знаю».');
}
function wizSsh(w, cat) {
  const x = w.ssh, set = (k, rerender) => e => { x[k] = e.target.value; if (rerender) render(); };
  const inp = (k, ph, extra) => h('input', { class: 'inp' + (extra && extra.mono ? ' mono' : ''), 'data-k': 'ssh-' + k, value: x[k], placeholder: ph, oninput: set(k, true), ...(extra || {}), mono: null });
  const L = luxBlock(w);
  if (x.lux) return h('div', { class: 'block' }, L, h('div', { class: 'sheet form', style: 'padding:16px' }, wizCountry(w, cat), wizOwnSite(w)));
  if (luxCur(w)) return h('div', { class: 'block' }, L);
  return h('div', { class: 'block' }, L, h('h4', null, 'Сервер'), h('div', { class: 'sheet form', style: 'padding:16px' },
    fld('IP сервера', inp('ip', '203.0.113.10', { mono: true, inputmode: 'decimal' }), 'Публичный IPv4. Систему лучше свежую: Ubuntu или Debian.'),
    wizCountry(w, cat),
    fld('Хостер', inp('hoster', 'например, Aeza'), 'Необязательно: подпись для статистики блокировок по хостерам.'),
    wizOwnSite(w),
    h('div', { style: 'display:grid;grid-template-columns:1fr 110px;gap:12px' }, fld('Пользователь', inp('user', 'root')), fld('SSH-порт', inp('port', '22', { mono: true, inputmode: 'numeric' }))),
    fld('Вход', seg([...(w.rebuild && w.rebuild.hasSsh ? [{ v: 'saved', l: 'Как раньше' }] : []), { v: 'password', l: 'Пароль' }, { v: 'key', l: 'Ключ' }], x.auth, v => { x.auth = v; render(); }, 'Вход'),
      x.auth === 'saved' ? 'Бот зайдёт с доступом, который у него уже есть для этой ноды. Не подойдёт — спросит новый.' : null),
    x.auth === 'saved' ? null : x.auth === 'key' ? fld('Закрытый ключ', h('textarea', { class: 'inp mono', rows: 4, 'data-k': 'ssh-key', placeholder: '-----BEGIN OPENSSH PRIVATE KEY-----', oninput: set('key_text', true) }, x.key_text))
      : fld('Пароль', h('input', { class: 'inp', type: 'password', 'data-k': 'ssh-pw', autocomplete: 'off', value: x.password, oninput: set('password', true) }),
        x.user && x.user !== 'root' ? 'Пользователь не root — бот будет работать через sudo.' : null)));
}
function opt(on, t, s, onclick, extra) {
  return h('button', { type: 'button', class: 'opt', 'aria-pressed': String(on), onclick }, h('span', { class: 'ck' }, ic('check')), h('b', null, t), h('span', { class: 's' }, s), extra || null);
}
function wizCustomOpt(w, code, conf) {
  const q = (w.cq || {})[code], on = w.offer[code] === 'custom';
  return opt(on, 'Своя конфигурация', 'vCPU, память и диск — сколько нужно', () => {
    w.offer[code] = 'custom'; w.spec[code] = w.spec[code] || { cpu: conf.cpu.min, ram: conf.ram.min, disk: conf.disk.min }; render(); },
  on && q && q.o ? h('span', { class: 'price' }, rubK(q.o.price_kop), h('span', { class: 'faint', style: 'font:400 13px var(--font)' }, ' / мес')) : null);
}
function wizCustomForm(w, code, conf) {
  const sp = w.spec[code];
  wizQuote(w, code);
  const q = w.cq[code];
  return h('div', { class: 'form', style: 'margin-top:12px' },
    [['cpu', 'vCPU'], ['ram', 'Память, ГБ'], ['disk', 'Диск, ГБ']].map(([k, t]) => fld(t,
      h('input', { class: 'inp mono', type: 'number', inputmode: 'numeric', min: conf[k].min, max: conf[k].max, step: conf[k].step || 1, value: String(sp[k]), style: 'max-width:140px',
        onchange: e => { const v = Math.round(+e.target.value); sp[k] = Math.min(conf[k].max, Math.max(conf[k].min, isFinite(v) ? v : conf[k].min)); render(); } }),
      `от ${conf[k].min} до ${conf[k].max}` + ((conf[k].step || 1) > 1 ? `, шаг ${conf[k].step}` : ''))),
    h('div', { class: 'muted', style: 'font-size:13px' }, q.loading ? 'Считаю цену в Bobr Cloud…' : q.err ? 'Цена: ' + q.err
      : q.o ? `${rubK(q.o.price_kop)} в месяц за сервер` + (q.o.speed ? ' · ' + q.o.speed : '') : ''));
}
function wizTariff(w) {
  const per = w.cat.periods, conf = w.cat.configurator;
  w.spec = w.spec || {};
  return [h('h3', null, 'Тариф и количество'), h('p', null, 'Тариф выбирается явно для каждой страны. ОС — ' + w.cat.os_label + '.'),
    w.locs.map(code => { const l = L(code);
      return h('div', { class: 'loc-card' },
        h('div', { class: 'h' }, l.flag ? h('span', { class: 'flag' }, l.flag) : null, l.name,
          code === wizEntry(w) ? h('span', { class: 'muted', style: 'margin-left:auto;font-weight:500' }, 'вход') : h('span', { style: 'margin-left:auto;display:flex;align-items:center;gap:10px;font-weight:500' }, h('span', { class: 'muted hide-m' }, 'Количество'),
            h('span', { class: 'stepper' }, h('button', { type: 'button', 'aria-label': 'Меньше', onclick: () => { w.count[code] = Math.max(1, (w.count[code] || 1) - 1); w.domains = {}; render(); } }, '−'),
              h('span', { class: 'num', 'aria-live': 'polite' }, w.count[code] || 1),
              h('button', { type: 'button', 'aria-label': 'Больше', onclick: () => { w.count[code] = Math.min(20, (w.count[code] || 1) + 1); w.domains = {}; render(); } }, '+')))),
        code === wizEntry(w) ? h('p', { class: 'muted', style: 'margin:0 0 10px' }, 'Входу хватит самого маленького тарифа: он только пересылает трафик. Оплата помесячно.') : null,
        h('div', { class: 'choice' }, l.offers.map(o => opt(w.offer[code] === o.idx, `${o.cpu} vCPU · ${o.ram} ГБ`, `диск ${o.disk} ГБ` + (o.speed ? ` · ${o.speed}` : ''),
          () => { w.offer[code] = o.idx; render(); }, h('span', { class: 'price' }, rubK(o.price_kop), h('span', { class: 'faint', style: 'font:400 13px var(--font)' }, ' / мес'))))
          .concat(conf ? [wizCustomOpt(w, code, conf)] : [])),
        conf && w.offer[code] === 'custom' ? wizCustomForm(w, code, conf) : null,
        locAdvice(code) ? h('div', { style: 'margin-top:12px' }, adviceNote(locAdvice(code))) : null);
    }),
    per.length > 1 && wizItems(w).length ? h('div', { class: 'block', style: 'margin-top:20px' }, h('h4', null, wizEntry(w) ? 'Срок аренды нод' : 'Срок аренды'),
      seg(per.map(p => ({ v: p.code, l: `${p.months} мес${p.pct ? ' · −' + p.pct + '%' : ''}` })), w.period, v => { w.period = v; render(); }, 'Срок')) : null];
}
/* части шага «Имена» — из них же собираются страницы правки с последнего экрана */
function wizNameFields(w, items) {
  const z = w.zones || { zones: [] };
  const regen = async e => busyBtn(e, async () => { w.domains = {}; w.existing = {}; w.err = ''; try { await wizNames(w); } catch (x) { w.err = x.message; } render(); });
  return [
    z.zones.length > 1 ? h('div', { class: 'block' }, fld('Домен', h('select', { class: 'sel', value: w.zone, style: 'max-width:320px', onchange: e => { w.zone = e.target.value; w.domains = {}; regen({ currentTarget: e.target }); } },
      z.zones.map(x => h('option', { value: x }, x))), z.error || null)) : z.error ? h('div', { class: 'hint', style: 'margin-bottom:12px' }, z.error) : null,
    h('div', { class: 'sheet', style: 'padding:6px 0;margin-bottom:12px' }, items.flatMap(({ loc, n }) => Array.from({ length: n }, (_, i) =>
      h('div', { class: 'name-row' }, L(loc).flag ? h('span', { class: 'flag' }, L(loc).flag) : null,
        h('input', { class: 'name-in', style: 'flex:1;min-width:0;max-width:340px', 'data-k': `dn-${loc}-${i}`, spellcheck: 'false', 'aria-label': `Адрес ноды ${i + 1}, ${L(loc).name}`,
          value: (w.domains[loc] || [])[i] || '', oninput: e => { (w.domains[loc] = w.domains[loc] || [])[i] = e.target.value.trim().toLowerCase(); render(); } }),
        (w.existing || {})[(w.domains[loc] || [])[i]] ? h('span', { class: 'faint', style: 'font-size:12px;flex:none' }, 'уже ведёт на этот сервер') : null)))),
    Object.keys(w.existing || {}).length ? h('p', { class: 'muted', style: 'margin:-4px 0 12px;font-size:13px' },
      'У сервера уже есть имя в Cloudflare — бот поставит ноду на него, нового поддомена не будет.') : null,
    h('div', { class: 'chips', style: 'margin-bottom:22px' }, btn('Подобрать заново', regen, 's', 'refresh'))];
}
function wizSquads(w) {
  return h('div', { class: 'block', 'data-part': 'squads' }, h('h4', null, 'Сквады'), !w.meta ? sk(60) : w.meta.error ? h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('alert')), h('div', { class: 'grow' }, h('b', null, 'Панель не ответила'), w.meta.error), btn('Повторить', () => { wizLoad(); render(); }, 's'))
      : !w.meta.squads.length ? h('div', { class: 'err' }, 'В панели нет сквадов — создайте сквад в Remnawave, иначе пользователи не увидят новые ноды.')
      : [h('div', { class: 'chips' }, w.meta.squads.map(s => h('button', { type: 'button', class: 'chip', 'aria-pressed': String(w.squads.has(s.uuid)), onclick: () => { w.squads.has(s.uuid) ? w.squads.delete(s.uuid) : w.squads.add(s.uuid); render(); } }, s.name))),
        h('div', { class: 'hint', style: 'margin-top:8px' }, w.squads.size ? 'Пользователи этих сквадов увидят новые ноды.' : 'Выберите хотя бы один сквад — без него ноды не будут готовы.')]);
}
function wizExtras(w) {
  const S = wizScript(w);
  const xh = !S.id && !(S.xenc && !S.hy2), hy = !S.id && !S.hy2;   // XHTTP и Hysteria2 не предлагаем там, где они и есть сама нода
  return h('div', { class: 'block' }, h('h4', null, 'Дополнения'),
    h('div', { class: 'list' },
        switchRow('Psiphon', 'Запасной выход, когда сайты блокируют IP хостера', w.extras.psi, v => { w.extras.psi = v; render(); }),
        switchRow('WARP', 'Выход через Cloudflare для сервисов, которые не любят IP дата-центров', w.extras.warp, v => { w.extras.warp = v; render(); }),
        !xh ? null : switchRow('Запасной XHTTP', 'Второй вход: напрямую на порт 2083 и/или через Cloudflare CDN, если основной режут', w.extras.xh, v => { w.extras.xh = v; render(); }),
        xh && w.extras.xh ? h('div', { style: 'padding:4px 0 8px' }, fld('Как подключаться к запасному XHTTP',
          seg(XH_MODES, w.extras.xhMode, v => { w.extras.xhMode = v; render(); }, 'Режим XHTTP'), xhNote(w.extras.xhMode))) : null,
        xh && w.extras.xh ? switchRow('Шифрование XHTTP', 'Эксперимент. Запасной XHTTP — с VLESS Encryption и Vision: внутри соединения не видно ни TLS сайта, ни размеров пакетов. Нужны свежие приложения на Xray от 25.9 (Happ, v2rayN, v2rayNG) — старые к этому хосту не подключатся', w.extras.xhEnc, v => { w.extras.xhEnc = v; render(); }) : null,
        !hy ? null : switchRow('Hysteria2', 'Второй протокол на UDP 443 с обфускацией Salamander. Делит IP с VLESS: если его распознают и забанят IP, отвалятся оба', w.extras.hy, v => { w.extras.hy = v; render(); }),
        hy && w.extras.hy ? hyHopRow(w.extras.hyHop, v => { w.extras.hyHop = v; render(); }) : null,
        S.hy2 ? hyHopRow(w.extras.hyHop, v => { w.extras.hyHop = w.extras.hy = v; render(); }) : null),
    w.extras.psi || w.extras.warp ? h('div', { style: 'margin-top:12px' }, extrasFields({ psi: w.extras.psi, warp: w.extras.warp })) : null,
    S.xenc ? h('div', { class: 'hint', style: 'margin-top:8px' }, 'Бот сначала поставит и проверит ноду, потом добавит их. Если что-то не встанет, нода останется рабочей.') : null);
}
function wizPort(w) {
  if (wizScript(w).xenc) return null;
  return [h('div', { class: 'list', style: 'margin:12px 0' }, switchRow('Уникальные настройки', 'У каждой ноды свой порт, TLS-отпечаток, маска и параметры XHTTP — без общего шаблона', w.stealth, v => { w.stealth = v; render(); })),
    w.stealth ? null : fld('Порт для клиентов', h('input', { class: 'inp mono', 'data-k': 'wport', style: 'max-width:160px', inputmode: 'numeric', placeholder: '443', value: w.port, oninput: e => { w.port = e.target.value.trim(); } }),
        'Пусто — 443, как у обычного HTTPS.')];
}
function wizNamesStep(w, items) {
  return [h('h3', null, 'Имена'), h('p', null, 'Каждая нода получит свой адрес. Бот подобрал свободные по шаблону группы — можно поправить.'),
    wizNameFields(w, items), wizSquads(w), wizHosts(w, items), wizExtras(w),
    wizScript(w).xenc ? null : h('details', { class: 'more-opts', open: UI.advOpen || null, ontoggle: e => { UI.advOpen = e.target.open; } },
      h('summary', null, 'Порт и маскировка', h('span', { class: 'faint', style: 'font-weight:400' }, ' — у большинства не меняются')), wizPort(w))];
}
/* правка одного пункта с последнего экрана: открывается только он, «Готово» возвращает к проверке */
const WEDIT = {
  script: ['Установщик', 'Чем бот поставит ноду и что добавит к ней.', w => [h('div', { class: 'block' }, wizScriptField(w)), wizExtras(w)]],
  names: ['Адреса', 'Домен каждой ноды. Можно вписать свой или подобрать заново.', wizNameFields],
  squads: ['Сквады', 'Кто увидит новую ноду.', w => wizSquads(w)],
  hosts: ['Хосты', 'Как нода появится в подписке клиентов.', wizHosts],
  extras: ['Дополнения', 'Их можно поставить и позже — на странице ноды.', w => wizExtras(w)],
  port: ['Порт', 'Куда подключаются клиенты.', w => wizPort(w)],
};
function wizEditOpen(w, id) { w.edit = id; w.err = ''; render(); const b = document.querySelector('.wiz-body'); if (b) b.scrollTop = 0; }
const wizNamesFull = (w, items) => items.every(({ loc, n }) => (w.domains[loc] || []).filter(Boolean).length === n) && !w.namesBusy;
function wizEditBad(w, items) {   // что мешает вернуться к проверке
  return w.edit === 'names' && !wizNamesFull(w, items) ? 'Нужно имя для каждой ноды' : w.edit === 'squads' && !(w.squads && w.squads.size) ? 'Выберите хотя бы один сквад'
    : w.edit === 'hosts' ? wizHostsBad(w, items) : '';
}
async function wizNamesCheck(w, items) {   // имена свободны и пишутся правильно — спрашиваем у бота
  const all = items.flatMap(({ loc }) => w.domains[loc]);
  const r = await api('domains/check', 'POST', { pid: w.pid, domains: all, count: all.length, targets: w.existing || {}, ...(w.rebuild ? { rebuild: w.rebuild.uuid } : {}) });
  let k = 0; items.forEach(({ loc, n }) => { w.domains[loc] = r.domains.slice(k, k + n); k += n; });
  w.dnsWarn = r.warnings || [];
}
/* хосты в панели: обычные, общий балансировщик по тегу (NORMAL) или балансировщик страны (скрытые хосты с тегом
   страны и, по желанию, NORMAL; шаблон Balancer_<тег> и видимый хост бот создаст, если их ещё нет). Выбор — на группу. */
const HKEY = pid => 'bn:hosts:' + pid;
const TAG_RE = /^[A-Z0-9_:]{1,36}$/;
const tagList = v => String(v || '').toUpperCase().split(/[\s,]+/).filter(Boolean);
function wizHostsState(w) {
  if (w.hosts && w.hosts.pid === w.pid) return w.hosts;
  let saved = {}; try { saved = JSON.parse(localStorage.getItem(HKEY(w.pid)) || '{}'); } catch (e) { /* без хранилища */ }
  // extra — теги вдобавок к тегу страны («Ещё теги»); раньше был переключатель NORMAL
  const extra = saved.extra != null ? saved.extra : saved.normal === false ? '' : 'NORMAL';
  return (w.hosts = { pid: w.pid, mode: saved.mode || 'simple', tags: saved.tags || 'NORMAL', extra, ctags: saved.ctags || {},
    remark: saved.remark || '{flag} {country} {n}', lang: D.st.hosts_en ? 'en' : saved.lang || 'ru', place: 'end' });
}
function wizHostsSave(H) { try { localStorage.setItem(HKEY(H.pid), JSON.stringify({ mode: H.mode, tags: H.tags, extra: H.extra, ctags: H.ctags, remark: H.remark, lang: H.lang })); } catch (e) { /* без хранилища */ } }
const countryEn = l => { try { const c = (l.code || '').replace(/[^a-z]/gi, '').slice(0, 2).toUpperCase(); const n = new Intl.DisplayNames(['en'], { type: 'region' }).of(c); return n && n !== c ? n : l.name; } catch (e) { return l.name; } };
function remarkPreview(H, loc) {
  const l = L(loc);
  return (H.remark || '').replace('{flag}', l.flag || '').replace('{country}', H.lang === 'en' ? countryEn(l) : l.name).replace('{n}', '1')
    .replace('{name}', loc + '1').replace('{domain}', loc + '1.example.com').replace(/\s+/g, ' ').trim();
}
const ctagOf = (H, loc) => (H.ctags[loc] || loc).toUpperCase();
function wizHostsBad(w, items) {  // неверные теги — текст ошибки или ''
  const H = wizHostsState(w), E = wizEntries(w);
  if (E.on && H.mode === 'simple') return 'Несколько входов: выберите «Общий тег» или «По стране» — клиенту нужен один пункт, а вход приложение выберет само';
  const badIp = E.on && w.src === 'ssh' ? ipList(E.ips).filter(x => !/^\d{1,3}(\.\d{1,3}){3}$/.test(x)) : [];
  if (badIp.length) return 'Дополнительные IP: адреса IPv4 — ' + badIp.join(', ');
  const all = H.mode === 'normal' ? tagList(H.tags) : H.mode === 'balancer' ? [...items.map(i => ctagOf(H, i.loc)), ...tagList(H.extra)] : [];
  const bad = all.filter(t => !TAG_RE.test(t));
  return bad.length ? 'Теги: латиница, цифры, подчёркивание — ' + bad.join(', ') : H.mode === 'normal' && !all.length ? 'Укажите хотя бы один тег' : '';
}
/* ноды этих стран, которые уже стоят в группе: собрать их в тот же балансировщик */
function joinBlock(w, items) {
  const cc = items.map(i => i.loc.slice(0, 2).toLowerCase()), ns = allNodes().filter(n => n.pid === w.pid && !n.disabled && cc.includes((n.country || '').toLowerCase()));
  if (!ns.length) return null;
  return h('div', { class: 'list', style: 'margin:10px 0' }, switchRow('Собрать вместе с теми, что уже стоят', `${ns.map(n => n.name).slice(0, 6).join(', ')}${ns.length > 6 ? ` и ещё ${ns.length - 6}` : ''}: их хосты станут скрытыми, с теми же тегами и номерами. Клиенты увидят один пункт страны`,
    w.join !== false, v => { w.join = v; render(); }));
}
function wizHosts(w, items) {
  const H = wizHostsState(w), set = p => { Object.assign(H, p); wizHostsSave(H); render(); };
  const bad = wizHostsBad(w, items);
  const tagIn = (val, ph, on, k, wide) => h('input', { class: 'inp mono', 'data-k': k, value: val, placeholder: ph, spellcheck: 'false', style: `max-width:${wide ? 320 : 160}px;text-transform:uppercase`,
    oninput: e => { on(e.target.value.toUpperCase()); wizHostsSave(H); } });
  const two = wizScript(w).xenc && !wizScript(w).hy2;  // у ноды будет два хоста: напрямую и ☁️
  return h('div', { class: 'block' }, h('h4', null, 'Хосты в панели'),
    wizEntriesBlock(w, H, set),
    two && H.mode !== 'balancer' ? h('div', { class: 'notice', style: 'margin:0 0 10px;flex-wrap:wrap' }, h('span', { class: 'i' }, ic('layers')),
      h('div', { class: 'grow', style: 'min-width:0;flex:1 1 200px' }, h('b', null, 'У ноды будет два хоста — напрямую и ☁️'),
        'Удобно завернуть их в балансировщик страны: клиенты видят один хост, а приложение само выбирает рабочий путь. Если IP уже заблокирован, прямой хост бот скроет.'),
      btn('По стране', () => set({ mode: 'balancer' }), 's primary')) : null,
    h('div', { class: 'seg-row', style: 'margin-bottom:10px' }, seg([{ v: 'simple', l: 'Обычные' }, { v: 'normal', l: 'Общий тег' }, { v: 'balancer', l: 'По стране' }], H.mode, v => set({ mode: v }), 'Хосты')),
    H.mode === 'normal' ? fld('Теги хостов', tagIn(H.tags, 'NORMAL', v => { H.tags = v; }, 'wtags', true),
      'Через запятую. Видимые хосты с этими тегами подхватят ваши балансировщики (например, авто-выбор по NORMAL).')
    : H.mode === 'balancer' ? [
      fld(items.length > 1 ? 'Тег балансировщика каждой страны' : 'Тег балансировщика страны', h('div', { style: 'display:grid;gap:8px' }, items.map(({ loc }) =>
        h('div', { style: 'display:flex;align-items:center;gap:10px' }, L(loc).flag ? h('span', { class: 'flag' }, L(loc).flag) : null, h('span', { style: 'min-width:90px' }, L(loc).name || loc.toUpperCase()),
          tagIn(H.ctags[loc] || loc.toUpperCase(), loc.toUpperCase(), v => { H.ctags[loc] = v.trim(); }, 'wct-' + loc)))),
        'Обычно — код страны. Если балансировщика с этим тегом в панели ещё нет, бот создаст шаблон и видимый хост страны.'),
      fld('Ещё теги', tagIn(H.extra, 'NORMAL', v => { H.extra = v; }, 'wextra', true), 'Через запятую, можно пусто. Например NORMAL — чтобы нода попала и в общий авто-выбор.'),
      joinBlock(w, items), h('div', { class: 'hint' }, 'Хосты нод — скрытые, клиенты видят хост-балансировщик страны.')]
    : h('div', { class: 'hint' }, 'Видимые хосты без тегов — по одному на ноду.'),
    h('div', { class: 'form', style: 'margin-top:12px' },
      fld(H.mode === 'balancer' ? 'Название хостов нод (скрытые)' : 'Название хоста', h('input', { class: 'inp', 'data-k': 'wremark', value: H.remark, placeholder: '{flag} {country} {n}',
        oninput: e => { H.remark = e.target.value; wizHostsSave(H); render(true); } }),
        `Например: ${remarkPreview(H, items[0].loc)}. {flag} — флаг, {country} — страна, {n} — номер, ещё {name} и {domain}.`),
      fld('Страна в названии', seg([{ v: 'ru', l: 'По-русски' }, { v: 'en', l: 'По-английски' }], H.lang, v => set({ lang: v }), 'Язык названия')),
      w.meta && !w.meta.error && (w.meta.hosts || []).length ? fld('Куда в списке хостов панели', h('select', { class: 'sel', onchange: e => { H.place = e.target.value; render(); } },
        h('option', { value: 'end', selected: H.place === 'end' }, 'В конец'), h('option', { value: 'start', selected: H.place === 'start' }, 'В начало'),
        w.meta.hosts.map(x => h('option', { value: x.uuid, selected: H.place === x.uuid }, `После «${x.remark || x.address}»`))),
        'Порядок хостов — порядок серверов в приложении у клиентов.') : null),
    bad ? h('div', { class: 'err', role: 'alert', style: 'margin-top:8px' }, bad) : null);
}
function wizHostsPayload(w, items) {
  const H = wizHostsState(w);
  const toks = items.map(i => '#' + i.loc), ids = ((w.meta && w.meta.hosts) || []).map(x => x.uuid);
  const order = H.place === 'end' || !ids.length ? undefined : H.place === 'start' ? [...toks, ...ids]
    : ids.includes(H.place) ? ids.flatMap(u => u === H.place ? [u, ...toks] : [u]) : undefined;
  const E = wizEntries(w);
  return { remark: H.remark, remark_lang: H.lang, host_order: order, ...wizHostsMode(w, items, H),
    entries: E.on ? { auto: true, ips: w.src === 'ssh' ? ipList(E.ips) : [], own_sni: E.sni || undefined } : undefined };
}
/* несколько входов: у сервера два и больше IPv4 — по хосту на каждый, в балансировщике. Локальные блокировки у одного
   оператора бьют по одному адресу, приложение уходит на другой */
const ipList = v => String(v || '').split(/[\s,;]+/).map(x => x.trim()).filter(Boolean);
function wizEntries(w) { return w.entries || (w.entries = { on: false, ips: '', sni: false }); }
const SNI_NOTE = 'У каждого IP свой домен (de1-2, de1-3…) и свой SNI: блокировка по имени одного входа не задевает остальные. '
  + 'Бот создаст A-записи в Cloudflare и добавит эти имена в сертификат ноды.';
function wizEntriesBlock(w, H, set) {
  const E = wizEntries(w);
  return [h('div', { class: 'list', style: 'margin-bottom:10px' }, switchRow('Несколько входов',
      'Если у сервера несколько IPv4 — хост на каждый адрес, все в балансировщике. Заблокируют один IP у какого-то оператора — приложение само уйдёт на другой',
      E.on, v => { E.on = v; if (v && H.mode === 'simple') set({ mode: 'balancer' }); else render(); })),
    E.on && w.src === 'ssh' ? fld('Дополнительные IP от хостера', h('input', { class: 'inp mono', 'data-k': 'went', value: E.ips, placeholder: 'например 203.0.113.11',
      spellcheck: 'false', oninput: e => { E.ips = e.target.value; render(true); } }),
      'Можно пусто: адреса, которые уже настроены на сервере, бот найдёт сам. Здесь — те, что хостер выдал, но на сервере их нет: бот поднимет их и проверит, что по ним отвечает этот сервер.') : null,
    E.on ? h('div', { class: 'list', style: 'margin-bottom:10px' }, switchRow('Свой домен на каждом IP', SNI_NOTE, !!E.sni, v => { E.sni = v; render(); })) : null,
    E.on ? h('div', { class: 'hint', style: 'margin-bottom:10px' }, 'Адреса, по которым сервер не отвечает снаружи, бот пропустит и напишет об этом в журнале. Один IPv4 — нода встанет как обычно.') : null];
}
function wizHostsMode(w, items, H) {
  if (H.mode === 'normal') return { host_mode: 'normal', tags: tagList(H.tags).join(',') };
  if (H.mode === 'balancer') return { host_mode: 'balancer', join_country: w.join !== false, tags: tagList(H.extra).join(','),
    balancer_tags: Object.fromEntries(items.map(i => [i.loc, ctagOf(H, i.loc)])), balancer_tag: items.length === 1 ? ctagOf(H, items[0].loc) : '' };
  return { host_mode: 'simple' };
}
function switchRow(title, text, checked, onchange) {
  return h('label', { class: 'switch' }, h('span', { class: 'grow' }, h('b', null, title), text ? h('span', null, text) : null), toggle(checked, onchange, title));
}
function wizReview(w, items, cost) {
  const own = w.src !== 'buy', cat = w.cat || { periods: [] }, per = (cat.periods.find(p => p.code === w.period) || { months: 1, pct: 0 }), bal = cat.balance_kop;
  const row = (l, v, cls) => h('div', { class: 'li' }, h('div', { class: 'grow', style: 'min-width:0' }, l), h('span', { class: 'num ' + (cls || '') }, v));
  const ex = [w.extras.psi && 'Psiphon', w.extras.warp && 'WARP', w.extras.xh && (`XHTTP ${XH_LABEL[w.extras.xhMode] || ''}`.trim() + (w.extras.xhEnc ? ' с шифрованием' : '')), w.extras.hy && wizScript(w).hy2 ? 'смена портов' : w.extras.hy && (w.extras.hyHop ? 'Hysteria2 со сменой портов' : 'Hysteria2')].filter(Boolean);
  const S = wizScript(w), H = wizHostsState(w), E = wizEntries(w), names = items.flatMap(({ loc }) => w.domains[loc]);
  const li = (l, v, to) => { const kids = [h('span', { class: 'grow' }, h('span', { class: 's' }, l), h('span', { class: 't' }, v)), to ? h('span', { class: 'chev' }, ic('chevR')) : null];
    return to ? h('button', { type: 'button', class: 'li wz-li', 'aria-label': `${l}: изменить`, onclick: to }, kids) : h('div', { class: 'li wz-li' }, kids); };
  const ed = id => () => wizEditOpen(w, id), step = n => () => { w.step = n; w.err = ''; render(); };
  const sq = (w.meta && w.meta.squads || []).filter(x => w.squads.has(x.uuid)).map(x => x.name);
  const ru = wizEntry(w), rx = ru && ruExit(w), ro = ru && wizOffer(w, ru), only = !!ru && !items.length;
  return [h('h3', null, 'Проверьте и запустите'), h('p', null, w.src === 'ssh' ? `Покупки нет: бот зайдёт на ${w.ssh.ip.trim()} по SSH и поставит ноду поверх системы сервера.`
      : own ? 'Покупки нет: нода ставится поверх системы сервера.' : `Деньги спишутся с баланса: ${w.cat.buyer}. Если что-то пойдёт не так, повтор не купит сервер второй раз.`, ' Нажмите на строку, чтобы поменять.'),
    h('div', { class: 'list', style: 'margin-bottom:16px' },
      li('Группа', G(w.pid).name, groups().length > 1 && !w.rebuild ? step(0) : null),
      items.map(({ loc, n }) => { const o = !own && wizOffer(w, loc);
        return li(own ? 'Сервер' : 'Сервер и тариф', [L(loc).flag ? h('span', { class: 'flag' }, L(loc).flag) : null, ` ${L(loc).name} × ${n}`
          + (o ? ` · ${o.cpu} vCPU, ${o.ram} ГБ · ${per.months} мес · ${rubK(periodPrice(o.price_kop, per.months, per.pct) * n)}` : w.src === 'ssh' ? ` · ${w.ssh.ip.trim()}` : ' · уже куплен')], w.rebuild ? null : step(own ? 0 : 1)); }),
      ru && ro ? li('Вход в России', `${L(ru).name} · ${ro.cpu} vCPU, ${ro.ram} ГБ · ` + (w.ruDone ? 'уже куплен' : `1 мес · ${rubK(ro.price_kop)}`), w.ruDone ? null : step(1)) : null,
      ru && rx ? li('Ведёт на', `${flag(rx.country)} ${rx.name}`, w.ruDone ? null : step(0)) : null,
      own ? null : row(h('b', null, 'Итого'), h('b', null, rubK(cost)))),
    ru ? h('p', { class: 'muted', style: 'margin:0 0 16px' }, 'Бот поставит на сервер в России ноду со своим доменом и сертификатом, а в панель добавит новый хост. Его увидят те же сквады, что и зарубежную ноду.') : null,
    only ? null : h('div', { class: 'list', style: 'margin-bottom:16px' },
      li('Установщик', S.title[0].toUpperCase() + S.title.slice(1), ed('script')),
      li('Дополнения', ex.join(', ') || 'Не выбраны', ed('extras')),
      li(names.length > 1 ? 'Адреса' : 'Адрес', names.join(', '), ed('names')),
      li('Сквады', sq.join(', ') || '—', ed('squads')),
      li('Хосты', H.mode === 'normal' ? 'Видимые, теги ' + tagList(H.tags).join(', ') : H.mode === 'balancer'
        ? 'Скрытые, теги ' + [...new Set([...items.map(i => ctagOf(H, i.loc)), ...tagList(H.extra)])].join(', ') : 'Обычные', ed('hosts')),
      E.on ? li('Входы', 'На всех IPv4 сервера' + (E.sni ? ', у каждого свой домен' : '') + (w.src === 'ssh' && ipList(E.ips).length ? ', ещё ' + ipList(E.ips).join(', ') : ''), ed('hosts')) : null,
      w.src === 'ssh' && !S.hy2 ? li('Прячется за', S.id ? 'Как решит скрипт' : ownSite(w) ? 'Свой сайт на домене ноды' : 'Сайт по соседству', S.id || (w.ownq && w.ownq.must) ? null : step(0)) : null,
      li('Порт', w.stealth ? 'Свой у каждой ноды' : w.port || '443', S.xenc ? null : ed('port'))),
    (w.dnsWarn || []).length ? h('div', { class: 'notice', style: 'background:var(--warn-soft);margin-bottom:16px' }, h('span', { class: 'i', style: 'color:var(--warn)' }, ic('alert')),
      h('div', { class: 'grow' }, h('b', null, 'Проверьте имена'), w.dnsWarn.map(x => h('div', null, x)))) : null,
    !own && bal != null ? (bal < cost ? h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('wallet')), h('div', { class: 'grow' }, h('b', null, `Не хватает ${rubK(cost - bal)}`),
      `На балансе ${rubK(bal)}.`), btn('Пополнить', topUp, 's primary', 'wallet'))
      : h('div', { class: 'muted' }, `На балансе ${rubK(bal)}, после покупки останется ${rubK(bal - cost)}.`)) : null];
}
const ruOpen = w => { UI.wiz = null; UI.tabs.node = 'bridge'; UI.relay = { node: w.ruDone.node, id: w.ruDone.id }; go('node/' + w.ruDone.node); refreshSoon(); };
async function wizSubmit(w, items) {
  if (w.src === 'ssh') return wizSubmitSsh(w, items);
  const own = w.src === 'own', ru = wizEntry(w);
  if (ru && !w.ruDone) {      // сначала вход: не вышло — ноды ещё не куплены; вышло, а ноды нет — повтор его второй раз не купит
    const x = ruExit(w);
    if (!x) { w.err = 'Зарубежная нода сейчас не на связи. Выберите другую на первом шаге.'; return render(); }
    try {
      const r = await api(`profiles/${x.pid}/nodes/${x.uuid}/relays`, 'POST', { mode: 'egames', final_mask: true, final_mask_json: MASK_DEF, listen: '443', source: 'buy', background: true, location: ru,
        ...(w.offer[ru] === 'custom' ? { idx: null, custom: { ...w.spec[ru] } } : { idx: w.offer[ru] }) });
      w.ruDone = { node: x.id, id: r.id, name: x.name }; w.err = ''; D.detail[x.id] = null;
    } catch (e) { w.err = e.message; return render(); }
  }
  if (ru && !items.length) { toast('Сервер в России куплен', 'Ставлю вход, обычно 3–8 минут'); return ruOpen(w); }
  const payload = { pid: w.pid, period: w.period, port: w.port || null, squads: [...w.squads],
    items: items.map(({ loc }) => ({ location: loc, domains: w.domains[loc],
      ...(own ? { servers: (w.own || []).filter(s => w.sel.has(s.id) && s.location === loc).map(s => s.id) } : w.offer[loc] === 'custom' ? { idx: null, spec: { ...w.spec[loc] } } : { idx: w.offer[loc] }) })),
    ...extrasOut({ psi: w.extras.psi, warp: w.extras.warp }),
    xhttp: w.extras.xh ? { enabled: true, mode: w.extras.xhMode || 'direct', enc: !!w.extras.xhEnc } : undefined, hy2: w.extras.hy ? { enabled: true, hop: !!w.extras.hyHop } : undefined, stealth: !!w.stealth,
    ...wizHostsPayload(w, items), ...wizScriptOut(w), ...(w.like ? { scale_tok: w.like.tok } : {}), ...(w.rebuild ? { rebuild: { uuid: w.rebuild.uuid, reinstall: !!w.rebuild.reinstall } } : {}) };
  try { const r = await api('deploy', 'POST', payload); w.ids = r.ids; w.err = ''; if (w.like) D.scale = null; toast(`Запущено: ${pl(r.ids.length, 'установка', 'установки', 'установок')}`); refreshSoon(); }
  catch (e) { w.err = (w.ruDone ? 'Вход в России куплен и ставится, а ноды — нет: ' : '') + e.message; }
  render();
}
async function wizSubmitSsh(w, items) {
  const x = w.ssh, loc = items[0].loc;
  const payload = { pid: w.pid, ip: x.ip.trim(), country: loc, hoster: x.hoster.trim(), own_site: w.ownq && w.ownq.must ? undefined : x.own, user: x.user.trim() || 'root', port: x.port || 22,
    ...(x.lux ? { lux_id: x.lux.id, lux_client: !!x.lux.client } : x.auth === 'saved' ? { use_saved: true } : x.auth === 'key' ? { key: 'own', key_text: x.key_text } : { key: '', password: x.password }),
    ...(w.rebuild && w.rebuild.own ? { rebuild: { uuid: w.rebuild.uuid, mode: w.rebuild.lux ? 'lux' : w.rebuild.fresh ? 'fresh' : 'wipe' } } : {}),
    domain: (w.domains[loc] || [])[0], squads: [...w.squads], stealth: !!w.stealth, ...(w.stealth ? {} : { port_client: w.port || null }),
    ...extrasOut({ psi: w.extras.psi, warp: w.extras.warp }),
    xhttp: w.extras.xh ? { enabled: true, mode: w.extras.xhMode || 'direct', enc: !!w.extras.xhEnc } : undefined, hy2: w.extras.hy ? { enabled: true, hop: !!w.extras.hyHop } : undefined, ...wizHostsPayload(w, items) };
  Object.assign(payload, wizScriptOut(w));
  try { const r = await api('deploy/own', 'POST', payload); w.ids = r.ids; w.err = ''; x.password = x.key_text = ''; toast('Установка запущена', r.domain); refreshSoon(); }
  catch (e) { w.err = e.message; }
  render();
}
function wizProgress(w) {
  const js = w.ids.map(id => D.jobs.find(j => j.id === id) || { id, status: 'queued', domain: '…', stage: '' });
  setTimeout(() => { if (UI.wiz === w && parse().name === 'deploy') api('jobs').then(r => { D.jobs = r.jobs || D.jobs; render(true); }).catch(() => {}); }, 4000);
  const done = js.filter(j => j.status === 'done').length, fail = js.filter(j => j.status === 'failed').length, finished = done + fail === js.length;
  return [h('h3', null, finished ? (fail ? `Готово ${done} из ${js.length}` : `Все ${pl(js.length, 'нода', 'ноды', 'нод')} установлены`) : `Ставим ${pl(js.length, 'ноду', 'ноды', 'нод')}`),
    h('p', null, finished ? (fail ? 'Часть установок остановилась — откройте задачу, там причина и «Повторить».' : 'Ноды добавлены в панель. Проверка из России — через пару минут.')
      : 'Можно закрыть окно — установка продолжится, ход виден в «Задачах», итог придёт в Telegram.'),
    w.ruDone ? h('div', { class: 'list', style: 'margin-bottom:14px' }, h('button', { type: 'button', class: 'li', onclick: () => ruOpen(w) }, h('div', { class: 'ic-tile' }, ic('route')),
      h('div', { class: 'grow' }, h('div', { class: 't' }, 'Вход через Россию'), h('div', { class: 's' }, `Ставится для ${w.ruDone.name}, открыть ход`)), h('span', { class: 'chev' }, ic('chevR')))) : null,
    h('div', { class: 'list', style: 'margin-bottom:20px' }, js.map(taskRow)),
    h('div', { class: 'chips' }, btn(finished ? 'К нодам' : 'Свернуть', () => { UI.wiz = null; UI.nf = { ...UI.nf, status: 'all', group: String(w.pid), q: '', cc: null }; go('nodes'); }, finished ? 'primary' : ''),
      finished ? btn('Добавить ещё', () => openDeploy(w.pid)) : null)];
}

/* ═════════ Группы ═════════ */
function vGroups() {
  const gs = groups();
  return [pageH(signalOn() && gs.length ? pl(gs.length, 'группа', 'группы', 'групп') : 'Группы', 'Группа — это панель Remnawave со своим доменом, нодами и правилами мониторинга.', [btn('Новая группа', newGroup, 'primary', 'plus')]),
    gs.length ? signalOn() ? sgGroups(gs) : h('div', { class: 'list' }, gs.map(groupRow))
      : empty('layers', 'Групп пока нет', 'Подключите панель Remnawave: бот проверит адрес и токен и начнёт ставить в неё ноды.', btn('Подключить панель', newGroup, 'primary', 'plus'))];
}
const GD = {};  // подробности группы: профиль, автоматизация
// разделы группы — по задачам, а не по механизмам; старые названия вкладок ведут в новые разделы
const GSEC_OLD = { conn: 'settings', clean: 'settings', plugins: 'protect' };
const GSEC = (g, ns) => {
  const bad = ns.filter(ill).length, on = ns.reduce((s, n) => s + (n.online || 0), 0), rs = D.rent[g.id] || [];
  return [
    { id: 'nodes', l: 'Ноды', i: 'server', s: (D.nodes[g.id] ? pl(ns.length, 'нода', 'ноды', 'нод') : 'загружаю…') + (on ? ` · ${on} онлайн` : ''), st: bad ? ['bad', `${bad} с проблемой`] : null },
    { id: 'online', l: 'Онлайн', i: 'chart', s: 'Сколько людей обычно в этот день и час, сигнал об отклонении', st: ((D.nodes[g.id] || {}).usual || {}).state ? ['bad', D.nodes[g.id].usual.state === 'low' ? 'меньше обычного' : 'больше обычного'] : null },
    { id: 'hosts', l: 'Хосты', i: 'route', s: 'Проверка из России, подписки продавцов, балансировщик, роутинг' },
    { id: 'protect', l: 'Защита', i: 'shield', s: 'Торренты, сканеры, Страж подписок' },
    { id: 'map', l: 'Пользователи на карте', i: 'globe', s: 'Откуда подключаются, история IP' },
    { id: 'mon', l: 'Проверка и починка', i: 'radar', s: 'Проверка из России, что делать при блокировке' },
    { id: 'auto', l: 'Автоматизация и аренда', i: 'clock', s: 'Обновление нод, нагрузка, продление серверов', st: rs.some(x => x.risk) ? ['warn', 'продление'] : null },
    { id: 'settings', l: 'Настройки группы', i: 'sliders', s: 'Панель, домены, скрипт установки, уборка' },
  ];
};
function groupNodes(g, ns) {
  const pid = g.id, f = { status: 'all', q: '', cc: null, group: 'all', sort: UI.nf.sort };
  return [D.nerr[pid] ? nodesErrors() : null, ns.length ? [nodesTable(filtered(ns, f), false), nodeCards(filtered(ns, f)), bulkBar()]
    : D.nodes[pid] ? empty('server', 'В группе нет нод', 'Добавьте первые — выберите страны и тариф.', btn('Добавить ноды', () => openDeploy(pid), 'primary', 'plus')) : skeleton()];
}
const HOST_TOOLS = [['watch', 'Проверка из России'], ['upstreams', 'Подписки продавцов'], ['balancer', 'Балансировщик'], ['routing', 'Роутинг'], ['transfer', 'Перенос'], ['mihomo', 'Для mihomo']];
const hostTool = () => h('select', { class: 'sel', 'aria-label': 'Раздел хостов', onchange: e => { UI.ghost = e.target.value; render(); } }, HOST_TOOLS.map(([v, l]) => h('option', { value: v, selected: (UI.ghost || 'watch') === v || null }, l)));
function groupHosts(g) {
  const t = UI.ghost || 'watch';
  return [innerWidth < 720 ? null : h('div', { class: 'hs-top' }, hostTool()),
    { watch: hostsWatch, upstreams: setUpstreams, balancer: p => [balCheck(p), balTest(p), setBalancer(p)], routing: setRouting, transfer: setTransfer, mihomo: groupMihomo }[t](g.id)];
}
function vGroup(arg) {
  const [pidS, s0, p0] = String(arg).split('/'), pid = +pidS, sec0 = s0 === 'rent' ? 'auto' : s0 === 'guard' ? 'protect' : s0, page = s0 === 'rent' ? 'rent' : s0 === 'guard' ? 'guard' : (s0 === 'auto' && ASET[p0]) || (s0 === 'protect' && (PSET[p0] || /^xr-/.test(p0 || ''))) || (s0 === 'mon' && MSET[p0]) || (s0 === 'settings' && CSET[p0]) || (s0 === 'hosts' && RSET[p0]) ? p0 : s0 === 'hosts' && p0 ? 'host' : '', g = groups().find(p => p.id === pid);
  if (!g) return [pageH('Группа не найдена'), empty('layers', 'Такой группы нет', 'Возможно, её удалили или у вас нет к ней доступа.', btn('К группам', () => go('groups'), 'primary'))];
  const ns = allNodes().filter(n => n.pid === pid), mobile = innerWidth < 720, secs = GSEC(g, ns);
  const sec = secs.some(x => x.id === (GSEC_OLD[sec0] || sec0)) ? (GSEC_OLD[sec0] || sec0) : (mobile ? '' : 'nodes');
  D.prel = D.prel || {};
  if (!D.prel[pid]) { D.prel[pid] = { loading: true }; api(`profiles/${pid}/panel-release`).then(r => { D.prel[pid] = r; }, () => { D.prel[pid] = {}; }).then(() => render(true)); }
  const PR = D.prel[pid];
  const head = pageH(g.name, `${(g.panel_url || '').replace(/^https?:\/\//, '')}` + (PR.current ? ` · панель ${PR.current}` : '') + (g.created_by_label ? ` · ${g.created_by_label}` : ''),
    [PR.behind ? btn(`Есть панель ${PR.latest}`, () => panelRelease(pid), 's', 'up', { style: 'color:var(--warn);border-color:var(--warn)' }) : null,
      btn('Ноды в эту группу', () => openDeploy(pid), '', 'plus')]);
  const item = x => h('button', { type: 'button', class: 'li', 'aria-current': x.id === sec ? 'page' : null, onclick: () => go(`group/${pid}/${x.id}`) },
    h('div', { class: 'ic-tile' }, ic(x.i)), h('div', { class: 'grow' }, h('div', { class: 't' }, x.l), h('div', { class: 's' }, x.s)),
    x.st ? h('span', { class: 'st ' + x.st[0] }, x.st[1]) : null, h('span', { class: 'chev show-m' }, ic('chevR')));
  const nav = h('div', { class: 'list set-nav', style: 'margin-bottom:14px' }, secs.map(item));
  if (!sec) return [h('button', { type: 'button', class: 'back', onclick: () => go('groups') }, ic('chevL'), 'Группы'), head, signalOn() && ns.length ? h('div', { class: 'sg-page-mini' }, sgMini(ns)) : null, nav];
  const S_ = secs.find(x => x.id === sec);
  const content = { nodes: () => groupNodes(g, ns), online: () => groupOnline(g), hosts: () => RSET[page] ? (UI.ghost = 'routing', setRouting(pid, page)) : page ? hostPage(g, p0) : groupHosts(g), mon: () => groupMon(g, page),
    protect: () => groupProtect(g, page), map: () => groupMap(g),
    auto: () => groupAuto(g, page),
    settings: () => groupSet(g, page) }[sec]();
  const xrP = /^xr-/.test(page || '') ? ((CFG[pid] || {}).d || { profiles: [] }).profiles.find(x => x.uuid === page.slice(3)) || {} : null, set = { auto: ASET, protect: PSET, mon: MSET, settings: CSET }[sec] || RSET, over = subUp(page);
  const pageT = page && page !== 'host' ? xrP ? xrP.name || 'Профиль' : set[page][0] : '', up = `group/${pid}/${sec}` + (over ? '/' + over : ''), upL = over ? set[over][0] : RSET[page] ? 'Роутинг' : S_.l;
  if (page === 'host') { const b = h('button', { type: 'button', class: 'back', onclick: () => go(`group/${pid}/hosts`) }, ic('chevL'), 'Хосты'); return mobile ? [b, content] : [b, h('div', { style: 'max-width:820px' }, content)]; }
  if (page && mobile) return [h('button', { type: 'button', class: 'back', onclick: () => go(up) }, ic('chevL'), upL), pageH(pageT), content];
  const inner = page ? [h('button', { type: 'button', class: 'back', onclick: () => go(up) }, ic('chevL'), upL), h('h2', { class: 'set-h' }, pageT)] : h('h2', { class: 'set-h' }, S_.l);
  return mobile ? [h('button', { type: 'button', class: 'back', onclick: () => go('group/' + pid) }, ic('chevL'), g.name), sec === 'hosts' ? h('div', { class: 'hs-top' }, pageH(S_.l), hostTool()) : pageH(S_.l), content]
    : [h('button', { type: 'button', class: 'back', onclick: () => go('groups') }, ic('chevL'), 'Группы'), head,
      h('div', { class: 'set-grid' }, h('div', { class: 'set-nav-wrap' }, nav), h('div', { style: 'min-width:0' }, inner, content))];
}
function loadFields() { if (!D.fields) { D.fields = { loading: true }; api('fields').then(r => { D.fields = r; }).catch(e => { D.fields = { error: e.message }; }).then(() => render(true)); } return D.fields; }
/* форма группы: поля и подсказки — с сервера (/api/fields), как в классическом интерфейсе */
function profileForm(F, val, locked, hints, required, keys, zones) {
  return keys.map(k => { const f = F.profile[k]; if (!f) return null;
    if (k === 'more_domains' && zones && zones.length) return domainPick(f, val, zones, locked.includes(k));
    const inp = h('input', { class: 'inp' + (['name', 'email'].includes(k) ? '' : ' mono'), 'data-k': 'pf-' + k, type: f.secret ? 'password' : 'text', autocomplete: 'off',
      disabled: locked.includes(k), value: val[k] ?? '', placeholder: f.secret && hints[k] ? `сохранён ${hints[k]} · можно заменить` : '', oninput: e => { val[k] = e.target.value; } });
    return fld(f.label + (required.includes(k) ? '' : ' (необязательно)'), inp, rich(f.help)); });
}
/* «Ещё домены»: кнопки с доменами из Cloudflare; вписанные раньше руками тоже остаются в списке */
function domainPick(f, val, zones, off) {
  const cur = () => String(val.more_domains || '').split(/[\s,]+/).filter(Boolean), main = String(val.base_domain || '').trim().toLowerCase();
  const all = [...new Set([...zones, ...cur()])].filter(z => z !== main);
  if (!all.length) return fld(f.label, h('div', { class: 'muted' }, 'В Cloudflare нет других доменов, кроме основного.'), rich(f.help));
  return fld(f.label + ' (необязательно)',
    h('div', { class: 'chips', role: 'group', 'aria-label': f.label }, all.map(z => h('button', { type: 'button', class: 'chip', disabled: off, 'aria-pressed': String(cur().includes(z)),
      onclick: () => { const c = cur(); val.more_domains = (c.includes(z) ? c.filter(x => x !== z) : [...c, z]).join(' '); render(); } }, z))),
    'Нажмите на домены, которые можно занять под ноды: новые ноды бот разложит поровну между ними и основным. Если один попадёт под фильтр, остальные ноды это не затронет.');
}
const MAIN_KEYS = ['name', 'panel_url', 'panel_token', 'panel_cookie', 'outgoing_ips', 'email', 'base_domain'];
const MORE_KEYS = ['more_domains', 'name_pattern', 'squads', 'node_port', 'cf_token', 'owner'];
function groupScript(g, st) {  // чем бот ставит ноды в этой группе: встроенный установщик или утверждённый свой скрипт
  if (!D.scrList) { D.scrList = { loading: true }; api('scripts').then(r => { D.scrList = r.scripts || []; }).catch(() => { D.scrList = []; }).then(() => render(true)); }
  const list = Array.isArray(D.scrList) ? D.scrList.filter(s => s.status === 'approved') : [];
  if (!list.length) return null;
  const cur = st.script !== undefined ? st.script : (st.prof.script_id || null);
  const chosen = list.find(s => s.id === cur);
  return h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:16px' }, fld('Скрипт установки', h('select', { class: 'sel', value: String(cur || ''), style: 'max-width:420px',
      onchange: e => { st.script = e.target.value ? +e.target.value : null; render(); } }, h('option', { value: '' }, 'Встроенный установщик'), list.map(s => h('option', { value: String(s.id) }, s.title))),
    chosen && chosen.profile_mode && chosen.profile_mode !== 'file' ? 'Скрипт не создаёт профиль Xray сам: ноды получат профиль панели ниже, хосты — по отмеченным inbound (без отметок — первый).' : 'Сохраните, чтобы применить. Уже поставленные ноды не меняются.'),
    chosen && chosen.profile_mode && chosen.profile_mode !== 'file' ? scriptProfile(g, st) : null);
}
function scriptProfile(g, st) {  // профиль и inbound'ы панели для скрипта без своего профиля
  const key = 'pm' + g.id, M = GD[key];
  if (!M) { GD[key] = { loading: true }; apiHot(`profiles/${g.id}/panel`, r => { GD[key] = r; render(true); }).catch(e => { GD[key] = { error: e.message }; }).then(() => render(true)); }
  if (!M || M.loading) return h('div', { class: 'sk', style: 'height:90px' });
  if (M.error) return h('div', { class: 'err' }, 'Панель недоступна: ' + M.error);
  const cur = st.pprof !== undefined ? st.pprof : (st.prof.panel_profile_uuid || ''), inb = st.pinb || (st.pinb = new Set(st.prof.panel_inbounds || []));
  const pr = (M.profiles || []).find(x => x.uuid === cur);
  return [fld('Профиль панели', h('select', { class: 'sel', onchange: e => { st.pprof = e.target.value; st.pinb = new Set(); render(); } },
      h('option', { value: '', selected: !cur }, '— выберите —'), (M.profiles || []).map(x => h('option', { value: x.uuid, selected: x.uuid === cur }, x.name)))),
    pr ? h('div', { class: 'list' }, pr.inbounds.map(i => switchRow(i.tag, [i.type, i.security, i.port].filter(Boolean).join(', '), inb.has(i.uuid),
      v => { if (st.pprof === undefined) st.pprof = cur; v ? inb.add(i.uuid) : inb.delete(i.uuid); render(); }))) : null];
}
function newGroup() {
  const F = loadFields();
  const val = {}, body = h('div', { class: 'form' });
  const draw = () => body.replaceChildren(...(!F.profile ? [h('div', { class: 'sk', style: 'height:200px' })] : [
    h('div', null, 'Бот проверит адрес и токен панели. Остальное можно поменять потом.'),
    ...profileForm(F, val, [], {}, F.required, MAIN_KEYS).filter(Boolean),
    h('details', { class: 'more-opts' }, h('summary', null, 'Ещё настройки'), h('div', { class: 'form', style: 'margin-top:12px' }, profileForm(F, val, isAdmin() ? [] : ['owner'], {}, F.required, MORE_KEYS))),
    err]));
  const err = h('div', { class: 'err', role: 'alert' });
  if (!F.profile) { const t = setInterval(() => { if (D.fields && D.fields.profile) { clearInterval(t); Object.assign(F, D.fields); draw(); } }, 300); }
  draw();
  modal({ title: 'Подключить панель', icon: ['layers', 'run'], body, actions: [{ l: 'Отмена' }, { l: 'Проверить и создать', cls: 'primary', fn: async (c, b) => {
    b.classList.add('busy'); b.disabled = true; err.textContent = '';
    try {
      const r = await api('profiles', 'POST', val); c();
      toast(r.check.ok ? 'Группа создана, панель отвечает' : 'Группа создана, но панель не ответила', r.check.message, r.check.ok ? 'ok' : 'bad', { l: 'Добавить ноды', fn: () => openDeploy(r.id) });
      await loadAll(true); go('group/' + r.id);
    } catch (x) { err.textContent = x.message; b.classList.remove('busy'); b.disabled = false; }
  } }] });
}
const WD = ['пн', 'вт', 'ср', 'чт', 'пт', 'сб', 'вс'];
function groupRent(g) {
  const rs = D.rent[g.id];
  if (rs == null) return h('div', { class: 'sk', style: 'height:200px' });
  const lerr = (D.rentErr || {})[g.id], warn = lerr ? h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('alert')), h('div', { class: 'grow' }, h('b', null, 'Хостер не ответил'), lerr)) : null;
  if (!rs.length) return warn || empty('wallet', 'Арендованных серверов нет', 'Здесь будут серверы, которые бот купил в Bobr Cloud, и ноды на серверах LuxHost и TurtleGuard, если вы их подключили.');
  return [warn, rs.some(s => s.by) ? luxMoney('Баланс ' + rs.find(s => s.by).by, g.id) : rs.some(s => s.src === 'lux' && s.mine !== false) ? luxMoney('Баланс у хостеров') : null, h('div', { class: 'list' }, [...rs].sort((a, b) => a.days_left - b.days_left).map(s => {
    const n = allNodes().find(x => x.pid === g.id && x.rent && x.rent.id === s.id) || { pid: g.id, name: s.name, rent: s };
    const soon = s.risk || (s.days_left <= 3 && !s.auto_renew);
    return h('div', { class: 'li', style: 'flex-wrap:wrap' }, h('span', { class: 'flag' }, s.flag || ''),
      h('div', { class: 'grow', style: 'flex:1 1 200px;min-width:0' }, h('div', { class: 't' }, s.name || s.domain), h('div', { class: 's', style: 'white-space:normal' },
        `${s.domain || s.ip} · ${s.src === 'lux' ? `${s.hoster || 'LuxHost'} · ${s.price_text.replace(' ', '\u00a0')}` : `${rubK(s.price_kop)} за 30 дней`}` + (s.risk ? ' · ' + s.risk : ''))),
      h('span', { class: soon ? 'tag warn' : 'num muted' }, 'ещё ' + pl(Math.max(0, Math.round(s.days_left)), 'день', 'дня', 'дней')),
      s.mine === false ? null : h('label', { style: 'display:flex;align-items:center;gap:8px;cursor:pointer' }, toggle(s.auto_renew, (v, el) => setAutoRenew(n, v, el), 'Автопродление ' + s.name), h('span', { class: 'muted' }, 'автопродление')),
      s.mine === false ? null : btn('Продлить', () => renew(n), 's'));
  }))];
}

/* ═════════ Задачи ═════════ */
function vActivity() {
  const f = UI.af || 'all', gs = groups(), gf = UI.ag || 'all', js = D.jobs.filter(j => gf === 'all' || j.profile_id === +gf);
  const list = js.filter(j => f === 'all' || (f === 'run' ? !['done', 'failed'].includes(j.status) : j.status === f));
  const n = s => js.filter(j => s === 'run' ? !['done', 'failed'].includes(j.status) : j.status === s).length;
  return [pageH('Задачи', 'Установки, обновления, смена IP и починка — последние 60'),
    h('div', { class: 'toolbar' }, seg([{ v: 'all', l: 'Все', n: js.length }, { v: 'run', l: 'Идут', n: n('run') }, { v: 'failed', l: 'Ошибки', n: n('failed') }, { v: 'done', l: 'Готово', n: n('done') }],
      f, v => { UI.af = v; render(); }, 'Фильтр'),
      gs.length > 1 ? h('select', { class: 'sel', 'aria-label': 'Группа', style: 'max-width:220px', onchange: e => { UI.ag = e.target.value; render(); } },
        h('option', { value: 'all', selected: gf === 'all' }, 'Все группы'), gs.map(p => h('option', { value: String(p.id), selected: gf === String(p.id) }, p.name))) : null),
    list.length ? h('div', { class: 'list' }, list.map(taskRow)) : empty('activity', f === 'failed' ? 'Ошибок нет' : 'Пусто', f === 'failed' ? 'Так и должно быть.' : 'Здесь появятся установки и обновления.')];
}

/* ═════════ Настройки ═════════ */
const SETTINGS = () => [
  { g: 'Основное', id: 'connections', l: 'Подключения', i: 'globe', s: 'Bobr Cloud, Cloudflare, нейросети', admin: 1 },
  { g: 'Основное', id: 'notifications', l: 'Уведомления', i: 'bell', s: 'Что присылать в Telegram' },
  { g: 'Основное', id: 'summary', l: 'Утренняя сводка', i: 'clock', s: 'Итог по всем группам раз в день' },
  { g: 'Основное', id: 'checkers', l: 'Чекеры в России', i: 'radar', s: 'Кто проверяет ноды' },
  { g: 'Основное', id: 'names', l: 'Названия хостов', i: 'edit', s: 'По-английски или как есть', q: 'язык английский перевод имена серверов' },
  { g: 'Основное', id: 'look', l: 'Интерфейс и тема', i: 'contrast', s: 'Тема и живая аватарка бота', q: 'аватар ролик бобр фон' },
  { g: 'Основное', id: 'shop', l: 'Бот продаж', i: 'grid', s: 'Аватарки по временам года и на Новый год', q: 'аватар сезон зима весна лето осень новый год магазин', admin: 1 },
  { g: 'Пользователи и деньги', id: 'users', l: 'Пользователи', i: 'users', s: 'Приглашения и доступ', admin: 1 },
  { g: 'Пользователи и деньги', id: 'tariff', l: 'Подписка для пользователей', i: 'wallet', s: 'Цена, период, бесплатный срок', admin: 1 },
  { g: 'Пользователи и деньги', id: 'reports', l: 'Отзывы и ошибки', i: 'alert', s: 'Обращения пользователей и сбои задач', admin: 1 },
  { g: 'Основное', id: 'luxhost', l: 'LuxHost', i: 'server', s: 'Свой ключ: аренда и покупка серверов', member: 1 },
  { g: 'Основное', id: 'turtle', l: 'TurtleGuard', i: 'server', s: 'Свой ключ: аренда и покупка серверов', member: 1 },
  { g: 'Основное', id: 'web', l: 'Вход через браузер', i: 'globe', s: isAdmin() ? 'Для пользователей: логин и пароль без Telegram' : 'Логин, пароль и ваши устройства', q: 'сайт веб логин пароль компьютер' },
  { g: 'Основное', id: 'subscription', l: 'Подписка', i: 'wallet', s: 'Срок доступа и автопродление', member: 1, billing: 1 },
  { g: 'Основное', id: 'problem', l: 'Сообщить о проблеме', i: 'alert', s: 'Администратор ответит здесь же', member: 1 },
  { g: 'Сервер бота', id: 'bot', l: 'Обновление', i: 'up', s: 'Версия, автообновление', admin: 1 },
  { g: 'Сервер бота', id: 'backup', l: 'Резервные копии', i: 'box', s: 'Пароль, расписание, восстановление', admin: 1 },
  { g: 'Сервер бота', id: 'health', l: 'Нагрузка и защита', i: 'shield', s: 'Ресурсы VPS, входы по SSH', admin: 1 },
  { g: 'Сервер бота', id: 'audit', l: 'Журнал действий', i: 'activity', s: 'Кто, когда и что поменял', admin: 1 },
  { g: 'Сервер бота', id: 'scripts', l: 'Мои скрипты установки', i: 'code', s: 'Свои установщики нод с GitHub', admin: 1 },
  { g: 'Сервер бота', id: 'migrate', l: 'Переезд бота', i: 'truck', s: 'На другой сервер со всеми данными', admin: 1 },
].filter(s => (!s.admin || isAdmin()) && (!s.member || !isAdmin()) && (!s.billing || (D.st.billing && D.st.billing.on)));
// инструменты хостов переехали в группу: старые ссылки ведут туда
const HOST_SET = { watch: 1, transfer: 1, routing: 1, upstreams: 1, balancer: 1 };
function vSettings(arg) {
  let [sec, page] = String(arg || '').split('/');
  if (HOST_SET[sec] && groups().length) { const pid = (UI.up || UI.rt || UI.tx || {}).pid || groups()[0].id; UI.ghost = sec; setTimeout(() => go(`group/${pid}/hosts`)); return skeleton(); }
  const list = SETTINGS(), mobile = innerWidth < 720;
  if (sec && !list.some(s => s.id === sec)) sec = '';
  const cur = sec || (mobile ? '' : list[0].id);
  const item = s => h('button', { type: 'button', class: 'li', 'aria-current': s.id === cur ? 'page' : null, onclick: () => go('settings/' + s.id) },
    h('div', { class: 'ic-tile' }, ic(s.i)), h('div', { class: 'grow' }, h('div', { class: 't' }, s.l), h('div', { class: 's' }, s.s)), h('span', { class: 'chev show-m' }, ic('chevR')));
  const nav = h('div', { class: 'set-nav-wrap' }, [...new Set(list.map(s => s.g))].map(g => [h('div', { class: 'set-g' }, g),
    h('div', { class: 'list set-nav', style: 'margin-bottom:14px' }, list.filter(s => s.g === g).map(item))]));
  if (!cur) return [pageH('Настройки'), nav];
  const S_ = list.find(s => s.id === cur), P_ = page && (SPAGES[cur] || {})[page];
  const content = { health: setHealth, scripts: setScripts, reports: setReports, audit: setAudit, tariff: setTariff, subscription: setSubscription, problem: setProblem,
    connections: () => setConnections(P_ && page), names: setNames, web: setWeb, luxhost: () => setLux(HOSTERS[0]), turtle: () => setLux(HOSTERS[1]), notifications: () => setNotif(P_ && page), shop: setShop, summary: setSummary, checkers: setCheckers, users: setUsers, bot: setBot, look: () => setLook(P_ && page), transfer: setTransfer, routing: setRouting, upstreams: setUpstreams, migrate: setMigrate, backup: setBackup }[cur]();
  const up = P_ ? h('button', { type: 'button', class: 'back', onclick: () => go('settings/' + cur) }, ic('chevL'), S_.l) : null;
  return mobile ? [up || h('button', { type: 'button', class: 'back', onclick: () => go('settings') }, ic('chevL'), 'Настройки'), pageH(P_ ? P_[0] : S_.l), content]
    : [pageH('Настройки'), h('div', { class: 'set-grid' }, nav, h('div', { style: 'min-width:0' }, up, h('h2', { class: 'set-h' }, P_ ? P_[0] : S_.l), content))];
}
function setNames() {
  const on = !!D.st.hosts_en;
  const save = async v => { try { const r = await api('names', 'POST', { en: v }); D.st.hosts_en = r.hosts_en; if (UI.up && UI.up.form) UI.up.form.en = undefined; toast('Сохранено'); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); };
  return h('div', { style: 'max-width:640px' },
    h('div', { class: 'list', style: 'margin-bottom:12px' }, switchRow('Новые хосты — по-английски', 'Во всех ваших группах', on, save)),
    h('div', { class: 'hint', style: 'margin-bottom:12px' }, '«🇩🇪 Германия II 🔥» станет «🇩🇪 Germany II 🔥». Действует для серверов продавцов, в том числе добавленных автоматически, для новых нод и мостов. Название по-прежнему можно поправить перед добавлением.'),
    h('div', { class: 'hint' }, 'Страны, города и частые слова бот переводит, незнакомые пишет латиницей. Уже созданные хосты не меняются: серверы продавца можно переименовать в карточке его подписки.'));
}
function setUsers() {
  if (!D.users) { D.users = { loading: true }; api('users').then(r => { D.users = r; }).catch(e => { D.users = { error: e.message }; }).then(() => render(true)); }
  const U = D.users;
  if (U.loading) return h('div', { class: 'sk', style: 'height:300px' });
  if (U.error) return empty('alert', 'Не загрузилось', U.error, btn('Повторить', () => { D.users = null; render(); }, 'primary'));
  const reload = () => { D.users = null; render(); };
  const invites = U.invites.filter(i => i.state === 'active');
  return h('div', { style: 'max-width:720px' },
    h('div', { class: 'chips', style: 'margin-bottom:16px' }, btn('Пригласить', invite, 'primary', 'plus')),
    invites.length ? [h('div', { class: 'section-h' }, h('h2', null, 'Приглашения')), h('div', { class: 'list', style: 'margin-bottom:18px' }, invites.map(i => h('div', { class: 'li', style: 'flex-wrap:wrap' },
      h('div', { class: 'grow', style: 'flex:1 1 220px;min-width:0' }, h('div', { class: 't' }, i.note || 'Без заметки'), h('div', { class: 's' }, `использовано ${i.used.length} из ${i.max_uses}` + (i.expires_at ? ` · до ${new Date(i.expires_at * 1000).toLocaleDateString('ru-RU')}` : ''))),
      btn('Скопировать', () => copy(i.link, 'Ссылка'), 's', 'copy'),
      btn('Отозвать', () => confirmAct({ title: 'Отозвать приглашение?', text: 'Ссылка перестанет работать. Кто уже вошёл по ней — останется.', ok: 'Отозвать', cls: 'danger solid', icon: ['users', 'warn'],
        fn: async () => { await api('invites/' + i.id, 'DELETE'); toast('Приглашение отозвано'); reload(); } }), 's ghost'))))] : null,
    luxUsers(),
    h('div', { class: 'section-h' }, h('h2', null, 'Пользователи')),
    U.users.length ? h('div', { class: 'list' }, U.users.map(u => h('div', { class: 'li', style: 'flex-wrap:wrap' }, avatar(u, 40),
      h('div', { class: 'grow', style: 'flex:1 1 200px;min-width:0' }, h('div', { class: 't' }, u.label + (u.first_name && !u.label.includes(u.first_name) ? ` · ${u.first_name}` : '')),
        h('div', { class: 's' }, (u.groups.length ? u.groups.map(g => g.name).join(', ') : 'групп нет') + (u.blocked ? ' · заблокирован' : ''))),
      btn('Доступ', () => userAccess(u), 's ghost'),
      btn(u.blocked ? 'Разблокировать' : 'Заблокировать', () => confirmAct({ title: u.blocked ? `Разблокировать ${u.label}?` : `Заблокировать ${u.label}?`, icon: ['users', 'warn'],
        text: u.blocked ? 'Пользователь снова сможет открыть бота.' : 'Пользователь не сможет открыть бота, пока вы не разблокируете. Его группы и ноды продолжат работать.',
        ok: u.blocked ? 'Разблокировать' : 'Заблокировать', cls: u.blocked ? 'primary' : 'danger solid',
        fn: async () => { await api(`users/${u.tg_id}/block`, 'POST', { blocked: !u.blocked }); reload(); } }), 's ghost'),
      btn('Убрать', () => confirmTyped({ title: `Убрать ${u.label}?`, word: String(u.tg_id), ok: 'Убрать доступ',
        text: 'Пользователь потеряет доступ к боту. Группы, которые он создал, останутся — их видит администратор.',
        fn: async () => { await api('users/' + u.tg_id, 'DELETE'); toast(`${u.label}: доступ убран`); reload(); } }), 's danger'))))
      : empty('users', 'Пользователей нет', 'Пригласите человека — он сможет ставить ноды в свои группы со своего баланса.'));
}
function invite() {
  const v = { note: '', uses: 1, days: 7 }, err = h('div', { class: 'err', role: 'alert' });
  modal({ title: 'Пригласить пользователя', icon: ['users', 'run'], body: h('div', { class: 'form' },
    h('div', null, 'Получится ссылка на бота. Пользователь увидит только свои группы и будет платить со своего баланса Bobr Cloud.'),
    fld('Заметка для себя', h('input', { class: 'inp', placeholder: 'Например, Вася', oninput: e => { v.note = e.target.value; } })),
    h('div', { class: 'row2' }, fld('Сколько человек', h('input', { class: 'inp', inputmode: 'numeric', value: '1', oninput: e => { v.uses = +e.target.value || 1; } })),
      fld('Действует, дней', h('input', { class: 'inp', inputmode: 'numeric', value: '7', oninput: e => { v.days = +e.target.value || 0; } }), '0 — без срока')), err),
    actions: [{ l: 'Отмена' }, { l: 'Создать ссылку', cls: 'primary', fn: async (c, b) => {
      b.classList.add('busy'); err.textContent = '';
      try {
        const r = await api('invites', 'POST', v); c(); D.users = null; render();
        modal({ title: 'Ссылка готова', icon: ['check', 'run'], body: h('div', { class: 'form' }, h('div', null, 'Отправьте её человеку.'), h('div', { class: 'log', style: 'user-select:all' }, r.link)),
          actions: [{ l: 'Скопировать', cls: 'primary', fn: cc => { copy(r.link, 'Ссылка'); cc(); } }] });
      } catch (x) { err.textContent = x.message; b.classList.remove('busy'); }
    } }] });
}

/* что изменится при обновлении панели группы: разбор релизов Remnawave от её версии */
async function panelRelease(pid) {
  const body = h('div', null, h('div', { class: 'sk', style: 'height:160px' }));
  modal({ title: `Панель Remnawave ${(D.prel[pid] || {}).latest || ''}`, icon: ['up', 'run'], body });
  let r; try { r = await api(`profiles/${pid}/panel-release?report=1`); } catch (e) { body.replaceChildren(h('div', { class: 'err' }, e.message)); return; }
  const x = r.report, rel = r.rel || {};
  if (!x) { body.replaceChildren(h('div', null, r.error || 'Панель уже на последней версии.')); return; }
  const RISK = { none: ['ok', 'не затронет'], low: ['warn', 'вряд ли затронет'], high: ['bad', 'может сломать'] };
  const line = (label, risk, why) => h('div', { class: 'li' }, h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't', style: 'white-space:normal' }, label),
    why ? h('div', { class: 's', style: 'white-space:normal' }, why) : null), h('span', { class: 'st ' + RISK[risk][0], style: 'flex:none' }, RISK[risk][1]));
  body.replaceChildren(h('div', null,  // h() раскрывает вложенные списки и пропускает пустое
    h('p', { class: 'muted', style: 'margin:0 0 10px' }, `У группы ${r.current} → новая ${r.latest}` + ((rel.span || []).length > 1 ? ` · изменения за ${rel.span.length} релиза` : '')),
    x.summary ? h('p', { style: 'margin:0 0 12px' }, x.summary) : null,
    x.changes.length ? [h('b', null, 'Что поменялось' + (x.plain ? ' (из заметок релиза, на английском)' : '')),
      h('ul', { style: 'margin:6px 0 12px;padding-left:20px' }, x.changes.map(c => h('li', { style: 'margin:3px 0' }, c)))] : null,
    h('div', { class: 'list', style: 'margin-bottom:12px' },
      line('Работа этого бота', x.bot_risk, x.bot_why),
      x.api_risk ? line('Интеграции по API (боты продажи подписок и другие)', x.api_risk, x.api_why) : null,
      x.plain ? null : h('div', { class: 'li' }, h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't' }, 'Ноды'),
        x.node_why ? h('div', { class: 's', style: 'white-space:normal' }, x.node_why) : null), h('span', { class: 'st ' + (x.node_update ? 'warn' : 'ok'), style: 'flex:none' }, x.node_update ? 'обновить' : 'не обязательно'))),
    x.actions.length ? [h('b', null, 'Что сделать'), h('ol', { style: 'margin:6px 0 12px;padding-left:20px' }, x.actions.map(a => h('li', { style: 'margin:3px 0' }, a)))] : null,
    x.plain ? h('div', { class: 'muted', style: 'margin-bottom:10px' }, 'Подробный разбор на русском появится, когда администратор подключит Gemini.') : null,
    rel.url ? h('a', { href: rel.url, target: '_blank', rel: 'noopener' }, 'Заметки релиза на GitHub') : null));
}
