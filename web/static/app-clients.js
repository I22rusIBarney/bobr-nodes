'use strict';
/* Раздел «Клиенты»: нашли человека — видно, почему у него не работает, и готовый ответ; кто тихо перестал
   пользоваться и что у них общего; кого задела последняя упавшая нода. */

const CL = { q: '', found: null, all: null, card: {}, ask: {}, n: 0 };
const clTone = { bad: ['причина', 'bad'], warn: ['возможно', 'warn'], ok: ['в порядке', 'ok'] };
const clDay = t => t ? new Date(t * 1000).toLocaleDateString('ru-RU', { day: 'numeric', month: 'long' }) : '—';

function clLoad(force) {
  if (!force && CL.all && (CL.all.loading || Date.now() - CL.all.at < 60e3)) return;
  CL.all = { ...(CL.all || {}), loading: true, at: Date.now() };
  api('clients').then(r => { CL.all = { ...r, at: Date.now() }; }).catch(e => { CL.all = { err: e.message, at: Date.now() }; }).then(() => render(true));
}
let clTimer = null;
function clFind(v) {
  CL.q = v; clearTimeout(clTimer);
  if (v.trim().length < 2) { CL.found = null; CL.busy = false; return render(); }
  CL.busy = true;
  clTimer = setTimeout(async () => {
    const n = ++CL.n;
    try { const r = await api('clients/find?q=' + encodeURIComponent(v.trim())); if (n === CL.n) CL.found = r.users; }
    catch (x) { if (n === CL.n) CL.found = []; }
    if (n === CL.n) { CL.busy = false; render(); }
  }, 350);
}
const clRow = (x, sub, pid, right) => h('button', { type: 'button', class: 'li', onclick: () => go(`clients/${pid}/${encodeURIComponent(x.key)}`) },
  h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't' }, x.name + (x.handle ? ` · ${x.handle}` : '')), h('div', { class: 's', style: 'white-space:normal' }, sub)), right || null, h('span', { class: 'chev' }, ic('chevR')));

function vClients(arg) {
  const [pid, key] = (arg || '').split('/');
  if (pid && key) return clientCard(+pid, key);
  clLoad();
  const A = CL.all || {}, many = groups().length > 1, gs = A.groups || [];
  const search = h('input', { class: 'inp', type: 'search', 'data-k': 'client-q', placeholder: 'Имя, @ник или Telegram ID', 'aria-label': 'Найти клиента', value: CL.q, style: 'width:100%;margin-bottom:12px', oninput: e => clFind(e.target.value) });
  const lost = gs.flatMap(g => g.lost.map(x => ({ ...x, pid: g.pid, group: g.name })));
  const hits = gs.flatMap(g => (g.impact || []).map(x => ({ ...x, pid: g.pid, group: g.name }))).sort((a, b) => b.at - a.at).slice(0, 5);
  const off = gs.filter(g => !g.on), wait = gs.filter(g => g.on && g.days < g.need);
  return [pageH('Клиенты', 'Почему у человека не работает и что ему ответить'), search,
    CL.found ? h('div', { class: 'list', style: 'margin-bottom:20px' }, CL.found.length ? CL.found.map(u => clRow(u, [STATUS_RU[u.status] || u.status, u.tg ? `TG ${u.tg}` : '', many ? u.group : ''].filter(Boolean).join(' · '), u.pid))
      : h('div', { class: 'li' }, h('span', { class: 'faint' }, 'Никого не нашлось. Проверьте имя: по части имени ищу среди проверенных Стражем, а в панели — только точное.')))
      : CL.busy ? h('div', { class: 'sk', style: 'height:60px;margin-bottom:20px' }) : null,
    A.err ? empty('alert', 'Не загрузилось', A.err, btn('Повторить', () => clLoad(true), 'primary')) : !A.groups ? h('div', { class: 'sk', style: 'height:200px' }) : [
      h('section', { class: 'section' }, h('div', { class: 'section-h' }, h('h2', null, 'Перестали пользоваться'), lost.length ? h('span', { class: 'faint' }, String(lost.length)) : null),
        gs.filter(g => g.common).map(g => h('div', { class: 'notice', style: 'margin-bottom:10px' }, h('span', { class: 'i' }, ic('search')),
          h('div', { style: 'min-width:0' }, h('b', null, 'Общее' + (many ? ` · ${g.name}` : '')), g.common[0].toUpperCase() + g.common.slice(1)))),
        lost.length ? h('div', { class: 'list' }, lost.map(x => clRow(x, [`${pl(x.gap, 'день', 'дня', 'дней')} тишины`, x.node, x.net, x.app, many ? x.group : ''].filter(Boolean).join(' · '), x.pid)))
          : h('div', { class: 'sheet', style: 'padding:14px 16px' }, wait.length || off.length ? 'Пока никого.' : 'Никто не пропал: все, кто пользовался каждый день, пользуются и сейчас.'),
        wait.length ? h('div', { class: 'hint', style: 'margin-top:8px' }, `Коплю данные${many ? ' (' + wait.map(g => g.name).join(', ') + ')' : ''}: нужно ${wait[0].need} дней, есть ${Math.min(...wait.map(g => g.days))}.`) : null,
        off.length ? h('div', { class: 'hint', style: 'margin-top:8px' }, 'Считается вместе со Стражем, а он выключен: ' + off.map(g => g.name).join(', ') + '.') : null),
      hits.length ? h('section', { class: 'section' }, h('div', { class: 'section-h' }, h('h2', null, 'Кого задели аварии')),
        h('div', { class: 'list' }, hits.map(x => h('details', { class: 'li', style: 'display:block' },
          h('summary', { style: 'cursor:pointer' }, h('span', { class: 't' }, x.name), h('div', { class: 's', style: 'white-space:normal' }, `${ago(x.at * 1000)} · было ${x.total}, перешли ${x.moved}${x.stay ? `, остались ${x.stay}` : ''}, без VPN ${x.gone}`)),
          x.who.length ? h('div', { style: 'margin-top:8px' }, x.who.map(u => h('button', { type: 'button', class: 'btn s ghost', onclick: () => go(`clients/${x.pid}/${encodeURIComponent(u.key)}`) }, u.handle || u.name))) : h('div', { class: 's', style: 'margin-top:8px' }, 'Без VPN никто не остался.'))))) : null]];
}

function clientCard(pid, key) {
  const ck = pid + '/' + key, back = h('button', { type: 'button', class: 'back', onclick: () => go('clients') }, ic('chevL'), 'Клиенты');
  let S = CL.card[ck];
  const load = () => { CL.card[ck] = { ...(S || {}), at: Date.now(), loading: true };
    api(`profiles/${pid}/clients/${encodeURIComponent(key)}`).then(d => { CL.card[ck] = { d, at: Date.now() }; }).catch(e => { CL.card[ck] = { err: e.message, at: Date.now() }; }).then(() => render(true)); };
  if (!S || (!S.loading && Date.now() - S.at > 120e3)) { load(); S = CL.card[ck]; }
  if (!S.d) return [back, S.err ? empty('alert', 'Не загрузилось', S.err, btn('Повторить', () => { load(); render(); }, 'primary')) : h('div', { class: 'sk', style: 'height:320px' })];
  const d = S.d, top = d.reasons[0], rest = d.reasons.slice(1);
  const lost = ((CL.all && CL.all.groups) || []).some(g => g.pid === pid && g.lost.some(x => x.key === key));
  const Q = CL.ask[ck] || (CL.ask[ck] = { q: '' });
  const askIt = async () => { if (!Q.q.trim()) return toast('Вставьте вопрос клиента', '', 'info'); Q.busy = true; Q.err = ''; render();
    try { Q.res = await api(`profiles/${pid}/clients/${encodeURIComponent(key)}/answer`, 'POST', { question: Q.q }); } catch (x) { Q.err = x.message; } Q.busy = false; render(); };
  const ask = h('div', { class: 'sheet form', style: 'padding:14px 16px;margin-bottom:10px' }, fld('Что пишет клиент', h('textarea', { class: 'inp', rows: '3', 'data-k': 'client-ask', placeholder: 'Вставьте его сообщение', oninput: e => { Q.q = e.target.value; } }, Q.q)),
    h('div', null, btn(Q.busy ? 'Готовлю…' : 'Подготовить ответ', askIt, Q.res ? 's' : 'primary s', 'zap')), Q.err ? h('div', { class: 'err', role: 'alert' }, Q.err) : null,
    Q.res ? h('div', null, Q.res.note ? h('div', { class: 'muted', style: 'margin-bottom:8px' }, 'Вам: ' + Q.res.note) : null, h('p', { style: 'margin:0 0 10px;user-select:text;white-space:pre-wrap;overflow-wrap:anywhere' }, Q.res.answer), btn('Скопировать', () => copy(Q.res.answer, 'Ответ'), 'primary s', 'copy')) : null);
  const block = (r, big) => h('div', { class: 'sheet', style: 'padding:14px 16px;margin-bottom:10px' },
    h('div', { class: 'chips', style: 'align-items:center;margin-bottom:6px' }, h('span', { class: 'st ' + clTone[r.tone][1] }, clTone[r.tone][0])),
    h('b', { style: `display:block;font-size:${big ? 18 : 16}px;line-height:1.3` }, r.title), h('div', { class: 'muted', style: 'margin-top:4px;white-space:pre-line;overflow-wrap:anywhere' }, r.text),
    r.reply ? h('details', { class: 'more-opts', open: big ? '' : null, style: 'margin-top:10px' }, h('summary', null, 'Готовый ответ'),
      h('p', { style: 'margin:6px 0 10px;user-select:text' }, r.reply), btn('Скопировать', () => copy(r.reply, 'Ответ'), big ? 'primary' : 's', 'copy')) : null);
  const kv = (k, v) => v ? h('div', { class: 'li' }, h('div', { class: 'grow s' }, k), h('div', { style: 'text-align:right;min-width:0;overflow-wrap:anywhere' }, v)) : null;
  return [back, pageH(d.name, [d.handle, d.tg && !d.name.includes(d.tg) ? `TG ${d.tg}` : '', d.fresh ? 'данные из панели только что' : `панель не ответила, данные ${ago(d.at * 1000)}`].filter(Boolean).join(' · ')),
    block(top, true), rest.length ? h('div', { class: 'section-h', style: 'margin-top:14px' }, h('h2', { style: 'font-size:16px' }, 'Ещё обратите внимание')) : null, rest.map(r => block(r)),
    h('div', { class: 'section-h', style: 'margin-top:14px' }, h('h2', { style: 'font-size:16px' }, 'Подписка')),
    h('div', { class: 'list' }, kv('Состояние', STATUS_RU[d.status] || d.status), kv('Действует до', d.expire ? clDay(d.expire) : ''),
      kv('Трафик', gbs(d.spent) + (d.cap ? ` из ${gbs(d.cap)}` : ' · без лимита')), kv('Устройства', String(d.devices) + (d.limit ? ` из ${d.limit}` : '')),
      kv('Был в сети', d.online ? ago(d.online * 1000) : 'ни разу'), kv('Обновлял подписку', d.opened ? ago(d.opened * 1000) : ''), kv('Нода', d.node), kv('Оператор', d.net), kv('Приложения', d.apps.join(', '))),
    h('div', { class: 'chips', style: 'margin-top:12px' }, btn('Проверить ещё раз', () => { load(); render(); }, 's', 'refresh'),
      d.card ? btn('Карточка в Страже', () => go(`guard/${pid}/${encodeURIComponent(key)}`), 's', 'shield') : null,
      lost ? btn('Убрать из пропавших', async () => { try { await api(`profiles/${pid}/clients/${encodeURIComponent(key)}/hide`, 'POST', {}); CL.all = null; toast('Убрал из списка'); go('clients'); } catch (x) { toast('Не получилось', x.message, 'bad'); } }, 's') : null)];
}
