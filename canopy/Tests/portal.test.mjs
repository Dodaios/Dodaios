import assert from "node:assert/strict";
import test from "node:test";
import { readFile } from "node:fs/promises";
import { setTimeout as delay } from "node:timers/promises";
import { JSDOM } from "jsdom";
import { lexicon } from "../Portal/locale.js";
import { still } from "../Portal/video.js";
import { panel, localTime, machines, safe, recentActions, viewsFor } from "../Portal/panels.js";

const page = await readFile(new URL("../Portal/index.html", import.meta.url), "utf8");
const words = JSON.parse(await readFile(new URL("../Portal/words.json", import.meta.url), "utf8"));

test("languages share the same controls and screen vocabulary", () => {
  const keys = Object.keys(lexicon.en).sort();
  for (const [language, catalog] of Object.entries(lexicon)) {
    assert.deepEqual(Object.keys(catalog).sort(), keys);
    assert.deepEqual(Object.keys(words[language]).sort(), Object.keys(words.en).sort());
    assert.ok(Object.values(catalog).every((s) => typeof s === "string" && s.length > 0));
  }
  assert.equal(localTime(15.5), "15:30");
  assert.equal(localTime(0.0167), "00:01");
});

test("recent event rows show localized verified actions only, even when source is hidden", () => {
  const now = 1700000000000;
  const actions = [
    ["writing", "done", now],
    ["testing", "error", now - 1],
    ["reading", "cancelled", now - 2],
    ["shell", "done", now - 3],
  ];
  const t = (k) => lexicon.de[k],
    word = (k) => words.de[k];
  const html = recentActions([...actions, ["reading", "done", now - 4]], word);
  const page = new JSDOM(html).window.document;
  assert.equal(page.querySelectorAll("li").length, 4);
  assert.equal(page.querySelector("time").dateTime, new Date(now).toISOString());
  assert.match(page.querySelector("li.error").textContent, /PrüfungFehler/);
  assert.match(page.querySelector("li.cancelled").textContent, /Datei lesenAbgebrochen/);
  const who = {
    id: "1",
    label: "Agent",
    recent: actions,
    excerpt: { name: "private.ts", lines: ["private"] },
  };
  const selection = panel(
    "agent",
    { feed: { agents: [who] }, stats: { selected: 0 }, status: { extra: false } },
    t,
    word,
  );
  assert.match(selection, /Letzte Vorgänge/);
  assert.ok(!selection.includes("private.ts"));
  for (const rows of [
    null,
    {},
    [["<b>", "done", now]],
    [["writing", "<i>", now]],
    [["shell", "done", -1]],
    [["shell", "done", 1e20]],
  ]) {
    assert.equal(recentActions(rows, word), "");
  }
});

test("project names and edits are plain text in each panel", () => {
  const demo = {
    id: "u",
    label: "Example",
    badge: "15027",
    state: "running",
    project: '<svg onload="bad()">',
    activity: "writing",
    active: true,
    files: 1,
    shell: "run",
    excerpt: { name: "abc.cc", kind: "code", lines: ["<script>alert(1)</script>", "x && y"] },
  };
  const state = { stats: { map: 0, selected: 0 }, feed: { agents: [demo] }, status: { extra: true } };
  const translate = (k) => lexicon.en[k] || k;
  for (const name of ["agent", "crew"]) {
    const html = panel(name, state, translate, (k) => words.en[k]);
    assert.ok(html.includes("&lt;svg"));
    assert.ok(!html.includes("<script>"));
    assert.ok(!html.includes("<svg onload"));
    assert.ok(!html.includes("undefined"));
  }
  state.status.extra = false;
  assert.ok(!panel("agent", state, translate, (k) => words.en[k]).includes("abc.cc"));
  assert.equal(safe('A & "B"'), "A &amp; &quot;B&quot;");
});

test("photo command copies just the decoded stream without rescaling or HUD", async () => {
  const calls = [];
  const video = { videoWidth: 3840, videoHeight: 2160, readyState: 2 };
  const canvas = {
    getContext: () => ({ drawImage: (...args) => calls.push(args) }),
    toBlob(done, type) {
      assert.equal(this.width, 3840);
      assert.equal(this.height, 2160);
      assert.equal(type, "image/png");
      done(new Blob(["decoded-frame"], { type }));
    },
  };
  const doc = {
    createElement(name) {
      assert.equal(name, "canvas");
      return canvas;
    },
  };
  const actual = await still(video, doc);
  assert.deepEqual(calls, [[video, 0, 0, 3840, 2160]]);
  assert.equal(actual.blob.type, "image/png");
  assert.deepEqual([canvas.width, canvas.height], [0, 0]);
  await assert.rejects(still({ ...video, readyState: 0 }, doc));
  await assert.rejects(still({ ...video, videoWidth: 23040 }, doc));
  canvas.toBlob = (done) => done(null);
  await assert.rejects(still(video, doc));
  assert.equal(canvas.height, 0);
});

test("only an eligible selected edit offers a transfer to the related workroom", () => {
  const who = {
    label: "Agent",
    id: "a".repeat(20),
    receipt: "b".repeat(20),
    state: "done",
    badge: "ABCD",
    excerpt: { name: "f.html", at_ms: 101, lines: ["<main>Home</main>"] },
  };
  const state = { stats: { map: 0, selected: 0 }, feed: { agents: [who] }, status: { extra: true } };
  const agent = () =>
    panel(
      "agent",
      state,
      (k) => lexicon.de[k],
      (k) => words.de[k],
    );
  assert.ok(!agent().includes("presentFile"));
  who.excerpt.artifact = "html";
  assert.ok(agent().includes("Seite im Webstudio zeigen"));
  assert.ok(!agent().includes("<main>"));
  who.excerpt.artifact = "obj";
  assert.ok(agent().includes("Modell auf den Prüftisch stellen"));
  state.status.extra = false;
  assert.ok(!agent().includes("presentFile"));
  const views = panel(
    "views",
    state,
    (k) => lexicon.de[k],
    (k) => words.de[k],
  );
  assert.match(views, /Druckausgabe/);
  assert.match(views, /Farbabstimmung/);
});

let launches = 0;
async function shell(context, options = {}) {
  const dom = new JSDOM(page, {
    url: "http://127.0.0.1:7820/?lang=de" + (options.entry ?? "&join=0"),
    pretendToBeVisual: true,
  });
  const window = dom.window,
    document = window.document;
  const by = (id) => document.getElementById(id);
  const fire = (selector) => {
    const button = document.querySelector(selector);
    assert.ok(button, selector);
    button.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
  };
  const writes = [],
    requested = [],
    channels = [];
  const describe = {
    app: "dodaios-canopy",
    token: "test-only",
    version: "0.3.0",
    installed: false,
    phase: "idle",
    phase_game: "idle",
    type: "status",
    total: 556000000,
    quality: "4k",
    extra: true,
    ...options.status,
  };
  class HarnessChannel {
    static OPEN = 1;
    constructor(url) {
      this.url = new URL(url);
      channels.push(this);
      this.readyState = 1;
      if (!options.holdReplacement || channels.length < 3) queueMicrotask(() => this.onopen?.());
    }
    deliver(data) {
      this.onmessage?.({ data: JSON.stringify(data) });
    }
    close() {
      this.readyState = 3;
      this.onclose?.();
    }
    send(value) {
      writes.push(JSON.parse(value));
    }
  }
  let peer;
  class Peer {
    constructor(opts) {
      peer = this;
      assert.deepEqual(opts.iceServers, []);
    }
    async setRemoteDescription(offer) {
      this.remoteDescription = offer;
    }
    async addIceCandidate(value) {
      this.candidate = value;
    }
    async createAnswer() {
      return { sdp: "test", type: "answer" };
    }
    async setLocalDescription(answer) {
      this.localDescription = answer;
    }
    close() {}
  }
  const timer = performance;
  let elapsed = 0;
  const assign = {
    window,
    document,
    location: window.location,
    performance: { now: () => (options.manualClock ? 1000 : timer.now()) + elapsed },
    innerWidth: 1920,
    innerHeight: 1080,
    requestAnimationFrame: window.requestAnimationFrame.bind(window),
    WebSocket: HarnessChannel,
    RTCPeerConnection: Peer,
    MediaStream: class {
      constructor(tracks) {
        this.tracks = tracks;
      }
    },
    fetch: async (path, opts = {}) => {
      requested.push([path, opts]);
      if (path === "/session") return Response.json(describe);
      if (path === "/words.json") {
        if (options.beforeWords) {
          await until(() => channels[0]?.onmessage);
          options.beforeWords(channels[0], describe);
        }
        return Response.json(words);
      }
      assert.equal(opts.headers["X-Canopy-Session"], "test-only");
      if (options.media && /^\/(?:model|image|exhibit|edition)\//.test(path))
        return options.media(path, opts);
      if (path === "/manage/exit" && options.exit) return options.exit(channels.at(-1));
      if (path === "/from-desk") return Response.json({ ok: true, kind: "html" });
      return Response.json({ ok: true });
    },
  };
  for (const [k, v] of Object.entries(assign)) {
    const old = Object.getOwnPropertyDescriptor(globalThis, k);
    Object.defineProperty(globalThis, k, { value: v, configurable: true });
    context.after(() => {
      if (old) Object.defineProperty(globalThis, k, old);
      else delete globalThis[k];
    });
  }
  async function until(f) {
    const limit = timer.now() + 4500;
    while (!f()) {
      if (timer.now() > limit) assert.fail("Player state was never reached");
      await delay(4);
    }
  }
  const pending = new Set();
  // Advance UI-only transitions without depending on wall-clock rendering.
  const real = setTimeout;
  globalThis.setTimeout = (fn, ms, ...a) => {
    options.deadlines?.set(ms, fn);
    const k = real(
      (...args) => {
        pending.delete(k);
        fn(...args);
      },
      ms > 300 && ms <= 1800 ? 1 : ms,
      ...a,
    );
    if (ms > 1800) k.unref?.();
    pending.add(k);
    return k;
  };
  context.after(() => {
    globalThis.setTimeout = real;
    for (const k of pending) clearTimeout(k);
  });
  context.after(() => {
    window.dispatchEvent(new window.Event("pagehide"));
    window.close();
  });
  by("screen").play = async () => {};
  by("screen").requestVideoFrameCallback = (f) => {
    by("screen").frame = f;
    return 1;
  };
  by("screen").cancelVideoFrameCallback = () => {};
  if (options.onplaying) by("screen").requestVideoFrameCallback = undefined;
  await import("../Portal/canopy.js?test=" + ++launches);
  await until(() => writes.length && !by("start").disabled);
  return {
    window,
    document,
    by,
    fire,
    writes,
    requested,
    channels,
    describe,
    until,
    getPeer: () => peer,
    advance: (ms) => (elapsed += ms),
  };
}

for (const entry of ["", "&join=1", "&host=desktop&join=1"]) {
  test("installed campus joins once and reveals only a decoded frame " + entry, async (context) => {
    const { by, channels, until, requested, describe, getPeer } = await shell(context, {
      entry,
      status: { installed: true },
    });
    await until(() => channels.length === 2);
    const [control, video] = channels;
    assert.equal(video.url.pathname, "/screen");
    assert.equal(by("call").hidden, true);
    assert.equal(by("sites").hidden, true);
    assert.equal(by("loading").hidden, false);
    assert.equal(by("hud").hidden, true);
    assert.equal(by("chapter").textContent, lexicon.de.west);
    assert.equal(by("progress").parentElement.hasAttribute("aria-valuenow"), false);
    control.deliver({ ...describe, phase_game: "verifying" });
    assert.equal(by("step").textContent, lexicon.de.check);
    control.deliver({ ...describe, phase_game: "playing" });
    const frame = { type: "stats", map: 0, selected: -1, view: "home", time: 12, pins: [] };
    control.deliver({ ...frame, ready: false, travelTotal: 4, travelLoaded: 2 });
    assert.match(by("step").textContent, /2 \/ 4/);
    control.deliver({ ...frame, ready: true });
    assert.equal(by("entrance").hidden, false);
    assert.equal(by("hud").hidden, true);
    video.deliver({ type: "offer", sdp: "test" });
    await until(() => getPeer()?.ontrack);
    getPeer().ontrack({ track: { kind: "video" } });
    by("screen").frame(300, { width: 3840, height: 2160, presentedFrames: 1 });
    await until(() => by("entrance").hidden && !by("hud").hidden);
    control.deliver({ ...describe, phase_game: "idle" });
    await until(() => !by("call").hidden);
    control.deliver({ ...describe, phase: "installed" });
    assert.equal(channels.length, 2);
    assert.equal(by("sites").hidden, false);
    assert.equal(by("loading").hidden, true);
    assert.ok(!requested.some(([path]) => path.startsWith("/manage/")));
  });
}

test("a missing shader returns to the menu and only a manual retry restarts the renderer", async (context) => {
  const { by, channels, until, requested, describe, fire } = await shell(context, {
    entry: "&join=1",
    status: { installed: true },
  });
  await until(() => channels.length === 2);
  channels[0].deliver({ ...describe, phase_game: "materials" });
  assert.equal(by("hud").hidden, true);
  assert.equal(by("loading").hidden, true);
  assert.equal(by("explain").textContent, lexicon.de.materials);
  assert.equal(by("startText").textContent, lexicon.de.retry);
  assert.ok(!requested.some(([path]) => path.startsWith("/manage/")));
  fire("#start");
  await until(() => channels.length === 3);
  assert.deepEqual(
    requested.filter(([path]) => path.startsWith("/manage/")).map(([p]) => p),
    ["/manage/stop"],
  );
});

for (const [label, entry, status] of [
  ["fresh install", "&join=1", { installed: false }],
  ["repair", "&join=1", { installed: true, phase_game: "damaged" }],
  ["shader error", "&join=1", { installed: true, phase_game: "materials" }],
  ["other window installing", "&join=1", { installed: true, phase: "extracting" }],
  ["download link", "#setupLink", { installed: true, download: true }],
]) {
  test("automatic entry preserves the " + label + " flow", async (context) => {
    const { channels, by, requested, describe } = await shell(context, { entry, status });
    if (status.phase === "extracting") {
      assert.equal(by("loading").hidden, false);
      channels[0].deliver({ ...describe, phase: "installed" });
    }
    assert.equal(by("call").hidden, false);
    assert.equal(channels.length, 1);
    assert.ok(!requested.some(([path]) => path.startsWith("/manage/")));
  });
}

test("isolated shell state from installation through a video frame, navigation and exit", async (context) => {
  const { window, document, by, fire, writes, requested, channels, describe, until, getPeer } =
    await shell(context);
  assert.equal(by("start").disabled, false);
  assert.match(by("startText").textContent, /installieren/);
  assert.equal(channels.length, 1);
  const control = channels[0];
  assert.equal(control.url.pathname, "/control");
  assert.equal(writes[0].value, "de");
  fire('#sites [data-map="1"]');
  assert.equal(document.querySelector('[data-map="1"]').getAttribute("aria-pressed"), "true");
  fire("#start");
  await until(() => requested.at(-1)?.[0] === "/manage/install");
  assert.equal(requested.at(-1)[0], "/manage/install");
  control.deliver({ ...describe, phase: "extracting", progress: 47 });
  assert.equal(by("done").textContent, "47%");
  control.deliver({ ...describe, phase: "installed", installed: true });
  await until(() => channels.length === 2);
  assert.equal(channels.length, 2);
  const video = channels[1];
  assert.equal(video.url.searchParams.get("map"), "1");
  video.deliver({ type: "iceCandidate", candidate: { candidate: "candidate:a" } });
  video.deliver({ type: "offer", sdp: "test" });
  await until(() => writes.some((x) => x.type === "answer"));
  assert.ok(writes.some((x) => x.type === "answer"));
  const peer = getPeer();
  assert.equal(peer.candidate.candidate, "candidate:a");
  peer.ontrack({ track: { kind: "video" } });
  const stat = {
    type: "stats",
    map: 1,
    view: "home",
    ready: true,
    selected: -1,
    time: 16.5,
    speed: 1,
    width: 3840,
    height: 2160,
    ms: 17,
    fps: 59,
    pins: [],
  };
  const agent = {
    id: "one",
    runner: "api",
    label: "Studio",
    project: "Kitchen",
    state: "running",
    active: true,
    activity: "writing",
    badge: "A12",
    files: 1,
  };
  control.deliver(stat);
  control.deliver({ type: "frame", online: true, agents: [agent] });
  by("screen").frame(300, { width: 3840, height: 2160, presentedFrames: 1 });
  await until(() => by("entrance").hidden && !by("hud").hidden);
  assert.equal(by("hud").hidden, false);
  assert.equal(by("entrance").hidden, true);
  assert.equal(by("clock").textContent, "16:30");
  const countBeforeBlur = writes.length;
  window.dispatchEvent(new window.Event("blur"));
  assert.equal(writes.length, countBeforeBlur);
  for (const flag of [true, false]) {
    Object.defineProperty(document, "hidden", { value: flag, configurable: true });
    document.dispatchEvent(new window.Event("visibilitychange"));
    assert.deepEqual(writes.at(-1), { type: "display", value: flag ? "hidden" : "visible" });
  }
  assert.match(by("active").textContent, /1 aktiv/);
  assert.equal(by("region").textContent, "Rain Circuit");
  fire("#people");
  assert.match(by("contents").textContent, /Kitchen/);
  fire('#contents [data-seat="0"]');
  assert.deepEqual(writes.at(-1), { type: "seat", value: 0 });
  control.deliver({ ...stat, selected: 0, view: "seat" });
  fire('[data-focus="code"]');
  assert.deepEqual(writes.at(-1), { type: "code", value: 0 });
  control.deliver({
    type: "frame",
    online: true,
    agents: [
      {
        ...agent,
        id: "e".repeat(20),
        receipt: "f".repeat(20),
        excerpt: {
          name: "site.html",
          at_ms: 109,
          artifact: "html",
          kind: "code",
          lines: ["<main>Selected file</main>"],
        },
      },
    ],
  });
  fire('[data-drawer="agent"]');
  fire('#contents [data-action="presentFile"]');
  await until(() => writes.at(-1)?.type === "view" && writes.at(-1)?.value === "review");
  assert.equal(requested.at(-1)[0], "/from-desk");
  assert.deepEqual(JSON.parse(requested.at(-1)[1].body), {
    agent: "e".repeat(20),
    receipt: "f".repeat(20),
    at_ms: 109,
    kind: "html",
  });
  assert.ok(!requested.at(-1)[1].body.includes("Selected file"));
  control.deliver({ ...stat, selected: -1, view: "review" });
  fire("#pause");
  assert.deepEqual(writes.at(-1), { type: "pause", value: true });
  fire('[data-action="hide"]');
  assert.equal(by("hud").hidden, true);
  fire("#return button");
  assert.equal(by("hud").hidden, false);
  fire('[data-drawer="config"]');
  fire('#contents [data-action="detail"]');
  assert.deepEqual(writes.at(-1), { type: "detail", value: false });
  fire('#contents [data-action="leave"]');
  fire('#contents [data-action="stop"]');
  await until(() => requested.at(-1)?.[0] === "/manage/stop");
  assert.equal(requested.at(-1)[0], "/manage/stop");
  assert.equal(video.readyState, 3);
  assert.equal(by("entrance").hidden, false);
});

const ready = { phase: "installed", installed: true };
const frame = {
  type: "stats",
  selected: -1,
  map: 0,
  view: "home",
  ready: true,
  speed: 1,
  time: 16,
  pins: [],
};

async function districtPlayer(context, onplaying = false, media) {
  const deadlines = new Map();
  const player = await shell(context, {
    status: ready,
    manualClock: true,
    deadlines,
    onplaying,
    media,
  });
  const { window, by, fire, channels, until, getPeer } = player;
  const key = (key) => window.dispatchEvent(new window.KeyboardEvent("keydown", { key }));
  const present = (n, width = 3840) =>
    by("screen").frame(n * 17, { width, height: 2160, presentedFrames: n });
  const control = channels[0];
  fire("#start");
  await until(() => channels.length === 2);
  getPeer().ontrack({ track: { kind: "video" } });
  control.deliver(frame);
  if (onplaying) by("screen").onplaying();
  else present(1);
  await until(() => by("entrance").hidden);
  return { ...player, key, present, control, deadlines };
}

test("ferry helm keeps the camera attached and releases the throttle", async (context) => {
  const { control, window, key, writes } = await districtPlayer(context);
  control.deliver({ ...frame, view: "ferry" });
  key("w");
  key("d");
  for (const value of [2, 3, 4, 1]) {
    key("v");
    assert.deepEqual(writes.at(-1), { type: "helm", value, x: 1, y: 1 });
  }
  for (const key of ["w", "d"]) window.dispatchEvent(new window.KeyboardEvent("keyup", { key }));
  assert.deepEqual(writes.at(-1), { type: "helm", value: 1, x: 0, y: 0 });
  control.deliver(frame);
  const count = writes.length;
  key("v");
  const outside = writes.slice(count);
  assert.ok(outside.some((m) => m.type === "view" && m.value === "player"));
  assert.ok(!outside.some((m) => m.type === "helm"));
});

test("cockpit maps letterboxed touch drags and resets a latched throttle on blur", async (context) => {
  const { control, window, by, writes } = await districtPlayer(context);
  const surface = by("frame");
  surface.getBoundingClientRect = () => ({ left: 80, top: 50, width: 1000, height: 562.5 });
  surface.setPointerCapture = () => {};
  const helm = {
    power: true,
    handle: 0,
    rim: { x: 0.5, y: 0.6 },
    grip: { x: 0.8, y: 0.6 },
    chart: { x: 0.22, y: 0.33 },
    start: { x: 0.16, y: 0.6 },
    pilot: { x: 0.25, y: 0.6 },
    lamp: { x: 0.34, y: 0.6 },
  };
  control.deliver({ ...frame, view: "ferry", ferryView: 2, helm });
  function pointer(type, id, x, y) {
    const event = new window.MouseEvent(type, { clientX: x + 80, clientY: y + 50, bubbles: true });
    Object.defineProperties(event, { pointerId: { value: id }, pointerType: { value: "touch" } });
    surface.dispatchEvent(event);
  }
  for (const [x, y, action] of [
    [220, 186, "chart"],
    [160, 338, "power"],
    [250, 338, "auto"],
    [340, 338, "lights"],
  ]) {
    pointer("pointerdown", 1, x, y);
    pointer("pointerup", 1, x, y);
    assert.deepEqual(writes.at(-1), { type: "helm", value: 2, action });
  }
  pointer("pointerdown", 1, 800, 338);
  pointer("pointerup", 1, 800, 240);
  assert.ok(writes.at(-1).lever && writes.at(-1).y > 0.95);
  pointer("pointerdown", 2, 500, 230);
  pointer("pointermove", 2, 610, 338);
  await new Promise((resolve) => setTimeout(resolve, 130));
  assert.ok(writes.at(-1).x > 0.7 && writes.at(-1).y > 0.95);
  pointer("pointerup", 2, 610, 338);
  assert.equal(writes.at(-1).x, 0);
  window.dispatchEvent(new window.Event("blur"));
  assert.deepEqual(writes.at(-1), { type: "helm", value: 2, x: 0, y: 0 });
  assert.ok(!writes.some((m) => ["pick", "pan"].includes(m.type)));
});

const graphics = {
  graphics: "ultra",
  profiles: { eco: ["1080", 30], balanced: ["1440", 60], ultra: ["4k", 60], cinematic: ["4k", 30] },
  eco: false,
};

test("the title screen selects a profile without starting the game", async (context) => {
  const { by, window, until, requested, channels } = await shell(context, {
    status: { ...ready, ...graphics },
  });
  const picker = by("gateProfile");
  assert.equal(picker.hidden, false);
  assert.equal(picker.value, "ultra");
  assert.equal(picker.options.length, 4);
  picker.dispatchEvent(new window.KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  picker.value = "eco";
  picker.dispatchEvent(new window.Event("change", { bubbles: true }));
  await until(() => requested.at(-1)?.[0] === "/manage/quality?mode=1080&preset=eco");
  await until(() => !by("call").hidden);
  assert.equal(by("options").textContent.trim(), "1080p");
  assert.equal(picker.value, "eco");
  assert.equal(channels.length, 1);
});

test("the selected card shows manual overrides and restores its own defaults", async (context) => {
  const { by, control, fire, describe, requested, until } = await districtPlayer(context);
  control.deliver({ ...describe, ...graphics, quality: "1080", eco: true, phase_game: "playing" });
  fire('[data-drawer="config"]');
  assert.match(by("contents").querySelector('[data-preset="ultra"]').textContent, /1080p · 30 FPS/);
  fire('[data-preset="ultra"]');
  await until(() => requested.at(-1)?.[0] === "/manage/quality?mode=4k&preset=ultra");
});

test("switching between two UHD profiles reopens the player only once", async (context) => {
  const { by, control, fire, describe, requested, channels, until } = await districtPlayer(context);
  control.deliver({ ...describe, ...graphics, phase_game: "playing" });
  fire('[data-drawer="config"]');
  const content = by("contents");
  assert.equal(content.querySelectorAll("[data-preset]").length, 4);
  assert.equal(content.querySelector('[aria-pressed="true"][data-preset]').dataset.preset, "ultra");
  fire('[data-preset="ultra"]');
  assert.equal(channels.length, 2);
  fire('[data-preset="cinematic"]');
  await until(() => channels.length === 3);
  assert.equal(channels[1].readyState, 3);
  assert.deepEqual(
    requested.filter(([p]) => p.startsWith("/manage/quality")).map(([p]) => p),
    ["/manage/quality?mode=4k&preset=cinematic"],
  );
});

const work = {
  id: "c".repeat(24),
  source: "agent",
  format: "obj",
  owner: "a".repeat(20),
  receipt: "b".repeat(20),
  ticket: "d".repeat(20),
  fraction: 0.453,
  layer: 3,
  layers: 12,
};
const maker = {
  id: work.owner,
  receipt: work.receipt,
  label: "Aurora",
  badge: "A1",
  project: "private project",
  excerpt: { name: "private.txt", lines: ["private line"] },
};
function workshop(changes = {}) {
  return {
    revision: 1,
    automatic: true,
    bays: [
      work,
      { ...work, id: "2".repeat(24), format: "glb", source: "manual", fraction: 0.12 },
      { ...work, id: "3".repeat(24), format: "stl", source: "inbox", fraction: 0.999 },
    ],
    paper: { ...work, id: "4".repeat(24), format: "jpg", fraction: 0.32 },
    finished: [],
    gallery: [],
    queued: 7,
    paperQueued: 5,
    completed: 8,
    printed: 9,
    errors: 0,
    ...changes,
  };
}
function selectFiles({ by, window }, input, files) {
  const node = by(input);
  assert.equal(node.multiple, true);
  Object.defineProperty(node, "files", { configurable: true, value: files });
  node.dispatchEvent(new window.Event("change", { bubbles: true }));
}

test("workshop labels use only unambiguous live identities and localized public fields", () => {
  const feed = { online: true, agents: [null, maker] };
  const state = workshop();
  for (const [lang, catalog] of Object.entries(lexicon)) {
    const t = (key) => catalog[key];
    const jobs = machines(state, feed, t);
    assert.deepEqual(
      jobs.map((job) => job.seat),
      [1, -1, -1, 1],
    );
    assert.deepEqual(
      jobs.map((job) => job.amount),
      ["45%", "12%", "99%", "32%"],
    );
    assert.ok(jobs[0].source.includes("Aurora · 02"));
    assert.equal(jobs[1].source, catalog.manual);
    assert.equal(jobs[2].source, catalog.inbox);
    assert.equal(jobs[3].layer, "");
    const report = panel(
      "studio",
      { feed, lang, stats: { workshop: state }, status: {} },
      t,
      (k) => words[lang][k],
    );
    for (const sensitive of [work.owner, work.receipt, work.ticket, work.id, "private", "undefined"])
      assert.equal(report.includes(sensitive), false);
    assert.ok(report.includes(catalog.sample));
    for (const key of ["bay", "images", "automatic", "output", "uploadImage", "reprint"])
      assert.ok(report.includes(catalog[key]));
    for (const stale of [
      { ...feed, online: false },
      { ...feed, agents: [maker, maker] },
      { ...feed, agents: [{ ...maker, receipt: null }] },
      { ...feed, agents: [{ ...maker, receipt: "" }] },
      { ...feed, agents: [{ ...maker, receipt: "e".repeat(20) }] },
      { ...feed, agents: [{ ...maker, id: "9".repeat(20) }] },
    ]) {
      assert.equal(machines(state, stale, t)[0].source, catalog.agent);
    }
  }
});

test("all four machines retain keyboard focus on live telemetry and ignore stale revisions", async (context) => {
  const { by, fire, key, writes, describe, control, document } = await districtPlayer(context);
  const status = { ...describe, phase_game: "playing", extra: false, workshop: workshop() };
  control.deliver(status);
  control.deliver({ type: "frame", online: true, agents: [maker] });
  assert.equal(by("working").textContent, "4");
  assert.equal(by("panel").hidden, true);
  key("b");
  const sheet = by("contents").querySelector('[data-view="plotter"]');
  const first = by("contents").querySelector('[data-view="bay0"]');
  first.focus();
  assert.equal(first.querySelector(".percent").textContent, "45%");
  assert.match(first.textContent, /Aurora/);
  const current = workshop({ revision: 1 });
  current.bays[0] = { ...work, fraction: 0.71, layer: 8 };
  current.paper.fraction = 0.74;
  control.deliver({ ...frame, workshop: current });
  assert.equal(document.activeElement, first);
  assert.equal(first.querySelector(".layers").textContent, "Schicht 8/12");
  assert.equal(first.querySelector(".gauge span").style.width, "71%");
  assert.equal(sheet.querySelector(".percent").textContent, "74%");
  control.deliver({ ...frame, view: "bay0", workshop: current });
  assert.equal(first.getAttribute("aria-pressed"), "true");
  assert.equal(by("working").textContent, "71%");
  control.deliver({ ...frame, view: "plotter", workshop: current });
  assert.equal(by("working").textContent, "74%");
  assert.equal(document.activeElement, first);
  assert.ok(by("contents").querySelector(".queue-counts").textContent.includes("7"));
  for (const value of ["bay0", "bay1", "bay2", "plotter", "output", "edition"]) {
    fire('#contents [data-view="' + value + '"]');
    assert.deepEqual(writes.at(-1), { type: "view", value });
  }
  fire('#contents [data-action="automatic"]');
  assert.deepEqual(writes.at(-1), { type: "automatic", value: false });
  assert.ok(!writes.some((event) => event.type === "detail"));
  control.deliver({
    ...status,
    workshop: workshop({ revision: 2, automatic: false, bays: [null, null, null], paper: null }),
  });
  assert.equal(by("working").hidden, true);
  assert.equal(by("contents").querySelector('[role="switch"]').getAttribute("aria-checked"), "false");
  control.deliver({ ...frame, workshop: current });
  assert.ok(!by("contents").textContent.includes("Aurora"));
  assert.equal(by("contents").querySelectorAll('[data-live="false"]').length, 4);
  key("h");
  control.deliver({ type: "image_error", message: "private" });
  assert.equal(by("hud").hidden, true);
  assert.equal(by("notice").hidden, true);
  assert.equal(by("contents").textContent, "");
  key("h");
  assert.equal(by("panel").hidden, true);
});

test("models and pictures post sequential raw files with authentication, size gates and no name disclosure", async (context) => {
  const calls = [];
  let release;
  const player = await districtPlayer(context, false, (path, opts) => {
    calls.push([path, opts]);
    if (calls.length === 1) return new Promise((resolve) => (release = resolve));
    if (path === "/image/webp") return Response.json({ error: "private diagnostic" }, { status: 422 });
    return Response.json({ id: work.id });
  });
  const { by, fire, control, describe, until, writes, window } = player;
  control.deliver({ ...describe, phase_game: "playing", workshop: workshop() });
  fire('[data-drawer="studio"]');
  const file = (suffix) => new window.File(["test"], "private." + suffix);
  const models = [file("stl"), file("GLB"), file("Obj")];
  selectFiles(player, "upload", models);
  assert.equal(calls.length, 1);
  assert.match(by("admission").textContent, /1\/3/);
  assert.equal(
    by("contents").querySelector('[data-action="pictures"]').getAttribute("aria-disabled"),
    "true",
  );
  fire('#contents [data-view="bay2"]');
  release(Response.json({ id: work.id }));
  await until(() => by("admission").hidden);
  assert.deepEqual(
    calls.map(([path]) => path),
    ["/model/stl", "/model/glb", "/model/obj"],
  );
  assert.deepEqual(writes.at(-1), { type: "view", value: "bay2" });
  assert.match(by("notice").textContent, /3\/3/);
  assert.deepEqual(
    calls.map(([, opts]) => opts.body),
    models,
  );
  const images = [file("png"), file("WEBP"), file("JPEG"), file("jpg")];
  selectFiles(player, "pictures", images);
  await until(() => by("admission").hidden);
  assert.deepEqual(
    calls.slice(3).map(([path]) => path),
    ["/image/png", "/image/webp", "/image/jpg", "/image/jpg"],
  );
  assert.deepEqual(
    calls.slice(3).map(([, opts]) => opts.body),
    images,
  );
  assert.deepEqual(writes.at(-1), { type: "view", value: "plotter" });
  assert.match(by("notice").textContent, /3\/4.*2\/4/);
  assert.ok(by("notice").textContent.includes(lexicon.de.badImage));
  assert.ok(!by("notice").textContent.includes("private"));
  for (const [, opts] of calls) {
    assert.equal(opts.headers["X-Canopy-Session"], "test-only");
    assert.equal(opts.method, "POST");
    assert.equal(opts.credentials, "omit");
    assert.equal(opts.redirect, "error");
    assert.equal(opts.signal.aborted, false);
  }
  selectFiles(player, "upload", [file("png"), { name: "big.stl", size: 64 * 1024 ** 2 + 1 }]);
  assert.ok(by("notice").textContent.includes(lexicon.de.badModel));
  selectFiles(player, "pictures", [file("svg"), { name: "big.jpeg", size: 24 * 1024 ** 2 + 1 }]);
  assert.ok(by("notice").textContent.includes(lexicon.de.badImage));
  assert.equal(calls.length, 7);
});

test("the model bench, gallery and repeat requests use separate paths and keep server errors private", async (context) => {
  let code = 200;
  const player = await districtPlayer(context, false, () =>
    Response.json({ error: "private" }, { status: code }),
  );
  const { by, control, describe, requested, fire, writes, until } = player;
  const picture = { ...work, format: "webp", id: "8".repeat(24) };
  const status = {
    ...describe,
    phase_game: "playing",
    model: work,
    workshop: workshop({
      finished: [work],
      gallery: [picture, { ...picture, id: "not-an-id" }, { ...picture, id: "F".repeat(24) }],
    }),
  };
  control.deliver(status);
  control.deliver({ type: "frame", online: true, agents: [maker] });
  fire('[data-drawer="studio"]');
  assert.equal(by("contents").querySelectorAll("[data-edition]").length, 1);
  assert.match(by("contents").querySelector(".gallery").textContent, /Aurora/);
  control.deliver({ type: "frame", online: false, agents: [] });
  assert.ok(!by("contents").textContent.includes("Aurora"));
  fire("#contents [data-exhibit]");
  await until(() => by("admission").hidden);
  assert.equal(requested.at(-1)[0], "/exhibit/" + work.id);
  assert.deepEqual(writes.at(-1), { type: "view", value: "model" });
  fire('#contents [data-action="reprint"]');
  assert.ok(writes.some((event) => event.type === "reprint" && event.value));
  assert.deepEqual(writes.at(-1), { type: "view", value: "bay0" });
  fire("#contents [data-edition]");
  await until(() => by("admission").hidden);
  assert.equal(requested.at(-1)[0], "/edition/" + picture.id);
  assert.equal(requested.at(-1)[1].body, null);
  assert.deepEqual(writes.at(-1), { type: "view", value: "plotter" });
  const before = writes.length;
  for (const [statusCode, error] of [
    [409, "productionBusy"],
    [429, "productionFull"],
    [503, "storageError"],
  ]) {
    code = statusCode;
    fire("#contents [data-edition]");
    await until(() => by("admission").hidden);
    assert.ok(by("notice").textContent.includes(lexicon.de[error]));
    assert.equal(writes.length, before);
  }
  control.deliver({ type: "image_error", message: "private" });
  assert.equal(by("notice").textContent, lexicon.de.badImage);
  control.deliver({ type: "production_full", message: "private" });
  assert.equal(by("notice").textContent, lexicon.de.productionFull);
  control.deliver({ ...status, model: null });
  fire('#contents [data-action="reprint"]');
  assert.equal(by("notice").textContent, lexicon.de.productionBusy);
  assert.equal(writes.length, before);
  control.deliver({
    ...status,
    model: null,
    workshop: workshop({ revision: 2, bays: [null, null, null] }),
  });
  fire('#contents [data-action="reprint"]');
  assert.deepEqual(writes.at(-1), { type: "view", value: "nozzle" });
});

test("the reprint follows the assigned bay only until the player takes over", async (context) => {
  const { control, describe, fire, writes } = await districtPlayer(context);
  const idle = {
    ...describe,
    phase_game: "playing",
    model: work,
    workshop: workshop({ bays: [null, null, null] }),
  };
  control.deliver(idle);
  fire('[data-drawer="studio"]');
  fire('#contents [data-action="reprint"]');
  assert.deepEqual(writes.at(-1), { type: "reprint", value: true });
  control.deliver({ ...frame, workshop: workshop({ revision: 2, bays: [null, null, work] }) });
  assert.deepEqual(writes.at(-1), { type: "view", value: "bay2" });
  control.deliver({ ...idle, workshop: { ...idle.workshop, revision: 3 } });
  fire('#contents [data-action="reprint"]');
  fire('#contents [data-view="plotter"]');
  control.deliver({ ...frame, workshop: workshop({ revision: 4, bays: [null, work, null] }) });
  assert.deepEqual(writes.at(-1), { type: "view", value: "plotter" });
});

test("leaving the player aborts an in-flight batch before the next body can be submitted", async (context) => {
  let release, posted;
  const player = await districtPlayer(context, false, (path, opts) => {
    posted = opts;
    return new Promise((resolve) => (release = resolve));
  });
  const { fire, requested, writes, window } = player;
  fire('[data-drawer="studio"]');
  selectFiles(
    player,
    "upload",
    ["one", "two"].map((n) => new window.File(["test"], n + ".obj")),
  );
  fire('[data-drawer="config"]');
  fire('#contents [data-action="leave"]');
  fire('#contents [data-action="stop"]');
  assert.ok(posted.signal.aborted);
  const sent = writes.length;
  release(Response.json({ id: work.id }));
  await delay(5);
  assert.equal(requested.filter(([path]) => path === "/model/obj").length, 1);
  assert.equal(writes.length, sent);
});

test("flight controls release held thrust, switch lenses and return input to the campus", async (context) => {
  const { window, control, writes, by, fire } = await districtPlayer(context);
  const flight = {
    stage: 0,
    lens: 0,
    rpm: 0,
    power: 0,
    tilt: 0,
    height: 0,
    speed: 0,
    home: 0,
    bearing: 0,
    fuel: 1,
    heat: 0,
    roll: 0,
    pitch: 0,
    climb: 0,
    heading: 270,
    impact: 0,
  };
  const show = (stage) => control.deliver({ ...frame, view: "kestrel", flight: { ...flight, stage } });
  show(0);
  fire('[data-flight="board"]');
  assert.deepEqual(writes.at(-1), { type: "flight", value: "board" });
  show(3);
  fire('[data-flight="cabin"]');
  assert.equal(writes.at(-1).value, "cabin");
  fire('[data-flight="start"]');
  assert.equal(writes.at(-1).value, "start");
  show(5);
  const tap = (key, code) => window.dispatchEvent(new window.KeyboardEvent("keydown", { key, code }));
  tap("r", "KeyR");
  tap("w", "KeyW");
  assert.deepEqual(writes.at(-1), { type: "flight", value: "keys", mask: 5 });
  window.dispatchEvent(new window.KeyboardEvent("keyup", { key: "w", code: "KeyW" }));
  assert.equal(writes.at(-1).mask, 1);
  window.dispatchEvent(new window.Event("blur"));
  assert.equal(writes.at(-2).mask, 0);
  assert.equal(writes.at(-1).type, "pause");
  show(8);
  fire('[data-flight="reset"]');
  assert.equal(writes.at(-1).value, "reset");
  control.deliver(frame);
  assert.equal(by("flight").hidden, true);
});

test("Redwood transit and the three desk screens target only their current map or selected seat", async (context) => {
  const { control, by, fire, key, writes, describe } = await districtPlayer(context);
  fire("#shot");
  fire('#contents [data-view="kestrel"]');
  assert.deepEqual(writes.at(-1), { type: "view", value: "kestrel" });
  for (const map of [0, 1, 2, 3]) assert.ok(viewsFor(map).includes("kestrel"));
  for (const view of ["tram", "ferry", "neighbors", "grove"]) {
    fire("#shot");
    fire('#contents [data-view="' + view + '"]');
    assert.deepEqual(writes.at(-1), { type: "view", value: view });
    assert.ok(viewsFor(0).includes(view));
    for (const other of [1, 2, 3]) assert.ok(!viewsFor(other).includes(view));
  }
  control.deliver({ ...frame, view: "grove" });
  key("ArrowRight");
  assert.deepEqual(writes.at(-1), { type: "view", value: "home" });
  control.deliver({ ...describe, phase_game: "playing", extra: false, workshop: workshop() });
  control.deliver({ ...frame, selected: 1, view: "seat" });
  control.deliver({ type: "frame", online: true, agents: [null, maker] });
  fire('[data-drawer="agent"]');
  assert.ok(!by("contents").textContent.includes("private.txt"));
  for (const type of ["trio", "files", "tools", "code"]) {
    fire('#contents [data-focus="' + type + '"]');
    assert.deepEqual(writes.at(-1), { type, value: 1 });
    control.deliver({ ...frame, selected: 1, view: type });
    assert.equal(by("shottext").textContent, lexicon.de[type]);
  }
  assert.ok(!writes.some((event) => event.type === "detail"));
  fire('#contents [data-view="bay0"]');
  assert.deepEqual(writes.at(-1), { type: "view", value: "bay0" });
  assert.equal(by("panel").hidden, true);
});

test("district cover starts on selection and waits for two new target presentations", async (context) => {
  const { by, fire, writes, control, present, deadlines } = await districtPlayer(context);
  fire("#location");
  fire('#contents [data-map="1"]');
  const overlay = by("transfer");
  assert.equal(overlay.hidden, false);
  assert.equal(by("transit").textContent, lexicon.de.race);
  assert.equal(overlay.querySelector("small").textContent, lexicon.de.raceSub);
  assert.deepEqual(writes.at(-1), { type: "map", value: 1 });
  control.deliver(frame);
  present(2);
  present(3);
  assert.equal(overlay.hidden, false);
  assert.ok(!deadlines.has(3500));
  // The station may suppress every ready:false packet during travel.
  const target = { ...frame, map: 1 };
  control.deliver(target);
  present(4);
  present(4);
  present(5, 0);
  control.deliver(target);
  assert.equal(overlay.hidden, false);
  present(6);
  assert.equal(overlay.hidden, true);
  assert.equal(by("region").textContent, lexicon.de.race);
  deadlines.get(65000)();
  deadlines.get(3500)();
  assert.equal(by("hud").hidden, false);
});

test("a second viewer can supersede a district which never sent a ready frame", async (context) => {
  const { by, key, writes, control, present, deadlines } = await districtPlayer(context);
  key("2");
  control.deliver({ type: "travel", map: 1 });
  control.deliver({ type: "travel", map: 99 });
  assert.equal(by("transit").textContent, lexicon.de.race);
  control.deliver({ type: "travel", map: 3 });
  control.deliver({ ...frame, map: 1 });
  assert.equal(by("transit").textContent, lexicon.de.mesa);
  assert.equal(by("transfer").hidden, false);
  assert.ok(!deadlines.has(3500));
  control.deliver({ ...frame, map: 3 });
  present(2);
  present(3);
  assert.equal(by("transfer").hidden, true);
  assert.equal(by("region").textContent, lexicon.de.mesa);
  assert.deepEqual(
    writes.filter((w) => w.type === "map"),
    [{ type: "map", value: 1 }],
  );
});

test("a shared renderer can supersede an acknowledged district before its reveal", async (context) => {
  const { by, key, writes, control, present, deadlines, channels } = await districtPlayer(context);
  key("2");
  const other = { ...frame, map: 2 };
  // Stats already in flight cannot override an unacknowledged local command.
  control.deliver(other);
  present(2);
  present(3);
  assert.equal(by("transit").textContent, lexicon.de.race);
  assert.equal(by("transfer").hidden, false);
  assert.ok(!deadlines.has(3500));
  control.deliver({ ...frame, map: 1 });
  present(4);
  const oldTimeout = deadlines.get(65000);
  const oldRetry = deadlines.get(3500);
  control.deliver(other);
  assert.equal(by("transit").textContent, lexicon.de.loft);
  assert.equal(by("transfer").querySelector("small").textContent, lexicon.de.loftSub);
  oldTimeout();
  oldRetry();
  present(5);
  assert.equal(by("transfer").hidden, false);
  control.deliver(other);
  present(6);
  assert.equal(by("transfer").hidden, true);
  assert.equal(by("region").textContent, lexicon.de.loft);
  assert.equal(by("hud").hidden, false);
  assert.equal(channels.length, 2);
  assert.deepEqual(
    writes.filter((w) => w.type === "map"),
    [{ type: "map", value: 1 }],
  );
});

test("a hidden observer resumes on the latest ready district across camera changes", async (context) => {
  const { window, document, by, key, writes, control, present, deadlines } =
    await districtPlayer(context);
  const hide = (hidden) => {
    Object.defineProperty(document, "hidden", { value: hidden, configurable: true });
    document.dispatchEvent(new window.Event("visibilitychange"));
  };
  key("2");
  hide(true);
  control.deliver({ ...frame, map: 1 });
  key("Home");
  control.deliver({ ...frame, map: 3, ready: false });
  hide(false);
  assert.ok(!deadlines.has(3500));
  hide(true);
  control.deliver({ ...frame, map: 3 });
  present(2);
  present(3);
  assert.equal(by("transfer").hidden, false);
  assert.equal(by("transit").textContent, lexicon.de.mesa);
  hide(false);
  present(4);
  assert.equal(by("transfer").hidden, false);
  present(5);
  assert.equal(by("transfer").hidden, true);
  assert.equal(by("region").textContent, lexicon.de.mesa);
  assert.equal(writes.filter((w) => w.type === "map").length, 1);
});

test("a failed studio car restore keeps the selected model and shows a localized retry", async (context) => {
  const { by, fire, writes, control, describe, document } = await districtPlayer(context);
  const model = { format: "obj", triangles: 98 };
  control.deliver({ ...describe, phase_game: "playing", model });
  fire('[data-drawer="studio"]');
  fire('#contents [data-action="original"]');
  assert.ok(writes.some((w) => w.type === "original" && w.value === true));
  control.deliver({ type: "model_error", action: "original", message: "private diagnostic" });
  assert.equal(by("notice").hidden, false);
  assert.equal(by("notice").textContent, lexicon.de.restoreFailed);
  assert.match(by("contents").textContent, /OBJ/);
  assert.ok(document.querySelector('#contents [data-action="original"]'));
  control.deliver({ type: "model_error" });
  assert.equal(by("notice").textContent, lexicon.de.badModel);
});

test("new maps, cameras and visibility invalidate earlier presentation waits", async (context) => {
  const { window, document, by, key, fire, writes, control, present, deadlines, channels } =
    await districtPlayer(context);
  key("2");
  key("2");
  assert.equal(writes.filter((w) => w.type === "map").length, 1);
  control.deliver({ ...frame, map: 1 });
  present(2);
  const expired = [deadlines.get(65000), deadlines.get(3500)];
  key("3");
  const target = { ...frame, map: 2 };
  control.deliver({ ...frame, map: 1 });
  present(3);
  control.deliver(target);
  for (const timeout of expired) timeout();
  assert.equal(by("transit").textContent, lexicon.de.loft);
  present(4);
  control.deliver({ ...target, ready: false });
  present(5);
  control.deliver(target);
  present(6);
  const hiddenTimer = deadlines.get(3500);
  for (const hidden of [true, false]) {
    Object.defineProperty(document, "hidden", { value: hidden, configurable: true });
    document.dispatchEvent(new window.Event("visibilitychange"));
    hiddenTimer();
  }
  present(7);
  assert.equal(by("transfer").hidden, false);
  control.deliver({ type: "frame", online: true, agents: [{ label: "Lead", active: true }] });
  fire("#people");
  fire('#contents [data-seat="0"]');
  assert.deepEqual(writes.at(-1), { type: "seat", value: 0 });
  present(8);
  control.deliver({ ...target, view: "seat", selected: 0 });
  present(9);
  key("Home");
  assert.deepEqual(writes.at(-1), { type: "view", value: "home" });
  present(10);
  control.deliver(target);
  present(11);
  assert.equal(by("transfer").hidden, false);
  present(12);
  assert.equal(by("transfer").hidden, true);
  assert.equal(channels.length, 2);
});

test("a frozen transfer reattaches once under cover and rejects retired video callbacks", async (context) => {
  const { by, key, control, present, deadlines, channels, getPeer } = await districtPlayer(context);
  key("4");
  control.deliver({ ...frame, map: 3 });
  const oldFrame = by("screen").frame;
  const timeout = deadlines.get(3500);
  timeout();
  assert.equal(channels.length, 3);
  assert.equal(channels[1].readyState, 3);
  assert.equal(channels[2].url.searchParams.get("map"), "3");
  getPeer().ontrack({ track: { kind: "video" } });
  present(1);
  timeout();
  oldFrame(400, { width: 3840, presentedFrames: 8 });
  present(2);
  assert.equal(by("transfer").hidden, false);
  present(3);
  assert.equal(by("transfer").hidden, true);
  key("2");
  control.deliver({ ...frame, map: 1 });
  deadlines.get(3500)();
  assert.equal(channels.length, 3);
  assert.equal(by("transfer").hidden, true);
  assert.equal(by("entrance").hidden, false);
  assert.equal(by("explain").textContent, lexicon.de.unsupported);
});

test("legacy presentation fallback cannot dismiss a transfer after reconnect", async (context) => {
  const { by, fire, key, control, deadlines, channels, getPeer, until } = await districtPlayer(
    context,
    true,
  );
  key("2");
  control.deliver({ ...frame, map: 1 });
  const stale = deadlines.get(600);
  control.close();
  assert.equal(by("transfer").hidden, true);
  fire("#start");
  await until(() => channels.length === 4);
  getPeer().ontrack({ track: { kind: "video" } });
  by("screen").onplaying();
  channels[2].deliver({ ...frame, map: 1 });
  await until(() => by("entrance").hidden);
  key("3");
  channels[2].deliver({ ...frame, map: 2 });
  stale();
  assert.equal(by("transfer").hidden, false);
  await until(() => by("transfer").hidden);
  assert.equal(by("hud").hidden, false);
});

async function teamPlayer(context, extra = false) {
  const player = await shell(context, {
    status: { ...ready, extra },
    onplaying: true,
    manualClock: true,
  });
  const { window, by, fire, channels, until, getPeer } = player;
  const control = channels[0];
  const lead = {
    id: "lead",
    label: "Lead",
    badge: "A1",
    state: "running",
    active: true,
    project: "Orchard",
    activity: "delegating",
    thread: "work",
  };
  const agents = [
    lead,
    {
      ...lead,
      id: "build",
      parent_id: "lead",
      label: "Builder",
      activity: "building",
      excerpt: { name: "hidden.ts", lines: ["do not share"] },
    },
    {
      ...lead,
      id: "check",
      parent_id: "build",
      label: '<img src="bad">',
      active: false,
      state: "done",
      activity: "done",
    },
    { ...lead, id: "outside", label: "Elsewhere" },
    null,
    {
      ...lead,
      id: "design",
      parent_id: "lead",
      label: "Review",
      state: "waiting",
      activity: "waiting",
    },
  ];
  const group = {
    ...frame,
    view: "team",
    members: [0, 5, 1, 2],
    pins: [
      [3, 2500, 7000],
      [1, 4600, 5400],
      [2, 7300, 6100],
      [0, 2200, 3300],
      [5, 6000, 2900],
    ],
  };
  Object.defineProperties(by("frame"), {
    clientWidth: { value: 1280 },
    clientHeight: { value: 720 },
    offsetWidth: { value: 1280 },
  });
  Object.defineProperties(window.HTMLButtonElement.prototype, {
    offsetWidth: { get: () => 132 },
    offsetHeight: { get: () => 26 },
  });
  by("frame").getBoundingClientRect = () => ({ left: 0, top: 0, width: 1280, height: 720 });
  by("frame").setPointerCapture = () => {};
  const key = (key) =>
    window.dispatchEvent(new window.KeyboardEvent("keydown", { key, bubbles: true }));
  const feed = (rows = agents, online = true) =>
    control.deliver({ type: "frame", online, agents: rows });
  const select = (seat) => control.deliver({ ...frame, selected: seat, view: "seat" });
  const pins = () => [...by("pins").querySelectorAll("button")].map((b) => Number(b.dataset.seat));
  const links = () => by("teamLinks").getAttribute("d");
  fire("#start");
  await until(() => channels.length === 2);
  getPeer().ontrack({ track: { kind: "video" } });
  by("screen").onplaying();
  select(1);
  feed();
  await until(() => by("entrance").hidden && !by("hud").hidden);
  return { ...player, key, feed, select, control, agents, group, pins, links };
}

test("the web review camera keeps agents behind the displays out of the page", async (context) => {
  const { control, group, pins, links, feed } = await teamPlayer(context);
  const overview = { ...group, view: "home", selected: -1 };
  control.deliver(overview);
  const active = pins();
  assert.ok(active.length > 0);
  control.deliver({ ...overview, view: "review" });
  feed();
  assert.deepEqual(pins(), []);
  assert.equal(links(), "");
  control.deliver(overview);
  assert.deepEqual(pins(), active);
});

test("a delegate can explicitly focus its real team, including a completed nested desk", async (context) => {
  const { by, fire, document, writes, control, feed, select, agents, group, pins, links } =
    await teamPlayer(context);
  fire("#people");
  fire('#contents [data-action="follow"]');
  select(1);
  fire('[data-drawer="agent"]');
  assert.match(by("contents").textContent, /Auftrag von/);
  assert.match(by("contents").textContent, /Delegiert an/);
  assert.ok(!by("contents").textContent.includes("hidden.ts"));
  assert.equal(
    document.querySelector('[data-action="team"]').textContent,
    "Team auf dem Campus zeigen",
  );
  assert.equal(writes.filter((x) => x.type === "team").length, 0);
  fire('#contents [data-action="team"]');
  assert.deepEqual(writes.at(-1), { type: "team", value: 1 });
  assert.ok(by("panel").hidden);
  assert.equal(by("contents").textContent, "");
  assert.equal(document.activeElement, by("stage"));
  control.deliver(group);
  assert.deepEqual(pins(), group.members);
  assert.equal(by("shottext").textContent, "Teamansicht · Orchard");
  assert.ok(by("selection").hidden);
  assert.equal(by("pins").querySelector('[data-team="lead"]').dataset.seat, "0");
  assert.match(by("pins").querySelector('[data-seat="0"]').title, /Koordination/);
  const completed = by("pins").querySelector('[data-seat="2"]');
  assert.ok(completed.querySelector(".signal.done"));
  assert.match(completed.title, /Auftrag von Platz 02/);
  assert.ok(completed.textContent.includes(words.de.done));
  assert.ok(by("pins").querySelector('[data-seat="5"] .signal.wait'));
  assert.equal(by("pins").querySelector("img"), null);
  assert.ok(!by("pins").textContent.includes("do not share"));
  assert.equal(links().match(/M/g).length, 3);
  const original = links();
  control.deliver({ ...group, pins: group.pins.map(([seat, x, y]) => [seat, x + 250, y + 100]) });
  assert.notEqual(links(), original);
  const before = writes.length;
  feed(
    agents.map((a, i) => (i === 1 ? { ...a, active: false, state: "error", activity: "error" } : a)),
  );
  assert.equal(writes.length, before, "follow stopped when the team was selected");
  assert.ok(by("pins").querySelector('[data-seat="1"] .signal.error'));
  fire('#pins [data-seat="2"]');
  assert.deepEqual(writes.at(-1), { type: "seat", value: 2 });
  assert.equal(links(), "");
  select(2);
  assert.deepEqual(pins(), []);
  fire('[data-drawer="agent"]');
  assert.ok(!by("contents").querySelector("img"));
  assert.ok(!by("contents").textContent.includes("hidden.ts"));
});

test("team control follows verified relationships and disappears with the last link", async (context) => {
  const { by, fire, document, writes, feed, agents, select } = await teamPlayer(context);
  fire("#roam");
  assert.ok(by("roam").classList.contains("on"));
  select(0);
  fire('[data-drawer="agent"]');
  const button = () => document.querySelector('#contents [data-action="team"]');
  assert.ok(button());
  for (const actors of [
    [agents[0]],
    [agents[0], agents[3]],
    [
      { ...agents[0], id: "" },
      { ...agents[1], parent_id: "" },
    ],
    [{ label: "One" }, { label: "Two" }],
    [agents[0], { ...agents[1], thread: "other" }],
    [agents[0], agents[1], { ...agents[0] }],
    [{ ...agents[0], parent_id: "build" }, agents[1]],
  ]) {
    feed(actors);
    assert.equal(button(), null);
  }
  feed(agents, false);
  assert.equal(button(), null);
  feed();
  assert.ok(button());
  assert.ok(!writes.some((x) => x.type === "team"));
  fire('#contents [data-action="team"]');
  assert.deepEqual(writes.at(-1), { type: "team", value: 0 });
  assert.ok(!by("roam").classList.contains("on"));
  fire("#shot");
  assert.equal(by("contents").querySelector('[data-view="team"]'), null);
});

test("team labels and links obey HUD controls, camera movement and normal navigation", async (context) => {
  const { window, document, by, fire, writes, control, group, key, pins, links } =
    await teamPlayer(context);
  fire('[data-drawer="agent"]');
  fire('#contents [data-action="team"]');
  control.deliver(group);
  key("h");
  assert.ok(by("hud").hidden);
  assert.deepEqual(pins(), []);
  assert.equal(links(), "");
  key("Escape");
  assert.deepEqual(pins(), group.members);
  fire("#people");
  fire('#contents [data-action="pins"]');
  assert.deepEqual(pins(), []);
  assert.equal(links(), "");
  fire('#contents [data-action="pins"]');
  assert.deepEqual(pins(), group.members);
  key("Escape");
  for (const hidden of [true, false]) {
    Object.defineProperty(document, "hidden", { value: hidden, configurable: true });
    document.dispatchEvent(new window.Event("visibilitychange"));
    assert.deepEqual(pins(), hidden ? [] : group.members);
  }
  by("frame").dispatchEvent(new window.WheelEvent("wheel", { clientX: 640, clientY: 360, deltaY: 20 }));
  assert.equal(writes.at(-1).type, "zoom");
  for (const [type, x] of [
    ["pointerdown", 50],
    ["pointermove", 100],
    ["pointerup", 100],
  ])
    by("frame").dispatchEvent(new window.MouseEvent(type, { clientX: x, clientY: 100 }));
  assert.equal(writes.at(-1).type, "pan");
  assert.equal(links().match(/M/g).length, 3);
  key("ArrowRight");
  assert.deepEqual(writes.at(-1), { type: "view", value: "map" });
  assert.equal(links(), "");
  control.deliver({ ...group, view: "map" });
  assert.deepEqual(pins().sort(), [0, 1, 3, 5]);
  assert.equal(by("pins").querySelector("[data-team]"), null);
  control.deliver(group);
  key("Escape");
  assert.deepEqual(writes.at(-1), { type: "view", value: "home" });
  assert.equal(links(), "");
  control.deliver({ ...group, view: "home" });
  assert.equal(by("shottext").textContent, lexicon.de.home);
  assert.equal(writes.filter((x) => x.type === "team").length, 1);
});

test("malformed, disconnected and outdated team projections cannot label unrelated desks", async (context) => {
  const { by, control, group, feed, agents, pins, links, writes } = await teamPlayer(context);
  for (const members of [
    null,
    undefined,
    {},
    "0,1",
    [],
    [0],
    [0, 0],
    [0, -1],
    [0, 38],
    [0, 1.5],
    [0, "1"],
    [0, true],
    [0, {}],
    [1, 0],
    [0, 4],
    [0, 2],
    [0, 1, 3],
    Array(39).fill(0),
  ]) {
    control.deliver({ ...group, members });
    assert.deepEqual(pins(), []);
    assert.equal(links(), "");
    assert.equal(by("shottext").textContent, lexicon.de.free);
  }
  control.deliver({ ...group, pins: [null, ["0", 400, 400], [0, null, 400], [1, 2800, 6100]] });
  assert.deepEqual(pins(), [1]);
  assert.equal(links(), "");
  control.deliver(group);
  assert.deepEqual(pins(), group.members);
  feed(agents.map((actor, index) => (index === 1 ? { ...actor, id: "other" } : actor)));
  assert.deepEqual(pins(), []);
  assert.equal(links(), "");
  assert.equal(writes.filter((x) => x.type === "team").length, 0);
});

async function followPlayer(context, extra = false) {
  const player = await teamPlayer(context, extra);
  const { control, group, feed, fire, writes, advance } = player;
  const shots = () =>
    writes.filter((m) => ["seat", "hands", "code", "tools", "team", "view"].includes(m.type));
  const seen = () => shots().map((m) => [m.type, m.value]);
  function acknowledge() {
    const last = shots().at(-1);
    if (last.type === "team") control.deliver(group);
    else if (last.type === "view") control.deliver({ ...frame, view: last.value });
    else control.deliver({ ...frame, selected: last.value, view: last.type });
  }
  function start(rows) {
    control.deliver(frame);
    feed(rows);
    fire("#people");
    fire('#contents [data-action="follow"]');
  }
  function after(ms, rows, online = true) {
    advance(ms);
    feed(rows, online);
  }
  return { ...player, start, after, seen, acknowledge };
}

test("follow prioritizes verified transient edits then visits an active check without rushing", async (context) => {
  const { agents, start, after, seen, acknowledge, writes, requested } = await followPlayer(
    context,
    true,
  );
  const now = Date.now();
  const actor = (i) => ({
    ...agents[0],
    activity: "thinking",
    id: String(i).repeat(20),
    receipt: String(i).repeat(20),
  });
  const rows = [
    { ...actor(0), recent: [["writing", "done", now - 90000]] },
    { ...actor(1), activity: "testing" },
    {
      ...actor(2),
      recent: [
        ["writing", "error", now],
        ["writing", "done", now + 60000],
      ],
    },
    { ...actor(3), recent: [["writing", "done", now - 400]] },
  ];
  start(rows);
  assert.deepEqual(seen(), [["seat", 3]]);
  acknowledge();
  rows[3].excerpt = {
    agent_id: rows[3].id,
    at_ms: now - 400,
    kind: "code",
    lines: ["view()"],
    name: "private.html",
    artifact: "html",
  };
  for (let i = 0; i < 9; i++) after(1000, rows);
  assert.equal(seen().length, 1);
  after(1000, rows);
  assert.deepEqual(seen().at(-1), ["code", 3]);
  acknowledge();
  delete rows[3].excerpt;
  rows[2].recent = [["writing", "done", now]];
  after(2200, rows);
  rows[2].recent = Array.from({ length: 4 }, () => ["reading", "done", now]);
  after(8700, rows);
  assert.equal(seen().length, 2);
  after(100, rows);
  assert.deepEqual(seen().at(-1), ["seat", 2]);
  acknowledge();
  after(10000, rows);
  assert.deepEqual(seen().at(-1), ["hands", 2]);
  acknowledge();
  after(11000, rows);
  assert.deepEqual(seen().at(-1), ["seat", 1]);
  acknowledge();
  after(10000, rows);
  assert.deepEqual(seen().at(-1), ["tools", 1]);
  assert.ok(!writes.some((m) => m.type === "detail"));
  assert.ok(!JSON.stringify(writes).includes("private.html"));
  assert.ok(!requested.some(([url]) => url === "/from-desk"));
});

test("follow travels from a signed CAD desk to its physical bay and a completed plinth once", async (context) => {
  const { agents, start, after, seen, control, acknowledge } = await followPlayer(context, true);
  const owner = { ...agents[0], id: "d".repeat(20), receipt: "b".repeat(20), activity: "building" };
  const item = {
    id: "e".repeat(24),
    source: "agent",
    owner: owner.id,
    receipt: owner.receipt,
    ticket: "c".repeat(20),
    format: "glb",
    fraction: 0.1,
  };
  const work = { revision: 1, bays: [null, item, null], gallery: [], finished: [], paper: null };
  start([owner]);
  acknowledge();
  control.deliver({ ...frame, selected: 0, view: "seat", workshop: work });
  after(10100, [owner]);
  assert.deepEqual(seen().at(-1), ["tools", 0]);
  acknowledge();
  after(4500, [owner]);
  assert.deepEqual(seen().at(-1), ["view", "bay1"]);
  acknowledge();
  control.deliver({
    ...frame,
    view: "bay1",
    workshop: { ...work, revision: 2, bays: [null, null, null], finished: [{ ...item, fraction: 1 }] },
  });
  after(7500, [owner]);
  assert.deepEqual(seen().at(-1), ["view", "output"]);
  acknowledge();
  after(5300, [owner]);
  assert.deepEqual(seen().at(-1), ["seat", 0]);
  assert.equal(seen().filter((row) => row[1] === "output").length, 1);
});

test("follow skips a prior occupant's assignment and never points a private desk at CAD", async (context) => {
  const { agents, start, after, seen, control, acknowledge } = await followPlayer(context, false);
  const owner = { ...agents[0], id: "a".repeat(20), receipt: "b".repeat(20), activity: "building" };
  const job = {
    id: "f".repeat(24),
    owner: owner.id,
    receipt: owner.receipt,
    ticket: "9".repeat(20),
    source: "agent",
    format: "glb",
    fraction: 0.12,
  };
  start([owner]);
  acknowledge();
  control.deliver({
    ...frame,
    selected: 0,
    view: "seat",
    workshop: { revision: 1, bays: [{ ...job, receipt: "e".repeat(20) }, null, job] },
  });
  after(10400, [owner]);
  assert.deepEqual(seen().at(-1), ["view", "bay2"]);
  assert.ok(!seen().some((row) => row[0] === "tools"));
  acknowledge();
  control.deliver({
    ...frame,
    view: "bay2",
    workshop: {
      revision: 2,
      bays: [null, null, null],
      paper: { ...job, ticket: "1".repeat(20), format: "png" },
    },
  });
  after(7800, [owner]);
  assert.deepEqual(seen().at(-1), ["view", "plotter"]);
});

test("follow alternates a single desk, rests at home once and resumes on actual work", async (context) => {
  const { agents, start, after, seen, acknowledge, key, writes, by } = await followPlayer(context);
  const one = [{ ...agents[1], activity: "writing" }];
  start(one);
  acknowledge();
  key("h");
  assert.ok(by("hud").hidden);
  after(10500, one);
  acknowledge();
  after(11400, one);
  acknowledge();
  after(10300, one);
  acknowledge();
  assert.deepEqual(seen(), [
    ["seat", 0],
    ["hands", 0],
    ["seat", 0],
    ["hands", 0],
  ]);
  const done = [{ ...one[0], active: false, state: "done", activity: "done" }];
  after(1300, done);
  assert.equal(seen().length, 4);
  after(10100, done);
  assert.deepEqual(seen().at(-1), ["view", "home"]);
  acknowledge();
  after(20000, done);
  after(15000, []);
  assert.equal(seen().length, 5);
  after(1300, [null, one[0]]);
  assert.deepEqual(seen().at(-1), ["seat", 1]);
  acknowledge();
  key("h");
  key("Escape");
  after(30000, one);
  assert.equal(seen().length, 6);
  assert.ok(!writes.some((m) => ["code", "detail", "team"].includes(m.type)));
});

test("follow frames a connected delegation once, returns to the desk, and respects team cooldown", async (context) => {
  const { agents, start, after, seen, acknowledge, pins, links, group, by } =
    await followPlayer(context);
  start(agents);
  assert.deepEqual(seen(), [["seat", 1]]);
  acknowledge();
  after(10000, agents);
  assert.deepEqual(seen().at(-1), ["hands", 1]);
  acknowledge();
  after(11000, agents);
  assert.deepEqual(seen().at(-1), ["team", 1]);
  acknowledge();
  assert.deepEqual(pins(), group.members);
  assert.equal(links().match(/M/g).length, 3);
  assert.equal(by("contents").textContent.includes("hidden.ts"), false);
  after(8800, agents);
  assert.equal(seen().length, 3);
  after(200, agents);
  assert.deepEqual(seen().at(-1), ["seat", 1]);
  assert.equal(links(), "");
  acknowledge();
  after(10500, agents);
  assert.deepEqual(seen().at(-1), ["seat", 0]);
  acknowledge();
  after(10200, agents);
  acknowledge();
  after(11500, agents);
  assert.equal(seen().filter(([key]) => key === "team").length, 1);
  assert.deepEqual(seen().at(-1), ["seat", 3]);
});

test("follow suspends for the document, drawers, pause and offline feed, and stops on manual movement", async (context) => {
  const { agents, start, after, seen, acknowledge, fire, by, document, window, control } =
    await followPlayer(context, true);
  const active = [{ ...agents[0], activity: "building" }];
  start(active);
  acknowledge();
  const desk = { ...frame, selected: 0, view: "seat" };
  control.deliver({ ...desk, paused: true });
  after(12000, active);
  control.deliver(desk);
  Object.defineProperty(document, "hidden", { value: true, configurable: true });
  document.dispatchEvent(new window.Event("visibilitychange"));
  after(22000, active);
  Object.defineProperty(document, "hidden", { value: false, configurable: true });
  document.dispatchEvent(new window.Event("visibilitychange"));
  after(1000, active, false);
  for (const drawer of ["agent", "config", "crew"]) {
    fire('[data-drawer="' + drawer + '"]');
    after(15000, active);
    assert.ok(!by("panel").hidden);
    assert.equal(by("contents").dataset.key, drawer);
    if (drawer === "config") fire('#contents [data-action="detail"]');
    fire('[data-action="dismiss"]');
  }
  assert.deepEqual(seen(), [["seat", 0]]);
  after(1000, active);
  assert.deepEqual(seen().at(-1), ["hands", 0]);
  acknowledge();
  by("frame").dispatchEvent(new window.WheelEvent("wheel", { clientX: 640, clientY: 360, deltaY: 12 }));
  after(16000, active);
  assert.equal(seen().length, 2);
});

test("follow never invents a team or carries close-ups across a replacement turn", async (context) => {
  const { agents, start, after, seen, acknowledge } = await followPlayer(context, true);
  const working = { ...agents[0], receipt: "1".repeat(20), activity: "delegating" };
  const retired = { ...agents[2], parent_id: working.id };
  start([working, retired]);
  acknowledge();
  const replacement = { ...working, receipt: "2".repeat(20) };
  after(10300, [replacement, retired]);
  assert.deepEqual(seen(), [["seat", 0]]);
  after(10500, [replacement, retired]);
  assert.deepEqual(seen().at(-1), ["hands", 0]);
  acknowledge();
  after(11300, [replacement, retired]);
  assert.deepEqual(seen().at(-1), ["seat", 0]);
  assert.ok(!seen().some(([view]) => view === "team"));
});

test("a newer socket status wins over the session fetched before translations", async (context) => {
  const { by, channels } = await shell(context, {
    beforeWords: (control, initial) => control.deliver({ ...initial, ...ready, quality: "1080" }),
  });
  assert.equal(by("startText").textContent, lexicon.de.enter);
  assert.equal(by("options").textContent.trim(), "1080p");
  assert.equal(channels.length, 1);
});

test("a second gate observes a package operation without starting a second player", async (context) => {
  const { by, channels, describe, requested } = await shell(context, {
    status: { phase: "checking", progress: 5 },
  });
  assert.equal(by("done").textContent, "5%");
  assert.equal(by("call").hidden, true);
  channels[0].deliver({ ...describe, ...ready });
  assert.equal(by("call").hidden, false);
  assert.equal(by("startText").textContent, lexicon.de.enter);
  assert.equal(channels.length, 1);
  assert.equal(
    requested.some(([path]) => path.startsWith("/manage/")),
    false,
  );
});

test("an interrupted install reconnects to progress without repeating the request", async (context) => {
  const { by, fire, channels, describe, until, requested } = await shell(context);
  fire("#start");
  await until(() => requested.some(([path]) => path === "/manage/install"));
  Object.assign(describe, { phase: "extracting", progress: 61 });
  channels[0].deliver(describe);
  channels[0].close();
  assert.equal(by("call").hidden, false);
  assert.equal(by("loading").hidden, true);
  assert.equal(by("startText").textContent, lexicon.de.retry);
  assert.equal(by("startLinks").hidden, true);
  fire("#start");
  await until(() => channels.length === 2 && !by("loading").hidden);
  assert.equal(by("done").textContent, "61%");
  channels[0].deliver({ ...describe, ...ready });
  assert.equal(channels.length, 2);
  channels[1].deliver({ ...describe, ...ready });
  await until(() => channels.length === 3);
  assert.equal(channels[2].url.pathname, "/screen");
  assert.equal(requested.filter(([path]) => path === "/manage/install").length, 1);
});

test("retrying a disconnected removal cannot reinstall the package", async (context) => {
  const { by, fire, describe, requested, channels, until } = await shell(context, { status: ready });
  fire("#remove");
  fire("#remove");
  await until(() => requested.some(([path]) => path === "/manage/uninstall"));
  channels[0].deliver({ ...describe, phase: "removing" });
  channels[0].close();
  assert.equal(by("loading").hidden, true);
  Object.assign(describe, { installed: false, phase: "idle" });
  fire("#start");
  await until(() => channels.length === 2 && !by("start").disabled);
  assert.equal(by("startText").textContent, lexicon.de.install);
  assert.equal(by("remove").hidden, true);
  assert.equal(requested.filter(([path]) => path.startsWith("/manage/")).length, 1);
  assert.ok(channels.every(({ url }) => url.pathname === "/control"));
});

test("retry replaces a broken screen and its stale control session exactly once", async (context) => {
  const { by, fire, channels, until, requested } = await shell(context, { status: ready });
  fire("#start");
  await until(() => channels.length === 2);
  channels[1].close();
  assert.equal(by("startText").textContent, lexicon.de.retry);
  assert.equal(channels[0].readyState, 3);
  fire("#start");
  fire("#start");
  await until(() => channels.length === 4);
  assert.deepEqual(
    channels.slice(2).map((c) => c.url.pathname),
    ["/control", "/screen"],
  );
  assert.equal(requested.filter(([path]) => path === "/session").length, 2);
  assert.ok(!requested.some(([path]) => path.startsWith("/manage/")));
});

test("gate quit requires confirmation, handles a closing socket and offers a fresh connection", async (context) => {
  const { by, document, fire, requested, channels, until } = await shell(context, {
    status: ready,
    exit(channel) {
      channel.close();
      return Response.json({ ok: true });
    },
  });
  fire("#quit");
  assert.equal(document.activeElement, by("cancelQuit"));
  assert.equal(by("quitMessage").textContent, lexicon.de.confirmQuit);
  fire("#cancelQuit");
  assert.equal(document.activeElement, by("quit"));
  assert.equal(
    requested.some(([path]) => path === "/manage/exit"),
    false,
  );
  fire("#quit");
  fire("#confirmQuit");
  await until(() => !by("reconnect").hidden);
  assert.equal(by("quitMessage").textContent, lexicon.de.quitDone);
  assert.equal(by("call").hidden, true);
  assert.equal(requested.at(-1)[0], "/manage/exit");
  assert.equal(requested.at(-1)[1].method, "POST");
  assert.equal(
    requested.some(([path]) => path === "/manage/stop"),
    false,
  );
  fire("#reconnect");
  await until(() => channels.length === 2 && !by("start").disabled);
  assert.equal(by("quitPanel").hidden, true);
  assert.ok(channels.every(({ url }) => url.pathname === "/control"));
});

test("a rejected exit keeps the gate open and actionable", async (context) => {
  const { by, fire, channels, until } = await shell(context, {
    exit: () => Response.json({}, { status: 409 }),
  });
  fire("#quit");
  fire("#confirmQuit");
  await until(() => by("quitPanel").hidden);
  assert.equal(by("explain").textContent, lexicon.de.quitBusy);
  assert.equal(by("quit").hidden, false);
  assert.equal(channels[0].readyState, 1);
});

test("only bounded, live prewarm totals appear in the opening view", async (context) => {
  const deadlines = new Map();
  const { by, fire, document, channels, until } = await shell(context, { status: ready, deadlines });
  fire("#start");
  await until(() => channels.length === 2);
  const warm = { ...frame, ready: false, travelTotal: 6, travelLoaded: 2 };
  channels[0].deliver(warm);
  assert.equal(by("step").textContent, lexicon.de.districts + " · 2 / 6");
  for (const bad of [
    { travelLoaded: -1 },
    { travelLoaded: 7 },
    { travelLoaded: 0.1 },
    { travelLoaded: "2" },
    { travelTotal: 11 },
    { travelTotal: 0 },
    { ready: true },
  ]) {
    channels[0].deliver({ ...warm, ...bad });
    assert.ok(!by("step").textContent.includes(lexicon.de.districts));
  }
  const first = deadlines.get(140000);
  Object.defineProperty(document, "hidden", { value: true, configurable: true });
  document.dispatchEvent(new window.Event("visibilitychange"));
  first();
  assert.equal(by("loading").hidden, false);
  Object.defineProperty(document, "hidden", { value: false, configurable: true });
  document.dispatchEvent(new window.Event("visibilitychange"));
  assert.notEqual(deadlines.get(140000), first);
  assert.equal(channels[1].readyState, 1);
});

for (const recovers of [true, false]) {
  test("a missing first frame retries only the stream, recovered=" + recovers, async (context) => {
    const { by, channels, until, requested, getPeer, document, window, advance } = await shell(
      context,
      {
        entry: "&join=1",
        status: ready,
        manualClock: true,
      },
    );
    await until(() => channels.length === 2);
    const [control, original] = channels;
    control.deliver({ ...frame, ready: false });
    advance(30000);
    control.deliver(frame);
    await delay(470);
    assert.equal(channels.length, 2);
    Object.defineProperty(document, "hidden", { value: true, configurable: true });
    document.dispatchEvent(new window.Event("visibilitychange"));
    advance(17000);
    Object.defineProperty(document, "hidden", { value: false, configurable: true });
    document.dispatchEvent(new window.Event("visibilitychange"));
    control.deliver(frame);
    await delay(470);
    assert.equal(channels.length, 2);
    advance(8100);
    control.deliver(frame);
    await until(() => channels.length === 3);
    assert.equal(original.readyState, 3);
    assert.equal(channels[2].url.pathname, "/screen");
    assert.equal(by("hud").hidden, true);
    if (recovers) {
      getPeer().ontrack({ track: { kind: "video" } });
      by("screen").frame(100, { width: 1920, height: 1080, presentedFrames: 1 });
      await until(() => by("entrance").hidden);
      assert.equal(by("hud").hidden, false);
    } else {
      advance(12100);
      control.deliver(frame);
      await until(() => by("explain").textContent === lexicon.de.unsupported);
      assert.equal(by("options").hidden, false);
    }
    assert.equal(control.readyState, 1);
    assert.equal(channels.length, 3);
    assert.ok(requested.every(([path]) => !path.startsWith("/manage/")));
  });
}

test("boarding keeps its viewer until the replacement screen connects", async (context) => {
  const { by, channels, until, getPeer, advance } = await shell(context, {
    status: ready,
    manualClock: true,
    holdReplacement: true,
    entry: "&join=1",
  });
  await until(() => channels.length === 2);
  const [control, original] = channels;
  const boarding = { ...frame, view: "kestrel", flight: { stage: 2, lens: 0, rpm: 0 } };
  const render = () => {
    getPeer().ontrack({ track: { kind: "video" } });
    control.deliver(boarding);
    by("screen").frame(100, { width: 3840, height: 2160, presentedFrames: 1 });
  };
  render();
  await until(() => by("entrance").hidden);
  advance(7600);
  control.deliver(boarding);
  await until(() => channels.length === 3);
  assert.equal(original.readyState, 1);
  channels[2].onopen();
  assert.equal(original.readyState, 3);
  render();
  assert.equal(control.readyState, 1);
  assert.equal(by("transfer").hidden, true);
  assert.equal(by("flight").hidden, false);
});

test("a visible stalled decoder gets one media-only recovery with no extra commands", async (context) => {
  const { by, fire, document, window, channels, until, getPeer, advance, requested } = await shell(
    context,
    {
      status: ready,
      manualClock: true,
    },
  );
  fire("#start");
  await until(() => channels.length === 2);
  const show = () => {
    getPeer().ontrack({ track: { kind: "video" } });
    channels[0].deliver(frame);
    by("screen").frame(100, { width: 3840, height: 2160, presentedFrames: 1 });
  };
  show();
  await until(() => by("entrance").hidden);
  Object.defineProperty(document, "hidden", { value: true, configurable: true });
  document.dispatchEvent(new window.Event("visibilitychange"));
  advance(12000);
  channels[0].deliver(frame);
  await delay(470);
  assert.equal(channels.length, 2);
  Object.defineProperty(document, "hidden", { value: false, configurable: true });
  document.dispatchEvent(new window.Event("visibilitychange"));
  advance(7600);
  channels[0].deliver(frame);
  await until(() => channels.length === 3);
  assert.equal(channels[0].readyState, 1);
  assert.equal(channels[1].readyState, 3);
  assert.equal(channels[2].url.pathname, "/screen");
  assert.equal(by("transfer").hidden, false);
  show();
  assert.equal(by("transfer").hidden, true);
  advance(8500);
  channels[0].deliver(frame);
  await delay(470);
  assert.equal(channels.length, 3);
  assert.ok(requested.every(([p]) => !p.startsWith("/manage/")));
});

test("onplaying fallback remains usable after a long tab switch and a cached page restore", async (context) => {
  const { by, document, fire, window, channels, until, getPeer, advance } = await shell(context, {
    status: ready,
    onplaying: true,
  });
  fire("#start");
  await until(() => channels.length === 2);
  getPeer().ontrack({ track: { kind: "video" } });
  by("screen").onplaying();
  channels[0].deliver(frame);
  await until(() => by("entrance").hidden);
  for (const hidden of [true, false]) {
    Object.defineProperty(document, "hidden", { value: hidden, configurable: true });
    document.dispatchEvent(new window.Event("visibilitychange"));
    advance(31000);
  }
  channels[0].deliver(frame);
  await delay(475);
  assert.equal(by("hud").hidden, false);
  window.dispatchEvent(new window.PageTransitionEvent("pagehide", { persisted: true }));
  assert.ok(channels.every((c) => c.readyState === 3));
  window.dispatchEvent(new window.PageTransitionEvent("pageshow", { persisted: true }));
  await until(() => channels.length === 4);
  assert.deepEqual(
    channels.slice(2).map((c) => c.url.pathname),
    ["/control", "/screen"],
  );
  getPeer().ontrack({ track: { kind: "video" } });
  by("screen").onplaying();
  channels[2].deliver(frame);
  await until(() => by("entrance").hidden);
  assert.equal(by("hud").hidden, false);
});

test("third person moves only the guide and releases held controls", async (context) => {
  const { control, window, key, writes, by, fire } = await districtPlayer(context);
  by("frame").setPointerCapture = () => {};
  Object.defineProperty(by("frame"), "offsetWidth", { value: 1280 });
  for (const map of [0, 1, 2, 3]) assert.ok(viewsFor(map).includes("player"));
  fire("#shot");
  fire('#contents [data-view="player"]');
  assert.deepEqual(writes.at(-1), { type: "view", value: "player" });
  control.deliver({ ...frame, view: "player" });
  key("w");
  key("d");
  key("Shift");
  assert.deepEqual(writes.at(-1), { type: "stride", x: 1, y: 1, value: true });
  key(" ");
  assert.equal(writes.at(-1).type, "jump");
  window.dispatchEvent(new window.Event("blur"));
  assert.deepEqual(writes.at(-1), { type: "stride", x: 0, y: 0, value: false });
  for (const [type, x] of [
    ["pointerdown", 50],
    ["pointermove", 100],
    ["pointerup", 100],
  ])
    by("frame").dispatchEvent(new window.MouseEvent(type, { clientX: x, clientY: 100 }));
  assert.equal(writes.at(-1).type, "orbit");
  key("v");
  assert.deepEqual(writes.at(-1), { type: "view", value: "home" });
  control.deliver(frame);
  key(" ");
  assert.equal(writes.at(-1).type, "pause");
  key("v");
  assert.deepEqual(writes.at(-1), { type: "view", value: "player" });
});

test("third person hides the camera picker until the viewer leaves", async (context) => {
  const { control, document, key, writes, by, fire, advance } = await districtPlayer(context);
  const third = () => document.body.classList.contains("third");
  fire("#shot");
  assert.equal(by("panel").hidden, false);
  key("v");
  assert.ok(third(), "the picker goes with the request, not with its confirmation");
  assert.equal(by("panel").hidden, true);
  control.deliver(frame);
  assert.ok(third(), "stats sent before the request do not bring it back");
  control.deliver({ ...frame, view: "player" });
  const sent = writes.length;
  key("ArrowRight");
  key("ArrowLeft");
  assert.equal(writes.length, sent);
  key("Escape");
  assert.deepEqual(writes.at(-1), { type: "view", value: "home" });
  assert.ok(!third());
  control.deliver({ ...frame, view: "player" });
  assert.ok(!third());
  control.deliver(frame);
  // The arrows never step into it from another camera either.
  for (const view of viewsFor(0)) {
    control.deliver({ ...frame, view });
    if (view === "player") continue;
    key("ArrowRight");
    key("ArrowLeft");
  }
  assert.ok(!writes.slice(sent).some((x) => x.value === "player"));
  control.deliver(frame);
  key("v");
  advance(3000);
  control.deliver(frame);
  assert.ok(!third(), "a request the game never honours expires");
  control.deliver({ ...frame, view: "player" });
  assert.ok(third(), "another viewer can enter it for everyone");
});

test("mouse look needs no button, keeps fast flicks and survives a refused pointer lock", async (context) => {
  const { control, document, window, key, writes, by, fire } = await districtPlayer(context);
  const glass = by("frame");
  let locked = null,
    asked = 0,
    refuse = false;
  Object.defineProperty(document, "pointerLockElement", { get: () => locked });
  document.hasFocus = () => true;
  document.exitPointerLock = () => {
    locked = null;
    document.dispatchEvent(new window.Event("pointerlockchange"));
  };
  glass.requestPointerLock = async () => {
    asked++;
    if (refuse) throw new Error("refused");
    locked = glass;
    document.dispatchEvent(new window.Event("pointerlockchange"));
  };
  const point = (type, x, y = 100, pointerType = "mouse") => {
    const e = new window.MouseEvent(type, { clientX: x, clientY: y, bubbles: true, cancelable: true });
    Object.defineProperty(e, "pointerType", { value: pointerType });
    glass.dispatchEvent(e);
  };
  const orbits = () => writes.filter((x) => x.type === "orbit");
  const settle = () => new Promise((done) => window.setTimeout(done, 80));

  key("v");
  assert.equal(asked, 1, "the key press itself asks for the pointer");
  control.deliver({ ...frame, view: "player" });
  assert.equal(locked, glass, "the confirmation keeps it");
  for (let i = 0; i < 10; i++) {
    const e = new window.MouseEvent("mousemove");
    Object.defineProperties(e, { movementX: { value: 300 }, movementY: { value: -30 } });
    glass.dispatchEvent(e);
  }
  assert.equal(orbits().length, 0, "movement waits for the next frame");
  await settle();
  assert.equal(orbits().length, 2);
  assert.ok(Math.abs(orbits().reduce((sum, e) => sum + e.x, 0) - 2) < 1e-9);
  assert.ok(Math.abs(orbits().reduce((sum, e) => sum + e.y, 0) + 0.2) < 1e-9);

  key("Escape");
  assert.equal(locked, null, "the first Escape frees the pointer");
  assert.ok(document.body.classList.contains("third"));
  point("pointermove", 100);
  point("pointermove", 400);
  await settle();
  assert.equal(orbits().length, 2, "a freed pointer can reach the controls");
  point("pointerdown", 400);
  assert.equal(locked, glass);
  fire('[data-drawer="config"]');
  assert.equal(locked, null, "a drawer needs the pointer");
  key("Escape");
  key("v");
  assert.equal(locked, null);
  control.deliver(frame);

  refuse = true;
  fire("#shot");
  fire('#contents [data-view="player"]');
  assert.equal(asked, 3, "the menu click asks as well");
  control.deliver({ ...frame, view: "player" });
  point("pointermove", 100);
  point("pointermove", 250);
  point("pointerdown", 250);
  point("pointermove", 400);
  await settle();
  const free = orbits().slice(2);
  assert.ok(Math.abs(free.reduce((sum, e) => sum + e.x, 0) - 0.2) < 1e-9);
  key("v");
  point("pointermove", 700);
  await settle();
  assert.deepEqual(writes.at(-1), { type: "view", value: "home" });
});
