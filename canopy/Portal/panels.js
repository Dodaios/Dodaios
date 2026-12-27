import { icon } from "./interface.js";
export const ids = ["west", "race", "loft", "mesa"];
export const resolutions = ["4k", "1440", "1080"];
export const qualityName = { "4k": "4K UHD", 1440: "1440p", 1080: "1080p" };
export const profiles = ["eco", "balanced", "ultra", "cinematic"];
export const languageNames = {
  en: "English",
  de: "Deutsch",
  es: "Español",
  pt: "Português",
  zh: "中文",
};
export const stations = [
  "home",
  "map",
  "player",
  "atrium",
  "walk",
  "model",
  "nozzle",
  "bay0",
  "bay1",
  "bay2",
  "output",
  "print",
  "proofing",
  "plotter",
  "edition",
  "garden",
  "library",
  "history",
  "review",
  "line",
  "kestrel",
  "ride",
  "tram",
  "ferry",
  "neighbors",
  "grove",
];
export function viewsFor(map) {
  // On the first map the generic ride follows the same courier as walk.
  return stations.filter((k) =>
    map === 0 ? k !== "ride" : !["tram", "ferry", "neighbors", "grove"].includes(k),
  );
}
export function safe(value) {
  return String(value ?? "").replace(
    /[<>"'&]/g,
    (c) => ({ "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;", "&": "&amp;" })[c],
  );
}
export function localTime(t) {
  const n = Math.floor((Number(t) || 0) * 60) % 1440;
  return String(Math.floor(n / 60)).padStart(2, "0") + ":" + String(n % 60).padStart(2, "0");
}
function number(n) {
  return Number(n || 0).toLocaleString(globalThis.document?.documentElement?.lang || "en");
}
export function cameraName(key, map, t) {
  if (/^bay[0-2]$/.test(key)) return t("bay") + " 0" + (Number(key.at(-1)) + 1);
  return t(key === "ride" ? "ride" + map : key === "edition" ? "pressOutput" : key);
}
// Public IDs are opaque. A shared project, label or position never establishes
// a relationship. Keep the parent seat for every member, coordinator first.
export function teamAt(actors, selected) {
  const indices = new Map(),
    parents = new Map(),
    team = new Map();
  for (const [seat, actor] of actors.slice(0, 38).entries()) {
    const id = actor?.id;
    if (typeof id === "string" && id.trim()) indices.set(id, indices.has(id) ? -1 : seat);
  }
  for (const seat of indices.values()) {
    if (seat < 0) continue;
    const actor = actors[seat],
      parent = indices.get(actor.parent_id);
    if (parent === undefined || parent < 0) continue;
    if (actor.thread && actors[parent].thread && actor.thread !== actors[parent].thread) continue;
    parents.set(seat, parent);
  }
  let head = selected;
  const seen = new Set();
  while (parents.has(head)) {
    if (seen.has(head)) return team;
    seen.add(head);
    head = parents.get(head);
  }
  if (!Number.isInteger(head) || head < 0 || !actors[head] || indices.get(actors[head].id) !== head)
    return team;
  team.set(head, -1);
  for (const parent of team.keys()) {
    for (const [child, owner] of parents) if (owner === parent) team.set(child, parent);
  }
  if (team.size < 2) team.clear();
  return team;
}

export function projectedTeam(actors, members) {
  if (!Array.isArray(members) || members.length < 2 || members.length > 38) return new Map();
  const requested = new Set(members);
  if (requested.size !== members.length) return new Map();
  const team = teamAt(actors, members[0]);
  if (
    team.get(members[0]) !== -1 ||
    members.slice(1).some((i) => !team.has(i) || !requested.has(team.get(i)))
  )
    return new Map();
  return new Map(members.map((i) => [i, team.get(i)]));
}

export function crewAt(actors, i, t, word, chosen = -1, tail = false) {
  const a = actors[i];
  if (!a) return "";
  const label = a.label === "Agent" ? t("agent") : a.label;
  const state = a.state === "running" ? a.activity : a.state;
  const pin = state === "waiting" ? "wait" : state === "error" ? "error" : a.active ? "" : "off";
  return (
    '<button type="button" class="' +
    (chosen === i ? "chosen" : "") +
    '" data-seat="' +
    i +
    '">' +
    '<b class="signal ' +
    pin +
    '"></b><span class="' +
    (tail ? "sub" : "") +
    '"><b>' +
    safe(label) +
    " · " +
    safe(a.project || a.badge) +
    "</b><small>" +
    safe(word(state)) +
    " · " +
    t("seat") +
    " " +
    String(i + 1).padStart(2, "0") +
    '</small></span><span class="faint">' +
    safe(a.badge) +
    "</span></button>"
  );
}

const hr = '<div class="divider"></div>';
const row = (a, b) => '<div class="row"><span>' + safe(a) + "</span><span>" + safe(b) + "</span></div>";
const para = (txt, muted = false) => '<p class="' + (muted ? "fine" : "") + '">' + safe(txt) + "</p>";
const h = (title) => "<h3>" + safe(title) + "</h3>";
function graphics(status, t) {
  if (!status.profiles) return "";
  const cards = profiles.map((key) => {
    const [mode, fps] = status.profiles[key];
    const active = status.graphics === key;
    const output = active ? status.quality : mode;
    const limit = active ? (status.eco ? 30 : 60) : fps;
    return (
      '<button data-preset="' +
      key +
      '" aria-pressed="' +
      active +
      '">' +
      "<b>" +
      safe(t("profile_" + key)) +
      "</b><small>" +
      safe(qualityName[output]) +
      " · " +
      safe(limit) +
      " " +
      safe(t("fps")) +
      "</small></button>"
    );
  });
  return (
    h(t("graphics")) +
    '<div class="profiles block">' +
    cards.join("") +
    "</div>" +
    para(t("look_" + status.graphics), true)
  );
}
const select = (items, kind, names, key) =>
  '<div class="choice">' +
  items
    .map(
      (k, i) =>
        "<button data-" +
        kind +
        '="' +
        k +
        '" class="' +
        (String(key) === String(k) ? "chosen" : "") +
        '">' +
        safe(names[i]) +
        "</button>",
    )
    .join("") +
  "</div>";
function button(action, key, name, ico, end = "", chosen = false, sub = "") {
  return (
    "<button data-" +
    action +
    '="' +
    key +
    '" class="' +
    (chosen ? "chosen" : "") +
    '">' +
    icon(ico) +
    "<span><b>" +
    safe(name) +
    "</b>" +
    (sub ? "<small>" + safe(sub) + "</small>" : "") +
    "</span>" +
    (end ? '<span class="faint">' + safe(end) + "</span>" : "") +
    "</button>"
  );
}
const phases = new Set([
  "writing",
  "reading",
  "searching",
  "building",
  "testing",
  "delegating",
  "working",
  "shell",
]);
const outcomes = new Set(["done", "error", "cancelled"]);
export function recentActions(actions, word) {
  if (!Array.isArray(actions)) return "";
  const rows = [];
  for (const item of actions.slice(0, 4)) {
    if (!Array.isArray(item) || item.length !== 3) continue;
    const [stage, result, at] = item;
    if (
      !phases.has(stage) ||
      !outcomes.has(result) ||
      !Number.isSafeInteger(at) ||
      at < 1 ||
      at > 253402214399000
    )
      continue;
    const time = new Date(at);
    const stamp = [time.getHours(), time.getMinutes(), time.getSeconds()]
      .map((v) => String(v).padStart(2, "0"))
      .join(":");
    const symbol = result === "done" ? "✓" : result === "error" ? "×" : "–";
    rows.push(
      '<li class="' +
        result +
        '"><span aria-hidden="true">' +
        symbol +
        "</span><span>" +
        safe(word("op_" + stage)) +
        "</span><span>" +
        safe(word(result)) +
        '</span><time datetime="' +
        time.toISOString() +
        '">' +
        stamp +
        "</time></li>",
    );
  }
  return rows.length
    ? h(word("recent_activity")) + '<ol class="receipts">' + rows.join("") + "</ol>"
    : "";
}

const validAsset = (item) => typeof item?.id === "string" && /^[a-f0-9]{24}$/.test(item.id);
const formatName = (item) =>
  ["obj", "glb", "stl", "png", "jpg", "webp"].includes(item?.format) ? item.format.toUpperCase() : "";
export const workshopFor = (s) => s.workshop || s.stats.workshop || s.status.workshop || {};
const percentOf = (item) =>
  Number.isFinite(item.fraction) ? Math.floor(Math.min(1, Math.max(0, item.fraction)) * 100 + 1e-8) : 0;
export function workshopBadge(workshop, view) {
  const bays = workshop.bays || [];
  const index = view === "nozzle" ? 0 : ["bay0", "bay1", "bay2"].indexOf(view);
  const current = view === "plotter" ? workshop.paper : bays[index];
  if (current) return percentOf(current) + "%";
  const active = bays.filter(Boolean).length + Number(!!workshop.paper);
  return active ? String(active) : "";
}

// Identities never come from projects, file names or previous occupants. A
// lead may retain its ID across turns. Missing receipts cannot link a seat.
export function ownerSeat(item, feed) {
  if (item?.source !== "agent" || !feed.online || !/^[a-f0-9]{20}$/.test(item.owner)) return -1;
  const actors = feed.agents || [];
  const seat = actors.findIndex((a) => a?.id === item.owner);
  if (seat < 0 || seat >= 38 || actors.some((a, i) => i !== seat && a?.id === item.owner)) return -1;
  const receipt = actors[seat].receipt;
  return typeof receipt === "string" && /^[a-f0-9]{20}$/.test(receipt) && receipt === item.receipt
    ? seat
    : -1;
}
function sourceName(item, feed, t, seat = ownerSeat(item, feed)) {
  if (!item) return t("idleBay");
  if (item.source === "example") return t("sample");
  if (item.source === "manual") return t("manual");
  if (item.source === "inbox") return t("inbox");
  if (seat < 0) return t("agent");
  const name = feed.agents[seat].label;
  return (name && name !== "Agent" ? name : t("agent")) + " · " + String(seat + 1).padStart(2, "0");
}
export function resultsFor(list, feed, t) {
  return (Array.isArray(list) ? list : [])
    .filter((obj) => validAsset(obj) && obj.source !== "example")
    .slice(0, 3)
    .map((obj, i) => ({
      id: obj.id,
      label: "0" + (i + 1) + " · " + formatName(obj) + " · " + sourceName(obj, feed, t),
    }));
}

// This projection is also used for live updates. Do not copy opaque tickets,
// paths, prompts, or source text into the panel or its accessibility tree.
export function machines(workshop, feed, t) {
  return ["bay0", "bay1", "bay2", "plotter"].map((view, index) => {
    const paper = index === 3;
    const item = paper ? workshop.paper : workshop.bays?.[index];
    const seat = ownerSeat(item, feed);
    const label = cameraName(view, 0, t);
    const percent = item ? percentOf(item) : 0;
    const layer =
      item &&
      !paper &&
      Number.isInteger(item.layer) &&
      Number.isInteger(item.layers) &&
      item.layers > 0 &&
      item.layer >= 0 &&
      item.layer <= item.layers
        ? t("layer") + " " + item.layer + "/" + item.layers
        : "";
    const source = sourceName(item, feed, t, seat);
    const format = formatName(item);
    const amount = item ? percent + "%" : "—";
    return {
      view,
      label,
      seat,
      paper,
      source,
      format,
      layer,
      amount,
      percent,
      active: !!item,
      summary: [label, source, format, item ? amount : "", layer].filter(Boolean).join(" · "),
    };
  });
}
function machineCard(job, current) {
  return (
    '<button class="machine" data-view="' +
    job.view +
    '" data-live="' +
    job.active +
    '" aria-pressed="' +
    (current === job.view) +
    '" aria-label="' +
    safe(job.summary) +
    '">' +
    '<span class="machine-label">' +
    (job.paper ? icon("print") : safe(job.label)) +
    "</span>" +
    '<span class="medium">' +
    job.format +
    "</span>" +
    '<span class="operator">' +
    safe(job.source) +
    "</span>" +
    '<span class="percent">' +
    job.amount +
    "</span>" +
    '<span class="layers">' +
    safe(job.layer) +
    "</span>" +
    '<span class="gauge" aria-hidden="true"><span style="width:' +
    job.percent +
    '%"></span></span>' +
    "</button>"
  );
}
function queueHeader(title, waiting, done, t) {
  return (
    '<div class="queue-counts">' +
    h(title) +
    "<span>" +
    t("queued") +
    " <b>" +
    number(waiting) +
    "</b></span>" +
    "<span>" +
    t("complete") +
    " <b>" +
    number(done) +
    "</b></span></div>"
  );
}
function uploadButton(action, caption, formats, limit) {
  return (
    '<button data-action="' +
    action +
    '" class="admit">' +
    icon("upload") +
    "<b>" +
    caption +
    '</b><span class="faint">' +
    formats +
    " · " +
    limit +
    "</span></button>"
  );
}

export function panel(id, s, t, word) {
  const g = s.stats,
    f = s.feed,
    actors = f.agents || [],
    hist = f.history || {};
  const selected = Number(g.selected ?? -1),
    who = actors[selected],
    map = Number(g.map ?? 0);
  const act = (k, name, ico, more = "", on = false) => button("action", k, t(name), ico, more, on);
  const drawer = (k, ico, end = "") => button("drawer", k, t(k), ico, end);
  const view = (v, ico = "next") => button("view", v, cameraName(v, map, t), ico, "", v === g.view);
  const toggle = (flag, label, ico, v) => act(flag, label, ico, t(v ? "on" : "off"), v);
  const person = (i) => crewAt(actors, i, t, word, selected);
  if (id === "maps") {
    return (
      ids
        .map(
          (key, i) =>
            '<button data-map="' +
            i +
            '" class="' +
            (map === i ? "chosen" : "") +
            '"><em>0' +
            (i + 1) +
            "</em><span><b>" +
            t(key) +
            "</b><small>" +
            t(key + "Sub") +
            "</small></span>" +
            (map === i ? icon("check") : "") +
            "</button>",
        )
        .join("") +
      hr +
      view("map", "world") +
      drawer("history", "history")
    );
  }
  if (id === "views") {
    return viewsFor(map)
      .map((k) =>
        view(
          k,
          {
            home: "home",
            map: "world",
            model: "cube",
            nozzle: "cells",
            output: "gallery",
            print: "print",
            player: "face",
            walk: "face",
            ride: "tour",
            tram: "tour",
            kestrel: "tour",
            ferry: "tour",
            neighbors: "face",
            grove: "canopy",
          }[k],
        ),
      )
      .join("");
  }
  if (id === "crew") {
    const IDs = actors.map((a, i) => (a ? i : -1)).filter((i) => i >= 0);
    const live = IDs.filter((i) => actors[i].active);
    const archive = IDs.filter((i) => !actors[i].active).sort(
      (a, b) => actors[b].updated_ms - actors[a].updated_ms,
    );
    const parents = new Set(live.map((i) => actors[i].id));
    const branches = live.filter((i) => !parents.has(actors[i].parent_id));
    let body =
      button(
        "action",
        "follow",
        t("follow"),
        "face",
        t(s.follow ? "on" : "off"),
        !!s.follow,
        t("followHint"),
      ) +
      toggle("pins", "showPins", "show", s.pins) +
      drawer("history", "history", number(hist.completed) || "") +
      hr;
    if (!IDs.length) return body + para(t("absent")) + para(t("observe"), true);
    if (live.length) {
      body += h(t("work") + " · " + live.length);
      const used = new Set();
      function descend(i, level) {
        if (used.has(i)) return "";
        used.add(i);
        const row = crewAt(actors, i, t, word, selected, level > 0);
        const kids = live.filter((j) => actors[j].parent_id === actors[i].id);
        return row + kids.map((j) => descend(j, level + 1)).join("");
      }
      body += branches.map((i) => descend(i, 0)).join("") + live.map((i) => descend(i, 0)).join("");
    }
    if (archive.length) body += h(t("recent")) + archive.map(person).join("");
    return body + para(t("record"), true);
  }
  if (id === "agent") {
    const screens =
      button("focus", "trio", t("trio"), "trio", "", g.view === "trio") +
      '<div class="focus-strip">' +
      ["files", "code", "tools"]
        .map((key, index) =>
          button("focus", key, t(key), ["files", "code", "cube"][index], "", g.view === key),
        )
        .join("") +
      "</div>";
    if (!who) return para(t("unoccupied")) + (selected >= 0 ? screens : "") + drawer("crew", "face");
    const crumb = who.excerpt;
    const team = f.online === false ? new Map() : teamAt(actors, g.selected);
    let body =
      h(t("desk") + " " + String(selected + 1).padStart(2, "0")) +
      row(t("agent"), who.label + " · " + who.badge) +
      row(word("project"), who.project || "—") +
      row(word("activity"), word(who.state === "running" ? who.activity : who.state)) +
      row(word("files"), number(who.files) + (who.limited ? " +" : "")) +
      row(word("checks"), "✓ " + number(who.checks_passed) + "    × " + number(who.checks_failed));
    body += screens;
    for (const job of machines(workshopFor(s), f, t)) {
      if (job.seat === selected) body += view(job.view, job.paper ? "print" : "cells");
    }
    if (team.size) body += act("team", "showTeam", "team");
    body += recentActions(who.recent, word);
    if (who.shell)
      body +=
        h(word("terminal")) +
        "<pre>" +
        safe(who.shell) +
        "</pre>" +
        row(word("activity"), word(who.shell_state));
    body += hr + h(word("changes"));
    if (crumb && s.status.extra) {
      body +=
        row(crumb.name, word(crumb.kind === "diff" ? "changes" : "code")) +
        "<pre>" +
        safe(crumb.lines.join("\n")) +
        "</pre>";
      if (crumb.artifact === "html") body += act("presentFile", "showSite", "display");
      if (crumb.artifact === "obj") body += act("presentFile", "showModel", "cube");
    } else body += para(s.status.extra ? t("noSource") : t("noSource2"));
    body += button("focus", "code", t("codeview"), "code") + para(t("evidence"), true);
    const parent = team.get(selected);
    const children = [...team.keys()].filter((seat) => team.get(seat) === selected);
    if (parent >= 0) body += h(t("assignedBy")) + person(parent);
    if (children.length) body += h(t("assignedTo")) + children.map(person).join("");
    return body + hr + drawer("studio", "cube") + drawer("crew", "face");
  }
  if (id === "history") {
    const series = hist.series || [0, 0, 0, 0, 0, 0, 0],
      max = Math.max(1, ...series);
    return (
      view("history", "history") +
      '<div class="block"><div class="large">' +
      number(hist.today) +
      "</div><p>" +
      t("today") +
      " · " +
      t("complete") +
      "</p></div>" +
      '<div class="trend">' +
      series
        .map((n) => '<span style="height:' + (n * 100) / max + '%" title="' + number(n) + '"></span>')
        .join("") +
      "</div>" +
      row(t("days"), number(hist.days)) +
      row(t("complete"), number(hist.completed)) +
      row(t("checks"), number(hist.checks)) +
      row(t("count"), number(hist.files)) +
      para(t("volumes"), true) +
      para(t("histNote"), true) +
      (hist.saved === false ? para(t("sessionOnly")) : "") +
      hr +
      drawer("crew", "face")
    );
  }
  if (id === "sun") {
    return (
      '<div class="block"><div class="large" id="now">' +
      localTime(g.time) +
      "</div>" +
      '<input type="range" min="0" max="23.98" step=".025" id="hour" aria-label="' +
      t("light") +
      '" value="' +
      Number(g.time || 0) +
      '"></div>' +
      [7.6, 12.4, 16.75, 21.5]
        .map((v, i) =>
          button(
            "hour",
            v,
            t(["morning", "noon", "dusk", "night"][i]),
            i === 3 ? "moon" : "sun",
            localTime(v),
          ),
        )
        .join("") +
      hr +
      toggle("cycle", "cycle", "orbit", g.cycle)
    );
  }
  if (id === "studio") {
    const m = s.status.model;
    const stock = (s.status.shelf || []).filter(validAsset);
    const workshop = workshopFor(s);
    const jobs = machines(workshop, f, t);
    const results = (key) =>
      '<div class="' +
      key +
      '">' +
      resultsFor(workshop[key], f, t)
        .map(({ id, label }) =>
          key === "gallery"
            ? button("edition", id, label, "repeat", t("repeatImage"))
            : button("exhibit", id, label, "cube", t("inspect"), m?.id === id),
        )
        .join("") +
      "</div>";
    const bench = m
      ? formatName(m) + " · " + number(m.triangles) + " " + t("triangles")
      : t("sample") + " · Apex 01";
    return (
      '<section class="shop">' +
      queueHeader(t("outbox"), workshop.queued, workshop.completed, t) +
      '<div class="build-plates">' +
      jobs
        .slice(0, 3)
        .map((job) => machineCard(job, g.view))
        .join("") +
      "</div>" +
      uploadButton("load", t("upload"), "GLB · OBJ · STL", "64 MiB") +
      queueHeader(t("images"), workshop.paperQueued, workshop.printed, t) +
      machineCard(jobs[3], g.view) +
      uploadButton("pictures", t("uploadImage"), "PNG · JPG · WebP", "24 MiB") +
      '<div id="admission" role="status" hidden></div>' +
      (workshop.errors > 0
        ? '<p class="failures">' + t("failedJobs") + " · " + number(workshop.errors) + "</p>"
        : "") +
      (typeof workshop.automatic === "boolean"
        ? '<button data-action="automatic" role="switch" aria-checked="' +
          workshop.automatic +
          '">' +
          "<span><b>" +
          t("automatic") +
          "</b><small>" +
          t("automaticNote") +
          "</small></span>" +
          '<span class="lever" aria-hidden="true"></span></button>'
        : "") +
      hr +
      button("view", "model", t("model"), "cube", "", g.view === "model", bench) +
      (m?.fallback ? para(t("fallback"), true) : "") +
      act("reprint", "reprint", "repeat") +
      (m ? act("original", "original", "history") : "") +
      hr +
      view("output", "gallery") +
      results("finished") +
      view("edition", "print") +
      results("gallery") +
      hr +
      h(t("camera")) +
      view("nozzle", "cells") +
      view("print", "print") +
      view("proofing", "face") +
      hr +
      h(t("review")) +
      view("review", "display") +
      act("site", "loadSite", "upload") +
      (s.status.page ? act("clearSite", "dropSite", "history") : "") +
      para(t("siteNote"), true) +
      para(t("uploadNote"), true) +
      (s.status.incoming ? para(t("tray"), true) : "") +
      (stock.length
        ? hr +
          h(t("archive")) +
          stock
            .map((obj) =>
              button(
                "exhibit",
                obj.id,
                formatName(obj) + " · " + number(obj.triangles) + " " + t("triangles"),
                "cube",
                "",
                m?.id === obj.id,
                new Date(obj.when * 1000).toLocaleString(s.lang),
              ),
            )
            .join("")
        : "") +
      "</section>"
    );
  }
  if (id === "config") {
    return (
      graphics(s.status, t) +
      h(t("quality")) +
      '<div class="block">' +
      select(
        resolutions,
        "quality",
        resolutions.map((k) => qualityName[k]),
        s.status.quality,
      ) +
      '<p class="fine">' +
      t("switch") +
      "</p></div>" +
      toggle("meter", "stats", "display", s.meter) +
      toggle("eco", "eco", "canopy", s.status.eco) +
      toggle("detail", "optIn", "code", s.status.extra) +
      para(t("optInText"), true) +
      toggle("pins", "showPins", "show", s.pins) +
      toggle("audio", "music", s.audio ? "sound" : "muted", s.audio) +
      hr +
      h(t("keyboard")) +
      row(t("move"), t("leftDrag") + " / WASD") +
      row(t("rotate"), t("rightDrag") + " / QE") +
      row(t("zoom"), t("scroll")) +
      row(t("focus"), t("click")) +
      row(t("maps"), "1 – 4") +
      row(t("camera"), "←   →") +
      row(t("studio"), "B") +
      row(t("home"), "0") +
      row(t("hide").split(" · ")[0], "H") +
      hr +
      drawer("history", "history") +
      act("leave", "return", "exit")
    );
  }
  if (id === "leave")
    return para(t("confirmExit")) + act("stop", "stop", "exit") + act("dismiss", "cancel", "close");
  return "";
}
