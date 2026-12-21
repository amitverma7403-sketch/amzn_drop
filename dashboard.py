"""
dashboard.py - the private web dashboard (HTML page + JSON API) served next to the tracker.
It reads live state from tracker.py (same process); nothing here talks to Amazon.
"""
import asyncio
import json
import httpx
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional

import tracker as _T
from tracker import *          # noqa: F401,F403  (config values, STATE, Store, helpers)
from tracker import _redact    # noqa: F401

PAGE = r'''<!doctype html><html lang="en" data-theme="dark"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Amazon Radar</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Host+Grotesk:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500&display=swap" rel="stylesheet">
<script>try{document.documentElement.dataset.theme=localStorage.getItem('ar_theme')||'dark'}catch(e){}</script>
<style>
:root{--bg:oklch(16.5% .01 240);--bg2:oklch(20% .011 240);--card:oklch(20.5% .011 240);--line:oklch(30% .013 238);--text:oklch(96% .006 235);--mut:oklch(72% .015 238);--acc:oklch(78% .13 232);--accfg:oklch(18% .03 240);--field:oklch(16.5% .01 240);
 --ok:#4cc38a;--warn:#e5a93b;--bad:#ef6a5b;--blue:#6aa7e8;--r:8px;--r-sm:6px;--hover:oklch(24% .012 240);
 --sans:"Host Grotesk",system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;--mono:"IBM Plex Mono",ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
:root[data-theme=light]{--bg:oklch(98.8% .004 230);--bg2:oklch(96.5% .01 230);--card:#fff;--line:oklch(90% .014 232);--text:oklch(20% .025 245);--mut:oklch(46% .025 242);--acc:oklch(56% .14 237);--accfg:#fff;--field:#fff;
 --ok:#1f7a4d;--warn:#9a6a00;--bad:#b3392c;--blue:#2c62a8;--r:10px;--r-sm:8px;--hover:oklch(95% .012 230)}
*{box-sizing:border-box}html,body{margin:0;overflow-x:clip}
body{background:var(--bg);color:var(--text);font:14px/1.45 var(--sans);-webkit-font-smoothing:antialiased}
button,input,select{font:inherit;color:inherit}button{cursor:pointer}a{color:inherit;text-decoration:none}
.mono{font-family:var(--mono)}.mut{color:var(--mut)}.sm{font-size:12px}.xs{font-size:11px}.b{font-weight:600}
.app{display:grid;grid-template-columns:236px minmax(0,1fr);min-height:100vh}
.side{position:sticky;top:0;height:100vh;border-right:1px solid var(--line);background:var(--bg);display:flex;flex-direction:column;padding:18px 12px;gap:4px}
.brand{display:flex;align-items:center;gap:10px;padding:2px 8px 18px;font-weight:700;font-size:16px;letter-spacing:-.01em}
.brand i{width:26px;height:26px;border-radius:7px;background:var(--acc);display:grid;place-items:center;color:var(--accfg)}
.nav{display:flex;align-items:center;gap:10px;padding:9px 10px;border-radius:var(--r-sm);color:var(--mut);font-weight:500;border:0;background:none;width:100%;text-align:left}
.nav:hover{background:var(--hover);color:var(--text)}.nav.on{background:var(--hover);color:var(--text);box-shadow:inset 2px 0 0 var(--acc)}
.nav .n{margin-left:auto;font-size:11px;color:var(--mut);font-family:var(--mono)}
.side .sp{flex:1}.sidebox{border:1px solid var(--line);border-radius:var(--r);padding:10px 12px;font-size:12px;color:var(--mut);display:grid;gap:6px}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--ok);margin-right:6px}.dot.off{background:var(--bad)}
.main{padding:22px 28px 60px;max-width:1280px;width:100%}
.top{display:flex;align-items:center;gap:10px;margin-bottom:18px;flex-wrap:wrap}.top h1{font-size:20px;margin:0;letter-spacing:-.01em;font-weight:650}.top .sp{flex:1}
.btn{border:1px solid var(--line);background:var(--card);padding:7px 12px;border-radius:var(--r-sm);font-weight:500;display:inline-flex;align-items:center;gap:7px;line-height:1.2;white-space:nowrap}
.btn:hover{background:var(--hover)}.btn.pri{background:var(--acc);border-color:var(--acc);color:var(--accfg);font-weight:600}.btn.pri:hover{filter:brightness(1.07)}
.btn.bad{color:var(--bad)}.btn.sm{padding:5px 9px;font-size:12px}.btn[disabled]{opacity:.5;pointer-events:none}.btn.ic{padding:7px}
.btn.on{border-color:var(--acc);color:var(--acc)}
svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round;flex:none}
.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-bottom:18px}
.stat{border:1px solid var(--line);background:var(--card);border-radius:var(--r);padding:14px 16px}.stat .l{color:var(--mut);font-size:12px}.stat .v{font-size:24px;font-weight:650;letter-spacing:-.02em;margin-top:4px}.stat .s{color:var(--mut);font-size:12px;margin-top:2px}
.card{border:1px solid var(--line);background:var(--card);border-radius:var(--r)}.pad{padding:16px}
.bar{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:14px}
.field{background:var(--field);border:1px solid var(--line);border-radius:var(--r-sm);padding:8px 11px;min-width:0}select.field{height:34px;padding-top:0;padding-bottom:0}.seg{min-height:34px;align-items:center}.seg button{min-height:28px;padding-top:0;padding-bottom:0}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px}.chips button{border:1px solid var(--line);background:var(--bg2);color:var(--mut);padding:5px 12px;border-radius:99px;font-size:12.5px;font-weight:500;white-space:nowrap}.chips button:hover{color:var(--text);border-color:var(--mut)}.chips button.on{background:var(--acc);color:var(--accfg);border-color:var(--acc)}.chips button i{font-style:normal;opacity:.65;margin-left:4px;font-variant-numeric:tabular-nums}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:14px}.tile{background:var(--card);border:1px solid var(--line);border-left:3px solid var(--tc,var(--line));border-radius:var(--r);padding:10px 14px;text-align:left;color:var(--text);cursor:pointer}.tile:hover{background:var(--hover)}.tile.on{box-shadow:0 0 0 1px var(--tc,var(--acc));background:var(--hover)}.tile b{font-size:22px;display:block;font-variant-numeric:tabular-nums;line-height:1.2}.tile span{font-size:12px;color:var(--mut)}
.t0{--tc:var(--bad)}.t1{--tc:var(--warn)}.t2{--tc:var(--blue)}.t3{--tc:var(--mut)}
select.tsel{font-weight:700;width:98px;padding:5px 6px;border-color:var(--tc,var(--line));color:var(--tc,var(--text))}
.bulk{position:sticky;top:0;z-index:5;display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:10px 14px;margin-bottom:12px;background:var(--card);border:1px solid var(--acc);border-radius:var(--r);box-shadow:0 6px 24px #0004}.bulk.hide{display:none}
.cbx{width:16px;height:16px;accent-color:var(--acc);cursor:pointer}.cat{display:inline-block;font-size:10.5px;padding:1px 7px;border-radius:99px;background:var(--bg2);border:1px solid var(--line);color:var(--mut);margin-left:6px;vertical-align:1px}
tr.sel{background:color-mix(in oklab,var(--acc) 9%,transparent)}
.field:focus{outline:2px solid color-mix(in oklab,var(--acc) 45%,transparent);border-color:var(--acc)}
.field::placeholder{color:var(--mut);opacity:.8}.grow{flex:1;min-width:200px}
.seg{display:inline-flex;border:1px solid var(--line);border-radius:var(--r-sm);padding:2px;background:var(--bg2);flex-wrap:wrap;gap:2px}
.seg button{border:0;background:none;padding:5px 11px;border-radius:5px;color:var(--mut);font-weight:500;font-size:13px}.seg button:hover{color:var(--text)}.seg button.on{background:var(--card);color:var(--text);box-shadow:0 0 0 1px var(--line)}
.tag{display:inline-flex;align-items:center;gap:5px;font-size:11px;font-weight:600;padding:2px 8px;border-radius:99px;border:1px solid var(--line);color:var(--mut)}
.tag.ok{color:var(--ok);border-color:color-mix(in oklab,var(--ok) 40%,transparent)}.tag.bad{color:var(--bad);border-color:color-mix(in oklab,var(--bad) 40%,transparent)}
.tag.acc{color:var(--acc);border-color:color-mix(in oklab,var(--acc) 45%,transparent)}.tag.warn{color:var(--warn);border-color:color-mix(in oklab,var(--warn) 40%,transparent)}
.deals{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:14px}
.deal{padding:16px;display:flex;flex-direction:column;gap:12px}.deal>*{flex:none}.deal>.foot{margin-top:auto}.deal:hover{border-color:color-mix(in oklab,var(--acc) 50%,var(--line))}
.deal h3{margin:0;font-size:14px;font-weight:600;line-height:1.35;height:2.7em;display:-webkit-box;-webkit-line-clamp:2;line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.deal .tags{display:flex;gap:6px;flex-wrap:nowrap;overflow:hidden;min-width:0;height:22px;align-items:center}.deal .tags .tag{white-space:nowrap;flex:none}
.deal .head{height:22px}
.deal .notes{display:grid;gap:8px;align-content:start;min-height:130px}
.deal .note{display:-webkit-box;-webkit-box-orient:vertical;overflow:hidden;-webkit-line-clamp:2;line-clamp:2;overflow-wrap:anywhere}
.deal .note.t3{-webkit-line-clamp:3;line-clamp:3}
.kv{display:grid;gap:6px;border:1px solid var(--line);border-radius:var(--r-sm);padding:10px 12px;background:var(--bg2)}.kv div{display:flex;justify-content:space-between;gap:10px}
.final{color:var(--ok);font-weight:700;font-size:16px}.note{font-size:12px;color:var(--mut);border-left:2px solid var(--line);padding:1px 0 1px 10px}.note b{color:var(--text);font-weight:600}
.row{display:flex;align-items:center;gap:8px}.row.sb{justify-content:space-between}.wrap{flex-wrap:wrap}
table{width:100%;border-collapse:collapse}th{font-size:12px;font-weight:500;color:var(--mut);text-align:left;padding:10px 14px;border-bottom:1px solid var(--line);white-space:nowrap}
td{padding:11px 14px;border-bottom:1px solid var(--line);vertical-align:middle}tbody tr:last-child td{border-bottom:0}tbody tr:hover{background:var(--hover)}
.tw{overflow-x:auto}.clamp{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;max-width:420px;font-weight:500}
.thumb{width:40px;height:40px;border-radius:6px;background:#fff;object-fit:contain;flex:none;border:1px solid var(--line)}.thumb.ph{background:var(--bg2)}
.sw{width:38px;height:22px;border-radius:99px;border:1px solid var(--line);background:var(--bg2);position:relative;padding:0;transition:background .12s;flex:none}
.sw::after{content:"";position:absolute;top:2px;left:2px;width:16px;height:16px;border-radius:50%;background:var(--mut);transition:transform .12s,background .12s}
.sw.on{background:var(--acc);border-color:var(--acc)}.sw.on::after{transform:translateX(16px);background:var(--accfg)}
.grp td{padding:18px 14px 6px;font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:var(--acc);font-weight:700;border-bottom:1px solid var(--line)}
.grp:hover{background:none!important}
.toast{position:fixed;right:20px;bottom:20px;background:var(--card);border:1px solid var(--line);padding:10px 14px;border-radius:var(--r-sm);box-shadow:0 8px 30px rgba(0,0,0,.25);opacity:0;transform:translateY(8px);transition:.18s;pointer-events:none;z-index:50;max-width:340px}
.toast.show{opacity:1;transform:none}.toast.err{border-color:var(--bad);color:var(--bad)}
.modal{position:fixed;inset:0;background:rgba(0,0,0,.5);display:grid;place-items:center;z-index:40;padding:20px}.modal>div{width:min(760px,100%)}
.term{background:#0a0e13;color:#c9d4df;font:12px/1.55 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;border:1px solid var(--line);border-radius:var(--r);height:calc(100vh - 290px);min-height:320px;overflow:auto;padding:10px 14px;white-space:pre-wrap;word-break:break-word}
.term div{padding:0 2px;border-radius:3px}.term div:hover{background:#ffffff0d}.term .e{color:#ff7b6e}.term .w{color:#f0b85a}.term .a{color:#6cb8ff}.term .d{color:#7fd9a8}.term .t{color:#6f8196}.term .x{color:#b79bff}
.tb{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:10px}.live{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--mut)}.live i{width:8px;height:8px;border-radius:50%;background:var(--ok);box-shadow:0 0 0 3px #4cc38a33}.live.off i{background:var(--mut);box-shadow:none}
.fpanel{border:1px solid var(--acc);border-radius:var(--r);background:var(--card);padding:14px 16px;margin-bottom:12px}.fpanel.hide{display:none}.fpanel label{display:block;font-size:12px;color:var(--mut);margin:0 0 4px}.fgrid{display:grid;grid-template-columns:1fr 1fr;gap:12px}@media(max-width:900px){.fgrid{grid-template-columns:1fr}}
.empty{text-align:center;padding:60px 20px;color:var(--mut)}
.sk{height:14px;border-radius:5px;background:linear-gradient(90deg,var(--bg2),var(--hover),var(--bg2));background-size:200% 100%;animation:sk 1.1s infinite}
@keyframes sk{to{background-position:-200% 0}}@keyframes sp{to{transform:rotate(360deg)}}.spin svg{animation:sp .9s linear infinite}
.pg{display:flex;justify-content:space-between;align-items:center;padding:12px 14px;border-top:1px solid var(--line);color:var(--mut);font-size:12px}
.hide{display:none!important}.kvl>div{display:flex;justify-content:space-between;padding:9px 0;border-bottom:1px solid var(--line);gap:12px}.kvl>div:last-child{border-bottom:0}
h2{font-size:15px;margin:0 0 6px;font-weight:650}.g2{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}
@media(max-width:900px){.app{grid-template-columns:1fr}.side{position:static;height:auto;flex-direction:row;flex-wrap:wrap;border-right:0;border-bottom:1px solid var(--line);padding:10px}.brand{padding:0 8px}.side .sp,.sidebox{display:none}
 .nav{width:auto}.stats{grid-template-columns:repeat(2,1fr)}.main{padding:16px 14px 50px}.g2{grid-template-columns:1fr}}
</style></head>
<body>
<div class="app">
 <aside class="side">
  <div class="brand"><i><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 12 18 7"/><circle cx="12" cy="12" r="1.5"/></svg></i>Amazon Radar</div>
  <div id="nav"></div><div class="sp"></div>
  <div class="sidebox" id="sidebox"></div>
  <button class="nav" id="themeBtn" onclick="toggleTheme()"></button>
 </aside>
 <main class="main">
  <div class="top"><h1 id="title"></h1><span class="sp"></span>
   <button class="btn" id="bSound" onclick="toggleSound()"></button><button class="btn" id="bNotif" onclick="enableNotif()"></button>
   <button class="btn" id="bSched" onclick="toggleSched()"></button><button class="btn ic" id="rf" onclick="refreshAll()" title="Refresh"></button></div>
  <div class="stats" id="stats"></div>
  <div id="v-deals"></div><div id="v-watch" class="hide"></div><div id="v-cats" class="hide"></div><div id="v-prio" class="hide"></div><div id="v-ctl" class="hide"></div><div id="v-api" class="hide"></div><div id="v-health" class="hide"></div><div id="v-logs" class="hide"></div>
 </main>
</div>
<div class="toast" id="toast"></div><div id="modal"></div>
<script>
const $=id=>document.getElementById(id),inr=n=>(n||n===0)?'₹'+Math.round(n).toLocaleString('en-IN'):'—';
const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const IC={deals:'<path d="M13 2 4 14h7l-1 8 9-12h-7z"/>',watch:'<path d="M3 6h18M3 12h18M3 18h12"/>',cats:'<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
 prio:'<path d="M12 3 2 20h20z"/><path d="M12 10v4M12 17h0"/>',ctl:'<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>',api:'<path d="M8 3H5a2 2 0 0 0-2 2v3M16 3h3a2 2 0 0 1 2 2v3M8 21H5a2 2 0 0 1-2-2v-3M16 21h3a2 2 0 0 0 2-2v-3M9 9h6v6H9z"/>',
 health:'<path d="M3 12h4l3-8 4 16 3-8h4"/>',logs:'<path d="M4 17l6-6-6-6M12 19h8"/>',sun:'<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',moon:'<path d="M20 14.5A8.5 8.5 0 1 1 9.5 4a7 7 0 0 0 10.5 10.5z"/>',
 refresh:'<path d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7"/>',play:'<path d="M7 4v16l13-8z"/>',pause:'<path d="M8 4v16M16 4v16"/>',bell:'<path d="M6 8a6 6 0 0 1 12 0c0 7 3 8 3 8H3s3-1 3-8M10 20a2 2 0 0 0 4 0"/>',vol:'<path d="M4 9v6h4l5 4V5L8 9zM17 9a4 4 0 0 1 0 6"/>',mute:'<path d="M4 9v6h4l5 4V5L8 9zM17 9l5 6M22 9l-5 6"/>',
 ext:'<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',trash:'<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',chart:'<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',copy:'<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a1 1 0 0 1 1-1h10"/>',search:'<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/>',x:'<path d="M6 6l12 12M18 6 6 18"/>'};
const ic=n=>`<svg viewBox="0 0 24 24">${IC[n]||''}</svg>`;
const CAT={};let S={tab:'deals',health:null,deals:[],cats:null,dcat:'ALL',bank:'ALL',sort:'NEWEST',w:{page:1,cat:'ALL',q:'',tier:'',sel:new Set(),data:null,loading:false},sound:localStorage.getItem('ar_sound')!=='false',seen:new Set(),sig:{}};
const post=(u,b,m='POST')=>fetch(u,{method:m,headers:{'Content-Type':'application/json','X-Radar':'1'},body:JSON.stringify(b||{})}).then(r=>r.json());
let tt;function toast(m,err){const t=$('toast');t.textContent=m;t.className='toast show'+(err?' err':'');clearTimeout(tt);tt=setTimeout(()=>t.className='toast',2400)}
function setHTML(id,html){const e=$(id);if(e&&S.sig[id]!==html){e.innerHTML=html;S.sig[id]=html}}   /* only touches the DOM when something changed */
/* ---------- theme / header / nav ---------- */
function toggleTheme(){const t=document.documentElement.dataset.theme==='dark'?'light':'dark';document.documentElement.dataset.theme=t;localStorage.setItem('ar_theme',t);chrome()}
function chrome(){const dark=document.documentElement.dataset.theme==='dark',h=S.health||{m:{}},run=S.health&&!S.health.paused;
 $('themeBtn').innerHTML=ic(dark?'sun':'moon')+(dark?'Light theme':'Dark theme');
 $('bSound').innerHTML=ic(S.sound?'vol':'mute')+(S.sound?'Sound on':'Muted');$('bSound').className='btn'+(S.sound?' on':'');
 const nOn=typeof Notification!=='undefined'&&Notification.permission==='granted';$('bNotif').innerHTML=ic('bell')+(nOn?'Browser alerts on':'Enable browser alerts');$('bNotif').className='btn'+(nOn?' on':'');
 $('bSched').innerHTML=ic(run?'pause':'play')+(run?'Scheduler live':'Scheduler paused');$('bSched').className='btn'+(run?' on':'');
 $('rf').innerHTML=ic('refresh');
 const T=[['deals','Live deals',S.deals.length],['watch','Watchlist',(h.m&&h.m.products)||''],['cats','Categories & alerts',''],['prio','Priority',''],['ctl','Control room',''],['api','API & limit',''],['health','Engine & health',''],['logs','Terminal & activity','']];
 setHTML('nav',T.map(([k,l,n])=>`<button class="nav ${S.tab===k?'on':''}" onclick="setTab('${k}')">${ic(k==='cats'?'cats':k)}${l}<span class="n">${n}</span></button>`).join(''));
 setHTML('sidebox',`<div><span class="dot ${run?'':'off'}"></span>${run?'Engine running':'Engine paused'}</div><div>Telegram: ${(h.cfg&&h.cfg.telegram)?'configured':'<b style="color:var(--bad)">not set</b>'}</div><div>Proxy: ${(h.cfg&&h.cfg.proxy)?'on':'off'}</div>`);
 $('title').textContent={deals:'Live flash deals',watch:'Watchlist',cats:'Categories, bots & alerts',prio:'Priority rules',ctl:'Control room',api:'Creators API & limit',health:'Engine & health',logs:'Terminal & admin activity'}[S.tab]}
function stats(){const h=S.health||{m:{}},m=h.m||{},by=h.by_cat||{};const top=Object.entries(by).sort((a,b)=>b[1]-a[1]).slice(0,3).map(([k,v])=>`${v} ${esc(CAT[k]||k)}`).join(' · ')||'—';
 const c=(l,v,s,cls='')=>`<div class="stat"><div class="l">${l}</div><div class="v ${cls}">${v}</div><div class="s">${s}</div></div>`;
 setHTML('stats',c('Products tracked',(m.products||0).toLocaleString('en-IN'),top)+c('Deals sent',m.deals||0,'Alerts dispatched to Telegram')+c('Scans',(m.checks||0).toLocaleString('en-IN'),(m.rps||0)+'/s · latency '+(m.latency||0)+' ms')+c('Blocked / errors',(m.blocked||0)+' / '+(m.errors||0),'Uptime '+Math.round((m.uptime||0)/60)+' min',m.blocked?'':'' ))}
/* ---------- control room: proxy on/off + check, affiliate tag ---------- */
const hm=t=>new Date(t*1000).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});
const kvr=(a,b)=>`<div><span class="mut">${a}</span><span class="b">${b}</span></div>`;
const ago=t=>{if(!t)return '—';const s=Math.max(0,Date.now()/1000-t);return s<90?Math.round(s)+' s ago':s<5400?Math.round(s/60)+' min ago':s<172800?Math.round(s/3600)+' h ago':Math.round(s/86400)+' days ago'};
async function loadCtl(){try{S.ctl=await (await fetch('/api/control')).json();S.adm=await (await fetch('/api/admin_bot')).json()}catch(e){}if(S.tab==='ctl')renderCtl()}
function renderCtl(){const c=S.ctl;if(!c){$('v-ctl').innerHTML='<div class="card pad"><div class="sk" style="width:40%"></div></div>';return}
 if(document.activeElement&&document.activeElement.closest&&document.activeElement.closest('#v-ctl')&&document.activeElement.matches('input'))return;   /* never rebuild while typing */
 const p=c.proxy||{},pc=c.proxy_check;let chk='<div class="sm mut">Not checked since the program started. The check opens the exit IP page and sends 6 normal product calls (no retries) so you see the real blocking.</div>';
 if(pc){const tests=pc.tests||[],bad=(pc.blocked||0)+(pc.errors||0),rate=tests.length?Math.round(bad/tests.length*100):0;
  const ex=pc.exit||{},dx=pc.direct||{};
  chk=`<div class="kvl">${kvr('Checked',ago(pc.at))}${kvr('Exit IP (what Amazon sees)',ex.error?'<span class="tag bad">'+esc(ex.error)+'</span>':esc((ex.ip||'?')+' · '+(ex.org||'')+(ex.city?' · '+ex.city:'')))}${pc.direct?kvr('Server own IP (no proxy)',dx.error?esc(dx.error):esc((dx.ip||'?')+' · '+(dx.org||''))):''}${kvr('Normal answers',`<span style="color:var(--${rate>=50?'bad':rate>0?'warn':'ok'})">${pc.ok||0} of ${tests.length}</span> · blocked/errors ${bad} (${rate}%) · average ${pc.avg_ms||0} ms`)}</div>
  <div class="tw" style="margin-top:8px"><table><tbody>${tests.map(t=>`<tr><td class="mono xs">${t.asin}</td><td>${t.error?'<span class="tag bad">'+esc(t.error)+'</span>':(t.blocked?'<span class="tag bad">'+esc(t.blocked)+'</span>':'<span class="tag ok">OK '+t.status+'</span>')}</td><td class="mono mut">${t.ms} ms</td></tr>`).join('')}</tbody></table></div>`}
 $('v-ctl').innerHTML=`<div class="g2">
  <div class="card pad"><div class="row sb"><h2 style="margin:0">Proxy</h2><div class="row"><span class="tag ${p.on?'ok':'warn'}">${p.on?'ON':'OFF'}</span><button class="sw ${p.on?'on':''}" id="pxSw" onclick="toggleProxy(${!p.on})" ${p.configured?'':'disabled'} aria-label="Proxy on or off"></button></div></div>
   <div class="kvl" style="margin-top:8px">${kvr('Configured',p.configured?'yes':'<span style="color:var(--bad)">no (PROXY_URL / proxies.txt)</span>')}${kvr('Proxy address',esc(p.url||'—'))}${p.list?kvr('Proxy list',p.list+' IPs'):''}</div>
   <div class="row" style="margin-top:10px"><input id="pxUrl" class="field grow" placeholder="New proxy: http://user:password@host:port" autocomplete="off" spellcheck="false"><button class="btn pri" onclick="saveProxyUrl()">Save &amp; use</button></div>
   <div class="xs mut" style="margin-top:4px">The saved address is never shown again (only the host). Leave empty and press Save to remove the proxy.</div>
   <div class="sm mut" style="margin:8px 0">OFF = every request leaves from this server's own IP. Amazon blocks server IPs fast, so use it only to compare. The switch works at once, no restart, and is kept in <span class="mono">.env</span> as PROXY_ENABLED.</div>
   <div class="row" style="margin-bottom:10px"><button class="btn pri" id="pxChk" onclick="proxyCheck()">${ic('refresh')}Check proxy &amp; blocking</button></div><div id="pxRes">${chk}</div></div>
  <div class="card pad"><h2>Affiliate tag (all links)</h2>
   <div class="sm mut" style="margin-bottom:10px">One tag in every product link: Telegram alerts, the Copy button and Open links here. Change it once and it applies to everything from now on, whichever Creators API account fetched the data.</div>
   <div class="row"><input id="tagIn" class="field grow" value="${esc(c.tag||'')}" placeholder="yourtag-21" maxlength="40"><button class="btn pri" onclick="saveTag()">Save tag for all</button></div>
   <div class="kvl" style="margin-top:12px">${kvr('Link now',`<a class="mono xs" target="_blank" rel="noreferrer" href="${esc(c.sample)}">${esc(c.sample)}</a>`)}${kvr('Saved in','.env → AMAZON_TAG')}</div>
   <div class="sm mut" style="margin-top:10px">Links already sent to Telegram keep the tag they had. Amazon only credits sales to the tag in the link, so check it twice.</div></div></div>
 <div class="card pad" style="margin-top:14px"><div class="row sb"><h2 style="margin:0">Telegram admin bot</h2><span class="tag ${(S.adm||{}).has_token&&(S.adm||{}).chat_ids?'ok':'warn'}">${(S.adm||{}).has_token&&(S.adm||{}).chat_ids?'configured':'not set'}</span></div>
  <div class="sm mut" style="margin:8px 0 12px">A bot that sends you the report (check limit left, API errors, Amazon errors, new-offer / old / all products) and answers <span class="mono">/report /logs /errors /restart /stop /startservice</span> with buttons. Make the bot with @BotFather, send it <span class="mono">/start</span> once, and use your own Telegram user id (from @userinfobot). It runs as its own service (<span class="mono">amzn-admin</span>) so it can restart the tracker, and it reads these settings again every 30 seconds.</div>
  <div class="row" style="flex-wrap:wrap;gap:8px"><input id="admTok" class="field grow" style="min-width:260px" type="password" autocomplete="new-password" placeholder="${(S.adm||{}).has_token?'•••• '+S.adm.token_tail+' (saved) - paste to replace':'Bot token  123456789:AAH...'}"><input id="admId" class="field" style="width:190px" value="${esc((S.adm||{}).chat_ids||'')}" placeholder="Admin id(s)"><input id="admEvery" class="field" style="width:90px" type="number" min="0" value="${(S.adm||{}).every==null?60:S.adm.every}" title="minutes between reports, 0 = off"><span class="sm mut">min between reports</span><button class="btn pri" onclick="saveAdm()">Save</button><button class="btn" onclick="testAdm()">Send test message</button></div></div>`}
async function saveAdm(){const r=await post('/api/admin_bot',{token:$('admTok').value,chat_ids:$('admId').value,every:$('admEvery').value});if(r.ok){toast('Admin bot settings saved');$('admTok').value='';document.activeElement.blur();loadCtl()}else toast(r.error||'Not saved',1)}
async function testAdm(){const r=await post('/api/admin_bot_test',{});toast(r.ok?'Test message sent - check Telegram':(r.error||'Failed'),!r.ok)}
async function toggleProxy(on){if(!on&&!confirm('Switch the proxy OFF? Requests will leave from the server IP and Amazon will probably block them.'))return;const r=await post('/api/proxy',{on});if(r.error){toast(r.error,1);return}toast('Proxy '+(on?'ON':'OFF'));loadCtl();loadHealth()}
async function saveProxyUrl(){const v=$('pxUrl').value.trim();if(!v&&!confirm('Remove the proxy address?'))return;const r=await post('/api/proxy_url',{url:v});if(r.error){toast(r.error,1);return}$('pxUrl').value='';document.activeElement.blur();toast(v?'Proxy saved and in use - checking it now':'Proxy removed');await loadCtl();if(v)proxyCheck()}
async function proxyCheck(){const b=$('pxChk');b.disabled=true;b.classList.add('spin');toast('Checking… about 15 seconds');try{const r=await post('/api/proxy_check',{n:6});if(r.error)toast(r.error,1);else toast('Proxy check done')}catch(e){toast('Check failed',1)}b.disabled=false;b.classList.remove('spin');loadCtl()}
async function saveTag(){const v=$('tagIn').value.trim();const r=await post('/api/tag',{tag:v});if(r.ok){toast('Tag saved for all links: '+r.tag);loadCtl();loadDeals();if(S.tab==='watch')loadWatch()}else toast(r.error||'Not saved',1)}
/* ---------- Creators API: usage + how to see that the limit grew ---------- */
async function loadApi(){try{S.api=await (await fetch('/api/creators')).json()}catch(e){}if(S.tab==='api')renderApi()}
function renderApi(){const a=S.api;if(document.activeElement&&document.activeElement.closest&&document.activeElement.closest('#v-api')&&document.activeElement.matches('input,select'))return;if(!a){$('v-api').innerHTML='<div class="card pad"><div class="sk" style="width:40%"></div></div>';return}
 const k=a.counters||{},skipped=(k.api_same||0)+(k.api_oos||0),byAcc={};(a.probes||[]).forEach(p=>{(byAcc[p.account]=byAcc[p.account]||[]).push(p)});
 const last=n=>{const L=byAcc[n]||[];return L[L.length-1]},first=n=>(byAcc[n]||[])[0];
 const verdict=n=>{const L=byAcc[n]||[];if(!L.length)return '<span class="mut">not measured</span>';const l=L[L.length-1],pr=L.length>1?L[L.length-2]:null;
  const base=`<b>${l.tps}</b> req/s · ~${(l.tpd_est||0).toLocaleString('en-IN')} calls/day · ${ago(l.at)}`;
  if(l.error)return `<span class="tag bad">${esc(String(l.error).slice(0,60))}</span>`;
  if(!pr)return base+' <span class="tag">first measurement</span>';
  return base+(l.tps>pr.tps?` <span class="tag ok">Increased from ${pr.tps}</span>`:l.tps<pr.tps?` <span class="tag bad">Dropped from ${pr.tps}</span>`:' <span class="tag">same as before</span>')};
 const accs=(a.accounts||[]).map(x=>{const cap=x.cap||8640,pct=Math.min(100,Math.round(x.calls_today/cap*100));
  return `<tr><td class="b">#${x.n}</td><td class="mono xs">${esc(x.tag)}</td><td><div class="b">${x.calls_today.toLocaleString('en-IN')} <span class="mut">of ${cap.toLocaleString('en-IN')} · ${pct}% used · ${Math.max(0,cap-x.calls_today).toLocaleString('en-IN')} left</span></div><div style="height:4px;border-radius:3px;background:var(--bg2);margin-top:5px"><div style="height:4px;border-radius:3px;width:${pct}%;background:var(--${pct>85?'bad':pct>60?'warn':'ok'})"></div></div></td>
   <td>${x.r429_today?`<span class="tag bad">${x.r429_today} today</span>`:'<span class="tag ok">none</span>'}</td><td>${x.paused?'<span class="tag warn">paused</span>':(x.stopped?`<span class="tag bad">stopped (429) · retry ${hm(x.retry_at)}</span>`:(x.resting_s?`<span class="tag warn">resting ${x.resting_s}s</span>`:'<span class="tag ok">ready</span>'))}</td><td>${verdict(x.n)}</td>
   <td><div class="row"><button class="btn sm" onclick="probeApi(${x.n})" id="pb${x.n}" ${x.paused?'disabled':''}>Measure limit</button><button class="btn sm" onclick="pauseAcc(${x.n},${!x.paused})">${x.paused?'Resume':'Pause'}</button><button class="btn sm" onclick="rmAcc(${x.n})">Remove</button></div></td></tr>`}).join('');
 const q=a.quota||{},pc=q.pct||0;
 const quotaMsg=q.exhausted?'<b style="color:var(--bad)">The daily quota is used up.</b> Amazon answers 429 until it resets.':(q.exhaust_at?`At the pace of the last 15 minutes the quota is <b style="color:var(--${pc>85?'bad':'warn'})">used up around ${hm(q.exhaust_at)}</b> today.`:'At this pace the quota <b style="color:var(--ok)">lasts until the day ends</b>.');
 const quotaCard=`<div class="card pad" style="margin-bottom:14px"><div class="row sb"><h2 style="margin:0">Today's API quota</h2><span class="mono xs mut">${q.per_min||0} calls/min right now</span></div>
  <div style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:12px 0"><div><div class="mut xs">Used</div><div style="font-size:24px;font-weight:650">${(q.used||0).toLocaleString('en-IN')}</div><div class="sm mut">${pc}% of ${(q.cap||0).toLocaleString('en-IN')}</div></div>
  <div><div class="mut xs">Pending (left today)</div><div style="font-size:24px;font-weight:650;color:var(--${pc>85?'bad':'ok'})">${(q.left||0).toLocaleString('en-IN')}</div><div class="sm mut">${(100-pc).toFixed(1)}% · about ${((q.left||0)*10).toLocaleString('en-IN')} product checks</div></div>
  <div><div class="mut xs">Expected by day end</div><div style="font-size:24px;font-weight:650">${(q.projected||0).toLocaleString('en-IN')}</div><div class="sm mut">${q.projected_pct||0}% of the limit at the current pace</div></div>
  <div><div class="mut xs">Limit runs out</div><div style="font-size:24px;font-weight:650;color:var(--${q.exhaust_at?'bad':'ok'})">${q.exhausted?'now':(q.exhaust_any?(q.exhaust_at?hm(q.exhaust_any):new Date(q.exhaust_any*1000).toLocaleString([],{day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit'})):'—')}</div><div class="sm mut">${q.exhausted?'used up':(q.exhaust_at?'today':'not today · day ends '+(q.day_end?hm(q.day_end):'')+' IST')}</div></div></div>
  <div style="height:8px;border-radius:5px;background:var(--bg2)"><div style="height:8px;border-radius:5px;width:${Math.min(100,pc)}%;background:var(--${pc>85?'bad':pc>60?'warn':'ok'})"></div></div>
  <div class="sm" style="margin-top:10px">${quotaMsg}</div>
  <div class="sm mut" style="margin-top:6px">The tracker does not slow itself down. If an account keeps getting 429 (limit reached) it is <b>stopped for 30 minutes</b> and tried again after that; the table below shows it as "stopped". Amazon does not publish when its daily count restarts; ours restarts at 00:00 IST.</div>
  <div class="row" style="flex-wrap:wrap;gap:8px;margin-top:12px"><span class="sm mut">Limits Amazon gave you:</span><input id="lmDay" class="field" style="width:130px" type="number" min="100" value="${q.cap_each||8640}" title="calls per day, one account"><span class="sm mut">calls/day per account</span><input id="lmGap" class="field" style="width:80px" type="number" min="0.05" step="0.05" value="${q.gap||1.2}" title="seconds between two calls of one account"><span class="sm mut">seconds between calls (one account)</span><button class="btn" onclick="saveLimits()">Save limits</button></div></div>`;
 const used=new Set((a.accounts||[]).map(x=>x.n)),free=[];for(let i=1;i<=10;i++)if(!used.has(i))free.push(i);
 const addForm=`<div class="card pad" style="margin-bottom:14px"><h2>Add or change an account</h2><div class="sm mut" style="margin-bottom:10px">Up to 10 accounts. Each one adds about one call a second (10 more products), so 2 accounts check twice as fast, 10 accounts ten times. Saved in <span class="mono">.env</span>; the secret is never shown again.</div>
  <div class="row" style="flex-wrap:wrap;gap:8px"><select id="acN" class="field" style="width:110px">${[1,2,3,4,5,6,7,8,9,10].map(i=>`<option value="${i}" ${i===free[0]?'selected':''}>Account ${i}${used.has(i)?' (replace)':''}</option>`).join('')}</select>
  <input id="acId" class="field grow" style="min-width:200px" placeholder="Credential ID" autocomplete="off"><input id="acSec" class="field grow" style="min-width:200px" type="password" placeholder="Credential secret" autocomplete="new-password"><input id="acTag" class="field" style="width:150px" placeholder="tag-21" maxlength="40"><input id="acVer" class="field" style="width:70px" placeholder="3.2" maxlength="5"><button class="btn pri" onclick="saveAcc()">Save account</button></div></div>`;
 const hist=(a.probes||[]).slice().reverse().slice(0,12).map(p=>`<tr><td>${new Date(p.at*1000).toLocaleString([],{day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit'})}</td><td>#${p.account} <span class="mono xs mut">${esc(p.tag||'')}</span></td><td class="b">${p.tps} req/s</td><td class="mono mut">${(p.tpd_est||0).toLocaleString('en-IN')} / day</td><td class="mut xs">${(p.steps||[]).map(s=>s.per_second+'/s: '+Object.entries(s.codes).map(([c,n])=>n+'×'+c).join(' ')).join(' · ')}</td></tr>`).join('');
 $('v-api').innerHTML=`<div class="stats" style="grid-template-columns:repeat(5,minmax(0,1fr))">
  <div class="stat"><div class="l">Offer / EMI page checks</div><div class="v"><button class="sw ${a.offers?'on':''}" onclick="toggleOffers(${!a.offers})" aria-label="Offer checks"></button></div><div class="s">${a.offers?'on: pages opened for offers':'OFF: API only, no page opened'}</div></div>
  <div class="stat"><div class="l">Hybrid mode</div><div class="v"><button class="sw ${a.hybrid?'on':''}" onclick="toggleHybrid(${!a.hybrid})" aria-label="Hybrid mode"></button></div><div class="s">${a.hybrid?'API checks price + stock first':'off: every product opens its page'}</div></div>
  <div class="stat"><div class="l">API calls today</div><div class="v">${(a.used||0).toLocaleString('en-IN')}</div><div class="s">of ~${(a.cap_day||0).toLocaleString('en-IN')} allowed · ${a.rate60} calls/s now${a.paced?' · <b style="color:var(--warn)">pacing '+a.paced+' s</b>':''}</div></div>
  <div class="stat"><div class="l">Page requests saved</div><div class="v" style="color:var(--ok)">${skipped.toLocaleString('en-IN')}</div><div class="s">${(k.api_same||0)} price unchanged · ${(k.api_oos||0)} out of stock</div></div>
  <div class="stat"><div class="l">Sent on to page check</div><div class="v">${(k.api_full||0).toLocaleString('en-IN')}</div><div class="s">${(k.api_err||0)} API errors${a.last_error?' · '+esc(a.last_error.slice(0,70)):''}</div></div></div>
 ${quotaCard}${addForm}<div class="card" style="margin-bottom:14px"><div class="pad"><h2>Accounts and the limit Amazon gives each</h2><div class="sm mut">Press <b>Measure limit</b>: it sends 1, 2, 3 … requests per second for two seconds each and stops at the first “429 too many requests”. The highest clean rate is your real limit today. Run it again after a few days and the table says <span class="tag ok">Increased</span> when Amazon has raised it.</div></div>
  <div class="tw"><table><thead><tr><th>Account</th><th>Tag</th><th>Calls today</th><th>429 errors</th><th>State</th><th>Measured limit</th><th></th></tr></thead><tbody>${accs||'<tr><td colspan="7"><div class="empty">No account in .env yet (CREATORS_1_ID, CREATORS_1_SECRET, CREATORS_1_TAG).</div></td></tr>'}</tbody></table></div></div>
 <div class="g2"><div class="card pad"><h2>How Amazon sets the limit</h2><div class="kvl">${kvr('Start','1 request/s · 8,640 a day (first 30 days)')}${kvr('Growth','more with the sales your API links bring')}${kvr('Maximum','10 requests/s')}${kvr('One request','up to 10 products')}${kvr('Too fast','429 error')}</div>
   <div class="sm mut" style="margin-top:10px">Check the sales Amazon credits to the API in <b>Associates Central → Reports → Link Type Performance</b>. The limit is recalculated daily from the last 30 days of shipped revenue, so it moves slowly: measure here once a week.</div></div>
  <div class="card"><div class="pad" style="padding-bottom:6px"><h2>Measurements</h2></div><div class="tw"><table><thead><tr><th>When</th><th>Account</th><th>Limit</th><th>Daily</th><th>Steps</th></tr></thead><tbody>${hist||'<tr><td colspan="5"><div class="empty">Nothing measured yet.</div></td></tr>'}</tbody></table></div></div></div>`}
async function saveAcc(){const r=await post('/api/creators_account',{n:+$('acN').value,id:$('acId').value,secret:$('acSec').value,tag:$('acTag').value,version:$('acVer').value});if(r.ok){toast('Account saved - '+r.accounts+' in use');$('acId').value=$('acSec').value='';document.activeElement.blur();loadApi()}else toast(r.error||'Not saved',1)}
async function pauseAcc(n,p){const r=await post('/api/creators_pause',{n,paused:p});if(r.ok){toast('Account '+n+(p?' paused':' resumed')+' - '+r.active+' active');loadApi()}else toast(r.error||'Failed',1)}
async function rmAcc(n){if(!confirm('Remove account '+n+'? Its lines in .env are cleared.'))return;const r=await post('/api/creators_account',{n,id:'',secret:'',tag:''});if(r.ok){toast('Account '+n+' removed');loadApi()}else toast(r.error||'Failed',1)}
async function saveLimits(){const r=await post('/api/creators_limits',{daily:+$('lmDay').value,gap:+$('lmGap').value});if(r.ok){toast('Limits saved');document.activeElement.blur();loadApi()}else toast(r.error||'Not saved',1)}
async function toggleOffers(on){if(!on&&!confirm('Switch offer / EMI page checks OFF?\nOnly price, stock and title from the Creators API are tracked. No bank or EMI offers are read, and alerts only use the offers saved earlier.'))return;const r=await post('/api/offers',{on});if(r.error||r.ok===false){toast(r.error||'Not changed',1);return}toast(on?'Offer checks ON':'API-only mode ON');loadApi()}
async function toggleHybrid(on){const r=await post('/api/hybrid',{on});if(r.error){toast(r.error,1);return}toast('Hybrid mode '+(on?'ON':'OFF'));loadApi()}
async function probeApi(n){const b=$('pb'+n);if(b){b.disabled=true;b.textContent='Measuring… (up to 40 s)'}try{const r=await post('/api/creators_probe',{account:n});if(r.error)toast(r.error,1);else toast('Limit measured: '+r.tps+' requests/second')}catch(e){toast('Measurement failed',1)}loadApi()}

/* ---------- priority rules ---------- */
async function loadPrio(){try{S.prio=await (await fetch('/api/priority_rules')).json()}catch(e){}if(S.tab==='prio')renderPrio()}
function renderPrio(){const p=S.prio;if(document.activeElement&&document.activeElement.matches&&document.activeElement.matches('#v-prio textarea,#v-prio input'))return;
 if(!p){$('v-prio').innerHTML='<div class="card pad"><div class="sk" style="width:40%"></div></div>';return}
 const T=p.tiers||{},every={P0:p.every.P0,P1:p.every.P1,P2:p.every.P2,P3:p.every.P3};const mn=s=>s>=3600?(s/3600)+' h':s>=60?(s/60)+' min':s+' s';
 const tile=k=>`<div class="stat"><div class="l">${k} · checked every ${mn(every[k])}</div><div class="v">${((T[k]||{}).total||0).toLocaleString('en-IN')}</div><div class="s">${((T[k]||{}).waiting||0)} waiting for their turn</div></div>`;
 $('v-prio').innerHTML=`<div class="stats">${['P0','P1','P2','P3'].map(tile).join('')}</div>
 <div class="g2"><div class="card pad"><h2>Model rules</h2><div class="sm mut" style="margin-bottom:8px">One line per rule: <span class="mono">P0: pattern</span>. The pattern is matched against the product title, upper or lower case does not matter, and the <b>first</b> matching line wins. A product you set by hand in the Watchlist always keeps your tier. Products that match no rule use the automatic tier (target price → P0, added by hand → P1, crawled → P2).</div>
  <textarea id="prText" class="field mono" style="width:100%;height:230px;font-size:12px;line-height:1.5" spellcheck="false">${esc(p.text)}</textarea>
  ${(p.errors||[]).length?`<div class="sm" style="color:var(--bad);margin-top:6px">${p.errors.map(esc).join('<br>')}</div>`:''}
  <div class="row" style="margin-top:10px"><button class="btn pri" onclick="savePrio()">Save rules</button><button class="btn" onclick="$('prText').value=S.prio.default;toast('Defaults loaded - press Save')">Load defaults</button></div></div>
 <div class="card pad"><h2>What each rule matches now</h2><div class="tw"><table><thead><tr><th>Tier</th><th>Pattern</th><th>Products</th></tr></thead><tbody>${(p.rules||[]).map(r=>`<tr><td><span class="tag">${r.tier}</span></td><td class="mono xs">${esc(r.pattern)}</td><td class="b">${r.count}${r.sample?`<div class="xs mut" style="font-weight:400;max-width:260px">${esc(r.sample)}</div>`:''}</td></tr>`).join('')||'<tr><td colspan="3"><div class="empty">No rules.</div></td></tr>'}</tbody></table></div>
  <div class="sm" style="margin:12px 0 0;padding:10px;border:1px solid var(--line);border-radius:var(--r-sm)"><b>API quota</b> · at these intervals the tracker needs about <b>${p.budget.need.toLocaleString('en-IN')}</b> API calls a day; ${p.budget.accounts} account(s) allow about <b>${p.budget.have.toLocaleString('en-IN')}</b>. ${p.budget.need>p.budget.have?'<span style="color:var(--bad)">Too many: the tracker will slow down to fit, lowest priority last. Make the P0/P1 intervals longer or add accounts.</span>':'<span style="color:var(--ok)">Fits.</span>'}</div>
  <div class="sm mut" style="margin:12px 0 8px">Every night at <b>${esc(p.force_at)}</b> ${esc(p.force_label)} product is re-checked in full (price, stock, EMI, offers), whatever the API says. Last night's run: <b>${esc(p.force_last||'not yet')}</b>.</div>
  <button class="btn" id="fcBtn" onclick="forceNow()">${ic('refresh')}Recheck ${esc(p.force_label)} product now</button></div></div>`}
async function savePrio(){const r=await post('/api/priority_rules',{text:$('prText').value});if(r.ok){toast(r.errors&&r.errors.length?'Saved, but a line was skipped':'Rules saved');document.activeElement.blur();loadPrio();loadHealth()}else toast(r.error||'Not saved',1)}
async function forceNow(){if(!confirm('Re-check '+((S.prio||{}).force_label||'every')+' product in full now?'))return;const r=await post('/api/force_recheck',{});toast(r.n+' products queued for a full recheck');loadPrio()}

function setTab(k){S.tab=k;['deals','watch','cats','prio','ctl','api','health','logs'].forEach(x=>$('v-'+x).classList.toggle('hide',x!==k));chrome();
 if(k==='watch')loadWatch();if(k==='cats')loadCats();if(k==='prio'){renderPrio();loadPrio()}if(k==='ctl'){renderCtl();loadCtl()}if(k==='api'){renderApi();loadApi()}if(k==='health')renderHealth();if(k==='logs')renderLogs();if(k==='deals')renderDeals()}
/* ---------- chime / notifications / scheduler ---------- */
function chime(){try{const C=window.AudioContext||window.webkitAudioContext,c=new C();[[880,0,.16],[1174.66,.1,.32]].forEach(([f,a,b])=>{const o=c.createOscillator(),g=c.createGain();o.frequency.value=f;g.gain.setValueAtTime(.2,c.currentTime+a);g.gain.exponentialRampToValueAtTime(.001,c.currentTime+b);o.connect(g);g.connect(c.destination);o.start(c.currentTime+a);o.stop(c.currentTime+b)})}catch(e){}}
function toggleSound(){S.sound=!S.sound;localStorage.setItem('ar_sound',S.sound);if(S.sound)chime();chrome()}
async function enableNotif(){if(typeof Notification==='undefined')return;await Notification.requestPermission();chrome()}
async function toggleSched(){const run=S.health&&!S.health.paused;if(S.health)S.health.paused=run;chrome();await post('/api/'+(run?'pause':'resume'));loadHealth()}
/* ---------- deals ---------- */
const pill=(on,l,js)=>`<button class="${on?'on':''}" onclick="${js}">${l}</button>`;
function bankMatch(d,b){const t=((d.bank||'')+' '+(d.emi||'')+' '+(d.reason||'')).toUpperCase();if(b==='ALL')return true;if(b==='NO_COST_EMI')return t.includes('NO COST EMI');if(b==='EMI_24M')return /\b24M|24 ?MONTH/.test(t);if(b==='EMI_18M')return /\b18M|18 ?MONTH/.test(t);if(b==='AMAZONPAY')return t.includes('AMAZON PAY');return t.includes(b)}
function setF(k,v){S[k]=v;renderDeals()}
function renderDeals(){
 let L=S.deals.filter(d=>(S.dcat==='ALL'||d.category===S.dcat)&&bankMatch(d,S.bank));
 if(S.sort==='DISCOUNT_PCT')L.sort((a,b)=>b.pct-a.pct);else if(S.sort==='SAVINGS_AMT')L.sort((a,b)=>b.saving-a.saving);else if(S.sort==='GLITCH_ONLY')L=L.filter(d=>d.pct>=35).sort((a,b)=>b.pct-a.pct);else L.sort((a,b)=>b.at-a.at);
 const cats=['ALL',...new Set(S.deals.map(d=>d.category).filter(Boolean))];
 const sel=(k,opts)=>`<select class="field" onchange="setF('${k}',this.value)">${opts.map(([v,l])=>`<option value="${v}" ${v===S[k]?'selected':''}>${l}</option>`).join('')}</select>`;
 let h=`<div class="bar"><div class="seg">${cats.map(c=>pill(S.dcat===c,c==='ALL'?'All ('+S.deals.length+')':esc(CAT[c]||c),`setF('dcat','${c}')`)).join('')}</div><span class="grow"></span>
  <span class="mut sm">Bank</span>${sel('bank',[['ALL','All banks'],['AMAZONPAY','Amazon Pay ICICI'],['SBI','SBI cards'],['HDFC','HDFC Bank'],['ICICI','ICICI Bank'],['AXIS','Axis Bank'],['NO_COST_EMI','All No Cost EMI'],['EMI_24M','24M No Cost EMI'],['EMI_18M','18M No Cost EMI']])}
  <span class="mut sm">Sort</span>${sel('sort',[['NEWEST','Newest detected'],['DISCOUNT_PCT','Highest % discount'],['SAVINGS_AMT','Highest ₹ savings'],['GLITCH_ONLY','Glitches & crashes only']])}</div>`;
 if(!L.length)h+=`<div class="card empty"><b style="color:var(--text)">No matching deals</b><div class="sm" style="margin-top:4px">Deals appear here the moment an alert is sent to Telegram. Try other filters.</div></div>`;
 else{h+='<div class="deals">';for(const d of L){const glitch=d.pct>=35,t=(d.bank+' '+d.emi+' '+d.reason).toUpperCase(),m24=/\b24M/.test(t),m18=/\b18M/.test(t),atl=/LOWEST|ALL.TIME/.test(t);
  const tm=new Date(d.at*1000).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});
  h+=`<div class="card deal"><div class="row sb head"><div class="tags"><span class="tag ${glitch?'bad':d.score>=90?'warn':'acc'}">${glitch?'Glitch price':'Score '+d.score}</span>${m24?'<span class="tag acc">24M No Cost EMI</span>':m18?'<span class="tag acc">18M No Cost EMI</span>':''}${atl?'<span class="tag ok">Lowest ever</span>':''}${d.category?`<span class="tag">${esc(CAT[d.category]||d.category)}</span>`:''}</div><span class="mono xs mut" style="flex:none">${tm}</span></div>
  <h3 title="${esc(d.title)}">${esc(d.title)}</h3>
  <div class="kv"><div><span class="mut">Selling price</span><span>${inr(d.price)}${d.previous&&d.previous>d.price?' <s class="mut xs">'+inr(d.previous)+'</s>':''}</span></div>
   <div><span class="b" style="color:var(--ok)">Blocked on card (OTP)</span><span class="final">${inr(d.final)}</span></div>
   <div><span class="mut">You save</span><span class="b">${inr(d.saving)} <span class="mut b">(${d.pct}%)</span></span></div></div>
  <div class="notes">${d.bank?`<div class="note" title="${esc(d.bank)}"><b>Bank</b> · ${esc(d.bank)}</div>`:''}${d.emi?`<div class="note mono xs" title="${esc(d.emi)}">${esc(d.emi)}</div>`:''}<div class="note t3" title="${esc(d.reason)}"><b>Trigger</b> · ${esc(d.reason)}</div></div>
  <div class="row sb foot"><span class="mono xs mut">${d.asin}</span><div class="row"><button class="btn sm" onclick="copyLink('${d.asin}')">${ic('copy')}Copy</button><a class="btn sm pri" target="_blank" rel="noreferrer" href="${lk(d.asin)}">Open ${ic('ext')}</a></div></div></div>`}h+='</div>'}
 setHTML('v-deals',h)}
const lk=a=>'https://www.amazon.in/dp/'+a+(S.tag?'?tag='+S.tag:'');
function copyLink(a){navigator.clipboard.writeText(lk(a));toast('Link copied')}
/* ---------- terminal + admin activity ---------- */
const L={sub:'term',last:0,lines:[],paused:false,follow:true,lvl:'ALL',q:'',busy:false,act:[],aq:''};
const lcls=t=>/traceback|\berror\b|exception|failed|refused|\[error\]/i.test(t)?'e':/warn|429|blocked|stopped|resting|captcha|paused/i.test(t)?'w':/\[api|\[creators|\[api-only/i.test(t)?'a':/\[discover|\[admin|\[priority/i.test(t)?'x':/started|loaded|ok\b|finished|new/i.test(t)?'d':'';
function renderLogs(){if(!$('lshell')){$('v-logs').innerHTML=`<div id="lshell"><div class="tb"><div class="seg" id="lsub"></div><span class="grow"></span></div><div id="lterm"></div><div id="lact" class="hide"></div></div>`}
 setHTML('lsub',pill(L.sub==='term','Terminal',"L.sub='term';renderLogs()")+pill(L.sub==='act','Admin activity',"L.sub='act';renderLogs()"));
 $('lterm').classList.toggle('hide',L.sub!=='term');$('lact').classList.toggle('hide',L.sub!=='act');
 if(L.sub==='term'){if(!$('term')){$('lterm').innerHTML=`<div class="tb"><input id="lq" class="field" style="width:260px" autocomplete="off" placeholder="Filter lines (text)" oninput="L.q=this.value;drawTerm()" value="${esc(L.q)}"><div class="seg" id="llv"></div><span class="grow"></span><span class="live" id="llive"><i></i><span>live</span></span><button class="btn sm" id="lpause" onclick="L.paused=!L.paused;lbar()"></button><button class="btn sm" onclick="L.lines=[];drawTerm()">Clear view</button><button class="btn sm" onclick="navigator.clipboard.writeText(L.lines.map(x=>x.t).join('\n'));toast('Copied')">Copy</button></div><div class="term" id="term" onscroll="const e=this;L.follow=e.scrollTop+e.clientHeight>=e.scrollHeight-30"></div><div class="sm mut" id="lcount" style="margin-top:6px"></div>`}
  lbar();pollLogs(true)}
 else{if(!$('lact').innerHTML)$('lact').innerHTML=`<div class="tb"><input id="aq" class="field" style="width:280px" autocomplete="off" placeholder="Search who / what / details" oninput="L.aq=this.value;loadAct()"><span class="grow"></span><span class="sm mut">Everything done from the dashboard and the Telegram admin bot. Passwords, tokens and proxy credentials are never written here.</span></div><div class="card"><div class="tw"><table><thead><tr><th>When (IST)</th><th>Who</th><th>Action</th><th>Details</th></tr></thead><tbody id="abody"></tbody></table></div></div>`;loadAct()}}
function lbar(){const p=$('lpause');if(p)p.textContent=L.paused?'Resume':'Pause';const lv=$('llive');if(lv){lv.className='live'+(L.paused?' off':'');lv.lastChild.textContent=L.paused?'paused':'live'}
 setHTML('llv',['ALL','Errors','API','Discover','Admin'].map(x=>pill(L.lvl===x,x,`L.lvl='${x}';lbar();drawTerm()`)).join(''))}
function lmatch(t){const q=L.q.trim().toLowerCase();if(q&&!t.toLowerCase().includes(q))return false;
 if(L.lvl==='Errors')return/traceback|error|exception|failed|refused|429|blocked|warn|stopped/i.test(t);if(L.lvl==='API')return/\[api|\[creators/i.test(t);if(L.lvl==='Discover')return/\[discover/i.test(t);if(L.lvl==='Admin')return/\[admin|dashboard|telegram/i.test(t);return true}
function drawTerm(){const e=$('term');if(!e)return;const rows=L.lines.filter(x=>lmatch(x.t));
 e.innerHTML=rows.map(x=>{const m=x.t.match(/^(\d{2} \w{3} \d{2}:\d{2}:\d{2}) \| (.*)$/);return m?`<div class="${lcls(m[2])}"><span class="t">${esc(m[1])}</span>  ${esc(m[2])}</div>`:`<div class="${lcls(x.t)||'t'}">${esc(x.t)}</div>`}).join('')||'<div class="t">No lines yet.</div>';
 $('lcount').textContent=rows.length+' lines shown · '+L.lines.length+' kept in memory (the full log is tracker.log on the server)';if(L.follow)e.scrollTop=e.scrollHeight}
async function pollLogs(first){if(L.busy||S.tab!=='logs'||L.sub!=='term'||(L.paused&&!first))return;L.busy=true;
 try{const r=await (await fetch('/api/logs?after='+(first&&!L.lines.length?0:L.last)+'&n='+(L.lines.length?500:800))).json();if(r.last<L.last){L.lines=[];L.last=0}
  if(r.lines.length){L.lines=L.lines.concat(r.lines).slice(-3000)}L.last=r.last;if(r.lines.length||first)drawTerm()}catch(e){}L.busy=false}
setInterval(()=>{if(!document.hidden)pollLogs(false)},1500);
async function loadAct(){if(S.tab!=='logs'||L.sub!=='act'||document.activeElement===$('aq')&&false)return;
 try{const r=await (await fetch('/api/audit?n=300&q='+encodeURIComponent(L.aq))).json();
  const fmt=t=>new Date(t*1000).toLocaleString('en-IN',{timeZone:'Asia/Kolkata',day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false});
  setHTML('abody',r.rows.length?r.rows.map(x=>`<tr><td class="mono xs" style="white-space:nowrap">${fmt(x.ts)}</td><td><span class="tag ${x.actor.startsWith('telegram')?'acc':''}">${esc(x.actor)}</span></td><td class="b">${esc(x.action)}</td><td class="mut">${esc(x.detail)}</td></tr>`).join(''):'<tr><td colspan="4"><div class="empty">Nothing done yet.</div></td></tr>')}catch(e){}}
setInterval(()=>{if(!document.hidden&&S.tab==='logs'&&L.sub==='act'&&document.activeElement!==$('aq'))loadAct()},5000);
/* ---------- watchlist (server-side paging: only 50 rows are ever fetched) ---------- */
const PS=50;let wT=null,wReq=0;
function loadWatch(keepFocus){const w=S.w;w.loading=true;renderWatch();const id=++wReq;
 fetch(`/api/products?page=${w.page}&size=${PS}&cat=${encodeURIComponent(w.cat)}&q=${encodeURIComponent(w.q)}&tier=${w.tier}`).then(r=>r.json()).then(d=>{if(id!==wReq)return;w.data=d;w.loading=false;renderWatch()}).catch(()=>{w.loading=false;renderWatch()})}
function wSet(k,v){S.w[k]=v;S.w.page=1;S.w.sel.clear();loadWatch()}
function wSearch(v){S.w.q=v;S.w.page=1;S.w.sel.clear();clearTimeout(wT);wT=setTimeout(loadWatch,260)}
function renderWatch(){const w=S.w,d=w.data,dsc=(S.health&&S.health.discover)||{};
 if(!$('wshell')){$('v-watch').innerHTML=`<div id="wshell">
  <div class="card pad bar" style="margin-bottom:14px"><input id="newAsin" class="field grow" placeholder="Paste Amazon URL or ASIN (several allowed, one per line or space separated)"><input id="newTgt" class="field" type="number" placeholder="Target ₹" style="width:120px"><select id="newPrio" class="field" style="width:150px"><option value="">Priority: auto</option><option>P0</option><option>P1</option><option>P2</option><option>P3</option></select><button class="btn pri" onclick="addP()">Add product</button><span id="addMsg" class="sm" style="color:var(--ok)"></span></div>
  <div class="card pad" style="margin-bottom:14px"><div class="bar" style="margin-bottom:8px"><b>Crawl Amazon</b><input id="crawlQ" list="crawlList" class="field grow" placeholder="Category (mobiles, daily_essentials …) or any word (shoes)"><datalist id="crawlList"></datalist>
   <button class="btn pri" id="crawlGo" onclick="disc($('crawlQ').value)">Crawl</button><button class="btn" id="crawlAll" onclick="if(confirm('Crawl EVERY category? This sends many search requests and can take hours.'))disc('all')">Crawl all</button><button class="btn" id="junkBtn" onclick="junk()" title="Remove accessories, spares and wrong items the crawler added">Clean junk</button><button class="btn bad hide" id="crawlStop" onclick="post('/api/discover_stop');toast('Stopping…')">Stop</button></div>
   <div class="sm mut">Uses the Amazon Creators API search (10 products per call, no page blocking) when an API account is set; otherwise search pages. Runs only when you click — never automatically. Categories and their search prompts live in <span class="mono">categories.py</span>. If Amazon blocks search pages: <span class="mono">python tracker.py discover --from-file page.har</span></div><div class="sm b" id="crawlStatus" style="margin-top:6px"></div></div>
  <div class="tiles" id="wtiles"></div>
  <div class="bar" style="margin-bottom:10px"><input id="qIn" name="wl_search_${Date.now()}" type="search" autocomplete="off" autocorrect="off" spellcheck="false" class="field grow" style="max-width:420px" placeholder="Search name, brand or ASIN" oninput="wSearch(this.value)" value="${esc(w.q)}"><span class="grow"></span><span class="sm mut" id="wcount"></span><button class="btn" id="fBtn" onclick="fpOpen()">${ic('watch')}Filter category</button></div>
  <div class="chips" id="wchips"></div>
  <div class="fpanel hide" id="wfilter"><div class="row sb" style="margin-bottom:10px"><b id="fpTitle">Filter</b><button class="btn sm" onclick="$('wfilter').classList.add('hide')">Close</button></div>
   <div class="sm mut" style="margin-bottom:12px">Your own rule for this category - it does not depend on Amazon. Products that fail it are removed from the Watchlist. Write words separated by commas; leave a box empty to skip it.</div>
   <div class="fgrid"><div><label>KEEP only titles that contain one of these words</label><input id="fKeep" class="field" style="width:100%" placeholder="e.g. 5g, smartphone, gb ram"></div>
   <div><label>REMOVE titles that contain any of these words</label><input id="fDrop" class="field" style="width:100%" placeholder="e.g. panel, battery, charger, case, cover, for iqoo"></div>
   <div><label>Lowest price ₹ (cheaper is removed)</label><input id="fMin" type="number" class="field" style="width:100%" placeholder="e.g. 5000"></div>
   <div><label>Highest price ₹ (dearer is removed)</label><input id="fMax" type="number" class="field" style="width:100%" placeholder="no limit"></div></div>
   <div class="row" style="margin:12px 0 6px;gap:18px;flex-wrap:wrap"><label style="display:flex;gap:6px;align-items:center;margin:0"><input type="checkbox" class="cbx" id="fMine"> also check products I added myself</label><label style="display:flex;gap:6px;align-items:center;margin:0"><input type="checkbox" class="cbx" id="fSave" checked> use this rule for future crawls too</label></div>
   <div class="row" style="gap:8px;flex-wrap:wrap"><button class="btn" onclick="fpPreview()">Preview what will be removed</button><button class="btn bad" id="fGo" onclick="fpApply()">Filter - remove the rest</button><button class="btn" id="fClr" onclick="fpClear()">Clear saved rule</button><span class="sm" id="fMsg" style="margin-left:6px"></span></div>
   <div class="sm" id="fPrev" style="margin-top:10px"></div></div>
  <div class="bulk hide" id="wbulk"></div>
  <div class="card"><div class="tw"><table><thead><tr><th style="width:34px"><input type="checkbox" class="cbx" id="wall" title="Select this page" onchange="wAll(this.checked)"></th><th>Product</th><th>Selling</th><th>Last price</th><th>Blocked on card</th><th>Lowest</th><th>Target ₹</th><th>Priority</th><th>Status</th><th></th></tr></thead><tbody id="wbody"></tbody></table></div><div class="pg" id="wpg"></div></div></div>`}
 crawlUI();
 setHTML('crawlList',(S.cats||[]).filter(c=>c.key!=='other').map(c=>`<option value="${c.key}">${esc(c.name)}</option>`).join(''));
 const chips=d?d.cats:{};const total=Object.values(chips).reduce((a,b)=>a+b,0);
 const ch=(on,l,n,js)=>`<button class="${on?'on':''}" onclick="${js}">${l}<i>${n}</i></button>`;
 setHTML('wchips',ch(w.cat==='ALL','All',total.toLocaleString('en-IN'),"wSet('cat','ALL')")+Object.keys(chips).sort((a,b)=>chips[b]-chips[a]).map(c=>ch(w.cat===c,esc(CAT[c]||c),chips[c].toLocaleString('en-IN'),`wSet('cat','${c}')`)).join(''));
 const tr=(d&&d.tiers)||{},TN={P0:'Every minute',P1:'Every 5 min',P2:'Every 15 min',P3:'Hourly'};
 setHTML('wtiles',`<button class="tile ${w.tier===''?'on':''}" onclick="wSet('tier','')"><b>${total.toLocaleString('en-IN')}</b><span>All products</span></button>`+['P0','P1','P2','P3'].map((t,i)=>{const v=tr[t]||{total:0,waiting:0};return `<button class="tile t${i} ${w.tier===t?'on':''}" onclick="wSet('tier','${w.tier===t?'':t}')"><b>${v.total.toLocaleString('en-IN')}</b><span>${t} · ${TN[t]}${v.waiting?' · '+v.waiting+' waiting':''}</span></button>`}).join(''));
 setHTML('wcount',d?(w.tier||w.cat!=='ALL'||w.q?'Filtered: ':'')+d.total.toLocaleString('en-IN')+' shown':'');
 let rows='';
 if(!d||(w.loading&&!d.rows.length)){rows=Array.from({length:8},()=>`<tr><td><div class="row"><div class="sk" style="width:40px;height:40px"></div><div class="sk" style="width:260px"></div></div></td><td><div class="sk" style="width:60px"></div></td><td><div class="sk" style="width:70px"></div></td><td><div class="sk" style="width:60px"></div></td><td><div class="sk" style="width:70px"></div></td><td><div class="sk" style="width:60px"></div></td><td></td></tr>`).join('')}
 else if(!d.rows.length)rows=`<tr><td colspan="10"><div class="empty">No products match. Add an ASIN above, or use Crawl.</div></td></tr>`;
 else rows=d.rows.map(p=>{const hit=p.target&&p.upfront&&p.upfront<=p.target*1.02;
  const sl=w.sel.has(p.asin);
  return `<tr class="${sl?'sel':''}"><td><input type="checkbox" class="cbx" ${sl?'checked':''} onchange="wPick('${p.asin}',this.checked)"></td><td><div class="row">${p.image?`<img class="thumb" loading="lazy" src="${esc(p.image)}">`:'<div class="thumb ph"></div>'}<div style="min-width:0"><a class="clamp" target="_blank" href="${lk(p.asin)}">${esc(p.title||p.asin)}</a><div class="mono xs mut">${p.asin}<span class="cat">${esc(CAT[p.category]||p.category||'unsorted')}</span></div></div></div></td>
  <td><div class="b">${inr(p.price)}</div>${p.mrp?`<s class="xs mut">${inr(p.mrp)}</s>`:''}</td><td>${p.prev?`<div>${inr(p.prev)}</div><div class="xs" style="color:var(--${p.price<p.prev?'ok':'bad'})">${p.price<p.prev?'▼ dropped ':'▲ rose '}${inr(Math.abs(p.price-p.prev))}</div>`:'<span class="mut">—</span>'}</td><td><div class="b" style="color:var(--ok)">${inr(p.upfront)}</div>${p.how?`<div class="xs mut" style="max-width:190px">${esc(p.how)}</div>`:''}</td><td>${inr(p.lowest)}</td>
  <td><input class="field" type="number" style="width:105px;padding:5px 8px;${hit?'border-color:var(--ok)':''}" value="${p.target||''}" placeholder="none" onchange="setT('${p.asin}',this.value)"></td>
  <td><select class="field tsel t${(p.prio||'P1').slice(1)}" onchange="setP('${p.asin}',this.value);this.className='field tsel t'+this.value.slice(1)">${['P0','P1','P2','P3'].map(x=>`<option value="${x}" ${p.prio===x?'selected':''}>${x}${p.prio===x&&!p.prio_set?' · auto':''}</option>`).join('')}</select></td>
  <td>${p.in_stock?'<span class="tag ok">In stock</span>':(p.checked?'<span class="tag bad">Out of stock</span>':'<span class="tag">Pending</span>')}${p.nocost?`<div class="xs mut" style="margin-top:4px">No Cost EMI ${esc(p.nocost)}</div>`:''}</td>
  <td style="white-space:nowrap"><button class="btn sm ic" title="Price history" onclick="hist('${p.asin}')">${ic('chart')}</button> <button class="btn sm ic" title="Check now" onclick="chk('${p.asin}')">${ic('refresh')}</button> <button class="btn sm ic bad" title="Remove" onclick="delP('${p.asin}')">${ic('trash')}</button></td></tr>`}).join('');
 setHTML('wbody',rows);wBulkUI();
 const tot=d?d.total:0,pages=Math.max(1,Math.ceil(tot/PS));
 setHTML('wpg',`<span>${tot.toLocaleString('en-IN')} products · page ${w.page} of ${pages}${w.loading?' · loading…':''}</span><div class="row"><button class="btn sm" ${w.page<=1?'disabled':''} onclick="S.w.page--;loadWatch()">‹ Prev</button><button class="btn sm" ${w.page>=pages?'disabled':''} onclick="S.w.page++;loadWatch()">Next ›</button></div>`)}
async function junk(){const cat=S.w.cat||'ALL';const r=await (await fetch('/api/junk?cat='+encodeURIComponent(cat))).json();
 if(!r.n){toast('No junk found'+(cat==='ALL'?'':' in this category'));return}
 if(!confirm('Remove '+r.n+' crawler-added items that look like accessories / spares / wrong items'+(cat==='ALL'?'':' from '+(CAT[cat]||cat))+'?\n\nExamples:\n'+r.sample.map(x=>'• '+x.title).join('\n')+'\n\nProducts you added yourself are never touched.'))return;
 const d=await post('/api/junk_remove',{cat});toast(d.ok?d.n+' removed':'Failed',!d.ok);loadWatch()}
function fpSpec(){return{keep:$('fKeep').value,drop:$('fDrop').value,min:$('fMin').value?Number($('fMin').value):0,max:$('fMax').value?Number($('fMax').value):0}}
async function fpOpen(){const c=S.w.cat;if(c==='ALL'){toast('Click a category chip first (for example Mobiles), then Filter',1);return}
 $('wfilter').classList.remove('hide');$('fpTitle').textContent='Filter: '+(CAT[c]||c);$('fPrev').innerHTML='';$('fMsg').textContent='';
 try{const r=await (await fetch('/api/cat_filter?cat='+encodeURIComponent(c))).json();$('fKeep').value=r.keep||'';$('fDrop').value=r.drop||'';$('fMin').value=r.min||'';$('fMax').value=r.max||'';$('fClr').style.display=(r.keep||r.drop||r.min||r.max)?'':'none';if(r.keep||r.drop||r.min||r.max)$('fMsg').innerHTML='<span style="color:var(--ok)">A saved rule is active for new crawls</span>'}catch(e){}}
async function fpPreview(){const r=await post('/api/cat_filter_preview',{cat:S.w.cat,spec:fpSpec(),mine:$('fMine').checked});
 if(!r.ok){toast(r.error||'Failed',1);return}
 $('fPrev').innerHTML=r.n?`<b style="color:var(--bad)">${r.n}</b> of ${r.of} products would be removed. Examples:<div class="mut" style="margin-top:4px">${r.sample.map(x=>'• '+esc(x.title)+(x.price?' — '+inr(x.price):'')).join('<br>')}</div>`:'<span style="color:var(--ok)">Nothing would be removed.</span>'}
async function fpApply(){const sp=fpSpec();if(!(sp.keep||sp.drop||sp.min||sp.max)){toast('Write at least one rule',1);return}
 const pv=await post('/api/cat_filter_preview',{cat:S.w.cat,spec:sp,mine:$('fMine').checked});if(!pv.ok){toast(pv.error||'Failed',1);return}
 if(!confirm('Remove '+pv.n+' of '+pv.of+' '+(CAT[S.w.cat]||S.w.cat)+' products that fail this filter?\n\nThis also deletes their price history.'+($('fMine').checked?'\nIncludes products you added yourself.':'')))return;
 const r=await post('/api/cat_filter_apply',{cat:S.w.cat,...sp,mine:$('fMine').checked,save:$('fSave').checked});
 if(r.ok){toast(r.n+' removed');$('fPrev').innerHTML='';S.w.sel.clear();loadWatch();fpOpen()}else toast(r.error||'Failed',1)}
async function fpClear(){await post('/api/cat_filter_clear',{cat:S.w.cat});toast('Saved rule cleared');fpOpen()}
function wPick(a,on){const s=S.w.sel;on?s.add(a):s.delete(a);renderWatch()}
function wAll(on){const s=S.w.sel;((S.w.data||{}).rows||[]).forEach(p=>on?s.add(p.asin):s.delete(p.asin));renderWatch()}
function wBulkUI(){const n=S.w.sel.size,b=$('wbulk');if(!b)return;b.className='bulk'+(n?'':' hide');
 const rows=((S.w.data||{}).rows||[]);const all=$('wall');if(all){all.checked=n>0&&rows.length>0&&rows.every(p=>S.w.sel.has(p.asin))}
 if(!n){b.innerHTML='';return}
 if(b.contains(document.activeElement)&&document.activeElement.tagName==='INPUT'){$('wbn').textContent=n+' selected';return}
 b.innerHTML=`<b id="wbn">${n} selected</b><span class="sm mut">Move to</span>`+['P0','P1','P2','P3'].map((t,i)=>`<button class="btn sm" style="border-color:var(--${['bad','warn','blue','mut'][i]})" onclick="wBulk('priority','${t}')">${t}</button>`).join('')+`<button class="btn sm" onclick="wBulk('priority','')">Auto</button><span class="sm mut" style="margin-left:6px">Target ₹</span><input id="wbt" class="field" type="number" style="width:100px;padding:5px 8px" placeholder="price"><button class="btn sm" onclick="wBulk('target',$('wbt').value)">Set</button><span class="grow"></span><button class="btn sm" onclick="wBulk('check')">Re-check now</button><button class="btn sm bad" onclick="if(confirm('Remove '+S.w.sel.size+' products and their price history?'))wBulk('remove')">Remove</button><button class="btn sm" onclick="S.w.sel.clear();renderWatch()">Clear</button>`}
async function wBulk(action,value){const asins=[...S.w.sel];if(!asins.length)return;const r=await post('/api/bulk',{asins,action,value});if(r.ok){toast(({priority:'Moved '+r.n+' to '+(value||'Auto'),target:'Target set on '+r.n,check:r.n+' queued for re-check',remove:r.n+' removed'})[action]);if(action!=='priority'&&action!=='target'||false){}S.w.sel.clear();loadWatch()}else toast(r.error||'Failed',1)}
function crawlUI(){const dsc=(S.health&&S.health.discover)||{};const r=!!dsc.running;
 if($('crawlGo')){$('crawlGo').disabled=r;$('crawlAll').disabled=r;$('crawlStop').classList.toggle('hide',!r);const e=$('crawlStatus');if(e){const t=(dsc.last||'')+(dsc.new_total?' · '+dsc.new_total+' new this session':'');if(e.textContent!==t)e.textContent=t;e.style.color=r?'var(--warn)':'var(--ok)'}}}
async function addP(){const v=$('newAsin').value,t=$('newTgt').value;if(!v.trim())return;const r=await post('/api/products',{items:v,target:t?Number(t):null,priority:$('newPrio').value||null});$('addMsg').textContent='added '+r.added;$('newAsin').value='';loadWatch()}
async function setP(a,v){await post('/api/priority',{asin:a,priority:v});toast('Priority '+v+' saved')}
async function setT(a,v){await post('/api/target',{asin:a,target:v?Number(v):0});toast('Target saved')}
async function delP(a){if(confirm('Remove '+a+'?')){await post('/api/products',{asin:a},'DELETE');loadWatch();toast('Removed')}}
async function chk(a){await post('/api/check',{asin:a});toast('Will be re-checked in the next pass');setTimeout(()=>{if(S.tab==='watch')loadWatch()},4000)}
async function disc(c){c=(c||'').trim();if(!c){toast('Type a category or a word first',1);return}await post('/api/discover',{category:c});toast('Crawl requested');setTimeout(loadHealth,700)}
async function hist(a){const h=await (await fetch('/api/history?asin='+a)).json(),pr=h.map(x=>x.price).filter(Boolean);let svg='<p class="mut sm">Not enough history yet.</p>';
 if(pr.length>1){const mn=Math.min(...pr),mx=Math.max(...pr),W=700,H=150,pts=pr.map((v,i)=>[i/(pr.length-1)*W,H-(mx===mn?H/2:(v-mn)/(mx-mn)*(H-24))-12]);
  svg=`<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:170px;stroke-width:2"><polyline fill="none" stroke="var(--acc)" points="${pts.map(p=>p.join(',')).join(' ')}"/></svg><div class="row sb sm mut"><span>Low ${inr(mn)}</span><span>High ${inr(mx)}</span><span>Latest ${inr(pr[pr.length-1])}</span></div>`}
 $('modal').innerHTML=`<div class="modal" onclick="if(event.target===this)closeModal()"><div class="card pad"><div class="row sb" style="margin-bottom:10px"><h2 style="margin:0">Price history <span class="mono xs mut">${a}</span></h2><button class="btn sm ic" onclick="closeModal()">${ic('x')}</button></div>${svg}</div></div>`}
function closeModal(){$('modal').innerHTML=''}
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeModal()});
/* ---------- categories: optimistic toggles (one click = instant change, saved in the background) ---------- */
function loadCats(){fetch('/api/categories').then(r=>r.json()).then(c=>{S.cats=c;c.forEach(x=>CAT[x.key]=x.name);if(S.tab==='cats')renderCats();if(S.tab==='deals')renderDeals();if(S.tab==='watch')renderWatch();stats();chrome()})}
function renderCats(){const L=S.cats;if(!L){$('v-cats').innerHTML='<div class="card pad"><div class="sk" style="width:40%"></div></div>';return}
 const groups=[...new Set(L.map(c=>c.group))];
 const row=c=>`<tr data-k="${c.key}"><td><div class="b">${esc(c.name)}</div><div class="mono xs mut">${c.key}${c.prompts?' · '+c.prompts+' search prompts':''}</div></td><td class="mono mut">${c.count}</td>
 <td><button class="sw ${c.track?'on':''}" data-k="${c.key}" data-f="track" aria-label="Track ${esc(c.name)}"></button></td><td><button class="sw ${c.alerts?'on':''}" data-k="${c.key}" data-f="alerts" aria-label="Alerts ${esc(c.name)}"></button></td>
 <td><input class="field" type="password" autocomplete="new-password" style="width:200px;padding:6px 9px" data-k="${c.key}" data-f="bot_token" placeholder="${c.has_token?'•••• '+c.token_tail+' (saved)':(c.env_token?'from .env':'default bot')}"></td>
 <td><input class="field" style="width:150px;padding:6px 9px" data-k="${c.key}" data-f="chat_id" value="${esc(c.chat_id||'')}" placeholder="${c.env_chat?'from .env':'default chat'}"></td>
 <td><button class="btn sm" data-test="${c.key}">Test</button></td></tr>`;
 $('v-cats').innerHTML=`<div class="card"><div class="pad bar" style="margin:0"><div class="grow"><h2>Per-category control</h2><div class="sm mut">Track = keep checking prices · Alerts = send to Telegram · Bot token + chat ID give a category its own bot/chat (blank = default). Saved tokens are never shown again; type a new one to replace it, a single space to clear.</div></div>
  <div class="row wrap"><button class="btn sm" data-all='{"track":true}'>Track all on</button><button class="btn sm" data-all='{"track":false}'>Track all off</button><button class="btn sm" data-all='{"alerts":true}'>Alerts all on</button><button class="btn sm" data-all='{"alerts":false}'>Alerts all off</button></div></div>
  <div class="tw"><table><thead><tr><th>Category</th><th>Products</th><th>Track</th><th>Alerts</th><th>Telegram bot token</th><th>Chat ID</th><th></th></tr></thead><tbody>${groups.map(g=>`<tr class="grp"><td colspan="7">${esc(g)}</td></tr>`+L.filter(c=>c.group===g).map(row).join('')).join('')}</tbody></table></div></div>`}
$('v-cats').addEventListener('click',async e=>{
 const sw=e.target.closest('.sw');if(sw){const c=S.cats.find(x=>x.key===sw.dataset.k),f=sw.dataset.f;c[f]=!c[f];sw.classList.toggle('on',c[f]);   /* instant */
  try{await post('/api/category',{category:c.key,[f]:c[f]});toast((f==='track'?'Tracking ':'Alerts ')+(c[f]?'on':'off')+' · '+c.name)}catch(x){c[f]=!c[f];sw.classList.toggle('on',c[f]);toast('Could not save',1)}return}
 const all=e.target.closest('[data-all]');if(all){const b=JSON.parse(all.dataset.all);S.cats.forEach(c=>Object.assign(c,b));renderCats();await post('/api/category_all',b);toast('Saved for all categories');return}
 const t=e.target.closest('[data-test]');if(t){t.disabled=true;const r=await post('/api/category_test',{category:t.dataset.test});t.disabled=false;toast(r.ok?'Test message sent — check Telegram':'Not sent: '+r.error,!r.ok)}});
$('v-cats').addEventListener('change',async e=>{const i=e.target.closest('input[data-f]');if(!i)return;const c=S.cats.find(x=>x.key===i.dataset.k),f=i.dataset.f;
 await post('/api/category',{category:c.key,[f]:i.value});if(f==='bot_token'){c.has_token=!!i.value.trim();c.token_tail=i.value.trim().slice(-4);i.value='';i.placeholder=c.has_token?'•••• '+c.token_tail+' (saved)':'default bot'}else c.chat_id=i.value.trim();toast('Saved · '+c.name)});
/* ---------- health ---------- */
function renderHealth(){const m=(S.health||{}).m||{},c=(S.health||{}).cfg||{},H=S.health||{},rs=H.reasons||{},ep=H.by_ep||{};
 const row=(a,b)=>`<div><span class="mut">${a}</span><span class="b">${b}</span></div>`;
 setHTML('v-health',`<div class="g2"><div class="card pad"><h2>Engine</h2><div class="kvl">${row('Status',H.paused?'Paused':'Live')}${row('Uptime',Math.round((m.uptime||0)/60)+' min')}${row('Product checks',m.checks||0)}${row('Success rate',(m.success||0)+'%')}${row('Blocked responses',m.blocked||0)}${row('Errors',m.errors||0)}${row('Avg latency',(m.latency||0)+' ms')}${row('Alerts sent',m.deals||0)}</div></div>
 <div class="card pad"><h2>Settings (.env)</h2><div class="kvl">${row('Concurrency',c.concurrency)}${row('Pass sleep',c.pass_sleep+' s')}${row('Check every (P0 / P1 / P2 / P3)',c.prio)}${row('EMI / offers refresh',c.emi_interval+' min')}${row('Telegram',c.telegram?'configured':'not configured')}${row('Proxy',c.proxy?'yes':'no')}${row('Per-IP sessions',c.sessions||'off')}${row('Crawling','manual only')}${row('Target-only mode',c.target_only?'on':'off')}</div></div>
 <div class="card pad" style="grid-column:1/-1"><h2>Why Amazon refuses requests</h2><div class="kvl">${row('Request rate (last 5 min)',(H.rate5m||0)+' req/s · '+(H.refused5m||0)+' refused · cap now '+(H.cap||0)+'/s')}${Object.keys(ep).map(k=>row(esc(k),ep[k].ok+' ok / '+ep[k].blocked+' refused')).join('')}${Object.keys(rs).length?Object.entries(rs).sort((a,b)=>b[1]-a[1]).map(([k,v])=>row(esc(k),v)).join(''):'<div class="mut sm">No refusals recorded.</div>'}</div></div></div>`)}
/* ---------- data loading: poll only small things; never rebuild what the user is touching ---------- */
async function loadHealth(){try{S.health=await (await fetch('/api/health')).json();S.tag=S.health.tag||''}catch(e){}chrome();stats();crawlUI();if(S.tab==='health')renderHealth()}
async function loadDeals(){try{const d=await (await fetch('/api/deals')).json();
 if(S.seen.size){const fresh=d.filter(x=>!S.seen.has(x.id));if(fresh.length){if(S.sound)chime();if(typeof Notification!=='undefined'&&Notification.permission==='granted'){const t=fresh[0];new Notification(t.title.slice(0,60),{body:inr(t.final)+' • '+t.reason})}}}
 d.forEach(x=>S.seen.add(x.id));S.deals=d;if(S.tab==='deals')renderDeals();chrome()}catch(e){}}
async function refreshAll(){$('rf').classList.add('spin');await Promise.all([loadHealth(),loadDeals()]);if(S.tab==='watch')loadWatch();if(S.tab==='cats')loadCats();$('rf').classList.remove('spin')}
chrome();stats();loadHealth();loadDeals();loadCats();setTab('deals');
setInterval(()=>{if(!document.hidden){loadHealth();loadDeals();if(S.tab==='api')loadApi();if(S.tab==='ctl')loadCtl()}},6000);
setInterval(()=>{if(!document.hidden&&S.tab==='watch'&&!document.activeElement.matches('input'))loadWatch()},30000);
</script></body></html>
'''


class QuietServer(ThreadingHTTPServer):
    """Dashboard server that ignores browsers closing a tab/refreshing mid-response (WinError 10053 / broken pipe)."""
    daemon_threads = True

    def handle_error(self, request, client_address):  # noqa: ANN001
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError, OSError)):
            return
        super().handle_error(request, client_address)


_SKIP_AUDIT = {"/api/proxy_check", "/api/category_test", "/api/cat_filter_preview", "/api/admin_bot_test"}


def audit_text(path: str, d: Dict[str, Any]) -> Optional[tuple]:
    """(action, detail) for the admin activity log. Only safe fields are ever written: no tokens, passwords or proxy credentials."""
    g = lambda k: str(d.get(k, ""))[:120]  # noqa: E731
    on = lambda k: "on" if d.get(k) in (True, "on", 1, "1", "true") else "off"  # noqa: E731
    m = {
        "/api/proxy": ("Proxy switch", lambda: "proxy " + on("on")),
        "/api/proxy_url": ("Proxy address changed", lambda: "new address saved (host only is shown in the dashboard)"),
        "/api/tag": ("Affiliate tag", lambda: "tag set to " + g("tag")),
        "/api/hybrid": ("API mode", lambda: "hybrid " + on("on")),
        "/api/offers": ("Offer check", lambda: "offer check " + on("on")),
        "/api/creators_probe": ("API limit measured", lambda: "account " + g("n")),
        "/api/creators_account": ("API account saved", lambda: "account " + g("n") + " tag " + g("tag")),
        "/api/creators_pause": ("API account pause/resume", lambda: "account " + g("n") + (" paused" if d.get("paused") else " resumed")),
        "/api/creators_limits": ("API limits saved", lambda: "limits updated"),
        "/api/priority_rules": ("Priority rules saved", lambda: "rules updated"),
        "/api/force_recheck": ("Forced recheck", lambda: "queued for a full recheck"),
        "/api/bulk": ("Bulk action", lambda: f"{g('action')} {g('value')} on {len(d.get('asins') or [])} products"),
        "/api/admin_bot": ("Admin bot settings", lambda: "token/id/interval saved"),
        "/api/products": ("Products added", lambda: g("items")[:80] + (f" -> {g('priority')}" if d.get("priority") else "")),
        "/api/priority": ("Priority set", lambda: f"{g('asin')} -> {g('priority')}"),
        "/api/target": ("Target set", lambda: f"{g('asin')} -> {g('target')}"),
        "/api/category": ("Category settings", lambda: f"{g('category')} track={d.get('track')} alerts={d.get('alerts')}"),
        "/api/category_all": ("Category settings (all)", lambda: "changed for all categories"),
        "/api/check": ("Check now", lambda: g("asin")),
        "/api/pause": ("Scheduler paused", lambda: ""), "/api/resume": ("Scheduler resumed", lambda: ""),
        "/api/discover": ("Crawl started", lambda: g("category")), "/api/discover_stop": ("Crawl stopped", lambda: ""),
        "/api/junk_remove": ("Clean junk", lambda: g("cat")),
        "/api/cat_filter_apply": ("Manual filter applied", lambda: f"{g('cat')}: removed what fails keep='{g('keep')}' drop='{g('drop')}' min={g('min')} max={g('max')}"),
        "/api/cat_filter_clear": ("Manual filter cleared", lambda: g("cat")),
    }
    if path in m and path not in _SKIP_AUDIT:
        return m[path][0], m[path][1]()
    return None


def make_handler(store: Store):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # silence
            pass

        def _json(self, obj: Any, code: int = 200) -> None:
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self) -> Dict[str, Any]:
            n = int(self.headers.get("Content-Length") or 0)
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except Exception:  # noqa: BLE001
                return {}

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/api/logs":
                from urllib.parse import parse_qs
                from common import log_tail as _tail
                q = parse_qs(self.path.partition("?")[2])
                return self._json(_tail(int((q.get("after") or ["0"])[0] or 0), max(1, min(1500, int((q.get("n") or ["300"])[0] or 300)))))
            if path == "/api/audit":
                from urllib.parse import parse_qs
                q = parse_qs(self.path.partition("?")[2])
                return self._json({"rows": store.audit_list(int((q.get("n") or ["200"])[0] or 200), (q.get("q") or [""])[0].strip())})
            if path == "/api/cat_filter":
                from urllib.parse import parse_qs
                from tracker import CAT_FILTERS as _CF
                return self._json(_CF.get((parse_qs(self.path.partition("?")[2]).get("cat") or [""])[0]) or {})
            if path == "/api/junk":
                from urllib.parse import parse_qs
                cat = (parse_qs(self.path.partition("?")[2]).get("cat", ["ALL"])[0] or "ALL")
                rows = store.junk_rows(cat)
                return self._json({"n": len(rows), "sample": [{"asin": r["asin"], "title": (r["title"] or "")[:90], "price": r["p"]} for r in rows[:6]]})
            if path == "/api/products":
                from urllib.parse import parse_qs
                qs = parse_qs(self.path.partition("?")[2])
                g = lambda k, d="": (qs.get(k) or [d])[0]  # noqa: E731
                size = max(1, min(200, int(g("size", "50") or 50)))
                tier = g("tier").upper()
                page = max(1, int(g("page", "1") or 1))
                total, found = store.list_page(g("cat", "ALL"), g("q").strip(), size, (page - 1) * size, tier)
                rows = []
                for r in found:
                    emi = json.loads(r["emi"] or "[]")
                    nc = max((p["tenure"] for b in emi for p in b["nocost"]), default=0)
                    price = r["price"] or r["list_price"]
                    best = best_upfront(r["price"], json.loads(r["cards"] or "{}"), emi) if r["price"] else {"amount": price, "how": ""}
                    rows.append({"asin": r["asin"], "title": r["title"], "category": r["category"], "image": r["image"], "price": price,
                                 "mrp": r["mrp"] or r["list_mrp"], "lowest": r["lowest"], "target": r["target_price"],
                                 "upfront": best["amount"], "how": best.get("how", ""), "in_stock": bool(r["in_stock"]),
                                 "prev": r["prev_price"], "link": _T.link_for(r["asin"]),
                                 "prio": eff_priority(r), "prio_set": bool(r["priority"]), "checked": r["last_checked"], "nocost": f"up to {nc} months" if nc else ""})
                return self._json({"total": total, "rows": rows, "cats": store.cat_counts(), "tiers": store.prio_summary()})
            if path == "/api/categories":
                counts = store.cat_counts()
                out = []
                for c in list(CAT_DEFS) + ["other"]:
                    st = store.cat_get(c)
                    K = c.upper()
                    d = CAT_DEFS.get(c)
                    out.append({"key": c, "name": d["name"] if d else "Other / unsorted", "group": d["group"] if d else "Others",
                                "prompts": len(d["prompts"]) if d else 0, "count": counts.get(c, 0), "track": st["track"], "alerts": st["alerts"],
                                "chat_id": st["chat_id"], "env_chat": bool(env(f"TELEGRAM_CHAT_ID_{K}")),
                                "has_token": bool(st["bot_token"]), "token_tail": st["bot_token"][-4:] if st["bot_token"] else "",
                                "env_token": bool(env(f"TELEGRAM_BOT_TOKEN_{K}"))})
                return self._json(out)
            if path == "/api/deals":
                return self._json([{k: r[k] for k in r.keys()} for r in store.recent_alerts(60)])
            if path == "/api/history":
                from urllib.parse import parse_qs
                asin = (parse_qs(self.path.partition("?")[2]).get("asin") or [""])[0]
                return self._json([{"at": r["at"], "price": r["price"], "in_stock": r["in_stock"]} for r in store.price_history(asin)])
            if path == "/api/health":
                by = store.cat_counts()
                up = max(1.0, time.time() - STATE["started"])
                n = max(1, STATE["checks"])
                recent = [x for x in STATE["recent"] if x[0] >= time.time() - 300]
                return self._json({"paused": STATE["paused"], "tag": _T.AFFILIATE_TAG or "", "by_cat": by, "reasons": STATE["reasons"], "by_ep": STATE["by_ep"],
                                   "rate5m": round(len(recent) / 300, 2), "cap": STATE.get("rps", MAX_RPS), "refused5m": sum(x[1] for x in recent), "discover": STATE["discover"],
                                   "m": {"products": sum(by.values()), "deals": store.alert_count(), "checks": STATE["checks"], "rps": round(STATE["checks"] / up, 2),
                                         "latency": int(STATE["lat_ms"] / n), "uptime": int(up), "blocked": STATE["blocked"], "errors": STATE["errors"],
                                         "success": round(STATE["ok"] / n * 100, 1) if STATE["checks"] else 100},
                                   "cfg": {"concurrency": CONCURRENCY, "pass_sleep": int(PASS_SLEEP), "prio": " / ".join(f"{PRIO_SECONDS[p] / 60:g}m" for p in ("P0", "P1", "P2", "P3")), "emi_interval": int(EMI_INTERVAL / 60),
                                           "telegram": bool(BOT_TOKEN and CHAT_ID), "proxy": bool(_T.PROXY or (_T.ENGINE and _T.ENGINE.pool)), "discover": False, "cats": "",
                                           "target_only": TARGET_ONLY,
                                           "sessions": ((lambda pl: f"{sum(1 for e in pl.entries if e.sess_ok)} of {len(pl.entries)} IPs hold a session" + (" (strict: every request carries one)" if SESSION_STRICT else ""))(STATE["pool"]) if SESSION_MODE and STATE.get("pool") else "off")}})
            if path == "/api/report":
                return self._json(_T.report_data(store))
            if path == "/api/admin_bot":
                tok = env("ADMIN_BOT_TOKEN")
                return self._json({"has_token": bool(tok), "token_tail": tok[-4:] if tok else "", "chat_ids": env("ADMIN_CHAT_ID"),
                                   "every": int(env_f("REPORT_EVERY_MINUTES", 60)), "service": env("SERVICE_NAME", "amzn-drop")})
            if path == "/api/priority_rules":
                text = store.kv_get("prio_rules") or _T.DEFAULT_RULES
                rules, errors = _T.parse_rules(text)
                titles = [r["title"] for r in store.all() if r["title"]]
                taken: set = set()
                out = []
                for tier, rx, pat in rules:          # same "first matching line wins" as the engine
                    hit = [t for t in titles if t not in taken and rx.search(t)]
                    taken.update(hit)
                    out.append({"tier": tier, "pattern": pat, "count": len(hit), "sample": hit[0][:90] if hit else ""})
                ps = store.prio_summary()
                need = sum(ps[k]["total"] * 86400 / max(30.0, _T.PRIO_SECONDS[k]) / 10 for k in ps)      # API calls a day if every product is checked on its interval
                n_acc = (len(_T.ENGINE.creators.accounts) if _T.ENGINE and _T.ENGINE.creators else 0) or 1
                budget = {"need": int(need), "have": int(n_acc * float(_T.env("CREATORS_DAILY_CAP", "8640")) * 0.95), "accounts": n_acc}
                return self._json({"budget": budget, "text": text, "default": _T.DEFAULT_RULES, "errors": errors, "rules": out, "tiers": store.prio_summary(),
                                   "every": {k: v for k, v in _T.PRIO_SECONDS.items()}, "force_at": _T.FORCE_RECHECK_AT,
                                   "force_tiers": list(_T.FORCE_TIERS), "force_label": "every" if "ALL" in _T.FORCE_TIERS else " + ".join(_T.FORCE_TIERS), "force_last": store.kv_get("force_last") or ""})
            if path == "/api/control":
                eng = _T.ENGINE
                return self._json({"proxy": eng.proxy_info() if eng else {}, "proxy_check": STATE.get("proxy_check"),
                                   "tag": _T.AFFILIATE_TAG or "", "sample": _T.link_for("B0XXXXXXXX".replace("XXXXXXXX", "ASIN123"))})
            if path == "/api/creators":
                return self._json(_T.ENGINE.creators_info() if _T.ENGINE else {"hybrid": False, "accounts": [], "probes": [], "counters": {}, "rate60": 0})
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            d = self._body()
            try:
                a = audit_text(self.path, d)
                if a and self.headers.get("X-Radar") == "1":       # refused requests are not 'done things'
                    store.audit(a[0], a[1], "dashboard")
            except Exception:  # noqa: BLE001
                pass
            if self.path == "/api/cat_filter_preview":
                cat, spec = str(d.get("cat", "")), d.get("spec") or {}
                if cat not in CAT_DEFS and cat != "other":
                    return self._json({"ok": False, "error": "pick a category first"})
                rows = store.filter_rows(cat, spec, bool(d.get("mine")))
                with store.lock:
                    tot = store.db.execute("SELECT COUNT(*) FROM products WHERE category=?", (cat,)).fetchone()[0]
                return self._json({"ok": True, "n": len(rows), "of": tot, "sample": [{"asin": r["asin"], "title": (r["title"] or "")[:90], "price": r["p"]} for r in rows[:8]]})
            if self.path == "/api/cat_filter_apply":
                if self.headers.get("X-Radar") != "1":
                    return self._json({"error": "forbidden"}, 403)
                cat = str(d.get("cat", ""))
                spec = {k: d.get(k) for k in ("keep", "drop", "min", "max")}
                if cat not in CAT_DEFS and cat != "other":
                    return self._json({"ok": False, "error": "pick a category first"})
                if not any(spec.values()):
                    return self._json({"ok": False, "error": "write at least one rule"})
                rows = store.filter_rows(cat, spec, bool(d.get("mine")))
                n = store.bulk([r["asin"] for r in rows], "remove")
                if d.get("save", True):
                    store.filter_set(cat, spec)
                store.audit("Manual filter result", f"{cat}: {n} products removed" + (", rule saved for future crawls" if d.get("save", True) else ""), "dashboard")
                return self._json({"ok": True, "n": n})
            if self.path == "/api/cat_filter_clear":
                if self.headers.get("X-Radar") != "1":
                    return self._json({"error": "forbidden"}, 403)
                store.filter_set(str(d.get("cat", "")), None)
                return self._json({"ok": True})
            if self.path == "/api/bulk":
                if self.headers.get("X-Radar") != "1":
                    return self._json({"error": "forbidden"}, 403)
                try:
                    return self._json({"ok": True, "n": store.bulk(list(d.get("asins") or []), str(d.get("action", "")), d.get("value"))})
                except (ValueError, TypeError) as e:
                    return self._json({"ok": False, "error": str(e)})
            if self.path in ("/api/admin_bot", "/api/admin_bot_test"):
                if self.headers.get("X-Radar") != "1":
                    return self._json({"error": "forbidden"}, 403)
                if self.path == "/api/admin_bot":
                    tok, ids, every = str(d.get("token", "")).strip(), str(d.get("chat_ids", "")).strip(), d.get("every")
                    if tok and not re.fullmatch(r"\d{5,}:[A-Za-z0-9_-]{20,}", tok):
                        return self._json({"ok": False, "error": "the bot token looks like 123456789:AAH... (from @BotFather)"})
                    if ids and not re.fullmatch(r"-?\d+(\s*,\s*-?\d+)*", ids):
                        return self._json({"ok": False, "error": "admin id is a number (or several, separated by commas)"})
                    if tok:
                        env_set("ADMIN_BOT_TOKEN", tok)
                    env_set("ADMIN_CHAT_ID", ids.replace(" ", ""))
                    if every not in (None, ""):
                        env_set("REPORT_EVERY_MINUTES", str(max(0, min(1440, int(every)))))
                    return self._json({"ok": True})
                tok, ids = env("ADMIN_BOT_TOKEN"), env("ADMIN_CHAT_ID").split(",")[0].strip()
                if not (tok and ids):
                    return self._json({"ok": False, "error": "save the bot token and admin id first"})
                try:
                    r = httpx.post(f"https://api.telegram.org/bot{tok}/sendMessage", timeout=15, json={"chat_id": ids, "text": "\u2705 Amazon Radar admin bot is connected. Send /start to the bot for the menu."})
                    return self._json({"ok": r.status_code == 200, "error": "" if r.status_code == 200 else f"Telegram says: {r.json().get('description', r.status_code)}"})
                except Exception as e:  # noqa: BLE001
                    return self._json({"ok": False, "error": type(e).__name__})
            if self.path in ("/api/priority_rules", "/api/force_recheck"):
                if self.headers.get("X-Radar") != "1":
                    return self._json({"error": "forbidden"}, 403)
                if self.path == "/api/force_recheck":
                    return self._json({"ok": True, "n": store.force_recheck(_T.FORCE_TIERS)})
                text = str(d.get("text", ""))[:20000]
                store.kv_set("prio_rules", text)
                return self._json({"ok": True, "errors": _T.set_rules(text)})
            if self.path in ("/api/proxy", "/api/proxy_check", "/api/tag", "/api/hybrid", "/api/creators_probe", "/api/creators_account", "/api/offers", "/api/creators_pause", "/api/creators_limits", "/api/proxy_url"):
                if self.headers.get("X-Radar") != "1":      # a plain cross-site form cannot set this header
                    return self._json({"error": "forbidden"}, 403)
                eng = _T.ENGINE
                if eng is None or getattr(eng, "loop", None) is None:
                    return self._json({"error": "engine is still starting, try again in a few seconds"}, 503)

                def call(coro, t=90):
                    return asyncio.run_coroutine_threadsafe(coro, eng.loop).result(timeout=t)
                try:
                    if self.path == "/api/proxy":
                        if not eng.proxy_info()["configured"]:
                            return self._json({"error": "no proxy configured (PROXY_URL or proxies.txt)"})
                        return self._json(call(eng.set_proxy(bool(d.get("on"))), 20))
                    if self.path == "/api/proxy_url":
                        return self._json(call(eng.set_proxy_url(str(d.get("url", ""))), 20))
                    if self.path == "/api/proxy_check":
                        return self._json(call(eng.proxy_check(int(d.get("n") or 6)), 120))
                    if self.path == "/api/tag":
                        return self._json({"ok": True, "tag": _T.set_tag(str(d.get("tag", "")).strip())})
                    if self.path == "/api/creators_account":
                        return self._json(eng.creators_account_set(int(d.get("n") or 0), str(d.get("id", "")), str(d.get("secret", "")),
                                                                   str(d.get("tag", "")), str(d.get("version", ""))))
                    if self.path == "/api/creators_pause":
                        return self._json(eng.creators_pause(int(d.get("n") or 0), bool(d.get("paused"))))
                    if self.path == "/api/creators_limits":
                        return self._json(eng.creators_limits(float(d.get("daily") or 0), float(d.get("gap") or 0)))
                    if self.path == "/api/offers":
                        return self._json({"ok": True, "on": eng.offers_set(bool(d.get("on")))})
                    if self.path == "/api/hybrid":
                        return self._json({"ok": True, "on": eng.hybrid_set(bool(d.get("on")))})
                    return self._json(call(eng.api_probe(int(d.get("account") or 1)), 120))
                except ValueError as e:
                    return self._json({"ok": False, "error": str(e)})
                except Exception as e:  # noqa: BLE001
                    return self._json({"error": f"{type(e).__name__}: {_redact(str(e))[:200]}"})
            if self.path == "/api/products":
                asins = extract_asins(str(d.get("items", "")))
                n = sum(store.add(a, d.get("target"), d.get("priority")) for a in asins)
                return self._json({"added": n, "asins": asins})
            if self.path == "/api/priority":
                store.set_priority(str(d.get("asin", "")).upper(), d.get("priority"))
                return self._json({"ok": True})
            if self.path == "/api/target":
                store.set_target(str(d.get("asin", "")), d.get("target"))
                return self._json({"ok": True})
            if self.path == "/api/category":
                c = str(d.get("category", ""))
                if c in CAT_DEFS or c == "other":
                    store.cat_set(c, track=d.get("track"), alerts=d.get("alerts"), chat_id=d.get("chat_id"), bot_token=d.get("bot_token"))
                return self._json({"ok": True})
            if self.path == "/api/category_test":
                c = str(d.get("category", ""))
                token, chat, why = tg_route(store, c)
                if not (token and chat):
                    return self._json({"ok": False, "error": why})
                name = CAT_DEFS[c]["name"] if c in CAT_DEFS else c
                try:
                    r = httpx.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=15,
                                   json={"chat_id": chat, "text": f"\u2705 Test: {name} alerts will arrive here. {HANDLE}"})
                    return self._json({"ok": r.status_code == 200, "error": "" if r.status_code == 200 else f"Telegram says: {r.json().get('description', r.status_code)}"})
                except Exception as e:  # noqa: BLE001
                    return self._json({"ok": False, "error": type(e).__name__})
            if self.path == "/api/category_all":
                for c in list(CAT_DEFS) + ["other"]:
                    store.cat_set(c, track=d.get("track"), alerts=d.get("alerts"))
                return self._json({"ok": True})
            if self.path == "/api/check":
                store.update(str(d.get("asin", "")).upper(), next_check=0, last_checked=0)
                return self._json({"ok": True})
            if self.path in ("/api/pause", "/api/resume"):
                STATE["paused"] = self.path.endswith("pause")
                return self._json({"paused": STATE["paused"]})
            if self.path == "/api/discover":
                text = str(d.get("category", "")).strip()
                if text and not STATE["discover"]["running"]:
                    STATE["discover_now"] = text.lower() if (text.lower() == "all" or text.lower() in CAT_DEFS) else "kw:" + text
                return self._json({"ok": True})
            if self.path == "/api/junk_remove":
                if self.headers.get("X-Radar") != "1":
                    return self._json({"error": "forbidden"}, 403)
                rows = store.junk_rows(str(d.get("cat") or "ALL"))
                return self._json({"ok": True, "n": store.bulk([r["asin"] for r in rows], "remove")})
            if self.path == "/api/discover_stop":
                STATE["discover"]["stop"] = True
                return self._json({"ok": True})
            self._json({"error": "not found"}, 404)

        def do_DELETE(self):
            a = str(self._body().get("asin", ""))
            store.audit("Product removed", a, "dashboard")
            store.remove(a)
            self._json({"ok": True})

    return H


# --------------------------------------------------------------------------- CLI