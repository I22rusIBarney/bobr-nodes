'use strict';
/* Набор «Россия напрямую»: на какие шаблоны и подписки наложить, свои сайты, «куда пойдёт сайт» и защита самих нод. */

const RS = {};                       // группа → {d, f — правки, err, site, ans}
const RS_L = { direct: ['Напрямую', 'мимо VPN: сайт видит настоящий IP клиента'], proxy: ['Через VPN', 'даже если сайт в наборе идёт напрямую'], block: ['Заблокировать', 'не откроется совсем'] };
const RS_TO = { direct: ['напрямую', 'ok'], proxy: ['через VPN', 'run'], block: ['заблокирован', 'bad'] };
const rsForm = d => ({ tpls: new Set(d.tpls), sellers: d.sellers, mihomo: d.mihomo, apple: d.apple, direct: rsText(d.direct), proxy: rsText(d.proxy), block: rsText(d.block) });
const rsText = l => l.map(x => x.replace(/^domain:/, '')).join('\n');
const rsBody = f => ({ tpls: [...f.tpls], sellers: f.sellers, mihomo: f.mihomo, apple: f.apple, direct: f.direct, proxy: f.proxy, block: f.block });
const rsKey = f => JSON.stringify({ ...rsBody(f), tpls: [...f.tpls].sort() });

function routingSet(pid) {
  const S = RS[pid] || (RS[pid] = {});
  // свежий ответ не стирает то, что человек уже успел поменять в форме
  const put = d => { const mine = S.d && S.f && rsKey(S.f) !== rsKey(rsForm(S.d)); S.d = d; if (!mine) S.f = rsForm(d); S.err = ''; render(true); };
  const load = () => { S.loading = true; apiHot(`profiles/${pid}/routing`, put).catch(e => { S.err = e.message; }).then(() => { S.loading = false; render(true); }); };
  if (!S.d && !S.err && !S.loading) load();
  if (!S.d) return S.err ? empty('alert', 'Не загрузилось', S.err, btn('Повторить', () => { S.err = ''; render(); }, 'primary')) : sk(220);
  const d = S.d, f = S.f, changed = rsKey(f) !== rsKey(rsForm(d)), on = d.tpls.length || d.sellers || d.mihomo;
  const fit = d.templates.filter(t => !t.why), off = d.templates.filter(t => t.why);
  const own = ['direct', 'proxy', 'block'].reduce((n, k) => n + f[k].split(/[\s,;]+/).filter(Boolean).length, 0);
  const hostsOf = t => t.hosts.length ? (t.hosts.slice(0, 3).join(', ') + (t.hosts.length > 3 ? ` и ещё ${t.hosts.length - 3}` : '')) : 'хосты без своего шаблона или никто';
  const save = () => {
    const add = [...f.tpls].filter(u => !d.tpls.includes(u)).length, del = d.tpls.filter(u => !f.tpls.has(u)).length;
    const parts = [f.tpls.size ? `Правила и DNS набора — на ${pl(f.tpls.size, 'шаблоне', 'шаблонах', 'шаблонах')}.` : '', del ? `С ${pl(del, 'шаблона', 'шаблонов', 'шаблонов')} набор снимется, вернутся прежние правила.` : '',
      f.sellers ? 'Подписки продавцов бот перечитает и наложит набор на их серверы.' : d.sellers ? 'Серверам продавцов вернутся их правила.' : ''];
    confirmAct({ title: 'Применить роутинг?', icon: ['route', 'run'], ok: 'Применить', text: [...parts, 'Серверы и балансировщики не меняются. Клиенты получат правила, когда приложение обновит подписку.'].filter(Boolean).join(' '),
      fn: async () => { const r = await api(`profiles/${pid}/routing`, 'POST', rsBody(f)); S.d = null; render();
        toast('Роутинг применён', [r.on ? `обновлено шаблонов: ${r.on}` : '', r.off ? `прежние правила возвращены: ${r.off}` : '', r.sellers_refresh ? 'серверы продавцов обновляются' : ''].filter(Boolean).join(', ') || 'Менять было нечего'); } });
  };
  const where = async () => { const site = (S.site || '').trim(); if (!site) return;
    try { S.ans = await api(`profiles/${pid}/routing/where`, 'POST', { site, direct: f.direct, proxy: f.proxy, block: f.block, apple: f.apple }); } catch (e) { S.ans = { err: e.message }; } render(); };
  const A = S.ans, T = A && RS_TO[A.to];
  const area = k => fld(RS_L[k][0], h('textarea', { class: 'inp mono', 'data-k': 'rs' + k, rows: 3, spellcheck: 'false', autocapitalize: 'none', placeholder: 'example.com', oninput: e => { f[k] = e.target.value; S.ans = null; }, onchange: () => render() }, f[k]), RS_L[k][1]);
  return [h('div', { class: 'section-h' }, h('h2', null, 'Россия напрямую'), h('span', { class: 'st ' + (on ? 'ok' : '') }, on ? 'включён' : 'выключен')),
    h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:14px' },
      h('div', null, 'Российские сайты и проверки IP идут мимо VPN, остальное — через ноду. Российские сервисы не видят IP ноды, и её реже блокируют.'),
      h('div', { class: 'hint', style: 'margin:0' }, 'Меняются только правила и DNS. Работает в приложениях, которые получают конфиг Xray: Happ, Incy, UxWay. Для остальных есть защита на самой ноде — ниже.'),
      fit.length ? h('div', { class: 'fld' }, h('label', null, 'Ваши шаблоны'), h('div', { class: 'list', style: 'max-height:280px;overflow:auto' }, fit.map(t => h('label', { class: 'li', style: 'cursor:pointer' },
        h('input', { type: 'checkbox', class: 'cb', checked: f.tpls.has(t.uuid), 'aria-label': t.name, onchange: e => { e.target.checked ? f.tpls.add(t.uuid) : f.tpls.delete(t.uuid); render(); } }),
        h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't', style: 'overflow-wrap:anywhere' }, t.name), h('div', { class: 's', style: 'white-space:normal;overflow-wrap:anywhere' }, hostsOf(t))))))) : h('div', { class: 'muted' }, 'В панели нет подходящих Xray JSON-шаблонов.'),
      off.length ? h('details', null, h('summary', { class: 'muted' }, 'Не подходят: ' + off.length), h('div', { class: 'hint' }, off.map(t => h('div', null, `${t.name} — ${t.why}`)))) : null,
      switchRow('Серверы продавцов', d.seller_hosts ? `Накладывать набор при каждом обновлении подписки. Сейчас хостов: ${d.seller_hosts}` : 'Подписок продавцов в группе нет', f.sellers, v => { f.sellers = v; render(); }),
      switchRow('Ссылка для Mihomo', d.mihomo_links ? 'Добавить правила набора перед правилами вашего шаблона' : 'Сделайте ссылку в разделе «Для mihomo»', f.mihomo, v => { f.mihomo = v; render(); }),
      switchRow('Apple напрямую', 'App Store, iCloud и Apple Music — без VPN', f.apple, v => { f.apple = v; S.ans = null; render(); }),
      h('details', { open: S.own || null, ontoggle: e => { S.own = e.target.open; } }, h('summary', null, 'Свои сайты' + (own ? `: ${own}` : '')),
        h('div', { class: 'form', style: 'margin-top:12px' }, h('div', { class: 'hint', style: 'margin:0' }, 'По одному в строке: сайт со всеми поддоменами, IP или подсеть. Они важнее правил набора.'), area('direct'), area('proxy'), area('block'))),
      h('div', { class: 'fld' }, h('label', null, 'Куда пойдёт сайт'), h('div', { style: 'display:flex;gap:8px' },
        h('input', { class: 'inp', 'data-k': 'rssite', style: 'flex:1;min-width:0', placeholder: 'gosuslugi.ru', 'aria-label': 'Куда пойдёт сайт', autocapitalize: 'none', spellcheck: 'false', value: S.site || '', oninput: e => { S.site = e.target.value; }, onkeydown: e => { if (e.key === 'Enter') where(); } }),
        btn('Проверить', e => busyBtn(e, where), '')),
        A ? h('div', { class: 'hint', role: 'status', style: 'overflow-wrap:anywhere' }, A.err ? A.err : [h('span', { class: 'st ' + T[1] }, T[0]), ` ${A.site} · ` + (A.own ? 'ваш список' : 'набор') + `: ${A.why}` + (A.sure ? '' : '. Не всё удалось проверить, на клиенте может быть иначе')]) : null),
      h('div', { class: 'chips' }, btn('Применить', save, 'primary', 'check', { disabled: !changed && !on }), changed ? btn('Сбросить', () => { S.f = rsForm(d); S.ans = null; render(); }, 's ghost') : null)),
    rsShield(pid, S)];
}
function rsShield(pid, S) {
  const d = S.d, P = d.profiles.filter(p => p.nodes.length), can = P.filter(p => !p.why), skip = P.filter(p => p.why), warp = can.some(p => p.warp);
  const M = [['', 'Пускать'], ['block', 'Не пускать'], ...(warp || d.shield === 'warp' ? [['warp', 'Через WARP']] : [])];
  const nodes = can.reduce((n, p) => n + p.nodes.length, 0);
  const set = v => { if (v === d.shield) return;
    confirmAct({ title: v ? 'Закрыть нодам российские сайты?' : 'Снова пускать на российские сайты?', icon: ['shield', v ? 'warn' : 'run'], ok: v ? 'Включить' : 'Снять',
      text: (v === 'block' ? 'У клиентов без роутинга «Россия напрямую» банки, Госуслуги, VK и другие российские сайты не откроются, пока включён VPN. '
        : v === 'warp' ? 'Российские сайты увидят адрес Cloudflare, а не ноды; часть из них такие адреса не пускает. Где WARP не стоит, сайты не откроются. ' : '')
        + `Xray перезапустится на ${pl(nodes, 'ноде', 'нодах', 'нодах')}: соединения прервутся на несколько секунд.`,
      fn: async () => { const r = await api(`profiles/${pid}/shield`, 'POST', { mode: v }); S.d = null; render(); toast(v ? 'Защита включена' : 'Защита снята', r.profiles.length ? 'Профили: ' + r.profiles.join(', ') : 'Профили уже такие'); } }); };
  const stale = d.shield && can.filter(p => !p.now);
  return [h('div', { class: 'section-h' }, h('h2', null, 'Защита нод')), h('div', { class: 'sheet form', style: 'padding:16px' },
    h('div', null, 'Что делать, если клиент всё же открывает российский сайт через ноду: роутинг в приложении выключен или приложение получает от панели ссылки, а не конфиг Xray.'),
    seg(M.map(([v, l]) => ({ v, l })), d.shield, set, 'Российские сайты на нодах'),
    h('div', { class: 'hint', style: 'margin:0' }, 'Сервисы проверки IP нода пускает: по ним чекеры видят, что она жива. Сайты из вашего списка «Через VPN» тоже откроются.'),
    can.length ? h('div', { class: 's', style: 'overflow-wrap:anywhere' }, `Профили: ${can.map(p => p.name).join(', ')} · ${pl(nodes, 'нода', 'ноды', 'нод')}`) : h('div', { class: 'muted' }, 'Подходящих профилей нет.'),
    stale && stale.length ? h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('alert')), h('div', null, h('b', null, 'Не на всех профилях'), `Без правила: ${stale.map(p => p.name).join(', ')}. Бот добавит его сам в течение часа.`)) : null,
    skip.length ? h('details', null, h('summary', { class: 'muted' }, 'Не трогаю: ' + skip.length), h('div', { class: 'hint' }, skip.map(p => h('div', null, `${p.name} — ${p.why}`)))) : null)];
}
