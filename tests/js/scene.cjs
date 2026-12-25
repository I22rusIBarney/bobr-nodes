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
const {password,login,words,friend,code,scribble}=els;
password.type='password';
function advance(ms){
 for(const [id,t] of Array.from(timers))if(t.delay<=ms&&timers.has(id)){timers.delete(id);t.fn()}
}
password.focus();
assert.equal(friend.dataset.act,undefined);assert.equal(words.textContent,'Ничего не вижу!');
for(let i=0;i<3;i++){password.fire('input');assert.equal(friend.dataset.act,undefined)}
password.fire('input');
assert.equal(friend.dataset.act,'cover');
assert.equal(words.textContent,'Ничего не вижу!');
Object.defineProperty(password,'value',{get(){throw Error('Scene read the password')},configurable:true});
for(const [ms,act,prop] of [[650,'peek',''],[1000,'write','Q'],[1200,'write','Qw'],[1400,'write','Qw…'],[1950,'zap','Qw…'],[2400,'erase','Qw…'],[3150,'cover',''],[4900,undefined,'']]){
 advance(ms);
 password.fire('input');
 assert.equal(friend.dataset.act,act);
 assert.equal(scribble.textContent,prop);
 assert.equal(scribble.classList.contains('crossed'),ms===2400);
 assert.equal(scribble.hidden,!prop);
}
assert.equal(words.textContent,'Ничего не вижу!');
login.focus();password.focus();advance(2000);assert.equal(friend.dataset.act,undefined);
friend.onclick();advance(1450);assert.equal(scribble.textContent,'Qw…');
els.reveal.onclick();advance(6000);assert.equal(scribble.hidden,true);assert.equal(friend.dataset.act,undefined);
assert.equal(words.textContent,'Честно, я не подглядываю!');
els.reveal.onclick();friend.onclick();advance(1300);login.focus();advance(6000);
assert.equal(scribble.hidden,true);assert.equal(friend.dataset.act,undefined);assert.equal(words.textContent,'Слушаю тебя!');
password.focus();vm.runInContext('motion.matches=true;played=false',context);friend.onclick();advance(2000);assert.equal(friend.dataset.act,undefined);
vm.runInContext('motion.matches=false',context);
delete password.value;password.value='';login.value='Demo';
friend.onclick();advance(1300);els.loginForm.onsubmit({preventDefault(){}});advance(6000);assert.equal(friend.dataset.act,undefined);assert.equal(scribble.hidden,true);assert.equal(words.textContent,'А пароль?');
password.focus();password.fire('input');friend.onclick();advance(1500);password.value='x';els.backup.onclick();code.focus();advance(6000);assert.equal(scribble.hidden,true);assert.equal(friend.dataset.act,undefined);
console.log('PASS scene, no password reads, eye, blur, replay, reduced motion, validation, backup');
