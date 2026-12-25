const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const els={},timers=new Map();
let number=0;
function element(){
 const hooks={},classes=new Set(),props={};
 return {
   dataset:{},value:'',type:'text',style:{setProperty(){}},querySelector(){return element()},
   classList:{contains:v=>classes.has(v),toggle:(v,f)=>f?classes.add(v):classes.delete(v),add:v=>classes.add(v),remove:v=>classes.delete(v)},
   setAttribute(k,v){props[k]=v},getAttribute(k){return props[k]},removeAttribute(k){delete props[k]},
   addEventListener(name,fn){(hooks[name]??=[]).push(fn)},
   fire(name){for(const fn of hooks[name]||[])fn()},
   focus(){const old=doc.activeElement;doc.activeElement=this;if(old!==this){old?.fire('blur');this.fire('focus')}},
   getAnimations(){return []},animate(){},reset(){}
 }
}
const doc={getElementById:id=>els[id]??=element(),addEventListener(){}};
doc.getElementById("words").parentElement=element();
const context=vm.createContext({document:doc,window:{addEventListener(){}},matchMedia:()=>({matches:false}),createBeaver(){},requestAnimationFrame:cb=>cb(),setTimeout:(fn,delay)=>{timers.set(++number,{fn,delay});return number},clearTimeout:id=>timers.delete(id),clearInterval(){},setInterval(){return 0},Date,Math,sessionStorage:{getItem(){return null},setItem(){},removeItem(){}},location:{reload(){}},fetch:async()=>{throw Error('сети в тесте нет')},encodeURIComponent});
for(const name of ['jokes','login'])vm.runInContext(fs.readFileSync(__dirname+'/../../web/static/app-'+name+'.js','utf8'),context);
const jokes=vm.runInContext('beaverJokes',context);
function wait(ms=550){for(const [id,t] of Array.from(timers))if(t.delay<=ms&&timers.has(id)){timers.delete(id);t.fn()}}
const {password,login,words,friend,code}=els;password.type='password';
function type(txt){login.focus();login.value=txt;login.fire('input');login.fire('keyup')}
type('Я  ЛОХ!!!');assert.equal(words.textContent,'Я  ЛОХ!!!');wait(549);assert.equal(friend.dataset.mood,undefined);wait();
assert.equal(friend.dataset.mood,'heart');assert.equal(words.textContent,'Не гони на моего пользователя!');assert.equal(login.value,'Я  ЛОХ!!!');
type('я_лох');wait();assert.notEqual(words.textContent,'Не гони на моего пользователя!');
type('Бобёр, ты лох!');wait();assert.equal(friend.dataset.mood,'wink');assert.equal(words.textContent,'А кто тогда настроил тебе ноды?');
type('я лох');type('я лохматый');wait();assert.equal(words.textContent,'я лохматый');
for(const normal of ['лохматый','неплохо','admin_07','wolf@root.io','Barney','молодец42','ты лох123','я не лох','<b>лох</b>','kotik77','vpn-ivan','user_12','ivan'])assert.equal(jokes.find(normal),undefined);
for(const key of ['я лох','бобр ты идиот','я тупой','дурак','я устал','иди лесом','блин','бобр','я люблю тебя','спасибо','пРиВеТ','admin','root','пароль','забыл пароль','test','кто ты','ноды упали','пусти','я гений','404','клод','обними','помощь','ВПН','анекдот','Wi-Fi','как дела?','капибара','с наступающим!','логин'])assert.ok(jokes.find(key),key);
type('я лох');password.focus();password.value='root';password.fire('input');wait();
assert.equal(words.textContent,'Ничего не вижу!');assert.ok(friend.classList.contains('private'));assert.equal(friend.dataset.mood,undefined);
els.reveal.onclick();wait();assert.equal(words.textContent,'Честно, я не подглядываю!');
type('я лох');password.value='x';els.backup.onclick();code.focus();code.value='бобр';code.fire('input');wait();assert.equal(words.textContent,'Ничего не вижу!');assert.equal(friend.dataset.mood,undefined);
console.log('PASS',vm.runInNewContext(fs.readFileSync(__dirname+'/../../web/static/app-jokes.js','utf8').replace('return {find,next};','return [rules.length,rules.flatMap(r=>r[2]).length];')+';beaverJokes'),'rules & replies');
