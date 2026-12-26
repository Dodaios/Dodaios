// End-to-end integration of the served HTML, the actual player modules, and
// native WebRTC. This uses a synthetic DOM and the isolated studio profile.
// It has no desktop or browser automation privileges.
import assert from "node:assert/strict";
import { readFile, writeFile, realpath, lstat } from "node:fs/promises";
import { execFile } from "node:child_process";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { tmpdir } from "node:os";
import { join, relative, isAbsolute } from "node:path";
import { createHash } from "node:crypto";
import { setTimeout as delay } from "node:timers/promises";
import { JSDOM } from "jsdom";
import wrtc from "@roamhq/wrtc";

const port = Number(process.argv[2]);
if (!Number.isInteger(port) || port < 1024 || port > 65535 || port === 7820)
  throw Error("Use an isolated test port");
const origin = "http://127.0.0.1:" + port;
const get = globalThis.fetch;
const teamMode = process.argv.includes("--team");
const followMode = process.argv.includes("--follow");
const sharedMode = process.argv.includes("--shared");
const output = process.argv[3]?.startsWith("--") ? null : process.argv[3];
const markerAt = process.argv.indexOf("--profile");
if (sharedMode && (markerAt < 0 || teamMode || followMode))
  throw Error("Run the shared camera test with an isolated full studio profile");
const teamSeats = [1, 2, 5, 3];
let teamProfile;
if (teamMode || followMode) {
  if (
    (teamMode && followMode) ||
    markerAt < 0 ||
    !process.argv[markerAt + 1] ||
    process.argv.includes("--artifacts")
  )
    throw Error("Run --team or --follow separately with a fresh --profile from Tools/team_check.py");
  const supplied = process.argv[markerAt + 1];
  if (!isAbsolute(supplied) || /^[\\/]{2}/.test(supplied)) throw Error("Use a local temporary profile");
  const profile = await realpath(supplied);
  const where = relative(await realpath(tmpdir()), profile);
  if (!where || where.startsWith("..") || isAbsolute(where)) throw Error("Use a temporary profile");
  async function plain(name, limit) {
    const path = join(profile, name),
      info = await lstat(path);
    if (!info.isFile() || info.nlink !== 1 || info.size < 1 || info.size > limit)
      throw Error("Invalid delegation fixture");
    return readFile(path);
  }
  const marker = (await plain("studio-qa", 32)).toString("utf8");
  const seal = (await plain(followMode ? "follow-qa" : "team-qa", 97)).toString("utf8");
  if (!/^[a-f0-9]{32}$/.test(marker) || !seal.startsWith(marker + "\n"))
    throw Error("Invalid delegation marker");
  const digest = createHash("sha256")
    .update(await plain("agent_chat.db", 8 * 1024 * 1024))
    .digest("hex");
  if (seal !== marker + "\n" + digest) throw Error("A pristine delegation rehearsal is required");
  teamProfile = { profile, marker };
}
const state = await (await get(origin + "/session", { redirect: "error" })).json();
assert.equal(state.app, "dodaios-canopy");
if (markerAt >= 0) {
  const profile = await realpath(process.argv[markerAt + 1]);
  const where = relative(await realpath(tmpdir()), profile);
  if (!where || where.startsWith("..") || isAbsolute(where)) throw Error("Use a temporary profile");
  const marker = await readFile(join(profile, "studio-qa"), "ascii");
  assert.match(marker, /^[a-f0-9]{32}$/);
  const channel = new WebSocket(
    "ws://127.0.0.1:" + port + "/control?token=" + encodeURIComponent(state.token),
  );
  const tag = createHash("sha256")
    .update("canopy/thread/" + marker + (followMode ? "1" : "0"))
    .digest("hex");
  try {
    await new Promise((ok, fail) => {
      const timer = setTimeout(() => fail(new Error("Missing rehearsal feed")), 8600);
      channel.onmessage = ({ data }) => {
        const packet = JSON.parse(data);
        if (packet.type !== "frame") return;
        clearTimeout(timer);
        if (packet.agents?.[0]?.thread !== tag) fail(new Error("This is not the assigned rehearsal"));
        else {
          try {
            if (teamMode || followMode) checkRoster(packet.agents);
            ok();
          } catch (error) {
            fail(error);
          }
        }
      };
      channel.onerror = () => {
        clearTimeout(timer);
        fail(Error("Feed unavailable"));
      };
    });
  } finally {
    channel.close();
  }
} else {
  assert.equal(state.staging, true);
  assert.equal(
    process.argv.includes("--artifacts"),
    false,
    "Artifact tests require an isolated profile",
  );
}
const requested = await get(origin + "/?lang=de", { redirect: "error" });
assert.equal(requested.status, 200);
const html = await requested.text();
assert.ok(requested.headers.get("Content-Security-Policy").includes("frame-ancestors"));
const dom = new JSDOM(html, { url: origin + "/?lang=de&join=0", pretendToBeVisual: true });
const w = dom.window,
  d = w.document;
if (teamMode || followMode) {
  // JSDOM has no layout engine. Supply only the 16:9 player and chip bounds.
  // All desk coordinates below must still come from the real Unreal camera.
  Object.defineProperties(d.getElementById("frame"), {
    clientWidth: { value: 1920 },
    clientHeight: { value: 1080 },
  });
  Object.defineProperties(w.HTMLButtonElement.prototype, {
    offsetWidth: { get: () => 180 },
    offsetHeight: { get: () => 32 },
  });
}
for (const name of [
  "canopy.js",
  "portal.css",
  "locale.js",
  "audio.js",
  "video.js",
  "interface.js",
  "panels.js",
]) {
  const resource = name === "portal.css" ? "canopy.css" : name;
  const res = await get(origin + "/" + resource, { redirect: "error" });
  assert.equal(res.status, 200);
  assert.equal(
    await res.text(),
    await readFile(new URL("../Portal/" + resource, import.meta.url), "utf8"),
  );
}
// Measure only public engine counters and the actual negotiated video format.
// The receiver's native implementation may differ from the installed WebView.
let measuredPeer;
class MeasuringPeer extends wrtc.RTCPeerConnection {
  constructor(...args) {
    super(...args);
    measuredPeer = this;
  }
}
const timings = [];
class MeasuringSocket extends WebSocket {
  constructor(...args) {
    super(...args);
    if (new URL(args[0]).pathname !== "/control") return;
    this.addEventListener("message", ({ data }) => {
      if (typeof data !== "string" || !data.startsWith("{")) return;
      const event = JSON.parse(data);
      if (event.type !== "stats" || !event.ready) return;
      const atMs = Math.round(performance.now() - at);
      if (atMs - (timings.at(-1)?.ms ?? -1000) < 350) return;
      timings.push({
        ms: atMs,
        frames: report.frames,
        limit: event.target,
        renderer: Math.round(event.fps * 10) / 10,
        gpu: Math.round((event.gpu_ms ?? 0) * 10) / 10,
      });
    });
  }
}
Object.assign(globalThis, {
  window: w,
  document: d,
  location: w.location,
  innerWidth: 1920,
  innerHeight: 1080,
  requestAnimationFrame: w.requestAnimationFrame.bind(w),
  RTCPeerConnection: MeasuringPeer,
  WebSocket: MeasuringSocket,
  RTCRtpReceiver: wrtc.RTCRtpReceiver,
  MediaStream: wrtc.MediaStream,
  fetch: (path, args) =>
    get(new URL(path, origin), { ...args, headers: { ...args?.headers, Origin: origin } }),
});
const report = { schema: 1, nativeUI: false, frames: 0, dim: [], views: [], tests: [], activity: 0 };
async function mediaFormat() {
  if (!measuredPeer || measuredPeer.connectionState === "closed") return;
  const stats = await measuredPeer.getStats();
  for (const track of stats.values()) {
    if (track.type !== "inbound-rtp" || track.kind !== "video") continue;
    const mime = stats.get(track.codecId)?.mimeType;
    if (typeof mime === "string" && /^video\/(H264|AV1|VP8|VP9)$/i.test(mime)) report.codec = mime;
    report.media = {
      received: track.framesReceived,
      decoded: track.framesDecoded,
      dropped: track.framesDropped,
      lost: track.packetsLost,
    };
  }
}
const screen = d.querySelector("#screen");
let sink,
  callback,
  at = performance.now(),
  signal = 0;
screen.requestVideoFrameCallback = (f) => {
  callback = f;
  return 1;
};
screen.cancelVideoFrameCallback = () => {
  callback = null;
};
screen.play = async () => {};
Object.defineProperty(screen, "srcObject", {
  set(media) {
    if (sink) {
      sink.stop();
      sink = null;
    }
    if (!media) return;
    sink = new wrtc.nonstandard.RTCVideoSink(media.getVideoTracks()[0]);
    sink.onframe = ({ frame }) => {
      if (!report.frames) report.startupMs = Math.round(performance.now() - at);
      report.frames++;
      report.dim = [frame.width, frame.height];
      let h = 0,
        lo = 255,
        hi = 0;
      for (let i = 37; i < frame.width * frame.height; i += 4631) {
        const k = frame.data[i];
        h = (h * 31 + k) >>> 0;
        lo = Math.min(lo, k);
        hi = Math.max(hi, k);
      }
      if (hi - lo > 28 && signal !== h) report.activity++;
      const view = el("shottext").textContent;
      if (view && !report.views.includes(view)) report.views.push(view);
      signal = h;
      const present = callback;
      callback = null;
      present?.(performance.now(), {
        presentedFrames: report.frames,
        width: frame.width,
        height: frame.height,
      });
    };
  },
});
function click(path) {
  const button = d.querySelector(path);
  if (!button || button.disabled) throw Error("Unusable control " + path);
  button.dispatchEvent(new w.MouseEvent("click", { bubbles: true }));
}
const el = (id) => d.getElementById(id);
async function wait(name, done, seconds = 12) {
  const finish = performance.now() + seconds * 1000;
  while (!done()) {
    if (performance.now() > finish) throw Error("Integration check timed out at " + name);
    await delay(65);
  }
  report.tests.push(name);
}

function checkRoster(rows) {
  const tags = Array.from({ length: 24 }, (_, i) =>
    createHash("sha256")
      .update("canopy/thread/" + teamProfile.marker + i)
      .digest("hex"),
  );
  assert.ok(Array.isArray(rows) && rows.length === 38);
  if (followMode) {
    assert.equal(rows.filter(Boolean).length, 4);
    for (const [seat, parent, activity] of [
      [0, -1, "delegating"],
      [1, 0, "building"],
      [2, 1, "waiting"],
      [3, 0, "done"],
    ]) {
      const row = rows[seat];
      assert.ok(row?.thread === tags[1], "Unexpected follow rehearsal session");
      assert.equal(row.active, seat !== 3);
      assert.equal(row.activity, activity);
      assert.equal(row.parent_id, parent < 0 ? "" : rows[parent].id);
      assert.equal(row.project, "Apex");
    }
    return;
  }
  assert.equal(rows.filter(Boolean).length, 27);
  assert.ok(
    rows.every((row) => !row || tags.includes(row.thread)),
    "Unexpected session in test profile",
  );
  assert.deepEqual(
    rows.flatMap((row, i) => (row?.active ? [i] : [])),
    [0, 1, 2, 3, 4],
  );
  assert.deepEqual(
    rows.flatMap((row, i) => (row?.thread === tags[1] ? [i] : [])),
    [1, 2, 3, 5],
  );
  assert.equal(new Set(teamSeats.map((i) => rows[i].id)).size, 4);
  for (const [seat, parent, state, activity] of [
    [0, -1, "running", "testing"],
    [1, -1, "running", "delegating"],
    [2, 1, "running", "building"],
    [3, 2, "waiting", "waiting"],
    [4, -1, "running", "testing"],
    [5, 1, "done", "done"],
  ]) {
    const row = rows[seat];
    assert.ok(
      row && row.parent_id === (parent < 0 ? "" : rows[parent].id),
      "Wrong parent at desk " + seat,
    );
    assert.equal(row.state, state);
    assert.equal(row.activity, activity);
    assert.equal(row.project, "Apex");
    assert.match(row.receipt, /^[a-f0-9]{20}$/);
  }
}

async function advanceTeam(resume = false) {
  // Let Python repeat the rehearsal and database identity checks immediately
  // before the one transaction. No shell, no live database or user directory.
  const override = process.argv.indexOf("--python");
  const win = process.platform === "win32";
  const program = override >= 0 ? process.argv[override + 1] : win ? "py" : "python3";
  const args = [
    ...(win && override < 0 ? ["-3.12"] : []),
    "-B",
    fileURLToPath(new URL("./team_check.py", import.meta.url)),
    resume ? "--resume" : "--advance",
    ...(followMode ? ["--follow"] : []),
    "--profile",
    teamProfile.profile,
    "--marker",
    teamProfile.marker,
  ];
  try {
    await promisify(execFile)(program, args, { windowsHide: true, timeout: 30000 });
  } catch {
    throw Error("Isolated turn advance failed. Check the fixture and --python interpreter.");
  }
}

function checkConnections(
  buttons,
  expected = [
    [1, 2],
    [1, 5],
    [2, 3],
  ],
) {
  const centers = buttons.map((b) => [
    Number(b.dataset.seat),
    parseFloat(b.style.left),
    parseFloat(b.style.top) - b.offsetHeight * 0.75,
  ]);
  const at = (x, y) => centers.find(([, u, v]) => Math.hypot(u - x, v - y) < 0.1)?.[0];
  const lines = el("teamLinks").getAttribute("d").split("M").slice(1);
  const edges = lines.map((path) => {
    const [x, y, , , u, v] = path.trim().replace("Q", "").split(/\s+/).map(Number);
    return [at(x, y), at(u, v)];
  });
  assert.deepEqual(edges, expected);
  return edges;
}

async function checkFollow() {
  const observer = new WebSocket(
    "ws://127.0.0.1:" + port + "/control?token=" + encodeURIComponent(state.token),
  );
  const shots = [];
  let stats, rows, status, began;
  observer.onmessage = ({ data }) => {
    const packet = JSON.parse(data);
    if (packet.type === "status") status = packet;
    if (packet.type === "frame") rows = packet.agents;
    if (packet.type !== "stats") return;
    stats = packet;
    if (!began || (!shots.length && stats.view === "home")) return;
    const { view, selected } = stats;
    if (shots.at(-1)?.view !== view || shots.at(-1)?.selected !== selected)
      shots.push({ view, selected, ms: Math.round(performance.now() - began), frame: report.frames });
  };
  // Measure transitions from actual renderer stats. A delayed frame is fine,
  // but a rapid cut or an unexpected intermediate camera is not.
  async function shot(view, seat, title) {
    const entry = report.frames;
    await wait(
      "Follow " + view + " at " + seat,
      () =>
        stats.view === view &&
        stats.selected === seat &&
        el("shottext").textContent === title &&
        report.frames >= entry + 3,
      35,
    );
  }
  try {
    await wait("Bound follow roster", () => status && rows && stats?.ready && stats.view === "home");
    checkRoster(rows);
    const previews = status.extra === true;
    const close = previews ? "code" : "hands";
    const initial = rows[0].receipt;
    click("#people");
    began = performance.now();
    click('#contents [data-action="follow"]');
    await shot("seat", 1, "Platz");
    if (previews)
      await wait("Selected build has a confirmed edit", () => rows[1]?.excerpt?.name === "assembly.py");
    await shot(close, 1, previews ? "Editor" : "Tastatur");
    await shot("team", -1, "Teamansicht · Apex");
    assert.deepEqual(stats.members, [0, 1, 3, 2]);
    await wait(
      "Followed team is framed with no source",
      () =>
        !rows.some((a) => a?.excerpt) &&
        d.querySelectorAll("#pins [data-team]").length === 4 &&
        el("teamLinks").getAttribute("d")?.split("M").length === 4,
    );
    checkConnections(
      [...d.querySelectorAll("#pins button")],
      [
        [0, 1],
        [0, 3],
        [1, 2],
      ],
    );
    await shot("seat", 1, "Platz");

    // Keep an actual settings drawer open beyond one complete desk dwell.
    // Explicitly turn previews off in this disposable station only.
    click('[data-drawer="config"]');
    const opened = performance.now();
    if (previews) click('#contents [data-action="detail"]');
    await wait("Private follow mode", () => status.extra === false && !rows.some((a) => a?.excerpt));
    await advanceTeam();
    await wait(
      "Followed team at rest",
      () => rows.filter(Boolean).length === 4 && rows.every((a) => !a || a.state === "done"),
    );
    await wait("Settings suspend follow", () => performance.now() - opened >= 12500, 25);
    assert.ok(!el("panel").hidden && el("contents").dataset.key === "config");
    assert.equal(stats.selected, 1);
    click('[data-action="dismiss"]');
    await shot("home", -1, "Studioübersicht");
    await advanceTeam(true);
    await wait(
      "Fresh solo task",
      () =>
        rows.filter(Boolean).length === 1 &&
        rows[0]?.activity === "testing" &&
        rows[0]?.receipt !== initial,
    );
    await shot("seat", 0, "Platz");
    await shot("hands", 0, "Tastatur");
    assert.equal(status.extra, false);
    assert.ok(!rows.some((row) => row?.excerpt));
    began = null;
    assert.deepEqual(
      shots.map(({ view, selected }) => [view, selected]),
      [
        ["seat", 1],
        [close, 1],
        ["team", -1],
        ["seat", 1],
        ["home", -1],
        ["seat", 0],
        ["hands", 0],
      ],
    );
    for (let i = 1; i < shots.length; i++) {
      assert.ok(shots[i].ms - shots[i - 1].ms >= 7000, "Follow cut too quickly");
      assert.ok(shots[i].frame > shots[i - 1].frame, "Expected decoded frames between shots");
    }
    click('[data-view="home"]');
    await shot("home", -1, "Studioübersicht");
    click("#people");
    assert.ok(!d.querySelector('#contents [data-action="follow"]').classList.contains("chosen"));
    click('[data-action="dismiss"]');
  } finally {
    report.follow = { shots };
    observer.close();
  }
}

async function checkTeam() {
  const observer = new WebSocket(
    "ws://127.0.0.1:" + port + "/control?token=" + encodeURIComponent(state.token),
  );
  let stats, rows;
  observer.onmessage = ({ data }) => {
    const packet = JSON.parse(data);
    if (packet.type === "stats") stats = packet;
    if (packet.type === "frame") rows = packet.agents;
  };
  const pins = () => [...d.querySelectorAll("#pins button")];
  const links = () => el("teamLinks").getAttribute("d");
  const key = (key) => w.dispatchEvent(new w.KeyboardEvent("keydown", { key, bubbles: true }));
  try {
    await wait("Bound live rehearsal", () => rows && stats?.ready && stats.view === "home");
    checkRoster(rows);
    const initial = rows[3];
    const words = (await (await get(origin + "/words.json", { redirect: "error" })).json()).de;
    assert.equal(el("active").textContent, "5 aktiv");
    click("#people");
    for (const seat of [1, 2, 3, 5]) {
      const row = d.querySelector('#contents [data-seat="' + seat + '"]');
      assert.ok(row?.textContent.includes(words[rows[seat].activity]), "Missing desk activity " + seat);
      assert.equal(!!row.querySelector(".sub"), seat === 2 || seat === 3);
    }
    click('#contents [data-seat="3"]');
    await wait("Nested desk selected", () => stats.selected === 3 && !el("selection").hidden);
    click('[data-drawer="agent"]');
    await wait(
      "Grandchild edit and team command",
      () =>
        el("contents").textContent.includes("coordinates.py") &&
        d.querySelector('#contents [data-action="team"]')?.textContent === "Team auf dem Campus zeigen",
    );
    assert.deepEqual(
      [...d.querySelectorAll("#contents [data-seat]")].map((b) => Number(b.dataset.seat)),
      [2],
    );
    click('#contents [data-action="team"]');
    const title = "Teamansicht · Apex";
    await wait(
      "Native team camera and source revocation",
      () =>
        stats.view === "team" &&
        stats.selected === -1 &&
        el("selection").hidden &&
        el("shottext").textContent === title &&
        !rows.some((a) => a?.excerpt),
    );
    assert.deepEqual(stats.members, teamSeats);
    assert.ok(el("panel").hidden && !el("contents").textContent.includes("coordinates.py"));
    const first = report.frames;
    await wait(
      "Four projected team desks and three visible links",
      () =>
        report.frames >= first + 30 &&
        report.views.includes(title) &&
        teamSeats.every((seat) => stats.pins?.some(([i]) => i === seat)) &&
        pins().length === 4 &&
        pins().every((b) => b.style.visibility === "visible") &&
        links()?.split("M").length === 4,
    );
    const buttons = pins();
    assert.deepEqual(
      buttons.map((b) => Number(b.dataset.seat)),
      teamSeats,
    );
    for (const button of buttons) {
      const seat = Number(button.dataset.seat);
      assert.equal(button.dataset.team, seat === 1 ? "lead" : "member");
      assert.ok(button.textContent.includes(words[rows[seat].activity]));
      assert.ok(
        button.title.includes(
          seat === 1 ? "Koordination" : seat === 3 ? "Auftrag von Platz 03" : "Auftrag von Platz 02",
        ),
      );
      assert.equal(!!button.querySelector(".signal.done"), seat === 5);
      assert.equal(!!button.querySelector(".signal.wait"), seat === 3);
    }
    report.team = {
      seats: stats.members,
      active: teamSeats.filter((seat) => rows[seat].active),
      edges: checkConnections(buttons),
      frames: report.frames - first,
    };
    key("h");
    await wait("Team overlay hidden", () => el("hud").hidden && !pins().length && !links());
    key("h");
    await wait("Team overlay restored", () => !el("hud").hidden && pins().length === 4 && links());
    await advanceTeam();
    await wait(
      "New receipt at unchanged nested desk",
      () => rows[3]?.id === initial.id && rows[3]?.receipt !== initial.receipt,
    );
    checkRoster(rows);
    await wait(
      "Reassignment clears the camera and links",
      () =>
        stats.view === "home" &&
        stats.selected === -1 &&
        !stats.members &&
        el("shottext").textContent === "Studioübersicht" &&
        !links() &&
        !d.querySelector("#pins [data-team]"),
    );
    report.team.reassigned = true;
  } finally {
    observer.close();
  }
}
let error = 0;
try {
  await import("../Portal/canopy.js");
  const cold = !state.installed;
  if (cold)
    assert.ok(
      markerAt >= 0 && process.argv.includes("--install"),
      "Use a marked empty QA installation",
    );
  await wait(
    cold ? "German install button" : "German launch",
    () =>
      !el("start").disabled &&
      el("startText").textContent === (cold ? "Canopy installieren" : "Campus betreten"),
  );
  assert.equal(el("sites").children.length, 4);
  at = performance.now();
  click("#start");
  if (cold)
    await wait("Offline extraction and launch", () => !el("loading").hidden && el("call").hidden);
  await wait(
    "Native frames and active HUD",
    () => report.frames > 12 && el("entrance").hidden && !el("hud").hidden,
    150,
  );
  if (cold) assert.equal((await (await get(origin + "/ready")).json()).installed, true);
  await wait("Live desk roster", () => /aktiv/.test(el("active").textContent));
  if (!followMode) {
    click("#people");
    await wait("Active agent shown", () => d.querySelector('#contents [data-seat="0"]'));
    click('#contents [data-seat="0"]');
    await wait("Seat selected", () => !el("selection").hidden);
    click('[data-focus="code"]');
    await wait("Editor camera", () => el("shottext").textContent === "Editor");
    click('[data-drawer="agent"]');
    await wait("Confirmed file evidence", () => el("contents").textContent.includes("steering.cpp"));
    if (!teamMode) {
      for (const [view, name] of [
        ["trio", "Alle drei Monitore"],
        ["files", "Agenten-Chat"],
        ["tools", "Dateien & Werkzeuge"],
        ["code", "Editor"],
      ]) {
        const prior = report.frames;
        click('#contents [data-focus="' + view + '"]');
        await wait(
          "Current document on " + view,
          () =>
            report.frames > prior + 2 &&
            !el("selection").hidden &&
            el("shottext").textContent === name &&
            el("contents").textContent.includes("steering.cpp"),
        );
      }
    }
    click('[data-action="dismiss"]');
    click('[data-action="hide"]');
    await wait("Clean monitor", () => el("hud").hidden);
    click("#return button");
    await wait("HUD restored", () => !el("hud").hidden);
    click('[data-view="home"]');
    await wait("Home camera", () => el("selection").hidden);
  }
  if (teamMode || followMode) {
    if (followMode) await checkFollow();
    else await checkTeam();
    click('[data-drawer="config"]');
  } else {
    if (process.argv.includes("--artifacts")) {
      // Requires an unused Tools/rehearsal.py fixture on an isolated port.
      for (const [seat, name, title] of [
        [1, "folio.html", "Webstudio"],
        [2, "ribbon.obj", "Prüftisch"],
      ]) {
        click("#people");
        const chooseDesk = '#contents [data-seat="' + seat + '"]';
        await wait("Exhibit source " + seat, () => d.querySelector(chooseDesk));
        click(chooseDesk);
        await wait("Exhibit desk " + seat, () => !el("selection").hidden);
        click('[data-drawer="agent"]');
        await wait(
          "Bound receipt " + name,
          () =>
            el("contents").textContent.includes(name) &&
            d.querySelector('#contents [data-action="presentFile"]'),
        );
        click('#contents [data-action="presentFile"]');
        await wait(
          "Published " + name,
          () => el("selection").hidden && el("shottext").textContent === title,
        );
        await wait("Frame at " + title, () => report.views.includes(title));
      }
      click('[data-drawer="studio"]');
      await wait("Exhibit is reversible", () => d.querySelector('#contents [data-action="original"]'));
      click('#contents [data-view="proofing"]');
      await wait("Colour matching", () => el("shottext").textContent === "Farbabstimmung");
      click('#contents [data-view="edition"]');
      await wait("Proof trolley", () => el("shottext").textContent === "Druckausgabe");
      click('#contents [data-action="original"]');
      await wait(
        "Original object restored",
        () => !d.querySelector('#contents [data-action="original"]'),
      );
      click('#contents [data-action="clearSite"]');
      await wait("Daily board restored", () => !d.querySelector('#contents [data-action="clearSite"]'));
      click('[data-action="dismiss"]');
      click('[data-view="home"]');
      await wait("Overview after handoff", () => el("shottext").textContent === "Studioübersicht");
    }
    click('[data-drawer="studio"]');
    click('#contents [data-view="review"]');
    await wait("Review camera", () => el("shottext").textContent === "Webstudio");
    click('[data-action="dismiss"]');
    click('[data-drawer="sun"]');
    click('#contents [data-hour="21.5"]');
    await wait("Night event", () => el("clock").textContent === "21:30");
    click('[data-action="dismiss"]');
    click("#location");
    click('#contents [data-map="1"]');
    await wait(
      "Travel",
      () => el("region").textContent === "Rain Circuit" && el("transfer").hidden,
      40,
    );
    if (sharedMode) {
      // The second controller has no video track. It supersedes the first
      // selection as soon as the station acknowledges receipt of the command.
      const peer = new WebSocket(
        "ws://127.0.0.1:" + port + "/control?token=" + encodeURIComponent(state.token),
      );
      const path = [];
      let rendered = -1;
      try {
        peer.onmessage = ({ data }) => {
          const event = JSON.parse(data);
          if (event.type === "stats" && event.ready) rendered = event.map;
          if (event.type !== "travel") return;
          path.push(event.map);
          if (event.map === 2 && path.length === 1)
            peer.send(JSON.stringify({ type: "map", value: 3 }));
        };
        await wait("Second viewer connected to active district", () => rendered === 1);
        const before = report.frames;
        click("#location");
        click('#contents [data-map="2"]');
        await wait(
          "Superseding viewer and native renderer reached the same district",
          () =>
            rendered === 3 &&
            el("region").textContent === "Sienna Mesa" &&
            el("transfer").hidden &&
            report.frames >= before + 3,
          48,
        );
        assert.deepEqual(path, [2, 3]);
        report.sharedRoute = path;
      } finally {
        peer.close();
      }
    }
    click("#location");
    click('#contents [data-map="0"]');
    await wait(
      "Return",
      () => el("region").textContent === "Redwood Grove" && el("transfer").hidden,
      40,
    );
    click('[data-drawer="config"]');
    click('#contents [data-action="meter"]');
    async function budget(label, limit, seconds) {
      // Check the acknowledged rate, renderer and live pixels together.
      // Keep the 51 fps performance check distinct from the user preference.
      const start = timings.length;
      const first = report.frames;
      await wait(
        label,
        () => {
          const samples = timings.slice(start).filter((s) => s.limit === limit);
          const recent = samples.at(-1);
          if (!recent || recent.ms - samples[0].ms < seconds * 1000 || report.frames <= first + 6)
            return false;
          if (!el("inspect").textContent.includes(" fps")) return false;
          return limit === 60 ? recent.renderer > 32 : Math.abs(recent.renderer - limit) < 1.9;
        },
        24,
      );
      const samples = timings.slice(start).filter((s) => s.limit === limit);
      const sustained = samples.slice(Math.floor(samples.length / 2));
      const renderer = sustained.map((s) => s.renderer).sort((a, b) => a - b)[
        Math.floor(sustained.length / 2)
      ];
      const received =
        Math.round(
          ((samples.at(-1).frames - samples[0].frames) * 10000) / (samples.at(-1).ms - samples[0].ms),
        ) / 10;
      (report.budgets ||= []).push({
        label,
        limit,
        renderer,
        received,
        rendererAtLeast51: limit === 60 ? renderer >= 51 : null,
      });
      assert.ok(
        received > 0 && samples.at(-1).frames > samples.at(-2).frames,
        "Frozen receiver during " + label,
      );
    }
    click('#contents [data-action="eco"]');
    await budget("30 fps cap", 30, 2.4);
    click('#contents [data-action="eco"]');
    await mediaFormat();
    await budget("Frame budget restored", 60, 3.8);
    function visibility(hidden) {
      Object.defineProperty(d, "hidden", { value: hidden, configurable: true });
      d.dispatchEvent(new w.Event("visibilitychange"));
    }
    w.dispatchEvent(new w.Event("blur"));
    await budget("Unfocused second display stays live", 60, 2.4);
    visibility(true);
    await budget("Hidden player lowers GPU budget", 12, 2.5);
    visibility(false);
    await budget("Visible frame budget restored", 60, 3.8);
  }
  await mediaFormat();
  click('#contents [data-action="leave"]');
  click('#contents [data-action="stop"]');
  await wait("Return to title", () => !el("entrance").hidden && el("hud").hidden);
  assert.ok(report.activity > 45);
} catch (e) {
  await mediaFormat().catch(() => {
    report.mediaUnavailable = true;
  });
  error = 1;
  report.error = String(e.message).slice(0, 125);
} finally {
  w.dispatchEvent(new w.Event("pagehide"));
  w.close();
  report.elapsedMs = Math.round(performance.now() - at);
  report.timings = timings;
  if (output)
    await writeFile(
      output,
      JSON.stringify(report, null, 2),
      teamMode || followMode ? { flag: "wx" } : undefined,
    );
  console.log(JSON.stringify(report));
}
process.exit(error);
