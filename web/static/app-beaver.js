'use strict';
// Бобр 72 × 72: рисуется целыми пикселями на canvas. Состояния — классы и data-атрибуты у host (app-login.js)
function createBeaver(canvas,host,reduce){
 const c=canvas.getContext('2d');
 const ink='#0b090f',black='#130f17',cloth='#2a2432',edge='#54495b',thread='#77667b',
       fur='#c15b1f',light='#ffac5c',shade='#793116',cream='#ffedc5',lime='#b9ef48',orange='#ff7237';
 const box=(color,x,y,w,h)=>{c.fillStyle=color;c.fillRect(x,y,w,h)};
 function poly(color,...p){
   const ys=p.filter((_,i)=>i%2),max=Math.max(...ys);
   for(let y=Math.min(...ys);y<max;y++){
     const xs=[];
     for(let i=0,j=p.length-2;i<p.length;j=i,i+=2){
       if((p[i+1]>y)!==(p[j+1]>y))xs.push(Math.round(p[i]+(y+.5-p[i+1])*(p[j]-p[i])/(p[j+1]-p[i+1])));
     }
     xs.sort((a,b)=>a-b);
     for(let i=0;i<xs.length;i+=2)box(color,xs[i],y,xs[i+1]-xs[i],1);
   }
 }
 function both(draw){
   draw(false);c.save();c.translate(72,0);c.scale(-1,1);draw(true);c.restore();
 }
 function torso(){
   both(()=>{
     poly(ink,0,60,8,45,20,37,36,42,36,72,5,72,0,67);
     poly(cloth,1,62,8,47,19,44,12,56,9,55,5,59,3,65,1,65);
     poly(edge,3,58,8,47,14,44,9,49);
     poly(ink,4,58,11,52,15,51,17,56,10,55);
     box(thread,24,47,1,7);box(cream,10,53,1,2);box(cream,12,52,1,2);
   });
 }
 function hood(){
   both(()=>{
     poly(ink,36,0,32,0,20,8,13,6,9,9,9,14,12,18,4,30,4,37,11,45,29,53,36,53);
     poly(cloth,36,1,32,1,19,10,14,18,5,31,5,37,12,44,30,52,34,52,12,39,9,34,19,19,36,13);
     poly(edge,36,1,32,1,20,10,31,3,36,2);
     poly(edge,5,36,5,31,13,19,17,16,7,30);
     poly(ink,17,13,29,7,32,7,27,11,15,16);
     poly(ink,11,18,8,14,8,10,13,6,18,6,24,11,18,14);
     poly('#d9712b',12,17,9,14,9,10,13,7,18,7,22,11,19,13,16,12);
     poly(shade,13,16,11,13,12,10,17,10,19,12,16,13);
     box('#f79241',12,8,6,1);
     poly(ink,36,12,31,12,21,17,12,25,7,34,8,39,14,43,33,52,36,52);
     poly(shade,36,17,32,17,21,21,11,34,12,39,21,44,36,52);
     poly(fur,36,21,33,20,31,22,24,23,11,35,13,39,24,44,32,46,36,49);
     poly('#e77c34',12,34,15,32,20,31,17,38,12,39,14,36,11,36);
     poly(light,36,36,30,31,24,31,16,33,14,36,15,40,23,43,29,43,33,42,36,43);
     box(light,15,35,3,3);
     box(ink,19,33,5,1);box(ink,24,34,2,1);
     box(ink,19,37,3,1);box(ink,22,36,4,1);
     box(ink,21,40,2,1);box(ink,23,39,2,1);box(ink,25,38,1,1);
   });
   poly(shade,32,19,41,20,40,26);
 }
 function face(alarm,blink,x,y,chat,wink){
   both(right=>{
     const dx=right?-x:x;
     if(alarm){
       poly(ink,21,23,25,22,30,19,30,21,25,23,21,24);
       poly(ink,19,26,23,22,29,22,32,25,32,31,29,34,23,34,19,31);
       poly(cream,20,26,24,23,28,23,31,26,31,30,28,33,23,33,20,30);
       box(ink,24,26,4,4);box(cream,25,26,1,1);
     }else{
       poly(ink,21,24,24,22,29,22,31,24,30,24,28,23,24,23,22,24);
       box(ink,20,28,11,1);
       if(wink&&right){
         box(ink,22,27,6,1);
         box(ink,22,29,6,1);
       }else if(!blink){
         box(ink,21,27,9,1);
         box(ink,24+dx,28,6,3+y);
         box(ink,25+dx,31+y,4,1);
         box(cream,26+dx+(right?-1:1),28+y,2,1);
       }
     }
     const end=chat?48:47;
     poly(ink,36,39,31,39,29,37,27,37,30,40,31,40,31,end-2,33,end,36,end);
     box(cream,32,40,3,end-2-40);box(cream,33,end-2,2,1);
   });
   box(ink,35,35,2,6);
   poly(ink,31,32,34,30,40,30,43,32,43,35,38,38,35,38,31,35);
   poly('#4d2922',32,32,34,31,40,31,42,32,42,34,38,36,35,36,32,34);
   box('#a37966',34,31,5,1);box('#e4b490',34,31,3,1);
   if(alarm){box(cream,53,21,1,3);box(cream,52,23,3,2)}
 }
 function paws(t){
   both(right=>{
     const f=t*t*(3-2*t);
     c.save();
     c.translate(Math.round(9*f),Math.round((right?2:0)*(1-f)-32*f));
     if(t<.35){
       poly(ink,6,68,6,61,11,56,21,56,21,68);
       poly(shade,8,66,8,61,12,57,20,57,20,66);
       poly(fur,9,65,9,61,13,58,20,58,20,65);
       box(ink,12,61,3,1);box(ink,15,60,1,1);box(ink,14,64,5,1);
     }else{
       poly(ink,6,68,6,59,8,58,8,55,11,55,11,53,15,53,15,52,19,52,19,54,22,54,22,59,25,58,25,64,20,70,10,70);
       poly(fur,7,67,7,60,9,59,9,56,12,56,12,54,16,54,16,53,18,53,18,55,21,55,21,61,24,60,24,64,19,69,11,69);
       box(shade,11,56,1,5);box(shade,15,54,1,6);box(shade,18,55,1,5);
       box(light,9,56,2,1);box(light,12,54,3,1);box(light,16,53,2,1);box(light,19,55,2,1);
       poly(shade,8,64,14,67,20,67,24,63,19,69,11,69);
     }
     c.restore();
     if(t>=.35){
       const h=Math.round(68-32*f);
       poly(ink,3,65,8,h+4,17,h-2,29,h+2,24,63,15,70);
       poly(cloth,5,64,10,h+4,17,h,27,h+3,23,61,16,67);
       poly(edge,9,h+6,17,h,27,h+3,26,h+5,16,h+2);
       box(cream,15,h+4,1,2);box(cream,17,h+3,1,2);
     }
   });
 }
 function hat(){
   poly(ink,17,10,24,3,33,0,46,0,54,4,59,11,61,12,61,19,54,19,54,16,17,16);
   poly('#c8322b',20,11,26,4,34,1,45,1,53,5,57,12,54,13,49,11);
   poly('#8f1f22',45,3,53,6,57,12,54,13,50,9);
   poly('#e2574a',27,6,34,2,39,2,30,7);
   poly(cream,18,11,53,11,53,15,18,15);
   box('#d8c49a',18,14,35,1);
   poly(cream,55,13,60,13,60,18,55,18);box('#d8c49a',55,17,5,1);
 }
 function sparks(tick){
   both(right=>{
     c.save();
     c.translate(0,((tick+Number(right))%2)*2);
     poly('#ffbc22',5,9,13,22,8,21,12,30,1,16,6,17);
     poly('#fff4ab',6,13,10,20,6,19,9,25,3,18,8,19);
     box(cream,2,6,2,2);
     box('#ffdc45',11,4,2,5);box('#ffdc45',9,6,6,1);
     poly('#ffdd45',1,34,8,42,5,42,8,49,0,40,4,40);
     c.restore();
   });
 }
 function laptop(symbol,tick){
   box(ink,17,52,38,19);box(ink,15,69,42,3);
   poly(edge,17,53,19,51,53,51,55,53,55,68,53,70,19,70,17,68);
   box(thread,19,51,34,1);
   poly('#19161f',18,53,19,52,53,52,54,53,54,68,53,69,19,69,18,68);
   box(edge,16,70,40,1);box(cloth,31,70,10,1);
   if(symbol==='peek'||symbol==='write'){
     const shift=symbol==='write'?tick%3:0;
     box(lime,25,65,10+shift,1);
     c.save();c.translate(shift,shift%2);
     poly('#ffd354',34,64,35,60,42,53,45,56,38,63);
     poly(cream,34,64,35,60,38,63);
     poly('#ff827e',41,54,43,52,46,55,44,57);
     c.restore();
   }else if(symbol==='zap'){
     poly('#ffdf43',36,53,42,53,37,59,42,59,31,68,34,61,30,61);
   }else if(symbol==='erase'){
     poly('#ff7248',30,56,32,54,42,64,40,66);
     poly('#ff7248',30,64,40,54,42,56,32,66);
   }else if(symbol==='lock'){
     box(lime,31,59,10,7);box(lime,33,55,6,2);box(lime,32,56,2,4);box(lime,38,56,2,4);
     box(ink,35,61,2,3);
   }else if(symbol==='alert'){
     box(orange,34,54,4,6);box(orange,35,60,2,2);box(orange,34,64,4,3);
   }else if(symbol==='sleep'){
     const z=(x,y,s)=>{box(lime,x,y,s,1);for(let i=1;i<s-1;i++)box(lime,x+s-1-i,y+i,1,1);box(lime,x,y+s-1,s,1)};
     const n=Math.floor(tick/6)%4;
     if(n>0)z(27,62,4);if(n>1)z(33,58,5);if(n>2)z(40,54,6);
   }else if(symbol==='heart'){
     poly('#ff827e',29,57,31,55,34,55,36,57,38,55,41,55,43,57,43,60,36,67,29,60);
     box(cream,31,57,2,1);
   }else if(symbol==='wink'){
     box(lime,29,56,2,4);box(lime,39,57,4,2);
     poly(lime,29,61,31,61,34,64,38,64,41,61,43,61,39,66,33,66);
   }else if(symbol==='type'){
     for(let i=0;i<3;i++)box(lime,29+6*i,60-(tick%3===i?2:0),3,3);
   }else{
     poly(lime,30,61,32,59,35,62,43,54,45,56,35,66);
     for(const x of [23,26,45,48])box(lime,x,60,2,2);
   }
 }
 let last=0,level=0,signature='';
 function frame(ms){
   const elapsed=Math.min(ms-last,65);last=ms;
   const act=reduce.matches?'':host.dataset.act;
   const hidden=host.classList.contains('private')&&!host.classList.contains('alarm')&&(!act||act==='cover');
   const alarm=host.classList.contains('alarm');
   const mood=hidden||alarm?'':host.dataset.mood;
   const typing=host.classList.contains('reading');
   const chat=host.classList.contains('talking')&&!reduce.matches;
   level=reduce.matches?Number(hidden):Math.max(0,Math.min(1,level+elapsed*(hidden?1:-1)/325));
   const tick=reduce.matches?0:Math.floor(ms/135);
   const x=reduce.matches?0:Math.round(parseFloat(host.style.getPropertyValue('--x')||0)/2.1);
   const y=reduce.matches?0:Number(parseFloat(host.style.getPropertyValue('--y')||0)>1.8);
   const key=[level,hidden,alarm,typing,chat,tick,x,y,mood,act].join('/');
   if(key!==signature){
     signature=key;
     c.clearRect(0,0,72,72);
     torso();
     c.save();c.translate(0,tick%32>=18?1:0);
     hood();face(alarm||act==='zap',tick%31===13||mood==='sleep',act==='write'?1:x,act==='write'?1:y,chat&&tick%2===0,mood==='wink'||act==='peek');
     if(host.dataset.hat)hat();
     c.restore();
     paws(level);
     laptop(hidden?'lock':act||(alarm?'alert':mood||(typing?'type':'check')),tick);
     if(act==='zap')sparks(tick);
   }
   requestAnimationFrame(frame);
 }
 requestAnimationFrame(frame);
}
