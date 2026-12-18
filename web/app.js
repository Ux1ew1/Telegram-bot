"use strict";
const initial = /*INITIAL*/null;
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const format = (v, digits=2) => v == null ? "—" : Number(v).toLocaleString("ru-RU",{minimumFractionDigits:digits,maximumFractionDigits:digits});
const price = v => v == null ? "—" : Number(v).toLocaleString("ru-RU",{maximumFractionDigits:8});
const signed = v => (v>0?"+":"")+format(v);
const tone = n => n>0?"pos":n<0?"neg":"";
const when = (ts, date=true, seconds=false) => !ts ? "—" : new Date(ts).toLocaleString("ru-RU",{
  timeZone:"Europe/Moscow",...(date?{day:"2-digit",month:"2-digit"}:{}), hour:"2-digit",minute:"2-digit",...(seconds?{second:"2-digit"}:{})});
const sum = rows => rows.reduce((a,t)=>a+t.pnl,0);
const tag = t => t.side==="Buy"?'<span class="tag">ЛОНГ</span>':'<span class="tag short">ШОРТ</span>';
const empty = text => '<div class="empty">'+esc(text)+'</div>';
let s, selected="", manual=false, count=64, filter="all", detail, pointer=null;
function spark(history) {
  if(history.length<2) return "";
  const values=[0];
  for(const t of [...history].reverse()) values.push(values.at(-1)+t.pnl);
  const lo=Math.min(...values), span=Math.max(...values)-lo||1;
  const path=values.map((v,i)=>`${i?"L":"M"}${i*100/(values.length-1)} ${39-35*(v-lo)/span}`).join(" ");
  const color=values.at(-1)>=0?"#50dcaf":"#ff788c";
  return `<svg class="spark" viewBox="0 0 100 44" preserveAspectRatio="none" aria-hidden="true"><defs><linearGradient id="fade" x2="0" y2="1"><stop stop-color="${color}" stop-opacity=".22"/><stop offset="1" stop-color="${color}" stop-opacity="0"/></linearGradient></defs><path d="${path} L100 44 H0Z" fill="url(#fade)"/><path d="${path}" fill="none" stroke="${color}" stroke-width="1.8" stroke-linejoin="round"/></svg>`;
}
function metrics() {
  const w=s.wallet, l=s.limits, h=s.history, wins=h.filter(t=>t.pnl>0).length, pct=100*wins/(h.length||1);
  function card(label,val,hint,extra="") {
    return `<div class="metric"><div class="metricHead">${label}</div><div class="number">${val}</div><div class="tiny">${hint}</div>${extra}</div>`;
  }
  const unit=' <span class="unit">USDT</span>';
  $("metrics").innerHTML=card("Баланс",format(w.balance)+unit,"С учётом позиции · "+format(w.equity))+
    card("Результат за день",`<span class="${tone(l.realized)}">${signed(l.realized)}</span>`+unit,`Входы сегодня · ${l.count??"—"} из ${l.max??"—"}`)+
    card("Итог сделок",h.length?`<span class="${tone(sum(h))}">${signed(sum(h))}</span>`:"—",`Закрыто · ${h.length}`,spark(h))+
    card("Доля прибыльных",h.length?format(pct,1)+"%":"—",`${wins} из ${h.length} сделок`,h.length?`<div class="winbar"><b style="width:${pct}%"></b></div>`:"");
}
function kv(k,v){return `<div class="kv"><span>${k}</span><b>${v}</b></div>`}
function explanation(t) {
  return `<h2><span>✧</span> Почему эта сделка</h2><p>${esc(t.why)}</p>`+
    (t.ai?`<p><b class="accent">Комментарий ИИ</b><br>${esc(t.ai)}</p>`:"");
}
function position(){
  const t=s.current, l=s.limits;
  const risk=`<article><h2>Лимиты на сегодня</h2>${kv("Остаток риска",format(l.left)+" USDT")}${kv("Лимит убытка",format(l.limit)+" USDT")}${kv("Риск на вход",format(l.risk)+"%")}${kv("Входы",(l.count??"—")+" / "+(l.max??"—"))}</article>`;
  if(!t){
    $("position").innerHTML=`<article><h2>Открытая позиция</h2>${empty(s.at?"Нет открытой позиции":"Сверяю счёт с Bybit")}<div class="muted">${esc(s.decision||s.note)}</div></article>`+risk;
    return;
  }
  const progress=Math.max(0,Math.min(100,(+(t.mark??t.entry??t.limit)-t.stop)/(t.take-t.stop)*100));
  $("position").innerHTML=`<article>
  <div class="row"><h2>${t.state==="pending"?"Вход отправлен":t.state==="closing"?"Выход отправлен":"Открытая позиция"}</h2>${tag(t)}</div>
  <div class="row positionTitle"><div class="symbol">${esc(t.symbol)} <span class="unit">1×</span></div><b class="${tone(t.unreal)}">${signed(t.unreal)} USDT</b></div>
  ${kv("Цена входа",price(t.entry))}${kv("Цена маркировки",price(t.mark))}${kv("Количество",price(t.filled)+" "+esc(t.symbol.slice(0,-4)))}
  <div class="track" title="Положение цены между стопом и целью"><i style="left:calc(${progress}% - 2px)"></i></div>
  <div class="ends"><span class="neg">SL &nbsp;${price(t.stop)}</span><span class="pos">TP &nbsp;${price(t.take)}</span></div>
  <div class="tiny" style="margin-top:14px">${t.protected?"Защита подтверждена":"Защита не подтверждена"} · ${when(t.created,false)} МСК</div></article>
  <article class="why">${explanation(t)}<div class="tiny">${t.ai?"Комментарий модели может содержать ошибки":"Источник · правила стратегии"}</div></article>`;
}
function rows(items, full=false) {
  if(!items.length) return empty("Закрытых сделок пока нет");
  return `<table><thead><tr><th>Пара</th><th>Сторона</th><th>Закрытие, МСК</th>${full?"<th>Вход</th><th>Выход</th><th>Объём</th>":""}<th>P&amp;L, USDT</th></tr></thead><tbody>`+
  items.map(t=>`<tr data-id="${esc(t.id)}"><td><button>${esc(t.symbol)} ↗</button></td><td>${tag(t)}</td><td>${when(t.closed)}</td>${full?`<td>${price(t.entry)}</td><td>${price(t.exit)}</td><td>${price(t.filled)}</td>`:""}<td class="${tone(t.pnl)}">${signed(t.pnl)}</td></tr>`).join("")+"</tbody></table>";
}
function journal(){
  const h=s.history.filter(r=>filter==="all"||r.side===filter);
  $("summary").textContent=`Сделок · ${h.length}    /    Результат · ${signed(sum(h))} USDT    /    Выборка из последних 100`;
  $("list").innerHTML=rows(h,true);
}
function rules(){
  const l=s.limits;
  $("rules").innerHTML=`<div class="rules"><article><h2>01 &nbsp; Пробой диапазона</h2><p>Бот проверяет закрытие 15-минутной свечи относительно максимума и минимума предыдущих 20 свечей. Выше максимума и EMA50 — лонг. Ниже минимума и EMA50 — шорт.</p></article>
  <article><h2>02 &nbsp; Фильтры и отбор</h2><p>Объём от 1,5 среднего за 20 свечей. При нескольких сигналах выбирается максимальное отношение объёмов. Вход только в первые 90 секунд, пока пробой сохраняется. Лимитная IOC-заявка с отклонением до 0,1% в худшую сторону.</p></article>
  <article><h2>03 &nbsp; Защита позиции</h2><p>Расстояние до стопа от закрытия свечи — 1,5 ATR(14), минимум 0,4%. Если оно выше 2,5%, вход пропускается. Цель — два расстояния от лимитной цены до стопа. Выход через 4 часа или в 23:45 МСК, что наступит раньше.</p></article>
  <article><h2>04 &nbsp; Управление риском</h2><p>Одна позиция с плечом 1×. Номинал до 25% расчётного капитала. Лимиты расчётные. При разрывах цены, комиссиях и сбоях убыток может превысить план.</p>
  ${kv("База на день",format(l.capital)+" USDT")}${kv("Риск на сделку",format(l.risk)+"%")}${kv("Дневной лимит",format(l.loss)+"%")}${kv("Осталось до лимита",format(l.left)+" USDT")}${kv("Входы",(l.count??"—")+" / "+(l.max??"—"))}</article></div>`;
}
function draw(canvas,scan,trade,n,hover){
  const w=canvas.clientWidth,h=canvas.clientHeight, dpr=window.devicePixelRatio||1;
  if(!w||!h) return;
  canvas.width=w*dpr; canvas.height=h*dpr;
  const c=canvas.getContext("2d"); c.scale(dpr,dpr);
  const ink="#9aa5b7", mint="#4ad6aa", red="#ff7587", blue="#9e9dff", grid="#262c36";
  function line(x1,y1,x2,y2,col,dash=[]){
    c.beginPath(); c.setLineDash(dash);c.moveTo(x1,y1); c.lineTo(x2,y2);c.strokeStyle=col;c.stroke();c.setLineDash([]);
  }
  function text(str,x,y,col=ink,align="left"){
    c.font='11px "Segoe UI",sans-serif';c.fillStyle=col;c.textAlign=align;c.textBaseline="middle";c.fillText(str,x,y);
  }
  if(!scan){text("Ожидаю закрытые свечи",w/2,h/2,ink,"center");return}
  const bars=scan.bars.slice(-n), a=bars.length, right=w-(w<460?73:91),dx=(right-4)/a;
  const levels=trade?[[+trade.take,"TP",mint],[+(trade.entry??trade.limit),"Вход","#e6eaf0"],[+trade.stop,"SL",red]]:
    [[scan.hi,"Max",blue],[scan.lo,"Min",blue],[scan.price,"Цена",mint]];
  let moving=scan.bars[0][4];
  const ema=scan.bars.map(b=>moving+=(b[4]-moving)*2/51).slice(-n);
  const hi=Math.max(...bars.map(b=>b[2]),...levels.map(l=>l[0]),...ema);
  const lo=Math.min(...bars.map(b=>b[3]),...levels.map(l=>l[0]),...ema), range=hi-lo||1;
  const height=h*.69, y=p=>17+(hi-p)/range*height, x=i=>4+dx*(i+.5);
  const vmax=Math.max(1,...bars.map(b=>b[5]));
  for(let i=0;i<6;i++) {
    let v=hi-i*range/5, yy=y(v);
    line(0,yy,right,yy,grid);
    if(!levels.some(l=>Math.abs(y(l[0])-yy)<17))text(price(+v.toPrecision(6)),w-3,yy,ink,"right");
  }
  const step=Math.ceil(a/(w<480?4:7));
  bars.forEach(([ts,o,high,low,close,volume],i)=>{
    const xx=x(i),color=close>=o?mint:red,bw=Math.max(1,dx*.64);
    if(i%step===0){
      line(xx,4,xx,h-26,grid);text(when(ts,false),xx,h-11,ink,i?"center":"left");
    }
    const vh=volume/vmax*h*.145;
    c.fillStyle=color+"83";c.fillRect(xx-bw/2,h-27-vh,bw,vh);
    line(xx,y(high),xx,y(low),color);
    c.fillStyle=color;c.fillRect(xx-bw/2,Math.min(y(o),y(close)),bw,Math.max(1,Math.abs(y(o)-y(close))));
  });
  c.beginPath();ema.forEach((v,i)=>i?c.lineTo(x(i),y(v)):c.moveTo(x(i),y(v)));
  c.strokeStyle=blue;c.lineWidth=1.45;c.stroke();c.lineWidth=1;
  let previous=-20;
  levels.sort((a,b)=>b[0]-a[0]).forEach(([v,label,color])=>{
    const yy=y(v),anchor=Math.max(previous+21,yy);previous=anchor;
    line(0,yy,right,yy,color+"b0",[4,5]);
    const caption=price(v),box=Math.min(w-right,c.measureText(caption).width+14);
    c.fillStyle=color;c.beginPath();c.roundRect(w-box,anchor-9,box,18,4);c.fill();
    text(caption,w-box/2,anchor,"#0d141b","center");
  });
  if(hover!=null&&hover<right){
    const i=Math.max(0,Math.min(a-1,Math.floor((hover-4)/dx))), b=bars[i];
    line(x(i),0,x(i),h-24,ink,[4,3]);
    const tip=$("tooltip");tip.hidden=false;
    tip.textContent=`${when(b[0])} МСК\nОткр. ${price(b[1])}  ·  Закр. ${price(b[4])}\nМин. ${price(b[3])}  ·  Макс. ${price(b[2])}\nОбъём ${price(b[5])}`;
    tip.style.left=(x(i)>w/2?5:Math.max(4,w-tip.offsetWidth-5))+"px";
  }
}
function chart(){
  $("tooltip").hidden=true;
  const t=s.current?.symbol===selected?s.current:null,r=s.scans.find(r=>r.symbol===selected)??t?.signal;
  $("legend").innerHTML=r?`<span>Закрытие &nbsp;<b>${price(r.price)}</b></span><span class="ema">━ &nbsp;EMA50 &nbsp;${price(+r.ema.toPrecision(6))}</span><span>Объём &nbsp;<b>${format(r.vol)}×</b></span>`:"";
  $("levels").innerHTML=(t?`<span>Вход &nbsp;<b style="color:white">${price(t.entry??t.limit)}</b></span><span>Стоп &nbsp;<b class="neg">${price(t.stop)}</b></span><span>Цель &nbsp;<b class="pos">${price(t.take)}</b></span>`:
    r?`<span>Макс. 20 &nbsp;<b>${price(r.hi)}</b></span><span>Мин. 20 &nbsp;<b>${price(r.lo)}</b></span>`:"")+
    (r?`<span style="margin-left:auto">Свеча до ${when(r.at,false)} МСК</span>`:"");
  draw($("plot"),r,t,count,pointer);
}
function render(){
  const preview=s.mode==="preview";
  $("mode").textContent=preview?"ПРИМЕР":s.mode.toUpperCase();
  $("mode").className="badge"+(s.mode==="live"?" live":"");
  $("state").innerHTML=`<span class="${s.running||preview?"accent":"neutral"}"><i class="dot"></i>${preview?"Просмотр":s.running?"Работает":"Пауза"}</span> &nbsp;·&nbsp; ${esc(s.note)}`;
  $("time").textContent=when(s.at,true,true)+" МСК";
  $("warning").hidden=preview||!s.at||Date.now()-s.at<45000;
  $("warning").textContent="Данные устарели. Проверьте соединение и счёт на Bybit.";
  const options=[...new Set([s.current?.symbol,...s.scans.map(r=>r.symbol)].filter(Boolean))];
  if(!manual||!options.includes(selected)) selected=options[0]||"";
  if([...$("pair").options].map(o=>o.value).join()!==options.join())
    $("pair").replaceChildren(...options.map(sym=>new Option(sym,sym)));
  $("pair").value=selected;
  metrics();position();chart();journal();rules();
  $("recent").innerHTML=rows(s.history.slice(0,4));
  $("scanner").innerHTML=s.scans.map(r=>`<button class="scan" data-pair="${esc(r.symbol)}"><span><b>${esc(r.symbol)}</b><small>${esc(r.reason)}</small></span><span>${price(r.price)}</span><span class="${r.side?"accent":"muted"}">${format(r.vol)}×</span></button>`).join("")||empty("Жду данные рынка");
}
function tab(name){
  for(const id of ["home","journal","rules"])$(id).hidden=name!==id;
  document.querySelectorAll("nav button").forEach(b=>b.classList.toggle("selected",b.dataset.tab===name));
  $("title").textContent=({home:"Обзор счёта",journal:"Журнал сделок",rules:"Стратегия M15"})[name];
  window.scrollTo(0,0);if(s)chart();
}
document.addEventListener("click",ev=>{
  const btn=ev.target.closest("button"),d=btn?.dataset??{},row=ev.target.closest("[data-id]");
  if(d.tab||d.go)tab(d.tab||d.go);
  if(!s)return;
  if(d.n||d.filter){
    btn.parentElement.querySelectorAll("button").forEach(b=>b.classList.toggle("active",b===btn));
    if(d.n){count=+d.n;chart()}else{filter=d.filter;journal()}
  }
  if(d.pair){manual=true;selected=d.pair;$("pair").value=selected;chart();$("pair").scrollIntoView({block:"center"})}
  if(row){
    const t=s.history.find(t=>t.id===row.dataset.id);if(!t)return;
    detail=t;$("dtitle").textContent=t.symbol+" · "+when(t.created)+" МСК";
    $("dtext").innerHTML=`<div class="row">${tag(t)} <b class="${tone(t.pnl)}">${signed(t.pnl)} USDT</b></div>${kv("Вход → выход",price(t.entry)+" → "+price(t.exit))}${kv("Стоп / цель",price(t.stop)+" / "+price(t.take))}<span class="tiny">График на момент сигнала</span>`;
    $("dwhy").innerHTML=explanation(t);$("detail").showModal();draw($("historyChart"),t.signal,t,48);
  }
});
$("dismiss").onclick=()=>$("detail").close();
$("pair").onchange=ev=>{manual=true;selected=ev.target.value;chart()};
$("plot").onpointermove=ev=>{if(s){pointer=ev.offsetX;chart()}};
$("plot").onpointerleave=()=>{pointer=null;if(s)chart()};
window.addEventListener("resize",()=>{if(s)chart();if($("detail").open)draw($("historyChart"),detail.signal,detail,48)});
async function refresh(){
  if($("sync").disabled)return;
  $("sync").disabled=true;$("sync").classList.add("busy");
  try{
    if(initial)s=initial;
    else{
      const response=await fetch("/state",{cache:"no-store",signal:AbortSignal.timeout(8000)});
      if(!response.ok)throw Error();
      s=await response.json();
    }
    render();
  }catch(e){
    $("warning").hidden=false;$("warning").textContent="Не удалось обновить панель. Проверьте процесс бота и авторизацию.";
    console.error(e);
  }finally{$("sync").disabled=false;$("sync").classList.remove("busy")}
}
$("sync").onclick=refresh;
if(initial)$("sync").style.display="none";else setInterval(refresh,10000);
refresh();
