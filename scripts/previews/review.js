"use strict";
const $=id=>document.getElementById(id);
let labels={},state={rows:{},jobs:{}},selected=new Set(),unfolded=new Set(),rowError={},busy=false,previous="",shown="",onConfirm;
const t=k=>labels[k]||labels.failed;
const node=(tag,text="",cls="")=>{const el=document.createElement(tag);el.textContent=text;el.className=cls;return el};
const button=(text,action,cls="")=>{const b=node("button",text,cls);b.onclick=action;return b};
const link=(text,url)=>{const a=node("a",text,"btn");a.href=url;a.target="_blank";a.rel="noopener noreferrer";return a};
const embedded=location.hash.startsWith("#embedded/");
const target=()=>embedded?"":location.hash.slice(1);
// A PR merged or closed anywhere, also by an agent in chat, leaves the open groups.
const group=r=>r.merged||["merged","closed","stale"].includes(r.stage)?"done":r.stage==="ready"?"ready":"active";
const sync=()=>void fetch("/user",{method:"POST",headers:{"X-Dodaios":"review","Content-Type":"application/json"},body:'{"action":"sync"}'}).then(r=>r.text()).catch(()=>{});
function dialog(action,row,fn){
  $("heading").textContent=t(action);
  $("subject").textContent="#"+row.number+" · "+row.title;
  $("description").textContent=t(action+"Text");
  $("notes").hidden=action!=="feedback";$("notes").value="";
  $("confirm").textContent=t(action);$("cancel").textContent=t("cancel");
  $("confirm").className=action==="discard"?"btn destructive":"primary";
  onConfirm=fn;$("dialog").showModal();
}
$("cancel").onclick=()=>$("dialog").close();
$("confirm").onclick=()=>{if(!$("notes").hidden&&!$("notes").value.trim())return;$("dialog").close();onConfirm($("notes").value)};
async function act(action,extra){
  if(busy)return;
  const at=extra.key in state.rows?extra.key:extra.keys?.length===1?extra.keys[0]:"";
  busy=true;rowError={};$("error").textContent="";
  const fail=code=>{if(at)rowError[at]=code;else $("error").textContent=t(code)};
  try{
    const r=await fetch("/user",{method:"POST",headers:{"X-Dodaios":"review","Content-Type":"application/json"},body:JSON.stringify({action,...extra})});
    const result=await r.json();if(!r.ok){fail(result.error);sync()}
    else if(action==="test")selected.clear();
  }catch{fail("failed")}
  finally{busy=false;previous="";draw();await update()}
}
function test(keys,mode){void act("test",{keys,mode})}
$("combine").onclick=()=>test([...selected],"browser");
$("combineDesktop").onclick=()=>test([...selected],"desktop");
// One click is the person's approval of exactly this commit. The service still checks it.
function merge(key,row){
  const b=button(t("merge"),()=>{b.disabled=true;b.textContent=t("submitting");void act("merge",{key,body:row.head})},"primary");
  return b
}
function personal(j){
  const panel=$("personal");panel.replaceChildren();
  if(!j||j.state==="stopped")return;
  const items=j.keys.map(k=>state.rows[k]),text=node("div","","main");
  text.append(node("strong",t("personal")+" · "+t(j.error||j.state)),node("p",items.map(r=>"#"+r.number+" "+r.title).join(" + "),"meta"));
  const line=node("div","","actions"),key=j.keys[0],row=items[0],id=j.id;
  if(j.state==="running"){
    const open=j.desktop?node("span",t("desktop"),"muted"):link(t("open"),j.url);
    if(items.length===1 && row.stage==="ready"){
      if(!j.desktop)open.onclick=()=>void act("open",{key,id});
      line.append(open);
    }else if(items.length>1){line.append(open,node("span",t("combined"),"muted"))}
    else line.append(node("span",t(row.stage),"muted"));
  }
  if(j.state!=="error")line.append(button(t("stop"),()=>act("stop",{key:"personal",id}),"btn"));
  panel.append(text,line);
}
function pictures(key,photos){
  const grid=node("div","","photos");
  const url=photo=>"/photos/"+key+"/"+photo.digest;
  function show(index){
    const photo=photos[index];
    $("large").src=url(photo);
    $("large").alt=photo.caption;
    $("caption").textContent=(index+1)+" / "+photos.length+" · "+photo.caption;
    $("dismiss").textContent=t("close");
    $("prev").setAttribute("aria-label",t("prev"));
    $("next").setAttribute("aria-label",t("next"));
    $("prev").onclick=()=>show((index+photos.length-1)%photos.length);
    $("next").onclick=()=>show((index+1)%photos.length);
    $("dismiss").onclick=()=>$("gallery").close();
    $("gallery").onclick=e=>{if(e.target===$("gallery"))$("gallery").close()};
    $("gallery").onkeydown=e=>{
      if(e.key==="ArrowLeft")$("prev").click();
      if(e.key==="ArrowRight")$("next").click()
    };
    if(!$("gallery").open)$("gallery").showModal();
  }
  photos.forEach((photo,i)=>{
    const image=node("img");image.src=url(photo);image.alt="";image.loading="lazy";
    const tile=button("",()=>show(i));
    tile.append(image,node("span",photo.caption));grid.append(tile);
  });
  return grid
}
function rowView([key,r]){
  const ready=r.stage==="ready",el=node("article","",target()===key?"focus":"");
  const pick=node("span","","pick"),main=node("div","","main"),meta=node("p","","meta");
  if(ready){
    const box=node("input");box.type="checkbox";box.setAttribute("aria-label",r.title);
    box.checked=selected.has(key);
    box.onchange=()=>{if(box.checked)selected.add(key);else selected.delete(key);controls()};
    pick.append(box);
  }
  const stage=r.stage==="feedback"?"requested":r.stage;
  const agent=button(r.agent,()=>act("agent",{key}),"agent");agent.title=t("openAgent");
  meta.append(node("span",t(stage),"stage "+stage),agent,node("span","#"+r.number),node("code",r.head.slice(0,7)));
  const job=state.jobs[key];
  if(job && job.state!=="stopped")meta.append(node("span",t("agent")+" "+(job.slot||"")+" · "+t(job.error||job.state)));
  main.append(node("h3",r.title),meta);el.append(pick,main);
  if(ready)el.append(merge(key,r));
  if(group(r)==="done"){if(rowError[key])el.append(node("p",t(rowError[key]),"error body"));return el}
  const body=node("div","","body"),links=node("div","","links");
  if(r.photos?.length)body.append(pictures(key,r.photos));
  if(r.feedback)body.append(node("p",r.feedback,"note"));
  if(r.evidence){
    const details=node("details");details.open=unfolded.has(key);
    details.ontoggle=()=>{if(details.open)unfolded.add(key);else unfolded.delete(key)};
    details.append(node("summary",t("evidence")),node("p",r.evidence));body.append(details)
  }
  if(!["approved","submitting","blocked","syncing"].includes(r.stage)){
    if(ready)links.append(
      button(t("test"),()=>test([key],"browser"),"quiet"),
      button(t("launchDesktop"),()=>test([key],"desktop"),"quiet"));
    if(["ready","verified","feedback"].includes(r.stage))links.append(button(t("feedback"),()=>dialog("feedback",r,body=>act("feedback",{key,body})),"quiet"));
    links.append(button(t("discard"),()=>dialog("discard",r,()=>act("discard",{key})),"quiet danger"));
    body.append(links);
  }
  if(rowError[key])body.append(node("p",t(rowError[key]),"error"));
  if(body.childElementCount)el.append(body);
  return el
}
function controls(){
  const n=selected.size;
  $("bar").hidden=!n;
  $("count").textContent=t("selected").replace("{n}",n);
  $("combine").disabled=$("combineDesktop").disabled=n<2||n>5;
  $("combine").textContent=t("test");
  $("combineDesktop").textContent=t("launchDesktop");
}
function draw(){
  $("title").textContent=t("title");document.title=t("title")+" · Dodaios";
  const rows=Object.entries(state.rows).reverse().filter(([key,r])=>r.stage!=="stale"||target()===key);
  if(target()&&!state.rows[target()])$("error").textContent=t("changed");
  rows.sort(([a],[b])=>Number(target()===b)-Number(target()===a));
  selected=new Set([...selected].filter(k=>state.rows[k]?.stage==="ready"));
  controls();personal(state.jobs.personal);
  const n=Object.values(state.jobs).filter(j=>j.slot>0).length;
  $("stats").textContent=n?n+"/3 "+t("agents"):"";
  const sections=["ready","active","done"].map(name=>{
    const list=rows.filter(([,r])=>group(r)===name),section=node("section","","group "+name);
    if(!list.length)return null;
    const title=t(name)+" · "+list.length,items=list.map(rowView);
    if(name!=="done"){section.append(node("h2",title),...items);return section}
    const fold=node("details");fold.open=unfolded.has(name)||list.some(([key])=>key===target());
    fold.ontoggle=()=>{if(fold.open)unfolded.add(name);else unfolded.delete(name)};
    fold.append(node("summary",title),...items);section.append(fold);
    return section
  }).filter(Boolean);
  $("rows").replaceChildren(...(sections.length?sections:[node("p",t("empty"),"empty")]));
  // A link an agent sent names one revision: bring that row into view once.
  if(target()!==shown){shown=target();document.querySelector("article.focus")?.scrollIntoView({block:"center"})}
}
async function update(){
  try{
    const response=await fetch("/state");const data=await response.text();
    if(data===previous)return;
    state=JSON.parse(data);previous=data;draw();
  }catch{$("error").textContent=t("failed")}
}
async function init(){
  const locales=await (await fetch("/locales.json")).json();
  for(const [lang,strings] of Object.entries(locales))$("lang").add(new Option(strings.language,lang));
  const language=embedded?location.hash.split("/")[1]:localStorage.getItem("preview-language")||navigator.language.split("-")[0];
  if(embedded)$("lang").hidden=true;
  $("lang").value=locales[language]?language:"en";
  function change(){const code=$("lang").value;document.documentElement.lang=code;labels=locales[code];previous="";void update()}
  $("lang").onchange=()=>{localStorage.setItem("preview-language",$("lang").value);change()};
  window.onhashchange=()=>{previous="";void update()};change();setInterval(update,4000);
  sync();document.onvisibilitychange=()=>{if(!document.hidden)sync()};
}
void init();
