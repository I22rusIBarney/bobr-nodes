'use strict';
/* Экран входа через браузер (/web): бобр смотрит на логин, а на пароле закрывает глаза. Рисует его app-beaver.js,
   ответы на фразы в поле логина — app-jokes.js. Пароль и запасной код бобр не читает: он знает только, какое поле активно. */
const byId=id=>document.getElementById(id);
const login=byId('login'), pass=byId('password'), code=byId('code'), eye=byId('reveal');
const friend=byId('friend'), words=byId('words'), bubble=words.parentElement;
const form=byId('loginForm'), next=byId('next'), spare=byId('spare');
const motion=matchMedia('(prefers-reduced-motion: reduce)');
const note=byId('scribble');
let played=false,sceneTimers=[];
// Сценка всегда одна и та же: символы в ней — реквизит, с настоящим паролем и его длиной не связаны
const beats=[
  [0,'cover','Ничего не вижу!',''],
  [650,'peek','Записываю…',''],
  [1000,'write','Записываю…','Q'],
  [1200,'write','Записываю…','Qw'],
  [1400,'write','Записываю…','Qw…'],
  [1950,'zap','АЙ!','Qw…'],
  [2400,'erase','Всё, зачеркнул!','Qw…'],
  [3150,'cover','Это был список покупок!',''],
  [4900,'','Ничего не вижу!','']
];
function stopScene(){
  sceneTimers.forEach(clearTimeout);
  sceneTimers=[];
  delete friend.dataset.act;
  note.hidden=true;
  note.textContent='';
  note.classList.remove('crossed');
}
function canPlay(){
  return mode==='login' && document.activeElement===pass && pass.type==='password' &&
    !motion.matches && !document.hidden && !friend.classList.contains('alarm');
}
function playScene(){
  if(!canPlay())return;
  stopScene();
  cancelReply();
  clearTimeout(resetQuip);
  played=true;
  for(const [delay,act,line,prop] of beats){
    const show=()=>{
      if(!canPlay()){stopScene();return}
      if(!act){stopScene();sync(false);return}
      friend.dataset.act=act;
      note.textContent=prop;
      note.hidden=!prop;
      note.classList.toggle('crossed',act==='erase');
      say(line,act!=='write'&&act!=='erase');
    };
    if(delay===0)show();
    else sceneTimers.push(setTimeout(show,delay));
  }
}
let stopTalk,resetQuip,mode='login',quip=0;
let replyTimer,composing=false;
function cancelReply(){
  clearTimeout(replyTimer);
  delete friend.dataset.mood;
}
function afterTyping(){
  if(composing||mode!=='login'||document.activeElement!==login||secret()||document.hidden)return;
  const rule=beaverJokes.find(login.value);
  if(!rule)return;
  replyTimer=setTimeout(()=>{
    if(composing||mode!=='login'||document.activeElement!==login||secret()||document.hidden||
       beaverJokes.find(login.value)!==rule||friend.classList.contains('alarm'))return;
    const reply=beaverJokes.next(rule);
    friend.dataset.mood=reply.mood;
    look();
    say(reply.line);
  },550);
}
function say(line,animate=true){
  if(words.innerText===line)return;
  words.textContent=line;
  clearTimeout(stopTalk);
  friend.classList.add('talking');
  stopTalk=setTimeout(()=>friend.classList.remove('talking'),300);
  if(animate&&!motion.matches){
    bubble.getAnimations().forEach(a=>a.cancel());
    bubble.animate([{transform:'scale(.88)'},{transform:'scale(1.035)',offset:.65},{transform:'none'}],{duration:245});
  }
}
function look(x=0,y=0){
  friend.style.setProperty('--x',x+'px');
  friend.style.setProperty('--y',y+'px');
}
/* приветствие по времени суток и под Новый год */
const now=new Date(),newYear=now.getMonth()===11&&now.getDate()>=20||now.getMonth()===0&&now.getDate()<=10;
const pick=list=>list[Math.floor(Math.random()*list.length)];
function hello(){
  const hour=new Date().getHours();
  if(hour<5)return 'Не спится?\nДавай логин.';
  if(newYear)return (now.getMonth()?'С наступающим!':'С Новым годом!')+'\nКакой у тебя логин?';
  return (hour<11?'Доброе утро!':hour<18?'Привет!':'Добрый вечер!')+'\nКакой у тебя логин?';
}
function secret(){
  return document.activeElement===pass||document.activeElement===code||document.activeElement===eye||pass.type==='text';
}
function sync(animate=true){
  if(friend.dataset.act&&canPlay())return;
  stopScene();
  cancelReply();
  clearTimeout(resetQuip);
  const blind=secret(),typing=document.activeElement===login&&!blind;
  friend.classList.toggle('private',blind);
  friend.classList.toggle('reading',typing);
  if(typing)look(Math.min(3,(login.selectionStart||0)*.44-2),3.1);
  else look();
  if(friend.classList.contains('alarm')&&document.activeElement?.getAttribute('aria-invalid')==='true')return;
  friend.classList.remove('alarm');
  if(blind)return say(pass.type==='text'?'Честно, я не подглядываю!':'Ничего не вижу!',animate);
  if(mode==='code')return say('Запасной ход?\nЗнаю такой!');
  if(mode==='confirm')return say('Загляни в Telegram!');
  if(mode==='done')return say(pick(['С возвращением!','Заходи, плотина открыта!','Ноды по тебе скучали!']));
  if(login.value.trim()){
    const chars=Array.from(login.value.trim());
    const name=chars.length>18?'…'+chars.slice(-16).join(''):chars.join('');
    say(typing?name:'Привет, '+name+'!',animate);
  }else say(typing?'Слушаю тебя!':hello(),animate);
}
function showPass(visible){
  pass.type=visible?'text':'password';
  eye.setAttribute('aria-pressed',String(visible));
  eye.setAttribute('aria-label',visible?'Скрыть пароль':'Показать пароль');
}
eye.addEventListener('pointerdown',e=>e.preventDefault());
eye.onclick=()=>{stopScene();showPass(pass.type==='password');pass.focus({preventScroll:true});sync()};
for(const el of [pass,login,code,eye]){
  el.addEventListener('focus',()=>{
    if(el===login)showPass(false);
    sync();
    if(el===pass)strokes=0;
  });
  el.addEventListener('blur',()=>requestAnimationFrame(()=>{
    if(![pass,eye].includes(document.activeElement))showPass(false);
    sync();
  }));
}
pass.addEventListener('blur',stopScene);
motion.addEventListener?.('change',()=>sync(false));
function clearErrors(){
  friend.classList.remove('alarm');
  byId('error').textContent=byId('codeError').textContent='';
  for(const field of [login,pass,code])field.removeAttribute('aria-invalid');
}
login.addEventListener('compositionstart',()=>{composing=true;cancelReply()});
login.addEventListener('compositionend',()=>{composing=false;sync(false);afterTyping()});
login.addEventListener('input',()=>{clearErrors();sync(false);afterTyping()});
for(const el of [code,pass])el.addEventListener('input',()=>{clearErrors();sync()});
// сценка — когда человек уже печатает. Считаем нажатия, само поле не читаем
let strokes=0;
pass.addEventListener('input',e=>{
  if(e&&e.inputType&&!e.inputType.startsWith('insert'))return;
  if(++strokes>=4&&!played)playScene();
});
for(const event of ['keyup','click','select'])login.addEventListener(event,()=>{
  if(document.activeElement===login&&!friend.dataset.mood)look(Math.min(3,(login.selectionStart||0)*.44-2),3.1);
});
window.addEventListener('pointermove',event=>{
  if(event.pointerType!=='mouse'||secret()||document.activeElement===login)return;
  const r=friend.getBoundingClientRect();
  const dx=event.clientX-r.left-r.width/2,dy=event.clientY-r.top-r.height*.4;
  const d=Math.max(110,Math.hypot(dx,dy));
  look(3.2*dx/d,3.2*dy/d);
});
friend.onpointerdown=e=>e.preventDefault();
friend.onclick=()=>{
  if(canPlay()){playScene();return}
  cancelReply();
  clearTimeout(resetQuip);
  const jokes=['Бобро пожаловать!','Ноды на месте?','Грызу только дерево!','Лапы убрал от сервера. Твоя очередь.','Ещё клик, и я в отпуск.','Ладно, отпуск отменяется.','Щекотно!','Плотина сама себя не построит.','Осторожно, свежепогрызено.','Я на удалёнке. Из леса.'];
  say(secret()?'Даю зуб, не смотрю!':jokes[quip++%jokes.length]);
  if(!motion.matches)friend.animate([{transform:'none'},{transform:'translateY(-8px) rotate(4deg)'},{transform:'none'}],{duration:340});
  resetQuip=setTimeout(sync,2400);
};
function invalid(field,text,line){
  stopScene();
  cancelReply();
  clearErrors();
  const err=field===code?"codeError":"error";
  field.setAttribute("aria-invalid","true");
  field.setAttribute("aria-describedby",err);
  byId(err).textContent=text;
  field.focus();
  stopScene();
  friend.classList.add("alarm");
  say(line||(field===login?"А логин?":field===code?"А запасной код?":"А пароль?"));
}
/* реплики на отказ: чем дальше, тем полезнее */
let chatter,misses=0;
const wrong=['Не узнаю тебя!','Глянь на раскладку!','Может, лишний пробел?','Я бобр, а не гадалка. Смени пароль в боте!'];
const waiting=['Жду. Грызу карандаш.','Там кнопка «Да, это я».','Telegram открыл? А то я тут один.','Загляни в Telegram!'];
function excuse(message){
  if(/соединени/i.test(message))return 'Кто перегрыз кабель?!';
  if(/много (попыток|запросов)/i.test(message))return 'Полегче! Клавиатура дымится.';
  return wrong[Math.min(misses++,wrong.length-1)];
}
/* ── настоящий вход. Логин и пароль живут только в памяти страницы, пока человек не вошёл ── */
const PEND='bn:login',LIVE=5*60e3;
let creds=null,asking=0;
async function call(path,body){
  let r;
  try{r=await fetch('/api/web/'+path,{method:body?'POST':'GET',body:body&&JSON.stringify(body),headers:{'Content-Type':'application/json','X-Web':'1'}})}
  catch(e){throw new Error('Нет соединения с ботом. Проверьте интернет.')}
  let j=null;try{j=await r.json()}catch(e){/* не JSON */}
  if(!r.ok)throw new Error(j&&j.detail||'Ошибка '+r.status);
  return j;
}
const store=v=>{try{v?localStorage.setItem(PEND,JSON.stringify(v)):localStorage.removeItem(PEND)}catch(e){/* без хранилища */}};
async function busy(button,fn){
  if(button.disabled)return;
  button.disabled=true;
  try{await fn()}finally{button.disabled=false}
}
function screen(page,text){
  stopScene();
  clearInterval(chatter);
  mode=page;
  if(page!=='confirm'){asking++;store(null)}
  clearErrors();
  showPass(false);
  byId('nextError').textContent='';
  code.value='';
  if(page!=='login')pass.value='';
  next.hidden=page==='login';
  form.hidden=!next.hidden;
  spare.hidden=page!=='code';
  byId('back').hidden=page==='done';
  if(page==='login'){creds=null;(login.value?pass:login).focus();sync();return}
  const [title,desc,action]={
    confirm:['Подтвердите вход',text||'Бот прислал вопрос в Telegram. Нажмите «Да, это я», и панель откроется сама.',creds?'Войти по запасному коду':''],
    code:['Вход по запасному коду','Один из кодов, которые бот показал при включении входа. Каждый срабатывает один раз.',''],
    done:['Готово','Открываю панель…','']
  }[page];
  byId('heading').textContent=title;
  byId('desc').textContent=desc;
  const swap=byId('change');
  swap.hidden=!action;
  swap.textContent=action;
  if(page==='code')code.focus();else next.focus({preventScroll:true});
  sync();
  if(page==='confirm'){   // ждать скучно — бобр развлекает
    let i=0;
    chatter=setInterval(()=>{if(!document.hidden)say(waiting[i++%waiting.length])},9000);
  }
}
function enter(){
  creds=null;
  screen('done');
  setTimeout(()=>location.reload(),motion.matches?0:900);
}
/* ждём ответа в Telegram; на телефоне страница засыпает, пока открыт Telegram, — номер запроса переживает и перезагрузку, и закрытие приложения */
async function waitFor(id,since){
  const turn=++asking;
  while(turn===asking&&Date.now()-since<LIVE){
    let r=null;
    try{r=await call('login/'+encodeURIComponent(id))}catch(e){/* связь пропала — спросим ещё раз */}
    if(turn!==asking)return;
    if(r&&r.state==='ok')return enter();
    if(r&&r.state!=='wait'){
      screen('login');
      return invalid(pass,r.state==='denied'?'Вход отклонён в Telegram.':'Время вышло. Войдите ещё раз.',r.state==='denied'?'Говорят, это не ты!':'Я заждался!');
    }
    await new Promise(done=>setTimeout(done,2000));
  }
  if(turn===asking){screen('login');invalid(pass,'Время вышло. Войдите ещё раз.','Я заждался!')}
}
function filled(){
  if(!login.value.trim()){invalid(login,'Введите логин');return false}
  if(!pass.value){invalid(pass,'Введите пароль');return false}
  return true;
}
form.onsubmit=e=>{
  e.preventDefault();
  if(!filled())return;
  busy(form.querySelector('.primary'),async()=>{
    const mine={login:login.value.trim(),password:pass.value,keep:byId('keep').checked};
    try{
      const r=await call('login',mine);
      if(r.state==='ok')return enter();
      creds=mine;
      const since=Date.now();
      screen('confirm',r.sent?'':'Бот не смог написать вам в Telegram. Войдите по запасному коду.');
      store({id:r.id,since});
      waitFor(r.id,since);
    }catch(x){invalid(pass,x.message,excuse(x.message))}
  });
};
spare.onsubmit=e=>{
  e.preventDefault();
  if(!code.value.trim())return invalid(code,'Введите запасной код');
  busy(spare.querySelector('.primary'),async()=>{
    try{await call('login',{...creds,code:code.value});enter()}
    catch(x){invalid(code,x.message,/код/i.test(x.message)?'Что-то не то!':excuse(x.message))}
  });
};
byId('change').onclick=()=>screen('code');
byId('backup').onclick=()=>{
  if(!filled()){byId('error').textContent='Сначала логин и пароль, потом запасной код';return}
  creds={login:login.value.trim(),password:pass.value,keep:byId('keep').checked};
  screen('code');
};
byId('back').onclick=()=>screen('login');
byId('help').onclick=()=>byId('info').showModal();
byId('close').onclick=()=>byId('info').close();
byId('info').onclick=e=>{if(e.target===byId('info')&&e.target.getBoundingClientRect().top>e.clientY)byId('info').close()};
window.addEventListener('pagehide',()=>{stopScene();pass.value=code.value='';showPass(false);sync(false)});
document.addEventListener('visibilitychange',()=>{if(document.hidden){showPass(false);sync(false)}});
// Keep the mascot and both fields together above an on-screen keyboard.
if(window.visualViewport){
  const viewport=window.visualViewport;
  let height=Math.max(viewport.height,innerHeight);
  function fitKeyboard(){
    if(viewport.scale!==1)return;
    const editing=document.activeElement instanceof HTMLInputElement;
    if(!editing)height=Math.max(viewport.height,innerHeight);
    const compact=editing&&height-viewport.height>110&&viewport.width<=760;
    if(document.body.classList.toggle('typing',compact)&&viewport.height>=340)
      window.scrollTo(0,0);
  }
  viewport.addEventListener('resize',fitKeyboard);
  document.addEventListener('focusin',fitKeyboard);
  document.addEventListener('focusout',()=>requestAnimationFrame(fitKeyboard));
}
/* Caps Lock: частая причина «неверного» пароля. Смотрим только на саму клавишу, не на то, что набрано */
let caps=false;
pass.addEventListener('keydown',e=>{
  const on=!!(e&&e.getModifierState&&e.getModifierState('CapsLock'));
  if(on&&!caps&&pass.type==='password'){played=true;stopScene();setTimeout(()=>{if(document.activeElement===pass&&!friend.classList.contains('alarm'))say('Caps Lock включён!')},0)}
  caps=on;
});
/* скучно — засыпает, тронули — просыпается */
let nap;
function awake(){
  clearTimeout(nap);
  if(friend.dataset.mood==='sleep'){
    cancelReply();
    say(pick(['А? Что? Я не спал!','Я просто моргал. Долго.']));
    clearTimeout(resetQuip);
    resetQuip=setTimeout(sync,2200);
  }
  nap=setTimeout(()=>{
    if(mode!=='login'||secret()||document.hidden||login.value||friend.classList.contains('alarm'))return;
    clearTimeout(resetQuip);
    look();
    friend.dataset.mood='sleep';
    say(pick(['Хр-р-р… осина…','Хр-р-р… берёзка…']));
  },30000);
}
for(const event of ['pointermove','pointerdown','keydown'])window.addEventListener(event,awake,{passive:true});
awake();
if(newYear)friend.dataset.hat='1';
createBeaver(friend.querySelector('canvas'),friend,motion);
if(document.activeElement!==login)sync(false);
try{
  const was=JSON.parse(localStorage.getItem(PEND)||'null');
  if(was&&Date.now()-was.since<LIVE){screen('confirm');waitFor(was.id,was.since)}else if(was)store(null)
}catch(e){/* без хранилища */}
