/** Integration against the host checkout. Set CANOPY_FRONTEND to its frontend. */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { Script } from "node:vm";
import { editorPlugin } from "./build.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const host = process.env.CANOPY_FRONTEND;
const skip = host ? false : "Needs a local Dodaios Dev frontend";
const requireHost = host ? createRequire(path.resolve(host, "package.json")) : null;
const labels = JSON.parse(readFileSync(path.resolve(here, "../../Portal/words.json"), "utf8"));
const catalogs = host
  ? Object.fromEntries(
      Object.keys(labels).map((lang) => {
        const file = path.resolve(host, "src/i18n/locales", lang + ".json");
        return [lang, { code_editor: JSON.parse(readFileSync(file, "utf8")).code_editor }];
      }),
    )
  : {};

function player() {
  const { buildSync } = requireHost("esbuild");
  const built = buildSync({
    entryPoints: [path.join(here, "../playback.ts")],
    bundle: true,
    write: false,
    format: "cjs",
    external: ["react"],
  });
  const source = { exports: {} };
  new Script(built.outputFiles[0].text).runInNewContext({
    module: source,
    exports: source.exports,
    require: () => ({}),
    performance: { now: () => 0 },
  });
  return source.exports;
}
const plain = (value) => JSON.parse(JSON.stringify(value));

/** One replacement, one insertion below unknown context and one removed row. */
const edit = {
  id: "e1",
  name: "loft.cpp",
  operation: "edit",
  state: "done",
  partial: true,
  start: 10,
  commit: 5000,
  end: 5300,
  hunks: [
    { line: 99, old: "size(rows);", text: "count", at: 0, remove: 4, drop: false },
    { line: 0, old: "", text: "🌿 a();\nb();", at: 0, remove: 0, drop: false },
    { line: 497, old: "cleanup();", text: "", at: 0, remove: 10, drop: true },
  ],
  keys: [
    [1000, 0, 1],
    [1100, 0, 3],
    [1300, 0, 5],
    [2000, 1, 2],
    [2400, 1, 8],
    [2600, 1, 12],
    [3000, 2, 0],
  ],
  ghosts: [[2450, 2600, 1, 12]],
};
const moves = [
  [100, 200, 0, 0, 0, 2],
  [200, 400, 0, 0, 4, 3],
];

test("the page shows exactly what has been typed at each moment", { skip }, () => {
  const { pageAt } = player();
  const at = (ms) => plain(pageAt(edit, moves, ms));
  const start = at(0);
  assert.equal(start.source, "size(rows);\n\ncleanup();");
  assert.deepEqual(start.numbers, [99, 0, 497]);
  assert.equal(start.selection, null);
  assert.equal(start.dirty, false);
  assert.deepEqual(at(400).selection, [0, 4]);
  assert.ok(at(300).selection[1] > 0 && at(300).selection[1] < 4);
  const first = at(1000);
  assert.equal(first.source.split("\n")[0], "c(rows);");
  assert.equal(first.caret, 1);
  assert.equal(first.selection, null);
  assert.ok(first.dirty && first.playing);
  assert.deepEqual(first.touched, [[1, 1]]);
  const suggested = at(2500);
  assert.equal(suggested.ghost, "b();");
  assert.ok(suggested.source.isWellFormed());
  assert.equal(at(2600).ghost, "");
  assert.deepEqual(at(2600).numbers, [99, 0, 0, 497]);
  const done = at(9000);
  assert.equal(done.source, "count(rows);\n🌿 a();\nb();");
  assert.equal(done.dirty || done.playing, false);
  // Rows after an insertion in a saved file keep their physical numbers.
  const file = {
    ...edit,
    ghosts: [],
    keys: [[10, 1, 3]],
    hunks: [
      { line: 119, old: "a\nb", text: "", at: 0, remove: 0, drop: false },
      { line: -1, old: "", text: "x\ny", at: 0, remove: 0, drop: false },
      { line: -1, old: "z", text: "", at: 0, remove: 0, drop: false },
    ],
  };
  assert.deepEqual(plain(pageAt(file, [], 0)).numbers, [119, 120, 121, 122]);
  assert.deepEqual(plain(pageAt(file, [], 20)).numbers, [119, 120, 121, 122, 123]);
});

test("a shell result appears only after Enter", { skip }, () => {
  const { shellAt } = player();
  const step = {
    id: "s1",
    kind: "command",
    text: "npm test",
    state: "done",
    exit: 0,
    start: 10,
    commit: 900,
    end: 1200,
    keys: [
      [100, 0, 1],
      [200, 0, 2],
      [800, 0, 8],
    ],
    ghosts: [],
  };
  const live = { shell: [{ text: "ls", state: "done" }], step, search: "", opened: "", moves: [] };
  const at = (now) => plain(shellAt(live, now)).at(-1);
  assert.deepEqual(at(10.25), { text: "np", ghost: "", state: "", typing: true });
  assert.deepEqual(at(10.89).state, "");
  assert.deepEqual(at(10.91), { text: "npm test", state: "done", exit: 0 });
  assert.equal(plain(shellAt({ ...live, step: undefined }, 99)).length, 1);
});

async function isolatedEditor() {
  const { build } = requireHost("esbuild");
  const result = await build({
    stdin: {
      contents: [
        'import {Editor} from "./Editor";',
        'import {Current} from "../i18n";',
        'import {monaco} from "canopy:editor-runtime";',
        'import {createRoot} from "react-dom/client";',
        'import {flushSync} from "react-dom";',
        'const root=createRoot(document.getElementById("desk"));',
        "window.count=()=>monaco.editor.getModels().length;",
        'window.identities=()=>monaco.editor.getModels().map(m=>m.id).join(",");',
        "const labels=" + JSON.stringify(labels) + ";",
        'import {setClock} from "../playback";',
        "window.canopyClock=setClock;",
        'window.show=(edit,lang="de")=>{const live=edit&&{edit:edit.id?edit:undefined,step:edit.step,moves:edit.moves||[],shell:[],search:"",opened:"",paths:["loft.cpp","style.css"]};const data={live,words:labels[lang],lang};',
        "flushSync(()=>root.render(edit?<Current.Provider value={data}><Editor data={data}/></Current.Provider>:null))};",
      ].join("\n"),
      resolveDir: here,
      loader: "tsx",
    },
    bundle: true,
    format: "iife",
    write: false,
    minify: true,
    target: "chrome137",
    jsx: "automatic",
    nodePaths: [path.resolve(host, "node_modules")],
    alias: { "@": path.resolve(host, "src") },
    outdir: "ephemeral",
    loader: { ".ttf": "dataurl", ".svg": "dataurl", ".woff2": "dataurl" },
    define: { "process.env.NODE_ENV": '"production"', "import.meta.env.DEV": "false" },
    plugins: [
      editorPlugin(host),
      {
        name: "isolated-words",
        setup(b) {
          b.onResolve({ filter: /^@\/i18n$/ }, () => ({ path: path.resolve(here, "../i18n.tsx") }));
          b.onResolve({ filter: /^canopy:language$/ }, () => ({ path: "words", namespace: "local" }));
          b.onLoad({ filter: /.*/, namespace: "local" }, () => ({
            contents: "export default " + JSON.stringify(catalogs),
          }));
        },
      },
    ],
  });
  const js = result.outputFiles.find((f) => f.path.endsWith(".js")).text;
  const css = result.outputFiles.find((f) => f.path.endsWith(".css")).text;
  const font = readFileSync(
    path.join(host, "node_modules/monaco-editor/esm/vs/base/browser/ui/codicons/codicon/codicon.ttf"),
  );
  assert.match(css, /@font-face\s*\{[^}]*font-family:\s*["']?codicon["']?[;}\s]/);
  assert.ok(css.includes("data:font/ttf;base64," + font.toString("base64")));
  assert.doesNotMatch(css, /url\(\s*["']?[^)]*codicon\.ttf/);
  assert.doesNotMatch(js, /\beval\(|\bnew (?:Function|Worker)\(|\b(?:import|fetch)\(/);
  return js;
}

// This probes the actual Monaco DOM, model lifetime and token stream. jsdom
// provides no rasterizer. Real pixel and layout checks run in Unreal.
function canvas() {
  const buffer = (width, height) => ({
    width,
    height,
    data: new Uint8ClampedArray(width * height * 4),
  });
  const context = {
    canvas: this,
    measureText(s) {
      return { width: s.length * 8 };
    },
    createImageData: buffer,
    getImageData(x, y, width, height) {
      return buffer(width, height);
    },
    getLineDash() {
      return [];
    },
    fillStyle: "#111111",
    font: "13px monospace",
  };
  return new Proxy(context, {
    get(t, k) {
      return t[k] ?? (() => {});
    },
  });
}

test("actual desktop code, live keystrokes and revocation without workers", { skip }, async (t) => {
  const code = await isolatedEditor();
  const { JSDOM, VirtualConsole } = requireHost("jsdom");
  const errors = [];
  const log = new VirtualConsole();
  for (const key of ["error", "jsdomError", "warn"])
    log.on(key, (value) => errors.push(String(value).slice(0, 200)));
  const dom = new JSDOM('<!doctype html><html class="dark"><body><div id="desk"></div></body></html>', {
    runScripts: "outside-only",
    pretendToBeVisual: true,
    url: "https://studio.invalid/",
    virtualConsole: log,
  });
  t.after(() => dom.window.close());
  const w = dom.window;
  w.matchMedia = () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
    addListener() {},
    removeListener() {},
  });
  w.ResizeObserver = w.IntersectionObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
  w.TextEncoder = TextEncoder;
  w.TextDecoder = TextDecoder;
  w.CSS = { escape: (s) => s, supports: () => false };
  w.fetch = w.Worker = function () {
    throw new Error("Unexpected external call");
  };
  w.HTMLCanvasElement.prototype.getContext = canvas;
  for (const [key, value] of Object.entries({
    offsetWidth: 1020,
    clientWidth: 1020,
    offsetHeight: 596,
    clientHeight: 596,
  }))
    Object.defineProperty(w.HTMLElement.prototype, key, {
      get() {
        if (this.dataset.testid === "code-editor-surface") return value;
        return (key.endsWith("Width") ? this.textContent?.length * 7.9 : 20) || 0;
      },
    });
  w.Range.prototype.getBoundingClientRect = () => ({
    left: 0,
    top: 0,
    right: 0,
    bottom: 0,
    width: 0,
    height: 0,
  });
  w.Range.prototype.getClientRects = () => [];
  new Script(code, { filename: "offline-editor.js" }).runInContext(dom.getInternalVMContext(), {
    timeout: 10000,
  });
  const fixture = {
    ...edit,
    partial: true,

    ghosts: [],
    keys: [
      [1000, 1, 8],
      [2000, 1, 12],
    ],
    hunks: [
      { line: 119, old: "int main() {", text: "", at: 0, remove: 0, drop: false },
      { line: -1, old: "", text: "  return 42;", at: 0, remove: 0, drop: false },
      { line: -1, old: "}", text: "", at: 0, remove: 0, drop: false },
    ],
  };
  const seek = (ms) => w.canopyClock(10 + ms / 1000, 0);
  const text = (sel) => w.document.querySelector(sel)?.textContent?.replaceAll("\u00a0", " ");
  const status = () => text('[data-testid="code-editor-status"]');
  const numbers = (side) =>
    Array.from(w.document.querySelectorAll(side + " .line-numbers"), (n) =>
      n.textContent.trim(),
    ).filter(Boolean);
  const rendered = () =>
    new Promise((resolve) => w.requestAnimationFrame(() => w.requestAnimationFrame(resolve)));
  const settle = async () => {
    await rendered();
    await rendered();
  };
  seek(1200);
  w.show(fixture);
  assert.match(text(".view-lines"), /  return/);
  assert.doesNotMatch(text(".view-lines"), /42;/);
  assert.ok(status().startsWith(labels.de.replay + " · " + labels.de.limited));
  assert.match(status(), /120/);
  const firstModel = w.identities();
  // The page advances by itself. No new projection arrives between keys.
  seek(2100);
  await settle();
  assert.match(text(".view-lines"), /return 42;/);
  assert.equal(w.identities(), firstModel);
  assert.equal(w.count(), 1);
  assert.match(text('[data-testid="code-editor-tabbar"]'), /loft\.cppstyle\.cssTerminals/);
  assert.ok(w.document.querySelector("[data-dirty]"));
  seek(9000);
  await settle();
  assert.equal(w.document.querySelector("[data-dirty]"), null);
  assert.ok(status().startsWith(labels.de.limited));
  assert.match(status(), /120.*C\+\+/);
  assert.doesNotMatch(status(), /Gespeichert|Leerzeichen/);
  assert.equal(w.document.querySelectorAll(".canopy-observed-caret").length, 1);
  assert.deepEqual(numbers("#desk"), ["119", "120", "121"]);
  assert.ok(w.document.querySelectorAll(".view-line .mtk1 ~ span").length > 0);
  const whole = {
    ...fixture,
    id: "whole",
    partial: false,
    hunks: fixture.hunks.map((hunk, i) => (i ? hunk : { ...hunk, line: 1 })),
  };
  for (const [lang, words] of Object.entries(labels)) {
    seek(500);
    w.show({ ...whole, id: "whole-" + lang }, lang);
    assert.ok(status().startsWith(words.replay));
    seek(9000);
    await settle();
    assert.ok(status().startsWith(catalogs[lang].code_editor.status.saved));
  }
  // Suggestions and selections use the live widget, not a second overlay.
  w.show({ ...edit, id: "gaps", moves });
  seek(300);
  await settle();
  assert.ok(w.document.querySelector(".canopy-selection"));
  seek(2500);
  await settle();
  assert.equal(text(".canopy-ghost"), "b();");
  assert.deepEqual(numbers("#desk"), ["99", "497"]);
  seek(9000);
  await settle();
  assert.equal(w.document.querySelector(".canopy-ghost, .canopy-selection"), null);
  assert.deepEqual(numbers("#desk"), ["99"]);
  w.show({
    ...fixture,
    id: "html",
    name: "sketch.html",
    hunks: [
      { line: 0, old: "", text: "", at: 0, remove: 0, drop: false },
      {
        line: 0,
        old: "",
        text: "<script>window.injected=true</script>",
        at: 0,
        remove: 0,
        drop: false,
      },
    ],
    keys: [[10, 1, 37]],
  });
  await settle();
  assert.equal(w.injected, undefined);
  assert.equal(w.count(), 1);
  assert.equal(w.document.querySelectorAll("#desk script").length, 0);
  // A file that a command opens replaces the page when the command has run.
  const still = {
    ...fixture,
    id: "view",
    start: -1e6,
    name: "guide.py",
    keys: [],
    hunks: [{ line: 40, old: "x = 1", text: "", at: 0, remove: 0, drop: false }],
  };
  const step = {
    id: "s1",
    kind: "command",
    text: "cat guide.py",
    state: "done",
    start: 10,
    commit: 900,
    end: 1200,
    keys: [],
    ghosts: [],
    view: still,
  };
  seek(500);
  w.show({ ...fixture, step });
  await settle();
  assert.doesNotMatch(text('[data-testid="code-editor-tabbar"]'), /guide/);
  seek(1000);
  await settle();
  assert.match(text('[data-testid="code-editor-tabbar"]'), /^guide\.py/);
  assert.deepEqual(numbers("#desk"), ["40"]);
  // A watched desk shows its editor before the first code.
  w.show({ id: "" });
  await settle();
  assert.ok(w.document.querySelector('[data-testid="code-editor-empty"]'));
  assert.equal(w.count(), 0);
  // Revoke in the middle of a word. Nothing may paint afterwards.
  seek(1200);
  w.show(fixture);
  w.show(null);
  assert.equal(w.count(), 0);
  seek(2100);
  await settle();
  assert.equal(w.count(), 0);
  assert.equal(w.document.getElementById("desk").textContent, "");
  assert.deepEqual(errors, []);
});
