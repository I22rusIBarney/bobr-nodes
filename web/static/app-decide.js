'use strict';
/* «Решения»: одна очередь вопросов, на которые бот не отвечает сам — деньги, клиенты, рискованное.
   И «Минимум участия» — переключатель группы, который оставляет вам только эти вопросы. */

const DEC_IC = { rent: 'clock', reboot: 'refresh', reip: 'globe', replace: 'server', scale: 'plus', guard: 'shield', node: 'alert' };
async function decAnswer(x, yes) {
  const r = await api('decisions', 'POST', { key: x.key, yes });
  D.dec = r.items; if (!r.ok) { render(); throw new Error(r.message.replace(/^❌\s*/, '')); }
  toast(yes ? 'Готово' : 'Принято', r.message); refreshSoon();
}
function decYes(x) {
  const n = x.uuid && allNodes().find(n => n.pid === x.pid && n.uuid === x.uuid);
  if (x.can) return confirmAct({ title: x.title, icon: [DEC_IC[x.kind], 'run'], ok: x.yes, text: [x.price ? `Цена: ${x.price}.` : '', x.risk ? `Риск: ${x.risk}.` : ''], fn: () => decAnswer(x, true) });
  if (x.kind === 'scale') { const a = (D.scale || []).find(a => a.tok === x.tok); return a ? scaleNode(a) : toast('Загружаю', 'Попробуйте через минуту', 'info'); }
  if (x.kind === 'guard') return go(`guard/${x.pid}/${x.user}`);
  if (!n) return go('nodes');
  return x.kind === 'replace' ? replaceNode(n, true) : go('node/' + n.id);
}
function decCard(x) {
  const line = (k, v) => v ? h('div', { style: 'margin-top:6px' }, h('span', { class: 'muted' }, k + ': '), v) : null;
  return h('div', { class: 'sheet', style: 'padding:16px;margin-bottom:12px' },
    h('div', { style: 'display:flex;gap:12px;align-items:flex-start' }, h('div', { class: 'attn-ic ' + (x.kind === 'node' ? 'bad' : 'warn') }, ic(DEC_IC[x.kind] || 'alert')),
      h('div', { style: 'min-width:0;flex:1;overflow-wrap:anywhere' }, h('b', null, x.title), h('div', { class: 'muted', style: 'margin-top:4px' }, x.what), line('Цена', x.price), line('Риск', x.risk),
        h('div', { class: 'faint', style: 'margin-top:6px;font-size:13px' }, [x.group, x.at ? ago(x.at * 1000) : ''].filter(Boolean).join(' · ')))),
    h('div', { class: 'chips', style: 'margin-top:14px' }, btn(x.yes, () => decYes(x), 'primary s'), btn(x.no, e => busyBtn(e, () => decAnswer(x, false).catch(err => toast('Не получилось', err.message, 'bad'))), 's')));
}
function vDecisions() {
  if (!D.dec) { D.dec = undefined; api('decisions').then(r => { D.dec = r.items || []; render(true); }).catch(() => {}); return [pageH('Решения'), h('div', { class: 'sk', style: 'height:200px' })]; }
  return [pageH('Решения', D.dec.length ? 'Стоит денег, касается клиента или может что-то сломать. Без вашего ответа бот этого не сделает.' : ''),
    h('div', { style: 'max-width:760px' }, D.dec.length ? D.dec.map(decCard) : empty('check', 'Решать нечего', 'Появится вопрос — бот пришлёт его в Telegram и положит сюда.'))];
}

/* переключатель группы */
function calmSection(g, st) {
  const c = st.a.calm; if (!c) return null;
  const turn = async v => { const r = await api(`profiles/${g.id}/calm`, 'POST', { on: v }); delete GD['a' + g.id]; D.np = null; toast(r.on ? 'Включено' : 'Вернул прежние настройки'); loadAll(true); render(); };
  const list = (t, xs) => h('div', { style: 'margin-top:12px' }, h('b', null, t), h('ul', { style: 'margin:6px 0 0;padding-left:18px' }, xs.map(x => h('li', { style: 'margin:3px 0' }, x))));
  const flip = v => { render(); confirmAct(v ? { title: 'Включить «Минимум участия»?', icon: ['zap', 'run'], ok: 'Включить', fn: () => turn(true),
      text: 'Настройки группы изменятся: починка, обновления, слежение и Страж включатся. Выключите — вернутся прежние. Для вас включатся спокойный режим уведомлений и утренняя сводка.' }
    : { title: 'Выключить «Минимум участия»?', icon: ['zap', 'warn'], ok: 'Выключить', fn: () => turn(false), text: 'Вернутся настройки, которые были до включения. То, что вы меняли после, останется.' }); };
  return h('div', { style: 'margin-bottom:22px' }, h('div', { class: 'list', style: 'margin-bottom:10px' },
      switchRow('Минимум участия', 'Бот делает сам всё, что можно откатить. Деньги, клиенты и рискованное — только после вашего ответа', c.on, flip)),
    h('details', { class: 'more-opts' }, h('summary', null, 'Что бот делает сам, а о чём спросит'), list('Сам', c.self), list('Спросит', c.ask)),
    (c.changed || []).length ? h('div', { class: 'muted', style: 'margin-top:8px' }, `Вы изменили отдельно: ${c.changed.join(', ')}.`) : null);
}

/* живая аватарка бота: два ролика, бот меняет их сам */
function avatarLive() {
  if (!D.av) { D.av = { loading: true }; api('avatar-live').then(r => { D.av = r; }).catch(e => { D.av = { error: e.message }; }).then(() => render(true)); }
  const A = D.av; if (A.loading || A.error) return null;
  const save = async (patch, msg) => { try { D.av = await api('avatar-live', 'POST', patch); toast(msg || 'Сохранено'); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); };
  const pick = kind => { const f = h('input', { type: 'file', accept: 'video/mp4,.mp4' }); f.onchange = async () => { if (!f.files[0]) return;
    if (f.files[0].size > 2 * 1024 * 1024) return toast('Ролик слишком большой', 'Telegram принимает до 2 МБ', 'bad');
    toast('Загружаю', '', 'info');
    try { const r = await fetch('/api/avatar-live/' + kind, { method: 'PUT', body: f.files[0], headers: { 'Content-Type': 'video/mp4', ...AUTH() } }), j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error || j.detail || 'Ошибка ' + r.status); D.av = j; toast('Загружено'); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); }; f.click(); };
  const clip = kind => { const c = A.clips[kind];
    const v = c.has ? h('video', { src: `/media/avatar/${kind}?v=${c.ver || 0}#t=${c.frame || 0.001}`, muted: '', playsinline: '', preload: 'auto', style: 'width:88px;height:88px;border-radius:50%;object-fit:cover;flex:none;background:var(--rule)' })
      : h('div', { class: 'attn-ic', style: 'width:88px;height:88px;border-radius:50%;flex:none;background:var(--rule)' }, ic(kind === 'ok' ? 'check' : 'alert'));
    return h('div', { style: 'display:flex;gap:14px;align-items:center;flex-wrap:wrap' }, v, h('div', { style: 'flex:1 1 180px;min-width:0' }, h('b', null, c.title), A.now === kind ? h('span', { class: 'st ok', style: 'margin-left:8px' }, 'стоит сейчас') : null,
      c.has ? fld('Неподвижный кадр', h('input', { type: 'range', min: '0', max: String(c.sec), step: '0.1', value: String(c.frame || 0), 'aria-label': 'Кадр: ' + c.title, style: 'width:100%;accent-color:var(--btn)', oninput: e => { v.currentTime = +e.target.value; }, onchange: e => save({ frame: { [kind]: +e.target.value } }, 'Кадр выбран') })) : null,
      h('div', { class: 'chips', style: 'margin-top:8px' }, btn(c.has ? 'Заменить' : 'Загрузить MP4', () => pick(kind), c.has ? 's' : 'primary s'), c.has ? btn('Поставить', e => busyBtn(e, () => save({ show: kind }, 'Аватарка сменилась')), 's') : null))); };
  return [h('div', { class: 'section-h' }, h('h2', null, 'Живая аватарка')),
    h('div', { class: 'list', style: 'margin-bottom:10px' }, switchRow('Показывать состояние', 'Упала нода или замолчала панель — аватарка бота меняется на «Аварию», через 10 спокойных минут возвращается. Она одна на всех, кто пользуется ботом, поэтому смотрит на группы администраторов', A.on, v => { render(); save({ on: v }); })),
    h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:18px' }, clip('ok'), clip('alert'),
      A.on && A.why.length ? h('div', { class: 'muted' }, 'Сейчас авария: ' + A.why.join(', ')) : A.back ? h('div', { class: 'muted' }, `Аварии нет. «Всё работает» вернётся примерно через ${pl(A.back, 'минуту', 'минуты', 'минут')}.`) : null, A.err ? h('div', { class: 'err' }, 'Telegram не принял: ' + A.err + (A.retry ? `. Повторю в ${clock(A.retry * 1000)}` : '')) : null,
      h('div', { class: 'hint' }, 'Квадратный MP4 до 10 секунд и 2 МБ. Неподвижный кадр виден там, где Telegram не проигрывает ролик.'))];
}

/* фирменные эмодзи в сообщениях бота: набор загружает сам бот, рисунки подставляются при отправке */
function emojiPack() {
  const load = () => api('emoji').then(r => { D.emo = r; }).catch(e => { D.emo = { error: e.message }; }).then(() => { render(true); if (D.emo.running) setTimeout(load, 2000); });
  if (!D.emo) { D.emo = { loading: true }; load(); }
  const E = D.emo; if (E.loading || E.error) return null;
  const save = (body, msg) => e => busyBtn(e, async () => { try { D.emo = await api('emoji', 'POST', body); if (msg) toast(msg); if (D.emo.running) setTimeout(load, 1500); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); });
  const beavers = E.items.slice(60).concat(E.items.slice(0, 8)), ready = E.ready === E.total;
  const state = E.running ? `Загружаю: ${E.done} из ${E.total}` : E.error || (!ready ? 'Бот создаст набор в Telegram от вашего имени — это займёт около минуты — и пришлёт пробное сообщение. Набор увидит любой, у кого есть ссылка.'
    : E.text && E.buttons ? 'Работают в сообщениях и на кнопках.' : E.text ? 'Работают в сообщениях. На кнопках Telegram их не показал — там обычные.'
      : 'Telegram не показал их в пробном сообщении, поэтому бот шлёт обычные. Нужен Telegram Premium у владельца бота — того, кто создал его в BotFather.');
  return [h('div', { class: 'section-h' }, h('h2', null, 'Фирменные эмодзи')),
    h('div', { class: 'sheet', style: 'padding:16px;margin-bottom:18px' },
      h('div', { 'aria-hidden': 'true', style: 'display:grid;grid-template-columns:repeat(auto-fill,minmax(40px,1fr));gap:8px;margin-bottom:12px' }, beavers.map(i => h('img', { src: '/media/emoji/' + i.file, alt: '', width: '40', height: '40', loading: 'lazy' }))),
      h('p', { class: E.error && !E.running ? 'err' : 'muted', role: 'status', style: 'margin:0 0 12px' }, state),
      h('div', { class: 'chips', style: 'margin:0' },
        !ready ? btn(E.ready || E.error ? 'Загрузить ещё раз' : 'Загрузить набор', save({ upload: true }), 'primary s' + (E.running ? ' busy' : '')) : btn('Проверить снова', save({ check: true }, 'Пробное сообщение отправлено'), 's', 'refresh'),
        E.link ? btn('Открыть набор', () => openExternal(E.link), 's') : null)),
    ready ? h('div', { class: 'list', style: 'margin:-6px 0 18px' }, switchRow('Показывать в сообщениях', 'Выключите — бот вернётся к обычным эмодзи', E.on, v => { api('emoji', 'POST', { on: v }).then(r => { D.emo = r; }).catch(x => toast('Не получилось', x.message, 'bad')).then(() => render()); })) : null];
}

/* группа «в фоне»: у каждого человека своя отметка */
function groupBg(g) {
  const turn = v => api(`profiles/${g.id}/background`, 'POST', { on: v }).then(r => { D.st.bg = r.bg; D.av = null; api('decisions').then(q => { D.dec = q.items || []; render(true); }).catch(() => {}); toast(v ? 'Группа в фоне' : 'Группа снова на виду'); }).catch(x => toast('Не получилось', x.message, 'bad')).then(() => render());
  return h('div', { class: 'list', style: 'max-width:760px;margin-bottom:22px' }, switchRow('Держать в фоне', 'Сообщения о группе не приходят в Telegram, даже об аварии и конце аренды: они остаются в колокольчике, а вопросы — в «Решениях». На цвет панели, аватарку, кнопку в чате и сводку она не влияет. Починка и обновления работают как прежде', inBg(g.id), turn));
}

/* бот продаж: аватарки по временам года */
const SHOP = { token: '' };
const NY_M = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'];
/* любую картинку — в квадратный JPG: Telegram берёт статичную аватарку только так */
async function toSquareJpg(file) {   // через data:, а не blob: — страница разрешает только такие картинки
  const url = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = () => no(new Error('Не прочитал файл')); r.readAsDataURL(file); });
  const im = await new Promise((ok, no) => { const i = new Image(); i.onload = () => ok(i); i.onerror = () => no(new Error('Не открыл картинку: подойдут JPG, PNG или WebP')); i.src = url; });
  const s = Math.min(im.naturalWidth, im.naturalHeight), n = Math.min(1024, Math.max(320, s)), c = h('canvas', { width: String(n), height: String(n) }), x = c.getContext('2d');
  x.fillStyle = '#fff'; x.fillRect(0, 0, n, n);
  x.drawImage(im, (im.naturalWidth - s) / 2, (im.naturalHeight - s) / 2, s, s, 0, 0, n, n);
  return new Promise((ok, no) => c.toBlob(b => b ? ok(b) : no(new Error('Не получилось подготовить картинку')), 'image/jpeg', .92));
}
function setShop() {
  if (!D.shop) { D.shop = { loading: true }; api('shop-bot').then(r => { D.shop = r; }).catch(e => { D.shop = { error: e.message }; }).then(() => render(true)); }
  const S = D.shop;
  if (S.loading) return h('div', { class: 'sk', style: 'height:300px' });
  if (S.error) return empty('alert', 'Не загрузилось', S.error, btn('Повторить', () => { D.shop = null; render(); }, 'primary'));
  const save = async (patch, msg) => { try { D.shop = await api('shop-bot', 'POST', { ...patch, ...('on' in patch || 'ny' in patch || 'token' in patch ? { tz: tzNow() } : {}) }); toast(msg || 'Сохранено'); return true; } catch (x) { toast('Не получилось', x.message, 'bad'); } finally { render(); } };
  const sheet = (...k) => h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:18px' }, ...k);
  if (!S.token) return h('div', { style: 'max-width:680px' }, sheet(h('b', { style: 'font-size:15px' }, 'Подключите бота'),
    fld('Токен бота продаж', h('input', { class: 'inp mono', type: 'password', autocomplete: 'off', 'data-k': 'shop-token', placeholder: '123456789:AAE…', value: SHOP.token, oninput: e => { SHOP.token = e.target.value; } }),
      'Из @BotFather. BobrNet с ним только узнаёт имя бота и меняет аватарку: сообщения не читает и не отправляет, самому боту это не мешает.'),
    h('div', null, btn('Подключить', e => busyBtn(e, async () => { if (await save({ token: SHOP.token }, 'Бот подключён')) SHOP.token = ''; }), 'primary'))));
  const pick = id => { const f = h('input', { type: 'file', accept: 'image/jpeg,image/png,image/webp,video/mp4,.mp4' }); f.onchange = async () => { let x = f.files[0]; if (!x) return; toast('Загружаю', '', 'info');
    try { if (!/mp4/.test(x.type + x.name)) x = await toSquareJpg(x);
      const r = await fetch('/api/shop-bot/' + id, { method: 'PUT', body: x, headers: { 'Content-Type': x.type || 'video/mp4', ...AUTH() } }), j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error || j.detail || 'Ошибка ' + r.status); D.shop = j; toast('Загружено'); } catch (e) { toast('Не получилось', e.message, 'bad'); } render(); }; f.click(); };
  const face = c => { const st = 'width:72px;height:72px;border-radius:50%;object-fit:cover;flex:none;background:var(--rule)', src = '/media/shop/' + c.file;
    return !c.has ? h('div', { style: st }) : c.ext === 'mp4' ? h('video', { src: src + '#t=0.001', muted: '', playsinline: '', preload: 'auto', style: st }) : h('img', { src, alt: '', style: st }); };
  const slot = c => h('div', { style: 'display:flex;gap:14px;align-items:center' }, face(c), h('div', { style: 'flex:1;min-width:0' },
    h('b', null, c.title), S.now === c.id ? h('span', { class: 'st ok', style: 'margin-left:8px' }, 'стоит сейчас') : S.cal === c.id ? h('span', { class: 'st warn', style: 'margin-left:8px' }, 'по календарю') : null,
    c.id === 'base' ? h('div', { class: 'hint' }, 'Когда для сезона картинки нет') : null,
    h('div', { class: 'chips', style: 'margin-top:8px' }, btn(c.has ? 'Заменить' : 'Загрузить', () => pick(c.id), c.has ? 's' : 'primary s'), c.has ? btn('Поставить', e => busyBtn(e, () => save({ show: c.id }, 'Аватарка сменилась')), 's') : null, c.has ? btn('Убрать', () => save({ remove: c.id }, 'Убрал'), 's ghost') : null)));
  const date = i => { const [m, d] = S.ny[i].split('-').map(Number), set = (mm, dd) => { const max = new Date(2024, mm, 0).getDate(), ny = [...S.ny]; ny[i] = String(mm).padStart(2, '0') + '-' + String(Math.min(dd, max)).padStart(2, '0'); save({ ny }); };
    return h('div', { class: 'chips' }, h('select', { class: 'sel', 'aria-label': 'День', onchange: e => set(m, +e.target.value) }, Array.from({ length: new Date(2024, m, 0).getDate() }, (_, k) => h('option', { value: String(k + 1), selected: k + 1 === d || null }, String(k + 1)))),
      h('select', { class: 'sel', 'aria-label': 'Месяц', onchange: e => set(+e.target.value, d) }, NY_M.map((x, k) => h('option', { value: String(k + 1), selected: k + 1 === m || null }, x)))); };
  return h('div', { style: 'max-width:680px' },
    h('div', { class: 'list', style: 'margin-bottom:10px' }, dangerRow('grid', S.name || 'Бот', S.username ? '@' + S.username : 'подключён', btn('Отключить', () => confirmAct({ title: 'Отключить бота?', icon: ['grid', 'warn'], ok: 'Отключить', text: 'BobrNet забудет его токен и перестанет менять аватарку. Нынешняя останется, картинки сохранятся.', fn: async () => { D.shop = await api('shop-bot', 'POST', { forget: true }); render(); } }), 's'))),
    h('div', { class: 'list', style: 'margin-bottom:18px' }, switchRow('Менять по временам года', 'В первый день сезона. Летом — летняя, осенью — осенняя и так далее', S.on, v => { render(); save({ on: v }); }),
      switchRow('Новогодняя', 'В праздники — отдельная, потом снова зимняя', S.ny_on, v => { render(); save({ ny_on: v }); })),
    S.err ? h('div', { class: 'err', role: 'alert', style: 'margin-bottom:12px' }, 'Telegram не принял: ' + S.err + '. Повторю в течение часа') : null,
    S.on && !S.use ? h('div', { class: 'muted', style: 'margin-bottom:12px' }, 'На сейчас картинки нет — аватарка остаётся прежней.') : null,
    sheet(...S.slots.map(slot), h('div', { class: 'hint' }, 'Картинка JPG, PNG или WebP — обрежу до квадрата сам. Или квадратный ролик MP4 до 10 секунд и 2 МБ.')),
    S.ny_on ? sheet(h('div', { class: 'row2' }, fld('Новогодняя с', date(0)), fld('по', date(1)))) : null);
}
