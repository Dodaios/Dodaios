"use strict";
const $=id=>document.getElementById(id);
const el=(tag,cls="",text="")=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text)n.textContent=text;return n};
const btn=(text,cls,action)=>{const b=el("button",cls,text);b.type="button";b.onclick=action;return b};
const ICONS={out:"M7 17 17 7M9 7h8v8",left:"m15 6-6 6 6 6",right:"m9 6 6 6-6 6",close:"M6 6l12 12M18 6 6 18"};
function icon(name){
  const ns="http://www.w3.org/2000/svg",svg=document.createElementNS(ns,"svg"),path=document.createElementNS(ns,"path");
  svg.setAttribute("viewBox","0 0 24 24");svg.setAttribute("aria-hidden","true");path.setAttribute("d",ICONS[name]);
  svg.append(path);return svg
}
let labels={},state={rows:{},jobs:{},repo:""},chosen="",picked=new Set(),asked=new Set(),errors={},shots={sig:"",node:null},busy=false,folded=true,previous="",onConfirm;
const t=k=>labels[k]||labels.failed;
const embedded=location.hash.startsWith("#embedded/");
const linked=()=>embedded?"":location.hash.slice(1);
// A PR merged or closed anywhere, also by an agent in chat, leaves the open groups.
const group=r=>r.merged||["merged","closed","stale"].includes(r.stage)?"done":r.stage==="ready"?"ready":"active";
const stage=r=>r.stage==="feedback"?"requested":r.stage;
const post=body=>fetch("/user",{method:"POST",headers:{"X-Dodaios":"review","Content-Type":"application/json"},body:JSON.stringify(body)});
const quiet=body=>post(body).then(r=>r.text()).catch(()=>{});
const visible=()=>Object.entries(state.rows).reverse().filter(([key,r])=>r.stage!=="stale"||key===linked());

function ask(action,row,fn){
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
async function act(action,extra,key=""){
  if(busy)return;
  busy=true;errors={};$("error").textContent="";
  const fail=code=>{if(state.rows[key])errors[key]=code;else $("error").textContent=t(code)};
  try{
    const r=await post({action,...extra}),result=await r.json();
    if(!r.ok){fail(result.error);void quiet({action:"sync"})}
    else if(action==="test")picked.clear();
  }catch{fail("failed")}
  finally{busy=false;previous="";await update();draw()}
}
const test=(keys,mode)=>void act("test",{keys,mode},keys.length===1?keys[0]:"");
$("combine").onclick=()=>test([...picked],"browser");
$("combineDesktop").onclick=()=>test([...picked],"desktop");
function select(key){
  chosen=key;document.body.classList.add("reading");
  if(!embedded)history.replaceState(null,"","#"+key);
  draw();$("detail").scrollTop=0;
}

function personal(j){
  const panel=$("personal");panel.replaceChildren();
  if(!j||j.state==="stopped")return;
  const items=j.keys.map(k=>state.rows[k]),text=el("div","main"),line=el("div","tools"),key=j.keys[0],row=items[0],id=j.id;
  text.append(el("strong","",t("personal")+" · "+t(j.error||j.state)),el("p","",items.map(r=>"#"+r.number+" "+r.title).join(" + ")));
  if(j.state==="running"){
    const open=el(j.desktop?"span":"a",j.desktop?"muted":"btn",t(j.desktop?"desktop":"open"));
    if(!j.desktop){open.href=j.url;open.target="_blank";open.rel="noopener noreferrer"}
    if(items.length===1&&row.stage==="ready"){
      if(!j.desktop)open.onclick=()=>void act("open",{key,id});
      line.append(open);
    }else if(items.length>1)line.append(open,el("span","muted",t("combined")));
    else line.append(el("span","muted",t(row.stage)));
  }
  if(j.state!=="error")line.append(btn(t("stop"),"btn",()=>act("stop",{key:"personal",id})));
  panel.append(text,line);
}

function item([key,r]){
  const row=el("div","row "+group(r)+(key===chosen?" on":"")),open=btn("","open",()=>select(key)),sub=el("span","sub");
  if(key===chosen)open.setAttribute("aria-current","true");
  sub.append(el("span","dot "+stage(r)),el("span","",t(stage(r))+" · #"+r.number+" ·"),el("span","by",r.by?.[0]?.name||r.agent));
  open.append(el("span","name",r.title),sub);row.append(open);
  if(r.stage==="ready"){
    const box=el("input");box.type="checkbox";box.checked=picked.has(key);box.title=t("together");
    box.setAttribute("aria-label",t("together")+": "+r.title);
    box.onchange=()=>{if(box.checked)picked.add(key);else picked.delete(key);bar()};
    row.append(box);
  }
  return row
}
function list(rows){
  const nav=$("list"),top=nav.scrollTop,parts=[];
  for(const name of ["ready","active","done"]){
    const items=rows.filter(([,r])=>group(r)===name);
    if(!items.length)continue;
    const head=el("div","group"),open=name!=="done"||!folded||items.some(([key])=>key===chosen);
    if(name==="done"){
      const fold=btn("","fold",()=>{folded=open;draw()});
      fold.append(icon("right"),el("span","",t(name)));fold.setAttribute("aria-expanded",String(open));head.append(fold);
    }else head.append(el("span","",t(name)));
    head.append(el("span","count",String(items.length)));parts.push(head);
    if(open)parts.push(...items.map(item));
  }
  nav.replaceChildren(...parts);nav.scrollTop=top;
}
function bar(){
  const n=picked.size;
  $("pick").hidden=!n;
  $("count").textContent=t("selected").replace("{n}",n);
  $("combine").disabled=$("combineDesktop").disabled=n<2||n>5;
  $("combine").textContent=t("test");$("combineDesktop").textContent=t("launchDesktop");
}

function zoom(photos,src,start){
  const view=$("viewer");let at=start;
  const show=n=>{
    at=(n+photos.length)%photos.length;view.classList.remove("full");
    $("big").src=src(photos[at]);$("big").alt=photos[at].caption;$("orig").href=src(photos[at]);
    $("bigcap").textContent=(at+1)+" / "+photos.length+" · "+photos[at].caption;
  };
  $("orig").textContent=t("original");
  for(const [id,name,label,go] of [["vprev","left","prev",()=>show(at-1)],["vnext","right","next",()=>show(at+1)],["vclose","close","close",()=>view.close()]]){
    $(id).replaceChildren(icon(name));$(id).setAttribute("aria-label",t(label));$(id).title=t(label);$(id).onclick=go;
  }
  $("vprev").hidden=$("vnext").hidden=photos.length<2;
  $("big").onclick=()=>view.classList.toggle("full");
  $("canvas").onclick=e=>{if(e.target===$("canvas"))view.close()};
  view.onkeydown=e=>{if(e.key==="ArrowLeft")show(at-1);if(e.key==="ArrowRight")show(at+1)};
  show(start);
  // A browser without a modal layer still shows the picture: in a tab of its own.
  try{if(!view.open)view.showModal()}catch{window.open(src(photos[at]),"_blank","noopener")}
}
// Built once per set of pictures and kept across redraws, so a status change never reloads them.
function gallery(key,photos){
  const sig=key+photos.map(p=>p.digest).join();
  if(shots.sig===sig)return shots.node;
  const box=el("section","part"),src=p=>"/photos/"+key+"/"+p.digest,frame=btn("","frame",()=>zoom(photos,src,at));
  const image=el("img"),count=el("span","n"),text=el("span","text"),caption=el("div","caption"),strip=el("div","strip");
  let at=0;
  const thumbs=photos.map((p,n)=>{
    const thumb=btn("","thumb",()=>show(n)),small=el("img");
    small.src=src(p);small.alt="";small.loading="lazy";thumb.title=p.caption;thumb.setAttribute("aria-label",p.caption);
    thumb.append(small);return thumb
  });
  function show(n){
    at=(n+photos.length)%photos.length;
    image.src=src(photos[at]);image.alt=photos[at].caption;text.textContent=photos[at].caption;
    count.textContent=(at+1)+" / "+photos.length;
    thumbs.forEach((thumb,i)=>thumb.classList.toggle("on",i===at));
  }
  frame.append(image);caption.append(count,text);
  if(photos.length>1){
    const prev=btn("","btn icon",()=>show(at-1)),next=btn("","btn icon",()=>show(at+1));
    prev.append(icon("left"));prev.setAttribute("aria-label",t("prev"));next.append(icon("right"));next.setAttribute("aria-label",t("next"));
    caption.append(prev,next);strip.append(...thumbs);
  }
  box.append(el("h3","",t("shots")+" · "+photos.length),frame,caption,strip);show(0);
  shots={sig,node:box};return box
}
function agents(key,r){
  const box=el("section","part");box.append(el("h3","",t("agentHead")));
  if(!r.by?.length){box.append(el("p","muted",t(r.by?"nothread":"asking")));return box}
  for(const a of r.by){
    const line=el("div","agent"),text=el("div","text"),name=el("div"),go=btn(t("openAgent"),"btn",()=>act("agent",{key,thread:a.thread},key));
    name.append(el("strong","",a.name||t("agent")),el("span","model",a.model));
    text.append(name,el("p","",a.title));text.lastChild.title=a.title;go.append(icon("out"));
    line.append(el("span","badge",(a.name||"?").trim().charAt(0).toUpperCase()),text,go);box.append(line);
  }
  return box
}
function detail(rows){
  const pane=$("detail"),entry=rows.find(([key])=>key===chosen);
  if(!entry){pane.replaceChildren(el("p","empty",t("empty")));return}
  const [key,r]=entry,top=pane.scrollTop,head=el("header","head"),meta=el("p","meta"),tools=el("div","tools"),parts=[];
  const back=btn("","back",()=>{document.body.classList.remove("reading")}),hub=el("a","link",t("github"));
  back.append(icon("left"),el("span","",t("back")));
  hub.href="https://github.com/"+state.repo+"/pull/"+r.number;hub.target="_blank";hub.rel="noopener noreferrer";hub.append(icon("out"));
  meta.append(el("span","","#"+r.number),el("code","",r.head.slice(0,7)));
  if(r.size?.[0])meta.append(el("span","",t("files").replace("{n}",r.size[0])),el("span","add","+"+r.size[1]),el("span","del","−"+r.size[2]));
  meta.append(el("span","",r.agent));
  const job=state.jobs[key];
  if(job&&job.state!=="stopped")meta.append(el("span","",t("agent")+" "+(job.slot||"")+" · "+t(job.error||job.state)));
  if(state.repo)meta.append(hub);
  if(r.stage==="ready"){
    // One click is the person's approval of exactly this commit. The service still checks it.
    const merge=btn(t("merge"),"primary",()=>{merge.disabled=true;merge.textContent=t("submitting");void act("merge",{key,body:r.head},key)});
    tools.append(merge,btn(t("test"),"btn",()=>test([key],"browser")),btn(t("launchDesktop"),"btn",()=>test([key],"desktop")));
  }
  if(["ready","verified","feedback"].includes(r.stage))tools.append(btn(t("feedback"),"btn",()=>ask("feedback",r,body=>act("feedback",{key,body},key))));
  if(group(r)!=="done"&&!["approved","submitting","blocked","syncing"].includes(r.stage))
    tools.append(el("span",tools.childElementCount?"spacer":""),btn(t("discard"),"btn danger",()=>ask("discard",r,()=>act("discard",{key},key))));
  head.append(el("span","chip "+stage(r),t(stage(r))),el("h2","",r.title),meta);
  if(tools.childElementCount)head.append(tools);
  if(errors[key])head.append(el("p","error",t(errors[key])));
  parts.push(agents(key,r));
  if(r.feedback){const note=el("section","part");note.append(el("h3","",t("yourRequest")),el("p","prose note",r.feedback));parts.push(note)}
  if(r.photos?.length&&r.stage!=="stale")parts.push(gallery(key,r.photos));
  if(r.evidence){const notes=el("section","part");notes.append(el("h3","",t("evidence")),el("p","prose",r.evidence));parts.push(notes)}
  pane.replaceChildren(back,head,...parts);pane.scrollTop=top;
  // The service asks the app once who opened this PR; the next poll shows the answer.
  if(!r.by&&!asked.has(key)){asked.add(key);void quiet({action:"who",key}).then(()=>{previous="";void update()})}
}
function draw(){
  $("title").textContent=t("title");document.title=t("title")+" · Dodaios";
  const rows=visible(),keys=rows.map(([key])=>key),first=name=>rows.find(([,r])=>group(r)===name)?.[0];
  if(linked()&&!state.rows[linked()])$("error").textContent=t("changed");
  if(!keys.includes(chosen))chosen=keys.includes(linked())?linked():first("ready")||first("active")||"";
  picked=new Set([...picked].filter(k=>state.rows[k]?.stage==="ready"));
  const n=Object.values(state.jobs).filter(j=>j.slot>0).length;
  $("stats").textContent=n?n+"/3 "+t("agents"):"";
  personal(state.jobs.personal);list(rows);bar();detail(rows);
}
async function update(){
  try{
    const response=await fetch("/state"),data=await response.text();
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
  // A link an agent sent names one revision: that review opens.
  if(linked())document.body.classList.add("reading");
  function change(){const code=$("lang").value;document.documentElement.lang=code;labels=locales[code];shots={sig:"",node:null};previous="";void update()}
  $("lang").onchange=()=>{localStorage.setItem("preview-language",$("lang").value);change()};
  window.onhashchange=()=>{if(state.rows[linked()]){chosen=linked();document.body.classList.add("reading")}previous="";void update()};
  change();setInterval(update,4000);
  void quiet({action:"sync"});document.onvisibilitychange=()=>{if(!document.hidden)void quiet({action:"sync"})};
}
void init();
