'use strict';
/* Набор «Россия напрямую»: на какие шаблоны и подписки наложить, свои сайты, «куда пойдёт сайт» и защита самих нод. */

const RS = {};                       // группа → {d, f — правки, err, site, ans}
const RS_L = { direct: ['Напрямую', 'мимо VPN: сайт видит настоящий IP клиента'], proxy: ['Через VPN', 'даже если сайт в наборе идёт напрямую'], block: ['Заблокировать', 'не откроется совсем'] };
const RS_TO = { direct: ['напрямую', 'ok'], proxy: ['через VPN', 'run'], block: ['заблокирован', 'bad'] };
const rsForm = d => ({ tpls: new Set(d.tpls), sellers: d.sellers, mihomo: d.mihomo, apple: d.apple, direct: rsText(d.direct), proxy: rsText(d.proxy), block: rsText(d.block) });
const rsText = l => l.map(x => x.replace(/^domain:/, '')).join('\n');
const rsBody = f => ({ tpls: [...f.tpls], sellers: f.sellers, mihomo: f.mihomo, apple: f.apple, direct: f.direct, proxy: f.proxy, block: f.block });
const rsKey = f => JSON.stringify({ ...rsBody(f), tpls: [...f.tpls].sort() });

function routingSet(pid, page) {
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
  const to = p => () => go(`group/${pid}/hosts/${p}`), P = d.profiles.filter(p => p.nodes.length && !p.why), nodes = P.reduce((n, p) => n + p.nodes.length, 0), stale = d.shield && P.some(p => !p.now || p.leaks);
  const bar = changed ? h('div', { class: 'bulk', role: 'toolbar', 'aria-label': 'Изменения не применены' }, h('b', { style: 'flex:1' }, 'Не применено'), btn('Сбросить', () => { S.f = rsForm(d); S.ans = null; render(); }, 's'), btn('Применить', save, 's primary')) : null;
  if (page === 'rt-tpls') return [h('p', { class: 'muted', style: 'margin:0 0 14px' }, 'Отметьте шаблоны, в которых российские сайты пойдут мимо VPN.'),
    fit.length ? [h('div', { class: 'hs-flt' }, h('b', null, `Отмечено ${f.tpls.size} из ${fit.length}`), h('button', { type: 'button', class: 'pick', onclick: () => { f.tpls.size === fit.length ? f.tpls.clear() : fit.forEach(t => f.tpls.add(t.uuid)); render(); } }, f.tpls.size === fit.length ? 'Снять все' : 'Отметить все')),
      h('div', { class: 'list', style: 'margin-bottom:14px' }, fit.map(t => h('label', { class: 'li ns-sq' }, h('input', { type: 'checkbox', class: 'ns-ck', checked: f.tpls.has(t.uuid) || null, 'aria-label': t.name, onchange: e => { e.target.checked ? f.tpls.add(t.uuid) : f.tpls.delete(t.uuid); render(); } }),
        h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't', style: 'overflow-wrap:anywhere' }, t.name), h('div', { class: 's', style: 'white-space:normal;overflow-wrap:anywhere' }, hostsOf(t))))))] : empty('layers', 'Подходящих шаблонов нет', 'Нужны Xray JSON-шаблоны в панели.'),
    off.length ? h('details', { class: 'more-opts' }, h('summary', null, 'Не подходят: ' + off.length), h('div', { class: 'hint' }, off.map(t => h('div', null, `${t.name} — ${t.why}`)))) : null, bar];
  if (page === 'rt-sites') return [h('p', { class: 'muted', style: 'margin:0 0 14px' }, 'По одному в строке: сайт со всеми поддоменами, IP или подсеть. Ваши списки важнее набора.'), h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:14px' }, area('direct'), area('proxy'), area('block')), bar];
  if (page === 'rt-shield') return rsShield(pid, S);
  if (page === 'rt-where') return h('div', { class: 'sheet form', style: 'padding:16px' }, h('div', { class: 'fld' }, h('label', null, 'Адрес сайта'), h('div', { style: 'display:flex;gap:8px' },
      h('input', { class: 'inp', 'data-k': 'rssite', style: 'flex:1;min-width:0', placeholder: 'gosuslugi.ru', 'aria-label': 'Адрес сайта', autocapitalize: 'none', spellcheck: 'false', value: S.site || '', oninput: e => { S.site = e.target.value; }, onkeydown: e => { if (e.key === 'Enter') where(); } }),
      btn('Проверить', e => busyBtn(e, where), 'primary'))),
    A ? A.err ? h('div', { class: 'err' }, A.err) : h('div', { role: 'status', style: 'display:grid;gap:6px;overflow-wrap:anywhere' }, h('div', { style: 'display:flex;gap:10px;align-items:center;flex-wrap:wrap' }, h('b', { style: 'font-size:18px' }, A.site), h('span', { class: 'st ' + T[1] }, T[0])),
      h('div', { class: 'muted' }, `Правило из ${A.own ? 'вашего списка' : 'набора'}: ${A.why}` + (A.sure ? '' : '. Не всё удалось проверить, на клиенте может быть иначе'))) : h('div', { class: 'muted' }, 'Покажет, откроется ли сайт напрямую, через VPN или не откроется.'));
  const row = (icon, title, text, v, on) => h('label', { class: 'li', style: 'cursor:pointer' }, h('div', { class: 'ic-tile' }, ic(icon)), h('div', { class: 'grow' }, h('div', { class: 't' }, title), text ? h('div', { class: 's' }, text) : null), toggle(v, on, title));
  return [h('div', { class: 'rs-top' }, h('h2', null, 'Россия напрямую'), h('span', { class: 'st ' + (on ? 'ok' : '') }, on ? 'включено' : 'выключено'), h('p', null, 'Российские сайты открываются мимо VPN и не видят IP ноды. Работает в Happ, Incy и UxWay.')),
    h('div', { class: 'list', style: 'margin-bottom:18px' }, hubRow(['layers', 'Шаблоны', fit.length ? `${f.tpls.size} из ${fit.length}` : 'Подходящих нет', to('rt-tpls')]),
      row('server', 'Серверы продавцов', d.seller_hosts ? pl(d.seller_hosts, 'хост', 'хоста', 'хостов') : 'Подписок продавцов нет', f.sellers, v => { f.sellers = v; render(); }),
      row('route', 'Ссылка для mihomo', d.mihomo_links ? '' : 'Сначала сделайте её в разделе «Для mihomo»', f.mihomo, v => { f.mihomo = v; render(); }),
      row('box', 'Apple напрямую', 'App Store, iCloud, Apple Music', f.apple, v => { f.apple = v; S.ans = null; render(); }),
      hubRow(['globe', 'Свои сайты', own ? pl(own, 'сайт', 'сайта', 'сайтов') : 'Не заданы', to('rt-sites')])),
    hubGroup('На самих нодах', [['shield', 'Защита нод', { '': 'Российские сайты пускают', block: 'Российские сайты закрыты', warp: 'Российские сайты через WARP' }[d.shield] + (nodes && d.shield ? ` · ${pl(nodes, 'нода', 'ноды', 'нод')}` : ''), to('rt-shield'), { bad: stale }]]),
    hubGroup('Инструменты', [['search', 'Куда пойдёт сайт', 'Напрямую, через VPN или закрыт', to('rt-where')], ['box', 'Загрузить конфиги', 'Готовые Xray JSON файлами или архивом', to('rt-import')]]), bar];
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
  const stale = d.shield && can.filter(p => !p.now || p.leaks);
  return [h('div', { class: 'sheet form', style: 'padding:16px' },
    fld('Российские сайты через ноду', seg(M.map(([v, l]) => ({ v, l })), d.shield, set, 'Российские сайты на нодах'), 'Для тех, у кого роутинг в приложении выключен. Сервисы проверки IP и сайты из списка «Через VPN» нода пустит в любом случае: через них чекеры узнают, что она жива.'),
    can.length ? h('div', { class: 's', style: 'overflow-wrap:anywhere' }, `Профили: ${can.map(p => p.name).join(', ')} · ${pl(nodes, 'нода', 'ноды', 'нод')}`) : h('div', { class: 'muted' }, 'Подходящих профилей нет.'),
    stale && stale.length ? h('div', { class: 'notice' }, h('span', { class: 'i' }, ic('alert')), h('div', null, h('b', null, 'Работает не везде'), `Часть российских сайтов проходит: ${stale.map(p => p.name).join(', ')}. Бот исправит это сам в течение часа, Xray на этих нодах перезапустится.`)) : null,
    skip.length ? h('details', null, h('summary', { class: 'muted' }, 'Без защиты: ' + skip.length), h('div', { class: 'hint' }, skip.map(p => h('div', null, `${p.name} — ${p.why}`)))) : null)];
}
