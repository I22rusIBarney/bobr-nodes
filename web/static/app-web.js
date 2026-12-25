'use strict';
/* Вход через обычный браузер: экран входа (/web) и раздел настроек. Настройка — только из Telegram. */

function webLogin(note) {
  clearTimeout(pollTimer);
  UI.login = true; UI.wiz = null; Object.assign(D, { st: null, nodes: {}, rent: {}, detail: {}, jobs: [], mon: null, wallet: null });
  layers.slice().forEach(c => { try { c(); } catch (e) { /* окно уже закрыто */ } });
  const st = { code: false, wait: '' }, box = h('div', { class: 'sheet form', style: 'padding:20px;width:100%;max-width:400px' });
  const err = h('div', { class: 'err', role: 'alert' }, note || '');
  const inp = (k, label, attrs) => fld(label, h('input', { class: 'inp', 'data-k': 'wl-' + k, name: k, ...attrs }));
  const val = k => (box.querySelector(`[name="${k}"]`) || {}).value || '';
  const enter = () => { UI.login = false; D.loading = true; D.err = null; Object.keys(AT).forEach(k => delete AT[k]); render(); loadAll(true); };
  const wait = async id => {
    st.wait = id;
    for (let i = 0; i < 110 && st.wait === id; i++) {
      await new Promise(r => setTimeout(r, 2500));
      let r; try { r = await api('web/login/' + id); } catch (e) { continue; }
      if (st.wait !== id) return;
      if (r.state === 'ok') return enter();
      if (r.state !== 'wait') { st.wait = ''; draw(); err.textContent = r.state === 'denied' ? 'Вход отклонён в Telegram.' : 'Время вышло. Войдите ещё раз.'; return; }
    }
    if (st.wait === id) { st.wait = ''; draw(); err.textContent = 'Время вышло. Войдите ещё раз.'; }
  };
  const send = e => busyBtn(e, async () => {
    err.textContent = ''; st.login = val('username');
    const code = st.code ? val('code') : '';
    if (!st.login || !val('password')) { err.textContent = 'Введите логин и пароль'; return; }
    if (st.code && !code.trim()) { err.textContent = 'Введите запасной код'; return; }
    try {
      const r = await api('web/login', 'POST', { login: st.login, password: val('password'), code });
      if (r.state === 'ok') return enter();
      st.sent = r.sent; wait(r.id); draw();
    } catch (x) { err.textContent = x.message; }
  });
  const draw = () => {
    if (st.wait) return box.replaceChildren(h('h2', { style: 'margin:0;font-size:20px' }, 'Подтвердите вход'),
      h('p', { class: 'muted', style: 'margin:0' }, st.sent ? 'Бот прислал вам вопрос в Telegram. Нажмите «Да, это я», и панель откроется сама.' : 'Бот не смог написать вам в Telegram. Вернитесь и войдите по запасному коду.'),
      h('div', { class: 'chips', style: 'margin:0' }, btn('Войти по запасному коду', () => { st.wait = ''; st.code = true; draw(); }, 's'), btn('Отмена', () => { st.wait = ''; draw(); }, 's ghost')));
    const go_ = btn('Войти', send, 'primary');
    box.replaceChildren(inp('username', 'Логин', { value: st.login || '', autocomplete: 'username', autocapitalize: 'none', spellcheck: 'false' }),
      inp('password', 'Пароль', { type: 'password', autocomplete: 'current-password' }),
      st.code ? inp('code', 'Запасной код', { class: 'inp mono', placeholder: 'xxxxx-xxxxx', autocomplete: 'one-time-code', autocapitalize: 'none', spellcheck: 'false' }) : '',
      err, h('div', { class: 'chips', style: 'margin:0;align-items:center' }, go_, btn(st.code ? 'Без кода' : 'Нет Telegram под рукой', () => { st.login = val('username'); st.code = !st.code; draw(); }, 's ghost')));
    box.onkeydown = e => { if (e.key === 'Enter' && e.target.tagName === 'INPUT') { e.preventDefault(); go_.click(); } };
  };
  draw();
  applyTheme();
  $('#ov').replaceChildren();
  $('#app').replaceChildren(h('main', { class: 'web-in' }, h('img', { src: '/static/logo.png', alt: '', width: 72, height: 72 }), h('h1', null, 'Bobr Nodes'), box,
    h('p', { class: 'faint', style: 'max-width:400px;text-align:center;font-size:13px;margin:0' }, 'Логин и пароль придумываются в боте: «Настройки → Вход через браузер». Там же можно сменить забытый пароль.')));
  const f = box.querySelector('input'); if (f && innerWidth >= 720) f.focus();
}
async function webLogout() {
  try { await api('web/logout', 'POST', {}); } catch (e) { toast('Не получилось выйти', e.message, 'bad'); return; }
  webLogin();
}

/* ── раздел настроек ── */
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
  const sess = d.sessions || [], drop = id => async () => { x.d = await api('web/drop', 'POST', id ? { id } : {}); toast(id ? 'Браузер закрыт' : 'Вышли везде'); if (WEB && !x.d.sessions.some(s => s.cur)) return webLogin(); render(); };
  const devices = sess.length ? [h('h4', { style: 'margin:22px 0 8px' }, 'Где вы вошли'), h('div', { class: 'list' }, sess.map(s => h('div', { class: 'li' }, h('div', { class: 'grow', style: 'min-width:0' },
    h('div', { class: 't', style: 'white-space:normal' }, s.name, s.cur ? h('span', { class: 'faint' }, ' · этот') : null), h('div', { class: 's', style: 'white-space:normal' }, `${s.ip} · был ${ago(s.seen * 1000)}`)),
    btn('Закрыть', e => busyBtn(e, drop(s.id)), 's ghost')))), sess.length > 1 ? h('div', { class: 'chips', style: 'margin-top:10px' }, btn('Выйти везде', e => busyBtn(e, drop('')), 's')) : null] : null;
  if (WEB) return h('div', { style: 'max-width:680px' }, h('p', { class: 'muted', style: 'margin:0 0 14px' }, `Вы вошли как ${d.login}. Логин, пароль и запасные коды меняются в Telegram, в этом же разделе.`),
    h('div', { class: 'chips' }, btn('Выйти', webLogout, '', 'x')), devices);
  if (!d.allowed) return empty('globe', 'Вход через браузер выключен', 'Администратор пока не разрешил его.');
  const f = x.f || (x.f = { login: d.login, password: '', confirm: d.confirm, err: '' });
  const show = r => { x.d = r; x.f = null; if (r.codes) webCodes(r.codes); };
  const save = e => busyBtn(e, async () => { f.err = ''; try { const was = d.on; show(await api('web', 'POST', { login: f.login, password: f.password, confirm: f.confirm })); toast(was ? 'Сохранено' : 'Вход через браузер включён'); } catch (er) { f.err = er.message; } render(); });
  return h('div', { style: 'max-width:680px' },
    h('p', { class: 'muted', style: 'margin:0 0 14px' }, 'Панель можно открыть на компьютере без Telegram. Придумайте логин и пароль, браузер запомнится на 30 дней.'),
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
