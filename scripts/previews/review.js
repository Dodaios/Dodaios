"use strict";
const $=id=>document.getElementById(id);
let labels={},state={},selected=new Set(),busy=false,previous="",onConfirm;
const t=k=>labels[k]||labels.failed;
const node=(tag,text="",cls="")=>{const el=document.createElement(tag);el.textContent=text;el.className=cls;return el};
const button=(text,action,cls="")=>{const b=node("button",text,cls);b.onclick=action;return b};
const link=(text,url)=>{const a=node("a",text,"primary");a.href=url;a.target="_blank";a.rel="noopener noreferrer";return a};
const embedded=location.hash.startsWith("#embedded/");
const target=()=>embedded?"":location.hash.slice(1);
function dialog(action,row,fn){
  $("heading").textContent=t(action);
  $("description").textContent="#"+row.number+" · "+row.title+" · "+row.head.slice(0,10)+" — "+t(action+"Text");
  $("notes").hidden=action!=="feedback";$("notes").value="";
  $("confirm").textContent=t(action);$("cancel").textContent=t("cancel");
  onConfirm=fn;$("dialog").showModal();
}
$("cancel").onclick=()=>$("dialog").close();
$("confirm").onclick=()=>{if(!$("notes").hidden&&!$("notes").value.trim())return;$("dialog").close();onConfirm($("notes").value)};
async function act(action,extra){
  if(busy)return;
  busy=true;$("error").textContent="";
  try{
    const r=await fetch("/user",{method:"POST",headers:{"X-Dodaios":"review","Content-Type":"application/json"},body:JSON.stringify({action,...extra})});
    const result=await r.json();if(!r.ok)$("error").textContent=t(result.error);
    else if(action==="test")selected.clear();
  }catch{$("error").textContent=t("failed")}
  finally{busy=false;previous="";await update()}
}
function test(keys,mode){void act("test",{keys,mode})}
$("combine").onclick=()=>test([...selected],"browser");
$("combineDesktop").onclick=()=>test([...selected],"desktop");
function personal(j){
  const panel=$("personal");panel.replaceChildren();
  if(!j||j.state==="stopped")return;
  const items=j.keys.map(k=>state.rows[k]);
  panel.append(node("strong",t("personal")+" · "+t(j.error||j.state)),node("p",items.map(r=>"#"+r.number+" · "+r.agent+" · "+r.head.slice(0,9)).join(" + ")));
  const line=node("div","","line actions"),key=j.keys[0],row=items[0],id=j.id;
  if(j.state==="running"){
    const open=j.desktop?node("span",t("desktop"),"muted"):link(t("open"),j.url);
    if(items.length===1 && row.stage==="ready"){
      if(!j.desktop)open.onclick=()=>void act("open",{key,id});
      line.append(open);
      if(j.opened){
        const mode=row.accepted?"approve":"accept";
        line.append(button(t(mode),()=>dialog(mode,row,()=>act(mode,{id,key,body:row.head})),row.accepted?"primary":""));
      }
    }else if(items.length>1){line.append(open,node("span",t("combined"),"muted"))}
    else line.append(node("span",t(row.stage),"muted"));
  }
  if(j.state!=="error")line.append(button(t("stop"),()=>act("stop",{key:"personal",id})));
  panel.append(line);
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
  const el=node("article","",target()===key?"focus":"");
  const box=node("input");box.type="checkbox";box.setAttribute("aria-label",r.title);
  box.disabled=r.stage!=="ready";box.checked=selected.has(key);
  box.onchange=()=>{if(box.checked)selected.add(key);else selected.delete(key);controls()};
  const info=node("div","","info"),line=node("div","","line");
  line.append(node("span",t(r.stage),"stage "+r.stage),node("strong",r.agent),node("code","#"+r.number+" · "+r.head.slice(0,10)));
  info.append(line,node("h3",r.title));
  const job=state.jobs[key];
  if(job && job.state!=="stopped") info.append(node("p",t("agent")+" "+(job.slot||"")+" · "+t(job.error||job.state)));
  if(r.feedback)info.append(node("p",t("feedback")+" · "+r.feedback));
  if(r.evidence){const details=node("details");details.append(node("summary",t("evidence")),node("p",r.evidence));info.append(details)}
  const actions=node("div","","line actions");
  if(!["approved","merged","closed","stale","submitting","blocked","syncing"].includes(r.stage)){
    if(["ready","verified","feedback"].includes(r.stage))actions.append(button(t("feedback"),()=>dialog("feedback",r,body=>act("feedback",{key,body}))));
    actions.append(
      button(t("discard"),()=>dialog("discard",r,()=>act("discard",{key})),"danger"));
    if(r.stage==="ready")actions.append(
      button(t("test"),()=>test([key],"browser")),
      button(t("launchDesktop"),()=>test([key],"desktop"),"primary")
    );
  }
  el.append(box,info,actions);
  if(r.photos?.length&&r.stage!=="stale")el.append(pictures(key,r.photos));
  return el
}
function controls(){
  $("combine").hidden=selected.size<2;
  $("combine").disabled=selected.size<2||selected.size>5;
  $("combine").textContent=t("combine")+" ("+selected.size+")";
  $("combineDesktop").hidden=selected.size<2;
  $("combineDesktop").disabled=$("combine").disabled;
  $("combineDesktop").textContent=t("launchDesktop")+" ("+selected.size+")";
}
function draw(){
  $("title").textContent=t("title");$("subtitle").textContent=t("subtitle");document.title=t("title")+" · Dodaios";
  const rows=Object.entries(state.rows).reverse().filter(([key,r])=>r.stage!=="stale"||target()===key);
  if(target()&&!state.rows[target()])$("error").textContent=t("changed");
  rows.sort(([a],[b])=>Number(target()===b)-Number(target()===a));
  selected=new Set([...selected].filter(k=>state.rows[k]?.stage==="ready"));
  controls();personal(state.jobs.personal);
  const n=Object.values(state.jobs).filter(j=>j.slot>0).length;
  $("stats").textContent=t("ready")+" · "+rows.filter(([,r])=>r.stage==="ready").length+"　　"+n+"/3 "+t("agents");
  $("rows").replaceChildren(...(rows.length?rows.map(rowView):[node("p",t("empty"))]));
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
}
void init();
