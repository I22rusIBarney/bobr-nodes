'use strict';
/* ═════════ Обновление серверов: ход, очередь, прошлые обновления ═════════
   Главная — что сейчас и что требует внимания; auto/os-queue — кто следующий и чем закончилось; auto/os-log — прошлые разы. */
const OS_STEP = { check: 'Проверяет пакеты', install: 'Ставит пакеты', reboot: 'Перезагружается', link: 'Ждёт связь с панелью' };
const osSrv = n => pl(n, 'сервер', 'сервера', 'серверов'), osMin = s => s < 90 ? 'минуты' : s < 5400 ? pl(Math.round(s / 60), 'минуты', 'минут', 'минут') : `${dec((s / 3600).toFixed(1))} ч`;
const osLong = s => s < 60 ? `${Math.max(1, Math.round(s))} с` : `${Math.round(s / 60)} мин`;
const osRes = x => x.error ? 'не обновился' : x.skip ? 'пропущен' : (x.n ? pl(x.n, 'пакет', 'пакета', 'пакетов') : 'всё свежее') + (x.rebooted ? ', перезагружен' : '');
const osCell = x => x.error ? 'b' : x.skip ? '' : 'o';
const osBar = (done, now, rest) => h('span', { class: 'mn-bar os-bar', 'aria-hidden': 'true' }, done.map(x => h('i', { class: osCell(x) })), now ? h('i', { class: 'n' }) : null, Array.from({ length: rest }, () => h('i')));
/* пока идёт и страница открыта — спрашиваем раз в 4 секунды */
let osTimer = 0;
function osWatch(g, a) {
  clearTimeout(osTimer);
  if (!(a.os_last || {}).running) return;
  osTimer = setTimeout(async () => {
    const r = parse(); if (r.name !== 'group' || !/^\d+\/auto\/os(-queue)?$/.test(r.arg) || !r.arg.startsWith(g.id + '/')) return;
    if (!document.hidden) try { a.os_last = await api(`profiles/${g.id}/os`); a.os_runs = null; } catch (e) { /* связь моргнула — спросим ещё раз */ }
    render(true); osWatch(g, a);
  }, 4000);
}
const osPost = async (g, a, body, said) => { a.os_last = await api(`profiles/${g.id}/os`, 'POST', body); a.os_runs = null; render(); if (said) toast(said); };
const osRebootText = 'Нода пропадёт на минуту-две, следующая — когда эта вернулась.';
/* числа для хода: место текущего в очереди, прогноз по настоящей скорости этого и прошлых раз */
function osNow(S) {
  const done = S.done || [], L = S.live || {}, cur = S.now ? (S.rest || [])[0] : null, wait = (S.rest || []).slice(cur ? 1 : 0), total = done.length + (S.rest || []).length;
  const t = S.time || Date.now() / 1000, el = L.since ? Math.max(0, t - L.since) : 0, first = cur ? Math.max(60, (S.avg || 0) - el) : 0;
  return { done, L, cur, wait, total, el, left: S.avg ? first + wait.length * S.avg : 0, at: i => S.avg ? new Date((t + first + i * S.avg) * 1000).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' }) : '' };
}
const osStop = (g, a, N) => a.os_last.halting ? h('p', { class: 'muted', style: 'margin:0' }, N.cur ? `Остановится, когда закончит ${N.cur.name}` : 'Останавливается')
  : btn('Остановить', () => confirmAct({ title: 'Остановить обновление?', ok: 'Остановить', text: [N.cur ? `${N.cur.name} бот доделает: прерывать установку пакетов нельзя.` : 'Новые серверы бот не тронет.', N.wait.length ? `Останется без обновления: ${osSrv(N.wait.length)}. Продолжить можно в любой момент.` : ''].filter(Boolean),
    fn: () => osPost(g, a, { stop: true }) }), 's');
/* что требует внимания после обновления: ошибки, перезагрузка, не дошла очередь */
function osTrouble(g, a, S) {
  const bad = (S.done || []).filter(x => x.error), need = (S.done || []).filter(x => x.need && !x.error), own = need.filter(x => x.self), boot = need.filter(x => !x.self && x.uuid), rest = S.rest || [], again = bad.filter(x => x.uuid);
  const block = (title, text, rows, act) => h('div', { class: 'sheet os-att' }, h('div', { class: 'os-h' }, h('span', { class: 'ic-tile ns-bad' }, ic('alert')), h('div', { class: 'grow' }, h('b', null, title), text ? h('small', null, text) : null)), rows, act);
  return [bad.length ? block(`Не обновились: ${osSrv(bad.length)}`, '', h('div', { class: 'os-errs' }, bad.map(x => h('div', null, h('b', null, x.name), h('span', null, osWhy(x.error))))),
      again.length ? btn(again.length > 1 ? 'Повторить для них' : 'Повторить', e => busyBtn(e, () => osPost(g, a, { pick: again.map(x => x.uuid) }, 'Пробую ещё раз').catch(x => toast('Не получилось', x.message, 'bad'))), 's', 'refresh') : null) : null,
    rest.length ? block(S.cut ? 'Обновление прервалось' : `Не дошла очередь: ${osSrv(rest.length)}`, S.cut ? `Бот перезапускался. Осталось: ${osSrv(rest.length)}` : (S.stopped || []).length ? 'Одна нода не вернулась на связь, остальные бот не трогал' : 'Вы остановили обновление', null,
      btn('Продолжить', e => busyBtn(e, () => osPost(g, a, { pick: rest.map(x => x.uuid) }, 'Продолжаю').catch(x => toast('Не получилось', x.message, 'bad'))), 's', 'up')) : null,
    boot.length ? block(`Ждут перезагрузки: ${osSrv(boot.length)}`, 'Новое ядро стоит, но заработает после неё', h('p', { class: 'os-names' }, boot.map(x => x.name).join(', ')),
      btn(boot.length > 1 ? 'Перезагрузить по одному' : 'Перезагрузить', () => confirmAct({ title: `Перезагрузить ${osSrv(boot.length)}?`, ok: 'Перезагрузить', text: [osRebootText], fn: () => osPost(g, a, { reboot: boot.map(x => x.uuid) }, 'Перезагружаю') }), 's', 'refresh')) : null,
    own.length ? block('Перезагрузите сами', 'Там стоит бот или панель', h('p', { class: 'os-names' }, own.map(x => x.name).join(', '))) : null,
    (S.noway || []).length ? block(`Нет входа по SSH: ${osSrv(S.noway.length)}`, 'Укажите доступ в «Настройках» ноды', h('p', { class: 'os-names' }, S.noway.join(', '))) : null];
}
function osPage(g, a, save) {
  const S = a.os_last || {}, to = p => () => go(`group/${g.id}/auto/${p}`); osWatch(g, a);
  const run = () => confirmAct({ title: 'Обновить систему на серверах?', icon: ['up', 'run'], ok: 'Обновить', text: ['Все ноды группы на связи, по одному серверу. Займёт от нескольких минут до часа и больше, итог придёт в Telegram.',
    a.os_reboot ? 'Если серверу нужна перезагрузка, бот её сделает: нода пропадёт на минуту-две.' : 'Перезагружать серверы бот не будет.'], fn: () => osPost(g, a, {}, 'Обновление началось') });
  let top;
  if (S.running) {
    const N = osNow(S);
    top = h('div', { class: 'sheet go-card os-top sg-t-ok' }, h('div', { class: 'os-t' }, h('b', null, N.total ? `${N.done.length} из ${N.total}` : 'Готовится'), N.left && N.total ? h('span', null, `ещё около ${osMin(N.left)}`) : null),
      N.total ? osBar(N.done, N.cur, N.wait.length) : null,
      h('div', { class: 'os-now' }, h('span', { class: 'os-spin', 'aria-hidden': 'true' }), h('div', { class: 'grow' }, h('b', null, N.cur ? N.cur.name : N.L.why || 'Собирает список серверов'), N.cur ? h('small', null, (OS_STEP[N.L.step] || 'Начинает') + (N.L.pct ? `, ${N.L.pct}%` : '')) : null), N.cur ? h('span', { class: 'os-el' }, osLong(N.el)) : null),
      h('div', { class: 'os-go' }, N.total ? btn(N.wait.length ? `Очередь: ${N.wait.length}` : 'Подробнее', to('os-queue'), 's') : null, osStop(g, a, N)));
  } else {
    const done = S.done || [], ok = done.filter(x => !x.error && !x.skip), n = ok.reduce((s, x) => s + (x.n || 0), 0), sec = ok.reduce((s, x) => s + (x.sec || 0), 0), all = done.length + (S.rest || []).length;
    top = h('div', { class: 'sheet go-card os-top sg-t-ok' }, !done.length ? [h('div', { class: 'os-t' }, h('b', null, 'Ещё не запускали')), h('p', { class: 'muted', style: 'margin:0' }, 'Бот поставит свежие пакеты Ubuntu и Debian, по одному серверу.')]
      : [h('div', { class: 'os-t' }, h('b', null, ok.length === all ? `${osSrv(all)} в порядке` : `${ok.length} из ${all} в порядке`)), osBar(done, null, (S.rest || []).length),
        h('p', { class: 'muted', style: 'margin:0' }, `Обновлялись ${ago(S.at * 1000)}. ` + (n ? `Поставлено: ${pl(n, 'пакет', 'пакета', 'пакетов')}` + (sec ? `, из них безопасность ${sec}` : '') : 'Всё уже было свежее') + '.')],
      h('div', { class: 'os-go' }, btn('Обновить сейчас', run, 'primary', 'up'), done.length ? btn('По серверам', to('os-queue'), '') : null));
  }
  return [top, S.running ? null : osTrouble(g, a, S), h('div', { class: 'ns-g' }, 'Само по расписанию'),
    h('div', { class: 'list', style: 'margin-bottom:18px' }, switchRow('Обновлять раз в неделю', a.os ? whenText(a.os_day, a.os_hour) + ', по часам этого устройства' : 'Docker и ваши настройки бот не трогает', a.os, v => save({ os: v })),
      a.os ? h('div', { class: 'li' }, h('div', { class: 'chips', style: 'margin:0;padding:0' }, daySel(a, a.os_day, x => save({ os_day: x })), hourSel(a.os_hour, x => save({ os_hour: x })))) : null,
      switchRow('Перезагружать, если нужно', 'Для нового ядра: нода пропадёт на минуту-две. Сервер с ботом или панелью бот не перезагружает', a.os_reboot, v => save({ os_reboot: v }))),
    h('div', { class: 'list' }, hubRow(['clock', 'Прошлые обновления', 'Когда и что поставилось', to('os-log')]))];
}
const osLine = x => h('div', { class: 'li os-li' }, h('span', { class: 'os-m ' + (osCell(x) || 's') }, x.error ? ic('x') : x.skip ? null : ic('check')), h('div', { class: 'grow' }, h('div', { class: 't' }, x.name), x.error || x.skip ? h('div', { class: 's', style: 'white-space:normal' }, x.error ? osWhy(x.error) : x.skip) : null),
  x.error ? null : h('span', { class: 'os-r' }, osRes(x)));
function osQueue(g, a, st) {
  const S = a.os_last || {}, N = osNow(S), few = (rows, key, n, fn) => { const all = st[key]; return [h('div', { class: 'list', style: 'margin-bottom:' + (rows.length > n ? '10px' : '18px') }, (all ? rows : rows.slice(0, n)).map(fn)), rows.length > n ? h('div', { class: 'chips', style: 'margin-bottom:18px' }, btn(all ? 'Свернуть' : `Ещё ${osSrv(rows.length - n)}`, () => { st[key] = !all; render(); }, 's ghost')) : null]; };
  osWatch(g, a);
  if (!S.running) return N.done.length ? [h('p', { class: 'muted', style: 'margin:0 0 14px' }, `Сейчас обновление не идёт. Последнее — ${ago(S.at * 1000)}.`), few([...N.done].sort((x, y) => !!y.error - !!x.error), 'qd', 30, osLine)] : empty('check', 'Очередь пуста', 'Здесь будет видно, кто обновляется и кто следующий.', btn('К обновлению', () => go(`group/${g.id}/auto/os`), 'primary'));
  const steps = ['check', 'install', ...(a.os_reboot || N.L.step === 'reboot' ? ['reboot'] : []), 'link'], names = { check: 'Проверка пакетов', install: 'Установка', reboot: 'Перезагрузка, если понадобится', link: 'Связь с панелью' }, at = steps.indexOf(N.L.step);
  return [h('div', { class: 'ns-g' }, 'Сейчас'), h('div', { class: 'sheet os-cur sg-t-ok' }, h('div', { class: 'os-h' }, h('div', { class: 'grow' }, h('b', null, N.cur ? N.cur.name : N.L.why || 'Собирает список серверов')), h('span', { class: 'os-el' }, osLong(N.el))),
      N.cur ? h('ol', { class: 'os-steps' }, steps.map((k, i) => h('li', { class: i < at ? 'ok' : i === at ? 'on' : '', 'aria-current': i === at ? 'step' : null }, h('i', null, i < at ? ic('check') : null), h('span', null, k === 'reboot' && i === at ? 'Перезагрузка' : names[k]), i === at && N.L.pct ? h('b', null, N.L.pct + '%') : null))) : null, h('div', { style: 'margin-top:14px' }, osStop(g, a, N))),
    N.wait.length ? [h('div', { class: 'ns-g' }, 'Дальше'), N.left ? h('p', { class: 'muted', style: 'margin:0 0 10px' }, `Время примерное: сервер занимает около ${osMin(S.avg)}.`) : null,
      few(N.wait, 'qw', 5, x => { const i = N.wait.indexOf(x); return h('div', { class: 'li os-li' }, h('span', { class: 'os-m s' }, N.done.length + 2 + i), h('div', { class: 'grow' }, h('div', { class: 't' }, x.name)), N.at(i) ? h('span', { class: 'os-r' }, '≈ ' + N.at(i)) : null); })] : null,
    N.done.length ? [h('div', { class: 'ns-g' }, 'Готово'), few([...N.done].reverse(), 'qd', 5, osLine)] : null];
}
function osLog(g, a, st) {
  if (!a.os_runs) { if (st.logErr) return empty('alert', 'Не загрузилось', st.logErr, btn('Повторить', () => { st.logErr = ''; render(); }, 'primary'));
    if (!st.logL) { st.logL = true; api(`profiles/${g.id}/os?log=1`).then(r => { a.os_runs = r.runs || []; }).catch(e => { st.logErr = e.message; }).then(() => { st.logL = false; render(true); }); } return h('div', { class: 'sk', style: 'height:240px' }); }
  if (!a.os_runs.length) return empty('clock', 'Пока пусто', 'Здесь появятся обновления серверов: когда были и чем закончились.');
  const open = st.logO || (st.logO = {});
  return a.os_runs.map(r => { const done = r.done || [], ok = done.filter(x => !x.error && !x.skip), n = ok.reduce((s, x) => s + (x.n || 0), 0), all = done.length + (r.left || 0), t = new Date((r.started || r.at) * 1000);
    return h('details', { class: 'sheet hub-fold os-run', open: open[r.at] || null, ontoggle: e => { open[r.at] = e.target.open; } }, h('summary', null, h('span', { class: 'grow' }, h('b', null, t.toLocaleDateString('ru-RU', { day: 'numeric', month: 'long' }) + ', ' + t.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })),
      h('small', null, `${ok.length === all ? osSrv(all) : `${ok.length} из ${pl(all, 'сервера', 'серверов', 'серверов')}`}, ${n ? pl(n, 'пакет', 'пакета', 'пакетов') : 'всё свежее'}` + (r.started && r.at - r.started > 90 ? ` · ${osLong(r.at - r.started)}` : '')), osBar(done, null, r.left || 0)), ic('chevD')),
      h('div', { class: 'list' }, [...done].sort((x, y) => !!y.error - !!x.error).map(osLine))); });
}
