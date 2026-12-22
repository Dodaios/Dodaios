/** Offline test of an existing Desk.html. Pass --full for a full 38-desk DOM. */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { Script } from "node:vm";
import { JSDOM, VirtualConsole } from "jsdom";
import { verifiedScript } from "./readDocument.mjs";

const root = path.dirname(fileURLToPath(import.meta.url));
const file =
  process.argv.slice(2).find((arg) => !arg.startsWith("--")) ||
  path.resolve(root, "../Content/Studio/Desk.html");
const full = process.argv.includes("--full");
const source = readFileSync(file, "utf8");
const code = verifiedScript(source, JSDOM);
assert.ok(code && code.includes("data-wall-seat"), "Rebuild the offline desk first");
assert.ok(source.includes("connect-src 'none'"));
const css = readFileSync(path.resolve(root, "wall.css"), "utf8");
assert.match(
  css,
  /#desk:has\(\[data-wall\]\)[^}]*width: 3968px[^}]*height: 1152px[^}]*transform: none/,
);
assert.match(css, /transform: scale\(0?\.225\)/);
assert.match(css, /animation: none !important/);
assert.match(css, /transition: none !important/);

const words = JSON.parse(readFileSync(path.resolve(root, "../Portal/words.json"), "utf8"));
const log = new VirtualConsole(),
  faults = [];
for (const key of ["error", "jsdomError", "warn"]) log.on(key, () => faults.push(key));
const doc = new JSDOM(
  "<!doctype html><html class='dark'><head><title></title></head><body><div id='desk'></div><div id='canopy-pulse'></div></body></html>",
  {
    runScripts: "outside-only",
    pretendToBeVisual: true,
    url: "https://desk.canopy.invalid/",
    virtualConsole: log,
  },
);
const win = doc.window,
  page = win.document;
win.ResizeObserver = win.IntersectionObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
};
win.TextDecoder = TextDecoder;
win.TextEncoder = TextEncoder;
win.CSS = { escape: (s) => s, supports: () => false };
win.matchMedia = () => ({
  matches: false,
  addEventListener() {},
  removeEventListener() {},
  addListener() {},
  removeListener() {},
});
Object.defineProperty(page, "fonts", { value: { ready: Promise.resolve() } });
for (const key of ["fetch", "Worker", "WebSocket", "XMLHttpRequest"])
  win[key] = function () {
    faults.push(key);
    throw new Error("Unapproved capability");
  };
const cell = (index) => page.querySelector('[data-wall-seat="' + index + '"]');
const send = (n, packet) =>
  win.canopyProject(n, Buffer.from(JSON.stringify(packet), "utf8").toString("base64"));
let epoch = 0;
async function project(packet) {
  send(++epoch, packet);
  for (let i = 0; i < 32 && page.title !== "canopy:" + epoch && !faults.length; i++)
    await new Promise((resolve) => win.requestAnimationFrame(resolve));
  assert.deepEqual(faults, []);
  assert.equal(page.title, "canopy:" + epoch);
}

try {
  new Script(code, { filename: "offline-wall.js" }).runInContext(doc.getInternalVMContext(), {
    timeout: 10000,
  });
  const seats = Array(38).fill(null);
  const occupied = full ? seats.map((_, i) => i) : [0, 6, 7, 37];
  for (const seat of occupied) {
    seats[seat] = {
      seat,
      label: "Atelier " + seat,
      runner: "studio",
      state: "running",
      activity: "testing",
      running: true,
      files: 2,
      passed: 1,
      failed: 1,
      // Deliberately inject extra fields. They may never enter the wall.
      badge: "PRIVATE",
      project: "PRIVATE",
      shell: "PRIVATE",
      partner: "PRIVATE",
      recent: [{ phase: "writing", stamp: "PRIVATE", result: "done" }],
      edit: { name: "PRIVATE", paths: ["PRIVATE"], lines: ["PRIVATE"] },
      product: { format: "PRIVATE" },
    };
  }
  const packet = { wall: true, lang: "de", words: words.de, seats };
  await project(packet);
  assert.equal(page.querySelectorAll("[data-wall-seat]").length, occupied.length + 1);
  assert.doesNotMatch(
    page.body.innerHTML,
    /PRIVATE|data-workpiece|code-editor-surface|thread-screen-command/,
  );
  const seen = [];
  for (const index of [...occupied, 38]) {
    const row = cell(index);
    assert.ok(row);
    const x = 2 + (index % 7) * 562,
      y = 2 + Math.floor(index / 7) * 166;
    assert.equal(row.style.left, x + "px");
    assert.equal(row.style.top, y + "px");
    assert.ok(x + 558 <= 3966 && y + 162 <= 1150);
    for (const [a, b] of seen) assert.ok(Math.abs(a - x) >= 562 || Math.abs(b - y) >= 166);
    seen.push([x, y]);
    assert.deepEqual(
      Array.from(row.querySelectorAll("[data-cabinet]"), (e) => e.dataset.cabinet),
      ["thread", "center", "tools"],
    );
    assert.equal(row.querySelectorAll('[data-testid="window-caption"]').length, 3);
    assert.equal(
      row.querySelectorAll('[data-testid="thread-composer-input"]').length,
      index === 38 ? 0 : 1,
    );
    if (index !== 38) assert.ok(row.textContent.includes("Atelier " + index));
  }
  assert.ok(cell(38).querySelector('[data-testid="thread-view-empty"]'));
  assert.ok(cell(38).querySelector('[data-testid="no-workspace"]'));
  assert.equal(cell(38).querySelector('[data-testid="thread-terminal-drawer"]'), null);
  const toggles = cell(38).querySelectorAll('[data-testid="thread-terminal-toggle"]');
  assert.equal(toggles.length, 3);
  for (const toggle of toggles) {
    assert.ok(toggle.disabled);
    assert.equal(toggle.getAttribute("aria-pressed"), "false");
  }
  assert.ok(cell(0).querySelector('[data-testid="thread-terminal-drawer"]'));
  assert.equal(page.querySelector("#preview-identity"), null);
  assert.doesNotMatch(cell(38).textContent, /Atelier/);

  // A desk near the camera also plays its keys. Every other cell stays public.
  win.canopyClock(1, 0);
  const near = {
    edit: {
      id: "e1",
      name: "atrium.py",
      operation: "edit",
      encoding: "",
      eol: "",
      partial: true,
      start: 0,
      commit: 3000,
      end: 3300,
      keys: [
        [500, 0, 4],
        [2000, 0, 9],
      ],
      ghosts: [],
      hunks: [{ line: 7, old: "", text: "open_door", at: 0, remove: 0, drop: false }],
    },
    shell: [],
    search: "",
    opened: "",
    start: 0,
    moves: [],
  };
  seats[0].live = near;
  await project(packet);
  const editor = () => cell(0).querySelector('[data-testid="mini-editor"]');
  assert.match(editor().textContent, /atrium.py7open$/);
  assert.equal(page.querySelectorAll('[data-testid="mini-editor"]').length, 1);
  const kept = editor();
  await project(structuredClone(packet));
  assert.equal(kept, editor());
  win.canopyClock(2.5, 0);
  for (let i = 0; i < 200 && !/open_door$/.test(editor().textContent); i++)
    await new Promise((resolve) => win.setTimeout(resolve, 20));
  assert.match(editor().textContent, /open_door$/);
  delete seats[0].live;
  await project(packet);
  assert.equal(editor(), null);
  assert.doesNotMatch(page.body.textContent, /open_door/);

  const first = cell(0),
    updates = [];
  const observer = new win.MutationObserver((changes) => updates.push(...changes));
  observer.observe(first, { childList: true, subtree: true, characterData: true, attributes: true });
  const stale = structuredClone(packet);
  packet.seats[6].seat = 2;
  packet.seats[7] = null;
  packet.seats[37].label = "Reassigned";
  await project(packet);
  observer.disconnect();
  assert.equal(updates.length, 0, "Unchanged seat must not repaint");
  assert.equal(first, cell(0));
  assert.equal(cell(6), null);
  assert.equal(cell(7), null);
  assert.doesNotMatch(cell(37).textContent, /Atelier 37/);
  assert.match(cell(37).textContent, /Reassigned/);
  send(epoch - 1, stale);
  assert.equal(cell(7), null);
  await project({ ...packet, lang: "zh", words: words.zh, seats: [seats[0]] });
  assert.ok(cell(0).textContent.includes(words.zh.testing));
  await project(null);
  assert.equal(page.querySelector("#desk").textContent, "");
  assert.equal(page.querySelector("[data-wall]"), null);
  assert.deepEqual(faults, []);
  console.log(
    "Verified",
    occupied.length,
    "active desks, idle fallback, geometry, redaction, invalidation and clearing.",
  );
} finally {
  doc.window.close();
}
