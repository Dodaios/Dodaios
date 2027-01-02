"""How a node's page and the app talk: comments left on the page, and edits made in it.

A node's page runs in a sandbox of its own (scripts, and nothing else): the
app cannot see where the reader clicks in it, and the page cannot reach the
app's API. So the two talk in messages, and the page does the part only it
can do. In COMMENT mode a click on the page drops a numbered pin with a small
field at that very place; the reader writes what should change and adds it.
The page tells the app the comment, the text it was left on and where in the
node that is. The app collects them; one "Send" in the app's toolbar hands
them all to the assistant at once (``comments.py``), which revises the node.

Messages (``postMessage``; the app checks that they come from its own frame,
the page that they come from its parent):

* page → app ``dodaios-node-ready``: the page has loaded; the app answers
  with the mode it is in.
* app → page ``dodaios-node-mode`` ``{mode: "view" | "comment" | "edit", labels, tapEdit}``:
  ``labels`` are the few words the page shows, in the reader's language.
  ``tapEdit`` (in view mode) says that a click on a marked text opens the
  node's editor (see below).
* page → app ``dodaios-node-comment`` ``{n, text, quote, where}``: comment
  ``n`` was added. ``quote`` is the text under the pin, ``where`` names the
  place in the node's own terms (``/slides/2``, ``Price × Netflix``,
  ``§ Costs``), so the assistant does not have to guess.
* page → app ``dodaios-node-comment-remove`` ``{n}``: the reader took comment
  ``n`` back before it was sent.
* app → page ``dodaios-node-comment-state``
  ``{n, state: "pending" | "sent" | "failed"}``: ``pending`` once the app holds
  the comment (it waits for "Send"), ``sent`` once it went to the assistant,
  ``failed`` when that did not work (it stays and can be sent again).
  A sent comment's pin turns into a speech bubble with three moving dots,
  and its note says the assistant is working it in (``labels.working``):
  the assistant has the word until the node's revision draws the page again.

A comment can be spoken instead of typed. The field has a microphone; the page
cannot reach one (the sandbox allows no device), so it asks the app, which
records with its own dictation and hands the words back:

* page → app ``dodaios-node-dictate`` ``{n, mode: "start" | "stop"}``: the
  reader pressed the microphone of comment ``n``'s field (``stop`` while it
  records). Pressing Add while it records stops it too; the comment is added
  once the words are in.
* app → page ``dodaios-node-dictation-state``
  ``{n, state: "idle" | "recording" | "transcribing" | "held"}``: where the
  dictation of comment ``n`` stands. ``n`` is ``0`` for a state that is not
  about one comment: ``held`` (a dictation elsewhere in the app has the
  microphone) or ``idle`` (it is free again).
* app → page ``dodaios-node-dictation-text``
  ``{n, outcome: "text" | "empty" | "failed" | "cancelled", text}``: how the
  dictation for comment ``n`` ended; with ``text`` the words go after what the
  field holds.

The pin and its field are drawn by the page, not by the app, because only
the page knows its own scroll position and layout: a pin drawn here stays on
the sentence it was put on. While the mode is on, clicks do not reach the
page's own controls (a deck does not turn its slide, a link does not open):
the click belongs to the comment.

EDIT mode is the reader writing into the node themselves. A renderer marks
the texts that are one value of the spec, and in edit mode those can be
clicked and typed into; leaving the field (or Enter) saves it:

``data-at="/slides/2/title"``
    The place in the spec this text is (a JSON Pointer, as in
    :mod:`dodaios.nodes.patch`). ``@title`` is the node's own title.
``data-src="…"``
    The value as the spec holds it, when the page shows something else (a
    formatted number, inline marks drawn bold, Markdown drawn as a document).
    The field shows this while it is edited.
``data-as="number" | "toggle"``
    What the value is when it is not text: a number (the app reads what was
    typed as one), or a yes/no that a click flips (``data-src`` ``true`` /
    ``false``).
``data-multiline``
    Enter makes a new line (Ctrl/Cmd+Enter saves); without it Enter saves.
``data-refresh``
    The page has to be drawn again after this value changed (a total, a
    Markdown body, a layout that follows the text). Without it the page keeps
    the typed text as it is until it is next drawn.

After a save the field holds the typed text as plain text. The page's own
script can follow up: the field fires ``node-field-saved`` (it bubbles;
``detail`` is ``{path, value}``). And the page can tell that it is being
edited from ``data-node-mode="edit"`` on ``<html>``.

* page → app ``dodaios-node-edit`` ``{id, path, value, as, refresh}``.
* app → page ``dodaios-node-edit-state`` ``{id, state: "saved" | "failed"}``:
  a failed edit puts the old text back.
A node is edited by clicking into it: nobody has to press Edit first. While
the app says ``tapEdit``, a plain click on a marked text in VIEW mode (not on
a link, a button, a field, a chart or any other control of the page, not the
end of a drag that selected text, and not the node's title, which is renamed
from the library) tells the app to open the node's editor there. The marked
texts show a text cursor meanwhile.

* page → app ``dodaios-node-edit-here`` ``{path, before, after}``: the reader
  clicked into the text at ``path`` (``data-at``). ``before`` and ``after``
  are the drawn words right before and after the clicked spot (up to 40
  characters each, spaces squeezed), so the editor can put its caret where
  the reader clicked.
* page → app ``dodaios-node-scroll`` ``{x, y, hash}``, and the mode message may
  carry ``scroll``: a page drawn again opens where the reader was, at the same
  scroll position and with the same ``#hash`` (a deck's slide, a film's scene:
  a page that keeps its place in the hash keeps it across a redraw).

Everything from a message is text set through ``textContent``; nothing from a
message is ever written as markup. (An edit that is cancelled or refused puts
the page's OWN earlier markup back.)
"""

from __future__ import annotations

from typing import Final

#: The message names, shared with ``frontend/src/components/nodes/nodeBridge.ts``
#: (a parity test keeps both sides equal).
READY_MESSAGE: Final[str] = "dodaios-node-ready"
MODE_MESSAGE: Final[str] = "dodaios-node-mode"
COMMENT_MESSAGE: Final[str] = "dodaios-node-comment"
COMMENT_STATE_MESSAGE: Final[str] = "dodaios-node-comment-state"
COMMENT_REMOVE_MESSAGE: Final[str] = "dodaios-node-comment-remove"
EDIT_MESSAGE: Final[str] = "dodaios-node-edit"
EDIT_STATE_MESSAGE: Final[str] = "dodaios-node-edit-state"
EDIT_HERE_MESSAGE: Final[str] = "dodaios-node-edit-here"
SCROLL_MESSAGE: Final[str] = "dodaios-node-scroll"
DICTATE_MESSAGE: Final[str] = "dodaios-node-dictate"
DICTATION_STATE_MESSAGE: Final[str] = "dodaios-node-dictation-state"
DICTATION_TEXT_MESSAGE: Final[str] = "dodaios-node-dictation-text"

#: The path that stands for the node's own title (it is not part of the spec).
TITLE_PATH: Final[str] = "@title"
#: One edited value is one field of a node, not a file: a document's whole
#: Markdown body is the largest there is.
MAX_EDIT_CHARS: Final[int] = 200_000

MAX_COMMENT_CHARS: Final[int] = 2_000
MAX_QUOTE_CHARS: Final[int] = 240
MAX_WHERE_CHARS: Final[int] = 300
#: The words around a click into the text that tell the editor where its caret goes.
MAX_HINT_CHARS: Final[int] = 40

BRIDGE_CSS: Final[str] = """
:root[data-node-mode="comment"],:root[data-node-mode="comment"] *{cursor:crosshair!important}
.nc-layer{position:absolute;left:0;top:0;width:0;height:0;z-index:2147483000}
:root[data-node-mode] .nc-layer,:root[data-node-mode] .nc-layer *{cursor:auto!important}
.nc{position:absolute;display:flex;align-items:flex-end;gap:10px;transform:translateY(-100%);
  font:14px/20px var(--font);color:var(--ink)}
.nc.nc-left{flex-direction:row-reverse;transform:translate(-100%,-100%)}
.nc-pin{flex:none;min-width:30px;height:30px;padding:0 9px;border-radius:15px 15px 15px 4px;
  background:var(--accent);color:var(--accent-ink);font:600 13px/30px var(--font);text-align:center;
  font-variant-numeric:tabular-nums;box-shadow:0 0 0 2px var(--bg),0 4px 14px rgba(0,0,0,.28)}
.nc-left .nc-pin{border-radius:15px 15px 4px 15px}
.nc-pin{transition:background .25s,color .25s,min-width .25s,padding .25s}
.nc-pin.is-thinking{display:flex;align-items:center;justify-content:center;gap:5px;min-width:58px;
  padding:0 14px;background:var(--bg-3);color:var(--ink-2);
  box-shadow:0 0 0 2px var(--bg),inset 0 0 0 1px var(--line-2),0 4px 14px rgba(0,0,0,.28)}
.nc-dot{flex:none;width:7px;height:7px;border-radius:50%;background:currentColor;opacity:.35;
  animation:nc-dot 1.3s ease-in-out infinite}
.nc-dot:nth-child(2){animation-delay:.16s}
.nc-dot:nth-child(3){animation-delay:.32s}
@keyframes nc-dot{0%,60%,100%{opacity:.35;transform:translateY(0)}30%{opacity:1;transform:translateY(-3px)}}
.nc.is-sent .nc-note{color:var(--ink-2)}
@media (prefers-reduced-motion:reduce){.nc-dot{animation:none;opacity:.7}}
.nc-box{display:flex;align-items:flex-end;gap:6px;width:min(340px,calc(100vw - 96px));
  padding:6px 7px 6px 16px;border:1px solid var(--line-2);border-radius:22px;background:var(--bg-3);
  box-shadow:0 8px 28px rgba(0,0,0,.28)}
.nc-box textarea{flex:1;min-width:0;height:28px;max-height:120px;padding:4px 0;border:0;outline:0;
  resize:none;background:transparent;color:var(--ink);font:inherit}
.nc-box textarea::placeholder{color:var(--ink-3)}
.nc-send{flex:none;display:grid;place-items:center;width:28px;height:28px;padding:0;border:0;
  border-radius:50%;background:var(--accent);color:var(--accent-ink);cursor:pointer!important}
.nc-send[disabled]{opacity:.35;cursor:default!important}
.nc-send svg,.nc-drop svg{width:14px;height:14px;fill:none;stroke:currentColor;stroke-width:2.2;
  stroke-linecap:round;stroke-linejoin:round}
.nc-drop{flex:none;display:grid;place-items:center;width:28px;height:28px;padding:0;border:0;
  border-radius:50%;background:transparent;color:var(--ink-2);cursor:pointer!important}
.nc-drop:hover{background:var(--line-2);color:var(--ink)}
.nc-mic{flex:none;display:grid;place-items:center;width:28px;height:28px;padding:0;border:0;
  border-radius:50%;background:transparent;color:var(--ink-2);cursor:pointer!important;
  transition:background .12s,color .12s}
.nc-mic:hover{background:var(--line-2);color:var(--ink)}
.nc-mic[disabled]{opacity:.35;cursor:default!important}
.nc-mic svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:1.7;
  stroke-linecap:round;stroke-linejoin:round}
.nc-mic.is-rec{background:var(--good);color:var(--bg);animation:nc-rec 1.6s ease-in-out infinite}
.nc-mic.is-rec svg{fill:currentColor}
.nc-mic.is-wait[disabled]{opacity:1}
.nc-mic.is-wait svg{animation:nc-spin .9s linear infinite}
@keyframes nc-rec{0%,100%{box-shadow:0 0 0 0 var(--good-soft)}50%{box-shadow:0 0 0 5px var(--good-soft)}}
@keyframes nc-spin{to{transform:rotate(360deg)}}
@media (prefers-reduced-motion:reduce){.nc-mic.is-rec,.nc-mic.is-wait svg{animation:none}}
.nc-said{padding:4px 9px 4px 0;white-space:pre-wrap;overflow-wrap:anywhere}
.nc-note{display:block;font-size:12px;line-height:16px;color:var(--ink-2)}
.nc.is-busy .nc-box{opacity:.72}
.nc.is-failed .nc-box{border-color:var(--bad)}
.nc.is-failed .nc-note{color:var(--bad)}
@media print{.nc-layer{display:none!important}}
:root[data-node-mode="edit"] [data-at]{outline:1px dashed transparent;outline-offset:3px;
  border-radius:4px;cursor:text!important;transition:outline-color .12s}
:root[data-node-mode="edit"] [data-at]:hover{outline-color:var(--ink-3)}
:root[data-node-mode="edit"] [data-at]:focus{outline:2px solid var(--accent)}
:root[data-node-mode="edit"] [data-at][data-as="toggle"]{cursor:pointer!important}
:root[data-node-mode="edit"] [data-at].is-saving{opacity:.55}
:root[data-node-mode="edit"] [data-at].is-failed{outline:2px solid var(--bad)!important}
:root[data-node-tap-edit] [data-at]:not([data-at="@title"]){cursor:text}
:root[data-node-tap-edit] [data-at][data-as="toggle"]{cursor:pointer}
"""

# ES5 on purpose, like the kit's page script: it runs in whatever WebView the
# page is opened in. No network, no storage: the sandbox allows neither.
BRIDGE_JS: Final[str] = r"""
(function(){
var d=document,root=d.documentElement,up=window.parent;
if(!up||up===window)return;
var mode="view",layer=null,draft=null,sent=0,byNumber={},held=false,tapEdit=false;
var labels={placeholder:"Add a comment…",add:"Add comment",pending:"Not sent yet",sent:"Sent",
  failed:"Not sent. Try again.",remove:"Remove comment",working:"Working your comment in…",
  dictate:"Dictate",
  stopDictate:"Stop dictation",listening:"Listening… speak now",transcribing:"Transcribing…"};
function post(m){try{up.postMessage(m,"*");}catch(e){}}
function squeeze(s,max){s=String(s||"").replace(/\s+/g," ").replace(/^ | $/g,"");
  return s.length>max?s.slice(0,max-1)+"…":s;}
function textOf(el,max){return squeeze(el.innerText||el.textContent||"",max);}
function meta(name){
  var m=d.querySelector('meta[name="'+name+'"]');return m?m.getAttribute("content")||"":"";}
function near(el,sel){return el&&el.closest?el.closest(sel):null;}
function carrier(el){
  while(el&&el.nodeType===1&&el!==d.body&&el!==root){if(textOf(el,2))return el;el=el.parentNode;}
  return null;}
function narrow(el,x,y){
  // A click on the air inside a long block means the part next to it.
  for(var depth=0;depth<12&&textOf(el,400).length>200;depth++){
    var best=null,gap=1e9,kids=el.children;
    for(var i=0;i<kids.length;i++){
      if(!textOf(kids[i],2))continue;
      var r=kids[i].getBoundingClientRect();if(!r.width&&!r.height)continue;
      var off=(y<r.top?r.top-y:y>r.bottom?y-r.bottom:0)+(x<r.left?r.left-x:x>r.right?x-r.right:0);
      if(off<gap){gap=off;best=kids[i];}
    }
    if(!best||gap>48)break;
    el=best;
  }
  return el;}
function whereOf(el){
  var out=[],type=meta("dodaios-node-type"),hit;
  hit=near(el,"[data-at]");if(hit)out.push(hit.getAttribute("data-at"));
  hit=near(el,"[data-i]");if(hit&&type==="slides")out.push("/slides/"+hit.getAttribute("data-i"));
  hit=near(el,".scene");
  if(hit&&type==="motion")out.push("/scenes/"+Array.prototype.indexOf.call(d.querySelectorAll(".scene"),hit));
  hit=near(el,"[data-id]");if(hit)out.push("#"+hit.getAttribute("data-id"));
  var cell=near(el,"td,th");
  if(cell){
    var row=cell.parentNode,table=near(cell,"table"),head=table&&table.tHead&&table.tHead.rows[0];
    var col=head&&head.cells[cell.cellIndex]?textOf(head.cells[cell.cellIndex],60):"",first="";
    for(var i=0;row&&row.cells&&i<row.cells.length;i++){
      first=textOf(row.cells[i],60);if(first)break;}
    if(col||first)out.push((col||"?")+" × "+(first||"?"));
  }
  var heads=d.querySelectorAll("h1,h2,h3"),last=null;
  for(var j=0;j<heads.length;j++){
    if(heads[j]===el||heads[j].contains(el))continue;
    if(heads[j].compareDocumentPosition(el)&4)last=heads[j];
  }
  if(last&&textOf(last,2))out.push("§ "+textOf(last,80));
  return out.join(", ").slice(0,300);}
// Only the constant icons below are ever written as markup.
var TICK="M3 8.5 6.5 12 13 4.5",CROSS="M4 4l8 8M12 4l-8 8",
  MIC="M8 1.8c1.1 0 2 .9 2 2v3.9a2 2 0 0 1-4 0V3.8c0-1.1.9-2 2-2zM4.3 7.4a3.7 3.7 0 0 0 7.4 0M8 11.1v3",
  STOP="M5.2 5.2h5.6v5.6H5.2z",ARC="M8 2.5a5.5 5.5 0 1 0 5.5 5.5";
function icon(button,path){
  button.innerHTML='<svg viewBox="0 0 16 16" aria-hidden="true"><path d="'+path+'"/></svg>';}
function inLayer(t){return !!(layer&&t&&t.nodeType===1&&layer.contains(t));}
function ensureLayer(){
  if(layer)return layer;
  layer=d.createElement("div");layer.className="nc-layer";layer.setAttribute("data-node-comments","");
  ["click","dblclick","mousedown","pointerdown","touchstart","keydown","keyup","keypress","wheel"]
    .forEach(function(t){layer.addEventListener(t,function(e){e.stopPropagation();});});
  d.body.appendChild(layer);return layer;}
function dropDraft(moving){
  if(!draft)return;
  // A field that goes away stops its recording; one that only moves keeps it.
  if(!moving&&draft.dict==="recording")post({type:"dodaios-node-dictate",n:draft.n,mode:"stop"});
  if(draft.node.parentNode)draft.node.parentNode.removeChild(draft.node);draft=null;}
function micState(c,state){
  if(!c.mic)return;
  c.dict=state;
  c.mic.className="nc-mic"+(state==="recording"?" is-rec":state==="transcribing"?" is-wait":"");
  c.mic.disabled=c.busy||state==="transcribing"||state==="held";
  var label=state==="recording"?labels.stopDictate:state==="transcribing"?labels.transcribing:labels.dictate;
  c.mic.setAttribute("aria-label",label);c.mic.title=label;
  icon(c.mic,state==="recording"?STOP:state==="transcribing"?ARC:MIC);
  c.field.placeholder=state==="recording"?labels.listening:labels.placeholder;}
function dictate(c){
  if(c.busy)return;
  if(c.dict==="recording")post({type:"dodaios-node-dictate",n:c.n,mode:"stop"});
  else if(c.dict==="idle")post({type:"dodaios-node-dictate",n:c.n,mode:"start"});
  try{c.field.focus({preventScroll:true});}catch(err){c.field.focus();}}
function dictationState(n,state){
  if(["idle","recording","transcribing","held"].indexOf(state)<0)return;
  if(n===0)held=state==="held";
  var c=draft;if(!c||(n!==0&&n!==c.n))return;
  // A state for no comment in particular does not end this field's own dictation.
  if(n===0&&(c.dict==="recording"||c.dict==="transcribing"))return;
  micState(c,state);}
function dictated(n,outcome,text){
  var c=draft;if(!c||c.n!==n||c.busy)return;
  micState(c,held?"held":"idle");
  text=typeof text==="string"?text.replace(/^\s+|\s+$/g,""):"";
  if(outcome==="text"&&text){
    var was=c.field.value;
    c.field.value=(was+(was&&!/\s$/.test(was)?" ":"")+text).slice(0,2000);
    grow(c.field);c.button.disabled=false;
    if(/ is-failed/.test(c.node.className))settle(c,"","");
    try{c.field.focus({preventScroll:true});c.field.setSelectionRange(c.field.value.length,c.field.value.length);}
    catch(err){}
  }
  // Add was pressed while the words were on their way: they go with it. A
  // dictation that failed sends nothing; the field stays as it is.
  if(c.queued){c.queued=false;if(outcome==="text"||outcome==="empty")send(c);}}
function grow(field){
  field.style.height="28px";field.style.height=Math.min(120,field.scrollHeight)+"px";}
function settle(c,note,cls){
  c.node.className=c.node.className.replace(/ is-(busy|failed|sent)/g,"")+(cls?" "+cls:"");
  c.note.textContent=note||"";c.note.hidden=!note;}
function send(c){
  if(c.busy)return;
  if(c.dict==="recording"||c.dict==="transcribing"){
    // The comment waits for the words still being spoken or written down.
    if(!c.queued){c.queued=true;if(c.dict==="recording")post({type:"dodaios-node-dictate",n:c.n,mode:"stop"});}
    return;}
  var text=c.field.value.replace(/^\s+|\s+$/g,"");
  if(!text)return;
  c.busy=true;c.field.disabled=true;c.button.disabled=true;settle(c,"","is-busy");
  if(c.mic)c.mic.disabled=true;
  byNumber[c.n]=c;
  post({type:"dodaios-node-comment",n:c.n,text:text.slice(0,2000),quote:c.quote,where:c.where});}
function open(e){
  var el=carrier(e.target),x=e.pageX,y=e.pageY,kept=draft&&!draft.busy?draft.field.value:"";
  if(draft&&draft.busy)return;
  // The field moves to the new place with what it holds, and with a
  // dictation that still runs for it.
  var keptDict=draft?draft.dict:(held?"held":"idle"),keptQueue=!!(draft&&draft.queued);
  if(el)el=narrow(el,e.clientX,e.clientY);
  dropDraft(true);
  var c={n:sent+1,busy:false,quote:el?textOf(el,240):"",where:el?whereOf(el):""};
  c.node=d.createElement("div");c.node.className="nc";c.node.setAttribute("data-n",String(c.n));
  var pin=d.createElement("span");pin.className="nc-pin";pin.textContent=String(c.n);c.pin=pin;
  var box=d.createElement("div");box.className="nc-box";
  var body=d.createElement("div");body.style.flex="1";body.style.minWidth="0";
  c.field=d.createElement("textarea");c.field.rows=1;c.field.maxLength=2000;
  c.field.placeholder=labels.placeholder;c.field.setAttribute("aria-label",labels.placeholder);
  c.field.style.display="block";c.field.style.width="100%";c.field.value=kept;
  c.note=d.createElement("span");c.note.className="nc-note";c.note.hidden=true;
  c.note.setAttribute("role","status");
  c.button=d.createElement("button");c.button.type="button";c.button.className="nc-send";
  c.button.setAttribute("aria-label",labels.add);c.button.title=labels.add;c.button.disabled=!kept;
  icon(c.button,TICK);
  c.mic=d.createElement("button");c.mic.type="button";c.mic.className="nc-mic";
  c.mic.setAttribute("data-node-dictate","");c.queued=keptQueue;micState(c,keptDict||"idle");
  body.appendChild(c.field);body.appendChild(c.note);box.appendChild(body);box.appendChild(c.mic);
  box.appendChild(c.button);
  c.node.appendChild(pin);c.node.appendChild(box);
  c.node.style.left=x+"px";c.node.style.top=y+"px";
  var room=(window.innerWidth||root.clientWidth)-(x-(window.pageXOffset||0));
  if(room<400&&x>room)c.node.className+=" nc-left";
  ensureLayer().appendChild(c.node);
  c.field.addEventListener("input",function(){
    grow(c.field);c.button.disabled=!c.field.value.replace(/\s+/g,"");
    if(/ is-failed/.test(c.node.className))settle(c,"","");});
  c.field.addEventListener("keydown",function(k){
    if(k.key==="Enter"&&!k.shiftKey&&!k.isComposing){k.preventDefault();send(c);}
    else if(k.key==="Escape"){k.preventDefault();dropDraft();}});
  c.button.addEventListener("click",function(){send(c);});
  c.mic.addEventListener("click",function(){dictate(c);});
  draft=c;grow(c.field);
  try{c.field.focus({preventScroll:true});}catch(err){c.field.focus();}}
function remove(c){
  if(c.node.parentNode)c.node.parentNode.removeChild(c.node);
  delete byNumber[c.n];post({type:"dodaios-node-comment-remove",n:c.n});}
function hold(c){
  // The app holds the comment until "Send": it reads as said, with a way back.
  var said=d.createElement("div");said.className="nc-said";said.textContent=c.field.value;
  c.field.parentNode.replaceChild(said,c.field);
  var drop=d.createElement("button");drop.type="button";drop.className="nc-drop";
  drop.setAttribute("aria-label",labels.remove);drop.title=labels.remove;
  icon(drop,CROSS);
  drop.addEventListener("click",function(){if(!c.done)remove(c);});
  c.button.parentNode.replaceChild(drop,c.button);c.button=drop;
  if(c.mic&&c.mic.parentNode)c.mic.parentNode.removeChild(c.mic);c.mic=null;
  c.held=true;c.busy=false;settle(c,labels.pending,"");sent=Math.max(sent,c.n);
  if(draft===c)draft=null;}
function thinking(c){
  // The pin becomes the assistant's speech bubble: three dots while it works
  // the comment in. The node's revision draws the page again, and with it the
  // bubble goes.
  var pin=c.pin;if(!pin)return;
  pin.textContent="";pin.className="nc-pin is-thinking";
  pin.setAttribute("role","img");pin.setAttribute("aria-label",labels.working);pin.title=labels.working;
  for(var i=0;i<3;i++){var dot=d.createElement("span");dot.className="nc-dot";pin.appendChild(dot);}}
function answered(n,state){
  var c=byNumber[n];if(!c)return;
  if(state==="pending"){if(!c.held)hold(c);}
  else if(state==="sent"){
    if(!c.held)hold(c);
    c.done=true;if(c.button.parentNode)c.button.parentNode.removeChild(c.button);
    settle(c,labels.working,"is-sent");delete byNumber[n];
    thinking(c);
  }else if(c.held){settle(c,labels.failed,"is-failed");}
  else{
    c.busy=false;c.field.disabled=false;c.button.disabled=false;settle(c,labels.failed,"is-failed");
    micState(c,held?"held":"idle");
    try{c.field.focus({preventScroll:true});}catch(err){c.field.focus();}
  }}
var field=null,edits={},editCount=0;
function fieldOf(t){
  var el=near(t&&t.nodeType===1?t:t&&t.parentNode,"[data-at]");return el&&!inLayer(el)?el:null;}
function typed(el){
  return String(el.innerText!==undefined?el.innerText:el.textContent||"").replace(/\r/g,"")
    .replace(/\u00a0/g," ").replace(/\n+$/,"");}
function arm(on){
  var all=d.querySelectorAll("[data-at]");
  for(var i=0;i<all.length;i++){
    var el=all[i];
    if(on&&el.getAttribute("data-as")!=="toggle"){
      el.setAttribute("contenteditable","plaintext-only");
      if(el.contentEditable!=="plaintext-only")el.setAttribute("contenteditable","true");
      el.setAttribute("spellcheck","false");
    }else{el.removeAttribute("contenteditable");el.removeAttribute("spellcheck");}
  }}
function caretAt(el,index){
  // Put the caret at a place in the field's plain text; returns its range.
  try{
    var walker=d.createTreeWalker(el,4,null),left=index,node;
    while((node=walker.nextNode())){
      if(left<=node.nodeValue.length){
        var range=d.createRange(),sel=window.getSelection();
        range.setStart(node,left);range.collapse(true);sel.removeAllRanges();sel.addRange(range);
        return range;}
      left-=node.nodeValue.length;
    }
  }catch(e){}
  return null;}
function topOf(range){
  try{var r=range.getClientRects();return r.length?r[0].top:range.getBoundingClientRect().top;}
  catch(e){return null;}}
function begin(el){
  if(field&&field.el===el)return;
  field={el:el,html:el.innerHTML,before:el.hasAttribute("data-src")?el.getAttribute("data-src"):typed(el)};
  if(el.hasAttribute("data-src")){
    // The field shows the value as the spec holds it. The caret goes to the
    // words the reader clicked, when the source has them.
    var sel=window.getSelection(),hint="",was=null;
    if(sel&&sel.anchorNode&&el.contains(sel.anchorNode)&&sel.anchorNode.nodeType===3){
      hint=sel.anchorNode.nodeValue.slice(sel.anchorOffset,sel.anchorOffset+24);
      if(hint.length<6)hint=sel.anchorNode.nodeValue.slice(Math.max(0,sel.anchorOffset-24),sel.anchorOffset);
      if(sel.rangeCount)was=topOf(sel.getRangeAt(0));
    }
    // The source keeps its line breaks for as long as the field holds it, not only
    // while it has the focus: the value is read when the focus has already left,
    // and a field drawn without them hands back its text as one line (WebKit).
    field.space=el.style.whiteSpace;el.style.whiteSpace="pre-wrap";
    el.textContent=field.before;
    var found=hint.replace(/^\s+|\s+$/g,"").length>=4?field.before.indexOf(hint):-1;
    var range=found>=0?caretAt(el,found):null,now=range?topOf(range):null;
    // The words the reader clicked stay under the pointer: the source is
    // longer or shorter than what was drawn, and the page would jump.
    if(was!==null&&now!==null&&isFinite(was)&&isFinite(now)){
      try{window.scrollBy(0,now-was);}catch(e){}
    }
  }}
function revert(f){
  f.el.innerHTML=f.html;if(typeof f.space==="string")f.el.style.whiteSpace=f.space;}
function commit(){
  var f=field;if(!f)return;field=null;
  var value=typed(f.el);
  if(value===f.before){revert(f);return;}
  var id=++editCount;edits[id]=f;f.value=value;
  f.el.className+=" is-saving";
  post({type:"dodaios-node-edit",id:id,path:f.el.getAttribute("data-at"),value:value.slice(0,200000),
    as:f.el.getAttribute("data-as")||"text",refresh:f.el.hasAttribute("data-refresh")});}
function flip(el){
  var id=++editCount,now=el.getAttribute("data-src")==="true";
  edits[id]={el:el,html:el.innerHTML,before:String(now),value:String(!now)};
  el.className+=" is-saving";
  post({type:"dodaios-node-edit",id:id,path:el.getAttribute("data-at"),value:!now,as:"toggle",refresh:true});}
function edited(id,state){
  var f=edits[id];if(!f)return;delete edits[id];
  f.el.className=f.el.className.replace(/ is-saving/g,"");
  if(state==="saved"){
    if(f.el.hasAttribute("data-src"))f.el.setAttribute("data-src",f.value);
    // The page's own script may follow up (a size that depends on the text,
    // a number to format): it hears this on the field or anywhere above it.
    try{f.el.dispatchEvent(new CustomEvent("node-field-saved",{bubbles:true,detail:{
      path:f.el.getAttribute("data-at"),value:f.value}}));}catch(e){}
  }else{
    revert(f);f.el.className+=" is-failed";
    setTimeout(function(){f.el.className=f.el.className.replace(/ is-failed/g,"");},2400);
  }}
function setMode(next,given,scroll,tap){
  if(given&&typeof given==="object"){
    for(var k in labels){if(typeof given[k]==="string"&&given[k])labels[k]=given[k].slice(0,120);}
  }
  var before=mode;
  mode=next==="comment"||next==="edit"?next:"view";
  if(mode==="view")root.removeAttribute("data-node-mode");
  else root.setAttribute("data-node-mode",mode);
  tapEdit=mode==="view"&&tap===true;
  if(tapEdit)root.setAttribute("data-node-tap-edit","");else root.removeAttribute("data-node-tap-edit");
  if(mode!=="comment"&&draft&&!draft.busy)dropDraft();
  if(mode!=="edit"&&field){var el=field.el;commit();if(el.blur)el.blur();}
  if((mode==="edit")!==(before==="edit"))arm(mode==="edit");
  if(scroll&&typeof scroll==="object"){
    var h=typeof scroll.hash==="string"?scroll.hash:"";
    if(/^#[\w-]{1,39}$/.test(h)&&location.hash!==h){
      try{location.hash=h;lastHash=h;}catch(e){}
    }
    if(isFinite(scroll.x)&&isFinite(scroll.y)){
      try{window.scrollTo(Number(scroll.x),Number(scroll.y));}catch(e){}
    }
  }}
function guard(e){
  if(inLayer(e.target))return;
  if(mode==="comment"){
    e.stopPropagation();
    if(e.type==="click"){e.preventDefault();open(e);}
    return;
  }
  if(mode!=="edit")return;
  var el=fieldOf(e.target);if(!el)return;
  // The click belongs to the field: the page's own controls do not hear it.
  e.stopPropagation();
  if(e.type==="click"){
    if(near(e.target,"a[href]"))e.preventDefault();
    if(el.getAttribute("data-as")==="toggle"){e.preventDefault();flip(el);}
  }}
["click","dblclick","mousedown","pointerdown","touchstart"].forEach(function(t){
  window.addEventListener(t,guard,true);});
// A click into a marked text opens the node's editor there. The page's own
// controls keep their clicks: a link, a button, a field, a chart, a film.
var TAP_SKIP="a[href],button,input,select,textarea,label,summary,option,video,audio,canvas,svg,iframe,"+
  "[contenteditable],[role=button],[role=link],[role=tab],[role=checkbox],[role=switch],[role=slider],"+
  "[role=menuitem],[data-no-edit]";
function around(x,y){
  // The drawn words right before and after the clicked spot.
  var node=null,off=0,r;
  try{
    if(d.caretRangeFromPoint){r=d.caretRangeFromPoint(x,y);if(r){node=r.startContainer;off=r.startOffset;}}
    else if(d.caretPositionFromPoint){r=d.caretPositionFromPoint(x,y);if(r){node=r.offsetNode;off=r.offset;}}
  }catch(e){}
  if(!node||node.nodeType!==3)return {before:"",after:""};
  var s=node.nodeValue||"";
  return {before:s.slice(Math.max(0,off-40),off).replace(/\s+/g," "),
    after:s.slice(off,off+40).replace(/\s+/g," ")};}
window.addEventListener("click",function(e){
  if(!tapEdit||mode!=="view"||e.defaultPrevented||e.button!==0)return;
  if(e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
  var t=e.target&&e.target.nodeType===1?e.target:e.target&&e.target.parentNode;
  if(!t||t.nodeType!==1||inLayer(t)||near(t,TAP_SKIP))return;
  // The title is renamed from the library, not in the editor.
  var el=near(t,"[data-at]");if(!el||el.getAttribute("data-at")==="@title")return;
  // The end of a drag that selected words is the reader copying, not editing.
  var sel=window.getSelection?window.getSelection():null;
  if(sel&&!sel.isCollapsed&&String(sel).replace(/\s+/g,""))return;
  var at=around(e.clientX,e.clientY);
  post({type:"dodaios-node-edit-here",path:String(el.getAttribute("data-at")||"").slice(0,400),
    before:at.before,after:at.after});
},false);
window.addEventListener("focusin",function(e){
  var el=mode==="edit"?fieldOf(e.target):null;
  if(el&&el.getAttribute("data-as")!=="toggle")begin(el);},true);
window.addEventListener("focusout",function(e){
  if(field&&fieldOf(e.target)===field.el)commit();},true);
["keydown","keyup","keypress"].forEach(function(t){
  window.addEventListener(t,function(e){
    if(mode!=="edit"||!field||fieldOf(e.target)!==field.el)return;
    // Typing is typing: a deck does not turn its slide on an arrow key.
    e.stopPropagation();
    if(t!=="keydown")return;
    var many=field.el.hasAttribute("data-multiline");
    if(e.key==="Escape"){e.preventDefault();var f=field;field=null;revert(f);f.el.blur();}
    else if(e.key==="Enter"&&!e.isComposing&&(!many||e.metaKey||e.ctrlKey)){
      e.preventDefault();field.el.blur();}
  },true);});
var told=0,lastHash=location.hash;
function place(){
  post({type:"dodaios-node-scroll",x:window.pageXOffset||0,y:window.pageYOffset||0,
    hash:String(location.hash||"").slice(0,40)});}
window.addEventListener("scroll",function(){
  var now=Date.now();if(now-told<200)return;told=now;place();},true);
// A page may move its hash without an event (history.replaceState): look.
setInterval(function(){if(location.hash!==lastHash){lastHash=location.hash;place();}},500);
window.addEventListener("message",function(e){
  if(e.source!==up)return;
  var m=e.data;if(!m||typeof m!=="object")return;
  if(m.type==="dodaios-node-mode")setMode(m.mode,m.labels,m.scroll,m.tapEdit);
  else if(m.type==="dodaios-node-comment-state")answered(Number(m.n),m.state);
  else if(m.type==="dodaios-node-edit-state")edited(Number(m.id),m.state);
  else if(m.type==="dodaios-node-dictation-state")dictationState(Number(m.n),m.state);
  else if(m.type==="dodaios-node-dictation-text")dictated(Number(m.n),m.outcome,m.text);});
function ready(){
  post({type:"dodaios-node-ready",node:meta("dodaios-node"),kind:meta("dodaios-node-type")});}
if(d.readyState==="loading"){d.addEventListener("DOMContentLoaded",ready);}else{ready();}
})();
"""

__all__ = [
    "BRIDGE_CSS",
    "BRIDGE_JS",
    "COMMENT_MESSAGE",
    "COMMENT_REMOVE_MESSAGE",
    "COMMENT_STATE_MESSAGE",
    "DICTATE_MESSAGE",
    "DICTATION_STATE_MESSAGE",
    "DICTATION_TEXT_MESSAGE",
    "EDIT_HERE_MESSAGE",
    "EDIT_MESSAGE",
    "EDIT_STATE_MESSAGE",
    "MAX_EDIT_CHARS",
    "SCROLL_MESSAGE",
    "TITLE_PATH",
    "MAX_COMMENT_CHARS",
    "MAX_HINT_CHARS",
    "MAX_QUOTE_CHARS",
    "MAX_WHERE_CHARS",
    "MODE_MESSAGE",
    "READY_MESSAGE",
]
