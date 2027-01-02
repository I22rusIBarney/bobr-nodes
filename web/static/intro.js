/* Заставка при открытии кабинета: бобр печатает, пока грузятся данные, и показывает итог — галочка или «!» при аварии.
   Весь рисунок — здесь, на сетке 176×164. Раз в день или когда показать ещё нечего; нажатие пропускает. */
(function (scope) {
  'use strict';
  const W=176, H=164, BG='#0d0f0a';
  const {min,max,round,floor,abs,sqrt,cos}=Math;
  const sat=v=>min(1,max(0,v));
  const ease=x=>{x=sat(x);return x*x*(3-2*x)};
  const pulse=(v,d,w)=>1-ease(abs(v-d)/w);
  const colors={
    normal:['#b8f04a','#32471d','#68992a','#a6dd3d','#a1cf40','#67872b','#384d1e','#222e14','#dcff9c','#303f20','#6a8b31','#668631','#455136'],
    pending:['#c9c7d1','#333039','#504a58','#726d7b','#aaa2b5','#726582','#42384c','#242131','#e4dfea','#34323a','#807d82','#7a737e','#4c4851'],
    alert:['#ff9149','#5a2a19','#bd5126','#ff793e','#ff7840','#aa4729','#6e331c','#392014','#ffe1a3','#562614','#bd522c','#a44628','#663426']
  };
  function paint(c, t, readyAt=Infinity, mode='normal') {
    const alert=mode==='alert';
    const [accent,low,mid,high,w1,w2,w3,w4,spark,track,lead,trail,dim]=colors[mode];
    const done=t-readyAt;
    const dx=24;
    const ink='#0b0910', black='#110d18', cloth='#2d2737',edge='#54465d',shine='#73617c';
    const brown='#612515', ginger='#b44d1d',rust='#da6927',orange='#f4913d',muzzle='#ffb65f',ivory='#fff0c8';
    const rect=(x,y,w,h,color)=>{c.fillStyle=color;c.fillRect(x+dx,y,w,h)};
    function poly(color,p) {
      let top=200,bottom=-200;
      for(let j=1;j<p.length;j+=2){top=min(top,p[j]);bottom=max(bottom,p[j])}
      for(let y=top;y<bottom;y++){
        let cuts=[];
        for(let i=0,k=p.length-2;i<p.length;k=i,i+=2){
          let a=p[i+1],b=p[k+1];
          if((a>y)!==(b>y))cuts.push(round(p[i]+(y+.5-a)*(p[k]-p[i])/(b-a)))
        }
        cuts.sort((a,b)=>a-b);
        for(let i=0;i<cuts.length;i+=2)rect(cuts[i],y,cuts[i+1]-cuts[i],1,color)
      }
    }
    function both(draw){
      draw(-1);c.save();c.translate(W,0);c.scale(-1,1);draw(1);c.restore();
    }
    function shift(x,y,draw){c.save();c.translate(x,y);draw();c.restore()}
    function circle(x,y,r,color,strip=false){
      for(let v=-r;v<=r && y+v<116;v++){
        const w=round(sqrt(r*r-v*v));
        if(strip && v>14 && (v%6===0 || v>27 && v%6===1 || v>37 && v%6===2)) continue;
        rect(x-w,y+v,2*w,1,color)
      }
    }
    c.clearRect(0,0,W,H);
    const flash=pulse(done,106,140), enter=ease(t/210);
    const powered=done>=86;
    const pop=round(22*(1-enter)-4*pulse(t,210,90));
    const key=(a)=>max(pulse(t,a,82),t>=800?pulse((t-800)%820,a,82):0);
    const tap1=key(315)*(1-ease(done/55)),tap2=max(key(485)*(1-ease(done/65)),pulse(done,62,70));
    const bob=round(2*tap1+2*tap2-3*pulse(done,166,107));
    const r=round(46+10*enter+2*flash);
    if(done>=65 && done<420) {
      const wave=round(54+11*(1-(1-sat((done-65)/355))**2));
      const cl=done<148?w1:done<230?w2:done<315?w3:w4;
      circle(64,66,wave,cl);
      c.globalCompositeOperation='destination-out';circle(64,66,wave-1,BG);c.globalCompositeOperation='source-over'
    }
    const fill=powered?accent: t<70?low:t<145?mid:high;
    circle(64,66,r,fill,true);
    // Stepped digital traces outside the silhouette.
    both((d)=>{
      const x=round((t/13+(d===1?10:4))%26);
      const lit=powered?spark:accent;
      for(const [a,y,k] of [[-11,48,1],[-19,65,0],[-13,82,2]]){
        let s=a+(k===0?0:1);
        const j=(x+7*k)%26;
        if(!powered){
          rect(s,y,11,2,track);
          if(j<13)rect(s+j-1,y,min(4,14-j),2,j<6?lead:lit)
        }else if(done<283){
          const xx=s+10-round(12*sat((done-90)/190));
          rect(xx,y,max(1,6-floor((done-80)/37)),2,done<190?lit:trail)
        }
      }
    });
    // Hoodie and arms.
    both(d=>{
      poly(ink,[64,68,31,68,17,85,11,104,14,113,22,118,64,118]);
      poly(cloth,[55,78,28,76,19,88,16,96,23,90,31,90,37,96,40,86,54,92]);
      poly(edge,[29,76,17,87,16,93,22,84,31,79]);
      rect(36,81,2,10,ink);rect(36,81,1,9,edge);rect(36,90,1,2,shine);rect(38,85,7,1,ink);
      const hit=d<0?tap1:tap2;
      shift(0,round(4*hit+2*(1-enter)),()=>{
        poly(ink,[13,97,23,91,32,91,39,95,41,111,21,114,11,111,11,102]);
        poly(cloth,[13,101,22,93,30,93,32,95,24,95,16,102,14,110,13,110]);
        rect(20,95,4,1,edge);
        poly(brown,[23,100,30,97,42,97,43,107,39,109,23,109]);
        poly(ginger,[25,101,30,98,42,98,42,105,34,107,25,107]);
        rect(28,100,5,1,rust);rect(27,101,2,2,rust);
        rect(31,103,4,1,ink);rect(34,102,2,1,ink);rect(32,106,6,1,ink)
      });
    });
    const blink=max(pulse(t,168,60),t>1100?pulse((t-1100)%1750,280,79):0);
    const startle=alert?pulse(done,140,126):0;
    const h=pop+bob-round(4*startle)+(t>910 && done<0?round(cos(t/230)):0);
    const gaze=done>98?0:1;
    shift(alert?round(2*pulse(done,83,60)-2*pulse(done,188,68)):0,h,()=>{
      both((d)=>{
        poly(ink,[64,15,58,15,51,19,44,25,41,25,40,23,33,23,27,29,27,35,30,40,24,48,18,59,18,68,21,72,31,80,48,86,59,89,64,90]);
        // Ear with a stepped rim.
        poly(ginger,[29,30,34,25,39,25,44,30,44,37,35,42,29,36]);
        poly(rust,[29,30,34,25,39,25,42,28,34,27,30,32,30,36,29,35]);
        poly(brown,[32,31,35,29,39,29,42,34,35,39,32,36]);
        rect(35,31,4,2,'#421912');
        // Hood, outer fold and reflected edges.
        poly(ink,[64,16,57,17,45,25,38,33,30,39,23,52,19,61,19,69,39,79,64,87]);
        poly(cloth,[64,16,59,16,52,21,45,26,45,30,54,26,59,26,51,31,39,36,27,49,21,59,20,67,23,71,35,79,55,85,64,87]);
        poly(edge,[64,16,58,16,51,21,46,26,53,22,58,19,64,18]);
        poly(edge,[21,59,25,51,35,40,43,36,34,43,25,55,21,65]);
        poly(ink,[64,32,58,32,50,35,37,43,27,55,22,63,23,69,32,76,48,82,57,87,64,88]);
        poly(brown,[64,38,59,38,53,41,47,42,39,47,33,54,29,61,29,68,33,73,43,77,52,81,59,86,64,86]);
        poly(ginger,[64,44,61,42,55,45,48,45,41,49,35,56,30,63,31,69,36,73,44,77,53,80,59,83,64,83]);
        poly(orange,[64,62,58,60,48,60,44,57,39,58,33,62,32,68,36,72,43,76,54,77,59,74,64,72]);
        poly(muzzle,[64,63,56,61,47,61,44,59,40,59,35,63,34,69,40,73,48,75,56,75,59,72,64,71]);
        rect(36,63,3,2,'#ffd088');
        // Whiskers.
        rect(39,62,7,1,ink);rect(44,63,4,2,ink);
        rect(38,67,3,1,ink);rect(40,66,6,1,ink);rect(44,67,3,1,ink);
        rect(41,71,3,1,ink);rect(43,70,4,1,ink);
        // Eyebrows and eyelids.
        if(alert){
          // Worried brow, two quick glances, then a startled stare.
          const lift=round(2*startle);
          shift(0,-lift,()=>{
            rect(45,46,5,2,ink);rect(49,45,5,2,ink);rect(53,44,4,2,ink);rect(55,43,2,1,ink)
          });
          if(blink>.5 && done<0){
            rect(44,55,13,2,ink);rect(46,54,9,1,ink)
          }else{
            const rad=powered?8:7;
            circle(51,56,rad,ink);circle(51,56,rad-1,ivory);
            const glance=done<0?round(-2*pulse(t%885,278,132)+2*pulse(t%885,494,144)):0;
            const x=51-d*glance+1,y=done<0?57:55+round(2*ease((done-180)/120));
            rect(x-2,y-2,4,5,ink);rect(x-3,y-1,6,3,ink);
            rect(x-1,y-1,2,2,'#fffdf5');
          }
        }else{
        const y=round((d<0?-2:1)*pulse(done,185,158)+blink);
        shift(-2,0,()=>{
        shift(0,y,()=>{
          rect(47,46,8,1,ink);rect(45,47,3,1,ink);rect(54,47,3,1,ink);
          rect(56,48,2,1,ink);
        });
        if(blink>.5 || (d===1 && done>=90 && done<=218)){
          rect(44,55,10,2,ink);rect(42,56,3,2,ink);rect(53,56,3,2,ink)
        }else{
          const high=done>=112?1:0;
          rect(42,54-high+gaze,15,2,ink);rect(44,53-high+gaze,12,1,ink);
          rect(47,54-high+gaze,9,4+high,ink);rect(48,58+gaze,7,1,ink);
          rect(52,55-high+gaze,2,2,ivory);
        }
        });
        }
        // Mouth and incisors.
        rect(63,65,1,6,ink);rect(58,70,6,2,ink);
        if(alert){
          rect(55,72,4,1,ink);rect(53,73,3,1,ink);
        }else{
          rect(56,69,3,1,ink);rect(54,68,3,1,ink);rect(54,67,2,1,ink)
        }
        rect(58,71,6,9,ink);rect(60,79,4,2,ink);
        rect(59,72,4,6,ivory);rect(60,78,3,1,ivory);rect(59,72,4,1,'#e9b880');
      });
      poly(ink,[56,59,59,56,69,56,72,59,72,63,66,67,62,67,56,63]);
      poly('#46251f',[57,59,60,57,68,57,71,59,70,62,66,65,62,65,58,62]);
      rect(59,58,9,2,'#8e5c4c');rect(60,58,4,1,'#edc3a6');
      if(alert && done>48){
        const y=46+round(11*ease((done-50)/424));
        shift(86,y,()=>{
          poly(ink,[0,-2,4,5,4,7,2,9,-2,9,-3,7,-3,5]);
          rect(0,1,1,2,ivory);rect(-1,3,3,5,ivory);rect(-2,5,5,2,'#ffdea4');rect(-1,4,1,2,'#ffffff')
        });
      }
    });
    // Chassis.
    rect(16,115,96,4,ink);rect(23,119,82,1,cloth);
    rect(37,87,54,29,ink);rect(39,86,50,1,ink);
    rect(38,89,52,24,edge);rect(40,87,48,27,edge);rect(40,87,48,1,shine);
    rect(39,90,50,22,'#1b1522');rect(41,89,46,24,'#1b1522');
    rect(36,114,56,2,edge);rect(56,114,16,1,cloth);rect(37,114,10,1,shine);
    if(done<0){
      const step=floor(t/124)%5;
      for(let j=0;j<5;j++)rect(52+5*j,99,4,4,step===j?ivory:j<step?accent:dim)
    }else{
      if(alert){
        const led=flash>.88?'#ffcd79':'#ff6234';
        const height=round(12*ease(done/113));
        if(height>0){
          rect(61,92,6,min(7,height),led);
          if(height>7)rect(62,99,4,height-7,led);
          if(height===12)rect(63,104,2,1,led)
        }
        if(done>=120)rect(62,107,4,4,led);
        both(()=>{
          if(done>=93)rect(54,99,3,3,led);
          if(done>=143)rect(49,99,3,3,led)
        })
      }else{
      const k=floor(sat(done/139)*16)
      for(let i=0;i<=k;i++){
        const x=56+i,y=i<=5?100+i:105-(i-5);
        rect(x-1,y-1,3,3,flash>.86?'#e1ff9d':accent)
      }
    }
    }
    // Pixel lettering.
    const font={
      B:[30,17,17,30,17,17,30],o:[0,0,14,17,17,17,14],b:[16,16,30,17,17,17,30],r:[0,0,22,25,16,16,16],
      N:[17,25,25,21,19,19,17],e:[0,0,14,17,31,16,15],t:[0,8,30,8,8,9,6]
    }
    let x=19;
    for(const [j,l] of [...'BobrNet'].entries()){
      const color=j<4?'#f4f6ed':accent;
      for(let y=0;y<7;y++)for(let i=0;i<5;i++){
        if(font[l][y]&(16>>i))rect(x+i*2,131+y*2,3,2,color)
      }
      x+=13
    }
  }
  if(scope.BobrIntro) return;
  const store=(k,v)=>{try{return v===undefined?localStorage.getItem(k):v===null?localStorage.removeItem(k):localStorage.setItem(k,v)}catch{return null}};
  const DAY='bn:intro', OFF='bn:intro-off', day=()=>new Date().toDateString();
  const calm=()=>!!scope.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  let live=null;
  /* minimum — сколько бобр печатает, даже если всё готово; limit — дольше кабинет не закрываем */
  function open(minimum=620, limit=5000){
    if(live)return;
    const canvas=document.createElement('canvas'), ctx=canvas.getContext('2d');
    if(!ctx)return;
    canvas.width=W; canvas.height=H;
    // точка рисунка — целое число точек экрана, иначе пиксели разного размера
    const dpr=scope.devicePixelRatio||1, target=min(248,scope.innerWidth*.79,scope.innerHeight*.8*W/H), scale=max(1,round(target*dpr/W))/dpr;
    canvas.style.cssText='display:block;image-rendering:pixelated;width:'+W*scale+'px;max-width:96vw;height:auto';
    const layer=document.createElement('div');
    layer.id='intro'; layer.setAttribute('role','status'); layer.setAttribute('aria-label','Открываем BobrNet');
    layer.style.cssText='position:fixed;inset:0;z-index:2147483646;display:grid;place-items:center;overflow:hidden;background:'+BG;
    layer.append(canvas); paint(ctx,0,Infinity,'pending'); document.body.append(layer);
    const start=performance.now();
    let at=Infinity, mode='pending', hold=0, end={}, buzzed=false, tint=false, id=0, last=0;
    const timer=setTimeout(close,limit);
    function close(){
      if(live!==me)return;
      live=null; clearTimeout(timer); cancelAnimationFrame(id); scope.removeEventListener('pagehide',close); layer.remove();
    }
    function frame(now){
      if(live!==me)return;
      const t=max(0,now-start), since=t-at;
      if(since>=560+hold)return close();
      if(t-last>=30||(since>=138&&!buzzed)){paint(ctx,t,at,mode);last=t}
      if(!buzzed&&since>=138){buzzed=true; if(since<300&&!document.hidden)end.buzz?.()}      // вибрация — в тот же миг, что и галочка
      if(!tint&&since>=300+hold){tint=true; canvas.style.transition='opacity .16s ease-out'; canvas.style.opacity='0'; layer.style.transition='background-color .22s ease-in'; layer.style.backgroundColor=getComputedStyle(document.body).backgroundColor}      // светлая тема: перетекаем, а не вспыхиваем
      if(since>=420+hold){layer.style.pointerEvents='none'; layer.style.opacity=String(1-ease((since-420-hold)/140))}
      id=requestAnimationFrame(frame);
    }
    const me=live={close,
      hint(bad){if(at===Infinity)mode=bad?'alert':'normal'},
      ready(o){
        if(at!==Infinity)return;
        end=o||{}; mode=end.bad?'alert':'normal'; hold=end.bad?320:0;      // при аварии даём разглядеть «!»
        if(end.bad)layer.setAttribute('aria-label','BobrNet. Есть авария');
        at=max(performance.now()-start,minimum);
      }};
    layer.addEventListener('click',close); scope.addEventListener('pagehide',close,{once:true});
    id=requestAnimationFrame(frame);
  }
  const api=scope.BobrIntro=Object.freeze({
    can:()=>!calm(), on:()=>store(OFF)!=='1', set:v=>store(OFF,v?null:'1'), paint, open,
    /* при загрузке страницы: только в Telegram, не по кнопке из уведомления и не после обновления бота */
    start(){
      const tg=scope.Telegram?.WebApp;
      let again=null; try{again=sessionStorage.getItem('bn:reloaded')}catch{}
      if(!tg?.initData||!api.on()||calm()||again||new URLSearchParams(location.search).get('go'))return;
      if(store(DAY)===day()&&store('bn:cache'))return;
      store(DAY,day()); open();
    },
    /* данные с прошлого раза уже говорят, всё ли хорошо: красим бобра, итог — по свежим */
    hint(bad){live?.hint(bad)}, ready(o){live?.ready(o)}, cancel(){live?.close()},
  });
  if(document.body)api.start();
})(globalThis);
