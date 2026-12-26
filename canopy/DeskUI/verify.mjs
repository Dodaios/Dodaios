/** Headless component tests for the shipped document. Native pixel QA is separate. */
import assert from "node:assert/strict";
import { verifiedScript } from "./readDocument.mjs";
import { readFileSync } from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { Script } from "node:vm";

const local = createRequire(path.join(path.resolve(process.argv[2]), "package.json"));
const { JSDOM, VirtualConsole } = local("jsdom");
const root = path.dirname(fileURLToPath(import.meta.url));
const html = readFileSync(process.argv[3] || path.join(root, "../Content/Studio/Desk.html"), "utf8");
const sources = JSON.parse(readFileSync(path.join(root, "../Portal/words.json"), "utf8"));
const code = verifiedScript(html, JSDOM);

const log = new VirtualConsole();
const failures = [];
for (const channel of ["error", "jsdomError", "warn"]) {
  log.on(channel, (err) => failures.push(String(err).slice(0, 200)));
}
// No browser is driven here. This isolated fake document checks React and
// the handover protocol with the same encoded payload used by the game.
const dom = new JSDOM(
  '<!doctype html><html class="dark"><head><title>Canopy</title></head><body><div id="desk"></div><div id="canopy-pulse"></div></body></html>',
  {
    runScripts: "outside-only",
    pretendToBeVisual: true,
    url: "https://desk.canopy.invalid/",
    virtualConsole: log,
  },
);
const w = dom.window,
  d = w.document;
w.ResizeObserver = w.IntersectionObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
};
w.TextEncoder = TextEncoder;
w.TextDecoder = TextDecoder;
w.CSS = { escape: (s) => s, supports: () => false };
w.matchMedia = () => ({
  matches: false,
  addEventListener() {},
  removeEventListener() {},
  addListener() {},
  removeListener() {},
});
w.fetch =
  w.Worker =
  w.WebSocket =
  w.XMLHttpRequest =
    () => {
      throw new Error("Unapproved capability");
    };
Object.defineProperty(d, "fonts", { value: { ready: Promise.resolve() } });
w.HTMLCanvasElement.prototype.getContext = function () {
  const blank = (width, height) => ({ width, height, data: new Uint8ClampedArray(width * height * 4) });
  return new Proxy(
    {
      canvas: this,
      measureText: (s) => ({ width: s.length * 8 }),
      createImageData: blank,
      getImageData: (_, __, x, y) => blank(x, y),
      getLineDash: () => [],
      fillStyle: "#111111",
      font: "13px monospace",
    },
    {
      get(t, k) {
        return t[k] ?? (() => {});
      },
    },
  );
};
w.Range.prototype.getBoundingClientRect = () => ({
  left: 0,
  top: 0,
  right: 0,
  bottom: 0,
  width: 0,
  height: 0,
});
w.Range.prototype.getClientRects = () => [];
for (const [key, size] of Object.entries({
  offsetWidth: 1020,
  clientWidth: 1020,
  offsetHeight: 582,
  clientHeight: 582,
})) {
  Object.defineProperty(w.HTMLElement.prototype, key, {
    get() {
      return this.dataset.testid === "code-editor-surface"
        ? size
        : (key.endsWith("Width") ? this.textContent?.length * 7.9 : 20) || 0;
    },
  });
}

let epoch = 0;
function send(sequence, data) {
  w.canopyProject(sequence, Buffer.from(JSON.stringify(data), "utf8").toString("base64"));
}
async function project(data) {
  send(++epoch, data);
  for (let i = 0; i < 32 && d.title !== "canopy:" + epoch; i++) {
    // The title retains the last error until the next async acknowledgement.
    // Only the fresh epoch can satisfy the assertion below.
    if (failures.length) break;
    await new Promise((resolve) => w.requestAnimationFrame(resolve));
  }
  assert.equal(d.title, "canopy:" + epoch, JSON.stringify(failures));
}
async function until(condition) {
  for (let i = 0; i < 200 && !condition(); i++) await new Promise((next) => w.setTimeout(next, 20));
}
const count = (query) => d.querySelectorAll(query).length;
// The clock stands between two keys: "  return 4" is typed, "2;" is not.
const live = {
  edit: {
    id: "e1",
    name: "loft.cpp",
    operation: "edit",
    state: "done",
    partial: true,
    start: 100,
    commit: 4000,
    end: 4300,
    keys: [
      [500, 1, 10],
      [3000, 1, 12],
    ],
    ghosts: [],
    hunks: [
      { line: 119, old: "int main() {", text: "", at: 0, remove: 0, drop: false },
      { line: -1, old: "", text: "  return 42;", at: 0, remove: 0, drop: false },
      { line: -1, old: "}", text: "", at: 0, remove: 0, drop: false },
    ],
  },
  shell: [{ text: "cmake --build out", state: "done", exit: 0 }],
  search: "int main",
  opened: "guide.md",
  paths: ["loft.cpp", "panel.ts"],
  start: 100,
  moves: [[0, 300, 0, 1, 0, 1]],
};
const typing = {
  ...live,
  edit: { ...live.edit, start: -1000000 },
  start: 101,
  moves: [[0, 200, 1, 0, 0, 1]],
  step: {
    id: "s1",
    kind: "command",
    text: "ctest --output-on-failure",
    state: "running",
    start: 101,
    commit: 3000,
    end: 3400,
    keys: [
      [400, 0, 5],
      [2500, 0, 25],
    ],
    ghosts: [],
  },
};
try {
  new Script(code, { filename: "offline-desk.js" }).runInContext(dom.getInternalVMContext(), {
    timeout: 30000,
  });
  for (const [lang, words] of Object.entries(sources)) {
    const state = {
      lang,
      words,
      scope: epoch + 1,
      seat: 0,
      runner: "codex-cli",
      label: "Atelier",
      badge: "D27E",
      project: "Studio",
      running: true,
      activity: "writing",
      state: "running",
      partner: "",
      files: 2,
      passed: 1,
      failed: 0,
      shell: "cmake --build",
      shellState: "done",
      recent: [{ phase: "writing", result: "done", stamp: "12:01:02" }],
      live,
    };
    w.canopyClock(101, 0);
    await project(state);
    assert.equal(count("[data-cabinet]"), 3);
    // The open editor has the whole middle screen.
    assert.equal(count('[data-testid="sidebar"]'), 0);
    assert.equal(count('[data-testid="window-caption"]'), 3);
    assert.equal(count('[data-testid="window-controls"]'), 3);
    assert.equal(count('[data-testid="preview-caption"]'), 3);
    for (const caption of d.querySelectorAll('[data-testid="preview-caption"]'))
      assert.equal(caption.textContent, "D27E · Atelier");
    const toggles = d.querySelectorAll('[data-testid="ide-side-panel-toggle"]');
    assert.equal(toggles.length, 3);
    for (const toggle of toggles) {
      const before = toggle.getAttribute("aria-expanded");
      toggle.focus();
      toggle.click();
      toggle.blur();
      assert.equal(toggle.getAttribute("aria-expanded"), before);
    }
    assert.equal(count('[data-testid="thread-handoff"]'), 0);

    assert.equal(count('[data-cabinet="center"] [data-testid="code-editor-tabbar"]'), 1);
    assert.equal(count('[data-cabinet="center"] textarea[placeholder]'), 0);
    assert.equal(count('[data-cabinet="thread"] [data-testid="thread-view"]'), 1);
    assert.equal(count('[data-cabinet="tools"] [data-testid="ide-explorer"]'), 1);
    assert.ok(d.body.textContent.includes("loft.cpp"));
    const status = () => d.querySelector('[data-testid="code-editor-status"]').textContent;
    assert.ok(status().includes(words.replay) && status().includes(words.limited));
    assert.ok(status().includes("120"));
    assert.equal(count('[data-testid="terminal-prompt"]'), 1);
    const shell = () => d.querySelector('[data-testid="thread-terminal-drawer"]').textContent;
    assert.match(shell(), /cmake --build out.*exit 0/);
    assert.equal(d.querySelector("[data-search-input]").textContent, "int main");
    assert.equal(d.querySelector("[data-opened-file]").textContent, "guide.md");
    assert.equal(count("[data-pointer]"), 1);
    await project({ ...state, live: typing });
    w.canopyClock(102, 0);
    await until(() => d.querySelector('[data-testid="terminal-typing"]')?.textContent === "ctest");
    assert.equal(d.querySelector('[data-testid="terminal-typing"]').textContent, "ctest");
    assert.equal(count('[data-testid="terminal-prompt"]'), 0);
    w.canopyClock(104.2, 0);
    await until(() => count('[data-testid="terminal-typing"]') === 0);
    assert.equal(count('[data-testid="terminal-typing"]'), 0);
    assert.ok(shell().includes("ctest --output-on-failure") && shell().includes(words.running));
    await project({
      ...state,
      live: undefined,
      terminal: [{ label: "ctest", stamp: "12:01:03", state: "running" }],
    });
    for (const id of ["section-nav-sidebar", "sidebar-search", "sidebar-assistant"]) {
      const control = d.querySelector(`[data-testid="${id}"]`);
      assert.ok(control, id);
      control.click();
    }
    const time = d.querySelector('[data-testid="thread-terminal-drawer"] time');
    assert.equal(time.textContent, "12:01:03");
    assert.equal(time.previousElementSibling.textContent, words.running);
    assert.equal(count('[data-testid="terminal-prompt"]'), 0);
    await project({
      ...state,
      live: { ...live, edit: { ...live.edit, start: -1000000 } },
      product: { format: "GLB", triangles: 94846, width: 0, height: 0, paper: false },
      scope: epoch + 3,
    });
    assert.equal(count("[data-workpiece]"), 1);
    assert.ok(!status().includes(words.replay) && status().includes(words.limited));
    assert.equal(count('[data-testid="ide-explorer"]'), 0);
    const previous = epoch;
    await project({
      ...state,
      seat: 2,
      scope: epoch + 9,
      live: undefined,
      runner: "",
      project: "Other",
      label: "Second",
      badge: "43F0",
    });
    assert.equal(count('[data-testid="code-editor-tabbar"]'), 0);
    assert.equal(count('[data-testid="thread-view"]'), 1);
    send(previous, state);
    assert.equal(d.querySelector("#preview-identity").content, "43F0 · Second");
    assert.ok(!d.body.textContent.includes("D27E"));
    assert.ok(!d.body.textContent.includes("loft.cpp"));
    await project({ wall: true, lang, words, seats: [] });
    assert.equal(count("#preview-identity"), 0);
    assert.ok(!d.body.textContent.includes("43F0"));
    for (const invalid of ["%%%", "a".repeat(200001)]) {
      await project(state);
      w.canopyProject(++epoch, invalid);
      assert.equal(d.title, "canopy-error");
      assert.equal(count("#preview-identity"), 0);
      assert.equal(count("[data-cabinet]"), 0);
      send(epoch - 1, state);
      assert.ok(!d.body.textContent.includes("D27E"));
    }
    await project(null);
    assert.equal(count("#preview-identity"), 0);
    assert.equal(count("[data-cabinet]"), 0);
    assert.equal(d.querySelector("#desk").textContent, "");
  }
  assert.deepEqual(failures, []);
  console.log(
    "Verified",
    epoch,
    "desktop handovers, five languages, editor, thread, inspector, native inset and clearing.",
  );
} finally {
  dom.window.close();
}
