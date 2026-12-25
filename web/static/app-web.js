'use strict';
/* Вход через обычный браузер: раздел настроек и выход; сам экран входа — login.html и app-login.js. Настройка — только из Telegram. */

/* вход кончился или его закрыли — экран входа (login.html); перезагружаем не чаще раза в 10 секунд, чтобы не ходить по кругу */
function webGate() {
  clearTimeout(pollTimer);
  let at = 0; try { at = +sessionStorage.getItem('bn:gate') || 0; sessionStorage.setItem('bn:gate', Date.now()); } catch (e) { /* без хранилища */ }
  if (Date.now() - at < 10000) { D.err = new Error('Вход закончился. Обновите страницу и войдите снова.'); D.err.status = 403; D.loading = false; render(true); return; }
  location.reload();
}
async function webLogout() {
  try { await api('web/logout', 'POST', {}); } catch (e) { toast('Не получилось выйти', e.message, 'bad'); return; }
  location.reload();
}

/* ── раздел настроек ── */
/* установка на рабочий стол: Chrome и Edge отдают кнопку сами, на iPhone — только через «Поделиться» */
let pwaAsk = null;
const pwaOn = () => matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
if (WEB) {
  addEventListener('beforeinstallprompt', e => { e.preventDefault(); pwaAsk = e; if (D.st) render(true); });
  addEventListener('appinstalled', () => { pwaAsk = null; toast('Ярлык добавлен'); render(true); });
}
function pwaBlock() {
  if (pwaOn()) return null;
  const ios = /iPhone|iPad/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  return [h('h4', { style: 'margin:22px 0 8px' }, 'Ярлык на рабочем столе'),
    h('p', { class: 'muted', style: 'margin:0 0 10px' }, 'Панель будет открываться отдельным окном, как приложение. ' + (pwaAsk ? '' : ios ? 'В Safari нажмите «Поделиться», потом «На экран «Домой»». В приложении понадобится войти ещё раз.' : 'В меню браузера выберите «Установить» или «Добавить на главный экран».')),
    pwaAsk ? h('div', { class: 'chips' }, btn('Установить', async () => { const p = pwaAsk; pwaAsk = null; p.prompt(); await p.userChoice.catch(() => {}); render(); }, 'primary', 'plus')) : null];
}
function setWeb() {
  const x = GD.web || (GD.web = { d: null, err: '', f: null });
  if (!x.d && !x.err) { api('web').then(d => { x.d = d; }).catch(e => { x.err = e.message; }).then(() => render(true)); return h('div', { class: 'sk', style: 'height:220px' }); }
  if (x.err) return empty('alert', 'Не загрузилось', x.err, btn('Повторить', () => { GD.web = null; render(); }, 'primary'));
  const d = x.d, addr = h('div', { class: 'chips', style: 'align-items:center;margin:0' }, h('span', { class: 'mono', style: 'overflow-wrap:anywhere' }, d.url), btn('Скопировать', () => copy(d.url, 'Адрес'), 's', 'copy'));
  if (d.admin) return h('div', { style: 'max-width:680px' },
    h('div', { class: 'list', style: 'margin-bottom:12px' }, switchRow('Разрешить пользователям', 'Каждый включает вход сам, в своих настройках, и придумывает логин и пароль', d.allowed, async v => {
      try { x.d = await api('web/allow', 'POST', { on: v }); toast(v ? 'Разрешено' : 'Выключено, все браузеры закрыты'); } catch (e) { toast('Не получилось', e.message, 'bad'); } render(); })),
    h('p', { class: 'muted', style: 'margin:0 0 18px' }, 'Вы, как администратор, входите только через Telegram: на сайте ваш вход закрыт.'),
    d.allowed ? [h('h4', { style: 'margin:0 0 8px' }, 'Адрес для пользователей'), addr,
      h('h4', { style: 'margin:22px 0 8px' }, 'Кто включил'), d.people.length ? h('div', { class: 'list' }, d.people.map(p => h('div', { class: 'li' }, avatar(p, 34),
        h('div', { class: 'grow', style: 'min-width:0' }, h('div', { class: 't' }, p.first_name || p.username || p.tg_id), h('div', { class: 's', style: 'white-space:normal' },
          [p.devices ? pl(p.devices, 'браузер', 'браузера', 'браузеров') : 'сейчас нигде не вошёл', p.confirm ? 'с подтверждением в Telegram' : 'без подтверждения'].join(' · ')))))) : h('p', { class: 'muted', style: 'margin:0' }, 'Пока никто.')] : null);
  const sess = d.sessions || [], drop = id => async () => { x.d = await api('web/drop', 'POST', id ? { id } : {}); toast(id ? 'Браузер закрыт' : 'Вышли везде'); if (WEB && !x.d.sessions.some(s => s.cur)) return location.reload(); render(); };
  const devices = sess.length ? [h('h4', { style: 'margin:22px 0 8px' }, 'Где вы вошли'), h('div', { class: 'list' }, sess.map(s => h('div', { class: 'li' }, h('div', { class: 'grow', style: 'min-width:0' },
    h('div', { class: 't', style: 'white-space:normal' }, s.name, s.cur ? h('span', { class: 'faint' }, ' · этот') : null), h('div', { class: 's', style: 'white-space:normal' }, `${s.ip} · был ${ago(s.seen * 1000)}`)),
    btn('Закрыть', e => busyBtn(e, drop(s.id)), 's ghost')))), sess.length > 1 ? h('div', { class: 'chips', style: 'margin-top:10px' }, btn('Выйти везде', e => busyBtn(e, drop('')), 's')) : null] : null;
  if (WEB) return h('div', { style: 'max-width:680px' }, h('p', { class: 'muted', style: 'margin:0 0 14px' }, `Вы вошли как ${d.login}. Логин, пароль и запасные коды меняются в Telegram, в этом же разделе.`),
    h('div', { class: 'chips' }, btn('Выйти', webLogout, '', 'x')), pwaBlock(), devices);
  if (!d.allowed) return empty('globe', 'Вход через браузер выключен', 'Администратор пока не разрешил его.');
  const f = x.f || (x.f = { login: d.login, password: '', confirm: d.confirm, err: '' });
  const show = r => { x.d = r; x.f = null; if (r.codes) webCodes(r.codes); };
  const save = e => busyBtn(e, async () => { f.err = ''; try { const was = d.on; show(await api('web', 'POST', { login: f.login, password: f.password, confirm: f.confirm })); toast(was ? 'Сохранено' : 'Вход через браузер включён'); } catch (er) { f.err = er.message; } render(); });
  return h('div', { style: 'max-width:680px' },
    h('p', { class: 'muted', style: 'margin:0 0 14px' }, 'Панель можно открыть на компьютере без Telegram. Придумайте логин и пароль. Браузер можно запомнить на 30 дней.'),
    h('div', { class: 'sheet form', style: 'padding:16px' },
      fld('Логин', h('input', { class: 'inp', 'data-k': 'web-l', value: f.login, autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false', placeholder: 'например, ivan', oninput: e => { f.login = e.target.value; } }), 'Латинские буквы и цифры, от 3 символов.'),
      fld(d.on ? 'Новый пароль' : 'Пароль', h('input', { class: 'inp', 'data-k': 'web-p', type: 'password', autocomplete: 'new-password', value: f.password, placeholder: d.on ? 'пусто — оставить прежний' : 'от 10 символов', oninput: e => { f.password = e.target.value; } }),
        d.on ? 'После смены пароля все браузеры выйдут, войдёте заново.' : 'Не берите пароль от других сайтов.'),
      h('label', { style: 'display:flex;align-items:center;gap:12px' }, toggle(f.confirm, v => { f.confirm = v; }, 'Подтверждать вход в Telegram'), h('span', null, h('b', null, 'Подтверждать вход в Telegram'), h('span', { class: 'muted', style: 'display:block;font-size:13px' }, 'Бот спросит «это вы?». Без этого для входа хватит одного пароля.'))),
      f.err ? h('div', { class: 'err', role: 'alert' }, f.err) : null,
      h('div', { class: 'chips', style: 'margin:0;padding:0' }, btn(d.on ? 'Сохранить' : 'Включить', save, 'primary'),
        d.on ? btn('Выключить', () => confirmAct({ title: 'Выключить вход через браузер?', ok: 'Выключить', cls: 'danger solid', icon: ['globe', 'warn'], text: 'Все браузеры выйдут, логин, пароль и запасные коды удалятся. В Telegram всё останется как есть.', fn: async () => { show(await api('web', 'DELETE')); toast('Выключено'); render(); } }), 'ghost') : null)),
    d.on ? [h('h4', { style: 'margin:22px 0 8px' }, 'Адрес'), addr,
      h('h4', { style: 'margin:22px 0 8px' }, 'Запасные коды'), h('p', { class: 'muted', style: 'margin:0 0 10px' }, `Осталось ${d.codes_left}. Код нужен, когда Telegram не открывается и подтвердить вход нечем. Каждый срабатывает один раз.`),
      h('div', { class: 'chips' }, btn('Создать новые', () => confirmAct({ title: 'Создать новые коды?', ok: 'Создать', icon: ['key', 'warn'], text: 'Прежние коды перестанут действовать.', fn: async () => { show(await api('web/codes', 'POST', {})); render(); } }), 's', 'refresh')), devices] : null);
}
function webCodes(codes) {
  modal({ title: 'Запасные коды', icon: ['key', 'run'], body: h('div', null,
    h('p', { class: 'muted', style: 'margin:0 0 12px' }, 'Сохраните их сейчас: больше бот их не покажет. Нужны, чтобы войти, когда Telegram недоступен.'),
    h('div', { class: 'mono', style: 'display:grid;grid-template-columns:repeat(auto-fill,minmax(120px,1fr));gap:8px 16px;font-size:15px' }, codes.map(c => h('span', null, c)))),
  actions: [{ l: 'Скопировать', fn: async () => { try { await navigator.clipboard.writeText(codes.join('\n')); toast('Коды скопированы'); } catch (e) { toast('Не скопировалось', 'Выделите коды и скопируйте вручную', 'bad'); } } }, { l: 'Сохранил', cls: 'primary', fn: c => c() }] });
}
