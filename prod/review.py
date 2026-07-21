"""
Focused manual-review page (served by prod.server). ONE document at a time,
presented as a swipeable deck (Tinder-style): drag the card left/right — or use
arrow keys / buttons — and it flies off with rotation while the next card scales
up from the deck beneath.

Brand: deep navy canvas, cyan/teal accent (DN Associates), document is the only
bright surface (light-table). IDs in tabular monospace. Verdict controls use
hairline SVG marks (no emoji). All motion gated by prefers-reduced-motion.

Flow per card:
  - has a number -> Correct (swipe + advance) / Wrong (reveals pre-filled fix box)
  - no number    -> no Correct/Wrong; just a box to type the number off the image
Images served on demand (/img/<type>/<file>). Built via .replace() template.
"""
import argparse
import csv
import sys
from pathlib import Path

from prod.config import doc_type_config

TEMPLATE = r"""<!DOCTYPE html><html><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__LABEL__ · Review</title><style>
:root{
  --bg0:#070b22;--bg1:#0b1238;--panel:#0f1740;--panel2:#141d4e;
  --line:rgba(120,160,255,.10);--line2:rgba(120,160,255,.22);
  --txt:#eaf0ff;--mut:#8a94c4;--dim:#5a6498;
  --cyan:#2ad7e6;--cyan2:#5fe6f2;--cyan-dim:rgba(42,215,230,.12);
  --coral:#ff7a8a;--coral-dim:rgba(255,122,138,.12);
  --paper:#f4f1ea;--mono:ui-monospace,'Cascadia Code',Consolas,monospace;
}
*{box-sizing:border-box;margin:0;padding:0}
html,body{height:100%}
body{background:radial-gradient(1100px 720px at 78% -12%,#16205e 0%,var(--bg1) 42%,var(--bg0) 100%);
  color:var(--txt);font:14px/1.45 'Segoe UI Variable','Segoe UI',system-ui,sans-serif;
  display:flex;flex-direction:column;height:100vh;overflow:hidden}
/* header */
.h{display:flex;justify-content:space-between;align-items:center;padding:15px 28px;flex:0 0 auto}
.brand{display:flex;align-items:center;gap:11px}
.brand .wm{font-weight:800;font-size:17px;letter-spacing:.2px}
.brand .wm b{color:var(--cyan)}.brand .wm span{color:var(--txt);font-weight:700}
.brand .sep{width:1px;height:20px;background:var(--line2);margin:0 4px}
.brand .ctx{font-size:12.5px;color:var(--mut)}.brand .ctx a{color:var(--dim);text-decoration:none}.brand .ctx a:hover{color:var(--mut)}
.acts{display:flex;gap:9px}
.acts button{display:flex;align-items:center;gap:6px;padding:8px 14px;border:1px solid var(--line2);border-radius:9px;
  font-weight:600;font-size:12.5px;cursor:pointer;background:rgba(255,255,255,.02);color:var(--txt);
  transition:border-color .16s,background .16s,transform .08s}
.acts button:hover{border-color:var(--cyan);background:var(--cyan-dim)}
.acts button:active{transform:translateY(1px)}.acts button:disabled{opacity:.5}
/* stats */
.lg{display:flex;gap:8px;align-items:center;padding:0 28px 11px;flex:0 0 auto;font-size:12px}
.chip{display:flex;gap:7px;align-items:center;padding:5px 12px;border-radius:99px;border:1px solid var(--line);color:var(--mut);font-weight:600}
.chip i{width:7px;height:7px;border-radius:99px;background:var(--dim)}
.chip b{color:var(--txt)}
.c-ok i{background:var(--cyan);box-shadow:0 0 8px var(--cyan)}.c-ok{color:var(--cyan)}
.c-warn i{background:var(--coral);box-shadow:0 0 8px var(--coral)}.c-warn{color:var(--coral)}
.hint{margin-left:auto;color:var(--dim);font-weight:500;font-size:11.5px}
kbd{font:600 10.5px var(--mono);border:1px solid var(--line2);border-bottom-width:2px;border-radius:4px;padding:1px 5px;color:var(--mut)}
/* progress */
.bar{height:2px;background:var(--line);flex:0 0 auto}
.bar>div{height:100%;width:0;background:linear-gradient(90deg,var(--cyan),var(--cyan2));transition:width .3s;box-shadow:0 0 10px var(--cyan)}
/* stage / deck */
.stage{position:relative;flex:1;margin:14px 28px 6px;min-height:0;perspective:1600px}
.card{position:absolute;inset:0;left:0;right:0;margin-inline:auto;max-width:1180px;
  display:flex;background:var(--panel);border:1px solid var(--line2);border-radius:18px;overflow:hidden;
  box-shadow:0 1px 0 rgba(255,255,255,.05) inset,0 30px 70px -30px rgba(0,0,0,.85),
    0 10px 0 -4px var(--panel2),0 20px 0 -8px #0d1538;
  transform-style:preserve-3d;will-change:transform,opacity;cursor:grab;
  transition:transform .42s cubic-bezier(.2,.85,.25,1),opacity .42s}
.card.dragging{transition:none;cursor:grabbing}
.card.behind{transform:scale(.9) translateY(30px);opacity:0}
.card.fly-l{transform:translateX(-135%) rotate(-15deg);opacity:0}
.card.fly-r{transform:translateX(135%) rotate(15deg);opacity:0}
/* document panel = light table */
.imgw{flex:0 0 55%;background:linear-gradient(180deg,#0a1030,#070b22);display:flex;align-items:center;justify-content:center;
  padding:16px;position:relative;user-select:none}
.imgw::after{content:"";position:absolute;inset:0;box-shadow:inset 0 0 60px rgba(0,0,0,.5);pointer-events:none}
.docimg{max-width:100%;max-height:100%;object-fit:contain;border-radius:4px;background:var(--paper);
  box-shadow:0 10px 36px rgba(0,0,0,.6);transition:transform .2s cubic-bezier(.2,.85,.25,1);pointer-events:none}
.card:not(.dragging) .imgw:hover .docimg{transform:scale(1.015)}
.zbtn{position:absolute;right:14px;bottom:14px;width:34px;height:34px;border-radius:9px;border:1px solid var(--line2);
  background:rgba(7,11,34,.7);color:var(--mut);cursor:pointer;display:flex;align-items:center;justify-content:center;backdrop-filter:blur(4px)}
.zbtn:hover{color:var(--cyan);border-color:var(--cyan)}
.noimg{color:var(--coral);font-size:12.5px}
.lightbox{position:fixed;inset:0;background:rgba(5,8,22,.96);z-index:99;display:none;align-items:center;justify-content:center;padding:28px;cursor:zoom-out}
.lightbox.on{display:flex}.lightbox img{max-width:100%;max-height:100%;object-fit:contain;background:var(--paper);border-radius:4px}
/* ---------- DNA sequencing strand (idle scan / base-pair match / mutation) ---------- */
.dna{flex:0 0 46px;display:flex;flex-direction:column;gap:8px;align-items:center;justify-content:center;
  padding:18px 2px;perspective:1000px;background:linear-gradient(180deg,rgba(10,16,48,.6),rgba(7,11,34,.6));
  border-left:1px solid var(--line);border-right:1px solid var(--line);animation:dna-float 6s ease-in-out infinite}
.base-pair{width:28px;height:4px;border-radius:4px;
  background:linear-gradient(90deg,rgba(42,215,230,1) 0%,rgba(42,215,230,.2) 50%,rgba(42,215,230,1) 100%);
  box-shadow:0 0 8px rgba(42,215,230,.45);animation:dna-spin 3s linear infinite;transition:background .3s,box-shadow .3s,transform .3s}
.base-pair:nth-child(1){animation-delay:0s}.base-pair:nth-child(2){animation-delay:.2s}
.base-pair:nth-child(3){animation-delay:.4s}.base-pair:nth-child(4){animation-delay:.6s}
.base-pair:nth-child(5){animation-delay:.8s}.base-pair:nth-child(6){animation-delay:1s}
.base-pair:nth-child(7){animation-delay:1.2s}.base-pair:nth-child(8){animation-delay:1.4s}
.base-pair:nth-child(9){animation-delay:1.6s}.base-pair:nth-child(10){animation-delay:1.8s}
@keyframes dna-spin{0%{transform:rotateY(0) scaleX(1)}50%{transform:rotateY(180deg) scaleX(.2);opacity:.5}100%{transform:rotateY(360deg) scaleX(1)}}
@keyframes dna-float{0%,100%{transform:translateY(-5px)}50%{transform:translateY(5px)}}
.dna-matching .base-pair{animation-duration:.8s;background:#2ad7e6;box-shadow:0 0 16px #2ad7e6;filter:drop-shadow(0 0 14px #2ad7e6)}
.dna-error .base-pair{animation-play-state:paused;background:#f43f5e;box-shadow:0 0 16px #f43f5e;transform:scaleX(.78) rotateZ(5deg)}
.card.shrink{transform:scale(.97)}
/* side */
.side{flex:1;display:flex;flex-direction:column;padding:26px 28px;min-width:0}
.meta{display:flex;gap:11px;align-items:center;font-size:11.5px;color:var(--dim)}
.meta .fn{font-family:var(--mono);color:var(--mut)}
.tag{padding:2px 8px;border-radius:6px;font-weight:700;text-transform:uppercase;font-size:9.5px;letter-spacing:.6px}
.tag.correct{background:var(--cyan-dim);color:var(--cyan)}
.tag.wrong,.tag.manual{background:rgba(245,177,76,.15);color:#f5b14c}
.tag.unreadable{background:var(--coral-dim);color:var(--coral)}
.badge{align-self:flex-start;display:flex;gap:8px;align-items:center;margin:20px 0 28px;padding:7px 14px;border-radius:9px;font-size:12px;font-weight:700;letter-spacing:.3px}
.badge i{width:8px;height:8px;border-radius:99px}
.bg-ok{background:var(--cyan-dim);color:var(--cyan)}.bg-ok i{background:var(--cyan);box-shadow:0 0 10px var(--cyan)}
.bg-warn{background:var(--coral-dim);color:var(--coral)}.bg-warn i{background:var(--coral);box-shadow:0 0 10px var(--coral)}
.bg-neutral,.bg-err{background:rgba(255,255,255,.04);color:var(--mut)}.bg-neutral i,.bg-err i{background:var(--dim)}
.lab{font-size:10.5px;color:var(--dim);text-transform:uppercase;letter-spacing:1.6px}
.num{font:700 36px/1.12 var(--mono);letter-spacing:.5px;margin:7px 0 auto;word-break:break-all;font-variant-numeric:tabular-nums;color:var(--txt)}
.num.nonum{font:600 16px/1.4 'Segoe UI',system-ui;color:var(--dim)}
/* actions */
.act{margin-top:24px}
.q{font-size:13px;color:var(--mut);margin-bottom:14px}
.bt{display:inline-flex;align-items:center;gap:9px;padding:13px 24px;border:1px solid var(--line2);border-radius:11px;
  font-weight:650;font-size:14.5px;cursor:pointer;margin:0 11px 11px 0;background:rgba(255,255,255,.02);color:var(--txt);
  transition:transform .1s,box-shadow .18s,border-color .16s,background .16s,color .16s}
.bt svg{width:17px;height:17px;flex:0 0 auto}
.bt:hover{transform:translateY(-2px)}.bt:active{transform:translateY(0) scale(.97)}
.bc{border-color:rgba(42,215,230,.45);color:var(--cyan)}
.bc:hover{background:var(--cyan);border-color:var(--cyan);color:#04202a;box-shadow:0 10px 30px -10px var(--cyan)}
.bw{border-color:rgba(255,122,138,.4);color:var(--coral)}
.bw:hover{background:var(--coral);border-color:var(--coral);color:#2c0d12;box-shadow:0 10px 30px -10px var(--coral)}
.save{background:var(--cyan);border-color:var(--cyan);color:#04202a;font-weight:700}
.save:hover{box-shadow:0 10px 30px -10px var(--cyan);transform:translateY(-2px)}
.ghost{background:transparent;border-color:var(--line);color:var(--dim);font-size:12.5px;padding:11px 16px}
.ghost:hover{color:var(--mut);border-color:var(--line2)}
.wb label{font-size:11px;color:var(--dim);display:block;margin-bottom:7px;text-transform:uppercase;letter-spacing:1px}
.wb input{width:100%;padding:13px 16px;border:1px solid var(--line2);border-radius:11px;margin-bottom:13px;
  font:700 20px var(--mono);background:var(--bg0);color:var(--txt);outline:none;transition:border-color .15s,box-shadow .15s}
.wb input:focus{border-color:var(--cyan);box-shadow:0 0 0 3px var(--cyan-dim)}
/* nav */
.nav{flex:0 0 auto;display:flex;justify-content:center;align-items:center;gap:14px;padding:12px}
.nav button{padding:9px 18px;border:1px solid var(--line);border-radius:10px;background:transparent;color:var(--mut);
  font-weight:600;font-size:12.5px;cursor:pointer;transition:all .15s}
.nav button:hover{color:var(--txt);border-color:var(--line2);background:rgba(255,255,255,.03)}
.nav .pos{font:700 13px var(--mono);color:var(--mut);min-width:84px;text-align:center}
@keyframes spin{to{transform:rotate(360deg)}}
.spinning svg{animation:spin .8s linear infinite}
@media (prefers-reduced-motion:reduce){.card,.docimg,.bar>div{transition:none!important}.card.behind{opacity:1;transform:none}.base-pair,.dna{animation:none!important}}
@media (max-width:900px){.card{flex-direction:column}.imgw{flex:0 0 44%}}
</style></head><body>
<div class="h">
 <div class="brand">
  <svg class="logo" width="26" height="26" viewBox="0 0 24 24" fill="none" aria-hidden="true">
   <defs><linearGradient id="dna" x1="2" y1="2" x2="22" y2="22"><stop stop-color="#2ad7e6"/><stop offset="1" stop-color="#5fe6f2"/></linearGradient></defs>
   <path d="M7 2.5c0 5.5 10 6.5 10 12.5M17 2.5c0 5.5-10 6.5-10 12.5M7 21.5c0-3 10-4.5 10-6.5M17 21.5c0-3-10-4.5-10-6.5" stroke="url(#dna)" stroke-width="1.5" stroke-linecap="round"/>
   <path d="M8.4 5.5h7.2M9 8.5h6M9 15h6M8.4 18h7.2" stroke="url(#dna)" stroke-width="1.2" stroke-linecap="round" opacity=".75"/>
  </svg>
  <span class="wm"><b>DN</b><span>Associates</span></span>
  <span class="sep"></span><span class="ctx"><a href="/">all types</a> / __LABEL__</span>
 </div>
 <div class="acts">
  <button id="rfbtn" onclick="refresh()"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M21 12a9 9 0 1 1-2.6-6.4M21 4v5h-5"/></svg>Refresh DB</button>
  <button onclick="ex()"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12m0 0 4-4m-4 4-4-4M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/></svg>Export</button>
 </div></div>
<div class="lg">
 <span class="chip c-ok"><i></i>on record <b id="ron">__NOK__</b></span>
 <span class="chip c-warn"><i></i>not on record <b id="roff">__NWARN__</b></span>
 <span class="chip"><i></i>no number <b>__NNONE__</b></span>
 <span class="chip"><i style="background:var(--cyan2)"></i>reviewed <b id="rv">0</b>/__TOTAL__</span>
 <span class="hint">drag the card &middot; <kbd>&larr;</kbd><kbd>&rarr;</kbd> &middot; <kbd>C</kbd> correct &middot; <kbd>W</kbd> wrong &middot; <kbd>Z</kbd> zoom</span></div>
<div class="bar"><div id="barfill"></div></div>
<div class="stage" id="stage"></div>
<div class="nav"><button id="prevbtn" onclick="prev()">&larr; Prev</button>
<span class="pos" id="pos">1 / __TOTAL__</span>
<button onclick="next()">Next &rarr;</button>
<button onclick="jumpNext()">Next unreviewed &#8677;</button></div>
<div class="lightbox" id="lb" onclick="this.classList.remove('on')"><img id="lbimg" alt=""></div>
<script>
"use strict";
const DOC_TYPE="__DOCTYPE__",FIELD="__FIELD__",T=__TOTAL__;
const D=[__DATA__],V=new Array(T).fill(""),C=new Array(T).fill("");
const ICO_OK='<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M4 10.5l3.5 3.5L16 5.5"/></svg>';
const ICO_NO='<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M5 5l10 10M15 5L5 15"/></svg>';
const BP=Array(10).fill('<div class="base-pair"></div>').join("");
let cur=0,topEl=null,wantFocus=false,moved=false;
const esc=s=>(s||"").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/"/g,"&quot;");
function badge(d){
 if(d.status==="ERROR")return["err","processing error"];
 if(!d.number)return["neutral","no number"];
 if(d.in_db==="YES")return["ok","on record"];
 if(d.in_db==="NO")return["warn","not on record — scrutinise"];
 return["neutral","not checked"];}
function inner(){
 const d=D[cur],b=badge(d),cls=b[0],v=V[cur];
 let act;
 if(d.number){
  act = v==="wrong"
   ? `<div class="wb"><label>Correct ${FIELD}</label><input id="corr" value="${esc(C[cur]||d.number)}" autocomplete="off" spellcheck="false">
      <div><button class="bt save" onclick="saveWrong()">Save &amp; next →</button><button class="bt ghost" onclick="mc()">actually correct</button></div></div>`
   : `<div class="q">Does this match the document?</div>
      <button class="bt bc" onclick="mc()">${ICO_OK} Correct</button><button class="bt bw" onclick="mw()">${ICO_NO} Wrong</button>`;
 }else{
  act=`<div class="q">Nothing detected — read it off the document:</div>
   <div class="wb"><input id="corr" value="${esc(C[cur])}" placeholder="type the ${FIELD}" autocomplete="off" spellcheck="false">
   <div><button class="bt save" onclick="saveManual()">Save &amp; next →</button><button class="bt ghost" onclick="skip()">can't read — skip</button></div></div>`;
 }
 const tag=v?`<span class="tag ${v}">${v}</span>`:"";
 const src="/img/"+DOC_TYPE+"/"+encodeURIComponent(d.file);
 return `<div class="imgw"><img class="docimg" src="${src}" alt=""
    onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'noimg',textContent:'image unavailable — is the server running?'}))">
    <button class="zbtn" onclick="lb()" title="zoom (Z)"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3M11 8v6M8 11h6"/></svg></button></div>
  <div class="dna${V[cur]==="wrong"?" dna-error":""}" id="dna">${BP}</div>
  <div class="side"><div class="meta"><span>#${cur+1} · ${T}</span><span class="fn">${esc(d.file)}</span>${tag}</div>
   <div class="badge bg-${cls}"><i></i>${b[1]}</div><div class="lab">${FIELD}</div>
   <div class="num${d.number?"":" nonum"}">${d.number?esc(d.number):"— nothing extracted —"}</div>
   <div class="act">${act}</div></div>`;}
function hud(){
 document.getElementById("pos").textContent=(cur+1)+" / "+T;
 const done=V.filter(x=>x).length;
 document.getElementById("rv").textContent=done;
 document.getElementById("barfill").style.width=(100*done/T)+"%";
 const pb=document.getElementById("prevbtn");if(pb)pb.style.visibility=cur===0?"hidden":"visible";}
function focusInp(){const i=document.getElementById("corr");if(i&&wantFocus){i.focus();i.select();wantFocus=false;}}
function makeCard(){const el=document.createElement("div");el.className="card";el.innerHTML=inner();drag(el);return el;}
function show(dir){ // dir: 'l' advance, 'r' back, 'in' first/replace
 const stage=document.getElementById("stage"),old=topEl,el=makeCard();
 topEl=el;
 if(dir==="l"||dir==="r"){el.classList.add("behind");stage.appendChild(el);
  if(old){old.style.transform=dir==="l"?"translateX(-135%) rotate(-15deg)":"translateX(135%) rotate(15deg)";old.style.opacity="0";
   old.addEventListener("transitionend",()=>old.remove(),{once:true});setTimeout(()=>{if(old.parentNode)old.remove();},650);}
  requestAnimationFrame(()=>requestAnimationFrame(()=>el.classList.remove("behind")));
 }else{if(old)old.remove();stage.appendChild(el);}
 hud();focusInp();}
function refreshCard(){if(topEl){topEl.innerHTML=inner();drag(topEl);}focusInp();}
function mc(){const dna=document.getElementById("dna");if(dna)dna.classList.add("dna-matching");
 setTimeout(()=>{V[cur]="correct";C[cur]="";if(cur<T-1){cur++;show("r");}else show("in");},400);}
function mw(){const dna=document.getElementById("dna");if(dna)dna.classList.add("dna-error");
 if(topEl)topEl.classList.add("shrink");
 setTimeout(()=>{if(topEl)topEl.classList.remove("shrink");V[cur]="wrong";wantFocus=true;refreshCard();},260);}
function saveWrong(){const i=document.getElementById("corr");C[cur]=((i&&i.value)||"").trim();V[cur]="wrong";next();}
function saveManual(){const i=document.getElementById("corr");const x=((i&&i.value)||"").trim();C[cur]=x;V[cur]=x?"manual":"";next();}
function skip(){V[cur]="unreadable";C[cur]="";next();}
function next(){if(cur<T-1){cur++;show("l");}else show("in");}
function prev(){if(cur>0){cur--;show("r");}}
function jumpNext(){for(let k=1;k<=T;k++){const i=(cur+k)%T;if(!V[i]){cur=i;show("l");return;}}}
function lb(){const d=D[cur],b=document.getElementById("lb");document.getElementById("lbimg").src="/img/"+DOC_TYPE+"/"+encodeURIComponent(d.file);b.classList.add("on");}
/* drag / Tinder swipe */
function drag(el){
 let sx=0,dx=0,on=false;
 el.addEventListener("pointerdown",e=>{if(e.target.closest("button,input,a,.zbtn"))return;on=true;moved=false;sx=e.clientX;el.classList.add("dragging");try{el.setPointerCapture(e.pointerId)}catch(_){}});
 el.addEventListener("pointermove",e=>{if(!on)return;dx=e.clientX-sx;if(Math.abs(dx)>5)moved=true;el.style.transform="translateX("+dx+"px) rotate("+(dx*0.045)+"deg)";el.style.opacity=Math.max(.45,1-Math.abs(dx)/620);});
 const end=()=>{if(!on)return;on=false;el.classList.remove("dragging");
  if(dx<-110&&cur<T-1)next();else if(dx>110&&cur>0)prev();else{el.style.transform="";el.style.opacity="";}dx=0;};
 el.addEventListener("pointerup",end);el.addEventListener("pointercancel",end);}
document.addEventListener("keydown",e=>{
 if(e.target.tagName==="INPUT"){if(e.key==="Enter"){D[cur].number?saveWrong():saveManual();}else if(e.key==="Escape")e.target.blur();return;}
 if(e.key==="ArrowRight")next();else if(e.key==="ArrowLeft")prev();
 else if((e.key==="c"||e.key==="C")&&D[cur].number)mc();
 else if((e.key==="w"||e.key==="W")&&D[cur].number)mw();
 else if(e.key==="z"||e.key==="Z")lb();
 else if(e.key==="Escape")document.getElementById("lb").classList.remove("on");});
async function refresh(){const btn=document.getElementById("rfbtn");btn.disabled=true;btn.classList.add("spinning");
 try{const r=await fetch("/api/validate/"+DOC_TYPE,{cache:"no-store"});const data=await r.json();const rows=data.rows||{};
  let on=0,off=0;for(let i=0;i<T;i++){const v=rows[D[i].file];if(v!==undefined&&D[i].number)D[i].in_db=v;if(D[i].in_db==="YES")on++;else if(D[i].in_db==="NO")off++;}
  document.getElementById("ron").textContent=on;document.getElementById("roff").textContent=off;refreshCard();}
 catch(e){}
 finally{btn.disabled=false;btn.classList.remove("spinning");}}
function ex(){const q=s=>'"'+String(s||"").replace(/"/g,'""')+'"';
 let L=["file,extracted_number,in_db,source,verdict,correct_number"];
 for(let i=0;i<T;i++){const d=D[i];L.push([q(d.file),q(d.number),d.in_db||"",d.source,V[i]||"pending",q(C[i])].join(","));}
 const b=new Blob([L.join("\n")],{type:"text/csv"}),u=URL.createObjectURL(b),a=document.createElement("a");
 a.href=u;a.download="ground_truth___DOCTYPE__.csv";a.click();URL.revokeObjectURL(u);}
show("in");
</script></body></html>"""


def build(csv_path: Path, dataset: Path, out_path: Path, doc_type: str):
    cfg = doc_type_config(doc_type)
    field = cfg["field_name"]
    with open(csv_path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        print("No rows."); sys.exit(1)

    n_ok = sum(1 for r in rows if r.get("in_db") == "YES")
    n_warn = sum(1 for r in rows if r.get("in_db") == "NO")
    n_none = sum(1 for r in rows if not r.get("number"))

    j = lambda s: (s or "").replace("\\", "\\\\").replace('"', '\\"')
    data = ",".join(
        f'{{file:"{j(r["file"])}",number:"{j(r.get("number",""))}",in_db:"{j(r.get("in_db",""))}",'
        f'source:"{j(r.get("source",""))}",status:"{j(r.get("status",""))}"}}'
        for r in rows
    )
    html = (TEMPLATE
            .replace("__LABEL__", cfg["label"]).replace("__FIELD__", field)
            .replace("__TOTAL__", str(len(rows))).replace("__NOK__", str(n_ok))
            .replace("__NWARN__", str(n_warn)).replace("__NNONE__", str(n_none))
            .replace("__DOCTYPE__", doc_type).replace("__DATA__", data))
    out_path.write_text(html, encoding="utf-8")
    print(f"Review page: {out_path}  ({len(rows)} files: {n_ok} on-record, {n_warn} not-on-record, {n_none} no-number)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("doc_type", choices=["POD", "PI", "PO", "pod", "pi", "po"])
    ap.add_argument("--csv", type=Path, required=True)
    ap.add_argument("--dataset", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()
    cfg = doc_type_config(args.doc_type)
    out = args.out or args.csv.with_suffix(".html")
    build(args.csv, args.dataset or cfg["dataset"], out, args.doc_type.upper())


if __name__ == "__main__":
    main()
