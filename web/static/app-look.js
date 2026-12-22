'use strict';
/* Подписка глазами клиента и сравнение настроек двух групп нод — на вкладке проверки группы. */

const LK = {}, AB = {};
function lkLoad(box, url) {
  box.loading = true;
  api(url).then(d => { box.d = d; box.err = ''; }).catch(e => { box.err = e.message; }).then(() => { box.loading = false; render(true); });
}
const lkWait = (box, url) => box.err ? empty('alert', 'Не загрузилось', box.err, btn('Повторить', () => { box.err = ''; render(); })) : (box.loading || lkLoad(box, url), sk(90));

function lookCard(pid) {
  const S = LK[pid] || (LK[pid] = {}), url = `profiles/${pid}/look`;
  if (!S.d) return section('Глазами клиента', lkWait(S, url));
  const d = S.d;
  if (!d.sub) return null;
  const put = (b, msg) => async e => busyBtn(e, async () => { try { S.d = await api(url, 'POST', b); if (msg) toast(msg); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(true); });
  const set = async b => { try { S.d = await api(url, 'POST', b); } catch (x) { toast('Не получилось', x.message, 'bad'); } render(true); };
  const KIND = { json: 'конфиг Xray', links: 'ссылки', mihomo: 'конфиг Mihomo' };
  const st = r => r.never ? ['', 'не отдаётся'] : r.err || r.why ? ['bad', 'проблема'] : ['ok', 'в порядке'];
  const links = d.rows.some(r => r.type === 'links' && r.id !== 'mihomo');
  return section('Глазами клиента',
    h('p', { class: 'muted', style: 'margin:0 0 10px;font-size:13px' }, 'Раз в час бот скачивает эту подписку как приложения и пишет, если серверов стало меньше или конфиг сломан.'),
    h('div', { class: 'list', style: 'margin-bottom:10px' },
      d.rows.map(r => { const [c, t] = st(r); return h('div', { class: 'li' },
        h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't' }, r.name),
          h('div', { class: 's', style: 'white-space:normal' }, r.err || [pl(r.n, 'сервер', 'сервера', 'серверов'), KIND[r.type], r.why].filter(Boolean).join(' · '))),
        h('span', { class: 'st ' + c, style: 'flex:none' }, t)); }),
      switchRow('Проверять каждый час', d.at ? 'последняя проверка ' + ago(d.at * 1000) : 'ещё не проверялась', !d.off, v => set({ off: !v })),
      switchRow('Представляться устройством', 'Нужно, если панель требует HWID. Займёт одно место в лимите устройств этого пользователя.', d.hwid, v => set({ hwid: v, run: 1 }))),
    d.rows.some(r => r.need) && !d.hwid ? h('p', { class: 'hint', style: 'margin:0 0 10px' }, 'Панель, похоже, отдаёт подписку только устройствам с HWID — включите «Представляться устройством».') : null,
    links ? h('p', { class: 'hint', style: 'margin:0 0 10px' }, 'Там, где приходят ссылки, правила из шаблонов до приложения не доходят. Чтобы роутинг заработал, в правилах ответов панели выберите для этого приложения тип XRAY_JSON.') : null,
    h('div', { class: 'chips', style: 'margin-bottom:22px' }, btn('Проверить сейчас', put({ run: 1 }, 'Проверил'), 's', 'refresh')));
}

function compareCard(pid) {
  const S = AB[pid] || (AB[pid] = {}), url = `profiles/${pid}/compare`;
  if (!S.d) return section('Сравнение настроек', lkWait(S, url));
  const d = S.d, t = d.test;
  if (t) {
    const r = t.res, col = (k, c) => h('div', { class: 'sheet', style: 'padding:14px 16px;min-width:0' + (r.better === k ? ';box-shadow:inset 0 0 0 2px var(--ok)' : '') },
      h('div', { class: 't', style: 'overflow-wrap:anywhere' }, t[k].name),
      h('b', { class: 'num', style: 'font-size:26px;display:block' }, r[k].bans),
      h('div', { class: 'muted', style: 'font-size:13px' }, plural(r[k].bans, 'блокировка', 'блокировки', 'блокировок')),
      h('div', { class: 'muted', style: 'font-size:13px;margin-top:6px' }, `${pl(r[k].nodes, 'нода', 'ноды', 'нод')} · ${dec(Math.round(r[k].days))} нодо-дней`),
      r[k].rate != null ? h('div', { class: 'muted', style: 'font-size:13px' }, `${dec(r[k].rate)} в мес. на ноду`) : null);
    const stop = () => confirmAct({ title: 'Убрать сравнение?', icon: ['trash', 'warn'], ok: 'Убрать', text: ['Подсчёт пропадёт. Ноды и их настройки не меняются.'],
      fn: async () => { S.d = await api(url, 'POST', { stop: 1 }); S.f = null; render(true); } });
    return section('Сравнение настроек',
      h('div', { style: 'display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:10px' }, col('a'), col('b')),
      h('p', { style: 'margin:0 0 4px' }, r.text),
      h('p', { class: 'muted', style: 'margin:0 0 12px;font-size:13px' }, t.told ? 'Срок вышел, подсчёт остановлен.' : r.left ? `Итог пришлю через ${pl(r.left, 'день', 'дня', 'дней')}.` : 'Итог пришлю сегодня.'),
      h('div', { class: 'chips', style: 'margin-bottom:22px' }, btn(t.told ? 'Новое сравнение' : 'Убрать', stop, 's')));
  }
  const intro = h('p', { class: 'muted', style: 'margin:0 0 10px;font-size:13px' }, 'Что помогает от блокировок: например, половине нод поставьте один сайт-донор, половине — другой. Бот посчитает, какие блокируют реже.');
  if (!S.f) return section('Сравнение настроек', intro, h('div', { class: 'chips', style: 'margin-bottom:22px' }, d.nodes.length < 2 ? h('span', { class: 'faint' }, 'Нужно хотя бы две ноды.')
    : btn('Сравнить две группы нод', () => { S.f = { a: '', b: '', of: {}, days: 14 }; render(); }, 's', 'plus')));
  const f = S.f, n = k => d.nodes.filter(x => f.of[x.addr] === k), cc = k => new Set(n(k).map(x => x.cc));
  const start = async e => busyBtn(e, async () => { try {
    S.d = await api(url, 'POST', { a: { name: f.a, addrs: n('a').map(x => x.addr) }, b: { name: f.b, addrs: n('b').map(x => x.addr) }, days: f.days }); S.f = null; toast('Начал считать', 'Меняйте на этих нодах только то, что сравниваете');
  } catch (x) { toast('Не получилось', x.message, 'bad'); } render(true); });
  const na = n('a').length, nb = n('b').length, mix = na && nb && [...cc('a')].sort().join() !== [...cc('b')].sort().join();
  return section('Сравнение настроек', intro, h('div', { class: 'sheet form', style: 'padding:16px;margin-bottom:22px' },
    fld('Группа А', h('input', { class: 'inp', maxlength: '40', 'data-k': 'aba', value: f.a, placeholder: 'Донор Microsoft', oninput: e => { f.a = e.target.value; } })),
    fld('Группа Б', h('input', { class: 'inp', maxlength: '40', 'data-k': 'abb', value: f.b, placeholder: 'Донор по стране', oninput: e => { f.b = e.target.value; } })),
    h('div', { class: 'fld' }, h('label', null, 'Ноды'), h('div', null, d.nodes.map(x => h('div', { style: 'display:flex;align-items:center;gap:10px;padding:6px 0' },
      h('div', { style: 'flex:1 1 0;min-width:0;overflow-wrap:anywhere' }, x.name),
      seg([{ v: 'a', l: 'А' }, { v: 'b', l: 'Б' }, { v: '', l: '—' }], f.of[x.addr] || '', v => { f.of[x.addr] = v; render(); }, x.name))))),
    fld('Сколько считать', optSel({ 7: '7 дней', 14: '14 дней', 30: '30 дней' }, String(f.days), v => { f.days = +v; }, 'Срок')),
    na && nb && (na < 3 || nb < 3) ? h('div', { class: 'hint' }, 'Нод мало: скорее всего, за срок наберётся слишком мало блокировок для вывода. Лучше от трёх в каждой группе.') : null,
    mix ? h('div', { class: 'hint' }, 'Страны в группах разные — тогда непонятно, помогли настройки или страна.') : null,
    h('div', { class: 'chips' }, btn('Начать', start, 'primary', null, { disabled: !na || !nb }), btn('Отмена', () => { S.f = null; render(); }))));
}
