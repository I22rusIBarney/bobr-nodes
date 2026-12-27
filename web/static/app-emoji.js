'use strict';
/* Фирменные эмодзи и стикеры: наборы (загрузка в Telegram, проверка, экспорт) и каталог с карточкой. Что в наборах — решает бот (emoji_pack.py). */
const EM = { q: '', cat: '', full: {} };
const emSrc = (p, i, q = '') => `/media/emoji/${p}/${i.file}${q}`;
const emPk = id => ((D.emo && D.emo.packs) || []).find(p => p.id === id) || {};
const emSt = P => P.kind === 'stickers';
const emImg = (p, i, size, big) => h('img', { src: emSrc(p, i, emSt(emPk(p)) && !big ? '?s' : ''), alt: '', width: String(size), height: String(size), loading: 'lazy', decoding: 'async', draggable: 'false' });
const emHas = (P, i) => P.ready === P.total || !P.ready || i.id;
function emLoad(poll) {
  return api('emoji').then(r => { D.emo = r; }, e => { D.emo = { error: e.message, packs: (D.emo && D.emo.packs) || [] }; }).then(() => {
    const run = (D.emo.packs || []).some(p => p.running);
    if (poll && !run) EM.full = {};     // загрузка кончилась — в каталоге появились ID
    render(true); if (run) setTimeout(() => emLoad(true), 2000); });
}
async function emDo(id, body, e) {
  const run = async () => { try {
    const r = await api('emoji/' + id, 'POST', body); D.emo.packs = D.emo.packs.map(p => p.id === id ? r : p); delete EM.full[id];
    if (r.message) toast(r.message); if (r.running) setTimeout(() => emLoad(true), 1500);
  } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); };
  return e ? busyBtn(e, run) : run();
}
function emState(P) {
  if (P.running) return `Загружаю: ${P.done} из ${P.total}. Можно закрыть страницу, загрузка продолжится.`;
  if (P.error) return P.error;
  if (P.lost) return 'Набора больше нет в Telegram: его удалили. Можно создать заново, но у рисунков будут новые ID.';
  if (!P.ready) return (P.by ? `Набор создаст ${P.by}: имя бота видно в ссылке. Сначала откройте его в Telegram и нажмите «Старт».` : 'Бот создаст набор в Telegram от вашего имени, это займёт минуту-две.' + (P.public ? ' Имя этого бота клиенты увидят в ссылке. Чтобы было имя бота продаж, подключите его в «Настройки» → «Бот продаж».' : '')) + ' Набор увидит любой, у кого есть ссылка.';
  if (P.ready < P.total) return `Не хватает ${P.total - P.ready}. Бот дополнит тот же набор: ссылка и прежние ID сохранятся.`;
  if (emSt(P)) return 'Готов. Откройте набор, добавьте себе и отправляйте стикеры в чатах. Сам бот их никому не шлёт.';
  if (!P.send) return 'Готов. Откройте набор, добавьте себе и выбирайте эмодзи в панели Telegram. В сообщения о нодах бот его не вставляет.';
  return P.text && P.buttons ? 'Работают в сообщениях и на кнопках.' : P.text ? 'Работают в сообщениях. На кнопках Telegram их не показал — там обычные.'
    : 'Telegram не показал их в пробном сообщении, поэтому бот шлёт обычные. Нужен Telegram Premium у владельца бота — того, кто создал его в BotFather.';
}
function emojiPack() {
  if (!D.emo) { D.emo = { loading: true }; emLoad(true); }
  const E = D.emo; if (E.loading) return null;
  if (!E.packs.length) return E.error ? empty('alert', 'Эмодзи не загрузились', E.error, btn('Повторить', () => { D.emo = null; render(); }, 'primary')) : null;
  return [h('div', { class: 'section-h' }, h('h2', null, 'Эмодзи и стикеры')), E.packs.map(emojiCard)];
}
function emojiCard(P) {
  const full = P.ready === P.total, busy = P.running ? ' busy' : '';
  const more = P.ready ? h('details', { class: 'em-more' }, h('summary', null, 'Ещё'), h('div', { class: 'chips' },
    btn('Проверить', e => emDo(P.id, { do: 'check' }, e), 's' + busy, 'refresh'), btn('Сверить с Telegram', e => emDo(P.id, { do: 'sync' }, e), 's' + busy),
    emSt(P) ? null : btn('JSON с ID', e => emDo(P.id, { do: 'export' }, e), 's' + busy, 'code')),
    P.by ? h('div', { class: 'hint' }, `Создан ботом ${P.by}. Пробное сообщение приходит в чат с ним.`) : null,
    P.synced ? h('div', { class: 'hint' }, 'Последняя сверка: ' + ago(P.synced * 1000)) : null) : null;
  return h('div', { class: 'sheet em-pack' },
    h('div', { class: 'em-h' }, h('div', { style: 'min-width:0;flex:1' }, h('b', null, P.name), h('div', { class: 'muted' }, P.about)),
      h('span', { class: 'st ' + (P.lost ? 'bad' : full ? 'ok' : P.ready ? 'warn' : '') }, `${P.ready} из ${P.total}`)),
    h('div', { class: 'em-some' + (emSt(P) ? ' big' : ''), 'aria-hidden': 'true' }, P.some.map(i => emImg(P.id, i, emSt(P) ? 64 : 36))),
    h('p', { class: P.error && !P.running ? 'err' : 'muted', role: 'status' }, emState(P)),
    h('div', { class: 'chips' },
      P.lost ? btn('Создать заново', () => confirmAct({ title: `Создать ${P.name} заново?`, icon: ['alert', 'warn'], ok: 'Создать', text: 'Прежнего набора в Telegram нет. Бот создаст новый, ID всех рисунков поменяются: сохранённые где-то ещё старые ID работать не будут.', fn: () => emDo(P.id, { do: 'fresh' }) }), 'primary s' + busy)
        : !full ? btn(P.ready ? `Дозагрузить ${P.total - P.ready}` : 'Загрузить набор', e => emDo(P.id, { do: 'upload' }, e), 'primary s' + busy) : null,
      btn('Каталог', () => go('emoji/' + P.id), 's', 'grid'),
      P.link ? [btn('Открыть набор', () => openExternal(P.link), 's'), btn('Скопировать ссылку', () => copy(P.link, 'Адрес набора'), 's')] : null),
    P.move ? h('div', { class: 'notice', style: 'margin-top:12px;background:var(--warn-soft)' }, h('div', { class: 'grow' }, h('div', { style: 'margin-bottom:10px' }, 'В ссылке на набор клиенты видят имя бота для нод. Можно создать такой же от бота продаж.'),
      btn('Создать от бота продаж', () => confirmAct({ title: `Создать ${P.name} от бота продаж?`, icon: ['alert', 'warn'], ok: 'Создать', text: 'Появится новый набор с новой ссылкой и новыми ID. Прежний останется в Telegram, удалить его можно через @Stickers.', fn: () => emDo(P.id, { do: 'fresh' }) }), 's' + busy))) : null,
    more,
    P.send && P.ready ? switchRow('Показывать в сообщениях', 'Выключите — бот вернётся к обычным эмодзи', P.on, v => emDo(P.id, { on: v })) : null);
}

/* ── каталог ── */
function vEmoji(id) {
  const back = h('button', { type: 'button', class: 'back', onclick: () => go('settings/look') }, ic('chevL'), 'Интерфейс и тема');
  if (!isAdmin()) return [back, empty('shieldX', 'Нет доступа', 'Каталог открывает администратор.')];
  if (!D.emo) { D.emo = { loading: true }; emLoad(true); }
  const packs = D.emo.packs || [], cur = packs.find(p => p.id === id) || packs[0], pid = cur && cur.id;
  if (pid && !EM.full[pid]) { EM.full[pid] = { loading: true };
    api('emoji/' + pid).then(r => { EM.full[pid] = r; }, e => { EM.full[pid] = { error: e.message }; }).then(() => render(true)); }
  const F = pid ? EM.full[pid] : D.emo, st = cur && emSt(cur), H = pageH(st ? 'Стикеры' : 'Эмодзи');
  const tabs = packs.length > 1 ? seg(packs.map(p => ({ v: p.id, l: p.name, n: p.total })), pid, v => { EM.cat = ''; go('emoji/' + v); }, 'Набор') : null;
  if (F.error) return [back, H, tabs, empty('alert', 'Не загрузилось', F.error, btn('Повторить', () => { EM.full = {}; D.emo = null; render(); }, 'primary'))];
  if (F.loading || !F.items) return [back, H, tabs, skeleton()];
  const cats = [...new Set(F.items.map(i => i.cat))], low = s => s.toLowerCase().replace(/ё/g, 'е'), q = low(EM.q.trim());
  const hit = F.items.filter(i => (!EM.cat || q || i.cat === EM.cat) && (!q || low([i.name, i.key, i.use, i.emoji, i.cat, ...(i.words || []), ...(i.more || [])].join(' ')).includes(q)));
  const cell = i => h('button', { type: 'button', class: 'em-c' + (emHas(F, i) ? '' : ' off'), 'data-k': 'em-' + i.key, onclick: () => emCard(F, i), title: i.name }, emImg(pid, i, st ? 96 : 48), h('span', null, i.name));
  return [back, H, h('div', { class: 'em-top' }, tabs,
    h('input', { class: 'inp', type: 'search', 'data-k': 'em-q', placeholder: st ? 'Фраза, слово или эмодзи' : 'Название или ключ', 'aria-label': st ? 'Найти стикер' : 'Найти эмодзи', value: EM.q, oninput: e => { EM.q = e.target.value; render(); } }),
    q ? null : h('div', { class: 'chips em-cats', 'data-keep': 'em-cats' }, ['', ...cats].map(c => h('button', { type: 'button', class: 'chip', 'aria-pressed': String(EM.cat === c), onclick: () => { EM.cat = c; render(); } }, c || 'Все')))),
    F.ready < F.total ? h('p', { class: 'muted' }, F.ready ? `Бледные ещё не загружены в Telegram: ${F.total - F.ready}.` : st ? 'Набор ещё не загружен в Telegram.' : 'Набор ещё не загружен в Telegram, поэтому ID пока нет.') : null,
    !hit.length ? empty('search', 'Ничего не нашлось', st ? 'Попробуйте другое слово, например «скидка».' : 'Попробуйте другое слово или ключ, например node_up.')
      : (q || EM.cat ? [q ? `Нашлось: ${hit.length}` : EM.cat] : cats).map(c => h('section', null, h('h3', { class: 'em-cat' }, c), h('div', { class: 'em-grid' + (st ? ' big' : '') }, (q || EM.cat ? hit : hit.filter(i => i.cat === c)).map(cell))))];
}
function emCard(P, i) {
  const html = i.id ? `<tg-emoji emoji-id="${i.id}">${i.emoji}</tg-emoji>` : '';
  const row = (l, v, what) => h('button', { type: 'button', class: 'li', disabled: !v, onclick: () => copy(v, what) }, h('div', { class: 'grow' }, h('div', { class: 's' }, l), h('div', { class: 't em-v' }, v || 'появится после загрузки в Telegram')), v ? ic('copy') : null);
  const save = png => { const url = new URL(emSrc(P.id, i, png ? '?png&dl' : '?dl'), location.href).href, name = `${P.name}-${png ? i.file.replace('.webp', '.png') : i.file}`;
    try { if (tg && tg.downloadFile && tg.isVersionAtLeast('8.0')) return tg.downloadFile({ url, file_name: name }); } catch (e) { /* старый клиент */ }
    if (typeof WEB === 'undefined' || !WEB) return openExternal(url);
    const a = h('a', { href: url, download: name }); document.body.append(a); a.click(); a.remove(); };
  if (emSt(P)) return modal({ title: i.name, body: h('div', { class: 'em-card' },
    h('div', { class: 'em-one' }, emImg(P.id, i, 220, true)), h('p', null, i.use), h('p', { class: 'muted' }, `${P.name} · ${i.cat}`),
    h('div', { class: 'list' }, row('Ключ', i.key, 'Ключ'), row('Эмодзи', [i.emoji, ...i.more].join(' '), 'Эмодзи'), row('Находится по словам', i.words.join(', '), 'Слова')),
    h('div', { class: 'chips' }, btn('Скачать WebP', () => save(false), 's'))) });
  modal({ title: i.name, body: h('div', { class: 'em-card' },
    h('div', { class: 'em-big' }, h('div', null, emImg(P.id, i, 100)), h('div', { style: 'min-width:0' }, h('div', null, i.use), h('div', { class: 'muted' }, `${P.name} · ${i.cat}`))),
    h('div', { class: 'list' }, row('Custom Emoji ID', i.id, 'ID'), row('HTML для Bot API', html, 'HTML-код'), row('Ключ', i.key, 'Ключ'), row('Обычный эмодзи', i.emoji, 'Эмодзи')),
    h('div', { class: 'chips' }, btn('Скачать PNG', () => save(true), 's'), btn('Скачать WebP', () => save(false), 's'))) });
}
