"""Стиль локального представления отчёта. Никаких внешних ресурсов."""
CSS="""
:root{--ink:#172d40;--muted:#526679;--border:#dce4e7;--paper:#fff;--faint:#f3f6f7;--accent:#086751;--blue:#284e98;--amber:#884815}
*{box-sizing:border-box}
html{scroll-padding-top:28px;background:var(--paper)}
body{margin:0;color:var(--ink);font:16px/1.6 "Segoe UI",Arial,sans-serif;font-variant-numeric:tabular-nums}
a{color:var(--blue);text-decoration-thickness:1px;text-decoration-color:#afc2de;text-underline-offset:.2em;overflow-wrap:anywhere}
a:hover,a:focus-visible{color:var(--accent);text-decoration-color:currentColor}
:focus-visible{outline:2px solid #08795e;outline-offset:3px}
::selection{background:#d6ebe6}
.shell{max-width:1640px;margin:auto;display:grid;grid-template-columns:276px minmax(0,1fr)}
aside{position:sticky;top:0;align-self:start;height:100vh;overflow-y:auto;background:var(--faint);border-right:1px solid var(--border);padding:36px 22px 40px}
.brand{display:flex;align-items:center;gap:12px;color:var(--ink);font-size:21px;font-weight:650;letter-spacing:-.4px;text-decoration:none}
.mark{width:24px;height:24px;border:3px solid var(--accent);border-radius:50%;display:inline-block;position:relative}
.mark:after{content:"";position:absolute;inset:4px;border-radius:50%;border:2px solid var(--accent)}
.cap,.eyebrow,.number{font-size:12px;font-weight:650;letter-spacing:.1em;text-transform:uppercase}
.cap{margin:22px 0 10px;color:var(--muted)}
.download{display:flex;gap:8px 18px;flex-wrap:wrap;font-size:14px}
aside .download{gap:4px 14px}
aside nav{display:grid;gap:2px}
aside nav a{display:flex;gap:10px;font-size:14px;line-height:1.35;color:#274459;padding:7px 5px;text-decoration:none;border-radius:4px}
aside nav a:hover,aside nav a:focus-visible{background:#e5efee}
.number{color:var(--accent);padding-top:2px;letter-spacing:0;white-space:nowrap;flex:0 0 17px}
main{min-width:0;padding:40px clamp(32px,4.2vw,72px) 90px}
.tagline{display:flex;align-items:center;flex-wrap:wrap;justify-content:space-between;gap:10px 24px;padding-bottom:18px;border-bottom:1px solid var(--border)}
.eyebrow{color:var(--accent)}
.tag{color:var(--amber);background:#fcf1e4;padding:4px 10px;border-radius:5px;font-weight:600;font-size:13px}
h1,h2,h3,h4{font-weight:650;line-height:1.24;margin:0;text-wrap:pretty;overflow-wrap:anywhere}
h1{font-size:clamp(34px,3.8vw,60px);letter-spacing:-.031em;max-width:18em;margin:28px 0 14px;line-height:1.12;text-wrap:balance}
h2{font-size:clamp(25px,2.25vw,36px);letter-spacing:-.025em;margin:27px 0 16px}
h3{font-size:23px;margin:34px 0 16px;letter-spacing:-.01em}
h4{font-size:18px;margin:26px 0 12px}
p,li{max-width:88ch;overflow-wrap:anywhere;text-wrap:pretty}
p{margin:13px 0}
.lead{font-size:clamp(17px,1.35vw,22px);max-width:76ch;color:#365166;line-height:1.5;margin:15px 0 26px}
.scope{color:var(--muted)}
.owner{margin-bottom:52px}
.keyfig{display:grid;grid-template-columns:1.04fr 1fr 1fr;gap:0;margin:26px 0 18px;background:#edf5f2;border-top:3px solid var(--accent);border-radius:3px;padding:22px 0}
.keyfig>div{padding:0 24px}
.keyfig>div+div{border-left:1px solid #c9ded6}
.keyfig small{display:block;color:#38586b;font-size:14px;line-height:1.45}
.keyfig b{display:block;line-height:1.2;color:#064e41;font-size:clamp(26px,2.4vw,36px);letter-spacing:-.025em;margin:6px 0}
.keyfig a{font-size:13px;text-decoration:none;color:#254c66;font-weight:600}
.keyfig.both>div{padding:0 16px}
.twins{display:flex;align-items:end;justify-content:space-between;gap:8px;max-width:275px}
.twins a{white-space:nowrap;display:block}
.twins a:hover{text-decoration:underline}
.twins b{font-size:clamp(20px,1.58vw,26px)}
.questions{margin:27px 0 16px;padding:0}
.questions div{display:grid;grid-template-columns:minmax(210px,30%) minmax(0,1fr);gap:22px;align-items:baseline;border-top:1px solid var(--border);padding:15px 0}
dt{font-weight:650}dd,dl{margin:0}dd{color:#294356}
.note{border-left:3px solid #b76826;background:#fff9f1;padding:13px 20px;max-width:none}
.balance{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:22px;margin:23px 0 18px}
.balance p{margin:0;border-top:2px solid #95c6b6;padding:12px 0}
.balance p+p{border-top-color:#e4b982}
.balance strong{display:block}
.owner .download{margin:28px 0 0}
.contents{display:none}
.chapter{border-top:1px solid var(--border);padding-top:26px;margin-top:45px}
.chapter-counter{display:flex;align-items:baseline;justify-content:space-between;gap:15px}
.chapter-counter a{font-size:13px}
.toc{display:flex;gap:7px 18px;flex-wrap:wrap;line-height:1.4;padding-bottom:12px}
.toc a{font-size:14px}
ul,ol{padding-left:25px}li+li{margin-top:7px}li::marker{color:var(--accent)}
code{background:#f0f3f5;color:#193e51;border-radius:3px;padding:.05em .26em;font:90% Consolas,monospace;overflow-wrap:anywhere}
figure{margin:30px 0;max-width:1240px}
figure img{width:100%;height:auto;display:block;border:1px solid var(--border)}
figcaption{font-size:14px;margin-top:6px;color:var(--muted)}
.hint{font-size:13px;color:var(--muted);margin:17px 0 -12px}
.sideways{display:none}.long{max-height:76vh}
.sheet{max-width:100%;overflow:auto;margin:21px 0 25px;border:1px solid var(--border);border-radius:5px}
table{width:100%;font-size:14px;line-height:1.42;border-spacing:0;text-align:right}
tr:nth-child(even){background:#f6f8f9}
tr:nth-child(odd){background:white}
th,td{padding:9px 13px;border-bottom:1px solid #e6ecef;vertical-align:top;background:inherit}
th{font-weight:650;position:sticky;top:0;background:#e8eef1;color:#284459;z-index:2;min-width:67px}
td:first-child,th:first-child{text-align:left;position:sticky;left:0;box-shadow:1px 0 0 #dce5e9;z-index:1;max-width:32ch}
th:first-child{z-index:3}
@media screen{
  .pair-grid tr>:first-child{width:53px;min-width:53px;max-width:53px}
  .pair-grid tr>:nth-child(2){position:sticky;left:53px;box-shadow:1px 0 0 #dce5e9;z-index:1}
  .pair-grid tr>th:nth-child(2){z-index:3}
}
tbody tr:last-child td{border-bottom:0}
tbody tr:hover{background:#edf5f2}
tr>td{white-space:nowrap}td.wide,td:first-child{white-space:normal;overflow-wrap:anywhere;min-width:96px}
td.wide{min-width:200px;text-align:left}
footer{padding-top:22px;border-top:1px solid var(--border);color:var(--muted);margin:38px 0;font-size:14px}
@media(min-width:1650px){aside{border-left:1px solid var(--border)}}
@media screen and (min-width:861px) and (max-width:1220px){
  .twins{display:block}.twins a{margin-top:8px}.twins b{margin:1px 0;font-size:21px}
}
@media(max-width:1110px){
  .shell{grid-template-columns:220px minmax(0,1fr)}aside{padding:25px 13px}aside nav a{font-size:13px}main{padding:32px 28px 70px}
  .keyfig>div{padding:0 16px}.questions div{grid-template-columns:190px minmax(0,1fr)}
}
@media(max-width:860px){
  .shell{display:block}aside{display:none}main{padding:24px 23px 65px;max-width:100vw}
  .contents{display:block;padding:13px 0;border-bottom:1px solid var(--border)}
  .contents summary{font-weight:600;cursor:pointer;color:var(--blue)}.sideways{display:inline}
  .contents nav{display:grid;gap:5px;margin:14px 0}
  .contents .number{display:inline-block;width:28px}
  .questions div{display:block}dd{margin-top:5px}
}
@media(max-width:620px){
  body{font-size:15px}main{padding:20px 17px 58px}.balance{display:block}.tagline{gap:8px}.eyebrow{font-size:11px}
  .keyfig{display:block;padding:1px 13px}.keyfig>div{padding:11px 1px;display:grid;grid-template-columns:minmax(0,1fr) max-content;gap:3px 14px;align-items:center}
  .keyfig>div+div{border-left:none;border-top:1px solid #c9ded6}
  .keyfig b{grid-column:2;grid-row:1/3;font-size:23px}.keyfig small{font-size:13px}.keyfig a{font-size:12px}
  h1{font-size:34px}.lead{font-size:17px}
  th,td{padding:8px 9px}td:first-child,th:first-child{max-width:130px}
  .chapter-counter{align-items:center}.sheet{margin:14px 0 19px}
}
@page{size:A4;margin:16mm}
@media print{
  .shell{display:block}main{padding:0}aside,.contents,.download,.toc,.chapter-counter a,footer,.hint{display:none}
  body{font-size:10pt;line-height:1.35}h1{font-size:23pt;margin:14pt 0 8pt}
  .owner{break-after:page;margin:0;font-size:10.3pt;line-height:1.32}
  .owner p{max-width:none;margin:7pt 0}
  .owner h1{max-width:none;margin:8pt 0 6pt;font-size:21pt;text-wrap:pretty}
  .owner .tagline{padding-bottom:7pt}.owner .eyebrow,.tag{font-size:8pt}
  .keyfig{padding:6pt 0;margin:6pt 0}.keyfig b{font-size:14pt}
  .keyfig.both>div{padding:0 8pt}.keyfig small,.keyfig a{font-size:7.5pt}
  .twins{display:flex;gap:4pt}.twins b{margin:3pt 0 2pt;font-size:12pt}
  .owner .lead{font-size:11pt;line-height:1.35;margin:7pt 0 10pt}
  .questions{margin:8pt 0}.questions div{display:block;padding:6pt 0}
  .questions dt,.questions dd{display:inline}.questions dt{margin-right:3pt}
  .owner .note{padding:5pt 7pt}
  .balance{margin:7pt 0;gap:12pt}.owner .balance p{padding:4pt 0 0;margin:0}
  .balance strong{display:inline}
  .chapter{margin-top:14pt;padding-top:10pt}
  h2{font-size:17pt}h3{font-size:13pt}h4{font-size:11pt}
  h2,h3,h4,dt{break-after:avoid}
  .sheet{overflow:visible;max-height:none;border:0}
  table{font-size:6.5pt;table-layout:fixed}
  td,th,tr>td,td:first-child,td.wide{white-space:normal;word-break:normal;overflow-wrap:anywhere;min-width:0;max-width:100%;position:static;padding:3pt}
  tr,figure{break-inside:avoid}
  a{color:var(--ink);text-decoration:none}
}
"""
