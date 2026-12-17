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

function projector() {
  const { transformSync } = requireHost("esbuild");
  const content = readFileSync(path.join(here, "projection.ts"), "utf8");
  const source = { exports: {} };
  new Script(transformSync(content, { loader: "ts", format: "cjs" }).code).runInNewContext({
    module: source,
  });
  return source.exports.project;
}

const patch = {
  snapshot: false,
  diff: true,
  offset: 100,
  step: 28,
  lines: ["-before();", "+after();", "-cleanup();", "+finish();"],
  positions: [99, 101, 497, 500],
};

test(
  "replay preserves line numbers, context, UTF-16 boundaries and deletion-only patches",
  { skip },
  () => {
    const fixture = {
      offset: 119,
      lines: ["before", "🌿 build();", "after"],
      start: 1,
      end: 2,
      snapshot: true,
      diff: false,
    };
    const project = projector();
    for (let step = 0; step <= 28; step++) {
      const frame = project({ ...fixture, step });
      assert.equal(frame.numbers[frame.line - 1], 120);
      assert.equal(frame.rolling, step < 28);
      const [above, row, below] = frame.source.split("\n");
      assert.equal(above, "before");
      assert.equal(below, "after");
      assert.ok(row.isWellFormed());
      assert.equal(frame.column, row.length + 1);
      if (step === 28) assert.equal(row, fixture.lines[1]);
    }
    const deletion = project({ ...fixture, lines: ["-temporary();"], diff: true, step: 28 });
    assert.equal(deletion.before, "temporary();");
    assert.equal(deletion.source, "");
    assert.equal(deletion.caret, false);
    const staticFile = project({ ...fixture, step: 1, start: 0, end: 0 });
    assert.equal(staticFile.source, fixture.lines.join("\n"));
    assert.equal(staticFile.caret, false);
    assert.equal(staticFile.rolling, false);
  },
);

test("separate old and new hunk coordinates never fall back to a compact index", { skip }, () => {
  const project = projector();
  for (let step = 0; step <= 28; step++) {
    const current = project({ ...patch, step });
    assert.deepEqual(Array.from(current.numbers), [101, 500]);
    assert.deepEqual(Array.from(current.beforeNumbers), [99, 497]);
    if (step === 0) assert.equal(current.numbers[current.line - 1], 101);
    if (step === 28) assert.equal(current.numbers[current.line - 1], 500);
  }
  for (const positions of [undefined, [], [99, 101], [-2, 1.5, 0, 10000000]]) {
    const partial = project({ ...patch, positions });
    assert.deepEqual(Array.from(partial.numbers), [0, 0]);
    assert.deepEqual(Array.from(partial.beforeNumbers), [0, 0]);
  }
  const mixed = project({ ...patch, positions: [0, 101, 497, 0] });
  assert.deepEqual(Array.from(mixed.numbers), [101, 0]);
  assert.deepEqual(Array.from(mixed.beforeNumbers), [0, 497]);
  const fragment = project({ ...patch, diff: false, lines: ["function init() {", "}"] });
  assert.deepEqual(Array.from(fragment.numbers), [0, 0]);
  const noOrigin = project({ ...patch, diff: false, snapshot: true, offset: 0, start: 0, end: 1 });
  assert.deepEqual(Array.from(noOrigin.numbers), [0, 0, 0, 0]);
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
        'window.show=(edit,lang="de")=>{const data={edit,words:labels[lang],lang};',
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

test(
  "actual desktop code, two-sided comparison and revocation without workers",
  { skip },
  async (t) => {
    const code = await isolatedEditor();
    const { JSDOM, VirtualConsole } = requireHost("jsdom");
    const errors = [];
    const log = new VirtualConsole();
    for (const key of ["error", "jsdomError", "warn"])
      log.on(key, (value) => errors.push(String(value).slice(0, 200)));
    const dom = new JSDOM(
      '<!doctype html><html class="dark"><body><div id="desk"></div></body></html>',
      {
        runScripts: "outside-only",
        pretendToBeVisual: true,
        url: "https://studio.invalid/",
        virtualConsole: log,
      },
    );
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
      name: "loft.cpp",
      lines: ["int main() {", "  return 42;", "}"],
      paths: ["loft.cpp", "style.css"],
      offset: 119,
      diff: false,
      revision: "save",
      operation: "edit",
      snapshot: true,
      truncated: true,
      encoding: "utf8",
      eol: "lf",
      start: 1,
      end: 2,
      step: 28,
    };
    const text = (sel) => w.document.querySelector(sel)?.textContent?.replaceAll("\u00a0", " ");
    const status = () => text('[data-testid="code-editor-status"]');
    const numbers = (side) =>
      Array.from(w.document.querySelectorAll(side + " .line-numbers"), (n) =>
        n.textContent.trim(),
      ).filter(Boolean);
    const rendered = () =>
      new Promise((resolve) => w.requestAnimationFrame(() => w.requestAnimationFrame(resolve)));
    w.show({ ...fixture, step: 12 });
    assert.doesNotMatch(text(".view-lines"), /return 42;/);
    assert.ok(status().startsWith(labels.de.replay + " · " + labels.de.limited));
    const firstModel = w.identities();
    w.show(fixture);
    assert.equal(w.identities(), firstModel);
    assert.equal(w.count(), 1);
    assert.match(text('[data-testid="code-editor-tabbar"]'), /loft\.cppstyle\.cssTerminals/);
    assert.ok(status().startsWith(labels.de.limited));
    assert.match(status(), /120.*UTF-8LFC\+\+/);
    assert.doesNotMatch(status(), /Gespeichert|Leerzeichen/);
    assert.match(text(".view-lines"), /return 42;/);
    assert.equal(w.document.querySelectorAll(".canopy-observed-caret").length, 1);
    assert.ok(
      w.document.querySelector(".line-numbers.active-line-number") ||
        w.document.querySelector(".line-numbers"),
    );
    assert.ok(w.document.querySelectorAll(".view-line .mtk1 ~ span").length > 0);
    const whole = {
      ...fixture,
      offset: 1,
      truncated: false,
      encoding: "utf8-bom",
      eol: "crlf",
      revision: "whole",
    };
    w.show({ ...whole, step: 7 });
    assert.ok(status().startsWith(labels.de.replay));
    assert.doesNotMatch(status(), /Gespeichert/);
    w.show(whole);
    assert.match(status(), /^Gespeichert.*Z\. 2.*UTF-8 mit BOMCRLFC\+\+/);
    w.show({ ...whole, eol: undefined, start: 0, end: 0 });
    assert.match(status(), /^Gespeichert.*UTF-8 mit BOMC\+\+/);
    assert.doesNotMatch(status(), /Z\. |Sp\. |LF/);
    assert.equal(w.document.querySelectorAll(".canopy-observed-caret").length, 0);
    assert.equal(w.document.querySelector('[data-testid="code-editor-eol"]'), null);
    w.show({ ...whole, truncated: true, encoding: undefined, eol: undefined });
    assert.ok(status().startsWith(labels.de.limited));
    assert.doesNotMatch(status(), /UTF-8|LF|Gespeichert/);
    for (const [lang, words] of Object.entries(labels)) {
      w.show({ ...whole, truncated: true, step: 7 }, lang);
      assert.ok(status().startsWith(words.replay + " · " + words.limited));
      w.show(whole, lang);
      assert.ok(status().startsWith(catalogs[lang].code_editor.status.saved));
      assert.ok(status().includes(catalogs[lang].code_editor.encoding_scripts.utf8_bom));
    }
    const twoHunks = { ...fixture, ...patch, revision: "diff" };
    w.show({ ...twoHunks, step: 0 });
    const diffModels = w.identities();
    assert.match(status(), /Z\. 101/);
    for (let step = 1; step <= 28; step++) {
      w.show({ ...twoHunks, step, positions: [...twoHunks.positions] });
      assert.equal(w.identities(), diffModels);
    }
    await rendered();
    assert.equal(w.count(), 2);
    assert.ok(w.document.querySelector(".line-insert"));
    assert.ok(w.document.querySelector(".line-delete"));
    assert.deepEqual(numbers(".original"), ["99", "497"]);
    assert.deepEqual(numbers(".modified"), ["101", "500"]);
    assert.ok(status().startsWith(labels.de.limited));
    assert.match(status(), /Z\. 500/);
    assert.doesNotMatch(status(), /Gespeichert|UTF-8|LF|Leerzeichen/);
    w.show({ ...twoHunks, positions: [0, 101, 497, 0] });
    await rendered();
    assert.deepEqual(numbers(".original"), ["497"]);
    assert.deepEqual(numbers(".modified"), ["101"]);
    assert.equal(status(), labels.de.limited + "C++");
    w.show({ ...twoHunks, positions: undefined });
    await rendered();
    assert.deepEqual(numbers(".original"), []);
    assert.deepEqual(numbers(".modified"), []);
    assert.equal(status(), labels.de.limited + "C++");
    w.show({ ...twoHunks, lines: ["-removed();"], positions: [810] });
    await rendered();
    assert.deepEqual(numbers(".original"), ["810"]);
    assert.deepEqual(numbers(".modified"), []);
    assert.equal(status(), labels.de.limited + "C++");
    assert.equal(w.document.querySelectorAll(".canopy-observed-caret").length, 0);
    w.show({ ...fixture, snapshot: false, revision: "fragment", offset: 1, truncated: false });
    assert.equal(status(), labels.de.limited + "C++");
    assert.deepEqual(numbers("#desk"), []);
    w.show({
      ...fixture,
      revision: "html",
      name: "sketch.html",
      lines: ["<script>window.injected=true</script>"],
      offset: 1,
      start: 0,
      end: 1,
    });
    assert.equal(w.injected, undefined);
    assert.equal(w.count(), 1);
    assert.equal(w.document.querySelectorAll("#desk script").length, 0);
    // Revoke while an actual comparison has a queued 200ms recomputation.
    w.show({ ...twoHunks, step: 0 });
    w.show({ ...twoHunks, step: 16 });
    w.show(null);
    assert.equal(w.count(), 0);
    await new Promise((resolve) => w.setTimeout(resolve, 260));
    assert.equal(w.count(), 0);
    assert.equal(w.document.getElementById("desk").textContent, "");
    assert.deepEqual(errors, []);
  },
);
