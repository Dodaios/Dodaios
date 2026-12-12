const $ = id => document.getElementById(id);
const world = $("world"), enter = $("enter");
let labels, agents = [], camera, tour, drag, ready = false, previous = "";
const sent = new Set();
const post = (path, data) => fetch(path, {method: "POST", body: JSON.stringify(data)});
function element(tag, text, parent) {
  const item = document.createElement(tag);
  item.textContent = text;
  parent.append(item);
  return item;
}

// A run of equally colored pixels becomes one solid extrusion in Unreal.
async function icon(mark) {
  if (sent.has(mark)) return;
  sent.add(mark);
  const ctx = document.createElement("canvas").getContext("2d");
  if (mark) {
    const image = new Image();
    image.src = "mark/" + mark;
    await image.decode();
    ctx.drawImage(image, 0, 0, 96, 96);
  } else {
    ctx.fillStyle = "white";
    ctx.font = "bold 84px sans-serif";
    ctx.fillText("D", 16, 79);
  }
  const pixels = ctx.getImageData(0, 0, 96, 96).data;
  const rows = [];
  for (let y = 0; y < 96; y++) {
    let last = -1, start = 0;
    for (let x = 0; x <= 96; x++) {
      const i = 4 * (y * 96 + x);
      const color = x === 96 || pixels[i+3] < 100 ? -1 :
        ((pixels[i] & 248) << 16) + ((pixels[i+1] & 248) << 8) + (pixels[i+2] & 248);
      if (color !== last) {
        if (last >= 0) rows.push([start, y, x-start, last]);
        last = color;
        start = x;
      }
    }
  }
  const response = await post("icon", {mark, rows});
  if (!response.ok) sent.delete(mark);
}

function draw() {
  const nav = document.querySelector("nav"), panel = document.querySelector("aside");
  nav.replaceChildren();
  agents.forEach((agent, index) => {
    const button = element("button", "", nav);
    if (agent.mark) element("img", "", button).src = "mark/" + agent.mark;
    else element("strong", "D", button);
    const name = element("span", agent.runner.replace(/-cli$/, "") || labels.agent, button);
    element("small", "0" + (index + 1) + " · " + labels[agent.state], name);
    button.title = agent.title;
    button.classList.toggle("on", index === camera.focus);
    button.onclick = () => { stopTour(); select(index); };
  });
  const a = agents[camera.focus];
  panel.hidden = !a;
  panel.replaceChildren();
  if (!a) return;
  element("small", "0" + (camera.focus + 1) + " / " + labels[a.state], panel);
  element("h2", a.title || a.runner, panel);
  if (a.tool) {
    element("small", labels.last, panel);
    element("p", a.tool, panel);
  }
  if (a.children.length) {
    element("small", labels.team, panel);
    for (const child of a.children) element("p", child, panel);
  }
  if (a.messages?.length) {
    element("small", labels.messages, panel);
    for (const [sender, status] of a.messages)
      element("p", sender + " → " + a.runner + " " + ({queued:"◷", delivered:"✓", failed:"×"}[status] || ""), panel);
  }
  if (a.files.length) {
    element("small", labels.files + " · " + a.files.length, panel);
    for (const [file, tool] of a.files) element("code", file, panel).title = tool;
  }
}

function select(focus) {
  camera = focus < 0 ? {focus, yaw:0, pitch:42, distance:2450} :
    {focus, yaw:-14, pitch:10, distance:587};
  post("camera", camera);
  draw();
}
function stopTour() {
  clearInterval(tour);
  tour = null;
  $("tour").classList.remove("on");
}
$("tour").onclick = () => {
  if (tour) return stopTour();
  $("tour").classList.add("on");
  tour = setInterval(() => {
    if (agents.length) select(camera.focus + 1 >= agents.length ? -1 : camera.focus + 1);
  }, 14000);
};
$("overview").onclick = () => { stopTour(); select(-1); };
$("full").onclick = () => document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen();
$("hide").onclick = $("restore").onclick = () => {
  $("restore").hidden = !document.body.classList.toggle("quiet");
};
window.onkeydown = e => {
  if (!camera || enter.disabled) return;
  if (e.key.toLowerCase() === "h") $("hide").click();
  if (/^[0-6]$/.test(e.key) && Number(e.key) <= agents.length) {
    stopTour();
    select(Number(e.key)-1);
  }
};
let pending;
function move() {
  if (pending) return;
  pending = setTimeout(() => { pending = null; post("camera", camera); }, 40);
}
world.onpointerdown = e => {
  stopTour();
  drag = e;
  world.start = e;
  world.setPointerCapture(e.pointerId);
};
world.onpointermove = e => {
  if (!drag) return;
  camera.yaw += (e.clientX-drag.clientX)*.27;
  camera.pitch = Math.min(80, Math.max(2, camera.pitch+(e.clientY-drag.clientY)*.18));
  drag = e;
  move();
};
// Project desk centers through the same horizontal field of view as the game camera.
world.onpointerup = e => {
  if (!world.start || camera.focus !== -1 ||
      Math.hypot(e.clientX-world.start.clientX, e.clientY-world.start.clientY) > 5) return;
  const yaw = camera.yaw*Math.PI/180, pitch = camera.pitch*Math.PI/180;
  const scale = Math.max(innerWidth, innerHeight*16/9)/(2*Math.tan(31*Math.PI/180));
  let best = 1, hit = -1;
  agents.forEach((agent, i) => {
    const row = Math.floor(i/3), y = [0,-766,766][i%3];
    const x = 790*row + (y ? 105 : 0) - 360, z = 80*row + 25;
    const axis = x*Math.cos(yaw) + y*Math.sin(yaw);
    const k = scale/(camera.distance + axis*Math.cos(pitch) - z*Math.sin(pitch));
    const u = innerWidth/2 + k*(y*Math.cos(yaw) - x*Math.sin(yaw));
    const v = innerHeight/2 - k*(axis*Math.sin(pitch) + z*Math.cos(pitch));
    const d = Math.hypot(u-e.clientX, v-e.clientY)/(k*345);
    if (d < best) { best = d; hit = i; }
  });
  if (hit >= 0) select(hit);
};
world.onlostpointercapture = () => { drag = null; };
world.onwheel = e => {
  stopTour();
  camera.distance = Math.min(3300, Math.max(290, camera.distance*Math.exp(e.deltaY*.001)));
  move();
};
enter.onclick = () => {
  select(camera.focus);
  $("gate").style.opacity = 0;
  setTimeout(() => $("gate").hidden = true, 850);
};
async function poll() {
  try {
    const state = await (await fetch("state")).json();
    labels = state.labels;
    camera ??= state.camera;
    document.documentElement.lang = state.locale;
    for (const id of ["overview","full","tour","hide","hint"]) $(id).textContent = labels[id];
    $("status").textContent = labels[state.status];
    agents = state.agents;
    await Promise.all(agents.map(a => icon(a.mark)));
    if (previous !== JSON.stringify(agents)) {
      previous = JSON.stringify(agents);
      draw();
    }
    if (world.naturalWidth && !world.firstFrame) world.firstFrame = Date.now();
    ready = Boolean(world.firstFrame && Date.now() - world.firstFrame > 2600);
    enter.disabled = !ready;
    enter.textContent = ready ? labels.enter + "  →" : (labels[state.stage] || labels.loading) + "  ···";
  } catch (error) {
    console.error(error);
    if (labels) $("status").textContent = enter.textContent = labels.offline;
  } finally { setTimeout(poll, ready ? 2000 : 700); }
}
poll();

