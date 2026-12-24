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
