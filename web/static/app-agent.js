'use strict';
/* Помощник: чат с нейросетью, которая сама смотрит данные бота. Отвечает бот в фоне — окно можно закрыть и вернуться. */

const AG_ASK = ['Что сейчас не так с нодами?', 'Кого чаще всего блокируют и почему?', 'Где скоро кончится аренда или деньги?', 'Почему упали последние задачи?'];
let agTimer = 0;
const agOpen = () => parse().name === 'agent';
function agLoad() {
  clearTimeout(agTimer);
  return api('agent').then(agSet).catch(e => { if (!D.agent) D.agent = { err: e.message }; render(true); if (D.agent.run && agOpen()) agTimer = setTimeout(agLoad, 4000); });
}
function agSet(r) {
  const was = D.agent && D.agent.messages ? D.agent.messages.length : -1, end = agOpen() && was >= 0 && r.messages.length > was;
  D.agent = r; render(!end);
  clearTimeout(agTimer);
  if (r.run && agOpen()) agTimer = setTimeout(agLoad, 1500);
  if (end || (was < 0 && r.messages.length > 2)) agEnd();
}
function agEnd() { const el = agOpen() && document.querySelector('.ag-last'); if (el) el.scrollIntoView({ block: 'start', behavior: 'smooth' }); }
window.addEventListener('hashchange', () => { if (agOpen() && D.agent && D.agent.messages && D.agent.messages.length > 2) setTimeout(agEnd, 60); });  // вернулись в чат — сразу к последнему ответу
const agUsd = v => (v >= 0.01 ? v.toFixed(2) : v > 0 ? v.toFixed(4) : '0') + ' $';

/* разметка ответа: абзацы, списки, **жирный** и `код`; вставляем только как текст */
function agText(s) {
  const inl = t => t.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map(p => (/^\*\*[^*]+\*\*$/.test(p) ? h('b', null, p.slice(2, -2)) : /^`[^`]+`$/.test(p) ? h('span', { class: 'mono' }, p.slice(1, -1)) : p));
  const out = []; let list = null, kind = '';
  for (const raw of String(s || '').split('\n')) {
    const l = raw.trim(), m = l.match(/^(?:([-•*])|(\d+)[.)])\s+(.*)$/);
    if (m) {
      const k = m[1] ? 'ul' : 'ol';
      if (!list || kind !== k) { list = h(k, k === 'ol' ? { start: m[2] } : null); kind = k; out.push(list); }
      list.append(h('li', null, inl(m[3])));
    } else if (l) { list = null; out.push(h('p', null, inl(l.replace(/^#+\s*/, '')))); }
  }
  return h('div', { class: 'ag-text' }, out);
}
async function agAsk(body) {
  try { const r = await api('agent', 'POST', { tz: -new Date().getTimezoneOffset(), ...body }); if (!body.second) UI.agQ = ''; agSet(r); }
  catch (x) { toast('Не получилось', x.message, 'bad'); }
}
function askAgent(text) { UI.agQ = text; go('agent'); }
function agMsg(m, last) {
  if (m.role === 'user') return h('div', { class: 'ag-me' + (last ? ' ag-last' : '') }, m.text);
  const steps = [...new Set(m.steps || [])];
  return h('div', { class: 'sheet ag-bot' + (last ? ' ag-last' : '') },
    h('div', { class: 'ag-who' }, h('b', null, m.name), m.second ? h('span', { class: 'tag' }, 'второе мнение') : null, m.error ? h('span', { class: 'st bad' }, 'без ответа') : null),
    agText(m.text),
    steps.length ? h('details', { class: 'more-opts' }, h('summary', null, 'Что посмотрел: ' + steps.length), h('ul', { class: 'ag-steps' }, steps.map(s => h('li', null, s)))) : null,
    h('div', { class: 'faint ag-foot' }, [m.model, m.usd ? (m.about ? 'примерно ' : '') + agUsd(m.usd) : '', m.took ? m.took + ' с' : '', ago(m.at * 1000)].filter(Boolean).join(' · ')),
    last && !m.error ? h('div', { class: 'chips' }, btn('Скопировать', () => copy(m.text, 'Ответ'), 's ghost', 'copy')) : null);
}
function vAgent() {
  if (!isAdmin()) return [pageH('Помощник'), empty('zap', 'Только для администратора', 'Помощник работает на ключе администратора бота.')];
  const A = D.agent;
  if (!A) { agLoad(); return [pageH('Помощник'), sk(300)]; }
  if (A.err) return [pageH('Помощник'), empty('alert', 'Не загрузилось', A.err, btn('Повторить', () => { D.agent = null; render(); }, 'primary'))];
  if (A.run) { clearTimeout(agTimer); agTimer = setTimeout(agLoad, 1500); }
  const ai = A.ai, ms = A.messages, last = ms[ms.length - 1], lost = last && last.role === 'user' && !A.run;
  const send = () => { const t = (UI.agQ || '').trim(); if (t && !A.run) return agAsk({ text: t }); };
  const head = pageH('Помощник', ai.main ? `${ai.main_name} · сегодня ${agUsd(ai.today)} из ${agUsd(ai.limit)}` : 'Сам смотрит ноды, проверки, журналы и аренду — и объясняет, что делать');
  if (!ai.main) return [head, empty('zap', 'Подключите нейросеть', 'Нужен ключ DeepSeek, Kimi, Qwen, Claude или Gemini. Для начала хватит DeepSeek: вопрос стоит несколько центов.',
    btn('Открыть «Подключения»', () => go('settings/connections'), 'primary', 'key'))];
  return [head, h('div', { class: 'ag' },
    !ms.length && !A.run ? [h('p', { class: 'muted', style: 'margin:0' }, 'Спросите своими словами. Помощник сам посмотрит ноды, проверки из России, журналы, сбои и аренду. Он только читает и советует: ничего не меняет и не покупает. Пароли, ключи и данные клиентов в нейросеть не уходят.'),
      h('div', { class: 'chips' }, AG_ASK.map(q => btn(q, () => agAsk({ text: q }), 's')))] : null,
    ms.map((m, i) => agMsg(m, i === ms.length - 1)),
    lost ? h('div', { class: 'notice info', style: 'margin:0' }, h('span', { class: 'i' }, ic('info')), h('div', { class: 'grow' }, 'Ответ прервался: бот перезапускался.'), btn('Спросить снова', () => agAsk({ text: last.text }), 's')) : null,
    A.run ? h('div', { class: 'sheet ag-bot', role: 'status' }, h('div', { class: 'ag-who' }, h('b', null, A.run.name), h('span', { class: 'st run' }, 'думает')),
      A.run.steps.length ? h('ul', { class: 'ag-steps' }, [...new Set(A.run.steps)].map(s => h('li', null, s))) : h('div', { class: 'muted' }, 'Собираю данные о нодах…'),
      h('div', { class: 'faint ag-foot' }, 'Обычно до минуты. Экран можно закрыть — ответ сохранится.'),
      h('div', { class: 'chips' }, btn('Остановить', e => busyBtn(e, async () => agSet(await api('agent/stop', 'POST', {}))), 's', 'x'))) : null,
    ms.length && !A.run && last.role === 'model' ? h('div', { class: 'chips' },
      ai.second ? btn(`Второе мнение: ${ai.second_name}`, () => agAsk({ second: true }), 's', 'users') : btn('Второе мнение', () => { toast('Нужен ключ ещё одной нейросети', 'Добавьте его в «Подключениях»', 'info'); go('settings/connections'); }, 's', 'users'),
      btn('Очистить чат', () => confirmAct({ title: 'Очистить чат?', icon: ['trash', 'warn'], ok: 'Очистить', text: 'Вопросы и ответы удалятся.', fn: async () => { agSet(await api('agent', 'DELETE')); } }), 's ghost')) : null,
    h('div', { class: 'ag-in' }, h('textarea', { class: 'inp', rows: 2, 'data-k': 'agq', 'aria-label': 'Вопрос помощнику', placeholder: ms.length ? 'Спросите ещё' : 'Например: почему нода nl1 не открывается?', value: UI.agQ || '',
        oninput: e => { UI.agQ = e.target.value; }, onkeydown: e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); send(); } } }),
      btn('Спросить', send, 'primary', null, { disabled: !!A.run })))];
}

/* «Подключения»: какая нейросеть основная, вторая, лимит и ключи */
const AI_NAMES = [['deepseek', 'DeepSeek', 'дёшево, советуем начать с неё'], ['kimi', 'Kimi', ''], ['qwen', 'Qwen', ''], ['claude', 'Claude', ''], ['gemini', 'Gemini', '']];
function aiConn(st, S, input, checkRow) {
  const has = p => S[p + '_key'] && S[p + '_key'].set, have = AI_NAMES.filter(([p]) => has(p));
  const pick = (k, none) => fld(S[k].label, h('select', { class: 'sel', style: 'width:100%', 'data-k': 'st-' + k, onchange: e => { st.val[k] = e.target.value; } },
    [['', none], ...have].map(([v, l]) => h('option', { value: v, selected: (st.val[k] ?? S[k].value ?? '') === v }, l))), S[k].help);
  const L = D.aiModels || (D.aiModels = {});
  /* модели — списком от самого провайдера; загружаем, когда раскрыли пункт с ключом */
  const load = p => { if (!has(p) || L[p]) return; L[p] = { loading: true };
    api(`ai/${p}/models`).then(r => { L[p] = r; }, e => { L[p] = { err: e.message }; }).then(() => render(true)); };
  const model = p => { const k = p + '_model', x = L[p] || {}, cur = st.val[k] ?? S[k].value ?? '';
    if (!has(p)) return fld(S[k].label, h('div', { class: 'muted' }, 'Список появится, когда сохраните ключ'));
    const ms = x.models || [], opts = cur && !ms.some(m => m.id === cur) ? [{ id: cur, price: '' }, ...ms] : ms;
    return fld(S[k].label, h('select', { class: 'sel', style: 'width:100%', 'data-k': 'st-' + k, onchange: e => { st.val[k] = e.target.value; } },
        h('option', { value: '', selected: !cur }, x.auto ? `Автоматически: ${x.auto}` : 'Автоматически'),
        opts.map(m => h('option', { value: m.id, selected: m.id === cur }, m.id + (m.price ? ` · ${m.price}` : '')))),
      x.loading ? 'Загружаю список моделей…' : x.err ? h('span', null, 'Список не загрузился: ' + x.err + ' ', btn('Повторить', () => { L[p] = null; load(p); render(); }, 's ghost'))
        : (x.live === false ? 'Провайдер не отдал список, здесь известные боту модели. ' : '') + 'Цена — за 1 млн токенов, вопрос / ответ. Без цены — бот её не знает и считает расход с запасом. ' + (S[k].help || '')); };
  return h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:14px' }, h('b', { style: 'font-size:15px' }, 'Нейросети'),
    h('p', { class: 'muted', style: 'margin:0' }, 'Для «Помощника», разбора блокировок, Стража, «Моих скриптов» и новостей панели. Хватит одного ключа, второй нужен для второго мнения.'),
    AI_NAMES.map(([p, l, note]) => h('details', { class: 'more-opts', ontoggle: e => { if (e.target.open) load(p); } }, h('summary', null, l, has(p) ? h('span', { class: 'st ok', style: 'margin-left:8px' }, 'ключ есть') : note ? h('span', { class: 'faint', style: 'margin-left:8px;font-weight:400' }, note) : null),
      h('div', { class: 'form', style: 'margin-top:12px' }, input(p + '_key'), model(p), input(p + '_proxy'), checkRow('ai/' + p, [p + '_key', p + '_model', p + '_proxy'].filter(k => S[k]))))),
    have.length ? [pick('ai_provider', 'Первая с ключом'), have.length > 1 ? pick('ai_second', 'Любая другая с ключом') : null] : null,
    fld(S.ai_limit.label, h('input', { class: 'inp', inputmode: 'decimal', 'data-k': 'st-ai_limit', value: st.val.ai_limit ?? S.ai_limit.value ?? '', placeholder: '1', oninput: e => { st.val.ai_limit = e.target.value; } }), S.ai_limit.help));
}

/* ── помощь нейросети в других местах: упавшая задача, куда ставить ноду, проверка конфига ── */
const AI_RETRY = { yes: 'Можно просто повторить.', no: 'Просто повторить не поможет.', clean: 'Мешают следы прежней установки: сервер надо почистить, кнопка выше.' };
function aiJob(a) {
  return h('div', { class: 'notice info', style: 'margin-bottom:16px' }, h('span', { class: 'i' }, ic('zap')), h('div', { class: 'grow', style: 'min-width:0' }, h('b', null, a.what), a.why || '',
    AI_RETRY[a.retry] ? h('div', { style: 'margin-top:6px' }, AI_RETRY[a.retry]) : null,
    (a.steps || []).length ? h('ol', { style: 'margin:6px 0 0;padding-left:20px' }, a.steps.map(x => h('li', null, x))) : null,
    h('div', { class: 'faint', style: 'font-size:13px;margin-top:6px' }, `${a.who} · может ошибаться, журнал ниже`)));
}
function jobAi(j) {
  if (j.ai) return aiJob(j.ai);
  if (!isAdmin() || !j.ai_ready) return null;
  return h('div', { class: 'chips', style: 'margin-bottom:16px' }, btn('Разобрать ошибку нейросетью', e => busyBtn(e, async () => {
    try { const r = await api(`jobs/${j.id}/explain`, 'POST', {}); if (D.job[j.id] && D.job[j.id].d) D.job[j.id].d.ai = r.ai; } catch (x) { toast('Не получилось', x.message, 'bad'); } render(); }), 's', 'zap'));
}
/* совет, где ставить ноду: вариант и запасной; выбирает и покупает человек */
function aiWhere(S, pid, uuid, pick) {
  const load = () => { S.wait = true; S.err = ''; api(`profiles/${pid}/where`, 'POST', uuid ? { uuid } : {}).then(r => { S.r = r; }, e => { S.err = e.message; }).then(() => { S.wait = false; S.draw(); }); };
  const one = (o, t) => o ? h('div', { style: 'display:flex;gap:10px;align-items:flex-start;flex-wrap:wrap' }, h('div', { style: 'flex:1 1 200px;min-width:0' }, h('b', { style: 'display:block' }, `${t}: ${o.name}, ${o.label} · ${rubK(o.price_kop)}/мес`), o.why),
    btn('Выбрать', () => pick(o), 's')) : null;
  if (S.r) return h('div', { class: 'notice info', style: 'margin:0' }, h('span', { class: 'i' }, ic('zap')), h('div', { class: 'grow', style: 'min-width:0;display:grid;gap:12px' }, one(S.r.best, `Совет ${S.r.who}`), one(S.r.spare, 'Запасной вариант')));
  return h('div', null, h('div', { class: 'chips' }, btn(S.wait ? 'Нейросеть сравнивает варианты…' : 'Где лучше? Спросить нейросеть', () => { load(); S.draw(); }, 's', 'zap', { disabled: !!S.wait })), S.err ? h('div', { class: 'err' }, S.err) : null);
}
/* проверка профилей Xray группы */
const CFG = {};
function configCard(pid) {
  if (!isAdmin()) return null;
  const S = CFG[pid] || (CFG[pid] = {}), url = `profiles/${pid}/config-check`;
  if (!S.d) return section('Проверка конфига Xray', lkWait(S, url));
  const d = S.d, LV = { bad: ['bad', 'исправить'], warn: ['warn', 'риск'], info: ['', 'можно лучше'] };
  if (!d.profiles.length) return null;
  const check = p => e => busyBtn(e, async () => { S.busy = p.uuid; render(); try { S.d = await api(url, 'POST', { uuid: p.uuid }); } catch (x) { toast('Не получилось', x.message, 'bad'); } S.busy = ''; render(); });
  return section('Проверка конфига Xray',
    h('p', { class: 'muted', style: 'margin:0 0 10px;font-size:13px' }, 'Нейросеть ищет в профиле опасные, нерабочие и заметные для блокировок настройки. Ключи, пароли и пользователи ей не уходят. Сама она ничего не меняет.'),
    !d.ready ? h('div', { class: 'chips', style: 'margin-bottom:22px' }, btn('Подключить нейросеть', () => go('settings/connections'), 's', 'key')) :
    h('div', { style: 'display:grid;gap:10px;margin-bottom:22px' }, d.profiles.map(p => h('div', { class: 'sheet', style: 'padding:14px 16px;display:grid;grid-template-columns:minmax(0,1fr);gap:10px' },
      h('div', { style: 'display:flex;gap:10px;align-items:center;flex-wrap:wrap' }, h('div', { style: 'flex:1 1 160px;min-width:0' }, h('b', { style: 'display:block' }, p.name || 'Профиль'),
          h('span', { class: 'faint', style: 'font-size:13px' }, [pl(p.nodes, 'нода', 'ноды', 'нод'), p.res ? `${p.res.who}, ${ago(p.res.at * 1000)}` : 'не проверялся', p.res && p.res.old ? 'с тех пор конфиг изменился' : ''].filter(Boolean).join(' · '))),
        btn(S.busy === p.uuid ? 'Проверяю…' : p.res ? 'Проверить снова' : 'Проверить', check(p), 's', 'refresh', { disabled: !!S.busy })),
      p.res ? [h('div', null, p.res.summary || (p.res.items.length ? '' : 'Замечаний нет.')), p.res.items.map(x => h('details', { class: 'more-opts' }, h('summary', { style: 'padding:4px 0' }, x.title, h('span', { class: 'st ' + LV[x.level][0], style: 'margin-left:8px' }, LV[x.level][1])),
        h('div', { style: 'display:grid;gap:4px;padding:4px 0 6px' }, x.where ? h('div', { class: 'faint mono', style: 'font-size:13px;overflow-wrap:anywhere' }, x.where) : null, h('div', null, x.why), x.fix ? h('div', null, h('b', null, 'Как исправить: '), x.fix) : null)))] : null))));
}
